"""
synth.py — seeded synthetic images for the tests.

  * make_sheet: a 60 x 40 cm sheet of drawn texture (lines, circles, words in dark inks), for
    the keyframe-tracking and feature-matching tests;
  * make_satellite_map / draw_disc / view_of_map: a painted map in the real map frame with
    coloured figurine bases, for the base-detection tests;
  * random_view: any of them seen by a handheld camera under a known homography.

Everything that is random takes an explicit seed.
"""

import cv2
import numpy as np


SEED = 1234  # default seed for every synthetic generator in this file

#: Map frame size in px (60 x 40 cm at 25 px/cm), same as the real reference (VISION.md §3).
MAP_W, MAP_H = 1500, 1000
PX_PER_CM = MAP_W / 60.0

def make_sheet(seed: int = SEED, texture=True) -> np.ndarray:
    """
    Render the synthetic textured sheet in the **map** frame.

    Args:
        seed: RNG seed for the texture.
        texture: False = a flat, texture-free sheet (feature matching must fail on it).
    Returns:
        BGR image of size (MAP_H, MAP_W).
    """
    rng = np.random.default_rng(seed)
    img = np.full((MAP_H, MAP_W, 3), (235, 240, 245), np.uint8)  # off-white paper
    if texture:
        # Dark, low-saturation "ink" so it never falls in a base colour range.
        for _ in range(250):
            p1 = tuple(int(v) for v in rng.integers(0, [MAP_W, MAP_H]))
            p2 = tuple(int(v) for v in (np.array(p1) + rng.integers(-120, 120, 2)))
            ink = tuple(int(v) for v in rng.integers(20, 110, 3))
            cv2.line(img, p1, p2, ink, int(rng.integers(1, 4)))
        for _ in range(80):
            c = tuple(int(v) for v in rng.integers(0, [MAP_W, MAP_H]))
            cv2.circle(img, c, int(rng.integers(5, 40)), (60, 60, 60), 2)
        words = ["Lleida", "Girona", "Tarragona", "Vic", "Berga", "Tremp", "Solsona", "Reus"]
        for _ in range(60):
            org = tuple(int(v) for v in rng.integers([0, 20], [MAP_W - 100, MAP_H]))
            cv2.putText(img, str(rng.choice(words)), org, cv2.FONT_HERSHEY_SIMPLEX,
                        float(rng.uniform(0.5, 1.2)), (40, 40, 40), 2)
    return img


def random_view(sheet_map: np.ndarray, seed: int = SEED, frame_size=(960, 720),
                max_tilt: float = 0.15, noise_sigma: float = 4.0):
    """
    Render the sheet as seen by a handheld camera under a random (seeded) homography.

    The map is first fitted into the frame with a margin, then each projected corner is
    perturbed by up to `max_tilt` of the frame size, which mimics an oblique view.

    Args:
        sheet_map: BGR image in the **map** frame.
        seed: RNG seed for the homography and the noise.
        frame_size: (w, h) of the simulated **camera** frame.
        max_tilt: corner perturbation as a fraction of the frame size.
        noise_sigma: std of additive Gaussian noise (camera noise).
    Returns:
        (frame_bgr, H_cam2map) — the frame in **camera** px and the ground-truth homography.
    """
    rng = np.random.default_rng(seed)
    fw, fh = frame_size
    mh, mw = sheet_map.shape[:2]
    # Fit the map into 80 % of the frame, centred (camera px).
    scale = 0.8 * min(fw / mw, fh / mh)
    ox, oy = (fw - scale * mw) / 2, (fh - scale * mh) / 2
    cam_corners = np.array([[ox, oy], [ox + scale * mw, oy], [ox + scale * mw, oy + scale * mh],
                            [ox, oy + scale * mh]], np.float64)
    cam_corners += rng.uniform(-max_tilt, max_tilt, (4, 2)) * np.array([fw, fh]) * 0.5
    map_corners = np.array([[0, 0], [mw, 0], [mw, mh], [0, mh]], np.float64)
    H_map2cam = cv2.getPerspectiveTransform(map_corners.astype(np.float32), cam_corners.astype(np.float32))
    # Grey-brown table as background.
    frame = cv2.warpPerspective(sheet_map, H_map2cam, (fw, fh), flags=cv2.INTER_AREA,
                                borderMode=cv2.BORDER_CONSTANT, borderValue=(70, 90, 110))
    frame = cv2.GaussianBlur(frame, (3, 3), 0)
    noise = rng.normal(0, noise_sigma, frame.shape)
    frame = np.clip(frame.astype(np.float64) + noise, 0, 255).astype(np.uint8)
    return frame, np.linalg.inv(H_map2cam)


# --------------------------------------------------------------------------------------------
# Satellite-style painted map in the REAL map frame (assets/, 1000 x 981 px) + coloured bases
# --------------------------------------------------------------------------------------------

#: Paper colours of the figurine bases, BGR (OpenCV hue in brackets; see pipeline.BASE_COLOURS).
PAPER_BGR = {"casteller": (230, 210, 30),   # cyan (~93)
             "llibre": (210, 60, 30),       # royal blue (~115)
             "gegant": (180, 40, 240)}      # fluorescent pink (~159)
#: Colours that must NOT be detected as a base: map paint, foam, skin.
DISTRACTOR_BGR = {"forest": (40, 110, 40), "field": (60, 170, 120), "brown": (40, 80, 130),
                  "ochre": (40, 150, 200), "peach_foam": (150, 190, 240), "skin": (130, 160, 210),
                  "teal_paint": (110, 140, 60)}


def make_satellite_map(label_mask: np.ndarray, seed: int = SEED) -> np.ndarray:
    """
    Paint a satellite-style map in the **map** frame: greens, browns and ochre patches inside
    Catalonia (label > 0), a pale brown board outside, plus fine texture for tracking.

    Args:
        label_mask: uint8 label mask (map px), 0 = outside.
        seed: RNG seed.
    Returns:
        BGR image, same size as the mask.
    """
    rng = np.random.default_rng(seed)
    h, w = label_mask.shape
    img = np.full((h, w, 3), (170, 190, 205), np.uint8)          # board (BGR, pale brown)
    paint = np.full((h, w, 3), (50, 120, 70), np.uint8)          # base green
    palette = [(40, 110, 40), (60, 170, 120), (40, 80, 130), (40, 150, 200), (70, 140, 90), (30, 60, 90)]
    for _ in range(900):                                          # patches: forests, fields, soil
        c = palette[rng.integers(len(palette))]
        cv2.circle(paint, (int(rng.integers(w)), int(rng.integers(h))), int(rng.integers(6, 40)), c, -1)
    for _ in range(2500):                                         # fine texture (trees, roads)
        c = tuple(int(v) for v in np.clip(np.array(palette[rng.integers(len(palette))]) + rng.integers(-40, 40, 3), 0, 255))
        p = (int(rng.integers(w)), int(rng.integers(h)))
        cv2.line(paint, p, (p[0] + int(rng.integers(-12, 12)), p[1] + int(rng.integers(-12, 12))), c, 2)
    inside = label_mask > 0
    img[inside] = paint[inside]
    return img


def draw_disc(img_map: np.ndarray, centre_map, diam_cm: float, bgr, px_per_cm: float) -> np.ndarray:
    """Draw a filled disc (a base, or a distractor) of `diam_cm` at `centre_map` (map px), in place."""
    r = int(round(diam_cm * px_per_cm / 2))
    cv2.circle(img_map, (int(centre_map[0]), int(centre_map[1])), r, bgr, -1, cv2.LINE_AA)
    return img_map


def view_of_map(img_map: np.ndarray, seed: int = SEED, frame_size=(640, 480), max_tilt: float = 0.08,
                noise_sigma: float = 3.0):
    """
    The painted map seen by a handheld phone at track resolution (camera px).

    Returns:
        (frame_bgr, H_map2img) — ground-truth homography **map px -> camera px**.
    """
    frame, H_cam2map = random_view(img_map, seed, frame_size, max_tilt, noise_sigma)
    return frame, np.linalg.inv(H_cam2map)
