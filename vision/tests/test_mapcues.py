"""
Tests for the map-cue detectors in pipeline.py, on seeded synthetic views (synth.py).

Every test knows the ground-truth homography camera -> map, so recovered geometry is checked
in **map** pixels. Tolerance: 1 % of the map width (the spike decision threshold, VISION §5.1)
unless stated otherwise.
"""

import cv2
import numpy as np
import pytest

import pipeline as P
import synth as S

MAP_SIZE = (S.MAP_W, S.MAP_H)
FRAME_SIZE = (960, 720)
TOL_MAP_PX = 0.01 * S.MAP_W  # 15 px on a 1500 px map
SEEDS = [1, 2, 3, 4, 5]      # one random handheld view per seed


def detect_dots(bgr: np.ndarray, min_area: float, max_area: float) -> dict:
    """Detect both dot colours in an image; returns {colour: [centroid, ...]} in that image's frame."""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    return {name: [b.centroid for b in P.detect_colour_blobs(hsv, rng, min_area, max_area)]
            for name, rng in S.DOT_RANGES.items()}


@pytest.fixture(scope="module")
def sheet():
    """Full synthetic sheet (texture + ArUco + dots) in the map frame."""
    return S.make_sheet(S.SEED)


@pytest.mark.parametrize("seed", SEEDS)
def test_aruco_recovers_homography(sheet, seed):
    """Hand-drawn-ArUco cue: H from 4 markers is within tolerance of the ground truth."""
    det = P.make_aruco_detector()
    ref = P.detect_aruco_markers(cv2.cvtColor(sheet, cv2.COLOR_BGR2GRAY), det)  # map px
    assert set(ref) == set(P.MAP_MARKER_IDS)
    frame, H_gt = S.random_view(sheet, seed, FRAME_SIZE)
    cam = P.detect_aruco_markers(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), det)  # camera px
    res = P.homography_from_aruco(cam, ref, MAP_SIZE, FRAME_SIZE)
    assert res.H is not None, res.reason
    assert P.homography_error_map_px(res.H, H_gt, MAP_SIZE) < TOL_MAP_PX


@pytest.mark.xfail(reason="synth texture ink can be saturated blue (= dot colour); dot cue is "
                          "not the current approach (map is a cut-out silhouette), kept for reference")
def test_reference_dots_detected_at_drawn_positions(sheet):
    """Dot detection on the reference image finds the dots where synth.py drew them (map px)."""
    found = detect_dots(sheet, 500, 5000)
    for name, pts in S.DOTS_MAP.items():
        assert len(found[name]) == len(pts)
        for p in pts:
            assert min(np.linalg.norm(q - p) for q in found[name]) < 2.0


@pytest.mark.parametrize("seed", SEEDS)
def test_dots_recover_homography(sheet, seed):
    """Colour-dot cue: brute-force assignment of 5 dots recovers H, and the fit is redundant."""
    frame, H_gt = S.random_view(sheet, seed, FRAME_SIZE)
    cam = detect_dots(frame, 30, 3000)
    res = P.homography_from_dots(cam, S.DOTS_MAP, MAP_SIZE, FRAME_SIZE)
    assert res.H is not None, res.reason
    assert res.redundant and res.n_points == 5
    assert P.homography_error_map_px(res.H, H_gt, MAP_SIZE) < TOL_MAP_PX


def test_dots_one_hidden_is_flagged_not_redundant(sheet):
    """With one main dot covered (e.g. by a hand) only 4 points remain: H exists but is flagged."""
    frame, _ = S.random_view(sheet, 1, FRAME_SIZE)
    cam = detect_dots(frame, 30, 3000)
    cam["dot_main"] = cam["dot_main"][:3]
    res = P.homography_from_dots(cam, S.DOTS_MAP, MAP_SIZE, FRAME_SIZE)
    assert not res.redundant


def test_dots_two_hidden_fail(sheet):
    """With only 3 dots visible there is no homography at all."""
    frame, _ = S.random_view(sheet, 1, FRAME_SIZE)
    cam = detect_dots(frame, 30, 3000)
    cam["dot_main"] = cam["dot_main"][:2]
    res = P.homography_from_dots(cam, S.DOTS_MAP, MAP_SIZE, FRAME_SIZE)
    assert res.H is None


@pytest.mark.parametrize("method", ["sift", "orb"])
@pytest.mark.parametrize("seed", SEEDS[:3])
def test_features_recover_homography_on_textured_sheet(method, seed):
    """Markerless cue: on a densely drawn sheet (no ArUco, no dots) features recover H."""
    sheet = S.make_sheet(S.SEED, with_aruco=False, with_dots=False)
    fm = P.FeatureMatcher(sheet, method)
    frame, H_gt = S.random_view(sheet, seed, FRAME_SIZE)
    res = fm.match(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), FRAME_SIZE)
    assert res.H is not None, res.reason
    assert P.homography_error_map_px(res.H, H_gt, MAP_SIZE) < TOL_MAP_PX


def test_features_fail_on_flat_sheet():
    """Markerless cue on a flat, texture-free sheet must fail cleanly (no wrong H)."""
    sheet = S.make_sheet(S.SEED, with_aruco=False, with_dots=False, texture=False)
    fm = P.FeatureMatcher(sheet, "sift")
    frame, _ = S.random_view(sheet, 1, FRAME_SIZE)
    assert fm.match(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), FRAME_SIZE).H is None


@pytest.mark.parametrize("figure", ["casteller", "gegant", "llibre"])
def test_base_disc_contact_point(figure):
    """Coloured base: the blob centroid projected with H lands on the drawn base point (map px)."""
    base_map = np.array([500.0, 600.0])
    sheet = S.make_sheet(S.SEED, base=(figure, tuple(base_map)))
    frame, H_gt = S.random_view(sheet, 2, FRAME_SIZE)
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    for name, rng in S.BASE_RANGES.items():
        blobs = P.detect_colour_blobs(hsv, rng, 200, 20000)
        # Exactly the right colour is found, and only once (no confusion with dots or ink).
        assert len(blobs) == (1 if name == figure else 0), name
    blob = P.detect_colour_blobs(hsv, S.BASE_RANGES[figure], 200, 20000)[0]
    pt_map = P.cam_to_map(H_gt, blob.centroid)
    assert np.linalg.norm(pt_map - base_map) < TOL_MAP_PX


def test_colour_range_hue_wraparound():
    """A red range crossing hue 180 -> 0 accepts both ends and rejects green."""
    r = P.ColourRange("red", 170, 8, s_min=50, v_min=50)
    hsv = np.array([[[175, 200, 200], [3, 200, 200], [60, 200, 200]]], np.uint8)
    assert list(r.mask(hsv).ravel()) == [255, 255, 0]


def test_colour_range_from_sample_wraps_hue():
    """Calibration from a red patch (hues 178 and 2) centres the range on ~0, not on 90."""
    patch = np.array([[[178, 200, 200], [2, 200, 200]]], np.uint8)
    r = P.ColourRange.from_hsv_sample("red", patch, h_tol=10)
    assert r.h_lo > r.h_hi  # wraps
    assert r.mask(np.array([[[0, 200, 200]]], np.uint8))[0, 0] == 255


def test_check_homography_rejects_mirrored():
    """A mirrored mapping (x flipped) is rejected by the sanity checks."""
    w, h = MAP_SIZE
    flip = np.array([[-1, 0, w], [0, 1, 0], [0, 0, 1]], np.float64)  # camera px -> map px, mirrored
    assert P.check_homography(flip, MAP_SIZE, (w, h)) == "mirrored"
    assert P.check_homography(np.eye(3), MAP_SIZE, (w, h)) == ""
