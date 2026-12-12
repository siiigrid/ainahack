"""
pipeline.py — vision pipeline for Enruca't (see VISION.md).

Content: map-cue detectors (§5, earlier design), keyframe tracking (§5.0), figurine-base
detection by colour (§6, Option A), vegueria lookup (§8) and the stability state machine (§9).

Coordinate frames (VISION.md §4) — every point says which frame it is in:
  * camera : pixels of the processed frame (after resizing to the processing width)
  * map    : pixels of the rectified reference image / label mask

All homographies returned here are H_cam2map (camera -> map) unless the name says otherwise.
"""

from dataclasses import dataclass
from itertools import permutations

import cv2
import numpy as np

# --------------------------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------------------------

#: ArUco dictionary for the (hand-drawn) map-corner markers. 4x4 bits -> 6x6 cells with border,
#: the easiest to copy by hand onto squared paper.
ARUCO_DICT_ID = cv2.aruco.DICT_4X4_50

#: IDs of the 4 map-corner markers (VISION.md §5.2).
MAP_MARKER_IDS = (10, 11, 12, 13)

#: Lowe ratio test threshold for SIFT/ORB descriptor matching.
FEATURE_RATIO = 0.75

#: Minimum RANSAC inliers to accept a feature-based homography.
FEATURE_MIN_INLIERS = 15

#: RANSAC reprojection threshold, in map pixels (findHomography measures error in dst frame).
RANSAC_THRESH_MAP_PX = 8.0

#: Sanity check: the projected map must cover at least this fraction of the camera frame.
MIN_MAP_AREA_FRACTION = 0.05


# --------------------------------------------------------------------------------------------
# Generic homography helpers
# --------------------------------------------------------------------------------------------

@dataclass
class HomographyResult:
    """
    Output of any map-cue detector for one frame.

    Attributes:
        H: 3x3 homography camera -> map, or None if the cue failed.
        n_points: number of point correspondences used (inliers for RANSAC methods).
        rms_map_px: RMS reprojection error of the correspondences, in **map** pixels.
            Note: with exactly 4 points a homography fits perfectly, so rms is 0 and says
            nothing; `redundant` tells whether rms is meaningful.
        redundant: True if more points than the minimum (4) were used, i.e. rms is a real check.
        reason: short text explaining a failure (empty if ok).
    """
    H: np.ndarray | None
    n_points: int = 0
    rms_map_px: float = float("nan")
    redundant: bool = False
    reason: str = ""


def rms_reprojection(H: np.ndarray, src: np.ndarray, dst: np.ndarray) -> float:
    """
    RMS distance between H(src) and dst.

    Args:
        H: 3x3 homography src-frame -> dst-frame.
        src: (N,2) points in the source frame (e.g. camera).
        dst: (N,2) points in the destination frame (e.g. map).
    Returns:
        RMS error in destination-frame pixels.
    """
    proj = cv2.perspectiveTransform(src.reshape(-1, 1, 2).astype(np.float64), H).reshape(-1, 2)
    return float(np.sqrt(np.mean(np.sum((proj - dst) ** 2, axis=1))))


def homography_error_map_px(H_est: np.ndarray, H_ref: np.ndarray, map_size, n: int = 5) -> float:
    """
    Disagreement between two camera->map homographies, measured in **map** pixels.

    A grid of n x n points spanning the map (map frame) is sent to the camera with H_ref^-1 and
    brought back with H_est; the result is the median distance to the original points. Used
    against the ground truth in tests, and against the ArUco homography in the spike.

    Args:
        H_est: estimated homography camera -> map.
        H_ref: reference homography camera -> map (ground truth or best available).
        map_size: (w, h) of the map frame.
        n: grid size per side.
    Returns:
        Median error in map pixels.
    """
    w, h = map_size
    gx, gy = np.meshgrid(np.linspace(0, w, n), np.linspace(0, h, n))
    pts_map = np.stack([gx.ravel(), gy.ravel()], 1)
    pts_cam = cv2.perspectiveTransform(pts_map.reshape(-1, 1, 2), np.linalg.inv(H_ref))
    back = cv2.perspectiveTransform(pts_cam, H_est).reshape(-1, 2)
    return float(np.median(np.linalg.norm(back - pts_map, axis=1)))


def map_quad_in_camera(H_cam2map: np.ndarray, map_size: tuple[int, int]) -> np.ndarray | None:
    """
    Project the 4 corners of the map into the camera frame.

    Args:
        H_cam2map: homography camera -> map.
        map_size: (width, height) of the map frame in pixels.
    Returns:
        (4,2) float array of the map corners in **camera** pixels (TL, TR, BR, BL),
        or None if H is not invertible.
    """
    try:
        H_map2cam = np.linalg.inv(H_cam2map)
    except np.linalg.LinAlgError:
        return None
    w, h = map_size
    # Corners in the map frame, clockwise from top-left.
    corners_map = np.array([[0, 0], [w, 0], [w, h], [0, h]], np.float64)
    return cv2.perspectiveTransform(corners_map.reshape(-1, 1, 2), H_map2cam).reshape(-1, 2)


def check_homography(H_cam2map: np.ndarray, map_size: tuple[int, int],
                     frame_size: tuple[int, int]) -> str:
    """
    Sanity checks on a camera->map homography (VISION.md §5.3).

    The projected map quad (in camera pixels) must be convex, non-flipped and not absurdly
    small. This catches degenerate fits, e.g. a wrong dot assignment.

    Args:
        H_cam2map: homography camera -> map.
        map_size: (width, height) of the map frame.
        frame_size: (width, height) of the camera frame.
    Returns:
        "" if the homography passes, otherwise a short reason.
    """
    quad = map_quad_in_camera(H_cam2map, map_size)
    if quad is None or not np.all(np.isfinite(quad)):
        return "singular"
    # A homography that maps a plane "behind" the camera gives a non-convex / self-crossing quad.
    if not cv2.isContourConvex(quad.astype(np.float32).reshape(-1, 1, 2)):
        return "non-convex"
    # Signed area > 0 for TL, TR, BR, BL in image coordinates (y down) -> not mirrored.
    x, y = quad[:, 0], quad[:, 1]
    signed_area = 0.5 * np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y)
    if signed_area <= 0:
        return "mirrored"
    fw, fh = frame_size
    if signed_area < MIN_MAP_AREA_FRACTION * fw * fh:
        return "too-small"
    return ""


# --------------------------------------------------------------------------------------------
# Cue 1: hand-drawn ArUco corners
# --------------------------------------------------------------------------------------------

def make_aruco_detector() -> cv2.aruco.ArucoDetector:
    """
    Build the ArUco detector for the map markers.

    Corner refinement is set to subpixel, which matters for hand-drawn markers whose edges are
    slightly irregular.
    """
    dictionary = cv2.aruco.getPredefinedDictionary(ARUCO_DICT_ID)
    params = cv2.aruco.DetectorParameters()
    params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
    return cv2.aruco.ArucoDetector(dictionary, params)


def detect_aruco_markers(gray: np.ndarray, detector: cv2.aruco.ArucoDetector,
                         keep_ids=MAP_MARKER_IDS) -> dict[int, np.ndarray]:
    """
    Detect ArUco markers and keep only the wanted IDs.

    Args:
        gray: grayscale image (any frame: camera or map, the output is in that same frame).
        detector: from `make_aruco_detector()`.
        keep_ids: marker IDs to keep.
    Returns:
        {marker_id: (4,2) float array of its corners} in the input image's pixel frame,
        corners in OpenCV order (TL, TR, BR, BL of the marker itself).
    """
    corners, ids, _ = detector.detectMarkers(gray)
    out = {}
    if ids is None:
        return out
    for c, i in zip(corners, ids.ravel()):
        if int(i) in keep_ids:
            out[int(i)] = c.reshape(4, 2).astype(np.float64)
    return out


def homography_from_aruco(markers_cam: dict[int, np.ndarray], markers_map: dict[int, np.ndarray],
                          map_size, frame_size, min_markers: int = 2) -> HomographyResult:
    """
    Homography camera -> map from ArUco corner correspondences (VISION.md §5.2).

    Args:
        markers_cam: {id: (4,2) corners} detected in the **camera** frame.
        markers_map: {id: (4,2) corners} of the same markers in the **map** frame
            (detected once on the reference image).
        map_size, frame_size: (w, h) for the sanity checks.
        min_markers: minimum number of common markers (2 markers = 8 points).
    Returns:
        HomographyResult.
    """
    common = sorted(set(markers_cam) & set(markers_map))
    if len(common) < min_markers:
        return HomographyResult(None, 4 * len(common), reason=f"{len(common)} markers")
    src = np.concatenate([markers_cam[i] for i in common])  # camera px
    dst = np.concatenate([markers_map[i] for i in common])  # map px
    H, mask = cv2.findHomography(src, dst, cv2.RANSAC, RANSAC_THRESH_MAP_PX)
    if H is None:
        return HomographyResult(None, len(src), reason="findHomography failed")
    inl = mask.ravel().astype(bool)
    res = HomographyResult(H, int(inl.sum()), rms_reprojection(H, src[inl], dst[inl]),
                           redundant=int(inl.sum()) > 4)
    res.reason = check_homography(H, map_size, frame_size)
    if res.reason:
        res.H = None
    return res


# --------------------------------------------------------------------------------------------
# Colour segmentation (shared by colour dots and coloured figurine bases)
# --------------------------------------------------------------------------------------------

@dataclass
class ColourRange:
    """
    An HSV range for one colour, in OpenCV units (H in [0,180), S and V in [0,255]).

    Hue is circular: if h_lo > h_hi the range wraps around 180 (e.g. red: h_lo=170, h_hi=8).

    Attributes:
        name: label, e.g. "dot_main" or "base_gegant".
        h_lo, h_hi: hue bounds (inclusive).
        s_min, v_min: minimum saturation and value (reject greys, whites, blacks).
        v_max: maximum value (usually 255).
    """
    name: str
    h_lo: int
    h_hi: int
    s_min: int = 80
    v_min: int = 60
    v_max: int = 255

    @staticmethod
    def from_hsv_sample(name: str, hsv_patch: np.ndarray, h_tol: int = 10,
                        s_frac: float = 0.5, v_frac: float = 0.4) -> "ColourRange":
        """
        Derive a range from a sampled HSV patch (tap-to-calibrate, VISION.md §6).

        Args:
            name: colour label.
            hsv_patch: (k,k,3) HSV pixels sampled on the coloured item.
            h_tol: hue tolerance on each side, in OpenCV hue units (180 = full circle).
            s_frac, v_frac: S/V minimum as a fraction of the sampled median.
        """
        px = hsv_patch.reshape(-1, 3).astype(np.float64)
        # Circular mean of hue (OpenCV hue is degrees/2).
        ang = px[:, 0] * (2 * np.pi / 180.0)
        h = (np.degrees(np.arctan2(np.sin(ang).mean(), np.cos(ang).mean())) / 2.0) % 180
        s = float(np.median(px[:, 1]))
        v = float(np.median(px[:, 2]))
        return ColourRange(name, int(round(h - h_tol)) % 180, int(round(h + h_tol)) % 180,
                           s_min=int(s * s_frac), v_min=int(v * v_frac))

    def mask(self, hsv: np.ndarray) -> np.ndarray:
        """Binary uint8 mask (255 = in range) of an HSV image, handling hue wrap-around."""
        lo_sv = (self.s_min, self.v_min)
        hi_sv = (255, self.v_max)
        if self.h_lo <= self.h_hi:
            return cv2.inRange(hsv, (self.h_lo, *lo_sv), (self.h_hi, *hi_sv))
        return cv2.inRange(hsv, (self.h_lo, *lo_sv), (179, *hi_sv)) | \
            cv2.inRange(hsv, (0, *lo_sv), (self.h_hi, *hi_sv))


@dataclass
class Blob:
    """A connected component of a colour mask. `centroid` and `area` are in the input frame."""
    centroid: np.ndarray
    area: float


def detect_colour_blobs(hsv: np.ndarray, colour: ColourRange, min_area: float, max_area: float,
                        roi_mask: np.ndarray | None = None) -> list[Blob]:
    """
    Find blobs of one colour (used for map dots and for figurine bases).

    Args:
        hsv: HSV image (camera or map frame; outputs are in the same frame).
        colour: the HSV range.
        min_area, max_area: accepted blob area in pixels of that frame.
        roi_mask: optional uint8 mask; only pixels where it is non-zero are considered
            (e.g. the projected map quad, to ignore the table and the arm).
    Returns:
        Blobs sorted by decreasing area.
    """
    m = colour.mask(hsv)
    if roi_mask is not None:
        m &= roi_mask
    # Open removes speckle noise; close fills small holes (glare spots, drawing texture).
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, k)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, k)
    n, _, stats, cents = cv2.connectedComponentsWithStats(m)
    blobs = [Blob(cents[i].astype(np.float64), float(stats[i, cv2.CC_STAT_AREA]))
             for i in range(1, n) if min_area <= stats[i, cv2.CC_STAT_AREA] <= max_area]
    return sorted(blobs, key=lambda b: -b.area)


# --------------------------------------------------------------------------------------------
# Cue 2: colour dots on the map
# --------------------------------------------------------------------------------------------

def homography_from_dots(dots_cam: dict[str, list[np.ndarray]],
                         dots_map: dict[str, list[np.ndarray]],
                         map_size, frame_size, max_rms_map_px: float = 15.0) -> HomographyResult:
    """
    Homography camera -> map from colour dots, solving the dot correspondence by brute force.

    Dots of the same colour are interchangeable, so we try every assignment of detected dots to
    reference dots within each colour (≤ 5 dots per colour → ≤ 120 permutations, cheap) and keep
    the one with the lowest reprojection error that also passes the sanity checks. The odd-colour
    dot breaks the symmetry (orientation). With exactly 4 points the fit is always perfect, so
    the result is flagged non-redundant: only the 5th dot makes the check meaningful.

    Args:
        dots_cam: {colour_name: [centroid (2,) in **camera** px, ...]} detected in the frame.
        dots_map: {colour_name: [centroid (2,) in **map** px, ...]} from the reference image.
        map_size, frame_size: (w, h) for the sanity checks.
        max_rms_map_px: reject the best assignment if its RMS error (map px) is above this.
    Returns:
        HomographyResult.
    """
    colours = [c for c in dots_map if len(dots_cam.get(c, [])) > 0]
    # A detected dot count above the reference count means false positives: keep the first
    # (largest) ones only.
    cam_lists = {c: dots_cam[c][:len(dots_map[c])] for c in colours}
    n_total = sum(len(v) for v in cam_lists.values())
    if n_total < 4:
        return HomographyResult(None, n_total, reason=f"{n_total} dots")

    # For each colour, list the ways to assign its detected dots to distinct reference dots.
    per_colour_options = []
    for c in colours:
        n_cam = len(cam_lists[c])
        per_colour_options.append([(c, perm) for perm in permutations(range(len(dots_map[c])), n_cam)])

    best = HomographyResult(None, n_total, reason="no valid assignment")
    best_rms = float("inf")

    def recurse(i, chosen):
        """Depth-first enumeration over the per-colour assignments."""
        nonlocal best, best_rms
        if i == len(per_colour_options):
            src, dst = [], []
            for c, perm in chosen:
                src += list(cam_lists[c])
                dst += [dots_map[c][j] for j in perm]
            src = np.array(src, np.float64)  # camera px
            dst = np.array(dst, np.float64)  # map px
            # Plain least squares (method 0): with 4-5 points RANSAC would hide outliers.
            H, _ = cv2.findHomography(src, dst, 0)
            if H is None or check_homography(H, map_size, frame_size):
                return
            rms = rms_reprojection(H, src, dst)
            if rms < best_rms:
                best_rms = rms
                best = HomographyResult(H, len(src), rms, redundant=len(src) > 4)
            return
        for opt in per_colour_options[i]:
            recurse(i + 1, chosen + [opt])

    recurse(0, [])
    if best.H is not None and best.rms_map_px > max_rms_map_px:
        return HomographyResult(None, best.n_points, best.rms_map_px, best.redundant,
                                reason="rms too high")
    return best


# --------------------------------------------------------------------------------------------
# Cue 3: markerless feature matching (SIFT / ORB)
# --------------------------------------------------------------------------------------------

class FeatureMatcher:
    """
    Markerless map detection: match local features of the frame to the reference image.

    The reference (map frame) keypoints/descriptors are computed once at construction.
    """

    def __init__(self, reference_bgr: np.ndarray, method: str = "sift", n_features: int = 3000):
        """
        Args:
            reference_bgr: the rectified reference image (defines the **map** frame).
            method: "sift" (more robust, slower) or "orb" (fast, binary descriptors).
            n_features: max keypoints per image.
        """
        self.method = method
        self.map_size = (reference_bgr.shape[1], reference_bgr.shape[0])
        if method == "sift":
            self.extractor = cv2.SIFT_create(nfeatures=n_features)
            self.matcher = cv2.BFMatcher(cv2.NORM_L2)
        elif method == "orb":
            self.extractor = cv2.ORB_create(nfeatures=n_features)
            self.matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
        else:
            raise ValueError(method)
        ref_gray = cv2.cvtColor(reference_bgr, cv2.COLOR_BGR2GRAY)
        self.kp_map, self.des_map = self.extractor.detectAndCompute(ref_gray, None)

    def match(self, gray: np.ndarray, frame_size) -> HomographyResult:
        """
        Estimate H_cam2map for one frame.

        Args:
            gray: grayscale camera frame (camera px).
            frame_size: (w, h) of the camera frame, for the sanity checks.
        Returns:
            HomographyResult with n_points = RANSAC inliers.
        """
        kp_cam, des_cam = self.extractor.detectAndCompute(gray, None)
        if des_cam is None or self.des_map is None or len(kp_cam) < 4:
            return HomographyResult(None, 0, reason="no keypoints")
        # Lowe ratio test on the 2 nearest neighbours.
        pairs = self.matcher.knnMatch(des_cam, self.des_map, k=2)
        good = [p[0] for p in pairs if len(p) == 2 and p[0].distance < FEATURE_RATIO * p[1].distance]
        if len(good) < FEATURE_MIN_INLIERS:
            return HomographyResult(None, len(good), reason=f"{len(good)} matches")
        src = np.float64([kp_cam[m.queryIdx].pt for m in good])   # camera px
        dst = np.float64([self.kp_map[m.trainIdx].pt for m in good])  # map px
        H, mask = cv2.findHomography(src, dst, cv2.RANSAC, RANSAC_THRESH_MAP_PX)
        if H is None:
            return HomographyResult(None, len(good), reason="findHomography failed")
        inl = mask.ravel().astype(bool)
        res = HomographyResult(H, int(inl.sum()), rms_reprojection(H, src[inl], dst[inl]),
                               redundant=True)
        if res.n_points < FEATURE_MIN_INLIERS:
            res.H, res.reason = None, f"{res.n_points} inliers"
            return res
        res.reason = check_homography(H, self.map_size, frame_size)
        if res.reason:
            res.H = None
        return res


# --------------------------------------------------------------------------------------------
# Projection helper
# --------------------------------------------------------------------------------------------

def cam_to_map(H_cam2map: np.ndarray, pt_cam: np.ndarray) -> np.ndarray:
    """Project one point from **camera** px to **map** px. Only valid for points on the map plane."""
    return cv2.perspectiveTransform(np.float64(pt_cam).reshape(1, 1, 2), H_cam2map).reshape(2)


# --------------------------------------------------------------------------------------------
# Keyframe tracking (iteration 2: Align guide + tracking, VISION.md §5.0)
# --------------------------------------------------------------------------------------------

#: Width (px) of the frames the phone sends for tracking: "track px" frame.
TRACK_WIDTH = 640

#: Minimum RANSAC inliers to accept a keyframe -> current homography.
TRACK_MIN_INLIERS = 25

#: RANSAC threshold in track px.
TRACK_RANSAC_PX = 4.0


#: Dilation of the map mask, as a fraction of the projected map size (includes board edges).
MAP_MASK_DILATE = 0.10


def map_region_mask(H_map2img: np.ndarray, outline_map: np.ndarray, size: tuple[int, int],
                    dilate_frac: float = MAP_MASK_DILATE) -> np.ndarray:
    """
    Mask of the map region in an image, from a map -> image homography.

    Args:
        H_map2img: homography **map px -> image px** (e.g. the Align guide in track px).
        outline_map: (N,2) outer outline of Catalonia in **map** px.
        size: (w, h) of the image.
        dilate_frac: grow the region by this fraction of the projected map's larger side,
            so the silhouette edge and the nearby board (same plane) are included.
    Returns:
        uint8 mask (255 = map region) of shape (h, w).
    """
    w, h = size
    poly = cv2.perspectiveTransform(np.float64(outline_map).reshape(-1, 1, 2), H_map2img).reshape(-1, 2)
    mask = np.zeros((h, w), np.uint8)
    cv2.fillPoly(mask, [np.int32(np.round(poly))], 255)
    x0, y0 = poly.min(0)
    x1, y1 = poly.max(0)
    r = int(max(1, dilate_frac * max(x1 - x0, y1 - y0)))
    return cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1)))


class KeyframeTracker:
    """
    Track the map plane by matching every frame to one keyframe (the frame at *Align*).

    Matching always against the same keyframe means no drift: the error does not accumulate.
    Everything (keyframe, frames, homography) is in **track px** (frames ~TRACK_WIDTH wide).
    Anything on the same plane as the map (the board) helps; the hand and the figurine are
    off-plane and get rejected by RANSAC.
    """

    def __init__(self, n_features: int = 1500):
        """Args: n_features: max ORB keypoints per image."""
        self.orb = cv2.ORB_create(n_features)
        self.matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
        self.kp_key = None
        self.des_key = None
        self.key_size = None  # (w, h) of the keyframe

    def set_keyframe(self, gray: np.ndarray, mask: np.ndarray | None = None) -> int:
        """
        Store the keyframe (grayscale, track px) and its ORB features.

        Args:
            gray: keyframe, grayscale, track px.
            mask: optional uint8 mask (track px, non-zero = use). Restricting features to
                the map and its surroundings keeps people, feet and loose objects out.
        Returns:
            Number of keypoints found (few keypoints = poor texture, tracking will be weak).
        """
        self.kp_key, self.des_key = self.orb.detectAndCompute(gray, mask)
        self.key_size = (gray.shape[1], gray.shape[0])
        return len(self.kp_key)

    def track(self, gray: np.ndarray) -> HomographyResult:
        """
        Homography keyframe -> current frame.

        Args:
            gray: current frame, grayscale, track px.
        Returns:
            HomographyResult whose H maps **keyframe px -> current frame px** (note: not
            camera->map), n_points = RANSAC inliers.
        """
        if self.des_key is None or len(self.kp_key) < 4:
            return HomographyResult(None, reason="no keyframe")
        kp, des = self.orb.detectAndCompute(gray, None)
        if des is None or len(kp) < 4:
            return HomographyResult(None, reason="no keypoints")
        pairs = self.matcher.knnMatch(self.des_key, des, k=2)
        good = [p[0] for p in pairs if len(p) == 2 and p[0].distance < FEATURE_RATIO * p[1].distance]
        if len(good) < TRACK_MIN_INLIERS:
            return HomographyResult(None, len(good), reason=f"{len(good)} matches")
        src = np.float64([self.kp_key[m.queryIdx].pt for m in good])  # keyframe px
        dst = np.float64([kp[m.trainIdx].pt for m in good])            # current px
        # MAGSAC++: more accurate/stable than plain RANSAC when inliers are few (less jitter).
        H, mask = cv2.findHomography(src, dst, cv2.USAC_MAGSAC, TRACK_RANSAC_PX)
        if H is None:
            return HomographyResult(None, len(good), reason="findHomography failed")
        inl = mask.ravel().astype(bool)
        res = HomographyResult(H, int(inl.sum()), rms_reprojection(H, src[inl], dst[inl]), redundant=True)
        if res.n_points < TRACK_MIN_INLIERS:
            res.H, res.reason = None, f"{res.n_points} inliers"
            return res
        # check_homography expects "camera -> reference": here current -> keyframe = H^-1.
        res.reason = check_homography(np.linalg.inv(H), self.key_size, (gray.shape[1], gray.shape[0]))
        if res.reason:
            res.H = None
        return res


# --------------------------------------------------------------------------------------------
# Auto-align (iteration 7, VISION.md §5.0): find the map without the manual Align guide
# --------------------------------------------------------------------------------------------

#: HSV range of the finished map's paint (yellow-green on a black board, 2026-12-12).
#: OpenCV hue = degrees / 2. Black board: low V; white paper: low S; peach paper: hue < 18.
MAP_PAINT_H = (18, 50)
MAP_PAINT_S_MIN = 60
MAP_PAINT_V_MIN = 70
#: The silhouette must cover at least this fraction of the frame (else: no map in view).
SIL_MIN_AREA_FRAC = 0.04
#: Rotation sweep step (degrees) for the silhouette fit's initial guess.
SIL_ROT_STEP = 5
#: ECC Gaussian blur scales (px of the fitting image), coarse to fine.
SIL_ECC_SIGMAS = (12, 6, 3)
#: ECC stop criteria per scale (iterations, correlation increment).
SIL_ECC_ITERS = 100
SIL_ECC_EPS = 1e-5
#: Width (px) of the ECC template = the map frame scaled down (ECC cost ~ template size).
SIL_TEMPLATE_W = 400
#: Minimum IoU between the fitted outline and the silhouette to accept a fit. The map is cut
#: freehand, so even a perfect fit stays < 1: on 8 photos + 175 phone frames of 2026-12-12 it
#: was 0.883-0.909. Other green shapes: triangle 0.77, rectangle 0.75, circle/blob ≤ 0.62.
SIL_MIN_IOU = 0.85
#: Radius of the closing that bridges the black vegueria lines, as a fraction of the image's
#: long side. Measured on session 20261212-091335 (lines freshly inked): 0 -> 32/50 frames,
#: 0.01 -> 32/50, 0.02 -> 33/50; every miss is an arm across the map, not the lines. Kept
#: small: a big closing also fills the coast and lowers the IoU of a hand-occluded map.
SIL_CLOSE_FRAC = 0.01
#: The silhouette fit runs on an image this many px on its long side (speed vs precision).
SIL_FIT_LONG_SIDE = 640


def map_silhouette(bgr: np.ndarray) -> np.ndarray | None:
    """
    Segment the painted map (yellow-green) from the black board and the white table.

    Args:
        bgr: colour image (any frame: camera px).
    Returns:
        uint8 mask (same frame, 255 = map, holes filled) of the largest paint component,
        or None if it is too small to be the map.
    """
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    h, s, v = cv2.split(hsv)
    m = ((h >= MAP_PAINT_H[0]) & (h <= MAP_PAINT_H[1]) & (s >= MAP_PAINT_S_MIN)
         & (v >= MAP_PAINT_V_MIN)).astype(np.uint8) * 255
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    # The vegueria borders are inked in black (since 2026-12-12 09:00): they cut the paint into
    # separate regions. A closing wider than the lines glues them back into one map.
    r = max(1, round(SIL_CLOSE_FRAC * max(m.shape)))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1,) * 2))
    n, lab, st, _ = cv2.connectedComponentsWithStats(m)
    if n < 2:
        return None
    k = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
    if st[k, cv2.CC_STAT_AREA] < SIL_MIN_AREA_FRAC * m.size:
        return None
    # Fill holes (a hand or a figurine on the map, glare) with the outer contour. An arm right
    # across the map splits it; keeping all big pieces was tried and did not help (the fit stays
    # below SIL_MIN_IOU and is rejected either way), so only the largest one is kept.
    comp = (lab == k).astype(np.uint8) * 255
    cs, _ = cv2.findContours(comp, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    out = np.zeros_like(comp)
    cv2.drawContours(out, cs, -1, 255, -1)
    return out


def render_outline(H_map2img: np.ndarray, outline_map: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """Filled mask (uint8, image px, size = (w, h)) of the outline (map px) projected by H_map2img."""
    w, h = size
    p = cv2.perspectiveTransform(np.float64(outline_map).reshape(-1, 1, 2), H_map2img).reshape(-1, 2)
    m = np.zeros((h, w), np.uint8)
    cv2.fillPoly(m, [np.int32(np.round(p))], 255)
    return m


def mask_iou(a: np.ndarray, b: np.ndarray) -> float:
    """Intersection over union of two binary masks (non-zero = in)."""
    a, b = a > 0, b > 0
    return float((a & b).sum() / max(1, (a | b).sum()))


def fit_outline_to_silhouette(sil: np.ndarray, outline_map: np.ndarray,
                              map_size: tuple[int, int]) -> tuple[np.ndarray | None, float]:
    """
    Homography map px -> image px that best overlays Catalonia's outline on the silhouette.

    1. Initial guess: similarity from the mask moments (centroid, scale from area) and the best
       rotation of a sweep (IoU) — the child may look at the map from any side.
    2. Refinement: ECC (cv2.findTransformECC, MOTION_HOMOGRAPHY) between the blurred template
       (outline rendered in map px) and the blurred silhouette, coarse to fine.

    Args:
        sil: silhouette mask, image px (from map_silhouette).
        outline_map: (N,2) outline of Catalonia in **map** px.
        map_size: (w, h) of the map frame.
    Returns:
        (H_map2img or None, IoU of the final fit). None if ECC diverged.
    """
    h, w = sil.shape
    # ECC cost grows with the TEMPLATE size, so the template is the map frame scaled down to
    # SIL_TEMPLATE_W px wide: "tmpl px" = t * map px.
    t = SIL_TEMPLATE_W / map_size[0]
    T = np.diag([t, t, 1.0])                                       # map px -> tmpl px
    tsize = (round(map_size[0] * t), round(map_size[1] * t))
    tm = render_outline(T, outline_map, tsize)                     # template, tmpl px
    Mt, Ms = cv2.moments(tm, True), cv2.moments(sil, True)
    ct = np.array([Mt["m10"], Mt["m01"]]) / Mt["m00"]              # centroid, tmpl px
    cs = np.array([Ms["m10"], Ms["m01"]]) / Ms["m00"]              # centroid, image px
    sc = np.sqrt(Ms["m00"] / Mt["m00"])
    best_iou, W = -1.0, None                                       # W: tmpl px -> image px
    for ang in np.radians(np.arange(0, 360, SIL_ROT_STEP)):
        R = sc * np.array([[np.cos(ang), -np.sin(ang)], [np.sin(ang), np.cos(ang)]])
        Wc = np.eye(3)
        Wc[:2, :2], Wc[:2, 2] = R, cs - R @ ct
        j = mask_iou(render_outline(Wc @ T, outline_map, (w, h)), sil)
        if j > best_iou:
            best_iou, W = j, Wc
    # ECC finds W such that input(W·x) ≈ template(x), x in tmpl px -> W = H_tmpl2img.
    W = W.astype(np.float32)
    crit = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, SIL_ECC_ITERS, SIL_ECC_EPS)
    for sig in SIL_ECC_SIGMAS:
        # Same blur on both sides: sc = image px per tmpl px (from the areas).
        tmpl = cv2.GaussianBlur(tm.astype(np.float32) / 255, (0, 0), max(0.5, sig / sc))
        inp = cv2.GaussianBlur(sil.astype(np.float32) / 255, (0, 0), sig)
        try:
            _, W = cv2.findTransformECC(tmpl, inp, W, cv2.MOTION_HOMOGRAPHY, crit, None, 5)
        except cv2.error:
            return None, best_iou
    H = W.astype(np.float64) @ T                                   # map px -> image px
    return H, mask_iou(render_outline(H, outline_map, (w, h)), sil)


def autoalign_silhouette(bgr: np.ndarray, outline_map: np.ndarray,
                         map_size: tuple[int, int]) -> HomographyResult:
    """
    Find the map in one frame from its silhouette alone (no reference image, no user step).

    Args:
        bgr: camera frame (camera px), any size.
        outline_map: (N,2) outline in **map** px; map_size: (w, h) of the map frame.
    Returns:
        HomographyResult whose H maps **map px -> camera px** (the same convention as the Align
        guide H_map2key, NOT camera->map); n_points = 0, rms_map_px = 1 - IoU, reason on failure.
    """
    h0, w0 = bgr.shape[:2]
    s = min(1.0, SIL_FIT_LONG_SIDE / max(h0, w0))   # fit on a small copy: fit px = s * camera px
    small = cv2.resize(bgr, (round(w0 * s), round(h0 * s)), interpolation=cv2.INTER_AREA) if s < 1 else bgr
    sil = map_silhouette(small)
    if sil is None:
        return HomographyResult(None, reason="no silhouette")
    H, iou = fit_outline_to_silhouette(sil, outline_map, map_size)
    if H is None:
        return HomographyResult(None, rms_map_px=1 - iou, reason="ecc diverged")
    if iou < SIL_MIN_IOU:
        return HomographyResult(None, rms_map_px=1 - iou, reason=f"iou {iou:.2f}")
    H = np.diag([1 / s, 1 / s, 1.0]) @ H        # map px -> camera px
    reason = check_homography(np.linalg.inv(H), map_size, (w0, h0))
    return HomographyResult(None if reason else H, rms_map_px=1 - iou, reason=reason)


# --------------------------------------------------------------------------------------------
# Figurine bases, Option A (VISION.md §6): one saturated colour per figurine, no calibration
# --------------------------------------------------------------------------------------------

#: Base colour presets. The map is painted like a satellite map (greens, browns, ochre) on
#: peach foam, and skin is orange-ish: all of that lives at OpenCV hue < ~80 (hue = degrees/2).
#: The bases use the free half of the wheel. Each figurine has a hue CENTRE; a blob is assigned
#: to the nearest centre (by its median hue) if within its band [lo, hi]. No user calibration:
#: presets are tuned offline from logged sessions with replay_bases.py.
BASE_COLOURS = {
    # figura      centre  lo   hi    paper colour
    "casteller": (93,     80,  104),  # cyan / turquoise   (~186°)
    "llibre":    (115,    104, 128),  # deep / royal blue  (~230°)
    "gegant":    (160,    145, 170),  # magenta / fluorescent pink (~320°); >170 = reddish skin in sun
}
#: Minimum saturation / value of a base pixel (0-255). Satellite-style paint and skin are much
#: less saturated than fluorescent or coloured paper.
BASE_S_MIN = 110
BASE_V_MIN = 50

#: Physical size of the map: the outline's horizontal extent, in cm (user: map ~40 cm wide).
MAP_WIDTH_CM = 40.0
#: Accepted base size as the diameter (cm) of a disc with the blob's area, measured in the MAP
#: plane (so it doesn't depend on camera distance). Bases are 3-4 cm; figurines are fully
#: coloured and <= 5 cm tall, and a tall body seen at an angle "smears" away from the base on
#: the map plane, so the blob can be bigger than the base (and the figurine may hide part of it).
BASE_DIAM_CM = (1.5, 8.0)
#: Shape checks (map plane): blob area / convex hull area (rejects stringy rivers or edges),
#: and the long/short side ratio of its min-area rectangle.
BASE_MIN_SOLIDITY = 0.6
#: ...except the llibre: lying flat, its blue cover has a big beige picture that reaches the
#: edge, so the blue is a "U" (session 20261212-002146: solidity median 0.52 on 292 missed
#: frames, 0.31 at p5). Its minimum is relaxed; BASE_MIN_THICK_CM keeps thin rivers out.
BASE_MIN_SOLIDITY_FIG = {"llibre": 0.3}
#: Minimum thickness (cm, map plane) = diameter of the largest circle inside the blob. Accepted
#: figurines measured >= 2.9 cm (p5), the llibre "U" 2.8 cm (median); a painted river ~0.5 cm.
BASE_MIN_THICK_CM = 1.0
BASE_MAX_ELONGATION = 3.5   # base + smeared body; painted rivers are far longer than this
#: Radius (cm) of the disc sampled in the label mask around the contact point (majority vote).
LOOKUP_RADIUS_CM = 0.6
#: Contact point = the bottom CONTACT_BOTTOM_FRAC of the blob's pixels in the IMAGE (largest y),
#: not its centroid. Figurines are fully coloured and the phone looks at the map obliquely from
#: the child's side (portrait), so the body projects "up" in the image, away from the foot; the
#: centroid then lands centimetres past the foot (session 20261211-234725: it sat on the top of
#: the gegant). The lowest pixels are the ones nearest the camera = the FRONT EDGE of the foot.
CONTACT_BOTTOM_FRAC = 0.10
#: ...so from that front edge (map plane) the contact point moves FOOT_RADIUS_CM towards the
#: blob centroid, never past it: a flat disc ends at its centre, a tall figurine at its foot centre.
FOOT_RADIUS_CM = 1.5


@dataclass
class BaseDetection:
    """
    One detected figurine base.

    Attributes:
        figura: figurine slug (key of BASE_COLOURS).
        vegueria: vegueria slug under the contact point, or None (outside Catalonia).
        pt_img: contact point (bottom of the blob in the image, see CONTACT_BOTTOM_FRAC) in
            **camera** (track) px.
        pt_map: the same contact point in **map** px.
        diam_cm: equivalent diameter of the visible blob, in cm on the map plane.
        hue, sat: median hue (OpenCV units) and saturation of the blob pixels (for tuning).
    """
    figura: str
    vegueria: str | None
    pt_img: np.ndarray
    pt_map: np.ndarray
    diam_cm: float
    hue: float
    sat: float

    def to_json(self) -> dict:
        """JSON-friendly dict (rounded) for the phone reply and the logs."""
        return {"figura": self.figura, "vegueria": self.vegueria,
                "pt": [round(float(v), 1) for v in self.pt_img],
                "pt_map": [round(float(v), 1) for v in self.pt_map],
                "diam_cm": round(self.diam_cm, 2), "hue": round(self.hue, 1), "sat": round(self.sat)}


def classify_hue(hue: float) -> str | None:
    """Figurine whose hue centre is nearest to `hue` (OpenCV units), if `hue` is in its band."""
    best, best_d = None, 1e9
    for fig, (c, lo, hi) in BASE_COLOURS.items():
        if lo <= hue <= hi and abs(hue - c) < best_d:
            best, best_d = fig, abs(hue - c)
    return best


def base_candidate_mask(hsv: np.ndarray) -> np.ndarray:
    """
    uint8 mask (255 = could be a base pixel): saturated, not too dark, hue inside any band.

    Args:
        hsv: HSV image (any frame; the mask is in the same frame).
    """
    m = np.zeros(hsv.shape[:2], np.uint8)
    for _, lo, hi in BASE_COLOURS.values():
        m |= cv2.inRange(hsv, (lo, BASE_S_MIN, BASE_V_MIN), (hi, 255, 255))
    return m


class VegueriaLookup:
    """Label-mask lookup (VISION.md §8): map px -> vegueria slug, by majority in a small disc."""

    def __init__(self, mask: np.ndarray, id2slug: dict[int, str], px_per_cm: float):
        """
        Args:
            mask: uint8 label mask in **map** px (0 = outside, 1..8 = vegueria id).
            id2slug: vegueria id -> slug.
            px_per_cm: map px per cm of the physical map (sets the sampling radius).
        """
        self.mask, self.id2slug, self.px_per_cm = mask, id2slug, px_per_cm
        self.r = max(1, int(round(LOOKUP_RADIUS_CM * px_per_cm)))
        yy, xx = np.mgrid[-self.r:self.r + 1, -self.r:self.r + 1]
        self.disc = xx ** 2 + yy ** 2 <= self.r ** 2

    @staticmethod
    def from_assets(assets_dir) -> "VegueriaLookup":
        """Load assets/vegueries_mask.png + vegueries.json + map_geometry.json (map size in cm)."""
        import json
        from pathlib import Path
        d = Path(assets_dir)
        mask = cv2.imread(str(d / "vegueries_mask.png"), cv2.IMREAD_UNCHANGED)
        id2slug = {int(k): v["slug"] for k, v in json.loads((d / "vegueries.json").read_text()).items()}
        outline = np.float64(json.loads((d / "map_geometry.json").read_text())["outline"])
        return VegueriaLookup(mask, id2slug, map_px_per_cm(outline))

    def __call__(self, pt_map: np.ndarray) -> str | None:
        """Majority vegueria slug around `pt_map` (**map** px); None if mostly outside (label 0)."""
        h, w = self.mask.shape
        x, y = int(round(pt_map[0])), int(round(pt_map[1]))
        if not (0 <= x < w and 0 <= y < h):
            return None
        x0, x1, y0, y1 = max(0, x - self.r), min(w, x + self.r + 1), max(0, y - self.r), min(h, y + self.r + 1)
        win = self.mask[y0:y1, x0:x1]
        disc = self.disc[y0 - (y - self.r):y1 - (y - self.r), x0 - (x - self.r):x1 - (x - self.r)]
        labels = np.bincount(win[disc].ravel(), minlength=256)
        lab = int(labels.argmax())   # label 0 (outside) wins if most of the disc is outside
        return self.id2slug.get(lab) if lab else None


def map_px_per_cm(outline_map: np.ndarray) -> float:
    """Map px per physical cm: the outline's horizontal extent is MAP_WIDTH_CM wide."""
    return float(np.ptp(outline_map[:, 0])) / MAP_WIDTH_CM


def detect_bases(bgr: np.ndarray, H_map2img: np.ndarray, outline_map: np.ndarray,
                 lookup: VegueriaLookup) -> list[BaseDetection]:
    """
    Detect coloured figurine bases in a frame (VISION.md §6).

    Steps: HSV -> candidate mask (saturated, hue in a base band) restricted to the projected
    map region -> clean up -> contours -> each contour projected to the **map** plane to measure
    its real size and shape (independent of camera distance/tilt) -> class from the median hue
    of its pixels -> contact point = bottom of the blob in the image (CONTACT_BOTTOM_FRAC, the
    foot, not the centroid) -> map px -> vegueria (majority in a small disc).

    Args:
        bgr: frame in **camera** (track) px.
        H_map2img: homography **map px -> camera px** for this frame.
        outline_map: (N,2) outline of Catalonia in **map** px.
        lookup: VegueriaLookup (label mask in map px).
    Returns:
        Detections sorted by decreasing size (MVP: one figurine at a time -> use the first).
        Only pieces whose contact point is inside Catalonia are returned (vegueria never None);
        the 4 % search margin only lets a piece straddling the cut-out edge stay one blob.
    """
    h, w = bgr.shape[:2]
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    # The map region plus a small margin (a base can stick out over the cut-out edge).
    roi = map_region_mask(H_map2img, outline_map, (w, h), dilate_frac=0.04)
    m = base_candidate_mask(hsv) & roi
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)))
    contours, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    H_img2map = np.linalg.inv(H_map2img)
    ppc = lookup.px_per_cm                       # map px per physical cm
    out = []
    for c in contours:
        if cv2.contourArea(c) < 12:                 # camera px²: pure noise, skip early
            continue
        # Contour in MAP px: real size and shape on the map plane.
        cm = cv2.perspectiveTransform(c.reshape(-1, 1, 2).astype(np.float64), H_img2map).astype(np.float32)
        area_map = cv2.contourArea(cm)
        diam_cm = 2.0 * np.sqrt(area_map / np.pi) / ppc
        if not (BASE_DIAM_CM[0] <= diam_cm <= BASE_DIAM_CM[1]):
            continue
        hull = cv2.contourArea(cv2.convexHull(cm))
        (_, _), (rw, rh), _ = cv2.minAreaRect(cm)
        if hull <= 0 or max(rw, rh) > BASE_MAX_ELONGATION * max(1e-6, min(rw, rh)):
            continue
        solidity = area_map / hull
        # Thickness (map px -> cm): 2 x the largest distance to the blob's edge, on the contour
        # filled into a small mask in MAP px (1 px border so the edge counts as outside).
        x0, y0, bw, bh = cv2.boundingRect(cm)
        fill = np.zeros((bh + 2, bw + 2), np.uint8)
        cv2.drawContours(fill, [np.int32(np.round(cm - [x0 - 1, y0 - 1]))], -1, 255, -1)
        if 2.0 * cv2.distanceTransform(fill, cv2.DIST_L2, 5).max() / ppc < BASE_MIN_THICK_CM:
            continue
        # Class from the median hue of the blob's own candidate pixels (camera px).
        blob = np.zeros((h, w), np.uint8)
        cv2.drawContours(blob, [c], -1, 255, -1)
        sel = (blob > 0) & (m > 0)
        px = hsv[sel]
        if len(px) == 0:
            continue
        hue, sat = float(np.median(px[:, 0])), float(np.median(px[:, 1]))
        fig = classify_hue(hue)
        if fig is None or solidity < BASE_MIN_SOLIDITY_FIG.get(fig, BASE_MIN_SOLIDITY):
            continue
        # Contact point. 1) Front edge of the foot (camera px): median of the lowest
        # CONTACT_BOTTOM_FRAC of the blob's pixels (largest image y = nearest the camera).
        ys, xs = np.nonzero(sel)
        low = ys >= np.percentile(ys, 100.0 * (1.0 - CONTACT_BOTTOM_FRAC))
        front_map = cam_to_map(H_img2map, np.float64([np.median(xs[low]), np.median(ys[low])]))
        # 2) Blob centroid, map px. 3) Step FOOT_RADIUS_CM from the front edge towards it (map
        # px), capped at the centroid itself.
        cen_map = cam_to_map(H_img2map, np.float64([xs.mean(), ys.mean()]))
        v = cen_map - front_map
        dist = float(np.linalg.norm(v))
        step = min(dist, FOOT_RADIUS_CM * ppc)
        pt_map = front_map + (v / dist * step if dist > 1e-9 else 0.0)
        # The same point back in camera px (overlay / phone ring): map px -> camera px.
        pt_img = cv2.perspectiveTransform(pt_map.reshape(1, 1, 2), H_map2img).reshape(2)
        veg = lookup(pt_map)
        if veg is None:
            # Inside the map = contact point inside Catalonia. A piece lying next to the map
            # (on the board, in the search margin) is ignored: no name, no popup, no event.
            continue
        out.append(BaseDetection(fig, veg, pt_img, pt_map, float(diam_cm), hue, sat))
    return sorted(out, key=lambda d: -d.diam_cm)


def figures_on_map(bases: list[BaseDetection]) -> int:
    """Number of DISTINCT figurines among detections: there is one figurine per colour, so two
    fragments of one figurine (split by a hand or a shadow) never count as two."""
    return len({b.figura for b in bases})


#: How long (s) the last good homography is reused for base detection when tracking fails
#: (VISION.md §5.3). Short drops happen exactly while a hand is placing a figurine.
HOLD_H_S = 1.0
#: ...but only if the camera barely moved since that good frame: global shift measured by
#: phase correlation on a HOLD_SMALL_W-px-wide grey copy, at most HOLD_MAX_SHIFT_FRAC of the
#: width, with a correlation peak of at least HOLD_MIN_RESPONSE.
HOLD_SMALL_W = 160
HOLD_MAX_SHIFT_FRAC = 0.03
HOLD_MIN_RESPONSE = 0.05


class HeldHomography:
    """
    Reuse the last good homography (**map px -> track px**) for up to HOLD_H_S seconds, if the
    camera has not moved (much) since then.

    Why: on the 2026-12-11 paper-bases sessions only 40 % of frames tracked (blank test sheet,
    hand over the features). Lowering the inlier threshold was measured to give wrong H (median
    13-175 px off). Reusing the old H blindly was also wrong when the phone moved: the replay
    showed a piece assigned to the wrong vegueria and a spare piece beside the map pulled in.
    So the old H is reused only after a cheap motion check (phase correlation of a small grey
    copy against the last good frame), and compensated by the measured translation.
    """

    def __init__(self, hold_s: float = HOLD_H_S):
        """Args: hold_s: maximum age (s) of a reused homography (0 = never reuse)."""
        self.hold_s = hold_s
        self.H, self.t, self.small, self.scale = None, -1e9, None, 1.0

    def _small(self, gray: np.ndarray) -> np.ndarray:
        """Downscaled float32 grey copy for phase correlation; sets self.scale (small px / track px)."""
        self.scale = HOLD_SMALL_W / gray.shape[1]
        sm = cv2.resize(gray, (HOLD_SMALL_W, int(round(gray.shape[0] * self.scale))), interpolation=cv2.INTER_AREA)
        return np.float32(sm)

    def update(self, H: np.ndarray | None, t: float, gray: np.ndarray | None = None
               ) -> tuple[np.ndarray | None, bool]:
        """
        Feed this frame's homography (None if tracking failed) and its grey image (track px).

        Returns:
            (H to use or None, held) — held=True when it is the older homography, shifted by
            the measured camera translation.
        """
        if H is not None:
            self.H, self.t = H, t
            self.small = self._small(gray) if gray is not None else None
            return H, False
        if self.H is None or t - self.t > self.hold_s or gray is None or self.small is None:
            return None, False
        cur = self._small(gray)
        if cur.shape != self.small.shape:
            return None, False
        win = cv2.createHanningWindow(cur.shape[::-1], cv2.CV_32F)
        (dx, dy), resp = cv2.phaseCorrelate(self.small, cur, win)   # small px: cur ≈ last shifted by (dx, dy)
        if resp < HOLD_MIN_RESPONSE or np.hypot(dx, dy) > HOLD_MAX_SHIFT_FRAC * HOLD_SMALL_W:
            return None, False
        T = np.float64([[1, 0, dx / self.scale], [0, 1, dy / self.scale], [0, 0, 1]])  # track px
        return T @ self.H, True


#: Base observations fed to Stability at most this often (s): the phone sends ~30 frames/s, but
#: the stability counts (N, M, K) are designed for 10 observations/s (VISION.md §9).
OBS_PERIOD_S = 0.1


# --------------------------------------------------------------------------------------------
# Temporal stability -> events (VISION.md §9, §11)
# --------------------------------------------------------------------------------------------

#: Stability parameters, in processed observations (the phone sends ≤ 10 obs/s).
STABILITY = {
    "N": 8,     # consecutive identical observations to confirm a placement (~0.8 s)
    "M": 8,     # hysteresis: consecutive observations of ANOTHER vegueria to switch
    "K": 10,    # consecutive empty observations (no finger / outside) to emit "removed" (~1 s)
    "T": 3.0,   # cooldown, seconds: after "removed" of v, a new "placed" of v waits until T
}


class Stability:
    """
    Turn per-frame observations into placed/removed events.

    An observation is a **key** = (figura, vegueria slug), or None (nothing seen). Changing the
    figurine on the same vegueria is a change of key, like moving to another vegueria.

    Rules (VISION.md §9):
      * placed:   the same key in N consecutive observations;
      * switch:   while confirmed, another key needs M consecutive observations
                  -> "removed" (old) then "placed" (new);
      * removed:  K consecutive empty observations;
      * cooldown: after "removed" of a key, "placed" of that key is held back until T seconds
                  passed (stops rapid on/off re-triggering of the narration).
    Event dicts follow the contract in VISION.md §11.
    """

    def __init__(self, params: dict | None = None, figura: str | None = None):
        """
        Args:
            params: overrides for STABILITY (keys N, M, K, T).
            figura: default figurine when update() gets none (finger mode without a choice).
        """
        self.p = {**STABILITY, **(params or {})}
        self.figura = figura
        self.confirmed = None          # confirmed key (figura, vegueria), or None
        self.cand, self.cand_n = None, 0
        self.absent = 0
        self.window = []               # last N observations (keys), for confianza
        self.removed_at = {}           # key -> time of its last "removed"

    def _event(self, kind: str, key: tuple, frame_id: int, t: float) -> dict:
        """Build a contract event (VISION.md §11) for key = (figura, vegueria)."""
        ev = {"type": kind, "figura": key[0], "vegueria": key[1], "frame_id": frame_id, "ts": round(t, 3)}
        if kind == "placed":
            ev["confianza"] = round(self.window.count(key) / max(1, len(self.window)), 2)
        return ev

    def _remove(self, frame_id, t) -> dict:
        """Emit "removed" for the confirmed vegueria and clear it."""
        ev = self._event("removed", self.confirmed, frame_id, t)
        self.removed_at[self.confirmed] = t
        self.confirmed = None
        return ev

    def update(self, veg: str | None, t: float, frame_id: int = 0, figura: str | None = None) -> list[dict]:
        """
        Feed one observation.

        Args:
            veg: vegueria slug under the base / fingertip, or None (nothing / outside Catalonia).
            t: time in seconds.
            frame_id: id of the frame the observation comes from (logged in events).
            figura: figurine of this observation (None -> the constructor's default).
        Returns:
            Events emitted by this observation (usually none).
        """
        N, M, K, T = (self.p[k] for k in "NMKT")
        # From here on "veg" is the full key (figura, vegueria), or None.
        veg = (figura if figura is not None else self.figura, veg) if veg is not None else None
        self.window = (self.window + [veg])[-N:]
        out = []
        if veg is None:
            self.absent += 1
            self.cand, self.cand_n = None, 0
            if self.confirmed is not None and self.absent >= K:
                out.append(self._remove(frame_id, t))
            return out
        self.absent = 0
        if veg == self.confirmed:
            self.cand, self.cand_n = None, 0
            return out
        # A vegueria different from the confirmed one (or none confirmed yet).
        self.cand_n = self.cand_n + 1 if veg == self.cand else 1
        self.cand = veg
        needed = N if self.confirmed is None else M
        cooling = t - self.removed_at.get(veg, -1e9) < T
        if self.cand_n >= needed and not cooling:
            if self.confirmed is not None:
                out.append(self._remove(frame_id, t))
            self.confirmed = veg
            self.cand, self.cand_n = None, 0
            out.append(self._event("placed", veg, frame_id, t))
        return out

    def flush(self, frame_id: int, t: float) -> list[dict]:
        """End of session (phone disconnected): remove whatever is confirmed."""
        return [self._remove(frame_id, t)] if self.confirmed is not None else []
