"""
fit_travel_map.py — put our vegueria borders on the illustrated map of the travel mode (Viatges).

The team draws Catalonia as pixel art (an image generator, `data/figures/mapa.png`, land only,
transparent sea). It has no vegueria borders and its shape is only roughly ours, so:

  0. LAND. The art's alpha also covers its drawn sea (coastal strip, waves): keep only the land.
  1. FIT. Align our land mask (vision/assets/map_geometry.json, "map px", 1000x981) to the art's
     alpha mask ("art px"): similarity from image moments, then an affine refinement with
     cv2.findTransformECC on blurred masks. Reports IoU and outline distances.
  2. LABELS. Warp the vegueria label image into art px, keep it only on the art's land, and give
     every land pixel left without a label (where the drawn coast goes beyond ours) the label of
     the NEAREST labelled pixel. So the regions cover exactly the land that is drawn.
  3. BORDERS. Where the label changes inside the land, draw a border in the art's own style:
     a dark core in the colour of its outer outline (sampled) with a light halo, hard pixels,
     no anti-aliasing. -> vision/assets/viatges_map.webp
  4. REGIONS. Per vegueria, in art px: an SVG path (simplified contours of its label) for the
     page's taps and state colours, and a centre that is surely inside it (the farthest point
     from its edge) for the lock / medal icon. -> vision/assets/viatges_regions.json

    .venv/bin/python vision/fit_travel_map.py                     # data/figures/mapa.png
    .venv/bin/python vision/fit_travel_map.py --core 4 --halo 2   # thicker borders

Every run logs config, numbers and an overlay image to vision/runs/<YYYYMMDD-HHMM>_fit_travel_map/.
Deterministic: nothing random (SEED is kept for the convention).
"""

import argparse
import json
import time
from pathlib import Path

import cv2
import numpy as np

SEED = 0                                   # nothing random here; kept for the convention
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
GEOM = HERE / "assets" / "map_geometry.json"
OUT_MAP = HERE / "assets" / "viatges_map.webp"   # WebP keeps alpha at ~1/10 of the PNG
OUT_REGIONS = HERE / "assets" / "viatges_regions.json"


def land_labels_map_px(g):
    """Vegueria label image in MAP px: 0 = sea/outside, k+1 = g['vegueries'][k]."""
    W, H = g["size"]
    lab = np.zeros((H, W), np.uint8)
    for k, v in enumerate(g["vegueries"]):
        for ring in v["rings"]:
            cv2.fillPoly(lab, [np.array(ring, np.float32).round().astype(np.int32)], k + 1)
    return lab


def moments(mask):
    """Centroid (x, y) and sqrt(area) of a binary mask."""
    m = cv2.moments(mask, True)
    return m["m10"] / m["m00"], m["m01"] / m["m00"], np.sqrt(m["m00"])


def fit(ref, art):
    """
    3x3 matrix taking MAP px -> ART px, from the two land masks (uint8 0/255):
    ref in map px, art in art px. Moments give a similarity art->map (A); ECC refines an affine
    Wm in map px (warp with WARP_INVERSE_MAP: fin(x) = init(Wm x)), so map->art = A^-1 . Wm.
    """
    H, W = ref.shape
    ax, ay, asz = moments(art)
    rx, ry, rsz = moments(ref)
    s = rsz / asz
    A = np.array([[s, 0, rx - s * ax], [0, s, ry - s * ay], [0, 0, 1]], np.float64)   # art -> map
    init = cv2.warpAffine(art, A[:2].astype(np.float32), (W, H), flags=cv2.INTER_NEAREST)
    blur = lambda m: cv2.GaussianBlur(m, (0, 0), 5).astype(np.float32)
    _, Wm = cv2.findTransformECC(blur(ref), blur(init), np.eye(2, 3, dtype=np.float32), cv2.MOTION_AFFINE,
                                 (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 300, 1e-6), None, 5)
    Wm3 = np.vstack([Wm.astype(np.float64), [0, 0, 1]])
    return np.linalg.inv(A) @ Wm3          # map px -> art px


def nearest_fill(lab, land):
    """
    Every land pixel gets the label of the nearest labelled pixel (labels outside land dropped).
    lab, land: art px. Uses distanceTransformWithLabels: the "zero" pixels are the labelled ones,
    each its own seed (DIST_LABEL_PIXEL); a lookup turns the seed id into its vegueria label.
    """
    lab = np.where(land, lab, 0).astype(np.uint8)
    seeds = (lab == 0).astype(np.uint8)        # 0 where labelled (the seeds), 1 elsewhere
    _, ids = cv2.distanceTransformWithLabels(seeds, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
    lut = np.zeros(ids.max() + 1, np.uint8)
    lut[ids[lab > 0]] = lab[lab > 0]           # each seed id -> the label at that seed
    return np.where(land, lut[ids], 0).astype(np.uint8)


def land_mask(rgba, river_px=7, min_island=2000):
    """
    The drawn LAND, art px (bool). The art's alpha also covers its sea decoration (the turquoise
    coastal strip, wave marks), so: water = transparent or blue-ish; an opening with a kernel
    wider than a river (river_px) keeps the coastal strip but drops the rivers, which also reach
    the sea; water connected to the image border is the sea; land = opaque, not sea, and only
    pieces bigger than min_island px (no loose wave marks).
    """
    hsv = cv2.cvtColor(rgba[:, :, :3], cv2.COLOR_BGR2HSV)
    opaque = rgba[:, :, 3] > 128
    blue = (hsv[:, :, 0] >= 80) & (hsv[:, :, 0] <= 110) & (hsv[:, :, 1] >= 60)
    blue = cv2.morphologyEx(blue.astype(np.uint8), cv2.MORPH_OPEN, disk(river_px // 2)) > 0
    water = (~opaque | blue).astype(np.uint8)
    n, comp = cv2.connectedComponents(water, connectivity=4)
    edge_ids = np.unique(np.concatenate([comp[0], comp[-1], comp[:, 0], comp[:, -1]]))
    sea = np.isin(comp, edge_ids[edge_ids > 0]) & (water > 0)
    land = opaque & ~sea
    n, comp, stats, _ = cv2.connectedComponentsWithStats(land.astype(np.uint8), connectivity=4)
    keep = [i for i in range(1, n) if stats[i, cv2.CC_STAT_AREA] >= min_island]
    return np.isin(comp, keep)


def outline_colour(rgba, land):
    """The art's outline colour: the darkest quarter of the pixels on its outer edge (median)."""
    k = np.ones((3, 3), np.uint8)
    edge = (land & ~cv2.erode(land.astype(np.uint8), k, iterations=3).astype(bool))
    px = rgba[edge][:, :3].astype(np.float64)
    lum = px @ [0.114, 0.587, 0.299]           # BGR
    dark = px[lum <= np.percentile(lum, 25)]
    return tuple(int(c) for c in np.median(dark, axis=0))


def borders(lab, land):
    """Pixels where the label changes inside the land (4-neighbours), art px, bool."""
    b = np.zeros_like(land)
    for dy, dx in ((0, 1), (1, 0)):
        a, c = lab[: lab.shape[0] - dy, : lab.shape[1] - dx], lab[dy:, dx:]
        diff = (a != c) & (a > 0) & (c > 0)
        b[: lab.shape[0] - dy, : lab.shape[1] - dx] |= diff
    return b


def disk(r):
    """Hard-edged disk kernel of radius r (pixel-art lines: no anti-aliasing)."""
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


def region_path(mask, eps):
    """SVG path of a region mask (outer contours, area > 150 px), simplified by eps px."""
    cs, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    parts = []
    for c in cs:
        if cv2.contourArea(c) < 150:
            continue
        p = cv2.approxPolyDP(c, eps, True).reshape(-1, 2)
        parts.append("M" + " L".join(f"{x} {y}" for x, y in p) + " Z")
    return " ".join(parts)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("art", nargs="?", default=str(ROOT / "data" / "figures" / "mapa.png"))
    ap.add_argument("--core", type=int, default=3, help="border core width, art px")
    ap.add_argument("--halo", type=int, default=2, help="light halo on each side, art px")
    ap.add_argument("--eps", type=float, default=1.5, help="path simplification, art px")
    args = ap.parse_args()
    out = HERE / "runs" / (time.strftime("%Y%m%d-%H%M") + "_fit_travel_map")
    out.mkdir(parents=True, exist_ok=True)
    (out / "config.json").write_text(json.dumps(vars(args), indent=1))

    g = json.loads(GEOM.read_text())
    rgba = cv2.imread(args.art, cv2.IMREAD_UNCHANGED)
    assert rgba is not None and rgba.shape[2] == 4, "the art must be a PNG with transparency"
    h, w = rgba.shape[:2]
    land = land_mask(rgba)                                       # art px, without the drawn sea
    lab_map = land_labels_map_px(g)                              # map px

    # 1. Fit
    T = fit(((lab_map > 0) * 255).astype(np.uint8), (land * 255).astype(np.uint8))
    lab_raw = cv2.warpAffine(lab_map, T[:2].astype(np.float32), (w, h), flags=cv2.INTER_NEAREST)  # art px
    iou = float(((lab_raw > 0) & land).sum() / ((lab_raw > 0) | land).sum())
    ours = cv2.Canny(((lab_raw > 0) * 255).astype(np.uint8), 50, 150) > 0
    dt = cv2.distanceTransform(255 - cv2.Canny((land * 255).astype(np.uint8), 50, 150), cv2.DIST_L2, 5)
    d = dt[ours]

    # 2. Labels on the drawn land
    lab = nearest_fill(lab_raw, land)

    # 3. Borders: dark core in the outline's colour, light halo around it, only on land
    ink = outline_colour(rgba, land)
    b = borders(lab, land)
    core = cv2.dilate(b.astype(np.uint8), disk(max(1, args.core // 2))).astype(bool) & land
    halo = cv2.dilate(b.astype(np.uint8), disk(max(1, args.core // 2) + args.halo)).astype(bool) & land & ~core
    res = rgba.copy()
    cream = np.array([214, 238, 250], np.float64)                # BGR, the page's cream (#fae[ed]6)
    res[halo, :3] = (res[halo, :3] * 0.35 + cream * 0.65).astype(np.uint8)
    res[core, :3] = ink
    cv2.imwrite(str(OUT_MAP), res, [cv2.IMWRITE_WEBP_QUALITY, 90])

    # 4. Regions
    regions = []
    for k, v in enumerate(g["vegueries"]):
        m = lab == k + 1
        dist = cv2.distanceTransform(m.astype(np.uint8), cv2.DIST_L2, 5)
        cy, cx = np.unravel_index(np.argmax(dist), dist.shape)
        regions.append({"name": v["name"], "slug": v.get("slug"), "path": region_path(m, args.eps),
                        "center": [int(cx), int(cy)], "area": int(m.sum())})
    OUT_REGIONS.write_text(json.dumps({
        "size": [w, h], "frame": "art px of viatges_map.webp (x right, y down)",
        "source": Path(args.art).name, "made_by": "vision/fit_travel_map.py",
        "map_to_art": T.round(6).tolist(), "regions": regions}, ensure_ascii=False, indent=1))

    # Log: numbers + overlays (our coast in red on the art; the regions coloured)
    result = {"iou": round(iou, 4), "outline_px_median": round(float(np.median(d)), 1),
              "outline_px_p90": round(float(np.percentile(d, 90)), 1), "outline_px_max": round(float(d.max()), 1),
              "art_size": [w, h], "ink_bgr": ink, "land_px_unlabelled": int((land & (lab == 0)).sum()),
              "areas": {r["name"]: r["area"] for r in regions}}
    (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1))
    bg = np.full((h, w, 3), (189, 217, 225), np.float64)
    a = rgba[:, :, 3:] / 255
    over = (res[:, :, :3] * a + bg * (1 - a)).astype(np.uint8)
    over[cv2.dilate(ours.astype(np.uint8), disk(1)) > 0] = (40, 40, 230)
    cv2.imwrite(str(out / "overlay_fit.png"), over)
    pal = np.array([[0, 0, 0]] + [[int(c) for c in cv2.cvtColor(np.uint8([[[k * 22, 120, 230]]]), cv2.COLOR_HSV2BGR)[0, 0]]
                                  for k in range(len(regions))], np.uint8)
    cv2.imwrite(str(out / "labels.png"), pal[lab])
    cv2.imwrite(str(out / "viatges_map_preview.png"), (res[:, :, :3] * a + bg * (1 - a)).astype(np.uint8))
    print(json.dumps(result, ensure_ascii=False))
    print(f"-> {OUT_MAP.relative_to(ROOT)}, {OUT_REGIONS.relative_to(ROOT)}, log {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
