"""AinaHack API (FastAPI + MongoDB).

Collections
-----------
users        : {name, email}
vegueries    : {name}
comarques    : {name, vegueria_id, geometry(GeoJSON Polygon|MultiPolygon, 2dsphere)}
images       : {user_id -> users, vegueria_id -> vegueries, data_base64, lat, lon, created_at}
stories      : {title, content, vegueria_id -> vegueries, culture_type in Gegants|Castellers|Histories}
conquestes   : {user_id -> users, vegueria_id -> vegueries, image_base64, conquered_at}
               (a user may have many conquestes in the same vegueria)
enruc        : one per user, the kid's own Enruc (the ruc of USERXP.md, see enruc.py):
               {user_id (unique), name, created_at, heard: [{story_id, vegueria_id, at}],
                solved: [quiz key], pending: question|None, stats: {stories, correct, wrong}}

assistant    : POST /assistant, /assistant/listen, /assistant/speak (see assistant.py)
enruc        : GET /assistant/enruc/{user}|thinking, POST /assistant/enruc/place|heard|answer

Run:  uvicorn main:app --reload      (from the api/ folder)
Env:  MONGO_URI (default mongodb://localhost:27017), MONGO_DB (default ainahack),
      AINA_BASE_URL / AINA_API_KEY (or api/.env, git-ignored) for the assistant
"""
import base64
import hashlib
import json
import os
import random
import time
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Literal, Optional

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel, Field
from pymongo import ASCENDING, DESCENDING, MongoClient

import assistant  # voice/text assistant (CatDecide routing, Whisper, Matxa, ALIA)
import enruc      # Enruc, the kid's donkey: home loop, story memory, questions (pure logic)
import photo_check   # is a mission photo the place asked for? (AINA vision model)

MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")
MONGO_DB = os.getenv("MONGO_DB", "ainahack")

client = MongoClient(MONGO_URI)
db = client[MONGO_DB]

app = FastAPI(title="AinaHack API", version="0.1.0")
# Open CORS so the web app (served from another origin/IP) can call the API during the hackathon.
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


# --------------------------------------------------------------------------- #
# Schema / indexes (collections are created empty)
# --------------------------------------------------------------------------- #
class CultureType(str, Enum):
    gegants = "Gegants"
    castellers = "Castellers"
    histories = "Histories"  # literature, folklore...


def init_db() -> None:
    for name in ("users", "vegueries", "comarques", "images", "stories", "conquestes", "enruc"):
        if name not in db.list_collection_names():
            db.create_collection(name)
    db.users.create_index("email", unique=True, sparse=True)
    db.vegueries.create_index("name", unique=True)
    db.comarques.create_index([("geometry", "2dsphere")])
    db.comarques.create_index("vegueria_id")
    db.images.create_index([("user_id", ASCENDING), ("created_at", DESCENDING)])
    db.images.create_index("vegueria_id")
    db.stories.create_index([("vegueria_id", ASCENDING), ("culture_type", ASCENDING)])
    db.conquestes.create_index([("user_id", ASCENDING), ("conquered_at", DESCENDING)])
    db.conquestes.create_index([("vegueria_id", ASCENDING), ("conquered_at", DESCENDING)])
    db.enruc.create_index("user_id", unique=True)   # exactly one Enruc per kid


@app.on_event("startup")
def _startup() -> None:
    init_db()


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def oid(value: str) -> ObjectId:
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        raise HTTPException(400, f"Invalid id: {value!r}")


def ser(doc: Optional[dict]) -> Optional[dict]:
    """Convert ObjectIds to strings for JSON output."""
    if doc is None:
        return None
    out: dict[str, Any] = {}
    for k, v in doc.items():
        if k == "_id":
            out["id"] = str(v)
        elif isinstance(v, ObjectId):
            out[k] = str(v)
        else:
            out[k] = v
    return out


def must_exist(coll: str, _id: str) -> dict:
    doc = db[coll].find_one({"_id": oid(_id)})
    if not doc:
        raise HTTPException(404, f"{coll[:-1] if coll.endswith('s') else coll} {_id} not found")
    return doc


def now() -> datetime:
    return datetime.now(timezone.utc)


def find_vegueria_by_point(lat: float, lon: float) -> Optional[dict]:
    """Vegueria whose comarca polygon contains the point (GeoJSON order is lon, lat)."""
    comarca = db.comarques.find_one(
        {"geometry": {"$geoIntersects": {"$geometry": {"type": "Point", "coordinates": [lon, lat]}}}}
    )
    if not comarca:
        return None
    veg = db.vegueries.find_one({"_id": comarca["vegueria_id"]})
    if not veg:
        return None
    return {"vegueria": ser(veg), "comarca": comarca["name"]}


# --------------------------------------------------------------------------- #
# Models
# --------------------------------------------------------------------------- #
class UserIn(BaseModel):
    name: str
    email: Optional[str] = None


class VegueriaIn(BaseModel):
    name: str


class GeoJSONPolygon(BaseModel):
    type: Literal["Polygon", "MultiPolygon"]
    coordinates: list  # [lon, lat] pairs, GeoJSON order


class ComarcaIn(BaseModel):
    name: str
    vegueria_id: str
    geometry: GeoJSONPolygon


class ImageIn(BaseModel):
    user_id: str
    data_base64: str
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    # If omitted, it is detected from lat/lon via the comarca polygons.
    vegueria_id: Optional[str] = None


class StoryIn(BaseModel):
    title: str
    content: str
    vegueria_id: str
    culture_type: CultureType


class ConquestaIn(BaseModel):
    user_id: str
    vegueria_id: Optional[str] = None  # detected from lat/lon when omitted
    lat: Optional[float] = Field(default=None, ge=-90, le=90)
    lon: Optional[float] = Field(default=None, ge=-180, le=180)
    image_base64: str
    conquered_at: Optional[datetime] = None  # defaults to now (UTC)


# --------------------------------------------------------------------------- #
# Users
# --------------------------------------------------------------------------- #
@app.post("/users", status_code=201, tags=["users"])
def create_user(body: UserIn):
    res = db.users.insert_one({**body.model_dump(), "created_at": now()})
    return ser(db.users.find_one({"_id": res.inserted_id}))


@app.get("/users", tags=["users"])
def list_users(skip: int = 0, limit: int = Query(50, le=200)):
    return [ser(d) for d in db.users.find().skip(skip).limit(limit)]


@app.get("/users/{user_id}", tags=["users"])
def get_user(user_id: str):
    return ser(must_exist("users", user_id))


@app.get("/users/{user_id}/images", tags=["users"])
def user_images(user_id: str, include_data: bool = False, skip: int = 0, limit: int = Query(50, le=200)):
    must_exist("users", user_id)
    proj = None if include_data else {"data_base64": 0}
    cur = db.images.find({"user_id": oid(user_id)}, proj).sort("created_at", -1).skip(skip).limit(limit)
    return [ser(d) for d in cur]


@app.get("/users/{user_id}/conquestes", tags=["users"])
def user_conquestes(
    user_id: str,
    vegueria_id: Optional[str] = None,
    include_image: bool = False,
    skip: int = 0,
    limit: int = Query(50, le=200),
):
    must_exist("users", user_id)
    q: dict = {"user_id": oid(user_id)}
    if vegueria_id:
        q["vegueria_id"] = oid(vegueria_id)
    proj = None if include_image else {"image_base64": 0}
    cur = db.conquestes.find(q, proj).sort("conquered_at", -1).skip(skip).limit(limit)
    return [ser(d) for d in cur]


@app.get("/users/{user_id}/conquestes/summary", tags=["users"])
def user_conquest_summary(user_id: str):
    """Per vegueria: how many times the user conquered it, and the last date."""
    must_exist("users", user_id)
    pipe = [
        {"$match": {"user_id": oid(user_id)}},
        {"$group": {"_id": "$vegueria_id", "times": {"$sum": 1}, "last_conquered_at": {"$max": "$conquered_at"}}},
        {"$lookup": {"from": "vegueries", "localField": "_id", "foreignField": "_id", "as": "v"}},
        {"$unwind": "$v"},
        {"$project": {"_id": 0, "vegueria_id": {"$toString": "$_id"}, "vegueria": "$v.name",
                      "times": 1, "last_conquered_at": 1}},
        {"$sort": {"times": -1}},
    ]
    return list(db.conquestes.aggregate(pipe))


# --------------------------------------------------------------------------- #
# Vegueries
# --------------------------------------------------------------------------- #
@app.post("/vegueries", status_code=201, tags=["vegueries"])
def create_vegueria(body: VegueriaIn):
    if db.vegueries.find_one({"name": body.name}):
        raise HTTPException(409, "Vegueria already exists")
    res = db.vegueries.insert_one(body.model_dump())
    return ser(db.vegueries.find_one({"_id": res.inserted_id}))


@app.get("/vegueries", tags=["vegueries"])
def list_vegueries():
    return [ser(d) for d in db.vegueries.find().sort("name", 1)]


@app.get("/vegueries/{vegueria_id}", tags=["vegueries"])
def get_vegueria(vegueria_id: str):
    return ser(must_exist("vegueries", vegueria_id))


@app.get("/vegueries/{vegueria_id}/comarques", tags=["vegueries"])
def vegueria_comarques(vegueria_id: str, include_geometry: bool = False):
    must_exist("vegueries", vegueria_id)
    proj = None if include_geometry else {"geometry": 0}
    return [ser(d) for d in db.comarques.find({"vegueria_id": oid(vegueria_id)}, proj).sort("name", 1)]


@app.get("/vegueries/{vegueria_id}/images", tags=["vegueries"])
def vegueria_images(vegueria_id: str, include_data: bool = False, skip: int = 0, limit: int = Query(50, le=200),
                    user_id: Optional[str] = None):
    """Photos of a vegueria. Family photos (private) are left out, except those of `user_id`."""
    must_exist("vegueries", vegueria_id)
    proj = None if include_data else {"data_base64": 0}
    visible: list[dict] = [{"private": {"$ne": True}}] + ([{"user_id": oid(user_id)}] if user_id else [])
    cur = db.images.find({"vegueria_id": oid(vegueria_id), "$or": visible}, proj).sort("created_at", -1).skip(skip).limit(limit)
    return [ser(d) for d in cur]


@app.get("/vegueries/{vegueria_id}/stories", tags=["vegueries"])
def vegueria_stories(vegueria_id: str, culture_type: Optional[CultureType] = None):
    must_exist("vegueries", vegueria_id)
    q: dict = {"vegueria_id": oid(vegueria_id)}
    if culture_type:
        q["culture_type"] = culture_type.value
    return [ser(d) for d in db.stories.find(q)]


@app.get("/vegueries/{vegueria_id}/conquestes", tags=["vegueries"])
def vegueria_conquestes(vegueria_id: str, skip: int = 0, limit: int = Query(50, le=200)):
    must_exist("vegueries", vegueria_id)
    cur = (db.conquestes.find({"vegueria_id": oid(vegueria_id)}, {"image_base64": 0})
           .sort("conquered_at", -1).skip(skip).limit(limit))
    return [ser(d) for d in cur]


@app.get("/vegueries/{vegueria_id}/leaderboard", tags=["vegueries"])
def vegueria_leaderboard(vegueria_id: str, limit: int = Query(10, le=100)):
    """Users ranked by number of conquestes in this vegueria."""
    must_exist("vegueries", vegueria_id)
    pipe = [
        {"$match": {"vegueria_id": oid(vegueria_id)}},
        {"$group": {"_id": "$user_id", "times": {"$sum": 1}, "last_conquered_at": {"$max": "$conquered_at"}}},
        {"$sort": {"times": -1}},
        {"$limit": limit},
        {"$lookup": {"from": "users", "localField": "_id", "foreignField": "_id", "as": "u"}},
        {"$unwind": "$u"},
        {"$project": {"_id": 0, "user_id": {"$toString": "$_id"}, "name": "$u.name",
                      "times": 1, "last_conquered_at": 1}},
    ]
    return list(db.conquestes.aggregate(pipe))


# --------------------------------------------------------------------------- #
# Comarques (polygon coordinates, stored as GeoJSON)
# --------------------------------------------------------------------------- #
@app.post("/comarques", status_code=201, tags=["comarques"])
def create_comarca(body: ComarcaIn):
    must_exist("vegueries", body.vegueria_id)
    doc = body.model_dump()
    doc["vegueria_id"] = oid(body.vegueria_id)
    try:
        res = db.comarques.insert_one(doc)
    except Exception as e:  # invalid geometry rejected by the 2dsphere index
        raise HTTPException(422, f"Invalid geometry: {e}")
    return ser(db.comarques.find_one({"_id": res.inserted_id}, {"geometry": 0}))


@app.get("/comarques", tags=["comarques"])
def list_comarques(include_geometry: bool = False):
    proj = None if include_geometry else {"geometry": 0}
    return [ser(d) for d in db.comarques.find({}, proj).sort("name", 1)]


@app.get("/comarques/{comarca_id}", tags=["comarques"])
def get_comarca(comarca_id: str):
    return ser(must_exist("comarques", comarca_id))


# --------------------------------------------------------------------------- #
# Locate: coordinates -> vegueria
# --------------------------------------------------------------------------- #
@app.get("/locate", tags=["locate"])
def locate(lat: float = Query(ge=-90, le=90), lon: float = Query(ge=-180, le=180)):
    """Identify which vegueria (and comarca) contains the given coordinates."""
    found = find_vegueria_by_point(lat, lon)
    if not found:
        raise HTTPException(404, "No vegueria found for these coordinates")
    return found


# --------------------------------------------------------------------------- #
# Images (belong to a user and a vegueria)
# --------------------------------------------------------------------------- #
@app.post("/images", status_code=201, tags=["images"])
def create_image(body: ImageIn):
    must_exist("users", body.user_id)
    if body.vegueria_id:
        veg_id = must_exist("vegueries", body.vegueria_id)["_id"]
    else:
        found = find_vegueria_by_point(body.lat, body.lon)
        if not found:
            raise HTTPException(404, "Could not identify a vegueria from these coordinates")
        veg_id = oid(found["vegueria"]["id"])
    res = db.images.insert_one({
        "user_id": oid(body.user_id),
        "vegueria_id": veg_id,
        "data_base64": body.data_base64,
        "lat": body.lat,
        "lon": body.lon,
        "created_at": now(),
    })
    return ser(db.images.find_one({"_id": res.inserted_id}, {"data_base64": 0}))


@app.get("/images/{image_id}", tags=["images"])
def get_image(image_id: str, include_data: bool = True):
    proj = None if include_data else {"data_base64": 0}
    doc = db.images.find_one({"_id": oid(image_id)}, proj)
    if not doc:
        raise HTTPException(404, "image not found")
    return ser(doc)


@app.delete("/images/{image_id}", status_code=204, tags=["images"])
def delete_image(image_id: str):
    if db.images.delete_one({"_id": oid(image_id)}).deleted_count == 0:
        raise HTTPException(404, "image not found")


# --------------------------------------------------------------------------- #
# Stories (belong to a vegueria and a culture type)
# --------------------------------------------------------------------------- #
@app.post("/stories", status_code=201, tags=["stories"])
def create_story(body: StoryIn):
    veg = must_exist("vegueries", body.vegueria_id)
    doc = body.model_dump()
    doc["vegueria_id"] = veg["_id"]
    doc["culture_type"] = body.culture_type.value
    doc["created_at"] = now()
    res = db.stories.insert_one(doc)
    return ser(db.stories.find_one({"_id": res.inserted_id}))


@app.get("/stories", tags=["stories"])
def list_stories(
    vegueria_id: Optional[str] = None,
    culture_type: Optional[CultureType] = None,
    q: Optional[str] = Query(None, description="Case-insensitive substring in title/content"),
    skip: int = 0,
    limit: int = Query(50, le=200),
):
    filt: dict = {}
    if vegueria_id:
        filt["vegueria_id"] = oid(vegueria_id)
    if culture_type:
        filt["culture_type"] = culture_type.value
    if q:
        import re
        rx = {"$regex": re.escape(q), "$options": "i"}
        filt["$or"] = [{"title": rx}, {"content": rx}]
    return [ser(d) for d in db.stories.find(filt).skip(skip).limit(limit)]


@app.get("/stories/near", tags=["stories"])
def stories_near(lat: float = Query(ge=-90, le=90), lon: float = Query(ge=-180, le=180),
                 culture_type: Optional[CultureType] = None):
    """Stories of the vegueria that contains the given coordinates."""
    found = find_vegueria_by_point(lat, lon)
    if not found:
        raise HTTPException(404, "No vegueria found for these coordinates")
    filt: dict = {"vegueria_id": oid(found["vegueria"]["id"])}
    if culture_type:
        filt["culture_type"] = culture_type.value
    return {"vegueria": found["vegueria"], "comarca": found["comarca"],
            "stories": [ser(d) for d in db.stories.find(filt)]}


@app.get("/stories/{story_id}", tags=["stories"])
def get_story(story_id: str):
    return ser(must_exist("stories", story_id))


@app.delete("/stories/{story_id}", status_code=204, tags=["stories"])
def delete_story(story_id: str):
    if db.stories.delete_one({"_id": oid(story_id)}).deleted_count == 0:
        raise HTTPException(404, "story not found")


@app.get("/users/{user_id}/story", tags=["stories"])
def user_story(user_id: str, vegueria_id: str,
               culture_type: CultureType = CultureType.castellers):
    """
    Story to tell a kid who points at a vegueria: a random story of (vegueria, culture_type),
    but only if the kid has conquered that vegueria (>= 1 conquesta). GET, so the phone can call
    it through the vision server's GET-only /api proxy.

    -> {conquered, times, story: {id, title, content, culture_type, audio_url} | null}
       story is null when not conquered, or when the pair has no stories yet.
    culture_type defaults to Castellers: for now the figurine choice is not wired in.
    """
    must_exist("users", user_id)
    must_exist("vegueries", vegueria_id)
    times = db.conquestes.count_documents({"user_id": oid(user_id), "vegueria_id": oid(vegueria_id)})
    out: dict = {"conquered": times > 0, "times": times, "story": None}
    if times:
        # $sample picks uniformly at random among the stories of the pair (one today, more later).
        picked = list(db.stories.aggregate([
            {"$match": {"vegueria_id": oid(vegueria_id), "culture_type": culture_type.value}},
            {"$sample": {"size": 1}},
            {"$project": {"title": 1, "content": 1, "culture_type": 1}},
        ]))
        if picked:
            s = ser(picked[0])
            out["story"] = {**s, "audio_url": f"/stories/{s['id']}/audio"}
    return out


# TTS cache: stories are fixed text, and Matxa takes ~6 s per story (measured 2026-12-11:
# 6.4 s for a 1069-char story = 68 s of audio, 3 MB WAV), too slow to synthesise on every point.
TTS_CACHE = Path(__file__).resolve().parent / "runs" / "tts_cache"   # git-ignored (api/runs/)


def story_speech_text(story: dict) -> str:
    """What is read aloud: the title, a pause, then the story."""
    return f"{story.get('title', '').strip()}.\n\n{story.get('content', '').strip()}"


def story_audio_path(story: dict, voice: str) -> Path:
    """Cache file of a story's audio. The text is in the name: an edited story is read anew."""
    h = hashlib.sha1(story_speech_text(story).encode()).hexdigest()[:12]
    return TTS_CACHE / f"{story['_id']}_{h}_v{voice}.wav"


def story_audio_bytes(story: dict, voice: str) -> bytes:
    """WAV of a story, from the disk cache or synthesised once with Matxa and cached."""
    path = story_audio_path(story, voice)
    if path.exists():
        return path.read_bytes()
    wav = assistant.speak(story_speech_text(story), voice)
    TTS_CACHE.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(wav)
    tmp.replace(path)   # atomic: a concurrent reader never sees half a file
    return wav


@app.get("/stories/{story_id}/audio", tags=["stories"])
def story_audio(story_id: str, voice: str = assistant.DEFAULT_VOICE):
    """A story read aloud (audio/wav, Matxa TTS, cached on disk per story and voice)."""
    story = must_exist("stories", story_id)
    cached = story_audio_path(story, voice).exists()
    if not cached and not assistant.has_key():
        raise HTTPException(503, "Text to speech needs AINA_API_KEY (api/.env)")
    try:
        wav = story_audio_bytes(story, voice)
    except Exception as e:
        raise HTTPException(502, f"speech synthesis failed: {e!r}"[:300])
    return Response(wav, media_type="audio/wav", headers={"Cache-Control": "no-cache"})   # texts get edited


@app.get("/culture-types", tags=["stories"])
def culture_types():
    return [c.value for c in CultureType]


# --------------------------------------------------------------------------- #
# Conquestes (user x vegueria, with base64 image and date; repeats allowed)
# --------------------------------------------------------------------------- #
@app.post("/conquestes", status_code=201, tags=["conquestes"])
def create_conquesta(body: ConquestaIn):
    must_exist("users", body.user_id)
    if body.vegueria_id:
        veg_id = must_exist("vegueries", body.vegueria_id)["_id"]
    elif body.lat is not None and body.lon is not None:
        found = find_vegueria_by_point(body.lat, body.lon)
        if not found:
            raise HTTPException(404, "Could not identify a vegueria from these coordinates")
        veg_id = oid(found["vegueria"]["id"])
    else:
        raise HTTPException(422, "Provide vegueria_id or lat+lon")
    res = db.conquestes.insert_one({
        "user_id": oid(body.user_id),
        "vegueria_id": veg_id,
        "image_base64": body.image_base64,
        "conquered_at": body.conquered_at or now(),
    })
    return ser(db.conquestes.find_one({"_id": res.inserted_id}, {"image_base64": 0}))


@app.get("/conquestes", tags=["conquestes"])
def list_conquestes(
    user_id: Optional[str] = None,
    vegueria_id: Optional[str] = None,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
    skip: int = 0,
    limit: int = Query(50, le=200),
):
    filt: dict = {}
    if user_id:
        filt["user_id"] = oid(user_id)
    if vegueria_id:
        filt["vegueria_id"] = oid(vegueria_id)
    if since or until:
        filt["conquered_at"] = {k: v for k, v in (("$gte", since), ("$lte", until)) if v}
    cur = db.conquestes.find(filt, {"image_base64": 0}).sort("conquered_at", -1).skip(skip).limit(limit)
    return [ser(d) for d in cur]


@app.get("/conquestes/{conquesta_id}", tags=["conquestes"])
def get_conquesta(conquesta_id: str):
    return ser(must_exist("conquestes", conquesta_id))


# --------------------------------------------------------------------------- #
@app.get("/health", tags=["meta"])
def health():
    client.admin.command("ping")
    return {"status": "ok", "db": MONGO_DB}


# --------------------------------------------------------------------------- #
# Assistant: voice/text commands routed by CatDecide-1 (logic in assistant.py)
#
#   POST /assistant         {text, user?, vegueria?}         -> action JSON
#   POST /assistant/listen  multipart audio (+ user, vegueria) -> Whisper, then as /assistant
#   POST /assistant/speak   {text, voice?}                   -> audio/wav (Matxa TTS)
#   POST /assistant/transcribe  multipart WAV segment         -> {text} only (live captions)
#
# Every /assistant call is appended to api/runs/<start>_assistant/decisions.jsonl (git-ignored)
# so the thresholds and option wording can be tuned on real utterances. It contains what the
# user said: delete the folder after the event (PROJECT.md §8, no personal data from children).
# --------------------------------------------------------------------------- #
ASSISTANT_LOG = (Path(__file__).resolve().parent / "runs"
                 / f"{datetime.now().strftime('%Y%m%d-%H%M')}_assistant" / "decisions.jsonl")


class AssistantIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    user: Optional[str] = None       # user id or name (the phone page uses either)
    vegueria: Optional[str] = None   # vegueria name the child is pointing at, if any (context)


class SpeakIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    voice: str = assistant.DEFAULT_VOICE   # Matxa voices "0".."7"


def resolve_user(user: Optional[str]) -> Optional[dict]:
    """User doc from an id or a (case-insensitive, exact) name; None if not found."""
    if not user:
        return None
    if ObjectId.is_valid(user):
        doc = db.users.find_one({"_id": ObjectId(user)})
        if doc:
            return doc
    import re
    return db.users.find_one({"name": {"$regex": f"^{re.escape(user.strip())}$", "$options": "i"}})


def assistant_docs() -> list["assistant.Doc"]:
    """Retrieval corpus: all stories (title+content) and photo titles/captions, from Mongo."""
    veg_names = {v["_id"]: v["name"] for v in db.vegueries.find()}
    docs = [assistant.Doc("story", str(s["_id"]), s.get("title", ""), s.get("content", ""),
                          s.get("culture_type"), veg_names.get(s.get("vegueria_id")))
            for s in db.stories.find()]
    for im in db.images.find({}, {"data_base64": 0}):
        caption = im.get("caption") or ""
        caption = "" if caption.strip() == "<unk>" else caption   # archive placeholder
        place = f" ({im['toponim']})" if im.get("toponim") else ""
        docs.append(assistant.Doc("image", str(im["_id"]), im.get("title") or "", caption + place,
                                  im.get("culture_type"), veg_names.get(im.get("vegueria_id"))))
    return docs


def show_data_payload(user_doc: dict, kind: Optional[str]) -> tuple[str, dict]:
    """The user's conquered vegueries and/or photos, plus a short sentence to read aloud."""
    uid = str(user_doc["_id"])
    data: dict = {}
    parts: list[str] = []
    if kind in (None, "conquestes"):
        summ = user_conquest_summary(uid)
        data["conquestes"] = summ
        if summ:
            names = ", ".join(s["vegueria"] for s in summ)
            parts.append(f"Has conquerit {len(summ)} vegueries: {names}.")
        else:
            parts.append("Encara no has conquerit cap vegueria.")
    if kind in (None, "images"):
        imgs = user_images(uid, include_data=False, skip=0, limit=50)
        data["images"] = imgs
        parts.append(f"Tens {len(imgs)} fotos." if imgs else "Encara no tens cap foto.")
    return " ".join(parts), data


def run_assistant(text: str, user: Optional[str], vegueria: Optional[str]) -> dict:
    """Decide (CatDecide or keywords) and execute the action. Never raises for model failures."""
    t0 = time.perf_counter()
    # First of all: a child in danger or very sad gets a fixed, caring answer (assistant.safety).
    level = assistant.safety(text)
    if level:
        return {"action": "safe", "message": assistant.SAFE_MESSAGES[level], "data": {"level": level},
                "sources": [], "decision": None, "degraded": []}     # not logged: it is private
    if assistant.insult(text):           # he gets sad and the page puts him to sleep
        return {"action": "insulted", "message": random.choice(enruc.INSULT_LINES), "data": None,
                "sources": [], "decision": None, "degraded": []}
    vegueries = [v["name"] for v in db.vegueries.find().sort("name", 1)]
    d = assistant.decide(text, vegueries)
    action = assistant.route(d)
    degraded = [d.error] if d.error else []
    out: dict = {"action": action, "message": "", "data": None, "sources": []}

    if action == "add_image":
        u = resolve_user(user)
        out["message"] = assistant.ADD_IMAGE_MESSAGE
        # The server can't take the photo: the app opens the camera, then POSTs it here.
        out["data"] = {"user_id": str(u["_id"]) if u else None,
                       "next": {"method": "POST", "path": "/images",
                                "fields": ["user_id", "data_base64", "lat", "lon", "vegueria_id?"]}}
    elif action == "show_data":
        u = resolve_user(user)
        if not u:
            out["message"] = "No sé qui ets. Entra amb el teu nom i torna-m'ho a demanar."
        else:
            out["message"], out["data"] = show_data_payload(u, assistant.sub(d.data_kind, "all"))
    elif action == "troubleshoot":
        topic = assistant.sub(d.problem, "other") or "other"
        out["message"] = assistant.TROUBLE_MESSAGES[topic]
        out["data"] = {"topic": topic}
    elif action == "ask":
        veg = assistant.sub(d.vegueria) or vegueria   # spoken vegueria wins over pointed one
        hits, notes = assistant.retrieve(text, assistant_docs(), assistant.sub(d.culture), veg)
        out["message"], notes2 = assistant.answer(text, hits)
        degraded += notes + notes2
        out["sources"] = [{"kind": doc.kind, "id": doc.id, "title": doc.title,
                           "vegueria": doc.vegueria, "culture_type": doc.culture_type,
                           "score": round(s, 3)} for doc, s in hits]
    else:  # clarify
        out["message"] = assistant.CLARIFY_MESSAGE

    out["decision"] = d.as_dict()
    out["degraded"] = degraded
    out["latency_ms"] = {"decide": round(d.latency_ms, 1),
                         "total": round(1000 * (time.perf_counter() - t0), 1)}
    try:
        ASSISTANT_LOG.parent.mkdir(parents=True, exist_ok=True)
        with ASSISTANT_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"t": now().isoformat(), "text": text, "vegueria_ctx": vegueria,
                                **{k: out[k] for k in ("action", "message", "decision", "degraded",
                                                       "latency_ms", "sources")}},
                               ensure_ascii=False, default=str) + "\n")
    except OSError:
        pass   # logging must never break the assistant
    return out


@app.post("/assistant", tags=["assistant"])
def assistant_text(body: AssistantIn):
    """Text command (e.g. already transcribed on the phone) -> action + message."""
    return run_assistant(body.text, body.user, body.vegueria)


@app.post("/assistant/listen", tags=["assistant"])
def assistant_listen(audio: UploadFile = File(...), user: Optional[str] = Form(None),
                     vegueria: Optional[str] = Form(None)):
    """Recorded audio (webm/ogg/wav/mp3) -> Whisper transcript -> same as POST /assistant."""
    if not assistant.has_key():
        raise HTTPException(503, "Speech to text needs AINA_API_KEY (api/.env)")
    try:
        text = assistant.transcribe(audio.file.read(), audio.filename or "audio.webm",
                                    audio.content_type or "application/octet-stream")
    except Exception as e:
        raise HTTPException(502, f"transcription failed: {e!r}"[:300])
    if not text:
        return {"action": "clarify", "transcript": "", "message": assistant.CLARIFY_MESSAGE,
                "data": None, "sources": [], "decision": None, "degraded": ["empty transcript"]}
    return {"transcript": text, **run_assistant(text, user, vegueria)}


@app.post("/assistant/transcribe", tags=["assistant"])
def assistant_transcribe(audio: UploadFile = File(...), seq: Optional[int] = Form(None),
                         final: bool = Form(True)):
    """
    Live captions: one speech segment (16-bit WAV from the phone's VAD, vision/client/mic.js)
    -> Whisper text. No routing, no actions. Segments with too little voiced audio are refused
    *before* Whisper (it invents whole sentences on silence/noise, see assistant.py), and known
    invented phrases are dropped after. `seq`/`final` are echoed so the phone can order replies
    (interim = the segment so far, final = the whole segment).
    """
    if not assistant.has_key():
        raise HTTPException(503, "Speech to text needs AINA_API_KEY (api/.env)")
    data = audio.file.read()
    stats = assistant.speech_stats(data)   # None for non-WAV input: no gate
    out = {"seq": seq, "final": final, "text": "", "rejected": None, "stats": stats, "ms": None}
    if stats is not None and stats["voiced_ms"] < assistant.MIN_VOICED_MS:
        out["rejected"] = "no speech"
    else:
        t0 = time.perf_counter()
        try:
            text = assistant.transcribe(data, audio.filename or "segment.wav",
                                        audio.content_type or "audio/wav")
        except Exception as e:
            raise HTTPException(502, f"transcription failed: {e!r}"[:300])
        out["ms"] = round(1000 * (time.perf_counter() - t0))
        if assistant.is_hallucination(text):
            out["rejected"] = f"hallucination: {text}"[:200]
        else:
            out["text"] = text
    try:   # same run folder as the assistant decisions; contains what was said (see above)
        log = ASSISTANT_LOG.with_name("transcripts.jsonl")
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as f:
            # What a child confides is shown to them but never written down.
            if assistant.safety(out["text"]):
                logged = {**out, "text": "[private]"}
            else:
                logged = out
            f.write(json.dumps({"t": now().isoformat(), "bytes": len(data), **logged},
                               ensure_ascii=False, default=str) + "\n")
    except OSError:
        pass
    return out


@app.post("/assistant/micprobe", tags=["assistant"])
def assistant_micprobe(audio: UploadFile = File(...), meta: str = Form("{}")):
    """
    Debug only (phone page &micprobe=1): the last <= 30 s of 16 kHz audio the phone's VAD saw,
    uploaded when the mic is switched off, to replay offline through mic.js's Segmenter and tune
    it. Saved next to the assistant logs (api/runs/, git-ignored; contains a voice: delete after).
    """
    d = ASSISTANT_LOG.parent
    d.mkdir(parents=True, exist_ok=True)
    stem = d / f"micprobe_{datetime.now():%H%M%S}"
    stem.with_suffix(".wav").write_bytes(audio.file.read())
    stem.with_suffix(".json").write_text(meta, encoding="utf-8")
    return {"saved": stem.name}


@app.post("/assistant/speak", tags=["assistant"])
def assistant_speak(body: SpeakIn):
    """Text -> Catalan speech (audio/wav). Catalan only; write dates as words (guide tip)."""
    if not assistant.has_key():
        raise HTTPException(503, "Text to speech needs AINA_API_KEY (api/.env)")
    # Disk cache by (text, voice): Enruc repeats his lines and quiz questions, Matxa takes ~0.7 s.
    import hashlib
    path = TTS_CACHE / f"say_{hashlib.sha1(f'{body.voice}|{body.text}'.encode()).hexdigest()}.wav"
    if path.exists():
        return Response(path.read_bytes(), media_type="audio/wav")
    try:
        wav = assistant.speak(body.text, body.voice)
    except Exception as e:
        raise HTTPException(502, f"speech synthesis failed: {e!r}"[:300])
    try:
        TTS_CACHE.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(wav)
        tmp.replace(path)   # atomic, as for the stories
    except OSError:
        pass                # caching must never break speech
    return Response(wav, media_type="audio/wav")


# --------------------------------------------------------------------------- #
# Enruc: each kid's own donkey (logic in enruc.py, state in the `enruc` collection)
# Slice 1 = the home loop of USERXP.md §2: announce (figura, vegueria) -> story -> one question.
#
#   GET  /assistant/enruc/thinking -> {say, lines}  short filler lines for while we think
#   GET  /assistant/enruc/{user}   -> {name, stats, state: {needs, mood, worst_need}, say: hello}
#   POST /assistant/enruc/place    {user, vegueria, figura}  a figurine stood still on a vegueria
#                                  -> {kind: story|nothing|no_user, say, story?}
#   POST /assistant/enruc/heard    {user, story_id}  story listened to the end -> the question
#                                  (+ `invite`: "any doubts?", for pages that can listen)
#   POST /assistant/enruc/answer   {user, choice}    tapped answer: 0..2, or -1 = "no me'n recordo"
#
# Under /assistant so the phone reaches them through the vision server's /api/assistant* proxy.
# Every response carries `state` (needs 0..100 + mood, slice 2) so the phone redraws Enruc.
# Every call is appended to <ASSISTANT_LOG dir>/enruc.jsonl.
# --------------------------------------------------------------------------- #
Figura = Literal["casteller", "gegant", "llibre"]   # vision slugs (VISION.md event contract)


def utc(t: Optional[datetime]) -> Optional[datetime]:
    """Mongo gives naive UTC datetimes back: make them tz-aware so they compare with now()."""
    if t is None or t.tzinfo is not None:
        return t
    return t.replace(tzinfo=timezone.utc)


def enruc_doc(user_oid: ObjectId) -> dict:
    """The kid's Enruc, created on first use (upsert: two concurrent first calls make one)."""
    new = {"user_id": user_oid, "name": "Enruc", "created_at": now(),
           "heard": [],        # [{story_id, vegueria_id, at}]: what he has told this kid
           "solved": [],       # quiz keys answered right (they are not asked again first)
           "pending": None,    # the open question {quiz (with answer), story_id, asked_at}
           "last_answer_at": None,   # feeds the `joc` need
           "evo": enruc.new_evo(),   # evolution: XP per figurine + style (slice 3)
           "clock": {},              # dev time travel of the `foto` need (see enruc_dev)
           "stats": {"stories": 0, "correct": 0, "wrong": 0}}
    db.enruc.update_one({"user_id": user_oid}, {"$setOnInsert": new}, upsert=True)
    return db.enruc.find_one({"user_id": user_oid})


def enruc_state(doc: dict) -> dict:
    """
    Enruc's needs and mood now. Last-fed times come from what the kid did: the last story heard
    to the end (historia), the last answer (joc), the latest photo or conquesta (foto). A need
    never fed counts from the day he was born (the doc's created_at), so a new kid meets a content
    Enruc, not one who says he missed them (USERXP.md §3.2).
    """
    uid = doc["user_id"]
    # dev time travel can't move the kid's photos, so it stores a shifted `foto_at` and a cut:
    # only photos taken after the cut count as newer than the shifted time.
    clock = doc.get("clock") or {}
    cut = utc(clock.get("foto_cut"))
    since = {"$gt": cut} if cut else {"$exists": True}
    photo = [utc(d.get("created_at")) for d in
             db.images.find({"user_id": uid, "created_at": since}, {"created_at": 1}).sort("created_at", -1).limit(1)]
    photo += [utc(d.get("conquered_at")) for d in
              db.conquestes.find({"user_id": uid, "conquered_at": since}, {"conquered_at": 1})
              .sort("conquered_at", -1).limit(1)]
    photo += [utc(clock.get("foto_at"))]
    photo = [t for t in photo if t]
    heard = [utc(h["at"]) for h in doc.get("heard", [])]
    born = utc(doc.get("created_at"))
    last = {"historia": max(heard) if heard else born,
            "joc": utc(doc.get("last_answer_at")) or born,
            "foto": max(photo) if photo else born}
    st = enruc.state(enruc.need_levels(last, now()))
    st["evolution"] = enruc.evolution_state(evo_of(doc))
    return st


def evo_of(doc: dict) -> dict:
    """The doc's evolution state (Enrucs created before slice 3 have none: a fresh Ruquet)."""
    return doc.get("evo") or enruc.new_evo()


def enruc_gain(doc: dict, culture: Optional[str], amount: int) -> Optional[dict]:
    """
    Give XP to the figurine of a story's culture and save it. Returns {form, label, say} if he
    just evolved (the page plays the evolution), else None. Unknown culture -> no XP.
    """
    fig = enruc.CULTURE_FIG.get(culture or "")
    if not fig:
        return None
    evo, form = enruc.gain_xp(evo_of(doc), fig, amount)
    db.enruc.update_one({"_id": doc["_id"]}, {"$set": {"evo": evo}})
    if not form:
        return None
    label = enruc.form_label(form)
    return {"form": form, "label": label, "say": enruc.EVOLVE_LINE.format(label=label)}


def enruc_log(entry: dict) -> None:
    """Append one Enruc interaction to the run log (never raises)."""
    try:
        log = ASSISTANT_LOG.with_name("enruc.jsonl")
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"t": now().isoformat(), **entry}, ensure_ascii=False, default=str) + "\n")
    except OSError:
        pass


def resolve_vegueria(v: str) -> Optional[dict]:
    """Vegueria doc from an id or a name (accent/case-insensitive)."""
    if ObjectId.is_valid(v):
        doc = db.vegueries.find_one({"_id": ObjectId(v)})
        if doc:
            return doc
    return next((d for d in db.vegueries.find() if assistant.norm(d["name"]) == assistant.norm(v)), None)


def place_pool() -> list[str]:
    """All places named in any story's facts (wrong options for the 'lloc' questions)."""
    return [f.get("lloc") for s in db.stories.find({}, {"facts.lloc": 1}) for f in (s.get("facts") or [])]


def story_out(s: dict) -> dict:
    """Story as the phone needs it (text for the caption, URL of the cached Matxa audio)."""
    sid = str(s["_id"])
    return {"id": sid, "title": s.get("title", ""), "content": s.get("content", ""),
            "culture_type": s.get("culture_type"), "audio_url": f"/stories/{sid}/audio"}


def first_name(u: dict) -> str:
    """'Laia Vilaseca' -> 'Laia' (Enruc calls the kid by the first name)."""
    return (u.get("name") or "").split(" ")[0]


class EnrucPlaceIn(BaseModel):
    user: str                         # user id or name
    vegueria: str                     # vegueria id or name (the phone sends the name)
    figura: Figura                    # which figurine stands there


class EnrucHeardIn(BaseModel):
    user: str
    story_id: str


class EnrucAnswerIn(BaseModel):
    user: str
    choice: int = Field(ge=-1, le=2)  # button tapped: 0..2 = A..C, -1 = "No me'n recordo"


@app.get("/assistant/enruc/thinking", tags=["enruc"])
def enruc_thinking():
    """
    What Enruc says the instant the child stops talking, while the answer is prepared.

    Declared BEFORE /assistant/enruc/{user} so "thinking" is not read as a kid's name. Needs no
    database and no model: `lines` is every variant, so the client POSTs each one to
    /assistant/speak once at startup (that call is disk-cached) and then plays one with no wait
    at all; `say` is the one to use if it only wants a single line.
    """
    return {"say": enruc.thinking(datetime.now().isoformat()), "lines": enruc.THINKING_LINES,
            "voice": enruc.VOICE}


@app.get("/assistant/enruc/{user}", tags=["enruc"])
def enruc_get(user: str):
    """The kid's Enruc: name, counters and a hello line to say (unknown kid -> anonymous hello)."""
    u = resolve_user(user)
    if not u:
        return {"name": "Enruc", "stats": {}, "say": enruc.HELLO_ANON, "voice": enruc.VOICE}
    doc = enruc_doc(u["_id"])
    st = enruc_state(doc)
    return {"name": doc["name"], "stats": doc["stats"], "voice": enruc.VOICE, "state": st,
            "say": enruc.hello_line(first_name(u), st["needs"])}


@app.post("/assistant/enruc/place", tags=["enruc"])
def enruc_place(body: EnrucPlaceIn):
    """
    A figurine stood still on a vegueria (bases, or the finger + chosen figurine). Enruc
    announces it and tells a story of that (vegueria, figura) pair: unheard first, else a retell.
    Never locked by conquests. Placing anything drops a question left unanswered.
    """
    u = resolve_user(body.user)
    if not u:
        return {"kind": "no_user", "say": enruc.HELLO_ANON, "voice": enruc.VOICE}
    veg = resolve_vegueria(body.vegueria)
    if not veg:
        raise HTTPException(404, f"vegueria {body.vegueria!r} not found")
    doc = enruc_doc(u["_id"])
    culture = enruc.FIGURES[body.figura]["culture"]
    stories = list(db.stories.find({"vegueria_id": veg["_id"], "culture_type": culture}).sort("_id", 1))
    last_heard: dict = {}   # story id -> last time this kid heard it
    for h in doc.get("heard", []):
        t = utc(h["at"])
        last_heard[h["story_id"]] = max(t, last_heard.get(h["story_id"], t))
    unheard = [s for s in stories if s["_id"] not in last_heard]
    heard = sorted([s for s in stories if s["_id"] in last_heard], key=lambda s: last_heard[s["_id"]])
    r = enruc.decide_place(veg["name"], body.figura, unheard, heard[0] if heard else None,
                           key=f"{u['_id']}:{veg['_id']}:{body.figura}:{len(doc.get('heard', []))}")
    db.enruc.update_one({"_id": doc["_id"]}, {"$set": {"pending": None}})
    out = {"kind": r["kind"], "say": r["say"], "vegueria": veg["name"], "figura": body.figura,
           "voice": enruc.VOICE}
    if r["kind"] == "story":
        out["story"] = story_out(r["story"])
        out["retell"] = r["retell"]
    out["state"] = enruc_state(doc)
    enruc_log({"call": "place", "user": str(u["_id"]), "vegueria": veg["name"], "figura": body.figura,
               "kind": out["kind"], "story": out.get("story", {}).get("id")})
    return out


@app.post("/assistant/enruc/heard", tags=["enruc"])
def enruc_heard(body: EnrucHeardIn):
    """
    The kid listened to a story to the end: remember it, then ask ONE question about it
    (USERXP.md §2 step 4). -> {kind: question|done, say, quiz? (without the answer)}
    """
    u = resolve_user(body.user)
    if not u:
        raise HTTPException(404, "user not found")
    story = must_exist("stories", body.story_id)
    doc = enruc_doc(u["_id"])
    q = enruc.pick_question(enruc.build_quizzes(story, place_pool()), set(doc.get("solved", [])))
    pending = None
    if q:
        from dataclasses import asdict
        pending = {"quiz": asdict(q), "story_id": story["_id"], "asked_at": now()}
    db.enruc.update_one({"_id": doc["_id"]}, {
        "$push": {"heard": {"story_id": story["_id"], "vegueria_id": story["vegueria_id"], "at": now()}},
        "$set": {"pending": pending}, "$inc": {"stats.stories": 1}})
    evolved = enruc_gain(doc, story.get("culture_type"), enruc.XP_STORY)
    out = {"voice": enruc.VOICE, "state": enruc_state(db.enruc.find_one({"_id": doc["_id"]})),
           "evolved": evolved,
           # Said before his own question, if the page can listen: "tens algun dubte?" (§6.1).
           "invite": enruc.invite(f"{u['_id']}:{body.story_id}")}
    if q:
        out.update(kind="question", say=enruc.question_speech(q), quiz=q.public())
    else:
        out.update(kind="done", say=enruc.HEARD_NO_QUESTION)
    enruc_log({"call": "heard", "user": str(u["_id"]), "story": body.story_id, "quiz": q.key if q else None})
    return out


@app.post("/assistant/enruc/answer", tags=["enruc"])
def enruc_answer(body: EnrucAnswerIn):
    """
    Tapped answer to the open question. A first wrong tap is kind "retry": the question stays open,
    the answer is not said ("Torna-ho a intentar!"), no XP yet. Otherwise the question closes and
    Enruc says the right answer (correct, wrong on the last try, or "No me'n recordo").
    """
    u = resolve_user(body.user)
    if not u:
        raise HTTPException(404, "user not found")
    doc = enruc_doc(u["_id"])
    pending = doc.get("pending")
    if not pending:
        return {"kind": "no_quiz", "say": enruc.NO_QUIZ, "voice": enruc.VOICE}
    q = enruc.Quiz(**pending["quiz"])
    kind = enruc.verdict(body.choice, q)
    tries = pending.get("tries", 0) + (kind == "wrong")
    if kind == "wrong" and tries < enruc.MAX_TRIES:
        db.enruc.update_one({"_id": doc["_id"]}, {"$set": {"pending.tries": tries, "last_answer_at": now()},
                                                  "$inc": {"stats.retries": 1}})
        enruc_log({"call": "answer", "user": str(u["_id"]), "choice": body.choice, "quiz": q.key, "kind": "retry"})
        return {"kind": "retry", "choice": body.choice, "voice": enruc.VOICE, "tries": tries,
                "say": enruc.verdict_line("retry", q, key=f"{u['_id']}:{q.key}:{tries}"),
                "state": enruc_state(doc), "evolved": None}
    upd: dict = {"$set": {"pending": None, "last_answer_at": now()},
                 "$inc": {f"stats.{'correct' if kind == 'correct' else 'wrong'}": 1}}
    if kind == "correct":
        upd["$addToSet"] = {"solved": q.key}
    db.enruc.update_one({"_id": doc["_id"]}, upd)
    story = db.stories.find_one({"_id": pending["story_id"]}, {"culture_type": 1}) or {}
    evolved = enruc_gain(doc, story.get("culture_type"), enruc.XP_ANSWER)
    n = sum(doc["stats"].get(k, 0) for k in ("correct", "wrong"))
    out = {"kind": kind, "choice": body.choice, "answer": q.answer, "voice": enruc.VOICE,
           "say": enruc.verdict_line(kind, q, key=f"{u['_id']}:{q.key}:{n}"),
           "state": enruc_state(db.enruc.find_one({"_id": doc["_id"]})), "evolved": evolved}
    enruc_log({"call": "answer", "user": str(u["_id"]), "choice": body.choice, "quiz": q.key, "kind": kind})
    return out


MAX_PHOTO_B64 = 4_000_000   # ~3 MB; the phone sends ~0.2 MB (1280 px JPEG)


def jpeg_or_422(b64: str) -> bytes:
    """The bytes of a base64 JPEG (no data: prefix), or HTTP 422."""
    try:
        raw = base64.b64decode(b64, validate=True)
    except ValueError:
        raw = b""
    if not raw.startswith(b"\xff\xd8\xff"):
        raise HTTPException(422, "data_base64 must be a JPEG")
    return raw


class EnrucPhotoIn(BaseModel):
    """A photo taken in the app. lat/lon only find the vegueria: they are never stored or logged."""
    user: str
    data_base64: str = Field(min_length=8, max_length=MAX_PHOTO_B64)   # JPEG, no data: prefix
    lat: Optional[float] = Field(None, ge=-90, le=90)
    lon: Optional[float] = Field(None, ge=-180, le=180)
    vegueria: Optional[str] = None      # where the figurine stands on the map: the photo's place
    figura: Optional[Figura] = None     # that figurine: what the photo is about


@app.post("/assistant/enruc/photo", tags=["enruc"])
def enruc_photo(body: EnrucPhotoIn):
    """
    The family took a photo: store it (feeds the `foto` need) and Enruc thanks them.
    Privacy (USERXP.md §12): only the vegueria is kept, and private=True keeps the photo out of
    other children's galleries. The place is the vegueria where the figurine stands (saved with
    the figurine); else it comes from lat/lon; with neither it is stored without a vegueria.
    """
    u = resolve_user(body.user)
    if not u:
        raise HTTPException(404, "user not found")
    raw = jpeg_or_422(body.data_base64)
    if body.vegueria:
        veg = resolve_vegueria(body.vegueria)
        if not veg:
            raise HTTPException(404, f"vegueria {body.vegueria!r} not found")
    else:
        found = find_vegueria_by_point(body.lat, body.lon) if None not in (body.lat, body.lon) else None
        veg = must_exist("vegueries", found["vegueria"]["id"]) if found else None
    doc = enruc_doc(u["_id"])
    res = db.images.insert_one({"user_id": u["_id"], "vegueria_id": veg["_id"] if veg else None, "figura": body.figura,
                                "data_base64": body.data_base64, "private": True, "created_at": now()})
    line = enruc.pick_line(enruc.PHOTO_PLACE if veg else enruc.PHOTO_NO_PLACE, key=str(res.inserted_id))
    say = enruc.fmt(line, veg["name"]) if veg else line
    enruc_log({"call": "photo", "user": str(u["_id"]), "vegueria": veg["name"] if veg else None,
               "figura": body.figura,
               "bytes": len(raw)})
    return {"kind": "photo", "say": say, "vegueria": veg["name"] if veg else None,
            "figura": body.figura, "voice": enruc.VOICE, "state": enruc_state(doc)}


# --------------------------------------------------------------------------- #
# Travel mode, "Viatges" (USERXP.md §4-§6): the map of the kid's vegueries and the photo missions
#
#   GET  /assistant/enruc/{user}/map  -> {vegueries: [{id, name, stage 0..3, stories,
#                                        questions_right, missions: [...]}], state}
#   POST /assistant/enruc/mission     {user, mission, data_base64} a mission's photo
#
# Stages and XP: enruc.map_stage / XP_MISSION / XP_CONQUEST. Missions: data/missions.json.
# --------------------------------------------------------------------------- #
MISSIONS = {m["id"]: m for m in enruc.load_missions()}


def travel_status(u: dict, doc: dict) -> dict:
    """
    {vegueria_id (str): {stories, questions_right, done: {mission_id: image_id}, legacy}} for one
    kid. stories = stories heard there; questions_right = right answers about its stories (the
    `solved` keys start with the story id); done = mission photos; legacy = an older conquest.
    """
    out: dict = {}
    def slot(vid) -> dict:
        return out.setdefault(str(vid), {"stories": 0, "questions_right": 0, "done": {}, "legacy": False})
    for h in doc.get("heard", []):
        if h.get("vegueria_id"):
            slot(h["vegueria_id"])["stories"] += 1
    sids = [k.split(":")[0] for k in doc.get("solved", [])]
    story_veg = {str(s["_id"]): s.get("vegueria_id") for s in
                 db.stories.find({"_id": {"$in": [oid(s) for s in sids if ObjectId.is_valid(s)]}}, {"vegueria_id": 1})}
    for s in sids:
        if story_veg.get(s):
            slot(story_veg[s])["questions_right"] += 1
    for im in db.images.find({"user_id": u["_id"], "mission_id": {"$in": list(MISSIONS)}},
                             {"mission_id": 1, "vegueria_id": 1}).sort("created_at", 1):
        slot(im["vegueria_id"])["done"][im["mission_id"]] = str(im["_id"])   # the latest one wins
    for c in db.conquestes.find({"user_id": u["_id"], "source": {"$ne": "missions"}}, {"vegueria_id": 1}):
        slot(c["vegueria_id"])["legacy"] = True
    return out


def veg_missions(name: str) -> list[dict]:
    """The missions of a vegueria, in file order."""
    return [m for m in MISSIONS.values() if assistant.norm(m["vegueria"]) == assistant.norm(name)]


@app.get("/assistant/enruc/{user}/map", tags=["enruc"])
def enruc_map(user: str):
    """Every vegueria for the travel map: its stage, what the kid did there, its 3 missions."""
    u = resolve_user(user)
    if not u:
        raise HTTPException(404, "user not found")
    doc = enruc_doc(u["_id"])
    st = travel_status(u, doc)
    vegs = []
    for v in db.vegueries.find({}, {"name": 1}).sort("name", 1):
        s = st.get(str(v["_id"]), {"stories": 0, "questions_right": 0, "done": {}, "legacy": False})
        ms = veg_missions(v["name"])
        done = [m["id"] for m in ms if m["id"] in s["done"]]
        vegs.append({"id": str(v["_id"]), "name": v["name"],
                     "stage": enruc.map_stage(s["stories"], len(done), s["legacy"]),
                     "stories": s["stories"], "questions_right": s["questions_right"],
                     "legacy_conquered": s["legacy"],
                     "missions": [{k: m[k] for k in ("id", "name", "town", "figura", "hint", "story")}
                                  | {"done": m["id"] in s["done"], "image_id": s["done"].get(m["id"])}
                                  for m in ms]})
    return {"vegueries": vegs, "state": enruc_state(doc), "voice": enruc.VOICE}


class EnrucMissionIn(BaseModel):
    """A mission's photo (gallery or camera, shrunk on the phone). No location is sent or kept."""
    user: str
    mission: str
    data_base64: str = Field(min_length=8, max_length=MAX_PHOTO_B64)   # JPEG, no data: prefix


@app.post("/assistant/enruc/mission", tags=["enruc"])
def enruc_mission(body: EnrucMissionIn):
    """
    The photo of a mission. First the photo check (photo_check.py, AINA vision): "no" -> kind
    "nomatch", nothing stored, no XP. Otherwise it is stored private (replacing an earlier photo of the same mission),
    feeds `foto`, +XP_MISSION to the mission's figurine the first time; the third mission of a
    vegueria conquers it (a `conquestes` doc, source "missions", +XP_CONQUEST).
    409 while the vegueria is locked (no story of it heard yet).
    """
    u = resolve_user(body.user)
    if not u:
        raise HTTPException(404, "user not found")
    m = MISSIONS.get(body.mission)
    if not m:
        raise HTTPException(404, f"mission {body.mission!r} not found")
    jpeg_or_422(body.data_base64)
    veg = resolve_vegueria(m["vegueria"])
    if not veg:
        raise HTTPException(404, f"vegueria {m['vegueria']!r} not in the database")
    doc = enruc_doc(u["_id"])
    before = travel_status(u, doc).get(str(veg["_id"]), {"stories": 0, "done": {}, "legacy": False})
    ids = {x["id"] for x in veg_missions(veg["name"])}
    if enruc.map_stage(before["stories"], len(ids & set(before["done"])), before["legacy"]) == 0:
        raise HTTPException(409, enruc.MISSION_LOCKED)
    again = m["id"] in before["done"]                  # replacing the photo that is there now
    # XP is paid once per mission and once per conquest, even after Esborra la foto + a new one:
    # the enruc doc remembers what was paid (missions_paid, conquests_paid).
    paid = again or m["id"] in doc.get("missions_paid", [])
    # Is it the place? Checked BEFORE anything is stored: a "no" doesn't count, stores nothing and
    # keeps an earlier photo of the mission; yes / unsure / error count (USERXP.md §4).
    chk = photo_check.check(body.data_base64, m)
    if chk["verdict"] == "no":
        say = enruc.nomatch_line(m["name"], chk.get("seen", ""), key=f"{u['_id']}:{m['id']}:{now().isoformat()}")
        enruc_log({"call": "mission", "user": str(u["_id"]), "mission": m["id"], "kind": "nomatch",
                   "check": chk})
        done = len(ids & set(before["done"]))
        return {"kind": "nomatch", "say": say, "seen": chk.get("seen", ""), "counted": False,
                "mission": m["id"], "vegueria": veg["name"], "done": done,
                "stage": enruc.map_stage(before["stories"], done, before["legacy"]), "conquered": False,
                "evolved": None, "voice": enruc.VOICE, "check": chk,
                "state": enruc_state(doc)}
    db.images.delete_many({"user_id": u["_id"], "mission_id": m["id"]})
    res = db.images.insert_one({"user_id": u["_id"], "vegueria_id": veg["_id"], "mission_id": m["id"],
                                "figura": m["figura"], "data_base64": body.data_base64, "private": True,
                                "check": chk, "created_at": now()})
    done = len(ids & (set(before["done"]) | {m["id"]}))
    culture = enruc.FIGURES[m["figura"]]["culture"]
    evolved = None if paid else enruc_gain(doc, culture, enruc.XP_MISSION)
    db.enruc.update_one({"_id": doc["_id"]}, {"$addToSet": {"missions_paid": m["id"]}})
    conquered = False
    if done >= enruc.MISSIONS_PER_VEG and not db.conquestes.find_one(
            {"user_id": u["_id"], "vegueria_id": veg["_id"], "source": "missions"}):
        db.conquestes.insert_one({"user_id": u["_id"], "vegueria_id": veg["_id"], "image_base64": body.data_base64,
                                  "conquered_at": now(), "source": "missions"})
        if str(veg["_id"]) not in doc.get("conquests_paid", []):
            evolved = enruc_gain(db.enruc.find_one({"_id": doc["_id"]}), culture, enruc.XP_CONQUEST) or evolved
            db.enruc.update_one({"_id": doc["_id"]}, {"$addToSet": {"conquests_paid": str(veg["_id"])}})
        conquered = True
    kind = "conquered" if conquered else "again" if again else "done"
    say = enruc.mission_line(kind, veg["name"], m["name"], done, key=f"{u['_id']}:{m['id']}:{res.inserted_id}")
    if chk["verdict"] == "yes":                    # he recognised it: say so first
        say = enruc.MISSION_MATCH.format(el_place=enruc.el_place(m["name"])) + say
    enruc_log({"call": "mission", "user": str(u["_id"]), "mission": m["id"], "kind": kind, "done": done,
               "check": chk})
    return {"kind": kind, "say": say, "counted": True, "check": chk, "seen": chk.get("seen", ""),
            "mission": m["id"], "vegueria": veg["name"], "done": done,
            "stage": enruc.map_stage(before["stories"], done, before["legacy"]), "conquered": conquered,
            "image_id": str(res.inserted_id), "evolved": evolved, "voice": enruc.VOICE,
            "state": enruc_state(db.enruc.find_one({"_id": doc["_id"]}))}


class EnrucMissionDeleteIn(BaseModel):
    """Esborra la foto: which child, which mission."""
    user: str
    mission: str


@app.post("/assistant/enruc/mission/delete", tags=["enruc"])
def enruc_mission_delete(body: EnrucMissionDeleteIn):
    """
    The child deletes a mission's photo (USERXP.md §4): the mission is to do again, and a
    vegueria conquered by its missions goes back to 2/3 (its `source: "missions"` conquest is
    removed). XP already earned stays, and a new photo will not pay it again (missions_paid,
    conquests_paid). A POST, not DELETE: the vision server only proxies POST to /api/assistant*.
    404 if the child has no photo for that mission.
    """
    u = resolve_user(body.user)
    if not u:
        raise HTTPException(404, "user not found")
    m = MISSIONS.get(body.mission)
    if not m:
        raise HTTPException(404, f"mission {body.mission!r} not found")
    veg = resolve_vegueria(m["vegueria"])
    if not veg:
        raise HTTPException(404, f"vegueria {m['vegueria']!r} not in the database")
    doc = enruc_doc(u["_id"])
    if not db.images.delete_many({"user_id": u["_id"], "mission_id": m["id"]}).deleted_count:
        raise HTTPException(404, "no photo for this mission")
    # It was paid when it was uploaded (older docs don't have the lists yet): remember that.
    paid = {"missions_paid": m["id"]}
    now_st = travel_status(u, doc).get(str(veg["_id"]), {"stories": 0, "done": {}, "legacy": False})
    ids = {x["id"] for x in veg_missions(veg["name"])}
    done = len(ids & set(now_st["done"]))
    if done < enruc.MISSIONS_PER_VEG:
        gone = db.conquestes.delete_many({"user_id": u["_id"], "vegueria_id": veg["_id"], "source": "missions"})
        if gone.deleted_count:
            paid["conquests_paid"] = str(veg["_id"])
    db.enruc.update_one({"_id": doc["_id"]}, {"$addToSet": paid})
    say = enruc.pick_line(enruc.MISSION_DELETED, f"{u['_id']}:{m['id']}:{now().isoformat()}")
    enruc_log({"call": "mission_delete", "user": str(u["_id"]), "mission": m["id"], "done": done})
    return {"say": say, "mission": m["id"], "vegueria": veg["name"], "done": done,
            "stage": enruc.map_stage(now_st["stories"], done, now_st["legacy"]), "voice": enruc.VOICE,
            "state": enruc_state(db.enruc.find_one({"_id": doc["_id"]}))}


class EnrucIdleIn(BaseModel):
    """The phone's idle timer fired (reason=timer) or his mood just changed (reason=mood)."""
    user: str
    reason: Literal["timer", "mood"] = "timer"
    remarks: int = Field(0, ge=0)   # idle remarks already made since the kid last did something


@app.post("/assistant/enruc/idle", tags=["enruc"])
def enruc_idle(body: EnrucIdleIn):
    """
    Spontaneous behaviour while the kid does nothing: {say ("" = only animate), anim, state}.
    The phone decides when (idle timer / mood change); this decides what, from his state.
    Changes nothing in the database.
    """
    u = resolve_user(body.user)
    if not u:
        raise HTTPException(404, "user not found")
    st = enruc_state(enruc_doc(u["_id"]))
    b = enruc.idle_behaviour(st["needs"], body.reason, body.remarks,
                             key=f"{u['_id']}:{now():%Y%m%d%H%M%S}:{body.remarks}")
    return {**b, "voice": enruc.VOICE, "state": st}


# ---- developer mode: force Enruc's state to test behaviours (env ENRUC_DEV=1 only) --------- #
ENRUC_DEV = os.getenv("ENRUC_DEV", "") == "1"


class EnrucDevIn(BaseModel):
    """
    One developer action on a kid's Enruc:
      travel  seconds=N        : move his clock N s forward (all needs age N s; photos included)
      feed    need=historia|joc|foto|all : that need to 0 now
      starve  need=...|all     : that need to 100 now
      xp      figura=..., amount=N (may be < 0): XP to a figurine (evolves like the real thing)
      reset                    : delete his Enruc (next call creates a fresh Ruquet)
    """
    user: str
    action: Literal["travel", "feed", "starve", "xp", "reset"]
    seconds: int = 0
    need: str = "all"
    figura: Optional[Figura] = None
    amount: int = 0


@app.post("/assistant/enruc/dev", tags=["enruc"])
def enruc_dev(body: EnrucDevIn):
    """Developer tools (403 unless the data API runs with ENRUC_DEV=1). -> {done, evolved?, state}."""
    if not ENRUC_DEV:
        raise HTTPException(403, "developer mode is off (start the data API with ENRUC_DEV=1)")
    u = resolve_user(body.user)
    if not u:
        raise HTTPException(404, "user not found")
    if body.action == "reset":
        db.enruc.delete_one({"user_id": u["_id"]})
        doc = enruc_doc(u["_id"])
        enruc_log({"call": "dev", "user": str(u["_id"]), "action": "reset"})
        return {"done": "reset", "state": enruc_state(doc)}
    doc = enruc_doc(u["_id"])
    evolved = None
    needs = enruc.NEEDS if body.need == "all" else (body.need,)
    if any(n not in enruc.NEEDS for n in needs):
        raise HTTPException(422, f"need must be one of {enruc.NEEDS} or all")
    if body.action == "xp":
        if not body.figura:
            raise HTTPException(422, "xp needs figura")
        evolved = enruc_gain(doc, enruc.FIGURES[body.figura]["culture"], body.amount)
    else:
        # Every need's "last fed" time, as enruc_state sees it now.
        st_last = enruc_last_fed(doc)
        t = now()
        if body.action == "travel":
            new = {n: (v - timedelta(seconds=body.seconds) if v else None) for n, v in st_last.items()}
        else:   # feed -> fed now; starve -> fed a full FILL_S ago (level 100)
            new = dict(st_last)
            for n in needs:
                new[n] = t if body.action == "feed" else t - timedelta(seconds=enruc.FILL_S[n])
        enruc_set_last_fed(doc, new)
    enruc_log({"call": "dev", "user": str(u["_id"]), "action": body.action, "seconds": body.seconds,
               "need": body.need, "figura": body.figura, "amount": body.amount})
    return {"done": body.action, "evolved": evolved, "state": enruc_state(db.enruc.find_one({"_id": doc["_id"]}))}


def enruc_last_fed(doc: dict) -> dict:
    """Last-fed time per need, exactly as enruc_state computes it (never fed = his created_at)."""
    st = enruc_state(doc)
    t = now()
    heard = [utc(h["at"]) for h in doc.get("heard", [])]
    born = utc(doc.get("created_at"))
    out = {"historia": max(heard) if heard else born, "joc": utc(doc.get("last_answer_at")) or born}
    lv = st["needs"].get("foto", 100)   # foto mixes photos + dev clock: from its level (off: full)
    out["foto"] = t - timedelta(seconds=enruc.FILL_S["foto"] * lv / 100)
    return out


def enruc_set_last_fed(doc: dict, last: dict) -> None:
    """
    Write last-fed times back (dev only): historia moves every heard.at by the same shift (the
    newest one lands on the target), joc sets last_answer_at, foto stores a shifted time + cut.
    """
    upd: dict = {}
    heard = doc.get("heard", [])
    if heard and last["historia"]:
        shift = last["historia"] - max(utc(h["at"]) for h in heard)
        upd["heard"] = [{**h, "at": utc(h["at"]) + shift} for h in heard]
    elif last["historia"]:   # never heard a story: a placeholder entry with no story
        upd["heard"] = [{"story_id": None, "vegueria_id": None, "at": last["historia"]}]
    upd["last_answer_at"] = last["joc"]
    upd["clock"] = {"foto_at": last["foto"], "foto_cut": now()}
    db.enruc.update_one({"_id": doc["_id"]}, {"$set": upd})
