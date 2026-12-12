"""
eval_autoalign.py — go/no-go for skipping the manual Align (VISION.md §5.0, iteration 7).

Two INDEPENDENT ways to find the map in a frame without the user:
  * "sift" : SIFT features of the frame vs the rectified reference (assets/map_reference.jpg)
  * "sil"  : the green silhouette fitted to Catalonia's outline (no reference)
There is no hand-labelled ground truth, so we report:
  * success rate and ms/frame of each method (on THIS machine, at phone size 640 px wide),
  * their disagreement in map px (median over a grid, pipeline.homography_error_map_px);
    two independent methods agreeing within a few px is strong evidence both are right,
  * temporal jitter on a logged phone session: the same frame-to-frame consistency check,
  * overlays (both methods drawn) for a visual check.

Usage:
    ../.venv/bin/python eval_autoalign.py [photo dir] [track run dir ...]
Defaults: data/map_photos/jpg and runs/20261212-085024_track. Results go to
runs/<ts>_autoalign_eval/ (results.csv, summary.json, overlays/). Deterministic (SEED only
picks the session frames that get an overlay).
"""

import csv
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np

import pipeline as P

SEED = 7
HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"
TRACK_W = P.TRACK_WIDTH          # phone frames are 640 px wide (track px)
#: Acceptance (plan): error < 2 % of the map width between the two methods.
AGREE_FRAC = 0.02


def to_track(bgr: np.ndarray) -> np.ndarray:
    """Resize any image to the phone's track width (640 px), keeping the aspect ratio."""
    h, w = bgr.shape[:2]
    return cv2.resize(bgr, (TRACK_W, round(h * TRACK_W / w)), interpolation=cv2.INTER_AREA) if w != TRACK_W else bgr


def main(photo_dir: Path, runs: list[Path]) -> None:
    """Run both methods on every image and log the comparison (see module docstring)."""
    geom = json.loads((ASSETS / "map_geometry.json").read_text())
    map_size = tuple(geom["size"])
    outline = np.float64(geom["outline"])
    ref = cv2.imread(str(ASSETS / "map_reference.jpg"))
    sift = P.FeatureMatcher(ref, "sift", 3000)
    agree_px = AGREE_FRAC * map_size[0]

    items = [("photo", p) for p in sorted(photo_dir.glob("*.jpg"))]
    for r in runs:
        items += [(r.name, p) for p in sorted((r / "frames").glob("*.jpg"))]

    out = HERE / "runs" / (time.strftime("%Y%m%d-%H%M") + "_autoalign_eval")
    (out / "overlays").mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(SEED)
    rows = []
    for src, p in items:
        bgr = to_track(cv2.imread(str(p)))                       # track px
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        fs = (bgr.shape[1], bgr.shape[0])
        t0 = time.perf_counter()
        rs = sift.match(gray, fs)                                # H: camera -> map
        t1 = time.perf_counter()
        rl = P.autoalign_silhouette(bgr, outline, map_size)      # H: map -> camera
        t2 = time.perf_counter()
        H_sift = rs.H
        H_sil = np.linalg.inv(rl.H) if rl.H is not None else None   # camera -> map
        err = (P.homography_error_map_px(H_sift, H_sil, map_size)
               if H_sift is not None and H_sil is not None else float("nan"))
        rows.append({"source": src, "image": p.name, "sift_ok": H_sift is not None,
                     "sift_inliers": rs.n_points, "sift_reason": rs.reason,
                     "sift_ms": round((t1 - t0) * 1000, 1),
                     "sil_ok": H_sil is not None, "sil_iou": round(1 - rl.rms_map_px, 3),
                     "sil_reason": rl.reason, "sil_ms": round((t2 - t1) * 1000, 1),
                     "disagree_map_px": round(err, 1)})
        # Overlay: photos always, session frames ~1 in 15.
        if src == "photo" or rng.random() < 1 / 15:
            vis = bgr.copy()
            for H, col in ((H_sil, (0, 0, 255)), (H_sift, (255, 255, 0))):
                if H is not None:
                    q = cv2.perspectiveTransform(outline.reshape(-1, 1, 2), np.linalg.inv(H))
                    cv2.polylines(vis, [np.int32(q)], True, col, 2)
            cv2.putText(vis, f"red=sil cyan=sift  d={err:.0f}px", (8, 24), 0, 0.6, (255, 255, 255), 2)
            cv2.imwrite(str(out / "overlays" / f"{src}_{p.stem}.jpg"), vis)
        print(f"{src:>24} {p.name:>14}  sift {'ok' if H_sift is not None else rs.reason:>14} "
              f"{rs.n_points:4d} inl {rows[-1]['sift_ms']:6.0f} ms | sil "
              f"{'ok' if H_sil is not None else rl.reason:>14} IoU {rows[-1]['sil_iou']:.2f} "
              f"{rows[-1]['sil_ms']:5.0f} ms | d {err:6.1f} px")

    with open(out / "results.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    summary = {}
    for src in dict.fromkeys(r["source"] for r in rows):
        rr = [r for r in rows if r["source"] == src]
        d = np.array([r["disagree_map_px"] for r in rr], float)
        d = d[np.isfinite(d)]
        summary[src] = {
            "n": len(rr),
            "sift_ok": sum(r["sift_ok"] for r in rr), "sil_ok": sum(r["sil_ok"] for r in rr),
            "both_ok": int(len(d)), f"agree_lt_{agree_px:.0f}px": int((d < agree_px).sum()),
            "disagree_median_px": round(float(np.median(d)), 1) if len(d) else None,
            "disagree_p90_px": round(float(np.percentile(d, 90)), 1) if len(d) else None,
            "sift_ms_median": float(np.median([r["sift_ms"] for r in rr])),
            "sil_ms_median": float(np.median([r["sil_ms"] for r in rr])),
        }
    summary["_config"] = {"track_w": TRACK_W, "agree_px": agree_px, "map_size": map_size,
                          "sil_min_iou": P.SIL_MIN_IOU, "sil_fit_long_side": P.SIL_FIT_LONG_SIDE,
                          "photo_dir": str(photo_dir), "runs": [str(r) for r in runs]}
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))
    print("->", out)


if __name__ == "__main__":
    a = sys.argv[1:]
    photo_dir = Path(a[0]) if a else HERE / "data/map_photos/jpg"
    runs = [Path(x) for x in a[1:]] or [HERE / "runs/20261212-085024_track"]
    main(photo_dir, runs)
