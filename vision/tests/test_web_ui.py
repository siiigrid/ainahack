"""
Static tests for the web app's voice screen (web/voice.js, web/index.html) and for serving that
app from this server (/app), which is what gives it https — a browser hands out the microphone
only in a secure context.

No browser here: the file is parsed in V8 (so a stray bracket fails the suite) and its wiring is
checked as text, the same way vision/tests/test_client_ui.py checks the map page.
"""
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import server

WEB = Path(__file__).resolve().parents[2] / "web"
VOICE = (WEB / "voice.js").read_text(encoding="utf-8")
INDEX = (WEB / "index.html").read_text(encoding="utf-8")
CSS = (WEB / "style.css").read_text(encoding="utf-8")
# The file's own doc block explains the flow and names endpoints: strip comments before checking
# what the CODE does.
CODE = re.sub(r"//.*", "", re.sub(r"/\*.*?\*/", "", VOICE, flags=re.S))


@pytest.fixture(scope="module")
def client():
    return TestClient(server.app)


# --------------------------------------------------------------------------- #
# Served from here, so the mic exists at all
# --------------------------------------------------------------------------- #
def test_the_web_app_is_served_over_this_server(client):
    assert client.get("/app").status_code == 200
    for name in ("app.js", "voice.js", "style.css", "enruc.png"):
        assert client.get(f"/app/{name}").status_code == 200, name
    assert client.get("/app/voice.js").headers["content-type"].startswith("text/javascript")


def test_the_shared_voice_modules_are_reachable_from_it(client):
    """web/voice.js imports these by absolute path: same origin, no CORS, no second cert."""
    assert client.get("/client/ask.js").status_code == 200
    assert client.get("/client/mic.js").status_code == 200


def test_only_the_app_s_own_files_are_served(client):
    assert client.get("/app/nope.js").status_code == 404
    assert client.get("/app/README.md").status_code == 404      # not a web file


# --------------------------------------------------------------------------- #
# The screen itself
# --------------------------------------------------------------------------- #
def test_voice_js_compiles():
    mr = pytest.importorskip("py_mini_racer")
    ctx = mr.MiniRacer()
    ctx.eval("""function compile(s) {
      const A = Object.getPrototypeOf(async function () {}).constructor;
      try { A(s); return "ok"; } catch (e) { return e.constructor.name + ": " + e.message; }
    }""")
    assert ctx.call("compile", VOICE) == "ok"


def test_it_is_loaded_as_a_module_and_nothing_else_changed():
    assert '<script type="module" src="voice.js"></script>' in INDEX
    assert '<script src="app.js"></script>' in INDEX, "the app itself is untouched"


def test_it_uses_the_shared_loop_and_not_a_copy():
    assert 'import("/client/ask.js")' in VOICE and 'import("/client/mic.js")' in VOICE
    assert "createAsk({" in VOICE
    assert "/assistant/listen" not in CODE, "the request belongs to ask.js"
    assert "onAsk: (wav, seg) => asker.ask(wav, seg)" in VOICE


def test_it_reads_the_user_and_settings_app_js_wrote():
    """No dependency on app.js internals: the same localStorage keys, read fresh every time."""
    assert 'stored("user", null)' in VOICE and 'stored("settings", {})' in VOICE
    assert 'settings().sound === "off"' in VOICE, "sound off in Configuració: he writes instead"


def test_it_says_why_there_is_no_voice_instead_of_failing_silently():
    assert "window.isSecureContext" in VOICE
    assert "need_https" in VOICE and "btn.hidden = true" in VOICE
    assert 'import("/client/ask.js").catch(' in VOICE, "served from its own port: hide and explain"


def test_every_line_the_child_reads_exists_in_the_three_languages():
    table = re.search(r"const T = \{(.*?)\n\};", CODE, re.S).group(1)
    langs = re.findall(r"(ca|es|en): \{(.*?)\},", table, re.S)
    assert [l[0] for l in langs] == ["ca", "es", "en"]
    # keys only: a key is followed by a quote (a colon inside a sentence is not).
    keys = [sorted(re.findall(r'(\w+): "', body)) for _, body in langs]
    assert keys[0] == keys[1] == keys[2], "a language is missing a line"
    assert "no_user" in keys[0] and "thinking" in keys[0]


def test_the_voice_block_is_styled_with_the_app_s_own_tokens():
    assert ".voice" in CSS and ".voice .bubble" in CSS
    assert "var(--panel)" in CSS and "var(--line)" in CSS
