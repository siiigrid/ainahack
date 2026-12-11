"""API del diari de viatge cultural de Catalunya.

Endpoints que consumeix l'app web:
  POST /say           text            -> àudio WAV
  POST /get_story     vegueria+tema   -> història en català
  POST /receive_audio àudio           -> transcripció
  POST /llm_call      text            -> text
  POST /load_imgs     imatges         -> coordenades per imatge

Auxiliars: GET /health, /vegueries, /temes, /models, /curiositat
"""
from __future__ import annotations

import base64
import binascii
import json
import random

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from starlette.datastructures import UploadFile as StarletteUploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import catalog
from .config import CORS_ORIGINS, LLM_MODEL, STT_MODEL, TTS_MODEL, audio_client
from .services.images import load_imgs as _load_imgs
from .services.llm import llm_call as _llm_call
from .services.speech import FORMATS, say as _say, transcribe as _transcribe
from .services.story import get_story as _get_story

app = FastAPI(
    title="AinaHack — API del diari cultural",
    version="1.0.0",
    description=__doc__,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS or ["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _upstream(exc: Exception) -> HTTPException:
    return HTTPException(502, f"El proveïdor no ha respost: {type(exc).__name__}: {exc}")


# --- /say -------------------------------------------------------------------
class SayIn(BaseModel):
    text: str = Field(..., description="Text a llegir en veu alta (català).")
    voice: str | None = Field(None, description='Veu "0".."7".')
    model: str | None = None
    format: str = Field("wav", description='"wav" o "mp3".')


@app.post("/say", responses={200: {"content": {"audio/wav": {}}}})
def say(body: SayIn):
    """Text -> àudio. Retorna els bytes del WAV (Content-Type: audio/wav)."""
    try:
        audio = _say(body.text, voice=body.voice, model=body.model,
                     response_format=body.format)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        raise _upstream(exc) from exc
    return Response(
        content=audio,
        media_type=FORMATS[body.format],
        headers={"Content-Disposition": f'inline; filename="say.{body.format}"'},
    )


# --- /get_story -------------------------------------------------------------
class StoryIn(BaseModel):
    vegueria: str = Field(..., description="Slug, nom o una comarca de la vegueria.")
    tematica: str = Field(..., description="gegants | castellers | folklore (o sinònims).")
    paragraphs: int = Field(2, ge=1, le=6)
    publico: str = "nens i nenes de 8 a 11 anys"
    extra: str | None = Field(None, description="Instrucció lliure per al narrador.")
    seed: int | None = None
    model: str | None = None
    temperature: float | None = None
    use_llm: bool = True


@app.post("/get_story")
def get_story(body: StoryIn):
    """vegueria + temàtica -> història en català, amb imatges i llocs del dataset."""
    try:
        return _get_story(
            body.vegueria, body.tematica,
            paragraphs=body.paragraphs, publico=body.publico, extra=body.extra,
            seed=body.seed, model=body.model, temperature=body.temperature,
            use_llm=body.use_llm,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.get("/get_story")
def get_story_q(vegueria: str, tematica: str, paragraphs: int = 2,
                seed: int | None = None, use_llm: bool = True):
    """Igual que el POST, però còmode per provar des del navegador."""
    return get_story(StoryIn(vegueria=vegueria, tematica=tematica,
                             paragraphs=paragraphs, seed=seed, use_llm=use_llm))


# --- /receive_audio ---------------------------------------------------------
@app.post("/receive_audio")
async def receive_audio(
    file: UploadFile = File(..., description="Àudio (wav, mp3, m4a, webm...)."),
    language: str = Form("ca"),
    model: str | None = Form(None),
    prompt: str | None = Form(None),
):
    """Àudio -> {text}. Multipart form-data amb el camp `file`."""
    data = await file.read()
    try:
        return _transcribe(data, filename=file.filename or "audio.wav",
                           language=language, model=model, prompt=prompt)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        raise _upstream(exc) from exc


class AudioB64In(BaseModel):
    audio_base64: str
    filename: str = "audio.wav"
    language: str = "ca"
    model: str | None = None


@app.post("/receive_audio_base64")
def receive_audio_base64(body: AudioB64In):
    """Variant JSON: àudio en base64 -> {text}."""
    try:
        data = base64.b64decode(body.audio_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(400, "`audio_base64` no és base64 vàlid.") from exc
    try:
        return _transcribe(data, filename=body.filename, language=body.language,
                           model=body.model)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        raise _upstream(exc) from exc


# --- /llm_call --------------------------------------------------------------
class LlmIn(BaseModel):
    text: str | None = None
    system: str | None = None
    messages: list[dict] | None = Field(None, description="Alternativa a `text`.")
    model: str | None = None
    temperature: float | None = None
    top_p: float | None = None
    max_tokens: int | None = None


@app.post("/llm_call")
def llm_call(body: LlmIn):
    """Text -> text. Retorna {text, reasoning, model, finish_reason, usage}."""
    try:
        return _llm_call(
            body.text, system=body.system, messages=body.messages, model=body.model,
            temperature=body.temperature, top_p=body.top_p, max_tokens=body.max_tokens,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        raise _upstream(exc) from exc


# --- /load_imgs -------------------------------------------------------------
def _json_list(raw: str, camp: str) -> list:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(400, f"`{camp}` no és JSON vàlid.") from exc
    if not isinstance(parsed, list):
        raise HTTPException(400, f"`{camp}` ha de ser una llista.")
    return parsed


def _parse_refs(items: list) -> list[dict]:
    """Normalitza les entrades de `images`: cadenes, URL, noms o base64."""
    refs: list[dict] = []
    for item in items:
        if isinstance(item, str):
            refs.append({"url": item} if "://" in item else {"name": item})
            continue
        if not isinstance(item, dict):
            raise HTTPException(400, "Cada imatge ha de ser una cadena o un objecte.")
        ref = {k: item.get(k) for k in ("name", "url", "lloc")}
        b64 = item.get("image_base64") or item.get("data_base64")
        if b64:
            try:
                ref["data"] = base64.b64decode(b64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise HTTPException(400, "`image_base64` no és base64 vàlid.") from exc
        refs.append(ref)
    return refs


@app.post("/load_imgs")
async def load_imgs(request: Request):
    """Imatges -> per cada imatge, les seves coordenades.

    Accepta les dues formes que fa servir una app web, segons el Content-Type:

      * `multipart/form-data` amb un o més camps `files` (fitxers d'imatge: es
        prova l'EXIF i, si no en té, el topònim del nom) i, opcionalment, un
        camp `images` amb un JSON `[{"name":...,"url":...,"lloc":...}]`.
      * `application/json`: `{"images": [{"url": "...", "lloc": "..."},
        {"name": "ACN_1026210_....jpg"}, {"image_base64": "..."}]}`
        (també s'accepta una llista de cadenes: URL o noms de fitxer).
    """
    ctype = (request.headers.get("content-type") or "").split(";")[0].strip()
    refs: list[dict] = []

    if ctype == "multipart/form-data":
        form = await request.form()
        for upload in form.getlist("files"):
            if isinstance(upload, StarletteUploadFile):
                refs.append({"name": upload.filename, "data": await upload.read()})
        raw = form.get("images")
        if isinstance(raw, str) and raw.strip():
            refs.extend(_parse_refs(_json_list(raw, "images")))
    else:
        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(400, "Cos de la petició buit o JSON invàlid.") from exc
        items = payload.get("images") if isinstance(payload, dict) else payload
        if not isinstance(items, list):
            raise HTTPException(400, '`images` ha de ser una llista.')
        refs.extend(_parse_refs(items))

    if not refs:
        raise HTTPException(400, "Cap imatge rebuda (`files`, `images` o body JSON).")
    resultats = _load_imgs(refs)
    return {
        "total": len(resultats),
        "localitzades": sum(1 for r in resultats if r.get("coordenades")),
        "resultats": resultats,
    }


# --- auxiliars --------------------------------------------------------------
@app.get("/health")
def health():
    return {
        "ok": True,
        "vegueries": len(catalog.vegueries()),
        "temes": list(catalog.TEMES),
        "localitzacions": len(catalog.localitzacions()),
        "models": {"tts": TTS_MODEL, "stt": STT_MODEL, "llm": LLM_MODEL},
    }


@app.get("/vegueries")
def llista_vegueries():
    return catalog.vegueries()


@app.get("/temes")
def llista_temes():
    return catalog.index().get("temes") or {t: t for t in catalog.TEMES}


@app.get("/models")
def llista_models():
    """Models que ofereix l'endpoint configurat."""
    try:
        return [m.id for m in audio_client().models.list()]
    except Exception as exc:
        raise _upstream(exc) from exc


@app.get("/curiositat")
def curiositat(vegueria: str, tematica: str, seed: int | None = None):
    """Una curiositat a l'atzar: alimenta el joc de cartes."""
    veg = catalog.resolve_vegueria(vegueria)
    tema = catalog.resolve_tema(tematica)
    if not veg or not tema:
        raise HTTPException(404, "Vegueria o temàtica desconeguda.")
    items = catalog.curiositats(veg["slug"], tema)
    if not items:
        raise HTTPException(404, "No hi ha curiositats per a aquesta combinació.")
    return random.Random(seed).choice(items)
