"""
Tests for the stability state machine (pipeline.Stability), the event contract and the
/ws/events stream (server.py). Observation sequences are scripted, so answers are known.
"""

import json

import pytest
from fastapi.testclient import TestClient

import pipeline as P
import server

DT = 0.1                                     # 10 observations per second, like the phone
PLACED_KEYS = {"type", "figura", "vegueria", "confianza", "frame_id", "ts"}
REMOVED_KEYS = {"type", "figura", "vegueria", "frame_id", "ts"}


def run(seq, params=None, t0=0.0):
    """Feed a list of observations; return all events [(index, event), ...]."""
    st = P.Stability(params)
    out = []
    for i, v in enumerate(seq):
        out += [(i, ev) for ev in st.update(v, t0 + i * DT, frame_id=i)]
    return out


def kinds(events):
    """[(type, vegueria), ...] of an event list."""
    return [(e["type"], e["vegueria"]) for _, e in events]


def test_placed_after_n_consecutive():
    """N identical observations -> exactly one 'placed', on the N-th observation."""
    ev = run(["ponent"] * 20)
    assert kinds(ev) == [("placed", "ponent")]
    assert ev[0][0] == P.STABILITY["N"] - 1
    assert ev[0][1]["confianza"] == 1.0


def test_flicker_does_not_fire():
    """Alternating vegueries (finger on a border) never confirm anything."""
    assert run(["ponent", "barcelona"] * 30) == []


def test_short_gaps_do_not_remove():
    """A few missed detections (< K) while confirmed do not emit 'removed'."""
    seq = ["ponent"] * 10 + [None] * (P.STABILITY["K"] - 1) + ["ponent"] * 10
    assert kinds(run(seq)) == [("placed", "ponent")]


def test_removed_after_k_empty():
    """K empty observations after a placement -> 'removed'."""
    seq = ["ponent"] * 10 + [None] * P.STABILITY["K"]
    assert kinds(run(seq)) == [("placed", "ponent"), ("removed", "ponent")]


def test_switch_needs_m_frames_and_emits_removed_then_placed():
    """Moving to another vegueria: removed(old) then placed(new) after M frames, not before."""
    M = P.STABILITY["M"]
    assert kinds(run(["ponent"] * 10 + ["barcelona"] * (M - 1))) == [("placed", "ponent")]
    ev = run(["ponent"] * 10 + ["barcelona"] * M)
    assert kinds(ev) == [("placed", "ponent"), ("removed", "ponent"), ("placed", "barcelona")]


def test_cooldown_delays_replacing_same_vegueria():
    """After removed(v), placed(v) waits until T seconds have passed since the removal."""
    K, T = P.STABILITY["K"], P.STABILITY["T"]
    seq = ["ponent"] * 10 + [None] * K + ["ponent"] * 60
    ev = run(seq)
    assert kinds(ev) == [("placed", "ponent"), ("removed", "ponent"), ("placed", "ponent")]
    t_removed, t_replaced = ev[1][0] * DT, ev[2][0] * DT
    assert t_replaced - t_removed >= T - 1e-9


def test_other_vegueria_not_affected_by_cooldown():
    """Cooldown is per vegueria: another one can be placed right away."""
    K = P.STABILITY["K"]
    ev = run(["ponent"] * 10 + [None] * K + ["barcelona"] * 10)
    assert kinds(ev) == [("placed", "ponent"), ("removed", "ponent"), ("placed", "barcelona")]


def test_flush_removes_confirmed():
    """Session end (phone disconnects) emits 'removed' for the confirmed vegueria."""
    st = P.Stability()
    for i in range(10):
        st.update("ponent", i * DT)
    assert [e["type"] for e in st.flush(10, 1.0)] == ["removed"]
    assert st.flush(11, 1.1) == []


def test_events_follow_contract():
    """Every event has exactly the contract keys (VISION.md §11) and valid values."""
    ev = run(["ponent"] * 10 + ["barcelona"] * 10 + [None] * 12)
    for _, e in ev:
        assert set(e) == (PLACED_KEYS if e["type"] == "placed" else REMOVED_KEYS)
        assert e["vegueria"] in server.VEGUERIA_SLUGS
        assert e["figura"] is None          # no figurine given in these observations
        if e["type"] == "placed":
            assert 0.0 <= e["confianza"] <= 1.0


def test_mock_sequence_is_contract_valid():
    """Mock script: known figurines and vegueria slugs only."""
    seq = server.mock_sequence()
    assert len(seq) >= 3
    for item in seq:
        assert item["figura"] in {"casteller", "gegant", "llibre"}
        assert item["vegueria"] in server.VEGUERIA_SLUGS


def test_ws_obs_to_events_broadcast(tmp_path, monkeypatch):
    """Observations on /ws/track -> 'placed' on /ws/events after N obs; 'removed' on disconnect."""
    monkeypatch.setattr(server, "RUNS_DIR", tmp_path)
    # One shared portal (event loop) for both sockets: without it each socket runs on its own
    # loop and a broadcast from /ws/track to /ws/events can miss its wake-up and hang.
    with TestClient(server.app) as client, client.websocket_connect("/ws/events") as events:
        with client.websocket_connect("/ws/track") as track:
            for _ in range(P.STABILITY["N"]):
                track.send_text(json.dumps({"type": "obs", "vegueria": "ponent"}))
            track.send_text(json.dumps({"type": "obs", "vegueria": "not-a-vegueria"}))  # -> None
            got = []
            while not any(e["type"] == "placed" for e in got):
                got.append(json.loads(events.receive_text()))
        placed = next(e for e in got if e["type"] == "placed")
        assert placed["vegueria"] == "ponent" and set(placed) == PLACED_KEYS
        # The tracking socket closed: the confirmed placement is removed.
        while True:
            e = json.loads(events.receive_text())
            if e["type"] == "removed":
                break
        assert e["vegueria"] == "ponent"
