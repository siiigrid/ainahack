#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Repara les històries que han sortit buides o massa curtes.

El model alia-40b raona abans de respondre i, amb un prompt llarg, de vegades
gasta tot el pressupost raonant i torna el contingut buit. Aquí s'hi insisteix
fins a 4 vegades (demanant-li que no raoni), s'exigeix un mínim de paraules i es
torna a verificar que no hi hagi cap dada que no surti a les fonts.

Ús:  python3 scrapping/fix_histories.py [--tot] [slug/tema ...]
"""
from __future__ import annotations
import json, os, re, sys, unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
OUT = os.path.join(ROOT, "data", "cultura")
from api.services.llm import llm_call           # noqa: E402
from api.config import LLM_MODEL                # noqa: E402

TEMES = ["gegants", "castellers", "folklore"]
NOM_TEMA = {"gegants": "els gegants i els capgrossos",
            "castellers": "els castells i les colles castelleres",
            "folklore": "les festes, els balls i les bèsties de festa"}
MIN_PARAULES = 150

def noacc(s):
    s = unicodedata.normalize("NFKD", (s or "").lower())
    return "".join(c for c in s if not unicodedata.combining(c))

# ---------------------------------------------------------------- fets
SOROLL = re.compile(r"(canal|excavaci|operaris|zanja|obres de|socialista|"
                    r"mecanoscrit|carta en qu|assemblea|congres|comuni|"
                    r"fi de curs|grup escolar|ballet)", re.I)
FORT = {
 "gegants": re.compile(r"(gegant|capgros|capsgrossos|gegantons|gegantera|nans)", re.I),
 "castellers": re.compile(r"(casteller|castell de|pilar|enxaneta|muixeranga|"
                          r"xiquets|colla)", re.I),
 "folklore": re.compile(r"(festa major|ball|dansa|sardana|diable|correfoc|drac|"
                        r"cercavila|carnaval|processo|caramelles|cavalcada|falles|"
                        r"fallaire|foguera|revetlla|pessebre|pastorets|bestiari|"
                        r"mulassa|aliga|puntaire|jota|cobla|graller|esbart|"
                        r"bastoner|comparsa|tres tombs|fira de)", re.I),
}
def net(c, tema):
    t = noacc(c["text"])
    return bool(FORT[tema].search(t)) and not SOROLL.search(t)

def tria_fets(cur, tema, n=10):
    bons = [c for c in cur if net(c, tema)]
    fotos = [c for c in bons if c["tipus"] == "fotografia" and c.get("any") and c.get("lloc")]
    expl = [c for c in bons if c["tipus"] == "explicacio"]
    fotos.sort(key=lambda c: -len(c["text"]))
    tria, llocs = [], Counter()
    for c in fotos:
        if llocs[c["lloc"]] >= 2: continue
        llocs[c["lloc"]] += 1; tria.append(c)
        if len(tria) >= n - 3: break
    tria += expl[:3]
    if len(tria) < 4:                      # si el filtre deixa massa poc, afluixa
        tria += [c for c in cur if c not in tria][:4 - len(tria)]
    return tria[:n]

def bloc_fets(fets):
    out = []
    for i, f in enumerate(fets, 1):
        cap = " · ".join(x for x in [f.get("lloc") or "",
                         str(f["any"]) if f.get("any") else ""] if x)
        txt = f["text"] if len(f["text"]) < 300 else f["text"][:300] + "…"
        out.append(f"{i}. {txt}" + (f"  [{cap}]" if cap else ""))
    return "\n".join(out)

SYSTEM = (
    "Ets un rondallaire català que explica la cultura popular a nens i nenes de 8 a "
    "12 anys. Escrius SEMPRE en català, amb frases curtes i vives. Treballes com un "
    "historiador: no inventes mai cap dada i només fas servir la llista de fets que "
    "et donen. Respons amb el conte i prou, sense explicar què fas."
)
PROMPT = """Escriu una història per a nens sobre {tema_text} a la vegueria de {veg}.

CONTEXT
{intro}
Comarques: {comarques}.
Pobles que surten a les fotografies: {municipis}.

FETS REALS (l'única informació que pots fer servir):
{fets}

REGLES
- Només dades dels FETS REALS o del CONTEXT. No inventis anys, pobles, colles,
  gegants, bèsties ni esdeveniments.
- No escriguis noms ni cognoms de persones, encara que surtin als fets.
- Copia exactes les xifres dels castells i els anys.
- Un any de fotografia NO vol dir que la cosa es fes aquell any: no diguis mai que
  res "es va construir", "es va fundar" o "va néixer" en tal any si el fet no ho diu
  amb aquestes paraules.
- Pots dir "imagina't", descriure sons, olors i colors.
- Fes servir entre 4 i 6 fets, amb el poble i l'any quan el fet en tingui.
- Res de guerra, morts ni por.

FORMAT (molt important)
Escriu NOMÉS això, sense cap introducció i sense explicar el teu raonament:
Primera línia: "# " i un títol curt i cridaner.
Després 3 paràgrafs de 4 a 6 frases.
Última línia: "Sabies que..." amb una dada d'un dels fets que hagis fet servir.
La història ha de tenir més de {minp} paraules."""

PROU = re.compile(r"^(el|la|els|les|un|una|uns|unes|als|al|a|de|del|dels|d|l|en|i|"
                  r"ara|aqui|aquest|aquesta|aixo|sabies|pero|quan|que|si|no|tambe|"
                  r"mira|imagina|escolta|fixa|es|son|hi|ho|tot|tots|totes|dalt|baix|"
                  r"sota|davant|darrere|nens|nenes|festa|festes|major|gegants|"
                  r"gegant|castells|castell|catalunya|catala|catalans|catalanes|"
                  r"sant|santa|mare|pare|avi|avia|nadal|pasqua|carnaval|diada|"
                  r"setmana|primer|segon|tercer|dia|nit|vila|poble|placa|carrer|amunt|"
                  r"muntanya|muntanyes|riu|mar|cel|sol|lluna|placa|placeta|"
                  r"amunt!|visca|endavant|oh|ai|uix)$")

def verifica(text, fets, veg, comarques, municipis):
    permes = noacc(" ".join([f["text"] + " " + (f.get("lloc") or "") + " " +
                             str(f.get("any") or "") for f in fets])
                   + " " + veg + " " + " ".join(comarques) + " " + " ".join(municipis))
    anys_mal = sorted(set(re.findall(r"\b(1[5-9]\d\d|20[0-2]\d)\b", text)) -
                      set(re.findall(r"\b(1[5-9]\d\d|20[0-2]\d)\b", permes)))
    xifres_mal = sorted({m for m in re.findall(
        r"\b(?:pilar|torre)\s+de\s+\w+|\b(?:tres|quatre|cinc|dos)\s+de\s+\w+",
        noacc(text)) if m not in permes})
    cands = re.findall(r"(?<![.!?¿¡…\"]\s)(?<!^)\b([A-ZÀ-Ü][a-zà-ü']{2,}"
                       r"(?:\s+(?:de|del|dels|la|les|l')\s+[A-ZÀ-Üa-zà-ü']{2,})*)",
                       text, flags=re.M)
    BUIT = {"de","del","dels","la","les","el","els","un","una","major","vila",
            "placa","carrer","ajuntament","festa","festes","sant","santa","mare",
            "deu","barri","casa","cases","nostra","senyora","plaza","nou","nova"}
    def desconegut(c):
        """només es queixa si CAP mot significatiu del nom surt a les fonts"""
        mots = [m for m in re.findall(r"[a-z]{3,}", noacc(c)) if m not in BUIT]
        return bool(mots) and not any(m in permes for m in mots)
    noms_mal = sorted({c for c in cands if not PROU.match(noacc(c).split()[0])
                       and desconegut(c)})
    # afirmacions d'origen: "es van construir el 1910", "fundada l'any 1996"...
    # El verb ha de constar a les fonts; si no, el model ho ha deduït d'una foto.
    ORIGEN = re.compile(r"(constru|fundad?|fundat|funden|neix|nasqu|va neixer|"
                        r"es va crear|creat|creada|creats|creades|data de|"
                        r"des de l'any|el primer|la primera|mes antic|mes antiga)", re.I)
    claims = []
    for frase in re.split(r"(?<=[.!?])\s+", text):
        f = noacc(frase)
        if not re.search(r"\b(1[5-9]\d\d|20[0-2]\d)\b", f):
            continue
        for m in set(ORIGEN.findall(f)):
            if m and m.lower() not in permes:
                claims.append(frase.strip()[:90])
                break
    claims = sorted(set(claims))[:4]
    return {"anys_no_verificats": anys_mal, "noms_no_verificats": noms_mal[:8],
            "xifres_no_verificades": xifres_mal[:6],
            "afirmacions_no_documentades": claims,
            "ok": not anys_mal and not noms_mal and not xifres_mal and not claims}

# ---------------------------------------------------------------- generacio
idx = json.load(open(os.path.join(OUT, "index.json"), encoding="utf-8"))

def refes(args):
    vg, info, tema = args
    tdir = os.path.join(OUT, info["slug"], tema)
    cur = json.load(open(os.path.join(tdir, "curiositats.json"),
                         encoding="utf-8"))["curiositats"]
    vjs = json.load(open(os.path.join(OUT, info["slug"], "vegueria.json"),
                         encoding="utf-8"))
    fets = tria_fets(cur, tema)
    municipis = info["temes"][tema].get("municipis_top", [])[:10]
    base = PROMPT.format(tema_text=NOM_TEMA[tema], veg=vg, intro=vjs["introduccio"],
                         comarques=", ".join(info["comarques"]),
                         municipis=", ".join(municipis) or "—",
                         fets=bloc_fets(fets), minp=MIN_PARAULES)
    p, millor, intents = base, None, []
    for volta in range(1, 5):
        r = llm_call(p, system=SYSTEM, temperature=0.55 + 0.05 * volta,
                     max_tokens=16384, thinking=False)
        txt = re.sub(r"\n{3,}", "\n\n", (r["text"] or "").strip())
        nparaules = len(txt.split())
        if r.get("finish_reason") == "length":
            tall = max(txt.rfind(". "), txt.rfind("! "), txt.rfind("?\n"), txt.rfind(".\n"))
            if tall > 200: txt = txt[:tall + 1]
        txt = re.sub(r"^#+\s*", "# ", txt, count=1)
        ver = verifica(txt, fets, vg, info["comarques"], municipis) if txt else {
            "anys_no_verificats": [], "noms_no_verificats": [],
            "xifres_no_verificades": [], "ok": False, "motiu": "resposta buida"}
        intents.append({"volta": volta, "paraules": nparaules,
                        "finish": r.get("finish_reason"), "verificacio": ver,
                        "tokens": (r.get("usage") or {}).get("completion_tokens")})
        cand = (txt, ver, nparaules)
        if millor is None or nparaules > millor[2] or (
                nparaules >= MIN_PARAULES and ver["ok"] and not millor[1]["ok"]):
            millor = cand
        if nparaules >= MIN_PARAULES and ver["ok"]:
            break
        if nparaules < MIN_PARAULES:
            p = base + ("\n\nL'intent anterior ha tornat buit o massa curt. "
                        "No raonis: escriu directament el títol amb '# ' i els tres "
                        f"paràgrafs, més de {MIN_PARAULES} paraules, i res més.")
        else:
            p = base + ("\n\nATENCIÓ: has escrit dades que no són als FETS REALS: " +
                        ", ".join(ver["anys_no_verificats"] + ver["noms_no_verificats"] +
                                  ver["xifres_no_verificades"] +
                                  ver["afirmacions_no_documentades"]) +
                        ". Reescriu-la sense cap dada que no surti a la llista.")
    txt, ver, _ = millor
    titol = txt.split("\n")[0].lstrip("# ").strip()
    cos = "\n".join(txt.split("\n")[1:]).strip()
    h = {"vegueria": vg, "slug": info["slug"], "tema": tema, "titol": titol,
         "text": cos, "model": LLM_MODEL, "verificacio": ver, "intents": intents,
         "fets_usats": [{"text": f["text"], "lloc": f.get("lloc"), "any": f.get("any"),
                         "tipus": f["tipus"], "font": f.get("font"),
                         "url": f.get("url"), "imatge": f.get("imatge")} for f in fets]}
    estat = "✓" if ver["ok"] else "⚠ " + ", ".join(
        ver["anys_no_verificats"] + ver["noms_no_verificats"] +
        ver["xifres_no_verificades"] + ver["afirmacions_no_documentades"])[:70]
    print(f"{info['slug']:22}{tema:11}{len(cos.split()):4}p  voltes={len(intents)}  {estat}",
          flush=True)
    return h

def desa(h):
    hdir = os.path.join(OUT, h["slug"], "histories")
    os.makedirs(hdir, exist_ok=True)
    md = [f"# {h['titol']}\n", f"\n_{h['vegueria']} · {h['tema']} · història "
          f"generada amb {h['model']} a partir de fets d'arxiu_\n\n", h["text"],
          "\n\n## Els fets reals d'on surt\n"]
    for f in h["fets_usats"]:
        cap = " · ".join(x for x in [f.get("lloc") or "",
                         str(f["any"]) if f.get("any") else ""] if x)
        md.append(f"- {f['text']}" + (f" ({cap})" if cap else "") +
                  (f" — [{f['font']}]({f['url']})" if f.get("url") else "") + "\n")
    v = h["verificacio"]
    md.append("\n_Verificació: " + ("cap dada fora de les fonts._\n" if v["ok"]
              else "revisar " + ", ".join(v["anys_no_verificats"] +
                   v["noms_no_verificats"] + v["xifres_no_verificades"] +
                   v.get("afirmacions_no_documentades", [])) + "._\n"))
    open(os.path.join(hdir, h["tema"] + ".md"), "w", encoding="utf-8").write("".join(md))
    p = os.path.join(hdir, "histories.json")
    d = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {
        "vegueria": h["vegueria"], "model": LLM_MODEL, "histories": []}
    d["histories"] = [x for x in d["histories"] if x["tema"] != h["tema"]] + [h]
    d["histories"].sort(key=lambda x: TEMES.index(x["tema"]))
    json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    tot = "--tot" in sys.argv
    feines = []
    for vg, info in idx["vegueries"].items():
        for tema in TEMES:
            if tema not in info["temes"]: continue
            if args and f"{info['slug']}/{tema}" not in args: continue
            p = os.path.join(OUT, info["slug"], "histories", "histories.json")
            dolenta = True
            if os.path.exists(p) and not tot:
                for x in json.load(open(p, encoding="utf-8"))["histories"]:
                    if x["tema"] == tema and len((x.get("text") or "").split()) >= 120:
                        dolenta = False
            if dolenta or tot or args:
                feines.append((vg, info, tema))
    print(f"{len(feines)} històries a refer amb {LLM_MODEL}", flush=True)
    noves = []
    with ThreadPoolExecutor(3) as ex:
        for h in ex.map(refes, feines):
            desa(h); noves.append(h)
    totes = []
    for vg, info in idx["vegueries"].items():
        p = os.path.join(OUT, info["slug"], "histories", "histories.json")
        if os.path.exists(p):
            totes += json.load(open(p, encoding="utf-8"))["histories"]
    json.dump({"model": LLM_MODEL, "generades": len(totes),
               "nota": "Històries escrites per alia-40b només amb fets de "
                       "data/cultura; cada fitxa porta els fets reals que fa servir "
                       "i la verificació automàtica.",
               "histories": [{k: v for k, v in h.items() if k != "fets_usats"}
                             for h in totes]},
              open(os.path.join(OUT, "histories.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    curtes = [h for h in totes if len((h.get("text") or "").split()) < 120]
    print(f"\ntotal {len(totes)} | refetes ara {len(noves)} | "
          f"encara curtes {len(curtes)} | "
          f"verificades {sum(1 for h in totes if h['verificacio'].get('ok'))}")

main()
