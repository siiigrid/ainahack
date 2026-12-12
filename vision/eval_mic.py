"""
Evaluate live captions end to end on real (synthetic-voice) speech, without a phone:

    Matxa TTS sentences + pauses, mixed with background (quiet room / loud noise / babble)
      -> 48 kHz "mic" -> vision/client/mic.js Resampler + Segmenter (run in V8, mini-racer)
      -> WAV segments -> data API POST /assistant/transcribe (TestClient, real Whisper)

Measures per condition: segments found vs sentences spoken, word accuracy (1 - WER) of the
final captions, transcribe latency, segments refused by the server gate, invented text.

Writes vision/runs/<YYYYMMDD-HHMM>_mic_eval/{config.json, results.jsonl, summary.json}.
TTS audio is cached in vision/data/mic_eval/ (git-ignored). Needs api/.env and MongoDB
(main.app startup). Usage (from vision/):  ../.venv/bin/python eval_mic.py
"""
import io
import json
import re
import sys
import time
import unicodedata
import wave
from datetime import datetime
from pathlib import Path

import numpy as np
from py_mini_racer import MiniRacer

SEED = 0   # background noise generation and babble offsets
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "api"))
import assistant  # noqa: E402

SR_DEV = 48000           # simulated phone mic rate
SPEECH_DB = -20          # speech RMS, dBFS (phone ~20-30 cm from a child's mouth, after AGC)
PAUSE_S = 1.2            # silence between sentences (> END_MS: each should be its own segment)
SENTENCES = [
    "Vull veure els castellers de color lila.",
    "Explica'm una història d'una dona valenta.",
    "On són els gegants de Solsona?",
    "La càmera no funciona.",
]
BABBLE = [               # other people talking in the venue (different voices)
    "Avui fa molt bon temps i anirem a passejar per la platja.",
    "Has vist on he deixat les claus del cotxe aquest matí?",
    "A la tarda tenim reunió amb els altres equips del projecte.",
]
CONDITIONS = {           # name -> (white noise dBFS, babble dBFS or None)
    "quiet_room": (-55, None),
    "loud_noise": (-38, None),
    "babble_-32": (-50, -32),
    "babble_-26": (-50, -26),
}
CACHE = HERE / "data" / "mic_eval"


def tts(text: str, voice: str) -> np.ndarray:
    """Matxa TTS -> float samples at SR_DEV, cached on disk."""
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / f"{voice}_{abs(hash(text)) % 10**10}.wav"
    if not f.exists():
        f.write_bytes(assistant.speak(text, voice))
    with wave.open(str(f)) as w:
        sr, x = w.getframerate(), np.frombuffer(w.readframes(w.getnframes()), "<i2")
    x = x.astype(np.float64) / 32768
    t_out = np.arange(int(len(x) * SR_DEV / sr)) / SR_DEV
    return np.interp(t_out, np.arange(len(x)) / sr, x)


def at_db(x, db):
    """Scale to RMS = db dBFS (RMS over non-silent samples)."""
    act = x[np.abs(x) > 1e-3]
    return x / np.sqrt(np.mean(act ** 2)) * 10 ** (db / 20)


def norm_words(s):
    """Lowercase, no accents/punctuation, as a word list."""
    s = unicodedata.normalize("NFKD", s.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9' ]+", " ", s).replace("'", " ").split()


def wer(ref, hyp):
    """Word error rate (Levenshtein on words)."""
    r, h = norm_words(ref), norm_words(hyp)
    d = np.arange(len(h) + 1)
    for i, rw in enumerate(r, 1):
        prev, d[0] = d.copy(), i
        for j, hw in enumerate(h, 1):
            d[j] = min(prev[j] + 1, d[j - 1] + 1, prev[j - 1] + (rw != hw))
    return d[len(h)] / max(1, len(r))


def load_js():
    """V8 with mic.js (exports stripped) and a helper that runs the mic chain like LiveMic."""
    ctx = MiniRacer()
    ctx.eval(re.sub(r"^export ", "", (HERE / "client" / "mic.js").read_text(encoding="utf-8"), flags=re.M))
    ctx.eval("""
    function runMic(samples, inRate) {
      const out = [], res = new Resampler(inRate);
      let fed = 0;
      const segr = new Segmenter(s => out.push({seg: s.seg, final: s.final, dropped: !!s.dropped,
        voicedMs: s.voicedMs, at: fed / 16000,
        wav: s.audio ? Array.from(new Uint8Array(encodeWav(s.audio))) : null}));
      const x = Float32Array.from(samples);
      for (let i = 0; i < x.length; i += 4096) { const y = res.push(x.subarray(i, i + 4096)); fed += y.length; segr.push(y); }
      segr.flush();
      return JSON.stringify(out);
    }""")
    return ctx


def main():
    """Build each condition, segment it, transcribe the segments, score, write the run folder."""
    import main as api   # data API (needs MongoDB for its startup)
    from fastapi.testclient import TestClient

    rng = np.random.default_rng(SEED)
    run = HERE / "runs" / f"{datetime.now().strftime('%Y%m%d-%H%M')}_mic_eval"
    run.mkdir(parents=True, exist_ok=True)
    js = load_js()
    speech = [at_db(tts(s, "4"), SPEECH_DB) for s in SENTENCES]
    babble_src = np.concatenate([at_db(tts(s, v), 0) for s, v in zip(BABBLE, ["1", "6", "2"])])
    (run / "config.json").write_text(json.dumps({
        "sentences": SENTENCES, "conditions": CONDITIONS, "speech_db": SPEECH_DB, "pause_s": PAUSE_S,
        "seed": SEED, "server_gate": {"min_voiced_ms": assistant.MIN_VOICED_MS, "abs_db": assistant.VOICE_ABS_DB,
                                      "rel_db": assistant.VOICE_REL_DB}}, ensure_ascii=False, indent=1))

    rows, summary = [], {}
    with TestClient(api.app) as c:
        for cond, (noise_db, babble_db) in CONDITIONS.items():
            parts = [np.zeros(int(1.0 * SR_DEV))]
            for x in speech:
                parts += [x, np.zeros(int(PAUSE_S * SR_DEV))]
            sig = np.concatenate(parts)
            sig = sig + 10 ** (noise_db / 20) * rng.standard_normal(len(sig))
            if babble_db is not None:   # continuous chatter under everything
                reps = int(np.ceil(len(sig) / len(babble_src))) + 1
                b = np.tile(babble_src, reps)
                off = int(rng.integers(0, len(babble_src)))
                sig = sig + b[off:off + len(sig)] * 10 ** (babble_db / 20)
            ev = json.loads(js.call("runMic", [float(v) for v in sig], SR_DEV, timeout=600000))
            finals = [e for e in ev if e["final"] and not e["dropped"]]
            texts, lat, refused = [], [], 0
            for e in finals:
                t0 = time.perf_counter()
                r = c.post("/assistant/transcribe", files={"audio": ("s.wav", bytes(e["wav"]), "audio/wav")},
                           data={"seq": str(e["seg"]), "final": "true"})
                lat.append(1000 * (time.perf_counter() - t0))
                j = r.json()
                refused += bool(j.get("rejected"))
                texts.append(j.get("text", ""))
                rows.append({"cond": cond, "seg": e["seg"], "end_s": round(e["at"], 2), "voiced_ms": e["voicedMs"],
                             "text": j.get("text"), "rejected": j.get("rejected"), "stats": j.get("stats"),
                             "ms": round(lat[-1])})
            hyp = " ".join(t for t in texts if t)
            w = wer(" ".join(SENTENCES), hyp)
            summary[cond] = {"sentences": len(SENTENCES), "segments": len(finals),
                             "dropped": sum(e["final"] and e["dropped"] for e in ev),
                             "interims": sum(not e["final"] for e in ev), "refused_by_server": refused,
                             "word_acc": round(1 - w, 3),
                             "transcribe_ms_p50": round(float(np.median(lat))) if lat else None,
                             "transcribe_ms_max": round(max(lat)) if lat else None}
            print(f"\n== {cond}: {len(finals)} segments for {len(SENTENCES)} sentences, word acc {1 - w:.2f}")
            for t in texts:
                print("   ", repr(t))
    with (run / "results.jsonl").open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    (run / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    print("\n" + json.dumps(summary, indent=1))
    print(f"run folder: {run}")


if __name__ == "__main__":
    main()
