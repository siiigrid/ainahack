/**
 * Live microphone captions for the phone page (vision/client/index.html).
 *
 *   mic (getUserMedia, echo cancellation on)
 *     -> ScriptProcessor callbacks at the device rate (44.1/48 kHz)
 *     -> Resampler            -> 16 kHz mono float samples
 *     -> Segmenter (energy VAD, 20 ms frames, adaptive noise floor)
 *          interim: the segment so far, every VAD.INTERIM_MS while speaking
 *          final:   the whole segment, after VAD.END_MS of silence (or VAD.MAX_MS)
 *     -> encodeWav -> POST /api/assistant/transcribe (vision server proxy -> data API -> Whisper)
 *     -> captions: finished lines + the current interim line (dimmed)
 *
 * Why so strict about "is this speech": Whisper invents whole Catalan sentences on silence,
 * noise or a click (measured, see api/assistant.py). Only voiced segments are sent; the server
 * re-checks the energy and drops known invented phrases.
 *
 * Resampler, Segmenter and encodeWav are pure (no browser API) so they can be tested offline.
 * Only captions: nothing here touches the vision pipeline or /ws/events.
 */

export const SR = 16000;            // sample rate sent to Whisper (Hz)
export const FRAME = 320;           // VAD frame: 20 ms at 16 kHz
const PROBE_S = 30;                 // debug probe keeps this many seconds of audio

/** VAD parameters (dB are dBFS of the 20 ms frame RMS). */
export const VAD = {
  ABS_DB: -50,        // a voiced frame is louder than this...
  START_DB: 10,       // ...and this much above the noise floor (to START a segment)
  KEEP_DB: 6,         // while speaking, this much above the floor still counts as voice (hysteresis)
  START_FRAMES: 4,    // voiced frames needed among the last START_WINDOW to start (>= 80 ms)
  START_WINDOW: 6,
  END_MS: 700,        // this much non-voice ends the segment (pauses inside a sentence are shorter)
  PREROLL_MS: 300,    // audio kept from before the start (word onsets are quiet)
  TAIL_MS: 200,       // silence kept after the last voiced frame
  MIN_VOICED_MS: 300, // segments with less voice are dropped (bumps, clicks, short noises)
  MAX_MS: 10000,      // force a cut during long talk so captions keep coming
  INTERIM_MS: 1500,   // send the segment-so-far this often while speaking ("live" feel)
  WARMUP_MS: 300,     // learn the noise floor this long before any segment can start
  FLOOR_UP: 0.02,     // noise floor rises slowly (per non-voice frame, in dB)...
                      // ...and drops at once to a quieter frame
};

/** Concatenate Float32Arrays. */
function concat(parts) {
  let n = 0;
  for (const p of parts) n += p.length;
  const out = new Float32Array(n);
  let o = 0;
  for (const p of parts) { out.set(p, o); o += p.length; }
  return out;
}

/** dBFS of a frame's RMS. */
export function frameDb(f) {
  let s = 0;
  for (let i = 0; i < f.length; i++) s += f[i] * f[i];
  return 10 * Math.log10(s / f.length + 1e-10);
}

/**
 * Streaming downsampler, device rate -> 16 kHz. Each output sample is the mean of the input
 * samples in its span [i*r, (i+1)*r): a box filter, enough anti-aliasing for speech at 48 -> 16.
 * Keeps the leftover input between calls, so chunk boundaries don't click.
 */
export class Resampler {
  constructor(inRate, outRate = SR) {
    this.r = inRate / outRate;      // input samples per output sample
    this.buf = new Float32Array(0); // leftover input
    this.pos = 0;                   // fractional position (in buf) of the next output sample
  }
  push(x) {
    const b = this.buf.length ? concat([this.buf, x]) : x;
    const out = [];
    let p = this.pos;
    while (p + this.r <= b.length) {
      const a = Math.floor(p), e = Math.max(a + 1, Math.floor(p + this.r));
      let s = 0;
      for (let k = a; k < e; k++) s += b[k];
      out.push(s / (e - a));
      p += this.r;
    }
    const keep = Math.floor(p);
    this.buf = b.slice(keep);
    this.pos = p - keep;
    return Float32Array.from(out);
  }
}

/**
 * Energy VAD on 16 kHz samples, in 20 ms frames. Calls onSegment({seg, audio, final, voicedMs,
 * dropped}) with: interim segments (final=false) while speaking, then one final per segment.
 * dropped=true means "that was not speech after all" (too little voice): clear its interim.
 */
export class Segmenter {
  constructor(onSegment, opts = {}) {
    this.o = { ...VAD, ...opts };
    this.onSegment = onSegment;
    this.reset();
  }
  /** Forget everything (also used while the app's own narration plays). */
  reset() {
    this.floor = null;        // noise floor, dBFS
    this.nFrames = 0;
    this.pending = new Float32Array(0);
    this.speaking = false;
    this.pre = [];            // pre-roll frames (not speaking)
    this.recent = [];         // voiced flags of the last START_WINDOW frames (not speaking)
    this.buf = [];            // frames of the current segment
    this.voiced = 0;          // voiced frames in the current segment
    this.lastVoice = 0;       // index in buf of the last voiced frame
    this.silence = 0;         // consecutive non-voice frames
    this.lastInterim = 0;     // buf length at the last interim
    this.seg = this.seg || 0; // segment counter keeps growing across resets
  }
  /** Feed 16 kHz samples (any length). */
  push(x) {
    let b = this.pending.length ? concat([this.pending, x]) : x;
    let i = 0;
    for (; i + FRAME <= b.length; i += FRAME) this._frame(b.subarray(i, i + FRAME));
    this.pending = b.slice(i);
  }
  /** End of input: close the current segment, if any. */
  flush() { if (this.speaking) this._end(); }

  _frame(f) {
    const o = this.o, db = frameDb(f), ms = FRAME / SR * 1000;
    this.nFrames++;
    if (this.floor === null) this.floor = db;
    if (!this.speaking) {
      const voice = db > o.ABS_DB && db > this.floor + o.START_DB;
      this.recent.push(voice); if (this.recent.length > o.START_WINDOW) this.recent.shift();
      this.pre.push(f.slice()); if (this.pre.length > o.PREROLL_MS / ms) this.pre.shift();
      if (!voice) this.floor = db < this.floor ? db : this.floor + o.FLOOR_UP * (db - this.floor);
      const nVoice = this.recent.filter(Boolean).length;
      if (this.nFrames * ms >= o.WARMUP_MS && nVoice >= o.START_FRAMES) {
        this.speaking = true; this.seg++;
        this.buf = this.pre; this.pre = [];
        this.voiced = nVoice; this.lastVoice = this.buf.length - 1;
        this.silence = 0; this.lastInterim = 0; this.recent = [];
      }
      return;
    }
    this.buf.push(f.slice());
    const voice = db > o.ABS_DB && db > this.floor + o.KEEP_DB;
    if (voice) { this.voiced++; this.silence = 0; this.lastVoice = this.buf.length - 1; }
    else this.silence++;
    const durMs = this.buf.length * ms;
    if (this.silence * ms >= o.END_MS) this._end();
    else if (durMs >= o.MAX_MS) this._end(true);
    else if ((this.buf.length - this.lastInterim) * ms >= o.INTERIM_MS && this.voiced * ms >= o.MIN_VOICED_MS) {
      this.lastInterim = this.buf.length;
      this.onSegment({ seg: this.seg, audio: concat(this.buf), final: false, voicedMs: this.voiced * ms });
    }
  }

  /** Close the segment. cut=true: forced by MAX_MS, keep listening as a new segment. */
  _end(cut = false) {
    const ms = FRAME / SR * 1000;
    const tail = Math.round(this.o.TAIL_MS / ms);
    const frames = cut ? this.buf : this.buf.slice(0, this.lastVoice + 1 + tail);
    const voicedMs = this.voiced * ms;
    const dropped = voicedMs < this.o.MIN_VOICED_MS;
    this.onSegment({ seg: this.seg, audio: dropped ? null : concat(frames), final: true, voicedMs, dropped });
    this.buf = []; this.voiced = 0; this.silence = 0; this.lastInterim = 0;
    if (cut) { this.seg++; this.lastVoice = 0; }   // still speaking: next segment starts now
    else { this.speaking = false; this.recent = []; this.pre = []; }
  }
}

/** 16-bit PCM mono WAV (ArrayBuffer) from float samples in -1..1. */
export function encodeWav(samples, rate = SR) {
  const n = samples.length, buf = new ArrayBuffer(44 + 2 * n), v = new DataView(buf);
  const str = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  str(0, "RIFF"); v.setUint32(4, 36 + 2 * n, true); str(8, "WAVE");
  str(12, "fmt "); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, rate, true); v.setUint32(28, rate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  str(36, "data"); v.setUint32(40, 2 * n, true);
  for (let i = 0; i < n; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    v.setInt16(44 + 2 * i, s < 0 ? s * 0x8000 : s * 0x7fff, true);
  }
  return buf;
}

/**
 * Captions in a DOM element: up to MAX_LINES finished lines, plus the current interim (dimmed).
 * Lines fade out after LINE_MS. Replies may arrive out of order: a final always wins over its
 * interim, and a late interim for a finished segment is ignored.
 */
export class Captions {
  constructor(el, { maxLines = 3, lineMs = 12000 } = {}) {
    this.el = el; this.maxLines = maxLines; this.lineMs = lineMs;
    this.lines = new Map();   // seg -> {text, final, t}
  }
  update({ seg, text, final }) {
    const cur = this.lines.get(seg);
    if (cur && cur.final && !final) return;            // late interim
    if (final && !text) this.lines.delete(seg);         // dropped / rejected / empty
    else if (text) this.lines.set(seg, { text, final, t: Date.now() });
    this.render();
  }
  render() {
    const now = Date.now();
    for (const [k, l] of this.lines) if (l.final && now - l.t > this.lineMs) this.lines.delete(k);
    const segs = [...this.lines.keys()].sort((a, b) => a - b).slice(-this.maxLines);
    this.el.innerHTML = "";
    for (const s of segs) {
      const l = this.lines.get(s), d = document.createElement("div");
      d.textContent = l.text; if (!l.final) d.className = "interim";
      this.el.appendChild(d);
    }
    this.el.style.display = segs.length ? "block" : "none";
  }
}

/**
 * Microphone -> live captions. Create the AudioContext inside the user's tap (iOS needs that)
 * and pass it in. onState(name) gets "listening" | "speaking" | "held" (muted while the app
 * talks) | "off" for the button style. onLevel(db) gets the input level (dBFS, ~12 times/s) so
 * the page can show that the mic hears something.
 *
 * onAsk(wav, seg): optional. With it, a FINISHED sentence is handed to the page as a WAV instead
 * of being transcribed here, so the page can send it somewhere that both transcribes and answers
 * (/api/assistant/listen) and write the caption itself from the reply — one Whisper call, not
 * two. Interim captions while the child is still speaking are unchanged. Without onAsk this
 * class behaves exactly as before: captions only.
 */
export class LiveMic {
  constructor({ audioContext, captionEl, url = "/api/assistant/transcribe", onState = () => {},
                onLevel = () => {}, probeUrl = null, onAsk = null, onDrop = () => {} }) {
    this.ac = audioContext; this.url = url; this.onState = onState; this.onLevel = onLevel;
    this.onAsk = onAsk;
    this.onDrop = onDrop;       // a sound too short to be speech: the page can say so
    // Debug probe (page URL &micprobe=1): keep the last PROBE_S of the 16 kHz audio the VAD sees
    // and upload it as a WAV on stop(), to replay offline through the Segmenter (eval/tuning).
    this.probeUrl = probeUrl; this.probe = []; this.probeN = 0;
    this.captions = new Captions(captionEl);
    this.interimBusy = false;   // at most one interim request in flight (finals always go)
    this.held = false;
    this.timer = setInterval(() => this.captions.render(), 1000);   // fade old lines
  }
  async start() {
    this.stream = await navigator.mediaDevices.getUserMedia({ audio: {
      echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } });
    await this.ac.resume();
    this.src = this.ac.createMediaStreamSource(this.stream);
    // ScriptProcessor is deprecated but runs on iOS Safari and Android Chrome without an extra
    // module file; AudioWorklet is the upgrade if callbacks ever stutter. 4096 = ~85 ms at 48 kHz.
    this.proc = this.ac.createScriptProcessor(4096, 1, 1);
    this.mute = this.ac.createGain(); this.mute.gain.value = 0;   // keep the graph running, silently
    this.res = new Resampler(this.ac.sampleRate);
    this.seg = new Segmenter(s => this._onSegment(s));
    this.proc.onaudioprocess = e => {
      if (this.held) { this.onLevel(-100); return; }
      const x = e.inputBuffer.getChannelData(0);
      this.onLevel(frameDb(x));                      // device-rate buffer, fine for a meter
      const y = this.res.push(x);                    // 16 kHz, what the VAD sees
      if (this.probeUrl) {
        this.probe.push(y); this.probeN += y.length;
        while (this.probeN - this.probe[0].length > PROBE_S * SR) this.probeN -= this.probe.shift().length;
      }
      this.seg.push(y);
      // A sentence that just ended may have muted the mic (onAsk -> hold): keep saying "held".
      if (!this.held) this.onState(this.seg.speaking ? "speaking" : "listening");
    };
    this.src.connect(this.proc); this.proc.connect(this.mute); this.mute.connect(this.ac.destination);
    this.onState("listening");
    this.captions.update({ seg: -1, text: "🎤 Parla, t'escolto…", final: true });   // fades out (seg -1: first)
  }
  /** Ignore the mic while the app itself is talking (Enruc, stories), so it isn't captioned. */
  hold(on) {
    if (on === this.held) return;
    this.held = on;
    if (on && this.seg) { this.seg.reset(); }
    this.onState(on ? "held" : "listening");
  }
  stop() {
    clearInterval(this.timer);
    if (this.probeUrl && this.probeN > SR) {          // >= 1 s recorded: upload it for analysis
      const fd = new FormData();
      fd.append("audio", new Blob([encodeWav(concat(this.probe))], { type: "audio/wav" }), "probe.wav");
      const tr = this.stream && this.stream.getAudioTracks()[0];
      fd.append("meta", JSON.stringify({ deviceRate: this.ac.sampleRate, ua: navigator.userAgent,
        settings: tr && tr.getSettings ? tr.getSettings() : null, vad: VAD }));
      fetch(this.probeUrl, { method: "POST", body: fd }).catch(e => console.warn("probe", e));
      this.probe = []; this.probeN = 0;
    }
    if (this.seg) this.seg.flush();
    if (this.proc) { this.proc.onaudioprocess = null; this.proc.disconnect(); }
    if (this.src) this.src.disconnect();
    if (this.stream) this.stream.getTracks().forEach(t => t.stop());
    this.ac.close().catch(() => {});
    this.onState("off");
  }
  async _onSegment({ seg, audio, final, dropped }) {
    if (dropped) { this.captions.update({ seg, text: "", final: true }); this.onDrop(); return; }
    if (final && this.onAsk) {
      // The page owns finished sentences: it asks, and writes the caption from the answer.
      this.captions.update({ seg, text: "", final: true });     // drop this segment's interim
      try { await this.onAsk(encodeWav(audio), seg); }
      catch (e) { console.warn("ask", e); }
      return;
    }
    if (!final) {
      if (this.interimBusy) return;
      this.interimBusy = true;
      this.captions.update({ seg, text: (this.captions.lines.get(seg)?.text || "") || "…", final: false });
    }
    try {
      const fd = new FormData();
      fd.append("audio", new Blob([encodeWav(audio)], { type: "audio/wav" }), `seg${seg}.wav`);
      fd.append("seq", String(seg)); fd.append("final", String(final));
      const r = await fetch(this.url, { method: "POST", body: fd });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || r.status);
      if (j.rejected) console.debug("caption rejected", seg, j.rejected, j.stats);
      this.captions.update({ seg, text: j.text, final });
    } catch (e) {
      console.warn("transcribe", e);
      if (final) this.captions.update({ seg, text: "(no s'ha pogut transcriure)", final: true });
    } finally {
      if (!final) this.interimBusy = false;
    }
  }
}
