"""
Tests for Enruc, slice 1 = the home loop of USERXP.md §2 (api/enruc.py logic + the
/assistant/enruc/* endpoints in api/main.py): announce (figura, vegueria) -> story (never locked,
unheard first) -> one question after it -> tapped answer.

Pure tests (needs, quizzes, answer matching, decision) need nothing. Endpoint tests run against
the throwaway database `ainahack_test` on the local MongoDB and are skipped without it. No AINA
calls: the API key is blanked (answers are taps, so nothing needs a model).
Quizzes and line variants are seeded inside enruc.py (enruc.SEED), so results are repeatable.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from bson import ObjectId
from pymongo import MongoClient
from pymongo.errors import PyMongoError

import assistant
import enruc
import enruc as E   # alias used by the filler tests below

TEST_DB = "ainahack_test"

# A story in the stored Mongo shape: two places and two years that appear in its text, one
# place (Reus) that only appears in the facts (the review deleted its sentence).
STORY = {
    "_id": "S1", "title": "Castells de Valls",
    "content": ("Imagina't una plaça plena de gent a Valls.\n\n"
                "A l'any 1970, a Valls, la colla va fer un castell molt alt davant de tothom.\n\n"
                "L'any 1985 els castellers de Tarragona van ballar a la plaça de la Font."),
    "facts": [{"text": "Castell", "lloc": "Valls", "any": 1970},
              {"text": "Ball", "lloc": "Tarragona", "any": 1985},
              {"text": "Esborrat", "lloc": "Reus", "any": 1999}],
}
POOL = ["Valls", "Tarragona", "Reus", "Sort", "Berga", "Fatarella, la"]


# ------------------------------------------------------------------------------------------
# Needs and mood (slice 2)
# ------------------------------------------------------------------------------------------
T0 = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
FILL = {"historia": 100.0, "joc": 100.0, "foto": 100.0}


def test_need_levels_linear_capped_and_never_fed_is_full(monkeypatch):
    last = {"historia": T0, "joc": T0 - timedelta(seconds=50), "foto": None}
    assert enruc.need_levels(last, T0, FILL) == {"historia": 0, "joc": 50, "foto": 100}
    monkeypatch.setattr(enruc, "ACTIVE_NEEDS", ("historia", "joc"))   # ENRUC_NEEDS=historia,joc
    assert enruc.need_levels(last, T0, FILL) == {"historia": 0, "joc": 50}
    monkeypatch.undo()
    assert enruc.need_levels({"historia": T0 - timedelta(seconds=900)}, T0, FILL)["historia"] == 100


def test_mood_worst_need_and_hello():
    assert enruc.mood({"historia": 10, "joc": 20, "foto": 49}) == "content"
    assert enruc.mood({"historia": 10, "joc": 79, "foto": 0}) == "normal"
    assert enruc.mood({"historia": 80, "joc": 0, "foto": 0}) == "trist"
    assert enruc.worst_need({"historia": 30, "joc": 90, "foto": 90}) == "joc"      # tie -> order
    assert enruc.hello_line("Laia", {"historia": 0, "joc": 0, "foto": 0}).startswith("Hola Laia! Sóc l'Enruc")
    sad = enruc.hello_line("Laia", {"historia": 0, "joc": 0, "foto": 100})
    assert "T'he trobat a faltar" in sad and "foto" in sad


# ------------------------------------------------------------------------------------------
# Quizzes
# ------------------------------------------------------------------------------------------
def test_quizzes_only_from_story_sentences():
    qs = enruc.build_quizzes(STORY, POOL)
    keys = {q.key for q in qs}
    assert "S1:lloc:valls" in keys and "S1:lloc:tarragona" in keys
    assert "S1:any:1970" in keys and "S1:any:1985" in keys
    assert not any("reus" in k or "1999" in k for k in keys)        # not in the text -> no quiz
    assert all(not q.sentence.startswith("Imagina") for q in qs)    # skipped opening
    assert qs[0].kind == "lloc"                                     # places first


def test_quiz_options_are_valid_and_deterministic():
    a = enruc.build_quizzes(STORY, POOL)
    b = enruc.build_quizzes(STORY, POOL)
    assert [q.options for q in a] == [q.options for q in b]          # seeded
    for q in a:
        assert len(q.options) == 3 and len({enruc.norm(o) for o in q.options}) == 3
        ans = q.options[q.answer]
        assert "___" in q.sentence and ans not in q.sentence
        if q.kind == "lloc":
            # no wrong option may be in the sentence (it would give the answer away / be ambiguous)
            assert all(enruc.norm(o) not in enruc.norm(q.sentence) for o in q.options)
            assert "un lloc" in q.spoken
        else:
            assert "un cert any" in q.spoken and all(int(o) <= enruc.CURRENT_YEAR for o in q.options)


def test_fix_place_and_vegueria_articles():
    assert enruc.fix_place("Fatarella, la") == "la Fatarella"
    assert enruc.fix_place("Espluga, l'") == "l'Espluga"
    assert enruc.veg_forms("Penedès")["a_veg"] == "al Penedès"
    assert enruc.veg_forms("Terres de l'Ebre")["de_veg"] == "de les Terres de l'Ebre"
    assert enruc.veg_forms("Ponent")["a_veg"] == "a Ponent"


def test_question_speech_has_sentence_and_letters():
    q = enruc.build_quizzes(STORY, POOL)[0]
    s = enruc.question_speech(q)
    assert s.startswith("Ara una pregunta!") and "un lloc" in s
    assert "A, " in s and "B, " in s and "C, " in s


def test_written_questions_replace_the_automatic_ones():
    """A story with its own questions asks those (right answer shuffled), not places or years."""
    own = {**STORY, "questions": [{"ask": "De quin color és?", "options": ["rosa", "verd", "blau"]},
                                  {"ask": "I la faixa?", "options": ["rosa", "negra", "blanca"]}]}
    qs = enruc.build_quizzes(own, POOL)
    assert [q.sentence for q in qs] == ["De quin color és?", "I la faixa?"]   # same answer, both kept
    assert all(q.kind == "text" and q.options[q.answer] == "rosa" for q in qs)
    assert qs[0].options == enruc.build_quizzes(own, POOL)[0].options         # seeded
    s = enruc.question_speech(qs[0])
    assert s.startswith("Ara una pregunta! De quin color és? A, ") and "Et vaig dir" not in s


def test_pick_question_prefers_unsolved():
    qs = enruc.build_quizzes(STORY, POOL)
    assert enruc.pick_question(qs, set()) is qs[0]
    assert enruc.pick_question(qs, {qs[0].key}) is qs[1]
    assert enruc.pick_question(qs, {q.key for q in qs}) is qs[0]     # all solved: ask again
    assert enruc.pick_question([], set()) is None


# ------------------------------------------------------------------------------------------
# Tapped answers
# ------------------------------------------------------------------------------------------
def test_verdict_and_lines_always_give_the_answer():
    q = enruc.build_quizzes(STORY, POOL)[0]
    right = q.options[q.answer]
    assert enruc.verdict(q.answer, q) == "correct"
    assert enruc.verdict((q.answer + 1) % 3, q) == "wrong"
    assert enruc.verdict(enruc.DONT_KNOW, q) == "dont_know"
    for kind in ("correct", "wrong", "dont_know"):
        assert right in enruc.verdict_line(kind, q, key="k")
    assert enruc.verdict_line("wrong", q, key="k").startswith(("Gairebé", "Uix"))


# ------------------------------------------------------------------------------------------
# Decision on place
# ------------------------------------------------------------------------------------------
def test_decide_place_announces_and_is_never_locked():
    s2 = {"_id": "S2", "title": "Una altra"}
    r = enruc.decide_place("Alt Pirineu i Aran", "gegant", [STORY, s2], None, key="k")
    assert r["kind"] == "story" and r["story"] in (STORY, s2) and not r["retell"]
    assert r["say"].startswith("Has posat el Gegant a l'Alt Pirineu i Aran!")
    # same key -> same choice (seeded)
    assert enruc.decide_place("Penedès", "gegant", [STORY, s2], None, key="k")["story"] is r["story"]
    r = enruc.decide_place("Penedès", "casteller", [], STORY)
    assert r["kind"] == "story" and r["retell"] and "«Castells de Valls»" in r["say"]
    r = enruc.decide_place("Ponent", "llibre", [], None)
    assert r["kind"] == "nothing" and "de llegendes de Ponent" in r["say"]


# ------------------------------------------------------------------------------------------
# Endpoints (MongoDB)
# ------------------------------------------------------------------------------------------
@pytest.fixture()
def api(monkeypatch, tmp_path):
    """Test DB: 2 vegueries, a kid with NO conquests, STORY (castellers) in Camp de Tarragona."""
    try:
        cli = MongoClient("mongodb://localhost:27017", serverSelectionTimeoutMS=500)
        cli.admin.command("ping")
    except PyMongoError:
        pytest.skip("MongoDB not running (docker compose up -d)")
    import main
    cli.drop_database(TEST_DB)
    d = cli[TEST_DB]
    monkeypatch.setattr(main, "db", d)
    monkeypatch.setattr(main, "TTS_CACHE", tmp_path / "tts")
    monkeypatch.setattr(main, "ASSISTANT_LOG", tmp_path / "run" / "decisions.jsonl")
    monkeypatch.setattr(assistant, "API_KEY", "")          # offline: no AINA calls
    main.init_db()
    camp = d.vegueries.insert_one({"name": "Camp de Tarragona"}).inserted_id
    pen = d.vegueries.insert_one({"name": "Penedès"}).inserted_id
    d.users.insert_one({"name": "Laia Vilaseca"})
    d.users.insert_one({"name": "Other"})
    st = {k: v for k, v in STORY.items() if k != "_id"}
    sid = d.stories.insert_one({**st, "vegueria_id": camp, "culture_type": "Castellers"}).inserted_id
    d.stories.insert_one({"title": "Gegants", "content": "Res.", "facts": [], "vegueria_id": camp,
                          "culture_type": "Gegants"})
    yield TestClient(main.app), d, {"story": str(sid), "camp": str(camp), "pen": str(pen)}
    cli.drop_database(TEST_DB)


def place(c, veg="Camp de Tarragona", fig="casteller", user="Laia Vilaseca"):
    """POST /assistant/enruc/place and return the JSON."""
    return c.post("/assistant/enruc/place", json={"user": user, "vegueria": veg, "figura": fig}).json()


def age_enruc(c, d, user="Laia Vilaseca", days=30):
    """Create the kid's Enruc and pretend he was born `days` ago (so needs never fed are full)."""
    c.get(f"/assistant/enruc/{user}")
    uid = d.users.find_one({"name": user})["_id"]
    d.enruc.update_one({"user_id": uid}, {"$set": {"created_at": datetime.now(timezone.utc) - timedelta(days=days)}})


def test_new_kid_meets_a_content_enruc(api):
    """Never-fed needs count from his birth: content at first, sad only if ignored since."""
    c, d, _ = api
    r = c.get("/assistant/enruc/Laia Vilaseca").json()
    assert r["state"]["mood"] == "content" and "trobat a faltar" not in r["say"]
    age_enruc(c, d)
    r = c.get("/assistant/enruc/Laia Vilaseca").json()
    assert r["state"]["mood"] == "trist" and "trobat a faltar" in r["say"]


def test_hello_and_one_enruc_per_kid(api):
    c, d, _ = api
    assert c.get("/assistant/enruc/Laia Vilaseca").json()["say"].startswith("Hola Laia! Sóc l'Enruc")   # new kid: content
    c.get("/assistant/enruc/laia vilaseca")
    c.get("/assistant/enruc/Other")
    assert d.enruc.count_documents({}) == 2                       # one per kid, never duplicated
    assert c.get("/assistant/enruc/Ningú").json()["say"] == enruc.HELLO_ANON


def test_home_loop_story_question_answer(api):
    c, d, ids = api
    # No conquests at all, and still a story: never locked.
    r = place(c, veg="camp de tarragona")
    assert r["kind"] == "story" and r["story"]["id"] == ids["story"] and not r["retell"]
    assert r["say"].startswith("Has posat el Casteller al Camp de Tarragona!")
    # The figurine picks the culture type: the gegant gets the Gegants story, not STORY.
    assert place(c, fig="gegant")["story"]["title"] == "Gegants"

    r = c.post("/assistant/enruc/heard", json={"user": "Laia Vilaseca", "story_id": ids["story"]}).json()
    assert r["kind"] == "question" and "answer" not in r["quiz"] and r["say"].startswith("Ara una pregunta!")
    pending = d.enruc.find_one({})["pending"]["quiz"]
    assert pending["key"] == r["quiz"]["key"]

    r = c.post("/assistant/enruc/answer", json={"user": "Laia Vilaseca", "choice": pending["answer"]}).json()
    assert r["kind"] == "correct" and r["say"].startswith("Iii-haaa")
    doc = d.enruc.find_one({})
    assert doc["pending"] is None and pending["key"] in doc["solved"] and doc["stats"]["correct"] == 1
    assert c.post("/assistant/enruc/answer", json={"user": "Laia Vilaseca", "choice": 0}).json()["kind"] == "no_quiz"

    # Heard -> next placement retells it; the next question is a different (unsolved) one.
    r = place(c)
    assert r["kind"] == "story" and r["retell"] and r["story"]["id"] == ids["story"]
    r = c.post("/assistant/enruc/heard", json={"user": "Laia Vilaseca", "story_id": ids["story"]}).json()
    assert r["quiz"]["key"] != pending["key"]
    ans = d.enruc.find_one({})["pending"]["quiz"]["answer"]
    r = c.post("/assistant/enruc/answer", json={"user": "Laia Vilaseca", "choice": (ans + 1) % 3}).json()
    # First wrong tap: try again, the answer is NOT given away and the question stays open.
    assert r["kind"] == "retry" and "answer" not in r and "torna-ho a intentar" in r["say"].lower()
    assert d.enruc.find_one({})["pending"]["tries"] == 1
    r = c.post("/assistant/enruc/answer", json={"user": "Laia Vilaseca", "choice": (ans + 2) % 3}).json()
    assert r["kind"] == "wrong" and r["say"].startswith(("Gairebé", "Uix")) and r["answer"] == ans
    assert d.enruc.find_one({})["pending"] is None


def test_right_on_the_second_try_counts(api):
    c, d, ids = api
    place(c)
    c.post("/assistant/enruc/heard", json={"user": "Laia Vilaseca", "story_id": ids["story"]})
    q = d.enruc.find_one({})["pending"]["quiz"]
    assert c.post("/assistant/enruc/answer", json={"user": "Laia Vilaseca", "choice": (q["answer"] + 1) % 3}).json()["kind"] == "retry"
    r = c.post("/assistant/enruc/answer", json={"user": "Laia Vilaseca", "choice": q["answer"]}).json()
    assert r["kind"] == "correct" and q["key"] in d.enruc.find_one({})["solved"]


def test_needs_are_fed_by_story_answer_and_photo(api, monkeypatch):
    c, d, ids = api
    monkeypatch.setattr(enruc, "ACTIVE_NEEDS", enruc.NEEDS)   # foto on for this test
    age_enruc(c, d)
    st = c.get("/assistant/enruc/Laia Vilaseca").json()["state"]
    assert {k: st[k] for k in ("needs", "mood", "worst_need")} == {
        "needs": {"historia": 100, "joc": 100, "foto": 100}, "mood": "trist", "worst_need": "historia"}
    assert st["evolution"]["form"] == "ruquet" and st["evolution"]["xp_total"] == 0
    r = c.post("/assistant/enruc/heard", json={"user": "Laia Vilaseca", "story_id": ids["story"]}).json()
    assert r["state"]["needs"]["historia"] < 5 and r["state"]["needs"]["joc"] == 100
    r = c.post("/assistant/enruc/answer", json={"user": "Laia Vilaseca", "choice": -1}).json()
    assert r["state"]["needs"]["joc"] < 5
    kid = d.users.find_one({"name": "Laia Vilaseca"})["_id"]
    c.post("/images", json={"user_id": str(kid), "data_base64": "x", "lat": 41.1, "lon": 1.2,
                            "vegueria_id": ids["camp"]})
    st = c.get("/assistant/enruc/Laia Vilaseca").json()["state"]
    assert st["mood"] == "content" and max(st["needs"].values()) < 5
    assert place(c)["state"]["mood"] == "content"


def test_dont_know_bad_choice_and_moving_drops_question(api):
    c, d, ids = api
    c.post("/assistant/enruc/heard", json={"user": "Laia Vilaseca", "story_id": ids["story"]})
    assert c.post("/assistant/enruc/answer", json={"user": "Laia Vilaseca", "choice": 3}).status_code == 422
    r = c.post("/assistant/enruc/answer", json={"user": "Laia Vilaseca", "choice": -1}).json()
    assert r["kind"] == "dont_know" and d.enruc.find_one({})["pending"] is None
    c.post("/assistant/enruc/heard", json={"user": "Laia Vilaseca", "story_id": ids["story"]})
    place(c, veg="Penedès")                                       # placed elsewhere: question dropped
    assert d.enruc.find_one({})["pending"] is None


def test_no_story_and_bad_input(api):
    c, _, _ = api
    r = place(c, veg="Penedès", fig="llibre")
    assert r["kind"] == "nothing" and "del Penedès" in r["say"]
    assert place(c, user="Ningú")["kind"] == "no_user"
    assert c.post("/assistant/enruc/place", json={"user": "Laia Vilaseca", "vegueria": "Penedès",
                                                  "figura": "drac"}).status_code == 422


# ---- slice 3: evolution, idle behaviour, developer tools ---------------------------------- #
def test_evolution_phases_and_style():
    """15 gegant stories -> Ruc gegant (150 XP); savi at 500; style = dominant figurine."""
    evo, forms = enruc.new_evo(), []
    for _ in range(50):
        evo, ev = enruc.gain_xp(evo, "gegant", enruc.XP_STORY)
        if ev:
            forms.append(ev)
    assert forms == ["gegant", "gegant_savi"]
    assert enruc.form_label("gegant_savi") == "Ruc gegant savi"
    # Mixed: castellers lead when the threshold is crossed -> Ruc casteller, kept on a later tie.
    evo = {"xp": {"casteller": 80, "gegant": 60, "llibre": 0}, "style": None}
    evo, ev = enruc.gain_xp(evo, "llibre", 10)
    assert ev == "casteller" and enruc.evolution_state(evo)["next_xp"] == 500
    assert enruc.dominant({"casteller": 5, "gegant": 5, "llibre": 0}, "gegant") == "gegant"
    # Negative XP (dev) can bring him back to Ruquet.
    evo, ev = enruc.gain_xp(evo, "casteller", -100)
    assert ev == "ruquet" and evo["style"] is None


def test_idle_behaviour_fits_mood_and_stops_nagging():
    """Sad -> sad animation; a mood change is announced; after MAX_REMARKS he only dozes."""
    sad = {"historia": 90, "joc": 10, "foto": 10}
    b = enruc.idle_behaviour(sad, "timer", 0, key="a")
    assert b["anim"] in enruc.IDLE_ANIMS["trist"] and b["say"]
    m = enruc.idle_behaviour(sad, "mood", 0, key="a")
    assert m["say"].startswith(enruc.MOOD_CHANGE_LINES["trist"]) and enruc.NEED_LINES["historia"] in m["say"]
    assert enruc.idle_behaviour(sad, "timer", enruc.MAX_REMARKS, key="a") == {"say": "", "anim": "sleep"}
    happy = {"historia": 0, "joc": 0, "foto": 0}
    assert enruc.idle_behaviour(happy, "timer", 0, key="b")["say"] in enruc.IDLE_LINES["content"]


def test_story_and_answer_give_xp_to_the_story_figurine(api):
    c, d, ids = api
    r = c.post("/assistant/enruc/heard", json={"user": "Laia Vilaseca", "story_id": ids["story"]}).json()
    assert r["state"]["evolution"]["xp_total"] == enruc.XP_STORY and r["evolved"] is None
    r = c.post("/assistant/enruc/answer", json={"user": "Laia Vilaseca", "choice": -1}).json()
    xp = r["state"]["evolution"]["xp"]
    assert sum(xp.values()) == enruc.XP_STORY + enruc.XP_ANSWER and max(xp, key=xp.get) == "casteller"


def test_idle_endpoint(api):
    c, d, _ = api
    age_enruc(c, d)
    r = c.post("/assistant/enruc/idle", json={"user": "Laia Vilaseca", "reason": "timer"}).json()
    assert r["state"]["mood"] == "trist" and r["anim"]
    assert c.post("/assistant/enruc/idle", json={"user": "Nobody"}).status_code == 404


def test_dev_tools_are_off_by_default_and_force_state(api, monkeypatch):
    import main
    c, d, ids = api
    monkeypatch.setattr(enruc, "ACTIVE_NEEDS", enruc.NEEDS)   # foto on for this test
    dev = lambda **kw: c.post("/assistant/enruc/dev", json={"user": "Laia Vilaseca", **kw})
    assert dev(action="feed").status_code == 403
    monkeypatch.setattr(main, "ENRUC_DEV", True)
    assert dev(action="feed").json()["state"]["mood"] == "content"
    monkeypatch.setitem(enruc.FILL_S, "foto", enruc.FILL_S["joc"])   # same pace, so all age alike
    st = dev(action="travel", seconds=int(enruc.FILL_S["joc"] * 0.6)).json()["state"]
    assert 55 <= min(st["needs"].values()) and max(st["needs"].values()) <= 65 and st["mood"] == "normal"
    st = dev(action="starve", need="foto").json()["state"]
    assert st["needs"]["foto"] == 100 and st["mood"] == "trist"
    # A real photo after the travel still feeds foto.
    kid = d.users.find_one({"name": "Laia Vilaseca"})["_id"]
    r = c.post("/images", json={"user_id": str(kid), "data_base64": "x", "lat": 41.1, "lon": 1.2,
                                "vegueria_id": ids["camp"]})
    assert r.status_code == 201, r.text
    assert c.get("/assistant/enruc/Laia Vilaseca").json()["state"]["needs"]["foto"] < 5
    r = dev(action="xp", figura="gegant", amount=150).json()
    assert r["evolved"]["form"] == "gegant" and r["state"]["evolution"]["label"] == "Ruc gegant"
    r = dev(action="xp", figura="gegant", amount=400).json()
    assert r["evolved"]["form"] == "gegant_savi"
    assert dev(action="reset").json()["state"]["evolution"]["form"] == "ruquet"
    assert dev(action="xp").status_code == 422 and dev(action="feed", need="x").status_code == 422


# ---- enruc_lines.txt: editable texts, kid-safe ------------------------------------------- #
def test_lines_file_is_loaded_and_bad_files_are_reported(tmp_path):
    """Sections -> variants, comments and blanks skipped; an empty section or stray line fails."""
    f = tmp_path / "l.txt"
    f.write_text("# c\n[a.b]  # one line\nx {kid}\n\n# c\ny \n", encoding="utf-8")
    assert enruc.load_lines(f) == {"a.b": ["x {kid}", "y "]}
    for bad in ("[a]\n[b]\nx\n", "stray\n"):
        f.write_text(bad, encoding="utf-8")
        with pytest.raises(ValueError):
            enruc.load_lines(f)


def test_lines_are_kid_safe():
    """No photos of the child, no guilt about his feelings, and no foto request when foto is not a need."""
    lines = [l for v in enruc._L.values() for l in v]
    for l in lines:
        low = l.lower()
        for bad in ("foto teva", "foto de tu", "selfie", "fa cas", "sol.", "trist", "snif", "m'avorr", "bueno"):
            assert bad not in low, f"{bad!r} in {l!r}"
    worst = {"historia": 100, "joc": 100}
    for k in range(30):
        assert "foto" not in enruc.idle_behaviour(worst, "timer", 0, key=str(k))["say"]


# ---- photo button ------------------------------------------------------------------------- #
def test_photo_feeds_him_and_stays_private(api, monkeypatch):
    """Stored without coordinates, feeds `foto`, and only its own child sees it in the gallery."""
    import base64
    c, d, ids = api
    monkeypatch.setattr(enruc, "ACTIVE_NEEDS", enruc.NEEDS)
    camp = d.vegueries.find_one({"name": "Camp de Tarragona"})
    d.comarques.insert_one({"name": "Alt Camp", "vegueria_id": camp["_id"], "geometry": {
        "type": "Polygon", "coordinates": [[[1, 41], [2, 41], [2, 42], [1, 42], [1, 41]]]}})
    jpg = base64.b64encode(b"\xff\xd8\xff\xe0" + b"x" * 50).decode()
    send = lambda **kw: c.post("/assistant/enruc/photo", json={"user": "Laia Vilaseca", "data_base64": jpg, **kw})
    r = send(lat=41.3, lon=1.2).json()
    assert r["vegueria"] == "Camp de Tarragona" and "al Camp de Tarragona" in r["say"]
    assert r["state"]["needs"]["foto"] < 5
    img = d.images.find_one({})
    assert "lat" not in img and "lon" not in img and img["private"] is True
    gallery = lambda **p: len(c.get(f"/vegueries/{ids['camp']}/images", params=p).json())
    other = str(d.users.insert_one({"name": "Altre nen"}).inserted_id)
    assert gallery() == 0 and gallery(user_id=other) == 0 and gallery(user_id=str(img["user_id"])) == 1
    for kw in ({}, {"lat": 48.8, "lon": 2.3}):          # no location / outside Catalonia: still fine
        r = send(**kw)
        assert r.status_code == 200 and r.json()["vegueria"] is None and "{" not in r.json()["say"]
    assert len(c.get(f"/users/{img['user_id']}/images").json()) == 3
    # The figurine on the map gives the place and the theme, and wins over any coordinates.
    r = send(vegueria="Penedès", figura="gegant", lat=41.3, lon=1.2).json()
    assert (r["vegueria"], r["figura"]) == ("Penedès", "gegant") and "al Penedès" in r["say"]
    img = d.images.find_one({"figura": "gegant"})
    assert img["vegueria_id"] == d.vegueries.find_one({"name": "Penedès"})["_id"]
    assert send(vegueria="Atlàntida").status_code == 404 and send(figura="drac").status_code == 422
    assert send(data_base64="bm90IGEganBlZw==").status_code == 422 and send(user="Ningú").status_code == 404


# --------------------------------------------------------------------------- #
# The filler line (said at once while Whisper, ALIA and Matxa work: ~3 s)
# --------------------------------------------------------------------------- #
def test_thinking_picks_a_real_line_deterministically():
    assert E.thinking("turn-1") in E.THINKING_LINES
    assert E.thinking("turn-1") == E.thinking("turn-1")
    assert len({E.thinking(f"t{i}") for i in range(40)}) > 1      # not always the same one


def test_thinking_lines_are_short_and_ask_nothing():
    """
    They fill a wait: one short sentence, pre-synthesised, and never a question — the child must
    not think he is waiting for THEM to answer while the models are still working.
    """
    assert len(E.THINKING_LINES) >= 3
    for line in E.THINKING_LINES:
        assert 0 < len(line) <= 45, line
        assert "{" not in line                                    # nothing to substitute
        assert not line.rstrip().endswith("?"), line


def test_the_thinking_route_is_declared_before_the_user_route():
    """Otherwise /assistant/enruc/thinking is read as a kid called "thinking"."""
    src = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
    assert src.index('/assistant/enruc/thinking"') < src.index('/assistant/enruc/{user}"')


# --------------------------------------------------------------------------- #
# "Tens algun dubte?": the invitation to ask out loud, after a story
# --------------------------------------------------------------------------- #
def test_invite_picks_a_real_line_deterministically():
    assert E.invite("laia:1") in E.INVITE_LINES
    assert E.invite("laia:1") == E.invite("laia:1")
    assert len({E.invite(f"k{i}") for i in range(40)}) > 1


def test_invite_lines_invite_a_question_and_nothing_else():
    """
    Short, spoken, and each one ASKS: the kid is meant to answer with their own question, not to
    be told something. No placeholder, because it is said as it is.
    """
    assert len(E.INVITE_LINES) >= 3
    for line in E.INVITE_LINES:
        assert 0 < len(line) <= 60, line
        assert "{" not in line
        # Each line hands the turn to the kid: either it asks them something, or it tells them
        # to speak ("pregunta-m'ho", "digue-m'ho").
        invites = "?" in line or "pregunta" in line.lower() or "digue" in line.lower()
        assert invites, line

# ------------------------------------------------------------------------------------------
# Travel mode, "Viatges": map stages and photo missions (data/missions.json)
# ------------------------------------------------------------------------------------------
def test_map_stage_table():
    """0 locked, 1 explored (a story heard), 2 some missions, 3 conquered (3/3 or an old conquest)."""
    assert enruc.map_stage(0, 0) == 0
    assert enruc.map_stage(1, 0) == 1 and enruc.map_stage(5, 0) == 1
    assert enruc.map_stage(1, 1) == 2 and enruc.map_stage(1, 2) == 2
    assert enruc.map_stage(1, 3) == 3 and enruc.map_stage(0, 0, legacy_conquered=True) == 3


def test_missions_file_is_complete():
    """24 missions, 3 per vegueria of the map, ids unique, each figurine known."""
    from collections import Counter
    ms = enruc.load_missions()
    assert len(ms) == 24 and set(Counter(m["vegueria"] for m in ms).values()) == {3}
    assert all(not m.get("reviewed") for m in ms), "flip `reviewed` only after the team reads them"


def test_de_place_contracts_the_article():
    assert enruc.de_place("El drac del Park Güell") == "del drac del Park Güell"
    assert enruc.de_place("Els Encantats") == "dels Encantats"
    assert enruc.de_place("L'amfiteatre romà") == "de l'amfiteatre romà"
    assert enruc.de_place("La Seu Vella") == "de la Seu Vella"
    assert enruc.de_place("Montserrat") == "de Montserrat" and enruc.de_place("Olot") == "d'Olot"


def test_travel_map_and_missions(api):
    """Locked until a story of the vegueria is heard; each mission +20 XP once; 3/3 conquers it."""
    import base64
    c, d, ids = api
    jpg = base64.b64encode(b"\xff\xd8\xff\xe0" + b"x" * 50).decode()
    camp = [m["id"] for m in enruc.load_missions() if m["vegueria"] == "Camp de Tarragona"]
    send = lambda mid: c.post("/assistant/enruc/mission", json={"user": "Laia Vilaseca", "mission": mid,
                                                                "data_base64": jpg})
    stage = lambda: {v["name"]: v for v in c.get("/assistant/enruc/Laia Vilaseca/map").json()["vegueries"]}
    m = stage()
    assert m["Camp de Tarragona"]["stage"] == 0 and len(m["Camp de Tarragona"]["missions"]) == 3
    r = send(camp[0])
    assert r.status_code == 409 and "història" in r.json()["detail"]
    # Hear the story of Camp de Tarragona to the end: explored, the missions open.
    place(c)
    c.post("/assistant/enruc/heard", json={"user": "Laia Vilaseca", "story_id": ids["story"]})
    assert stage()["Camp de Tarragona"]["stage"] == 1 and stage()["Camp de Tarragona"]["stories"] == 1
    xp = lambda: c.get("/assistant/enruc/Laia Vilaseca").json()["state"]["evolution"]["xp_total"]
    x0 = xp()
    r = send(camp[0]).json()
    assert (r["kind"], r["done"], r["stage"]) == ("done", 1, 2) and "1 de 3" in r["say"]
    assert xp() == x0 + enruc.XP_MISSION
    r = send(camp[0]).json()                        # the same mission again: new photo, no XP
    assert r["kind"] == "again" and r["done"] == 1 and xp() == x0 + enruc.XP_MISSION
    assert d.images.count_documents({"mission_id": camp[0]}) == 1
    img = d.images.find_one({"mission_id": camp[0]})
    assert img["private"] is True and "lat" not in img
    send(camp[1])
    r = send(camp[2]).json()
    assert r["conquered"] and r["stage"] == 3 and "conquerit el Camp de Tarragona" in r["say"]
    assert xp() == x0 + 3 * enruc.XP_MISSION + enruc.XP_CONQUEST
    assert d.conquestes.count_documents({"source": "missions"}) == 1
    send(camp[2])                                   # redoing one after the conquest: no second conquest
    assert d.conquestes.count_documents({"source": "missions"}) == 1
    v = stage()["Camp de Tarragona"]
    assert v["stage"] == 3 and all(mm["done"] and mm["image_id"] for mm in v["missions"])
    assert stage()["Penedès"]["stage"] == 0
    assert send("no-such-mission").status_code == 404


def test_old_conquests_count_on_the_map(api):
    """A seeded conquest (no source) shows the vegueria as conquered and opens its missions."""
    c, d, ids = api
    uid = d.users.find_one({"name": "Laia Vilaseca"})["_id"]
    d.conquestes.insert_one({"user_id": uid, "vegueria_id": ObjectId(ids["pen"]), "image_base64": "x",
                             "conquered_at": datetime.now(timezone.utc)})
    v = {v["name"]: v for v in c.get("/assistant/enruc/Laia Vilaseca/map").json()["vegueries"]}
    assert v["Penedès"]["stage"] == 3 and v["Penedès"]["legacy_conquered"]
    assert v["Camp de Tarragona"]["stage"] == 0


def test_photo_check_parses_the_models_answer():
    import photo_check as pc
    assert pc.parse('ok {"verdict": "YES", "seen": "una església alta."}') == {"verdict": "yes", "seen": "una església alta"}
    assert pc.parse('```json\n{"verdict": "no", "seen": "una platja"}\n```')["verdict"] == "no"
    assert pc.parse("I think so")["verdict"] == "error" and pc.parse('{"verdict": "maybe"}')["verdict"] == "error"


def test_mission_photo_check_rules(api, monkeypatch):
    """no -> doesn't count, nothing stored, an earlier photo stays; yes/unsure/error -> counts."""
    import base64
    import photo_check
    c, d, ids = api
    jpg = base64.b64encode(b"\xff\xd8\xff\xe0" + b"x" * 50).decode()
    camp = [m["id"] for m in enruc.load_missions() if m["vegueria"] == "Camp de Tarragona"]
    place(c)
    c.post("/assistant/enruc/heard", json={"user": "Laia Vilaseca", "story_id": ids["story"]})
    verdict = {"v": "no", "seen": "Una platja"}
    monkeypatch.setattr(photo_check, "check", lambda b64, m: {"verdict": verdict["v"], "seen": verdict["seen"],
                                                               "model": "mock", "ms": 1})
    send = lambda mid: c.post("/assistant/enruc/mission", json={"user": "Laia Vilaseca", "mission": mid,
                                                                "data_base64": jpg}).json()
    xp = lambda: c.get("/assistant/enruc/Laia Vilaseca").json()["state"]["evolution"]["xp_total"]
    x0 = xp()
    r = send(camp[0])
    assert r["kind"] == "nomatch" and not r["counted"] and "una platja" in r["say"] and "l'amfiteatre romà" in r["say"]
    assert d.images.count_documents({}) == 0 and xp() == x0 and r["stage"] == 1
    verdict["v"] = "yes"
    r = send(camp[0])
    assert r["kind"] == "done" and r["counted"] and r["say"].startswith("Sí, és l'amfiteatre romà!")
    first = d.images.find_one({"mission_id": camp[0]})
    assert first["check"]["verdict"] == "yes" and xp() == x0 + enruc.XP_MISSION
    verdict["v"] = "no"                              # a failed redo keeps the photo that counted
    assert send(camp[0])["kind"] == "nomatch"
    assert d.images.find_one({"mission_id": camp[0]})["_id"] == first["_id"]
    for v in ("unsure", "error"):                    # unsure and a broken check both count
        verdict["v"] = v
        r = send(camp[1] if v == "unsure" else camp[2])
        assert r["counted"] and not r["say"].startswith("Sí")
    assert r["conquered"]


def test_photo_check_choice_rules():
    """The target is hidden among other places; picking another place is a no, even unsure."""
    import photo_check as pc
    target = next(m for m in enruc.load_missions() if m["id"] == "gi-dali")
    opts = pc.options(target)
    assert len(opts) == pc.N_CHOICES and target in opts and pc.options(target) == opts       # seeded
    assert len({o["vegueria"] for o in opts if o is not target} & {target["vegueria"]}) == 0
    me, other = pc.LETTERS[opts.index(target)], pc.LETTERS[(opts.index(target) + 1) % len(opts)]
    v = lambda choice, sure: pc.parse_choice(f'{{"seen": "x", "choice": "{choice}", "sure": {sure}}}', opts, target)["verdict"]
    assert v(me, "true") == "yes" and v(me, "false") == "unsure"
    assert v(other, "true") == "no" and v(other, "false") == "no"
    assert v("none", "true") == "no" and v("none", "false") == "unsure"
    assert v("Z", "true") == "error"


def test_delete_a_mission_photo(api, monkeypatch):
    """Esborra la foto: to do again, a 3/3 conquest drops to 2/3; XP is never paid twice."""
    import base64
    import photo_check
    c, d, ids = api
    monkeypatch.setattr(photo_check, "check", lambda b64, m: {"verdict": "yes", "seen": "", "model": "mock", "ms": 1})
    jpg = base64.b64encode(b"\xff\xd8\xff\xe0" + b"x" * 50).decode()
    camp = [m["id"] for m in enruc.load_missions() if m["vegueria"] == "Camp de Tarragona"]
    place(c)
    c.post("/assistant/enruc/heard", json={"user": "Laia Vilaseca", "story_id": ids["story"]})
    send = lambda mid: c.post("/assistant/enruc/mission", json={"user": "Laia Vilaseca", "mission": mid,
                                                                "data_base64": jpg}).json()
    delete = lambda mid: c.post("/assistant/enruc/mission/delete", json={"user": "Laia Vilaseca", "mission": mid})
    xp = lambda: c.get("/assistant/enruc/Laia Vilaseca").json()["state"]["evolution"]["xp_total"]
    stage = lambda: next(v for v in c.get("/assistant/enruc/Laia Vilaseca/map").json()["vegueries"]
                         if v["name"] == "Camp de Tarragona")["stage"]
    assert delete(camp[0]).status_code == 404                     # nothing to delete yet
    for mid in camp:
        r = send(mid)
    assert r["conquered"] and stage() == 3
    x_full = xp()
    r = delete(camp[2]).json()
    assert r["done"] == 2 and r["stage"] == 2 and r["say"] and stage() == 2
    assert d.conquestes.count_documents({"source": "missions"}) == 0 and d.images.count_documents({}) == 2
    assert xp() == x_full                                          # earned XP stays
    r = send(camp[2])                                              # a new photo: conquered again...
    assert r["conquered"] and stage() == 3 and r["kind"] == "conquered"
    assert xp() == x_full                                          # ...but no +20 nor +100 again
    assert d.conquestes.count_documents({"source": "missions"}) == 1
