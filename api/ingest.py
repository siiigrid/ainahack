"""Seed the database from data/updated.tsv.

Steps
 1. vegueries + comarca polygons (GeoJSON in data/comarques.geojson)
 2. users with Catalan names
 3. scan updated.tsv, classify rows into Gegants / Castellers / Histories, resolve the
    'toponims' column -> coordinates (data/localitzacions.json) -> vegueria
    (main.find_vegueria_by_point, the same function the API uses)
 4. download 10 images per (culture type, vegueria) pair, store them as base64
 5. spread the images over users with very different coverage, and create conquestes

Usage:  python ingest.py [--reset]
Env: MONGO_URI / MONGO_DB as in main.py
"""
import base64
import io
import csv
import json
import random
import re
import sys
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image

from main import db, init_db, find_vegueria_by_point

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
PER_PAIR = 10
MAX_IMG_BYTES = 5_000_000  # download limit; images are stored resized
SHORT_EDGE = 128  # stored images: shortest edge 128px, aspect ratio kept
SEED = 42
rng = random.Random(SEED)

# comarca -> vegueria comes from data/vegueries_comarques.json; the polygon file uses a few other spellings
ALIAS = {"Val d'Aran": "Aran"}
# Lluçanès / Moianès have no polygon of their own in the source file (they sit inside Osona/Bages/Berguedà,
# which are in the same vegueria), so they are simply not stored.

# ---- classification --------------------------------------------------------
GEGANTS = ("gegant",)
HISTORIES_CAT = ("drac", "folklor", "bestiari", "nans", "capgros", "diables", "àliga", "mulassa",
                 "cavallet", "llegend", "rondalla", "literatur", "conte")
HISTORIES_TXT = ("àliga", "mulassa", "bestiari", "capgros")


def classify(cats: str, title: str) -> str | None:
    c = cats.lower()
    if any(k in c for k in GEGANTS) or "gegant" in title.lower():
        return "Gegants"
    # "castells" alone is ambiguous (fortresses), so it must come with cultura popular
    if "casteller" in c or "pilar de caldes" in c or ("castells" in c.split(";") and "cultura popular" in c):
        return "Castellers"
    if any(k in c for k in HISTORIES_CAT) or any(k in title.lower() for k in HISTORIES_TXT):
        return "Histories"
    return None


# ---- step 1: geography -----------------------------------------------------
def load_geography():
    vcfg = json.load(open(DATA / "vegueries_comarques.json", encoding="utf-8"))
    com2veg = {}
    for veg, comarques in vcfg["vegueries"].items():
        for c in comarques:
            com2veg[c["nom"]] = veg
    veg_ids = {}
    for veg in vcfg["vegueries"]:
        veg_ids[veg] = db.vegueries.insert_one({"name": veg}).inserted_id
    gj = json.load(open(DATA / "comarques.geojson", encoding="utf-8"))
    for f in gj["features"]:
        name = f["properties"]["nom_comar"]
        veg = com2veg.get(ALIAS.get(name, name))
        if not veg:
            print("  !! comarca without vegueria:", name)
            continue
        db.comarques.insert_one({"name": name, "vegueria_id": veg_ids[veg], "geometry": f["geometry"]})
    print(f"vegueries: {db.vegueries.count_documents({})}, comarques: {db.comarques.count_documents({})}")
    return veg_ids


# ---- step 2: users ---------------------------------------------------------
NAMES = [
    # (name, coverage) coverage: "all" | int n of vegueries | list of vegueria names ; activity = relative upload volume
    ("Jordi Puigdomènech", "all", 10),
    ("Marta Ferrer i Soler", "all", 4),
    ("Pau Casals Vidal", 6, 6),
    ("Núria Bosch Serra", 5, 3),
    ("Arnau Roca Pujol", 4, 5),
    ("Laia Vilaseca", 3, 2),
    ("Oriol Camps Riera", 3, 4),
    ("Montserrat Prat", 2, 3),
    ("Biel Cabrera Mas", 2, 1),
    ("Aina Garriga", 1, 2),
    ("Roger Valls Teixidor", 1, 1),
    ("Mireia Sala Costa", 7, 2),
]


def make_users(veg_names, veg_ids):
    users = []
    now = datetime.now(timezone.utc)
    for name, cov, act in NAMES:
        if cov == "all":
            vs = list(veg_names)
        else:
            vs = rng.sample(veg_names, cov)
        email = re.sub(r"[^a-z.]", "", name.lower().replace(" ", ".").replace("í", "i").replace("è", "e")
                       .replace("ú", "u").replace("ò", "o").replace("à", "a").replace("ó", "o")) + "@example.cat"
        doc = {"name": name, "email": email, "created_at": now - timedelta(days=rng.randint(60, 400))}
        doc["_id"] = db.users.insert_one(doc).inserted_id
        users.append({"doc": doc, "veg": {str(veg_ids[v]) for v in vs}, "act": act})
    return users


# ---- step 3: scan ----------------------------------------------------------
def scan(veg_by_id):
    csv.field_size_limit(10 ** 9)
    loc = json.load(open(DATA / "localitzacions.json", encoding="utf-8"))
    cache: dict[str, tuple | None] = {}

    def resolve(toponims: str):
        for part in toponims.split(";"):
            part = part.strip()
            for key in (part, re.sub(r"\s*\(.*\)\s*$", "", part)):
                if key in loc:
                    if key not in cache:
                        lat, lon = loc[key]["latlong"]
                        cache[key] = (lat, lon, find_vegueria_by_point(lat, lon))
                    hit = cache[key]
                    if hit[2]:
                        return key, hit[0], hit[1], hit[2]["vegueria"]["id"]
                    break
        return None

    pools = defaultdict(list)  # (culture, vegueria_id) -> candidates
    seen_urls = set()
    n = 0
    with open(DATA / "updated.tsv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f, delimiter="\t"):
            n += 1
            ct = classify(r["categories"], r["titol_fons"])
            if not ct or not r["url"].lower().endswith((".jpg", ".jpeg", ".png")):
                continue
            if r["url"] in seen_urls or r["toponims"] in ("", "<unk>"):
                continue
            hit = resolve(r["toponims"])
            if not hit:
                continue
            seen_urls.add(r["url"])
            key, lat, lon, vid = hit
            pools[(ct, vid)].append({"url": r["url"], "title": r["titol_fons"], "caption": r["caption_fons"],
                                     "toponim": key, "lat": lat, "lon": lon, "culture_type": ct,
                                     "archive": r["nom_arxiu"], "categories": r["categories"]})
    print(f"scanned {n} rows; pools:")
    for (ct, vid), c in sorted(pools.items(), key=lambda x: (x[0][0], veg_by_id[x[0][1]])):
        print(f"  {ct:11s} {veg_by_id[vid]:20s} {len(c)}")
    return pools


# ---- step 4: download ------------------------------------------------------
def fetch(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read(MAX_IMG_BYTES + 1)
        if len(body) > MAX_IMG_BYTES or len(body) < 1000:
            return None
        img = Image.open(io.BytesIO(body)).convert("RGB")
        w, h = img.size
        scale = SHORT_EDGE / min(w, h)
        if scale < 1:  # never upscale
            img = img.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.LANCZOS)
        out = io.BytesIO()
        img.save(out, "JPEG", quality=85)
        return base64.b64encode(out.getvalue()).decode()
    except Exception:
        return None


def pick_images(pools, veg_by_id):
    """PER_PAIR images per pool; spread over toponyms first so they are not all from one village."""
    chosen = []
    for key, cands in pools.items():
        rng.shuffle(cands)
        by_top = defaultdict(list)
        for c in cands:
            by_top[c["toponim"]].append(c)
        order = []
        while any(by_top.values()) and len(order) < 60:
            for t in list(by_top):
                if by_top[t]:
                    order.append(by_top[t].pop())
        got = []
        with ThreadPoolExecutor(8) as ex:
            i = 0
            while len(got) < PER_PAIR and i < len(order):
                batch = order[i:i + (PER_PAIR - len(got)) + 2]
                i += len(batch)
                for c, b64 in zip(batch, ex.map(lambda c: fetch(c["url"]), batch)):
                    if b64 and len(got) < PER_PAIR:
                        got.append({**c, "data_base64": b64, "vegueria_id": key[1]})
        print(f"  {key[0]:11s} {veg_by_id[key[1]]:20s} downloaded {len(got)}/{PER_PAIR}")
        chosen += got
    return chosen


# ---- step 5: distribute ----------------------------------------------------
def distribute(images, users):
    now = datetime.now(timezone.utc)
    by_veg = defaultdict(list)
    for im in images:
        by_veg[im["vegueria_id"]].append(im)
    owner_of = {}
    for vid, ims in by_veg.items():
        eligible = [u for u in users if vid in u["veg"]]
        if not eligible:  # make sure no vegueria's images are orphaned
            eligible = [rng.choice(users)]
            eligible[0]["veg"].add(vid)
        weights = [u["act"] for u in eligible]
        for im in ims:
            owner_of[id(im)] = rng.choices(eligible, weights)[0]
    n_img = n_con = 0
    for im in images:
        u = owner_of[id(im)]
        uploaded = now - timedelta(days=rng.randint(1, 330), hours=rng.randint(0, 23))
        doc = {k: im[k] for k in ("data_base64", "lat", "lon", "title", "caption", "toponim", "culture_type",
                                  "archive", "categories")}
        doc["source_url"] = im["url"]
        doc.update(user_id=u["doc"]["_id"], vegueria_id=__import__("bson").ObjectId(im["vegueria_id"]),
                   created_at=uploaded)
        db.images.insert_one(doc)
        n_img += 1
        # one conquesta per upload, plus repeat visits (same user, same place, other dates)
        visits = 1 + (rng.random() < 0.35) + (rng.random() < 0.12)
        for k in range(visits):
            when = uploaded + timedelta(days=rng.randint(0, 60) * k, hours=rng.randint(0, 5))
            db.conquestes.insert_one({"user_id": u["doc"]["_id"], "vegueria_id": doc["vegueria_id"],
                                      "image_base64": im["data_base64"], "conquered_at": min(when, now)})
            n_con += 1
    print(f"images: {n_img}, conquestes: {n_con}")


def main():
    reset = "--reset" in sys.argv
    init_db()
    if db.images.estimated_document_count() or db.users.estimated_document_count():
        if not reset:
            sys.exit("Database already has data; pass --reset to wipe and re-seed.")
    if reset:
        # "stories" is deliberately NOT wiped: it is loaded separately (ingest_stories.py)
        for c in ("users", "vegueries", "comarques", "images", "conquestes"):
            db[c].delete_many({})
    veg_ids = load_geography()
    veg_by_id = {str(v): k for k, v in veg_ids.items()}
    users = make_users(list(veg_ids), veg_ids)
    pools = scan(veg_by_id)
    print("downloading images...")
    images = pick_images(pools, veg_by_id)
    distribute(images, users)


if __name__ == "__main__":
    main()
