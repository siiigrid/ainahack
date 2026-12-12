"""
Evaluate the assistant's routing on labelled utterances, against the real AINA server.

For every utterance: CatDecide decision -> routed action (with the MIN_CONF policy) vs the
expected action; the keyword fallback and the fast local router (assistant.route_local, which
skips CatDecide when the words are unambiguous) are scored on the same set. Then a few end-to-end calls
measure latency of the full paths (ask = decide + rerank + ALIA; listen = TTS-generated audio ->
Whisper -> decide; speak = Matxa).

Writes runs/<YYYYMMDD-HHMM>_assistant_eval/{config.json, results.jsonl, summary.json}.
Deterministic: no randomness (the utterance list is fixed), so no seed.

Usage (from api/, MongoDB up for the end-to-end part):
    ../.venv/bin/python eval_assistant.py [--no-e2e]
"""
import argparse
import json
import statistics
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import assistant as A

# (utterance, expected action). Written to sound like children (6-12) talking to the app, mostly
# Catalan, a few in Spanish, some vague. "clarify" = the app should ask again.
CASES = [
    # add_image
    ("Vull afegir una foto", "add_image"),
    ("Puc fer una foto del meu gegant?", "add_image"),
    ("Penja aquesta imatge", "add_image"),
    ("vull pujar una foto nova a la meva col·lecció", "add_image"),
    ("Quiero subir una foto", "add_image"),
    ("fes una foto", "add_image"),
    # show_data
    ("Ensenya'm les meves fotos", "show_data"),
    ("Quines vegueries he conquerit?", "show_data"),
    ("Vull veure les meves dades", "show_data"),
    ("quants punts tinc", "show_data"),
    ("On he estat fins ara?", "show_data"),
    ("Quiero ver mis fotos", "show_data"),
    ("mostra'm el meu progrés", "show_data"),
    # troubleshoot
    ("La càmera no funciona", "troubleshoot"),
    ("No se sent res", "troubleshoot"),
    ("no em reconeix el mapa", "troubleshoot"),
    ("l'aplicació va molt lenta", "troubleshoot"),
    ("tinc un problema", "troubleshoot"),
    ("No veig res a la pantalla, està tot negre", "troubleshoot"),
    ("el dit no funciona, no em detecta", "troubleshoot"),
    ("La cámara no va", "troubleshoot"),
    # ask
    ("Vull veure els castellers de color lila", "ask"),
    ("Explica'm una història d'una dona", "ask"),
    ("Quins gegants hi ha a Solsona?", "ask"),
    ("Explica'm una llegenda del Pirineu", "ask"),
    ("Què és un pilar de quatre?", "ask"),
    ("Hi ha dracs a Catalunya?", "ask"),
    ("Qui són els castellers de Valls?", "ask"),
    ("Explícame un cuento", "ask"),
    ("Vull saber coses del Camp de Tarragona", "ask"),
    ("com es diu el gegant més gran?", "ask"),
    ("una història de por", "ask"),
    # clarify (greetings, noise, off-topic)
    ("Hola", "clarify"),
    ("Bon dia!", "clarify"),
    ("eeeh", "clarify"),
    ("m'agraden els gats", "clarify"),
    ("adéu", "clarify"),
    ("gràcies", "clarify"),
]
# Written AFTER the first eval run and the agreement rule, and never used for tuning: report
# these separately as the honest number.
HELDOUT = [
    ("Afegeix la foto que acabo de fer", "add_image"),
    ("vull guardar una foto", "add_image"),
    ("Quantes fotos tinc?", "show_data"),
    ("Ensenya'm el meu mapa conquerit", "show_data"),
    ("no surt res a la pantalla", "troubleshoot"),
    ("no sento la veu", "troubleshoot"),
    ("Això no va bé, s'ha penjat", "troubleshoot"),
    ("Qui era la Xisqueta?", "ask"),
    ("Explica'm els castellers de Terrassa", "ask"),
    ("Vull una llegenda de bruixes", "ask"),
    ("quins castells fan a Tarragona?", "ask"),
    ("Hola, com estàs?", "clarify"),
    ("vull jugar a futbol", "clarify"),
    ("Mmm no ho sé", "clarify"),
]
E2E_ASK = ["Vull veure els castellers de color lila", "Explica'm una història d'una dona",
           "Quins gegants hi ha a la Catalunya Central?"]
VEGUERIES = ["Alt Pirineu i Aran", "Barcelona", "Camp de Tarragona", "Catalunya Central",
             "Comarques Gironines", "Penedès", "Ponent", "Terres de l'Ebre"]   # as in Mongo


def pct(xs, q):
    """q-th percentile (0..100) of a list, nearest-rank."""
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q / 100 * (len(xs) - 1))))] if xs else None


def main():
    """Run the evaluation and write the run folder."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-e2e", action="store_true", help="skip end-to-end calls (no Mongo needed)")
    args = ap.parse_args()
    if not A.has_key():
        raise SystemExit("needs AINA_API_KEY (or api/.env)")

    run = Path(__file__).resolve().parent / "runs" / f"{datetime.now().strftime('%Y%m%d-%H%M')}_assistant_eval"
    run.mkdir(parents=True, exist_ok=True)
    (run / "config.json").write_text(json.dumps({
        "base_url": A.BASE_URL, "min_conf": A.MIN_CONF, "min_conf_agree": A.MIN_CONF_AGREE, "min_conf_sub": A.MIN_CONF_SUB,
        "intents": A.INTENTS, "n_dev": len(CASES), "n_heldout": len(HELDOUT)}, ensure_ascii=False, indent=1))

    rows, lat, errors = [], [], 0
    for split, cases in (("dev", CASES), ("heldout", HELDOUT)):
        print(f"\n== {split} ==")
        for text, want in cases:
            try:
                d = A.decide_catdecide(text, VEGUERIES)
                got, lat_ms, conf, top = A.route(d), d.latency_ms, d.intent.confidence, d.intent.choice
            except Exception as e:
                errors += 1
                got, lat_ms, conf, top = f"ERROR {e!r}"[:120], None, None, None
            kw = A.route(A.decide_keywords(text, VEGUERIES))
            local = A.route_local(text)[0]    # fast path: the action decided with no model call
            if lat_ms is not None:
                lat.append(lat_ms)
            rows.append({"split": split, "text": text, "want": want, "catdecide": got, "top_intent": top,
                         "confidence": conf, "keywords": kw, "local": local, "latency_ms": lat_ms})
            mark = "ok " if got == want else "XX "
            print(f"{mark}{text[:45]:45} want={want:12} got={got:12} "
                  f"conf={conf if conf is None else round(conf, 2)} kw={kw}")

    def score(rs):
        """Accuracy, wrong actions (worse than asking again), over-clarify, confusions."""
        n = len(rs)
        return {
            "n": n,
            "catdecide_acc": round(sum(r["catdecide"] == r["want"] for r in rs) / n, 3),
            # top intent with no threshold at all, to see what the policy costs/saves
            "catdecide_acc_no_threshold": round(sum(
                (r["top_intent"] if r["top_intent"] != "other" else "clarify") == r["want"] for r in rs) / n, 3),
            "wrong_action": sum(r["catdecide"] not in (r["want"], "clarify") for r in rs),
            "over_clarify": sum(r["catdecide"] == "clarify" and r["want"] != "clarify" for r in rs),
            "keywords_acc": round(sum(r["keywords"] == r["want"] for r in rs) / n, 3),
            # Fast path (assistant.route_local): it may only answer when it is sure, so what
            # matters is that it is never WRONG; the ones it leaves alone cost a CatDecide call.
            "local_decided": sum(r["local"] is not None for r in rs),
            "local_right": sum(r["local"] == r["want"] for r in rs),
            "local_wrong": [r["text"] for r in rs if r["local"] not in (None, r["want"])],
            "confusions": dict(Counter(f"{r['want']}->{r['catdecide']}" for r in rs if r["catdecide"] != r["want"])),
        }

    summary = {"errors": errors,
               "dev": score([r for r in rows if r["split"] == "dev"]),
               "heldout": score([r for r in rows if r["split"] == "heldout"]),
               "decide_latency_ms": {"p50": round(pct(lat, 50)), "p95": round(pct(lat, 95)),
                                     "max": round(max(lat))} if lat else None}

    if not args.no_e2e:
        import main   # needs MongoDB
        e2e = {"ask": [], "speak": [], "listen": []}
        for q in E2E_ASK:
            t0 = time.perf_counter()
            out = main.run_assistant(q, None, None)
            e2e["ask"].append(1000 * (time.perf_counter() - t0))
            rows.append({"e2e": "ask", "text": q, "action": out["action"], "message": out["message"],
                         "sources": out["sources"], "degraded": out["degraded"]})
            print(f"\nASK {q}\n -> [{out['action']}] {out['message']}\n    sources: {[s['title'] for s in out['sources']]} {out['degraded'] or ''}")
        for q in E2E_ASK:
            t0 = time.perf_counter()
            wav = A.speak(q)
            e2e["speak"].append(1000 * (time.perf_counter() - t0))
            t0 = time.perf_counter()
            heard = A.transcribe(wav, "q.wav", "audio/wav")
            e2e["listen"].append(1000 * (time.perf_counter() - t0))
            rows.append({"e2e": "tts->stt", "text": q, "heard": heard})
            print(f"TTS->STT  {q!r} -> {heard!r}")
        summary["e2e_latency_ms"] = {k: {"p50": round(statistics.median(v)), "max": round(max(v))}
                                     for k, v in e2e.items() if v}

    with (run / "results.jsonl").open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    (run / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    print("\n" + json.dumps(summary, ensure_ascii=False, indent=1))
    print(f"\nrun folder: {run}")


if __name__ == "__main__":
    main()
