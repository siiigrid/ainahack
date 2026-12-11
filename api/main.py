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

Run:  uvicorn main:app --reload      (from the api/ folder)
Env:  MONGO_URI (default mongodb://localhost:27017), MONGO_DB (default ainahack)
"""
import os
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal, Optional

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from pymongo import ASCENDING, DESCENDING, MongoClient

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
    for name in ("users", "vegueries", "comarques", "images", "stories", "conquestes"):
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
def vegueria_images(vegueria_id: str, include_data: bool = False, skip: int = 0, limit: int = Query(50, le=200)):
    must_exist("vegueries", vegueria_id)
    proj = None if include_data else {"data_base64": 0}
    cur = db.images.find({"vegueria_id": oid(vegueria_id)}, proj).sort("created_at", -1).skip(skip).limit(limit)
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
