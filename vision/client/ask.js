/**
 * The child asks out loud, Enruc answers: the loop shared by the two pages that have a mic
 * (the map page `vision/client/index.html` and the web app `web/`).
 *
 *   mic.js VAD (finished sentence) -> onAsk -> ask(wav, seg)
 *     say a short pre-recorded [thinking] line AT ONCE (and a second one if the first ends
 *       before the answer is in, never more: he fills a wait, he does not babble)
 *     POST <api>/assistant/listen  (one Whisper call: transcript + routed answer)
 *     write the caption from the transcript, then Enruc says the answer
 *
 * Why it is a module and not two copies: the parts that are easy to get wrong are the same on
 * both pages — mute the mic while he answers (or his own voice becomes the next question), never
 * transcribe a sentence twice, never talk over himself, and always release the mute, on every
 * way out. Measured 2026-12-12: a spoken turn is ~3 s (PROJECT.md §6.1), of which the filler
 * covers the first ~2 s.
 *
 * Everything page-specific is a callback, so this file knows nothing about Enruc's art, his
 * activities or the map:
 *   api         base URL of the data API as the page reaches it (e.g. location.origin + "/api")
 *   user()      who is logged in (id or name); no user -> nothing is asked
 *   vegueria()  the vegueria the child is pointing at, or null (the answer is kept local to it)
 *   voice()     Matxa voice id for his lines
 *   say(text)   show his line ("" hides it)
 *   caption(seg, text)  write the final caption for that segment (what the child said)
 *   state(s, j) "thinking" | "answering" (with the reply j) | "idle", for the page's own cues
 *   mute(on)    mute/unmute the mic while he talks
 *   play(blob)  play audio, resolving true when it finished, false if cut short, null if the
 *               browser refused to play at all (then we stop trying and leave the text on screen)
 *   alive()     false when the child moved on and this turn must be abandoned
 *   action(a, j) optional: the routed action ("add_image", "show_data", …) and the whole reply
 */

/** At most this many filler lines per turn. */
export const FILLER_MAX = 2;

export function createAsk(opts) {
  const o = { voice: () => "4", vegueria: () => null, say: () => {}, caption: () => {},
              state: () => {}, mute: () => {}, alive: () => true, action: () => {}, ...opts };
  let fillers = [];        // [{text, blob|null}] — fixed lines, so the server has them cached

  /**
   * Fetch his filler lines and their audio once. Safe to call repeatedly and safe to not await:
   * a turn with no fillers loaded just shows the text and waits in silence.
   */
  async function preload() {
    if (fillers.length) return fillers;
    try {
      const j = await fetch(`${o.api}/assistant/enruc/thinking`).then(r => r.json());
      fillers = await Promise.all((j.lines || []).map(async text => {
        try {
          const r = await fetch(`${o.api}/assistant/speak`, {
            method: "POST", headers: { "content-type": "application/json" },
            body: JSON.stringify({ text, voice: o.voice() }) });
          return { text, blob: r.ok ? await r.blob() : null };
        } catch (e) { return { text, blob: null }; }
      }));
    } catch (e) { console.warn("ask: no filler lines", e); }
    return fillers;
  }

  /** Say filler lines until the answer is in (pending.done) or we run out of patience. */
  async function fill(pending) {
    for (let i = 0; i < FILLER_MAX && !pending.done && o.alive(); i++) {
      const f = fillers[Math.floor(Math.random() * fillers.length)];
      if (!f) return;
      o.say(f.text);
      if (!f.blob) return;                        // no audio: his line stays on screen
      if (await o.play(f.blob) === null) return;  // the browser refuses to play: stop trying
    }
  }

  /** Enruc says `text` (Matxa through the data API, cached there by text+voice). */
  async function speak(text) {
    try {
      const r = await fetch(`${o.api}/assistant/speak`, {
        method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ text, voice: o.voice() }) });
      if (!r.ok) throw new Error(r.status);
      return await o.play(await r.blob());
    } catch (e) { console.warn("ask: speak failed", e); return false; }
  }

  /**
   * One spoken question. `wav` is the finished sentence (ArrayBuffer, from mic.js's onAsk), `seg`
   * its segment number. Resolves when Enruc has finished answering; never throws.
   */
  async function ask(wav, seg) {
    const who = o.user();
    if (!who) return;                 // nobody logged in: there is no one to answer for
    o.state("thinking");
    o.mute(true);                     // his filler and his answer must not become a question
    const pending = { done: false };
    const fd = new FormData();
    fd.append("audio", new Blob([wav], { type: "audio/wav" }), `ask${seg}.wav`);
    fd.append("user", who);
    const veg = o.vegueria();
    if (veg) fd.append("vegueria", veg);
    const req = fetch(`${o.api}/assistant/listen`, { method: "POST", body: fd })
      .then(async r => {
        const j = await r.json();
        if (!r.ok) throw new Error(j.detail || r.status);
        return j;
      })
      .catch(e => ({ error: String(e) }))
      .finally(() => { pending.done = true; });
    const [j] = await Promise.all([req, fill(pending)]);
    try {
      if (!o.alive()) return;
      if (j.error) { o.say(""); o.state("error"); return; }
      if (j.transcript) o.caption(seg, j.transcript);
      if (j.message) {
        o.say(j.message);
        o.state("answering", j);       // j.action: he may have to look sad while he says it
        await speak(j.message);
      }
      if (o.alive()) o.action(j.action, j);
    } finally {
      o.mute(false);                  // always: a stuck mute is a dead mic
      if (o.alive()) o.state("idle");
    }
  }

  return { preload, ask, fillers: () => fillers };
}
