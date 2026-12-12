"""
synth.py — seeded synthetic test sheet and camera views, for tests and for the spike self-check.

The synthetic sheet mimics the spike test sheet (VISION.md §5.1) at 60 x 40 cm:
  * drawn texture (lines, circles, words) in dark inks,
  * 4 ArUco map markers (IDs 10-13) of 4 cm near the corners,
  * 5 colour dots of 2 cm: 4 of the main colour (blue) + 1 odd colour (green),
  * optionally one coloured base disc (a figurine base) at a known map point.

Everything that is random takes an explicit seed.
"""

import cv2
import numpy as np

from pipeline import ARUCO_DICT_ID, ColourRange

SEED = 1234  # default seed for every synthetic generator in this file

#: Map frame size in px (60 x 40 cm at 25 px/cm), same as the real reference (VISION.md §3).
MAP_W, MAP_H = 1500, 1000
PX_PER_CM = MAP_W / 60.0

#: Dot colours in BGR, and their HSV ranges for detection.
DOT_MAIN_BGR = (200, 80, 20)      # blue  (OpenCV hue ≈ 110)
DOT_ODD_BGR = (40, 170, 40)       # green (OpenCV hue ≈ 60)
DOT_RANGES = {
    "dot_main": ColourRange("dot_main", 100, 125, s_min=100, v_min=60),
    "dot_odd": ColourRange("dot_odd", 45, 75, s_min=100, v_min=60),
}

#: Base disc colours (BGR) and HSV ranges; magenta / cyan / yellow as proposed in VISION.md §3.
BASE_BGR = {"casteller": (200, 40, 200), "gegant": (210, 200, 30), "llibre": (30, 210, 230)}
BASE_RANGES = {
    "casteller": ColourRange("casteller", 140, 165, s_min=100, v_min=60),
    "gegant": ColourRange("gegant", 80, 98, s_min=100, v_min=60),
    "llibre": ColourRange("llibre", 22, 38, s_min=100, v_min=60),
}

#: Dot centres in the map frame: 4 main (near corners, inside the ArUco markers) + 1 odd.
DOTS_MAP = {
    "dot_main": [np.array(p, np.float64) for p in [(260, 140), (1240, 140), (1240, 860), (260, 860)]],
    "dot_odd": [np.array((750, 120), np.float64)],
}
DOT_RADIUS_PX = int(1.0 * PX_PER_CM)   # 2 cm diameter
ARUCO_SIDE_PX = int(4.0 * PX_PER_CM)   # 4 cm
ARUCO_MARGIN_PX = 40
BASE_RADIUS_PX = int(2.2 * PX_PER_CM)  # ~4.5 cm diameter


def make_sheet(seed: int = SEED, with_aruco=True, with_dots=True, texture=True,
               base: tuple[str, tuple[float, float]] | None = None) -> np.ndarray:
    """
    Render the synthetic test sheet in the **map** frame.

    Args:
        seed: RNG seed for the texture.
        with_aruco, with_dots, texture: which cues to draw.
        base: optional (figurine_name, (x_map, y_map)) to draw a coloured base disc.
    Returns:
        BGR image of size (MAP_H, MAP_W).
    """
    rng = np.random.default_rng(seed)
    img = np.full((MAP_H, MAP_W, 3), (235, 240, 245), np.uint8)  # off-white paper
    if texture:
        # Dark, low-saturation "ink" so it never falls in a dot/base colour range.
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
    if with_aruco:
        d = cv2.aruco.getPredefinedDictionary(ARUCO_DICT_ID)
        s, m = ARUCO_SIDE_PX, ARUCO_MARGIN_PX
        tl = {10: (m, m), 11: (MAP_W - m - s, m), 12: (MAP_W - m - s, MAP_H - m - s),
              13: (m, MAP_H - m - s)}
        for mid, (x, y) in tl.items():
            q = 15  # white quiet zone
            img[y - q:y + s + q, x - q:x + s + q] = 255
            img[y:y + s, x:x + s] = cv2.cvtColor(cv2.aruco.generateImageMarker(d, mid, s), cv2.COLOR_GRAY2BGR)
    if with_dots:
        for name, pts in DOTS_MAP.items():
            bgr = DOT_MAIN_BGR if name == "dot_main" else DOT_ODD_BGR
            for p in pts:
                cv2.circle(img, (int(p[0]), int(p[1])), DOT_RADIUS_PX, bgr, -1, cv2.LINE_AA)
    if base is not None:
        fig, (bx, by) = base
        cv2.circle(img, (int(bx), int(by)), BASE_RADIUS_PX, BASE_BGR[fig], -1, cv2.LINE_AA)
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


def write_synthetic_video(path: str, n_frames: int = 20, seed: int = SEED, fps: int = 10,
                          frame_size=(960, 720)) -> None:
    """
    Write a short synthetic "handheld" video (one random view per frame) for smoke tests.

    Args:
        path: output .mp4 path.
        n_frames: number of frames.
        seed: base seed; frame i uses seed + i.
        fps: frames per second written in the container.
        frame_size: (w, h) of the frames.
    """
    sheet = make_sheet(seed, base=("gegant", (500.0, 600.0)))
    vw = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), fps, frame_size)
    for i in range(n_frames):
        frame, _ = random_view(sheet, seed + i, frame_size)
        vw.write(frame)
    vw.release()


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
