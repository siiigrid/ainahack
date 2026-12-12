# VISION.md — Computer vision methodology

How the vision part of Enruca't works, how we build it and how we measure it.
Product context is in `PROJECT.md`.

---

## 1. Goal and constraints

**Input:** live camera frames of a physical, **hand-drawn** map of Catalonia with (at most) one
figurine on it.
**Output:** one event per placement: *(figurine ∈ {casteller, gegant, llibre}, vegueria)*.

Constraints:

- **Real time:** 5–15 processed fps; a few hundred ms from placement to confirmed event.
- Runs on a **PC server**; the phone only captures and sends frames (on-device later).
- **Handheld phone:** the camera moves, so the map is detected on **every frame**.
- **No printing:** everything on the map and the bases is drawn or crafted by hand.
- **Demo robustness beats elegance:** variable light, hand in frame, oblique camera, noisy Wi-Fi.
- MVP: **vegueries as regions** (8 large regions, each bigger than a figurine base),
  3 figurines, one figurine on the map at a time.

## 2. Decomposition

Three independent sub-problems, each debuggable on its own:

1. **Map:** where is the map in the frame → homography camera ↔ map.
2. **Figurine:** which figurine, and where is its **contact point** with the map.
3. **Vegueria:** which vegueria contains that contact point → label-mask lookup.

Plus **temporal stability** (don't fire on single frames) and the **server** around it.

## 3. Physical setup (as built)

- **Map:** EVA foam cut along Catalonia's outline (≈ 40 cm wide), textured with plaster and
  painted **yellow-green**, the vegueria borders inked as **thick black lines**, lying on a
  **black board**. There is no design file and no marker: the map is found by its silhouette
  (§5). Matte paint; avoid glare.
- **Map frame:** Catalonia's real outline (Idescat comarca polygons, equirectangular at lat0
  41.7°), 1000 × 981 px, built by `make_map_geometry.py` → `assets/map_geometry.json`
  (outline, comarca and vegueria rings), `assets/vegueries_mask.png` (label mask, IDs 1–8,
  0 = outside) and `assets/vegueries.json` (`id → {slug, name}`). The physical map is a
  freehand copy, so the fit is approximate (borders within a few % of the map).
- **Figurines:** fully painted in one saturated colour, ≤ 5 cm tall on a flat base:
  **cyan → casteller, royal blue → llibre, magenta/fluorescent pink → gegant** (§6). The map
  must not use these colours.
- **Phone:** handheld, portrait, from the child's side; the PC runs the server (§10).

## 4. Coordinate frames

Always state which frame a point is in:

| Frame | Meaning |
|---|---|
| **camera** | pixels of the incoming frame (after resizing to the processing size) |
| **map** | pixels of the reference image / label mask (identical size) |

`H_cam2map` maps camera → map; `H_map2cam` is its inverse (for the debug overlay).
Valid only for points **on the map plane** — that's why we use the base, not the figurine body.

## 5. Map detection

### What runs today, in one paragraph

On Setup the phone sends frames; the server segments the yellow-green map from the black board,
fits Catalonia's outline to that silhouette (`pipeline.autoalign_silhouette`, ~55 ms) and, after
two agreeing fits, takes that frame as the **keyframe** with the fit as its map → image
homography. From then on every frame is matched to the keyframe with ORB (`KeyframeTracker`),
the phone smooths the result, and the coloured bases (§6) are located on the map plane → label
mask → vegueria → `Stability` (§9) → events. If auto-align does not lock in 6 s, the child fits
the red map by hand (*Encaixa!*) and everything else is the same.

### 5.0 How it got here (iterations)

The map was first a freehand drawing on peach EVA foam, cut out along Catalonia's outline, on a
brown/white board (finished, painted and inked on 2026-12-12). Iteration 1 skipped automatic
detection:

- **Map frame** = the Idescat comarca polygons (`stuff/divisions-comarques.json`) projected
  equirectangularly (lat0 41.7°), 1000 × 981 px. `make_map_geometry.py` writes
  `assets/map_geometry.json` (comarca + vegueria rings, outline, 8 landmarks),
  `assets/vegueries_mask.png` and `assets/vegueries.json`.
- **Align (iteration 2, now the fallback):** on the phone (`client/index.html`, served by `server.py`
  over HTTPS) the red map overlay is fitted to the drawing by dragging / pinching / rotating,
  then *Align* fixes `H_guide` (map → img). Tested by the team: much easier than landmarks.
- **Tracking:** the frame at *Align* is the **keyframe**. The phone streams 640-px JPEG frames
  over `/ws/track` (next frame only after the reply: latest frame wins); the server
  (`pipeline.KeyframeTracker`: ORB 1500 + ratio test + RANSAC, ≥ 25 inliers) returns
  `H_key2cur`, and the phone uses `H = S⁻¹·H_key2cur·S·H_guide`. Always matching the same
  keyframe = no drift; handles rotation and translation (a gyroscope would only see
  rotation). Logged in `runs/<ts>_track/`. On the real map photo with simulated hand motion:
  30/30 frames tracked, < 1 px error, ~3 ms round trip on localhost.
- **Iteration 3 (anti-flicker):** first real sessions tracked 50–91 % of frames with
  borderline inliers (median 25–66) → visible jitter. The phone now smooths the tracked H with
  a **One-Euro filter** on the 4 projected map corners (min cutoff 0.3 Hz, beta 0.01: still
  jitter ÷3, ~11 px lag at 200 px/s) plus an **outlier gate** (jumps > 15 % of map size ignored
  unless repeated 3×). RANSAC → MAGSAC (same success rate on real frames). The red map is shown
  only while aligning; after Align only the name (+ fingertip dot), with a **Debug** toggle.
  Tried and **rejected** (flag `USE_MAP_MASK`, off): restricting keyframe features to the map
  region — on the real sessions 57/104 frames tracked with a tight mask vs 69/104 without
  (the table is ~coplanar and textured; moving people are already rejected by RANSAC).
  Every received frame is now logged (`runs/<ts>_track/frames/`) for offline replay.
- **Figurines (iteration 4):** after Align the phone has a **Bases | Finger** toggle.
  *Bases* (default): the server detects the coloured bases on every tracked frame (§6) and
  feeds the events itself; the phone shows "Figurine · Vegueria". *Finger* (fallback): the
  figurine is chosen with chips in the app and placed by pointing (below).
- **Iteration 5:** last good H reused ≤ 1 s when the camera barely moved (hand over the map);
  2+ figurines → popup "Posa només una figura al mapa" + events frozen; observations ≤ 10/s
  (§6, §9, §13).
- **Iteration 6 (OK button):** `placed` also fires while the figurine is still in the hand
  (session 20261211-234725), so the phone does not start the story on its own any more. Once
  "Figurine · Vegueria" is stable, the child presses **OK**: the CV pauses (no frames, no obs;
  the `/ws/track` socket stays open, so the keyframe is kept and the server emits nothing, no
  `removed`), the live camera keeps showing, and the story plays. **Nova figura** resumes the
  CV without re-aligning. Phone-only: the §11 contract is unchanged (while paused, no `status`
  either). With Enruc (default; `?enruc=0` = plain story) OK triggers `/assistant/enruc/place`
  (announce → story → question), and his state poll and idle remarks keep running while
  paused. Contact point = the foot, not the centroid (§6 step 4).
- **Pointing:** MediaPipe Hands (in the phone browser) gives the index fingertip →
  `H^-1` → map px → point-in-polygon → vegueria + comarca name, shown after 5 stable frames.
  Outside Catalonia nothing is observed (the fingertip dot turns grey).
- **Iteration 7 (auto-align, default):** the child no longer fits the red map. The finished map
  (2026-12-12) is **yellow-green paint on a black board**, so its silhouette is trivial to
  segment. On Setup the phone sends `b"A"+JPEG` frames on `/ws/track`;
  `pipeline.autoalign_silhouette` segments the paint (HSV), fits Catalonia's outline to it
  (rotation sweep on mask moments → ECC homography, coarse to fine, 400-px template) and accepts
  it if IoU ≥ 0.85 and the quad passes `check_homography`. Two consecutive fits must agree
  within 100 map px (was 50: hand shake gave 54–70 px between correct fits; 2.0 → 0.4 s to lock on session 100713); then **that frame becomes the keyframe** with the fit as its guide (same
  state as *Align*; `meta.json` `"align": "auto"`, attempts in `autoalign.csv`). No lock in
  6 s → the manual Align comes back ("A mà" skips to it at once; "Mapa" retries auto).
  `?autoalign=0` (phone) / `--no-autoalign` (server) = manual only. Measured
  (`eval_autoalign.py`, `runs/20261212-0905_autoalign_eval`, this Mac): **8/8 photos** and
  **175/208 frames** of a phone session found — the 33 misses are frames with no map in view
  (correct refusals); **55 ms median** per fit at 640 px; IoU 0.883–0.909 on the real map vs
  ≤ 0.77 for other green shapes (triangle, rectangle, circle). As an independent check, SIFT
  against a rectified reference photo (`make_reference.py`) agrees within **5 px median**
  (0.5 % of map width) where it works — but it works only on 4/8 photos and 10/208 frames (the
  plaster relief changes with angle and light), so it is **not** used at runtime. Accuracy is
  bounded by the freehand cut: the outline is a fit to the silhouette, not to the painted
  ridges (vegueria borders land within a few % of the map). Browser end-to-end
  (`ui_smoke.py --video`, real frames as the camera): locks on the 2nd frame, round passes.
  First real test (session `20261212-091335`) failed: the phone page was new but server.py on
  8443 was still the old process (no "autoalign" reply → stuck). Fixes: give-up timer
  independent of replies; a small closing (`SIL_CLOSE_FRAC`) for the freshly inked black
  vegueria lines. Replay: frames with no arm over the map pass (IoU 0.85–0.91); with an arm
  across the map the fit drops to 0.69–0.84 and is rejected (correct: aim before placing).
  Second real test (sessions `100151`, `100220`): server.py was STILL the 05:16 process, so
  auto-align never ran (replay with the new code: `100151` locks on its first frame, IoU 0.91).
  Now `/health` returns `"autoalign": true` and the phone checks it first: an old or
  `--no-autoalign` server gets the manual Align at once, and the grown-ups panel says
  "reinicia server.py". The startup banner prints `Auto-align: ON/OFF`. **After every pull,
  restart server.py.**
- *Tap 8 landmarks* (`POST /api/calibration`, iteration 1) is still in the code but hidden:
  too fiddly in practice.
- Next if needed: gyro as a predictor between server replies; a second keyframe when the view
  changes a lot; silhouette re-fit as a tracking-loss recovery (55 ms: could run per frame).

Rejected along the way (details in the git history): ArUco corners or colour dots drawn on
the map (no printing, and a child would cover them); tapping 8 landmarks (too fiddly, still
reachable from the grown-ups panel); SIFT against a reference photo of the finished map (the
plaster relief changes with angle and light: 4/8 photos, 10/208 frames, `eval_autoalign.py`).

## 6. Figurines: coloured bases (implemented, iterations 4–6)

**Why the base, not the figurine:** the homography is exact only for points on the map plane.
A tall figurine seen at an angle projects onto the wrong place; its flat base does not. The
colour answers *which*, the base centre answers *where*.

**Colours** (`pipeline.BASE_COLOURS`, OpenCV hue = degrees/2). Map paint (greens, browns,
ochre), peach foam and skin all live at hue < ~80 or > 170; the bases use the free part of the
wheel. Saturated, matte paper; fluorescent is best.

| Figura | Paper | Hue centre | Band |
|---|---|---|---|
| casteller | cyan / turquoise | 93 | 80–104 |
| llibre | deep / royal blue | 115 | 104–128 |
| gegant | magenta / fluorescent pink | 160 | 145–170 |

Avoid for bases: green, brown, beige, ochre, yellow, orange, red, peach, violet (gap 128–145,
kept free). Pink was capped at 170 after replaying the real sessions: sunlit knuckles reach
hue 175–177 (§13 numbers). The test "cyan" paper measured hue 84–86, close to the band's lower
edge (80), and green map paint lies just below it: **prefer a bluer cyan (hue ≈ 90–100)**.

**Fully coloured figurines** (decided 2026-12-11): each figurine is painted entirely in its
colour, ≤ 5 cm tall on a 3–4 cm base, and uses no other base colour. The bigger blob helps
detection; the body seen at an angle smears ≤ ~5 cm away from the base on the map plane, so
the size/shape limits were relaxed (below). The contact point is **not** the blob centroid
(on the real map, session 20261211-234725, the centroid sat on the top of the gegant): it is the
foot, step 4.

**Per frame with a homography** (`pipeline.detect_bases`, server side, camera = track px). If
tracking failed, the last good homography is reused for ≤ 1 s, but only when phase correlation
says the camera barely moved (≤ 3 % of the width), shifted by that motion
(`pipeline.HeldHomography`; blind reuse was measured to mislocate pieces when the phone moved).
1. HSV; candidate pixels = S ≥ 110, V ≥ 50, hue in any band; restricted to the projected map
   outline (+4 % margin); open 3×3, close 7×7.
2. Each contour is projected to the **map plane** to measure it independently of distance and
   tilt: equivalent diameter 1.5–8 cm (base 3–4 cm + smeared body, or partly hidden; map
   40 cm wide = `MAP_WIDTH_CM`), elongation ≤ 3.5, thickness ≥ 1 cm (largest inscribed
   circle; a painted river is ~0.5 cm), solidity ≥ 0.6 (rejects rivers, edges) — **llibre
   ≥ 0.3**: lying flat, its blue cover has a beige picture open to one edge, so the blue is a
   "U" (session 20261212-002146: solidity median 0.52 on the missed frames). Replay: llibre
   frames detected 565 → 832 of 1088, same vegueries, placements up to 9 s earlier; gegant
   session unchanged (1096 → 1101).
3. Class = nearest hue centre to the blob's median hue, if inside that band.
4. Contact point = the **foot** (iteration 6). Assumes the phone in portrait, held from the
   child's side, so the body projects "up" in the image and the lowest blob pixels are the
   front edge of the foot: median of the lowest 10 % of the blob pixels (camera px,
   `CONTACT_BOTTOM_FRAC`) → map px, then a step of 1.5 cm (`FOOT_RADIUS_CM`) towards the blob
   centroid on the map plane, never past it (a flat disc ends at its centre). Replay of
   20261211-234725: the point moved 0.95 cm (median; p95 1.4 cm) towards the camera, the same 6
   `placed` events. → vegueria by majority in a 0.6 cm disc of the label mask (§8). **Only pieces inside the map count:** if the contact point is not inside a
   vegueria the detection is dropped (no name, no popup, no event). The 4 % search margin
   only keeps a piece straddling the cut-out edge in one blob.
5. **One figurine at a time:** `figures_on_map` = number of *distinct* colours detected (two
   fragments of one figurine never count as two). With ≥ 2 the events **freeze** (no
   observation: nothing placed, the current placement kept) and the phone shows
   "Posa només una figura al mapa" (after 3 replies in a row; hidden after 5 without).
6. Otherwise observation `(figura, vegueria)` of the largest blob → `Stability` (§9), at most
   10/s (`OBS_PERIOD_S`; the phone sends ~30 frames/s) → events.

**No colour calibration in the app** (decision: it must just work). Presets are tuned offline:
`replay_bases.py runs/<ts>_track` replays a logged session and reports detections per colour,
map pixels passing each preset, a hue histogram (`hue_hist.png`) and the events it would fire.
To test a figurine live without the app modes (OK, stories, Enruc, finger), open
**`https://<pc-ip>:8443/test`** (`client/test.html`): Align + tracking + detection only, with
`figura · vegueria · Ø · hue · sat` on each detection, % of the last 100 frames per figurine
and the last `placed`/`removed`. Sessions are logged like the main page, so they can be replayed.

Cons: venue light colour and map inks of similar hue. Mitigation: the colour rules above,
replay-based tuning, Option B as verification later.

### 6.1 Figurine options considered (A chosen first)

| Option | Which figurine | Where | Why not first |
|---|---|---|---|
| **A. Coloured bases** | base colour | base centre, exact | — chosen: no data, no training |
| B. Difference vs empty map + classifier (§7) | CLIP/DINOv2 + logistic regression | still needs the base | ~30 photos/class, fragile to shadows; later as a check on A |
| C. Object detector (YOLO nano) | trained | box ≠ contact point | hundreds of labelled images; overkill for 3 objects |
| D. Hand-drawn ArUco on the base | marker ID | exact | hidden by the figurine; ~6 px/cell at 640 px |
| E. Base shape (circle/square/triangle) | shape | centre | figurine hides the outline |
| F. Manual selector + finger/tap | chosen in the app | fingertip | implemented as the **fallback** (Finger mode) |

## 7. Option B (not built): classifier on top of the bases

Idea kept for later: warp the frame to the map plane, difference against the empty map, crop
the blob and classify it with frozen embeddings (CLIP/DINOv2) + logistic regression, as a check
on the colour. Needs ~30 photos per class; the coloured bases have been enough so far.

## 8. Vegueria lookup

`label = mask[y_map, x_map]` → `vegueries.json`. Robustness:

- Sample a small disc (radius ≈ a few mm on the map) and take the **majority label**.
- Ignore label 0 (outside): keep the previous vegueria or report none.
- Optional cross-check (if the illustrators paint vegueries in flat distinct colours): sample a
  ring of pixels just outside the base and compare with the expected fill colour.

## 9. Temporal stability

Implemented in `pipeline.Stability` (config `pipeline.STABILITY`, logged in each session's
`meta.json`). Input: one observation per frame, ≤ 10/s: the key **(figura, vegueria)** or
none. "Same vegueria" below means the same key.

- Observations are throttled to 10/s on the server in Bases mode (the phone sends ~26–30
  frames/s; without the throttle N = 8 was ≈ 0.27 s). Finger mode: the phone sends ≤ 10/s.
- **Placed:** the same vegueria in **N = 8** consecutive observations (≈ 0.8 s).
- **Hysteresis:** once confirmed, switching to another vegueria needs **M = 8** consecutive
  observations of it → `removed` (old) then `placed` (new). Border flicker never fires.
- **Removed:** **K = 10** consecutive empty observations (≈ 1 s), or the phone disconnects.
- **Cooldown:** after `removed` of v, a new `placed` of v waits until **T = 3 s** have passed
  (stops the narration re-triggering on/off). Other vegueries are not delayed.

## 10. Real-time server (`server.py`)

```
Phone (client/index.html, HTTPS 8443) ──/ws/track: "A"/"K"/"F" + JPEG 640 px──▶ server.py
   auto-align ("A") → keyframe → per frame: tracking (ORB vs keyframe) → coloured bases
   → vegueria → Stability → events on /ws/events; JSON reply per frame (H, bases, counts)
```

- **Latest frame wins:** the phone keeps at most 2 frames in flight and only sends the next
  after a reply, so latency never grows (~26–30 frames/s on a laptop over Wi-Fi).
- Endpoints: `/` (phone page), `/test` (figurine test page), `/app/` (web app), `/health`
  (`autoalign` flag), `/ws/track`, `/ws/events`, `/api/*` and `/api/assistant*` proxied to the
  data API (port 8000), `/api/calibration` (landmarks, grown-ups panel).
- **HTTPS is mandatory** for the phone camera and microphone: a self-signed certificate is
  generated on first run (`certs/`). Accept the warning once on the phone.
- Every session is logged to `runs/<ts>_track/` (raw frames, `track.csv`, `bases.csv`,
  `autoalign.csv`, `events.jsonl`, `meta.json`, an overlay every 20 frames) for offline replay.
- **After every pull, restart `server.py`:** the phone page is read from disk, the server
  code is not.

## 11. Event contract (agreed with the team — change only by agreement)

Agreed with the team on 2026-12-11 (region field = `vegueria`).
Subscribe to **`wss://<server-ip>:8443/ws/events`** (server → client only, JSON text):

```json
{"type": "placed",  "figura": null, "vegueria": "ponent", "confianza": 0.93,
 "frame_id": 1234, "ts": 1797012718.098}
{"type": "removed", "figura": null, "vegueria": "ponent", "frame_id": 1301, "ts": 1797012722.103}
{"type": "status",  "map_visible": true, "fps": 12.4, "figures_on_map": 1}
```

- `vegueria` = slug from `assets/vegueries.json`: `alt-pirineu-i-aran`, `barcelona`,
  `camp-de-tarragona`, `catalunya-central`, `comarques-gironines`, `ponent`, `penedes`,
  `terres-de-lebre`.
- `figura` ∈ {`casteller`, `gegant`, `llibre`}: from the base colour (Bases mode) or from
  the chip chosen in the app (Finger mode). `null` only from an old client that sends no
  figurine. Changing the figurine on the same vegueria = `removed` + `placed`.
- `confianza` ∈ [0, 1]: fraction of the last N observations that agreed.
- `status` about once per second while a phone tracks; `map_visible` = good tracking in the
  last second; `fps` = tracking replies per second; `figures_on_map` = distinct figurines
  seen (max over the last 0.5 s). **≥ 2 → show "place only one figurine"**; events are frozen
  meanwhile. *(Added 2026-12-11, additive: clients that ignore it keep working.)*
- **Mock mode:** `python server.py --mock` loops a scripted sequence (all 3 figurines on
  several vegueries, a placement every ~5 s) on the same endpoint, no camera needed.
  `python events_listen.py` prints the stream.

## 12. Debug overlay

On the phone: grown-ups panel → *Capes de proves* draws the tracked map outline, the
detections and the tracking stats. In the logs: every 20th frame is saved with the keyframe
border, the bases and `figura/vegueria`.

## 13. Evaluation

Test set: short handheld recorded videos with known ground truth per segment (which figurine,
which vegueria, when placed/removed). Vary light (daylight, warm indoor, dim), camera angle
(top-down → ~45°), distance, hand occlusion and positions near vegueria borders.

Metrics (logged per run in `runs/`):

| Metric | Target (MVP) |
|---|---|
| Correct vegueria on confirmed events | ≥ 95 % |
| Correct figurine on confirmed events | ≥ 98 % (A), ≥ 90 % (B) |
| Time from placement to `placed` event | < 1 s |
| False events per minute (no change happening) | ≈ 0 |
| Processing fps on the demo PC | ≥ 10 |
| End-to-end latency phone → event | measured, reported |

Targets are a starting point; report the real numbers either way.

**Bases, first numbers (2026-12-11, replay of 2 real sessions with no bases on the map, 1,613
frames, current peach foam map):** 0 false events; 1 frame with a false pink blob (after
capping pink at hue 170; 20 frames before, all sunlit knuckles); detector 10–12 ms median,
14 ms p95 per frame on this Mac. Synthetic tests (satellite-style map, 3 colours × 4
vegueries): all correct. **Not yet measured: detection with real paper bases.**
Also visible in the replay: session 185813 tracked only 26 % of its frames (session 185354:
99 %). Bases are only detected on tracked frames, so poor tracking = missed bases.

**Paper bases on a blank test sheet (2026-12-11, 3 sessions, 3,422 frames, ~26–30 frames/s):**
colours never confused (casteller hue 84–86, llibre 108–114, gegant 162–166). Misses were
mostly **tracking loss**: only 1,390 frames (41 %) tracked. The sheet is almost blank white paper
(14–24 inliers vs 25 needed), and the hand covers the features while placing a piece. Lowering the
inlier threshold to 12–24 gave H off by a median of 13–175 px (rejected). Reusing the last H
blindly for 1 s: detection frames 1,044 → 1,563, but it produced a false event (stale H after
the phone moved). With the motion check (current): 1,044 → 1,435 frames with a detection
(+37 %), no extra events. Some 2-figurine frames come from a **wrong H accepted by the tracker**
(≥ 25 inliers on the blank sheet) that pulls spare pieces beside the map into the map region.
The painted map should track far better; **re-measure on it**.
With the inside-only rule: 68 frames with a detection lost to pieces outside the map (1,435 → 1,367
frames); 2-figurine frames 102 → 95. The remaining ones are real (two pieces on the map, session
211224) or come from the wrong-H frames above, which the inside-only rule cannot fix.

## 14. Tests (`pytest` in `vision/`, all synthetic and seeded)

- `test_autoalign.py`: silhouette fit under random rotation and tilt, refusal of non-map green
  shapes, the `"A"` socket flow, `/health`.
- `test_tracking.py`: keyframe tracking under known handheld motion, the `/ws/track` round trip.
- `test_bases.py`: coloured bases on a painted map, contact point, vegueria, "only one figurine".
- `test_events.py`: the stability state machine and the event contract (§11).
- `test_homography.py`: homography checks and the reference feature matcher.
- `test_calibration.py`: the landmark fallback; `test_travel_map.py`: the Viatges map regions.
- `test_client_*.py`, `test_ask_js.py`, `test_web_ui.py`, `test_mic.py`: the phone page and the
  voice loop (static checks; the JS ones need `py_mini_racer`).
- End to end: `ui_smoke.py` plays a full round in headless Chrome (`--video` = real map frames
  as the camera, to test auto-align).

## 15. Files (flat)

```
assets/             map geometry, label mask, vegueries, Enruc art, travel map, reference photo
client/             index.html (phone page), test.html (figurines only), ask.js + mic.js (voice)
pipeline.py         auto-align, tracking, bases, vegueria lookup, stability
server.py           HTTPS + WebSockets, proxies to the data API, mock mode, session logs
make_map_geometry.py  map frame from the Idescat polygons
make_reference.py   rectified photo of the finished map (only for eval_autoalign.py)
fit_travel_map.py   fits our vegueria borders onto the travel-map drawing
eval_autoalign.py   auto-align vs SIFT on photos and logged sessions
replay_bases.py     re-run tracking + bases on a logged session
eval_mic.py, events_listen.py, make_ui_preview.py, ui_smoke.py, synth.py   tools and test data
tests/              pytest
runs/, data/        logs, photos (git-ignored)
```

## 16. Status (2026-12-12)

Done: mock mode; map frame + mask; keyframe tracking; coloured bases with replay-tuned presets;
stability + events; OK button and story pause; auto-align with manual fallback; finger mode as
fallback. Measured on the finished map: auto-align locks in 0.4–2 s, tracking 90–100 % of
frames, vegueries correct on every checked placement (§5.0, iteration 7).

## 17. Risks specific to vision

| Risk | Mitigation |
|---|---|
| Auto-align does not lock (arm over the map, map out of frame, odd light) | Manual Align after 6 s ("A mà" at once); aim before placing a figurine |
| Old `server.py` after a pull | `/health` check: the phone goes straight to manual Align; restart the server |
| Base colour shifts under venue light | Saturated, well-separated hues; `replay_bases.py` to re-tune presets |
| Map repainted | Check `MAP_PAINT_*` with `eval_autoalign.py` on new photos |
| Tracking lost while placing (hand over the map) | Last good H held ≤ 1 s if the camera barely moved; events wait |
| Network / HTTPS | Own hotspot; certificate accepted on the phone before the demo |

## 18. Backlog

- Silhouette re-fit as tracking-loss recovery (55 ms: could run on every lost frame).
- Option B (§7) as a check on the colour; a small detector if several figurines at once.
- Foot point from the true vertical instead of "lowest in the image" (§6 step 4).
- Server-side sanity gate on the tracked H (like the phone's 15 % jump gate).
- Run on the phone (OpenCV.js) so no PC is needed.

## 19. Glossary

- **Homography:** 3×3 transform between two views of a plane (camera ↔ map).
- **Label mask:** image where each pixel value is a vegueria ID.
- **Contact point:** where the figurine touches the map; the point we project.
- **Map frame:** pixel coordinates of the reference image / mask.
- **Silhouette:** the yellow-green map segmented from the black board (§5.0, iteration 7).
