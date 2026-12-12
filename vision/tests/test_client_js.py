"""
Syntax check for the phone page's script (vision/client/index.html), run in V8 via mini-racer
(skipped if it isn't installed, like test_mic.py).

The page is one ~2000-line inline module, so a stray bracket breaks the whole screen and nothing
else in the test suite would notice. V8 cannot *run* it here (no DOM, no camera), but it can
*parse* it: building an AsyncFunction from the source compiles it without executing a line, and
raises a SyntaxError if anything is malformed.
"""

import json
import re
from pathlib import Path

import pytest

mr = pytest.importorskip("py_mini_racer")

PAGE = Path(__file__).resolve().parents[1] / "client" / "index.html"


def page_module() -> str:
    """The source of the page's <script type="module">."""
    m = re.search(r'<script type="module">(.*?)</script>', PAGE.read_text(encoding="utf-8"), re.S)
    assert m, "the phone page has no module script"
    return m.group(1)


def test_module_compiles_in_v8():
    ctx = mr.MiniRacer()
    # AsyncFunction(body) compiles the body (top-level await included) and runs nothing.
    ctx.eval("""
    function compile(src) {
      const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
      try { AsyncFunction(src); return "ok"; }
      catch (e) { return e.constructor.name + ": " + e.message; }
    }
    """)
    out = ctx.call("compile", page_module())
    assert out == "ok", f"the phone page does not compile: {out}"


def test_icon_fragments_are_valid_svg():
    """Every ICON entry is a well-formed fragment: V8 builds the table, then each is checked."""
    ctx = mr.MiniRacer()
    src = page_module()
    icons = src[src.index("const ICON = {"):src.index("\n};", src.index("const ICON = {")) + 3]
    ctx.eval(icons + "\nvar NAMES = Object.keys(ICON);")
    frags = json.loads(ctx.eval("JSON.stringify(ICON)"))
    assert len(frags) >= 25, "the icon set is what replaced the emoji; it should not shrink"
    for name, frag in frags.items():
        assert frag.startswith("<") and frag.endswith(">"), name
        assert frag.count("<") == frag.count(">"), name
        assert "'" not in frag, name           # the table is written with single quotes
        assert re.search(r"\b(path|circle|rect)\b", frag), name
