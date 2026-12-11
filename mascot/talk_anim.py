"""
Pokemon Black/White style "talking" animation for the ruc mascot sprites.

The Gen-5 Pokemon sprites never redraw the character: they take ONE static image
and push its pixels around with a few cheap, smooth deformations (squash and
stretch, a head bob, a little sway). That reads as "alive" and stays perfectly
on-model, which is exactly what we need for a hackathon: no extra art.

This script does the same thing to a single PNG and writes an animated GIF
(plus an animated WebP, which keeps real alpha and is much smaller) of the
mascot talking.

Deformations applied, all as ONE inverse warp per frame (destination pixel ->
source pixel), so they compose without resampling the pixel art several times:

  1. Breathe / talk squash .... whole sprite scales vertically about the feet,
                                and counter-scales horizontally (volume looks
                                preserved), driven by the talk rhythm.
  2. Head bob + sway .......... extra vertical/horizontal offset weighted by
                                height, so the head moves a lot and the feet
                                not at all.
  3. Head tilt ................ small rotation about the chest, also weighted by
                                height: the cheapest way to give a pose its own
                                body language (a nod, a lean, a regal rock).
  4. Mouth band stretch ....... a localised vertical stretch around the muzzle,
                                opening and closing on the syllable pattern.
                                This is what sells "it is speaking".

Every pose has its OWN motion profile (see PROFILES below): its own syllable
rhythm, amplitudes, tilt and frame rate, so the seven mascots do not all wobble
in the same way. The profile is where you tune personality; the warp itself is
the same code for all of them.

Coordinate frames used here (only two, both in pixels of the SOURCE image):
  * image pixels  -- (x, y), origin top-left, the raw 1024x1024 PNG.
  * sprite box    -- the alpha bounding box of the character inside that image;
                     all weights are expressed relative to it (v = 0 at the top
                     of the head, v = 1 at the feet).

Everything is deterministic: the rhythms are fixed tables, no RNG. There is
nothing random in this file, so no seed is needed.

Usage:
    python3 mascot/talk_anim.py                      # all mascot PNGs
    python3 mascot/talk_anim.py mascot/inicial.png   # just one
    python3 mascot/talk_anim.py --size 384
"""

from __future__ import annotations

import argparse
import json
import pathlib
import time

import numpy as np
from PIL import Image

# --------------------------------------------------------------------------
# Motion profiles, one per pose.
#
# Fields:
#   pattern  per-frame mouth openness in [0, 1]. This IS the speech rhythm, and
#            its length is the number of frames in the loop. Keep it irregular
#            (long vowel, short vowel, tiny pause): a regular sine looks like
#            chewing, not talking.
#   fps      playback speed. Together with len(pattern) it sets the loop length.
#   squash   max vertical scale change of the whole sprite, about the feet.
#   counter  how much of that squash is given back as horizontal stretch.
#   bob      head vertical bob, as a fraction of sprite height.
#   sway     head horizontal sway, as a fraction of sprite width.
#   tilt     head rotation in degrees, about a pivot in the chest.
#   falloff  >1 concentrates bob/sway/tilt in the head; the feet never move.
#   phase    cycles of the breathe/bob per loop. 1 = one breath per sentence,
#            2 = a bouncier double bob. Must be a whole number to loop cleanly.
#   mouth_v  where the mouth sits in the sprite box (0 = top of head, 1 = feet).
#   head     how big the head is relative to the whole sprite, compared with the
#            close-framed poses. Scales the width of the mouth band and the jaw
#            drop, so a pose framed wide (small head in the picture) gets a
#            correspondingly small jaw movement rather than a wobble that
#            swallows the muzzle.
#
# mouth_v and head are measured by eye against each PNG; recheck them if the art
# is redrawn. The three "savi" poses are framed much wider than the "normal"
# ones (full body with props), hence a lower mouth and a smaller head factor.
# --------------------------------------------------------------------------

DEFAULT = {
    "pattern": [0.00, 0.55, 1.00, 0.75, 0.25, 0.05,
                0.70, 1.00, 0.85, 0.35, 0.00,
                0.45, 0.80, 0.30],
    "fps": 14,
    "squash": 0.045,
    "counter": 0.55,
    "bob": 0.030,
    "sway": 0.012,
    "tilt": 0.0,
    "falloff": 1.7,
    "phase": 1,
    "mouth_v": 0.46,
    "head": 1.00,
}

PROFILES = {
    # Sitting, waving, closed smile. Soft and bouncy, like humming a tune:
    # double bob per loop, almost no sway, the most vertical of the set.
    "inicial": {
        "pattern": [0.00, 0.35, 0.75, 0.95, 0.60, 0.20, 0.00, 0.05,
                    0.50, 0.85, 1.00, 0.70, 0.30, 0.10, 0.00, 0.15],
        "fps": 13, "squash": 0.050, "bob": 0.038, "sway": 0.006,
        "tilt": 1.2, "phase": 2, "mouth_v": 0.53, "head": 1.00,
    },

    # Arm in the air, mouth already open: the excited one. Fast chatter, big
    # squash, a clear lean into the shout.
    "casteller_normal": {
        "pattern": [0.10, 0.80, 1.00, 0.55, 0.95, 1.00, 0.45, 0.00,
                    0.65, 1.00, 0.70, 0.20],
        "fps": 16, "squash": 0.060, "counter": 0.65, "bob": 0.034,
        "sway": 0.020, "tilt": 3.0, "falloff": 1.5, "phase": 2,
        "mouth_v": 0.42, "head": 1.00,
    },

    # The elder with the banner: slow, measured, explaining something. Small
    # amplitudes, one long breath, a slight nod.
    "casteller_savi": {
        "pattern": [0.00, 0.30, 0.65, 0.80, 0.55, 0.15, 0.00, 0.00,
                    0.40, 0.70, 0.85, 0.50, 0.10, 0.00,
                    0.35, 0.60, 0.25, 0.00],
        "fps": 11, "squash": 0.030, "bob": 0.022, "sway": 0.009,
        "tilt": 1.8, "falloff": 2.0, "phase": 1, "mouth_v": 0.455,
        "head": 0.68,
    },

    # Flag in hand, proud: a wide side-to-side sway, like marching in place.
    "gegant_normal": {
        "pattern": [0.00, 0.60, 1.00, 0.80, 0.30, 0.70, 1.00, 0.50,
                    0.00, 0.40, 0.75, 0.25],
        "fps": 13, "squash": 0.038, "bob": 0.020, "sway": 0.028,
        "tilt": 2.4, "falloff": 1.4, "phase": 1, "mouth_v": 0.42,
        "head": 1.00,
    },

    # Crowned, mouth open: regal. Slow, heavy rock from side to side, the head
    # barely bobbing -- a king does not bounce.
    "gegant_savi": {
        "pattern": [0.00, 0.45, 0.85, 1.00, 0.90, 0.55, 0.20, 0.00,
                    0.00, 0.50, 0.80, 0.95, 0.60, 0.25, 0.00, 0.00],
        "fps": 10, "squash": 0.028, "counter": 0.70, "bob": 0.014,
        "sway": 0.026, "tilt": 2.8, "falloff": 1.3, "phase": 1,
        "mouth_v": 0.525, "head": 0.62,
    },

    # Book and glasses, closed smile: the curious one. Quick nervous little
    # nods, short syllables, as if reading aloud.
    "llegendes_normal": {
        "pattern": [0.00, 0.70, 0.35, 0.85, 0.40, 0.00, 0.60, 0.90,
                    0.30, 0.00, 0.55, 0.75],
        "fps": 15, "squash": 0.034, "bob": 0.040, "sway": 0.008,
        "tilt": 2.0, "falloff": 2.2, "phase": 2, "mouth_v": 0.42,
        "head": 1.00,
    },

    # The old storyteller with the scroll: mysterious. Very slow breath, long
    # pauses between phrases, a gentle drifting lean.
    "llegendes_savi": {
        "pattern": [0.00, 0.00, 0.40, 0.75, 0.90, 0.60, 0.25, 0.00,
                    0.00, 0.00, 0.45, 0.80, 0.65, 0.30, 0.00, 0.00,
                    0.35, 0.55],
        "fps": 10, "squash": 0.026, "bob": 0.018, "sway": 0.018,
        "tilt": 2.2, "falloff": 1.8, "phase": 1, "mouth_v": 0.52,
        "head": 0.62,
    },
}

# Shared mouth-band shape. These are multiplied by the profile's "head" factor.
MOUTH_SIGMA = 0.085  # vertical extent of the mouth band (fraction of height)
MOUTH_OPEN = 0.055   # how far the chin is pushed down (fraction of height)
MOUTH_PINCH = 0.045  # how much the cheeks squeeze in while the mouth is open


def profile_for(name: str) -> dict:
    """Motion profile for a pose, filling anything it leaves out from DEFAULT."""
    return {**DEFAULT, **PROFILES.get(name, {})}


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


def warp_frame(
    rgba: np.ndarray,
    box: tuple[int, int, int, int],
    prof: dict,
    phase: float,
    openness: float,
) -> np.ndarray:
    """
    Produce one deformed frame for a pose.

    `phase` is the position in the breathing cycle in radians; `openness` is the
    mouth opening in [0, 1] for this frame. Returns float32 RGBA like the input.

    We build the INVERSE map: for every destination pixel we work out which
    source pixel it should show, undoing the deformations in reverse order
    (mouth, then tilt, then head bob/sway, then the global squash about the
    feet).
    """
    h, w, _ = rgba.shape
    x0, y0, x1, y1 = box
    box_h = float(y1 - y0)
    box_w = float(x1 - x0)
    cx = 0.5 * (x0 + x1)          # sprite centre line, the squash pivot in x
    feet = float(y1)              # the sprite is anchored at the feet in y

    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)

    # v: 0 at the top of the head, 1 at the feet. Used by every weight below.
    v = (yy - y0) / box_h

    head = prof["head"]

    # --- 4. undo the mouth band -------------------------------------------
    # A gaussian band around the muzzle. Everything from the muzzle downwards is
    # pushed down (jaw drops), fading out before the chest, and the cheeks are
    # squeezed in slightly at the same time. Pushing only downwards (rather than
    # symmetrically) is what makes it look like a jaw and not a wobble.
    sigma = MOUTH_SIGMA * head
    band = np.exp(-0.5 * ((v - prof["mouth_v"]) / sigma) ** 2)
    below = np.clip((v - prof["mouth_v"]) / sigma, 0.0, 1.5) / 1.5  # 0 above, 1 below
    drop = MOUTH_OPEN * head * box_h * openness * band * below
    ys_m = yy - drop

    pinch = 1.0 - MOUTH_PINCH * openness * band
    xs_m = cx + (xx - cx) / pinch

    # --- 3. undo the head tilt ---------------------------------------------
    # Rotation about a pivot in the chest, weighted like the bob so the legs do
    # not swing. Small angles only: this is body language, not a cartwheel.
    # Weight is 1 at the top of the head and 0 at the feet, so the ground
    # contact never slides -- the single most important thing for it to read as
    # a solid character rather than a floating sticker.
    w_head = np.clip(1.0 - v, 0.0, 1.0) ** prof["falloff"]
    if prof["tilt"]:
        pivot_y = y0 + 0.62 * box_h          # roughly chest height
        ang = np.deg2rad(prof["tilt"]) * np.sin(phase) * w_head
        ca, sa = np.cos(-ang), np.sin(-ang)  # negative: we are inverting it
        dx, dy = xs_m - cx, ys_m - pivot_y
        xs_t = cx + ca * dx - sa * dy
        ys_t = pivot_y + sa * dx + ca * dy
    else:
        xs_t, ys_t = xs_m, ys_m

    # --- 2. undo the head bob and sway -------------------------------------
    ys_b = ys_t + prof["bob"] * box_h * np.sin(phase) * w_head
    xs_b = xs_t - prof["sway"] * box_w * np.sin(phase * 0.5) * w_head

    # --- 1. undo the global squash / stretch -------------------------------
    sy = 1.0 + prof["squash"] * np.sin(phase)
    sx = 1.0 - prof["squash"] * prof["counter"] * np.sin(phase)
    ys_s = feet + (ys_b - feet) / sy
    xs_s = cx + (xs_b - cx) / sx

    # Sample with premultiplied alpha: the RGB outside the sprite is leftover
    # background texture, and sampling it straight would drag a dark halo along
    # the silhouette.
    premul = rgba.copy()
    premul[:, :, :3] *= rgba[:, :, 3:4] / 255.0
    out = sample_bilinear(premul, xs_s, ys_s)

    a = out[:, :, 3:4]
    out[:, :, :3] = np.where(a > 0.5, out[:, :, :3] * 255.0 / np.maximum(a, 1e-6), 0.0)
    return np.clip(out, 0, 255)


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


def fit_to_canvas(prof: dict, box: tuple[int, int, int, int], shape, margin=4) -> dict:
    """
    Shrink a profile's amplitudes if its motion would push the sprite off the
    canvas, and return the (possibly) adjusted copy.

    The PNGs have different amounts of empty space around the character, so a
    profile that looks right on one pose can clip the ears on another. Rather
    than hand-tuning per pose (and re-tuning whenever the art is redrawn), we
    work out the worst-case excursion of the top and sides and scale bob, sway,
    tilt and squash down by one common factor until it fits.
    """
    h, w = shape[:2]
    x0, y0, x1, y1 = box
    box_h, box_w = float(y1 - y0), float(x1 - x0)
    tilt_rad = np.deg2rad(prof["tilt"])

    # Worst case at the top of the head (weight 1): the squash lifts it by
    # squash * box_h, the bob by bob * box_h, the tilt swings it sideways by
    # about tilt * 0.62 * box_h and lifts it a little (1 - cos), ignored here.
    up = (prof["squash"] + prof["bob"]) * box_h
    side = prof["sway"] * box_w + tilt_rad * 0.62 * box_h
    # Horizontal squash moves the silhouette edge out from the centre line too.
    side += prof["squash"] * prof["counter"] * 0.5 * box_w

    room = [
        (y0 - margin) / up if up > 0 else np.inf,                 # top
        (x0 - margin) / side if side > 0 else np.inf,             # left
        (w - 1 - x1 - margin) / side if side > 0 else np.inf,     # right
    ]
    factor = float(min(1.0, min(room)))
    if factor >= 0.999:
        return prof

    out = dict(prof)
    for k in ("squash", "bob", "sway", "tilt"):
        out[k] = prof[k] * factor
    out["fit_factor"] = round(factor, 3)
    return out


def animate(path: pathlib.Path, outdir: pathlib.Path, size: int, lossless: bool) -> dict:
    """Build and write the talking animation for one mascot PNG."""
    rgba = load_rgba(path)
    box = sprite_box(rgba)
    prof = fit_to_canvas(profile_for(path.stem), box, rgba.shape)

    pattern = prof["pattern"]
    n = len(pattern)
    frames = []
    for i, openness in enumerate(pattern):
        # A whole number of breathe cycles per loop, so the GIF loops seamlessly.
        phase = 2.0 * np.pi * prof["phase"] * i / n
        frames.append(to_pil(warp_frame(rgba, box, prof, phase, openness), size))

    duration = int(round(1000 / prof["fps"]))
    gif_path = outdir / f"{path.stem}_talk.gif"
    webp_path = outdir / f"{path.stem}_talk.webp"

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
        "sprite_box": box,
        "frames": n,
        "fps": prof["fps"],
        "loop_seconds": round(n / prof["fps"], 2),
        "mouth_v": prof["mouth_v"],
        "head": prof["head"],
        "fit_factor": prof.get("fit_factor", 1.0),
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
            f"{p.name:24s} {info['frames']:3d}f @{info['fps']:3d}fps "
            f"({info['loop_seconds']}s loop)  "
            f"gif {info['gif_bytes']/1024:6.0f} KB  "
            f"webp {info['webp_bytes']/1024:6.0f} KB  {info['seconds']}s"
        )

    # A run that is not logged did not happen: keep what produced these files.
    (outdir / "manifest.json").write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
