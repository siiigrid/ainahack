"""Load the kids' stories (sigrid branch, written by alia-40b from archive facts) into `stories`.

TEXTS TO EDIT: data/cultura/stories/<vegueria slug>/<tema>/<n>.txt, one story per file (title on
line 1, a blank line, then the text; one sentence per line reads best, lines are joined with
spaces). When that folder exists, each TXT gives the title and text of its story and the JSON
below only the metadata (facts, used by Enruc's questions, and review notes). A story without a
TXT is not imported; a new TXT without JSON entry is imported without facts (so no questions).
After editing: rerun this script (no server restart needed). Kept as short as ~50 words.

Source: data/cultura/histories_revisades.json if present (review_stories.py: sigrid's stories +
generated variants, reviewed against their facts), else sigrid's data/cultura/histories.json,
a list of {vegueria, slug, tema, titol, text, fets_usats, ...}.
That file lives on the `sigrid` branch. If it is not in this checkout, the loader reads it with
`git show origin/sigrid:data/cultura/histories.json`, so nothing has to be copied into the tree.

Each story becomes one `stories` doc (same schema as POST /stories, plus provenance):
    {title, content, vegueria_id -> vegueries, culture_type, created_at,
     source: "sigrid/alia-40b", facts: [{text, lloc, any, font, url}]}

tema -> culture_type:  castellers -> Castellers, gegants -> Gegants, folklore -> Histories.

Idempotent: upsert on (vegueria_id, culture_type, variant, original title), so it can be rerun after
the stories are regenerated or edited (an edited story keeps its id, and what kids heard). --reset first deletes the stories with this `source` (and nothing else).

!! After `python ingest.py --reset` (which recreates the vegueries with NEW ObjectIds) rerun this
   with `--reset --warm`: a plain rerun would add new stories next to the old, now dangling ones,
   and the TTS cache is keyed by story id, so it must be re-warmed too.

Usage:  python ingest_stories.py [--reset] [--file PATH] [--ref origin/sigrid] [--warm [TYPE|all]]
        (from api/; --warm pre-synthesises the TTS audio so the demo never waits ~6 s for Matxa)
Env: MONGO_URI / MONGO_DB as in main.py
"""
import argparse
import json
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FILE = ROOT / "data" / "cultura" / "histories.json"
REVIEWED_FILE = ROOT / "data" / "cultura" / "histories_revisades.json"   # see review_stories.py
TXT_DIR = ROOT / "data" / "cultura" / "stories"      # the editable texts, see the docstring
GIT_PATH = "data/cultura/histories.json"
SOURCE = "sigrid/alia-40b"

# Story theme (sigrid's `tema`) -> culture_type value stored in Mongo (main.CultureType).
TEMA_TO_CULTURE = {"castellers": "Castellers", "gegants": "Gegants", "folklore": "Histories"}


def read_histories(path: Path = DEFAULT_FILE, ref: str = "origin/sigrid") -> list[dict]:
    """
    The list of stories. Preference: the reviewed file (review_stories.py apply: sigrid's stories
    + generated variants, checked against their facts), else `path`, else the git ref.
    """
    if path == DEFAULT_FILE and REVIEWED_FILE.exists():
        path = REVIEWED_FILE
    print(f"reading {path if path.exists() else ref + ':' + GIT_PATH}")
    if path.exists():
        raw = path.read_text(encoding="utf-8")
    else:
        raw = subprocess.run(["git", "-C", str(ROOT), "show", f"{ref}:{GIT_PATH}"],
                             check=True, capture_output=True, text=True).stdout
    return json.loads(raw)["histories"]


def txt_path(h: dict, txt_dir: Path = TXT_DIR) -> Path:
    """Where the editable text of a story lives: <slug>/<tema>/<variant>.txt."""
    return txt_dir / h["slug"] / h["tema"] / f"{h.get('variant', 0)}.txt"


def read_txt(path: Path) -> tuple[str, str]:
    """(title, text) of a story TXT. Line breaks become spaces, blank lines separate paragraphs."""
    title, _, body = path.read_text(encoding="utf-8-sig").strip().partition("\n")
    paras = [" ".join(par.split()) for par in re.split(r"\n\s*\n", body) if par.strip()]
    if not title.strip() or not paras:
        raise ValueError(f"{path}: needs a title on line 1, a blank line and the text")
    return title.strip(), "\n\n".join(paras)


def apply_txt(histories: list[dict], txt_dir: Path = TXT_DIR) -> list[dict]:
    """
    Put the edited texts into the stories (copies). No txt_dir -> unchanged. `orig_titol` keeps
    the JSON title, which identifies the story in Mongo even if its title is edited.
    """
    if not txt_dir.is_dir():
        return histories
    out, used = [], set()
    for h in histories:
        path = txt_path(h, txt_dir)
        if not path.exists():
            print(f"  no TXT, not imported: {path.relative_to(txt_dir)}  (--export-txt creates it)")
            continue
        used.add(path)
        title, text = read_txt(path)
        out.append({**h, "orig_titol": h["titol"], "titol": title, "text": text})
    veg_of = {h["slug"]: h["vegueria"] for h in histories}
    for path in sorted(set(txt_dir.glob("*/*/*.txt")) - used):       # new stories written by hand
        slug, tema = path.parts[-3:-1]
        if slug not in veg_of or tema not in TEMA_TO_CULTURE:
            raise ValueError(f"{path}: unknown vegueria folder or tema ({', '.join(TEMA_TO_CULTURE)})")
        title, text = read_txt(path)
        out.append({"vegueria": veg_of[slug], "slug": slug, "tema": tema, "variant": path.stem,
                    "orig_titol": path.stem, "titol": title, "text": text})   # stable across title edits
    return out


def to_doc(h: dict, veg_ids: dict[str, object]) -> dict:
    """One sigrid story -> one `stories` doc. Raises KeyError on an unknown vegueria or tema."""
    facts = [{k: f.get(k) for k in ("text", "lloc", "any", "font", "url")} for f in h.get("fets_usats", [])]
    return {
        "title": clean_title(h["titol"]),
        "orig_title": clean_title(h.get("orig_titol", h["titol"])),   # identity, see load()
        "content": h["text"].strip(),
        "vegueria_id": veg_ids[h["vegueria"]],
        "culture_type": TEMA_TO_CULTURE[h["tema"]],
        "source": SOURCE,
        "facts": facts,
        "variant": h.get("variant", 0),          # 0 = sigrid's original, >0 = generate_stories.py
        **({"review": h["revisio"]} if h.get("revisio") else {}),
    }


def clean_title(t: str) -> str:
    """Some titles come wrapped in quotes."""
    return t.strip().strip('"“”«» ')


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
        # Variants may share a title. Docs loaded before orig_title existed are found by title.
        key = {k: doc[k] for k in ("vegueria_id", "culture_type", "variant")}
        t = doc["orig_title"]
        old = db.stories.find_one({**key, "$or": [{"orig_title": t}, {"orig_title": None, "title": t}]}, {"_id": 1})
        if old:
            db.stories.update_one({"_id": old["_id"]}, {"$set": doc})
        else:
            db.stories.insert_one({**doc, "created_at": datetime.now(timezone.utc)})
        counts["updated" if old else "inserted"] += 1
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
    ap.add_argument("--export-txt", action="store_true",
                    help="only write the missing TXT files from the JSON (never overwrites one), then stop")
    args = ap.parse_args()
    if args.export_txt:
        for h in read_histories(args.file, args.ref):
            path = txt_path(h)
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(f"{clean_title(h['titol'])}\n\n{h['text'].strip()}\n", encoding="utf-8")
                print(f"  wrote {path.relative_to(ROOT)}")
        return

    from main import db, init_db, story_audio_bytes   # here, so tests can import without Mongo
    import assistant
    init_db()
    hist = apply_txt(read_histories(args.file, args.ref))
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
