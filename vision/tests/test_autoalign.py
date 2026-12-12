"""
Tests for auto-align (VISION.md §5.0, iteration 7): pipeline.autoalign_silhouette and the "A"
message of /ws/track.

Seeded synthetic scenes: Catalonia's outline filled with the map's yellow-green paint, on a
black board, on a white table, seen through a known random "handheld" homography. The answer
(H map px -> camera px) is known, errors are measured in map px (map is 1000 px wide).
"""

import json

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

import pipeline as P
import server

SEED = 23
FRAME = (640, 1138)                     # track px, portrait (as the phone sends)
GEOM = server.GEOMETRY
OUTLINE = np.float64(GEOM["outline"])   # map px
MAP_SIZE = tuple(GEOM["size"])
PAINT_BGR = (60, 190, 170)              # ~ hue 27, sat 130: the measured paint
BOARD_BGR = (25, 25, 25)
TABLE_BGR = (235, 235, 235)


def scene(seed: int, max_rot_deg: float = 180, tilt: float = 0.25):
    """
    A synthetic camera frame of the map and its ground-truth homography.

    Args:
        seed: RNG seed (rotation, scale, position, perspective, noise).
        max_rot_deg: the map can be seen rotated by up to this angle (child on any side).
        tilt: strength of the perspective (0 = top-down).
    Returns:
        (bgr frame in camera px, H_map2cam ground truth).
    """
    rng = np.random.default_rng(seed)
    w, h = FRAME
    mw, mh = MAP_SIZE
    # Map-frame canvas: board (black, a margin around the map) + painted map, with texture.
    pad = 120
    canvas = np.full((mh + 2 * pad, mw + 2 * pad, 3), BOARD_BGR, np.uint8)
    cv2.fillPoly(canvas, [np.int32(OUTLINE + pad)], PAINT_BGR)
    canvas = np.clip(canvas + rng.normal(0, 8, canvas.shape), 0, 255).astype(np.uint8)
    # Map px -> camera px: rotate + scale + centre, then a perspective tilt.
    a = np.radians(rng.uniform(-max_rot_deg, max_rot_deg))
    s = rng.uniform(0.45, 0.6)
    R = s * np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
    A = np.eye(3)
    A[:2, :2] = R
    A[:2, 2] = np.array([w / 2, h / 2]) + rng.uniform(-40, 40, 2) - R @ np.array([mw / 2, mh / 2])
    Ptilt = np.eye(3)
    Ptilt[2, :2] = rng.uniform(-tilt, tilt, 2) / max(w, h)
    H_map2cam = Ptilt @ A
    T = np.float64([[1, 0, -pad], [0, 1, -pad], [0, 0, 1]])       # canvas px -> map px
    frame = cv2.warpPerspective(canvas, H_map2cam @ T, (w, h), borderValue=TABLE_BGR)
    frame = np.clip(frame + rng.normal(0, 4, frame.shape), 0, 255).astype(np.uint8)
    return frame, H_map2cam


def err_map_px(H_est_map2cam, H_gt_map2cam) -> float:
    """Median disagreement in map px of two map -> camera homographies."""
    return P.homography_error_map_px(np.linalg.inv(H_est_map2cam), np.linalg.inv(H_gt_map2cam), MAP_SIZE)


@pytest.mark.parametrize("seed", [SEED + i for i in range(6)])
def test_silhouette_finds_the_map(seed):
    """Any rotation, oblique view: H within 1 % of the map width, high IoU."""
    frame, H_gt = scene(seed)
    res = P.autoalign_silhouette(frame, OUTLINE, MAP_SIZE)
    assert res.H is not None, res.reason
    assert 1 - res.rms_map_px > 0.95          # synthetic outline = exact, so IoU is near 1
    assert err_map_px(res.H, H_gt) < 10.0


def test_silhouette_on_full_resolution_frame():
    """A 2x frame gives the same answer (the fit runs on a SIL_FIT_LONG_SIDE copy)."""
    frame, H_gt = scene(SEED)
    big = cv2.resize(frame, (FRAME[0] * 2, FRAME[1] * 2))
    res = P.autoalign_silhouette(big, OUTLINE, MAP_SIZE)
    assert res.H is not None, res.reason
    S2 = np.diag([2.0, 2.0, 1.0])
    assert err_map_px(res.H, S2 @ H_gt) < 10.0


@pytest.mark.parametrize("what", ["empty table", "black board", "circle", "triangle", "rectangle"])
def test_silhouette_refuses_what_is_not_the_map(what):
    """No map, or a green shape that is not Catalonia: no homography (never a wrong one)."""
    w, h = FRAME
    img = np.full((h, w, 3), TABLE_BGR if what == "empty table" else BOARD_BGR, np.uint8)
    if what == "circle":
        cv2.circle(img, (320, 560), 220, PAINT_BGR, -1)
    elif what == "triangle":
        cv2.fillPoly(img, [np.int32([[100, 300], [560, 380], [200, 800]])], PAINT_BGR)
    elif what == "rectangle":
        cv2.rectangle(img, (100, 300), (540, 800), PAINT_BGR, -1)
    assert P.autoalign_silhouette(img, OUTLINE, MAP_SIZE).H is None


def test_silhouette_tolerates_a_hand_over_the_map():
    """A skin-coloured hand over part of the map: still found (holes are filled, IoU drops a bit)."""
    frame, H_gt = scene(SEED + 1, max_rot_deg=20)
    cv2.ellipse(frame, (300, 640), (60, 140), 20, 0, 360, (120, 160, 220), -1)   # skin, BGR
    res = P.autoalign_silhouette(frame, OUTLINE, MAP_SIZE)
    assert res.H is not None, res.reason
    assert err_map_px(res.H, H_gt) < 20.0


def enc(bgr) -> bytes:
    """JPEG bytes as the phone sends them."""
    return cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, 70])[1].tobytes()


def test_ws_autoalign_locks_on_the_second_agreeing_fit(tmp_path, monkeypatch):
    """A, A -> 1st 'first fit', 2nd ok + keyframe reply; then F tracks; run logged as auto."""
    monkeypatch.setattr(server, "RUNS_DIR", tmp_path)
    frame, H_gt = scene(SEED)
    with TestClient(server.app).websocket_connect("/ws/track") as ws:
        ws.send_bytes(b"A" + enc(frame))
        j1 = json.loads(ws.receive_text())
        ws.send_bytes(b"A" + enc(frame))
        j2 = json.loads(ws.receive_text())
        k = json.loads(ws.receive_text())
        ws.send_bytes(b"F" + enc(frame))
        t = json.loads(ws.receive_text())
    assert j1["type"] == "autoalign" and not j1["ok"] and j1["reason"] == "first fit"
    assert j2["type"] == "autoalign" and j2["ok"], j2
    assert err_map_px(np.float64(j2["H_map2key"]), H_gt) < 10.0
    assert k["type"] == "keyframe"
    assert t["type"] == "track"
    run = next(tmp_path.iterdir())
    meta = json.loads((run / "meta.json").read_text())
    assert meta["align"] == "auto" and meta["H_map2key"] is not None
    assert len((run / "autoalign.csv").read_text().strip().splitlines()) == 3   # header + 2


def test_ws_autoalign_never_locks_without_a_map(tmp_path, monkeypatch):
    """Frames of an empty table: every reply ok=false, no keyframe, nothing logged."""
    monkeypatch.setattr(server, "RUNS_DIR", tmp_path)
    img = np.full((FRAME[1], FRAME[0], 3), TABLE_BGR, np.uint8)
    with TestClient(server.app).websocket_connect("/ws/track") as ws:
        for _ in range(3):
            ws.send_bytes(b"A" + enc(img))
            j = json.loads(ws.receive_text())
            assert j["type"] == "autoalign" and not j["ok"] and j["H_map2key"] is None
    assert not any(tmp_path.iterdir())


def test_ws_autoalign_disabled(tmp_path, monkeypatch):
    """--no-autoalign: the phone gets ok=false and falls back to the manual Align."""
    monkeypatch.setattr(server, "RUNS_DIR", tmp_path)
    monkeypatch.setattr(server, "AUTOALIGN_ENABLED", False)
    frame, _ = scene(SEED)
    with TestClient(server.app).websocket_connect("/ws/track") as ws:
        for _ in range(2):
            ws.send_bytes(b"A" + enc(frame))
            j = json.loads(ws.receive_text())
            assert not j["ok"] and j["reason"] == "autoalign disabled"


def test_health_says_whether_autoalign_is_on(monkeypatch):
    """/health carries "autoalign": the phone skips auto-align on an old/disabled server."""
    c = TestClient(server.app)
    assert c.get("/health").json()["autoalign"] is True
    monkeypatch.setattr(server, "AUTOALIGN_ENABLED", False)
    assert c.get("/health").json()["autoalign"] is False


def test_client_checks_health_before_auto_align():
    """The page asks /health first, so an old server.py never leaves the child waiting."""
    html = (server.CLIENT / "index.html").read_text()
    assert 'fetch("/health"' in html and "autoStart()" in html
