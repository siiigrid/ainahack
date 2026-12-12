"""Voice/text assistant for Enruca't: decide what the user wants, then do it.

Flow (one user utterance):

    audio ──Whisper (whisper-large-v3-ca)──▶ text
    text  ──CatDecide-1 (one call, 5 typed questions)──▶ Decision
    Decision ──main.py /assistant──▶ action:
        add_image    → the app opens the camera; the photo is then POSTed to /images
        show_data    → the user's photos / conquered vegueries, read from Mongo
        troubleshoot → a fixed help message per problem type (no LLM)
        ask          → retrieve stories + photo captions, rerank, ALIA answers from them
        clarify      → "I didn't understand, you can say ..."
    any text ──Matxa TTS (matxa-tts-ca)──▶ wav   (the app decides whether to play it)

This module has no Mongo dependency: main.py loads the documents and calls these functions,
so everything here is testable with fake HTTP responses.

AINA endpoint facts (measured 2026-12-11 against the BSC hackathon server, see PROJECT.md):
  - OpenAI-compatible base URL with Bearer key (env AINA_BASE_URL, AINA_API_KEY, or api/.env).
  - CatDecide-1 is NOT on /systemone there (404). It answers on /chat/completions with a text
    prompt "Text: ... / Pregunta: ... / Opcions: a; b; c" and returns a markdown table of
    probabilities per option. No calibrated `decided` flag: the threshold is ours (MIN_CONF).
  - The network to the server is intermittent (connect resets/timeouts seen): short connect
    timeout + transport retries, and every model call has an offline fallback.

Mock/offline mode: with no API key (or when CatDecide fails) the decision falls back to keyword
rules (`source: "keywords"`), so the app can be developed without the AINA server.
"""
from __future__ import annotations

import os
import re
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import httpx

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
ENV_FILE = Path(__file__).resolve().parent / ".env"   # git-ignored, holds the key


def load_env_file(path: Path = ENV_FILE) -> None:
    """Load KEY=VALUE lines from api/.env into os.environ (existing env vars win)."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env_file()
BASE_URL = os.getenv("AINA_BASE_URL", "https://hackathon-api.applied-intelligence.bsc.es/v1")
API_KEY = os.getenv("AINA_API_KEY", "")

# Act on the top intent only if CatDecide gives it at least this probability; below it we ask
# the user to rephrase. 0.7 is a first guess from a handful of probes (right answers came in at
# 0.89-0.97, a wrong one at 0.73); tune it with eval_assistant.py, not by feel.
MIN_CONF = float(os.getenv("ASSISTANT_MIN_CONF", "0.7"))
# Between MIN_CONF_AGREE and MIN_CONF we still act if the keyword rules (an independent signal)
# pick the same intent. Eval 2026-12-11: 3 of the 4 misses under 0.7 had the right top intent.
MIN_CONF_AGREE = float(os.getenv("ASSISTANT_MIN_CONF_AGREE", "0.4"))
# Sub-answers (culture type, vegueria, data kind, problem kind) are only used above this.
MIN_CONF_SUB = float(os.getenv("ASSISTANT_MIN_CONF_SUB", "0.6"))
# Fast path for the question the game is built around ("vull una història dels gegants de X").
# With it on, two of the three AINA calls before an answer disappear: the route is decided from
# the words when they are unambiguous (route_local), and retrieval skips the rerank call when
# the vegueria (from the map) and the culture type already leave a handful of stories.
# ASSISTANT_FAST=0 puts every decision back on the models (the path evaluated 2026-12-11).
FAST = os.getenv("ASSISTANT_FAST", "1") == "1"
# How much ALIA may write for one answer. Measured 2026-12-12: uncapped (400) the slow answers
# were ALIA writing a tale of its own, p95 3.5 s; at 160 tokens p95 drops to ~2.5 s and no
# answer in the bench was cut off (they run ~77 characters, 2-3 short sentences as the prompt
# asks). Only used on the fast path, so ASSISTANT_FAST=0 keeps the evaluated 2026-12-11 budget.
ANSWER_MAX_TOKENS = int(os.getenv("ASSISTANT_ANSWER_MAX_TOKENS", "160"))
# Pools this small are ordered here instead of by the rerank model. Why 8: with the vegueria
# (from the map) and the culture type (from the figurine or the child's words) the pool is 1-6
# stories, and measured 2026-12-12 the rerank call then cost ~0.3 s AND lost answers — on vague
# questions ("explica'm una llegenda d'aquí", "hi ha dracs?") every document fell below MIN_REL
# and the child was told we know nothing, 6 of 20 question turns. Ordering the few candidates by
# word overlap answered all 20. Above this size the model earns its round trip.
RERANK_MIN_POOL = int(os.getenv("ASSISTANT_RERANK_MIN_POOL", "8"))

# Retrieval: rerank at most this many candidates; keep at most TOP_K with score >= MIN_REL.
RERANK_MAX_DOCS = 80
TOP_K = 3
MIN_REL = float(os.getenv("ASSISTANT_MIN_REL", "0.05"))

MODEL_DECIDE = "catdecide-1"
MODEL_LLM = "alia-40b"
MODEL_STT = "whisper-large-v3-ca"
MODEL_TTS = "matxa-tts-ca"
MODEL_RERANK = "rerank"
DEFAULT_VOICE = os.getenv("ASSISTANT_VOICE", "4")   # Matxa voices "0".."7"

# --------------------------------------------------------------------------- #
# The questions asked to CatDecide. Each maps our internal id -> the option text the model
# sees. Option wording matters a lot: with a terse "El text no ho diu" option, "Vull veure els
# castellers de color lila" went to "no ho diu" (73 %); with these descriptive options it went
# to `ask` (92 %). Change them only together with an eval run.
# --------------------------------------------------------------------------- #
INTENTS = {
    "add_image": "Vol afegir, pujar o fer una foto nova",
    "show_data": "Vol veure les seves pròpies fotos o les vegueries que ha conquerit",
    "troubleshoot": "Diu que l'aplicació, la càmera o el so no funciona",
    "ask": "Pregunta o demana informació, una història, castellers o gegants",
    "other": "Saluda o diu una altra cosa",
}
DATA_KINDS = {
    "images": "Les seves fotos",
    "conquestes": "Les vegueries que ha conquerit, els seus punts o el seu progrés",
    "all": "No ho especifica",
}
PROBLEMS = {
    "camera": "La càmera no funciona o no es veu la imatge",
    "map": "No reconeix el mapa, la figura o el dit",
    "sound": "No se sent la veu o el so",
    "network": "Va lent, no carrega o no es connecta",
    "other": "Una altra cosa o no ho diu",
}
CULTURES = {   # keys are the culture_type values stored in Mongo (main.CultureType)
    "Castellers": "Castellers",
    "Gegants": "Gegants",
    "Histories": "Històries, llegendes o contes",
    "none": "Cap en concret",
}
NO_VEGUERIA = "Cap en concret"

# Fixed troubleshooting answers (Catalan, short, read aloud by TTS). No LLM: they must be right.
TROUBLE_MESSAGES = {
    "camera": "Comprova que has donat permís a la càmera i que la pàgina comença per https. "
              "Si no va, tanca la pestanya i torna-la a obrir.",
    "map": "Posa el mapa sencer a la pantalla, amb bona llum, i torna a alinear-lo amb el botó "
           "Re-align. Assenyala amb un sol dit.",
    "sound": "Mira que el so estigui activat a la configuració i que el volum del mòbil estigui pujat.",
    "network": "Comprova que el mòbil és a la mateixa xarxa wifi que l'ordinador. "
               "Espera uns segons i torna-ho a provar.",
    "other": "Digues-me què no funciona: la càmera, el mapa, el so o la connexió?",
}
CLARIFY_MESSAGE = ("No t'he entès del tot. Pots dir: vull afegir una foto, vull veure les meves "
                   "dades, tinc un problema, o fer-me una pregunta sobre castellers, gegants o històries.")
ADD_IMAGE_MESSAGE = "Molt bé! Fes la foto i la guardarem a la teva col·lecció."

# --------------------------------------------------------------------------- #
# Safety: a child says they are in danger, or sad about something serious.
#
# Checked BEFORE any intent rule or model, on purpose with plain patterns and fixed words: no LLM
# may improvise here, and it works offline. Added 2026-12-12, after "la meva vida corre perill"
# was answered with "vull afegir una foto...". When in doubt it errs towards this reply, but the
# game's own talk (a dragon, a fall, "m'ha tocat el gegant") must not trigger it.
# It is a keyword list: it WILL miss other wordings. Add them here and in tests/test_safety.py.
# 116 111 = Infancia Respon (Generalitat, free, 24 h); 112 = emergencies.
# --------------------------------------------------------------------------- #
SAFE_MESSAGES = {
    "danger": ("Gràcies per explicar-m'ho. Això és important, i no és culpa teva. Jo només sóc un ruc "
               "i no et puc ajudar sol. Busca ara mateix un adult de confiança i explica-li. "
               "Si hi ha perill, truca al 112. I al 116 111 t'escolten de dia i de nit, i és gratis."),
    "worry": ("Gràcies per explicar-m'ho. Em sap greu que ho estiguis passant, i no és culpa teva. "
              "Explica-ho a un adult de confiança, de casa o de l'escola. "
              "I si vols parlar amb algú, al 116 111 t'escolten de dia i de nit, i és gratis."),
}
_FAMILY = r"(?:pares?|mares?|mama|papa|padrastre|madrastra|avis?|avia|german?a?|germans|oncle|tieta|padre|madre|padres)"
_HIT = r"(?:peg(?:a|ar|at|uen|ant|ava|aven|ado|an)|colpeg\w+|maltract\w+|maltrat\w+|amenac\w+|amenaz\w+|violat|violar)"
_AUX = r"(?:(?:ha|han|va|van|vol|volen|esta|estan|quiere|sempre|siempre) ){0,2}"
# Patterns run on norm(text): lowercase, no accents, apostrophes are spaces ("m'ha" -> "m ha").
SAFE_PATTERNS = {
    "danger": [
        r"\b(?:meva|mi) vida\b.*\b(?:perill|peligro)", r"\b(?:estic|estem|soc|estoy) en (?:perill|peligro)", r"\bcorr(?:o|em) perill",
        rf"\b(?:em|ens|m|me|nos) {_AUX}{_HIT}\b",
        rf"\b{_HIT} (?:a )?(?:la |el |als |els )?(?:meva |meu |meus |mi )?{_FAMILY}\b",
        r"\b(?:em|m|me|ens) (?:ha |han |va |van )?(?:fet|fa|fan|fer|hace|hecho) (?:molt )?(?:mal|dano)\b(?! (?:el|la|els|les|aqui|un|una)\b)",
        r"\b(?:vull|voldria|quiero) morir", r"\bno (?:vull|quiero) (?:viure|vivir)", r"\bsuicid", r"\bmatar me\b|\bem (?:matare|vull matar)",
        r"\b(?:em|me) (?:vol|volen|quiere) matar", r"\bfer me mal\b|\bhacerme dano\b",
        r"\babus(?:a|en|at|ar|os|ado) (?:de|sexual)", r"\btocaments", r"\b(?:em|m ha|m han|me) (?:toca|toquen|tocat) (?:les parts|el cul|on no)",
        r"\btinc por (?:de |del |d )(?:tornar a casa|anar a casa|la meva|el meu|meu|un home|" + _FAMILY + r")",
        r"\bm (?:han|ha) tancat", r"\bm he perdut\b(?! (?:la|el|l) (?:historia|pregunta))", r"\bno trobo (?:els|la|el|a la|al) (?:meus|meva|meu)? ?" + _FAMILY,
        r"\bestic sola? a casa", r"\b(?:socors|auxili|socorro)\b", r"\bhi ha foc a (?:casa|la cuina)",
    ],
    "worry": [
        r"\bdivorci", rf"\b{_FAMILY}\b.*\bsepar(?:en|at|ats|ant|ar|aran|ado|ados|an)\b",
        rf"\b(?:meus|meu|meva|mis|mi) {_FAMILY}\b.*\b(?:barall\w+|discut\w+|crid(?:a|en)|malalta?|hospital|morta?|morir|mori|marxa\w*|plora)\b",
        r"\bs ha (?:mort|morta?) (?:el|la|els|les) (?:meu|meva|meus|meves)",
        r"\b(?:estic|estoy|em sento|me siento) (?:molt |muy )?(?:trista?|triste|sola?|malament|fatal|mal|espantada|espantat)\b",
        r"\b(?:estic plorant|paro de plorar|ganes de plorar)",
        r"\btinc (?:molta |tanta )?por\b(?!.*(?:castell|gegant|drac|diable|fantasm|bruix|pregunta|historia|capgros))",
        r"\b(?:riuen|riu|burlen|burla) de mi\b", r"\bm insult", r"\bbull?ying", r"\bassetj",
        r"\bningu (?:no )?(?:m|em|me|vol) ?(?:estima|vol|jugar|fa cas)", r"\bno tinc (?:cap )?amics?\b|\bno tinc cap amiga",
        # Called names by others: that is about the child, not about Enruc (see insult()).
        r"\b(?:em|m) (?:ha |han |va |van )?(?:diuen|diu|dit|dir) (?:que soc )?(?:un |una )?(?:tont|lleig|lletja|gras|idiota|estupid|burr|imbecil|inutil)",
        r"\bem fa mal\b", r"\bpass(?:o|em) gana\b",
    ],
}
_SAFE_RE = {level: re.compile("|".join(f"(?:{p})" for p in ps)) for level, ps in SAFE_PATTERNS.items()}


def safety(text: str) -> Optional[str]:
    """"danger" | "worry" if the child tells something serious, else None. Danger wins."""
    t = norm(text)
    return next((level for level in ("danger", "worry") if _SAFE_RE[level].search(t)), None)


# Insults to Enruc -> he gets sad and falls asleep (lines: [insult] in enruc_lines.txt). "Ruc" and
# "burro" are NOT here: he is a donkey, and proud of it.
_INSULT = (r"(?:tont\w*|idiot\w*|imbecil\w*|estupid\w*|ximple\w*|inutil\w*|subnormal\w*|gilipoll\w*|capull\w*|"
           r"cabro\w*|malparit\w*|fastigos\w*|desgraciat\w*|puta|puto|merda|mierda|pallus|babau|cretin\w*)")
_INSULT_YOU = rf"(?:{_INSULT}|lleig|lletj[ao]|feo|horrible|pesat|pesad[ao]|dolent|avorrit|aburrido|pudent)"
_INSULT_RE = re.compile("|".join([
    rf"(?<!no )\b(?:ets|eres|sembles) (?:(?:un|una|molt|mes|tan|muy|el|la|ben|super) ){{0,3}}{_INSULT_YOU}\b",
    r"\b(?:t odio|te odio|fas pena|fas pudor|fas fastic|ves a la merda|vete a la mierda|calla t|fill de puta|hijo de puta)\b",
    r"\bno (?:serveixes|vals|sirves) (?:per a |per |para )?(?:a )?(?:res|nada)\b", r"\bno m agrades\b|\bno t estim[ao]\b",
]))


def insult(text: str) -> bool:
    """True if the child insults Enruc. A bare insult counts only in a short shout without a verb
    ("Enruc, tonto!"), so "el gegant és tonto?" stays a question about the giant."""
    t = norm(text)
    if _INSULT_RE.search(t):
        return True
    return (len(t.split()) <= 4 and bool(re.search(rf"\b{_INSULT}\b", t))
            and not re.search(r"\b(?:es|son|era|eren|soc|ets|que|qui|no)\b", t))


NO_INFO_MESSAGE = "Encara no tinc informació sobre això. Prova de preguntar per castellers, gegants o històries."


# --------------------------------------------------------------------------- #
# HTTP client
# --------------------------------------------------------------------------- #
def has_key() -> bool:
    """True if an AINA API key is configured (otherwise we run in keyword/mock mode)."""
    return bool(API_KEY)


def make_client(transport: Optional[httpx.BaseTransport] = None) -> httpx.Client:
    """
    httpx client for the AINA server. Short connect timeout + transport retries because the
    connection to the server resets/times out now and then; read timeout long enough for ALIA.
    Tests pass an httpx.MockTransport.
    """
    return httpx.Client(
        base_url=BASE_URL,
        headers={"Authorization": f"Bearer {API_KEY}"},
        timeout=httpx.Timeout(30.0, connect=5.0),
        transport=transport or httpx.HTTPTransport(retries=2),
    )


_client: Optional[httpx.Client] = None


def client() -> httpx.Client:
    """Shared client (connection reuse saves ~1-2 s on the first TLS handshake per call)."""
    global _client
    if _client is None:
        _client = make_client()
    return _client


def set_client(c: Optional[httpx.Client]) -> None:
    """Replace the shared client (tests)."""
    global _client
    _client = c


# --------------------------------------------------------------------------- #
# Text helpers
# --------------------------------------------------------------------------- #
def norm(s: str) -> str:
    """Lowercase, strip accents and punctuation (for keyword matching only)."""
    s = unicodedata.normalize("NFKD", s.lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def one_line(s: str) -> str:
    """Collapse whitespace/newlines so user text can't add fake 'Pregunta:' lines to the prompt."""
    return re.sub(r"\s+", " ", s).strip()


# --------------------------------------------------------------------------- #
# Decision (CatDecide-1)
# --------------------------------------------------------------------------- #
@dataclass
class Answer:
    """CatDecide's answer to one question: chosen internal id, its probability, all probs."""
    choice: str
    confidence: float
    probs: dict[str, float] = field(default_factory=dict)


@dataclass
class Decision:
    """Everything decided about one utterance. `source` is "catdecide" or "keywords"."""
    intent: Answer
    data_kind: Answer
    problem: Answer
    culture: Answer
    vegueria: Answer
    source: str
    latency_ms: float = 0.0
    error: Optional[str] = None
    kw_intent: Optional[str] = None   # what the keyword rules say (second opinion), if computed

    def as_dict(self) -> dict:
        """JSON-friendly view (rounded probabilities)."""
        def a(x: Answer) -> dict:
            return {"choice": x.choice, "confidence": round(x.confidence, 3),
                    "probs": {k: round(v, 3) for k, v in x.probs.items()}}
        return {"source": self.source, "latency_ms": round(self.latency_ms, 1), "error": self.error,
                "kw_intent": self.kw_intent,
                "intent": a(self.intent), "data_kind": a(self.data_kind), "problem": a(self.problem),
                "culture": a(self.culture), "vegueria": a(self.vegueria)}


def question_set(vegueries: list[str]) -> list[tuple[str, str, dict[str, str]]]:
    """The 5 questions, in prompt order: (name, question text, {id: option text})."""
    return [
        ("intent", "Què vol fer l'usuari?", INTENTS),
        ("data_kind", "Quines dades seves vol veure?", DATA_KINDS),
        ("problem", "Quin problema té amb l'aplicació?", PROBLEMS),
        ("culture", "Quin tipus de cultura demana?", CULTURES),
        ("vegueria", "De quina vegueria parla?", {**{v: v for v in vegueries}, "none": NO_VEGUERIA}),
    ]


def build_prompt(text: str, questions: list[tuple[str, str, dict[str, str]]]) -> str:
    """CatDecide chat prompt: 'Text:' then one 'Pregunta:'/'Opcions:' pair per question."""
    lines = [f"Text: {one_line(text)}"]
    for _, q, opts in questions:
        lines.append(f"Pregunta: {q}")
        lines.append("Opcions: " + "; ".join(o.replace(";", ",") for o in opts.values()))
    return "\n".join(lines)


_SECTION_RE = re.compile(r"^\*\*(\d+)\.\s*(.+?)\*\*\s*$")
_ROW_RE = re.compile(r"^\|\s*(.+?)\s*\|\s*([\d.,]+)\s*%\s*\|\s*$")


def parse_catdecide(markdown: str) -> list[dict[str, float]]:
    """
    Parse CatDecide's markdown reply into one {option text: probability 0..1} dict per question,
    in question order. Expected shape (observed 2026-12-11):

        **1. Què vol fer l'usuari?**
        → **...** (92.3 %)
        | Opció | Probabilitat |
        |---|---|
        | Pregunta o demana ... | 92.3 % |
    """
    sections: list[dict[str, float]] = []
    for raw in markdown.splitlines():
        line = raw.strip()
        if _SECTION_RE.match(line):
            sections.append({})
            continue
        m = _ROW_RE.match(line)
        if m and sections:
            sections[-1][m.group(1)] = float(m.group(2).replace(",", ".")) / 100.0
    return sections


def to_answer(probs_by_text: dict[str, float], options: dict[str, str]) -> Answer:
    """Map option texts back to our ids (accent/case-insensitive) and pick the most likely."""
    by_norm = {norm(t): k for k, t in options.items()}
    probs = {}
    for text, p in probs_by_text.items():
        k = by_norm.get(norm(text))
        if k is not None:
            probs[k] = p
    if not probs:
        raise ValueError(f"no option matched in {list(probs_by_text)[:3]}")
    best = max(probs, key=probs.get)
    return Answer(best, probs[best], probs)


def decide_catdecide(text: str, vegueries: list[str]) -> Decision:
    """One CatDecide call answering all 5 questions. Raises on HTTP/parse errors."""
    qs = question_set(vegueries)
    t0 = time.perf_counter()
    r = client().post("/chat/completions", json={
        "model": MODEL_DECIDE, "messages": [{"role": "user", "content": build_prompt(text, qs)}]})
    r.raise_for_status()
    md = r.json()["choices"][0]["message"]["content"]
    ms = 1000 * (time.perf_counter() - t0)
    sections = parse_catdecide(md)
    if len(sections) != len(qs):
        raise ValueError(f"CatDecide returned {len(sections)} sections, expected {len(qs)}")
    ans = {name: to_answer(sec, opts) for (name, _, opts), sec in zip(qs, sections)}
    kw = decide_keywords(text, vegueries).intent.choice
    return Decision(**ans, source="catdecide", latency_ms=ms, kw_intent=kw)


# Keyword fallback. Patterns run on norm(text) (no accents, lowercase). Catalan + Spanish + a bit
# of English. Deliberately simple: it's the offline/mock path, not the main classifier.
KW_PROBLEM = r"\b(no (?:em |me )?(?:funciona|va|carrega|se sent|es sent|se ve|es veu|puc|puedo|reconeix|detecta|surt|sale)|problema|error|falla|ajuda|ayuda|help|trouble|broken|lent)"
KW_ADD = r"\b(afegi\w*|puja\w*|penja\w*|fer una foto|fes una foto|fes-me|nova foto|anadir|anade\w*|subir|sube\w*|hacer una foto|add|upload|take a (?:photo|picture))\b"
KW_SHOW = r"\b(meves|meus|mis|my|dades|datos|data|conquer\w*|conquist\w*|progres\w*|punts|puntos|veure les|ensenya\w*|mostra\w*)\b"
KW_ASK = r"\b(casteller\w*|castell\w*|gegant\w*|gigante\w*|histori\w*|llegend\w*|leyend\w*|conte\w*|cuento\w*|explica\w*|qui |que es|com |per que|quan|on )"
KW_SUB = {
    "data_kind": {"images": r"\b(foto\w*|imatge\w*|imagen\w*|photo\w*)", "conquestes": r"\b(conquer\w*|conquist\w*|vegueri\w*|punts|progres\w*)"},
    "problem": {"camera": r"\b(camera|imatge|pantalla)", "map": r"\b(mapa|figura|dit|reconeix)",
                "sound": r"\b(so|veu|sent|sento|volum|sonido|audio)\b", "network": r"\b(lent|carrega|connex\w*|wifi|internet)"},
    "culture": {"Castellers": r"\bcastell", "Gegants": r"\b(gegant|gigante|capgros)", "Histories": r"\b(histori|llegend|leyend|conte|compte|cuento|drac)"},
}


def decide_keywords(text: str, vegueries: list[str], error: Optional[str] = None) -> Decision:
    """Offline fallback with the same output shape. Confidence 1.0 when a rule fires, else 0."""
    t = norm(text)

    def pick(rules: dict[str, str], default: str) -> Answer:
        for k, pat in rules.items():
            if re.search(pat, t):
                return Answer(k, 1.0, {k: 1.0})
        return Answer(default, 0.0, {})

    # Priority: problem > add photo > show my data > question. "veure les meves fotos" must be
    # show_data, not add_image, so ADD needs an explicit add-verb.
    intent = pick({"troubleshoot": KW_PROBLEM, "add_image": KW_ADD, "show_data": KW_SHOW, "ask": KW_ASK}, "other")
    veg = Answer("none", 0.0, {})
    for v in vegueries:
        if norm(v) in t:
            veg = Answer(v, 1.0, {v: 1.0})
            break
    return Decision(intent=intent, data_kind=pick(KW_SUB["data_kind"], "all"),
                    problem=pick(KW_SUB["problem"], "other"), culture=pick(KW_SUB["culture"], "none"),
                    vegueria=veg, source="keywords", error=error)


# Words that can only mean "tell me about our content": the figurines, the kinds of story, and
# the verbs children use to ask for one. KW_ASK is the loose version used as a fallback; this one
# is for *skipping the model*, so it carries the content nouns and the asking verbs only, and the
# problem / photo / my-data rules are checked before it (see route_local).
KW_ASK_SURE = (r"\b(casteller\w*|castell\w*|gegant\w*|gigante\w*|capgros\w*|histori\w*|"
               r"llegend\w*|leyend\w*|conte\w*|compte\w*|cuento\w*|drac\w*|dragon\w*|explica\w*|"
               r"explicame|conta\w*|cuenta\w*|parla\w*|tradici\w*|festa\w*)")
# "compte" is in that list because Whisper writes it for "conte" (measured 2026-12-12:
# "vull un conte del Pirineu" came back as "Vull un compte del Pirineu", the route was deferred
# and the child got "no t'he entès"). Nothing in the game is about bank accounts.


def route_local(text: str) -> tuple[Optional[str], Optional[str]]:
    """
    Decide the action here, with no model call, and ONLY when the words are unambiguous.
    Returns (action, culture_type) or (None, None) meaning "not sure: ask CatDecide".

    Order matters and is the same as decide_keywords': a problem, a photo request or a
    my-data request wins over a content word, so "no es veuen les fotos dels gegants" is a
    problem and never an answer about gegants. Measured cost: ~0 ms instead of ~0.5 s.
    """
    t = norm(text)
    if re.search(KW_PROBLEM, t):
        return "troubleshoot", None
    if re.search(KW_ADD, t):
        return "add_image", None
    if re.search(KW_SHOW, t):
        return "show_data", None
    if re.search(KW_ASK_SURE, t):
        culture = None
        for k, pat in KW_SUB["culture"].items():
            if re.search(pat, t):
                culture = k
                break
        return "ask", culture
    return None, None


def decide_local(text: str, vegueries: list[str]) -> Optional[Decision]:
    """
    A Decision from the words alone, or None when they are not decisive. `source` is "local",
    so the logs (and eval_assistant.py) can always tell which turns skipped CatDecide.
    Sub-answers other than the culture type are left to the keyword rules: the problem kind and
    the data kind only matter for actions that cost no model call anyway.
    """
    action, culture = route_local(text)
    if action is None:
        return None
    d = decide_keywords(text, vegueries)
    d.intent = Answer(action, 1.0, {action: 1.0})
    if culture:
        d.culture = Answer(culture, 1.0, {culture: 1.0})
    d.source, d.kw_intent, d.error = "local", action, None
    return d


def decide(text: str, vegueries: list[str]) -> Decision:
    """
    How the utterance is routed: locally when the words are unambiguous (FAST), then CatDecide,
    then the keyword rules if the model is unreachable. Never raises.
    """
    if FAST:
        d = decide_local(text, vegueries)
        if d is not None:
            return d
    if not has_key():
        return decide_keywords(text, vegueries, error="no AINA_API_KEY")
    try:
        return decide_catdecide(text, vegueries)
    except Exception as e:   # network down, 5xx, unexpected format: degrade, don't fail the demo
        return decide_keywords(text, vegueries, error=f"catdecide failed: {e!r}"[:300])


def route(d: Decision) -> str:
    """
    Final action from a decision: the top intent if its probability >= MIN_CONF, or >=
    MIN_CONF_AGREE when the keyword rules agree; otherwise `clarify` (asking again is cheap,
    a wrong action is not).
    """
    top, conf = d.intent.choice, d.intent.confidence
    if top == "other":
        return "clarify"
    if conf >= MIN_CONF or (conf >= MIN_CONF_AGREE and d.kw_intent == top):
        return top
    return "clarify"


def sub(a: Answer, none_value: str = "none") -> Optional[str]:
    """A sub-answer's choice if confident and not the 'none' option, else None."""
    if a.choice == none_value or a.confidence < MIN_CONF_SUB:
        return None
    return a.choice


# --------------------------------------------------------------------------- #
# Retrieval + answer (the `ask` action)
# --------------------------------------------------------------------------- #
@dataclass
class Doc:
    """A retrievable text: a story (title+content) or a photo (title+caption)."""
    kind: str            # "story" | "image"
    id: str
    title: str
    text: str
    culture_type: Optional[str] = None
    vegueria: Optional[str] = None   # vegueria name


def keyword_score(query: str, text: str) -> int:
    """How many query words (>= 4 letters, 4-letter prefix) appear in text. Cheap prefilter."""
    words = {w[:4] for w in norm(query).split() if len(w) >= 4}
    toks = {w[:4] for w in norm(text).split()}
    return len(words & toks)


def rerank(query: str, texts: list[str]) -> list[tuple[int, float]]:
    """AINA rerank model: [(index into texts, relevance 0..1)] best first."""
    r = client().post("/rerank", json={"model": MODEL_RERANK, "query": query,
                                       "documents": texts, "top_n": len(texts)})
    r.raise_for_status()
    return [(x["index"], float(x["relevance_score"])) for x in r.json()["results"]]


def retrieve(query: str, docs: list[Doc], culture: Optional[str] = None,
             vegueria: Optional[str] = None) -> tuple[list[tuple[Doc, float]], list[str]]:
    """
    Best documents for the query. Filters by culture type / vegueria when known (falls back to
    no filter if that leaves nothing), keyword-prefilters to RERANK_MAX_DOCS, then reranks.
    Returns ([(doc, score)], degraded-notes). Without a key or if rerank fails, keyword order.
    """
    notes: list[str] = []
    pool = docs
    if culture:
        pool = [d for d in pool if d.culture_type == culture] or pool
    if vegueria:
        pool = [d for d in pool if d.vegueria == vegueria] or pool
    # Small pool: order it here, no round trip (FAST). Unlike the rerank path this never comes
    # back empty — with the map and the figurine already narrowing the pool, every story left is
    # about the right place and the right tradition, so the worst case is a slightly off story
    # instead of "I know nothing about that".
    if FAST and 0 < len(pool) <= RERANK_MIN_POOL:
        notes.append(f"rerank skipped: pool {len(pool)} <= {RERANK_MIN_POOL}")
        ranked = sorted(pool, key=lambda d: (-keyword_score(query, d.title + " " + d.text),
                                             d.kind != "story", d.id))
        matched = [d for d in ranked if keyword_score(query, d.title + " " + d.text) > 0]
        return [(d, 1.0) for d in (matched or ranked)[:TOP_K]], notes
    # Stable, deterministic prefilter: keyword score desc, stories before images, then id.
    pool = sorted(pool, key=lambda d: (-keyword_score(query, d.title + " " + d.text),
                                       d.kind != "story", d.id))[:RERANK_MAX_DOCS]
    if not pool:
        return [], notes
    if has_key():
        try:
            ranked = rerank(query, [f"{d.title}. {d.text}"[:1000] for d in pool])
            hits = [(pool[i], s) for i, s in ranked if s >= MIN_REL][:TOP_K]
            return hits, notes
        except Exception as e:
            notes.append(f"rerank failed: {e!r}"[:200])
    # Fallback: keyword overlap only; nothing if no word matched.
    hits = [(d, 1.0) for d in pool if keyword_score(query, d.title + " " + d.text) > 0][:TOP_K]
    return hits, notes


ANSWER_SYSTEM = (
    "Ets el guia d'Enruca't, un joc per a infants de 6 a 12 anys. Respon sempre en català, "
    "en 2 o 3 frases curtes i senzilles, amb to alegre. Fes servir NOMÉS la informació dels textos "
    "que et dono. Si els textos no responen la pregunta, digues que encara no ho saps. "
    "No t'inventis noms, dates ni llocs. Si un text és una llegenda, digues que és una llegenda."
)


# Same rules, plus the one the measurements forced (2026-12-12): with the original prompt ALIA
# answered "Encara no ho sé" to 6 of 20 child questions even with the right stories in front of
# it — every one of them a vague ask ("vull una història dels gegants de Solsona", "explica'm una
# llegenda d'aquí", "hi ha dracs?"), because strictly those are not questions the texts answer.
# A child asking for a story must get the story we have. Inventing is still forbidden.
ANSWER_SYSTEM_FAST = (
    "Ets el guia d'Enruca't, un joc per a infants de 6 a 12 anys. Respon sempre en català, "
    "en 2 o 3 frases curtes i senzilles, amb to alegre. Fes servir NOMÉS la informació dels "
    "textos que et dono: no afegeixis noms, dates, anys ni llocs que no hi siguin. "
    "Si l'infant demana una història, una llegenda, un conte o que li expliquis coses, "
    "explica-li el que diuen els textos, encara que no parlin exactament del que ha demanat. "
    "Digues que encara no ho saps només si els textos no tenen res a veure amb el que ha dit. "
    "Si un text és una llegenda, digues que és una llegenda."
)


def answer(question: str, hits: list[tuple[Doc, float]]) -> tuple[str, list[str]]:
    """
    Kid-friendly answer grounded on the retrieved docs, via ALIA-40B (fast mode).
    No hits -> fixed 'no info' message (no LLM, so nothing gets invented).
    ALIA down -> read out the best document's title. Returns (text, degraded-notes).
    """
    if not hits:
        return NO_INFO_MESSAGE, []
    if not has_key():
        return f"He trobat això: {hits[0][0].title}.", ["no AINA_API_KEY: no LLM answer"]
    ctx = "\n".join(f"[{i + 1}] {d.title}. {d.text[:1500]}" for i, (d, _) in enumerate(hits))
    try:
        r = client().post("/chat/completions", json={
            "model": MODEL_LLM,
            "messages": [{"role": "system", "content": ANSWER_SYSTEM_FAST if FAST else ANSWER_SYSTEM},
                         {"role": "user", "content": f"Textos:\n{ctx}\n\nPregunta de l'infant: {one_line(question)}"}],
            "temperature": 0.1, "max_tokens": ANSWER_MAX_TOKENS if FAST else 400,
            "chat_template_kwargs": {"enable_thinking": False},   # fast mode: ~1 s
        })
        r.raise_for_status()
        text = (r.json()["choices"][0]["message"]["content"] or "").strip()
        if text:
            return text, []
        return f"He trobat això: {hits[0][0].title}.", ["ALIA empty answer"]
    except Exception as e:
        return f"He trobat això: {hits[0][0].title}.", [f"ALIA failed: {e!r}"[:200]]


# --------------------------------------------------------------------------- #
# Voice
# --------------------------------------------------------------------------- #
def transcribe(audio: bytes, filename: str = "audio.webm", content_type: str = "application/octet-stream") -> str:
    """Speech to text with Whisper Large v3 (Catalan). Raises on failure (no offline fallback)."""
    r = client().post("/audio/transcriptions",
                      files={"file": (filename, audio, content_type)},
                      data={"model": MODEL_STT, "language": "ca"})
    r.raise_for_status()
    return (r.json().get("text") or "").strip()


def speak(text: str, voice: str = DEFAULT_VOICE, fmt: str = "wav") -> bytes:
    """Text to speech with Matxa (Catalan only, voices "0".."7"). Returns audio bytes."""
    r = client().post("/audio/speech", json={"model": MODEL_TTS, "voice": voice,
                                             "input": text, "response_format": fmt})
    r.raise_for_status()
    return r.content


# --------------------------------------------------------------------------- #
# Live captions: guard Whisper against non-speech
#
# Measured 2026-12-11: on 1 s of digital silence Whisper returns a whole invented sentence
# ("Ara, el seu llibre, El llibre de la lletra, ..."), on a 0.2 s click "El seu principal objectiu
# és el de la llum.", on faint noise "Ara.". verbose_json (which would give no_speech_prob) comes
# back empty even for real speech on this server. So we never trust Whisper on non-speech:
#   1. the phone's VAD (vision/client/mic.js) only sends voiced segments;
#   2. speech_stats() re-checks the WAV energy here and we refuse segments with too little voice;
#   3. is_hallucination() drops the known invented phrases if something slips through.
# --------------------------------------------------------------------------- #
FRAME_MS = 20                 # energy frames (same as the phone VAD)
VOICE_ABS_DB = -50.0          # a voiced frame is louder than this (dBFS)...
VOICE_REL_DB = 12.0           # ...and this much above the segment's noise floor (10th pct)
MIN_VOICED_MS = 250           # less voiced audio than this -> not sent to Whisper

HALLUCINATIONS = (            # normalised substrings; seen on silence/noise or well known
    "el llibre de la lletra", "ara el seu llibre", "el seu principal objectiu es el de la llum",
    "amara org", "subtitols realitzats", "subtitulos realizados", "gracies per veure",
    "gracias por ver", "suscribete", "subscriu te",
)


def speech_stats(wav_bytes: bytes) -> Optional[dict]:
    """
    Energy statistics of a 16-bit PCM WAV (mono or first channel): duration, noise floor,
    peak and voiced milliseconds (frames above both VOICE_ABS_DB and floor + VOICE_REL_DB).
    None if the bytes are not a PCM WAV we can read (then no gate is applied).
    """
    import io
    import wave

    import numpy as np
    try:
        with wave.open(io.BytesIO(wav_bytes)) as w:
            if w.getsampwidth() != 2:
                return None
            sr, ch = w.getframerate(), w.getnchannels()
            x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
    except (wave.Error, EOFError):
        return None
    x = x[::ch].astype(np.float32) / 32768.0          # first channel, -1..1
    n = int(sr * FRAME_MS / 1000)
    if len(x) < n:
        return {"dur_ms": 1000 * len(x) / sr, "voiced_ms": 0.0, "floor_db": None, "peak_db": None}
    frames = x[: len(x) // n * n].reshape(-1, n)
    db = 10 * np.log10(np.mean(frames ** 2, axis=1) + 1e-10)   # dBFS per frame
    floor = float(np.percentile(db, 10))
    voiced = (db > VOICE_ABS_DB) & (db > floor + VOICE_REL_DB)
    return {"dur_ms": round(1000 * len(x) / sr), "voiced_ms": int(voiced.sum()) * FRAME_MS,
            "floor_db": round(floor, 1), "peak_db": round(float(db.max()), 1)}


def is_hallucination(text: str) -> bool:
    """True if the transcript is (or contains) a phrase Whisper invents on silence/noise."""
    t = norm(text)
    return any(h in t for h in HALLUCINATIONS)
