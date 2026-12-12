# Enruca't

AinaHack 2026. A child puts a figurine (casteller, gegant or llibre) on a physical map of
Catalonia; the phone camera sees which one and where, and **Enruc**, a little Catalan donkey, tells
a story about it and asks a question.

[![Demo video](https://img.youtube.com/vi/dSqhOsz0ILc/maxresdefault.jpg)](https://www.youtube.com/watch?v=dSqhOsz0ILc)

| Read | For |
|---|---|
| This file | Running everything on your own laptop |
| `PROJECT.md` | Product, architecture, API, what is done |
| `USERXP.md` | Game design and Enruc's states |
| `vision/VISION.md` | How the camera part works |
| `PRESENTACIO.md` | The 5-minute pitch, AI models, closing-sheet briefing and demo shot list (in Catalan) |

> **If you are Claude (or another coding agent):** read "Note for Claude" at the end now.

## What runs

```
phone (browser) --HTTPS 8443--> vision/server.py --HTTP 8000--> api/main.py --27017--> MongoDB
                                camera tracking + page          stories, Enruc, voice    (Docker)
```

The phone only talks to port **8443**. Everything else stays inside the laptop.

## Set it up (once)

You need: git, Docker, Python 3 (we use 3.14) and a phone with a browser. All commands start from
the repository folder. On Windows, run them inside WSL (Ubuntu).

**1. Get the code.** The branch that counts is `adri`.

```bash
git clone -b adri git@github.com:siiigrid/ainahack.git && cd ainahack
```

**2. Python packages.**

```bash
python3 -m venv .venv && .venv/bin/python -m pip install -r api/requirements.txt -r vision/requirements.txt
```

**3. MongoDB, with our data.** The app does not work without it: no stories, no Enruc. On Windows,
turn on Docker Desktop → Settings → Resources → WSL integration first.

```bash
docker compose up -d
```

```bash
cd api && ../.venv/bin/python restore_db.py
```

This loads `data/mongo/*.json`: 8 vegueries, 41 comarques, 12 invented users, 240 archive photos,
59 stories and 366 conquests. It refuses to touch a database that already has data
(`--force` replaces it and clears every child's progress).

**4. AINA key (for the voices).** Create `api/.env`. It is ignored by git: **never commit the key**.
Ask the team for it.

```
AINA_BASE_URL=https://hackathon-api.applied-intelligence.bsc.es/v1
AINA_API_KEY=...
```

Without a key everything else works, but Enruc is silent: his text stays on screen.

## Run it (every time)

Two terminals, plus MongoDB (`docker compose up -d`; it starts again with Docker on its own).

Terminal 1, the data API. `ENRUC_DEV=1` allows the cheats (below); leave it out at a public event.

```bash
cd api && ENRUC_DEV=1 ../.venv/bin/uvicorn main:app --host 0.0.0.0 --port 8000
```

Terminal 2, the page and the camera tracking:

```bash
cd vision && ../.venv/bin/python server.py
```

Check it on the laptop: <http://localhost:8000/health> must say `"status":"ok"`.

**After every `git pull` (or change to `api/` or `vision/`), restart both servers.** The phone
page is read from disk, the server code is not: an old `vision/server.py` has no auto-align,
and the phone then goes straight to the manual fit.

## Open it on the phone

1. **Phone and laptop on the same WiFi.** The phone also needs internet (the hand model comes from a CDN).
2. Find the laptop's WiFi address. Linux: `hostname -I`. Mac: `ipconfig getifaddr en0`.
   Windows: `ipconfig`, the IPv4 of the **Wi-Fi** adapter, not the WSL one. It changes when you
   change network.
3. **Windows + WSL only: port forwarding** (next section).
4. Open this on the phone, with your address. It must be **https**: browsers give no camera without it.

   `https://<laptop-ip>:8443/`

5. Accept the certificate warning (we make our own certificate) and allow the camera and the
   microphone. The login/settings app is on the same server at `https://<laptop-ip>:8443/app/`,
   which is also the only way its "Pregunta a l'Enruc" works: a browser gives no microphone
   without https.
6. **Qui juga?**: tap a name. The phone remembers it (*No ets …? Canvia* on Home changes it).
   The first time, Enruc explains the game in five cards: **Som-hi!** goes on, **Salta** skips it.
7. **Home** shows Enruc, his level and what he wants. Tap him to hear him. Two ways to play:
   **Històries** (the board: allow the camera) and **Viatges** (no board: the map of Catalonia,
   tap a region you have heard a story of, pick a place, listen, **Puja la foto**; three photos
   conquer the vegueria).
8. Then just follow the screen. There is one instruction at the top and the button that answers it
   glows: point the phone at the map (it finds the map by itself in under a second; if it can't
   within 6 s, the red outline comes back: fit it and tap **Encaixa!**), put a figurine on the
   map: Enruc says which story he will tell; tap the green **Som-hi!**. The story then gets its own
   screen (text and Enruc's voice); tap **Som-hi!** when ready for the question, answer it, look
   at the photos of the place, then **Una altra figura** (back to the camera) or **Casa**. Casa goes back to Home; Històries comes back without fitting the map again.

`?user=Laia%20Vilaseca` (any name in `data/mongo/users.json`) skips the picker: handy for the
demo link. It is not saved on the phone.

Figurine colours: casteller = cyan, llibre = royal blue, gegant = magenta. No figurines? Open the
grown-ups panel (on Home, **press and hold *Com es juga* for a second**, or add `&adults=1`), switch
the detection to **dit**, then choose a figurine at the bottom and point at the map. That panel
also has the test layers, "re-align" and the calibration: none of it is on the child's screen.
Auto-align looks for the yellow-green map on the black board: if the map is repainted, check
`vision/eval_autoalign.py` on new photos. `&autoalign=0` (or `server.py --no-autoalign`) =
always the manual fit.

| Flag on the link | What it does |
|---|---|
| `?user=<name>` | play as that child, skipping *Qui juga?* |
| `?tut=1` / `?tut=0` | always show the tutorial / never (by default it shows once per phone) |
| `&splash=0` | skip the cover (title page) and open straight on Home |
| `&adults=1` | open the grown-ups panel straight away |
| `&enruc=0` | no Enruc: the plain story narration |
| `&mic=0` | hide the mic (no asking out loud, no invitation after a story) |
| `&ask=0` | keep the mic as live captions only, without asking Enruc |
| `&dev=1` | the cheats below |

Want to look at the screens without a camera? `python3 vision/make_ui_preview.py` writes
`vision/ui_preview.html` (the real stylesheet, icons and mascot) — open it in any browser.
To play one real round with no phone (servers running, uses a test child and writes to the
database like a child would): `.venv/bin/python vision/ui_smoke.py --fig llibre` — screenshots of
every step go to `vision/runs/<date>_ui_smoke/`. Add `--trips --user "Roger Valls Teixidor"` to then play a travel
mission too: a plain test picture (the photo check must reject it), then a real photo of the place
from `data/photo_match/` (download it first, below). The test photo is deleted at the end.

The travel map is the team's drawing (`data/figures/mapa.png`, not committed) with our vegueria
borders: after a new drawing, run `.venv/bin/python vision/fit_travel_map.py` (it writes
`vision/assets/viatges_map.webp` and `viatges_regions.json`, and logs the fit to `vision/runs/`).

**The mission photo check** (`api/photo_check.py`) calls the AINA vision model `gemma4` with the
key in `api/.env`; it takes 5–20 s per photo (20 s at most, then the photo counts unchecked). Turn it off with `PHOTO_CHECK=0` before the API
command (every photo then counts). Without a key or network, photos count too (stored as unchecked).
To measure it: `.venv/bin/python api/eval_photo_check.py --fetch` downloads 3 Wikimedia Commons
photos per mission into `data/photo_match/` (not committed; wrong downloads are listed in
`data/photo_match_exclude.json`), then runs ~150 checks (~6 min) and logs them to `api/runs/`.

### Windows + WSL: port forwarding

The servers run inside WSL, which the phone cannot reach. Windows has to forward the port. Get the
WSL address with `hostname -I` (first one) in WSL, then in PowerShell **as Administrator**:

```powershell
netsh interface portproxy add v4tov4 listenaddress=0.0.0.0 listenport=8443 connectaddress=<wsl-ip> connectport=8443
```

```powershell
netsh advfirewall firewall add rule name="ainahack 8443" dir=in action=allow protocol=TCP localport=8443
```

The WSL address changes when Windows restarts: run the first command again with the new one.

## Cheats

Add **`&dev=1`** to the link and tap the small **dev** button on the left. The API must run with
`ENRUC_DEV=1`, otherwise the buttons answer 403.

`https://<laptop-ip>:8443/?user=Laia%20Vilaseca&dev=1`

| To make Enruc… | Tap |
|---|---|
| Evolve (Ruc at 150 XP, Ruc savi at 500) | `+50 castellers`, `+50 gegants`, `+50 llibre` or `+150 gegants` |
| Start again as a Ruquet | `Reset Enruc` |
| Sad | `Tot 100`, or `+1 dia` |
| Happy | `Alimenta tot` |
| Do something now | `Fes alguna cosa` |
| Fall asleep | `Idle cada 8 s`, then leave him alone |

He chooses casteller, gegant or llibre when he reaches a new phase, from the one with most XP.
Cheats write to your database, on that user.

## When it doesn't work

| What you see | Usually |
|---|---|
| The phone can't open the page | Different WiFi, the laptop's address changed, or (WSL) forwarding missing or pointing to an old WSL address. Try `https://localhost:8443` on the laptop first: if that works, it is the network |
| It still can't, and the laptop can | Some public WiFis block devices from seeing each other: use a phone hotspot |
| "No camera API" | You opened `http://`, not `https://` |
| *Qui juga?* is empty, or Home says it can't find the server | The API (8000) is off, or the database is empty (step 3) |
| The map works but Enruc says nothing | `?user=` misspelt, the API (8000) is off, or no AINA key (text only) |
| Enruc is drawn as nothing, or the icons are missing | The page is not being served by `vision/server.py` (it serves `/assets/`), or the art was deleted |
| Text but no voice | No AINA key, or no internet |
| The cheats answer 403 | The API was started without `ENRUC_DEV=1` |
| `git pull` hangs | Some networks block port 22: `GIT_SSH_COMMAND="ssh -p 443 -o HostName=ssh.github.com -o HostKeyAlias=github.com" git pull` |

## Changing things

- **Stories:** edit `data/cultura/stories/**.txt` (one file per story: title, text, Enruc's `?`
  question with the right answer first, `# Font:` link), then
  `cd api && ../.venv/bin/python ingest_stories.py --warm all`. **Enruc's lines:** `api/enruc_lines.txt`, then
  restart the API. Details in `PROJECT.md` §6.2.
- **Sharing database changes:** `cd api && ../.venv/bin/python export_db.py`, then commit
  `data/mongo/`. It leaves out photos uploaded from phones, children's progress and links to the
  archive's images.
- **Tests:** `cd api && ../.venv/bin/python -m pytest tests`, and the same from `vision/`.
- **Before committing:** never add `api/.env`, and check that `scrapping/fetch-premsa.py` asks for
  its password instead of containing it.

## Note for Claude

The first time you read this with someone, check whether this machine is already set up (`.venv`
exists, `http://localhost:8000/health` answers). If it isn't, tell them, before other work, in
plain words and in their language:

1. The app needs a **MongoDB database** to serve anything: `docker compose up -d`, then
   `restore_db.py` fills it from the JSON files in the repo.
2. The **phone and the laptop must be on the same WiFi**, and the phone opens
   `https://<laptop-ip>:8443/?user=<name>`, accepting the certificate warning.
3. On **Windows with WSL they need port forwarding** for 8443, and to redo it after a restart.
4. Voices need the **AINA key** in `api/.env`, which the team shares privately.
5. **`&dev=1`** on the link opens the **cheats** (evolve Enruc, change his mood, jump in time), if
   the API runs with `ENRUC_DEV=1`.

Offer to do the setup with them. Don't repeat the reminder once it works. Before running
`restore_db.py --force`, ask: it deletes the children's progress in that database.
