"""
Tests for the map geometry assets and the calibration endpoint (server.py).

Synthetic, seeded: a known homography map -> image generates exact landmark taps; the
endpoint must recover it. The fingertip lookup (map px -> vegueria) is checked on the
generated mask with known points.
"""

import json

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

import server

SEED = 7
G = server.GEOMETRY
MASK = cv2.imread(str(server.ASSETS / "vegueries_mask.png"), cv2.IMREAD_GRAYSCALE)
VEG = json.loads((server.ASSETS / "vegueries.json").read_text())


def random_H_map2img(seed: int) -> np.ndarray:
    """Random oblique homography map -> a 1280x720 image (map fitted, corners perturbed)."""
    rng = np.random.default_rng(seed)
    mw, mh = G["size"]
    s = 0.8 * min(1280 / mw, 720 / mh)
    ox, oy = (1280 - s * mw) / 2, (720 - s * mh) / 2
    dst = np.float32([[ox, oy], [ox + s * mw, oy], [ox + s * mw, oy + s * mh], [ox, oy + s * mh]])
    dst += rng.uniform(-60, 60, (4, 2)).astype(np.float32)
    src = np.float32([[0, 0], [mw, 0], [mw, mh], [0, mh]])
    return cv2.getPerspectiveTransform(src, dst)


def jpeg_bytes() -> bytes:
    """A plain grey 1280x720 JPEG (content is irrelevant for the fit)."""
    return cv2.imencode(".jpg", np.full((720, 1280, 3), 128, np.uint8))[1].tobytes()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """TestClient with calibrations written to a temp dir (not data/)."""
    monkeypatch.setattr(server, "CALIB_DIR", tmp_path)
    return TestClient(server.app)


def taps_for(H: np.ndarray, ids=None) -> list[dict]:
    """Exact taps (image px) of the landmarks under H."""
    out = []
    for l in G["landmarks"]:
        if ids is None or l["id"] in ids:
            x, y = cv2.perspectiveTransform(np.float64([[[l["x"], l["y"]]]]), H).reshape(2)
            out.append({"id": l["id"], "x": float(x), "y": float(y)})
    return out


@pytest.mark.parametrize("seed", [SEED, SEED + 1, SEED + 2])
def test_calibration_recovers_homography(client, tmp_path, seed):
    """8 exact taps -> H recovered (≈ 0 residual) and the calibration is logged."""
    H = random_H_map2img(seed)
    r = client.post("/api/calibration", files={"image": ("f.jpg", jpeg_bytes(), "image/jpeg")},
                    data={"taps": json.dumps(taps_for(H))})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["n_points"] == 8 and j["rms_img_px"] < 0.5
    Hr = np.float64(j["H_map2img"])
    assert np.allclose(Hr / Hr[2, 2], H / H[2, 2], atol=1e-3)
    run = tmp_path / j["saved_as"]
    assert {p.name for p in run.iterdir()} == {"frame.jpg", "taps.json", "result.json", "overlay.jpg"}


def test_calibration_with_four_landmarks(client):
    """4 well-spread landmarks are enough (e.g. others hidden by the hand)."""
    H = random_H_map2img(SEED)
    r = client.post("/api/calibration", files={"image": ("f.jpg", jpeg_bytes(), "image/jpeg")},
                    data={"taps": json.dumps(taps_for(H, {"aran", "creus", "delta", "ports"}))})
    assert r.status_code == 200 and r.json()["rms_img_px"] < 0.5


def test_calibration_rejects_three_points(client):
    """Fewer than 4 landmarks -> HTTP 400, nothing fitted."""
    H = random_H_map2img(SEED)
    r = client.post("/api/calibration", files={"image": ("f.jpg", jpeg_bytes(), "image/jpeg")},
                    data={"taps": json.dumps(taps_for(H)[:3])})
    assert r.status_code == 400


def test_noisy_taps_report_distortion(client):
    """Taps perturbed by ~5 px (finger imprecision / freehand drawing) give a non-zero residual."""
    rng = np.random.default_rng(SEED)
    taps = taps_for(random_H_map2img(SEED))
    for t in taps:
        t["x"] += float(rng.normal(0, 5)); t["y"] += float(rng.normal(0, 5))
    j = client.post("/api/calibration", files={"image": ("f.jpg", jpeg_bytes(), "image/jpeg")},
                    data={"taps": json.dumps(taps)}).json()
    assert 0.5 < j["rms_img_px"] < 15


def test_geometry_landmarks_on_outline_and_all_vegueries():
    """8 landmarks, each inside the map frame and labelled; 8 vegueries; every comarca assigned."""
    w, h = G["size"]
    assert len(G["landmarks"]) == 8 and len(G["vegueries"]) == 8
    for l in G["landmarks"]:
        assert 0 <= l["x"] < w and 0 <= l["y"] < h
    assert all(1 <= c["vegueria"] <= 8 for c in G["comarques"])
    assert len(VEG) == 8


@pytest.mark.parametrize("lonlat,slug", [
    ((2.17, 41.39), "barcelona"),            # Barcelona city
    ((0.62, 41.62), "ponent"),               # Lleida
    ((2.82, 41.98), "comarques-gironines"),  # Girona
    ((1.25, 41.12), "camp-de-tarragona"),    # Tarragona
    ((0.52, 40.81), "terres-de-lebre"),      # Tortosa
    ((1.82, 41.73), "catalunya-central"),    # Manresa
    ((1.70, 41.35), "penedes"),              # Vilafranca del Penedès
    ((1.33, 42.36), "alt-pirineu-i-aran"),   # La Seu d'Urgell
])
def test_mask_lookup_of_capital_cities(lonlat, slug):
    """The capital of each vegueria (lon/lat -> map px with the stored projection) hits its mask id."""
    p = G["projection"]
    lat0 = np.radians(p["lat0_deg"])
    km = np.array([lonlat[0] * np.cos(lat0) * 111.32, -lonlat[1] * 110.57])
    x, y = (km - np.array(p["km_min"])) * p["px_per_km"] + p["margin_px"]
    vid = int(MASK[int(round(y)), int(round(x))])
    assert VEG[str(vid)]["slug"] == slug
