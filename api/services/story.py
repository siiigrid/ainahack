"""get_story(): vegueria + tema -> una història en català basada en data/cultura."""
from __future__ import annotations

import random
import re

from .. import catalog
from .llm import llm_call

SYSTEM = (
    "Ets el narrador d'un diari de viatge cultural de Catalunya per a infants de 7 a 12 anys. "
    "Escrius sempre en català, en frases curtes i vives, amb un to proper i divertit. "
    "Només pots fer servir els fets, llocs, anys i noms que et dono al MATERIAL: "
    "no inventis dades històriques ni personatges reals. Pots afegir color i emoció, "
    "però no fets nous. No facis servir llistes ni títols: només text seguit."
)


def _material(ctx: dict, max_chars: int = 6000) -> str:
    parts = [
        f"VEGUERIA: {ctx['vegueria']}",
        f"TEMA: {ctx['tema_nom']} ({ctx['tema']})",
    ]
    if ctx["introduccio"]:
        parts.append(f"RESUM DE LA VEGUERIA: {ctx['introduccio']}")
    if ctx["comarques"]:
        parts.append("COMARQUES: " + ", ".join(ctx["comarques"]))
    if ctx["municipis_top"]:
        parts.append("LLOCS QUE SURTEN MÉS A LES FOTOS: " + ", ".join(ctx["municipis_top"][:8]))
    if ctx["subtemes"]:
        parts.append("SUBTEMES: " + ", ".join(ctx["subtemes"]))
    if ctx["fitxa"]:
        fitxa = re.sub(r"\n- \[.*?\n", "\n", ctx["fitxa"])  # fora la llista d'enllaços
        parts.append("FITXA DEL TEMA:\n" + fitxa.strip()[:2000])
    if ctx["curiositats"]:
        parts.append("CURIOSITATS:\n" + "\n".join(
            f"- {c.get('titol') or ''}: {(c.get('text') or '').strip()}"
            f" ({c.get('lloc') or '?'}, {c.get('any') or 's.d.'})"
            for c in ctx["curiositats"]
        ))
    if ctx["destacats"]:
        parts.append("FOTOGRAFIES D'ARXIU:\n" + "\n".join(
            f"- {d.get('titol') or ''} ({d.get('any') or 's.d.'}, "
            f"{', '.join(d.get('municipis') or []) or d.get('comarca') or '?'})"
            for d in ctx["destacats"]
        ))
    for a in ctx["wikipedia"]:
        if a.get("extracte"):
            parts.append(f"VIQUIPÈDIA — {a.get('titol')}: {a['extracte'][:600]}")
    return "\n\n".join(parts)[:max_chars]


def _prompt(ctx: dict, paragraphs: int, publico: str, extra: str | None) -> str:
    p = [
        f"Escriu una història de {paragraphs} paràgraf(s) sobre {ctx['tema_nom'].lower()} "
        f"a {ctx['vegueria']}, per a {publico}.",
        "Comença situant el lloc, explica què hi passa i acaba amb una frase que convidi "
        "a anar-hi a veure-ho.",
        "Fes servir com a mínim un lloc concret i un any del MATERIAL.",
    ]
    if extra:
        p.append(f"Instrucció addicional de qui llegeix: {extra}")
    p.append("\n--- MATERIAL ---\n" + _material(ctx))
    return "\n".join(p)


def _net(text: str) -> str:
    """Treu títols markdown, vinyetes i negretes: l'app rep text per llegir en veu alta."""
    linies = []
    for line in (text or "").splitlines():
        line = re.sub(r"^\s{0,3}#{1,6}\s*", "", line)
        line = re.sub(r"^\s*[-*•]\s+", "", line)
        line = re.sub(r"\*\*(.+?)\*\*", r"\1", line)
        line = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*", r"\1", line)
        linies.append(line.rstrip())
    out = "\n".join(linies)
    return re.sub(r"\n{3,}", "\n\n", out).strip()


def _local_story(ctx: dict, rng: random.Random) -> str:
    """Narració sense LLM (prou per a demos i si l'endpoint no respon)."""
    frases = [f"Benvinguts a {ctx['vegueria']}!"]
    if ctx["introduccio"]:
        frases.append(ctx["introduccio"])
    frases.append(
        f"Aquí anem a buscar {ctx['tema_nom'].lower()}."
    )
    for c in ctx["curiositats"][:3]:
        text = (c.get("text") or "").strip().rstrip(".")
        lloc, any_ = c.get("lloc"), c.get("any")
        if not text:
            continue
        on = f" a {lloc}" if lloc else ""
        quan = f", l'any {any_}" if any_ else ""
        frases.append(f"{text}{on}{quan}.")
    if ctx["municipis_top"]:
        frases.append(
            "Si hi vas, mira-t'ho bé a " + ", ".join(ctx["municipis_top"][:3]) + "."
        )
    return " ".join(frases)


def get_story(
    vegueria: str,
    tematica: str,
    *,
    paragraphs: int = 2,
    publico: str = "nens i nenes de 8 a 11 anys",
    extra: str | None = None,
    seed: int | None = None,
    model: str | None = None,
    temperature: float | None = None,
    use_llm: bool = True,
) -> dict:
    """Retorna {text, vegueria, tema, font, fonts, imatges, llocs}."""
    veg = catalog.resolve_vegueria(vegueria)
    if not veg:
        raise LookupError(
            f"Vegueria desconeguda: {vegueria!r}. "
            f"Opcions: {', '.join(v['slug'] for v in catalog.vegueries())}"
        )
    tema = catalog.resolve_tema(tematica)
    if not tema:
        raise LookupError(
            f"Temàtica desconeguda: {tematica!r}. Opcions: {', '.join(catalog.TEMES)}"
        )

    rng = random.Random(seed)
    ctx = catalog.context_tema(veg["slug"], tema, rng=rng)

    font, text, error = "local", "", None
    if use_llm:
        try:
            out = llm_call(
                _prompt(ctx, paragraphs, publico, extra),
                system=SYSTEM,
                model=model,
                temperature=temperature,
            )
            text, font = _net(out["text"]), "llm"
        except Exception as exc:  # endpoint caigut, sense xarxa, quota...
            error = f"{type(exc).__name__}: {exc}"
    if not text:
        text = _local_story(ctx, rng)

    llocs = []
    for nom in dict.fromkeys(
        [*(ctx["municipis_top"][:5]), *[c.get("lloc") for c in ctx["curiositats"] if c.get("lloc")]]
    ):
        g = catalog.geocode(nom) if nom else None
        if g:
            llocs.append({"nom": nom, "lat": g["lat"], "lon": g["lon"]})

    return {
        "text": text,
        "vegueria": ctx["vegueria"],
        "vegueria_slug": veg["slug"],
        "tema": tema,
        "tema_nom": ctx["tema_nom"],
        "font": font,
        "error_llm": error,
        "comarques": ctx["comarques"],
        "recomptes": ctx["recomptes"],
        "llocs": llocs,
        "imatges": [
            {
                "titol": d.get("titol"),
                "url": d.get("imatge_url"),
                "any": d.get("any"),
                "lloc": (d.get("municipis") or [None])[0] or d.get("comarca"),
                "arxiu": d.get("arxiu"),
            }
            for d in ctx["destacats"]
            if d.get("imatge_url")
        ][:6],
        "curiositats": [
            {"text": c.get("text"), "titol": c.get("titol"), "lloc": c.get("lloc"),
             "any": c.get("any"), "imatge": c.get("imatge")}
            for c in ctx["curiositats"][:5]
        ],
        "fonts": [
            "Arxius en Línia (Departament de Cultura, Generalitat de Catalunya)",
            "Viquipèdia en català (CC BY-SA)",
        ],
    }
