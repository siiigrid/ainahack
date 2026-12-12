"""
Pokemon Black/White style idle animations for the ruc mascot sprites.

The Gen-5 Pokemon sprites never redraw the character: they take ONE static image
and push its pixels around with a few cheap, smooth deformations (squash and
stretch, a head bob, a little sway). That reads as "alive" and stays perfectly
on-model, which is exactly what we need for a hackathon: no extra art.

This script does the same to each mascot PNG and writes an animated GIF (plus an
animated WebP, which keeps real alpha and is much smaller).

THREE STATES, one per art variant. The file name decides which:

    <pose>.png          -> "talk"    the ruc is speaking: jaw works on a
                                     syllable rhythm, lively squash, head bob.
    <pose>_bored.png    -> "bored"   heavy sigh: slow asymmetric breath (quick
                                     in, long release), a droopy lean, no mouth.
    <pose>_asleep.png   -> "asleep"  deep slow breathing, barely any bob, and
                                     the painted "Zzz" floats up and fades.

Deformations, all composed into ONE inverse warp per frame (destination pixel ->
source pixel), so the pixel art is only resampled once:

  1. Breathe squash ........... whole sprite scales vertically about the feet,
                                counter-scaling horizontally (volume looks
                                preserved), driven by the state's breath curve.
  2. Head bob + sway .......... extra vertical/horizontal offset weighted by
                                height, so the head moves and the feet do not.
  3. Head tilt ................ small rotation about the chest, same weighting:
                                the cheapest way to give a pose body language
                                (a nod, a proud lean, a bored droop).
  4. Mouth band stretch ....... localised vertical stretch at the muzzle, opening
                                and closing on the syllable pattern. Talk only:
                                a bored or sleeping ruc keeps its mouth shut.

On top of the warp, the "asleep" state lifts the blue "Zzz" out of the picture
into its own layer and drifts it upwards while fading it in and out, so the
sleep reads instantly even though the body barely moves.

Each pose also has its own pace and energy (see POSE), so the seven mascots do
not breathe in unison: the elders are slow and small, the young ones quicker.

Coordinate frames used here (only two, both in pixels of the SOURCE image):
  * image pixels  -- (x, y), origin top-left, the raw 1024x1024 PNG.
  * sprite box    -- the alpha bounding box of the character inside that image;
                     all weights are expressed relative to it (v = 0 at the top
                     of the head, v = 1 at the feet).

Everything is deterministic: the rhythms are fixed tables, no RNG. There is
nothing random in this file, so no seed is needed.

Usage:
    python3 mascot/mascot_anim.py                        # every mascot PNG
    python3 mascot/mascot_anim.py mascot/inicial_bored.png
    python3 mascot/mascot_anim.py --size 384
"""

from __future__ import annotations

import argparse
import json
import pathlib
import time

import numpy as np
from PIL import Image

# --------------------------------------------------------------------------
# A profile is built in three layers:
#
#     DEFAULT  <-  STATE[state]  <-  per-pose pace/energy  <-  POSE[pose]
#
# STATE sets the mood (how fast it breathes, how it leans, whether the mouth
# moves at all). POSE sets who is doing it: where that character's mouth is, how
# big its head is in frame, and how energetic/quick it is compared with the
# others. That keeps "bored" recognisably bored on all seven while still giving
# every sprite its own movement.
#
# Fields:
#   pattern  per-frame mouth openness in [0, 1]; its length is the number of
#            frames in the loop. Keep it irregular for speech (long vowel, short
#            vowel, tiny pause): a regular sine looks like chewing. For the
#            silent states it is all zeros and only sets the frame count.
#   fps      playback speed; with len(pattern) it sets the loop length.
#   curve    shape of the breath: "sine" (even), "sigh" (quick in, long slow
#            release) or "deep" (slow through the middle, a held breath).
#   squash   max vertical scale change of the whole sprite, about the feet.
#   counter  how much of that squash is given back as horizontal stretch.
#   bob      head vertical bob, as a fraction of sprite height.
#   sway     head horizontal sway, as a fraction of sprite width.
#   tilt     head rotation in degrees, about a pivot in the chest.
#   droop    constant downward head offset (fraction of height): the slumped
#            posture of a bored or sleeping animal, applied on every frame.
#   falloff  >1 concentrates bob/sway/tilt in the head; the feet never move.
#   phase    whole number of breath cycles per loop, so the GIF loops cleanly.
#   zzz      drift the detected "Zzz" marks upwards (fraction of height) and
#            fade them in and out; 0 disables the whole extra layer.
# --------------------------------------------------------------------------

DEFAULT = {
    "pattern": [0.0] * 16,
    "fps": 12,
    "curve": "sine",
    "squash": 0.040,
    "counter": 0.55,
    "bob": 0.028,
    "sway": 0.012,
    "tilt": 0.0,
    "droop": 0.0,
    "falloff": 1.7,
    "phase": 1,
    "zzz": 0.0,
    "mouth_v": 0.46,
    "head": 1.00,
}

# --- the three moods -------------------------------------------------------

STATES = {
    # Speaking. The per-pose rhythms live in POSE[...]["pattern"], because the
    # way a character talks IS its personality; this is only the fallback.
    "talk": {
        "pattern": [0.00, 0.55, 1.00, 0.75, 0.25, 0.05,
                    0.70, 1.00, 0.85, 0.35, 0.00,
                    0.45, 0.80, 0.30],
        "fps": 14, "curve": "sine", "squash": 0.045, "bob": 0.030,
        "sway": 0.012, "tilt": 2.0, "phase": 1,
    },

    # Bored: one long suffering sigh per loop. Quick intake, slow collapse, and
    # a lean that never quite recovers. No mouth movement at all.
    "bored": {
        "pattern": [0.0] * 18,
        "fps": 9, "curve": "sigh", "squash": 0.026, "counter": 0.70,
        "bob": 0.012, "sway": 0.016, "tilt": 1.7, "droop": 0.008,
        "falloff": 1.5, "phase": 1,
    },

    # Asleep: slow deep breathing, almost no bob, no lean. The movement the eye
    # actually catches is the Zzz floating away.
    "asleep": {
        "pattern": [0.0] * 22,
        "fps": 8, "curve": "deep", "squash": 0.032, "counter": 0.45,
        "bob": 0.007, "sway": 0.003, "tilt": 0.5, "droop": 0.010,
        "falloff": 1.9, "phase": 1, "zzz": 0.085,
    },
}

# --- the seven characters --------------------------------------------------
#
#   pace    multiplies fps: >1 quicker, <1 slower.
#   energy  multiplies squash / bob / sway / tilt: how much it moves.
#   mouth_v where the mouth sits in the sprite box (0 = top of head, 1 = feet).
#   head    how big the head is relative to the whole sprite, compared with the
#           close-framed poses. Scales the mouth band's width and the jaw drop,
#           so a pose framed wide gets a small jaw movement rather than a wobble
#           that swallows the muzzle.
#   pattern its talking rhythm (talk state only).
#
# mouth_v and head are measured by eye against the TALKING art and only matter
# in the talk state; the bored and asleep variants keep their mouths shut, so
# their different framing needs no re-measuring. The three "savi" poses are
# framed much wider than the "normal" ones (full body with props), hence a lower
# mouth and a smaller head factor.

POSE = {
    # Sitting, waving, closed smile. Soft and bouncy, like humming a tune.
    "inicial": {
        "pace": 0.95, "energy": 1.10, "mouth_v": 0.53, "head": 1.00,
        "pattern": [0.00, 0.35, 0.75, 0.95, 0.60, 0.20, 0.00, 0.05,
                    0.50, 0.85, 1.00, 0.70, 0.30, 0.10, 0.00, 0.15],
        "talk": {"fps": 13, "squash": 0.050, "bob": 0.038, "sway": 0.006,
                 "tilt": 1.2, "phase": 2},
    },

    # Arm in the air, mouth already open: the excited one. Fast chatter, big
    # squash, a clear lean into the shout.
    "casteller_normal": {
        "pace": 1.15, "energy": 1.20, "mouth_v": 0.42, "head": 1.00,
        "pattern": [0.10, 0.80, 1.00, 0.55, 0.95, 1.00, 0.45, 0.00,
                    0.65, 1.00, 0.70, 0.20],
        "talk": {"fps": 16, "squash": 0.060, "counter": 0.65, "bob": 0.034,
                 "sway": 0.020, "tilt": 3.0, "falloff": 1.5, "phase": 2},
    },

    # The elder with the banner: slow, measured, explaining something.
    "casteller_savi": {
        "pace": 0.85, "energy": 0.80, "mouth_v": 0.455, "head": 0.68,
        "pattern": [0.00, 0.30, 0.65, 0.80, 0.55, 0.15, 0.00, 0.00,
                    0.40, 0.70, 0.85, 0.50, 0.10, 0.00,
                    0.35, 0.60, 0.25, 0.00],
        "talk": {"fps": 11, "squash": 0.030, "bob": 0.022, "sway": 0.009,
                 "tilt": 1.8, "falloff": 2.0},
    },

    # Flag in hand, proud: a wide side-to-side sway, like marching in place.
    "gegant_normal": {
        "pace": 1.05, "energy": 1.10, "mouth_v": 0.42, "head": 1.00,
        "pattern": [0.00, 0.60, 1.00, 0.80, 0.30, 0.70, 1.00, 0.50,
                    0.00, 0.40, 0.75, 0.25],
        "talk": {"fps": 13, "squash": 0.038, "bob": 0.020, "sway": 0.028,
                 "tilt": 2.4, "falloff": 1.4},
    },

    # Crowned: regal. Slow heavy rock, the head barely bobbing -- a king does
    # not bounce.
    "gegant_savi": {
        "pace": 0.80, "energy": 0.85, "mouth_v": 0.525, "head": 0.62,
        "pattern": [0.00, 0.45, 0.85, 1.00, 0.90, 0.55, 0.20, 0.00,
                    0.00, 0.50, 0.80, 0.95, 0.60, 0.25, 0.00, 0.00],
        "talk": {"fps": 10, "squash": 0.028, "counter": 0.70, "bob": 0.014,
                 "sway": 0.026, "tilt": 2.8, "falloff": 1.3},
    },

    # Book and glasses: the curious one. Quick nervous little nods.
    "llegendes_normal": {
        "pace": 1.10, "energy": 0.95, "mouth_v": 0.42, "head": 1.00,
        "pattern": [0.00, 0.70, 0.35, 0.85, 0.40, 0.00, 0.60, 0.90,
                    0.30, 0.00, 0.55, 0.75],
        "talk": {"fps": 15, "squash": 0.034, "bob": 0.040, "sway": 0.008,
                 "tilt": 2.0, "falloff": 2.2, "phase": 2},
    },

    # The old storyteller with the scroll: mysterious, very slow, long pauses.
    "llegendes_savi": {
        "pace": 0.75, "energy": 0.75, "mouth_v": 0.52, "head": 0.62,
        "pattern": [0.00, 0.00, 0.40, 0.75, 0.90, 0.60, 0.25, 0.00,
                    0.00, 0.00, 0.45, 0.80, 0.65, 0.30, 0.00, 0.00,
                    0.35, 0.55],
        "talk": {"fps": 10, "squash": 0.026, "bob": 0.018, "sway": 0.018,
                 "tilt": 2.2, "falloff": 1.8},
    },
}

# Shared mouth-band shape, multiplied by the pose's "head" factor.
MOUTH_SIGMA = 0.085  # vertical extent of the mouth band (fraction of height)
MOUTH_OPEN = 0.055   # how far the chin is pushed down (fraction of height)
MOUTH_PINCH = 0.045  # how much the cheeks squeeze in while the mouth is open

# Which amplitudes the pose's "energy" multiplier scales.
ENERGY_KEYS = ("squash", "bob", "sway", "tilt")


def split_name(stem: str) -> tuple[str, str]:
    """
    Split a file stem into (pose, state).

    "inicial"         -> ("inicial", "talk")
    "inicial_bored"   -> ("inicial", "bored")
    "gegant_savi_asleep" -> ("gegant_savi", "asleep")
    """
    for state in ("bored", "asleep"):
        if stem.endswith("_" + state):
            return stem[: -len(state) - 1], state
    return stem, "talk"


def profile_for(stem: str) -> dict:
    """
    Build the motion profile for one PNG: mood first, then the character.

    The talk state takes its rhythm and amplitudes from the pose's own "talk"
    block; the silent states take the mood's amplitudes scaled by the pose's
    energy and pace, so every character still moves in its own way.
    """
    pose_name, state = split_name(stem)
    pose = POSE.get(pose_name, {})
    prof = {**DEFAULT, **STATES[state]}

    prof["mouth_v"] = pose.get("mouth_v", prof["mouth_v"])
    prof["head"] = pose.get("head", prof["head"])

    if state == "talk":
        # The talking performance is authored per pose, so take it verbatim.
        prof.update(pose.get("talk", {}))
        if "pattern" in pose:
            prof["pattern"] = pose["pattern"]
    else:
        # Silent mood: same choreography for everyone, scaled to the character.
        energy = pose.get("energy", 1.0)
        pace = pose.get("pace", 1.0)
        for k in ENERGY_KEYS:
            prof[k] *= energy
        prof["droop"] *= energy
        prof["fps"] = max(5, int(round(prof["fps"] * pace)))

    prof["state"] = state
    prof["pose"] = pose_name
    return prof


def breath(curve: str, phase: np.ndarray | float) -> float:
    """
    The breathing signal in [-1, 1] at `phase` radians. Loops with period 2*pi.

    "sine"  even in and out      -- awake and talking.
    "sigh"  quick in, long out   -- bored: the collapse takes three times as
                                    long as the intake, which is what makes it
                                    read as a sigh rather than a breath.
    "deep"  slow through the middle, lingering at the extremes -- asleep.
    """
    t = (phase / (2 * np.pi)) % 1.0           # 0..1 through the cycle
    if curve == "sigh":
        rise = 0.28
        if t < rise:
            u = t / rise                      # quick intake
        else:
            u = 1.0 - (t - rise) / (1.0 - rise)   # long slow release
        return float(-np.cos(np.pi * u) * 0.5 + 0.5) * 2.0 - 1.0
    if curve == "deep":
        s = np.sin(2 * np.pi * t)
        return float(np.sign(s) * abs(s) ** 0.62)   # flatter peaks, longer hold
    return float(np.sin(2 * np.pi * t))


def load_rgba(path: pathlib.Path) -> np.ndarray:
    """Load a PNG as float32 RGBA in [0, 255], shape (H, W, 4)."""
    return np.asarray(Image.open(path).convert("RGBA"), dtype=np.float32)


def sprite_box(rgba: np.ndarray, thresh: float = 24.0) -> tuple[int, int, int, int]:
    """
    Alpha bounding box of the character: (x0, y0, x1, y1), inclusive.

    The source PNGs are cut-outs: outside the character alpha is 0 but the RGB
    channels still hold leftover background texture, so we must go by alpha.
    """
    alpha = rgba[:, :, 3]
    ys, xs = np.nonzero(alpha > thresh)
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


def blur3(a: np.ndarray, times: int = 2) -> np.ndarray:
    """Cheap 3x3 box blur, repeated. Used only to feather the Zzz mask."""
    for _ in range(times):
        p = np.pad(a, 1, mode="edge")
        a = (
            p[:-2, :-2] + p[:-2, 1:-1] + p[:-2, 2:]
            + p[1:-1, :-2] + p[1:-1, 1:-1] + p[1:-1, 2:]
            + p[2:, :-2] + p[2:, 1:-1] + p[2:, 2:]
        ) / 9.0
    return a


def zzz_mask(rgba: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray | None:
    """
    Soft mask (H, W) in [0, 1] of the painted "Zzz" sleep marks, or None.

    The marks are the only strongly blue thing floating in the top quarter of
    the picture, so blue-dominance plus a height limit isolates them: the limit
    is what keeps blue-grey headphones and props out. If a sprite has no blue
    Zzz (one of them does not), too few pixels match and we return None, and the
    extra layer is simply skipped.
    """
    r, g, b, a = (rgba[:, :, i] for i in range(4))
    x0, y0, x1, y1 = box
    v = (np.arange(rgba.shape[0], dtype=np.float32)[:, None] - y0) / float(y1 - y0)

    hard = (a > 40) & ((b - r) > 25) & (b > 120) & (v < 0.26)
    if hard.sum() < 200:          # no Zzz painted on this sprite
        return None
    # Feather so the antialiased edge of each letter travels with it.
    return np.clip(blur3(hard.astype(np.float32)) * 1.6, 0.0, 1.0)


def sample_bilinear(src: np.ndarray, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """
    Bilinear sample `src` (H, W, C) at float coordinates (xs, ys), both (H, W).

    Out-of-range coordinates come back as zeros (fully transparent), which is
    what we want at the edges of the warp. Coordinates are in image pixels.
    """
    h, w, _ = src.shape
    x0 = np.floor(xs).astype(np.int32)
    y0 = np.floor(ys).astype(np.int32)
    fx = (xs - x0)[..., None]
    fy = (ys - y0)[..., None]

    # Validity mask before clipping, so samples that fell outside stay empty.
    valid = (x0 >= 0) & (x0 < w - 1) & (y0 >= 0) & (y0 < h - 1)
    x0 = np.clip(x0, 0, w - 2)
    y0 = np.clip(y0, 0, h - 2)

    p00 = src[y0, x0]
    p10 = src[y0, x0 + 1]
    p01 = src[y0 + 1, x0]
    p11 = src[y0 + 1, x0 + 1]
    top = p00 * (1 - fx) + p10 * fx
    bot = p01 * (1 - fx) + p11 * fx
    out = top * (1 - fy) + bot * fy
    return out * valid[..., None]


def premultiply(rgba: np.ndarray) -> np.ndarray:
    """
    RGB premultiplied by alpha.

    Everything is sampled premultiplied: the RGB outside the sprite is leftover
    background texture, and sampling it straight would drag a dark halo along
    the silhouette.
    """
    out = rgba.copy()
    out[:, :, :3] *= rgba[:, :, 3:4] / 255.0
    return out


def unpremultiply(rgba: np.ndarray) -> np.ndarray:
    """Undo premultiply(), leaving fully transparent pixels black."""
    a = rgba[:, :, 3:4]
    out = rgba.copy()
    out[:, :, :3] = np.where(a > 0.5, rgba[:, :, :3] * 255.0 / np.maximum(a, 1e-6), 0.0)
    return np.clip(out, 0, 255)


def warp_frame(
    premul: np.ndarray,
    box: tuple[int, int, int, int],
    prof: dict,
    phase: float,
    openness: float,
) -> np.ndarray:
    """
    Deform one frame of the body layer. `premul` is premultiplied RGBA.

    `phase` is the position in the breath cycle in radians; `openness` is the
    mouth opening in [0, 1] for this frame. Returns premultiplied RGBA.

    We build the INVERSE map: for every destination pixel we work out which
    source pixel it should show, undoing the deformations in reverse order
    (mouth, then tilt, then bob/sway/droop, then the squash about the feet).
    """
    h, w, _ = premul.shape
    x0, y0, x1, y1 = box
    box_h = float(y1 - y0)
    box_w = float(x1 - x0)
    cx = 0.5 * (x0 + x1)          # sprite centre line, the squash pivot in x
    feet = float(y1)              # the sprite is anchored at the feet in y

    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)

    # v: 0 at the top of the head, 1 at the feet. Used by every weight below.
    v = (yy - y0) / box_h

    head = prof["head"]
    drive = breath(prof["curve"], phase)              # vertical breathing
    swing = breath(prof["curve"], phase * 0.5)        # slower side-to-side

    # --- 4. undo the mouth band -------------------------------------------
    # A gaussian band around the muzzle. Everything from the muzzle downwards is
    # pushed down (the jaw drops), fading out before the chest, and the cheeks
    # squeeze in at the same time. Pushing only downwards (rather than
    # symmetrically) is what makes it read as a jaw and not a wobble.
    if openness > 0:
        sigma = MOUTH_SIGMA * head
        band = np.exp(-0.5 * ((v - prof["mouth_v"]) / sigma) ** 2)
        below = np.clip((v - prof["mouth_v"]) / sigma, 0.0, 1.5) / 1.5
        ys_m = yy - MOUTH_OPEN * head * box_h * openness * band * below
        xs_m = cx + (xx - cx) / (1.0 - MOUTH_PINCH * openness * band)
    else:
        ys_m, xs_m = yy, xx

    # --- 3. undo the head tilt ---------------------------------------------
    # Rotation about a pivot in the chest, weighted so the legs do not swing.
    # The weight is 1 at the top of the head and 0 at the feet, so the ground
    # contact never slides -- the single most important thing for it to read as
    # a solid character rather than a floating sticker.
    w_head = np.clip(1.0 - v, 0.0, 1.0) ** prof["falloff"]
    if prof["tilt"]:
        pivot_y = y0 + 0.62 * box_h          # roughly chest height
        ang = np.deg2rad(prof["tilt"]) * swing * w_head
        ca, sa = np.cos(-ang), np.sin(-ang)  # negative: we are inverting it
        dx, dy = xs_m - cx, ys_m - pivot_y
        xs_t = cx + ca * dx - sa * dy
        ys_t = pivot_y + sa * dx + ca * dy
    else:
        xs_t, ys_t = xs_m, ys_m

    # --- 2. undo the head bob, sway and the constant droop ------------------
    ys_b = ys_t + (prof["bob"] * drive - prof["droop"]) * box_h * w_head
    xs_b = xs_t - prof["sway"] * box_w * swing * w_head

    # --- 1. undo the global squash / stretch -------------------------------
    sy = 1.0 + prof["squash"] * drive
    sx = 1.0 - prof["squash"] * prof["counter"] * drive
    ys_s = feet + (ys_b - feet) / sy
    xs_s = cx + (xs_b - cx) / sx

    return sample_bilinear(premul, xs_s, ys_s)


def warp_zzz(premul_z: np.ndarray, box, rise: float, t: float) -> np.ndarray:
    """
    Float the sleep marks: lift them by `rise` (fraction of sprite height) over
    the loop while fading in and out. `t` is the position in the loop in [0, 1).

    Alpha follows sin(pi*t), i.e. zero at both ends of the loop, so the marks
    appear and vanish instead of popping when the GIF wraps around. They also
    grow very slightly as they rise, which sells the drift.
    """
    h, w, _ = premul_z.shape
    x0, y0, x1, y1 = box
    box_h = float(y1 - y0)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)

    lift = rise * box_h * t
    grow = 1.0 + 0.10 * t
    anchor_y = y0 + 0.1 * box_h
    ys = anchor_y + (yy + lift - anchor_y) / grow
    xs = 0.5 * (x0 + x1) + (xx - 0.5 * (x0 + x1)) / grow

    out = sample_bilinear(premul_z, xs, ys)
    return out * float(np.sin(np.pi * t))


def fit_to_canvas(
    prof: dict, box: tuple[int, int, int, int], shape, zz_top=None, margin=4
) -> dict:
    """
    Shrink a profile's amplitudes if its motion would push anything off the
    canvas, and return the (possibly) adjusted copy.

    The PNGs have different amounts of empty space around the character, so a
    profile that looks right on one pose can clip the ears on another. Rather
    than hand-tuning per pose (and re-tuning whenever the art is redrawn), we
    work out the worst-case excursion and scale the amplitudes down to fit.

    The body and the floating Zzz are measured separately: the marks usually sit
    lower than the ear tips, so they have more room to rise than the body has to
    stretch, and clamping them together would waste most of the drift -- which
    is the only real movement in the sleep animations. `zz_top` is the topmost
    row of the Zzz layer, or None when there is none.
    """
    h, w = shape[:2]
    x0, y0, x1, y1 = box
    box_h, box_w = float(y1 - y0), float(x1 - x0)
    out = dict(prof)
    factors = {}

    # Body, worst case at the top of the head (weight 1): the squash lifts it by
    # squash * box_h, the bob by bob * box_h, and the tilt swings it sideways by
    # about tilt * 0.62 * box_h.
    up = (prof["squash"] + prof["bob"]) * box_h
    side = prof["sway"] * box_w + np.deg2rad(prof["tilt"]) * 0.62 * box_h
    # Horizontal squash moves the silhouette edge out from the centre line too.
    side += prof["squash"] * prof["counter"] * 0.5 * box_w

    body = min(
        1.0,
        (y0 - margin) / up if up > 0 else np.inf,                 # top
        (x0 - margin) / side if side > 0 else np.inf,             # left
        (w - 1 - x1 - margin) / side if side > 0 else np.inf,     # right
    )
    if body < 0.999:
        for k in ("squash", "bob", "sway", "tilt"):
            out[k] = prof[k] * body
        factors["body"] = round(float(body), 3)

    # Zzz layer: it only ever moves up, so the top of the marks is all we check.
    if prof["zzz"] > 0 and zz_top is not None:
        rise = prof["zzz"] * box_h
        z = min(1.0, (zz_top - margin) / rise if rise > 0 else np.inf)
        if z < 0.999:
            out["zzz"] = prof["zzz"] * z
            factors["zzz"] = round(float(z), 3)

    if factors:
        out["fit_factor"] = factors
    return out


def to_pil(frame: np.ndarray, size: int) -> Image.Image:
    """Convert a float RGBA frame to a PIL image at the output size."""
    img = Image.fromarray(frame.astype(np.uint8), "RGBA")
    if size and size != img.width:
        img = img.resize((size, size), Image.LANCZOS)
    return img


def quantize_for_gif(frames: list[Image.Image]) -> list[Image.Image]:
    """
    Turn RGBA frames into paletted frames with one transparent index.

    GIF alpha is 1-bit, so we hard-threshold it at alpha > 128 and let the
    semi-transparent outline go away. The WebP output keeps the real soft alpha
    and should be preferred in the app.
    """
    out = []
    for img in frames:
        alpha = img.getchannel("A")
        mask = alpha.point(lambda a: 255 if a > 128 else 0)
        # 255 colours + index 255 reserved for transparency.
        p = img.convert("RGB").quantize(colors=255, method=Image.MEDIANCUT)
        p.paste(255, mask.point(lambda a: 255 - a).convert("1"))
        p.info["transparency"] = 255
        out.append(p)
    return out


def animate(path: pathlib.Path, outdir: pathlib.Path, size: int, lossless: bool) -> dict:
    """Build and write the animation for one mascot PNG."""
    rgba = load_rgba(path)
    box = sprite_box(rgba)
    prof = profile_for(path.stem)

    # Split the Zzz marks off into their own layer so they can float while the
    # body only breathes. Removing them from the body first avoids drawing them
    # twice; they sit over empty background, so the body is left intact.
    zmask = zzz_mask(rgba, box) if prof["zzz"] > 0 else None
    zz_top = int(np.nonzero(zmask > 0.05)[0].min()) if zmask is not None else None
    prof = fit_to_canvas(prof, box, rgba.shape, zz_top)
    body = rgba.copy()
    if zmask is not None:
        body[:, :, 3] *= 1.0 - zmask
        zlayer = rgba.copy()
        zlayer[:, :, 3] *= zmask
        premul_z = premultiply(zlayer)
    premul_body = premultiply(body)

    pattern = prof["pattern"]
    n = len(pattern)
    frames = []
    for i, openness in enumerate(pattern):
        # A whole number of breath cycles per loop, so the GIF loops seamlessly.
        phase = 2.0 * np.pi * prof["phase"] * i / n
        out = warp_frame(premul_body, box, prof, phase, openness)
        if zmask is not None:
            # Both layers are premultiplied, so compositing is a plain
            # source-over: dst = src + dst * (1 - src_alpha).
            z = warp_zzz(premul_z, box, prof["zzz"], i / n)
            out = z + out * (1.0 - z[:, :, 3:4] / 255.0)
        frames.append(to_pil(unpremultiply(out), size))

    duration = int(round(1000 / prof["fps"]))
    pose, state = prof["pose"], prof["state"]
    gif_path = outdir / f"{pose}_{state}.gif"
    webp_path = outdir / f"{pose}_{state}.webp"

    pal = quantize_for_gif(frames)
    pal[0].save(
        gif_path,
        save_all=True,
        append_images=pal[1:],
        duration=duration,
        loop=0,
        disposal=2,          # restore to background: no smearing between frames
        transparency=255,
    )
    frames[0].save(
        webp_path,
        save_all=True,
        append_images=frames[1:],
        duration=duration,
        loop=0,
        lossless=lossless,
        quality=92,
        method=4,
    )
    return {
        "source": str(path),
        "pose": pose,
        "state": state,
        "sprite_box": box,
        "frames": n,
        "fps": prof["fps"],
        "loop_seconds": round(n / prof["fps"], 2),
        "curve": prof["curve"],
        "zzz": bool(zmask is not None),
        "fit_factor": prof.get("fit_factor", {}),
        "size": size,
        "gif": str(gif_path),
        "gif_bytes": gif_path.stat().st_size,
        "webp": str(webp_path),
        "webp_bytes": webp_path.stat().st_size,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("images", nargs="*", help="PNG files (default: all mascot poses)")
    ap.add_argument("--size", type=int, default=512, help="output square size in px")
    ap.add_argument("--outdir", default="mascot/anim", help="where to write the files")
    ap.add_argument(
        "--lossless",
        action="store_true",
        help="lossless WebP (~3x bigger; the lossy default is already clean)",
    )
    args = ap.parse_args()

    here = pathlib.Path(__file__).resolve().parent
    paths = [pathlib.Path(p) for p in args.images]
    if not paths:
        paths = sorted(p for p in here.glob("*.png") if not p.name.endswith(".Identifier"))

    outdir = pathlib.Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    results = []
    for p in paths:
        t0 = time.time()
        info = animate(p, outdir, args.size, args.lossless)
        info["seconds"] = round(time.time() - t0, 2)
        results.append(info)
        print(
            f"{p.name:30s} {info['state']:7s} {info['frames']:3d}f @{info['fps']:3d}fps "
            f"({info['loop_seconds']:4.2f}s)  gif {info['gif_bytes']/1024:6.0f} KB  "
            f"webp {info['webp_bytes']/1024:6.0f} KB"
            f"{'  zzz' if info['zzz'] else ''}"
        )

    # A run that is not logged did not happen: keep what produced these files.
    (outdir / "manifest.json").write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
