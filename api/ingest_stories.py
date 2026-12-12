"""Load the kids' stories (data/cultura/stories/, plain text files) into `stories`.

TEXTS TO EDIT: data/cultura/stories/<vegueria slug>/<tema>/<name>.txt, one story per file:

    Els borinots                                      <- title, line 1
                                                      <- blank line
    A Sants hi ha una colla de castellers.            <- the text, one sentence per line
    De malnom els diuen borinots!                        (lines are joined with spaces)

    ? De quin color és la camisa? | gris | rosa | verd    <- Enruc's question: RIGHT answer first
    # Font: https://ca.wikipedia.org/wiki/...             <- where it comes from; not read aloud

The recipe: one silly situation that happens to Enruc (he tells it in first person), ONE true
fact about today (the question asks about it or about what happened), and a dry last line. The
mishaps are invented, the fact is not. Plain sentences: no sound effects, no "shout with me", no
years. At most 60 words. The options are shuffled for the child. Several `?` lines are allowed (he asks
one not solved yet); with none, Enruc tells the story and asks nothing. A new file is a new story,
a deleted file removes it, and the file name identifies it (edit the title freely).
After editing: rerun this script (no server restart needed).

Each story becomes one `stories` doc (same schema as POST /stories, plus provenance):
    {title, content, vegueria_id -> vegueries, culture_type, created_at, variant: file name,
     source: "txt", questions: [{ask, options}], facts: []}
The `#` source links stay in the TXT: no links go to Mongo, whose dump is in git (export_db.py).

tema -> culture_type:  castellers -> Castellers, gegants -> Gegants, folklore -> Histories.

THE OLD ARCHIVE STORIES: until 2026-12-12 the stories were written by alia-40b from archive facts
(histories_revisades.json from review_stories.py, else origin/sigrid:data/cultura/histories.json),
source "sigrid/alia-40b". They were too much about dates, so no TXT uses them now. The path still
works: a TXT named like a JSON variant (0.txt, 1.txt...) takes that entry's facts, and
--export-txt writes those files again.

Idempotent: upsert on (vegueria_id, culture_type, variant, original title), so it can be rerun after
the stories are regenerated or edited (an edited story keeps its id, and what kids heard). Stories of ours whose TXT is gone are
deleted. --reset first deletes all of ours. Stories added through the API are never touched.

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
SOURCE = "sigrid/alia-40b"      # provenance of the stories that come from the JSON
TXT_SOURCE = "txt"              # ... and of those written directly as a TXT
OURS = {"source": {"$in": [SOURCE, TXT_SOURCE]}}     # every story this script manages

# Folder name -> vegueria name in Mongo.
SLUG_TO_VEGUERIA = {
    "alt-pirineu-i-aran": "Alt Pirineu i Aran", "barcelona": "Barcelona",
    "camp-de-tarragona": "Camp de Tarragona", "catalunya-central": "Catalunya Central",
    "comarques-gironines": "Comarques Gironines", "penedes": "Penedès", "ponent": "Ponent",
    "terres-de-l-ebre": "Terres de l'Ebre",
}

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
    """
    (title, text) of a story TXT. Line breaks become spaces, blank lines separate paragraphs.
    Question (`?`) and note (`#`) lines are left out: this text is what Enruc reads aloud.
    """
    lines = path.read_text(encoding="utf-8-sig").strip().splitlines()
    title, _, body = "\n".join(x for x in lines if not x.lstrip().startswith(("?", "#"))).partition("\n")
    paras = [" ".join(par.split()) for par in re.split(r"\n\s*\n", body) if par.strip()]
    if not title.strip() or not paras:
        raise ValueError(f"{path}: needs a title on line 1, a blank line and the text")
    return title.strip(), "\n\n".join(paras)


def read_extras(path: Path) -> dict:
    """
    The lines of a story TXT that are not read aloud:
    {"questions": [{ask, options: [right, wrong, wrong]}], "sources": [url]}.
    A question without exactly 3 different answers is an error: the phone has 3 buttons.
    """
    questions, sources = [], []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line.startswith("?"):
            ask, *options = [x.strip() for x in line[1:].split("|")]
            if not ask or len(options) != 3 or not all(options) or len({o.lower() for o in options}) != 3:
                raise ValueError(f"{path}: needs '? question | right | wrong | wrong', got {line!r}")
            questions.append({"ask": ask, "options": options})
        elif line.startswith("#"):
            sources += re.findall(r"https?://\S+", line)
    return {"questions": questions, "sources": sources}


def apply_txt(histories: list[dict], txt_dir: Path = TXT_DIR) -> list[dict]:
    """
    Put the edited texts into the stories (copies). No txt_dir -> unchanged. `orig_titol` keeps
    the JSON title, which identifies the story in Mongo even if its title is edited.
    """
    if not txt_dir.is_dir():
        return histories
    out, used, no_txt = [], set(), 0
    for h in histories:
        path = txt_path(h, txt_dir)
        if not path.exists():
            no_txt += 1
            continue
        used.add(path)
        title, text = read_txt(path)
        out.append({**h, "orig_titol": h["titol"], "titol": title, "text": text,
                    **read_extras(path)})
    if no_txt:
        print(f"  {no_txt} old archive stories have no TXT: not imported (--export-txt would create them)")
    veg_of = SLUG_TO_VEGUERIA
    for path in sorted(set(txt_dir.glob("*/*/*.txt")) - used):       # new stories written by hand
        slug, tema = path.parts[-3:-1]
        if slug not in veg_of or tema not in TEMA_TO_CULTURE:
            raise ValueError(f"{path}: unknown vegueria folder or tema ({', '.join(TEMA_TO_CULTURE)})")
        title, text = read_txt(path)
        out.append({"vegueria": veg_of[slug], "slug": slug, "tema": tema, "variant": path.stem,
                    "orig_titol": path.stem, "titol": title, "text": text,   # stem: stable across title edits
                    "source": TXT_SOURCE, **read_extras(path)})
    return out


def to_doc(h: dict, veg_ids: dict[str, object]) -> dict:
    """One story (read_histories / apply_txt) -> one `stories` doc. Raises KeyError on an unknown vegueria or tema."""
    facts = [{k: f.get(k) for k in ("text", "lloc", "any", "font", "url")} for f in h.get("fets_usats", [])]
    return {
        "title": clean_title(h["titol"]),
        "orig_title": clean_title(h.get("orig_titol", h["titol"])),   # identity, see load()
        "content": h["text"].strip(),
        "vegueria_id": veg_ids[h["vegueria"]],
        "culture_type": TEMA_TO_CULTURE[h["tema"]],
        "source": h.get("source", SOURCE),
        "facts": facts,
        "questions": h.get("questions", []),     # Enruc's own questions, from the `?` lines
        "variant": h.get("variant", 0),          # TXT file name, or the JSON's number
        **({"review": h["revisio"]} if h.get("revisio") else {}),
    }


def clean_title(t: str) -> str:
    """Some titles come wrapped in quotes."""
    return t.strip().strip('"“”«» ')


def prune(db, histories: list[dict]) -> int:
    """
    Delete OUR stories that are not in `histories` any more (their TXT was deleted or renamed).
    Stories added by hand through POST /stories have another source and stay. Returns how many.
    """
    names = {v["_id"]: v["name"] for v in db.vegueries.find()}
    keep = {(h["vegueria"], TEMA_TO_CULTURE[h["tema"]], h.get("variant", 0)) for h in histories}
    gone = [s["_id"] for s in db.stories.find(OURS)
            if (names.get(s["vegueria_id"]), s["culture_type"], s.get("variant", 0)) not in keep]
    return db.stories.delete_many({"_id": {"$in": gone}}).deleted_count


def load(db, histories: list[dict], reset: bool = False) -> dict:
    """Upsert the stories into db.stories. Returns counts {inserted, updated, skipped}."""
    if reset:
        db.stories.delete_many(OURS)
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
    ap.add_argument("--reset", action="store_true", help="delete all the stories managed here first")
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
    try:
        archive = read_histories(args.file, args.ref)
    except (subprocess.CalledProcessError, FileNotFoundError):
        archive = []      # no archive JSON on this machine: the TXT files are enough
    hist = apply_txt(archive)
    if not hist:
        raise SystemExit(f"no stories found in {TXT_DIR}: nothing changed")   # never prune to zero
    print(f"{len(hist)} stories read")
    print(load(db, hist, reset=args.reset))
    print(f"{prune(db, hist)} old stories deleted (no TXT)")
    if args.warm:
        q = OURS | ({} if args.warm == "all" else {"culture_type": args.warm})
        for s in db.stories.find(q):
            t0 = time.perf_counter()
            wav = story_audio_bytes(s, assistant.DEFAULT_VOICE)
            print(f"  tts {s['culture_type']:<11} {s['title'][:40]:<40} {len(wav) / 1e6:.1f} MB "
                  f"{time.perf_counter() - t0:.1f} s")
    names = {v["_id"]: v["name"] for v in db.vegueries.find()}
    pipe = [{"$match": OURS},
            {"$group": {"_id": {"v": "$vegueria_id", "c": "$culture_type"}, "n": {"$sum": 1}}}]
    for r in sorted(db.stories.aggregate(pipe), key=lambda r: (names[r["_id"]["v"]], r["_id"]["c"])):
        print(f"  {names[r['_id']['v']]:<22} {r['_id']['c']:<11} {r['n']}")


if __name__ == "__main__":
    main()
