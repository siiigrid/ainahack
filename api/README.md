# API — diari de viatge cultural de Catalunya

FastAPI damunt de `data/` (cultura per vegueria+tema) i de l'endpoint de veu/LLM
del hackathon. Tot el text és en català.

## Arrencar

```bash
./run_api.sh            # http://localhost:8000 — documentació interactiva a /docs
```

Dependències: `pip install -r api/requirements.txt`.

## Les 5 crides de l'app web

### `POST /say` — text → àudio WAV
```json
{"text": "Hola!", "voice": "4", "format": "wav"}
```
Resposta: els **bytes** de l'àudio, `Content-Type: audio/wav` (o `audio/mpeg` amb
`"format": "mp3"`). `voice` va de `"0"` a `"7"`.

### `POST /get_story` — vegueria + temàtica → història
```json
{"vegueria": "penedes", "tematica": "castellers", "paragraphs": 2, "seed": 3}
```
`vegueria`: slug (`barcelona`, `ponent`, `terres-de-l-ebre`…), nom amb accents, o
el nom d'una **comarca** (`Segrià` → Ponent). `tematica`: `gegants`, `castellers`,
`folklore` o sinònims (`castells`, `foc-i-diables`, `bestiari`…).

Resposta: `{text, vegueria, tema, font, llocs[{nom,lat,lon}], imatges[], curiositats[],
comarques, recomptes, fonts}`. El prompt es construeix només amb material de
`data/cultura/<vegueria>/<tema>/` (fitxa, curiositats, destacats, Viquipèdia), així
que el model no ha d'inventar-se dades. `font` diu `"llm"` o `"local"`: si l'endpoint
no respon, es compon una narració amb les curiositats del dataset en lloc de fallar
(`error_llm` en diu el motiu). Amb `use_llm: false` es força la via local, i `seed`
la fa reproduïble. Hi ha també un `GET /get_story?vegueria=…&tematica=…` per provar-ho
des del navegador.

### `POST /receive_audio` — àudio → transcripció
`multipart/form-data` amb el camp `file` (i opcionalment `language`, per defecte `ca`).
Resposta: `{"text": "...", "language": "ca", "model": "whisper-large-v3-ca"}`.
Variant JSON: `POST /receive_audio_base64` amb `{"audio_base64": "...", "filename": "a.wav"}`.

### `POST /llm_call` — text → text
```json
{"text": "Explica què és un capgròs", "system": "...", "max_tokens": 512}
```
Resposta: `{text, reasoning, model, finish_reason, usage}`. `reasoning` només ve si el
model raona (p. ex. `alia-40b`). Es pot passar `messages` a l'estil OpenAI en lloc de
`text`, i `model` per canviar de model en una crida concreta.

### `POST /load_imgs` — imatges → coordenades
Dues formes, segons el `Content-Type`:

```jsonc
// application/json
{"images": [
  "https://static.arxiusenlinia.cultura.gencat.cat/.../ANC_537136_397327.jpg",
  {"name": "ACN_1026210_200010031014028.pdf"},
  {"name": "foto.jpg", "lloc": "Igualada"},
  {"image_base64": "..."}
]}
```
```
# multipart/form-data
files=@foto1.jpg  files=@foto2.jpg  [images=<JSON com el de dalt>]
```

Resposta: `{total, localitzades, resultats:[...]}`, **una entrada per imatge i en el
mateix ordre**, amb `coordenades: {lat, lon}` (o `null` i un `motiu`) i `font`, que
diu d'on surten:

| `font` | com s'han obtingut |
|---|---|
| `exif` | GPS incrustat al fitxer pujat |
| `arxiu` | la imatge és una fitxa d'Arxius en Línia (per URL o nom de fitxer) → municipi → `localitzacions.json` |
| `pista` | el client ha donat `lloc`/municipi |
| `nom` | el nom del fitxer conté un topònim conegut |

Quan la font és `arxiu`, la resposta porta també `fitxa` (títol, any, vegueria,
comarca, arxiu), que va bé per posar la foto al mapa amb el seu peu.

## Auxiliars

| ruta | què fa |
|---|---|
| `GET /health` | estat, recompte de vegueries i localitzacions, models configurats |
| `GET /vegueries` | `[{slug, nom, comarques, temes}]` — per omplir el selector |
| `GET /temes` | els tres temes amb el seu nom llarg |
| `GET /models` | models que ofereix l'endpoint |
| `GET /curiositat?vegueria=…&tematica=…` | una curiositat a l'atzar (cartes del joc) |

## Configuració

Tot per variables d'entorn (vegeu `api/config.py`): `AINA_AUDIO_BASE_URL`,
`AINA_AUDIO_API_KEY`, `AINA_LLM_BASE_URL`, `AINA_LLM_API_KEY`, `AINA_TTS_MODEL`,
`AINA_TTS_VOICE`, `AINA_STT_MODEL`, `AINA_LLM_MODEL` (per defecte `alia-40b`),
`AINA_LLM_MAX_TOKENS`, `AINA_CORS_ORIGINS`, `AINA_DATA_DIR`.

La clau del hackathon ve com a valor per defecte al codi; en producció passeu-la per
entorn.

## Estructura

```
api/
├── main.py            rutes FastAPI i validació
├── config.py          variables d'entorn i clients OpenAI-compatibles
├── catalog.py         lectura de data/: vegueries, temes, curiositats, geocodificació
└── services/
    ├── speech.py      say() i transcribe()
    ├── llm.py         llm_call()
    ├── story.py       get_story() — prompt + narració local de reserva
    └── images.py      load_imgs() — EXIF / arxiu / pista / nom
```

El primer `load_imgs` que arriba construeix un índex en memòria de les ~102.000
fitxes d'arxiu (uns segons); les crides següents són immediates.
