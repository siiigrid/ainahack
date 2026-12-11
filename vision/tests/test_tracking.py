"""
Tests for keyframe tracking (pipeline.KeyframeTracker) and the /ws/track WebSocket.

Seeded synthetic data: a textured sheet (synth.make_sheet) seen from a keyframe view, then
moved by a known random "handheld" homography. Errors are measured in track px.
"""

import json

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

import pipeline as P
import server
import synth as S

SEED = 11
FRAME = (640, 480)  # track px


def keyframe_and_motion(seed: int, shake: float = 50.0):
    """
    A keyframe (sheet view) and a second frame = keyframe moved by a known homography.

    Returns:
        (key_gray, cur_gray, H_key2cur) — H maps keyframe px -> current px.
    """
    rng = np.random.default_rng(seed)
    sheet = S.make_sheet(seed, with_aruco=False, with_dots=False)  # texture only, like a drawn map
    key, _ = S.random_view(sheet, seed, FRAME, max_tilt=0.05)
    src = np.float32([[0, 0], [640, 0], [640, 480], [0, 480]])
    dst = src + rng.uniform(-shake, shake, (4, 2)).astype(np.float32)
    H = cv2.getPerspectiveTransform(src, dst)
    cur = cv2.warpPerspective(key, H, FRAME, borderValue=(70, 90, 110))
    cur = np.clip(cur + rng.normal(0, 3, cur.shape), 0, 255).astype(np.uint8)
    return cv2.cvtColor(key, cv2.COLOR_BGR2GRAY), cv2.cvtColor(cur, cv2.COLOR_BGR2GRAY), H


def centre_error(H_est, H_gt) -> float:
    """Max distance (track px) between where H_est and H_gt send a few central points."""
    pts = np.float64([[320, 240], [200, 160], [440, 320]]).reshape(-1, 1, 2)
    return float(np.abs(cv2.perspectiveTransform(pts, H_est) - cv2.perspectiveTransform(pts, H_gt)).max())


@pytest.mark.parametrize("seed", [SEED, SEED + 1, SEED + 2, SEED + 3])
def test_tracker_recovers_handheld_motion(seed):
    """Keyframe -> moved frame: homography within 2 px at the centre, enough inliers."""
    key, cur, H = keyframe_and_motion(seed)
    tr = P.KeyframeTracker()
    assert tr.set_keyframe(key) > 100
    res = tr.track(cur)
    assert res.H is not None, res.reason
    assert res.n_points >= P.TRACK_MIN_INLIERS
    assert centre_error(res.H, H) < 2.0


def test_tracker_rejects_unrelated_frame():
    """A frame of a different sheet must not produce a homography."""
    key, _, _ = keyframe_and_motion(SEED)
    other, _, _ = keyframe_and_motion(SEED + 100)
    tr = P.KeyframeTracker()
    tr.set_keyframe(key)
    assert tr.track(other).H is None


def test_tracker_without_keyframe():
    """track() before set_keyframe() fails cleanly."""
    _, cur, _ = keyframe_and_motion(SEED)
    assert P.KeyframeTracker().track(cur).reason == "no keyframe"


def test_ws_track_roundtrip(tmp_path, monkeypatch):
    """WebSocket: K (keyframe) then F (moved frame) -> ok with the right homography; logged."""
    monkeypatch.setattr(server, "RUNS_DIR", tmp_path)
    key, cur, H = keyframe_and_motion(SEED)
    enc = lambda g: cv2.imencode(".jpg", g, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()
    with TestClient(server.app).websocket_connect("/ws/track") as ws:
        ws.send_bytes(b"K" + enc(key))
        assert json.loads(ws.receive_text())["type"] == "keyframe"
        ws.send_bytes(b"F" + enc(cur))
        j = json.loads(ws.receive_text())
    assert j["type"] == "track" and j["ok"], j
    assert centre_error(np.float64(j["H"]), H) < 3.0   # JPEG compression -> slightly looser
    run = next(tmp_path.iterdir())
    assert (run / "keyframe.jpg").exists()
    assert len((run / "track.csv").read_text().strip().splitlines()) == 2  # header + 1 frame


def scene_with_distractor(seed: int, shake: float = 30.0):
    """
    Keyframe = a textured "map" (left part) + a distractor texture (right part, e.g. people)
    that is DIFFERENT in the current frame (it moved). Only the map part follows H.

    Returns:
        (key_gray, cur_gray, H_key2cur, map_mask) — mask = map part of the keyframe.
    """
    rng = np.random.default_rng(seed)
    mp = cv2.cvtColor(S.make_sheet(seed, with_aruco=False, with_dots=False), cv2.COLOR_BGR2GRAY)
    d1 = cv2.cvtColor(S.make_sheet(seed + 50, with_aruco=False, with_dots=False), cv2.COLOR_BGR2GRAY)
    d2 = cv2.cvtColor(S.make_sheet(seed + 60, with_aruco=False, with_dots=False), cv2.COLOR_BGR2GRAY)
    key = np.zeros((480, 640), np.uint8)
    key[:, :400] = cv2.resize(mp, (400, 480))
    key[:, 400:] = cv2.resize(d1, (240, 480))
    src = np.float32([[0, 0], [640, 0], [640, 480], [0, 480]])
    H = cv2.getPerspectiveTransform(src, src + rng.uniform(-shake, shake, (4, 2)).astype(np.float32))
    cur = cv2.warpPerspective(key, H, (640, 480))
    cur[:, 420:] = cv2.resize(d2, (220, 480))        # the distractor changed (people moved)
    mask = np.zeros_like(key)
    mask[:, :400] = 255
    return key, cur, H, mask


@pytest.mark.parametrize("seed", [SEED, SEED + 1, SEED + 2])
def test_masked_keyframe_tracks_with_distractor(seed):
    """With the map mask the tracker follows the map and ignores the changing distractor."""
    key, cur, H, mask = scene_with_distractor(seed)
    tr = P.KeyframeTracker()
    n_masked = tr.set_keyframe(key, mask)
    res = tr.track(cur)
    assert res.H is not None, res.reason
    assert centre_error(res.H, H) < 2.0
    # The mask really restricts features: every keyframe keypoint lies in the map part.
    # (Counts can't show it: ORB fills its 1500-keypoint budget either way.)
    assert n_masked > 100
    assert all(mask[int(k.pt[1]), int(k.pt[0])] for k in tr.kp_key)


def test_map_region_mask_covers_projected_outline():
    """map_region_mask: the projected outline is inside the mask, far corners are not."""
    outline = np.float64(server.GEOMETRY["outline"])
    s = 0.4
    H = np.float64([[s, 0, 100], [0, s, 50], [0, 0, 1]])         # map px -> image px
    m = P.map_region_mask(H, outline, (640, 480))
    pts = cv2.perspectiveTransform(outline.reshape(-1, 1, 2), H).reshape(-1, 2)
    assert all(m[int(y), int(x)] for x, y in pts if 0 <= x < 640 and 0 <= y < 480)
    assert m[479, 639] == 0


def test_ws_track_with_meta_masks_keyframe(tmp_path, monkeypatch):
    """Meta message before K -> keyframe reports masked=True; meta.json and raw frames logged."""
    monkeypatch.setattr(server, "RUNS_DIR", tmp_path)
    monkeypatch.setattr(server, "USE_MAP_MASK", True)   # off by default, tested when on
    key, cur, H = keyframe_and_motion(SEED)
    mw, mh = server.GEOMETRY["size"]
    H_map2key = np.float64([[0.4, 0, 100], [0, 0.4, 40], [0, 0, 1]])  # map roughly in the frame
    enc = lambda g: cv2.imencode(".jpg", g, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()
    with TestClient(server.app).websocket_connect("/ws/track") as ws:
        ws.send_text(json.dumps({"type": "keyframe", "H_map2key": H_map2key.tolist()}))
        ws.send_bytes(b"K" + enc(key))
        k = json.loads(ws.receive_text())
        ws.send_bytes(b"F" + enc(cur))
        j = json.loads(ws.receive_text())
    assert k["type"] == "keyframe" and k["masked"] is True
    assert j["type"] == "track"
    run = next(tmp_path.iterdir())
    meta = json.loads((run / "meta.json").read_text())
    assert np.allclose(meta["H_map2key"], H_map2key)
    assert (run / "keyframe_mask.png").exists() and (run / "frames" / "00001.jpg").exists()
