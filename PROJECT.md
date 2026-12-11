# PROJECT.md — Catalunya Màgica

*AinaHack 2026 · "El mapa de Catalunya cobra vida"*

This file describes the whole project: what we build, why, the MVP for the hackathon, how it
fits together and what comes later. The computer vision methodology lives in `VISION.md`.

---

## 1. Summary

Catalunya Màgica is an educational game built around a **physical map of Catalonia** and
**figurines**. A child places a figurine on a vegueria; a camera detects the map, the figurine
and the vegueria automatically; and the system explains something about that figurine in that
territory, **as text on screen and as Catalan voice**.

Value proposition:

- Learn Catalan culture without it feeling like a lesson.
- Discover the territory by playing, with a tangible object in your hand.
- Listen to stories and information in Catalan.
- Build an emotional connection with the traditions of each comarca.

Three pillars: **discover** (territory and culture), **interact** (physical map, figurines,
camera), **learn** (content and AI in Catalan).

## 2. Motivation

Many children know international fiction characters but not the giants of their own town, the
colles castelleres, the legends of the Pyrenees or the festes populars of other comarques.
Conventional educational formats (text, worksheets, videos) rarely build an emotional bond with
this heritage. Our difference: **the child doesn't read about Catalonia, they discover it** —
by moving a figurine across a map.

## 3. How it works

### The figurines

| Figurine | What it explains in the chosen vegueria |
|---|---|
| **Casteller** | The colles castelleres of the area: which ones exist, when they usually perform, how important they are |
| **Gegant** | The giants of the local colla or town: who they are, when they can be seen, which festa popular they belong to |
| **Llibre** | A story, tale or piece of folklore from the area |

### User flow

1. The child places a figurine on a vegueria of the physical map.
2. The camera (phone pointed at the map) detects the map, the figurine and the vegueria.
3. After a short stability check, the system fires one event: *(figurine, vegueria)*.
4. The backend retrieves the verified content card for that pair.
5. Salamandra summarises and adapts the text (age, length, tone).
6. The text appears on screen and is narrated with an AINA Catalan voice.
7. The child moves the figurine (or swaps it) and discovers something new.

## 4. MVP for AinaHack (24 h)

**Goal: one complete experience over a small part of Catalonia, very well executed.**

In scope:

- A **hand-drawn physical map** (≤ 40 × 60 cm, no printing available) divided into
  **vegueries**, with content for 3 of them.
- **3 figurines** on flat coloured bases: casteller, gegant, llibre → **9 content cards**
  (3 × 3), prepared and checked.
- **Real-time computer vision** (server on a PC, phone as camera): map, figurine, vegueria.
- **Text + voice**: summary/adaptation with Salamandra, narration with AINA synthetic voice,
  text shown on screen.
- Git repository and **explicit identification of the AINA resources used** (hackathon
  requirements, together with a working prototype and a demo).

Regions are **vegueries** (large, so a figurine never straddles two in normal use). Proposed
(to validate): **Comarques Centrals** (gegants), **Camp de Tarragona** (castells),
**Alt Pirineu i Aran** (legends).

Out of the MVP: interactive questions, passport, calendar (see add-ons).

## 5. Use of AI

| Use | Resource | Role in the MVP |
|---|---|---|
| Data collection support | LLM (Salamandra or other) | Helps gather and draft content cards; **every card is reviewed by a person with sources** |
| Summarisation and adaptation | **Salamandra (AINA)** | Turns the card into a short text adapted to the child's age |
| Text-to-speech | **AINA Catalan synthetic voices** | Narrates the text; ideally one voice per figurine |
| Computer vision | OpenCV (+ optional small classifier) | Detects map, figurine and vegueria |
| Speech recognition (add-on) | **Whisper-3cat (AINA)** | Only if we add oral questions |

Notes:

- **Computer vision is not an AINA resource.** The visible AINA weight for the jury must be
  Salamandra and the voice; vision is the enabler of the experience.
- **AI is not the source of cultural truth.** Content cards are documented with sources; AI
  transforms them into text and voice, it does not invent traditions or dates.
- To cut latency and risk, adapted texts and audio for the 9 cards can be **pre-generated**
  and cached; live generation is a bonus, not a dependency of the demo.

## 6. Architecture

```
Phone (browser camera) ──JPEG frames──▶ Vision server (PC: OpenCV, FastAPI, WebSocket)
                                              │ event {figura, vegueria, confianza}
                                              ▼
                              Backend / content (cards JSON, Salamandra, AINA TTS)
                                              │ text + audio
                                              ▼
                                 App screen: text + narration
```

| Component | Responsibility | Owner |
|---|---|---|
| Vision server | Map, figurine and vegueria detection; emits events | `[name]` (me) |
| App / frontend | Camera capture, screen, plays audio, shows text | `[name]` |
| AI integration | Salamandra adaptation, AINA TTS | `[name]` |
| Content and backend | Content cards, sources, serving text and audio | `[name]` |

Possible stack (alternatives, not obligations): web app or React Native/Flutter for the
client; Python + FastAPI for the servers; JSON for content in the MVP.

**Interface between vision and the rest:** a WebSocket event stream defined in `VISION.md`
("Event contract"). A mock mode lets the rest of the team work without the camera.

## 7. Content cards

One card per *(vegueria, figurine)* pair. Proposed fields:

- `vegueria` (slug, as in the vision events: `VISION.md` §11), `figura`
- `titol`, `text_base` (documented, longer text)
- `tipus_relat`: fet històric / tradició / llegenda (never present a legend as fact)
- `fonts`: sources and entities that validate it
- `text_adaptat` (per age band, generated and reviewed), `audio` (file path)
- `curiositats` (optional)

## 8. Safety and cultural quality

- No personal data from children; no open chat.
- Content limited to the reviewed cards; visible sources (family/school mode later).
- Respect Catalan dialectal varieties; give visibility to small towns, not only big cities.

## 9. Add-ons

### If we have time during the hackathon

- **Oral questions:** Whisper-3cat + Salamandra, answers restricted to the card.
- **Age adaptation:** choose 6 or 10 years and regenerate the text.
- **Passport and badges** (simple version).
- **Calendar of castells and festes** (simple list in JSON).
- **Visible sources** / family mode.
- **A second voice variety** (e.g. valencià or balear).
- Vision: Option B (classifier recognises the figurine) on top of the coloured-base baseline.

### Future / commercialisation

- **Advanced 3D AR** over the physical map.
- **More comarques** and more figurine types.
- **GPS + photo** check-in at real places.
- **Live calendar with alerts.**
- **School mode** (teacher panel, activities) and **family mode** (history, limits).
- **Portal for local entities** (colles, councils) to contribute verified content.
- **Offline mode**, multilingual interface with Catalan content.
- **Physical kit** (map + figurines + app) as the tangible product; channels: schools,
  councils, cultural tourism.

## 10. Risks

| Risk | Mitigation |
|---|---|
| Vision fails live (light, angle, network) | Simple baseline (map cue + coloured bases), own router/hotspot, recorded demo video as backup, manual "confirm vegueria" fallback |
| AI latency or outage | Pre-generated texts and audio for the 9 cards |
| Wrong cultural content | Human-reviewed cards with sources |
| Scope creep | Stick to 3 vegueries × 3 figurines |
| Browser camera blocked | HTTPS (self-signed cert or tunnel) tested beforehand |

## 11. Open decisions

1. Final 3 vegueries and the content of the 9 cards.
2. Map: hand-drawn, ≤ 40 × 60 cm, no printing. Still open: who draws it, and the **map cue**
   (none / colour dots / drawn ArUco), decided by the vision spike (`VISION.md` §5.1). Vision
   gives the illustrators a drawing spec.
3. Figurines: source (craft, buy) and size. Base design decided: a flat coloured disc of
   3–4 cm per figurine: cyan = casteller, royal blue = llibre, magenta/pink = gegant
   (`VISION.md` §3, §6). The map must not use these colours.
4. Client: web page vs native app.
5. Is the experience interactive (questions) or narrative only for the MVP?
6. Check AinaHack rules on what can be prepared before the event (map, markers, content).
7. ~~Event contract field name~~ — decided: `vegueria` (`VISION.md` §11). Events stream on
   `/ws/events`; mock mode for development.

## 12. Deliverables

- Working prototype and live demo (≈ 3 min: place figurine → text + voice, twice or three times).
- Code in a Git repository.
- Explicit list of AINA resources used and where.
- Short explanation of the architecture.
