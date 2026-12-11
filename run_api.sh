#!/usr/bin/env bash
# Arrenca l'API: http://localhost:8000  (documentació a /docs)
set -euo pipefail
cd "$(dirname "$0")"
exec python3 -m uvicorn api.main:app --host "${HOST:-0.0.0.0}" --port "${PORT:-8000}" --reload
