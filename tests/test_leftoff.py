"""Where did I leave off (leftoff.py): snapshots kept, summarised in the copy's words, reopened without closing
anything. The desktop, herdr and history are fakes."""

from __future__ import annotations

import json

import pytest

from auren import leftoff
from auren.hands import desktop

NOW = 1_765_090_000.0


@pytest.fixture(autouse=True)
def files(tmp_path, monkeypatch):
    monkeypatch.setattr(leftoff, "PATH", tmp_path / "leftoff.jsonl")
    monkeypatch.setattr(leftoff, "HISTORY", tmp_path / "history.jsonl")
    monkeypatch.setattr(leftoff, "_agents", lambda: [])
    return tmp_path


def _windows(focused, *others):
    return lambda: ([focused, *others], focused)


def test_a_snapshot_has_the_windows_agents_last_exchanges_and_session(files, monkeypatch):
    code = {"class": "code", "title": "schema.sql - dbms-assignment - Visual Studio Code", "workspace": "2"}
    term = {"class": "Alacritty", "title": "psql", "workspace": "2"}
    monkeypatch.setattr(leftoff, "_windows", _windows(code, term))
    monkeypatch.setattr(leftoff, "_agents", lambda: [{"name": "codex", "kind": "codex", "status": "done",
                                                       "cwd": "/p", "workspace": "w", "tab": "t"}])
    (files / "history.jsonl").write_text("\n".join(json.dumps(r) for r in [
        {"transcript": "one", "reply": "1"}, {"transcript": "two", "reply": "2"}, {"event": "no words"},
        {"transcript": "three", "reply": "3"}, {"transcript": "four", "reply": "4" * 500}]) + "\n")
    snap = leftoff.snapshot("session end", {"kind": "focus", "reason": "Finish the DBMS assignment", "topic": "",
                                            "status": "done"}, now=NOW)
    assert snap["at"] == NOW and snap["why"] == "session end"
    assert snap["windows"] == [code, term] and snap["focusedWindow"] == code
    assert snap["herdrAgents"][0]["status"] == "done"
    assert [x["user"] for x in snap["lastExchanges"]] == ["two", "three", "four"]
    assert len(snap["lastExchanges"][-1]["auren"]) == 200
    assert snap["focus"]["reason"] == "Finish the DBMS assignment"


def test_parts_that_cannot_be_had_are_left_empty(monkeypatch):
    def broken():
        raise desktop.DesktopError("not on Hyprland")
    monkeypatch.setattr(leftoff, "_windows", broken)
    snap = leftoff.snapshot("screen locked", now=NOW)
    assert snap["windows"] == [] and snap["focusedWindow"] is None and snap["lastExchanges"] == []
    assert snap["focus"] is None


def test_the_windows_leave_out_auren_and_unmapped_ones(monkeypatch):
    monkeypatch.setattr(desktop, "windows", lambda: [
        {"class": "auren-mascot", "title": "", "workspace": {"name": "1"}, "focusHistoryID": 3},
        {"class": "firefox", "title": "Docs", "workspace": {"name": "1"}, "focusHistoryID": 0},
        {"class": "obsidian", "title": "Notes", "workspace": {"name": "3"}, "mapped": False, "focusHistoryID": 1},
    ])
    wins, focused = leftoff._windows()
    assert wins == [{"class": "firefox", "title": "Docs", "workspace": "1"}] and focused == wins[0]


def test_the_last_twenty_are_kept(files):
    for i in range(25):
        leftoff.save({"at": NOW + i, "why": "x", "windows": [{"class": "a", "title": str(i), "workspace": "1"}]})
    kept = leftoff.load()
    assert len(kept) == 20 and kept[0]["at"] == NOW + 5 and kept[-1]["at"] == NOW + 24
    (files / "leftoff.jsonl").write_text((files / "leftoff.jsonl").read_text() + "garbage\n")
    assert len(leftoff.load()) == 20


def test_snapshots_stay_in_the_order_they_were_taken_when_saved_together(files):
    import threading
    snaps = [{"at": NOW + i, "why": "x", "windows": []} for i in range(leftoff.KEEP + 10)]
    order = list(reversed(snaps))                                  # saved newest first, from many threads
    threads = [threading.Thread(target=leftoff.save, args=(s,)) for s in order]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert [s["at"] for s in leftoff.load()] == [s["at"] for s in snaps[-leftoff.KEEP:]]


def test_an_exchange_with_a_secret_is_left_out_whole(files):
    (files / "history.jsonl").write_text("\n".join(json.dumps(r) for r in [
        {"transcript": "what's on my calendar", "reply": "Nothing today."},
        {"transcript": "my wifi password is hunter2", "reply": "Saved."},
        {"transcript": "deploy it", "reply": "Using GITHUB_TOKEN=" + "ghp_" + "abcdefghijklmnopqrstuvwxyz0123456789 now."},  # split: not a literal credential
        {"transcript": "remember this", "reply": "Done.", "tools": ["memory_secret"]},
        {"transcript": "quietly", "reply": "Okay.", "blindfold": True},
        {"transcript": "open the notes", "reply": "Opened."}]) + "\n")
    snap = leftoff.snapshot("screen locked", now=NOW)
    assert snap["lastExchanges"] == [{"device": "", "user": "what's on my calendar", "auren": "Nothing today."},
                                     {"device": "", "user": "open the notes", "auren": "Opened."}]
    assert "hunter2" not in json.dumps(snap) and "ghp_" not in json.dumps(snap)


def test_each_exchange_keeps_whose_it_was_and_each_asker_sees_only_their_own(files):
    (files / "history.jsonl").write_text("\n".join(json.dumps(r) for r in [
        {"transcript": "desk one", "reply": "1"},
        {"transcript": "phone one", "reply": "p", "device": "p1"},
        {"transcript": "desk two", "reply": "2"},
        {"transcript": "other phone", "reply": "o", "device": "p2"},
        {"transcript": "phone two", "reply": "q", "device": "p1"}]) + "\n")
    snap = leftoff.snapshot("screen locked", now=NOW)
    assert [(x["device"], x["user"]) for x in snap["lastExchanges"]] == [
        ("", "desk one"), ("p1", "phone one"), ("", "desk two"), ("p2", "other phone"), ("p1", "phone two")]
    leftoff.save({**snap, "focusedWindow": {"class": "code", "title": "a - b - Code", "workspace": "1"}})
    assert leftoff.summary(now=NOW)["snapshot"]["lastExchanges"] == [{"user": "desk one", "auren": "1"},
                                                                    {"user": "desk two", "auren": "2"}]
    assert leftoff.summary(now=NOW, viewer="p1")["snapshot"]["lastExchanges"] == [
        {"user": "phone one", "auren": "p"}, {"user": "phone two", "auren": "q"}]
    assert leftoff.summary(now=NOW, viewer="p3")["snapshot"]["lastExchanges"] == []


def test_a_saved_snapshot_is_filtered_again_and_old_excerpts_without_an_owner_are_left_out(files):
    leftoff.save({"at": NOW - 60, "why": "screen locked", "windows": [], "herdrAgents": [], "focus": None,
                  "focusedWindow": {"class": "code", "title": "a - b - Code", "workspace": "1"},
                  "lastExchanges": [
                      {"user": "from before devices were kept", "auren": "ok"},             # no owner: left out
                      {"device": "", "user": "my wifi password is hunter2", "auren": "Saved."},  # taken unfiltered
                      {"device": "", "user": "open the notes", "auren": "Opened."},
                      "garbage"]})
    out = leftoff.summary(now=NOW)
    assert out["snapshot"]["lastExchanges"] == [{"user": "open the notes", "auren": "Opened."}]
    assert "hunter2" not in json.dumps(out) and "before devices" not in json.dumps(out)


def test_the_summary_follows_the_copy_template(files):
    leftoff.save({"at": NOW - 25 * 60, "why": "screen locked",
                  "focusedWindow": {"class": "code", "title": "schema.sql - dbms-assignment - Visual Studio Code",
                                    "workspace": "2"},
                  "windows": [], "herdrAgents": [{"name": "codex", "status": "blocked"}], "focus": None})
    leftoff.save({"at": NOW - 60, "why": "daemon stopped", "windows": [], "focusedWindow": None,
                  "herdrAgents": [], "focus": None})                   # nothing in it: the one before is meant
    out = leftoff.summary(now=NOW)
    assert out["say"] == ("You left off in dbms-assignment on schema.sql, 25 minutes ago. Next up was checking "
                          "codex, which is waiting for you.")
    assert out["snapshot"]["why"] == "screen locked"
    assert len(out["say"].split()) <= 35


def test_the_summary_without_a_next_step_or_a_project(files):
    leftoff.save({"at": NOW - 3 * 3600, "why": "session end",
                  "focusedWindow": {"class": "chrome-youtube.com__-Default", "title": "Lecture 4", "workspace": "1"},
                  "windows": [], "herdrAgents": [], "focus": {"kind": "study", "reason": "Graphs", "topic": "Graphs"}})
    assert leftoff.summary(now=NOW)["say"] == "You left off in youtube.com on Lecture 4, about 3 hours ago."


def test_no_snapshot_yet(files):
    assert leftoff.summary(now=NOW)["snapshot"] is None


@pytest.mark.parametrize("seconds,words", [(30, "just now"), (600, "10 minutes ago"), (4000, "about an hour ago"),
                                           (5 * 3600, "about 5 hours ago"), (100_000, "yesterday"),
                                           (3 * 86400, "3 days ago")])
def test_ago(seconds, words):
    assert leftoff.ago(seconds) == words


def test_reopen_launches_what_is_missing_and_closes_nothing(files, monkeypatch):
    leftoff.save({"at": NOW, "why": "x", "focusedWindow": None, "herdrAgents": [], "windows": [
        {"class": "code", "title": "a", "workspace": "2"},
        {"class": "code", "title": "b", "workspace": "2"},                       # once per app
        {"class": "chrome-youtube.com__-Default", "title": "YouTube", "workspace": "3"},
        {"class": "org.gnome.Nautilus", "title": "Files", "workspace": "special:scratch"},
        {"class": "firefox", "title": "Docs", "workspace": "1"},
        {"class": "mystery", "title": "?", "workspace": "4"},
        {"class": "auren-mascot", "title": "", "workspace": "1"},
    ]})
    monkeypatch.setattr(desktop, "windows", lambda: [{"class": "firefox"}])
    launched = []

    def launch(app, workspace=None, follow=True):
        launched.append((app, workspace, follow))
        if app in ("code", "youtube", "nautilus"):
            return f"opened {app}"
        raise desktop.DesktopError(f"no installed app called '{app}'")
    monkeypatch.setattr(desktop, "launch_app", launch)
    monkeypatch.setattr(desktop, "close_window", lambda *a: pytest.fail("reopen closed a window"))
    out = leftoff.reopen()
    assert out == {"opened": ["opened code", "opened youtube", "opened nautilus"], "failed": ["mystery"],
                   "alreadyOpen": ["firefox"]}
    assert ("code", "2", False) in launched and ("nautilus", None, False) in launched     # not into a special
    assert not [a for a in launched if "auren" in a[0]]
