"""
Tests for the shared voice loop (vision/client/ask.js), run in V8 via mini-racer (skipped if it
isn't installed). The browser APIs it touches are stubbed, so the whole turn runs offline:

    fetch   -> canned answers per URL (filler lines, Matxa, /assistant/listen)
    Blob / FormData / URL -> enough of them to build the request
    play / say / caption / mute / state -> recorded into a log the test reads

What is checked is what would hurt a child in a room: he talks at once and at most twice, the
sentence is transcribed once, the mic is muted while he answers and ALWAYS released, and a turn
the child walked away from is dropped.
"""
import json
import re
from pathlib import Path

import pytest

mr = pytest.importorskip("py_mini_racer")

ASK_JS = Path(__file__).resolve().parents[1] / "client" / "ask.js"

# What the data API answers, as ask.js sees it (one canned reply per endpoint).
HARNESS = """
var log;
function stubs(opts) {
  log = { fetched: [], played: 0, said: [], captions: [], states: [], mutes: [], actions: [] };
  globalThis.console = { warn: () => {}, log: () => {} };
  globalThis.FormData = class { constructor() { this.parts = {}; } append(k, v) { this.parts[k] = v; } };
  globalThis.Blob = class { constructor(p) { this.parts = p; } };
  globalThis.URL = { createObjectURL: () => "blob:x" };
  globalThis.fetch = (url, init) => {
    log.fetched.push({ url: url, body: init && init.body ? (init.body.parts || init.body) : null });
    if (url.indexOf("/assistant/enruc/thinking") >= 0)
      return Promise.resolve({ ok: true, json: () => Promise.resolve({ lines: opts.lines }) });
    if (url.indexOf("/assistant/speak") >= 0)
      return Promise.resolve({ ok: true, blob: () => Promise.resolve({ wav: true }) });
    if (url.indexOf("/assistant/listen") >= 0) {
      if (opts.fail) return Promise.resolve({ ok: false, json: () => Promise.resolve({ detail: "boom" }) });
      return Promise.resolve({ ok: true, json: () => Promise.resolve(opts.reply) });
    }
    return Promise.resolve({ ok: false, json: () => Promise.resolve({}) });
  };
  return createAsk({
    api: "/api",
    user: () => opts.user,
    vegueria: () => opts.vegueria,
    voice: () => "4",
    say: t => log.said.push(t),
    caption: (seg, t) => log.captions.push([seg, t]),
    state: s => log.states.push(s),
    mute: on => log.mutes.push(on),
    play: () => { log.played++; return Promise.resolve(opts.playOk === false ? null : true); },
    alive: () => opts.alive !== false,
    action: a => log.actions.push(a),
  });
}
function run(opts) {
  const a = stubs(opts);
  a.preload().then(() => a.ask(new ArrayBuffer(100), 3));
  return "started";
}
"""

REPLY = {"transcript": "Vull una història dels gegants", "action": "ask",
         "message": "Els gegants de Solsona ballen per la festa!"}
LINES = ["Mmm... deixa'm pensar!", "A veure, a veure..."]


@pytest.fixture
def js():
    """A V8 context with ask.js and the stubs loaded ('export' stripped: eval runs scripts)."""
    ctx = mr.MiniRacer()
    ctx.eval(re.sub(r"^export ", "", ASK_JS.read_text(encoding="utf-8"), flags=re.M))
    ctx.eval(HARNESS)
    return ctx


def turn(js, **opts):
    """Run one whole turn and return the log (microtasks drain between evals)."""
    o = {"user": "laia", "vegueria": "Comarques Centrals", "lines": LINES, "reply": REPLY}
    o.update(opts)
    js.call("run", o)
    for _ in range(6):            # let the chained promises settle
        js.eval("1")
    return json.loads(js.eval("JSON.stringify(log)"))


def test_a_turn_asks_once_and_answers(js):
    log = turn(js)
    listens = [f for f in log["fetched"] if "/assistant/listen" in f["url"]]
    assert len(listens) == 1, "one Whisper call per sentence, not two"
    assert listens[0]["body"]["user"] == "laia"
    assert listens[0]["body"]["vegueria"] == "Comarques Centrals"
    assert log["captions"] == [[3, REPLY["transcript"]]], "the caption comes from the reply"
    assert REPLY["message"] in log["said"]
    assert log["actions"] == ["ask"]
    assert not any("/assistant/transcribe" in f["url"] for f in log["fetched"])


def test_he_talks_at_once_but_at_most_twice(js):
    log = turn(js)
    fillers = [s for s in log["said"] if s in LINES]
    assert 1 <= len(fillers) <= 2, f"filler lines said: {fillers}"
    assert log["said"][0] in LINES, "his first line is the filler, before any answer"


def test_the_mic_is_muted_while_he_answers_and_released(js):
    log = turn(js)
    assert log["mutes"][0] is True
    assert log["mutes"][-1] is False
    assert log["mutes"].count(False) == 1


def test_a_failed_request_still_releases_the_mic(js):
    log = turn(js, fail=True)
    assert log["mutes"][-1] is False
    assert "error" in log["states"]
    assert REPLY["message"] not in log["said"]


def test_no_user_means_no_question(js):
    log = turn(js, user=None)
    assert log["fetched"] and all("/assistant/listen" not in f["url"] for f in log["fetched"])
    assert log["mutes"] == [] and log["states"] == []


def test_a_turn_the_kid_walked_away_from_is_dropped(js):
    """alive() false: no answer is shown or spoken, and the mic is still released."""
    log = turn(js, alive=False)
    assert log["captions"] == [] and REPLY["message"] not in log["said"]
    assert log["mutes"][-1] is False


def test_without_audio_he_still_writes(js):
    """play() returning null (sound off, or autoplay refused): the text is the answer."""
    log = turn(js, playOk=False)
    assert REPLY["message"] in log["said"]
    assert log["played"] >= 1


def test_the_state_names_are_the_ones_the_pages_expect(js):
    log = turn(js)
    assert log["states"][0] == "thinking"
    assert "answering" in log["states"] and log["states"][-1] == "idle"
