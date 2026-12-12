# PROJECT.md — Enruca't

*AinaHack 2026 · "El mapa de Catalunya cobra vida"*

This file describes the whole project: what we build, why, the MVP for the hackathon, how it
fits together and what comes later. The computer vision methodology lives in `VISION.md`.

---

## 1. Summary

Enruca't is an educational game built around a **physical map of Catalonia** and
**figurines**. A child places a figurine on a vegueria; a camera detects the map, the figurine
and the vegueria automatically; and the system explains something about that figurine in that
territory, **as text on screen and as Catalan voice**.

The name plays on the verb *enrucar-se*, on **Enruc**, the little donkey who guides the child
(`USERXP.md`), and on the "cat" of Catalunya.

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

The full game design (companion, progression, conquests, demo, variants) is in **`USERXP.md`**.
In short:

1. The child places a figurine on a vegueria; the vision pipeline fires *(figurine, vegueria)*.
2. A companion character, **the ruc** (a tamagotchi-like Catalan donkey), announces it, narrates
   a story of that pair (text + AINA voice) and asks one question.
3. Playing feeds the ruc: it evolves in 3 phases, styled by the child's dominant figurine. Mood
   drops when the child doesn't play; after long absences it regresses, never below the floor
   set by conquests.
4. **Family trips** conquer cells (vegueria × figurine): a photo taken in the app with
   geolocation inside the vegueria. Completing a vegueria gives the ruc an accessory, a narrated
   easter egg and a badge.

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

Game layer and demo must-haves (ruc narrates, live conquest, live evolution, time travel):
`USERXP.md` §10, implemented as Enruc (§6.2). Out of the MVP: open questions from the child to
the ruc, calendar (see add-ons).

## 5. Use of AI

| Use | Resource | Role in the MVP |
|---|---|---|
| Data collection support | LLM (Salamandra or other) | Helps gather and draft content cards; **every card is reviewed by a person with sources** |
| Summarisation and adaptation | **Salamandra (AINA)** | Turns the card into a short text adapted to the child's age |
| Text-to-speech | **AINA Catalan synthetic voices** | Narrates the text; ideally one voice per figurine |
| Computer vision | OpenCV (+ optional small classifier) | Detects map, figurine and vegueria |
| Voice commands: routing | **CatDecide-1 (AINA)** | Decides what the user wants (add photo / see my data / problem / question) — §6.1 |
| Speech recognition | **Whisper Large v3 català (AINA)** | Transcribes what the child says — §6.1 |
| Answers to questions | **ALIA-40B (AINA)** + AINA `rerank` | Short answer grounded on the retrieved stories/photos — §6.1 |
| Text-to-speech (assistant) | **Matxa TTS (AINA)** | Reads the assistant's answers aloud — §6.1 |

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

| Voice/text assistant | Routing, speech in/out, grounded answers (`api/assistant.py`) | `[name]` (me) |

**Interface between vision and the rest:** a WebSocket event stream defined in `VISION.md`
("Event contract"). A mock mode lets the rest of the team work without the camera.

### 6.1 Voice/text assistant

After login the child can talk to the app. `api/assistant.py` + endpoints in `api/main.py`
(reached from the phone through the vision server's `/api/assistant*` proxy):

| Endpoint | In | Out |
|---|---|---|
| `POST /assistant` | `{text, user?, vegueria?}` (user = id or name; vegueria = the one being pointed at) | `{action, message, data, sources, decision, degraded, latency_ms}` |
| `POST /assistant/listen` | multipart `audio` (+ `user`, `vegueria`) | same + `transcript` (Whisper) |
| `POST /assistant/speak` | `{text, voice?}` (voices "0"–"7") | `audio/wav` (Matxa) |
| `POST /assistant/transcribe` | multipart WAV segment (+ `seq`, `final`) | `{text, rejected, stats}` — live captions only |

`action` is one of: `add_image` (app opens the camera, then `POST /images`), `show_data` (user's
conquered vegueries and/or photos from Mongo), `troubleshoot` (fixed help text per problem:
camera / map / sound / network), `ask` (rerank over `stories` + photo captions, ALIA answers
only from the top 3; no hit → fixed "no info" message, no LLM), `clarify` (ask again).
`message` is always Catalan text ready for `/assistant/speak`.

Decision: one CatDecide call with 5 typed questions (intent, data kind, problem, culture type,
vegueria). On the BSC hackathon server CatDecide answers on `/chat/completions` with a text
prompt (not `/systemone` as in the AINA guide) and gives probabilities but no calibrated
"decided" flag, so the policy is ours: act if p ≥ 0.7, or p ≥ 0.4 when the keyword rules agree;
otherwise `clarify`. No key or API down → keyword rules only (mock mode), marked in `degraded`.
Credentials: `AINA_BASE_URL`, `AINA_API_KEY` in the environment or in `api/.env` (git-ignored).

**Fast path for the question the game is built around** (`ASSISTANT_FAST`, on by default;
`ASSISTANT_FAST=0` puts every decision back on the models). "Vull una història dels gegants de
Solsona" used to cost three AINA calls in a row before a word was spoken. Now:

- **Route from the words when they are unambiguous** (`assistant.route_local`): a problem, a
  photo request or a my-data request wins over a content word, and only then do the figurine and
  story words (`casteller`, `gegant`, `conte`, `llegenda`, `drac`, `explica'm`…) mean `ask`.
  Anything else still goes to CatDecide, so nothing is guessed. `source: "local"` in the log.
- **Retrieval without the rerank call** when the pool is ≤ 8 stories (`ASSISTANT_RERANK_MIN_POOL`),
  which it is once the vegueria (from the map) and the culture type narrow it: order by word
  overlap here, and **never return nothing** — the stories left are already from the right place
  and tradition. Bigger pools still go to `rerank`.
- **A cap on the answer** (`ASSISTANT_ANSWER_MAX_TOKENS`, 160) and a prompt that tells ALIA to
  tell what the texts *do* say when a child asks vaguely for a story (`ANSWER_SYSTEM_FAST`).

Measured 2026-12-12 on the real server (`voice/bench_ask.py`, 13 child utterances × 2, runs
`voice/runs/20261212-0307_ask_compare`, `…-0316_adopted`, `…-0318_prompt`):

| path | route | p50 to the answer text | p95 | child got an answer |
|---|---|---|---|---|
| CatDecide + rerank + ALIA (old) | 26/26 | 1.63 s | 2.66 s | 14/20 |
| local route + rerank + ALIA | 26/26 | 1.16 s | 2.69 s | 14/20 |
| **local route + local retrieval + capped ALIA (now)** | 26/26 | **0.9–1.2 s** | 2.8 s | **19/20** |

Routing was right on every utterance in all variants; the local route decided all 13 (CatDecide
is still there for everything else). The 6 unanswered questions on the old path were the vague
ones a child actually says ("explica'm una llegenda d'aquí", "hi ha dracs?"): `rerank` scored
every story below `MIN_REL` and the app replied that it knew nothing.

The local router is also scored by `api/eval_assistant.py` on the team's labelled utterances
(`local_decided` / `local_right` / `local_wrong` in its summary). 2026-12-12: it decided 28 of
the 38 dev utterances and 6 of the 14 held-out ones, **none wrong**, and deferred the rest to
CatDecide. `api/tests/test_assistant.py` keeps that property (offline) as a test.

**Whole spoken turn, measured** (`voice/runs/*_e2e`, Matxa speaking the questions as a stand-in
for a child, 20 turns through the browser's own WAV path, three runs on 2026-12-12): from the WAV
leaving the phone to the answer's audio, p50 **2.3–3.7 s**, p95 3.6–5.5 s. Stage p50 of the
fastest run: gate 0.3 ms, Whisper 0.4 s, routing 0.1 ms, retrieval 0.3 ms, ALIA 1.1 s,
Matxa 0.8 s. Add the browser's own 0.7 s of silence before a sentence counts as finished
(`vision/client/mic.js` `VAD.END_MS`), so from the child's last word it is **≈3–4.5 s** — of
which they hear Enruc from about a second in, because his filler line is on disk (ready in 6 ms).
The decision making is out of the budget; what is left is generation and speech, and the spread
between runs is the BSC server's own weather.

**Enruc fills the wait (done).** The moment the child stops talking he says a short line from
`api/enruc_lines.txt` `[thinking]` ("Mmm... deixa'm pensar!", 5 variants, 1.4-2.7 s each) while
the models work, and a second one if the first ends first (never more: he fills a wait, he does
not babble). The lines are fixed text, so they are **synthesised once and kept on disk** and the
client preloads them all before anyone talks: `GET /assistant/enruc/thinking` gives the line and
every variant, and the audio comes from the already disk-cached `POST /assistant/speak`. In the
bench the whole preload is 644 KB served in 10-30 ms from the warm cache (the first run per
machine pays 5 Matxa calls), so the filler costs nothing at the moment it is needed and the
child hears someone within a few hundred ms instead of facing 3 s of silence. The answer waits
for the line he is on to end, so he never talks over himself. `voice/bench.html` plays it and
logs `to_filler_ms` next to `to_text_ms` and `to_audio_ms`.

Still to win, not done: **pipelining ALIA into Matxa sentence by sentence**, measured at first
sound 1.97 s instead of 2.67 s (`voice/runs/20261212-0319_pipeline`), which needs a streaming
endpoint and an audio queue on the phone. With the filler in place its value is smaller.

Whisper's own errors now matter more than routing: it writes "compte" for "conte", so that word
is in `KW_ASK_SURE` (without it, 2 of 20 spoken turns ended in "no t'he entès").

**Voice bench (`voice/`, independent of the app).** `voice/bench.py` serves a page at
`localhost:8100` where you talk into the laptop/phone mic — it reuses the phone's real VAD
(`vision/client/mic.js`) and times gate → Whisper → routing → retrieval → ALIA → Matxa per turn,
logging each to `voice/runs/` with running p50/p95; `--text` runs the same path without a mic.
`voice/bench_ask.py` compares variants of the question path on the real server (the table above).
Neither needs MongoDB: the stories are read from `data/cultura/stories/`.

Measured 2026-12-11 (`api/eval_assistant.py`, run `api/runs/20261211-2031_assistant_eval`):
routing 36/38 on the dev set and 13/14 on a held-out set, **0 wrong actions** (all misses asked
again); keyword fallback alone 64 % on held-out. CatDecide p50 0.35 s / p95 0.5 s; full `ask`
p50 1.6 s (max 3.8 s); TTS 0.7 s; Whisper 0.5 s. The sets are small and written by us, not by
children: re-run the eval on real utterances from `api/runs/*_assistant/decisions.jsonl`.

**Stories read aloud.** Since 2026-12-12 the stories are short, hand-edited texts about
today, not history. Each is a small mishap of Enruc's (invented, first person) around one true
fact (the local colla's shirt, the giant's name), with a dry last line; no sound effects. The first ones (ALIA-40B retelling archive facts) were too much about dates for children.
- 48 TXT files in `data/cultura/stories/<vegueria>/<tema>/`: 2 for each of the 24 pairs, at most 60
  words, each with one written question for Enruc and the web page its facts come from. The
  format is at the top of `api/ingest_stories.py`; `api/tests/test_stories.py` checks length, no
  years, a source, and that the answer is said in the story.
- `api/ingest_stories.py --warm all` loads them (folklore → `Histories`), deletes our stories
  that no longer have a file, and pre-synthesises the audio.
- The archive pipeline (`generate_stories.py`, `review_stories.py`) still exists but nothing it
  wrote is in the app now.

On the phone page, when the
stable pointed vegueria is one the logged-in kid has conquered, it calls
`GET /users/{id}/story?vegueria_id=..&culture_type=Castellers` (random story of the pair, or
`story: null` if not conquered) and plays `GET /stories/{id}/audio` (Matxa WAV, cached on disk
in `api/runs/tts_cache/`). Culture type is fixed to Castellers until the figurine picks it.
Measured 2026-12-11: Matxa 6.4 s cold for a 68 s story (3 MB), 6 ms from the cache.

**The kid asks out loud (phone page, done 2026-12-12).** The mic button is now the ask button:
the child taps it, asks ("vull una història dels gegants de Solsona") and Enruc answers from our
stories. While they are still talking, interim segments go to `/assistant/transcribe` as live
captions; each **finished** sentence goes to `/assistant/listen` (one Whisper call, then the fast
routing of this section), with `user` and the **vegueria they are pointing at**, so the answer
stays local. The caption of a finished sentence is written from the reply, not transcribed twice:
`vision/client/mic.js` hands finals to the page through a new `onAsk` hook and does nothing else
with them (without the hook it behaves exactly as before, which is what `&ask=0` gives).
Enruc's `listening` and `thinking` activities (`USERXP.md` §3.1, cues "ear" and "bubble") are now
used: he leans in while the child speaks — only from `waiting`, so a story is never cut — says a
[thinking] line the moment they stop, and the answer waits for that line to end. **The mic is
muted while he answers** (the one exception to "the mic keeps listening"): otherwise his own
filler and answer would be heard as the next question. `action: add_image` ends with the ribbon
pointing at the photo button. **He invites the question himself** (`USERXP.md` §8): when a story ends, `/assistant/enruc/heard`
also returns `invite` (a line from `api/enruc_lines.txt` `[invite]`), and the page says it
together with `READY_LINE` on the ready card — *"Tens algun dubte o alguna curiositat?
Pregunta-m'ho! Estàs preparat per a la pregunta?"* — with the mic button pulsing. **That card is
the wait**, so there is no timer of our own and nothing can cut a child off mid-sentence: they
tap *Som-hi!* when they are ready, or they just ask. If they ask, their doubt is answered first
and **his quiz question is deferred, not dropped** (`enrucQuizWaiting`, asked when the voice turn
goes idle). He only invites where asking out loud works (`&mic=0` and `&ask=0` are not set, and
mic.js loaded): otherwise he would be offering what the screen cannot do.

**The same loop runs in the web app** (`web/voice.js`, done 2026-12-12): the home screen has a
"Pregunta a l'Enruc" button, his bubble and what the child said. The loop is not copied — it
lives in `vision/client/ask.js` and both pages pass it callbacks (their own art, activities, the
vegueria under the finger), because the parts that are easy to get wrong are the same on both:
mute the mic while he answers, transcribe a sentence once, never talk over himself, always
release the mute. For that the web app is **served by the vision server at `/app`**
(`https://<pc>:8443/app/`): a browser gives the microphone only to a secure context, and there
`/api/*` is same-origin. Its own `python3 -m http.server 8081` still works for everything else —
the voice button hides and says why. Sound off in Configuració: he writes instead of speaking.

Checked by `vision/tests/test_ask_js.py` (the whole turn in V8: filler first and at most twice,
one Whisper call, mute released on every path, a turn the child left is dropped),
`vision/tests/test_mic.py` (the hook), `vision/tests/test_client_ui.py` and
`vision/tests/test_web_ui.py` (both pages' wiring, and `/app`). **Not yet tried on a phone**: a
real mic, a child's voice and whether the muting is enough against the phone's own speaker are
open.

**Live mic captions (phone page).** The caption layer under the ask loop (`vision/client/mic.js`)
shows what the child says, live. Browser-side energy VAD (20 ms frames,
adaptive noise floor, 700 ms of silence ends a segment, 10 s max, interim captions every 1.5 s)
→ 16 kHz WAV → `/assistant/transcribe` → Whisper. The mic keeps listening while Enruc or a story talks (echo cancellation keeps the app's voice
out; not yet checked on a phone).
Whisper **invents whole sentences on silence, noise or clicks** (measured), so the server
refuses segments with < 250 ms of voiced audio and drops known invented phrases.
Measured 2026-12-11 (`vision/eval_mic.py`, Matxa voice as the speaker, run
`vision/runs/20261211-2047_mic_eval`): quiet room and loud steady noise → 4/4 sentences as
4 segments, 100 % words, Whisper 0.4 s; with background chatter 6–12 dB below the speaker,
sentences merge into fewer segments (pauses are filled by other voices) but 92 % of words are
right and the chatter is never captioned. Not yet tried on a real phone, mic or child's voice.

### 6.2 Enruc, the kid's donkey (the ruc of `USERXP.md`)

Enruc is the companion of `USERXP.md`, built in slices. **Slice 1 (done): the home loop of
`USERXP.md` §2.** First art on the phone page: a placeholder donkey + a speech bubble (now the
real mascot, `USERXP.md` §15.6). Each kid has their own
Enruc: one document per user in the Mongo collection `enruc` (stories heard, questions solved,
the open question, counters). Logic in `api/enruc.py` (pure, tested), endpoints in `api/main.py`:

| Endpoint | In | Out |
|---|---|---|
| `GET /assistant/enruc/thinking` | — | `say` + `lines`: short filler lines for while an answer is prepared (§6.1) |
| `GET /assistant/enruc/{user}` | user id or name | hello line ("Hola Laia! …") |
| `POST /assistant/enruc/place` | `{user, vegueria, figura}` (figura: casteller / gegant / llibre) | `kind`: `story` / `nothing` / `no_user`, `say`, `story?` |
| `POST /assistant/enruc/heard` | `{user, story_id}` (story played to the end) | the question: `say` + `quiz` (no answer) |
| `POST /assistant/enruc/answer` | `{user, choice}`: 0–2 = A–C, −1 = "No me'n recordo" | `correct` / `wrong` / `dont_know`, the right answer, reaction line |

- A stable **(figurine, vegueria)** pair on the phone page (coloured bases, or finger +
  chosen figurine), **confirmed by the child with OK** (the CV pauses meanwhile; "📷 Nova figura"
  resumes it, see `vision/VISION.md`) → Enruc announces it ("Has posat el Gegant a l'Alt Pirineu i Aran!") and tells
  a story of that pair (figurine → culture type). Unheard stories come first (random among them),
  then he retells the one heard longest ago. **Stories are never locked** by conquests.
- When the story ends, he asks **one question** about it. Answers are **taps** (A/B/C +
  "No me'n recordo"), so no model has to interpret them. Right → "Iii-haaa!", wrong →
  "Bueno… tal. Era …". He always says the right answer. A new placement drops an open question.
- **Questions are not generated:** each is a sentence of the reviewed story, with a place or
  year blanked out. Wrong options are other places from the facts, or years 4–30 years away
  (seeded). 2026-12-11: 255 questions from the 59 stories, every story has ≥ 1. This stands in for
  the ALIA-drafted, human-reviewed question per story of `USERXP.md` §11.
- **Voice:** Enruc's lines are read by Matxa through `/assistant/speak`, now disk-cached by
  (text, voice) like the stories (1.0 s cold, 4 ms cached). Voice: `ENRUC_VOICE`.
- Phone page: on by default, `?enruc=0` gives back the plain story narration.

**Slice 2 (done): his visible state.** Enruc is a big donkey peeking from the bottom-right
corner of the phone page. The art lives in `vision/assets/`: stills (`enruc_<form>.png` for
content and normal, `enruc_<form>_trist.png` for the droopy look) and **animations** picked by
what he is doing — `_talk` while his voice plays, `_asleep` while he dozes, `_bored` while he is
trist (`enruc_<form>_<look>.webp`, `.gif` for browsers without animated WebP). If a file is
missing the page falls back to the little ruquet and finally draws nothing: there is no emoji
placeholder any more. Above him, one chip per need with a bar showing how full he is (no mood
face: his drawing is the mood).
- Needs, 0 (just fed) → 100: 📖 `historia` (being listened to: fed by a story heard to the end),
  🎲 `joc` (playing: fed by an answer), 📷 `foto` (fed by the kid's latest photo or conquesta).
  Each grows linearly with the time since it was last fed: 10 minutes to 100 for the hackathon
  demo, one day for `foto` (`ENRUC_FILL_<NEED>_S`); for real families all would be a day or more.
  A need never fed counts from his `created_at`, so a new kid meets a content Enruc.
- Mood follows the worst need: content (< 50), normal, trist (≥ 80: droopy and slower, and his
  hello asks for that need; **no tear and no grey filter**, see `USERXP.md` §3.2). Levels are
  computed from timestamps already in Mongo when read,
  so nothing runs in the background. Every Enruc reply carries `state`; the page also polls.

**Slice 3 (done): he evolves and has a life of his own.**
- Evolution (`USERXP.md` §3): XP per figurine, +10 for a story heard, +5 for an answer, to the
  figurine of that story. Ruquet → at 150 XP *Ruc casteller / gegant / del llibre* (the figurine
  with most XP) → at 500 XP *… savi*. He announces it with a flash. Art per form drops into
  `vision/assets/` (`enruc_<form>_<mood>.png`, `enruc_<form>.png`, e.g. `enruc_gegant_savi.png`):
  all seven forms are drawn (2026-12-12, from `mascot/` on the `sigrid` branch), each with a
  `_trist` variant. XP chip above the needs.
- Autonomy: after 40–70 s with nothing happening (and never while he talks, a story plays or a
  question is open) he does something on his own: a hop, looking around, a remark, or asks for his
  worst need (`POST /assistant/enruc/idle`, lines in `api/enruc.py`, never facts). He reacts when
  his mood changes, and after 3 unanswered remarks he dozes (asleep, "Zzz") until the kid acts. Tapping him
  makes him hop.
- States (`USERXP.md` §3.1–3.3): the page keeps one explicit activity, `enrucAct`, changed only by
  `enrucTo()` (waiting, greeting, announcing, telling, asking, reacting, evolving, dozing;
  `listening` / `thinking` reserved for voice). Remarks and mood reactions run only while
  `waiting`. Without story audio the text stays on screen long enough to read, then he asks.
- Developer mode: `&dev=1` on the phone page shows a `dev` panel: time travel (+10 min / +1 h /
  +1 day), feed or starve each need, ± XP per figurine (evolves like the real thing), reset his
  Enruc, trigger a behaviour or a mood reaction, idle every 8 s. It writes the database on
  purpose, through `POST /assistant/enruc/dev`, which answers 403 unless the data API runs with
  `ENRUC_DEV=1`. Never on at a public event.

**Slice 4 (done, 2026-12-12): the screen a 6-year-old can use** (`USERXP.md` §15, all in
`vision/client/index.html`).
- **One instruction at a time.** The ribbon at the top is written only through `hint(key)` from
  the `HINTS` table (Catalan, one short sentence with an icon), and the button that answers it
  **pulses**, so a non-reader can play by following the glow. Errors a child cannot fix go
  through `hintAdult()`, which ends in *"Crida un adult!"*.
- **The kid's bar is one big action** (72 px, green `Som-hi!` / `Encaixa!`) plus one small way
  back. The source toggle (bases / finger), the debug layers, re-align and the landmark
  calibration moved to the **grown-ups panel** (`#grown`): long-press *Com es juga* on Home for
  1 s, or `?adults=1`. Nothing was removed; `&dev=1` is unchanged and separate.
- **Tutorial** (`#tut`, `TUT` in the page): five cards, one pictogram and one sentence each, read
  aloud by Enruc through `/assistant/speak`. First run per phone (`localStorage enruc_tut_v1`),
  replayed from *Com es juga* or the grown-ups panel; `?tut=1` forces it, `?tut=0` hides it.
- **One framed card** (`USERXP.md` §15.1): the page is a cream card with an outlined border and
  corner studs, and the camera is a dark window cut into it (`#frame`, `#view`), with the ribbon
  on the band above and the buttons on the band below; Enruc leans on the window's bottom-right
  corner. The geometry is five tokens (`--appw`, `--ax`, `--top`, `--bot`, `--vh`), so the card
  stays phone-shaped and centred on a laptop. Every screen → image conversion already went
  through `view.getBoundingClientRect()`, so insetting the canvas left the tracking maths alone.
- **What Enruc needs** is three colour-coded badges (story / question / photo) with solid
  two-tone icons and a bar each; the most neglected one turns coral and bounces.
- **Look:** the sticker design system of the login page (`web/style.css`) — Fredoka, cream and
  sun yellow, 3 px ink outlines, hard shadows, ≥ 46 px targets, three coloured answer cards,
  confetti on a right answer and on growing up (all motion off under
  `prefers-reduced-motion`). Enruc is bigger (`--ruc`) and **never cries**.
- **No emoji on the page** (`USERXP.md` §15.6). Pictures are either our own line icons (`ICON`,
  one SVG path each, `svg("name")`) or the mascot art (`MASCOT`, `mascot("gegant")`), plus the
  real outline of Catalonia (`CAT_PATH`, simplified from `map_geometry.json`, drawn by
  `catMap()`). The three figurines of the board ARE the three mascot styles, so the chips, the
  "Gegant · Penedès" pill and the tutorial all show the same characters.
- Checked by `vision/tests/test_client_ui.py` (static: no emoji anywhere, every icon drawn,
  every mascot file present, copy, ids, tutorial, no tear) and `test_client_js.py`, which
  compiles the page's 2000-line module in V8 through mini-racer (the same engine `test_mic.py`
  uses) so a stray bracket cannot reach a demo. `vision/make_ui_preview.py` rebuilds a static picture of the screens from the page
  itself (its real stylesheet, icons and mascot) into `vision/ui_preview.html`, so a UI change
  can be looked at without a camera; the real check is still a phone in front of the board.

**Slice 5 (done, 2026-12-12): three screens and a way home** (`USERXP.md` §15.1–15.2). The
first phone test said every part worked but the navigation was messy: the page opened straight
on the camera with every tool at once, and the child was only known from `?user=`. Now:
- **Home first** (`#home`): *Qui juga?* (the 12 children from `GET /users`, saved on the phone as
  `localStorage enruc_user`; `?user=` on the link still wins), then Enruc big with his greeting,
  level and needs (moved off the camera), **Juguem!** (now **Històries**, slice 7) and **Com es juga**
  (long press: grown-ups). The camera starts only on that button.
- **Map setup** (Casa · Encaixa! · De nou) and **Play** (Casa · Som-hi! · Mapa; during a story only
  *Una altra figura*; when the round is over Casa · *Una altra figura* · Foto). Casa pauses the
  CV like a story does, so Juguem! comes back without re-aligning. No floating buttons over the
  camera, and Enruc's XP and needs are on Home. (Slice 6 replaced the story part with its own screen.)
- **The mic is on again.** It was hidden unless `&mic=1` while `vision/client/ask.js` was missing
  from the repository (commit 1b1d2d9 wired the page to a file it never added, so asking out loud
  only captioned). The file is in since 1bf2972, so the flag flipped back: `&mic=0` turns it off
  for a demo where the microphone misbehaves.
- `test_client_ui.py` checks the screens (Home first, camera only on Juguem!, picker, Casa on
  every camera screen, nothing floating, mic flag, CV paused off Play), the voice loop in
  `ask.js`, and the invitation on the ready card. `make_ui_preview.py` shows the new screens (and no longer pushes the
  camera screens out of the mock phone).

**Slice 6 (done, 2026-12-12): the story screen and the figurines' drawings** (`USERXP.md` §15.2).
Enruc announces a stable pair on the camera (*"Has posat el Gegant al Penedès! T'explico una
història!"*; `POST /enruc/place` and the story audio start then, so *Som-hi!* goes straight to the
story). After *Som-hi!* the camera is put away (`#tale`, the loop stops drawing it): the figurine
and the place on top, Enruc's line, the story text with *Pausa* / *Repeteix*. Then *Estàs preparat
per a la pregunta?* with a green *Som-hi!*, and the question on the same screen. Only when the
round is over come the photos (*"Ara et mostro unes fotos d'aquest lloc…"*): up to 3 archive
photos of that vegueria and that figurine's theme (seeded pick, archive named; tagged *correbous*
filtered out) and the child's own photos of it. *Una altra figura* goes back to the camera with no
re-align. The board's *Foto* button is gone: photos move to the travel mode (next slice).
The figurines have their own pixel-art drawings (`vision/assets/figura_<slug>.png`, 512 px,
cropped from the team's 1024 px originals; the geganta is `figura_gegant` because the slug is the
event contract), used in the tutorial, chips, the pill and the story header, with the mascot as
fallback. `vision/ui_smoke.py` plays one whole round in headless Chrome with a fake camera
(finger mode) and keeps a screenshot per step in `vision/runs/<…>_ui_smoke/`: 3 runs (gegant,
casteller, llibre) passed in 29–31 s with no console errors once the announcement moved to the
camera (the story audio downloads while he announces). The 1024 px originals of the drawings live in `data/figures/`
(git-ignored); only the processed copies in `vision/assets/` are committed.

**Slice 7 (done, 2026-12-12): Viatges, the travel mode** (`USERXP.md` §4–§7, §15.2). Home now
offers two ways to play: **Històries** (the board, was *Juguem!*) and **Viatges** (no camera).
Viatges is the team's pixel-art map of Catalonia with our vegueria borders drawn on it by
`vision/fit_travel_map.py`. It aligns our geometry to the drawing (moments + ECC affine): IoU
0.972, coast median 2 px. It gives every drawn land pixel its nearest vegueria and draws the
borders in the drawing's outline colour. Each region is painted by its stage: 0 locked until a
story of it is heard on the board, 1 explored, 2 some missions, 3 conquered; old seeded
conquests count as conquered. A region's sheet shows its stats and **3 photo missions**
(`data/missions.json`, 24 emblematic places, **Claude draft, team review pending**). A mission
runs on the story screen: Enruc tells its story, *Preparat per pujar la foto?* + what to
photograph, **Puja la foto** (gallery or camera, shrunk on the phone),
`POST /assistant/enruc/mission` (+20 XP once; the third one conquers: `conquestes` doc with
`source: "missions"`, +100 XP). No GPS. The photo check came in slice 8.
Tests: `api/tests/test_enruc.py` (stages, missions file, locked → 409, XP, conquest, redo),
`vision/tests/test_travel_map.py` (regions cover the drawing, centres inside),
`test_client_ui.py` (both modes, no camera on the map, locked regions, picker inside the tap).
`ui_smoke.py --trips` plays a board round, then a mission, in headless Chrome. With Roger as
the test child: Catalunya Central went from stage 1 to 2 and the map repainted, 51 s, no console
errors. The test photo is deleted afterwards.

**Slice 8 (done, 2026-12-12): the mission photo check, retries** (`USERXP.md` §4, §15.2).
`api/photo_check.py` asks the AINA vision model **gemma4** which place a mission photo shows: the
target hidden among 5 places of other vegueries, or none. Not the target → the mission doesn't
count, Enruc says what he sees, **Torna-ho a provar**; unsure, a timeout (20 s) or no network → it
counts, stored unchecked. Measured with `api/eval_photo_check.py` on 62 Wikimedia Commons photos
of the 24 places (10 excluded by hand: details, interiors, a drawing) plus 24 archive photos,
148 checks per run, logs in `api/runs/`:

| Run | Prompt, model | Right photo accepted | Other place accepted | Archive accepted | p50 / p90 |
|---|---|---|---|---|---|
| 0654 | "is this <place>?", qwen3.6 | 100% | 16% | 25% | 7.7 / 15.3 s |
| 0705 | hidden target, qwen3.6 | 97% | 6.5% | 12.5% | 13.0 / 22.5 s |
| **0711** | **hidden target, gemma4** | **95%** (97% counting 1 timeout) | **3%** | **8%** | **7.4 / 19.1 s** |
| 0724 | hidden target, deepseek-v4-flash | 98% of answers | 3.6% | 23% | 2.5 / 6.5 s (17 of 148 empty) |
| 0726 | hidden target, glm5.3-flash | 89% | 3% | 25% | 4.3 / 8.6 s (15 of 148 empty) |

gemma4 stays (decided 2026-12-12); deepseek-v4-flash is the faster alternative if the wait hurts
on demo day (`PHOTO_CHECK_MODEL`, plus one retry on an empty answer, not built).

Asked directly, the model saw what it was told: a photo of Reus giants for the Dalí museum became
"giant eggs on the museum roof". It still can't tell two similar squares or stone bridges apart;
it reliably stops a beach, a room, a screen or a toy. Latencies are with 6 parallel calls (4
timeouts at 30 s under that load); the models always reason first (no switch works), so a
*Comprovant la foto...* card with a wheel of dots covers the wait. A done mission offers **Canvia
la foto**. Also in this slice: the quiz gives one retry (first wrong tap: *Torna-ho a intentar!*,
the answer stays hidden), the tutorial has 6 cards (the question; conquering on trips), the travel
map lost its title and its empty bubble. `ui_smoke.py --trips`: the plain test picture rejected
("textes blanques sobre fons marró"), a Commons photo of Montserrat accepted, stage 1 → 2;
board rounds pass for the 3 figurines, one with a wrong answer then a retry.

**Slice 9 (done, 2026-12-12): delete a mission photo, the tutorial says why.** **Esborra** under a
mission photo (*"Segur que l'esborrem?"* Sí / No): `POST /assistant/enruc/mission/delete`. The
mission is to do again; a vegueria at 3/3 drops to 2/3 and loses its missions conquest. XP is
paid once per mission and conquest (`missions_paid`, `conquests_paid`), so delete + upload earns
nothing. The tutorial has 7 cards: card 6 *"Per acabar de conquerir…"* (a conquest needs both
modes), card 7 the why (*"Si jugues, aprens i visites llocs, jo creixeré amb tu"*, Ruquet → Ruc
gegant → savi). Històries and Viatges on Home are the same size.

**Editable texts (no code).**
- Stories: `data/cultura/stories/<vegueria>/<tema>/<n>.txt` (title, blank line, text; at most
  60 words). After editing, from `api/`: `../.venv/bin/python ingest_stories.py` (add
  `--warm all` to pre-record the audio). The first short versions only cut words from the
  reviewed stories; the long originals stay in `histories_revisades.json`.
- Enruc's lines: `api/enruc_lines.txt`, then restart the data API. No guilt, no photos of the child.
  Editing `[thinking]` changes what he says while an answer is prepared; those lines are
  pre-synthesised, so a client that caches them should fetch them again after an edit.
- The 📷 need is on by default; `ENRUC_NEEDS=historia,joc` turns it off.

**Photo button.** Tap 📷 → pick a photo already on the phone → it is shrunk there to 1280 px (which
drops its EXIF, GPS included) → `POST /assistant/enruc/photo`. It feeds the `foto` need. The
photo's place is the vegueria where the figurine stands, and the figurine its theme: both are saved
with it (`images.vegueria_id`, `images.figura`), so it shows on the map there. With no figurine on
the map (or in the last minute) he asks for one first. The phone's location is never used: where the
phone is now says nothing about where the photo was taken.
Family photos are `private`:
`GET /vegueries/{id}/images` returns them only for their own `user_id`. This hides them from the
app, it is not access control: the API has no login. Nothing checks what is in the photo, it gives
no XP, and it is not a conquest.

Next slices (`USERXP.md`), each on its own: accessories (§5); regression with a conquest floor
(§3); conquest per cell with `figura` and celebration (§4); trip hints from the curated sites (§7).

## 7. Content cards

One card per *(vegueria, figurine)* pair. Proposed fields:

- `vegueria` (slug, as in the vision events: `VISION.md` §11), `figura`
- `titol`, `text_base` (documented, longer text)
- `tipus_relat`: fet històric / tradició / llegenda (never present a legend as fact)
- `fonts`: sources and entities that validate it
- `text_adaptat` (per age band, generated and reviewed), `audio` (file path)
- `curiositats` (optional)

## 8. Safety and cultural quality

- No personal data from children; no open chat: the assistant only answers from our stories
  and photo captions (§6.1). Its decision log stores what children say: delete
  `api/runs/` after the event.
- Content limited to the reviewed cards; visible sources (family/school mode later).
- Respect Catalan dialectal varieties; give visibility to small towns, not only big cities.

## 9. Add-ons

### If we have time during the hackathon

- ~~**Oral questions**~~ — done 2026-12-12: the mic button on the phone page is the ask button
  (§6.1 "The kid asks out loud"). `&ask=0` goes back to captions only.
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
| AINA API unreachable (connection resets seen 2026-12-11) | Short connect timeout + retries; keyword routing, fixed messages and "best title" answers as fallbacks (§6.1) |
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
5. ~~Interactive or narrative only~~ — decided: the ruc asks one question per story; the child
   asking freely comes later (`USERXP.md` §8). Remaining game-design questions: `USERXP.md` §14.
6. Check AinaHack rules on what can be prepared before the event (map, markers, content).
7. ~~Event contract field name~~ — decided: `vegueria` (`VISION.md` §11). Events stream on
   `/ws/events`; mock mode for development.

## 12. Deliverables

- Working prototype and live demo (≈ 3 min: place figurine → text + voice, twice or three times).
- Code in a Git repository.
- Explicit list of AINA resources used and where.
- Short explanation of the architecture.
