"""
make_ui_preview.py — build a static picture of the child's screen, without a camera or a server.

The phone page (client/index.html) needs a camera, HTTPS and (for Enruc) the data API, so the
quickest way to look at a UI change is this: the script pulls the page's REAL stylesheet and its
real icon / mascot helpers (the `ICON`, `CAT_PATH` and `MASCOT` block), and renders the mock
screens with them — the tutorial cards, Home ("Qui juga?" and Enruc), the align step, a detected
figurine, the story, the question, a finished round and the grown-ups panel. Nothing here is a second copy of the design: if the page changes, so does
the preview. What it does NOT prove is behaviour (tracking, audio, the server): for that, run
server.py and open the page on a phone (web/README.md).

    python3 vision/make_ui_preview.py                 # -> vision/ui_preview.html (git-ignored)
    python3 vision/make_ui_preview.py --inline        # one file, art embedded, for sharing
    python3 vision/make_ui_preview.py -o /tmp/x.html

Open the result in any browser (no server needed).
"""

import argparse
import base64
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
PAGE = HERE / "client" / "index.html"
ASSETS = HERE / "assets"
MASCOT_FORMS = ["ruquet", "casteller", "gegant", "llibre", "gegant_savi"]

# The mock screens. Each is [caption, html], built in the browser from the page's own helpers
# (svg(), mascot(), catMap(), MASCOT), so every icon and colour comes from the real page.
SCENES = r'''
const FRAME = `<div id="frame"></div>`;
const esc = t => String(t).replace(/[&<>]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" })[c]);
const ribbon = (ico, text, warn) => `<div id="banner" class="${warn ? "warn" : ""}">${svg(ico)}<span>${esc(text)}</span></div>`;
const tool = (id, ico, extra = "") => `<button id="${id}" class="tool" style="${extra}">${svg(ico)}</button>`;
const bar = html => `<div id="bar">${html}</div>`;
const okBtn = (ico, label, cls = "") => `<button class="ok ${cls}">${svg(ico)}<span>${label}</span></button>`;
const secBtn = (ico, label = "") => `<button class="secondary">${svg(ico)}${label ? `<span>${label}</span>` : ""}</button>`;
const casa = secBtn("home", "Casa");
// Enruc while playing: the donkey and his activity cue only (needs and XP are on Home now).
const ruc = (act, cls) => `<div id="enruc" class="${cls}" data-act="${act}" style="display:block">
  <div id="enruc-body"><div id="enruc-art"><img id="enruc-img" style="display:block" src="${MASCOT.gegant}"></div>
  <span id="enruc-cue">${svg(act === "asking" ? "question" : "book")}</span></div></div>`;
// Home, as homeRender() fills it: his form, greeting, level, the three needs with words.
const needs = `<div id="home-needs">
  <div class="historia">${svg("bookSolid")}<span>Història</span><i><b style="width:70%"></b></i></div>
  <div class="joc">${svg("dieSolid")}<span>Pregunta</span><i><b style="width:45%"></b></i></div>
  <div class="foto want">${svg("photoSolid")}<span>Foto</span><i><b style="width:12%"></b></i></div></div>`;
const home = extra => `${FRAME}<div id="home"><div id="home-me">
   <img id="home-ruc" src="${MASCOT.gegant}">
   <p id="home-say">Hola Laia! Ja tenim 3 territoris. M'ensenyes una foto?</p>
   <div id="home-level"><span>Ruc gegant · 180/500 XP</span><i><b style="width:36%"></b></i></div>
   ${needs}
   <button id="home-play">${svg("book")}<span>Històries</span></button>
   <button id="home-trips">${svg("map")}<span>Viatges</span></button>
   <button id="help">${svg("question")}<span>Com es juga</span></button>
   <button id="home-switch">No ets Laia? Canvia</button></div></div>${extra}`;
// The story screen (#tale), as taleOpen()/taleStory() fill it; the bar stays on top of it.
const photos = `<div id="tale-photos">
  <figure><img src="${MASCOT.gegant}" style="background:#d9cdb0"><figcaption>Els gegants de Manresa<small>Arxiu Comarcal del Bages</small></figcaption></figure>
  <figure class="family"><img src="${MASCOT.ruquet}" style="background:#d9cdb0"><figcaption>La teva foto<small>Penedès</small></figcaption></figure></div>`;
const tale = (body, barHtml) => `${FRAME}<div id="tale">
  <div id="tale-head">${figura("gegant")}<span>Gegant · Penedès<small>Alt Penedès</small></span></div>
  <div id="tale-scroll">${body}</div></div>${bar(barHtml)}`;
// The travel map (#trips): the real drawing + regions (viatges_regions.json); stages made up
// so the four states show: 0 locked, 1 explored, 2 some photos, 3 conquered.
const STAGES = { "Alt Pirineu i Aran": 0, "Barcelona": 3, "Camp de Tarragona": 2, "Catalunya Central": 1,
  "Comarques Gironines": 0, "Ponent": 3, "Penedès": 2, "Terres de l'Ebre": 0 };
const VEG_C = { "Alt Pirineu i Aran": "#7cc4ff", "Barcelona": "#ff8fb0", "Camp de Tarragona": "#ffae5c",
  "Catalunya Central": "#6fdc8c", "Comarques Gironines": "#b58cff", "Ponent": "#ffd84d",
  "Penedès": "#ff7a66", "Terres de l'Ebre": "#5fd8cc" };
function tripMap(sel) {
  const [w, h] = TRIP_REGIONS.size;
  const icon = n => `<svg class="bico" x="-19" y="-19" width="38" height="38" viewBox="0 0 24 24">${ICON[n]}</svg>`;
  let s = `<svg id="trips-svg" viewBox="0 0 ${w} ${h}"><image href="${TRIP_ART}" width="${w}" height="${h}"/>`;
  for (const r of TRIP_REGIONS.regions)
    s += `<path class="reg s${STAGES[r.name]}${r.name === sel ? " sel" : ""}" style="--c:${VEG_C[r.name]}" d="${r.path}"/>`;
  for (const r of TRIP_REGIONS.regions) {
    const [x, y] = r.center, st = STAGES[r.name];
    s += st === 0 ? `<g class="badge" transform="translate(${x} ${y})"><circle r="30"/>${icon("lock")}</g>`
       : st === 3 ? `<g class="badge gold" transform="translate(${x} ${y})"><circle r="32"/>${icon("medal")}</g>`
       : `<g class="badge" transform="translate(${x} ${y})"><circle r="32"/><text>${st === 2 ? 1 : 0}/3</text></g>`;
  }
  return s + "</svg>";
}
const trips = (say, body) => `${FRAME}<div id="trips">
  <div id="trips-scroll"><div id="trips-ruc-row"><img id="trips-ruc" src="${MASCOT.ruquet}"><p id="trips-say">${say}</p></div>
  ${body}</div></div>${bar(casa)}`;
const mission = (name, done) => `<button class="${done ? "done" : ""}"><img class="thumb figura" src="${FIGURA.llibre}">
  <span><b>${name}</b><small>Catalunya Central</small></span>${done ? svg("check", "tick") : ""}</button>`;
const KIDS = ["Laia Vilaseca", "Jordi Puigdomènech", "Marta Ferrer i Soler", "Pau Casals Vidal",
              "Núria Bosch Serra", "Arnau Roca Pujol", "Oriol Camps Riera", "Aina Garriga"];
const tutCard = (art, text, dot) => `${FRAME}<div id="tut" style="display:flex"><div id="tut-card">
   <div id="tut-scene">${art}</div>
   <p id="tut-text">${text}</p>
   <div id="tut-dots">${[0, 1, 2, 3, 4, 5, 6].map(i => `<i class="${i === dot ? "on" : ""}"></i>`).join("")}</div>
   <div id="tut-bar"><button id="tut-again">${svg("speaker")}</button>
     <button id="tut-next"><span>Següent</span>${svg("play")}</button>
     <button id="tut-skip">Salta</button></div></div></div>`;

const SCREENS = [
["0. Portada (toca on vulguis)", `${FRAME}<div id="cover">
   <h1 id="cover-title">Enruca't</h1>
   <p id="cover-sub">Descobreix Catalunya amb el teu ruc: històries, preguntes i viatges</p>
   <img id="cover-ruc" src="${MASCOT.ruquet}">
   <p id="cover-tap">Toca la pantalla per començar</p></div>`],
["1. Tutorial: qui és l'Enruc", `${FRAME}<div id="tut" style="display:flex"><div id="tut-card">
   <div id="tut-scene"></div>
   <img id="tut-ruc" class="mascot" src="${MASCOT.ruquet}">
   <p id="tut-text">Hola! Sóc l'Enruc, el teu ruc. Juguem amb el mapa de Catalunya!</p>
   <div id="tut-dots"><i class="on"></i><i></i><i></i><i></i><i></i><i></i><i></i></div>
   <div id="tut-bar"><button id="tut-again">${svg("speaker")}</button>
     <button id="tut-next"><span>Som-hi!</span>${svg("play")}</button>
     <button id="tut-skip">Salta</button></div></div></div>`],

["2. Tutorial: el mapa de la taula",
 tutCard(`<div class="phonebox">${svg("camera")}</div>${svg("arrow")}${catMap()}`,
         "Mira el mapa de la taula amb el mòbil i encaixa el mapa vermell a sobre.", 1)],

["3. Tutorial: les tres figures",
 tutCard(figura("casteller") + figura("gegant") + figura("llibre"),
         "Posa una figura al mapa, al lloc que vulguis. Només una!", 2)],

["4. Tutorial: el botó verd",
 tutCard(`<div class="mockbtn">${svg("play")} Som-hi!</div>`,
         "Prem el botó verd i t'explicaré una història d'aquell lloc.", 3)],

["4b. Tutorial: la pregunta",
 tutCard(`<div class="mockcards"><span>A. …</span><span>B. …</span><span>C. …</span></div>`,
         "Al final et faré una pregunta sobre la història. Escolta-la bé!", 4)],

["4c. Tutorial: conquerir de viatge",
 tutCard(`${catMap()}${svg("arrow")}<div class="phonebox">${svg("camera")}</div>${svg("medal", "tutmedal")}`,
         "Per acabar de conquerir una vegueria, visita-la i puja a Viatges fotos dels seus llocs més emblemàtics!", 5)],

["4d. Tutorial: créixer amb l'Enruc",
 tutCard(`${mascot("ruquet", "tutgrow")}${svg("arrow")}${mascot("gegant", "tutgrow")}${svg("arrow")}${mascot("gegant_savi", "tutgrow")}`,
         "Si jugues, aprens i visites llocs, jo creixeré amb tu. Fins on arribarem?", 6)],

["5. Inici: qui juga?", `${FRAME}<div id="home"><div id="home-pick">
   <img class="mascot" src="${MASCOT.ruquet}" width="120" height="120"><h1>Qui juga?</h1>
   <div id="home-kids">${KIDS.map(n => { const [f, ...r] = n.split(" ");
     return `<button>${mascot("ruquet")}<span>${f}<small>${r.join(" ")}</small></span></button>`; }).join("")}</div>
   </div></div>`],

["6. Inici: Històries o Viatges", home("")],

["7. Encaixa el mapa (pas de l'adult)", `${FRAME}<div class="cam"><div class="redmap"></div></div>
   ${ribbon("map", "Encaixa el mapa vermell amb el dibuix")}
   ${bar(casa + okBtn("check", "Encaixa!", "pulse") + secBtn("undo", "De nou"))}`],

["8. Figura detectada", `${FRAME}<div class="cam"><div class="redmap on"></div><div class="base"></div></div>
   ${ribbon("sparkle", "Ja ho tens! Prem el botó verd")}
   <div id="name">${figura("gegant")}Gegant · Penedès<span id="sub">Alt Penedès</span></div>
   ${ruc("announcing", "content ph1")}
   <div id="enruc-left"><div id="enruc-bubble" style="display:block">Has posat el Gegant al Penedès! T'explico una història!</div></div>
   ${bar(casa + okBtn("play", "Som-hi!", "pulse") + secBtn("map", "Mapa"))}`],

["9. Història (sense càmera)", tale(`
   <div id="tale-ruc-row"><img id="tale-ruc" src="${MASCOT.ruquet}"><p id="tale-say">Has posat el Gegant al Penedès! T'explico una història!</p></div>
   <div id="tale-story"><h2 id="tale-title">${svg("speaker")}<span>Els gegants de Vilafranca</span></h2>
     <p id="tale-text">Cada festa major els gegants surten a ballar a la plaça i tothom pica de mans.</p>
     <div id="tale-ctrl"><button>${svg("pause")}<span>Pausa</span></button><button>${svg("undo")}<span>Repeteix</span></button></div></div>`,
   okBtn("pawn", "Una altra figura"))],

["10. Estàs preparat?", tale(`
   <div id="tale-ruc-row"><img id="tale-ruc" src="${MASCOT.ruquet}"><p id="tale-say">Estàs preparat per a la pregunta?</p></div>
   <div id="tale-ready"><p>Estàs preparat per a la pregunta?</p><button id="tale-go">${svg("play")}<span>Som-hi!</span></button></div>`,
   casa + okBtn("pawn", "Una altra figura"))],

["11. Encert, i ara les fotos", tale(`
   <div id="tale-ruc-row"><img id="tale-ruc" src="${MASCOT.ruquet}"><p id="tale-say">Iii-haaa! Molt bé!<br>Ara et mostro unes fotos d'aquest lloc. Quan hi vagis, recorda't de penjar les teves!</p></div>
   <p id="tale-q">${svg("question")} On ballen els gegants?</p>
   <div id="enruc-quiz" style="display:flex">
     <button data-choice="0"><span>A. A la platja</span></button>
     <button data-choice="1" class="right"><span>B. A la plaça</span></button>
     <button data-choice="2"><span>C. Al tren</span></button>
     <button data-choice="-1">${svg("question")}<span>No me'n recordo</span></button></div>
   ${photos}`,
   casa + okBtn("pawn", "Una altra figura", "pulse"))],

["11b. Primer error: torna-ho a intentar", tale(`
   <div id="tale-ruc-row"><img id="tale-ruc" src="${MASCOT.ruquet}"><p id="tale-say">Uix, aquesta no és! Torna-ho a intentar!</p></div>
   <p id="tale-q">${svg("question")} On ballen els gegants?</p>
   <div id="enruc-quiz" style="display:flex">
     <button data-choice="0" class="wrong" disabled><span>A. A la platja</span></button>
     <button data-choice="1"><span>B. A la plaça</span></button>
     <button data-choice="2"><span>C. Al tren</span></button>
     <button data-choice="-1">${svg("question")}<span>No me'n recordo</span></button></div>`,
   casa + okBtn("pawn", "Una altra figura"))],

["12. Dues figures", `${FRAME}<div class="cam"><div class="redmap on"></div></div>
   ${ribbon("pawn", "Posa una figura al mapa!")}
   <div id="multi" style="display:flex">${svg("warn", "big")}<span>Posa només una figura al mapa</span></div>
   ${bar(casa + okBtn("play", "Som-hi!") + secBtn("map", "Mapa"))}`],

["13. Panell d'adults (prem i aguanta Com es juga)", home(`
   <div id="grown" style="display:block;top:140px"><h4>${svg("gear")} Per a adults</h4>
     <button>${svg("pawn")}<span>Detecció: figures (base de color)</span></button>
     <button>${svg("target")}<span>Capes de proves: no</span></button>
     <button>${svg("map")}<span>Torna a encaixar el mapa</span></button>
     <button>${svg("target")}<span>Calibratge per punts</span></button>
     <button>${svg("book")}<span>Torna a explicar el joc al nen</span></button>
     <button>${svg("close")}<span>Tanca</span></button></div>`)],

["14. Viatges: el mapa (4 estats)", trips("Catalunya Central! Tria un lloc i t'explico la seva història.",
   tripMap("Catalunya Central") + `<div id="trip-sheet"><h2>${svg("map")}<span>Catalunya Central</span></h2>
   <div id="trip-stats"><span>${svg("book")} 2 històries</span><span>${svg("question")} 1 encert</span><span>${svg("camera")} 0/3 fotos</span></div>
   <div id="trip-missions">${mission("Montserrat")}${mission("La Plaça Major de Vic")}${mission("La plaça de la Patum")}</div></div>`)],

["15. Missió: preparat per pujar la foto?", `${FRAME}<div id="tale">
  <div id="tale-head">${figura("llibre")}<span>Montserrat<small>Monistrol de Montserrat · Catalunya Central</small></span></div>
  <div id="tale-scroll">
   <div id="tale-ruc-row"><img id="tale-ruc" src="${MASCOT.ruquet}"><p id="tale-say">Preparat per pujar la foto? Fes una foto de les roques punxegudes de la muntanya.</p></div>
   <div id="tale-story"><h2 id="tale-title">${svg("speaker")}<span>Montserrat</span></h2>
     <p id="tale-text">Montserrat vol dir muntanya serrada: les seves roques semblen les dents d'una serra!</p></div>
   <div id="tale-ready"><p id="tale-ready-q">Preparat per pujar la foto?</p><p id="tale-hint">Fes una foto de les roques punxegudes de la muntanya.</p>
     <button id="tale-go">${svg("camera")}<span>Puja la foto</span></button></div></div></div>
  ${bar(casa + okBtn("map", "Viatges"))}`],
["15b. Comprovant la foto", `${FRAME}<div id="tale">
  <div id="tale-head">${figura("llibre")}<span>La Sagrada Família<small>Barcelona · Barcelona</small></span></div>
  <div id="tale-scroll">
   <div id="tale-ruc-row"><img id="tale-ruc" src="${MASCOT.ruquet}"><p id="tale-say">Mmm... deixa'm mirar-la bé, que vull estar segur!</p></div>
  </div>
  <div id="checking"><div id="checking-card"><img id="checking-img" src="${MASCOT.gegant}" style="background:#d9cdb0;object-fit:contain">
    <div class="dots"><i></i><i></i><i></i><i></i><i></i><i></i><i></i><i></i></div><p>Comprovant la foto...</p></div></div>
  </div>
  ${bar(casa + okBtn("map", "Viatges"))}`],

["17b. Esborra la foto: segur?", `${FRAME}<div id="tale">
  <div id="tale-head">${figura("llibre")}<span>Teatre-Museu Dalí<small>Figueres · Girona</small></span></div>
  <div id="tale-scroll">
   <div id="tale-ruc-row"><img id="tale-ruc" src="${MASCOT.ruquet}"><p id="tale-say"></p></div>
   <div id="tale-photos"><figure class="family"><img src="${MASCOT.gegant}" style="background:#d9cdb0"><figcaption>La teva foto<small>Teatre-Museu Dalí</small></figcaption></figure>
     <div class="tale-photo-btns"><span class="sure">Segur que l'esborrem?</span><button class="tale-redo del yes">${svg("trash")}<span>Sí</span></button>
       <button class="tale-redo"><span>No</span></button></div></div>
  </div></div>
  ${bar(casa + okBtn("map", "Viatges"))}`],

["16. Missió: no és aquest lloc", `${FRAME}<div id="tale">
  <div id="tale-head">${figura("llibre")}<span>La Sagrada Família<small>Barcelona · Barcelona</small></span></div>
  <div id="tale-scroll">
   <div id="tale-ruc-row"><img id="tale-ruc" src="${MASCOT.ruquet}"><p id="tale-say">Mmm... en aquesta foto hi veig una platja amb sorra. No hi trobo la Sagrada Família. Ho tornem a provar?</p></div>
   <div id="tale-ready"><p id="tale-ready-q">Preparat per pujar la foto?</p><p id="tale-hint">Fes una foto de les torres de la Sagrada Família.</p>
     <button id="tale-go">${svg("camera")}<span>Torna-ho a provar</span></button></div>
   <div id="tale-photos"><figure class="nomatch"><img src="${MASCOT.ruquet}" style="background:#9fd3e6"><figcaption>No és aquest lloc?<small>La Sagrada Família</small></figcaption></figure></div>
  </div></div>
  ${bar(casa + okBtn("map", "Viatges"))}`],

["17. Missió feta: canvia la foto si vols", `${FRAME}<div id="tale">
  <div id="tale-head">${figura("llibre")}<span>La Sagrada Família<small>Barcelona · Barcelona</small></span></div>
  <div id="tale-scroll">
   <div id="tale-ruc-row"><img id="tale-ruc" src="${MASCOT.ruquet}"><p id="tale-say">Sí, és la Sagrada Família! Iii-haaa! Quina foto de la Sagrada Família! Ja en portem 2 de 3 a Barcelona.</p></div>
   <div id="tale-photos"><figure class="family"><img src="${MASCOT.gegant}" style="background:#d9cdb0"><figcaption>La teva foto<small>La Sagrada Família</small></figcaption></figure>
     <div class="tale-photo-btns"><button class="tale-redo">${svg("camera")}<span>Canvia la foto</span></button>
       <button class="tale-redo del">${svg("trash")}<span>Esborra</span></button></div></div>
  </div></div>
  ${bar(casa + okBtn("map", "Viatges", "pulse"))}`],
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
  .screen { --appw: 370px; --ax: 0px; --vh: 760px; --ruc: 170px; }   /* the inside of the 10 px border */
  /* --L / --R are computed on :root from the laptop's viewport (a custom property is resolved
     where it is declared), which pushed every camera screen ~600 px out of its phone: declare
     them again here so they use the phone's --ax. */
  .screen { --L: calc(var(--ax) + var(--pad)); --R: calc(var(--ax) + var(--pad)); }
  .cam { position: absolute; left: var(--L); top: var(--top); border-radius: 20px;
         width: calc(var(--appw) - var(--pad) * 2); height: calc(var(--vh) - var(--top) - var(--bot));
         background: radial-gradient(120% 90% at 50% 40%, #6b6256, #2b2a26); }
  .redmap { position: absolute; left: 14%; top: 26%; width: 72%; height: 38%;
            border: 4px solid #e53935; border-radius: 24% 10% 30% 14%; opacity: .75; }
  .redmap.on { border-color: #ffeb3b; }
  .base { position: absolute; left: 54%; top: 46%; width: 54px; height: 54px;
          border-radius: 50%; border: 5px solid #ff3cc8; }
  .screen #tut, .screen #tale, .screen #trips, .screen #cover { position: absolute; }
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
    for slug in ("casteller", "gegant", "llibre"):  # the figurines' own drawings (FIGURA)
        png = ASSETS / f"figura_{slug}.png"
        if png.exists():
            url = ("data:image/png;base64," + base64.b64encode(png.read_bytes()).decode()) if inline \
                  else f"assets/figura_{slug}.png"
            pics = pics.replace(f'"/assets/figura_{slug}.png"', f'"{url}"')
    # The travel map: its regions (art px) and the drawing with the borders.
    regions = (ASSETS / "viatges_regions.json").read_text(encoding="utf-8")
    art = ASSETS / "viatges_map.webp"
    art_url = ("data:image/webp;base64," + base64.b64encode(art.read_bytes()).decode()) if inline \
        else "assets/viatges_map.webp"
    pics += f"\nconst TRIP_REGIONS = {regions};\nconst TRIP_ART = {json.dumps(art_url)};\n"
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
