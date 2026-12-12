"""
Tests for the voice bench (voice/bench.py). No network and no microphone: the AINA calls are
monkeypatched and the "speech" is synthetic audio with a known answer (noise bursts loud enough
to pass the energy gate, digital silence to be refused by it).

    .venv/bin/python -m pytest voice/tests -q
"""
import json
import struct
import sys
import wave
from io import BytesIO
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "voice"))
sys.path.insert(0, str(ROOT / "api"))

import assistant as A           # noqa: E402
import bench as B               # noqa: E402

SEED = 0                        # synthetic audio only


def wav_bytes(samples: np.ndarray, rate: int = 16000) -> bytes:
    """float samples in -1..1 -> 16-bit mono WAV bytes (what the browser sends)."""
    pcm = np.clip(samples, -1, 1)
    pcm = (pcm * 32767).astype("<i2")
    buf = BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def speech_like(seconds: float = 1.5, rate: int = 16000) -> bytes:
    """
    Not words, but shaped like an utterance so the energy gate calls it voice: quiet room,
    then a loud burst, then quiet again. The gate needs frames both above -50 dBFS and 12 dB
    above the segment's own noise floor, so constant noise would be refused.
    """
    rng = np.random.default_rng(SEED)
    quiet = rng.normal(0, 0.0005, int(0.35 * rate))
    loud = rng.normal(0, 0.2, int(seconds * rate))
    return wav_bytes(np.concatenate([quiet, loud, quiet]), rate)


def silence(seconds: float = 1.0, rate: int = 16000) -> bytes:
    """Digital silence: the gate must refuse it (Whisper invents sentences on silence)."""
    return wav_bytes(np.zeros(int(seconds * rate)), rate)


@pytest.fixture
def stories(tmp_path: Path) -> Path:
    """A miniature data/cultura/stories tree: 2 vegueries, 2 themes."""
    d = tmp_path / "stories"
    for veg, tema, title, text in [
        ("penedes", "castellers", "Castells al Penedès", "Els Xicots de Vilafranca van fer un quatre de vuit."),
        ("penedes", "gegants", "Gegants de Vilafranca", "Els gegants ballen per la Festa Major."),
        ("alt-pirineu-i-aran", "folklore", "La llegenda del llac", "Diuen que al llac hi vivia un drac."),
    ]:
        f = d / veg / tema
        f.mkdir(parents=True, exist_ok=True)
        (f / "0.txt").write_text(f"{title}\n\n{text}\n", encoding="utf-8")
    return d


@pytest.fixture
def bench(tmp_path: Path, stories: Path, monkeypatch) -> B.Bench:
    """A bench over the fixture content, with every AINA call replaced by a fixed answer."""
    monkeypatch.setattr(A, "API_KEY", "test-key")          # has_key() -> True
    monkeypatch.setattr(A, "transcribe", lambda *a, **k: "Quins gegants hi ha a Vilafranca?")
    monkeypatch.setattr(A, "speak", lambda *a, **k: b"RIFF....fake wav")
    monkeypatch.setattr(A, "rerank", lambda q, texts: [(i, 0.9 - 0.1 * i) for i in range(len(texts))])
    monkeypatch.setattr(A, "answer", lambda q, hits: ("Els gegants de Vilafranca ballen per la Festa Major!", []))

    def fake_decide(text, vegueries):
        """CatDecide stand-in: always a confident `ask` about gegants, no vegueria."""
        one = lambda c: A.Answer(choice=c, confidence=0.95, probs={c: 0.95})
        return A.Decision(intent=one("ask"), data_kind=one("all"), problem=one("other"),
                          culture=one("Gegants"), vegueria=one("none"), source="catdecide",
                          latency_ms=1.0)

    monkeypatch.setattr(A, "decide", fake_decide)
    return B.Bench(name="test", runs=tmp_path / "runs", stories_dir=stories)


# --------------------------------------------------------------------------- #
# Content loading
# --------------------------------------------------------------------------- #
def test_load_docs_reads_title_text_culture_and_vegueria(stories: Path):
    docs = B.load_docs(stories)
    assert len(docs) == 3
    d = next(x for x in docs if x.culture_type == "Gegants")
    assert d.title == "Gegants de Vilafranca"
    assert "Festa Major" in d.text
    assert d.vegueria == "Penedès"
    assert {x.culture_type for x in docs} == {"Castellers", "Gegants", "Histories"}
    assert B.vegueria_list(docs) == ["Alt Pirineu i Aran", "Penedès"]


def test_load_docs_is_sorted_so_ties_break_the_same_way(stories: Path):
    ids = [d.id for d in B.load_docs(stories)]
    assert ids == sorted(ids)


# --------------------------------------------------------------------------- #
# Timing helpers
# --------------------------------------------------------------------------- #
def test_pct():
    assert B.pct([], 50) is None
    assert B.pct([5.0], 95) == 5.0
    assert B.pct([1, 2, 3, 4, 5], 50) == 3.0
    assert B.pct([1, 2, 3, 4, 5], 95) == 5.0


def test_clock_records_one_entry_per_stage():
    c = B.Clock()
    with c.stage("stt"):
        pass
    with c.stage("llm"):
        pass
    assert set(c.ms) == {"stt", "llm"}
    assert all(v >= 0 for v in c.ms.values())
    assert c.total_ms >= 0


# --------------------------------------------------------------------------- #
# The turn itself
# --------------------------------------------------------------------------- #
def test_audio_turn_times_every_stage_and_answers(bench: B.Bench):
    turn, audio = bench.turn_from_audio(speech_like())
    assert turn.rejected is None
    assert turn.transcript.startswith("Quins gegants")
    assert turn.action == "ask"
    assert "Festa Major" in turn.message
    assert set(turn.stages_ms) == {"gate", "stt", "decide", "retrieve", "llm", "tts"}
    assert turn.hits and "gegants" in turn.hits[0]
    assert audio == b"RIFF....fake wav"


def test_silence_is_refused_before_whisper_is_called(bench: B.Bench, monkeypatch):
    monkeypatch.setattr(A, "transcribe", lambda *a, **k: pytest.fail("Whisper must not be called"))
    turn, audio = bench.turn_from_audio(silence())
    assert turn.rejected == "too little voice"
    assert audio is None
    assert list(turn.stages_ms) == ["gate"]          # nothing after the gate ran


def test_hallucinated_transcript_is_dropped(bench: B.Bench, monkeypatch):
    bad = A.HALLUCINATIONS[0]
    monkeypatch.setattr(A, "transcribe", lambda *a, **k: bad)
    turn, audio = bench.turn_from_audio(speech_like())
    assert turn.rejected == "hallucination"
    assert turn.action == ""


def test_skipping_catdecide_costs_no_decide_stage(bench: B.Bench):
    turn, _ = bench.turn_from_text("Quins gegants hi ha a Vilafranca?", use_decide=False, use_tts=False)
    assert "decide" not in turn.stages_ms
    assert "tts" not in turn.stages_ms
    assert turn.action == "ask"
    assert turn.decision is None


def test_troubleshoot_answers_without_the_llm(bench: B.Bench, monkeypatch):
    def broken(text, vegueries):
        one = lambda c: A.Answer(choice=c, confidence=0.95, probs={c: 0.95})
        return A.Decision(intent=one("troubleshoot"), data_kind=one("all"), problem=one("sound"),
                          culture=one("none"), vegueria=one("none"), source="catdecide")

    monkeypatch.setattr(A, "decide", broken)
    monkeypatch.setattr(A, "answer", lambda *a: pytest.fail("no LLM for troubleshoot"))
    turn, _ = bench.turn_from_text("No se sent res", use_tts=False)
    assert turn.action == "troubleshoot"
    assert turn.message == A.TROUBLE_MESSAGES["sound"]
    assert "llm" not in turn.stages_ms


def test_tts_failure_degrades_the_turn_but_keeps_the_text(bench: B.Bench, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("matxa down")

    monkeypatch.setattr(A, "speak", boom)
    turn, audio = bench.turn_from_text("Quins gegants hi ha?")
    assert audio is None
    assert turn.message                              # the child still gets the text
    assert any("tts failed" in d for d in turn.degraded)


# --------------------------------------------------------------------------- #
# Logging and the summary
# --------------------------------------------------------------------------- #
def test_every_turn_is_logged_and_summarised(bench: B.Bench):
    bench.turn_from_audio(speech_like())
    bench.turn_from_audio(silence())
    lines = (bench.dir / "turns.jsonl").read_text(encoding="utf-8").strip().split("\n")
    assert len(lines) == 2
    assert json.loads(lines[0])["action"] == "ask"
    s = json.loads((bench.dir / "summary.json").read_text(encoding="utf-8"))
    assert s["turns"] == 2 and s["answered"] == 1
    assert s["rejected"] == {"too little voice": 1}
    assert s["stages_ms"]["stt"]["n"] == 1
    assert s["actions"] == {"ask": 1}
    assert json.loads((bench.dir / "config.json").read_text(encoding="utf-8"))["docs"] == 3


# --------------------------------------------------------------------------- #
# Enruc's filler line (said at once, while the models work)
# --------------------------------------------------------------------------- #
def test_fillers_are_synthesised_once_and_cached(bench, tmp_path, monkeypatch):
    """Every [thinking] line comes back with audio, and Matxa is called once per line, ever."""
    calls = []
    monkeypatch.setattr(B, "TTS_CACHE", tmp_path / "tts")
    monkeypatch.setattr(A, "speak", lambda text, **k: calls.append(text) or b"RIFFwav")
    first = B.fillers()
    assert [f["text"] for f in first] == B.E.THINKING_LINES
    assert all(f["audio_b64"] for f in first)
    assert len(calls) == len(B.E.THINKING_LINES)
    B.fillers()                                     # second time: straight off the disk
    assert len(calls) == len(B.E.THINKING_LINES)
    assert len(list((tmp_path / "tts").glob("say_*.wav"))) == len(B.E.THINKING_LINES)


def test_fillers_survive_matxa_being_down(bench, tmp_path, monkeypatch):
    """No audio is not an error: the page still has the text to show."""
    monkeypatch.setattr(B, "TTS_CACHE", tmp_path / "tts")

    def boom(*a, **k):
        raise RuntimeError("matxa down")

    monkeypatch.setattr(A, "speak", boom)
    out = B.fillers()
    assert [f["audio_b64"] for f in out] == [None] * len(out)
    assert all(f["text"] for f in out)


def test_the_filler_lines_are_short_enough_to_fill_a_wait():
    """They are played while the models work (~3 s): one sentence, no question to answer."""
    for line in B.E.THINKING_LINES:
        assert len(line) <= 45, line
        assert "{" not in line                      # no placeholder: nothing to fill in
        assert "?" not in line.rstrip("!.…") or line.count("?") <= 1


def test_the_page_preloads_them_and_reports_when_he_was_heard():
    """The bench page must preload /fillers and time the filler, or the measurement is missing."""
    page = B.PAGE.read_text(encoding="utf-8")
    assert "/fillers" in page and "startFilling" in page
    assert "to_filler_ms" in page and "→ farcit" in page


# --------------------------------------------------------------------------- #
# The server
# --------------------------------------------------------------------------- #
def test_endpoints(bench: B.Bench, tmp_path, monkeypatch):
    monkeypatch.setattr(B, "TTS_CACHE", tmp_path / "tts")
    client = TestClient(B.make_app(bench))
    assert client.get("/vegueries").json() == ["Alt Pirineu i Aran", "Penedès"]
    assert [f["text"] for f in client.get("/fillers").json()] == B.E.THINKING_LINES

    r = client.post("/turn", files={"audio": ("segment.wav", speech_like(), "audio/wav")},
                    data={"decide": "1", "tts": "1", "vegueria": ""})
    j = r.json()
    assert r.status_code == 200
    assert j["turn_id"] == 1 and j["action"] == "ask" and j["audio_b64"]
    assert j["stages_ms"]["stt"] >= 0

    r = client.post("/turn/text", json={"text": "Explica'm una llegenda", "decide": False, "tts": False})
    assert r.json()["action"] == "ask"

    assert client.post("/timing", json={"turn_id": 1, "to_filler_ms": 300, "to_text_ms": 1200,
                                       "to_audio_ms": 1900}).json() == {"ok": True}
    assert client.post("/timing", json={"turn_id": 99, "to_text_ms": 1}).status_code == 404

    s = client.get("/summary").json()
    assert s["client_ms"]["to_audio_ms"]["p50"] == 1900
    assert s["client_ms"]["to_filler_ms"]["p50"] == 300
    logged = [json.loads(l) for l in (bench.dir / "turns.jsonl").read_text(encoding="utf-8").strip().split("\n")]
    assert logged[0]["client_ms"]["to_text_ms"] == 1200     # the rewrite kept both turns
    assert len(logged) == 2


def test_empty_audio_is_a_400(bench: B.Bench):
    client = TestClient(B.make_app(bench))
    r = client.post("/turn", files={"audio": ("segment.wav", b"", "audio/wav")})
    assert r.status_code == 400
