#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Genera histories per a infants amb alia-40b, ancorades NOMES en les dades
reals de data/cultura/. Cada historia es verifica contra els fets donats:
anys i topònims que no surtin a les fonts es marquen.
Sortida: data/cultura/<vegueria>/histories/<tema>.md + histories.json
"""
from __future__ import annotations
import json, os, re, sys, unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from api.services.llm import llm_call                      # noqa: E402
from api.config import LLM_MODEL                            # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT  = os.path.join(ROOT, "data", "cultura")
TEMES = ["gegants", "castellers", "folklore"]
NOM_TEMA = {"gegants": "els gegants i els capgrossos",
            "castellers": "els castells i les colles castelleres",
            "folklore": "les festes, els balls i les bèsties de festa"}

def noacc(s):
    s = unicodedata.normalize("NFKD", (s or "").lower())
    return "".join(c for c in s if not unicodedata.combining(c))

# ------------------------------------------------------------------ fets
def tria_fets(cur, n=12):
    """fets variats: amb any i lloc primer, i unes quantes explicacions"""
    fotos = [c for c in cur if c["tipus"] == "fotografia" and c.get("any") and c.get("lloc")]
    altres = [c for c in cur if c["tipus"] == "fotografia" and c not in fotos]
    expl = [c for c in cur if c["tipus"] == "explicacio"]
    fotos.sort(key=lambda c: -len(c["text"]))
    tria, llocs = [], Counter()
    for c in fotos:
        if llocs[c["lloc"]] >= 2: continue
        llocs[c["lloc"]] += 1; tria.append(c)
        if len(tria) >= n - 4: break
    tria += expl[:3] + altres[:1]
    return tria[:n]

def bloc_fets(fets):
    out = []
    for i, f in enumerate(fets, 1):
        on = f.get("lloc") or ""
        quan = f.get("any") or ""
        cap = " · ".join(x for x in [on, str(quan) if quan else ""] if x)
        out.append(f"{i}. {f['text']}" + (f"  [{cap}]" if cap else ""))
    return "\n".join(out)

SYSTEM = (
    "Ets un rondallaire català que explica la cultura popular a nens i nenes de "
    "8 a 12 anys. Escrius SEMPRE en català, amb frases curtes i vives. "
    "Treballes com un historiador: no inventes mai cap dada. Només pots fer servir "
    "la informació de la llista de fets que et donen. Si una cosa no hi surt, no la dius."
)

PROMPT = """Escriu una història per a nens sobre {tema_text} a la vegueria de {veg}.

CONTEXT DE LA VEGUERIA
{intro}
Comarques: {comarques}.
Pobles i ciutats que surten a les fotografies: {municipis}.

FETS REALS (de fotografies d'arxiu i d'articles enciclopèdics). Numerats:
{fets}

REGLES ESTRICTES
- Només pots fer servir dades que surtin als FETS REALS o al CONTEXT.
- No inventis anys, ni noms de persones, ni noms de pobles, ni colles, ni bèsties,
  ni fets que no siguin a la llista. Si no ho saps, no ho escriguis.
- Pots adreçar-te al lector ("imagina't que hi ets", "pararies l'orella?") i pots
  descriure sons, colors i sensacions, però els FETS han de ser els de la llista.
- Fes servir entre 4 i 7 dels fets de la llista, i digues l'any i el lloc quan el fet en tingui.
- No escriguis noms ni cognoms de persones, ni d'alcaldes ni de regidors, ni que
  surtin als fets: digues "els castellers", "els geganters", "la gent del poble".
  Sí que pots dir noms de colles, de gegants i de bèsties de festa.
- Copia EXACTAMENT les xifres dels castells i de les dates: si el fet diu "pilar de
  set", no escriguis "pilar de sis". Si no estàs segur d'una xifra, no la posis.
- Res de guerra, morts ni por.

FORMAT
Primera línia: "# " i un títol curt i cridaner.
Després {par} paràgrafs de 4 a 6 frases cadascun.
Última línia: "Sabies que..." amb una frase d'un dels fets que hagis fet servir.
No escriguis res més: ni explicacions, ni la llista, ni números de fet."""

# ------------------------------------------------------------------ verificacio
PARAULES_OK = set()
PROU = re.compile(r"^(El|La|Els|Les|Un|Una|Uns|Unes|Als|Al|A|De|Del|Dels|D'|L'|En|I|"
                  r"Ara|Aqui|Aquest|Aquesta|Aixo|Sabies|Pero|Quan|Que|Si|No|Tambe|"
                  r"Mira|Imagina|Escolta|Fixa|Al·lucina|Es|Son|Hi|Ho|Tot|Tots|Totes|"
                  r"Dalt|Baix|Sota|Davant|Darrere|Nens|Nenes|Festa|Gegants|Castells|"
                  r"Catalunya|Catala|Catalans|Catalanes|Sant|Santa|Mare|Pare|Avi|Avia)$")

BUIT = {"de","del","dels","la","les","el","els","l","d","i","a","al","als","en",
        "major","vila","placa","carrer","ajuntament","festa","festes","sant","santa",
        "mare","deu","barri","plaza","casa","cases","nostra","senyora"}
def verifica(text, fets, veg, comarques, municipis, context=""):
    permes = noacc(" ".join([f["text"] + " " + (f.get("lloc") or "") +
                             " " + str(f.get("any") or "") for f in fets])
                   + " " + veg + " " + " ".join(comarques) + " " + " ".join(municipis)
                   + " " + context)
    anys_text = set(re.findall(r"\b(1[5-9]\d\d|20[0-2]\d)\b", text))
    anys_font = set(re.findall(r"\b(1[5-9]\d\d|20[0-2]\d)\b", permes))
    anys_mal = sorted(anys_text - anys_font)
    # xifres castelleres: han de sortir literalment a les fonts
    xif = re.compile(r"\b((?:pilar|torre|tres|quatre|cinc|dos|sis|set|vuit|nou)"
                     r"(?:\s+de\s+(?:\w+))?)\b", re.I)
    xifres_mal = sorted({m for m in re.findall(
        r"\b(?:pilar|torre)\s+de\s+\w+|\b(?:tres|quatre|cinc|dos)\s+de\s+\w+",
        noacc(text)) if m not in permes})
    # topònims: majuscula enmig de frase i no a la llista blanca
    cands = re.findall(r"(?<![.!?¿¡…\"]\s)(?<!^)\b([A-ZÀ-Ü][a-zà-ü']{2,}(?:\s+(?:de|del|dels|la|les|l')\s+[A-ZÀ-Üa-zà-ü']{2,})*)",
                       text, flags=re.M)
    def desconegut(c):
        """nomes es queixa si CAP mot significatiu del nom surt a les fonts"""
        mots = [m for m in re.findall(r"[a-z]{3,}", noacc(c)) if m not in BUIT]
        if not mots: return False
        return not any(m in permes for m in mots)
    noms_mal = sorted({c for c in cands
                       if not PROU.match(noacc(c).split()[0].capitalize())
                       and desconegut(c)})
    return {"anys_no_verificats": anys_mal, "noms_no_verificats": noms_mal[:8],
            "xifres_no_verificades": xifres_mal[:6],
            "ok": not anys_mal and not noms_mal and not xifres_mal}

# ------------------------------------------------------------------ generacio
idx = json.load(open(os.path.join(OUT, "index.json"), encoding="utf-8"))

ANTIGUES = {}
_hp = os.path.join(OUT, "histories.json")
if os.path.exists(_hp):
    for h in json.load(open(_hp, encoding="utf-8")).get("histories", []):
        ANTIGUES[(h["vegueria"], h["tema"])] = h

def feina(args):
    vg, info, tema = args
    tdir = os.path.join(OUT, info["slug"], tema)
    cur = json.load(open(os.path.join(tdir, "curiositats.json"),
                         encoding="utf-8"))["curiositats"]
    if not cur:
        return None
    vjs = json.load(open(os.path.join(OUT, info["slug"], "vegueria.json"),
                         encoding="utf-8"))
    fets = tria_fets(cur)
    municipis = info["temes"][tema].get("municipis_top", [])[:10]
    vjs_intro = vjs["introduccio"]
    vella = ANTIGUES.get((vg, tema))
    if vella and len(vella["text"].split()) >= 40:   # ja la tenim: nomes reverifica
        vella = dict(vella)
        vella["verificacio"] = verifica(vella["titol"] + "\n" + vella["text"],
            fets, vg, info["comarques"], municipis, vjs_intro)
        vella["reutilitzada"] = True
        return vella
    p = PROMPT.format(tema_text=NOM_TEMA[tema], veg=vg, intro=vjs["introduccio"],
                      comarques=", ".join(info["comarques"]),
                      municipis=", ".join(municipis) or "—",
                      fets=bloc_fets(fets), par=3)
    hist, ver, intents = None, None, []
    for volta in range(4):
        r = llm_call(p, system=SYSTEM, temperature=0.5 + 0.1 * volta, max_tokens=9000)
        txt = re.sub(r"\n{3,}", "\n\n", (r["text"] or "").strip())
        if r.get("finish_reason") == "length":      # talla la frase a mitges
            tall = max(txt.rfind(". "), txt.rfind("! "), txt.rfind("?\n"),
                       txt.rfind(".\n"))
            if tall > 200: txt = txt[:tall + 1]
        txt = re.sub(r"^#+\s*", "# ", txt, count=1)
        ver = verifica(txt, fets, vg, info["comarques"], municipis, vjs["introduccio"])
        intents.append({"volta": volta + 1, "verificacio": ver,
                        "paraules": len(txt.split()),
                        "tokens": (r.get("usage") or {}).get("completion_tokens")})
        if len(txt.split()) < 40:          # s'ha quedat raonant: torna-ho a provar
            hist = hist or txt
            continue
        hist = txt
        if ver["ok"]: break
        p += ("\n\nATENCIÓ: a la versió anterior has escrit dades que no són a la "
              "llista de fets: " + ", ".join(ver["anys_no_verificats"] +
              ver["noms_no_verificats"] + ver["xifres_no_verificades"]) +
              ". Reescriu la història sense cap dada "
              "que no surti als FETS REALS ni al CONTEXT.")
    titol = hist.split("\n")[0].lstrip("# ").strip() if hist else ""
    cos = "\n".join(hist.split("\n")[1:]).strip()
    return {"vegueria": vg, "slug": info["slug"], "tema": tema,
            "titol": titol, "text": cos, "model": LLM_MODEL,
            "verificacio": ver, "intents": intents,
            "fets_usats": [{"text": f["text"], "lloc": f.get("lloc"),
                            "any": f.get("any"), "tipus": f["tipus"],
                            "font": f.get("font"), "url": f.get("url")} for f in fets]}

tasques = [(vg, info, tema) for vg, info in idx["vegueries"].items()
           for tema in TEMES if tema in info["temes"]]
print(f"{len(tasques)} històries a generar amb {LLM_MODEL}…", flush=True)

totes = []
with ThreadPoolExecutor(3) as ex:
    for h in ex.map(feina, tasques):
        if not h: continue
        totes.append(h)
        v = h["verificacio"]
        print(f"{h['vegueria']:22} {h['tema']:11} {len(h['text'].split()):4} paraules "
              f"{'✓ verificada' if v['ok'] else '⚠ ' + str(v['anys_no_verificats'] + v['noms_no_verificats'] + v['xifres_no_verificades'])}",
              flush=True)

for vg_slug in {h["slug"] for h in totes}:
    hs = [h for h in totes if h["slug"] == vg_slug]
    hdir = os.path.join(OUT, vg_slug, "histories")
    os.makedirs(hdir, exist_ok=True)
    for h in hs:
        md = [f"# {h['titol']}\n", f"\n_{h['vegueria']} · {h['tema']} · "
              f"història generada amb {h['model']} a partir de fets d'arxiu_\n\n",
              h["text"], "\n\n## Els fets reals d'on surt\n"]
        for f in h["fets_usats"]:
            cap = " · ".join(x for x in [f.get("lloc") or "",
                             str(f["any"]) if f.get("any") else ""] if x)
            md.append(f"- {f['text']}" + (f" ({cap})" if cap else "") +
                      (f" — [{f['font']}]({f['url']})" if f.get("url") else "") + "\n")
        v = h["verificacio"]
        md.append("\n_Verificació: " + ("cap dada fora de les fonts._\n" if v["ok"]
                  else "revisar " + ", ".join(v["anys_no_verificats"] +
                       v["noms_no_verificats"] + v["xifres_no_verificades"]) + "._\n"))
        open(os.path.join(hdir, h["tema"] + ".md"), "w", encoding="utf-8").write("".join(md))
    json.dump({"vegueria": hs[0]["vegueria"], "model": LLM_MODEL, "histories": hs},
              open(os.path.join(hdir, "histories.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)

json.dump({"model": LLM_MODEL, "nota": "Històries ancorades en fets de data/cultura/; "
           "cada història porta els fets que se li van donar i la verificació.",
           "histories": totes},
          open(os.path.join(OUT, "histories.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=2)
ok = sum(1 for h in totes if h["verificacio"]["ok"])
print(f"\n{len(totes)} històries, {ok} verificades sense cap dada externa.")
