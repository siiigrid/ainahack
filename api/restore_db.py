"""Fill MongoDB from the JSON files in data/mongo/ (written by export_db.py).

Run (from api/):  ../.venv/bin/python restore_db.py            # only into an empty database
                  ../.venv/bin/python restore_db.py --force    # REPLACES these collections
Env: MONGO_URI, MONGO_DB (same defaults as main.py). The indexes are created by the API when it
starts. Children's progress (`enruc`) is never touched here, except that --force also clears it,
because it would point to stories that no longer exist.
"""
import os
import sys
from pathlib import Path

from bson.json_util import loads
from pymongo import MongoClient
from pymongo.errors import PyMongoError

SRC = Path(__file__).resolve().parent.parent / "data" / "mongo"
COLLECTIONS = ("vegueries", "comarques", "users", "images", "stories", "conquestes")


def main() -> None:
    """Read every file first, then write, so a broken file leaves the database as it was."""
    name_db = os.getenv("MONGO_DB", "ainahack")
    client = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"), serverSelectionTimeoutMS=3000)
    try:
        client.admin.command("ping")
    except PyMongoError:
        raise SystemExit("MongoDB is not running. From the repo root: docker compose up -d")
    db = client[name_db]
    full = [c for c in COLLECTIONS if db[c].estimated_document_count()]
    if full and "--force" not in sys.argv:
        raise SystemExit(f"{name_db} already has data in {full}. Nothing done; --force replaces it.")

    data = {c: loads((SRC / f"{c}.json").read_text(encoding="utf-8")) for c in COLLECTIONS}
    photos = {i["_id"]: i["data_base64"] for i in data["images"]}
    for c in data["conquestes"]:
        c["image_base64"] = photos[c.pop("image_ref")]      # the copy export_db.py took out

    if "--force" in sys.argv:
        db.enruc.delete_many({})
    for c in COLLECTIONS:
        db[c].delete_many({})
        db[c].insert_many(data[c])
        print(f"{c:11} {db[c].count_documents({}):4} docs")
    print(f"Done: database '{name_db}' is ready.")


if __name__ == "__main__":
    main()
