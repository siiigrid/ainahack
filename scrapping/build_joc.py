#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Genera el joc: data/cultura/joc/index.html (tot en catala, dades incrustades)."""
import json, os, random, re
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT  = os.path.join(ROOT, "data", "cultura")
JOC  = os.path.join(OUT, "joc")
os.makedirs(JOC, exist_ok=True)
random.seed(11)
MAX = 35
TEMES = ["gegants", "castellers", "folklore"]

idx = json.load(open(os.path.join(OUT, "index.json"), encoding="utf-8"))
dades = {"vegueries": {}, "temes": idx["temes"]}
for vg, info in idx["vegueries"].items():
    d = {"slug": info["slug"], "comarques": info["comarques"], "temes": {}}
    for tema in TEMES:
        p = os.path.join(OUT, info["slug"], tema, "curiositats.json")
        if not os.path.exists(p): continue
        cur = json.load(open(p, encoding="utf-8"))["curiositats"]
        fotos = [c for c in cur if c["tipus"] == "fotografia"]
        expl  = [c for c in cur if c["tipus"] == "explicacio"]
        tria = (expl[:MAX//2] + fotos[:MAX - len(expl[:MAX//2])])
        random.shuffle(tria)
        d["temes"][tema] = [{"t": c["text"], "n": c["titol"], "f": c["font"],
                             "u": c["url"], "i": c["imatge"], "l": c["lloc"],
                             "a": c["any"], "k": c["tipus"]} for c in tria]
    hist = {}
    for tema in TEMES:
        q = os.path.join(OUT, info["slug"], "histories", f"{tema}.json")
        qq = os.path.join(OUT, info["slug"], "histories", "histories.json")
        h = None
        if os.path.exists(q):
            h = json.load(open(q, encoding="utf-8"))
        elif os.path.exists(qq):
            h = next((x for x in json.load(open(qq, encoding="utf-8"))["histories"]
                      if x["tema"] == tema), None)
        if h and (h.get("text") or "").strip():
            hist[tema] = {"titol": h["titol"], "text": h["text"],
                          "model": h.get("model", "alia-40b"),
                          "ok": bool(h.get("verificacio", {}).get("ok")),
                          "fets": [{"t": f["text"][:220], "l": f.get("lloc") or "",
                                    "a": f.get("any"), "u": f.get("url"),
                                    "f": f.get("font")}
                                   for f in (h.get("fets_usats") or [])[:6]]}
    d["histories"] = hist
    dades["vegueries"][vg] = d

dades["intros"] = {vg: json.load(open(os.path.join(OUT, i["slug"], "vegueria.json"),
                   encoding="utf-8"))["introduccio"] for vg, i in idx["vegueries"].items()}

HTML = """<!DOCTYPE html>
<html lang="ca">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>El Diari Viatger de Catalunya</title>
<style>
*{box-sizing:border-box}
body{margin:0;font-family:"Trebuchet MS",Verdana,sans-serif;background:#fff8e7;
 color:#2d2416;background-image:radial-gradient(#ffe2a8 1.5px,transparent 1.5px);
 background-size:26px 26px}
header{text-align:center;padding:26px 16px 6px}
h1{margin:0;font-size:clamp(26px,5vw,44px);color:#c0392b;letter-spacing:-.5px}
h1 span{display:inline-block;animation:sal 2.4s ease-in-out infinite}
@keyframes sal{0%,100%{transform:translateY(0)}50%{transform:translateY(-8px)}}
.sub{font-size:17px;color:#6b5a3e;margin:8px auto 0;max-width:620px}
main{max-width:860px;margin:0 auto;padding:10px 16px 60px}
.pas{background:#fff;border:3px solid #2d2416;border-radius:18px;padding:16px 18px;
 margin:16px 0;box-shadow:6px 6px 0 #2d2416}
.pas h2{margin:0 0 12px;font-size:20px}
.pas h2 b{background:#ffd34d;padding:2px 10px;border-radius:999px;margin-right:8px}
.opcions{display:flex;flex-wrap:wrap;gap:10px}
button{font-family:inherit;cursor:pointer}
.op{font-size:16px;padding:11px 15px;border:3px solid #2d2416;border-radius:14px;
 background:#fff;font-weight:bold;transition:.12s}
.op:hover{transform:translate(-2px,-2px);box-shadow:3px 3px 0 #2d2416}
.op.triat{background:#7fc8a9;color:#17331f}
.op.tema{font-size:17px}
#jugar{display:block;width:100%;margin-top:6px;font-size:24px;padding:18px;
 border:4px solid #2d2416;border-radius:20px;background:#ff8c42;color:#fff;
 font-weight:bold;text-shadow:1px 1px 0 #b3521a}
#jugar:hover{background:#ff7a26}
#jugar:disabled{background:#ddd5c4;color:#8d8475;cursor:not-allowed;text-shadow:none}
#historia{display:none;background:#fffdf5;border:3px solid #2d2416;
 border-radius:18px;overflow:hidden;box-shadow:6px 6px 0 #2d2416;margin-top:18px;
 animation:ent .35s ease}
#hTitol{margin:0 0 10px;font-size:23px;color:#c0392b}
#hText p{font-size:18px;line-height:1.6;margin:0 0 12px}
#hFets{margin-top:10px;font-size:14px;color:#6b5a3e}
#hFets summary{cursor:pointer;font-weight:bold}
#hFets ul{padding-left:18px}
#hFets li{margin:6px 0}
#hNota{font-size:13px;color:#8d8475;margin-top:10px}
#carta{display:none;background:#fff;border:3px solid #2d2416;border-radius:18px;
 overflow:hidden;box-shadow:6px 6px 0 #2d2416;margin-top:18px;
 animation:ent .35s ease}
@keyframes ent{from{opacity:0;transform:translateY(14px) rotate(-1deg)}to{opacity:1}}
.cap{background:#2d2416;color:#ffd34d;padding:10px 16px;font-weight:bold;
 display:flex;justify-content:space-between;gap:10px;font-size:15px}
.cap i{font-style:normal;color:#fff8e7;font-weight:normal}
#foto{width:100%;max-height:360px;object-fit:cover;display:none;
 border-bottom:3px solid #2d2416;background:#f0e6d0}
.cos{padding:18px}
#text{font-size:20px;line-height:1.5;margin:0 0 12px}
#text b{background:#ffe9a8}
#meta{font-size:15px;color:#6b5a3e;margin:0 0 14px}
#font{font-size:13px;color:#8d8475}
#font a{color:#8d8475}
.accions{display:flex;flex-wrap:wrap;gap:10px;margin-top:14px}
.ac{font-size:17px;padding:12px 18px;border:3px solid #2d2416;border-radius:14px;
 background:#ffd34d;font-weight:bold}
.ac.sec{background:#fff}
.ac:hover{transform:translate(-2px,-2px);box-shadow:3px 3px 0 #2d2416}
#marcador{text-align:center;font-size:17px;margin:18px 0 0;color:#6b5a3e}
#segells{display:flex;flex-wrap:wrap;gap:8px;justify-content:center;margin-top:10px}
.segell{font-size:13px;border:2px dashed #c0392b;color:#c0392b;border-radius:10px;
 padding:4px 9px;background:#fff;transform:rotate(-2deg)}
footer{text-align:center;font-size:13px;color:#8d8475;padding:0 16px 30px}
</style>
</head>
<body>
<header>
  <h1><span>🧭</span> El Diari Viatger de Catalunya</h1>
  <p class="sub">Tria un racó del país i una tradició. Cada vegada que premis el
  botó descobriràs una cosa nova: una foto antiga, una bèstia de festa o una
  història que t'explicaran els avis.</p>
</header>
<main>
  <section class="pas">
    <h2><b>1</b>On vas de viatge?</h2>
    <div class="opcions" id="veg"></div>
    <p class="sub" id="introVeg" style="text-align:left;margin-top:12px"></p>
  </section>
  <section class="pas">
    <h2><b>2</b>Què vols descobrir?</h2>
    <div class="opcions" id="tem"></div>
  </section>
  <button id="jugar" disabled>Tria un lloc i un tema!</button>
  <button id="btnHist" class="ac sec" style="display:none;width:100%;margin-top:10px;
    font-size:19px;padding:14px">📖 Llegeix la història d'aquesta terra</button>
  <article id="historia">
    <div class="cap"><span id="hTitolCap">La història</span><i id="hVeg"></i></div>
    <div class="cos">
      <h3 id="hTitol"></h3>
      <div id="hText"></div>
      <details id="hFets"><summary>D'on surt tot això (fets reals d'arxiu)</summary>
        <ul id="hLlista"></ul></details>
      <p id="hNota"></p>
      <div class="accions"><button class="ac sec" id="hTanca">Tanca la història</button></div>
    </div>
  </article>
  <article id="carta">
    <div class="cap"><span id="capTema"></span><i id="capVeg"></i></div>
    <img id="foto" alt="Fotografia d'arxiu">
    <div class="cos">
      <p id="text"></p>
      <p id="meta"></p>
      <p id="font"></p>
      <div class="accions">
        <button class="ac" id="altra">🎲 Una altra!</button>
        <button class="ac sec" id="veure">🔍 Veure la font</button>
        <button class="ac sec" id="apunta">✏️ Ho apunto al diari</button>
      </div>
    </div>
  </article>
  <p id="marcador"></p>
  <div id="segells"></div>
</main>
<footer>
  Fotografies i descripcions: Arxius en Línia (Departament de Cultura, Generalitat
  de Catalunya). Textos explicatius: Viquipèdia (CC BY-SA).
</footer>
<script>
const DADES = __DADES__;
const EMOJI = {gegants:"🧍", castellers:"🏰", folklore:"🎉"};
const NOMS  = {gegants:"Gegants i capgrossos", castellers:"Castells",
               folklore:"Festes i tradicions"};
let veg=null, tema=null, vistes={}, apuntats=[];
try{ apuntats = JSON.parse(localStorage.getItem("diariSegells")||"[]"); }catch(e){}

const $ = id => document.getElementById(id);

Object.keys(DADES.vegueries).forEach(v=>{
  const b=document.createElement("button");
  b.className="op"; b.textContent=v;
  b.onclick=()=>{veg=v; pinta(); $("introVeg").textContent=DADES.intros[v]||"";};
  $("veg").appendChild(b);
});
["gegants","castellers","folklore"].forEach(t=>{
  const b=document.createElement("button");
  b.className="op tema"; b.dataset.t=t;
  b.textContent=EMOJI[t]+" "+NOMS[t];
  b.onclick=()=>{tema=t; pinta();};
  $("tem").appendChild(b);
});

function pinta(){
  [...$("veg").children].forEach(b=>b.classList.toggle("triat",b.textContent===veg));
  [...$("tem").children].forEach(b=>b.classList.toggle("triat",b.dataset.t===tema));
  const hi = veg && tema && (DADES.vegueries[veg].histories||{})[tema];
  $("btnHist").style.display = hi ? "block" : "none";
  if(!hi) $("historia").style.display = "none";
  const ok = veg && tema && (DADES.vegueries[veg].temes[tema]||[]).length;
  $("jugar").disabled = !ok;
  $("jugar").textContent = !veg ? "Tria un lloc i un tema!"
    : !tema ? "Ara tria què vols descobrir!"
    : !ok ? "D'aquest tema encara no en tenim aquí!"
    : "✨ Descobreix una cosa de "+veg+"!";
}

function tria(){
  const llista = DADES.vegueries[veg].temes[tema]||[];
  const k = veg+"|"+tema;
  vistes[k] = vistes[k]||[];
  if(vistes[k].length >= llista.length) vistes[k]=[];
  let i; do { i = Math.floor(Math.random()*llista.length); }
  while(vistes[k].includes(i));
  vistes[k].push(i);
  return llista[i];
}

let actual=null;
function jugar(){
  actual = tria(); if(!actual) return;
  $("carta").style.display="block";
  $("capTema").textContent = EMOJI[tema]+" "+NOMS[tema];
  $("capVeg").textContent = veg;
  $("text").innerHTML = (actual.k==="fotografia" ? "📷 " : "💡 ")
      + actual.t.replace(/&/g,"&amp;").replace(/</g,"&lt;");
  const trossos=[];
  if(actual.n) trossos.push("<b>"+actual.n.replace(/</g,"&lt;")+"</b>");
  if(actual.l) trossos.push("📍 "+actual.l);
  if(actual.a) trossos.push("🕰️ any "+actual.a);
  $("meta").innerHTML = trossos.join(" · ");
  $("font").innerHTML = "Font: "+(actual.f||"")+
      (actual.u?' · <a href="'+actual.u+'" target="_blank" rel="noopener">obre l\\'original</a>':"");
  const im=$("foto");
  if(actual.i){ im.src=actual.i; im.style.display="block";
                im.onerror=()=>im.style.display="none"; }
  else im.style.display="none";
  const total = Object.values(vistes).reduce((a,b)=>a+b.length,0);
  $("marcador").textContent = "Has descobert "+total+
      (total===1?" cosa nova":" coses noves")+". Continua, que Catalunya és gran!";
  $("carta").scrollIntoView({behavior:"smooth",block:"nearest"});
}
$("btnHist").onclick=()=>{
  const h = (DADES.vegueries[veg].histories||{})[tema]; if(!h) return;
  $("historia").style.display="block";
  $("hVeg").textContent = veg; $("hTitolCap").textContent = EMOJI[tema]+" La història";
  $("hTitol").textContent = h.titol;
  $("hText").innerHTML = h.text.split(/\n+/).filter(p=>p.trim())
     .map(p=>"<p>"+p.replace(/&/g,"&amp;").replace(/</g,"&lt;")+"</p>").join("");
  $("hLlista").innerHTML = (h.fets||[]).map(f=>{
    const on = [f.l, f.a].filter(Boolean).join(", ");
    const txt = f.t.replace(/&/g,"&amp;").replace(/</g,"&lt;");
    return "<li>"+txt+(on?" <i>("+on+")</i>":"")+
      (f.u?' · <a href="'+f.u+'" target="_blank" rel="noopener">foto</a>':"")+"</li>";
  }).join("");
  $("hNota").textContent = "Conte escrit per " + (h.model||"alia-40b") +
    " fent servir només fets documentats" +
    (h.ok ? ", comprovats un per un." : ". Algun detall està pendent de revisar.");
  $("historia").scrollIntoView({behavior:"smooth",block:"nearest"});
};
$("hTanca").onclick=()=>{ $("historia").style.display="none"; };
$("jugar").onclick=jugar; $("altra").onclick=jugar;
$("veure").onclick=()=>{ if(actual&&actual.u) window.open(actual.u,"_blank","noopener"); };
$("apunta").onclick=()=>{
  if(!actual) return;
  const s = EMOJI[tema]+" "+(actual.l||veg)+(actual.a?" · "+actual.a:"");
  if(!apuntats.includes(s)) apuntats.push(s);
  try{ localStorage.setItem("diariSegells", JSON.stringify(apuntats)); }catch(e){}
  segells();
};
function segells(){
  $("segells").innerHTML = apuntats.length
    ? "<span class='segell'>El meu diari:</span>" +
      apuntats.map(s=>"<span class='segell'>"+s.replace(/</g,"&lt;")+"</span>").join("")
    : "";
}
segells(); pinta();
</script>
</body>
</html>
"""
js = json.dumps(dades, ensure_ascii=False)
js = js.replace("</", "<\\/").replace("\u2028", " ").replace("\u2029", " ")
html = HTML.replace("__DADES__", js)
open(os.path.join(JOC, "index.html"), "w", encoding="utf-8").write(html)
json.dump(dades, open(os.path.join(JOC, "dades_joc.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=2)
n = sum(len(t) for v in dades["vegueries"].values() for t in v["temes"].values())
nh = sum(len(v.get("histories", {})) for v in dades["vegueries"].values())
print(f"joc: {n} cartes, {nh} històries, {os.path.getsize(os.path.join(JOC,'index.html'))//1024} KB")
