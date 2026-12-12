"""
The travel map's regions (vision/assets/viatges_regions.json, made by vision/fit_travel_map.py
from the team's drawing): 8 vegueries, each centre inside its own region, and together they
cover the drawn land of viatges_map.webp. Paths are in art px.
"""
import json
import re
from pathlib import Path

import cv2
import numpy as np
import pytest

ASSETS = Path(__file__).resolve().parents[1] / "assets"
REGIONS = ASSETS / "viatges_regions.json"
ART = ASSETS / "viatges_map.webp"
pytestmark = pytest.mark.skipif(not REGIONS.exists() or not ART.exists(),
                                reason="travel map not built (vision/fit_travel_map.py)")


def raster(path: str, size) -> np.ndarray:
    """Fill an 'M x y L x y ... Z' path (art px) into a bool mask."""
    w, h = size
    m = np.zeros((h, w), np.uint8)
    for part in path.split("Z"):
        pts = [tuple(map(int, xy.split())) for xy in re.findall(r"[ML]\s*(-?\d+ -?\d+)", part)]
        if len(pts) >= 3:
            cv2.fillPoly(m, [np.array(pts, np.int32)], 1)
    return m > 0


@pytest.fixture(scope="module")
def regions():
    return json.loads(REGIONS.read_text(encoding="utf-8"))


def test_eight_vegueries_with_the_geometry_names(regions):
    geom = json.loads((ASSETS / "map_geometry.json").read_text(encoding="utf-8"))
    assert [r["name"] for r in regions["regions"]] == [v["name"] for v in geom["vegueries"]]


def test_each_centre_is_inside_its_own_region(regions):
    for r in regions["regions"]:
        m = raster(r["path"], regions["size"])
        x, y = r["center"]
        assert m[y, x], f"{r['name']}: centre {r['center']} outside its path"


def test_regions_cover_the_drawn_land_without_overlapping(regions):
    masks = [raster(r["path"], regions["size"]) for r in regions["regions"]]
    union = np.any(masks, axis=0)
    overlap = np.sum(masks, axis=0) > 1
    alpha = cv2.imread(str(ART), cv2.IMREAD_UNCHANGED)[:, :, 3] > 128
    assert alpha.shape == union.shape[:2]
    # The paths are simplified (approxPolyDP), so allow a thin seam; the drawn sea is not land.
    assert (union & alpha).sum() / union.sum() > 0.97, "regions spill outside the drawing"
    assert overlap.sum() / union.sum() < 0.02, "regions overlap"
