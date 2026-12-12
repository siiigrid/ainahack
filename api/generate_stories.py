"""Generate MORE kids' stories per (vegueria, tema), so the phone does not always tell the same one.

Based on sigrid's scrapping/build_histories.py (branch `sigrid`): the SYSTEM prompt, the PROMPT,
the fact checker `verifica` and the retry loop are copied from there unchanged. What is new:
  0. The prompt is a faithful RETELLING of 4-6 facts, not a free story (free stories invented
     details in every pilot, and neither sigrid's checker nor alia-40b as a judge caught them).
     Every kept story is still reviewed against its facts before it is loaded (review_*.json).
  1. Facts: sigrid always gives the model the same top-12 facts of the pair. Here each variant
     gets its own seeded random sample of the pair's facts (dated archive photos from different
     places first, then encyclopedic explanations), so variants talk about different things.
  2. Angle: each variant gets a narrative framing (ANGLES). Framing only: the "no invented
     data" rules are untouched, and the checker runs on every story.
Only stories that pass the checker (no year, name or casteller figure outside the facts) are
written to the output; rejected ones stay in the run log.

Input  (sigrid's data, read with `git show <ref>:...`, nothing is copied into this tree):
       data/cultura/index.json, data/cultura/<slug>/vegueria.json,
       data/cultura/<slug>/<tema>/curiositats.json
Output data/cultura/histories_variants.json  (same record format as sigrid's histories.json,
       plus `variant`, `angle`, `seed`), loaded into Mongo by ingest_stories.py.
Log    api/runs/<YYYYMMDD-HHMM>_stories/: config.json, log.txt, all.jsonl (every story, rejected too)

Usage (from api/):  python generate_stories.py [--n 4] [--temes castellers,gegants,folklore]
                    [--only barcelona,ponent] [--workers 4] [--ref origin/sigrid]
LLM: alia-40b, thinking off, on the AINA server of api/.env (AINA_BASE_URL, AINA_API_KEY).
"""
import argparse
import json
import random
import re
import subprocess
import time
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import httpx

import assistant   # only for BASE_URL / API_KEY (loaded from api/.env)

SEED = 2026     # fact sampling and angle order: one seed for the whole run, declared here
N_FETS = 8      # facts offered per story (sigrid: 12); the model retells 4-6 of them
TEMP = 0.3      # first try (sigrid: 0.5); +0.1 per retry
MODEL = "alia-40b"
ROOT = Path(__file__).resolve().parent.parent
OUT_FILE = ROOT / "data" / "cultura" / "histories_variants.json"
RUNS = Path(__file__).resolve().parent / "runs"
TEMES = ["gegants", "castellers", "folklore"]

# Narrative framings, one per variant (cycled). They change HOW the story is told, never WHAT.
ANGLES = [
    "del més antic al més recent",
    "del més recent al més antic",
    "començant pel fet que et sembli més sorprenent",
    "començant pel fet d'un lloc concret i després els altres",
]

# ---------------------------------------------------------------------------------------------
# Copied from sigrid's build_histories.py (unchanged, except PROMPT's extra {angle} line)
# ---------------------------------------------------------------------------------------------
NOM_TEMA = {"gegants": "els gegants i els capgrossos",
            "castellers": "els castells i les colles castelleres",
            "folklore": "les festes, els balls i les bèsties de festa"}


def noacc(s):
    """Lowercase without accents (for matching names against the facts)."""
    s = unicodedata.normalize("NFKD", (s or "").lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def bloc_fets(fets):
    """Numbered fact list for the prompt: 'n. text  [place · year]'."""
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

# Retelling prompt. sigrid's story PROMPT (free narrative over 12 facts) made alia-40b invent
# and mix details in every pilot story (2026-12-11, runs/*_stories): castells that never
# happened, facts of one colla moved to another. Here the model retells 4-6 facts one by one,
# keeping sigrid's rules (no names of people, exact figures, nothing scary).
PROMPT = """Explica a nens i nenes {tema_text} a la vegueria de {veg}, només amb els FETS REALS.

FETS REALS (de fotografies d'arxiu i d'articles enciclopèdics), numerats:
{fets}

COM HO HAS DE FER
- Tria entre 4 i 6 fets de la llista que parlin de {tema_text}. Ignora els que no en parlin.
- Explica'ls un per un, {angle}. Per a cada fet, una o dues frases curtes i clares que diguin
  el mateix que el fet: el lloc, l'any, la colla i el castell tal com surten al fet.
- Entre un fet i un altre pots posar una frase curta per al lector ("Imagina't la plaça plena
  de gent!"), però sense cap dada nova.
- No barregis dades de dos fets: la colla, el castell, el lloc i l'any d'un fet van junts.
- No afegeixis res que el fet no digui: ni qui hi era, ni què van fer, ni com era la festa.
- Copia exactament les xifres dels castells i els anys. Si no estàs segur d'una xifra, no la posis.
- No escriguis noms ni cognoms de persones: digues "els castellers", "els geganters", "la gent".
  Sí que pots dir noms de colles, de gegants i de bèsties de festa.
- Res de guerra, morts ni por.

FORMAT
Primera línia: "# " i un títol curt.
Després el text, en un o dos paràgrafs.
Última línia: "Sabies que..." i un dels fets que hagis explicat, dit fidelment.
No escriguis res més: ni explicacions, ni la llista, ni números de fet."""

PROU = re.compile(r"^(El|La|Els|Les|Un|Una|Uns|Unes|Als|Al|A|De|Del|Dels|D'|L'|En|I|"
                  r"Ara|Aqui|Aquest|Aquesta|Aixo|Sabies|Pero|Quan|Que|Si|No|Tambe|"
                  r"Mira|Imagina|Escolta|Fixa|Al·lucina|Es|Son|Hi|Ho|Tot|Tots|Totes|"
                  r"Dalt|Baix|Sota|Davant|Darrere|Nens|Nenes|Festa|Gegants|Castells|"
                  r"Catalunya|Catala|Catalans|Catalanes|Sant|Santa|Mare|Pare|Avi|Avia)$")
BUIT = {"de", "del", "dels", "la", "les", "el", "els", "l", "d", "i", "a", "al", "als", "en",
        "major", "vila", "placa", "carrer", "ajuntament", "festa", "festes", "sant", "santa",
        "mare", "deu", "barri", "plaza", "casa", "cases", "nostra", "senyora"}


def verifica(text, fets, veg, comarques, municipis, context=""):
    """sigrid's checker: years, casteller figures and proper names must appear in the sources."""
    permes = noacc(" ".join([f["text"] + " " + (f.get("lloc") or "") +
                             " " + str(f.get("any") or "") for f in fets])
                   + " " + veg + " " + " ".join(comarques) + " " + " ".join(municipis)
                   + " " + context)
    anys_text = set(re.findall(r"\b(1[5-9]\d\d|20[0-2]\d)\b", text))
    anys_font = set(re.findall(r"\b(1[5-9]\d\d|20[0-2]\d)\b", permes))
    anys_mal = sorted(anys_text - anys_font)
    xifres_mal = sorted({m for m in re.findall(
        r"\b(?:pilar|torre)\s+de\s+\w+|\b(?:tres|quatre|cinc|dos)\s+de\s+\w+",
        noacc(text)) if m not in permes})
    cands = re.findall(r"(?<![.!?¿¡…\"]\s)(?<!^)\b([A-ZÀ-Ü][a-zà-ü']{2,}(?:\s+(?:de|del|dels|la|les|l')\s+[A-ZÀ-Üa-zà-ü']{2,})*)",
                       text, flags=re.M)

    def desconegut(c):
        """Only complain if NO meaningful word of the name appears in the sources."""
        mots = [m for m in re.findall(r"[a-z]{3,}", noacc(c)) if m not in BUIT]
        if not mots:
            return False
        return not any(m in permes for m in mots)
    noms_mal = sorted({c for c in cands
                       if not PROU.match(noacc(c).split()[0].capitalize())
                       and desconegut(c)})
    return {"anys_no_verificats": anys_mal, "noms_no_verificats": noms_mal[:8],
            "xifres_no_verificades": xifres_mal[:6],
            "ok": not anys_mal and not noms_mal and not xifres_mal}


# ---------------------------------------------------------------------------------------------
# New: data access, fact sampling, LLM call
# ---------------------------------------------------------------------------------------------
def git_json(ref: str, path: str):
    """A JSON file from a git ref (sigrid's data), without checking the branch out."""
    out = subprocess.run(["git", "-C", str(ROOT), "show", f"{ref}:{path}"],
                         check=True, capture_output=True, text=True).stdout
    return json.loads(out)


# Relevance filter: sigrid's curiositats contain scraping noise (e.g. Ponent "castellers" has
# articles on the Seu d'Urgell airport and bishopric, matched by "Urgell"). The pilot showed the
# model then writes them into the story. Keep only facts that mention the theme.
TEMA_WORDS = {   # regexes on accent-free lowercase text, whole words
    "castellers": r"\b(castellers?|casteller[ae]s?|castells? de \w+|pilars?|colla castellera|colles castelleres|"
                  r"enxaneta|anxaneta|pinya|folre|xiquets|minyons|torre humana|diada castellera)\b",
    "gegants": r"\b(gegant\w*|capgros\w*|cap-gros\w*|nans|geganter\w*)\b",
    "folklore": r"\b(festa major|ball\w*|dracs?|besti\w*|diables?|correfoc\w*|sardan\w*|aligues?|aliga|"
                r"mulass\w*|cercavil\w*|llegend\w*|carnaval\w*|dans\w*|cavallets?|gralle\w*|trabucai\w*|"
                r"patum|moixiganga|bastons|cucaferes?|vibria|lleo)\b",
}
MIN_RELEVANT = 6   # below this many relevant facts, fall back to all facts (logged)


def relevant(cur: list[dict], tema: str) -> list[dict]:
    """Facts of the pair whose text mentions the theme (accent-insensitive)."""
    rx = re.compile(TEMA_WORDS[tema])
    return [c for c in cur if rx.search(noacc(c["text"]))]


def digit_figures_ok(text: str, fets: list[dict]) -> list[str]:
    """
    Casteller figures written with digits ("4 de 7", "3 de 9") must appear in the facts, either
    as digits or in words. sigrid's checker only looks at figures written in words; the pilot had
    an invented "4 de 7 a Balaguer". Returns the unsupported ones.
    """
    words = {"2": "dos", "3": "tres", "4": "quatre", "5": "cinc", "6": "sis", "7": "set", "8": "vuit",
             "9": "nou", "10": "deu"}
    src = noacc(" ".join(f["text"] for f in fets))
    bad = []
    for a, b in set(re.findall(r"\b(\d{1,2})\s+de\s+(\d{1,2})\b", text)):
        if f"{a} de {b}" not in src and f"{words.get(a, a)} de {words.get(b, b)}" not in src:
            bad.append(f"{a} de {b}")
    return sorted(bad)


def sample_fets(cur: list[dict], rng: random.Random, n: int = 12) -> list[dict]:
    """
    A random but balanced subset of the pair's facts: up to n-4 dated photos with a place
    (at most 2 per place, so the story moves around the vegueria), then explanations, then
    undated photos, up to n. Same mix as sigrid's tria_fets, but shuffled instead of always
    taking the longest captions.
    """
    fotos = [c for c in cur if c["tipus"] == "fotografia" and c.get("any") and c.get("lloc")]
    altres = [c for c in cur if c["tipus"] == "fotografia" and c not in fotos]
    expl = [c for c in cur if c["tipus"] == "explicacio"]
    for lst in (fotos, altres, expl):
        rng.shuffle(lst)
    tria, llocs = [], Counter()
    for c in fotos:
        if llocs[c["lloc"]] >= 2:
            continue
        llocs[c["lloc"]] += 1
        tria.append(c)
        if len(tria) >= n - 4:
            break
    tria += expl[: max(3, n - len(tria) - 1)] + altres[:1]   # few photos -> more explanations
    return tria[:n]


_http = None


def llm(prompt: str, temperature: float, system: str | None = SYSTEM) -> dict:
    """One alia-40b chat call, thinking off (as sigrid's default). Returns text, finish, tokens."""
    global _http
    if _http is None:
        # Longer read timeout than assistant.client(): a 300-word story can take > 30 s.
        _http = httpx.Client(base_url=assistant.BASE_URL, timeout=httpx.Timeout(150.0, connect=10.0),
                             headers={"Authorization": f"Bearer {assistant.API_KEY}"},
                             transport=httpx.HTTPTransport(retries=2))
    body = {"model": MODEL, "temperature": temperature, "top_p": 0.95, "max_tokens": 3000,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": ([{"role": "system", "content": system}] if system else [])
                        + [{"role": "user", "content": prompt}]}
    for attempt in range(3):   # the server resets connections now and then
        try:
            r = _http.post("/chat/completions", json=body)
            r.raise_for_status()
            j = r.json()
            ch = j["choices"][0]
            return {"text": (ch["message"].get("content") or "").strip(), "finish": ch.get("finish_reason"),
                    "tokens": (j.get("usage") or {}).get("completion_tokens")}
        except (httpx.HTTPError, KeyError) as e:
            if attempt == 2:
                raise
            time.sleep(3 * (attempt + 1))


def one_story(task: dict) -> dict:
    """Generate one variant (sigrid's loop: up to 4 tries, feeding back the unverified data)."""
    rng = random.Random(f"{SEED}/{task['slug']}/{task['tema']}/{task['variant']}")
    fets = sample_fets(task["cur"], rng, n=N_FETS)
    angle = ANGLES[task["variant"] % len(ANGLES)]
    p = PROMPT.format(tema_text=NOM_TEMA[task["tema"]], veg=task["veg"], fets=bloc_fets(fets), angle=angle)
    hist, ver, intents, t0 = None, None, [], time.perf_counter()
    for volta in range(4):
        r = llm(p, temperature=TEMP + 0.1 * volta)
        txt = re.sub(r"\n{3,}", "\n\n", r["text"])
        if r["finish"] == "length":                    # cut at the last full sentence
            tall = max(txt.rfind(". "), txt.rfind("! "), txt.rfind("?\n"), txt.rfind(".\n"))
            if tall > 200:
                txt = txt[:tall + 1]
        txt = re.sub(r"^#+\s*", "# ", txt, count=1)
        ver = verifica(txt, fets, task["veg"], task["comarques"], task["municipis"], task["intro"])
        dig = digit_figures_ok(txt, fets)
        if dig:
            ver["xifres_no_verificades"] = sorted(set(ver["xifres_no_verificades"]) | set(dig))
            ver["ok"] = False
        intents.append({"volta": volta + 1, "verificacio": ver, "paraules": len(txt.split()),
                        "tokens": r["tokens"], "finish": r["finish"]})
        if len(txt.split()) < 40:
            hist = hist or txt
            continue
        hist = txt
        if ver["ok"]:
            break
        p += ("\n\nATENCIÓ: a la versió anterior has escrit dades que no són a la "
              "llista de fets: " + ", ".join(ver["anys_no_verificats"] + ver["noms_no_verificats"]
                                             + ver["xifres_no_verificades"]) +
              ". Reescriu la història sense cap dada que no surti als FETS REALS ni al CONTEXT.")
    hist = hist or ""
    titol = hist.split("\n")[0].lstrip("# ").strip()
    cos = "\n".join(hist.split("\n")[1:]).strip()
    return {"vegueria": task["veg"], "slug": task["slug"], "tema": task["tema"], "variant": task["variant"],
            "angle": angle, "seed": SEED, "titol": titol, "text": cos, "model": MODEL,
            "verificacio": ver, "intents": intents, "segons": round(time.perf_counter() - t0, 1),
            "fets_usats": [{"text": f["text"], "lloc": f.get("lloc"), "any": f.get("any"),
                            "tipus": f["tipus"], "font": f.get("font"), "url": f.get("url")} for f in fets]}


def main() -> None:
    """Build the task list from sigrid's data, generate in parallel, keep the verified stories."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--n", type=int, default=4, help="new variants per (vegueria, tema)")
    ap.add_argument("--start", type=int, default=1, help="first variant number (to add to an earlier run)")
    ap.add_argument("--temes", default=",".join(TEMES))
    ap.add_argument("--only", default="", help="comma-separated vegueria slugs (default: all)")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--ref", default="origin/sigrid")
    ap.add_argument("--out", type=Path, default=OUT_FILE)
    args = ap.parse_args()
    if not assistant.has_key():
        raise SystemExit("No AINA_API_KEY (api/.env)")

    run = RUNS / f"{datetime.now().strftime('%Y%m%d-%H%M')}_stories"
    run.mkdir(parents=True, exist_ok=True)
    (run / "config.json").write_text(json.dumps({**{k: str(v) for k, v in vars(args).items()},
                                                 "seed": SEED, "model": MODEL, "base_url": assistant.BASE_URL,
                                                 "angles": ANGLES, "n_fets": N_FETS, "temp": TEMP}, ensure_ascii=False, indent=2))
    log = (run / "log.txt").open("a", encoding="utf-8")

    def say(msg):
        print(msg, flush=True)
        log.write(msg + "\n")
        log.flush()

    idx = git_json(args.ref, "data/cultura/index.json")
    only = {s for s in args.only.split(",") if s}
    tasks = []
    for veg, info in idx["vegueries"].items():
        if only and info["slug"] not in only:
            continue
        vjs = git_json(args.ref, f"data/cultura/{info['slug']}/vegueria.json")
        for tema in args.temes.split(","):
            if tema not in info["temes"]:
                continue
            cur = git_json(args.ref, f"data/cultura/{info['slug']}/{tema}/curiositats.json")["curiositats"]
            rel = relevant(cur, tema)
            if len(rel) >= MIN_RELEVANT:
                cur = rel
            else:
                say(f"  {info['slug']}/{tema}: only {len(rel)} facts mention the theme, using all {len(cur)}")
            if not cur:
                continue
            for v in range(args.start, args.start + args.n):   # variant 0 is sigrid's original
                tasks.append({"veg": veg, "slug": info["slug"], "tema": tema, "variant": v, "cur": cur,
                              "intro": vjs["introduccio"], "comarques": info["comarques"],
                              "municipis": info["temes"][tema].get("municipis_top", [])[:10]})
    say(f"{len(tasks)} stories to generate with {MODEL} at {assistant.BASE_URL}, {args.workers} workers -> {run}")

    t0, kept, allh = time.perf_counter(), [], []
    with ThreadPoolExecutor(args.workers) as ex, (run / "all.jsonl").open("w", encoding="utf-8") as allf:
        for h in ex.map(one_story, tasks):
            allh.append(h)
            allf.write(json.dumps(h, ensure_ascii=False) + "\n")
            allf.flush()
            v = h["verificacio"] or {"ok": False}
            ok = v["ok"] and len(h["text"].split()) >= 40 and h["titol"]   # retellings are short
            if ok:
                kept.append(h)
            bad = (v.get("anys_no_verificats", []) + v.get("noms_no_verificats", [])
                   + v.get("xifres_no_verificades", []))
            say(f"{h['slug']:20} {h['tema']:10} v{h['variant']} {len(h['text'].split()):4}w "
                f"{len(h['intents'])}try {h['segons']:5.1f}s  " + ("ok  " if ok else f"REJECTED {bad}  ")
                + h["titol"][:50])

    # Merge with an existing output (other vegueries / temes from earlier runs), newest wins.
    old = json.loads(args.out.read_text(encoding="utf-8"))["histories"] if args.out.exists() else []
    key = lambda h: (h["slug"], h["tema"], h["variant"])
    merged = {key(h): h for h in old} | {key(h): h for h in kept}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"model": MODEL, "seed": SEED, "nota":
        "Variants of sigrid's stories (api/generate_stories.py): random fact samples and narrative "
        "angles; only stories that pass sigrid's fact checker are kept.",
        "histories": sorted(merged.values(), key=key)}, ensure_ascii=False, indent=2), encoding="utf-8")
    say(f"\n{len(kept)}/{len(allh)} kept, {time.perf_counter() - t0:.0f} s total, "
        f"median {sorted(h['segons'] for h in allh)[len(allh) // 2]:.1f} s/story -> {args.out} "
        f"({len(merged)} stories in file)")


if __name__ == "__main__":
    main()
