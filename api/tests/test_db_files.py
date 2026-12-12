"""The shared database files (data/mongo/*.json): complete, consistent and safe to have in git."""
import re

from bson.json_util import loads

from restore_db import COLLECTIONS, SRC


def test_files_are_consistent_and_safe():
    """Every reference resolves; no links, no family photos, no real e-mail addresses."""
    d = {c: loads((SRC / f"{c}.json").read_text(encoding="utf-8")) for c in COLLECTIONS}
    ids = {c: {x["_id"] for x in d[c]} for c in d}
    assert len(d["vegueries"]) == 8 and all(d.values())
    for c in ("comarques", "images", "stories", "conquestes"):
        assert all(x["vegueria_id"] in ids["vegueries"] for x in d[c])
    for c in ("images", "conquestes"):
        assert all(x["user_id"] in ids["users"] for x in d[c])
    assert all(x["image_ref"] in ids["images"] for x in d["conquestes"])
    assert not any(x.get("private") for x in d["images"])
    assert all(u["email"].endswith("@example.cat") for u in d["users"])
    for c in COLLECTIONS:
        assert not re.search(r"https?://", (SRC / f"{c}.json").read_text(encoding="utf-8")), c
