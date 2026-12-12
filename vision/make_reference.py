"""
make_reference.py — build the auto-align reference image of the FINISHED map (VISION.md §5.0).

Run once (and again if the map is repainted):
    ../.venv/bin/python make_reference.py data/map_photos/jpg/IMG_1765.jpg

Steps:
  1. Fit Catalonia's outline to the map's silhouette in the photo
     (pipeline.autoalign_silhouette -> H map px -> photo px).
  2. Rectify the photo into the **map** frame (1000 x 981 px, same as the label mask) and black
     out everything outside the outline dilated by a few px (the table changes on demo day).

Outputs (vision/assets/, small, committed):
    map_reference.jpg        rectified photo, map px
    map_reference_mask.png   255 = inside the (dilated) outline, map px
    map_reference_check.jpg  the photo with the fitted outline + vegueries: check it by eye!
Plus the log of the run in runs/<ts>_make_reference/. Deterministic: no randomness.
"""

import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np

import pipeline as P

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"
RUNS = HERE / "runs"

#: Grow the outline by this many map px in the reference mask (keeps the silhouette edge).
MASK_DILATE_PX = 8


def draw_geometry(img: np.ndarray, H_map2img: np.ndarray, geom: dict) -> np.ndarray:
    """Draw the outline (red) and vegueria rings (magenta), map px -> image px via H_map2img."""
    vis = img.copy()
    t = max(2, img.shape[1] // 400)
    for v in geom["vegueries"]:
        for r in v["rings"]:
            q = cv2.perspectiveTransform(np.float64(r).reshape(-1, 1, 2), H_map2img)
            cv2.polylines(vis, [np.int32(q)], True, (255, 0, 255), t)
    q = cv2.perspectiveTransform(np.float64(geom["outline"]).reshape(-1, 1, 2), H_map2img)
    cv2.polylines(vis, [np.int32(q)], True, (0, 0, 255), t)
    return vis


def main(photo: str) -> None:
    """Build the reference from one photo of the finished map (see module docstring)."""
    geom = json.loads((ASSETS / "map_geometry.json").read_text())
    map_size = tuple(geom["size"])                 # (w, h) map px
    outline = np.float64(geom["outline"])          # map px
    bgr = cv2.imread(photo)                        # photo px (EXIF orientation applied)
    if bgr is None:
        sys.exit(f"cannot read {photo}")
    t0 = time.perf_counter()
    res = P.autoalign_silhouette(bgr, outline, map_size)
    ms = (time.perf_counter() - t0) * 1000
    if res.H is None:
        sys.exit(f"silhouette fit failed: {res.reason}")
    H_map2photo = res.H
    # Rectify: map px <- photo px.
    ref = cv2.warpPerspective(bgr, np.linalg.inv(H_map2photo), map_size, flags=cv2.INTER_AREA)
    mask = P.render_outline(np.eye(3), outline, map_size)
    mask = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE,
                                                      (2 * MASK_DILATE_PX + 1,) * 2))
    ref[mask == 0] = 0
    check = draw_geometry(bgr, H_map2photo, geom)
    check = cv2.resize(check, (1000, round(1000 * check.shape[0] / check.shape[1])))
    ASSETS.mkdir(exist_ok=True)
    cv2.imwrite(str(ASSETS / "map_reference.jpg"), ref, [cv2.IMWRITE_JPEG_QUALITY, 92])
    cv2.imwrite(str(ASSETS / "map_reference_mask.png"), mask)
    cv2.imwrite(str(ASSETS / "map_reference_check.jpg"), check)
    run = RUNS / (time.strftime("%Y%m%d-%H%M") + "_make_reference")
    run.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(run / "check.jpg"), check)
    info = {"photo": str(photo), "iou": round(1 - res.rms_map_px, 4), "fit_ms": round(ms),
            "H_map2photo": H_map2photo.tolist(), "map_size": map_size,
            "mask_dilate_px": MASK_DILATE_PX}
    (run / "result.json").write_text(json.dumps(info, indent=1))
    print(f"IoU {info['iou']}, fit {ms:.0f} ms -> assets/map_reference.jpg ({run.name})")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
