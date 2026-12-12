"""Review the kids' stories against their own facts before they reach Mongo.

Why: alia-40b mixes or invents details even when retelling (pilots of 2026-12-11), and neither
sigrid's checker nor alia-40b as a judge catches it. So every story, sigrid's 24 originals and the
variants of generate_stories.py, is reviewed by a reader who sees ONLY the story and the facts it
was given. The reviewer never rewrites: it may only DELETE sentences that state something the
facts do not support, so no new content is introduced. A story is kept if what is left still
retells >= MIN_FACTS facts.

  prepare  -> api/runs/<ts>_review/batch_<i>.json  (stories with numbered facts, one file per reviewer)
  apply    -> reads verdicts_<i>.json next to the batches, deletes the flagged sentences
              (exact text match; a sentence that does not match is reported, never guessed) and
              writes data/cultura/histories_revisades.json, which ingest_stories.py loads.

Verdict format (one per story):
  {"key": "...", "verdict": "ok" | "fix" | "reject", "delete": ["exact sentence", ...],
   "problems": ["why", ...], "facts_left": <int>}

Usage (from api/):  python review_stories.py prepare [--batches 4] [--reuse runs/<earlier>_review]
                    python review_stories.py apply RUN_DIR
"""
import argparse
import json
import re
import subprocess
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VARIANTS = ROOT / "data" / "cultura" / "histories_variants.json"
OUT = ROOT / "data" / "cultura" / "histories_revisades.json"
RUNS = Path(__file__).resolve().parent / "runs"
MIN_FACTS = 3        # facts a story must still retell after deletions
MIN_FACTS_CLEAN = 2  # facts a story with no deletions must retell


def key(h: dict) -> str:
    """Stable id of a story: slug/tema/variant (sigrid's originals are variant 0)."""
    return f"{h['slug']}/{h['tema']}/v{h.get('variant', 0)}"


def all_stories(ref: str = "origin/sigrid") -> list[dict]:
    """sigrid's 24 originals (variant 0, from git) + the generated variants (if any)."""
    def git_json(path):
        return json.loads(subprocess.run(["git", "-C", str(ROOT), "show", f"{ref}:{path}"],
                                         check=True, capture_output=True, text=True).stdout)
    # The combined data/cultura/histories.json has no `fets_usats`; the per-vegueria files have
    # the same 24 stories (checked: identical title and text) WITH the facts each one was given.
    slugs = sorted({h["slug"] for h in git_json("data/cultura/histories.json")["histories"]})
    orig = [{**h, "variant": 0} for s in slugs
            for h in git_json(f"data/cultura/{s}/histories/histories.json")["histories"]]
    var = json.loads(VARIANTS.read_text(encoding="utf-8"))["histories"] if VARIANTS.exists() else []
    return orig + var


def prepare(n_batches: int, reuse: Path | None = None) -> Path:
    """
    Split the stories into n_batches files for independent reviewers. With `reuse` (an earlier
    review run), its verdicts are copied in as verdicts_prev.json and only stories without a
    verdict are batched.
    """
    run = RUNS / f"{datetime.now().strftime('%Y%m%d-%H%M')}_review"
    run.mkdir(parents=True, exist_ok=True)
    done = []
    if reuse:
        done = [v for f in sorted(reuse.glob("verdicts_*.json")) for v in json.loads(f.read_text(encoding="utf-8"))]
        (run / "verdicts_prev.json").write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")
    done_keys = {v["key"] for v in done}
    items = [{"key": key(h), "vegueria": h["vegueria"], "tema": h["tema"],
              "title": h["titol"].strip().strip('"“”«» '), "text": h["text"],
              "facts": [f"{i}. {f['text']}" + (f"  [{f.get('lloc') or ''} {f.get('any') or ''}]"
                                              if f.get("lloc") or f.get("any") else "")
                        for i, f in enumerate(h["fets_usats"], 1)]}
             for h in all_stories() if key(h) not in done_keys]
    for i in range(n_batches):
        (run / f"batch_{i}.json").write_text(json.dumps(items[i::n_batches], ensure_ascii=False, indent=1),
                                            encoding="utf-8")
    print(f"{len(items)} stories in {n_batches} batches -> {run}")
    return run


def apply(run: Path) -> None:
    """Apply the verdicts: delete flagged sentences, keep ok/fix stories, write the approved file."""
    verdicts = {}
    for f in sorted(run.glob("verdicts_*.json")):
        for v in json.loads(f.read_text(encoding="utf-8")):
            verdicts[v["key"]] = v
    kept, report = [], {"ok": 0, "fix": 0, "reject": 0, "missing": 0, "unmatched_deletes": []}
    for h in all_stories():
        k = key(h)
        v = verdicts.get(k)
        if not v:
            report["missing"] += 1
            continue
        # A clean story may be short (2 facts); one that lost sentences must keep MIN_FACTS.
        need = MIN_FACTS_CLEAN if v["verdict"] == "ok" else MIN_FACTS
        if v["verdict"] == "reject" or v.get("facts_left", need) < need:
            report["reject"] += 1
            continue
        text = h["text"]
        for sent in v.get("delete", []):
            if sent in text:
                text = text.replace(sent, "")
            else:   # never guess where a sentence was: report it and reject the story
                report["unmatched_deletes"].append({"key": k, "sentence": sent})
                text = None
                break
        if text is None:
            report["reject"] += 1
            continue
        # Source brackets copied from the fact list ("[Tarragona · 1962]") would be read aloud.
        text = re.sub(r"\s*\[[^\]]*\]", "", text)
        # tidy the spaces / empty paragraphs left by deletions
        text = "\n\n".join(" ".join(p.split()) for p in text.split("\n\n") if p.strip())
        report[v["verdict"]] += 1
        kept.append({**h, "text": text, "revisio": {"verdict": v["verdict"], "deleted": v.get("delete", []),
                                                    "problems": v.get("problems", []), "run": run.name}})
    OUT.write_text(json.dumps({"nota": "Stories reviewed against their own facts (api/review_stories.py): "
                               "only sentences were deleted, nothing was rewritten.",
                               "histories": kept}, ensure_ascii=False, indent=2), encoding="utf-8")
    (run / "apply_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "unmatched_deletes"}),
          f"unmatched deletes: {len(report['unmatched_deletes'])}", f"-> {len(kept)} kept in {OUT}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--batches", type=int, default=4)
    p.add_argument("--reuse", type=Path, help="earlier review run: keep its verdicts, batch only new stories")
    a = sub.add_parser("apply")
    a.add_argument("run", type=Path)
    args = ap.parse_args()
    prepare(args.batches, args.reuse) if args.cmd == "prepare" else apply(args.run)
