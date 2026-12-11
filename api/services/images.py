"""load_imgs(): per cada imatge, unes coordenades.

Estratègies, en ordre:
  1. `exif`    — GPS incrustat al fitxer pujat.
  2. `arxiu`   — la imatge és una fitxa d'Arxius en Línia (per URL o nom de fitxer):
                 en traiem el municipi i el geocodifiquem amb localitzacions.json.
  3. `pista`   — el client ens dona `lloc`/`municipi` i el geocodifiquem.
  4. `nom`     — el nom del fitxer conté un topònim conegut.
"""
from __future__ import annotations

import io
import re

from .. import catalog


def _exif_latlon(data: bytes) -> tuple[float, float] | None:
    try:
        from PIL import ExifTags, Image

        with Image.open(io.BytesIO(data)) as im:
            exif = im.getexif()
            if not exif:
                return None
            gps = exif.get_ifd(ExifTags.IFD.GPSInfo)
        if not gps:
            return None

        def dms(vals, ref, positive: str) -> float:
            d, m, s = (float(v) for v in vals)
            val = d + m / 60 + s / 3600
            return val if str(ref).upper().startswith(positive) else -val

        lat = dms(gps[2], gps.get(1, "N"), "N")
        lon = dms(gps[4], gps.get(3, "E"), "E")
        return lat, lon
    except Exception:
        return None


def _from_name(name: str) -> dict | None:
    tokens = [t for t in re.split(r"[^\wÀ-ÿ]+", name or "") if len(t) > 3]
    for t in sorted(tokens, key=len, reverse=True):
        g = catalog.geocode(t)
        if g:
            return g
    return None


def locate_image(
    *,
    name: str | None = None,
    data: bytes | None = None,
    url: str | None = None,
    lloc: str | None = None,
) -> dict:
    """Retorna {nom, coordenades|null, font, ...} per a una sola imatge."""
    ref = url or name or ""
    out: dict = {"nom": name or url, "url": url, "coordenades": None, "font": None}

    if data:
        ll = _exif_latlon(data)
        if ll:
            out.update(coordenades={"lat": ll[0], "lon": ll[1]}, font="exif")
            return out

    fitxa = catalog.imatge_fitxa(ref)
    if fitxa:
        out["fitxa"] = fitxa
        for place in [*(fitxa.get("municipis") or []), fitxa.get("comarca"),
                      fitxa.get("vegueria")]:
            g = catalog.geocode(place) if place else None
            if g:
                out.update(
                    coordenades={"lat": g["lat"], "lon": g["lon"]},
                    font="arxiu",
                    lloc=g["nom"],
                    address=g.get("address"),
                    vegueria=fitxa.get("vegueria"),
                    comarca=fitxa.get("comarca"),
                    any=fitxa.get("any"),
                    titol=fitxa.get("titol"),
                )
                return out

    if lloc:
        g = catalog.geocode(lloc)
        if g:
            out.update(coordenades={"lat": g["lat"], "lon": g["lon"]}, font="pista",
                       lloc=g["nom"], address=g.get("address"))
            return out

    g = _from_name(name or url or "")
    if g:
        out.update(coordenades={"lat": g["lat"], "lon": g["lon"]}, font="nom",
                   lloc=g["nom"], address=g.get("address"))
        return out

    out["motiu"] = "No s'han pogut determinar coordenades (ni EXIF, ni fitxa d'arxiu, ni topònim)."
    return out


def load_imgs(images: list[dict]) -> list[dict]:
    """images: [{name?, data?(bytes), url?, lloc?}] -> una entrada per imatge, en ordre."""
    return [locate_image(**{k: img.get(k) for k in ("name", "data", "url", "lloc")})
            for img in images]
