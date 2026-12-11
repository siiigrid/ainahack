"""Configuració de l'API (tot sobreescriptible per variables d'entorn)."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("AINA_DATA_DIR", ROOT / "data"))
CULTURA_DIR = DATA_DIR / "cultura"
GEO_DIR = DATA_DIR / "vegueries_comarques"

# --- Proveïdors -------------------------------------------------------------
# Veu (TTS + STT): endpoint del hackathon del BSC.
AUDIO_BASE_URL = os.getenv(
    "AINA_AUDIO_BASE_URL", "https://hackathon-api.applied-intelligence.bsc.es/v1"
)
AUDIO_API_KEY = os.getenv("AINA_AUDIO_API_KEY", "")

# Text (LLM): per defecte el mateix endpoint; canviable per usar-ne un altre.
LLM_BASE_URL = os.getenv("AINA_LLM_BASE_URL", AUDIO_BASE_URL)
LLM_API_KEY = os.getenv("AINA_LLM_API_KEY", AUDIO_API_KEY)

TTS_MODEL = os.getenv("AINA_TTS_MODEL", "matxa-tts-ca")
TTS_VOICE = os.getenv("AINA_TTS_VOICE", "4")          # "0".."7"
STT_MODEL = os.getenv("AINA_STT_MODEL", "whisper-large-v3-ca")
LLM_MODEL = os.getenv("AINA_LLM_MODEL", "alia-40b")

LLM_TEMPERATURE = float(os.getenv("AINA_LLM_TEMPERATURE", "0.6"))
LLM_TOP_P = float(os.getenv("AINA_LLM_TOP_P", "0.95"))
LLM_MAX_TOKENS = int(os.getenv("AINA_LLM_MAX_TOKENS", "16384"))
# El raonament d'alia-40b gasta tokens i de vegades es menja tota la
# resposta: per defecte el desactivem (AINA_LLM_THINKING=1 per tornar-lo).
LLM_THINKING = os.getenv("AINA_LLM_THINKING", "0") not in ("0", "false", "")

TIMEOUT = float(os.getenv("AINA_TIMEOUT", "180"))
MAX_RETRIES = int(os.getenv("AINA_MAX_RETRIES", "3"))

CORS_ORIGINS = [o for o in os.getenv("AINA_CORS_ORIGINS", "*").split(",") if o]


@lru_cache(maxsize=2)
def _client(kind: str):
    from openai import OpenAI

    base, key = (
        (AUDIO_BASE_URL, AUDIO_API_KEY) if kind == "audio" else (LLM_BASE_URL, LLM_API_KEY)
    )
    return OpenAI(base_url=base, api_key=key, timeout=TIMEOUT, max_retries=MAX_RETRIES)


def audio_client():
    """Client OpenAI-compatible per TTS i transcripció."""
    return _client("audio")


def llm_client():
    """Client OpenAI-compatible per chat/completions."""
    return _client("llm")
