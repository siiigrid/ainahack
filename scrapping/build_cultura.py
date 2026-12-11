#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Extreu material cultural (gegants, castellers, folklore) del dataset d'arxius
en linia i l'organitza a ./data/cultura/<vegueria>/<tema>/
Font: data/vegueries_comarques/updated.tsv (Arxius en Linia, Generalitat de Catalunya)
"""
import csv, json, os, re, sys, unicodedata
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC  = os.path.join(ROOT, "data", "vegueries_comarques")
TSV  = os.path.join(SRC, "updated.tsv")
OUT  = os.path.join(ROOT, "data", "cultura")

csv.field_size_limit(10**9)

def slug(s):
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^a-zA-Z0-9]+", "-", s).strip("-").lower()
    return re.sub(r"-+", "-", s)

def noacc(s):
    s = unicodedata.normalize("NFKD", s.lower())
    return "".join(c for c in s if not unicodedata.combining(c))

# ---------------------------------------------------------------- taxonomia
veg = json.load(open(os.path.join(SRC, "vegueries_comarques.json"), encoding="utf-8"))
COMARCA2VEG, COMARCA_NOM = {}, {}
for v, cs in veg["vegueries"].items():
    for c in cs:
        COMARCA2VEG[noacc(c["nom"])] = v
        COMARCA_NOM[noacc(c["nom"])] = c["nom"]
VEGUERIES = list(veg["vegueries"].keys())

# arxius sense nom de comarca -> comarca
ARXIU_FIX = {
    "arxiu historic lleida": "Segria", "arxiu historic tarragona": "Tarragones",
    "arxiu historic girona": "Girones", "arxiu historic cardona": "Bages",
    "arxiu municipal sant sadurni d'anoia": "Alt Penedes",
    "arxiu municipal de sant cugat del valles": "Valles Occidental",
    "arxiu municipal sant adria de besos": "Barcelones",
    "arxiu municipal castello d'empuries": "Alt Emporda",
    "arxiu comarcal aran": "Aran",
}

# toponim -> comarca, via les adreces geocodificades
loc = json.load(open(os.path.join(SRC, "localitzacions.json"), encoding="utf-8"))
TOP2COM = {}
for name, d in loc.items():
    addr = d.get("address") or ""
    if "Catalunya" not in addr and "Espa" not in addr:
        continue
    for part in [p.strip() for p in addr.split(",")]:
        key = noacc(part)
        if key in COMARCA2VEG:
            TOP2COM[noacc(name)] = part
            break
    else:
        # Barcelona/Lleida/Girona/Tarragona ciutat
        a = noacc(addr)
        for city, com in (("barcelona","Barcelones"),("lleida","Segria"),
                          ("girona","Girones"),("tarragona","Tarragones")):
            if a.startswith(city):
                TOP2COM[noacc(name)] = com
                break

# ---------------------------------------------------------------- temes
W = r"(?<![a-zà-ü])"   # inici de paraula (text sense accents)
TEMES = [
 ("gegants", None, [
    r"gegant", r"capgros", r"caps?grossos", r"cap-gros", r"gegantons?",
    r"geganters?", r"colla gegantera", W+r"nans de(?![a-z])",
    r"els nans", r"nans i gegants", r"gegants i nans",
 ]),
 ("castellers", None, [
    r"casteller", r"castellera", r"enxaneta", r"muixeranga", r"moixiganga",
    r"xiquets de valls", r"nens del vendrell", r"colla castellera",
    r"falcons de", r"torres? humanes?", r"pilar de \d",
    r"(tres|quatre|cinc|dos) de (set|sis|vuit|nou|cinc)",
    r"castells? de (set|sis|vuit|nou|cinc)", r"castells? humans?",
    r"actuacio castellera", r"diada castellera", r"colla vella", r"colla joves",
 ]),
 ("folklore", "foc-i-diables", [
    r"diables?", r"correfocs?", r"ball de diables", r"falles? del? pirineu",
    r"fallaires?", r"carretilles?", r"trabucaires?", r"fogueres?",
    r"revetlla", r"(nit|revetlla|flama|foguera) de sant joan",
 ]),
 ("folklore", "bestiari", [
    r"bestiari", W+r"drac(s)?(?![a-z])", r"mulassa", r"cucafera", r"cuca fera",
    r"aliga de", r"l'aliga", r"bou de la festa", r"vibria", r"mulasser",
 ]),
 ("folklore", "danses-i-musica", [
    r"sardan", r"ball de bastons", r"bastoners?", r"esbart", r"caramelles",
    r"ball pla", r"ball de gitanes", r"ball de cintes", r"dansa de",
    r"gralles?", r"grallers?", r"cobla", r"flabiol", r"tabal", r"sac de gemecs",
    r"contrapas", r"jota", r"bal de",
 ]),
 ("folklore", "festes-i-tradicions", [
    r"festa major", r"festes majors", r"cercavila", r"cavalcada", r"carnaval",
    r"carnestoltes", r"els tres tombs", r"tres tombs", r"pastorets",
    r"pessebres?", r"processo", r"romeria", r"aplec", r"moros i cristians",
    r"caga tio", r"tio de nadal", r"reis mags", r"fira de", r"mercat de",
    r"puntaires", r"castanyada", r"sant jordi", r"roser", r"goigs",
 ]),
]
TEMES_RX = [(t, s, re.compile("|".join(p))) for t, s, p in TEMES]

# ---------------------------------------------------------------- utils
def comarca_de(arxiu, toponims):
    a = noacc(arxiu or "")
    if a in ARXIU_FIX:
        return ARXIU_FIX[a]
    for key, v in COMARCA2VEG.items():
        if key in a:
            return key
    for t in toponims:
        t = t.split("(")[0].strip()
        k = noacc(t)
        if k in COMARCA2VEG:
            return t
        if k in TOP2COM:
            return TOP2COM[k]
    return None

def clean(s):
    if not s or s in ("<unk>", "nan", "NaN"):
        return ""
    return re.sub(r"\s+", " ", s).strip()

def splitlist(s):
    s = clean(s)
    if not s:
        return []
    return [x.strip() for x in re.split(r"[;|]", s) if x.strip() and x.strip() != "<unk>"]

def any_year(a, b):
    for v in (a, b):
        m = re.search(r"(1[5-9]\d\d|20[0-2]\d)", v or "")
        if m:
            return int(m.group(1))
    return None

# ---------------------------------------------------------------- passada
buckets = defaultdict(list)          # (vegueria, tema) -> items
stats = defaultdict(Counter)
seen = set()
n = 0
with open(TSV, encoding="utf-8", errors="replace", newline="") as fh:
    rd = csv.DictReader(fh, delimiter="\t")
    for row in rd:
        n += 1
        if n % 100000 == 0:
            print(f"  ... {n} files llegides, {sum(len(v) for v in buckets.values())} items", file=sys.stderr)
        titol   = clean(row.get("titol_fons"))
        caption = clean(row.get("caption_fons")) or clean(row.get("caption_imatge"))
        cats    = splitlist(row.get("categories"))
        tops    = splitlist(row.get("toponims"))
        noms    = splitlist(row.get("noms_propis"))
        url     = clean(row.get("url"))
        if not url or not (titol or caption):
            continue
        hay = noacc(" | ".join([titol, caption, " ".join(cats)]))
        hits = [(t, s) for t, s, rx in TEMES_RX if rx.search(hay)]
        if not hits:
            continue
        arxiu = clean(row.get("nom_arxiu"))
        com = comarca_de(arxiu, tops)
        if not com:
            continue
        vg = COMARCA2VEG.get(noacc(com))
        if not vg:
            continue
        key = (url, titol[:40])
        if key in seen:
            continue
        seen.add(key)
        tema = hits[0][0]
        subs = sorted({s for t, s in hits if t == tema and s})
        item = {
            "titol": titol, "descripcio": caption,
            "any": any_year(row.get("data_inici"), row.get("data_fi")),
            "data_inici": clean(row.get("data_inici")), "data_fi": clean(row.get("data_fi")),
            "tema": tema, "subtemes": subs,
            "comarca": COMARCA_NOM.get(noacc(com), com),
            "vegueria": vg, "municipis": tops[:6], "persones": noms[:4],
            "categories": cats[:8], "arxiu": arxiu,
            "fons": clean(row.get("nom_fons")), "imatge_url": url,
            "altres_temes": sorted({t for t, s in hits if t != tema}),
        }
        buckets[(vg, tema)].append(item)
        stats[vg][tema] += 1
        for c in cats:
            stats[vg]["cat:" + c] += 1

print(f"[ok] {n} files, {len(seen)} items culturals", file=sys.stderr)

# ---------------------------------------------------------------- escriptura
def score(it):
    """prioritza fitxes riques i ben localitzades"""
    s = len(it["descripcio"]) * 0.5 + len(it["titol"])
    if it["any"]: s += 40
    if it["municipis"]: s += 30
    if it["subtemes"]: s += 20
    return s

MAX_DESTACATS = 60
resum = {"font": {
    "nom": "Arxius en Línia - Departament de Cultura, Generalitat de Catalunya",
    "fitxer": "data/vegueries_comarques/updated.tsv",
    "nota": "Les descripcions provenen dels catàlegs dels arxius comarcals i de l'Arxiu Nacional de Catalunya."},
    "vegueries": {}}

for vg in VEGUERIES:
    vslug = slug(vg)
    vdir = os.path.join(OUT, vslug)
    tema_info = {}
    for tema in ("gegants", "castellers", "folklore"):
        items = buckets.get((vg, tema), [])
        if not items:
            continue
        tdir = os.path.join(vdir, tema)
        os.makedirs(tdir, exist_ok=True)
        items.sort(key=lambda it: (-(it["any"] or 0), it["titol"]))
        with open(os.path.join(tdir, "arxiu_items.jsonl"), "w", encoding="utf-8") as f:
            for it in items:
                f.write(json.dumps(it, ensure_ascii=False) + "\n")
        dest = sorted(items, key=score, reverse=True)[:MAX_DESTACATS]
        json.dump(dest, open(os.path.join(tdir, "destacats.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=2)
        anys = [it["any"] for it in items if it["any"]]
        munis = Counter(m.split("(")[0].strip() for it in items for m in it["municipis"])
        subs = Counter(s for it in items for s in it["subtemes"])
        tema_info[tema] = {
            "items": len(items),
            "anys": [min(anys), max(anys)] if anys else None,
            "municipis_top": [{"nom": m, "items": c} for m, c in munis.most_common(12)],
            "subtemes": dict(subs.most_common()),
            "comarques": dict(Counter(it["comarca"] for it in items).most_common()),
        }
    if not tema_info:
        continue
    os.makedirs(vdir, exist_ok=True)
    resum["vegueries"][vg] = {"slug": vslug, "temes": tema_info,
        "comarques": [c["nom"] for c in veg["vegueries"][vg]]}
    json.dump({"vegueria": vg, "slug": vslug,
               "comarques": veg["vegueries"][vg], "temes": tema_info},
              open(os.path.join(vdir, "arxiu_resum.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)

os.makedirs(OUT, exist_ok=True)
json.dump(resum, open(os.path.join(OUT, "arxiu_index.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=2)
for vg, d in resum["vegueries"].items():
    print(vg, {t: i["items"] for t, i in d["temes"].items()})
