#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Enriqueix data/cultura/<vegueria>/<tema>/ amb textos i imatges de la
Viquipedia catalana: nucli curat + descoberta automatica per comarca."""
import json, os, re, sys, time, unicodedata
from concurrent.futures import ThreadPoolExecutor
import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT  = os.path.join(ROOT, "data", "cultura")
API  = "https://ca.wikipedia.org/w/api.php"
UA   = {"User-Agent": "cultura-dataset/1.0 (educational hackathon dataset builder)"}
S = requests.Session(); S.headers.update(UA)

def slug(s):
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"-+", "-", re.sub(r"[^a-zA-Z0-9]+", "-", s)).strip("-").lower()

# -------------------------------------------------- nucli curat
CURAT = {
 "Alt Pirineu i Aran": {
   "folklore": ["Falles del Pirineu", "Falles d'Isil", "Raier", "Ball cerdà",
                "Festa major", "Contrapàs", "Haro (Les)", "Carnaval",
                "Esquella", "Trinxat"],
   "gegants":  ["Gegants de la Seu d'Urgell", "Gegant", "Capgròs"],
   "castellers": ["Castell (construcció humana)", "Pilar"],
 },
 "Barcelona": {
   "folklore": ["Correfoc", "Ball de diables", "Sardana", "Caramelles",
                "Els Tres Tombs", "Ball de gitanes", "Cavalcada de Reis",
                "Diada de Sant Jordi", "Castanyada", "Festa major de Gràcia",
                "Santa Eulàlia", "La Mercè", "Drac de Vilafranca", "Esbart dansaire",
                "Pessebre", "Cagatió", "Pastorets", "Festes de Sant Medir"],
   "gegants":  ["Gegants de la Ciutat de Barcelona", "Gegants de Vilanova",
                "Gegant", "Capgròs", "Nans de Vilafranca", "Colla gegantera"],
   "castellers": ["Castell (construcció humana)", "Castellers de Barcelona",
                  "Castellers de Sants", "Castellers de la Vila de Gràcia",
                  "Minyons de Terrassa", "Castellers de Terrassa", "Enxaneta",
                  "Pinya (castells)", "Falcons"],
 },
 "Camp de Tarragona": {
   "folklore": ["Ball de diables de Tarragona", "Seguici popular de Tarragona",
                "Bestiari festiu català", "Mulassa", "Cucafera",
                "Àliga de Tarragona", "Ball de bastons", "Moixiganga",
                "Santa Tecla", "Concurs de castells", "Vermell de Reus"],
   "gegants":  ["Gegants de Tarragona", "Gegants del Vendrell", "Gegant"],
   "castellers": ["Colla Vella dels Xiquets de Valls",
                  "Colla Joves Xiquets de Valls", "Castellers de Vilafranca",
                  "Concurs de castells", "Castell (construcció humana)",
                  "Xiquets de Tarragona", "Colla Jove Xiquets de Tarragona",
                  "Nens del Vendrell"],
 },
 "Catalunya Central": {
   "folklore": ["Patum de Berga", "Plens (Patum)", "Ball de l'àguila",
                "Fira de l'Aixada", "Festa de la Llum", "Caramelles",
                "Bestiari festiu català", "Correfoc", "Sardana", "Tabal"],
   "gegants":  ["Gegants de Solsona", "Gegants de Manresa", "Gegant", "Capgròs",
                "Carnaval de Solsona"],
   "castellers": ["Tirallongues de Manresa", "Castellers de Berga",
                  "Castell (construcció humana)"],
 },
 "Comarques Gironines": {
   "folklore": ["Sardana", "Cobla", "Tirabou", "Dansa de Castelltersol",
                "Ball de l'os", "Festes del Tura", "Temps de Flors",
                "Carnaval de Platja d'Aro", "Processó de Verges", "Dansa de la Mort",
                "Festa de Sant Narcís", "Mosques de Sant Narcís", "Tarlà"],
   "gegants":  ["Gegants de Girona", "Gegants d'Olot", "Gegant", "Capgròs"],
   "castellers": ["Marrecs de Salt", "Castellers de Figueres",
                  "Castell (construcció humana)"],
 },
 "Ponent": {
   "folklore": ["Aplec del Caragol", "Festa major de Lleida",
                "Marraco", "Jota", "Sardana", "Caramelles", "Els Tres Tombs",
                "Festa de Moros i Cristians", "Castell dels Templers"],
   "gegants":  ["Gegants de Lleida", "Gegant", "Capgròs"],
   "castellers": ["Castellers de Lleida", "Castell (construcció humana)"],
 },
 "Penedès": {
   "folklore": ["Festa major de Vilafranca del Penedès", "Ball de diables",
                "Ball de bastons", "Moixiganga", "Drac de Vilafranca",
                "Mulassa", "Carnaval de Vilanova i la Geltrú", "Les Comparses",
                "Caramelles", "Xatonada", "Cava", "Ball de Mantons"],
   "gegants":  ["Gegants de Vilafranca del Penedès", "Nans de Vilafranca",
                "Gegants de Vilanova i la Geltrú", "Gegant", "Capgròs"],
   "castellers": ["Castellers de Vilafranca", "Xicots de Vilafranca",
                  "Bordegassos de Vilanova", "Castellers del Vendrell",
                  "Castell (construcció humana)", "Enxaneta"],
 },
 "Terres de l'Ebre": {
   "folklore": ["Jota", "Festes de la Cinta", "Setmana Santa", "Cant de la Sibil·la",
                "Ball de diables", "Bestiari festiu català", "Lo Cuco",
                "Festes del Renaixement", "Llaguts", "Caramelles"],
   "gegants":  ["Gegants de Tortosa", "Gegant", "Capgròs"],
   "castellers": ["Castellers de Tortosa", "Castell (construcció humana)"],
 },
}

TEMA_Q = {
 "gegants":    ["gegants {c}", "colla gegantera {c}", "capgrossos {c}"],
 "castellers": ["castellers {c}", "colla castellera {c}"],
 "folklore":   ["festa major {c}", "folklore {c}", "tradicions {c}",
                "festes populars {c}", "llegenda {c}"],
}

ERRS = []
def api(**p):
    p.update(format="json", formatversion=2)
    for i in range(6):
        try:
            r = S.get(API, params=p, timeout=40)
            if r.status_code in (429, 503):
                time.sleep(3 * (i + 1)); continue
            r.raise_for_status()
            d = r.json()
            if "error" in d:
                time.sleep(3 * (i + 1)); continue
            return d
        except Exception as e:
            ERRS.append(repr(e)[:120]); time.sleep(2 * (i + 1))
    return {}

def search(q, limit=5):
    d = api(action="query", list="search", srsearch=q, srlimit=limit, srnamespace=0)
    return [h["title"] for h in d.get("query", {}).get("search", [])]

def pages(titles):
    """extracte d'introduccio + imatge principal + imatges de Commons"""
    res = {}
    titles = [t for t in titles if t]
    for i in range(0, len(titles), 10):
        chunk = titles[i:i+10]
        d = api(action="query", prop="extracts|pageimages|images|info|categories",
                titles="|".join(chunk), exintro=1, explaintext=1,
                piprop="original|thumbnail", pithumbsize=800, imlimit=20,
                inprop="url", cllimit=10, redirects=1)
        for p in d.get("query", {}).get("pages", []):
            if p.get("missing") or not p.get("extract"):
                continue
            imgs = []
            for im in p.get("images", []):
                n = im["title"]
                if re.search(r"\.(jpg|jpeg|png|webp)$", n, re.I) and not re.search(
                        r"(commons-logo|wiki|icon|flag|escut|blason|map|mapa|logo)", n, re.I):
                    imgs.append({"titol": n.replace("File:", "").replace("Fitxer:", ""),
                        "url": "https://ca.wikipedia.org/wiki/Special:FilePath/" +
                               requests.utils.quote(n.split(":", 1)[1].replace(" ", "_"))})
            txt = re.sub(r"\n{2,}", "\n\n", p["extract"]).strip()
            res[p["title"]] = {
                "titol": p["title"], "url": p.get("fullurl"),
                "text": txt, "resum": txt.split("\n")[0][:700],
                "imatge": (p.get("original") or {}).get("source"),
                "miniatura": (p.get("thumbnail") or {}).get("source"),
                "galeria": imgs[:8],
                "categories": [c["title"].replace("Categoria:", "")
                               for c in p.get("categories", [])][:8],
            }
    return res

def main():
    idx = json.load(open(os.path.join(OUT, "arxiu_index.json"), encoding="utf-8"))
    total = 0
    for vg, info in idx["vegueries"].items():
        comarques = info["comarques"]
        for tema in ("gegants", "castellers", "folklore"):
            tdir = os.path.join(OUT, info["slug"], tema)
            if not os.path.isdir(tdir):
                continue
            wf = os.path.join(tdir, "wikipedia.json")
            if os.path.exists(wf):
                try:
                    if len(json.load(open(wf, encoding="utf-8"))["articles"]) > 3:
                        print(f"{vg:22} {tema:11} ja fet", flush=True); continue
                except Exception: pass
            titles = list(CURAT.get(vg, {}).get(tema, []))
            # descoberta automatica per comarca
            qs = [q.format(c=c) for c in comarques for q in TEMA_Q[tema]]
            with ThreadPoolExecutor(4) as ex:
                for hits in ex.map(lambda q: search(q, 3), qs):
                    titles += hits
            seen, uniq = set(), []
            for t in titles:
                if t.lower() not in seen:
                    seen.add(t.lower()); uniq.append(t)
            data = pages(uniq[:90])
            arts = sorted(data.values(), key=lambda a: -len(a["text"]))
            json.dump({"vegueria": vg, "tema": tema, "font": "Viquipèdia (CC BY-SA)",
                       "articles": arts},
                      open(os.path.join(tdir, "wikipedia.json"), "w", encoding="utf-8"),
                      ensure_ascii=False, indent=2)
            total += len(arts)
            print(f"{vg:22} {tema:11} {len(arts):3} articles "
                  f"(de {len(uniq[:90])} candidats)", flush=True)
    print("total articles:", total, "| errors:", len(ERRS), ERRS[:3])

main()
