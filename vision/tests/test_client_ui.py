"""
Static checks on the child's screen (vision/client/index.html), the UI agreed in USERXP.md §15.

There is no browser in CI, so these tests read the page as text and lock the things a careless
edit would silently break: no emoji anywhere (the pictures are line icons and the mascot art),
the kid-facing Catalan copy, the tutorial, the grown-ups panel, every element id the script asks
for, and the rule that Enruc never cries (USERXP.md §3.2).
"""

import re
from pathlib import Path

CLIENT = Path(__file__).resolve().parents[1] / "client"
ASSETS = Path(__file__).resolve().parents[1] / "assets"
PAGE = CLIENT / "index.html"
ASK_JS = (CLIENT / "ask.js").read_text(encoding="utf-8")   # the shared voice loop
HTML = PAGE.read_text(encoding="utf-8")


def _is_emoji(ch):
    """Pictographs, dingbats, symbol arrows and the variation selector: everything we banned."""
    o = ord(ch)
    return ((0x1F000 <= o <= 0x1FAFF) or (0x2600 <= o <= 0x27BF) or (0x2B00 <= o <= 0x2BFF)
            or (0x2190 <= o <= 0x21FF) or o in (0xFE0F, 0x2049, 0x203C, 0x2122, 0x3030, 0x303D))


def test_no_emoji_anywhere():
    """Emoji are drawn by the phone, clash with the pixel-art mascot, and carry moods we do not
    choose (the crying face above all). The page draws its own icons instead (USERXP.md §15.1)."""
    found = {}
    for n, line in enumerate(HTML.splitlines(), 1):
        for ch in line:
            if _is_emoji(ch):
                found.setdefault(ch, n)
    assert not found, f"emoji on the child's screen: {found}"


def test_enruc_never_cries():
    """No tear, no grey filter, no mood emoji: §3.2 (a 6-year-old blames themselves)."""
    assert "enruc-tear" not in HTML
    assert "grayscale" not in HTML
    assert "MOOD_FACE" not in HTML, "the mascot's own drawing shows the mood; no face chip"
    trist = re.search(r"#enruc\.trist #enruc-body \{([^}]*)\}", HTML).group(1)
    assert "filter" not in trist, "the sad look is droopy, not grey"


def test_pictures_are_icons_or_mascot():
    """Every svg("name") exists in ICON, and every mascot file is really in vision/assets/."""
    icons = set(re.findall(r"^\s*(\w+):\s*'<", HTML, re.M))
    used = set(re.findall(r'\bsvg\("(\w+)"', HTML))                 # drawn directly
    used |= set(re.findall(r'\bicon: "(\w+)"', HTML))                # button bar
    used |= set(re.findall(r'\bico: "(\w+)"', HTML))                 # ribbon hints
    for table in ("NEED_ICON", "ENRUC_CUE"):                          # need chips, activity cue
        body = re.search(rf"const {table} = \{{(.*?)\}};", HTML, re.S).group(1)
        used |= set(re.findall(r':\s*"(\w+)"', body))
    assert used, "the page draws its pictures with svg()"
    assert used <= icons, f"icons used but not drawn: {sorted(used - icons)}"
    assert len(used) >= 20, "most of the icon set is in use; drop what nothing draws"
    paths = set(re.findall(r'"(/assets/enruc_[\w.]+)"', HTML))
    paths |= set(re.findall(r"src='(/assets/enruc_[\w.]+)'", HTML))
    paths |= set(re.findall(r'src="(/assets/enruc_[\w.]+)"', HTML))
    assert paths, "the mascot art is what the page shows instead of an emoji"
    for p in paths:
        assert (ASSETS / Path(p).name).exists(), f"missing mascot art: {p}"
    assert "const CAT_PATH" in HTML and "function catMap" in HTML


def test_one_instruction_at_a_time():
    """Every hint("key") the script uses exists in HINTS, with a picture and a sentence."""
    hints = re.search(r"const HINTS = \{(.*?)\n\};", HTML, re.S).group(1)
    keys = dict(re.findall(r'^\s*(\w+):\s*\{ ico: "(\w*)"', hints, re.M))
    used = set(re.findall(r'\bhint\("(\w+)"', HTML))
    assert used, "the ribbon is written only through hint()"
    assert used <= set(keys), f"hint() keys with no copy: {sorted(used - set(keys))}"
    assert {"guide", "place", "ready", "story", "question", "lost"} <= set(keys)
    assert all(keys.values()), "every instruction carries an icon for non-readers"


def test_kid_copy_is_catalan_not_dev_speak():
    """The labels the child sees are Catalan; the English dev controls are off their screen."""
    for gone in ('["Align"', '"Reset guide"', '"Re-align"', '"Mode: Bases"', '"Debug: off"',
                 '"Place a figurine on a vegueria."', '"Lost — point the camera back'):
        assert gone not in HTML, f"dev-speak still on the kid's screen: {gone}"
    for wanted in ('"Encaixa!"', '"Som-hi!"', '"Una altra figura"'):
        assert wanted in HTML


def test_tutorial_is_there_and_replayable():
    """Five cards, one sentence each, a first-run flag and the ? button that replays it."""
    cards = re.search(r"const TUT = \[(.*?)\n\];", HTML, re.S).group(1)
    texts = re.findall(r'text:\s*"([^"]+)"', cards)
    assert len(texts) >= 4, "the tutorial needs a card per step of the loop"
    assert all(len(t) < 120 for t in texts), "one short sentence per card (non-readers listen)"
    assert cards.count("art: () =>") + cards.count("ruc: true") >= len(texts), "every card has a picture"
    assert 'id="tut"' in HTML and 'id="tut-next"' in HTML and 'id="tut-skip"' in HTML
    assert "enruc_tut_v1" in HTML and "function tutWanted()" in HTML
    assert 'id="help"' in HTML and "tutOpen()" in HTML


def test_grown_ups_panel_keeps_every_function():
    """Nothing was dropped: the adult controls moved to #grown, not away."""
    assert 'id="grown"' in HTML
    panel = re.search(r"function grownRender\(\) \{(.*?)\n\}", HTML, re.S).group(1)
    for wanted in ("Detecció", "Capes de proves", "encaixar el mapa", "Calibratge"):
        assert wanted in panel, f"the grown-ups panel lost {wanted}"
    assert "GROWN_MS" in HTML, "the panel opens on a long press, not on a tap"


def test_every_element_the_script_asks_for_exists():
    for el_id in set(re.findall(r'getElementById\("([\w-]+)"\)', HTML)):
        assert f'id="{el_id}"' in HTML, f"missing element #{el_id}"


def test_big_targets_and_one_font():
    """Sticker design system (§15.1): tokens present, the big action is the tallest thing."""
    for token in ("--ink:", "--sun:", "--leaf:", "--pop:", "--kidfont:"):
        assert token in HTML
    assert "Fredoka" in HTML
    bar = re.search(r"#bar button \{(.*?)\}", HTML, re.S).group(1)
    assert "min-height: 60px" in bar
    ok = re.search(r"#bar button\.ok \{(.*?)\}", HTML, re.S).group(1)
    assert "min-height: 72px" in ok


# --------------------------------------------------------------------------- #
# Asking out loud (the mic -> /assistant/listen loop)
# --------------------------------------------------------------------------- #
def test_the_mic_asks_through_the_shared_module():
    """The page wires mic.js to client/ask.js; the loop itself is not reimplemented here."""
    assert "onAsk: ASK && meId ? askEnruc : null" in HTML
    assert 'import("/client/ask.js")' in HTML and "mod.createAsk({" in HTML
    # The request itself belongs to ask.js: no code here names the endpoint (the header comment
    # that explains the flow may, so the comments are stripped before looking).
    code = HTML
    for pat in (r"<!--.*?-->", r"/\*.*?\*/"):      # the page's doc block and CSS comments
        code = re.sub(pat, "", code, flags=re.S)
    code = re.sub(r"//.*", "", code)
    assert "/assistant/listen" not in code
    page_cbs = re.search(r"asker = mod\.createAsk\(\{(.*?)\n  \}\);", HTML, re.S).group(1)
    assert "user: () => meId" in page_cbs
    assert "confirmed.hit.veg" in page_cbs, "the answer stays in the vegueria he points at"
    assert "mic.hold(on)" in page_cbs, "the module mutes the mic through the page"
    assert "askSeq === narrSeq" in page_cbs, "a turn the kid walked away from is abandoned"


def test_the_shared_loop_fills_the_wait_and_never_doubles_up():
    """What is easy to get wrong lives in one file now: check it there."""
    assert "export const FILLER_MAX = 2" in ASK_JS, "he fills a wait, he does not babble"
    fill = re.search(r"async function fill\(pending\) \{(.*?)\n  \}", ASK_JS, re.S).group(1)
    assert "pending.done" in fill, "he stops as soon as the answer is in"
    assert "/assistant/enruc/thinking" in ASK_JS and "async function preload()" in ASK_JS
    assert "asker.preload();" in HTML, "the lines are fetched before anyone talks"


def test_the_shared_loop_mutes_the_mic_and_always_releases_it():
    ask = re.search(r"async function ask\(wav, seg\) \{(.*?)\n  \}", ASK_JS, re.S).group(1)
    assert "o.mute(true);" in ask
    assert "finally {" in ask and "o.mute(false);" in ask, "a stuck mute is a dead mic"
    assert "Promise.all([req, fill(pending)])" in ask, "the answer waits for the line he is on"
    assert "/assistant/transcribe" not in ASK_JS, "finals are transcribed once, by /listen"


def test_the_voice_activities_say_what_he_is_doing():
    """listening / thinking are real activities with a cue and a ribbon line (USERXP.md §3.1)."""
    assert '"listening"' in HTML and '"thinking"' in HTML
    assert 'listening: "ear"' in HTML and 'thinking: "bubble"' in HTML
    assert 'act === "listening" ? "listen"' in HTML and 'act === "thinking" ? "think"' in HTML
    for key in ("listen", "think", "photo"):
        assert re.search(rf"\n  {key}: *\{{ ico:", HTML), f"no ribbon line for {key}"


# --------------------------------------------------------------------------- #
# After a story he asks whether the kid has a doubt (and his own question waits)
# --------------------------------------------------------------------------- #
def test_he_invites_a_question_after_the_story():
    inv = re.search(r"async function enrucInvite\(h, seq\) \{(.*?)\n\}", HTML, re.S).group(1)
    assert "h.invite" in inv, "the line comes from the server (api/enruc_lines.txt [invite])"
    assert 'enrucTo("listening")' in inv
    assert 'micBtn.classList.add("pulse")' in inv, "the mic glows: a non-reader sees what to press"
    assert "INVITE_MS" in HTML and "micSpeaking" in inv, "the wait holds while the kid is talking"


def test_he_only_invites_where_the_kid_can_actually_answer():
    inv = re.search(r"async function enrucInvite\(h, seq\) \{(.*?)\n\}", HTML, re.S).group(1)
    assert 'if (!ASK || !h.invite || micBtn.style.display === "none") return false;' in inv, \
        "&ask=0 or no mic button at all: he must not offer what the screen cannot do"
    assert "micStartedAt > opened" in inv, \
        "a kid who switches the mic on because he asked gets the full window from then"


def test_his_own_question_is_deferred_not_dropped():
    """The kid's doubt is answered first; his quiz comes after, asked from the ask flow."""
    assert "let enrucQuizWaiting = null;" in HTML
    assert "async function enrucAskQuiz(h, seq)" in HTML
    state = re.search(r"state: s => \{(.*?)\n    \},", HTML, re.S).group(1)
    assert "enrucAskQuiz(pending, askSeq)" in state
    place = re.search(r"async function enrucPlace\(vegName, fig\) \{(.*?)\n\}", HTML, re.S).group(1)
    assert "if (await enrucInvite(h, seq)) return;" in place
    assert place.index("enrucInvite") < place.index("enrucAskQuiz"), "the doubt comes first"
