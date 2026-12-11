#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Genera el material per a nens: fitxes en markdown, curiositats i el diari
de viatge, a partir del material extret (arxius + Viquipedia)."""
import json, os, random, re, sys, unicodedata
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT  = os.path.join(ROOT, "data", "cultura")
random.seed(7)

TEMES = ["gegants", "castellers", "folklore"]
EMOJI = {"gegants": "🧍‍♂️", "castellers": "🏰", "folklore": "🎉"}
NOM_TEMA = {"gegants": "Gegants i capgrossos",
            "castellers": "Castells i colles castelleres",
            "folklore": "Folklore, festes i tradicions"}

# ------------------------------------------------ text editorial (propi)
INTRO_VEG = {
 "Alt Pirineu i Aran": "Muntanyes altíssimes, pobles de pedra i festes amb foc. "
   "Aquí les tradicions baixen de la muntanya: els fallaires corren de nit amb "
   "torxes enceses i els raiers baixaven rius sencers damunt de troncs lligats!",
 "Barcelona": "Places plenes de gent, dracs que escupen foc i gegants que ballen "
   "entre edificis. A la vegueria de Barcelona hi caben la Mercè, els correfocs, "
   "les gitanes del Vallès i els Tres Tombs amb cavalls pel mig del carrer.",
 "Camp de Tarragona": "El país dels castells! A Valls hi van néixer les torres "
   "humanes i a Tarragona la festa va acompanyada d'un seguici de bèsties: "
   "mulassa, cucafera, àliga i dracs.",
 "Catalunya Central": "Al mig de Catalunya hi ha la festa més espectacular de "
   "totes: la Patum de Berga, on els plens ballen coberts de foc. I a Solsona, "
   "els gegants més famosos del país i un carnaval boig.",
 "Comarques Gironines": "Terra de sardanes i de cobles, de processons misterioses "
   "com la de Verges, amb la dansa de la mort, i de gegants que surten a ballar "
   "per les fires d'Olot i de Girona.",
 "Ponent": "Camps grans, cel obert i festes amb molta gresca: l'Aplec del Caragol "
   "de Lleida, el Marraco que es menja la gent (de broma!) i jotes que es ballen "
   "fins que fa fosc.",
 "Penedès": "Vinyes, cava i la festa major més famosa: a Vilafranca els castells "
   "pugen fins a deu pisos i els gegants, els nans i el drac ballen davant de la "
   "basílica. I a Vilanova, un carnaval amb guerra de caramels!",
 "Terres de l'Ebre": "El riu Ebre marca el ritme: llaguts que pujaven i baixaven "
   "el riu, jotes cantades a plena veu, les Festes de la Cinta de Tortosa i "
   "tradicions compartides amb el País Valencià.",
}
HOOK = {
 "gegants": "Els gegants són figures enormes de fusta, cartró i roba que una "
   "persona porta a dins i fa ballar. Cada poble té els seus i tenen nom, història "
   "i vestit propi. Els capgrossos són els seus amics petits, tot cap!",
 "castellers": "Un castell és una torre feta de persones. A baix hi ha la pinya, "
   "que aguanta i protegeix; a dalt hi puja la canalla, i l'últim de tot és "
   "l'enxaneta, que aixeca la maneta per dir que el castell és carregat.",
 "folklore": "El folklore són totes les coses que un poble es passa de pares a "
   "fills: balls, cançons, bèsties de festa, foc, llegendes i receptes. No s'estudia "
   "als llibres: s'aprèn mirant i ballant-hi!",
}
REPTE = {
 "gegants": "Repte del diari: dibuixa el gegant que has vist i posa-li un nom nou.",
 "castellers": "Repte del diari: compta quants pisos tenia el castell que has vist "
   "i apunta si va ser carregat o descarregat.",
 "folklore": "Repte del diari: apunta un so de la festa (un tabal? una gralla? un "
   "petard?) i imita'l quan tornis a casa.",
}

MAL = re.compile(r"(bombarde|guerra|funeral|enterrament|cadaver|afusell|"
                 r"mort[s]? de|assassin|presoner|exercit|militar|miting|front de|"
                 r"refugiat|represal|suicid|ferit[s]?|soldat|caserna|bomba)", re.I)
AVORRIT = re.compile(r"(orla|retrat de grup|fotografia de grup|foto de carnet|"
                     r"alumnes del|promocio|banquet|assemblea|congres|homenatge|"
                     r"visita oficial|junta directiva|placa commemorativa|"
                     r"primera pedra|inauguracio del|pla general d'un|"
                     r"vista general|document|factura|certificat)", re.I)
TOPIC = {
 "gegants": re.compile(r"(gegant|capgros|caps?grossos|gegantons?|gegantera|"
                       r"nans|cavallets)", re.I),
 "castellers": re.compile(r"(casteller|castell de (set|sis|vuit|nou|cinc)|pilar|"
                          r"enxaneta|muixeranga|moixiganga|xiquets|colla vella|"
                          r"colla jove|tres de |quatre de |torre humana)", re.I),
 "folklore": re.compile(r"(festa major|ball|dansa|sardana|diable|correfoc|drac|"
                        r"cercavila|carnaval|carnestoltes|processo|caramelles|"
                        r"gralla|graller|cavalcada|falles|fallaire|foguera|"
                        r"revetlla|pessebre|pastorets|aplec|fira|tres tombs|"
                        r"bestiari|mulassa|aliga|puntaire|jota|cobla|esbart|"
                        r"bastoner|romeria|reis|tabal|comparsa|fallera|"
                        r"disfress|gigantes|festes)", re.I),
}
def noacc(s):
    s = unicodedata.normalize("NFKD", s.lower())
    return "".join(c for c in s if not unicodedata.combining(c))

def apte(t, tema=None):
    """apte per a infants, interessant i prou informatiu"""
    if not t or len(t) < 30: return False
    n = noacc(t)
    if MAL.search(n) or AVORRIT.search(n): return False
    if "<unk>" in t or "nan " == t[:4]: return False
    if t.count("LOC") + t.count("PER") > 1: return False
    if tema and not TOPIC[tema].search(n): return False
    return True

PREFIX = re.compile(r"^\s*(\[[^\]]{3,40}\]\s*:?\s*)+", re.I)
def retalla(t, n=260):
    t = PREFIX.sub("", t or "")
    t = re.sub(r"^(Fotografia|Imatges?|Reportatge|Retrat|Detall|Vista|Primer pla)"
               r"\s+(de|del|dels|sobre|d')\s+", "", t)
    t = t[:1].upper() + t[1:] if t else t
    t = re.sub(r"\s+", " ", t).strip(" .;,")
    t = re.sub(r"\s*\.\.\s*", ". ", t)
    if len(t) <= n: return t
    cut = t[:n]
    return cut[:cut.rfind(" ")] + "…"

GENERIC = {"catalunya", "espanya", "spain", "catalogne", ""}
COMARQUES = {noacc(c) for v in json.load(open(os.path.join(OUT, "arxiu_index.json"),
             encoding="utf-8"))["vegueries"].values() for c in v["comarques"]}
def bonic(m):
    return m if any(ch.isupper() for ch in m) else " ".join(
        w if w in ("de","del","dels","la","el","les","els","i","d'","l'") else w.capitalize()
        for w in m.split())
def lloc(it):
    cands = [m.split("(")[0].strip() for m in it.get("municipis", [])]
    for m in cands:                       # primer: municipi de debo
        k = noacc(m)
        if k and k not in GENERIC and k not in COMARQUES:
            return bonic(m)
    for m in cands:                       # si no: comarca
        if noacc(m) in COMARQUES: return bonic(m)
    return bonic(it.get("comarca", ""))

def punts(it, tema):
    """prioritza fotos festives, ben datades i ben explicades"""
    d = it["descripcio"]
    n = noacc(it["titol"] + " " + d)
    p = len(TOPIC[tema].findall(n)) * 14
    L = len(d)
    p += 26 if 90 <= L <= 420 else (12 if L > 40 else 0)
    if it["any"]: p += 22
    if it["municipis"]: p += 16
    if it.get("subtemes"): p += 10
    if re.search(r"(nens?|nenes?|canalla|infants|criatur)", n): p += 12
    return p

def divers(items, tema, n):
    """tria n items variats: no repeteix text ni acumula el mateix lloc"""
    items = sorted(items, key=lambda it: -punts(it, tema))
    vist, percasa, tria = set(), Counter(), []
    sostre = max(2, n // 6)
    for passada in (1, 2):
        for it in items:
            if len(tria) >= n: break
            k = noacc(it["descripcio"] or it["titol"])[:70]
            if k in vist: continue
            l = lloc(it) or "?"
            if passada == 1 and percasa[l] >= sostre: continue
            vist.add(k); percasa[l] += 1; tria.append(it)
    return tria

def llegeix_items(path, maxlin=60000):
    out = []
    if not os.path.exists(path): return out
    with open(path, encoding="utf-8") as f:
        for i, ln in enumerate(f):
            if i >= maxlin: break
            try: out.append(json.loads(ln))
            except Exception: pass
    return out

# ------------------------------------------------ generacio
idx = json.load(open(os.path.join(OUT, "arxiu_index.json"), encoding="utf-8"))
global_index = {
  "projecte": "Diari de viatge cultural de Catalunya per a infants",
  "idioma": "ca",
  "estructura": "data/cultura/<vegueria>/<tema>/",
  "temes": NOM_TEMA,
  "fonts": [
    {"nom": "Arxius en Línia (Departament de Cultura, Generalitat de Catalunya)",
     "us": "fotografies històriques i les seves descripcions de catàleg"},
    {"nom": "Viquipèdia en català", "llicencia": "CC BY-SA",
     "us": "textos explicatius i imatges"}],
  "vegueries": {}}

for vg, info in idx["vegueries"].items():
    vslug, vdir = info["slug"], os.path.join(OUT, info["slug"])
    vres = {"vegueria": vg, "slug": vslug, "comarques": info["comarques"],
            "introduccio": INTRO_VEG.get(vg, ""), "temes": {}}
    diari = [f"# {vg} — diari de viatge\n",
             f"_Comarques: {', '.join(info['comarques'])}_\n",
             INTRO_VEG.get(vg, "") + "\n"]
    for tema in TEMES:
        tdir = os.path.join(vdir, tema)
        if not os.path.isdir(tdir): continue
        tots = llegeix_items(os.path.join(tdir, "arxiu_items.jsonl"))
        aptes = [it for it in tots if apte(it["descripcio"] or it["titol"], tema)]
        dest = divers(aptes, tema, 80)
        json.dump(dest, open(os.path.join(tdir, "destacats_infants.json"), "w",
                  encoding="utf-8"), ensure_ascii=False, indent=2)
        try:
            wiki = json.load(open(os.path.join(tdir, "wikipedia.json"),
                                  encoding="utf-8")).get("articles", [])
        except Exception:
            wiki = []
        tinfo = info["temes"][tema]

        # --- curiositats per al joc
        curios = []
        for a in wiki:
            frases = [f for f in re.split(r"(?<=[.!?])\s+", a["text"]) if apte(f)]
            for f in frases[:3]:
                curios.append({"tipus": "explicacio", "text": retalla(f, 300),
                    "titol": a["titol"], "font": "Viquipèdia", "url": a["url"],
                    "imatge": a.get("miniatura") or a.get("imatge"),
                    "lloc": "", "any": None, "tema": tema, "vegueria": vg})
        for it in dest:
            txt = it["descripcio"] or it["titol"]
            curios.append({"tipus": "fotografia", "text": retalla(txt, 300),
                "titol": retalla(it["titol"], 120), "font": it["arxiu"],
                "url": it["imatge_url"], "imatge": it["imatge_url"],
                "lloc": lloc(it), "any": it["any"], "tema": tema, "vegueria": vg})
        vist, nets = set(), []
        for c in curios:
            k = noacc(c["text"])[:60]
            if k in vist: continue
            vist.add(k); nets.append(c)
        random.shuffle(nets)
        json.dump({"vegueria": vg, "tema": tema, "curiositats": nets[:120]},
                  open(os.path.join(tdir, "curiositats.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=2)

        # --- fitxa en markdown per a infants
        md = [f"# {EMOJI[tema]} {NOM_TEMA[tema]} — {vg}\n", HOOK[tema] + "\n"]
        md.append("## On ho pots veure\n")
        tops = [m["nom"] for m in tinfo["municipis_top"] if m["nom"]][:10]
        md.append(("Llocs que surten més a les fotos antigues: "
                   + ", ".join(tops) + ".\n") if tops else
                  f"Per tota la vegueria de {vg}.\n")
        if tinfo.get("anys"):
            md.append(f"Les fotografies més antigues que hem trobat són del "
                      f"{tinfo['anys'][0]} i les més noves del {tinfo['anys'][1]}.\n")
        if tinfo.get("subtemes"):
            md.append("\n## Què t'hi trobaràs\n")
            for s, c in list(tinfo["subtemes"].items())[:6]:
                md.append(f"- **{s.replace('-', ' ')}** — {c} fotografies\n")
        md.append("\n## Per llegir abans d'anar-hi\n")
        for a in wiki[:6]:
            md.append(f"- [{a['titol']}]({a['url']}) — {retalla(a['resum'], 220)}\n")
        md.append("\n## Fotos antigues per mirar\n")
        for it in dest[:12]:
            quan = f" ({it['any']})" if it["any"] else ""
            on = f" · {lloc(it)}" if lloc(it) else ""
            md.append(f"- [{retalla(it['titol'], 90)}]({it['imatge_url']}){quan}{on}\n")
        md.append(f"\n## {REPTE[tema]}\n")
        md.append(f"\n---\n_{len(dest)} fitxes triades d'entre {len(aptes)} aptes, de "
                  f"{tinfo['items']} fotografies d'arxiu i {len(wiki)} articles._\n")
        open(os.path.join(tdir, "fitxa.md"), "w", encoding="utf-8").write("".join(md))

        vres["temes"][tema] = {"nom": NOM_TEMA[tema],
            "fotografies_arxiu": tinfo["items"],
            "fotografies_aptes_infants": len(aptes), "destacats": len(dest),
            "articles_wikipedia": len(wiki), "curiositats": len(nets[:120]),
            "municipis_top": tops, "subtemes": tinfo.get("subtemes", {}),
            "fitxers": {"fitxa": f"{tema}/fitxa.md",
                        "curiositats": f"{tema}/curiositats.json",
                        "destacats_infants": f"{tema}/destacats_infants.json",
                        "destacats_arxiu": f"{tema}/destacats.json",
                        "arxiu_complet": f"{tema}/arxiu_items.jsonl",
                        "wikipedia": f"{tema}/wikipedia.json"}}
        diari.append(f"\n## {EMOJI[tema]} {NOM_TEMA[tema]}\n")
        diari.append(HOOK[tema] + "\n")
        for c in nets[:4]:
            extra = f" ({c['lloc']}, {c['any']})" if c["lloc"] and c["any"] else ""
            diari.append(f"- *Sabies que…* {c['text']}{extra}\n")
        diari.append(f"\n👉 {REPTE[tema]}\n")
    json.dump(vres, open(os.path.join(vdir, "vegueria.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    open(os.path.join(vdir, "DIARI.md"), "w", encoding="utf-8").write("".join(diari))
    global_index["vegueries"][vg] = {"slug": vslug,
        "comarques": info["comarques"],
        "temes": {t: {k: v for k, v in d.items() if k != "fitxers"}
                  for t, d in vres["temes"].items()}}
    print(f"{vg:22} " + "  ".join(
        f"{t}:{d['curiositats']}c/{d['fotografies_arxiu']}f" for t, d in vres["temes"].items()))

json.dump(global_index, open(os.path.join(OUT, "index.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=2)
print("ok")
