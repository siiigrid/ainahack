"""
server.py — HTTPS server for the phone page (VISION.md §10, first iteration).

Serves the phone page (client/index.html) and the map assets, and computes the calibration
homography from the landmark taps. Fingertip detection and the vegueria lookup run in the
phone's browser for now; the server only fits H and logs every calibration.

Run:
    ../.venv/bin/python server.py            # https://<this-mac-ip>:8443
Phone: same Wi-Fi, open the printed URL, accept the self-signed certificate once.

Every calibration is stored in data/calib/<YYYYMMDD-HHMMSS>/ (frame, taps, result, overlay).
"""

import argparse
import json
import socket
import subprocess
import time
from pathlib import Path

import cv2
import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse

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
CERTS = HERE / "certs"
CALIB_DIR = HERE / "data" / "calib"

GEOMETRY = json.loads((ASSETS / "map_geometry.json").read_text())
LANDMARKS = {l["id"]: (l["x"], l["y"]) for l in GEOMETRY["landmarks"]}  # map px
MAP_W = GEOMETRY["size"][0]

app = FastAPI(title="Catalunya Màgica — vision")


@app.get("/")
def index():
    """The phone page."""
    return FileResponse(CLIENT / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/assets/{name}")
def asset(name: str):
    """Map assets (geometry JSON, vegueria mask PNG). Only files directly in assets/."""
    path = (ASSETS / name).resolve()
    if path.parent != ASSETS or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path)


@app.get("/health")
def health():
    """Liveness check."""
    return {"ok": True}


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
    Keyframe tracking for the Align guide (iteration 2).

    Protocol:
        text  {"type": "keyframe", "H_map2key": 3x3}  (optional, sent just before "K"):
              Align guide in track px (map px -> keyframe px); restricts keyframe features
              to the map region. No reply.
        bytes b"K" + JPEG : new keyframe (the frame at Align), track px
        bytes b"F" + JPEG : current frame, same size as the keyframe
    Reply (JSON text) to every binary message:
        {"type": "keyframe", "keypoints": n, "masked": bool}  or
        {"type": "track", "ok": bool, "H": 3x3 keyframe->current (track px) | null,
         "inliers": n, "ms": processing time, "reason": str}
    The phone waits for each reply before sending the next frame ("latest frame wins").
    Each session is logged to runs/<YYYYMMDD-HHMMSS>_track/ (incl. every raw frame, for replay).
    """
    await ws.accept()
    tracker = pipeline.KeyframeTracker()
    run, log, n, key_bgr, H_map2key = None, None, 0, None, None
    outline = np.float64(GEOMETRY["outline"])     # map px
    try:
        while True:
            m = await ws.receive()
            if m.get("type") == "websocket.disconnect":
                break
            if m.get("text") is not None:
                meta = json.loads(m["text"])
                if meta.get("type") == "keyframe" and meta.get("H_map2key") is not None:
                    H_map2key = np.float64(meta["H_map2key"])
                continue
            msg = m.get("bytes") or b""
            kind, jpeg = msg[:1], msg[1:]
            bgr = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
            if bgr is None:
                await ws.send_json({"type": "error", "reason": "bad jpeg"})
                continue
            gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            if kind == b"K":
                size = (gray.shape[1], gray.shape[0])
                use_mask = USE_MAP_MASK and H_map2key is not None
                mask = pipeline.map_region_mask(H_map2key, outline, size) if use_mask else None
                nkp = tracker.set_keyframe(gray, mask)
                key_bgr, n = bgr, 0
                run = RUNS_DIR / (time.strftime("%Y%m%d-%H%M%S") + "_track")
                (run / "frames").mkdir(parents=True, exist_ok=True)
                cv2.imwrite(str(run / "keyframe.jpg"), bgr)
                (run / "meta.json").write_text(json.dumps({
                    "H_map2key": H_map2key.tolist() if H_map2key is not None else None,
                    "keyframe_size": size, "keypoints": nkp}, indent=1))
                if mask is not None:
                    cv2.imwrite(str(run / "keyframe_mask.png"), mask)
                H_map2key = None   # a meta message applies to one keyframe only
                if log:
                    log.close()
                log = open(run / "track.csv", "w")
                log.write("frame,t,ok,inliers,ms,reason\n")
                print(f"[track] keyframe {bgr.shape[1]}x{bgr.shape[0]}, {nkp} keypoints, "
                      f"masked={mask is not None} -> {run.name}")
                await ws.send_json({"type": "keyframe", "keypoints": nkp, "masked": mask is not None})
                continue
            t0 = time.perf_counter()
            res = tracker.track(gray)
            ms = (time.perf_counter() - t0) * 1000
            ok = res.H is not None
            n += 1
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
                    cv2.imwrite(str(run / f"frame_{n:05d}.jpg"), vis)
            await ws.send_json({"type": "track", "ok": ok, "H": res.H.tolist() if ok else None,
                                "inliers": res.n_points, "ms": round(ms, 1), "reason": res.reason})
    except WebSocketDisconnect:
        pass
    finally:
        if log:
            log.close()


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
    args = ap.parse_args()
    ip = lan_ip()
    key, crt = ensure_cert(ip)
    print(f"\n  Phone URL:  https://{ip}:{args.port}   (accept the certificate warning once)\n")
    uvicorn.run(app, host="0.0.0.0", port=args.port, ssl_keyfile=str(key), ssl_certfile=str(crt))
