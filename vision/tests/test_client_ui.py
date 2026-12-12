"""
Static checks on the child's screen (vision/client/index.html), the UI agreed in USERXP.md §15.

There is no browser in CI, so these tests read the page as text and lock the things a careless
edit would silently break: no emoji anywhere (the pictures are line icons and the mascot art),
the kid-facing Catalan copy, the tutorial, the grown-ups panel, every element id the script asks
for, and the rule that Enruc never cries (USERXP.md §3.2).
"""

import re
from pathlib import Path

import pytest

CLIENT = Path(__file__).resolve().parents[1] / "client"
ASSETS = Path(__file__).resolve().parents[1] / "assets"
PAGE = CLIENT / "index.html"
# The shared voice loop. Commit 1b1d2d9 wired the page to it but never added the file, so the
# mic is hidden behind &mic=1 and the tests that read ask.js skip until it is committed.
ASK_PATH = CLIENT / "ask.js"
ASK_JS = ASK_PATH.read_text(encoding="utf-8") if ASK_PATH.exists() else ""
needs_ask_js = pytest.mark.skipif(not ASK_PATH.exists(), reason="client/ask.js not committed yet")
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
    # The request itself belongs to ask.js (the header comment may still name the endpoint).
    # (FormData itself is fine: the landmark calibration upload, sendCalib, uses one.)
    assert 'fd.append("audio"' not in HTML and 'append("audio"' not in HTML
    page_cbs = re.search(r"asker = mod\.createAsk\(\{(.*?)\n  \}\);", HTML, re.S).group(1)
    assert "user: () => meId" in page_cbs
    assert "confirmed.hit.veg" in page_cbs, "the answer stays in the vegueria he points at"
    assert "mic.hold(on)" in page_cbs, "the module mutes the mic through the page"
    assert "askSeq === narrSeq" in page_cbs, "a turn the kid walked away from is abandoned"


@needs_ask_js
def test_the_shared_loop_fills_the_wait_and_never_doubles_up():
    """What is easy to get wrong lives in one file now: check it there."""
    assert "export const FILLER_MAX = 2" in ASK_JS, "he fills a wait, he does not babble"
    fill = re.search(r"async function fill\(pending\) \{(.*?)\n  \}", ASK_JS, re.S).group(1)
    assert "pending.done" in fill, "he stops as soon as the answer is in"
    assert "/assistant/enruc/thinking" in ASK_JS and "async function preload()" in ASK_JS
    assert "asker.preload();" in HTML, "the lines are fetched before anyone talks"


@needs_ask_js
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
# The three screens: Home -> Map setup -> Play (USERXP.md §15.1, decided 2026-12-12)
# --------------------------------------------------------------------------- #
def _fn(name):
    """Body of a top-level `function name(...) {` in the page, up to its closing brace."""
    m = re.search(rf"\n(?:async )?function {name}\([^)]*\) \{{(.*?)\n\}}", HTML, re.S)
    assert m, f"function {name} not found"
    return m.group(1)


def test_home_is_the_first_screen_and_the_camera_waits_for_juguem():
    """The page opens on Home, not on the camera: getUserMedia lives in startCamera only."""
    assert 'id="home"' in HTML and 'id="home-play"' in HTML
    main = _fn("main")
    assert 'showScreen("home")' in main
    assert "getUserMedia" not in main, "the camera starts on Juguem!, not on page load"
    assert "getUserMedia" in HTML[HTML.index("function startCamera()"):HTML.index("async function goSetup")]
    play = _fn("playTap")
    assert "unlockAudio()" in play and "startCamera()" in play


def test_cover_comes_first_and_any_tap_leaves():
    """The cover (title, one line, still ruquet) is up from the first paint, has no buttons (the
    whole card is the target), unlocks the audio on its tap, and the first-run tutorial waits
    for it instead of opening under it."""
    m = re.search(r'<div id="cover"([^>]*)>(.*?)\n</div>', HTML, re.S)
    assert m, "the cover is missing"
    attrs, body = m.groups()
    assert "hidden" not in attrs, "the cover must be visible before any script runs"
    assert "Enruca't" in body and "Descobreix Catalunya" in body
    assert "enruc_ruquet.png" in body and "_talk" not in body, "the still ruquet: he does not talk here"
    assert "<button" not in body, "any tap leaves the cover: no button competes with it"
    close = _fn("coverClose")
    assert "unlockAudio()" in close and "maybeTut()" in close
    assert 'QS.get("splash") === "0"' in HTML
    main = _fn("main")
    assert "tutOpen()" not in main and "maybeTut()" in main, "the tutorial must wait for the cover"
    assert "coverEl.hidden" in _fn("maybeTut")
    assert "cover" not in _fn("goHome"), "Casa goes to Home, never back to the cover"


def test_who_plays_picker_remembers_the_child():
    """No ?user= and nobody saved -> "Qui juga?" from /users; the choice is kept on the phone."""
    assert "Qui juga?" in HTML and 'id="home-kids"' in HTML
    assert '"/users?limit=200"' in HTML
    assert 'const USER_KEY = "enruc_user"' in HTML
    assert "localStorage.setItem(USER_KEY" in _fn("pickKid")
    load = _fn("loadApi")
    assert load.index('"user"') < load.index("USER_KEY"), "?user= on the link wins over the saved child"


def test_every_camera_screen_has_a_way_home():
    """Setup, Play and the story screen all carry Casa in the bar (the story screen once the
    story is told); the board no longer takes photos (they belong to the travel missions)."""
    setmode = _fn("setMode")
    assert setmode.count("CASA()") >= 2, "Casa in the setup bar and in the play bar"
    assert '"Mapa"' in setmode, "re-align is labelled, not a bare icon"
    done = _fn("storyBar")
    assert "CASA()" in done and '"Una altra figura"' in done
    assert '"Foto"' not in done and "photoTap" not in done, "no photo button on the board"
    assert "storyBar()" in HTML[HTML.index("function enrucTo("):HTML.index("function enrucSay(")]
    assert "function goHome()" in HTML and 'showScreen("home")' in _fn("goHome")


def test_story_screen_puts_the_camera_away():
    """After Som-hi! the story is told on #tale (text, archive photos, his voice), not over the
    camera; the loop stops drawing the camera and the question lives on that screen."""
    assert 'id="tale"' in HTML and 'id="tale-photos"' in HTML and 'id="tale-text"' in HTML
    assert 'm === "story" ? (ENRUC ? "tale" : "play")' in HTML, "story mode = the story screen"
    assert "taleOpen(confirmed.hit, confirmed.fig)" in _fn("confirmChoice")
    assert 'screen === "tale"' in _fn("loop")
    tale = HTML[HTML.index('<div id="tale"'):HTML.index("</div>\n</div>", HTML.index('<div id="tale"'))]
    assert 'id="enruc-quiz"' in tale, "the question is asked on the story screen"
    assert "taleStory(j.story" in _fn("enrucPlace"), "the story text goes to the story card"
    # Archive photos of this place AND this figurine's theme, with their archive named.
    photos = _fn("taleShowPhotos")
    assert "p.culture_type === culture" in photos and "p.archive" in photos


def test_question_waits_for_ready():
    """"Estàs preparat per a la pregunta?" comes before the question: the quiz cards appear only
    after its green button (taleReady resolves true)."""
    assert "Estàs preparat per a la pregunta?" in HTML
    place = _fn("enrucPlace")
    ready = place.index("await taleReady(seq)")
    # The quiz itself moved into enrucAskQuiz, so that the child's own question can be answered
    # first and his asked afterwards; the order it is called in is what matters here.
    assert ready < place.index("enrucAskQuiz(h, seq)"), "no question before the child is ready"
    quiz = _fn("enrucAskQuiz")
    assert "enrucQuizButtons(h.quiz)" in quiz
    assert 'taleStage = "ready"' in place and 'taleStage = "quiz"' in quiz


def test_pause_does_not_end_the_story():
    """Pausa holds the story (narrHeld): playBlob must not treat it as the end of the clip."""
    assert "!narrHeld" in HTML[HTML.index("function playBlob("):HTML.index("async function enrucSpeak(")]
    assert "narrHeld" in _fn("stopStory")


def test_figurines_have_their_own_drawing():
    """Wherever the page means the figurine (tutorial, pill, chips, story header) it draws
    figura(), which falls back to the mascot until vision/assets/figura_<slug>.png exists."""
    assert "function figura(slug" in HTML and "onerror=" in _fn("figura")
    for slug in ("casteller", "gegant", "llibre"):
        assert f'"/assets/figura_{slug}.png"' in HTML
    assert 'figura("casteller") + figura("gegant") + figura("llibre")' in HTML, "tutorial card 3"
    assert "figura(fig)" in _fn("nameHtml") and "figura(slug)" in _fn("chips")
    assert "figura(fig)" in _fn("taleOpen")


@pytest.mark.parametrize("slug", ["casteller", "gegant", "llibre"])
def test_figurine_art_file(slug):
    """The drawings are made outside the repo (prompts in PROJECT.md); until one lands, skip."""
    art = ASSETS / f"figura_{slug}.png"
    if not art.exists():
        pytest.skip(f"vision/assets/figura_{slug}.png not drawn yet (the mascot stands in)")
    assert art.stat().st_size > 1000


def test_no_floating_tools_on_the_camera():
    """The photo button moved into the bar; Enruc's needs and XP moved to Home."""
    assert 'id="photo"' not in HTML, "no floating photo button"
    assert 'id="enruc-needs"' not in HTML and 'id="enruc-xp"' not in HTML
    assert 'id="home-needs"' in HTML and 'id="home-level"' in HTML
    assert re.search(r'body\[data-screen="setup"\] #enruc', HTML), "Map setup shows no Enruc"


def test_the_mic_can_still_be_turned_off():
    """
    It was off unless the link had &mic=1, while client/ask.js was missing. Now it is on, and
    &mic=0 is the escape hatch: the demo must be able to run with no microphone at all.
    """
    assert 'const MIC = QS.get("mic") !== "0"' in HTML
    assert "const ASK = ENRUC && MIC" in HTML
    assert 'if (!MIC) micBtn.style.display = "none"' in HTML


def test_cv_pauses_off_the_play_screen():
    """Home covers the camera: no frames to the server, no hand model, no stray events."""
    assert 'screen !== "play"' in _fn("sendFrame")
    assert 'screen === "home"' in _fn("loop")
    assert 'screen === "play"' in _fn("playing")


def test_announcement_on_the_camera():
    """Enruc announces a new stable pair on the camera (before Som-hi!); Som-hi! reuses that
    answer (preview) instead of announcing twice."""
    assert "enrucAnnounce(hit.veg, fig)" in _fn("showStable")
    ann = _fn("enrucAnnounce")
    assert 'mode !== "point"' in ann and "placeFetch(" in ann
    place = _fn("enrucPlace")
    assert "preview.pair === pair" in place and "if (!pre) await enrucSpeak(j.say" in place


def test_photos_only_when_the_round_is_over():
    """No photos during the story or the question: taleOutro shows them when the round ends,
    with the reminder to upload your own."""
    assert "taleShowPhotos" not in _fn("taleOpen")
    assert "taleOutro()" in HTML[HTML.index("function enrucTo("):HTML.index("function enrucSay(")]
    assert "recorda't de penjar les teves" in HTML
    tale = HTML[HTML.index('<div id="tale"'):]
    assert tale.index('id="enruc-quiz"') < tale.index('id="tale-photos"'), "photos under the question"


def test_home_offers_both_modes():
    """Home: Històries (the board, green) and Viatges (the travel map, blue)."""
    assert 'id="home-play"' in HTML and 'id="home-trips"' in HTML
    assert '"<span>Històries</span>"' in HTML and '"<span>Viatges</span>"' in HTML
    assert '"<span>Juguem!</span>"' not in HTML, "the board button is called Històries now"
    cards = re.search(r"const TUT = \[(.*?)\n\];", HTML, re.S).group(1)
    assert any("Viatges" in s for s in re.findall(r'text:\s*"([^"]+)"', cards)), "the tutorial names Viatges"


def test_travel_map_never_starts_the_camera():
    """Viatges works without the board: no camera, no CV, no camera overlays on its screen."""
    for fn in ("tripsOpen", "tripsRender", "tripSelect", "missionOpen"):
        body = _fn(fn)
        assert "startCamera" not in body and "getUserMedia" not in body, fn
    assert 'screen === "trips"' in _fn("loop")
    assert 'classList.toggle("nocam", s === "tale" || s === "trips")' in _fn("showScreen")


def test_locked_region_explains_instead_of_opening_a_mission():
    """Stage 0 (no story of it heard yet): Enruc says why, and no mission opens."""
    sel = _fn("tripSelect")
    locked = sel.index("if (v.stage === 0) {")
    assert locked < sel.index("missionOpen(v, m)") and "return;" in sel[locked:sel.index("missionOpen(v, m)")]
    assert "TRIP_LOCKED" in sel


def test_mission_picker_opens_inside_the_tap():
    """The file picker only opens from a tap: missionPick() calls click() with no await before it."""
    pick = _fn("missionPick")
    assert "missionFile.click()" in pick and "await" not in pick
    go = HTML[HTML.index('getElementById("tale-go").addEventListener'):]
    go = go[:go.index("});")]
    assert "missionPick()" in go and "await" not in go
    assert 'enrucPost("mission"' in HTML


def test_rejected_photo_offers_a_retry_and_keeps_the_mission_open():
    """kind "nomatch" (photo_check said it is another place): no tick, Enruc's line, Torna-ho a provar."""
    change = HTML[HTML.index('missionFile.addEventListener("change"'):]
    change = change[:change.index("\n});")]
    nomatch = change[change.index('if (j.kind === "nomatch")'):]
    nomatch = nomatch[:nomatch.index("return;")]
    assert '"Torna-ho a provar"' in nomatch and 'tripStage = "ready"' in nomatch
    assert "m.done = true" not in nomatch and "confetti" not in nomatch
    assert change.index('if (j.kind === "nomatch")') < change.index("m.done = true")


def test_mission_photo_can_be_changed():
    """A done mission offers Canvia la foto (ready card when reopened, a button under the photo
    after uploading); both open the picker straight from the tap."""
    assert '"Canvia la foto"' in _fn("missionReady")
    btns = _fn("missionPhotoButtons")
    assert "Canvia la foto" in btns and "missionPick()" in btns
    assert "await" not in btns[btns.index("Canvia la foto"):].split("\n")[0]   # picker inside the tap


def test_travel_map_has_no_empty_bubble_and_no_title():
    """2026-12-12 feedback: no empty speech bubble before Enruc talks, no 'Viatges' title on the map."""
    assert "#trips-say:empty" in HTML and 'id="trips-head"' not in HTML


def test_first_wrong_answer_asks_to_try_again():
    """kind "retry" from /enruc/answer: the tapped card goes red, the question stays open, no answer shown."""
    fn = _fn("enrucAnswer")
    retry = fn[fn.index('if (j.kind === "retry")'):]
    retry = retry[:retry.index("return;")]
    assert "enrucQuiz = quiz" in retry and 'classList.add("wrong")' in retry and "right" not in retry
    assert fn.index('if (j.kind === "retry")') < fn.index('classList.add("right")')


def test_photo_check_shows_a_checking_popup():
    """'Comprovant la foto...' with a wheel of dots while the check runs; hidden on every way out."""
    assert 'id="checking"' in HTML and "Comprovant la foto" in HTML and HTML.count("<i></i>") >= 8
    change = HTML[HTML.index('missionFile.addEventListener("change"'):]
    change = change[:change.index("\n});")]
    assert change.index("checkingShow(\"data:") < change.index('enrucPost("mission"') < change.index("checkingShow(null)")
    assert "checkingShow(null)" in _fn("goHome")



def test_delete_a_mission_photo_asks_first():
    """Esborra la foto -> 'Segur?' in the same row (no native confirm); only 'Sí' calls the API."""
    btns = _fn("missionPhotoButtons")
    assert '"Esborra"' in btns and "Segur que l'esborrem?" in btns and not re.search(r"(?<![\w.])confirm\(", btns)
    assert "mission/delete" not in btns and btns.index('"Sí"') < btns.index("missionDelete(")
    dele = _fn("missionDelete")
    assert 'enrucPost("mission/delete"' in dele and "m.done = false" in dele and '"Puja la foto"' in dele


def test_home_play_buttons_share_one_size():
    """Històries and Viatges: the two ways to play, the same size."""
    assert "#home-play, #home-trips { min-height: 72px; font-size: 26px; }" in HTML
    trips = HTML[HTML.index("  #home-trips { width: 100%"):]
    assert "min-height" not in trips[:trips.index("}")] and "font-size" not in trips[:trips.index("}")]


def test_tutorial_ends_on_conquest_and_growing():
    cards = re.search(r"const TUT = \[(.*?)\n\];", HTML, re.S).group(1)
    texts = re.findall(r'text:\s*"([^"]+)"', cards)
    assert len(texts) == 7 and texts[5].startswith("Per acabar de conquerir") and "creixeré" in texts[6]


# --------------------------------------------------------------------------- #
# After a story he asks for the kid's doubts, while the ready card waits
# --------------------------------------------------------------------------- #
def test_he_invites_a_question_on_the_ready_card():
    """
    The invitation rides on the "Som-hi!" wait (USERXP.md §8 and §15.2 in one): his line and
    READY_LINE are said together, so there is no timer that can cut a child off mid-sentence.
    """
    place = re.search(r"async function enrucPlace\(vegName, fig\) \{(.*?)\n\}", HTML, re.S).group(1)
    assert "const line = enrucInvite(h) ? h.invite + \" \" + READY_LINE : READY_LINE;" in place
    assert "const ready = await taleReady(seq);" in place and "enrucInviteEnd();" in place
    assert place.index("enrucInvite(h)") < place.index("enrucAskQuiz"), "the doubt comes first"
    assert "INVITE_MS" not in HTML, "the ready card is the wait; no timer of its own"


def test_he_only_invites_where_the_kid_can_actually_answer():
    inv = re.search(r"function enrucInvite\(h\) \{(.*?)\n\}", HTML, re.S).group(1)
    assert 'if (!ASK || !h.invite || micBtn.style.display === "none") return false;' in inv, \
        "&ask=0, &mic=0, or mic.js failed: he must not offer what the screen cannot do"
    assert 'micBtn.classList.add("pulse")' in inv, "the mic glows: a non-reader sees what to press"
    assert "h.invite" in inv, "the line comes from the server (api/enruc_lines.txt [invite])"


def test_his_own_question_is_deferred_not_dropped():
    """The kid's doubt is answered first; his quiz follows, asked from the voice loop's idle."""
    assert "let enrucQuizWaiting = null;" in HTML
    assert "async function enrucAskQuiz(h, seq)" in HTML
    state = re.search(r"state: \(s, j\) => \{(.*?)\n    \},", HTML, re.S).group(1)
    assert "enrucAskQuiz(pending, askSeq)" in state
    end = re.search(r"function enrucInviteEnd\(\) \{(.*?)\n\}", HTML, re.S).group(1)
    assert "enrucQuizWaiting = null;" in end and 'classList.remove("pulse")' in end


def test_the_mic_is_on_again_now_that_the_loop_is_committed():
    """It was behind &mic=1 only while client/ask.js was missing; &mic=0 still turns it off."""
    assert (CLIENT / "ask.js").exists()
    assert 'const MIC = QS.get("mic") !== "0";' in HTML


def test_the_mic_is_on_every_screen_where_enruc_is():
    """The menus had left it on the camera only, so he asked for doubts nobody could answer."""
    assert 'body:not([data-screen="play"]) #mic' not in HTML
    hidden = re.search(r"body\.nocam #banner,(.*?)\{ display: none", HTML, re.S).group(1)
    assert "#mic" not in hidden and "#caption" not in hidden


def test_talking_to_him_never_strands_the_round():
    """A spoken question interrupts: his quiz is kept, and a mission still gets its photo button."""
    ask = re.search(r"async function askEnruc\(wav, seg\) \{(.*?)\n\}", HTML, re.S).group(1)
    assert ask.index("askThen = ") < ask.index("stopStory()"), "stopping the round clears his quiz"
    assert 'tripStage === "sending") { micNow("busy", 4000); return; }' in ask, "a photo being checked is not dropped"
    state = re.search(r"state: \(s, j\) => \{(.*?)\n    \},", HTML, re.S).group(1)
    assert "missionReady(tripMission, askSeq, askSafe)" in state


def test_the_mic_always_says_what_it_is_doing():
    """Nobody could tell "processing" from "ignored": every outcome has a line on screen."""
    says = re.search(r"const MIC_SAYS = \{(.*?)\};", HTML, re.S).group(1)
    for state in ("listening", "speaking", "sent", "answer", "short", "quiet", "unheard", "fail", "dead"):
        assert f"{state}:" in says and re.search(rf'micNow\("{state}"', HTML), state
    assert "Has dit: «${text}»" in HTML, "the child sees what was understood"


def test_an_insult_makes_him_sad_and_sleepy_but_never_blocks_the_round():
    nap = re.search(r"async function enrucNap\(pending, seq\) \{(.*?)\n\}", HTML, re.S).group(1)
    assert 'enrucTo("dozing")' in nap and "enrucAskQuiz(pending, seq)" in nap and "missionReady(" in nap
    assert 'j.action === "insulted"' in HTML and "enrucHurt = false;" in _fn("enrucActive")
