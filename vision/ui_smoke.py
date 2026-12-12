"""
ui_smoke.py — play one round of the phone page in headless Chrome, with a fake camera, and keep
a screenshot of every screen. No phone, no board: it checks the *flow* (screens, buttons,
Enruc's round, the question), not the vision.

What it does, against the servers that are already running (server.py on 8443 + the data API):
  Home -> Històries (fake camera) -> Encaixa! -> finger mode, tap the middle of the map until
  "Figura · Vegueria" is stable -> Enruc announces it on the camera -> Som-hi! -> story screen
  (text, his voice, no photos yet) -> "Estàs preparat?" -> first answer -> the place's photos.
Every step is a screenshot plus a line in log.txt; console errors and uncaught exceptions are
logged too, and make the run fail.

    .venv/bin/python vision/ui_smoke.py                       # child "Mireia Sala Costa"
    .venv/bin/python vision/ui_smoke.py --user "Pau Casals Vidal" --fig casteller
    .venv/bin/python vision/ui_smoke.py --user "Roger Valls Teixidor" --trips   # + a travel mission
    .venv/bin/python vision/ui_smoke.py --video map.mjpeg   # real map frames: auto-align, no Encaixa!
(map.mjpeg = concatenated JPEGs of a logged session, e.g. runs/<ts>_track/frames/*.jpg.)

It WRITES to the database like a real child would (stories heard, an answer, XP): use a test
child, not the one of the demo. Output: vision/runs/<YYYYMMDD-HHMM>_ui_smoke/.
Talks to Chrome through the DevTools protocol (websockets, already a dependency).
"""

import argparse
import asyncio
import base64
import json
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

import websockets

HERE = Path(__file__).resolve().parent
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PORT = 9333                       # DevTools port of the headless Chrome we start
W, H = 560, 940                   # the card's own maximum width (--appw), phone-like height


class Page:
    """Minimal DevTools client: evaluate JS, take screenshots, collect console errors."""

    def __init__(self, ws):
        self.ws, self.n, self.errors, self.pending = ws, 0, [], {}

    async def pump(self):
        """Read every message: replies go to their caller, console errors are kept."""
        async for raw in self.ws:
            m = json.loads(raw)
            if "id" in m and m["id"] in self.pending:
                self.pending.pop(m["id"]).set_result(m)
            elif m.get("method") == "Runtime.exceptionThrown":
                d = m["params"]["exceptionDetails"]
                self.errors.append("exception: " + d.get("exception", {}).get("description", d.get("text", "")))
            elif m.get("method") == "Runtime.consoleAPICalled" and m["params"]["type"] == "error":
                self.errors.append("console.error: " + " ".join(str(a.get("value", a.get("description", "")))
                                                                for a in m["params"]["args"]))

    async def call(self, method, **params):
        self.n += 1
        fut = asyncio.get_running_loop().create_future()
        self.pending[self.n] = fut
        await self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        return (await asyncio.wait_for(fut, 30)).get("result", {})

    async def js(self, expr):
        """Evaluate an expression in the page (awaiting promises); returns its JSON value."""
        r = await self.call("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        return r.get("result", {}).get("value")

    async def until(self, expr, timeout=20.0, step=0.25):
        """Wait until expr is truthy; returns False on timeout."""
        end = time.time() + timeout
        while time.time() < end:
            if await self.js(expr):
                return True
            await asyncio.sleep(step)
        return False

    async def shot(self, path):
        r = await self.call("Page.captureScreenshot", format="png")
        path.write_bytes(base64.b64decode(r["data"]))


async def trips_round(p, step, click, out: Path, log, user: str, veg: str):
    """
    The travel mode, after the board round (which unlocked `veg`, the vegueria it was played on):
    Home -> Viatges -> that region -> its first mission not done -> story -> "Puja la foto" ->
    a plain test JPEG goes into the picker (DevTools DOM.setFileInputFiles; a headless picker
    can't be clicked) -> the photo check rejects it: "Torna-ho a provar" -> a real photo of the
    place (data/photo_match/, Wikimedia Commons, api/eval_photo_check.py --fetch) -> Enruc's
    reaction -> back to the map: the region went up a stage.
    The page is a JS module (its variables are not reachable from here): everything is read from
    the DOM, and the stages from the data API. The test photo is deleted afterwards; its XP stays.
    """
    import cv2, numpy as np
    api = f"http://127.0.0.1:8000/assistant/enruc/{urllib.parse.quote(user)}/map"
    def state():
        """{mission id: image id or None} and the stage of `veg`, from the data API."""
        v = next(v for v in json.loads(urllib.request.urlopen(api).read())["vegueries"] if v["name"] == veg)
        return v["stage"], {m["id"]: m["image_id"] for m in v["missions"]}
    s0, before = state()
    mid = next(m for m, iid in before.items() if not iid)        # the mission the sheet opens
    exclude = Path(__file__).resolve().parent.parent / "data" / "photo_match"
    ex_file = exclude.parent / "photo_match_exclude.json"
    skip = set(json.loads(ex_file.read_text())) if ex_file.exists() else set()
    real = next((f for f in sorted((exclude / mid).glob("commons_*.jpg")) if f"{mid}/{f.name}" not in skip), None)
    jpg = out / "mission_test.jpg"                       # a plain test picture (no real photo needed)
    img = np.full((480, 640, 3), (90, 160, 220), np.uint8)
    cv2.putText(img, "ui_smoke", (150, 260), cv2.FONT_HERSHEY_SIMPLEX, 2.4, (255, 255, 255), 6)
    cv2.imwrite(str(jpg), img)
    log(f"     trips: {veg}, stage {s0} before")
    region = f"document.querySelector('#trips-svg path.reg[data-name=\"' + {json.dumps(veg)} + '\"]')"
    await click("#home-trips")
    if not await step("12_trips_map", "document.body.dataset.screen === 'trips' && "
                      "document.querySelectorAll('#trips-svg path.reg').length === 8", 15):
        return False
    await p.js(f"{region}.dispatchEvent(new MouseEvent('click', {{bubbles: true}}))")
    await step("13_trip_sheet", "!document.getElementById('trip-sheet').hidden", 5)
    log("     sheet: " + str(await p.js("document.getElementById('trip-stats').innerText.replace(/\\n/g, ' ')")))
    await p.js("[...document.querySelectorAll('#trip-missions button')].find(b => !b.classList.contains('done'))?.click()")
    if not await step("14_mission_story", "document.body.dataset.screen === 'tale' && "
                      "!document.getElementById('tale-story').hidden", 10):
        return False
    log("     mission: " + str(await p.js("document.getElementById('tale-head').innerText.replace(/\\n/g, ' · ')")))
    if not await step("15_mission_ready", "!document.getElementById('tale-ready').hidden && "
                      "!document.getElementById('tale-hint').hidden", 90):
        return False
    node = await p.call("Runtime.evaluate", expression="document.getElementById('missionfile')")
    await p.call("DOM.enable")
    await p.call("DOM.setFileInputFiles", files=[str(jpg)], objectId=node["result"]["objectId"])
    async def upload(path):
        node = await p.call("Runtime.evaluate", expression="document.getElementById('missionfile')")
        await p.call("DOM.setFileInputFiles", files=[str(path)], objectId=node["result"]["objectId"])
    rejected = await step("16_mission_nomatch", "document.getElementById('tale-go').innerText.includes('Torna-ho') && "
                          "!!document.querySelector('#tale-photos figure.nomatch')", 60)
    log(f"     plain picture rejected: {rejected} -- " + str(await p.js("document.getElementById('tale-say').innerText")))
    if real is None:
        log(f"     no photo of {mid} in data/photo_match/ (run api/eval_photo_check.py --fetch)")
        return False
    await upload(real)
    good = rejected and await step("17_mission_done", "document.querySelector('#bar button.ok')?.classList.contains('pulse')", 60)
    log(f"     {real.name}: " + str(await p.js("document.getElementById('tale-say').innerText")))
    s1, after = state()
    await click("#bar button.ok")                        # Viatges: back to the map
    good &= await step("18_map_again", f"document.body.dataset.screen === 'trips' && "
                       f"{region}?.classList.contains('s{s1}')", 15)
    log(f"     stage after: {s1} (map repainted: {good})")
    # Clean up the way a child would: reopen the mission, Esborra -> Segur que l'esborrem? -> Sí.
    await p.js(f"{region}.dispatchEvent(new MouseEvent('click', {{bubbles: true}}))")
    await p.until("!document.getElementById('trip-sheet').hidden", 5)
    await p.js("[...document.querySelectorAll('#trip-missions button')].find(b => b.classList.contains('done'))?.click()")
    gone = await step("19_reopened_with_photo", "!!document.querySelector('#tale-photos .tale-redo.del')", 15)
    await p.js("document.querySelector('#tale-photos .tale-redo.del').click()")
    gone &= await step("20_delete_sure", "!!document.querySelector('#tale-photos .tale-redo.del.yes')", 5)
    await p.js("document.querySelector('#tale-photos .tale-redo.del.yes').click()")
    gone &= await step("21_deleted", "document.querySelectorAll('#tale-photos figure').length === 0 && "
                       "document.getElementById('tale-go').innerText.includes('Puja la foto')", 15)
    s2, last = state()
    log(f"     deleted with Esborra: {gone}, stage back to {s2}, photo gone: {not last.get(mid)}")
    for m2, iid in last.items():                         # anything left over (a failed step): via the API
        if iid and before.get(m2) != iid:
            req = urllib.request.Request(f"http://127.0.0.1:8000/images/{iid}", method="DELETE")
            log(f"     deleted leftover test photo of {m2}: HTTP {urllib.request.urlopen(req).status}")
    return good and s1 > s0 and gone and s2 == s0 and not last.get(mid)


async def run(args, out: Path, log):
    """The round itself. Returns True if every step happened."""
    targets = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json").read())
    url = next(t["webSocketDebuggerUrl"] for t in targets if t["type"] == "page")
    async with websockets.connect(url, max_size=50_000_000) as ws:
        p = Page(ws)
        pump = asyncio.create_task(p.pump())
        await p.call("Runtime.enable")
        await p.call("Page.enable")
        # Without --video the fake camera shows Chrome's test pattern (no map): manual Align.
        q = {"tut": "0", "splash": "0", "user": args.user}
        if not args.video:
            q["autoalign"] = "0"
        await p.call("Page.navigate", url=f"{args.base}/?{urllib.parse.urlencode(q)}")
        ok = True

        async def step(name, cond, timeout=20.0):
            nonlocal ok
            good = await p.until(cond, timeout) if cond else True
            await p.shot(out / f"{name}.png")
            log(f"{'ok  ' if good else 'FAIL'} {name}")
            ok &= good
            return good

        click = lambda sel: p.js(f"(() => {{ const b = document.querySelector({json.dumps(sel)}); "
                                 f"if (b && !b.disabled) {{ b.click(); return true; }} return false; }})()")
        if not await step("01_home", "!document.getElementById('home-me').hidden"):
            return False
        # Finger mode (the fake camera has no coloured bases): the grown-ups panel's source switch.
        await p.js("document.getElementById('help').dispatchEvent(new PointerEvent('pointerdown'))")
        await asyncio.sleep(1.2)
        await p.js("[...document.querySelectorAll('#grown button')].find(b => b.textContent.includes('Detecció')).click()")
        await p.js("[...document.querySelectorAll('#grown button')].find(b => b.textContent.includes('Tanca')).click()")
        await click("#home-play")
        if not await step("02_setup", "document.body.dataset.screen === 'setup'"):
            return False
        if args.video:
            # Real map frames as the camera: auto-align must lock on its own, no tap.
            await step("03_play", "document.body.dataset.screen === 'play'", timeout=15)
            state = await p.js("document.getElementById('banner').textContent")   # module vars aren't global
            log(f"     auto-align: {state}")
        else:
            await click("#bar button.ok")                   # Encaixa!
            await step("03_play", "document.body.dataset.screen === 'play'")
        # Choose the figurine chip, then tap the middle of the camera window (inside Catalonia)
        # until the pair is stable and Som-hi! lights up.
        await p.js(f"[...document.querySelectorAll('#chips button')].find(b => b.textContent.toLowerCase()"
                   f".includes({json.dumps(args.fig)}))?.click()")
        tap = ("(() => { const v = document.getElementById('view'), r = v.getBoundingClientRect();"
               " v.dispatchEvent(new PointerEvent('pointerdown', {clientX: r.left + r.width * .5,"
               " clientY: r.top + r.height * .5, pointerId: 1, bubbles: true})); })()")
        for _ in range(20):
            await p.js(tap)
            if await p.js("!!document.querySelector('#bar button.ok') && !document.querySelector('#bar button.ok').disabled"):
                break
            await asyncio.sleep(0.4)
        if not await step("04_stable", "!document.querySelector('#bar button.ok').disabled", 5):
            return False
        log("     pair: " + str(await p.js("document.getElementById('name').innerText.replace(/\\n/g, ' ')")))
        veg = (await p.js("document.getElementById('name').innerText") or "").split("·")[-1].split("\n")[0].strip()
        # He announces the pair here, on the camera, before Som-hi!.
        await step("05_announce", "/T'explico|història|Has posat/.test(document.getElementById('enruc-bubble').innerText)", 20)
        log("     camera: " + str(await p.js("document.getElementById('enruc-bubble').innerText")))
        await click("#bar button.ok")                       # Som-hi!
        await step("06_tale_story", "document.body.dataset.screen === 'tale' && !document.getElementById('tale-story').hidden", 30)
        log("     story: " + str(await p.js("document.getElementById('tale-title').innerText")))
        no_photos = "document.querySelectorAll('#tale-photos figure').length === 0"
        await step("07_no_photos_during_story", no_photos, 1)
        # The story is read aloud to the end (headless plays audio); then "ready?" appears.
        if await step("08_ready", "!document.getElementById('tale-ready').hidden", args.story_timeout):
            await step("08b_no_photos_before_quiz", no_photos, 1)
            await click("#tale-go")
            if await step("09_quiz", "document.querySelectorAll('#enruc-quiz button').length >= 3", 10):
                log("     question: " + str(await p.js("document.getElementById('tale-q').innerText")))
                await asyncio.sleep(1)
                await click("#enruc-quiz button")
                # A first wrong tap asks to try again (the card turns red, no answer given):
                # then tap the next card still open. A second wrong tap closes the question.
                done = "document.querySelector('#bar button.ok')?.classList.contains('pulse')"
                await p.until(f"{done} || !!document.querySelector('#enruc-quiz button.wrong')", 30)
                if not await p.js(done) and await p.js("!!document.querySelector('#enruc-quiz button.wrong')"):
                    await step("09b_retry", "!document.querySelector('#enruc-quiz button:not(.wrong)').disabled", 15)
                    log("     retry: " + str(await p.js("document.getElementById('tale-say').innerText")))
                    await p.js("[...document.querySelectorAll('#enruc-quiz button')].find(b => !b.disabled && b.dataset.choice !== '-1')?.click()")
                await step("10_done", "document.querySelector('#bar button.ok')?.classList.contains('pulse')", 30)
                await step("10b_photos_at_the_end", "document.querySelectorAll('#tale-photos figure').length > 0", 15)
                await asyncio.sleep(1.5)
                await p.shot(out / "10c_photos_scrolled.png")
                log("     enruc: " + str(await p.js("document.getElementById('tale-say').innerText.replace(/\\n/g, ' / ')")))
        await click("#bar button.secondary")                # Casa
        await step("11_home_again", "document.body.dataset.screen === 'home'", 5)
        if args.trips:
            ok &= await trips_round(p, step, click, out, log, args.user, veg)
        pump.cancel()
        for e in p.errors:
            log("     " + e)
        return ok and not p.errors


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--user", default="Mireia Sala Costa", help="a TEST child (the run writes to the database)")
    ap.add_argument("--fig", default="gegant", choices=["casteller", "gegant", "llibre"])
    ap.add_argument("--trips", action="store_true", help="then play a travel mission on that vegueria")
    ap.add_argument("--video", help="MJPEG file of the real map as the fake camera: tests auto-align "
                    "(without it the page runs with ?autoalign=0 and the manual Align is tapped)")
    ap.add_argument("--base", default="https://localhost:8443", help="phone page URL (server.py)")
    ap.add_argument("--story-timeout", type=float, default=150, help="seconds to wait for the story to end")
    args = ap.parse_args()
    out = HERE / "runs" / (time.strftime("%Y%m%d-%H%M") + "_ui_smoke")
    out.mkdir(parents=True, exist_ok=True)
    (out / "config.json").write_text(json.dumps(vars(args), indent=1))
    lines = []
    def log(s):
        print(s); lines.append(s)
    prof = tempfile.mkdtemp(prefix="ui_smoke_")
    chrome = subprocess.Popen([CHROME, "--headless=new", f"--remote-debugging-port={PORT}", f"--user-data-dir={prof}",
                               f"--window-size={W},{H}", "--ignore-certificate-errors", "--hide-scrollbars",
                               "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
                               *([f"--use-file-for-fake-video-capture={Path(args.video).resolve()}"] if args.video else []),
                               "--autoplay-policy=no-user-gesture-required", "about:blank"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):                                 # wait for DevTools
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/version"); break
            except OSError:
                time.sleep(0.2)
        t0 = time.time()
        good = asyncio.run(run(args, out, log))
        log(f"{'PASS' if good else 'FAIL'} in {time.time() - t0:.0f} s -> {out}")
    finally:
        chrome.terminate()
        (out / "log.txt").write_text("\n".join(lines) + "\n")
    sys.exit(0 if good else 1)


if __name__ == "__main__":
    main()
