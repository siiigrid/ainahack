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
5. The ruc reacts and gains XP and mood (§3), then shows photos of the place: *"Quan hi vagis,
   recorda't de penjar les teves!"*. Hearing the story **explores** the vegueria and opens its
   photo missions in Viatges (§4).

Stories are **never locked**: the home loop always works, even with zero conquests.

### Outdoor loop: Viatges (weeks, with the family)
1. On the board the child hears a story of a vegueria: that vegueria is **explored** and its three
   **photo missions** open in **Viatges**, the travel map (§4–§6).
2. On a trip, the child opens **Viatges**, taps the region and picks a mission: an emblematic
   place (the Sagrada Família, Montserrat, the Seu Vella…). Enruc tells a short story of it, then
   asks *"Preparat per pujar la foto?"* with what to photograph.
3. A photo from the camera or the gallery goes up; Enruc reacts, the mission is ticked and the
   region on the map gets stronger. The third mission **conquers** the vegueria (gold, medal).
4. An AINA vision model checks that the photo shows the place (§4). If it clearly doesn't, the
   mission does not count: Enruc says what he sees and offers **Torna-ho a provar**. No GPS check.

## 3. The ruc (companion, tamagotchi-like)

**Memory.** The ruc knows the child's name and what they have done together (stories heard,
missions done, vegueries conquered) and uses it when it talks: *"Hola Laia! Ja tenim 5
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
| **Reacting** | An answer is tapped | Right: *"Iii-haaa!"*. **First wrong tap:** *"Uix, aquesta no és! Torna-ho a intentar!"*, that card turns red, the question stays open and the answer is **not** said. Second wrong tap or *No me'n recordo*: encouragement and the right answer, highlighted | Listen, or tap another card | He finishes | ✅ |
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

## 4. Conquest (decided 2026-12-12)

- **Unit: the vegueria**, 8 of them. Each one goes through **stages**, which the travel map paints:

  | Stage | When | On the map |
  |---|---|---|
  | 0 locked | no story of it heard yet | grey, padlock; its missions say *"Primer escolta una història d'aquí amb el mapa de la taula"* |
  | 1 explored | a story of it heard to the end on the board | its own light colour, *0/3* |
  | 2 on the way | 1 or 2 of its missions done | its colour, strong, *n/3* |
  | 3 conquered | 3/3 missions, or an older conquest (the seeded `conquestes`) | gold, medal |

- **Missions:** 3 per vegueria, emblematic places that can be visited any day, in
  `data/missions.json` (place, town, what to photograph, a 2–3 sentence story for 6–8 year
  olds, the figurine that gets the XP). **A draft by Claude, not reviewed by the team yet**
  (`reviewed: false`).
- **XP:** a mission +20 to its figurine (once; redoing it only replaces the photo), the third one
  +100 more (§3 table). The photo feeds the `foto` need and is private, like every family photo.
- The conquest is stored in `conquestes` (user, vegueria, the last photo, `source: "missions"`).
- **Photo check** (decided 2026-12-12, `api/photo_check.py`): before anything is stored, an AINA
  vision model (`gemma4`) gets the photo and **the target hidden among 5 places of other
  vegueries** (naming only the target made it "see" what it was told), and says which one it is,
  or none. Picked the target → it counts (*"Sí, és la Sagrada Família!"*). Picked another place or
  none → **it doesn't count**: nothing is stored, no XP, an earlier photo of the mission stays,
  Enruc says what he sees (*"Mmm... en aquesta foto hi veig una platja. No hi trobo la Sagrada
  Família. Ho tornem a provar?"*) and the button becomes **Torna-ho a provar**. Unsure about
  "none" → counts (a blurry photo taken in the right place is not punished). The API down → counts,
  stored as unchecked: a photo is never lost to a network error. It takes **5–20 s** (the model
  always reasons first; after 20 s the photo counts unchecked), so a *"Comprovant la foto..."* card with a wheel of dots covers the
  screen and Enruc says *"deixa'm mirar-la bé"*. Measured in PROJECT.md §6.2 (slice 8). It
  cannot tell two similar squares or stone towers apart: it stops a beach, a room, a toy or a
  screen, not a near miss. `PHOTO_CHECK=0` turns it off.
- **Change or delete the photo:** a done mission shows the child's photo with **Canvia la foto**
  (on reopening it, the green ready card says it) and **Esborra**. Esborra asks *"Segur que
  l'esborrem?"* **Sí / No** in the same row. Sí: the photo is deleted, the mission is to do again
  and a vegueria at 3/3 drops back to 2/3 (its missions conquest is removed). A new photo goes
  through the same check. XP is paid **once** per mission and per conquest, whatever is deleted
  and uploaded again (`missions_paid`, `conquests_paid` in the enruc doc).
- **Not checked:** where the photo was taken (GPS: later). Logic: `api/enruc.py` (`map_stage`),
  endpoints `GET /assistant/enruc/{user}/map` and `POST /assistant/enruc/mission`.

## 5. Completing a vegueria

When a vegueria is conquered (stage 3), the child gets confetti, Enruc's *"Hem conquerit…!"*, the
gold region with its medal on the map, and +100 XP. Still to do: an **accessory** for the ruc, one
per vegueria, worn from then on (a faixa for Camp de Tarragona, a wool cap for Alt Pirineu i
Aran…), and an **easter egg** fact narrated by the ruc.

## 6. The travel map (Viatges)

Home → **Viatges**: the team's pixel-art drawing of Catalonia (`data/figures/mapa.png`) with our
vegueria borders drawn on it by `vision/fit_travel_map.py` (→ `vision/assets/viatges_map.webp`
and the regions in `viatges_regions.json`), each region painted by its stage (§4). Tapping a
region opens its sheet: stories heard, questions right, photos x/3, and its three missions
(a tick and the child's photo when done). It is the "what's left" view, the long-term goal.

## 7. Missions and trip hints

The missions *are* the trip hints: each says what to photograph (*"Fes una foto de les torres de
la Sagrada Família."*). Only very well-known real places; the list is a draft to review (§4). Home
challenges (*"Escolta 2 històries de Ponent"*) are still a later idea.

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

Seeded demo user with a name, a few conquests and one vegueria at 2 of 3 missions. All four of
these must be shown:
1. **Detects and narrates:** the ruc greets the child by name, detects figurine + vegueria and
   narrates the story with text on screen, then asks its question.
2. **Live conquest:** in Viatges, the third photo mission of that vegueria (Barcelona, to
   confirm) is done live: confetti, the region turns gold on the map.
3. **Live evolution:** the +100 XP of that conquest makes the ruc change phase (the accessory and
   the easter egg are still to do, §5).
4. **Passing of time:** a debug "time travel" control jumps days ahead, so the ruc becomes
   *trist* and regresses a phase (down to its floor), then recovers when the child plays.

## 11. Data and content needed

| What | Where | Notes |
|---|---|---|
| Ruc state: name of the child, phase, style, XP per figurine, last interaction, accessories, story ids heard | `users` doc (new `ruc` field) | Mood and regression are computed from the last interaction date when the user is read, so no background job |
| Stories, several per (vegueria, figura) pair | `stories` (exists) | `GET /users/{id}/story` exists; change it to prefer unheard stories |
| 1 question per story, 2–3 picture answers, the correct one | `stories` (new field) | ALIA draft + human review |
| 3 photo missions per vegueria | `data/missions.json` (done, Claude draft) | place, town, what to photograph, story, figurine; team review pending |
| 1 accessory + 1 easter egg per vegueria | new JSON | easter egg reviewed by a person, like the stories |
| Conquests | `conquestes` (exists) | add `figura` |
| Narration | `/assistant/speak` (Matxa, exists) | cache the fixed phrases of the ruc |

## 12. Privacy

- Store **the vegueria only**, not the child's lat/lon. Today `images` stores `lat`/`lon`:
  this has to change (or the values have to be rounded).
- No open chat in the MVP. The ruc only asks its own questions.
- No photos of other children are shown. The galleries show the archive plus the child's own photos.
- A mission photo is sent to the AINA API once, for the photo check (§4), like the voice clips
  already go to its Whisper. We keep nothing there; the photo stays private in our database.

## 13. Variants considered (log)

Kept for reference. Not in the agreed design unless noted.

- **Cells and GPS (the first conquest model, replaced 2026-12-12).** The unit was the cell
  (vegueria × figura, 24 cells), conquered by a photo taken in the app whose browser geolocation
  fell inside the vegueria, on curated sites per cell. Replaced by the vegueria stages and photo
  missions of §4 (no GPS for now; it may come back as a check on the mission photo).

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
| Progression | Collectible card album from archive photos | Could become the gallery of a conquered vegueria |
| Progression | Mission chain across vegueries (narrative quest) | Lots of hand-written content; maybe one scripted mission later |
| Conquest | Per vegueria (8) instead of per cell (24) | First rejected as too fast; **chosen 2026-12-12** with 3 missions each (§4), so it is not instant |
| Conquest | Must be within ~2 km of a curated site | Stricter, needs coordinates per site and frustrates near misses |
| Conquest | Old gallery photos with EXIF GPS (fills the map on day 1) | iOS Safari often strips GPS on upload: test on real phones first |
| Conquest | Check what is in the photo with local CLIP | Chosen instead: the AINA vision model (§4), which also says what it sees. CLIP needs torch on the laptop and only gives a score |
| Photo check | `deepseek-v4-flash` instead of gemma4 (run 20261212-0724) | 3× faster (p50 2.5 s, p90 6.5 s), the same on right photos and other places, but more permissive with archive photos (23% vs 8%) and 11% empty answers (would need one retry). Kept gemma4 for now; switch with `PHOTO_CHECK_MODEL=deepseek-v4-flash` |
| Photo check | `glm5.3-flash` (run 0726) | p50 4.3 s, but rejects more right photos (89% accepted) and lets 25% of archive photos through; 10% empty answers |
| Photo check | Ask "is this <place>?" | Measured 2026-12-12: the model saw what it was told (16% of other places and 25% of archive photos accepted). Replaced by the hidden-target choice |
| Challenges | Generated by ALIA | Risk of invented places; maybe ALIA only phrases a curated item |
| Interaction | Open "Pregunta al ruc" | Planned for after the MVP (§8) |
| Board | Conquests and the child's trip photos drawn over the board in AR | Good fit with "board = logbook"; homography and vegueria mask already exist; after the MVP |
| Board | Physical stickers on conquered vegueries | Must avoid the base colours (cyan, royal blue, magenta) and not cover the map texture used for tracking |
| Outdoor | Calendar of castells and festes ("this Saturday in Valls") | Strong reason for families to go out; add-on |
| Social | Leaderboard / other children's photos | Privacy and moderation for minors |

## 14. Open questions

1. Which accessory and which easter egg for each of the 8 vegueries.
2. The 24 photo missions (`data/missions.json`, a Claude draft): the team reviews places and stories.
3. Who writes and reviews the question for each story.
4. XP thresholds, mood and regression timings: tune after a playtest with a child.
5. The demo vegueria (hackathon venue) and the seeded demo user's state.

---

## 15. The phone screen: how it looks and how a 6-year-old learns it

*Added 2026-12-12. This section is the UI plan for `vision/client/index.html` (the only screen the
child touches). The game design above does not change: this is how it is shown and taught.*

### 15.1 The rules of the screen

0. **Three screens, always a way home** (2026-12-12, after the first phone test: "each part works,
   the navigation is messy"). Before them, on every page load, a **cover** (`#cover`): the title
   *Enruca't*, one line (*Descobreix Catalunya amb el teu ruc: històries, preguntes i viatges*)
   and the still ruquet, who does not talk. It has no buttons: any tap goes on to Home, and that tap
   unlocks the audio, so tutorial card 1 is read aloud. Casa never brings it back; `?splash=0`
   skips it. **Com es juga** stays on Home, not on the cover, so nothing competes with "tap
   anywhere". **Home** (`#home`) comes next: *Qui juga?* (one big button per
   child, from `/users`, remembered on the phone; `?user=` on the link still wins), then Enruc
   big with his greeting, his level and his three needs, the two ways to play — **Històries**
   (green: the board and the camera) and **Viatges** (blue: the travel map, no camera) — and
   **Com es juga**. The camera only starts on Històries. **Map setup** (the red outline, the grown-up's step) and
   **Play** (the game) are the camera screens, and both carry **Casa** in the bar. Casa pauses the
   game and goes back to Home; Històries returns to Play without re-aligning. `body[data-screen]`
   (`showScreen()`) says which screen is up.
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
3. **Only the child's buttons are on the screen.** The bottom bar holds one big action, with at
   most a small labelled way out on each side (Casa on the left; *De nou* or *Mapa* on the
   right). Nothing floats over the camera window: no tool buttons, no need badges, no XP
   chip. Everything for grown-ups and for the demo (bases/finger source, debug overlay,
   calibration) lives in the **grown-ups panel** (§15.4), which a child cannot open by accident.
   The mic is on (`&mic=0` hides it): tapping it, or his invitation after a story, lets the
   child ask out loud.
4. **Every control is a sticker.** White or coloured card, thick ink outline, hard shadow,
   rounded corners, Fredoka, minimum 56 px tall (the big action is 72 px) — the same look as the
   login page (`web/style.css`), so the two screens feel like one game.
5. **No emoji, anywhere** (§15.6). Every picture on the screen is either one of our own line
   icons or the mascot's own art. Emoji are drawn by the phone, so they change from device to
   device, they clash with the pixel-art mascot, and some of them (the crying face) carry a
   feeling we deliberately do not want.

### 15.2 The flow, as the child walks through it

| Screen · step | Ribbon says | Bar | What pulses | What the child does |
|---|---|---|---|---|
| Cover | — (*Enruca't*, its one line, the still ruquet, *Toca la pantalla per començar*) | — | the "Toca" line fades in and out | Taps anywhere |
| Home · nobody known | — (title *Qui juga?*) | — | — | Taps their name |
| Home | — (Enruc's greeting under him) | Històries · Viatges · Com es juga | **Històries** | Taps a mode (or Enruc: he says hello) |
| Viatges · map | — (*"On anem de viatge? Toca un lloc del mapa!"*) | Casa | nothing | Taps a region: its sheet (stats, 3 missions) |
| Viatges · locked region | — (*"Primer escolta una història d'aquí amb el mapa de la taula…"*) | Casa | nothing | Goes to Històries first |
| Mission · story | — (story screen: the place, its story read aloud) | Casa · Viatges | nothing | Listens |
| Mission · ready | — (*"Preparat per pujar la foto?"* + what to photograph, green **Puja la foto**; **Canvia la foto** if already done, with the current photo) | Casa · Viatges | **Puja la foto** | Picks a photo (camera or gallery) |
| Mission · checking | *"Comprovant la foto..."* card: the photo and a wheel of dots, 5–20 s | Casa · Viatges | nothing | Waits; Enruc: *"deixa'm mirar-la bé"* |
| Mission · delete | *"Segur que l'esborrem?"* under the photo | Casa · Viatges | **Sí** (coral) / No | Sí: the photo goes, the ready card says **Puja la foto**, Enruc: *"Fet, l'he esborrat!"* |
| Mission · not that place | — (Enruc says what he sees; the photo faded, *"No és aquest lloc?"*) | Casa · Viatges | **Torna-ho a provar** | Picks another photo |
| Mission · done | — (Enruc's reaction; confetti, more on 3/3; the photo with **Canvia la foto**) | Casa · **Viatges** | **Viatges** | Back to the map, the region one step stronger |
| Tutorial (first time, over Home) | — | *Som-hi!* | *Som-hi!* | Watches 7 cards, listens to Enruc (§15.3) |
| Setup | *(map)* Encaixa el mapa vermell amb el dibuix | Casa · **Encaixa!** · De nou | **Encaixa!** | Drags and pinches, then presses Encaixa |
| Play · nothing seen | *(figurine)* Posa una figura al mapa! | Casa · Som-hi! (off) · Mapa | nothing | Puts a figurine down |
| Play · a pair is stable | *(sparkle)* Ja ho tens! Prem el botó verd; Enruc announces it in his bubble (*"Has posat el Gegant al Penedès! T'explico una història!"*) | Casa · **Som-hi!** · Mapa | **Som-hi!** | Presses it (moving the figurine cuts him and announces the new pair) |
| Story · told | — (story screen, no camera: figurine + place on top, Enruc's line, the story text; no photos yet, one thing at a time) | Una altra figura | nothing | Listens and reads; *Pausa* / *Repeteix* under the text |
| Story · ready? | — (*Estàs preparat per a la pregunta?* with a green **Som-hi!**) | Casa · Una altra figura | **Som-hi!** | Says when to be asked |
| Story · question | — (the sentence with a blank, and the three answer cards under it) | Casa · Una altra figura | the three answer cards | Taps one; the cards stay, showing the right one |
| Story · round over | — (Enruc's reaction, then *"Ara et mostro unes fotos d'aquest lloc. Quan hi vagis, recorda't de penjar les teves!"*; under the question, up to 3 archive photos of that place and theme and the child's own photos of it) | Casa · **Una altra figura** | **Una altra figura** | Looks at the photos; back to the camera for another figurine, or home |
| Play · lost tracking | *(crossed eye)* No veig el mapa! Torna a apuntar-hi | Casa · Som-hi! · Mapa | **Mapa** | Points the phone back (or re-aligns) |
| Play · two figurines | *(warning)* Posa només una figura al mapa (big orange card) | unchanged | nothing | Takes one away |

Nothing in this flow is a dead end: every error line says what to do next, and the lines a child
cannot act on (no camera, no HTTPS, geometry missing) end with *"Crida un adult!"*.

### 15.3 The tutorial (`#tut`)

Full-screen, on the first run only (`localStorage enruc_tut_v1`, opened right after the cover's tap), replayable any time with
*Com es juga* on Home, forced with `?tut=1`, skipped with `?tut=0` or the *Salta* link. Seven cards, each
with a big picture, **one** short sentence, and Enruc's own voice reading it (`/assistant/speak`;
if there is no TTS the text alone is enough, and the card waits for the child). The cover's tap
unlocks the audio (iOS), so card 1 speaks on its own; every card also carries a speaker button that says its line again.

| # | Picture | What he says |
|---|---|---|
| 1 | The ruquet himself, animated (`enruc_ruquet_talk.webp`) | *Hola! Sóc l'Enruc, el teu ruc. Juguem amb el mapa de Catalunya!* |
| 2 | A phone looking at the real outline of Catalonia (`CAT_PATH`, §15.7) | *Mira el mapa de la taula amb el mòbil i encaixa el mapa vermell a sobre.* |
| 3 | The three mascots: casteller, gegant, llibre | *Posa una figura al mapa, al lloc que vulguis. Només una!* |
| 4 | A miniature of the real green button | *Prem el botó verd i t'explicaré una història d'aquell lloc.* |
| 5 | Miniatures of the three answer cards | *Al final et faré una pregunta sobre la història. Escolta-la bé!* |
| 6 | The map, a camera and a medal | *Per acabar de conquerir una vegueria, visita-la i puja a Viatges fotos dels seus llocs més emblemàtics!* (a conquest needs both modes: a story on the board, then the photos) |
| 7 | Ruquet → Ruc gegant → Ruc gegant savi | *Si jugues, aprens i visites llocs, jo creixeré amb tu. Fins on arribarem?* (the why, last; no list of points) |

Card 4 and 5 show **the very controls** the child will have to press, in the same colours and
shapes as the real ones, so recognising them needs no reading.

Dots show how many cards are left. The tutorial is **never shown on top of a story**: it only
opens from *Com es juga* or at start-up (over Home).

### 15.4 The grown-ups panel (`#grown`)

Opened with a **long press (1 s) on *Com es juga*** (Home), or with `?adults=1`. It is a plain
list, in Catalan, of everything the child's screen no longer shows: *Detecció: figures / dit*,
*Capes de proves* (the debug overlay and the fps status), *Torna a encaixar el mapa* and
*Calibratge* (both start the camera first when opened from Home), *Torna a explicar el joc*,
*Torna a l'inici* (on the camera screens), and the state of the screen, the child and Enruc. The developer panel (`?dev=1`, Enruc's state and time travel) is unchanged
and separate.

### 15.5 Enruc on screen

Bigger (`--ruc: min(46vw, 230px)`), his bubble in white with a tail and 18 px text, and the
question as **three coloured answer cards** (A sky, B sun, C grape) plus a soft *No me'n recordo*.
A right answer pops the card green and throws confetti. A first wrong one turns that card red and
off, and he asks to try again (the answer stays hidden); a second wrong one marks the card tapped
and the right one, and he encourages.

There is **no mood face**: his own drawing is how he feels. What he would like is shown **on
Home**, not over the camera (while playing he only talks): three **badges**, each big enough to
read across a table: a sky one with a book (*Història*), a purple one with a die (*Pregunta*), a
yellow one with a photo (*Foto*) — solid two-tone icons and a word — and under each a chunky
bar of how satisfied that need is. His level (*Ruquet · 15/150 XP*) sits above them. The one he wants most (80 % or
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
sources with the figurine chips, the multi-figurine warning, the mic with its live captions and spoken questions, the
photo upload (`photoTap`, kept for the travel-mode photo missions; the board itself no longer takes photos), the debug overlay and fps status, the
calibration page, and `?enruc=0` for the plain narration.
