# Web app (phone)

- `index.html`, `style.css`, `app.js`: login + settings screen (pure HTML/CSS/JS).
- `dev.js`, `dev.css`: DEV MODE database inspector (developer only; delete both files and their two tags in `index.html` to remove).
- `map.html`: camera + map. Align the red guide on a paper map, the server tracks it, point at a vegueria with a finger: my photos appear on the left, other users' photos orbit the fingertip. `?user=<name or id>` picks the user.
- `map-2.html`: reference version (tracking only, no photos).
- `assets/map_geometry.json`: map outlines, generated from the API by `make_map_geometry.py`.

## Run

1. MongoDB: `docker compose up -d` (repo root), then seed it with `api/ingest.py` (needs the raw data files, which are not in git).
2. API: `cd api && ../.venv/bin/uvicorn main:app --host 0.0.0.0 --port 8000`
3. Phone server: `cd web && pip install -r requirements.txt && python3 https_server.py` (port 8443, self-signed cert created in `.cert/`; set `LAN_IP` if your IP is not 10.80.30.95).
4. Windows + WSL: forward 8443 to WSL and open the firewall (Administrator PowerShell, use the IP from `hostname -I` in WSL):
   `netsh interface portproxy add v4tov4 listenaddress=0.0.0.0 listenport=8443 connectaddress=<wsl-ip> connectport=8443`
   `netsh advfirewall firewall add rule name="ainahack 8443" dir=in action=allow protocol=TCP localport=8443`
5. Phone: `https://<pc-ip>:8443/map.html?user=<name>` and accept the certificate warning.

Regenerate the map outlines (API running): `cd web && python3 make_map_geometry.py`
