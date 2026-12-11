"""say() i receive_audio(): TTS i transcripció contra l'endpoint del hackathon."""
from __future__ import annotations

import io

from ..config import STT_MODEL, TTS_MODEL, TTS_VOICE, audio_client

FORMATS = {"wav": "audio/wav", "mp3": "audio/mpeg"}


def say(text: str, voice: str | None = None, model: str | None = None,
        response_format: str = "wav") -> bytes:
    """Text -> bytes d'àudio (WAV per defecte)."""
    if not (text or "").strip():
        raise ValueError("Cal un text per sintetitzar.")
    if response_format not in FORMATS:
        raise ValueError(f"Format no suportat: {response_format}")
    r = audio_client().audio.speech.create(
        model=model or TTS_MODEL,
        voice=str(voice if voice is not None else TTS_VOICE),
        input=text,
        response_format=response_format,
    )
    return r.read() if hasattr(r, "read") else bytes(r.content)


def transcribe(audio: bytes, filename: str = "audio.wav", language: str = "ca",
               model: str | None = None, prompt: str | None = None) -> dict:
    """Bytes d'àudio -> {text, language, model}."""
    if not audio:
        raise ValueError("Cal un fitxer d'àudio.")
    buf = io.BytesIO(audio)
    buf.name = filename or "audio.wav"
    kwargs = {"model": model or STT_MODEL, "file": buf, "language": language}
    if prompt:
        kwargs["prompt"] = prompt
    r = audio_client().audio.transcriptions.create(**kwargs)
    return {
        "text": getattr(r, "text", "") or "",
        "language": language,
        "model": kwargs["model"],
    }
