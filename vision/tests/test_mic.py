"""
Tests for the phone's live-caption segmenter (vision/client/mic.js), run in V8 via mini-racer
(skipped if it isn't installed). Synthetic signals with a known answer: silence, noise, clicks,
"speech" (band-limited noise bursts with a syllable-rate envelope), pauses, long talk.
The mic is simulated like LiveMic does it: 48 kHz chunks of 4096 -> Resampler -> Segmenter.
"""
import io
import json
import re
import wave
from pathlib import Path

import numpy as np
import pytest

mr = pytest.importorskip("py_mini_racer")

SEED = 0                     # synthetic noise/speech generation
MIC_JS = Path(__file__).resolve().parents[1] / "client" / "mic.js"
DEVICE_SR = 48000


def load_js():
    """A V8 context with mic.js loaded ('export' stripped: V8 eval runs scripts, not modules)."""
    ctx = mr.MiniRacer()
    src = re.sub(r"^export ", "", MIC_JS.read_text(encoding="utf-8"), flags=re.M)
    ctx.eval(src)
    ctx.eval("""
    function runMic(samples, inRate, chunk) {
      const out = [], res = new Resampler(inRate);
      let fed = 0;   // 16 kHz samples fed so far, to time-stamp segment events
      const segr = new Segmenter(s => out.push({seg: s.seg, final: s.final, dropped: !!s.dropped,
                                                voicedMs: s.voicedMs, n: s.audio ? s.audio.length : 0, at: fed}));
      const x = Float32Array.from(samples);
      for (let i = 0; i < x.length; i += chunk) {
        const y = res.push(x.subarray(i, i + chunk)); fed += y.length; segr.push(y);
      }
      segr.flush();
      return JSON.stringify(out);
    }
    """)
    return ctx


@pytest.fixture(scope="module")
def js():
    return load_js()


def run(js, x, sr=DEVICE_SR):
    """Feed float samples (device rate) through Resampler+Segmenter; list of segment events."""
    return json.loads(js.call("runMic", [float(v) for v in x], sr, 4096))


def finals(events):
    """Final, non-dropped segments."""
    return [e for e in events if e["final"] and not e["dropped"]]


def db_to_amp(db):
    return 10 ** (db / 20)


rng = np.random.default_rng(SEED)


def noise(sec, db, sr=DEVICE_SR):
    """White noise with RMS at `db` dBFS."""
    return db_to_amp(db) * rng.standard_normal(int(sec * sr))


def speech_like(sec, db=-20, sr=DEVICE_SR):
    """Band-limited noise (300-3000 Hz) with a 4 Hz syllable envelope, RMS ~ db dBFS."""
    n = int(sec * sr)
    spec = np.fft.rfft(rng.standard_normal(n))
    f = np.fft.rfftfreq(n, 1 / sr)
    spec[(f < 300) | (f > 3000)] = 0
    x = np.fft.irfft(spec, n)
    t = np.arange(n) / sr
    x *= 0.6 + 0.4 * np.sin(2 * np.pi * 4 * t)          # syllables, never fully silent
    return x / np.sqrt(np.mean(x ** 2)) * db_to_amp(db)


ROOM = -55   # quiet room noise, dBFS


def test_silence_and_room_noise_give_no_segments(js):
    assert finals(run(js, np.zeros(3 * DEVICE_SR))) == []
    assert finals(run(js, noise(5, ROOM))) == []


def test_steady_loud_noise_is_learned_as_floor(js):
    # A fan/aircon at -35 dBFS from the start: the floor adapts, nothing is sent.
    assert finals(run(js, noise(5, -35))) == []


def test_click_is_dropped(js):
    x = np.r_[noise(1, ROOM), noise(0.05, -10), noise(1.5, ROOM)]
    assert finals(run(js, x)) == []


def test_two_utterances_with_long_pause_are_two_segments(js):
    x = np.r_[noise(1, ROOM), speech_like(1.5) + noise(1.5, ROOM), noise(1.2, ROOM),
              speech_like(1.0) + noise(1.0, ROOM), noise(1.2, ROOM)]
    f = finals(run(js, x))
    assert len(f) == 2
    # segment ends ~END_MS after the speech ends; lengths include pre-roll and tail
    assert 1.5 <= f[0]["n"] / 16000 <= 2.2 and 1.0 <= f[1]["n"] / 16000 <= 1.7


def test_short_pause_inside_a_sentence_does_not_split(js):
    x = np.r_[noise(1, ROOM), speech_like(1.0) + noise(1.0, ROOM), noise(0.35, ROOM),
              speech_like(1.0) + noise(1.0, ROOM), noise(1.2, ROOM)]
    assert len(finals(run(js, x))) == 1


def test_interims_while_speaking_then_one_final(js):
    x = np.r_[noise(1, ROOM), speech_like(4.0) + noise(4.0, ROOM), noise(1.2, ROOM)]
    ev = run(js, x)
    inter = [e for e in ev if not e["final"]]
    assert len(inter) >= 2 and all(e["seg"] == 1 for e in inter)
    assert [e["seg"] for e in finals(ev)] == [1]


def test_long_talk_is_cut_at_max_ms(js):
    x = np.r_[noise(1, ROOM), speech_like(13) + noise(13, ROOM), noise(1.2, ROOM)]
    f = finals(run(js, x))
    assert len(f) == 2 and abs(f[0]["n"] / 16000 - 10.0) < 0.1


def test_44k1_device_rate_works_too(js):
    sr = 44100
    x = np.r_[noise(1, ROOM, sr), speech_like(1.5, sr=sr) + noise(1.5, ROOM, sr), noise(1.2, ROOM, sr)]
    assert len(finals(run(js, x, sr))) == 1


def test_resampler_keeps_length_and_pitch(js):
    t = np.arange(DEVICE_SR) / DEVICE_SR
    x = np.sin(2 * np.pi * 440 * t)
    y = np.array(json.loads(js.eval(
        f"(() => {{ const r = new Resampler(48000); const x = Float32Array.from({json.dumps(x.tolist())});"
        "const a = []; for (let i = 0; i < x.length; i += 1000) a.push(...r.push(x.subarray(i, i + 1000)));"
        "return JSON.stringify(a); })()")))
    assert abs(len(y) - 16000) <= 1
    spec = np.abs(np.fft.rfft(y))
    assert abs(np.argmax(spec) * 16000 / len(y) - 440) < 2


def test_encode_wav_is_valid_16k_pcm(js):
    data = bytes(json.loads(js.eval(
        "JSON.stringify(Array.from(new Uint8Array(encodeWav(Float32Array.from([0, 0.5, -0.5, 1, -1])))))")))
    with wave.open(io.BytesIO(data)) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()) == (1, 2, 16000, 5)
        v = np.frombuffer(w.readframes(5), "<i2")
    assert list(v) == [0, 16383, -16384, 32767, -32768]


# --------------------------------------------------------------------------- #
# The onAsk hook: a finished sentence goes to the page (which asks Enruc) instead of
# straight to /assistant/transcribe, so it is transcribed once, not twice.
# --------------------------------------------------------------------------- #
def ask_harness(js):
    """A LiveMic with no DOM and no network: only its segment handler is exercised."""
    js.eval("""
    function askRun(final, withHook) {
      const m = Object.create(LiveMic.prototype);
      const log = {asked: [], captions: [], fetched: 0};
      m.captions = { update: c => log.captions.push(c), lines: new Map() };
      m.interimBusy = false;
      m.url = "/api/assistant/transcribe";
      m.onAsk = withHook ? (wav, seg) => { log.asked.push({bytes: wav.byteLength, seg}); } : null;
      // V8 has no browser APIs: stub the three the caption path touches.
      globalThis.FormData = class { append() {} };
      globalThis.Blob = class { constructor(parts) { this.size = (parts[0] || {}).byteLength || 0; } };
      globalThis.fetch = () => { log.fetched++; return Promise.reject(new Error("no network in V8")); };
      m._onSegment({seg: 7, audio: new Float32Array(1600), final: final, dropped: false});
      return JSON.stringify(log);
    }
    """)
    return lambda final, hook: json.loads(js.call("askRun", final, hook))


def test_a_finished_sentence_goes_to_the_hook_and_not_to_whisper(js):
    out = ask_harness(js)(True, True)
    assert len(out["asked"]) == 1
    assert out["asked"][0]["seg"] == 7
    assert out["asked"][0]["bytes"] == 44 + 2 * 1600      # a real WAV of that segment
    assert out["fetched"] == 0                            # mic.js transcribed nothing itself
    assert out["captions"] == [{"seg": 7, "text": "", "final": True}]   # its interim is cleared


def test_an_interim_still_goes_to_whisper_even_with_the_hook(js):
    """Live captions while the kid is still talking are unchanged: that is what they are for."""
    out = ask_harness(js)(False, True)
    assert out["asked"] == [] and out["fetched"] == 1


def test_without_the_hook_nothing_changes(js):
    """The old behaviour (captions only, &ask=0) must keep working exactly as before."""
    out = ask_harness(js)(True, False)
    assert out["asked"] == [] and out["fetched"] == 1
