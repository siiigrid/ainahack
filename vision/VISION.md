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

## 3. Physical setup (decide with the team first — it affects everyone)

- **Map:** hand-drawn/crafted, at most **40 × 60 cm**, matte surface (no glossy paint or
  lamination: glare), flat on a rigid board. There is **no design file**.
- **Map cue:** something on the map that lets us find it in every frame. To be decided by
  the **spike** (§5.1). Candidates, from least to most visible: none (dense drawn texture),
  4–5 small colour dots, hand-drawn ArUco corners. Vision gives the illustrators a
  **drawing spec** once the spike has decided.
- **Reference image:** a flat top-down photo of the **finished** map, rectified from its 4
  corners to a fixed size (e.g. 1500 × 1000 px, 60:40) = the **map frame**
  (`make_reference.py`). If anyone draws on the map afterwards, redo it.
- **Label mask:** a PNG of the same size as the reference image, made by clicking one polygon
  per vegueria on the reference (IDs 1–8, 0 = outside / sea). `vegueries.json` maps
  `id → {slug, name}`.
- **Figurine bases:** each figurine stands on a thin flat **coloured disc** (≈ 3–4 cm,
  ≤ 3 mm thick), one saturated, matte colour per figurine: **cyan → casteller, royal blue →
  llibre, magenta/fluorescent pink → gegant** (§6). The map is ≈ 40 cm wide and painted like a
  satellite map (greens, browns, ochre) on peach foam: it must **not use the base colours**.

## 4. Coordinate frames

Always state which frame a point is in:

| Frame | Meaning |
|---|---|
| **camera** | pixels of the incoming frame (after resizing to the processing size) |
| **map** | pixels of the reference image / label mask (identical size) |

`H_cam2map` maps camera → map; `H_map2cam` is its inverse (for the debug overlay).
Valid only for points **on the map plane** — that's why we use the base, not the figurine body.

## 5. Map detection

### 5.0 Current implementation (iteration 1 — what runs today)

The physical map is a freehand drawing on peach EVA foam, **cut out along Catalonia's outline**
and laid on a brown/white board. Iteration 1 skips automatic detection:

- **Map frame** = the Idescat comarca polygons (`stuff/divisions-comarques.json`) projected
  equirectangularly (lat0 41.7°), 1000 × 981 px. `make_map_geometry.py` writes
  `assets/map_geometry.json` (comarca + vegueria rings, outline, 8 landmarks),
  `assets/vegueries_mask.png` and `assets/vegueries.json`.
- **Align (iteration 2, current):** on the phone (`client/index.html`, served by `server.py`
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

The subsections below are the earlier, printed-map design, kept for reference.

### 5.1 Spike: choose the map cue by measurement

The map is hand-drawn and the phone handheld, so no cue is a safe assumption. Before
committing, run `spike_map_cues.py` on a **rough test sheet at real size** (40 × 60 cm) with:
a densely drawn area, 5 colour dots (≈ 2 cm), 4 hand-drawn ArUco (`DICT_4X4_50`, IDs 10–13;
two at 4 cm, two at 5 cm; copy the bit grids from `make_markers.py` output onto squared paper)
and the 3 candidate base discs. Record ~1 min handheld videos at ~50 cm in 3 lightings
(daylight, warm indoor, dim), with the hand entering and angles from top-down to ~45°.

For each cue × processing size (640, 960 px), log the valid-homography rate, inliers,
reprojection error (map frame) and ms/frame; plus HSV separability of base colours vs map inks
vs skin. **Decision rule:** the least visible cue with valid H on ≥ 95 % of frames where its
cue is not occluded, median reprojection error < 1 % of the map width, and ≤ 60 ms/frame on
the demo PC.

Pixel budget, for sizing: 60 cm in frame at 640 px ≈ 0.9 px/mm (≈ 1.4 px/mm at 960 px). A
4 cm ArUco (6 × 6 cells) gets ≈ 6 px per cell at 640 px — marginal when oblique.

### 5.2 Candidate cues

- **Markerless (features):** SIFT/ORB keypoints of the reference image vs the frame, ratio
  test, `cv2.findHomography(..., cv2.RANSAC)`. Only works if the map is drawn with dense
  texture (lettering, small drawings, hatching); flat colour fills fail.
- **Colour dots:** 3 dots of one colour + 1 of an odd colour (fixes orientation) + 1 spare
  for redundancy. HSV segmentation → dot centres → homography. With only 4 points there is no
  residual, so always use the 5th dot and check convexity and aspect ratio.
- **Hand-drawn ArUco:** `cv2.aruco.ArucoDetector`, IDs 10–13, 4 corners each.

### 5.3 Common safeguards (whatever the cue)

- With fewer points than needed, reuse the last homography for up to ~1 s, then report
  `map_visible: false`.
- Sanity checks: reprojection error below a threshold; projected map quad is convex, has the
  right aspect ratio and is not absurdly small.
- Rejected: **sheet outline only** and **tap corners once + optical-flow tracking** — both
  break with a hand over the edge, background clutter or drift.

## 6. Option A — coloured bases (implemented, iterations 4–5)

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

## 7. Option B — classifier + difference against the empty map

1. **Reference capture:** at session start (or on request), capture the empty map and warp it
   to a canonical top-down view with `H_cam2map` (lower resolution, e.g. 800 px wide).
   Use a photo of *our* map under *our* light.
2. **Per frame:** warp the current frame to the same canonical view; compute the difference in
   LAB (or HSV), blur, threshold, morphological open/close.
3. **Blob:** largest connected component within area limits → candidate figurine.
   Ignore blobs touching the frame edge (usually the hand/arm).
4. **Classification:** crop the blob region (from the original frame for detail) and classify
   with **frozen embeddings (CLIP or DINOv2) + logistic regression or kNN**. Classes:
   `casteller`, `gegant`, `llibre`, `none` (hand, empty, other). Reject below a confidence
   threshold.
5. **Position:** do not use the blob centroid (a tall figurine smears away from the camera in
   the top-down view). Use the coloured base inside the blob (as in §6); fallback: the blob
   point closest to the camera's projected position.
6. **Vegueria:** same lookup as Option A (§8).

Data: ~20–30 photos per class to start (more for `none`), varied angle, distance, light and
position; recorded as short videos and sampled. Fixed seed for the split. Store embeddings so
retraining is seconds.

Known failure modes: two figurines at once, strong shadows, big light changes after the
reference capture (re-capture), very oblique camera, hand covering the figurine.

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

## 10. Real-time server

```
Phone browser (getUserMedia) ──WebSocket, binary JPEG ~640 px, q≈70, 10–15 fps──▶
   FastAPI server: keep only the LATEST frame (drop old ones, no queue)
   → pipeline (map → figurine → vegueria → stability) → JSON events back on the socket
```

- Processing is "latest frame wins" so latency never grows.
- Endpoints: `/ws` (frames in, events out), `/debug` (latest overlay image or MJPEG),
  `/health`.
- **HTTPS is mandatory** for camera access from the phone browser (self-signed cert or tunnel).
- Bring our own router/hotspot: event Wi-Fi often isolates clients.
- Log per-frame timings (decode, detect, project, total) to measure where time goes.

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

Drawn on the frame (and saved in runs): detected map quad, map cue points, base blob, contact
point, vegueria name, stability counter, fps. Doubles as a "how it works" demo view.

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

## 14. Tests

- Synthetic: render the reference map with the chosen cue under a known random homography
  (seeded), paste a coloured base disc at a known map point → assert recovered point within
  tolerance and correct vegueria.
- Map cue: one colour dot hidden → homography rejected or flagged (not silently wrong).
- Mask lookup: known points → known IDs; border points → majority / 0 handling.
- Stability state machine: scripted per-frame detections → expected event sequence.
- Contract: events validate against the schema in §11.

## 15. Proposed layout (flat)

```
assets/           map_reference.png, map_cues.json, vegueries_mask.png, vegueries.json
make_markers.py   render ArUco bit grids to copy by hand (spike / fallback cue)
spike_map_cues.py measure the candidate map cues on recorded videos (§5.1)
make_reference.py rectify the photo of the finished map, detect cues, click the mask
pipeline.py       map detection, figurine (A/B), vegueria lookup, stability
classifier.py     Option B: embeddings + classifier train/predict
server.py         FastAPI + WebSocket, mock mode, debug overlay
client/index.html minimal camera page for the phone
eval.py           run the pipeline on recorded videos, compute metrics
replay_bases.py   replay a logged phone session through tracking + base detection (§6, §13)
tests/            pytest
runs/             logs and results (git-ignored except summaries)
data/             videos and photos (git-ignored)
```

## 16. Work plan

0. **Mock mode** first (contract only, no vision), so the team is unblocked.
1. **Spike (§5.1)** on a rough test sheet → choose the map cue → drawing spec for the
   illustrators (cue, base colours, colours to avoid).
2. **Reference + mask** with `make_reference.py` once the map is finished.
3. **Offline baseline (Option A)** on a recorded handheld video: map cue + coloured bases +
   lookup + overlay. Synthetic tests.
4. **Stability** state machine and **evaluation** on the test videos.
5. **Server + client** (WebSocket, HTTPS, latest-frame); measure fps and latency on the demo PC.
6. **Demo hardening:** lighting tests, own hotspot, recorded backup video, manual fallback.
7. **Only if time remains: Option B** behind a flag, evaluated against A on the same videos.

Status 2026-12-11: 0, 3 (bases, Option A, server side + `replay_bases.py`), 4 and 5 done on the
Align + keyframe path; next: a real session with paper bases → replay → tune presets.

## 17. Risks specific to vision

| Risk | Mitigation |
|---|---|
| Hand-drawn map has too little texture for markerless | Spike decides; fall back to dots or drawn ArUco |
| Map cue covered by a hand | Redundant points (5th dot / features), reuse last H ~1 s |
| Base colour shifts under venue light | Tap-to-calibrate at session start; saturated, well-separated hues |
| Map inks share a base colour | "Colours to avoid" in the drawing spec |
| Glare on the map | Matte materials, test the demo lighting, angle the camera |
| Cues too small at demo distance | Size from the spike at real distance; process at 960 px if needed |
| Map changed after the reference photo | Redo `make_reference.py`; freeze the map before the demo |
| Network / HTTPS problems | Own hotspot, certificate tested before the event |
| PC too slow | Lower resolution, process every other frame |

## 18. Backlog (after the baseline works)

- Option B as verification of the coloured bases.
- Small detector (e.g. YOLO nano) if we need several figurines at once or free placement.
- Run on the phone (OpenCV.js / on-device models).
- Multiple figurines simultaneously; comarques inside vegueries.
- AR overlay of the character over the figurine (uses `H_map2cam`).
- **Foot point from the true vertical** (camera nadir from H and an assumed focal length)
  instead of "lowest in the image" (§6 step 4), if the phone is held from other sides.
- **Server-side sanity gate on the tracked H** (like the phone's 15 % jump gate): the blank
  test sheet produced wrong H with ≥ 25 inliers. Re-measure on the painted map first.
- Gyroscope as a motion predictor while tracking is lost (instead of phase correlation).

## 19. Glossary

- **Homography:** 3×3 transform between two views of a plane (camera ↔ map).
- **ArUco:** square fiducial marker with an ID, detectable with OpenCV.
- **Label mask:** image where each pixel value is a vegueria ID.
- **Contact point:** where the figurine touches the map; the point we project.
- **Map frame:** pixel coordinates of the reference image / mask.
- **Spike:** a short measured experiment to decide between options before building.
