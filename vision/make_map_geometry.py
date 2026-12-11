"""
make_map_geometry.py — build the map-frame geometry of Catalonia from the Idescat GeoJSON.

Run once (output is committed):
    ../.venv/bin/python make_map_geometry.py

Inputs (vision/stuff/):
    divisions-comarques.json   comarca polygons, lon/lat (WGS84)
    vegueries_comarques.json   comarca code -> vegueria

Outputs (vision/assets/):
    map_geometry.json   red overlay for the phone page: comarca rings, vegueria rings,
                        outer outline and the 8 calibration landmarks, all in **map** px
    vegueries_mask.png  label mask in **map** px: 0 = outside, 1..8 = vegueria id
    map_preview.png     visual check of all of the above

Map frame (VISION.md §4): equirectangular projection around lat0 = 41.7°, x to the east,
y to the south, scaled so that Catalonia is MAP_W px wide. Deterministic: no randomness.
"""

import json
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
STUFF = HERE / "stuff"
ASSETS = HERE / "assets"

MAP_W = 1000          # width of the map frame in px
LAT0 = np.radians(41.7)  # projection reference latitude
SIMPLIFY_PX = 0.6     # Douglas-Peucker tolerance in map px (≈ 0.25 mm on a 40 cm map)
MARGIN = 10           # px of empty border around Catalonia in the map frame

#: Calibration landmarks on the outer border. Approximate lon/lat; snapped to the outline.
LANDMARKS = [
    ("aran", "Vall d'Aran (north tip)", 0.705, 42.861),
    ("andorra", "Andorra notch", 1.53, 42.43),
    ("creus", "Cap de Creus", 3.324, 42.322),
    ("llobregat", "Barcelona (Llobregat delta)", 2.15, 41.30),
    ("delta", "Delta de l'Ebre (tip)", 0.69, 40.57),
    ("ports", "SW corner (Els Ports)", 0.159, 40.751),
    ("mequinensa", "Ebre enters Catalonia (Mequinensa)", 0.36, 41.24),
    ("ribagorca", "Ribagorça (Aragon border)", 0.65, 42.45),
]


def slugify(name: str) -> str:
    """'Terres de l'Ebre' -> 'terres-de-lebre' (ascii, lowercase, dashes)."""
    import unicodedata
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return "-".join("".join(c if c.isalnum() else " " for c in s.replace("'", "")).split())


def lonlat_to_km(ll: np.ndarray) -> np.ndarray:
    """(N,2) lon/lat degrees -> (N,2) km, x east, y south (equirectangular at LAT0)."""
    return np.c_[ll[:, 0] * np.cos(LAT0) * 111.32, -ll[:, 1] * 110.57]


def main():
    """Project, simplify and write all map-frame assets."""
    geo = json.loads((STUFF / "divisions-comarques.json").read_text())
    vmap = json.loads((STUFF / "vegueries_comarques.json").read_text())
    veg_names = list(vmap["vegueries"])                       # stable order -> ids 1..8
    veg_id = {n: i + 1 for i, n in enumerate(veg_names)}
    comarca_veg = {c["codi"]: v for v, lst in vmap["vegueries"].items() for c in lst}

    # Projection km -> map px, fitted on the bounding box of all comarques.
    all_km = lonlat_to_km(np.concatenate(
        [np.array(r) for f in geo["features"] for p in f["geometry"]["coordinates"] for r in p]))
    km_min = all_km.min(0)
    scale = (MAP_W - 2 * MARGIN) / (all_km.max(0) - km_min)[0]   # px per km
    map_h = int(np.ceil((all_km.max(0) - km_min)[1] * scale)) + 2 * MARGIN

    def to_map(ll):
        """lon/lat -> map px (float)."""
        return (lonlat_to_km(np.asarray(ll, np.float64)) - km_min) * scale + MARGIN

    # --- comarques (simplified rings) and the label mask ------------------------------------
    mask = np.zeros((map_h, MAP_W), np.uint8)       # map px, vegueria ids
    comarques = []
    for f in geo["features"]:
        code, name = f["properties"]["CODICOMAR"], f["properties"]["NOMCOMAR"]
        vid = veg_id[comarca_veg[code]]
        rings = []
        for poly in f["geometry"]["coordinates"]:
            for k, ring in enumerate(poly):
                pts = to_map(ring)
                # Fill outer rings with the vegueria id, holes with 0 (at sub-pixel precision).
                cv2.fillPoly(mask, [np.round(pts * 16).astype(np.int32)], vid if k == 0 else 0,
                             lineType=cv2.LINE_8, shift=4)
                simp = cv2.approxPolyDP(pts.astype(np.float32).reshape(-1, 1, 2), SIMPLIFY_PX, True)
                if len(simp) >= 3:
                    rings.append(np.round(simp.reshape(-1, 2), 1).tolist())
        comarques.append({"code": code, "name": name, "vegueria": veg_id[comarca_veg[code]],
                          "rings": rings})

    # --- vegueria outlines and outer outline, from the mask (map px) ---------------------
    def outlines(binary):
        """External contours of a binary mask, simplified, as lists of [x,y]."""
        cs, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        out = []
        for c in cs:
            if cv2.contourArea(c) < 20:      # drop specks (tiny islands / enclaves)
                continue
            out.append(cv2.approxPolyDP(c, SIMPLIFY_PX, True).reshape(-1, 2).tolist())
        return out

    vegueries = [{"id": veg_id[n], "name": n, "slug": slugify(n),
                  "rings": outlines((mask == veg_id[n]).astype(np.uint8))} for n in veg_names]
    closed = cv2.morphologyEx((mask > 0).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    cs, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    main_contour = max(cs, key=cv2.contourArea).reshape(-1, 2).astype(np.float64)
    outline = cv2.approxPolyDP(main_contour.astype(np.int32), SIMPLIFY_PX, True).reshape(-1, 2).tolist()

    # --- landmarks snapped to the outer outline -------------------------------------------
    landmarks = []
    for lid, name, lon, lat in LANDMARKS:
        target = to_map([[lon, lat]])[0]
        p = main_contour[np.argmin(np.linalg.norm(main_contour - target, axis=1))]
        landmarks.append({"id": lid, "name": name, "x": float(p[0]), "y": float(p[1]),
                          "snap_px": round(float(np.linalg.norm(p - target)), 1)})

    geometry = {
        "frame": "map", "size": [MAP_W, map_h],
        "projection": {"type": "equirectangular", "lat0_deg": 41.7, "px_per_km": scale,
                       "km_min": km_min.tolist(), "margin_px": MARGIN},
        "vegueries": vegueries, "comarques": comarques, "outline": outline, "landmarks": landmarks,
    }
    ASSETS.mkdir(exist_ok=True)
    (ASSETS / "map_geometry.json").write_text(json.dumps(geometry, separators=(",", ":"), ensure_ascii=False))
    cv2.imwrite(str(ASSETS / "vegueries_mask.png"), mask)
    (ASSETS / "vegueries.json").write_text(json.dumps(
        {str(v["id"]): {"slug": v["slug"], "name": v["name"]} for v in vegueries}, ensure_ascii=False, indent=1))

    # --- preview: what the phone overlay draws ---------------------------------------------
    prev = np.full((map_h, MAP_W, 3), 255, np.uint8)
    for c in comarques:
        for r in c["rings"]:
            cv2.polylines(prev, [np.int32(r)], True, (150, 150, 255), 1, cv2.LINE_AA)
    for v in vegueries:
        for r in v["rings"]:
            cv2.polylines(prev, [np.int32(r)], True, (0, 0, 220), 2, cv2.LINE_AA)
    cv2.polylines(prev, [np.int32(outline)], True, (0, 0, 120), 3, cv2.LINE_AA)
    for i, l in enumerate(landmarks):
        cv2.circle(prev, (int(l["x"]), int(l["y"])), 9, (200, 80, 0), -1)
        cv2.putText(prev, f"{i + 1}", (int(l["x"]) + 10, int(l["y"]) + 5), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (200, 80, 0), 2)
    cv2.imwrite(str(ASSETS / "map_preview.png"), prev)

    kb = (ASSETS / "map_geometry.json").stat().st_size / 1024
    print(f"map frame {MAP_W}x{map_h}px, {scale:.3f} px/km, geometry {kb:.0f} KB")
    for l in landmarks:
        print(f"  landmark {l['id']:11s} ({l['x']:6.1f},{l['y']:6.1f}) snapped {l['snap_px']} px")


if __name__ == "__main__":
    main()
