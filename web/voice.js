/**
 * "Pregunta a l'Enruc": the voice loop on the web app's home screen.
 *
 * The map page and this app ask in exactly the same way, because the loop itself is one shared
 * module: client/mic.js segments the speech in the browser and client/ask.js does the turn
 * (a short [thinking] line at once, one Whisper call to /api/assistant/listen, then Enruc's
 * answer, with the mic muted while he talks). This file is only the screen: a button, his
 * bubble, and what the child said.
 *
 * It needs the app to be served by the vision server (https://<pc>:8443/app/), for two reasons
 * that are not ours to change: a browser only gives the microphone to a secure context, and
 * only there is /api/* same-origin. Opened from `python3 -m http.server` the rest of the app
 * works and this block explains, in one line, how to get the voice.
 *
 * User and settings are read from localStorage (the same keys app.js writes), so nothing here
 * depends on app.js's internals. Sound off in Configuració -> he writes instead of talking.
 */
const API = location.origin + "/api";

const T = {
  ca: { ask: "Pregunta a l'Enruc", stop: "Prou", listening: "Parla, que t'escolto!",
        thinking: "L'Enruc hi està pensant…", need_https: "Per parlar amb l'Enruc, obre l'app des del servidor de la càmera (https).",
        no_mic: "No puc obrir el micròfon: cal donar-hi permís.",
        no_user: "Entra amb el teu nom per parlar amb l'Enruc.", oops: "No he pogut preguntar-ho." },
  es: { ask: "Pregunta al Enruc", stop: "Basta", listening: "¡Habla, te escucho!",
        thinking: "El Enruc está pensando…", need_https: "Para hablar con el Enruc, abre la app desde el servidor de la cámara (https).",
        no_mic: "No puedo abrir el micrófono: hay que dar permiso.",
        no_user: "Entra con tu nombre para hablar con el Enruc.", oops: "No he podido preguntarlo." },
  en: { ask: "Ask Enruc", stop: "Stop", listening: "Talk, I'm listening!",
        thinking: "Enruc is thinking…", need_https: "To talk to Enruc, open the app from the camera server (https).",
        no_mic: "I cannot open the microphone: it needs permission.",
        no_user: "Log in with your name to talk to Enruc.", oops: "I could not ask that." },
};

/** What app.js stored; read fresh every time, so logging in or changing a setting is seen. */
function stored(key, dflt) {
  try { const v = localStorage.getItem(key); return v === null ? dflt : JSON.parse(v); } catch { return dflt; }
}
const settings = () => ({ lang: "ca", sound: "on", ...stored("settings", {}) });
const user = () => stored("user", null);
const t = k => (T[settings().lang] || T.ca)[k];

// ---- the screen ----------------------------------------------------------- //
const home = document.querySelector("#screen-home .stack");
const box = document.createElement("div");
box.className = "voice";
box.innerHTML = `<button class="btn big" id="ask-mic" type="button"></button>
  <p class="bubble" id="ask-bubble" hidden></p>
  <p class="said" id="ask-caption" hidden></p>
  <p class="msg" id="ask-note"></p>`;
home.append(box);
const btn = box.querySelector("#ask-mic"), bubble = box.querySelector("#ask-bubble"),
      said = box.querySelector("#ask-caption"), note = box.querySelector("#ask-note");

/** Enruc's line (or nothing). Plain text: he never writes markup. */
function say(text) { bubble.textContent = text || ""; bubble.hidden = !text; }
function caption(text) { said.textContent = text ? `“${text}”` : ""; said.hidden = !text; }

/**
 * Play a WAV blob and resolve: true when it finished, false if it was cut short, null if the
 * browser (or the child's sound setting) means nothing can be played — ask.js then stops trying
 * and leaves the text on screen, which is the no-audio path.
 */
let audio = null;
function play(blob) {
  if (settings().sound === "off") return Promise.resolve(null);
  if (audio) { audio.onended = audio.onpause = null; audio.pause(); }
  audio = new Audio(URL.createObjectURL(blob));
  return new Promise(resolve => {
    audio.onended = () => resolve(true);
    audio.onpause = () => resolve(false);
    audio.play().catch(() => resolve(null));
  });
}

// ---- the loop ------------------------------------------------------------- //
let mic = null, asker = null, turn = 0;        // turn: bumped when the child stops the mic

async function startMic() {
  const [micMod, askMod] = await Promise.all([import("/client/mic.js"), import("/client/ask.js")]);
  // The AudioContext must be created inside the tap (iOS unlocks audio only in a gesture), so
  // this function is called straight from the click handler and awaits nothing before it.
  const ac = new (window.AudioContext || window.webkitAudioContext)();
  asker = asker || askMod.createAsk({
    api: API,
    user,
    say,
    caption: (seg, text) => caption(text),
    state: s => {
      if (s === "thinking") note.textContent = t("thinking");
      else if (s === "error") note.textContent = t("oops");
      else if (s === "idle") note.textContent = t("listening");
    },
    mute: on => { if (mic) mic.hold(on); },
    play,
    alive: () => mic !== null && turn === asker._turn,
  });
  asker._turn = turn;
  asker.preload();                             // his filler lines, before anyone talks
  mic = new micMod.LiveMic({
    audioContext: ac,
    captionEl: said,                           // interim captions land in the same line
    url: API + "/assistant/transcribe",
    onAsk: (wav, seg) => asker.ask(wav, seg),  // a finished sentence becomes a question
    onState: s => { btn.classList.toggle("on", s === "speaking"); },
  });
  await mic.start();
}

function stopMic() {
  turn++;                                      // abandons a turn that is still in flight
  if (mic) { mic.stop(); mic = null; }
  if (audio) audio.pause();
  btn.textContent = t("ask");
  btn.classList.remove("on");
  note.textContent = "";
  say(""); caption("");
}

btn.addEventListener("click", async () => {
  if (mic) return stopMic();
  if (!user()) { note.textContent = t("no_user"); return; }
  btn.textContent = t("stop");
  note.textContent = t("listening");
  try { await startMic(); }
  catch (e) { console.warn("voice", e); stopMic(); note.textContent = t("no_mic"); }
});

// Why the button may not be there at all: no secure context (no mic) or the shared modules are
// not reachable (the app opened from its own port, not from the vision server).
if (!window.isSecureContext) {
  btn.hidden = true;
  note.textContent = t("need_https");
} else {
  btn.textContent = t("ask");
  import("/client/ask.js").catch(() => { btn.hidden = true; note.textContent = t("need_https"); });
}
