# VISION.md — Computer vision methodology

How the vision part of Catalunya Màgica works, how we build it and how we measure it.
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
- **Figurine bases:** each figurine stands on a thin flat **coloured disc** (≈ 4–5 cm,
  ≤ 3 mm thick), one saturated colour per figurine (candidates: magenta, cyan, yellow; no
  red/orange, which clash with skin). The map must **not use the base colours**.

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
- **Pointing:** MediaPipe Hands (in the phone browser) gives the index fingertip →
  `H^-1` → map px → point-in-polygon → vegueria + comarca name, shown after 5 stable frames.
- *Tap 8 landmarks* (`POST /api/calibration`, iteration 1) is still in the code but hidden:
  too fiddly in practice.
- Next if needed: auto-snap the guide to the cut-out silhouette; gyro as a predictor between
  server replies; a second keyframe when the view changes a lot.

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

## 6. Option A — coloured bases (baseline)

- Each base is a flat disc of one saturated colour: **one colour per figurine**
  (casteller / gegant / llibre).
- Per frame: HSV segmentation of each base colour (inside the projected map quad), morphological
  open/close, largest blob within area limits → **class = colour**.
- **Contact point:** centroid of the visible disc (camera frame) → `H_cam2map` → map frame. The
  disc is coplanar with the map, so the projection is exact up to base thickness. The figurine
  body hides part of the disc and biases the centroid slightly; this is negligible at the scale
  of a vegueria.
- **Colour calibration:** at session start, tap each base once on the debug view; the HSV
  ranges are stored in the run config.

Pros: no training, no data, no printing, cheap. Cons: sensitive to light colour and to map
inks of similar hue. Mitigate with calibration and the "colours to avoid" rule (§3); Option B
can be added as verification.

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
`meta.json`). Input: one observation (vegueria slug or none) per phone frame, ≤ 10/s.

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
{"type": "status",  "map_visible": true, "fps": 12.4}
```

- `vegueria` = slug from `assets/vegueries.json`: `alt-pirineu-i-aran`, `barcelona`,
  `camp-de-tarragona`, `catalunya-central`, `comarques-gironines`, `ponent`, `penedes`,
  `terres-de-lebre`.
- `figura` ∈ {`casteller`, `gegant`, `llibre`}, or **`null` until the figurine method is
  decided** (finger pointing has no figurine yet). Mock mode already sends real values.
- `confianza` ∈ [0, 1]: fraction of the last N observations that agreed.
- `status` about once per second while a phone tracks; `map_visible` = good tracking in the
  last second; `fps` = tracking replies per second.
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

## 19. Glossary

- **Homography:** 3×3 transform between two views of a plane (camera ↔ map).
- **ArUco:** square fiducial marker with an ID, detectable with OpenCV.
- **Label mask:** image where each pixel value is a vegueria ID.
- **Contact point:** where the figurine touches the map; the point we project.
- **Map frame:** pixel coordinates of the reference image / mask.
- **Spike:** a short measured experiment to decide between options before building.
