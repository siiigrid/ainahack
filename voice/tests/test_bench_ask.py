"""
Tests for the fast question path measured in voice/bench_ask.py. Only the offline parts: the
local router (no model call) and the local retrieval. Nothing here touches the network.

    .venv/bin/python -m pytest voice/tests -q
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "voice"))
sys.path.insert(0, str(ROOT / "api"))

import assistant as A          # noqa: E402
import bench_ask as X          # noqa: E402


# --------------------------------------------------------------------------- #
# The local router: it may only answer when it is sure, and must never send a
# problem or a photo request down the question path.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("text,action,culture", [
    ("Vull una història dels gegants de Solsona", "ask", "Gegants"),
    ("Explica'm més sobre els gegants de Vilafranca", "ask", "Gegants"),
    ("Qui són els castellers de Valls?", "ask", "Castellers"),
    ("Vull un conte del Pirineu", "ask", "Histories"),
    ("Explícame un cuento de gigantes", "ask", "Gegants"),
    ("Hi ha dracs a Catalunya?", "ask", "Histories"),
    ("La càmera no funciona", "troubleshoot", None),
    ("No se sent res", "troubleshoot", None),
    ("Vull afegir una foto", "add_image", None),
    ("Ensenya'm les meves fotos", "show_data", None),
])
def test_local_route_decides_the_clear_cases(text, action, culture):
    assert X.local_route(text) == (action, culture)


@pytest.mark.parametrize("text", [
    "Hola",
    "No ho sé",
    "Vull jugar",
    "I què?",
])
def test_local_route_defers_when_it_is_not_sure(text):
    """Not decisive -> (None, None): the caller must ask CatDecide instead of guessing."""
    assert X.local_route(text) == (None, None)


def test_a_problem_wins_over_a_content_word():
    """'no es veuen les fotos dels gegants' is a problem, not a question about gegants."""
    assert X.local_route("No es veuen les fotos dels gegants")[0] == "troubleshoot"
    assert X.local_route("Vull afegir una foto dels castellers")[0] == "add_image"
    assert X.local_route("Ensenya'm les meves fotos de gegants")[0] == "show_data"


def test_the_router_never_contradicts_the_keyword_rules_it_reuses():
    """
    On every bench case the local router must get the expected action, and where the offline
    keyword rules also commit (not "other") the two must say the same thing. The router is
    allowed to be *more* decisive: it knows words KW_ASK misses, e.g. "dracs".
    """
    vegs = ["Penedès"]
    for text, expected, _veg in X.CASES:
        local, _ = X.local_route(text)
        assert local == expected, text
        kw = A.decide_keywords(text, vegs).intent.choice
        if kw != "other":
            assert kw == local, text


def test_the_router_knows_content_words_the_old_rules_miss():
    assert X.local_route("Hi ha dracs a Catalunya?") == ("ask", "Histories")
    assert A.decide_keywords("Hi ha dracs a Catalunya?", []).intent.choice == "other"


# --------------------------------------------------------------------------- #
# Local retrieval (no rerank call)
# --------------------------------------------------------------------------- #
def docs() -> list[A.Doc]:
    """Four stories: two vegueries x two culture types."""
    return [
        A.Doc(kind="story", id="pen/geg/0", title="Gegants de Vilafranca",
              text="Els gegants ballen per la Festa Major.", culture_type="Gegants", vegueria="Penedès"),
        A.Doc(kind="story", id="pen/cas/0", title="Castells al Penedès",
              text="Els Xicots van fer un quatre de vuit.", culture_type="Castellers", vegueria="Penedès"),
        A.Doc(kind="story", id="pir/fol/0", title="La llegenda del llac",
              text="Diuen que al llac hi vivia un drac.", culture_type="Histories", vegueria="Alt Pirineu i Aran"),
        A.Doc(kind="story", id="pir/geg/0", title="Gegants del Pirineu",
              text="Els gegants pugen la plaça amunt.", culture_type="Gegants", vegueria="Alt Pirineu i Aran"),
    ]


def test_retrieve_local_filters_by_map_vegueria_and_culture():
    hits = X.retrieve_local("gegants", docs(), "Gegants", "Penedès")
    assert [d.id for d, _ in hits] == ["pen/geg/0"]


def test_retrieve_local_keeps_the_small_pool_whole():
    """With 1-3 candidates left there is nothing for a reranker to order: keep them all."""
    hits = X.retrieve_local("gegants", docs(), None, "Alt Pirineu i Aran")
    assert sorted(d.id for d, _ in hits) == ["pir/fol/0", "pir/geg/0"]


def test_retrieve_local_falls_back_when_a_filter_empties_the_pool():
    """Same rule as api/assistant.retrieve: an empty filter result is ignored, not returned."""
    hits = X.retrieve_local("castellers", docs(), "Castellers", "Alt Pirineu i Aran")
    assert [d.id for d, _ in hits] == ["pen/cas/0"]


def test_retrieve_local_never_returns_more_than_top_k():
    many = [A.Doc(kind="story", id=f"x/{i}", title=f"Gegants {i}", text="gegants i festa major",
                  culture_type="Gegants", vegueria="Penedès") for i in range(10)]
    assert len(X.retrieve_local("gegants festa", many, "Gegants", "Penedès")) <= A.TOP_K


def test_retrieve_local_is_deterministic():
    d = docs()
    assert X.retrieve_local("gegants", d, None, None) == X.retrieve_local("gegants", d, None, None)


# --------------------------------------------------------------------------- #
# Streaming helper
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("text,found", [
    ("Els gegants ballen. I després", True),
    ("Quina festa! Els gegants", True),
    ("Els gegants ballen", False),
    ("3.5 metres fa el gegant", False),      # a number is not a sentence end
])
def test_sentence_end_detects_a_finished_sentence(text, found):
    assert bool(X.SENTENCE_END.search(text + " ")) is found


def test_summarise_counts_routing_and_latency():
    rs = [X.Result("local", "q1", "ask", action="ask", total_ms=900.0, stages_ms={"llm": 800.0}),
          X.Result("local", "q2", "ask", action="clarify", total_ms=1100.0, stages_ms={"llm": 1000.0})]
    s = X.summarise(rs)["local"]
    assert s["n"] == 2 and s["routed_right"] == 1 and s["wrong"] == ["q2"]
    assert s["ask_total_ms"]["p50"] == 900.0      # nearest-rank on two samples
    assert s["stages_ms"]["llm"]["p50"] == 800.0
