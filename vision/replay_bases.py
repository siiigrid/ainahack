"""
replay_bases.py — re-run tracking + coloured-base detection on a logged phone session, offline.

Every /ws/track session saves its keyframe, meta.json (incl. the Align guide H_map2key) and every
raw frame (runs/<ts>_track/). This script replays them through the SAME code as the server
(pipeline.KeyframeTracker, pipeline.detect_bases, pipeline.Stability) and reports, with numbers:

  * frames tracked / held (last good homography reused ≤ HOLD_H_S), base detections per
    figurine, frames with 2+ figurines (events frozen), ms/frame for the detector;
  * the events the session would have produced in Bases mode;
  * a colour report: on the map region of every tracked frame, the fraction of pixels that
    pass each figurine's HSV preset (false-positive pressure from map paint / foam / skin),
    and a hue histogram of saturated pixels -> how to tune pipeline.BASE_COLOURS without any
    in-app calibration.

Usage:
    ../.venv/bin/python replay_bases.py runs/20261211-185813_track [--video]
Output: runs/<YYYYMMDD-HHMMSS>_replay_bases_<session>[_nohold]/ (config.json, frames.csv, events.jsonl, summary.json,
        hue_hist.png, overlay.mp4 with --video). Deterministic (no randomness).
"""

import argparse
import json
import time
from pathlib import Path

import cv2
import numpy as np

import pipeline as P

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"
RUNS_DIR = HERE / "runs"
FPS_ASSUMED = 10.0   # phone frame rate, only for "per minute" rates and the event clock


def hue_histogram_png(hist: np.ndarray, path: Path) -> None:
    """Draw the hue histogram (saturated map pixels) with the base bands shaded; save as PNG."""
    W, Hh = 720, 240
    img = np.full((Hh, W, 3), 255, np.uint8)
    for fig, (c, lo, hi) in P.BASE_COLOURS.items():
        cv2.rectangle(img, (lo * 4, 0), (hi * 4, Hh - 20), (225, 225, 225), -1)
        cv2.putText(img, fig, (lo * 4 + 2, 14), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 0, 0), 1)
    h = hist / max(1e-9, hist.max())
    for i, v in enumerate(h):
        col = cv2.cvtColor(np.uint8([[[i, 255, 220]]]), cv2.COLOR_HSV2BGR)[0, 0].tolist()
        cv2.rectangle(img, (i * 4, Hh - 20 - int(v * (Hh - 40))), (i * 4 + 3, Hh - 20), col, -1)
    for x in range(0, 180, 20):
        cv2.putText(img, str(x), (x * 4, Hh - 5), cv2.FONT_HERSHEY_SIMPLEX, 0.35, (0, 0, 0), 1)
    cv2.imwrite(str(path), img)


def main() -> None:
    """Replay one session (see module docstring)."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("session", help="runs/<ts>_track directory")
    ap.add_argument("--video", action="store_true", help="also write overlay.mp4")
    ap.add_argument("--no-hold", action="store_true", help="don't reuse the last good homography")
    args = ap.parse_args()
    ses = Path(args.session)
    meta = json.loads((ses / "meta.json").read_text())
    if meta.get("H_map2key") is None:
        raise SystemExit("meta.json has no H_map2key (session without Align guide): cannot locate the map")
    H_map2key = np.float64(meta["H_map2key"])                    # map px -> keyframe (track) px
    geometry = json.loads((ASSETS / "map_geometry.json").read_text())
    outline = np.float64(geometry["outline"])                    # map px
    lookup = P.VegueriaLookup.from_assets(ASSETS)

    # Seconds + session id in the name: several replays in one minute must not overwrite each other.
    tag = ses.name.replace("_track", "") + ("_nohold" if args.no_hold else "")
    out = RUNS_DIR / (time.strftime("%Y%m%d-%H%M%S") + f"_replay_bases_{tag}")
    out.mkdir(parents=True, exist_ok=True)
    (out / "config.json").write_text(json.dumps({
        "session": str(ses), "base_colours": P.BASE_COLOURS, "base_s_min": P.BASE_S_MIN,
        "base_v_min": P.BASE_V_MIN, "base_diam_cm": P.BASE_DIAM_CM, "map_width_cm": P.MAP_WIDTH_CM,
        "stability": P.STABILITY, "fps_assumed": FPS_ASSUMED,
        "hold_h_s": 0.0 if args.no_hold else P.HOLD_H_S}, indent=1))

    key = cv2.imread(str(ses / "keyframe.jpg"))
    tracker = P.KeyframeTracker()
    tracker.set_keyframe(cv2.cvtColor(key, cv2.COLOR_BGR2GRAY))
    stab = P.Stability()
    frames = sorted((ses / "frames").glob("*.jpg"))
    # Real arrival time of each frame (track.csv), for the hold window and the event clock.
    times = {}
    if (ses / "track.csv").exists():
        for line in (ses / "track.csv").read_text().splitlines()[1:]:
            f = line.split(",")
            times[int(f[0])] = float(f[1])
    held_H = P.HeldHomography(0.0 if args.no_hold else P.HOLD_H_S)
    n_held, n_multi, n_det = 0, 0, 0
    last_obs_t = -1e9
    vw = None
    hist = np.zeros(180)                       # hue histogram of saturated map pixels
    pass_px = {f: 0 for f in P.BASE_COLOURS}   # map pixels passing each preset (before shape checks)
    map_px = 0
    n_ok, det_count, det_ms, events = 0, {f: 0 for f in P.BASE_COLOURS}, [], []
    with open(out / "frames.csv", "w") as fcsv:
        fcsv.write("frame,ok,held,n_bases,figura,vegueria,x_map,y_map,diam_cm,hue,sat,ms\n")
        for i, fp in enumerate(frames, 1):
            bgr = cv2.imread(str(fp))
            gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            res = tracker.track(gray)
            t = times.get(i, i / FPS_ASSUMED)
            bases, ms = [], 0.0
            n_ok += res.H is not None
            # map px -> current (track) px; if tracking failed, the last good one (≤ HOLD_H_S).
            H_map2img, held = held_H.update(res.H @ H_map2key if res.H is not None else None, t, gray)
            n_held += held
            if H_map2img is not None:
                t0 = time.perf_counter()
                bases = P.detect_bases(bgr, H_map2img, outline, lookup)
                ms = (time.perf_counter() - t0) * 1000
                det_ms.append(ms)
                # Colour report on the (undilated) map region.
                roi = P.map_region_mask(H_map2img, outline, (bgr.shape[1], bgr.shape[0]), dilate_frac=0.0) > 0
                hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)[roi]
                map_px += len(hsv)
                sat = hsv[(hsv[:, 1] >= P.BASE_S_MIN) & (hsv[:, 2] >= P.BASE_V_MIN)]
                hist += np.bincount(sat[:, 0], minlength=180)[:180]
                for f, (_, lo, hi) in P.BASE_COLOURS.items():
                    pass_px[f] += int(((sat[:, 0] >= lo) & (sat[:, 0] <= hi)).sum())
            top = bases[0] if bases else None
            n_det += bool(bases)
            for b in bases:
                det_count[b.figura] += 1
            if P.figures_on_map(bases) >= 2:
                n_multi += 1                                     # server freezes the events here
            elif t - last_obs_t >= P.OBS_PERIOD_S:               # ≤ 10 obs/s, like the server
                last_obs_t = t
                events += stab.update(top.vegueria if top else None, t, i,
                                      figura=top.figura if top else None)
            fcsv.write(f"{i},{int(res.H is not None)},{int(held)},{len(bases)}," + (
                f"{top.figura},{top.vegueria or ''},{top.pt_map[0]:.1f},{top.pt_map[1]:.1f},"   # contact, map px
                f"{top.diam_cm:.2f},{top.hue:.1f},{top.sat:.0f}"
                if top else ",,,,,,") + f",{ms:.1f}\n")
            if args.video:
                vis = bgr.copy()
                for b in bases:
                    x, y = int(b.pt_img[0]), int(b.pt_img[1])
                    cv2.circle(vis, (x, y), 14, (255, 255, 255), 2)
                    cv2.putText(vis, f"{b.figura}/{b.vegueria or '-'} {b.diam_cm:.1f}cm", (x + 16, y),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 2)
                cv2.putText(vis, f"#{i} ok={res.H is not None} held={held}", (10, 25), cv2.FONT_HERSHEY_SIMPLEX,
                            0.7, (0, 0, 255), 2)
                if vw is None:
                    vw = cv2.VideoWriter(str(out / "overlay.mp4"), cv2.VideoWriter_fourcc(*"mp4v"),
                                         FPS_ASSUMED, (vis.shape[1], vis.shape[0]))
                vw.write(vis)
    if vw:
        vw.release()
    events += stab.flush(len(frames), times.get(len(frames), len(frames) / FPS_ASSUMED))
    with open(out / "events.jsonl", "w") as f:
        for ev in events:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    hue_histogram_png(hist, out / "hue_hist.png")

    minutes = len(frames) / FPS_ASSUMED / 60
    summary = {
        "frames": len(frames), "tracked": n_ok, "held": n_held,
        "frames_with_detection": n_det, "multi_figure_frames": n_multi,
        "tracked_pct": round(100 * n_ok / max(1, len(frames)), 1),
        "frames_with_detection_per_figura": det_count,
        "detector_ms_median": round(float(np.median(det_ms)), 1) if det_ms else None,
        "detector_ms_p95": round(float(np.percentile(det_ms, 95)), 1) if det_ms else None,
        "placed_events": sum(e["type"] == "placed" for e in events),
        "placed_per_minute": round(sum(e["type"] == "placed" for e in events) / max(1e-9, minutes), 2),
        "map_pixels_passing_preset_pct": {f: round(100 * v / max(1, map_px), 4) for f, v in pass_px.items()},
        "saturated_hue_peaks": [int(h) for h in np.argsort(hist)[::-1][:5]],
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))
    print(f"-> {out}")


if __name__ == "__main__":
    main()
