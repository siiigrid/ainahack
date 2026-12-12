"""
photo_check.py — is this photo the place the mission asked for? (USERXP.md §4, travel mode)

One call to an AINA vision model (`gemma4` on the hackathon API, OpenAI-compatible, images as
data: URLs; `qwen3.6` works too; both reason first, 5-20 s per photo). The model gets the photo
and the mission's place hidden among other places (MODE "choice"), says which one it shows or
none, and what it sees in a few Catalan words. -> {verdict: yes|no|unsure|error|off, seen, ...}

The rule that uses it lives in main.py (decided 2026-12-12): "no" -> the mission does not count
and Enruc says what he sees; "yes" and "unsure" count; "error" (no key, network, unparseable)
counts too, stored as unchecked, so a child never loses a photo because the server is down.

    PHOTO_CHECK=0           turns the check off (every photo counts, verdict "off")
    PHOTO_CHECK_MODEL=...   another model (default gemma4)

Privacy (USERXP.md §12): the photo goes to the AINA API for this one call, like the voice clips
already go to its Whisper; we keep nothing there. Deterministic as far as the model allows
(temperature 0). Measured by api/eval_photo_check.py.
"""
from __future__ import annotations

import json
import os
import re
import time

import random

import assistant
import enruc

# gemma4 chosen 2026-12-12 over qwen3.6 on the same 148 checks (api/runs/20261212-0705 vs -0711):
# false accepts 3% vs 6.5% (other places) and 8% vs 12.5% (archive), p50 7.4 s vs 13.0 s.
MODEL = os.getenv("PHOTO_CHECK_MODEL", "gemma4")
TIMEOUT_S = 20.0          # past this the photo counts unchecked: a child should not wait longer
# "choice" (default): the target hidden among N_CHOICES places of other vegueries, the model says
# which one the photo is (or none). "direct": "is this <place>?". Direct primes the model: told
# "Dalí museum" it described a photo of Reus giants as "giant eggs on the museum roof"
# (api/runs/20261212-0654_photo_check_qwen3.6: 16% false accepts on other places, 25% on archive).
MODE = os.getenv("PHOTO_CHECK_MODE", "choice")
N_CHOICES = 5
ENABLED = os.getenv("PHOTO_CHECK", "1") != "0"
# Both vision models on the hackathon server ALWAYS reason first (enable_thinking, /no_think and
# reasoning_effort are ignored; measured 2026-12-12: 550-1500 tokens, 5-12 s), and an answer cut
# off before its JSON comes back empty: leave plenty of room.
MAX_TOKENS = 3000

PROMPT = """You check photos for a children's game about Catalonia. The child was asked to take a
photo of this place:

  place: {name}
  town: {town}
  what to photograph: {hint}

Look at the photo. Is it a photo of THAT place (any angle, close-up or far, day or night,
people in front are fine)? Answer "yes" if you can recognise that place, "no" if it is clearly
something else (another building or place, a room, a screen, a toy, a plain colour...), and
"unsure" if it could be that place but you cannot tell (blurry, too dark, too close).

Reply with JSON only, no other text:
{{"verdict": "yes" | "no" | "unsure", "seen": "<what you see in the photo, in Catalan, 3 to 8 simple words for a 7-year-old, no article at the start>"}}"""


PROMPT_CHOICE = """You check photos for a children's game about Catalonia. A child took this photo
for one of the places below, or maybe for none of them.

{options}

Look at the photo first, then decide which place it shows (any angle, close-up or far, day or
night, people in front are fine). Only pick a place if what you see fits it; a different
building, square or landscape, a room, a screen, a toy or a drawing is "none".

Reply with JSON only, no other text:
{{"seen": "<what you see in the photo, in Catalan, 3 to 8 simple words for a 7-year-old, no article at the start>", "choice": "<letter, or none>", "sure": true | false}}"""

LETTERS = "ABCDEFGH"


def options(mission: dict) -> list[dict]:
    """
    The target plus N_CHOICES-1 missions of OTHER vegueries, in an order that depends only on the
    target (seeded by its id): the same photo always gets the same question.
    """
    rng = random.Random(mission["id"])
    others = sorted((m for m in enruc.load_missions() if m["vegueria"] != mission["vegueria"]), key=lambda m: m["id"])
    opts = rng.sample(others, N_CHOICES - 1) + [mission]
    rng.shuffle(opts)
    return opts


def parse_choice(text: str, opts: list[dict], target: dict) -> dict:
    """
    The choice answer -> {verdict, seen, choice}: picked the target -> yes (unsure if not sure);
    picked ANOTHER place -> no, even if not sure (counting those let 1 in 3 archive photos
    through, run 20261212-0658); none -> no, or unsure when the model itself is not sure.
    """
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        j = json.loads(m.group(0)) if m else {}
    except ValueError:
        j = {}
    choice = str(j.get("choice", "")).strip().strip(".").upper()
    if choice not in ("NONE",) + tuple(LETTERS[:len(opts)]):
        return {"verdict": "error", "seen": "", "raw": (text or "")[:200]}
    sure = j.get("sure") not in (False, "false", "no")
    picked = None if choice == "NONE" else opts[LETTERS.index(choice)]
    hit = picked is not None and picked["id"] == target["id"]
    if hit:
        verdict = "yes" if sure else "unsure"
    else:
        verdict = "no" if (picked is not None or sure) else "unsure"
    seen = re.sub(r"\s+", " ", str(j.get("seen", ""))).strip().rstrip(".")
    return {"verdict": verdict, "seen": seen[:80], "choice": picked["id"] if picked else "none"}


def parse(text: str) -> dict:
    """The model's JSON answer -> {verdict, seen}; anything unreadable -> verdict 'error'."""
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        j = json.loads(m.group(0)) if m else {}
    except ValueError:
        j = {}
    verdict = str(j.get("verdict", "")).strip().lower()
    if verdict not in ("yes", "no", "unsure"):
        return {"verdict": "error", "seen": "", "raw": (text or "")[:200]}
    seen = re.sub(r"\s+", " ", str(j.get("seen", ""))).strip().rstrip(".")
    return {"verdict": verdict, "seen": seen[:80]}


def check(jpeg_b64: str, mission: dict) -> dict:
    """
    -> {verdict: yes|no|unsure|error|off, seen, model, ms}. Never raises: an error is a
    verdict ('error') and the caller accepts the photo (unchecked).
    """
    if not ENABLED:
        return {"verdict": "off", "seen": "", "model": None, "ms": 0}
    if not assistant.has_key():
        return {"verdict": "error", "seen": "", "model": MODEL, "ms": 0, "error": "no AINA_API_KEY"}
    t0 = time.time()
    try:
        if MODE == "choice":
            opts = options(mission)
            text = PROMPT_CHOICE.format(options="\n".join(
                f"  {LETTERS[i]}. {o['name']} ({o['town']})" for i, o in enumerate(opts)))
        else:
            text = PROMPT.format(name=mission["name"], town=mission["town"], hint=mission["hint"])
        r = assistant.client().post("/chat/completions", timeout=TIMEOUT_S, json={
            "model": MODEL, "temperature": 0, "max_tokens": MAX_TOKENS,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": text},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + jpeg_b64}}]}]})
        r.raise_for_status()
        content = r.json()["choices"][0]["message"].get("content") or ""
        out = parse_choice(content, opts, mission) if MODE == "choice" else parse(content)
    except Exception as e:                      # network, HTTP error, odd JSON: never break the game
        out = {"verdict": "error", "seen": "", "error": repr(e)[:200]}
    return {**out, "model": MODEL, "mode": MODE, "ms": int((time.time() - t0) * 1000)}
