"""
server.py — HTTPS server for the phone page and the event stream (VISION.md §10, §11).

  GET  /              phone page (client/index.html)
  GET  /assets/...    map geometry
  GET  /health       {"ok", "autoalign"}: the phone checks it before auto-aligning
  GET  /app/...       the web app (web/: login, settings, "Pregunta a l'Enruc")
  WS   /ws/track      phone -> auto-align ("A") or manual keyframe ("K"), then frames (tracking +
                      coloured-base replies) + fingertip observations
  WS   /ws/events     app/AI teammates subscribe here: placed / removed / status events
  POST /api/calibration  landmark calibration (iteration 1, hidden in the UI)
  GET  /api/...       proxied to the data API (api/main.py, DATA_API, default http://localhost:8000):
                      the HTTPS phone page cannot call a plain-HTTP API, so the photos go through here

Run:
    ../.venv/bin/python server.py            # https://<this-mac-ip>:8443
    ../.venv/bin/python server.py --mock     # + scripted events on /ws/events, no camera needed
    ../.venv/bin/python server.py --no-bases # disable coloured-base detection (finger only)
Phone: same Wi-Fi, open the printed URL, accept the self-signed certificate once.
Listen to events:  ../.venv/bin/python events_listen.py

Logs: runs/<YYYYMMDD-HHMMSS>_track/ (frames, track.csv, bases.csv, events.jsonl, meta.json);
calibrations in data/calib/<YYYYMMDD-HHMMSS>/.
"""

import argparse
import asyncio
import json
import os
import socket
import subprocess
import time
from contextlib import asynccontextmanager
from pathlib import Path

import cv2
import httpx
import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi import Request
from fastapi.responses import FileResponse, Response

import pipeline

HERE = Path(__file__).resolve().parent
RUNS_DIR = HERE / "runs"

#: Restrict keyframe features to the map region (from the Align guide)? OFF: on the
#: 2026-12-11 sessions it did not help (69/104 frames tracked without mask, 57/104 with a
#: tight mask, 71/104 with a wide one): the table around the board is ~coplanar and gives
#: good features, while moving people are already rejected by RANSAC. H_map2key is still
#: logged so this can be re-evaluated by replay.
USE_MAP_MASK = False
ASSETS = HERE / "assets"
CLIENT = HERE / "client"
WEB = HERE.parent / "web"        # the login/home app (web/), served here so it is HTTPS too
CERTS = HERE / "certs"
CALIB_DIR = HERE / "data" / "calib"

GEOMETRY = json.loads((ASSETS / "map_geometry.json").read_text())
LANDMARKS = {l["id"]: (l["x"], l["y"]) for l in GEOMETRY["landmarks"]}  # map px
MAP_W = GEOMETRY["size"][0]

VEGUERIA_SLUGS = {v["slug"] for v in GEOMETRY["vegueries"]}
FIGURES = set(pipeline.BASE_COLOURS)                    # casteller, gegant, llibre

#: Coloured-base detection (VISION.md §6) on every tracked frame. --no-bases turns it off
#: (finger pointing keeps working either way: the baseline is never broken).
BASES_ENABLED = True
LOOKUP = pipeline.VegueriaLookup.from_assets(ASSETS)    # label mask lookup, map px

#: Auto-align (VISION.md §5.0, iteration 7): the phone sends "A" frames and the server finds
#: the map from its green silhouette, so the child skips the manual Align. --no-autoalign
#: makes every "A" reply ok=false (the phone then falls back to the manual Align).
AUTOALIGN_ENABLED = True
#: Two consecutive successful fits must agree within this many map px (10 % of the map width)
#: before one is trusted: a single lucky fit never becomes the keyframe. Was 50: on the real
#: sessions 20261212-100713/-100755 hand shake alone gave 54-70 px between correct fits and
#: delayed the lock to 2.0 / 3.2 s; with 100 the same logs lock at 0.4 / 1.9 s. Wrong shapes
#: are already rejected by SIL_MIN_IOU.
AUTO_AGREE_MAP_PX = 100.0

#: Data API (users, images, conquestes) for the photos on the phone page; see api/main.py.
DATA_API = os.environ.get("DATA_API", "http://localhost:8000")

#: Mock mode (--mock): scripted events on /ws/events, so teammates can work without camera.
MOCK = False
MOCK_PERIOD_S = 4.0     # seconds a mock placement lasts before its "removed"


# --------------------------------------------------------------------------------------------
# Event stream (/ws/events)
# --------------------------------------------------------------------------------------------

EVENT_CLIENTS: set[WebSocket] = set()


async def broadcast(ev: dict) -> None:
    """Send one event to every /ws/events subscriber; drop the ones that went away."""
    for c in list(EVENT_CLIENTS):
        try:
            await c.send_json(ev)
        except Exception:
            EVENT_CLIENTS.discard(c)


def mock_sequence() -> list[dict]:
    """
    Deterministic scripted placements for mock mode: every figurine on several vegueries.

    Returns:
        [{"figura", "vegueria"}, ...] — each becomes a placed ... removed pair.
    """
    script = [("gegant", "catalunya-central"), ("casteller", "camp-de-tarragona"),
              ("llibre", "alt-pirineu-i-aran"), ("gegant", "comarques-gironines"),
              ("casteller", "barcelona"), ("llibre", "terres-de-lebre"),
              ("gegant", "ponent"), ("casteller", "penedes")]
    return [{"figura": f, "vegueria": v} for f, v in script]


async def mock_loop() -> None:
    """Mock mode: loop over mock_sequence() forever, with status events every second."""
    frame_id = 0
    while True:
        for item in mock_sequence():
            frame_id += 10
            await broadcast({"type": "placed", **item, "confianza": 0.95, "frame_id": frame_id,
                             "ts": round(time.time(), 3)})
            for _ in range(int(MOCK_PERIOD_S)):
                await broadcast({"type": "status", "map_visible": True, "fps": 12.0})
                await asyncio.sleep(1.0)
            frame_id += 40
            await broadcast({"type": "removed", **item, "frame_id": frame_id, "ts": round(time.time(), 3)})
            await asyncio.sleep(1.0)


@asynccontextmanager
async def lifespan(_app):
    """Start the mock loop when --mock is set."""
    task = asyncio.create_task(mock_loop()) if MOCK else None
    yield
    if task:
        task.cancel()


app = FastAPI(title="Enruca't — vision", lifespan=lifespan)


@app.websocket("/ws/events")
async def ws_events(ws: WebSocket):
    """
    Event stream for the app / AI teammates (contract in VISION.md §11). Server -> client only:
    {"type": "placed"|"removed", "figura", "vegueria", "confianza" (placed), "frame_id", "ts"}
    and {"type": "status", "map_visible", "fps"} about once per second while a phone tracks.
    """
    await ws.accept()
    EVENT_CLIENTS.add(ws)
    try:
        while True:
            await ws.receive_text()      # nothing expected; keeps the socket open
    except WebSocketDisconnect:
        pass
    finally:
        EVENT_CLIENTS.discard(ws)


@app.get("/")
def index():
    """The phone page."""
    return FileResponse(CLIENT / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/test")
def test_page():
    """Figurine detection test page (client/test.html): Align + tracking + bases only, no app modes."""
    return FileResponse(CLIENT / "test.html", headers={"Cache-Control": "no-store"})


# The web app (web/) is also served from here, and not only from its own `python3 -m http.server`:
# a browser gives getUserMedia (the mic) only to a secure context, and this server is the one with
# HTTPS. Served here it is same-origin with /api/* and with /client/*, so Enruc's voice loop
# (client/ask.js) and the data API need no CORS and no second certificate. Read-only, like /client.
@app.get("/app")
def web_app_index():
    """The login / home app at /app (its own port still works, without the mic)."""
    return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/app/{name}")
def web_app_file(name: str):
    """Files of web/ (js, css, png). Only files directly in web/, never a path out of it."""
    path = (WEB / name).resolve()
    if path.parent != WEB.resolve() or not path.is_file() or path.suffix not in (".js", ".css", ".png", ".html", ".svg"):
        raise HTTPException(404)
    types = {".js": "text/javascript", ".css": "text/css", ".png": "image/png",
             ".html": "text/html", ".svg": "image/svg+xml"}
    return FileResponse(path, media_type=types[path.suffix], headers={"Cache-Control": "no-store"})


@app.get("/assets/{name}")
def asset(name: str):
    """Map assets (geometry JSON, vegueria mask PNG). Only files directly in assets/."""
    path = (ASSETS / name).resolve()
    if path.parent != ASSETS or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path)


@app.get("/client/{name}")
def client_file(name: str):
    """JS modules of the phone page (e.g. mic.js). Only .js files directly in client/."""
    path = (CLIENT / name).resolve()
    if path.parent != CLIENT.resolve() or path.suffix != ".js" or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="text/javascript", headers={"Cache-Control": "no-store"})


@app.get("/health")
def health():
    """Liveness check. "autoalign" tells the phone this server understands "A" frames: an
    older server.py (not restarted after a pull) lacks the key, and the phone then goes straight
    to the manual Align instead of waiting for replies that never come."""
    return {"ok": True, "autoalign": AUTOALIGN_ENABLED}


def fit_calibration(taps: list[dict]) -> dict:
    """
    Fit the homography map -> image from landmark taps.

    Args:
        taps: [{"id": landmark_id, "x": x_img, "y": y_img}, ...] — taps in **image** px.
    Returns:
        {"H_map2img": 3x3 list, "rms_img_px", "rms_map_pct", "residuals": [...]}.
        Residuals are measured in the **map** frame (tap mapped back with H^-1 vs the
        landmark), as a % of the map width: that's the freehand-drawing distortion.
    Raises:
        ValueError if fewer than 4 known landmarks or a degenerate fit.
    """
    taps = [t for t in taps if t.get("id") in LANDMARKS]
    if len(taps) < 4:
        raise ValueError(f"need >= 4 landmarks, got {len(taps)}")
    src = np.float64([LANDMARKS[t["id"]] for t in taps])        # map px
    dst = np.float64([[t["x"], t["y"]] for t in taps])           # image px
    # Least squares on all points (method 0): with a freehand map, every point carries signal.
    H, _ = cv2.findHomography(src, dst, 0)
    if H is None or abs(np.linalg.det(H)) < 1e-12:
        raise ValueError("degenerate homography (points collinear?)")
    proj_img = cv2.perspectiveTransform(src.reshape(-1, 1, 2), H).reshape(-1, 2)
    back_map = cv2.perspectiveTransform(dst.reshape(-1, 1, 2), np.linalg.inv(H)).reshape(-1, 2)
    err_img = np.linalg.norm(proj_img - dst, axis=1)
    err_map = np.linalg.norm(back_map - src, axis=1)
    return {
        "H_map2img": H.tolist(),
        "n_points": len(taps),
        "rms_img_px": float(np.sqrt(np.mean(err_img ** 2))),
        "rms_map_pct": float(100 * np.sqrt(np.mean(err_map ** 2)) / MAP_W),
        "residuals": [{"id": t["id"], "img_px": round(float(e), 1), "map_pct": round(float(100 * m / MAP_W), 2)}
                      for t, e, m in zip(taps, err_img, err_map)],
    }


def draw_overlay(frame: np.ndarray, H_map2img: np.ndarray) -> np.ndarray:
    """Draw the vegueria borders (warped map -> image) and landmarks on a copy of the frame."""
    out = frame.copy()
    for v in GEOMETRY["vegueries"]:
        for ring in v["rings"]:
            pts = cv2.perspectiveTransform(np.float64(ring).reshape(-1, 1, 2), H_map2img)
            cv2.polylines(out, [np.int32(pts)], True, (0, 0, 255), 3, cv2.LINE_AA)
    for lid, p in LANDMARKS.items():
        q = cv2.perspectiveTransform(np.float64(p).reshape(1, 1, 2), H_map2img).reshape(2)
        cv2.circle(out, (int(q[0]), int(q[1])), 8, (255, 120, 0), -1)
    return out


@app.post("/api/calibration")
async def calibration(image: UploadFile = File(...), taps: str = Form(...)):
    """
    Receive one frozen frame + landmark taps, fit H, log everything, return the fit.

    Form fields:
        image: JPEG of the frame the taps refer to (image px = this JPEG's pixels).
        taps: JSON list [{"id", "x", "y"}] in image px.
    """
    data = await image.read()
    frame = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        raise HTTPException(400, "image could not be decoded")
    try:
        tap_list = json.loads(taps)
        result = fit_calibration(tap_list)
    except (ValueError, TypeError, KeyError) as e:
        raise HTTPException(400, str(e))

    # Log the calibration: a result that isn't logged didn't happen.
    run = CALIB_DIR / time.strftime("%Y%m%d-%H%M%S")
    run.mkdir(parents=True, exist_ok=True)
    (run / "frame.jpg").write_bytes(data)
    (run / "taps.json").write_text(json.dumps(tap_list, indent=1))
    (run / "result.json").write_text(json.dumps(result, indent=1))
    cv2.imwrite(str(run / "overlay.jpg"), draw_overlay(frame, np.float64(result["H_map2img"])))
    print(f"[calib] {run.name}: n={result['n_points']} rms={result['rms_img_px']:.1f}px "
          f"({result['rms_map_pct']:.2f}% map)")
    result["saved_as"] = run.name
    return result


@app.websocket("/ws/track")
async def ws_track(ws: WebSocket):
    """
    Auto-align or manual Align, keyframe tracking, coloured bases, fingertip observations -> events.

    Protocol:
        text  {"type": "source", "source": "bases" | "finger"}: who produces observations.
              "finger" (default): the phone's obs messages. "bases": the coloured bases
              detected here on every frame. Switching flushes the stability state. No reply.
        text  {"type": "obs", "vegueria": slug | null, "figura": slug | null}  (≤ 10/s,
              finger mode): what is under the fingertip and the figurine chosen in the app;
              fed to pipeline.Stability, events go to /ws/events. No reply.
        text  {"type": "keyframe", "H_map2key": 3x3}  (optional, sent just before "K"):
              Align guide in track px (map px -> keyframe px); restricts keyframe features
              to the map region. No reply.
        bytes b"A" + JPEG : auto-align candidate, track px (instead of the manual Align guide).
              The map is fitted from its silhouette (pipeline.autoalign_silhouette). Once two
              consecutive fits agree (AUTO_AGREE_MAP_PX), THIS frame becomes the keyframe with
              the fit as its Align guide, exactly as "keyframe" + "K" would do.
        bytes b"K" + JPEG : new keyframe (the frame at Align), track px
        bytes b"F" + JPEG : current frame, same size as the keyframe
    Reply (JSON text) to every binary message:
        {"type": "autoalign", "ok": bool, "H_map2key": 3x3 map px -> track px | null,
         "iou": float | null, "ms": float, "reason": str}  (to "A"; when ok it is followed by
         the "keyframe" reply below)  or
        {"type": "keyframe", "keypoints": n, "masked": bool}  or
        {"type": "track", "ok": bool, "H": 3x3 keyframe->current (track px) | null,
         "inliers": n, "ms": processing time, "reason": str,
         "bases": [{figura, vegueria, pt (track px), pt_map (map px), diam_cm, hue, sat}, ...],
         "held": bool, "figures_on_map": n}
        ("bases" sorted by size; empty without a homography, Align guide, or with --no-bases.
         When tracking fails the last good homography is reused for up to HOLD_H_S if the
         camera barely moved ("held", pipeline.HeldHomography). Observations ≤ 10/s.
         figures_on_map = distinct figurines seen; with >= 2 the events freeze, VISION.md §6.)
    The phone waits for each reply before sending the next frame ("latest frame wins").
    Each session is logged to runs/<YYYYMMDD-HHMMSS>_track/ (incl. every raw frame, for replay).
    """
    await ws.accept()
    tracker = pipeline.KeyframeTracker()
    run, log, n, key_bgr, H_map2key = None, None, 0, None, None
    H_map2key_session = None    # Align guide of the current keyframe (map px -> keyframe px)
    source = "finger"           # who feeds Stability: "finger" (phone obs) or "bases" (here)
    blog = None                 # bases.csv of the session
    held_H = pipeline.HeldHomography()   # last good map -> current homography, reused ≤ 1 s
    last_obs_t = 0.0            # bases observations are fed to Stability ≤ 10/s (OBS_PERIOD_S)
    figs_hist = []              # [(t, figures_on_map)] of the last ~0.5 s, for the status event
    outline = np.float64(GEOMETRY["outline"])     # map px
    stab = pipeline.Stability()
    last_ok_t, last_status_t, n_at_status = 0.0, time.time(), 0
    auto_prev = None            # last successful auto-align fit (map px -> track px), or None
    auto_won = False            # the next keyframe comes from auto-align (logged in meta.json)
    auto_log = []               # CSV rows of the auto-align attempts before the next keyframe

    async def emit(events: list[dict]) -> None:
        """Log events to the session's events.jsonl and broadcast them."""
        for ev in events:
            print(f"[event] {ev}")
            if run:
                with open(run / "events.jsonl", "a") as f:
                    f.write(json.dumps(ev, ensure_ascii=False) + "\n")
            await broadcast(ev)

    async def maybe_status() -> None:
        """About once per second: status event (map visible = good tracking in the last 1 s)."""
        nonlocal last_status_t, n_at_status
        now = time.time()
        if now - last_status_t >= 1.0:
            fps = (n - n_at_status) / (now - last_status_t)
            last_status_t, n_at_status = now, n
            # figures_on_map: max over the last 0.5 s (one dropped frame doesn't hide a 2nd figure).
            figs = max([c for tt, c in figs_hist if now - tt <= 0.5], default=0)
            await broadcast({"type": "status", "map_visible": now - last_ok_t < 1.0, "fps": round(fps, 1),
                             "figures_on_map": figs})

    try:
        while True:
            m = await ws.receive()
            if m.get("type") == "websocket.disconnect":
                break
            if m.get("text") is not None:
                meta = json.loads(m["text"])
                if meta.get("type") == "keyframe" and meta.get("H_map2key") is not None:
                    H_map2key = np.float64(meta["H_map2key"])
                elif meta.get("type") == "source" and meta.get("source") in ("bases", "finger"):
                    if meta["source"] != source:
                        await emit(stab.flush(n, time.time()))   # placement of the old source ends
                        stab = pipeline.Stability()
                    source = meta["source"]
                    print(f"[track] source = {source}")
                elif meta.get("type") == "obs" and source == "finger":
                    veg = meta.get("vegueria")
                    veg = veg if veg in VEGUERIA_SLUGS else None
                    fig = meta.get("figura")
                    fig = fig if fig in FIGURES else None
                    await emit(stab.update(veg, time.time(), n, figura=fig))
                    await maybe_status()
                continue
            msg = m.get("bytes") or b""
            kind, jpeg = msg[:1], msg[1:]
            bgr = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
            if bgr is None:
                await ws.send_json({"type": "error", "reason": "bad jpeg"})
                continue
            gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            if kind == b"A":
                # Auto-align candidate (track px). The fit takes ~55 ms: run it off the event loop.
                t0 = time.perf_counter()
                if AUTOALIGN_ENABLED:
                    res = await asyncio.to_thread(pipeline.autoalign_silhouette, bgr, outline,
                                                  tuple(GEOMETRY["size"]))
                else:
                    res = pipeline.HomographyResult(None, reason="autoalign disabled")
                ms = (time.perf_counter() - t0) * 1000
                iou = None if np.isnan(res.rms_map_px) else round(1 - res.rms_map_px, 3)
                reason = res.reason
                ok = False
                if res.H is not None:
                    # Agreement with the previous fit, in map px (camera -> map homographies).
                    if auto_prev is not None:
                        d = pipeline.homography_error_map_px(np.linalg.inv(res.H), np.linalg.inv(auto_prev),
                                                             tuple(GEOMETRY["size"]))
                        ok = d < AUTO_AGREE_MAP_PX
                        reason = "" if ok else f"disagree {d:.0f}px"
                    else:
                        reason = "first fit"
                auto_prev = res.H                      # None after a failure: the run restarts
                auto_log.append(f"{time.time():.3f},{int(ok)},{iou if iou is not None else ''},{ms:.1f},{reason}")
                print(f"[autoalign] ok={ok} iou={iou} {ms:.0f} ms {reason}")
                await ws.send_json({"type": "autoalign", "ok": ok,
                                    "H_map2key": res.H.tolist() if ok else None,
                                    "iou": iou, "ms": round(ms, 1), "reason": reason})
                if ok:
                    H_map2key, auto_prev, auto_won = res.H, None, True
                    kind = b"K"                        # this very frame becomes the keyframe
                else:
                    continue
            if kind == b"K":
                size = (gray.shape[1], gray.shape[0])
                use_mask = USE_MAP_MASK and H_map2key is not None
                mask = pipeline.map_region_mask(H_map2key, outline, size) if use_mask else None
                nkp = tracker.set_keyframe(gray, mask)
                key_bgr, n = bgr, 0
                H_map2key_session = H_map2key
                held_H = pipeline.HeldHomography()     # an old homography belongs to the old keyframe
                run = RUNS_DIR / (time.strftime("%Y%m%d-%H%M%S") + "_track")
                (run / "frames").mkdir(parents=True, exist_ok=True)
                cv2.imwrite(str(run / "keyframe.jpg"), bgr)
                (run / "meta.json").write_text(json.dumps({
                    "H_map2key": H_map2key.tolist() if H_map2key is not None else None,
                    "align": "auto" if auto_won else "manual",
                    "keyframe_size": size, "keypoints": nkp, "stability": stab.p,
                    "bases_enabled": BASES_ENABLED, "base_colours": pipeline.BASE_COLOURS,
                    "base_s_min": pipeline.BASE_S_MIN, "base_v_min": pipeline.BASE_V_MIN,
                    "base_diam_cm": pipeline.BASE_DIAM_CM, "map_width_cm": pipeline.MAP_WIDTH_CM},
                    indent=1))
                if auto_log:
                    # Every auto-align attempt of this keyframe (how long the child had to aim).
                    (run / "autoalign.csv").write_text("t,ok,iou,ms,reason\n" + "\n".join(auto_log) + "\n")
                    auto_log = []
                auto_won = False
                if mask is not None:
                    cv2.imwrite(str(run / "keyframe_mask.png"), mask)
                H_map2key = None   # a meta message applies to one keyframe only
                if log:
                    log.close()
                log = open(run / "track.csv", "w")
                log.write("frame,t,ok,inliers,ms,reason\n")
                if blog:
                    blog.close()
                blog = open(run / "bases.csv", "w")
                blog.write("frame,t,source,n,figura,vegueria,x_map,y_map,diam_cm,hue,sat,ms,held,figures\n")
                print(f"[track] keyframe {bgr.shape[1]}x{bgr.shape[0]}, {nkp} keypoints, "
                      f"masked={mask is not None} -> {run.name}")
                await ws.send_json({"type": "keyframe", "keypoints": nkp, "masked": mask is not None})
                continue
            t0 = time.perf_counter()
            res = tracker.track(gray)
            ms = (time.perf_counter() - t0) * 1000
            ok = res.H is not None
            n += 1
            if ok:
                last_ok_t = time.time()
            # Coloured bases (VISION.md §6), in track px, on tracked frames with an Align guide.
            bases, bms, held = [], 0.0, False
            if BASES_ENABLED and H_map2key_session is not None:
                # map px -> current track px; if tracking failed, reuse the last good one ≤ 1 s.
                H_use, held = held_H.update(res.H @ H_map2key_session if ok else None, time.time(), gray)
                if H_use is not None:
                    t1 = time.perf_counter()
                    bases = pipeline.detect_bases(bgr, H_use, outline, LOOKUP)
                    bms = (time.perf_counter() - t1) * 1000
            figs = pipeline.figures_on_map(bases)
            now = time.time()
            figs_hist = [(tt, c) for tt, c in figs_hist if now - tt <= 0.5] + [(now, figs)]
            if source == "bases" and figs < 2 and now - last_obs_t >= pipeline.OBS_PERIOD_S:
                # 2+ figurines: freeze (no observation at all: nothing placed, nothing removed).
                # Throttled to 10/s: the phone sends ~30 frames/s, Stability counts assume 10/s.
                last_obs_t = now
                top = bases[0] if bases else None
                await emit(stab.update(top.vegueria if top else None, now, n,
                                       figura=top.figura if top else None))
            if blog:
                b = bases[0] if bases else None
                blog.write(f"{n},{time.time():.3f},{source},{len(bases)}," + (
                    f"{b.figura},{b.vegueria or ''},{b.pt_map[0]:.1f},{b.pt_map[1]:.1f},"
                    f"{b.diam_cm:.2f},{b.hue:.1f},{b.sat:.0f}" if b else ",,,,,,") +
                    f",{bms:.1f},{int(held)},{figs}\n")
                blog.flush()
            if run:
                (run / "frames" / f"{n:05d}.jpg").write_bytes(jpeg)   # raw, for offline replay
            if log:
                log.write(f"{n},{time.time():.3f},{int(ok)},{res.n_points},{ms:.1f},{res.reason}\n")
                log.flush()
                if n % 20 == 0:
                    # Debug overlay: keyframe border warped into the current frame.
                    vis = bgr.copy()
                    if ok:
                        kw, kh = tracker.key_size
                        quad = cv2.perspectiveTransform(np.float64([[[0, 0]], [[kw, 0]], [[kw, kh]], [[0, kh]]]), res.H)
                        cv2.polylines(vis, [np.int32(quad)], True, (0, 0, 255), 2)
                    cv2.putText(vis, f"#{n} ok={ok} inl={res.n_points} {ms:.0f}ms", (10, 25),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
                    draw_bases(vis, bases)
                    cv2.imwrite(str(run / f"frame_{n:05d}.jpg"), vis)
            await ws.send_json({"type": "track", "ok": ok, "H": res.H.tolist() if ok else None,
                                "inliers": res.n_points, "ms": round(ms + bms, 1), "reason": res.reason,
                                "bases": [b.to_json() for b in bases], "held": held,
                                "figures_on_map": figs})
            await maybe_status()
    except WebSocketDisconnect:
        pass
    finally:
        await emit(stab.flush(n, time.time()))   # phone gone: whatever was placed is removed
        if log:
            log.close()
        if blog:
            blog.close()


def draw_bases(vis: np.ndarray, bases: list) -> None:
    """Debug overlay: circle + 'figura / vegueria' at each detected base (camera px)."""
    for b in bases:
        x, y = int(b.pt_img[0]), int(b.pt_img[1])
        cv2.circle(vis, (x, y), 14, (255, 255, 255), 2)
        cv2.putText(vis, f"{b.figura}/{b.vegueria or '-'} {b.diam_cm:.1f}cm h{b.hue:.0f}", (x + 16, y),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 2)


@app.post("/api/assistant{rest:path}")
async def assistant_proxy(rest: str, request: Request):
    """
    POST proxy for the voice/text assistant of the data API (api/main.py, api/assistant.py):
    /api/assistant, /api/assistant/listen (multipart audio), /api/assistant/speak (-> wav).
    The body is forwarded as-is (JSON or multipart). Only the /assistant prefix is proxied: the
    phone gets no write access to the rest of the data API. Nothing here touches /ws/events.
    """
    body = await request.body()
    headers = {"content-type": request.headers.get("content-type", "application/json")}
    try:
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.post(f"{DATA_API}/assistant{rest}", content=body, headers=headers)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"data API unreachable: {e}")
    return Response(r.content, status_code=r.status_code,
                    media_type=r.headers.get("content-type", "application/json"))


@app.get("/api/{path:path}")
async def data_api_proxy(path: str, request: Request):
    """
    GET-only proxy to the data API (DATA_API), e.g. /api/vegueries/{id}/images -> DATA_API/vegueries/{id}/images.
    Declared after POST /api/calibration, which keeps priority. Display data only (photos):
    nothing here feeds the vision pipeline or /ws/events.
    """
    try:
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.get(f"{DATA_API}/{path}", params=request.query_params)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"data API unreachable: {e}")
    return Response(r.content, status_code=r.status_code,
                    media_type=r.headers.get("content-type", "application/json"))


def lan_ip() -> str:
    """Best guess of this machine's LAN IP (no packet is actually sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def ensure_cert(ip: str) -> tuple[Path, Path]:
    """Create a self-signed certificate for this IP in certs/ if missing (needs openssl)."""
    key, crt = CERTS / "key.pem", CERTS / "cert.pem"
    if not (key.exists() and crt.exists()):
        CERTS.mkdir(exist_ok=True)
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "30",
                        "-keyout", str(key), "-out", str(crt), "-subj", "/CN=catalunya-magica",
                        "-addext", f"subjectAltName=IP:{ip},IP:127.0.0.1,DNS:localhost"],
                       check=True, capture_output=True)
    return key, crt


if __name__ == "__main__":
    import uvicorn

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8443)
    ap.add_argument("--mock", action="store_true", help="also emit scripted events on /ws/events")
    ap.add_argument("--no-bases", action="store_true", help="disable coloured-base detection")
    ap.add_argument("--no-autoalign", action="store_true",
                    help="refuse auto-align: the phone falls back to the manual Align")
    args = ap.parse_args()
    MOCK = args.mock
    BASES_ENABLED = not args.no_bases
    AUTOALIGN_ENABLED = not args.no_autoalign
    ip = lan_ip()
    key, crt = ensure_cert(ip)
    print(f"\n  Phone URL:  https://{ip}:{args.port}   (accept the certificate warning once)")
    print(f"  Test page:  https://{ip}:{args.port}/test   (figurine detection only)")
    print(f"  Events:     wss://{ip}:{args.port}/ws/events" + ("   [MOCK MODE]" if MOCK else ""))
    print(f"  Auto-align: {'ON' if AUTOALIGN_ENABLED else 'OFF (--no-autoalign)'}\n")
    uvicorn.run(app, host="0.0.0.0", port=args.port, ssl_keyfile=str(key), ssl_certfile=str(crt))
