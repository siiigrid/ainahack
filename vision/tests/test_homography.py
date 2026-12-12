"""
Tests for the homography helpers and the reference feature matcher in pipeline.py, on seeded
synthetic views (synth.py).

Every test knows the ground-truth homography camera -> map, so recovered geometry is checked in
**map** pixels. Tolerance: 1 % of the map width. (The ArUco / colour-dot map cues of the earlier
printed-map design were removed with their tests: the real map is found by its silhouette,
tests/test_autoalign.py.)
"""

import cv2
import numpy as np
import pytest

import pipeline as P
import synth as S

MAP_SIZE = (S.MAP_W, S.MAP_H)
FRAME_SIZE = (960, 720)
TOL_MAP_PX = 0.01 * S.MAP_W  # 15 px on a 1500 px map
SEEDS = [1, 2, 3]            # one random handheld view per seed


@pytest.mark.parametrize("method", ["sift", "orb"])
@pytest.mark.parametrize("seed", SEEDS)
def test_features_recover_homography_on_textured_sheet(method, seed):
    """FeatureMatcher (used by eval_autoalign.py): on a densely drawn sheet it recovers H."""
    sheet = S.make_sheet(S.SEED)
    fm = P.FeatureMatcher(sheet, method)
    frame, H_gt = S.random_view(sheet, seed, FRAME_SIZE)
    res = fm.match(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), FRAME_SIZE)
    assert res.H is not None, res.reason
    assert P.homography_error_map_px(res.H, H_gt, MAP_SIZE) < TOL_MAP_PX


def test_features_fail_on_flat_sheet():
    """On a flat, texture-free sheet the matcher must fail cleanly (no wrong H)."""
    sheet = S.make_sheet(S.SEED, texture=False)
    fm = P.FeatureMatcher(sheet, "sift")
    frame, _ = S.random_view(sheet, 1, FRAME_SIZE)
    assert fm.match(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), FRAME_SIZE).H is None


def test_check_homography_rejects_mirrored():
    """A mirrored mapping (x flipped) is rejected by the sanity checks."""
    w, h = MAP_SIZE
    flip = np.array([[-1, 0, w], [0, 1, 0], [0, 0, 1]], np.float64)  # camera px -> map px, mirrored
    assert P.check_homography(flip, MAP_SIZE, (w, h)) == "mirrored"
    assert P.check_homography(np.eye(3), MAP_SIZE, (w, h)) == ""
