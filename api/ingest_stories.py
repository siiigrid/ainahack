"""Load the kids' stories (sigrid branch, written by alia-40b from archive facts) into `stories`.

Source: data/cultura/histories.json, a list of {vegueria, slug, tema, titol, text, fets_usats, ...}.
That file lives on the `sigrid` branch. If it is not in this checkout, the loader reads it with
`git show origin/sigrid:data/cultura/histories.json`, so nothing has to be copied into the tree.

Each story becomes one `stories` doc (same schema as POST /stories, plus provenance):
    {title, content, vegueria_id -> vegueries, culture_type, created_at,
     source: "sigrid/alia-40b", facts: [{text, lloc, any, font, url}]}

tema -> culture_type:  castellers -> Castellers, gegants -> Gegants, folklore -> Histories.

Idempotent: upsert on (vegueria_id, culture_type, title), so it can be rerun after the stories
are regenerated. --reset first deletes the stories with this `source` (and nothing else).

!! After `python ingest.py --reset` (which recreates the vegueries with NEW ObjectIds) rerun this
   with `--reset --warm`: a plain rerun would add new stories next to the old, now dangling ones,
   and the TTS cache is keyed by story id, so it must be re-warmed too.

Usage:  python ingest_stories.py [--reset] [--file PATH] [--ref origin/sigrid] [--warm [TYPE|all]]
        (from api/; --warm pre-synthesises the TTS audio so the demo never waits ~6 s for Matxa)
Env: MONGO_URI / MONGO_DB as in main.py
"""
import argparse
import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FILE = ROOT / "data" / "cultura" / "histories.json"
GIT_PATH = "data/cultura/histories.json"
SOURCE = "sigrid/alia-40b"

# Story theme (sigrid's `tema`) -> culture_type value stored in Mongo (main.CultureType).
TEMA_TO_CULTURE = {"castellers": "Castellers", "gegants": "Gegants", "folklore": "Histories"}


def read_histories(path: Path = DEFAULT_FILE, ref: str = "origin/sigrid") -> list[dict]:
    """The list of stories, from the file if present, else from the git ref (no checkout needed)."""
    if path.exists():
        raw = path.read_text(encoding="utf-8")
    else:
        raw = subprocess.run(["git", "-C", str(ROOT), "show", f"{ref}:{GIT_PATH}"],
                             check=True, capture_output=True, text=True).stdout
    return json.loads(raw)["histories"]


def to_doc(h: dict, veg_ids: dict[str, object]) -> dict:
    """One sigrid story -> one `stories` doc. Raises KeyError on an unknown vegueria or tema."""
    facts = [{k: f.get(k) for k in ("text", "lloc", "any", "font", "url")} for f in h.get("fets_usats", [])]
    return {
        "title": h["titol"].strip().strip('"“”«» '),   # some titles come wrapped in quotes
        "content": h["text"].strip(),
        "vegueria_id": veg_ids[h["vegueria"]],
        "culture_type": TEMA_TO_CULTURE[h["tema"]],
        "source": SOURCE,
        "facts": facts,
    }


def load(db, histories: list[dict], reset: bool = False) -> dict:
    """Upsert the stories into db.stories. Returns counts {inserted, updated, skipped}."""
    if reset:
        db.stories.delete_many({"source": SOURCE})
    veg_ids = {v["name"]: v["_id"] for v in db.vegueries.find()}
    counts = {"inserted": 0, "updated": 0, "skipped": 0}
    for h in histories:
        try:
            doc = to_doc(h, veg_ids)
        except KeyError as e:   # vegueria name or tema not known: report, never guess
            print(f"  !! skipped {h.get('vegueria')!r}/{h.get('tema')!r}: unknown {e}")
            counts["skipped"] += 1
            continue
        key = {k: doc[k] for k in ("vegueria_id", "culture_type", "title")}
        res = db.stories.update_one(key, {"$set": doc,
                                          "$setOnInsert": {"created_at": datetime.now(timezone.utc)}},
                                    upsert=True)
        counts["inserted" if res.upserted_id else "updated"] += 1
    return counts


def main() -> None:
    """CLI entry point: read the stories, upsert them, print a per-pair summary."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--reset", action="store_true", help=f"delete stories with source={SOURCE} first")
    ap.add_argument("--file", type=Path, default=DEFAULT_FILE)
    ap.add_argument("--ref", default="origin/sigrid", help="git ref to read from if --file is missing")
    ap.add_argument("--warm", nargs="?", const="Castellers", metavar="CULTURE_TYPE",
                    help="pre-synthesise the TTS audio of this culture type (default Castellers; "
                         "'all' for every story) into api/runs/tts_cache, ~6 s per story")
    args = ap.parse_args()

    from main import db, init_db, story_audio_bytes   # here, so tests can import without Mongo
    import assistant
    init_db()
    hist = read_histories(args.file, args.ref)
    print(f"{len(hist)} stories read")
    print(load(db, hist, reset=args.reset))
    if args.warm:
        q = {"source": SOURCE} | ({} if args.warm == "all" else {"culture_type": args.warm})
        for s in db.stories.find(q):
            t0 = time.perf_counter()
            wav = story_audio_bytes(s, assistant.DEFAULT_VOICE)
            print(f"  tts {s['culture_type']:<11} {s['title'][:40]:<40} {len(wav) / 1e6:.1f} MB "
                  f"{time.perf_counter() - t0:.1f} s")
    names = {v["_id"]: v["name"] for v in db.vegueries.find()}
    pipe = [{"$match": {"source": SOURCE}},
            {"$group": {"_id": {"v": "$vegueria_id", "c": "$culture_type"}, "n": {"$sum": 1}}}]
    for r in sorted(db.stories.aggregate(pipe), key=lambda r: (names[r["_id"]["v"]], r["_id"]["c"])):
        print(f"  {names[r['_id']['v']]:<22} {r['_id']['c']:<11} {r['n']}")


if __name__ == "__main__":
    main()
