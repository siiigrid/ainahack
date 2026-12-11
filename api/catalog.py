"""Accés a les dades de data/ (cultura per vegueria+tema, i geolocalitzacions)."""
from __future__ import annotations

import json
import random
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from .config import CULTURA_DIR, GEO_DIR

TEMES = ("gegants", "castellers", "folklore")


# --- utilitats de normalització --------------------------------------------
def slugify(text: str) -> str:
    t = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    t = re.sub(r"[^a-zA-Z0-9]+", "-", t).strip("-").lower()
    return re.sub(r"-+", "-", t)


def _norm(text: str) -> str:
    t = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", t).strip().lower()


def _read_json(path: Path, default: Any = None) -> Any:
    try:
        with path.open(encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return default


# --- índex global -----------------------------------------------------------
@lru_cache(maxsize=1)
def index() -> dict:
    return _read_json(CULTURA_DIR / "index.json", {}) or {}


@lru_cache(maxsize=1)
def vegueries() -> list[dict]:
    """[{slug, nom, comarques, temes:[...]}] a partir de index.json i el disc."""
    out: list[dict] = []
    for nom, info in (index().get("vegueries") or {}).items():
        slug = info.get("slug") or slugify(nom)
        out.append(
            {
                "slug": slug,
                "nom": nom,
                "comarques": info.get("comarques") or [],
                "temes": sorted((info.get("temes") or {}).keys()),
            }
        )
    if not out:  # sense index.json: descobrim pel disc
        for d in sorted(p for p in CULTURA_DIR.glob("*") if p.is_dir() and p.name != "joc"):
            veg = _read_json(d / "vegueria.json", {}) or {}
            out.append(
                {
                    "slug": d.name,
                    "nom": veg.get("vegueria") or d.name,
                    "comarques": veg.get("comarques") or [],
                    "temes": sorted((veg.get("temes") or {}).keys()),
                }
            )
    return out


@lru_cache(maxsize=1)
def _veg_lookup() -> dict[str, dict]:
    """Totes les maneres raonables d'anomenar una vegueria -> fitxa."""
    table: dict[str, dict] = {}
    for v in vegueries():
        keys = {v["slug"], slugify(v["nom"]), _norm(v["nom"])}
        keys |= {slugify(c) for c in v["comarques"]}
        keys |= {_norm(c) for c in v["comarques"]}
        for k in keys:
            table.setdefault(k, v)
    return table


def resolve_vegueria(name: str) -> dict | None:
    """Accepta slug, nom amb accents, o el nom d'una comarca."""
    if not name:
        return None
    t = _veg_lookup()
    for key in (name.strip(), slugify(name), _norm(name)):
        if key in t:
            return t[key]
    cand = [v for k, v in t.items() if slugify(name) and slugify(name) in k]
    return cand[0] if cand else None


def resolve_tema(name: str) -> str | None:
    """Accepta 'gegants', 'Castells i colles castelleres', subtemes del folklore..."""
    if not name:
        return None
    n = slugify(name)
    if n in TEMES:
        return n
    alies = {
        "castells": "castellers", "colles-castelleres": "castellers",
        "castellera": "castellers", "torres-humanes": "castellers",
        "capgrossos": "gegants", "gegants-i-capgrossos": "gegants",
        "festes": "folklore", "tradicions": "folklore", "danses": "folklore",
        "danses-i-musica": "folklore", "musica": "folklore", "foc": "folklore",
        "foc-i-diables": "folklore", "diables": "folklore", "bestiari": "folklore",
        "festes-i-tradicions": "folklore", "folclore": "folklore",
        "festes-i-costums": "folklore",
    }
    if n in alies:
        return alies[n]
    for tema, nom in (index().get("temes") or {}).items():
        if n == slugify(nom) or n in slugify(nom):
            return tema
    for tema in TEMES:
        if tema in n or n in tema:
            return tema
    return None


# --- contingut d'una vegueria / tema ---------------------------------------
def vegueria_dir(slug: str) -> Path:
    return CULTURA_DIR / slug


def vegueria_info(slug: str) -> dict:
    return _read_json(vegueria_dir(slug) / "vegueria.json", {}) or {}


def diari(slug: str) -> str:
    p = vegueria_dir(slug) / "DIARI.md"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def fitxa(slug: str, tema: str) -> str:
    p = vegueria_dir(slug) / tema / "fitxa.md"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def curiositats(slug: str, tema: str) -> list[dict]:
    data = _read_json(vegueria_dir(slug) / tema / "curiositats.json", {}) or {}
    return data.get("curiositats") or []


def destacats(slug: str, tema: str) -> list[dict]:
    return _read_json(vegueria_dir(slug) / tema / "destacats.json", []) or []


def wikipedia(slug: str, tema: str) -> list[dict]:
    data = _read_json(vegueria_dir(slug) / tema / "wikipedia.json", {}) or {}
    return data.get("articles") or []


def arxiu_items(slug: str, tema: str, limit: int | None = None) -> Iterable[dict]:
    p = vegueria_dir(slug) / tema / "arxiu_items.jsonl"
    if not p.exists():
        return
    with p.open(encoding="utf-8") as f:
        for i, line in enumerate(f):
            if limit is not None and i >= limit:
                return
            line = line.strip()
            if line:
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    continue


def context_tema(slug: str, tema: str, n_curiositats: int = 8, n_fotos: int = 6,
                 rng: random.Random | None = None) -> dict:
    """Material cru que alimenta el prompt de get_story."""
    rng = rng or random.Random()
    veg = vegueria_info(slug)
    tinfo = (veg.get("temes") or {}).get(tema, {})
    cur = curiositats(slug, tema)
    des = destacats(slug, tema)
    arts = wikipedia(slug, tema)
    return {
        "vegueria": veg.get("vegueria") or slug,
        "vegueria_slug": slug,
        "tema": tema,
        "tema_nom": tinfo.get("nom") or (index().get("temes") or {}).get(tema, tema),
        "introduccio": veg.get("introduccio") or "",
        "comarques": veg.get("comarques") or [],
        "municipis_top": tinfo.get("municipis_top") or [],
        "subtemes": list((tinfo.get("subtemes") or {}).keys()),
        "recomptes": {
            k: tinfo.get(k)
            for k in ("fotografies_arxiu", "destacats", "articles_wikipedia", "curiositats")
            if tinfo.get(k) is not None
        },
        "fitxa": fitxa(slug, tema),
        "curiositats": rng.sample(cur, min(n_curiositats, len(cur))) if cur else [],
        "destacats": rng.sample(des, min(n_fotos, len(des))) if des else [],
        "wikipedia": [
            {"titol": a.get("titol") or a.get("title"),
             "extracte": (a.get("extracte") or a.get("extract") or a.get("text") or "")[:1200],
             "url": a.get("url")}
            for a in arts[:3]
        ],
    }


# --- geolocalització --------------------------------------------------------
@lru_cache(maxsize=1)
def localitzacions() -> dict[str, dict]:
    return _read_json(GEO_DIR / "localitzacions.json", {}) or {}


@lru_cache(maxsize=1)
def _loc_lookup() -> dict[str, tuple[str, dict]]:
    table: dict[str, tuple[str, dict]] = {}
    for nom, info in localitzacions().items():
        if not isinstance(info, dict) or not info.get("latlong"):
            continue
        for key in {_norm(nom), slugify(nom), _norm(re.sub(r"\s*\(.*?\)", "", nom))}:
            if key:
                table.setdefault(key, (nom, info))
    return table


def geocode(place: str) -> dict | None:
    """Nom de lloc -> {nom, lat, lon, address}. Prova variants i el text entre parèntesis."""
    if not place:
        return None
    t = _loc_lookup()
    base = re.sub(r"\s*\(.*?\)", "", str(place)).strip()
    inner = re.findall(r"\((.*?)\)", str(place))
    variants = [place, base, *inner]
    for v in variants:
        for key in (_norm(v), slugify(v)):
            hit = t.get(key)
            if hit:
                nom, info = hit
                lat, lon = info["latlong"][0], info["latlong"][1]
                return {"nom": nom, "lat": float(lat), "lon": float(lon),
                        "address": info.get("address")}
    for v in variants:
        key = _norm(v)
        if len(key) < 4:
            continue
        for k, (nom, info) in t.items():
            if key in k or k in key:
                lat, lon = info["latlong"][0], info["latlong"][1]
                return {"nom": nom, "lat": float(lat), "lon": float(lon),
                        "address": info.get("address")}
    return None


@lru_cache(maxsize=1)
def vegueries_comarques() -> dict:
    return _read_json(GEO_DIR / "vegueries_comarques.json", {}) or {}


@lru_cache(maxsize=1)
def _imatge_index() -> dict[str, dict]:
    """URL i nom de fitxer d'imatge d'arxiu -> fitxa (per situar-la al mapa).

    Es construeix un sol cop recorrent tots els arxiu_items.jsonl (~100k línies).
    """
    idx: dict[str, dict] = {}
    for v in vegueries():
        for tema in TEMES:
            for it in arxiu_items(v["slug"], tema):
                url = it.get("imatge_url") or ""
                if not url:
                    continue
                rec = {
                    "titol": it.get("titol"),
                    "any": it.get("any"),
                    "tema": it.get("tema") or tema,
                    "vegueria": it.get("vegueria") or v["nom"],
                    "vegueria_slug": v["slug"],
                    "comarca": it.get("comarca"),
                    "municipis": it.get("municipis") or [],
                    "arxiu": it.get("arxiu"),
                    "imatge_url": url,
                }
                idx.setdefault(url, rec)
                idx.setdefault(url.rsplit("/", 1)[-1], rec)
    return idx


def imatge_fitxa(ref: str) -> dict | None:
    """Cerca una imatge d'arxiu per URL completa o per nom de fitxer."""
    if not ref:
        return None
    idx = _imatge_index()
    return idx.get(ref) or idx.get(str(ref).rsplit("/", 1)[-1])
