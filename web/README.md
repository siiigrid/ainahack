# Web app (phone)

- `index.html`, `style.css`, `app.js`: login + settings screen (pure HTML/CSS/JS).
- `enruc.png`: the mascot who greets the child on the login screen, the same drawing the game
  page uses (a copy of `vision/assets/enruc_ruquet.png`, since this app is served on its own).
- `dev.js`, `dev.css`: DEV MODE database inspector (developer only; delete both files and their two tags in `index.html` to remove).

The camera + map page (align, tracking, fingertip -> vegueria, photos of the vegueria) lives in
`vision/client/index.html` and is served by `vision/server.py` (see `vision/VISION.md`).

## Run everything

1. MongoDB: `docker compose up -d` (repo root), then fill it with `cd api && ../.venv/bin/python restore_db.py` (from `data/mongo/*.json`).
   `api/ingest.py` built that data from the raw files, which are not in git. Full guide: `/README.md`.
2. Data API: `cd api && ../.venv/bin/uvicorn main:app --host 0.0.0.0 --port 8000`
   The voice/text assistant (`/assistant*`) needs `api/.env` (git-ignored) with
   `AINA_BASE_URL=...` and `AINA_API_KEY=...`; without it it runs in keyword-only mock mode.
   Evaluate it with `cd api && ../.venv/bin/python eval_assistant.py`; tests: `cd api && ../.venv/bin/python -m pytest tests`.
3. Vision server (HTTPS for the phone camera, tracking, events, and `/api/*` proxied to the data API):
   `.venv/bin/python -m pip install -r vision/requirements.txt`, then `cd vision && ../.venv/bin/python server.py`
4. This login app (optional): `cd web && python3 -m http.server 8081`
5. Windows + WSL only: forward the ports to WSL and open the firewall (Administrator PowerShell, WSL IP from `hostname -I`):
   `netsh interface portproxy add v4tov4 listenaddress=0.0.0.0 listenport=8443 connectaddress=<wsl-ip> connectport=8443`
   `netsh advfirewall firewall add rule name="ainahack 8443" dir=in action=allow protocol=TCP localport=8443`
6. Phone: `https://<pc-ip>:8443/?user=<name>` and accept the certificate warning.

## Trying the child's screen

The whole game needs the camera, so it is tried on a phone (step 6). What each piece needs:

| What you want to see | What has to run |
|---|---|
| Look of every screen, tutorial included | nothing: `python3 vision/make_ui_preview.py`, then open `vision/ui_preview.html` in any browser |
| Tutorial, instructions, align, tracking, figurine detection | step 3 only (vision server) |
| Enruc: greeting, stories, questions, photos | steps 1-3, with the database seeded |
| Enruc's voice | `api/.env` with the AINA key (without it: text only, which is a supported mode) |

Query flags on the phone page, all of them for testing:

| Flag | What it does |
|---|---|
| `?tut=1` / `?tut=0` | force the tutorial / never show it (by default it shows once per phone) |
| `?adults=1` | open the grown-ups panel at once (otherwise: press and hold the **?** for a second) |
| `?user=<name>` | who is playing; the name must exist in the data API, else Enruc stays quiet |
| `?enruc=0` | no Enruc: the plain story narration of the earlier iteration |
| `&dev=1` | Enruc's developer panel (time travel, needs, XP); the data API must run with `ENRUC_DEV=1` |

A laptop works for everything but the board: open `https://localhost:8443/?tut=1` in the browser
on the machine that has the webcam and point it at a printed (or on-screen) map.
