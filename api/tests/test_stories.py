"""
Tests for the story loader (api/ingest_stories.py) and the narration endpoints in api/main.py:
    GET /users/{user_id}/story?vegueria_id=..&culture_type=..   (conquered? -> random story)
    GET /stories/{story_id}/audio                                (Matxa TTS, disk-cached)

They run against a throwaway database `ainahack_test` on the local MongoDB (docker compose),
never the real `ainahack` one, and are skipped without Mongo. Matxa is faked (no network).
Story choice uses Mongo's $sample, which cannot be seeded: the tests only assert properties
that hold for any choice (right pair), so there is no seed here.
"""
import re

import pytest
from fastapi.testclient import TestClient
from pymongo import MongoClient
from pymongo.errors import PyMongoError

import enruc
import ingest_stories as IS

TEST_DB = "ainahack_test"


def _story(veg, tema, titol, text="Hi havia una vegada un castell."):
    """A minimal story in sigrid's histories.json format."""
    return {"vegueria": veg, "tema": tema, "titol": titol, "text": text,
            "fets_usats": [{"text": "Fet real", "lloc": "Valls", "any": 1990, "font": "Arxiu", "url": "u",
                            "imatge": "ignored"}]}


HIST = [
    _story("Penedès", "castellers", '"Castells de festa"'),     # quoted title, as in the real data
    _story("Penedès", "castellers", "Un altre castell"),        # a 2nd story for the same pair
    _story("Penedès", "gegants", "Gegants ballant"),
    _story("Ponent", "folklore", "El drac de Ponent"),
    _story("Atlàntida", "castellers", "Vegueria que no existeix"),  # unknown vegueria -> skipped
    _story("Ponent", "sardanes", "Tema que no existeix"),            # unknown tema -> skipped
]


@pytest.fixture()
def tdb(monkeypatch, tmp_path):
    """Fresh test DB with 2 vegueries and 2 users; main.db and the TTS cache point at test copies."""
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
    main.init_db()
    d.vegueries.insert_many([{"name": "Penedès"}, {"name": "Ponent"}])
    d.users.insert_many([{"name": "Conqueridora"}, {"name": "Nouvingut"}])
    yield d
    cli.drop_database(TEST_DB)


def ids(d):
    """Shortcut: vegueria and user ids by name, as strings."""
    v = {x["name"]: str(x["_id"]) for x in d.vegueries.find()}
    u = {x["name"]: str(x["_id"]) for x in d.users.find()}
    return v, u


# ------------------------------------------------------------------------------------------
# Loader
# ------------------------------------------------------------------------------------------
def test_to_doc_maps_tema_and_strips_quotes():
    doc = IS.to_doc(HIST[0], {"Penedès": "VID"})
    assert doc["title"] == "Castells de festa"
    assert doc["culture_type"] == "Castellers" and doc["vegueria_id"] == "VID"
    assert doc["facts"] == [{"text": "Fet real", "lloc": "Valls", "any": 1990, "font": "Arxiu", "url": "u"}]
    assert IS.to_doc(HIST[3], {"Ponent": 1})["culture_type"] == "Histories"   # folklore -> Histories


def test_load_is_idempotent_and_skips_unknowns(tdb):
    c1 = IS.load(tdb, HIST)
    assert c1 == {"inserted": 4, "updated": 0, "skipped": 2}
    c2 = IS.load(tdb, HIST)
    assert c2 == {"inserted": 0, "updated": 4, "skipped": 2}
    assert tdb.stories.count_documents({}) == 4
    # --reset removes only the loader's own stories
    tdb.stories.insert_one({"title": "manual", "content": "x", "culture_type": "Gegants"})
    IS.load(tdb, HIST, reset=True)
    assert tdb.stories.count_documents({}) == 5


def test_real_sigrid_file_maps_completely():
    """Every story in the real file has a known tema (vegueria names are checked against Mongo at load)."""
    try:
        hist = IS.read_histories()
    except Exception as e:   # no sigrid ref fetched in this checkout
        pytest.skip(f"sigrid stories not available: {e}")
    assert len(hist) >= 24
    assert {h["tema"] for h in hist} <= set(IS.TEMA_TO_CULTURE)


# ------------------------------------------------------------------------------------------
# GET /users/{id}/story
# ------------------------------------------------------------------------------------------
def test_story_only_for_conquered_vegueria(tdb):
    import main
    IS.load(tdb, HIST)
    v, u = ids(tdb)
    tdb.conquestes.insert_one({"user_id": main.oid(u["Conqueridora"]), "vegueria_id": main.oid(v["Penedès"]),
                               "image_base64": "", "conquered_at": main.now()})
    c = TestClient(main.app)

    # Conquered, default culture type Castellers: one of the two Penedès castellers stories
    for _ in range(5):
        j = c.get(f"/users/{u['Conqueridora']}/story", params={"vegueria_id": v["Penedès"]}).json()
        assert j["conquered"] and j["times"] == 1
        assert j["story"]["title"] in {"Castells de festa", "Un altre castell"}
        assert j["story"]["culture_type"] == "Castellers"
        assert j["story"]["audio_url"] == f"/stories/{j['story']['id']}/audio"

    # Other culture type of the same pair
    j = c.get(f"/users/{u['Conqueridora']}/story",
              params={"vegueria_id": v["Penedès"], "culture_type": "Gegants"}).json()
    assert j["story"]["title"] == "Gegants ballant"

    # Not conquered by this kid -> no story, even though stories exist
    j = c.get(f"/users/{u['Nouvingut']}/story", params={"vegueria_id": v["Penedès"]}).json()
    assert j == {"conquered": False, "times": 0, "story": None}

    # Conquered but the pair has no story -> conquered, story null
    tdb.conquestes.insert_one({"user_id": main.oid(u["Conqueridora"]), "vegueria_id": main.oid(v["Ponent"]),
                               "image_base64": "", "conquered_at": main.now()})
    j = c.get(f"/users/{u['Conqueridora']}/story", params={"vegueria_id": v["Ponent"]}).json()
    assert j["conquered"] and j["story"] is None

    # Bad / unknown ids
    assert c.get(f"/users/{u['Conqueridora']}/story", params={"vegueria_id": "zzz"}).status_code == 400
    assert c.get("/users/000000000000000000000000/story", params={"vegueria_id": v["Ponent"]}).status_code == 404


# ------------------------------------------------------------------------------------------
# GET /stories/{id}/audio
# ------------------------------------------------------------------------------------------
def test_story_audio_synthesises_once_then_caches(tdb, monkeypatch):
    import assistant
    import main
    IS.load(tdb, HIST)
    sid = str(tdb.stories.find_one({"title": "Gegants ballant"})["_id"])
    calls = []

    def fake_speak(text, voice="4", fmt="wav"):
        calls.append((text, voice))
        return b"RIFF-fake-wav"

    monkeypatch.setattr(assistant, "speak", fake_speak)
    monkeypatch.setattr(assistant, "has_key", lambda: True)
    c = TestClient(main.app)
    for _ in range(3):
        r = c.get(f"/stories/{sid}/audio")
        assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
        assert r.content == b"RIFF-fake-wav"
    assert len(calls) == 1                                    # cached after the first call
    assert calls[0][0].startswith("Gegants ballant.\n\n")     # title is read first
    c.get(f"/stories/{sid}/audio", params={"voice": "2"})
    assert len(calls) == 2                                    # cache is per voice

    # No key and nothing cached -> 503, not a crash
    monkeypatch.setattr(assistant, "has_key", lambda: False)
    other = str(tdb.stories.find_one({"title": "El drac de Ponent"})["_id"])
    assert c.get(f"/stories/{other}/audio").status_code == 503
    # ...but cached audio is still served without a key (demo survives a dead API key)
    assert c.get(f"/stories/{sid}/audio").status_code == 200


def test_variants_with_same_title_are_distinct(tdb):
    """generate_stories.py variants can share a title: the variant number keeps them apart."""
    same = [{**_story("Ponent", "castellers", "Castells a Ponent"), "variant": v} for v in (0, 1, 2)]
    assert IS.load(tdb, same)["inserted"] == 3
    assert IS.load(tdb, same)["updated"] == 3          # still idempotent
    assert sorted(d["variant"] for d in tdb.stories.find()) == [0, 1, 2]


# ------------------------------------------------------------------------------------------
# Editable TXT texts (data/cultura/stories/)
# ------------------------------------------------------------------------------------------
def test_txt_overrides_text_and_edits_keep_the_story(tdb, tmp_path):
    """Title/text come from the TXT, facts from the JSON; editing both keeps the same Mongo doc."""
    import main
    h = {**_story("Penedès", "castellers", "Vell", "Text llarg."), "slug": "penedes", "variant": 2}
    IS.load(tdb, [h])                                     # loaded before the TXT files existed
    sid = tdb.stories.find_one({})["_id"]
    f = IS.txt_path(h, tmp_path)
    f.parent.mkdir(parents=True)
    paths = set()
    for title, body in (("Nou", "Una frase.\nUna altra."), ("Més nou", "Curt.")):
        f.write_text(f"{title}\n\n{body}\n", encoding="utf-8")
        assert IS.load(tdb, IS.apply_txt([h], tmp_path)) == {"inserted": 0, "updated": 1, "skipped": 0}
        d = tdb.stories.find_one({})
        assert d["_id"] == sid and d["title"] == title and d["content"] == body.replace("\n", " ")
        assert d["facts"][0]["lloc"] == "Valls"
        paths.add(main.story_audio_path(d, "4"))
    assert len(paths) == 2                                # new text -> new audio, not the old recording


def test_txt_new_missing_and_broken_files(tmp_path):
    """A new TXT is a new story without facts; no TXT -> not imported; no text -> clear error."""
    h = {**_story("Penedès", "castellers", "Sense txt"), "slug": "penedes"}
    f = tmp_path / "penedes" / "gegants" / "nou.txt"
    f.parent.mkdir(parents=True)
    f.write_text("Títol\n\nText.", encoding="utf-8")
    out = IS.apply_txt([h], tmp_path)
    assert [(x["titol"], x["vegueria"], x["tema"]) for x in out] == [("Títol", "Penedès", "gegants")]
    f.write_text("Només títol", encoding="utf-8")
    with pytest.raises(ValueError):
        IS.apply_txt([h], tmp_path)


def test_txt_question_and_notes_are_not_read_aloud(tmp_path):
    """`?` and `#` lines become questions / sources and never reach the spoken text."""
    f = tmp_path / "penedes" / "castellers" / "verds.txt"
    f.parent.mkdir(parents=True)
    f.write_text("Els verds\n\nPorten camisa.\nÉs verda!\n\n? De quin color? | verd | blau | rosa\n"
                 "# Font: https://example.org/verds\n", encoding="utf-8")
    h, = IS.apply_txt([], tmp_path)
    assert (h["titol"], h["text"], h["variant"], h["source"]) == ("Els verds", "Porten camisa. És verda!", "verds", "txt")
    doc = IS.to_doc(h, {"Penedès": "V"})
    assert doc["questions"] == [{"ask": "De quin color?", "options": ["verd", "blau", "rosa"]}]
    assert h["sources"] == ["https://example.org/verds"]
    assert "https" not in str(doc) and doc["facts"] == []      # links never reach the shared database
    for bad in ("? De quin color? | verd | blau", "? De quin color? | verd | Verd | rosa", "? | a | b | c"):
        f.write_text(f"T\n\nText.\n{bad}\n", encoding="utf-8")
        with pytest.raises(ValueError):
            IS.read_extras(f)


def test_deleted_txt_deletes_only_our_story(tdb, tmp_path):
    """prune(): our stories without a TXT go away; one added through the API stays."""
    f = tmp_path / "penedes" / "gegants" / "a.txt"
    f.parent.mkdir(parents=True)
    f.write_text("A\n\nText.", encoding="utf-8")
    IS.load(tdb, [_story("Penedès", "castellers", "Vella")])          # an old archive story
    veg = tdb.vegueries.find_one({"name": "Penedès"})["_id"]
    tdb.stories.insert_one({"title": "A mà", "vegueria_id": veg, "culture_type": "Gegants"})
    hist = IS.apply_txt([], tmp_path)
    IS.load(tdb, hist)
    assert IS.prune(tdb, hist) == 1
    assert sorted(d["title"] for d in tdb.stories.find()) == ["A", "A mà"]


def test_real_txt_stories():
    """
    Our stories suit small kids: every vegueria x tema has some, at most 60 words (~25 s aloud),
    about today (no years), with a source, and a question whose answer is said in the text.
    """
    if not IS.TXT_DIR.is_dir():
        pytest.skip("no TXT stories in this checkout")
    for slug in IS.SLUG_TO_VEGUERIA:
        for tema in IS.TEMA_TO_CULTURE:
            files = sorted((IS.TXT_DIR / slug / tema).glob("*.txt"))
            assert files, f"no story for {slug}/{tema}"
            for f in files:
                (_, text), extras = IS.read_txt(f), IS.read_extras(f)
                assert len(text.split()) <= 60, f"{f}: {len(text.split())} words"
                assert not re.search(r"\d{4}", text), f"{f}: has a year"
                assert extras["sources"] and extras["questions"], f"{f}: needs a '?' and a '# Font:' line"
                for q in extras["questions"]:
                    right = q["options"][0]
                    assert enruc.norm(right) in enruc.norm(text), f"{f}: {right!r} is not said in the text"
                    assert not any(enruc.norm(right) in enruc.norm(o) for o in q["options"][1:]), f
