# USERXP.md — Enruca't user experience

*Agreed design for the game loop and the companion character, plus the variants we considered.
Decided 2026-12-11 in a team brainstorm. Numbers marked "start" are starting values, to tune
after playtesting.*

Product context: `PROJECT.md`. Vision (map, figurine, vegueria detection): `vision/VISION.md`.
The vision event contract (`{figura, vegueria}` on `/ws/events`) does **not** change with this design.

---

## 1. Pitch and audience

- **Single player**, children of **6–8 years** (target, not a strict range).
- Every text is available **both as text and as audio** (Matxa TTS), so non-readers can play.
- The **physical board is the logbook** of Catalonia (8 vegueries). The **ruc**, a little
  Catalan donkey called **Enruc**, is the companion who guides the child. **Family trips** to real places
  complete the map.
- Goal: get children familiar with Catalan culture (castells, gegants, stories and folklore) through a
  physical object, and get them **out to visit** the places. Visiting is what makes the game last.

## 2. Core loops

### Home loop (minutes, any day)
1. The child places a figurine (casteller, gegant, llibre) on a vegueria of the board.
2. The vision pipeline detects it. The **ruc announces it**: *"Has posat el Gegant al Pirineu!"*
3. The ruc **narrates a story** for that (vegueria, figura) pair: random among the available
   ones, **unheard ones first**. The text is shown at the same time.
4. At the end the ruc **asks one question** with 2–3 picture answers. The child answers by voice
   or by tapping a picture.
5. The ruc reacts and gains XP and mood (§3). If the cell is not conquered yet, the ruc ends with
   a **trip hint**: *"Si vols conèixer-me de debò, vine a veure'm a Solsona!"*

Stories are **never locked**: the home loop always works, even with zero conquests.

### Outdoor loop (weeks, with the family)
1. The ruc proposes a trip to a **curated site** for a cell (§7).
2. The family goes there. A **parent takes the photo inside the app** (the parent step is
   "mode família": a long-press, so the child doesn't get lost in the camera and gallery).
3. The app reads the browser **geolocation at the moment of the photo**. If it falls inside the
   vegueria, the cell (vegueria × figura) is **conquered**.
4. Back home, the ruc celebrates, evolves if it has earned it (§3), and remembers the trip in later
   stories: *"Recordes quan vam anar a veure els castells a Valls?"*

## 3. The ruc (companion, tamagotchi-like)

**Memory.** The ruc knows the child's name and what they have done together (stories heard,
cells conquered, vegueries completed) and uses it when it talks: *"Hola Laia! Ja tenim 5
territoris. Avui on anem?"*

**What feeds it** (gives XP and raises its mood). The numbers are starting values:

| Action | XP |
|---|---|
| Listen to or read a full story | +10 |
| Answer the ruc's question | +5 |
| Complete a challenge (§7) | +20 |
| Outdoor conquest | +100 |

**Mood** follows his most neglected need: *content*, *normal* or *trist* (details in §3.2).
Mood changes only the ruc's face and phrases, never the progress.

**Phases (evolution).** There are 3 phases. The XP thresholds are starting values:

| Phase | Reached at | Floor (can't regress below it) once the child has |
|---|---|---|
| Ruquet | start | — |
| Ruc | 150 XP | 3 conquests |
| Ruc savi | 500 XP | 8 conquests |

**Style branch by dominant figurine.** Each figurine adds points to its own branch (stories,
answers and conquests of that figurine). When the ruc reaches the Ruc and Ruc savi phases, it
takes the style of the figurine with the most points:
- **casteller**: strong and acrobatic (faixa-style look);
- **gegant**: tall and festive;
- **llibre**: wise and magical.

So the ruc looks different depending on how the child has played. Ties keep the current style.

**Regression.** After about 14 days without playing (start value), the ruc goes down one phase,
and one more for every further 14 days. It **never goes below the floor** set by the outdoor
conquests, and it **never loses accessories** (§5). When the child comes back, the ruc says it
missed them, and a little play brings back its mood.

### Enruc's states, as the child experiences them

Enruc is the ruc. At any moment he is described by **three independent layers**, so he can be,
for example, a *Ruc gegant* (form) who is *trist* (mood) and is *telling a story* (activity).

| Layer | Question it answers | Values | Changes over |
|---|---|---|---|
| **Activity** (§3.1) | What is he doing now? | waiting, greeting, announcing, telling, asking, reacting, evolving, dozing | seconds |
| **Mood** (§3.2) | How does he feel? | content, normal, trist | minutes in the demo, about a day at home |
| **Form** (§3.3) | Who has he become? | Ruquet, Ruc, Ruc savi + style | weeks |

✅ = on the phone today, 🔜 = designed, not built. The technical side is in `PROJECT.md` §6.2;
what he says is in `api/enruc_lines.txt`.

#### 3.1 Activity: one thing at a time

```mermaid
stateDiagram-v2
    [*] --> Greeting: map aligned
    Greeting --> Waiting
    Waiting --> Announcing: figurine placed + OK
    Announcing --> Telling: there is a story
    Announcing --> Waiting: no story for this pair
    Telling --> Asking: heard to the end
    Telling --> Waiting: child stops it
    Asking --> Reacting: child taps an answer
    Asking --> Dozing: ignored for 10 s
    Reacting --> Waiting
    Waiting --> Dozing: 3 remarks ignored
    Dozing --> Waiting: child taps him
    Dozing --> Asking: child taps him, question still open
    Dozing --> Announcing: figurine placed + OK
```

| State | Starts when | The child sees and hears | The child can | Ends when | |
|---|---|---|---|---|---|
| **Greeting** | The map is aligned | He says hello by name; if he is not content, he also says what he would like | Place a figurine | He finishes | ✅ |
| **Waiting** | Nothing else is going on | He breathes in his corner. Every 40–70 s he does something on his own: hops, looks around, makes a remark or asks for what he needs most | Place a figurine, tap him (he hops) | The child acts, or ignores 3 remarks | ✅ |
| **Announcing** | A figurine stays on a vegueria and the child taps **OK** | *"Has posat el Gegant al Penedès!"* and a line leading into the story | Tap the bubble to stop him | He finishes; if he knows no story for the pair he says so and suggests another figurine | ✅ |
| **Telling** | The announcement ends | Title and text in the bubble, and the narration. A story not heard before if there is one, else a retelling (*"Recordes…?"*) | Tap the bubble to stop it | The story ends. Stopped early, it doesn't count: no XP, no question | ✅ |
| **Asking** | The story was heard to the end | One question and 3 answers, plus *"No me'n recordo"* | Tap an answer, even before he finishes speaking | An answer, or a new figurine (the question is dropped, no penalty) | ✅ |
| **Reacting** | An answer is tapped | Right: *"Iii-haaa!"*. Wrong or don't know: encouragement. **Always** the right answer, highlighted | Listen | He finishes | ✅ |
| **Evolving** | XP reaches a new phase, after a story (before the question) or after an answer (after the reaction) | Flash, new look, *"Estic creixent! Ara sóc un Ruc gegant!"* | Watch | He finishes, then the loop continues | ✅ |
| **Dozing** | 3 remarks in a row ignored, or a question ignored for 10 s (it stays open) | asleep, with a "Zzz", silent | Tap him, answer, or place a figurine: he wakes at once | The child acts | ✅ |
| **Receiving a photo** | A figurine is on the map and the family taps 📷 and uploads a photo they already have. It is saved at that vegueria (no figurine: he asks for one first) | He looks at it, hops and thanks them | Wait, or place a figurine | He finishes | ✅ |
| **Listening / thinking** | The child talks to him (§8, later) | Visible sign that he is listening, then preparing a reply | Talk | He answers | 🔜 names reserved in the app |
| **Hinting a trip** | After the reaction, if the cell is not conquered | *"Vine a veure'm a Solsona!"* (§2, §7) | Pick another figurine, or plan the trip | He finishes | 🔜 |
| **Celebrating** | A cell is conquered; bigger if the vegueria is complete | Party, then accessory + easter egg + badge (§4, §5) | Watch | He finishes | 🔜 |

Rules that hold in every state:
- **The child is in charge.** Tapping **Nova figura** interrupts whatever he is doing; he then
  waits for the next figurine and its OK.
- **He never interrupts himself.** Remarks and mood reactions wait until he is not announcing,
  telling, asking, reacting or evolving.
- **He never nags.** After 3 ignored remarks he goes quiet. Dozing is not a punishment, and he
  can doze in any mood.
- **Nothing blocks.** Without sound the text is still on screen (stories stay long enough to be
  read), every question has a way out, and an answer lost by the network can be tapped again.

#### 3.2 Mood: what he needs

Each need fills up with time and empties when the child feeds it. The icons above him show how
satisfied each one is, and a neglected need pulses.

| Need | Fed by | Asks with | |
|---|---|---|---|
| 📖 **Història** | Hearing a story to the end | *"Tinc moltes ganes d'explicar-te una història!"* | ✅ |
| 🎲 **Joc** | Answering his question, right or wrong | *"Juguem?"* | ✅ |
| 📷 **Foto** | A photo or a conquest | *"…fes-ne una foto i me l'ensenyes!"* | ✅ |

| Mood | When (most neglected need) | How he looks | How he behaves |
|---|---|---|---|
| **Content** | below 50 % | Lively | Cheerful remarks |
| **Normal** | 50–79 % | Calm | Looks around, sometimes asks for what he needs |
| **Enyorat** (`trist` in the code) | 80 % or more | Droopy and slower, and he asks with his eyes. **No tear and no grey**: a 6-year-old reads a crying companion as their own fault, and the tone rule below forbids that | Sighs and yawns, says he missed the child, asks for what he needs |

- When his mood changes he says so, once he is free. One round (story + answer) brings him back to
  *content*, unless he has been waiting for a photo for long.
- A new child always meets a *content* Enruc: needs start counting when he is born.
- 📖 and 🎲 take **10 minutes** to fill in the demo and should take **about a day** at home.
  📷 takes a day already; at home it should take longer, since trips are weeks apart.
- **Tone:** he misses the child but never blames them. Neglect never costs XP or stories.

#### 3.3 Form: how he grows

| Process | What the child notices | |
|---|---|---|
| **Growing** (Ruquet → Ruc → Ruc savi) | XP bar fills with stories and answers, then he evolves | ✅ |
| **Taking a style** | At each new phase he takes the look of the figurine played most: casteller, gegant or llibre | ✅ |
| **Dressing up** | One permanent accessory per completed vegueria (§5) | 🔜 |
| **Shrinking** | After ~14 days away he is one phase smaller, never below the floor of the trips made. He says he missed the child, not that they lost something | 🔜 |

## 4. Conquest

- **Unit: the cell** (vegueria × figura), so the board has **24 cells**.
- **Check:** browser geolocation (`navigator.geolocation`, needs HTTPS) taken **when the photo
  is shot in the app**. The point is mapped to a vegueria with `find_vegueria_by_point`
  (`api/main.py`, comarca polygons in Mongo). We do **not** check what is in the photo.
- The conquest is stored in `conquestes` (user, vegueria, photo) together with the figurine.
  The figurine is the cell being pursued: the one on the board or picked from the hint.

## 5. Completing a vegueria

When all 3 cells of a vegueria are conquered, the child gets:
- an **accessory** for the ruc, one per vegueria, which it wears from then on (examples, to
  decide: a faixa for Camp de Tarragona, a wool cap for Alt Pirineu i Aran, a barretina, …);
- an **easter egg**: a funny fact or curiosity about the place, narrated by the ruc;
- a **badge** in the territory list.

Accessories are how evolution shows on top of the phases, and they are permanent.

## 6. Territory list

One screen listing the 8 vegueries, each with its 3 figurine icons marked conquered or pending,
its badge if completed, and the **next trip hint** for a pending cell. It is the "what's left"
view, so the child can see the long-term goal.

## 7. Challenges and trip hints

- Proposed by the ruc from **fixed templates**, for example:
  - home: *"Escolta 2 històries de Ponent"*, *"Respon 3 preguntes del Gegant"*;
  - outdoors: *"Visita la plaça del Blat de Valls per conquerir el Casteller del Camp de
    Tarragona"*.
- The sites come from a **hand-curated list of 1–3 sites per cell**, taken from the archive
  place names (`data/localitzacions.json`, used by `api/ingest.py`) and reviewed by a person.
  Each cell mixes places that can be visited **any day** (a square, a casa dels gegants, the lake
  of a legend) with optional **festes** on specific dates. **No AI-invented places.**

## 8. Voice interaction

- **The ruc asks:** one question per story, 2–3 picture answers, answered **by tapping** — a tap
  always works, so a failed transcription never blocks the game.
- **And the child asks** (built 2026-12-12): when a story ends the ruc invites a question out
  loud — *"Tens algun dubte o alguna curiositat?"* — and waits ~7 s with the mic button glowing.
  A question is transcribed (Whisper) and answered **only from our stories** (`ask` action of
  `api/assistant.py`); if the child says nothing, the ruc asks his own question as before. If the
  child does ask, his question waits until their doubt is answered: it is deferred, never
  dropped. Where there is no microphone (or `&ask=0`) he does not offer it at all.
- The whole spoken turn measures ≈3–4.5 s from the child's last word, of which they hear the ruc
  after a few hundred ms because his "deixa'm pensar" line is pre-recorded (`PROJECT.md` §6.1).
  **Whisper has still not been measured on a child's voice**, only on a synthetic one.
- The ruc has a single Matxa voice, which is what makes it a character.

## 9. Art

First pass **AI-generated** with one fixed style: 3 phases × 3 styles (only the base look in the
Ruquet phase), mood variants (content / normal / trist), and accessories as transparent PNG
layers placed on top. A teammate may redraw by hand later.

## 10. Demo (~3 min)

Seeded demo user with a name, a few conquests and one vegueria at 2 of 3 cells. All four of
these must be shown:
1. **Detects and narrates:** the ruc greets the child by name, detects figurine + vegueria and
   narrates the story with text on screen, then asks its question.
2. **Live conquest:** a photo with geolocation taken at the hackathon venue conquers a cell of
   that vegueria (Barcelona, to confirm).
3. **Live evolution:** that conquest completes the vegueria, so the ruc puts on the accessory
   (and/or changes phase) and tells the easter egg. The badge appears in the list.
4. **Passing of time:** a debug "time travel" control jumps days ahead, so the ruc becomes
   *trist* and regresses a phase (down to its floor), then recovers when the child plays.

## 11. Data and content needed

| What | Where | Notes |
|---|---|---|
| Ruc state: name of the child, phase, style, XP per figurine, last interaction, accessories, story ids heard | `users` doc (new `ruc` field) | Mood and regression are computed from the last interaction date when the user is read, so no background job |
| Stories, several per (vegueria, figura) pair | `stories` (exists) | `GET /users/{id}/story` exists; change it to prefer unheard stories |
| 1 question per story, 2–3 picture answers, the correct one | `stories` (new field) | ALIA draft + human review |
| 1–3 curated sites per cell | new JSON/collection | name, comarca, coordinates, photo, always-open or festa date |
| 1 accessory + 1 easter egg per vegueria | new JSON | easter egg reviewed by a person, like the stories |
| Conquests | `conquestes` (exists) | add `figura` |
| Narration | `/assistant/speak` (Matxa, exists) | cache the fixed phrases of the ruc |

## 12. Privacy

- Store **the vegueria only**, not the child's lat/lon. Today `images` stores `lat`/`lon`:
  this has to change (or the values have to be rounded).
- No open chat in the MVP. The ruc only asks its own questions.
- No photos of other children are shown. The galleries show the archive plus the child's own photos.

## 13. Variants considered (log)

Kept for reference. Not in the agreed design unless noted.

| Topic | Variant | Why not (now) |
|---|---|---|
| Decay | Pure tamagotchi: back to the initial state | Family trips are weeks apart, so the child would lose everything between trips and quit |
| Decay | Regression without a floor | Outdoor conquests are the hardest effort and should never be undone |
| Mood | By days since the last interaction: content / avorrit / adormit | Replaced by needs (§3.2): the child sees what he wants and how to cheer him up. Dozing is now an activity (§3.1) |
| Decay | Fast pace (hours/days) | Too much pressure for 6–8 years |
| Evolution | By home vs outdoor play (storyteller / explorer) | Less tied to the culture content; possible later as a second axis |
| Evolution | Linear, one branch | Simplest art, but the child's choices wouldn't show |
| Evolution | Only accessories, no phases | Phases + accessories chosen: phases follow activity, accessories mark completions |
| Character | Robot / bestiari creature (drac, follet) / child picks | The ruc català is a Catalan symbol; picking multiplies the art |
| Character | One of the 3 figurines as narrator | A neutral companion who reacts to all 3 figurines works better |
| Progression | 3 levels per cell (discover / home challenge / trip) | Simplified: stories are always free, the trip conquers |
| Progression | Collectible card album from archive photos | Could become the gallery of a conquered cell |
| Progression | Mission chain across vegueries (narrative quest) | Lots of hand-written content; maybe one scripted mission later |
| Conquest | Per vegueria (8) instead of per cell (24) | Too fast and less specific |
| Conquest | Must be within ~2 km of a curated site | Stricter, needs coordinates per site and frustrates near misses |
| Conquest | Old gallery photos with EXIF GPS (fills the map on day 1) | iOS Safari often strips GPS on upload: test on real phones first |
| Conquest | Check what is in the photo (CLIP etc.) | Not reliable with children's photos |
| Challenges | Generated by ALIA | Risk of invented places; maybe ALIA only phrases a curated item |
| Interaction | Open "Pregunta al ruc" | Planned for after the MVP (§8) |
| Board | Conquests and the child's trip photos drawn over the board in AR | Good fit with "board = logbook"; homography and vegueria mask already exist; after the MVP |
| Board | Physical stickers on conquered vegueries | Must avoid the base colours (cyan, royal blue, magenta) and not cover the map texture used for tracking |
| Outdoor | Calendar of castells and festes ("this Saturday in Valls") | Strong reason for families to go out; add-on |
| Social | Leaderboard / other children's photos | Privacy and moderation for minors |

## 14. Open questions

1. Which accessory and which easter egg for each of the 8 vegueries.
2. The curated site list (1–3 per cell): who builds and reviews it.
3. Who writes and reviews the question for each story.
4. XP thresholds, mood and regression timings: tune after a playtest with a child.
5. The demo vegueria (hackathon venue) and the seeded demo user's state.

---

## 15. The phone screen: how it looks and how a 6-year-old learns it

*Added 2026-12-12. This section is the UI plan for `vision/client/index.html` (the only screen the
child touches). The game design above does not change: this is how it is shown and taught.*

### 15.1 The five rules of the screen

1. **The screen is one card.** The game is a cream card with an outlined border and a stud in
   each corner; the camera is a dark **window** cut into it, the ribbon sits on the band above
   the window and the buttons on the band below, and Enruc leans on the window's bottom-right
   corner. Nothing floats on bare video any more, which is what made the old screen read as
   scattered pieces. On a wide screen the card keeps its phone shape and is centred
   (`--appw`, `--ax`, `--top`, `--bot`, `--vh`), so a laptop shows what the phone shows.
2. **One instruction at a time.** The top ribbon never shows more than one short sentence, in
   Catalan, next to a drawn icon: *(map) Encaixa el mapa vermell amb el dibuix*. The button that
   answers that instruction **pulses** until it is pressed, so a non-reader can play by following
   the glow.
3. **Only the child's buttons are on the screen.** The bottom bar holds at most one big action
   (+ one small way back). Everything for grown-ups and for the demo (bases/finger source,
   debug overlay, calibration, re-align) lives in the **grown-ups panel** (§15.4), which a child
   cannot open by accident.
4. **Every control is a sticker.** White or coloured card, thick ink outline, hard shadow,
   rounded corners, Fredoka, minimum 56 px tall (the big action is 72 px) — the same look as the
   login page (`web/style.css`), so the two screens feel like one game.
5. **No emoji, anywhere** (§15.6). Every picture on the screen is either one of our own line
   icons or the mascot's own art. Emoji are drawn by the phone, so they change from device to
   device, they clash with the pixel-art mascot, and some of them (the crying face) carry a
   feeling we deliberately do not want.

### 15.2 The flow, as the child walks through it

| Step | Ribbon says | What pulses | What the child does |
|---|---|---|---|
| Tutorial (first time) | — | *Som-hi!* | Watches 5 cards, listens to Enruc (§15.3) |
| Guide | *(map)* Encaixa el mapa vermell amb el dibuix | **Encaixa!** | Drags and pinches, then presses Encaixa |
| Point, nothing seen | *(figurine)* Posa una figura al mapa! | nothing (there is nothing to press yet) | Puts a figurine down |
| Point, a pair is stable | *(sparkle)* Ja ho tens! Prem el botó verd | **Som-hi!** (green) | Presses it |
| Story | *(book)* Escolta la història de l'Enruc! | nothing | Listens; may tap the bubble to stop |
| Question | *(question)* Toca la resposta que creguis! | the three answer cards | Taps one |
| Done | *(figurine)* Prova amb una altra figura! | **Una altra figura** | Starts again |
| Lost tracking | *(crossed eye)* No veig el mapa! Torna a apuntar-hi | **the map button** (small) | Points the phone back |
| Two figurines | *(warning)* Posa només una figura al mapa (big orange card) | nothing | Takes one away |

Nothing in this flow is a dead end: every error line says what to do next, and the lines a child
cannot act on (no camera, no HTTPS, geometry missing) end with *"Crida un adult!"*.

### 15.3 The tutorial (`#tut`)

Full-screen, on the first run only (`localStorage enruc_tut_v1`), replayable any time with the
**?** button, forced with `?tut=1`, skipped with `?tut=0` or the *Salta* link. Five cards, each
with a big picture, **one** short sentence, and Enruc's own voice reading it (`/assistant/speak`;
if there is no TTS the text alone is enough, and the card waits for the child). The first tap
unlocks the audio (iOS), so every card carries a speaker button that says its line again.

| # | Picture | What he says |
|---|---|---|
| 1 | The ruquet himself, animated (`enruc_ruquet_talk.webp`) | *Hola! Sóc l'Enruc, el teu ruc. Juguem amb el mapa de Catalunya!* |
| 2 | A phone looking at the real outline of Catalonia (`CAT_PATH`, §15.7) | *Mira el mapa de la taula amb el mòbil i encaixa el mapa vermell a sobre.* |
| 3 | The three mascots: casteller, gegant, llibre | *Posa una figura al mapa, al lloc que vulguis. Només una!* |
| 4 | A miniature of the real green button | *Prem el botó verd i t'explicaré una història d'aquell lloc.* |
| 5 | Miniatures of the three answer cards and the camera button | *Al final et faré una pregunta. I amb el botó de la càmera m'ensenyes una foto. Som-hi!* |

Card 4 and 5 show **the very controls** the child will have to press, in the same colours and
shapes as the real ones, so recognising them needs no reading.

Dots show how many cards are left. The tutorial is **never shown on top of a story**: it only
opens from the **?** button or at start-up.

### 15.4 The grown-ups panel (`#grown`)

Opened with a **long press (1 s) on the ?** button, or with `?adults=1`. It is a plain list, in
Catalan, of everything the child's screen no longer shows: *Mode: figures / dit*, *Quadrícula de
proves* (the debug overlay and the fps status), *Torna a encaixar el mapa*, and the state of the
camera and the server. The developer panel (`?dev=1`, Enruc's state and time travel) is unchanged
and separate.

### 15.5 Enruc on screen

Bigger (`--ruc: min(46vw, 230px)`), his bubble in white with a tail and 18 px text, and the
question as **three coloured answer cards** (A sky, B sun, C grape) plus a soft *No me'n recordo*.
A right answer pops the card green and throws confetti; a wrong one marks the card tapped and the
right one, and he encourages.

Above him there is **no mood face**: his own drawing is how he feels. What he would like is
three **badges**, each big enough to read across a table: a sky one with a book (a story), a
purple one with a die (a question), a yellow one with a photo — solid two-tone icons, not thin
lines — and under each a chunky bar of how satisfied that need is. The one he wants most (80 % or
more) turns **coral and bounces**, so a child sees at once what Enruc is asking for. **He never cries** (§3.2): no tear, no grey
filter; droopy ears and a sigh are how he asks for attention. His form (Ruquet → Ruc casteller /
gegant / del llibre → savi) is the art itself, so growing up is something the child *sees*.

### 15.6 Pictures: the icon set and the mascot

- **Line icons** (`ICON` in the page): one SVG path each on a 24×24 grid, drawn with the current
  text colour and a 2.1 px round stroke, so they sit inside buttons and sentences like letters.
  About two dozen: map, figurine, camera, picture, mic, speaker, book, die, question, star,
  sparkle, hand, crossed eye, sun, warning, undo, play, clock, ear, bubble, target, close, skip,
  gear, arrow. `svg("name")` returns one, ready for `innerHTML`.
- **The map of Catalonia** (`CAT_PATH`): the real outline from `assets/map_geometry.json`,
  simplified to about 1.8 kB (Douglas-Peucker, 3 map px) and drawn with `catMap()`. The tutorial
  uses it to say "the map on the table" without a photo.
- **The mascot** (`MASCOT`, `mascot(form)`): `vision/assets/enruc_<form>.png`, transparent pixel
  art. `ruquet` is Enruc himself; `casteller`, `gegant` and `llibre` are both his grown-up styles
  and **the three figurines of the board**, so the same drawing names the figurine in the chips,
  in the "Gegant · Penedès" pill and in the tutorial. Pixel art is never smoothed
  (`image-rendering: pixelated`), and there is no emoji fallback left: if a file is missing,
  nothing is drawn.

### 15.7 What is kept

Everything that worked before still works and is reachable: align/re-align, bases and finger
sources with the figurine chips, the multi-figurine warning, the mic with its live captions, the
photo upload (still a long press, still the adult's step), the debug overlay and fps status, the
calibration page, and `?enruc=0` for the plain narration.
