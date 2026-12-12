"""
Where the time goes when a child asks a question, and which shortcuts are worth taking.

The question path is the slow one: "vull una història dels gegants de Solsona" has to be
routed, matched against our stories and answered. Today (api/assistant.py) that is three AINA
calls in a row — CatDecide, rerank, ALIA — plus Matxa afterwards. This script measures the same
set of child questions through several variants of that path, on the real AINA server, and
prints them side by side so the app can adopt the fast one knowingly.

Variants (all answer from the same story texts, none invents content):

    full            today's app: CatDecide (5 questions) -> rerank -> ALIA
    map_veg         same, but the vegueria comes from the map (the figurine is on it), not the model
    decide_intent   CatDecide asked only "what does the user want?" + culture (2 questions)
    local           no CatDecide at all: local keyword router (only when it is sure) -> rerank -> ALIA
    local_norerank  local router + filtered keyword retrieval (no rerank call)
    local_short     local_norerank + ALIA with a tight answer budget and one document
    stream          local_norerank + streaming ALIA: measures time to the FIRST SENTENCE,
                    which is when Matxa can start talking
    shadow          local router answers; CatDecide runs in a thread only to audit the route
                    (so safety is kept without paying for it on the critical path)

Per variant: p50/p95 of the time to the answer text, per-stage p50, and whether the action was
the expected one for every utterance (a fast path that misroutes is not a win).

Writes voice/runs/<YYYYMMDD-HHMM>_ask/{config.json, results.jsonl, summary.json}.
Deterministic: fixed case list and fixed order (SEED only documents that nothing is sampled).

Usage (from voice/, with api/.env):   ../.venv/bin/python bench_ask.py [--repeat 2] [--only local,stream]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "api"))
import assistant as A        # noqa: E402

import bench as B            # noqa: E402  (shares the content loader and the percentiles)

SEED = 0                     # nothing is sampled; the case list and its order are fixed

# (utterance, expected action, vegueria the figurine is on or None)
# Written the way a 6-12 year old asks for a story or for more about the figurines, in Catalan
# (a couple in Spanish), plus the non-questions the router must NOT send down the ask path.
CASES: list[tuple[str, str, Optional[str]]] = [
    ("Vull una història dels gegants de Solsona", "ask", "Comarques Centrals"),
    ("Explica'm més sobre els gegants de Vilafranca", "ask", "Penedès"),
    ("Qui són els castellers de Valls?", "ask", "Camp de Tarragona"),
    ("Vull un conte del Pirineu", "ask", "Alt Pirineu i Aran"),
    ("Explica'm una llegenda d'aquí", "ask", "Alt Pirineu i Aran"),
    ("Què fan els castellers?", "ask", "Camp de Tarragona"),
    ("Parla'm dels gegants d'aquesta terra", "ask", "Comarques Gironines"),
    ("Hi ha dracs a Catalunya?", "ask", "Alt Pirineu i Aran"),
    ("Explícame un cuento de gigantes", "ask", "Penedès"),
    ("Vull saber coses dels castells de l'Ebre", "ask", "Terres de l'Ebre"),
    ("La càmera no funciona", "troubleshoot", "Penedès"),
    ("Vull afegir una foto", "add_image", "Penedès"),
    ("Ensenya'm les meves fotos", "show_data", "Penedès"),
]

# Answer budget for the "short" and streaming variants. The long answers measured on the full
# path (up to 3.8 s) were ALIA telling a tale of its own; a tight budget is both faster and
# safer. 160 tokens is ~3 Catalan sentences.
SHORT_MAX_TOKENS = 160


# --------------------------------------------------------------------------- #
# Pieces the variants are built from
# --------------------------------------------------------------------------- #
# Content words that can only mean "the child wants to hear about our content". No problem /
# photo / my-data word may appear in the utterance (those are checked first), so this is a
# high-precision rule: when it does not fire we fall back to CatDecide instead of guessing.
LOCAL_ASK = re.compile(
    r"\b(casteller\w*|castell\w*|gegant\w*|gigante\w*|capgros\w*|histori\w*|historia\w*|"
    r"llegend\w*|leyend\w*|conte\w*|cuento\w*|drac\w*|dragon\w*|explica\w*|explicame|"
    r"conta\w*|cuenta\w*|parla\w*|tradici\w*|festa\w*)")


def local_route(text: str) -> tuple[Optional[str], Optional[str]]:
    """
    Decide the action here, with no model call, and only when it is unambiguous.
    Returns (action, culture_type) or (None, None) = "ask CatDecide, I'm not sure".

    Order matters: a problem or a photo request wins over a content word, so "no es veuen les
    fotos dels gegants" is never answered as a question about gegants.
    """
    t = A.norm(text)
    if re.search(A.KW_PROBLEM, t):
        return "troubleshoot", None
    if re.search(A.KW_ADD, t):
        return "add_image", None
    if re.search(A.KW_SHOW, t):
        return "show_data", None
    if LOCAL_ASK.search(t):
        culture = None
        for k, pat in A.KW_SUB["culture"].items():
            if re.search(pat, t):
                culture = k
                break
        return "ask", culture
    return None, None


def decide_subset(text: str, vegueries: list[str], names: tuple[str, ...]) -> A.Decision:
    """
    CatDecide asked only the questions in `names` (e.g. intent + culture). The unasked ones come
    back as the keyword rules' answer, so the Decision shape is unchanged. Tests how much of
    CatDecide's half second is the number of questions in the prompt.
    """
    allq = {name: (name, q, opts) for name, q, opts in A.question_set(vegueries)}
    qs = [allq[n] for n in names]
    t0 = time.perf_counter()
    r = A.client().post("/chat/completions", json={
        "model": A.MODEL_DECIDE, "messages": [{"role": "user", "content": A.build_prompt(text, qs)}]})
    r.raise_for_status()
    ms = 1000 * (time.perf_counter() - t0)
    sections = A.parse_catdecide(r.json()["choices"][0]["message"]["content"])
    if len(sections) != len(qs):
        raise ValueError(f"CatDecide returned {len(sections)} sections, expected {len(qs)}")
    d = A.decide_keywords(text, vegueries)       # fills the questions we did not ask
    for (name, _, opts), sec in zip(qs, sections):
        setattr(d, name, A.to_answer(sec, opts))
    d.source, d.latency_ms, d.kw_intent = "catdecide", ms, d.intent.choice
    return d


def retrieve_local(query: str, docs: list[A.Doc], culture: Optional[str],
                   vegueria: Optional[str]) -> list[tuple[A.Doc, float]]:
    """
    Retrieval with no network call: filter by vegueria (known from the map) and culture type
    (known from the figurine or the question's own words), then keyword overlap.

    Why this can be enough: after both filters the pool is 1-5 stories, and rerank's job is to
    order a long list. Keeping everything that is left costs ALIA a few hundred extra tokens
    and saves a whole round trip. When a filter leaves nothing we fall back to the wider pool,
    exactly like api/assistant.retrieve.
    """
    pool = docs
    if culture:
        pool = [d for d in pool if d.culture_type == culture] or pool
    if vegueria:
        pool = [d for d in pool if d.vegueria == vegueria] or pool
    scored = sorted(pool, key=lambda d: (-A.keyword_score(query, d.title + " " + d.text), d.id))
    if len(scored) <= A.TOP_K:
        return [(d, 1.0) for d in scored]
    hits = [(d, 1.0) for d in scored if A.keyword_score(query, d.title + " " + d.text) > 0]
    return (hits or [(d, 1.0) for d in scored])[:A.TOP_K]


def answer_short(question: str, hits: list[tuple[A.Doc, float]], max_tokens: int = SHORT_MAX_TOKENS,
                 docs_in_context: int = 1) -> tuple[str, list[str]]:
    """ALIA with a tight budget and less context: fewer tokens to generate, less to read."""
    if not hits:
        return A.NO_INFO_MESSAGE, []
    use = hits[:docs_in_context]
    ctx = "\n".join(f"[{i + 1}] {d.title}. {d.text[:800]}" for i, (d, _) in enumerate(use))
    try:
        r = A.client().post("/chat/completions", json={
            "model": A.MODEL_LLM,
            "messages": [{"role": "system", "content": A.ANSWER_SYSTEM},
                         {"role": "user", "content": f"Textos:\n{ctx}\n\nPregunta de l'infant: {A.one_line(question)}"}],
            "temperature": 0.1, "max_tokens": max_tokens,
            "chat_template_kwargs": {"enable_thinking": False},
        })
        r.raise_for_status()
        text = (r.json()["choices"][0]["message"]["content"] or "").strip()
        return (text or f"He trobat això: {use[0][0].title}."), ([] if text else ["ALIA empty"])
    except Exception as e:
        return f"He trobat això: {use[0][0].title}.", [f"ALIA failed: {e!r}"[:200]]


SENTENCE_END = re.compile(r"[.!?…]\s")


def answer_stream(question: str, hits: list[tuple[A.Doc, float]],
                  max_tokens: int = SHORT_MAX_TOKENS) -> tuple[str, float, float, list[str]]:
    """
    Streaming ALIA. Returns (text, ms to first token, ms to the first finished sentence, notes).

    The first sentence is what matters: Matxa can start speaking it while ALIA writes the rest,
    so the child hears an answer long before the whole text exists.
    """
    if not hits:
        return A.NO_INFO_MESSAGE, 0.0, 0.0, []
    ctx = "\n".join(f"[{i + 1}] {d.title}. {d.text[:800]}" for i, (d, _) in enumerate(hits[:1]))
    body = {"model": A.MODEL_LLM,
            "messages": [{"role": "system", "content": A.ANSWER_SYSTEM},
                         {"role": "user", "content": f"Textos:\n{ctx}\n\nPregunta de l'infant: {A.one_line(question)}"}],
            "temperature": 0.1, "max_tokens": max_tokens, "stream": True,
            "chat_template_kwargs": {"enable_thinking": False}}
    t0 = time.perf_counter()
    first = sentence = 0.0
    out = []
    try:
        with A.client().stream("POST", "/chat/completions", json=body) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                piece = (json.loads(payload)["choices"][0].get("delta") or {}).get("content") or ""
                if not piece:
                    continue
                if not first:
                    first = 1000 * (time.perf_counter() - t0)
                out.append(piece)
                if not sentence and SENTENCE_END.search("".join(out[-3:]) + " "):
                    sentence = 1000 * (time.perf_counter() - t0)
        text = "".join(out).strip()
        return text, round(first, 1), round(sentence or first, 1), ([] if text else ["ALIA empty"])
    except Exception as e:
        return f"He trobat això: {hits[0][0].title}.", 0.0, 0.0, [f"stream failed: {e!r}"[:200]]


# --------------------------------------------------------------------------- #
# Variants
# --------------------------------------------------------------------------- #
@dataclass
class Result:
    """One utterance through one variant."""
    variant: str
    text: str
    expected: str
    action: str = ""
    message: str = ""
    stages_ms: dict[str, float] = field(default_factory=dict)
    total_ms: float = 0.0
    first_sentence_ms: Optional[float] = None
    hits: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.action == self.expected


@dataclass
class Ctx:
    """What every variant gets: the content and the vegueria the figurine stands on."""
    docs: list[A.Doc]
    vegueries: list[str]
    map_vegueria: Optional[str]
    pool: ThreadPoolExecutor


def _finish(r: Result, clock: B.Clock) -> Result:
    r.stages_ms, r.total_ms = clock.ms, clock.total_ms
    return r


def v_full(text: str, exp: str, c: Ctx) -> Result:
    """Today's app path, as a baseline: CatDecide (5 questions) -> rerank -> ALIA."""
    r, clock = Result("full", text, exp), B.Clock()
    with clock.stage("decide"):
        d = A.decide(text, c.vegueries)
    r.action = A.route(d)
    if r.action == "ask":
        with clock.stage("retrieve"):
            hits, notes = A.retrieve(text, c.docs, culture=A.sub(d.culture), vegueria=A.sub(d.vegueria))
        r.hits, r.notes = [h[0].id for h in hits], notes
        with clock.stage("llm"):
            r.message, notes = A.answer(text, hits)
        r.notes += notes
    else:
        r.message = "(acció sense LLM)"
    return _finish(r, clock)


def v_map_veg(text: str, exp: str, c: Ctx) -> Result:
    """Same, but the vegueria is taken from the map instead of from the model's answer."""
    r, clock = Result("map_veg", text, exp), B.Clock()
    with clock.stage("decide"):
        d = A.decide(text, c.vegueries)
    r.action = A.route(d)
    if r.action == "ask":
        with clock.stage("retrieve"):
            hits, notes = A.retrieve(text, c.docs, culture=A.sub(d.culture), vegueria=c.map_vegueria)
        r.hits, r.notes = [h[0].id for h in hits], notes
        with clock.stage("llm"):
            r.message, notes = A.answer(text, hits)
        r.notes += notes
    else:
        r.message = "(acció sense LLM)"
    return _finish(r, clock)


def v_decide_intent(text: str, exp: str, c: Ctx) -> Result:
    """CatDecide with 2 questions (intent + culture) instead of 5: is the prompt the cost?"""
    r, clock = Result("decide_intent", text, exp), B.Clock()
    with clock.stage("decide"):
        try:
            d = decide_subset(text, c.vegueries, ("intent", "culture"))
        except Exception as e:
            d = A.decide_keywords(text, c.vegueries, error=f"{e!r}"[:120])
            r.notes.append(str(d.error))
    r.action = A.route(d)
    if r.action == "ask":
        with clock.stage("retrieve"):
            hits, notes = A.retrieve(text, c.docs, culture=A.sub(d.culture), vegueria=c.map_vegueria)
        r.hits, r.notes = [h[0].id for h in hits], r.notes + notes
        with clock.stage("llm"):
            r.message, notes = A.answer(text, hits)
        r.notes += notes
    else:
        r.message = "(acció sense LLM)"
    return _finish(r, clock)


def _local_decide(text: str, c: Ctx, r: Result, clock: B.Clock) -> tuple[str, Optional[str]]:
    """Local router, falling back to CatDecide only when the words are not decisive."""
    action, culture = local_route(text)
    if action:
        r.notes.append("routed locally")
        return action, culture
    with clock.stage("decide"):
        d = A.decide(text, c.vegueries)
    return A.route(d), A.sub(d.culture)


def v_local(text: str, exp: str, c: Ctx) -> Result:
    """No CatDecide when the words are decisive; rerank + ALIA unchanged."""
    r, clock = Result("local", text, exp), B.Clock()
    r.action, culture = _local_decide(text, c, r, clock)
    if r.action == "ask":
        with clock.stage("retrieve"):
            hits, notes = A.retrieve(text, c.docs, culture=culture, vegueria=c.map_vegueria)
        r.hits, r.notes = [h[0].id for h in hits], r.notes + notes
        with clock.stage("llm"):
            r.message, notes = A.answer(text, hits)
        r.notes += notes
    else:
        r.message = "(acció sense LLM)"
    return _finish(r, clock)


def v_local_norerank(text: str, exp: str, c: Ctx) -> Result:
    """Local router + local retrieval: only one AINA call left before the answer (ALIA)."""
    r, clock = Result("local_norerank", text, exp), B.Clock()
    r.action, culture = _local_decide(text, c, r, clock)
    if r.action == "ask":
        with clock.stage("retrieve"):
            hits = retrieve_local(text, c.docs, culture, c.map_vegueria)
        r.hits = [h[0].id for h in hits]
        with clock.stage("llm"):
            r.message, notes = A.answer(text, hits)
        r.notes += notes
    else:
        r.message = "(acció sense LLM)"
    return _finish(r, clock)


def v_local_short(text: str, exp: str, c: Ctx) -> Result:
    """As above with a tight ALIA budget and one story in the context."""
    r, clock = Result("local_short", text, exp), B.Clock()
    r.action, culture = _local_decide(text, c, r, clock)
    if r.action == "ask":
        with clock.stage("retrieve"):
            hits = retrieve_local(text, c.docs, culture, c.map_vegueria)
        r.hits = [h[0].id for h in hits]
        with clock.stage("llm"):
            r.message, notes = answer_short(text, hits)
        r.notes += notes
    else:
        r.message = "(acció sense LLM)"
    return _finish(r, clock)


def v_local_cap(text: str, exp: str, c: Ctx) -> Result:
    """
    The one we mean to ship: local router, local retrieval, all the stories left in the context,
    but a cap on how much ALIA may write. The cap is a p95 guard: the slow answers measured on
    the uncapped path were ALIA writing a tale of its own, which is also the unsafe case.
    """
    r, clock = Result("local_cap", text, exp), B.Clock()
    r.action, culture = _local_decide(text, c, r, clock)
    if r.action == "ask":
        with clock.stage("retrieve"):
            hits = retrieve_local(text, c.docs, culture, c.map_vegueria)
        r.hits = [h[0].id for h in hits]
        with clock.stage("llm"):
            r.message, notes = answer_short(text, hits, max_tokens=SHORT_MAX_TOKENS,
                                            docs_in_context=A.TOP_K)
        r.notes += notes
    else:
        r.message = "(acció sense LLM)"
    return _finish(r, clock)


def v_stream(text: str, exp: str, c: Ctx) -> Result:
    """Streaming ALIA: total is the whole text, first_sentence_ms is when Matxa could start."""
    r, clock = Result("stream", text, exp), B.Clock()
    r.action, culture = _local_decide(text, c, r, clock)
    if r.action == "ask":
        with clock.stage("retrieve"):
            hits = retrieve_local(text, c.docs, culture, c.map_vegueria)
        r.hits = [h[0].id for h in hits]
        with clock.stage("llm"):
            r.message, first, sentence, notes = answer_stream(text, hits)
        r.stages_ms["llm_first_token"] = first
        r.first_sentence_ms = round(clock.total_ms - (clock.ms.get("llm", 0) - sentence), 1)
        r.notes += notes
    else:
        r.message = "(acció sense LLM)"
    return _finish(r, clock)


def v_pipeline(text: str, exp: str, c: Ctx) -> Result:
    """
    The whole answer pipelined: ALIA streams, and the moment its first sentence is complete
    Matxa starts speaking it while ALIA is still writing the rest. `first_sentence_ms` here is
    the time until the child HEARS something, which is the only latency they experience.
    Nothing is skipped: the rest of the answer is synthesised right after.
    """
    r, clock = Result("pipeline", text, exp), B.Clock()
    r.action, culture = _local_decide(text, c, r, clock)
    if r.action != "ask":
        r.message = "(acció sense LLM)"
        return _finish(r, clock)
    with clock.stage("retrieve"):
        hits = retrieve_local(text, c.docs, culture, c.map_vegueria)
    r.hits = [h[0].id for h in hits]

    t0 = time.perf_counter()
    spoken: list[float] = []          # when each chunk's audio was ready, ms since t0
    pending = []
    ctx = "\n".join(f"[{i + 1}] {d.title}. {d.text[:800]}" for i, (d, _) in enumerate(hits[:A.TOP_K]))
    body = {"model": A.MODEL_LLM,
            "messages": [{"role": "system", "content": A.ANSWER_SYSTEM_FAST},
                         {"role": "user", "content": f"Textos:\n{ctx}\n\nPregunta de l'infant: {A.one_line(text)}"}],
            "temperature": 0.1, "max_tokens": SHORT_MAX_TOKENS, "stream": True,
            "chat_template_kwargs": {"enable_thinking": False}}
    out: list[str] = []
    said = 0                          # characters already sent to Matxa
    try:
        with A.client().stream("POST", "/chat/completions", json=body) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                piece = (json.loads(payload)["choices"][0].get("delta") or {}).get("content") or ""
                if not piece:
                    continue
                out.append(piece)
                whole = "".join(out)
                m = None
                for m in SENTENCE_END.finditer(whole[said:] + " "):
                    pass              # last sentence boundary in what is not spoken yet
                if m and not pending:  # one Matxa call in flight at a time (it is the slow part)
                    chunk = whole[said:said + m.end()].strip()
                    said += m.end()
                    pending.append(c.pool.submit(A.speak, chunk))
                if pending and pending[0].done():
                    pending.pop(0).result()
                    spoken.append(1000 * (time.perf_counter() - t0))
        r.message = "".join(out).strip()
        rest = r.message[said:].strip()
        for fut in pending:           # whatever was still synthesising
            fut.result()
            spoken.append(1000 * (time.perf_counter() - t0))
        if rest:
            A.speak(rest)
            spoken.append(1000 * (time.perf_counter() - t0))
    except Exception as e:
        r.notes.append(f"pipeline failed: {e!r}"[:200])
        if not r.message:
            r.message = f"He trobat això: {hits[0][0].title}." if hits else A.NO_INFO_MESSAGE
    clock.ms["llm_and_tts"] = round(1000 * (time.perf_counter() - t0), 1)
    r.first_sentence_ms = round(spoken[0], 1) if spoken else None
    r.notes.append(f"audio chunks at {[round(x) for x in spoken]} ms")
    return _finish(r, clock)


def v_shadow(text: str, exp: str, c: Ctx) -> Result:
    """
    The fast path answers; CatDecide runs in parallel purely as an audit. The child never waits
    for it, and we still learn (in the log) whether the local route agreed with the model.
    """
    r, clock = Result("shadow", text, exp), B.Clock()
    fut = c.pool.submit(A.decide, text, c.vegueries)
    action, culture = local_route(text)
    if action is None:                       # not decisive: we do have to wait for the model
        with clock.stage("decide"):
            d = fut.result()
        action, culture = A.route(d), A.sub(d.culture)
        r.notes.append("waited for catdecide")
    r.action = action
    if action == "ask":
        with clock.stage("retrieve"):
            hits = retrieve_local(text, c.docs, culture, c.map_vegueria)
        r.hits = [h[0].id for h in hits]
        with clock.stage("llm"):
            r.message, first, sentence, notes = answer_stream(text, hits)
        r.stages_ms["llm_first_token"] = first
        r.first_sentence_ms = round(clock.total_ms - (clock.ms.get("llm", 0) - sentence), 1)
        r.notes += notes
    else:
        r.message = "(acció sense LLM)"
    out = _finish(r, clock)
    try:                                     # the audit, off the critical path
        d = fut.result(timeout=10)
        r.notes.append(f"audit: catdecide={A.route(d)} p={d.intent.confidence:.2f}"
                       + ("" if A.route(d) == r.action else " DISAGREES"))
    except Exception as e:
        r.notes.append(f"audit failed: {e!r}"[:120])
    return out


VARIANTS: dict[str, Callable[[str, str, Ctx], Result]] = {
    "full": v_full,
    "map_veg": v_map_veg,
    "decide_intent": v_decide_intent,
    "local": v_local,
    "local_norerank": v_local_norerank,
    "local_short": v_local_short,
    "local_cap": v_local_cap,
    "stream": v_stream,
    "shadow": v_shadow,
    "pipeline": v_pipeline,
}


# --------------------------------------------------------------------------- #
# Run
# --------------------------------------------------------------------------- #
def summarise(results: list[Result]) -> dict:
    """Per variant: accuracy and the latency percentiles that matter to the child."""
    out = {}
    for name in VARIANTS:
        rs = [r for r in results if r.variant == name]
        if not rs:
            continue
        asks = [r for r in rs if r.expected == "ask"]
        totals = [r.total_ms for r in asks]
        firsts = [r.first_sentence_ms for r in asks if r.first_sentence_ms]
        stages = {}
        for s in ("decide", "retrieve", "llm", "llm_first_token", "llm_and_tts", "tts"):
            xs = [r.stages_ms[s] for r in rs if s in r.stages_ms]
            if xs:
                stages[s] = {"n": len(xs), "p50": B.pct(xs, 50), "p95": B.pct(xs, 95)}
        out[name] = {
            "n": len(rs), "routed_right": sum(r.ok for r in rs), "wrong": [r.text for r in rs if not r.ok],
            "ask_total_ms": {"p50": B.pct(totals, 50), "p95": B.pct(totals, 95), "max": round(max(totals), 1)} if totals else {},
            "first_sentence_ms": {"p50": B.pct(firsts, 50), "p95": B.pct(firsts, 95)} if firsts else {},
            "stages_ms": stages,
            "local_routes": sum("routed locally" in r.notes for r in rs),
            "no_info": sum(r.message == A.NO_INFO_MESSAGE for r in rs),
            "disagreements": [r.text for r in rs if any("DISAGREES" in n for n in r.notes)],
        }
    return out


def main(argv: Optional[list[str]] = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repeat", type=int, default=1, help="passes over the case list")
    ap.add_argument("--only", help="comma-separated variant names")
    ap.add_argument("--name", default="ask")
    args = ap.parse_args(argv)

    A.load_env_file()
    names = [n.strip() for n in args.only.split(",")] if args.only else list(VARIANTS)
    docs = B.load_docs()
    ctxs = B.vegueria_list(docs)
    run = HERE / "runs" / f"{datetime.now():%Y%m%d-%H%M}_{args.name}"
    run.mkdir(parents=True, exist_ok=True)
    (run / "config.json").write_text(json.dumps({
        "started": datetime.now().isoformat(timespec="seconds"), "base_url": A.BASE_URL,
        "has_key": A.has_key(), "variants": names, "cases": [c[0] for c in CASES],
        "repeat": args.repeat, "docs": len(docs), "short_max_tokens": SHORT_MAX_TOKENS,
        "models": {"decide": A.MODEL_DECIDE, "rerank": A.MODEL_RERANK, "llm": A.MODEL_LLM},
        "seed": SEED,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    pool = ThreadPoolExecutor(max_workers=4)
    results: list[Result] = []
    try:
        A.client().get("/models")                      # pay the TLS handshake before timing
    except Exception as e:
        print("warning: warm-up call failed:", repr(e))

    with (run / "results.jsonl").open("w", encoding="utf-8") as f:
        for p in range(args.repeat):
            for text, exp, veg in CASES:
                # All variants see the same utterance back to back, so network weather hits them
                # equally; the order inside a case is fixed (the baseline first).
                c = Ctx(docs=docs, vegueries=ctxs, map_vegueria=veg, pool=pool)
                for name in names:
                    r = VARIANTS[name](text, exp, c)
                    results.append(r)
                    f.write(json.dumps({"pass": p, **r.__dict__}, ensure_ascii=False) + "\n")
                    f.flush()
                    flag = "" if r.ok else f"  !! esperat {r.expected}"
                    first = f" first={r.first_sentence_ms:.0f}" if r.first_sentence_ms else ""
                    print(f"{name:15s} {r.total_ms:7.0f} ms{first:14s} {r.action:12s} "
                          f"{text[:38]:40s}{flag}")
    s = summarise(results)
    (run / "summary.json").write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
    pool.shutdown(wait=False)

    print(f"\n{'variant':16s} {'route':>7s} {'p50':>8s} {'p95':>8s} {'1a frase p50':>13s}   stages p50")
    for name, v in s.items():
        st = " ".join(f"{k}={x['p50']:.0f}" for k, x in v["stages_ms"].items())
        print(f"{name:16s} {v['routed_right']:3d}/{v['n']:<3d} "
              f"{v['ask_total_ms'].get('p50', 0):8.0f} {v['ask_total_ms'].get('p95', 0):8.0f} "
              f"{(v['first_sentence_ms'].get('p50') or 0):13.0f}   {st}")
        if v["wrong"]:
            print(f"{'':16s} mal encaminades: {v['wrong']}")
        if v["disagreements"]:
            print(f"{'':16s} CatDecide no hi està d'acord: {v['disagreements']}")
    print(f"\nrun {run}")


if __name__ == "__main__":
    main()
