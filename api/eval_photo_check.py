"""
eval_photo_check.py — how well does photo_check.py tell the mission's place from other photos?

Data (git-ignored, regenerable): data/photo_match/<mission id>/commons_<n>.jpg, free photos from
Wikimedia Commons (one search per place, QUERIES below), with their attribution in
attribution.json. A person looks at the contact sheet (--only-sheet) and lists the downloads a
child following the hint would not take (a detail, an interior, a drawing, another building) in
data/photo_match_exclude.json (committed): ["<mission id>/commons_2.jpg", ...].

Pairs, each sent exactly as the phone sends it (longest side 1280 px, JPEG 82):
  right    every photo vs its own mission            -> should be accepted (yes / unsure)
  wrong    every photo vs a mission of ANOTHER vegueria (seeded) -> should be "no"
  archive  N archive images (Mongo `images`, not family) vs a random mission -> "no"

Reports: accepted on right pairs (counts = yes + unsure, the game's rule), "yes" alone, false
accepts on wrong and archive pairs, errors, latency p50/p90. Everything goes to
api/runs/<YYYYMMDD-HHMM>_photo_check/ (config, one JSON line per call, summary, contact sheets).

    .venv/bin/python api/eval_photo_check.py --fetch      # download (once), then evaluate
    .venv/bin/python api/eval_photo_check.py              # evaluate what is there
"""
import argparse
import base64
import json
import random
import statistics
import sys
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import httpx
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import enruc          # noqa: E402  the missions
import photo_check    # noqa: E402  what we measure

SEED = 20261212
DATA = HERE.parent / "data" / "photo_match"
EXCLUDE = HERE.parent / "data" / "photo_match_exclude.json"   # committed: reviewed by a person
# Wikimedia's bot policy wants "<client>/<version> (<contact or info URL>) <library>"; a
# generic one gets 403. No personal details: the info URL is the API etiquette page.
UA = "EnrucPhotoEval/0.1 (https://www.mediawiki.org/wiki/API:Etiquette) httpx"
# One Commons search per mission: the place's own name, so results are photos of it.
QUERIES = {
    "aran-taull": "Sant Climent de Taüll", "aran-encantats": "Els Encantats Sant Maurici",
    "aran-seu-urgell": "Catedral de la Seu d'Urgell", "bcn-sagrada-familia": "Sagrada Família exterior",
    "bcn-park-guell": "Park Güell salamander", "bcn-sant-jaume": "Plaça de Sant Jaume Barcelona",
    "cc-montserrat": "Montserrat mountain", "cc-vic-placa": "Plaça Major de Vic",
    "cc-berga-patum": "Plaça de Sant Pere Berga", "gi-onyar": "Cases de l'Onyar Girona",
    "gi-dali": "Teatre-Museu Dalí Figueres", "gi-besalu": "Pont de Besalú",
    "pen-vilafranca": "Plaça de la Vila Vilafranca del Penedès", "pen-sitges": "Església de Sant Bartomeu i Santa Tecla Sitges",
    "pen-calafell": "Ciutadella Ibèrica Calafell", "ct-amfiteatre": "Amfiteatre romà de Tarragona",
    "ct-valls": "Plaça del Blat Valls", "ct-montblanc": "Muralles de Montblanc",
    "pon-seu-vella": "Seu Vella de Lleida", "pon-paeria": "Paeria de Lleida",
    "pon-cervera": "Universitat de Cervera", "ebre-delta": "Delta de l'Ebre arrossars",
    "ebre-suda": "Castell de la Suda Tortosa", "ebre-miravet": "Castell de Miravet",
}


def fetch(per_mission: int, log) -> None:
    """Download up to `per_mission` Commons photos per mission (skips missions already done)."""
    attr_path = DATA / "attribution.json"
    attr = json.loads(attr_path.read_text()) if attr_path.exists() else {}
    for mid, q in QUERIES.items():
        d = DATA / mid
        if d.exists() and len(list(d.glob("commons_*.jpg"))) >= per_mission:
            continue
        d.mkdir(parents=True, exist_ok=True)
        url = "https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode({
            "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
            "gsrsearch": f"{q} filetype:bitmap", "gsrlimit": 12, "prop": "imageinfo",
            "iiprop": "url|mime|extmetadata", "iiurlwidth": 1024})
        pages = httpx.get(url, headers={"User-Agent": UA}, timeout=30).json().get("query", {}).get("pages", {})
        n = 0
        for pg in sorted(pages.values(), key=lambda p: p.get("index", 0)):
            ii = (pg.get("imageinfo") or [{}])[0]
            if ii.get("mime") != "image/jpeg" or not ii.get("thumburl"):
                continue
            n += 1
            out = d / f"commons_{n}.jpg"
            r = httpx.get(ii["thumburl"], headers={"User-Agent": UA}, timeout=60, follow_redirects=True)
            r.raise_for_status()
            out.write_bytes(r.content)
            meta = ii.get("extmetadata", {})
            attr[f"{mid}/{out.name}"] = {"title": pg.get("title"), "page": ii.get("descriptionurl"),
                                         "artist": meta.get("Artist", {}).get("value", ""),
                                         "license": meta.get("LicenseShortName", {}).get("value", "")}
            time.sleep(0.5)                                  # be gentle with Commons
            if n >= per_mission:
                break
        log(f"fetch {mid}: {n} photos ({q!r})")
    attr_path.write_text(json.dumps(attr, ensure_ascii=False, indent=1))


def as_phone(img: np.ndarray) -> str:
    """BGR image -> base64 JPEG as the phone's photoShrink() makes it (<= 1280 px, quality 82)."""
    k = min(1.0, 1280 / max(img.shape[:2]))
    if k < 1:
        img = cv2.resize(img, (round(img.shape[1] * k), round(img.shape[0] * k)), interpolation=cv2.INTER_AREA)
    return base64.b64encode(cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 82])[1].tobytes()).decode()


def archive_images(n: int, rng: random.Random) -> list[tuple[str, np.ndarray]]:
    """n archive photos (not family photos) from the local Mongo, seeded."""
    from pymongo import MongoClient
    db = MongoClient("mongodb://localhost:27017", serverSelectionTimeoutMS=2000)["ainahack"]
    docs = list(db.images.find({"private": {"$ne": True}, "mission_id": {"$exists": False}},
                               {"title": 1, "data_base64": 1}).sort("_id", 1))
    out = []
    for d in rng.sample(docs, min(n, len(docs))):
        img = cv2.imdecode(np.frombuffer(base64.b64decode(d["data_base64"]), np.uint8), cv2.IMREAD_COLOR)
        if img is not None:
            out.append((f"archive/{d['_id']}", img))
    return out


def sheet(rows, path: Path, title: str) -> None:
    """Contact sheet: thumbnails with 'photo -> mission: verdict (seen)' under each."""
    if not rows:
        return
    tiles = []
    for r in rows[:60]:
        img = cv2.imread(str(DATA / r["photo"])) if not r["photo"].startswith("archive/") else r.get("_img")
        if img is None:
            continue
        t = cv2.resize(img, (240, 180), interpolation=cv2.INTER_AREA)
        t = cv2.copyMakeBorder(t, 0, 44, 0, 0, cv2.BORDER_CONSTANT, value=(255, 255, 255))
        cv2.putText(t, f"{r['photo'][:30]}", (4, 194), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (0, 0, 0), 1)
        cv2.putText(t, f"-> {r['mission'][:18]}: {r['verdict']}", (4, 212), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (0, 0, 160), 1)
        tiles.append(t)
    while len(tiles) % 6:
        tiles.append(np.full_like(tiles[0], 255))
    grid = np.vstack([np.hstack(tiles[i:i + 6]) for i in range(0, len(tiles), 6)])
    cv2.imwrite(str(path), grid)
    print(f"  sheet {title}: {path}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fetch", action="store_true", help="download Commons photos first (once)")
    ap.add_argument("--per-mission", type=int, default=3)
    ap.add_argument("--archive", type=int, default=24, help="archive photos used as negatives")
    ap.add_argument("--workers", type=int, default=4, help="parallel calls to the AINA API")
    ap.add_argument("--model", default=photo_check.MODEL, help="vision model (qwen3.6, gemma4)")
    ap.add_argument("--mode", default=photo_check.MODE, choices=["choice", "direct"], help="prompt (photo_check.py)")
    ap.add_argument("--only-sheet", action="store_true", help="just draw the downloaded photos (to review them)")
    args = ap.parse_args()
    photo_check.MODEL = args.model
    photo_check.MODE = args.mode
    out = HERE / "runs" / (time.strftime("%Y%m%d-%H%M") + f"_photo_check_{args.model}_{args.mode}")
    out.mkdir(parents=True, exist_ok=True)
    lines = []
    def log(s):
        print(s); lines.append(s)
    cfg = {**vars(args), "seed": SEED, "model": photo_check.MODEL, "mode": photo_check.MODE, "max_tokens": photo_check.MAX_TOKENS}
    (out / "config.json").write_text(json.dumps(cfg, indent=1))
    if args.fetch:
        fetch(args.per_mission, log)
    missions = {m["id"]: m for m in enruc.load_missions()}
    exclude = set(json.loads(EXCLUDE.read_text())) if EXCLUDE.exists() else set()
    photos = sorted(str(p.relative_to(DATA)) for p in DATA.glob("*/commons_*.jpg")
                    if str(p.relative_to(DATA)) not in exclude and p.parent.name in missions)
    if args.only_sheet:
        sheet([{"photo": p, "mission": p.split("/")[0], "verdict": "?"} for p in photos], out / "downloaded.jpg", "downloads")
        return
    rng = random.Random(SEED)
    jobs = []                                   # (kind, photo label, image, mission id)
    for ph in photos:
        img = cv2.imread(str(DATA / ph))
        own = ph.split("/")[0]
        others = [m for m in missions.values() if m["vegueria"] != missions[own]["vegueria"]]
        jobs.append(("right", ph, img, own))
        jobs.append(("wrong", ph, img, rng.choice(others)["id"]))
    for label, img in archive_images(args.archive, rng):
        jobs.append(("archive", label, img, rng.choice(list(missions))))
    log(f"{len(photos)} photos ({len(exclude)} excluded), {len(jobs)} calls to {photo_check.MODEL}")

    def run(job):
        kind, label, img, mid = job
        r = photo_check.check(as_phone(img), missions[mid])
        return {"kind": kind, "photo": label, "mission": mid, **r}
    t0 = time.time()
    with ThreadPoolExecutor(args.workers) as ex:
        results = list(ex.map(run, jobs))
    with (out / "results.jsonl").open("w") as f:
        for r in results:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    for r, j in zip(results, jobs):                         # for the sheets of archive photos
        r["_img"] = j[2]

    def rate(rows, verdicts):
        return round(sum(r["verdict"] in verdicts for r in rows) / len(rows), 3) if rows else None
    by = {k: [r for r in results if r["kind"] == k] for k in ("right", "wrong", "archive")}
    ms = sorted(r["ms"] for r in results if r["verdict"] != "error")
    summary = {
        "calls": len(results), "seconds": round(time.time() - t0, 1),
        "right_accepted (yes+unsure)": rate(by["right"], {"yes", "unsure"}),
        "right_yes": rate(by["right"], {"yes"}),
        "wrong_false_accept (yes+unsure)": rate(by["wrong"], {"yes", "unsure"}),
        "archive_false_accept (yes+unsure)": rate(by["archive"], {"yes", "unsure"}),
        "errors": sum(r["verdict"] == "error" for r in results),
        "latency_ms_p50": ms[len(ms) // 2] if ms else None,
        "latency_ms_p90": ms[int(len(ms) * 0.9)] if ms else None,
        "n": {k: len(v) for k, v in by.items()},
    }
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    log(json.dumps(summary, ensure_ascii=False, indent=1))
    sheet([r for r in by["right"] if r["verdict"] in ("no", "error")], out / "missed_right.jpg", "right photos rejected")
    sheet([r for r in by["wrong"] + by["archive"] if r["verdict"] in ("yes", "unsure")], out / "false_accepts.jpg", "false accepts")
    (out / "log.txt").write_text("\n".join(lines) + "\n")
    log(f"-> {out}")


if __name__ == "__main__":
    main()
