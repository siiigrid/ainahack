"""
Standalone bench for the child's voice loop: speech -> text -> answer (-> voice).

It exists to measure, in isolation from the app and the camera, how long each stage of one
spoken turn takes and where the time actually goes:

    browser mic (vision/client/mic.js VAD, the real one)
      -> 16 kHz WAV segment -> POST /turn
           gate      api/assistant.speech_stats  (is this speech at all?)
           stt       Whisper large v3 ca         (AINA)
           decide    CatDecide-1                 (AINA, skippable from the page)
           retrieve  rerank over the story texts (AINA)
           llm       ALIA-40B answer             (AINA)
           tts       Matxa                       (AINA, skippable from the page)
      -> JSON {transcript, action, message, stages_ms} (+ WAV) shown with a live latency table

Nothing here touches the vision pipeline, Mongo or the phone page: it imports api/assistant.py
(which is Mongo-free) and reads the story texts straight from data/cultura/stories/. So it can
be run, broken and tuned while the rest of the team works.

Every run writes voice/runs/<YYYYMMDD-HHMM>_voicebench/{config.json, turns.jsonl, summary.json}.
Deterministic: no randomness in the bench itself (SEED is declared for the synthetic test audio
used by the tests), so two runs differ only in network time.

Usage (from voice/, with api/.env holding AINA_BASE_URL and AINA_API_KEY):

    ../.venv/bin/python bench.py                  # serve the page on http://localhost:8100
    ../.venv/bin/python bench.py --text "Quins gegants hi ha a Solsona?"   # no mic: text path
    ../.venv/bin/python bench.py --text "..." --repeat 5 --no-tts
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import statistics
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

SEED = 0                      # only used by the tests' synthetic audio; nothing here is random

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "api"))
import assistant as A         # noqa: E402  (needs the path above)
import enruc as E             # noqa: E402  (his lines only: enruc.py needs no database)

STORIES_DIR = ROOT / "data" / "cultura" / "stories"
TTS_CACHE = HERE / "data" / "tts_cache"      # git-ignored; the filler lines live here
MIC_JS = ROOT / "vision" / "client" / "mic.js"
PAGE = HERE / "bench.html"
RUNS = HERE / "runs"

# Folder name under data/cultura/stories/<vegueria>/ -> culture_type as stored in Mongo
# (api/main.py CultureType). The bench answers from the same texts the app ingests.
CULTURE_BY_DIR = {"castellers": "Castellers", "gegants": "Gegants", "folklore": "Histories"}

# Stages timed for every turn, in pipeline order. A stage that did not run is absent (not 0),
# so the percentiles never mix "skipped" with "fast".
STAGES = ["gate", "stt", "decide", "retrieve", "llm", "tts"]

# What the bench says for actions that need the database it deliberately does not have.
NO_DB_MESSAGE = "Aquí tens les teves fotos i vegueries! (el bench no té base de dades)"


# --------------------------------------------------------------------------- #
# Filler: what Enruc says the instant the child stops talking
#
# The models need ~3 s for a spoken turn (PROJECT.md §6.1) and most of that cannot be removed.
# A child facing silence thinks it is broken, so Enruc says a short line at once. It is one of
# api/enruc_lines.txt's [thinking] lines, synthesised ONCE and kept on disk, and the page
# preloads them all before anyone talks: at the moment it is needed it costs nothing.
# --------------------------------------------------------------------------- #
def speak_cached(text: str, voice: str = A.DEFAULT_VOICE) -> bytes:
    """Matxa WAV for a fixed line, from disk or synthesised once (same idea as api/main.py)."""
    TTS_CACHE.mkdir(parents=True, exist_ok=True)
    f = TTS_CACHE / f"say_{hashlib.sha1(f'{voice}|{text}'.encode()).hexdigest()}.wav"
    if not f.exists():
        wav = A.speak(text, voice=voice)
        tmp = f.with_suffix(".tmp")
        tmp.write_bytes(wav)
        tmp.replace(f)                        # atomic: a half-written WAV would never play
    return f.read_bytes()


def fillers() -> list[dict]:
    """Every [thinking] line with its audio, or without it when there is no key (mock mode)."""
    out = []
    for text in E.THINKING_LINES:
        try:
            audio = base64.b64encode(speak_cached(text)).decode() if A.has_key() else None
        except Exception as e:                # Matxa down: the page shows the text instead
            audio = None
            print(f"filler TTS failed for {text!r}: {e!r}")
        out.append({"text": text, "audio_b64": audio})
    return out


# --------------------------------------------------------------------------- #
# Content: the same story texts the app serves, read from disk (no Mongo)
# --------------------------------------------------------------------------- #
def vegueria_name(slug: str) -> str:
    """Folder slug -> the vegueria name used in events and in CatDecide's options."""
    fixed = {"alt-pirineu-i-aran": "Alt Pirineu i Aran", "camp-de-tarragona": "Camp de Tarragona",
             "catalunya-central": "Comarques Centrals", "comarques-gironines": "Comarques Gironines",
             "terres-de-l-ebre": "Terres de l'Ebre", "penedes": "Penedès", "ponent": "Ponent",
             "barcelona": "Barcelona"}
    return fixed.get(slug, slug.replace("-", " ").capitalize())


def load_docs(stories_dir: Path = STORIES_DIR) -> list[A.Doc]:
    """
    Every story in data/cultura/stories/<vegueria>/<tema>/<n>.txt as a retrievable Doc.
    File format (api/ingest_stories.py): title, blank line, text.
    Sorted by path so retrieval ties break the same way on every run.
    """
    docs: list[A.Doc] = []
    for f in sorted(stories_dir.glob("*/*/*.txt")):
        tema, veg = f.parent.name, f.parent.parent.name
        parts = f.read_text(encoding="utf-8").strip().split("\n\n", 1)
        title = parts[0].strip()
        text = (parts[1] if len(parts) > 1 else "").strip()
        docs.append(A.Doc(kind="story", id=f"{veg}/{tema}/{f.stem}", title=title, text=text,
                          culture_type=CULTURE_BY_DIR.get(tema), vegueria=vegueria_name(veg)))
    return docs


def vegueria_list(docs: list[A.Doc]) -> list[str]:
    """Vegueria names offered to CatDecide as options (only those we have content for)."""
    return sorted({d.vegueria for d in docs if d.vegueria})


# --------------------------------------------------------------------------- #
# Timing
# --------------------------------------------------------------------------- #
class Clock:
    """Wall-clock stopwatch per stage: `with clock("stt"): ...` records milliseconds."""

    def __init__(self) -> None:
        self.ms: dict[str, float] = {}
        self._t0 = time.perf_counter()

    def stage(self, name: str):
        clock = self

        class _Ctx:
            def __enter__(self):
                self.t = time.perf_counter()
                return self

            def __exit__(self, *exc):
                clock.ms[name] = round((time.perf_counter() - self.t) * 1000, 1)
                return False

        return _Ctx()

    @property
    def total_ms(self) -> float:
        """Everything the server spent on this turn, including JSON and file handling."""
        return round((time.perf_counter() - self._t0) * 1000, 1)


def pct(xs: list[float], p: float) -> Optional[float]:
    """p-th percentile (0..100) of a small sample, nearest-rank. None for an empty sample."""
    if not xs:
        return None
    s = sorted(xs)
    i = min(len(s) - 1, max(0, round(p / 100 * (len(s) - 1))))
    return round(s[i], 1)


# --------------------------------------------------------------------------- #
# One turn of the loop
# --------------------------------------------------------------------------- #
@dataclass
class Turn:
    """Everything measured and decided for one utterance (one line of turns.jsonl)."""
    turn_id: int
    t: str
    source: str                       # "audio" | "text"
    transcript: str = ""
    action: str = ""
    message: str = ""
    stages_ms: dict[str, float] = field(default_factory=dict)
    total_ms: float = 0.0
    client_ms: dict[str, float] = field(default_factory=dict)   # filled later by POST /timing
    audio_bytes: int = 0
    wav_ms: Optional[float] = None    # length of the speech segment
    voiced_ms: Optional[float] = None
    rejected: Optional[str] = None
    decision: Optional[dict] = None
    hits: list[str] = field(default_factory=list)
    degraded: list[str] = field(default_factory=list)
    opts: dict = field(default_factory=dict)


class Bench:
    """Holds the loaded content, the run directory and the turns measured so far."""

    def __init__(self, name: str = "voicebench", runs: Path = RUNS,
                 stories_dir: Path = STORIES_DIR) -> None:
        self.docs = load_docs(stories_dir)
        self.vegueries = vegueria_list(self.docs)
        self.dir = runs / f"{datetime.now():%Y%m%d-%H%M}_{name}"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.turns: list[Turn] = []
        (self.dir / "config.json").write_text(json.dumps({
            "started": datetime.now().isoformat(timespec="seconds"),
            "base_url": A.BASE_URL, "has_key": A.has_key(),
            "models": {"stt": A.MODEL_STT, "decide": A.MODEL_DECIDE, "rerank": A.MODEL_RERANK,
                       "llm": A.MODEL_LLM, "tts": A.MODEL_TTS},
            "docs": len(self.docs), "vegueries": self.vegueries,
            "policy": {"min_conf": A.MIN_CONF, "min_conf_agree": A.MIN_CONF_AGREE,
                       "min_rel": A.MIN_REL, "top_k": A.TOP_K},
            "seed": SEED,
        }, ensure_ascii=False, indent=2), encoding="utf-8")

    # -- the pipeline ------------------------------------------------------- #
    def answer_text(self, text: str, clock: Clock, turn: Turn, *,
                    use_decide: bool = True, vegueria: Optional[str] = None) -> None:
        """
        text -> action + Catalan message, timing `decide`, `retrieve` and `llm` separately.
        With use_decide=False the routing call is skipped and the text is treated as a question:
        that is the cheapest possible path, and the point of comparison for CatDecide's cost.
        """
        if use_decide:
            with clock.stage("decide"):
                d = A.decide(text, self.vegueries)
            action = A.route(d)
            turn.decision = d.as_dict()
            if d.error:
                turn.degraded.append(d.error)
            culture = A.sub(d.culture)
            veg = vegueria or A.sub(d.vegueria)
        else:
            action, culture, veg = "ask", None, vegueria

        if action == "ask":
            with clock.stage("retrieve"):
                hits, notes = A.retrieve(text, self.docs, culture=culture, vegueria=veg)
            turn.hits = [f"{d.id} ({s:.2f})" for d, s in hits]
            turn.degraded += notes
            with clock.stage("llm"):
                msg, notes = A.answer(text, hits)
            turn.degraded += notes
        elif action == "add_image":
            msg = A.ADD_IMAGE_MESSAGE
        elif action == "show_data":
            msg = NO_DB_MESSAGE
        elif action == "troubleshoot":
            problem = (turn.decision or {}).get("problem", {}).get("choice", "other")
            msg = A.TROUBLE_MESSAGES.get(problem, A.TROUBLE_MESSAGES["other"])
        else:
            action, msg = "clarify", A.CLARIFY_MESSAGE
        turn.action, turn.message = action, msg

    def turn_from_audio(self, wav: bytes, *, use_decide: bool = True, use_tts: bool = True,
                        vegueria: Optional[str] = None) -> tuple[Turn, Optional[bytes]]:
        """
        Full spoken turn: gate -> Whisper -> answer -> Matxa. Returns (turn, tts wav or None).
        The gate (api/assistant.speech_stats) is the same one the phone captions use: Whisper
        invents sentences on silence, so a segment with too little voice is refused here and
        costs nothing.
        """
        clock = Clock()
        turn = Turn(turn_id=len(self.turns) + 1, t=datetime.now().isoformat(timespec="milliseconds"),
                    source="audio", audio_bytes=len(wav),
                    opts={"decide": use_decide, "tts": use_tts, "vegueria": vegueria})
        with clock.stage("gate"):
            stats = A.speech_stats(wav)
        if stats:
            turn.wav_ms, turn.voiced_ms = stats.get("ms"), stats.get("voiced_ms")
        if stats is None:
            turn.rejected = "not a wav"
        elif stats["voiced_ms"] < A.MIN_VOICED_MS:
            turn.rejected = "too little voice"
        if turn.rejected:
            turn.stages_ms, turn.total_ms = clock.ms, clock.total_ms
            return self.log(turn), None

        with clock.stage("stt"):
            try:
                turn.transcript = A.transcribe(wav, filename="segment.wav", content_type="audio/wav")
            except Exception as e:
                turn.rejected = f"stt failed: {e!r}"[:200]
                turn.stages_ms, turn.total_ms = clock.ms, clock.total_ms
                return self.log(turn), None
        if not turn.transcript or A.is_hallucination(turn.transcript):
            turn.rejected = "hallucination" if turn.transcript else "empty transcript"
            turn.stages_ms, turn.total_ms = clock.ms, clock.total_ms
            return self.log(turn), None

        self.answer_text(turn.transcript, clock, turn, use_decide=use_decide, vegueria=vegueria)
        out = self.speak(turn, clock) if use_tts else None
        turn.stages_ms, turn.total_ms = clock.ms, clock.total_ms
        return self.log(turn), out

    def turn_from_text(self, text: str, *, use_decide: bool = True, use_tts: bool = True,
                       vegueria: Optional[str] = None) -> tuple[Turn, Optional[bytes]]:
        """Same turn without the microphone: isolates the text stages from Whisper."""
        clock = Clock()
        turn = Turn(turn_id=len(self.turns) + 1, t=datetime.now().isoformat(timespec="milliseconds"),
                    source="text", transcript=text,
                    opts={"decide": use_decide, "tts": use_tts, "vegueria": vegueria})
        self.answer_text(text, clock, turn, use_decide=use_decide, vegueria=vegueria)
        out = self.speak(turn, clock) if use_tts else None
        turn.stages_ms, turn.total_ms = clock.ms, clock.total_ms
        return self.log(turn), out

    def speak(self, turn: Turn, clock: Clock) -> Optional[bytes]:
        """Matxa on the answer. A TTS failure is a degraded turn, not a failed one."""
        with clock.stage("tts"):
            try:
                return A.speak(turn.message)
            except Exception as e:
                turn.degraded.append(f"tts failed: {e!r}"[:200])
                return None

    # -- logging ------------------------------------------------------------ #
    def log(self, turn: Turn) -> Turn:
        """Append the turn to turns.jsonl and rewrite summary.json (a run is a handful of turns)."""
        self.turns.append(turn)
        with (self.dir / "turns.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(turn.__dict__, ensure_ascii=False) + "\n")
        (self.dir / "summary.json").write_text(
            json.dumps(self.summary(), ensure_ascii=False, indent=2), encoding="utf-8")
        return turn

    def summary(self) -> dict:
        """Per-stage p50/p95 over the turns that ran that stage, plus the overall numbers."""
        ok = [t for t in self.turns if not t.rejected]
        stages = {}
        for s in STAGES:
            xs = [t.stages_ms[s] for t in ok if s in t.stages_ms]
            if xs:
                stages[s] = {"n": len(xs), "p50": pct(xs, 50), "p95": pct(xs, 95),
                             "max": round(max(xs), 1), "mean": round(statistics.fmean(xs), 1)}
        totals = [t.total_ms for t in ok]
        client = {}
        for k in ("to_filler_ms", "to_text_ms", "to_audio_ms", "upload_ms"):
            xs = [t.client_ms[k] for t in self.turns if k in t.client_ms]
            if xs:
                client[k] = {"n": len(xs), "p50": pct(xs, 50), "p95": pct(xs, 95)}
        return {
            "turns": len(self.turns), "answered": len(ok),
            "rejected": {r: sum(1 for t in self.turns if t.rejected == r)
                         for r in sorted({t.rejected for t in self.turns if t.rejected})},
            "server_total_ms": {"p50": pct(totals, 50), "p95": pct(totals, 95)} if totals else {},
            "stages_ms": stages, "client_ms": client,
            "actions": {a: sum(1 for t in ok if t.action == a) for a in {t.action for t in ok}},
        }


def turn_json(turn: Turn, audio: Optional[bytes]) -> dict:
    """What the page gets: the turn plus the answer's WAV inline (base64, small enough)."""
    d = dict(turn.__dict__)
    d.pop("client_ms", None)
    d["audio_b64"] = base64.b64encode(audio).decode() if audio else None
    d["has_key"] = A.has_key()
    return d


# --------------------------------------------------------------------------- #
# Server
# --------------------------------------------------------------------------- #
class TextTurn(BaseModel):
    """Body of POST /turn/text."""
    text: str
    decide: bool = True
    tts: bool = True
    vegueria: Optional[str] = None


class Timing(BaseModel):
    """Body of POST /timing: what the browser measured for a turn it already got back."""
    turn_id: int
    upload_ms: Optional[float] = None    # segment end -> response received
    to_filler_ms: Optional[float] = None # segment end -> Enruc's filler line is heard
    to_text_ms: Optional[float] = None   # segment end -> transcript on screen
    to_audio_ms: Optional[float] = None  # segment end -> the answer starts playing


def make_app(bench: Bench) -> FastAPI:
    """The bench's own tiny server: the page, the real mic.js, one turn endpoint, the summary."""
    app = FastAPI(title="Enruca't voice bench")

    @app.get("/")
    def page():
        return FileResponse(PAGE, media_type="text/html")

    @app.get("/mic.js")
    def mic_js():
        """The phone's real VAD module, so the bench segments speech exactly like the app."""
        return FileResponse(MIC_JS, media_type="text/javascript")

    @app.get("/fillers")
    def filler_lines():
        """Enruc's filler lines with their audio, for the page to preload before anyone talks."""
        return JSONResponse(fillers())

    @app.get("/vegueries")
    def vegueries():
        """Names the page offers in its selector (only vegueries we have stories for)."""
        return JSONResponse(bench.vegueries)

    @app.get("/summary")
    def summary():
        return JSONResponse({"run": str(bench.dir), **bench.summary()})

    @app.post("/turn")
    async def turn(audio: UploadFile, decide: str = Form("1"), tts: str = Form("1"),
                   vegueria: str = Form("")):
        wav = await audio.read()
        if not wav:
            raise HTTPException(400, "empty audio")
        t, out = bench.turn_from_audio(wav, use_decide=decide == "1", use_tts=tts == "1",
                                      vegueria=vegueria or None)
        return JSONResponse(turn_json(t, out))

    @app.post("/turn/text")
    def turn_text(body: TextTurn):
        t, out = bench.turn_from_text(body.text, use_decide=body.decide, use_tts=body.tts,
                                      vegueria=body.vegueria)
        return JSONResponse(turn_json(t, out))

    @app.post("/timing")
    def timing(body: Timing):
        """The browser's side of the clock, merged into the turn it belongs to."""
        for t in bench.turns:
            if t.turn_id == body.turn_id:
                t.client_ms.update({k: v for k, v in body.model_dump().items()
                                    if k != "turn_id" and v is not None})
                # Rewrite the whole jsonl: turns are few and the file must stay the truth.
                with (bench.dir / "turns.jsonl").open("w", encoding="utf-8") as f:
                    for x in bench.turns:
                        f.write(json.dumps(x.__dict__, ensure_ascii=False) + "\n")
                (bench.dir / "summary.json").write_text(
                    json.dumps(bench.summary(), ensure_ascii=False, indent=2), encoding="utf-8")
                return {"ok": True}
        raise HTTPException(404, "unknown turn")

    return app


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def print_summary(bench: Bench) -> None:
    """Human-readable version of summary.json, for the terminal."""
    s = bench.summary()
    print(f"\nrun {bench.dir}  turns={s['turns']} answered={s['answered']}")
    if s["rejected"]:
        print("rejected:", s["rejected"])
    for name, v in s["stages_ms"].items():
        print(f"  {name:9s} n={v['n']:3d}  p50 {v['p50']:7.1f} ms   p95 {v['p95']:7.1f} ms   max {v['max']:7.1f} ms")
    if s["server_total_ms"]:
        print(f"  {'TOTAL':9s}        p50 {s['server_total_ms']['p50']:7.1f} ms   "
              f"p95 {s['server_total_ms']['p95']:7.1f} ms")


def main(argv: Optional[list[str]] = None) -> None:
    """Serve the bench page, or run the text path N times from the terminal."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=8100)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--text", help="run this utterance through the text path instead of serving")
    ap.add_argument("--repeat", type=int, default=1, help="with --text: how many times")
    ap.add_argument("--no-decide", action="store_true", help="skip CatDecide (treat as a question)")
    ap.add_argument("--no-tts", action="store_true", help="skip Matxa")
    ap.add_argument("--name", default="voicebench", help="run directory suffix")
    args = ap.parse_args(argv)

    A.load_env_file()
    bench = Bench(name=args.name)
    print(f"docs={len(bench.docs)} vegueries={len(bench.vegueries)} key={'yes' if A.has_key() else 'NO (mock mode)'}")
    if args.text:
        for _ in range(args.repeat):
            t, _out = bench.turn_from_text(args.text, use_decide=not args.no_decide,
                                           use_tts=not args.no_tts)
            print(f"[{t.turn_id}] {t.action}: {t.message[:120]}")
            print("     ", t.stages_ms, "total", t.total_ms, "ms")
        print_summary(bench)
        return
    import uvicorn
    print(f"bench page: http://localhost:{args.port}/   (logs in {bench.dir})")
    try:
        uvicorn.run(make_app(bench), host=args.host, port=args.port, log_level="warning")
    finally:
        print_summary(bench)


if __name__ == "__main__":
    main()
