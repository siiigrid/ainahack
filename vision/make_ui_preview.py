"""
make_ui_preview.py — build a static picture of the child's screen, without a camera or a server.

The phone page (client/index.html) needs a camera, HTTPS and (for Enruc) the data API, so the
quickest way to look at a UI change is this: the script pulls the page's REAL stylesheet and its
real icon / mascot helpers (the `ICON`, `CAT_PATH` and `MASCOT` block), and renders eight mock
screens with them — the tutorial cards, the align step, a detected figurine, the question, and
the grown-ups panel. Nothing here is a second copy of the design: if the page changes, so does
the preview. What it does NOT prove is behaviour (tracking, audio, the server): for that, run
server.py and open the page on a phone (web/README.md).

    python3 vision/make_ui_preview.py                 # -> vision/ui_preview.html (git-ignored)
    python3 vision/make_ui_preview.py --inline        # one file, art embedded, for sharing
    python3 vision/make_ui_preview.py -o /tmp/x.html

Open the result in any browser (no server needed).
"""

import argparse
import base64
from pathlib import Path

HERE = Path(__file__).resolve().parent
PAGE = HERE / "client" / "index.html"
ASSETS = HERE / "assets"
MASCOT_FORMS = ["ruquet", "casteller", "gegant", "llibre"]

# The mock screens. Each is [caption, html], built in the browser from the page's own helpers
# (svg(), mascot(), catMap(), MASCOT), so every icon and colour comes from the real page.
SCENES = r'''
const FRAME = `<div id="frame"></div>`;
const esc = t => String(t).replace(/[&<>]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" })[c]);
const ribbon = (ico, text, warn) => `<div id="banner" class="${warn ? "warn" : ""}">${svg(ico)}<span>${esc(text)}</span></div>`;
const tool = (id, ico, extra = "") => `<button id="${id}" class="tool" style="${extra}">${svg(ico)}</button>`;
const bar = html => `<div id="bar">${html}</div>`;
const okBtn = (ico, label, cls = "") => `<button class="ok ${cls}">${svg(ico)}<span>${label}</span></button>`;
const secBtn = ico => `<button class="secondary">${svg(ico)}</button>`;
const needs = `<div id="enruc-needs">
  <div>${svg("book")}<i><b style="width:80%;background:#4caf50"></b></i></div>
  <div>${svg("dice")}<i><b style="width:55%;background:#4caf50"></b></i></div>
  <div class="want">${svg("picture")}<i><b style="width:12%;background:#e53935"></b></i></div></div>`;
const ruc = (act, cls) => `<div id="enruc" class="${cls}" data-act="${act}" style="display:block">
  <div id="enruc-xp">Ruc gegant · 180/500 XP<i><b style="width:36%"></b></i></div>${needs}
  <div id="enruc-body"><div id="enruc-art"><img id="enruc-img" style="display:block" src="${MASCOT.gegant}"></div>
  <span id="enruc-cue">${svg(act === "asking" ? "question" : "book")}</span></div></div>`;
const tutCard = (art, text, dot) => `${FRAME}<div id="tut" style="display:flex"><div id="tut-card">
   <div id="tut-scene">${art}</div>
   <p id="tut-text">${text}</p>
   <div id="tut-dots">${[0, 1, 2, 3, 4].map(i => `<i class="${i === dot ? "on" : ""}"></i>`).join("")}</div>
   <div id="tut-bar"><button id="tut-again">${svg("speaker")}</button>
     <button id="tut-next"><span>Següent</span>${svg("play")}</button>
     <button id="tut-skip">Salta</button></div></div></div>`;

const SCREENS = [
["1. Tutorial: qui és l'Enruc", `${FRAME}<div id="tut" style="display:flex"><div id="tut-card">
   <div id="tut-scene"></div>
   <img id="tut-ruc" class="mascot" src="${MASCOT.ruquet}">
   <p id="tut-text">Hola! Sóc l'Enruc, el teu ruc. Juguem amb el mapa de Catalunya!</p>
   <div id="tut-dots"><i class="on"></i><i></i><i></i><i></i><i></i></div>
   <div id="tut-bar"><button id="tut-again">${svg("speaker")}</button>
     <button id="tut-next"><span>Som-hi!</span>${svg("play")}</button>
     <button id="tut-skip">Salta</button></div></div></div>`],

["2. Tutorial: el mapa de la taula",
 tutCard(`<div class="phonebox">${svg("camera")}</div>${svg("arrow")}${catMap()}`,
         "Mira el mapa de la taula amb el mòbil i encaixa el mapa vermell a sobre.", 1)],

["3. Tutorial: les tres figures",
 tutCard(mascot("casteller") + mascot("gegant") + mascot("llibre"),
         "Posa una figura al mapa, al lloc que vulguis. Només una!", 2)],

["4. Tutorial: el botó verd",
 tutCard(`<div class="mockbtn">${svg("play")} Som-hi!</div>`,
         "Prem el botó verd i t'explicaré una història d'aquell lloc.", 3)],

["5. Encaixa el mapa", `${FRAME}<div class="cam"><div class="redmap"></div></div>
   ${ribbon("map", "Encaixa el mapa vermell amb el dibuix")}
   <button id="help" class="tool">?</button>${tool("mic", "mic")}
   ${bar(okBtn("check", "Encaixa!", "pulse") + secBtn("undo"))}`],

["6. Figura detectada i història", `${FRAME}<div class="cam"><div class="redmap on"></div><div class="base"></div></div>
   ${ribbon("book", "Escolta la història de l'Enruc!")}
   <div id="name">${mascot("gegant")}Gegant · Penedès<span id="sub">Alt Penedès</span></div>
   <button id="help" class="tool">?</button>${tool("mic", "mic")}${tool("photo", "camera", "display:flex")}
   ${ruc("telling", "content ph1")}
   <div id="enruc-left"><div id="enruc-bubble" style="display:block">${svg("speaker")} <b>Els gegants de Vilafranca</b> <small>(toca per aturar)</small><br>Cada festa major els gegants surten a ballar a la plaça i tothom pica de mans.</div></div>
   ${bar(okBtn("pawn", "Una altra figura"))}`],

["7. Pregunta i encert", `${FRAME}<div class="cam"><div class="redmap on"></div></div>
   ${ribbon("question", "Toca la resposta que creguis!")}
   <div id="name">${mascot("gegant")}Gegant · Penedès<span id="sub">Alt Penedès</span></div>
   <button id="help" class="tool">?</button>${tool("mic", "mic")}${tool("photo", "camera", "display:flex")}
   ${ruc("asking", "content ph1")}
   <div id="enruc-left"><div id="enruc-bubble" style="display:block">Ara una pregunta!<br><b>On ballen els gegants?</b></div>
   <div id="enruc-quiz" style="display:flex">
     <button data-choice="0"><span>A. A la platja</span></button>
     <button data-choice="1" class="right"><span>B. A la plaça</span></button>
     <button data-choice="2"><span>C. Al tren</span></button>
     <button data-choice="-1">${svg("question")}<span>No me'n recordo</span></button></div></div>
   ${bar(okBtn("play", "Som-hi!"))}`],

["8. Dues figures i panell d'adults", `${FRAME}<div class="cam"><div class="redmap on"></div></div>
   ${ribbon("pawn", "Posa una figura al mapa!")}
   <button id="help" class="tool" style="background:var(--sun)">?</button>${tool("mic", "mic")}${tool("photo", "camera", "display:flex")}
   <div id="multi" style="display:flex">${svg("warn", "big")}<span>Posa només una figura al mapa</span></div>
   <div id="grown" style="display:block;top:420px"><h4>${svg("gear")} Per a adults</h4>
     <button>${svg("pawn")}<span>Detecció: figures (base de color)</span></button>
     <button>${svg("target")}<span>Capes de proves: no</span></button>
     <button>${svg("map")}<span>Torna a encaixar el mapa</span></button>
     <button>${svg("book")}<span>Torna a explicar el joc al nen</span></button>
     <button>${svg("close")}<span>Tanca</span></button></div>
   ${bar(okBtn("play", "Som-hi!") + secBtn("map"))}`],
];
document.getElementById("wrap").innerHTML = SCREENS.map(([t, html]) =>
  `<figure class="ph"><figcaption>${t}</figcaption><div class="screen">${html}</div></figure>`).join("");
'''

# Preview chrome: a phone frame per screen and a fake camera behind it. Not part of the app.
CHROME = """
  html, body { height: auto; overflow: auto; background: #efe7d7; color: #2b2118; touch-action: auto; }
  body { padding: 18px; font-family: var(--kidfont); }
  h1 { font-size: 22px; margin: 0 0 4px; }
  p.note { margin: 0 0 16px; font-size: 14px; opacity: .75; }
  #wrap { display: flex; flex-wrap: wrap; gap: 22px; }
  .ph { margin: 0; }
  .ph figcaption { font-weight: 700; margin-bottom: 6px; font-size: 15px; }
  .screen { position: relative; width: 390px; height: 780px; overflow: hidden;
            border: 10px solid #2b2118; border-radius: 34px; background: #e5d9bd; }
  /* The page sizes its frame from the viewport (vw / dvh); inside a mock phone it has to size
     itself from the phone instead, so the four tokens that read the viewport are overridden. */
  .screen { --appw: 390px; --ax: 0px; --vh: 780px; --ruc: 180px; }
  .cam { position: absolute; left: var(--L); top: var(--top); border-radius: 20px;
         width: calc(var(--appw) - var(--pad) * 2); height: calc(var(--vh) - var(--top) - var(--bot));
         background: radial-gradient(120% 90% at 50% 40%, #6b6256, #2b2a26); }
  .redmap { position: absolute; left: 14%; top: 26%; width: 72%; height: 38%;
            border: 4px solid #e53935; border-radius: 24% 10% 30% 14%; opacity: .75; }
  .redmap.on { border-color: #ffeb3b; }
  .base { position: absolute; left: 54%; top: 46%; width: 54px; height: 54px;
          border-radius: 50%; border: 5px solid #ff3cc8; }
  .screen #tut { position: absolute; }
  .screen #tut-ruc { display: block; }
"""


def build(inline: bool) -> str:
    """The preview page: the real stylesheet + the real picture helpers + the mock screens."""
    src = PAGE.read_text(encoding="utf-8")
    # The page positions everything with `fixed`; inside a phone frame it has to be `absolute`.
    style = src[src.index("<style>"):src.index("</style>") + 8].replace("position: fixed", "position: absolute")
    pics = src[src.index("const ICON = {"):src.index("// Small geometry helpers")]
    for form in MASCOT_FORMS:                      # "/assets/x.png" is served by server.py only
        png = ASSETS / f"enruc_{form}.png"
        if inline:
            url = "data:image/png;base64," + base64.b64encode(png.read_bytes()).decode()
        else:
            url = f"assets/enruc_{form}.png"       # relative to vision/, so file:// works
        pics = pics.replace(f'"/assets/enruc_{form}.png"', f'"{url}"')
    return f"""<!DOCTYPE html><html lang="ca"><head><meta charset="utf-8">
<title>Enruca't - previsualitzacio de la pantalla del nen</title>
<link href="https://fonts.googleapis.com/css2?family=Fredoka:wght@400;500;600;700&display=swap" rel="stylesheet">
{style}
<style>{CHROME}</style></head><body>
<h1>Enruca't - la pantalla del nen (USERXP.md §15)</h1>
<p class="note">CSS, icones i mascota reals de vision/client/index.html.
La camera i el mapa vermell son simulats: el joc de debo es prova amb server.py i un mobil.</p>
<div id="wrap"></div>
<script>
{pics}
{SCENES}
</script></body></html>"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-o", "--out", default=str(HERE / "ui_preview.html"), help="where to write the page")
    ap.add_argument("--inline", action="store_true", help="embed the mascot art (one shareable file)")
    args = ap.parse_args()
    out = Path(args.out)
    out.write_text(build(args.inline), encoding="utf-8")
    print(f"{out}  ({out.stat().st_size // 1024} kB)  — open it in a browser")


if __name__ == "__main__":
    main()
