"""The brain's focus tools (tools_focus.py), called from a thread as the tools runtime calls them, against an
engine on its own loop (as the daemon's is). The phone's apps.list is a fake."""

from __future__ import annotations

import asyncio
import json
import threading

import pytest
from test_focus import DAY1, Clock

from auren import focus, tools_focus
from auren.brain import prompt

APPS = [{"pkg": "com.instagram.android", "name": "Instagram", "category": ""},
        {"pkg": "com.google.android.youtube", "name": "YouTube", "category": ""},
        {"pkg": "com.google.android.apps.youtube.music", "name": "YouTube Music", "category": ""},
        {"pkg": "com.chase.sig.android", "name": "Chase", "category": "finance"},
        {"pkg": "com.google.android.apps.maps", "name": "Maps", "category": ""}]


@pytest.fixture
def engine(tmp_path, monkeypatch):
    monkeypatch.setattr(focus, "STUDY_LOG", tmp_path / "study.jsonl")
    monkeypatch.setattr(focus, "NOTES", tmp_path / "notes")
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    e = focus.Engine(None, clock=Clock(DAY1), path=tmp_path / "focus.json", gate=False)
    e.loop = loop
    monkeypatch.setattr(focus, "ENGINE", e)
    yield e
    loop.call_soon_threadsafe(loop.stop)
    thread.join(5)
    loop.close()


def phone(monkeypatch, answer):
    asked = []

    def call(op, args=None, timeout=10.0):
        asked.append(op)
        return answer
    monkeypatch.setattr(focus, "call_phone", call)
    return asked


def test_focus_start_resolves_app_names_on_the_phone(engine, monkeypatch):
    asked = phone(monkeypatch, {"ok": True, "apps": APPS})
    out = tools_focus.focus_start(60, "Finish the DBMS assignment", ["instagram", "YouTube", "Chase", "Maps",
                                                                      "Snapchat"])
    assert asked == ["apps.list"]
    s = engine.session
    assert s["apps"] == ["com.instagram.android", "com.google.android.youtube"]
    assert "Not on the phone: Snapchat." in out and "Never locked (they stay open): Chase, Maps." in out
    assert "60 minutes" in out and "Finishing earns +2 grace minutes" in out
    assert "com.chase.sig.android" in engine.finance


def test_focus_start_without_the_phone_uses_the_remembered_apps_and_says_so(engine, monkeypatch):
    engine.data["apps"] = ["com.reddit.frontpage"]
    phone(monkeypatch, {"ok": False, "error": "the phone isn't connected"})
    out = tools_focus.focus_start(25, "Read chapter 4", ["Instagram"])
    assert engine.session["apps"] == ["com.reddit.frontpage"]
    assert "remembered app list is locked instead: tell the user so" in out


def test_focus_start_with_no_apps_uses_the_defaults_without_asking_the_phone(engine, monkeypatch):
    engine.data["apps"] = ["com.reddit.frontpage"]
    asked = phone(monkeypatch, {"ok": True, "apps": APPS})
    tools_focus.focus_start(25, "x", [], ["Hacker News"])
    assert asked == [] and engine.session["apps"] == ["com.reddit.frontpage"]
    assert engine.session["desktop"] == ["Hacker News"]


def test_focus_start_refusals_reach_the_brain_as_errors(engine, monkeypatch):
    phone(monkeypatch, {"ok": True, "apps": APPS})
    assert tools_focus.focus_start(20, "x") == "error: a session is at least 25 minutes"
    assert tools_focus.focus_start(25, "") == "error: a reason is required: what are you working on?"
    tools_focus.focus_start(25, "x")
    assert tools_focus.focus_start(25, "y") == "error: a Focus Lock session is already running"


def test_focus_status_grace_and_extend(engine, monkeypatch):
    idle = json.loads(tools_focus.focus_status())
    assert idle == {"active": False, "bankMinutes": 15, "say": "You have 15 grace minutes in your bank."}
    phone(monkeypatch, {"ok": True, "apps": APPS})
    tools_focus.focus_start(60, "x")
    assert tools_focus.focus_grace(3).startswith("Grace for 3 minutes: unlocked until ")
    assert tools_focus.focus_grace(1) == "error: grace is already running: one at a time"
    st = json.loads(tools_focus.focus_status())
    assert st["active"] is True and st["bankMinutes"] == 12 and st["remainingMinutes"] == 60
    assert st["say"] == "You have 12 grace minutes in your bank, with 2 more if you finish this session."
    assert tools_focus.focus_extend(15).startswith("Extended by 15 minutes")
    assert tools_focus.focus_extend(90) == "error: a session is extended by 5 to 60 minutes"


def test_study_start_save_recap_and_stats(engine, monkeypatch):
    phone(monkeypatch, {"ok": True, "apps": APPS})
    out = tools_focus.study_start("Graph algorithms")
    s = engine.session
    assert s["kind"] == "study" and s["topic"] == s["reason"] == "Graph algorithms" and s["minutes"] == 50
    assert out.startswith("Focus Lock started (study): 50 minutes")
    said = tools_focus.study_save_recap("Graph algorithms", "- BFS on unweighted graphs")
    assert said.startswith("Saved to your study notes under Graph algorithms.")
    assert (focus.NOTES / "Graph algorithms.md").read_text().startswith("# Graph algorithms\n")
    assert json.loads(tools_focus.study_stats(7))["recaps"] == 1


def test_without_the_daemon_the_tools_say_so(monkeypatch):
    monkeypatch.setattr(focus, "ENGINE", None)
    assert tools_focus.focus_status() == "error: Focus Lock isn't running: the Auren daemon isn't up"
    assert tools_focus.focus_grace(1).startswith("error: Focus Lock isn't running")


def test_the_tools_and_the_prompt_say_how_a_session_ends():
    for name in ("focus_start", "focus_grace", "focus_extend"):
        assert "early" in getattr(tools_focus, name).__doc__
    assert "focus_grace" in prompt.FOCUS and "study_save_recap" in prompt.FOCUS
    assert "where_did_i_leave_off" in prompt.FOCUS and prompt.FOCUS in prompt.rules()


def test_where_did_i_leave_off_shows_the_asker_only_their_own_exchanges(engine, monkeypatch):
    from types import SimpleNamespace

    from auren import leftoff
    seen = []
    monkeypatch.setattr(leftoff, "summary", lambda viewer="": seen.append(viewer) or {"say": "", "snapshot": None})
    engine.daemon = SimpleNamespace(_live=lambda: (SimpleNamespace(origin="phone", device="p1"),))
    tools_focus.where_did_i_leave_off()
    engine.daemon = SimpleNamespace(_live=lambda: (SimpleNamespace(origin="desk", device=""),))
    tools_focus.where_did_i_leave_off()
    engine.daemon = None
    tools_focus.where_did_i_leave_off()
    assert seen == ["p1", "", ""]
