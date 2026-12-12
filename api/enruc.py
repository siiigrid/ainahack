"""Enruc: the kid's little Catalan donkey on the map (USERXP.md §2 home loop, §3 memory).

Slice 1 — the home loop (USERXP.md §2). When the kid places a figurine (casteller, gegant,
llibre) on a vegueria and vision reports the stable pair (figura, vegueria):

    1. Enruc announces it:      "Has posat el Gegant a l'Alt Pirineu i Aran!"
    2. tells a story of that pair (culture type of the figurine), unheard ones first (random
       among them); when all are heard he retells the least recently heard one ("Recordes...?").
       Stories are NEVER locked: the home loop works with zero conquests.
    3. when the story has been listened to the end, asks ONE question about it, with 3 answers
       the kid taps (A / B / C, or "No me'n recordo"); right -> "Iii-haaa!", wrong ->
       "Bueno... tal". He always says the right answer.

Slice 2 — his visible state. Three needs, each 0 (just fed) .. 100 (ignored):
    historia  being listened to: fed when the kid hears one of his stories to the end
    joc       playing with him: fed when the kid answers one of his questions
    foto      receiving photos: fed by the kid's latest photo or conquesta
A need grows linearly with the time since it was last fed (FILL_S). Enruc's mood follows the
worst need: content (< 50), normal (< 80), trist (>= 80). Nothing runs in the background and no
level is stored: levels are a pure function of timestamps already in Mongo.

Slice 3 — evolution and autonomy (USERXP.md §3):
    XP per figurine: a story heard +10, an answer +5, both to the figurine of the story's culture.
    Phases by total XP: Ruquet (0) -> Ruc <style> (150) -> Ruc <style> savi (500). The style is
    the figurine with most XP, chosen each time he reaches a new phase (ties keep the current).
    Idle behaviour: when the kid does nothing for a while, the phone asks idle_behaviour() for a
    remark + an animation fitting his mood; after a few unanswered remarks he just dozes.
    Developer mode (main.py /assistant/enruc/dev, env ENRUC_DEV=1) forces state for testing.

Not yet (USERXP.md, later slices): accessories (§5), regression with a conquest floor, conquest
per cell with celebration (§4), trip hints (§7).

Questions are never generated: each is a sentence of the reviewed story the kid just heard, with
the place or year blanked out (USERXP.md §11 plans one ALIA-drafted, human-reviewed question per
story; this is the stand-in until those exist). Answers are taps, so no model interprets them.

Why no LangGraph / free LLM chat: the conversation is a few fixed moves with a known right
answer. An explicit decision function is deterministic, testable and can't derail in a demo.

No Mongo here (main.py loads the data): everything is pure and tested offline.
"""
from __future__ import annotations

import os
from pathlib import Path
import random
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Optional

import assistant
from assistant import norm

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
SEED = 20261211          # story choice, quiz option order, distractors, line variants
VOICE = os.getenv("ENRUC_VOICE", assistant.DEFAULT_VOICE)   # Matxa voice of Enruc ("0".."7")
CURRENT_YEAR = 2026      # year distractors never go past this
MAX_SENTENCE = 240       # longer story sentences are not used as questions (too long to hear)

# Needs: seconds for a need to go from 0 (just fed) to 100. Hackathon default 10 minutes, so the
# change is visible in a demo; for real families this would be about a day (USERXP.md §13: a fast
# pace is too much pressure for 6-8 years). Override per need: ENRUC_FILL_HISTORIA_S, ...
NEEDS = ("historia", "joc", "foto")
# Needs that count for his mood and are shown (all by default). ENRUC_NEEDS=historia,joc turns the
# photos off: an unfeedable need would make him sad for ever.
ACTIVE_NEEDS = tuple(n for n in NEEDS
                     if n in os.getenv("ENRUC_NEEDS", "historia,joc,foto").replace(" ", "").split(","))
# foto takes a day: nobody at home can photograph a gegant every 10 minutes.
FILL_DEFAULT_S = {"historia": 600, "joc": 600, "foto": 86400}
FILL_S = {n: float(os.getenv(f"ENRUC_FILL_{n.upper()}_S", FILL_DEFAULT_S[n])) for n in NEEDS}

# Figurines (vision slugs, VISION.md event contract) -> story culture type and how Enruc names them.
FIGURES = {
    "casteller": {"culture": "Castellers", "name": "el Casteller", "stories": "de castellers"},
    "gegant":    {"culture": "Gegants",    "name": "el Gegant",    "stories": "de gegants"},
    "llibre":    {"culture": "Histories",  "name": "el Llibre",    "stories": "de llegendes"},
}

# --------------------------------------------------------------------------- #
# Enruc's lines (Catalan, short, read aloud by Matxa): edited in enruc_lines.txt, not here.
# Variants are picked with a seeded RNG.
# --------------------------------------------------------------------------- #
LINES_FILE = Path(__file__).with_name("enruc_lines.txt")


def load_lines(path: Path = LINES_FILE) -> dict[str, list[str]]:
    """
    Parse enruc_lines.txt: {section: [variant, ...]}. Lines before the first section, blank
    lines and # comments are skipped; trailing spaces are kept out except a deliberate single
    trailing space (lines that another line is appended to).
    """
    out: dict[str, list[str]] = {}
    sec = None
    for raw in path.read_text(encoding="utf-8").splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if raw.startswith("["):
            sec = raw[1:raw.index("]")].strip()
            out[sec] = []
            continue
        if sec is None:
            raise ValueError(f"{path.name}: line outside a [section]: {raw!r}")
        out[sec].append(raw.rstrip() + (" " if raw.endswith(" ") else ""))
    empty = [k for k, v in out.items() if not v]
    if empty:
        raise ValueError(f"{path.name}: sections without lines: {empty}")
    return out


_L = load_lines()
HELLO = _L["hello"][0]
NEED_LINES = {n: _L[f"need.{n}"][0] for n in NEEDS}   # what he would like (his worst need)
MOOD_HELLO = {"normal": "", "trist": _L["mood_hello.trist"][0]}
HELLO_ANON = _L["hello.anon"][0]
INSULT_LINES = _L["insult"]      # the child insulted him: sad, then asleep (assistant.insult)
ANNOUNCE = _L["announce"][0]
STORY_NEW = _L["story.new"]
STORY_RETELL = _L["story.retell"][0]
STORY_NONE = _L["story.none"][0]
QUESTION = _L["question"][0]
QUESTION_TEXT = _L["question.text"][0]     # a question written in the story's TXT
QUIZ_ASK = {"lloc": _L["question.ask.lloc"][0], "any": _L["question.ask.any"][0]}
HEARD_NO_QUESTION = _L["heard.no_question"][0]
PHOTO_PLACE = _L["photo.place"]
PHOTO_NO_PLACE = _L["photo.no_place"]
CORRECT = _L["answer.correct"]
WRONG = _L["answer.wrong"]
RETRY = _L["answer.retry"]
# Wrong taps per question (decided 2026-12-12): the first gets "torna-ho a intentar" without the
# answer; the second says the answer, so a child is never stuck on a question.
MAX_TRIES = 2
DONT_KNOW_LINES = _L["answer.dont_know"]
# Said at once while an answer is being prepared (see thinking()).
THINKING_LINES = _L["thinking"]
# Said after a story, to invite a spoken question (see invite()).
INVITE_LINES = _L["invite"]
NO_QUIZ = _L["answer.no_question"][0]
LETTERS = "ABC"


def pick_line(options: list[str], key: str) -> str:
    """One variant of a line, chosen deterministically from `key` (same key -> same line)."""
    return random.Random(f"{SEED}:{key}").choice(options)


# Catalan article of each vegueria name ("anar al Penedès", "història de les Terres de l'Ebre").
# Names as in the `vegueries` collection; unknown names get no article.
VEG_ARTICLE = {"Penedès": "el ", "Camp de Tarragona": "el ", "Alt Pirineu i Aran": "l'",
               "Comarques Gironines": "les ", "Catalunya Central": "la ", "Terres de l'Ebre": "les "}


def veg_forms(veg: str) -> dict[str, str]:
    """{el_veg, a_veg, de_veg}: 'el Penedès' / 'al Penedès' / 'del Penedès', 'a Ponent' / 'de Ponent'."""
    art = VEG_ARTICLE.get(veg, "")
    el = art + veg
    a = "al " + veg if art == "el " else "a " + el
    if art == "el ":
        de = "del " + veg
    elif not art and norm(veg)[:1] in "aeiou":
        de = "d'" + veg
    else:
        de = "de " + el
    return {"veg": veg, "el_veg": el, "a_veg": a, "de_veg": de}


def fmt(template: str, veg: str, **kw) -> str:
    """Fill a line template with the vegueria in all its article forms (+ extra fields)."""
    return template.format(**veg_forms(veg), **kw)


def fix_place(name: str) -> str:
    """Archive style 'Fatarella, la' -> 'la Fatarella', "Espluga, l'" -> "l'Espluga"."""
    m = re.match(r"^(.+?),\s*(la|el|les|els|l')$", (name or "").strip(), re.IGNORECASE)
    if not m:
        return (name or "").strip()
    art = m.group(2).lower()
    return (art if art == "l'" else art + " ") + m.group(1)


# Story sentences that don't make a good "et vaig dir que ..." question (addressing the kid).
SKIP_SENTENCE = re.compile(r"^(imagina|sabies|escolta|mira|saps|recorda)", re.IGNORECASE)


# --------------------------------------------------------------------------- #
# Needs and mood (slice 2)
# --------------------------------------------------------------------------- #
def need_levels(last_fed: dict[str, Optional[datetime]], now: datetime,
                fill_s: dict[str, float] = FILL_S) -> dict[str, int]:
    """
    Need levels 0..100 from the last time each need was fed (None = never -> 100).
    Linear: 0 right after feeding, 100 after fill_s[need] seconds. Datetimes must be comparable
    (main.py makes them all tz-aware UTC).
    """
    out = {}
    for n in ACTIVE_NEEDS:
        t = last_fed.get(n)
        frac = 1.0 if t is None else max(0.0, (now - t).total_seconds()) / fill_s[n]
        out[n] = int(round(100 * min(1.0, frac)))
    return out


def mood(levels: dict[str, int]) -> str:
    """content (every need < 50), normal (< 80) or trist (some need >= 80)."""
    m = max(levels.values())
    return "content" if m < 50 else ("normal" if m < 80 else "trist")


def worst_need(levels: dict[str, int]) -> str:
    """The most urgent need (ties broken in NEEDS order: historia, joc, foto)."""
    return max(levels, key=lambda n: (levels[n], -NEEDS.index(n)))


def state(levels: dict[str, int]) -> dict:
    """Enruc's visible state for the phone: need levels, mood and the worst need."""
    return {"needs": levels, "mood": mood(levels), "worst_need": worst_need(levels)}


def hello_line(kid: str, levels: dict[str, int]) -> str:
    """Hello by first name; when he isn't content he also asks for his worst need."""
    m = mood(levels)
    if m == "content":
        return HELLO.format(kid=kid)
    return f"Hola {kid}! {MOOD_HELLO[m]}{NEED_LINES[worst_need(levels)]}"


# --------------------------------------------------------------------------- #
# Evolution (slice 3, USERXP.md §3): XP per figurine, phases, style
# --------------------------------------------------------------------------- #
XP_STORY = 10            # a story heard to the end (USERXP.md §3 table)
XP_ANSWER = 5            # an answer to his question
PHASE_XP = (0, 150, 500)  # total XP to reach phase 0 (Ruquet), 1 (Ruc <style>), 2 (... savi)
CULTURE_FIG = {f["culture"]: k for k, f in FIGURES.items()}   # "Gegants" -> "gegant"
STYLE_LABEL = {"casteller": "Ruc casteller", "gegant": "Ruc gegant", "llibre": "Ruc del llibre"}
EVOLVE_LINE = _L["evolve"][0]


def new_evo() -> dict:
    """Evolution state of a new Enruc: no XP, no style yet (Ruquet)."""
    return {"xp": {f: 0 for f in FIGURES}, "style": None}


def phase_of(total: int) -> int:
    """0 Ruquet, 1 Ruc <style>, 2 Ruc <style> savi, from the total XP."""
    return sum(total >= t for t in PHASE_XP[1:])


def dominant(xp: dict[str, int], current: Optional[str]) -> str:
    """Figurine with most XP; a tie with the current style keeps it (USERXP.md §3)."""
    best = max(xp.values())
    if current and xp.get(current, 0) == best:
        return current
    return next(f for f in FIGURES if xp[f] == best)      # FIGURES order breaks other ties


def form_of(evo: dict) -> str:
    """Art/look id: 'ruquet', 'gegant', 'gegant_savi', ... (vision/assets/enruc_<form>*.png)."""
    ph = phase_of(sum(evo["xp"].values()))
    if ph == 0 or not evo.get("style"):
        return "ruquet"
    return evo["style"] + ("_savi" if ph == 2 else "")


def form_label(form: str) -> str:
    """'gegant_savi' -> 'Ruc gegant savi', 'ruquet' -> 'Ruquet'."""
    if form == "ruquet":
        return "Ruquet"
    style, _, savi = form.partition("_")
    return STYLE_LABEL[style] + (" savi" if savi else "")


def gain_xp(evo: dict, figura: str, amount: int) -> tuple[dict, Optional[str]]:
    """
    Add XP to one figurine. When the total crosses a phase threshold the style is chosen again
    (dominant figurine). Returns (new evo, new form if he evolved else None). Pure: copies evo.
    """
    xp = dict(evo["xp"])
    old_form, old_phase = form_of(evo), phase_of(sum(xp.values()))
    xp[figura] = max(0, xp.get(figura, 0) + amount)
    out = {"xp": xp, "style": evo.get("style")}
    if phase_of(sum(xp.values())) != old_phase:
        out["style"] = dominant(xp, out["style"]) if phase_of(sum(xp.values())) > 0 else None
    new_form = form_of(out)
    return out, (new_form if new_form != old_form else None)


def evolution_state(evo: dict) -> dict:
    """JSON view: form + label, XP per figurine, total, phase and XP of the next phase."""
    total = sum(evo["xp"].values())
    ph = phase_of(total)
    form = form_of(evo)
    return {"form": form, "label": form_label(form), "phase": ph, "style": evo.get("style"),
            "xp": evo["xp"], "xp_total": total,
            "next_xp": PHASE_XP[ph + 1] if ph + 1 < len(PHASE_XP) else None}


def invite(key: str) -> str:
    """
    One line inviting the kid to ask whatever they want, said when a story has just ended. The
    page only says it when asking out loud is possible (the mic exists and `&ask=0` is not set):
    he must not offer something the screen cannot do. `key` picks the variant deterministically.
    """
    return pick_line(INVITE_LINES, key)


def thinking(key: str) -> str:
    """
    One short line to say the moment the child stops talking, while Whisper, ALIA and Matxa do
    their ~3 s of work (measured 2026-12-12, PROJECT.md §6.1). It is not an answer and asks
    nothing: it is there so the child never faces silence. Pre-synthesised, so it costs no
    model call at the moment it is needed; `key` picks the variant deterministically.
    """
    return pick_line(THINKING_LINES, key)


# --------------------------------------------------------------------------- #
# Autonomy (slice 3): what Enruc does on his own when the kid does nothing
#
# The phone decides WHEN (a timer after some idle time, or right after his mood changes); this
# decides WHAT, from his state. Lines are playful, never facts (facts only come from stories).
# --------------------------------------------------------------------------- #
IDLE_LINES = {m: _L[f"idle.{m}"] for m in ("content", "normal", "trist")}
IDLE_ANIMS = {"content": ["hop", "look", "wiggle"], "normal": ["look", "sigh"], "trist": ["sigh", "yawn"]}
MOOD_CHANGE_LINES = {m: _L[f"mood_change.{m}"][0] for m in ("content", "normal", "trist")}
MAX_REMARKS = 3          # unanswered idle remarks before he only dozes (no nagging)


def idle_behaviour(levels: dict[str, int], reason: str, remarks: int, key: str) -> dict:
    """
    One spontaneous behaviour -> {"say": str ("" = just animate), "anim": str}.

    reason:  "timer" (kid idle for a while) or "mood" (his mood just changed).
    remarks: how many idle remarks he already made since the kid last did something.
    Not content -> half the remarks ask for his worst need. After MAX_REMARKS: doze silently.
    """
    m = mood(levels)
    rng = random.Random(f"{SEED}:idle:{key}")
    if reason == "mood":
        say = MOOD_CHANGE_LINES[m] + (NEED_LINES[worst_need(levels)] if m == "trist" else "")
        return {"say": say, "anim": "hop" if m == "content" else "sigh"}
    if remarks >= MAX_REMARKS:
        return {"say": "", "anim": "sleep"}
    if m != "content" and rng.random() < 0.5:
        return {"say": NEED_LINES[worst_need(levels)], "anim": rng.choice(IDLE_ANIMS[m])}
    return {"say": rng.choice(IDLE_LINES[m]), "anim": rng.choice(IDLE_ANIMS[m])}


# --------------------------------------------------------------------------- #
# Quizzes: a sentence Enruc told, with the place or year blanked out, + 3 options
# --------------------------------------------------------------------------- #
@dataclass
class Quiz:
    """One multiple-choice question about a story the kid has just heard."""
    key: str                 # stable id "story_id:kind:answer" (to avoid repeating solved ones)
    story_id: str
    story_title: str
    kind: str                # "text" (written in the story's TXT) | "lloc" | "any"
    sentence: str            # the story sentence with the answer as "___", or the question itself
                             # for "text" (shown on screen either way)
    spoken: str              # the same sentence with the answer as "un lloc" / "un cert any"
    options: list[str]       # 3 options, shuffled
    answer: int              # index of the right option

    def public(self) -> dict:
        """What the phone may see before the answer (no `answer`)."""
        d = asdict(self)
        d.pop("answer")
        return d


def split_sentences(text: str) -> list[str]:
    """Story text -> sentences (split on . ! ? … followed by space, and on blank lines)."""
    out = []
    for para in re.split(r"\n\s*\n|\n", text or ""):
        out += [s.strip() for s in re.split(r"(?<=[.!?…])\s+", para) if s.strip()]
    return out


def _place_re(lloc: str) -> re.Pattern:
    """Whole-word, case-insensitive match of a place name inside a sentence."""
    return re.compile(rf"(?<!\w)(de |d')?{re.escape(lloc)}(?!\w)", re.IGNORECASE)


def _year_re(year: int) -> re.Pattern:
    """A year with the words that usually lead it ("a l'any 1970", "el 1985", "en 2001")."""
    return re.compile(rf"(?:\b(?:a|en|el) )?(?:l'any |any )?(?<!\d){year}(?!\d)", re.IGNORECASE)


def _spoken_place(m: re.Match) -> str:
    """'de Valls' -> "d'un lloc", 'Valls' -> 'un lloc' (keeps the sentence speakable)."""
    return "d'un lloc" if m.group(1) else "un lloc"


def _lower_first(s: str) -> str:
    """Lowercase the first letter, so the sentence reads after 'Et vaig dir que'."""
    return s[:1].lower() + s[1:] if s else s


def build_quizzes(story: dict, place_pool: list[str]) -> list[Quiz]:
    """
    All quizzes for one story. If its TXT brings its own questions, exactly those. Otherwise
    (archive stories) they are built ONLY from sentences of its reviewed text, as follows.

    story: {"_id"/"id", "title", "content", "questions": [{ask, options (right one first)}],
            "facts": [{lloc, any, ...}]} as stored in Mongo.
    place_pool: place names to draw wrong options from (all facts' llocs, all stories).

    A fact gives a "lloc" quiz if its place appears, whole-word, in a story sentence (the review
    may have deleted the sentence that used it), and a "any" quiz if its year does. Wrong options:
    2 other places that are not in that sentence / 2 years 4..30 away. Everything random is seeded
    by (SEED, story id), so a story always gets the same quizzes.
    """
    sid = str(story.get("_id", story.get("id", "")))
    title = story.get("title", "")
    sentences = [s for s in split_sentences(story.get("content", ""))
                 if 20 <= len(s) <= MAX_SENTENCE and not SKIP_SENTENCE.match(s)]
    rng = random.Random(f"{SEED}:{sid}")
    quizzes: dict[str, Quiz] = {}

    def add(kind: str, answer: str, sentence: str, blank: str, spoken: str, wrong: list[str]) -> None:
        """Shuffle the options and keep the quiz (first one wins per key)."""
        # Two written questions may share an answer, so those are told apart by the question.
        key = f"{sid}:{kind}:{norm(sentence if kind == 'text' else answer)}"
        if key in quizzes:
            return
        opts = [answer] + wrong
        rng.shuffle(opts)
        quizzes[key] = Quiz(key, sid, title, kind, blank, spoken, opts, opts.index(answer))

    for w in story.get("questions") or []:
        add("text", w["options"][0], w["ask"], w["ask"], w["ask"], list(w["options"][1:]))
    if quizzes:
        return list(quizzes.values())     # in the order they were written

    for fact in story.get("facts") or []:
        lloc = fix_place(fact.get("lloc") or "")
        if len(lloc) >= 2:
            pat = _place_re(lloc)
            sent = next((s for s in sentences if pat.search(s)), None)
            if sent:
                seen, wrong = {norm(lloc)}, []
                cands = sorted({fix_place(p) for p in place_pool if p and p.strip()})
                rng.shuffle(cands)
                for p in cands:
                    if norm(p) in seen or norm(p) in norm(sent):   # already used / in the sentence
                        continue
                    seen.add(norm(p))
                    wrong.append(p)
                    if len(wrong) == 2:
                        break
                if len(wrong) == 2:
                    blank = pat.sub(lambda m: (m.group(1) or "") + "___", sent)
                    add("lloc", lloc, sent, blank, pat.sub(_spoken_place, sent), wrong)
        year = fact.get("any")
        if isinstance(year, int) and 1000 < year <= CURRENT_YEAR:
            pat = _year_re(year)
            sent = next((s for s in sentences if pat.search(s)), None)
            if sent:
                deltas = [d for d in range(-30, 31) if abs(d) >= 4 and year + d <= CURRENT_YEAR]
                rng.shuffle(deltas)
                wrong = [str(year + d) for d in deltas[:2]]
                if len(wrong) == 2:
                    blank = re.sub(rf"(?<!\d){year}(?!\d)", "___", sent)
                    spoken = pat.sub("un cert any", sent)   # "A l'any 1970, ..." -> "un cert any, ..."
                    add("any", str(year), sent, blank, spoken, wrong)
    # Place questions first: years are hard for small kids.
    return sorted(quizzes.values(), key=lambda q: (q.kind != "lloc", q.key))


def question_speech(q: Quiz) -> str:
    """The question as Enruc says it right after the story: question or blanked sentence + 3 options."""
    opts = ". ".join(f"{LETTERS[i]}, {o}" for i, o in enumerate(q.options))
    if q.kind == "text":
        return QUESTION_TEXT.format(question=q.spoken, opts=opts)
    return QUESTION.format(sentence=_lower_first(q.spoken.rstrip(".")), ask=QUIZ_ASK[q.kind], opts=opts)


def pick_question(quizzes: list[Quiz], solved: set[str]) -> Optional[Quiz]:
    """The question for a story: its first one not solved yet (places first), else its first."""
    fresh = [q for q in quizzes if q.key not in solved]
    return (fresh or quizzes or [None])[0]


# --------------------------------------------------------------------------- #
# Answers: the kid taps a button (A / B / C, or "No me'n recordo")
#
# Answers are taps, not speech: the app knows exactly which option was chosen, so there is
# nothing to interpret (no Whisper, no CatDecide) and nothing can be misheard in a noisy room.
# --------------------------------------------------------------------------- #
DONT_KNOW = -1           # choice value of the "No me'n recordo" button


def verdict(choice: int, q: Quiz) -> str:
    """'correct' | 'wrong' | 'dont_know' for a tapped choice (caller checked it is valid)."""
    if choice == DONT_KNOW:
        return "dont_know"
    return "correct" if choice == q.answer else "wrong"


def verdict_line(kind: str, q: Quiz, key: str) -> str:
    """Enruc's reaction to a verdict: says the right answer, except on 'retry' (try again)."""
    if kind == "retry":                       # never gives the answer away
        return pick_line(RETRY, key)
    lines = {"correct": CORRECT, "wrong": WRONG, "dont_know": DONT_KNOW_LINES}[kind]
    return pick_line(lines, key).format(ans=q.options[q.answer])


# --------------------------------------------------------------------------- #
# The decision when a figurine lands on a vegueria (USERXP.md §2, steps 2-3)
# --------------------------------------------------------------------------- #
def decide_place(veg: str, figura: str, unheard: list[dict], heard_oldest: Optional[dict],
                 key: str = "") -> dict:
    """
    What Enruc does when `figura` lands on `veg` (pure; main.py gathers the inputs):

    unheard:      stories of (veg, figura's culture) the kid has not heard yet.
    heard_oldest: the least recently heard story of the pair (for a retell), or None.
    key:          seeds the random choice among unheard stories and the line variant.

    -> {"kind": "story"|"nothing", "say": announce + intro, "story"?: story, "retell"?: bool}
    Never locked: conquests don't gate stories (USERXP.md §2).
    """
    f = FIGURES[figura]
    say = fmt(ANNOUNCE, veg, fig=f["name"]) + " "
    if unheard:
        story = random.Random(f"{SEED}:{key}").choice(unheard)
        return {"kind": "story", "say": say + pick_line(STORY_NEW, key), "story": story, "retell": False}
    if heard_oldest:
        return {"kind": "story", "say": say + STORY_RETELL.format(title=heard_oldest.get("title", "")),
                "story": heard_oldest, "retell": True}
    return {"kind": "nothing", "say": say + fmt(STORY_NONE, veg, stories=f["stories"])}


# --------------------------------------------------------------------------- #
# Travel mode, "Viatges" (USERXP.md §4-§6): 3 photo missions per vegueria
#
# A vegueria's stage on the travel map:
#   0  nothing yet: its missions are locked (hear one of its stories on the board first)
#   1  explored: a story of it was heard to the end; the missions are open
#   2  1 or 2 missions done
#   3  conquered: 3/3 missions, or an older conquest (the seeded `conquestes`, decided
#      2026-12-12: they count, so a demo map shows every state; switch it off here)
# The missions (places, hints, stories) are content in data/missions.json, a Claude draft.
# --------------------------------------------------------------------------- #
MISSIONS_FILE = Path(os.getenv("ENRUC_MISSIONS", Path(__file__).resolve().parents[1] / "data" / "missions.json"))
MISSIONS_PER_VEG = 3
XP_MISSION = 20          # a photo mission done (USERXP.md §3 table: "complete a challenge")
XP_CONQUEST = 100        # the third one: the vegueria is conquered ("conquest")
LEGACY_CONQUESTS_COUNT = True
MISSION_DONE = _L["mission.done"]
MISSION_AGAIN = _L["mission.again"]
MISSION_CONQUERED = _L["mission.conquered"]
MISSION_LOCKED = _L["mission.locked"][0]


def load_missions(path: Path = MISSIONS_FILE) -> list[dict]:
    """The missions of data/missions.json, checked: unique ids, a known figurine, all fields."""
    import json
    ms = json.loads(Path(path).read_text(encoding="utf-8"))["missions"]
    need = ("id", "vegueria", "name", "town", "figura", "hint", "story")
    for m in ms:
        missing = [k for k in need if not m.get(k)]
        if missing or m["figura"] not in FIGURES:
            raise ValueError(f"{Path(path).name}: mission {m.get('id')!r} bad ({missing or m['figura']})")
    ids = [m["id"] for m in ms]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{Path(path).name}: repeated mission ids")
    return ms


def map_stage(stories_heard: int, missions_done: int, legacy_conquered: bool = False) -> int:
    """Stage 0..3 of a vegueria on the travel map (see the table above)."""
    if missions_done >= MISSIONS_PER_VEG or (legacy_conquered and LEGACY_CONQUESTS_COUNT):
        return 3
    if missions_done >= 1:
        return 2
    return 1 if stories_heard >= 1 else 0


def de_place(name: str) -> str:
    """'de' + a place name, Catalan style: 'La Seu Vella' -> 'de la Seu Vella', 'El drac' -> 'del
    drac', 'Els Encantats' -> 'dels Encantats', "L'amfiteatre" -> "de l'amfiteatre", 'Montserrat' ->
    'de Montserrat'. (The article is lower-cased: the name is mid-sentence.)"""
    m = re.match(r"^(Les|La|Els|El|L')(?:\s+|(?<='))(.*)$", name)   # longest article first
    if not m:
        return "d'" + name if norm(name)[:1] in "aeiou" else "de " + name
    art, rest = m.group(1).lower(), m.group(2)
    return {"el": "del ", "els": "dels ", "la": "de la ", "les": "de les ", "l'": "de l'"}[art] + rest


def el_place(name: str) -> str:
    """A place name mid-sentence: the leading article lower-cased ('La Seu Vella' -> 'la Seu Vella')."""
    m = re.match(r"^(Les|La|Els|El|L')(?:\s+|(?<='))(.*)$", name)
    if not m:
        return name
    art = m.group(1).lower()
    return art + ("" if art == "l'" else " ") + m.group(2)


MISSION_MATCH = _L["mission.match"][0]
MISSION_DELETED = _L["mission.deleted"]
MISSION_NOMATCH = _L["mission.nomatch"]
MISSION_NOMATCH_NOSEEN = _L["mission.nomatch.noseen"][0]


def nomatch_line(place: str, seen: str, key: str) -> str:
    """The photo is not the place: say what he sees instead (if the model said), and try again."""
    seen = (seen or "").strip()
    if not seen:
        return MISSION_NOMATCH_NOSEEN.format(el_place=el_place(place))
    return pick_line(MISSION_NOMATCH, key).format(seen=seen[0].lower() + seen[1:], el_place=el_place(place))


def mission_line(kind: str, veg: str, place: str, done: int, key: str) -> str:
    """Enruc's reaction to a mission photo: kind = done | again | conquered."""
    opts = {"done": MISSION_DONE, "again": MISSION_AGAIN, "conquered": MISSION_CONQUERED}[kind]
    return fmt(pick_line(opts, key), veg, de_place=de_place(place), done=done)
