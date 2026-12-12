"""Export the game database to JSON files that can live in git (data/mongo/*.json).

Run (from api/):  ../.venv/bin/python export_db.py
The reverse is restore_db.py. Env: MONGO_URI, MONGO_DB (same defaults as main.py).

One file per collection, MongoDB Extended JSON, one document per line (readable git diffs).

Left out on purpose (the repository is shared):
- photos uploaded by families (`private: true`): the app promises nobody else sees them;
- the `enruc` collection: each child's play progress. The API creates a fresh Enruc on first use;
- links to the archive's images (`source_url`, `facts[].url`): never committed (.gitignore), and
  the app does not read them. Title, caption and archive name stay, as attribution.
Every conquesta photo is a copy of an archive photo, so it is stored once, as `image_ref` (the
_id in images.json), and restore_db.py puts the copy back.
"""
import os
from pathlib import Path

from bson.json_util import RELAXED_JSON_OPTIONS, dumps
from pymongo import MongoClient

OUT = Path(__file__).resolve().parent.parent / "data" / "mongo"
COLLECTIONS = ("vegueries", "comarques", "users", "images", "stories", "conquestes")


def clean(name: str, doc: dict, image_ids: dict[str, object]) -> dict:
    """One document as it goes to the file: no links, conquesta photo -> reference."""
    doc = dict(doc)
    if name == "images":
        doc.pop("source_url", None)
    elif name == "stories":
        doc["facts"] = [{k: v for k, v in f.items() if k != "url"} for f in doc.get("facts") or []]
    elif name == "conquestes":
        photo = doc.pop("image_base64")
        if photo not in image_ids:     # a family photo: never export it, say so instead
            raise SystemExit(f"conquesta {doc['_id']}: its photo is not a public archive photo; not exported")
        doc["image_ref"] = image_ids[photo]
    return doc


def main() -> None:
    """Write data/mongo/<collection>.json for every shared collection."""
    db = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"))[os.getenv("MONGO_DB", "ainahack")]
    OUT.mkdir(parents=True, exist_ok=True)
    public = list(db.images.find({"private": {"$ne": True}}).sort("_id", 1))
    image_ids = {i["data_base64"]: i["_id"] for i in public}
    for name in COLLECTIONS:
        docs = public if name == "images" else list(db[name].find().sort("_id", 1))
        lines = [dumps(clean(name, d, image_ids), json_options=RELAXED_JSON_OPTIONS, ensure_ascii=False,
                       separators=(",", ":")) for d in docs]
        path = OUT / f"{name}.json"
        path.write_text("[\n" + ",\n".join(lines) + "\n]\n", encoding="utf-8")
        print(f"{name:11} {len(docs):4} docs  {path.stat().st_size / 1e6:5.2f} MB")


if __name__ == "__main__":
    main()
