"""
events_listen.py — print the vision event stream (/ws/events), for teammates and debugging.

Usage:
    ../.venv/bin/python events_listen.py                              # wss://localhost:8443
    ../.venv/bin/python events_listen.py --url wss://10.80.30.105:8443/ws/events
    ../.venv/bin/python events_listen.py --no-status                 # hide status messages

The server uses a self-signed certificate, so verification is disabled (local network only).
Event contract: VISION.md §11.
"""

import argparse
import asyncio
import json
import ssl

import websockets


async def listen(url: str, show_status: bool) -> None:
    """Connect and print every event, one JSON per line."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE   # self-signed certificate of server.py
    async with websockets.connect(url, ssl=ctx if url.startswith("wss") else None) as ws:
        print(f"listening on {url}")
        async for msg in ws:
            ev = json.loads(msg)
            if ev.get("type") == "status" and not show_status:
                continue
            print(json.dumps(ev, ensure_ascii=False))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="wss://localhost:8443/ws/events")
    ap.add_argument("--no-status", action="store_true")
    a = ap.parse_args()
    try:
        asyncio.run(listen(a.url, not a.no_status))
    except KeyboardInterrupt:
        pass
