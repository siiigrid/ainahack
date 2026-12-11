"""Dev HTTPS server for the phone (aiohttp + OpenCV).

  /            static files of web/
  /api/*       proxied to the FastAPI server (http://localhost:8000/*): an HTTPS page cannot
               call a plain-HTTP API, so everything goes through this one origin
  /ws/track    WebSocket used by map.html to keep the map glued to the camera image

The phone camera only works on HTTPS, so this server uses a self-signed cert (.cert/).
Usage: python3 https_server.py [port]   (default 8443; needs aiohttp, opencv, numpy)

/ws/track protocol (track px = camera frame downscaled by the phone, e.g. 640 wide):
  phone -> {"type":"keyframe","H_map2key":3x3}   where the map is in the keyframe (optional)
  phone -> b"K" + JPEG                           keyframe   -> {"type":"keyframe","keypoints":n}
  phone -> b"F" + JPEG                           new frame  -> {"type":"track","ok":bool,"H":3x3|null,"inliers":n}
  H maps keyframe track px -> current frame track px (ORB features + RANSAC homography).
"""
import asyncio, json, logging, os, ssl, subprocess, sys, time

import aiohttp
import cv2
import numpy as np
from aiohttp import web

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8443
API = "http://localhost:8000"
HERE = os.path.dirname(os.path.abspath(__file__))
CERT, KEY = os.path.join(HERE, ".cert/cert.pem"), os.path.join(HERE, ".cert/key.pem")
LAN_IP = os.environ.get("LAN_IP", "10.80.30.95")

# Tracking parameters
N_FEATURES = 2000       # ORB features in the keyframe
N_FEATURES_FRAME = 1200 # ORB features per tracked frame (fewer = faster)
RATIO = 0.75            # Lowe ratio test
RANSAC_PX = 4.0         # RANSAC reprojection threshold (track px)
MIN_INLIERS = 15        # fewer -> "not ok"
MASK_GROW = 1.15        # keyframe features only inside the map quad grown by 15 %

cv2.setNumThreads(2)


def map_size():
    try:
        with open(os.path.join(HERE, "assets/map_geometry.json"), encoding="utf-8") as f:
            return json.load(f)["size"]
    except Exception:
        return None


class Tracker:
    """Matches each frame against one keyframe; drift-free since it never chains frames."""

    def __init__(self):
        self.orb = cv2.ORB_create(N_FEATURES, fastThreshold=12)
        self.orb_frame = cv2.ORB_create(N_FEATURES_FRAME, fastThreshold=12)
        self.bf = cv2.BFMatcher(cv2.NORM_HAMMING)
        self.H_map2key = None
        self.kp, self.des = [], None

    def keyframe(self, gray):
        mask = None
        size = map_size()
        if self.H_map2key is not None and size:
            w, h = size
            quad = cv2.perspectiveTransform(np.float32([[[0, 0]], [[w, 0]], [[w, h]], [[0, h]]]),
                                            np.float64(self.H_map2key)).reshape(-1, 2)
            c = quad.mean(0)
            quad = c + (quad - c) * MASK_GROW
            mask = np.zeros(gray.shape, np.uint8)
            cv2.fillConvexPoly(mask, quad.astype(np.int32), 255)
        self.kp, self.des = self.orb.detectAndCompute(gray, mask)
        return len(self.kp)

    def track(self, gray):
        fail = {"type": "track", "ok": False, "H": None, "inliers": 0}
        if self.des is None or len(self.kp) < 8:
            return fail
        kp, des = self.orb_frame.detectAndCompute(gray, None)
        if des is None or len(kp) < 8:
            return fail
        good = [m[0] for m in self.bf.knnMatch(self.des, des, k=2)
                if len(m) == 2 and m[0].distance < RATIO * m[1].distance]
        if len(good) < MIN_INLIERS:
            return {**fail, "inliers": len(good)}
        src = np.float32([self.kp[m.queryIdx].pt for m in good])
        dst = np.float32([kp[m.trainIdx].pt for m in good])
        H, inl = cv2.findHomography(src, dst, cv2.RANSAC, RANSAC_PX)
        n = int(inl.sum()) if inl is not None else 0
        if H is None or n < MIN_INLIERS:
            return {**fail, "inliers": n}
        det = np.linalg.det(H[:2, :2])
        if not 0.1 < det < 10:                       # degenerate / mirrored solution
            return {**fail, "inliers": n}
        return {"type": "track", "ok": True, "H": H.tolist(), "inliers": n}


def decode(buf):
    return cv2.imdecode(np.frombuffer(buf, np.uint8), cv2.IMREAD_GRAYSCALE)


async def ws_track(request):
    ws = web.WebSocketResponse(max_msg_size=8 * 1024 * 1024)
    await ws.prepare(request)
    tr = Tracker()
    peer = request.remote
    st = {"t0": time.perf_counter(), "n": 0, "ok": 0, "proc": 0.0, "inl": 0, "bytes": 0}
    async for msg in ws:
        try:
            if msg.type == aiohttp.WSMsgType.TEXT:
                j = json.loads(msg.data)
                if j.get("type") == "keyframe":
                    tr.H_map2key = j.get("H_map2key")
            elif msg.type == aiohttp.WSMsgType.BINARY:
                kind, img = msg.data[:1], decode(msg.data[1:])
                if img is None:
                    await ws.send_json({"type": "track", "ok": False, "H": None, "inliers": 0})
                elif kind == b"K":
                    n = await asyncio.to_thread(tr.keyframe, img)
                    await ws.send_json({"type": "keyframe", "keypoints": n})
                else:
                    t = time.perf_counter()
                    rep = await asyncio.to_thread(tr.track, img)
                    rep["ms"] = round((time.perf_counter() - t) * 1000, 1)   # server processing time
                    await ws.send_json(rep)
                    st["n"] += 1; st["ok"] += rep["ok"]; st["proc"] += rep["ms"]
                    st["inl"] += rep["inliers"]; st["bytes"] += len(msg.data)
                    dt = time.perf_counter() - st["t0"]
                    if dt >= 2:
                        n = st["n"]
                        print(f"track {peer}: {n / dt:.1f} fps, proc {st['proc'] / n:.0f} ms, "
                              f"ok {100 * st['ok'] / n:.0f}%, inliers {st['inl'] / n:.0f}, "
                              f"frame {st['bytes'] / n / 1024:.0f} KB, {img.shape[1]}x{img.shape[0]}", flush=True)
                        st.update(t0=time.perf_counter(), n=0, ok=0, proc=0.0, inl=0, bytes=0)
        except Exception as e:                        # keep the socket alive on a bad frame
            print("track error:", e, flush=True)
            await ws.send_json({"type": "track", "ok": False, "H": None, "inliers": 0})
    return ws


async def api_proxy(request):
    url = API + "/" + request.match_info["tail"]
    body = await request.read()
    headers = {k: v for k, v in request.headers.items() if k.lower() in ("content-type", "accept")}
    try:
        async with request.app["http"].request(request.method, url, params=request.query,
                                               data=body or None, headers=headers) as r:
            data = await r.read()
            return web.Response(status=r.status, body=data,
                                content_type=r.content_type or "application/json")
    except aiohttp.ClientError as e:
        return web.json_response({"detail": f"API unreachable: {e}"}, status=502)


async def index(request):
    return web.FileResponse(os.path.join(HERE, "index.html"))


async def on_startup(app):
    app["http"] = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))


async def on_cleanup(app):
    await app["http"].close()


def ensure_cert():
    if os.path.exists(CERT):
        return
    os.makedirs(os.path.dirname(CERT), exist_ok=True)
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "30",
                    "-keyout", KEY, "-out", CERT, "-subj", "/CN=ainahack-dev",
                    "-addext", f"subjectAltName=IP:{LAN_IP},IP:127.0.0.1,DNS:localhost"], check=True)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    ensure_cert()
    app = web.Application(client_max_size=16 * 1024 * 1024)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    app.router.add_get("/ws/track", ws_track)
    app.router.add_route("*", "/api/{tail:.*}", api_proxy)
    app.router.add_get("/", index)
    app.router.add_static("/", HERE, show_index=False)
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(CERT, KEY)
    print(f"https://{LAN_IP}:{PORT}/map.html  (API proxied at /api -> {API}, tracking at /ws/track)", flush=True)
    web.run_app(app, host="0.0.0.0", port=PORT, ssl_context=ctx, print=None, access_log_format='%a "%r" %s')


if __name__ == "__main__":
    main()
