"""
Tests for the coloured-base figurine detector (pipeline.detect_bases, VISION.md §6), the
vegueria lookup (§8), the (figura, vegueria) stability keys (§9) and the bases path of
/ws/track. Synthetic, seeded: a satellite-style painted map (synth.make_satellite_map) with a
coloured disc at a known map point, seen under a known homography, so answers are known.
"""

import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

import pipeline as P
import server
import synth as S

SEED = 21
ASSETS = Path(__file__).resolve().parents[1] / "assets"
LOOKUP = P.VegueriaLookup.from_assets(ASSETS)
MASK = LOOKUP.mask                                     # map px, vegueria ids
ID = {v: k for k, v in LOOKUP.id2slug.items()}         # slug -> id
OUTLINE = np.float64(server.GEOMETRY["outline"])      # map px
PPC = LOOKUP.px_per_cm                                 # map px per cm
MAP = S.make_satellite_map(MASK, SEED)


def interior_point(slug: str) -> np.ndarray:
    """Map px point deepest inside a vegueria (max of the distance transform)."""
    m = (MASK == ID[slug]).astype(np.uint8)
    d = cv2.distanceTransform(m, cv2.DIST_L2, 5)
    y, x = np.unravel_index(d.argmax(), d.shape)
    return np.float64([x, y])


def scene(items, seed=SEED, tilt=0.08):
    """Map with discs [(centre_map, diam_cm, bgr), ...] seen by the camera -> (frame, H_map2img)."""
    img = MAP.copy()
    for c, d, bgr in items:
        S.draw_disc(img, c, d, bgr, PPC)
    return S.view_of_map(img, seed, max_tilt=tilt)


def test_classify_hue():
    """Hue centres map to their figurine; map/skin hues map to nothing."""
    assert P.classify_hue(93) == "casteller"
    assert P.classify_hue(115) == "llibre"
    assert P.classify_hue(162) == "gegant"
    for h in (10, 25, 45, 60, 75, 138):
        assert P.classify_hue(h) is None


@pytest.mark.parametrize("fig", list(P.BASE_COLOURS))
@pytest.mark.parametrize("slug", ["ponent", "catalunya-central", "comarques-gironines", "terres-de-lebre"])
def test_base_detected_with_right_figura_and_vegueria(fig, slug):
    """A 3.5 cm base inside a vegueria -> right figurine, right vegueria, point within 1 cm."""
    c = interior_point(slug)
    frame, H = scene([(c, 3.5, S.PAPER_BGR[fig])], seed=SEED + hash(slug) % 50)
    det = P.detect_bases(frame, H, OUTLINE, LOOKUP)
    assert len(det) == 1, [d.to_json() for d in det]
    d = det[0]
    assert d.figura == fig and d.vegueria == slug
    assert np.linalg.norm(d.pt_map - c) < 1.0 * PPC
    assert 2.8 < d.diam_cm < 4.2


@pytest.mark.parametrize("seed", range(SEED, SEED + 5))
def test_empty_map_no_detection(seed):
    """The painted map alone (greens, browns, ochre, board) gives no base."""
    frame, H = scene([], seed=seed, tilt=0.12)
    assert P.detect_bases(frame, H, OUTLINE, LOOKUP) == []


@pytest.mark.parametrize("name", list(S.DISTRACTOR_BGR))
def test_map_and_skin_colours_are_not_bases(name):
    """Discs in map paint, foam or skin colours are never detected as bases."""
    frame, H = scene([(interior_point("ponent"), 3.5, S.DISTRACTOR_BGR[name])])
    assert P.detect_bases(frame, H, OUTLINE, LOOKUP) == []


@pytest.mark.parametrize("diam", [0.8, 11.0])
def test_wrong_size_rejected(diam):
    """Too small (a dot of paint) or too large (a sleeve, a lake) -> rejected."""
    frame, H = scene([(interior_point("ponent"), diam, S.PAPER_BGR["gegant"])])
    assert P.detect_bases(frame, H, OUTLINE, LOOKUP) == []


def test_blue_river_rejected():
    """A long thin blue line (painted river) is not a base, even with the base's hue."""
    img = MAP.copy()
    c = interior_point("ponent")
    cv2.line(img, (int(c[0] - 150), int(c[1])), (int(c[0] + 150), int(c[1] + 40)), S.PAPER_BGR["llibre"], 12)
    frame, H = S.view_of_map(img, SEED)
    assert P.detect_bases(frame, H, OUTLINE, LOOKUP) == []


def test_two_bases_sorted_by_size():
    """Two bases: both found, the larger first."""
    frame, H = scene([(interior_point("ponent"), 3.0, S.PAPER_BGR["gegant"]),
                      (interior_point("comarques-gironines"), 4.5, S.PAPER_BGR["casteller"])])
    det = P.detect_bases(frame, H, OUTLINE, LOOKUP)
    assert [d.figura for d in det] == ["casteller", "gegant"]


def test_lookup_majority_and_outside():
    """Lookup: interior -> its vegueria; far outside -> None; off the image -> None."""
    assert LOOKUP(interior_point("barcelona")) == "barcelona"
    assert LOOKUP(np.float64([2, 2])) is None
    assert LOOKUP(np.float64([-50, 3000])) is None


def test_lookup_on_border_takes_majority():
    """A point 1 px inside vegueria A, next to B: the disc vote returns a vegueria, never 0."""
    a = (MASK == ID["ponent"]).astype(np.uint8)
    edge = a - cv2.erode(a, np.ones((3, 3), np.uint8))
    ys, xs = np.nonzero(edge & (cv2.dilate((MASK == ID["catalunya-central"]).astype(np.uint8), np.ones((5, 5), np.uint8))))
    pt = np.float64([xs[len(xs) // 2], ys[len(ys) // 2]])
    assert LOOKUP(pt) in ("ponent", "catalunya-central")


# ---- stability with (figura, vegueria) keys -------------------------------------------------

def test_stability_figura_swap_same_vegueria():
    """Same vegueria, figurine swapped -> removed(old figura) then placed(new figura)."""
    st = P.Stability()
    ev = []
    for i in range(10):
        ev += st.update("ponent", i * 0.1, i, figura="gegant")
    for i in range(10, 20):
        ev += st.update("ponent", i * 0.1, i, figura="llibre")
    assert [(e["type"], e["figura"], e["vegueria"]) for e in ev] == [
        ("placed", "gegant", "ponent"), ("removed", "gegant", "ponent"), ("placed", "llibre", "ponent")]
    assert ev[0]["confianza"] == 1.0


# ---- /ws/track, bases source ----------------------------------------------------------------

def wait_subscribed(timeout_s: float = 2.0) -> None:
    """The /ws/events handler registers its client just after accept(): wait for it, or events
    sent in the meantime are lost and the test would wait forever."""
    import time
    t0 = time.time()
    while not server.EVENT_CLIENTS and time.time() - t0 < timeout_s:
        time.sleep(0.005)
    assert server.EVENT_CLIENTS, "events subscriber not registered"


def test_ws_bases_source_emits_placed_with_figura(tmp_path, monkeypatch):
    """Source=bases: frames with a pink base on Ponent -> reply lists it; 'placed' gegant/ponent."""
    monkeypatch.setattr(server, "RUNS_DIR", tmp_path)
    monkeypatch.setattr(P, "OBS_PERIOD_S", 0.0)   # every frame is an observation (no 10/s throttle)
    monkeypatch.setattr(server, "EVENT_CLIENTS", set())   # no subscriber left over from another test
    frame, H = scene([(interior_point("ponent"), 3.5, S.PAPER_BGR["gegant"])])
    enc = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()
    # One shared portal (event loop) for both sockets: without it each socket runs on its own
    # loop and a broadcast from /ws/track to /ws/events can miss its wake-up and hang.
    with TestClient(server.app) as client, client.websocket_connect("/ws/events") as events:
        wait_subscribed()
        with client.websocket_connect("/ws/track") as track:
            track.send_text(json.dumps({"type": "keyframe", "H_map2key": H.tolist()}))
            track.send_text(json.dumps({"type": "source", "source": "bases"}))
            track.send_bytes(b"K" + enc)
            assert json.loads(track.receive_text())["type"] == "keyframe"
            for _ in range(P.STABILITY["N"]):
                track.send_bytes(b"F" + enc)
                j = json.loads(track.receive_text())
                assert j["ok"], j
                assert [(b["figura"], b["vegueria"]) for b in j["bases"]] == [("gegant", "ponent")]
            got = []
            while not any(e["type"] == "placed" for e in got):
                got.append(json.loads(events.receive_text()))
    placed = next(e for e in got if e["type"] == "placed")
    assert (placed["figura"], placed["vegueria"]) == ("gegant", "ponent")
    run = next(tmp_path.iterdir())
    assert len((run / "bases.csv").read_text().strip().splitlines()) == 1 + P.STABILITY["N"]


def test_ws_finger_obs_carry_figura(tmp_path, monkeypatch):
    """Finger source: obs with a chosen figura -> 'placed' carries it."""
    monkeypatch.setattr(server, "RUNS_DIR", tmp_path)
    monkeypatch.setattr(server, "EVENT_CLIENTS", set())   # no subscriber left over from another test
    # One shared portal (event loop) for both sockets: without it each socket runs on its own
    # loop and a broadcast from /ws/track to /ws/events can miss its wake-up and hang.
    with TestClient(server.app) as client, client.websocket_connect("/ws/events") as events:
        wait_subscribed()
        with client.websocket_connect("/ws/track") as track:
            for _ in range(P.STABILITY["N"]):
                track.send_text(json.dumps({"type": "obs", "vegueria": "penedes", "figura": "casteller"}))
            got = []
            while not any(e["type"] == "placed" for e in got):
                got.append(json.loads(events.receive_text()))
    placed = next(e for e in got if e["type"] == "placed")
    assert (placed["figura"], placed["vegueria"]) == ("casteller", "penedes")


# ---- iteration 5: fully coloured figurines, held homography, 2+ figurines ------------------

def test_fully_coloured_figurine_smear_detected():
    """Base (3.5 cm) + same-colour body smeared ~4 cm away (tall figurine seen at an angle):
    still one detection, right figurine, right vegueria, centroid within 2.5 cm of the base."""
    c = interior_point("catalunya-central")
    img = MAP.copy()
    S.draw_disc(img, c, 3.5, S.PAPER_BGR["llibre"], PPC)
    body_end = c + np.float64([0, -4.0 * PPC])                   # body smears "up" on the map
    cv2.line(img, tuple(int(v) for v in c), tuple(int(v) for v in body_end), S.PAPER_BGR["llibre"],
             int(2.2 * PPC))                                     # ~2.2 cm wide body
    frame, H = S.view_of_map(img, SEED)
    det = P.detect_bases(frame, H, OUTLINE, LOOKUP)
    assert [(d.figura, d.vegueria) for d in det] == [("llibre", "catalunya-central")]
    assert np.linalg.norm(det[0].pt_map - c) < 2.5 * PPC


def test_figures_on_map_counts_distinct():
    """Two fragments of the same colour count as one figurine; two colours as two."""
    b = lambda f: P.BaseDetection(f, None, np.zeros(2), np.zeros(2), 3.0, 0.0, 0.0)
    assert P.figures_on_map([]) == 0
    assert P.figures_on_map([b("gegant"), b("gegant")]) == 1
    assert P.figures_on_map([b("gegant"), b("llibre")]) == 2


def _textured_gray(seed=3, shift=(0, 0)):
    """A textured grey frame (track px), optionally translated by `shift` (track px)."""
    g = cv2.resize(cv2.cvtColor(S.make_sheet(seed, with_aruco=False, with_dots=False), cv2.COLOR_BGR2GRAY), (640, 427))
    return cv2.warpAffine(g, np.float64([[1, 0, shift[0]], [0, 1, shift[1]]]), (640, 427))


def test_held_homography_small_motion_reused_and_compensated():
    """Tracking lost but the camera barely moved -> previous H, shifted by the camera motion."""
    h = P.HeldHomography()
    H = np.float64([[0.5, 0, 10], [0, 0.5, 20], [0, 0, 1]])
    assert h.update(H, 0.0, _textured_gray())[1] is False
    Hh, held = h.update(None, 0.3, _textured_gray(shift=(6, -4)))
    assert held
    assert np.allclose(Hh[:2, 2], H[:2, 2] + [6, -4], atol=1.0)


def test_held_homography_rejects_big_motion_and_old():
    """Big camera motion, or more than HOLD_H_S since the last good H -> nothing."""
    h = P.HeldHomography()
    h.update(np.eye(3), 0.0, _textured_gray())
    assert h.update(None, 0.2, _textured_gray(shift=(80, 50))) == (None, False)
    assert h.update(None, P.HOLD_H_S + 0.1, _textured_gray()) == (None, False)
    assert P.HeldHomography(0.0).update(None, 0.0, _textured_gray()) == (None, False)


def test_ws_two_figurines_freeze_then_resume(tmp_path, monkeypatch):
    """Two colours on the map -> figures_on_map == 2 in replies and status, NO placed event;
    remove one -> placed for the remaining one."""
    monkeypatch.setattr(server, "RUNS_DIR", tmp_path)
    monkeypatch.setattr(server, "EVENT_CLIENTS", set())
    monkeypatch.setattr(P, "OBS_PERIOD_S", 0.0)
    two, H = scene([(interior_point("ponent"), 3.5, S.PAPER_BGR["gegant"]),
                    (interior_point("comarques-gironines"), 3.5, S.PAPER_BGR["casteller"])])
    one, _ = scene([(interior_point("ponent"), 3.5, S.PAPER_BGR["gegant"])])
    enc = lambda f: cv2.imencode(".jpg", f, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()
    import time
    with TestClient(server.app) as client, client.websocket_connect("/ws/events") as events:
        wait_subscribed()
        with client.websocket_connect("/ws/track") as track:
            track.send_text(json.dumps({"type": "keyframe", "H_map2key": H.tolist()}))
            track.send_text(json.dumps({"type": "source", "source": "bases"}))
            track.send_bytes(b"K" + enc(two))
            track.receive_text()
            # Two figurines for > 1 s (so a status event is sent): replies say 2, nothing placed.
            t0 = time.time()
            while time.time() - t0 < 1.3:
                track.send_bytes(b"F" + enc(two))
                assert json.loads(track.receive_text())["figures_on_map"] == 2
            got = []
            while not any(e["type"] == "status" for e in got):
                got.append(json.loads(events.receive_text()))
            assert not any(e["type"] == "placed" for e in got)
            assert next(e for e in got if e["type"] == "status")["figures_on_map"] == 2
            # One figurine left -> normal: placed after N observations.
            for _ in range(P.STABILITY["N"]):
                track.send_bytes(b"F" + enc(one))
                assert json.loads(track.receive_text())["figures_on_map"] == 1
            while not any(e["type"] == "placed" for e in got):
                got.append(json.loads(events.receive_text()))
    placed = [e for e in got if e["type"] == "placed"]
    assert [(e["figura"], e["vegueria"]) for e in placed] == [("gegant", "ponent")]


# ---- inside-only rule: pieces count only when their contact point is inside Catalonia -----

def outside_point_near(slug: str, gap_cm: float) -> np.ndarray:
    """Map px point OUTSIDE Catalonia, `gap_cm` from the outline, next to the given vegueria
    (walk from the vegueria's interior towards the nearest outside pixel, then beyond)."""
    c = interior_point(slug)
    outside = (MASK == 0).astype(np.uint8)
    d, lab = cv2.distanceTransformWithLabels(outside ^ 1, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
    ys, xs = np.nonzero(outside)
    k = np.argmin((xs - c[0]) ** 2 + (ys - c[1]) ** 2)       # nearest outside pixel (edge)
    e = np.float64([xs[k], ys[k]])
    u = (e - c) / np.linalg.norm(e - c)
    return e + u * gap_cm * PPC, e, u


def test_piece_next_to_map_is_ignored():
    """A piece on the board just next to the cut-out (inside the search margin) -> nothing."""
    p, _, _ = outside_point_near("terres-de-lebre", 2.5)
    assert MASK[int(p[1]), int(p[0])] == 0
    frame, H = scene([(p, 3.5, S.PAPER_BGR["gegant"])])
    assert P.detect_bases(frame, H, OUTLINE, LOOKUP) == []


def test_piece_straddling_edge_counts_by_its_centre():
    """Centre 0.8 cm inside the edge -> detected with its vegueria; 0.8 cm outside -> ignored."""
    _, e, u = outside_point_near("terres-de-lebre", 0.0)
    inside, outside = e - u * 0.8 * PPC, e + u * 0.8 * PPC
    frame, H = scene([(inside, 3.5, S.PAPER_BGR["llibre"])])
    det = P.detect_bases(frame, H, OUTLINE, LOOKUP)
    assert len(det) == 1 and det[0].vegueria is not None
    frame, H = scene([(outside, 3.5, S.PAPER_BGR["llibre"])])
    assert P.detect_bases(frame, H, OUTLINE, LOOKUP) == []


def test_ws_spare_piece_next_to_map_does_not_freeze(tmp_path, monkeypatch):
    """One piece on the map + another colour next to the map -> figures_on_map 1, placed fires."""
    monkeypatch.setattr(server, "RUNS_DIR", tmp_path)
    monkeypatch.setattr(server, "EVENT_CLIENTS", set())
    monkeypatch.setattr(P, "OBS_PERIOD_S", 0.0)
    spare, _, _ = outside_point_near("terres-de-lebre", 2.5)
    frame, H = scene([(interior_point("ponent"), 3.5, S.PAPER_BGR["gegant"]),
                      (spare, 3.5, S.PAPER_BGR["casteller"])])
    enc = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()
    with TestClient(server.app) as client, client.websocket_connect("/ws/events") as events:
        wait_subscribed()
        with client.websocket_connect("/ws/track") as track:
            track.send_text(json.dumps({"type": "keyframe", "H_map2key": H.tolist()}))
            track.send_text(json.dumps({"type": "source", "source": "bases"}))
            track.send_bytes(b"K" + enc)
            track.receive_text()
            for _ in range(P.STABILITY["N"]):
                track.send_bytes(b"F" + enc)
                j = json.loads(track.receive_text())
                assert j["figures_on_map"] == 1 and [b["figura"] for b in j["bases"]] == ["gegant"]
            got = []
            while not any(e["type"] == "placed" for e in got):
                got.append(json.loads(events.receive_text()))
    assert [(e["figura"], e["vegueria"]) for e in got if e["type"] == "placed"] == [("gegant", "ponent")]


# ---- contact point = bottom of the blob in the image (foot), not its centroid -----------------

def test_contact_point_is_bottom_of_blob_near_border():
    """A fully coloured figurine whose foot (3.5 cm disc) is in vegueria A and whose body smears
    "up" (towards -y, away from the camera) across the border into B: the blob centroid lies in
    B, but the contact point (front edge of the foot + FOOT_RADIUS_CM towards the centroid) is
    the foot -> A, within 1 cm of the disc centre.
    The scene is searched deterministically in the label mask (raster order, fixed stride)."""
    body_cm, width_cm = 6.0, 2.2

    def figurine(img, c, bgr):
        """Disc + body line (map px), like test_fully_coloured_figurine_smear_detected."""
        S.draw_disc(img, c, 3.5, bgr, PPC)
        end = c + np.float64([0, -body_cm * PPC])
        cv2.line(img, tuple(int(v) for v in c), tuple(int(v) for v in end), bgr, int(width_cm * PPC))
        return img

    # Centroid offset of the painted blob relative to the disc centre (map px), measured once.
    probe = np.zeros(MASK.shape, np.uint8)
    c0 = np.float64([MASK.shape[1] / 2, MASK.shape[0] / 2])
    ys, xs = np.nonzero(figurine(probe, c0, 255))
    delta = np.float64([xs.mean(), ys.mean()]) - c0

    inside = cv2.distanceTransform((MASK > 0).astype(np.uint8), cv2.DIST_L2, 5)   # to the outline
    dist = {i: cv2.distanceTransform((MASK == i).astype(np.uint8), cv2.DIST_L2, 5) for i in ID.values()}
    step = int(PPC)
    found = None
    for y in range(0, MASK.shape[0], step):
        for x in range(0, MASK.shape[1], step):
            c = np.float64([x, y])
            g, top = c + delta, c - np.float64([0, body_cm * PPC])   # centroid, body end
            pts = [g, top, c]
            if any(not (0 <= p[0] < MASK.shape[1] and 0 <= p[1] < MASK.shape[0]) for p in pts):
                continue
            at = lambda p: (int(p[1]), int(p[0]))
            a, b = MASK[at(c)], MASK[at(g)]                          # foot, centroid labels
            if (a and b and a != b and dist[a][at(c)] >= 0.7 * PPC and dist[b][at(g)] >= 0.6 * PPC
                    and inside[at(c)] >= 2.0 * PPC and inside[at(top)] >= 1.5 * PPC):
                found = (c, a, b)
                break
        if found:
            break
    assert found is not None, "no suitable border in the label mask"
    c, a, b = found

    frame, H = S.view_of_map(figurine(MAP.copy(), c, S.PAPER_BGR["gegant"]), SEED)
    det = P.detect_bases(frame, H, OUTLINE, LOOKUP)
    assert [(d.figura, d.vegueria) for d in det] == [("gegant", LOOKUP.id2slug[a])], \
        f"centroid would say {LOOKUP.id2slug[b]}"
    assert np.linalg.norm(det[0].pt_map - c) < 1.0 * PPC


# ---- llibre: blue cover with a beige picture reaching the edge ("U" shape) ------------------

BEIGE_BGR = (150, 190, 215)   # unsaturated cover picture (not a base colour)


def test_llibre_u_shaped_cover_detected():
    """Book lying flat: 5 x 6 cm blue cover with a 3.6 x 4.5 cm beige picture open to the bottom
    edge -> the blue is a "U" (solidity ~0.46 < 0.6) but thick -> detected as llibre."""
    c = interior_point("catalunya-central")
    img = MAP.copy()
    cm = lambda dx, dy: (int(c[0] + dx * PPC), int(c[1] + dy * PPC))      # cm offsets -> map px
    cv2.rectangle(img, cm(-2.5, -3.0), cm(2.5, 3.0), S.PAPER_BGR["llibre"], -1)
    cv2.rectangle(img, cm(-1.8, -1.5), cm(1.8, 3.0), BEIGE_BGR, -1)
    frame, H = S.view_of_map(img, SEED)
    det = P.detect_bases(frame, H, OUTLINE, LOOKUP)
    assert [(d.figura, d.vegueria) for d in det] == [("llibre", "catalunya-central")]


def test_thin_curved_blue_river_rejected():
    """A compact, curved, thin (0.5 cm) blue river arc: solidity ~0.3 would pass the llibre's
    relaxed minimum, but it is thinner than BASE_MIN_THICK_CM -> rejected."""
    c = interior_point("ponent")
    img = MAP.copy()
    r = int(2.0 * PPC)
    cv2.ellipse(img, (int(c[0]), int(c[1])), (r, r), 0, 0, 270, S.PAPER_BGR["llibre"], int(0.5 * PPC))
    frame, H = S.view_of_map(img, SEED)
    assert P.detect_bases(frame, H, OUTLINE, LOOKUP) == []


def test_test_page_served():
    """/test serves the minimal figurine test page (client/test.html), with the bases source."""
    with TestClient(server.app) as client:
        r = client.get("/test")
    assert r.status_code == 200 and "/ws/track" in r.text and '"bases"' in r.text
