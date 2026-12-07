"""Focus Lock's engine (focus.py): the grace bank, sessions, tamper, restart, the phone's messages and the
desktop gate. Every time is a fake clock's: nothing here waits on the wall clock."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime

import pytest

from auren import focus, tools
from auren.brain import prompt

DAY1 = datetime(2026, 12, 7, 10, 0).timestamp()
DAY2 = datetime(2026, 12, 8, 0, 0, 30).timestamp()


class Clock:
    def __init__(self, t: float = DAY1):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, s: float) -> None:
        self.t += s


class Conn:
    def __init__(self, control: bool = False, device: str = "p1"):
        self.control, self.device, self.sent = control, {"id": device}, []

    def send(self, msg: dict) -> None:
        self.sent.append(msg)


class Hub:
    def __init__(self, *conns):
        self.conns, self.daemon = set(conns), None
        self.broadcasts = []

    def broadcast(self, msg: dict) -> None:
        self.broadcasts.append(msg)
        for c in list(self.conns):
            c.send(msg)


class Daemon:
    """What the engine reaches on the daemon: the hub and the state file."""
    def __init__(self, hub=None):
        self.phone, self.refreshed = hub, 0

    def _refresh_state(self) -> None:
        self.refreshed += 1


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def make(tmp_path, clock, monkeypatch):
    monkeypatch.setattr(focus, "STUDY_LOG", tmp_path / "study.jsonl")
    monkeypatch.setattr(focus, "NOTES", tmp_path / "notes")

    def make(daemon=None, path=None):
        e = focus.Engine(daemon, clock=clock, path=path or tmp_path / "focus.json", gate=False)
        e.speak = said(e)                       # lines are recorded, not spoken (speak() has its own tests)
        e._leftoff = lambda *a: _nothing()      # no snapshot of the real desktop
        return e
    return make


async def _nothing():
    return None


def said(e):
    e.lines = []

    async def speak(text, note=None, ttl=600):
        e.lines.append((text, note))
        return "said"

    def record(text, note=None, ttl=600):
        e.lines.append((text, note))           # recorded at once: a test calling the engine has no loop
        return speak(text, note, ttl)
    return record


# --- the bank --------------------------------------------------------------------------------------------

def test_each_day_starts_with_at_least_fifteen_minutes_and_earned_minutes_carry_over(make, clock):
    e = make()
    assert e.floor() is True and e.data["bank"] == 900
    e.data["bank"] = 120
    assert e.floor() is False and e.data["bank"] == 120          # the same day: no top-up
    clock.t = DAY2
    assert e.floor() is True and e.data["bank"] == 900
    e.data["bank"] = 2400
    clock.t = DAY2 + 86400
    e.floor()
    assert e.data["bank"] == 2400                                 # above the floor: kept


def test_grace_is_deducted_up_front_one_at_a_time_and_whole_minutes_only(make, clock):
    e = make()
    e.start(25, "DBMS assignment")
    s = e.grace(3)
    assert e.data["bank"] == 900 - 180 and s["graceUntil"] == clock.t + 180
    with pytest.raises(focus.FocusError, match="one at a time"):
        e.grace(1)
    clock.advance(181)
    e.tick()
    assert s["graceUntil"] == 0 and s["graceUsed"] == pytest.approx(180)
    for bad in (0, 6, 2.5, True, "3"):
        with pytest.raises(focus.FocusError, match="1 to 5 whole minutes"):
            e.grace(bad)


def test_grace_is_capped_by_the_bank(make, clock):
    e = make()
    e.start(25, "x")
    e.data["bank"] = 150                                          # 2.5 minutes: 2 whole ones
    with pytest.raises(focus.FocusError, match="only 2 grace minutes"):
        e.grace(3)
    e.grace(2)
    assert e.data["bank"] == 30
    clock.advance(120)
    e.tick()
    with pytest.raises(focus.FocusError, match="No grace minutes left"):
        e.grace(1)


def test_grace_never_runs_past_the_session_but_is_deducted_in_full(make, clock):
    e = make()
    s = e.start(25, "x")
    clock.t = s["endsAt"] - 60
    e.grace(5)
    assert s["graceUntil"] == s["endsAt"] and e.data["bank"] == 900 - 300


def test_ending_grace_early_refunds_the_unused_whole_minutes(make, clock):
    e = make()
    s = e.start(25, "x")
    e.grace(5)
    clock.advance(70)                                             # 230 s unused: 3 whole minutes back
    assert e.grace_end() == 180
    assert e.data["bank"] == 900 - 300 + 180
    assert s["graceUntil"] == 0 and s["graceUsed"] == pytest.approx(70)
    with pytest.raises(focus.FocusError, match="no grace is running"):
        e.grace_end()


def test_completed_focus_earns_a_minute_per_25_and_carries_the_rest(make, clock):
    e = make()
    s = e.start(60, "x")
    e.grace(3)
    clock.advance(180)
    clock.t = s["endsAt"]
    e.tick()
    rec = e.data["history"][-1]
    # 3600 - 180 s of grace = 3420 s of focus: two lots of 1500 (+120 s of grace), 420 s carried
    assert rec["status"] == "done" and rec["focusSeconds"] == 3420 and rec["gained"] == 120
    assert e.data["bank"] == 900 - 180 + 120 and e.data["earned"] == 420
    s = e.start(25, "x")
    clock.t = s["endsAt"]
    e.tick()
    assert e.data["history"][-1]["gained"] == 60 and e.data["earned"] == 420     # 420 + 1500 = 1920
    assert e.lines[-1][0] == ("Session complete. You finished 25 minutes and earned 1 grace minutes. "
                              "Your apps are open.")


def test_projection(make, clock):
    assert focus.projection(0, 25) == 1 and focus.projection(0, 24) == 0
    assert focus.projection(420, 60) == 2 and focus.projection(1499, 0) == 0 and focus.projection(1440, 1) == 1
    e = make()
    e.data["earned"] = 420
    s = e.start(60, "x")
    assert e.view()["projection"] == 2
    e.grace(5)                                                   # grace planned counts against it
    assert e.projected() == focus.projection(420, 55)
    s["status"] = "abandoned"
    assert e.projected() == 0


def test_history_keeps_the_last_fifty(make, clock):
    e = make()
    for _ in range(52):
        s = e.start(25, "x")
        clock.t = s["endsAt"]
        e.tick()
    assert len(e.data["history"]) == 50


# --- sessions ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("minutes,reason,why", [
    (20, "x", "at least 25"), (27, "x", "5-minute steps"), (245, "x", "25 to 240"), (25, "", "reason is required"),
    (25, "   ", "reason is required"), (25, None, "reason is required"), (25, "x" * 121, "at most 120"),
    ("60", "x", "whole minutes"), (25.5, "x", "whole minutes"),
])
def test_a_session_needs_25_minutes_in_steps_and_a_reason(make, minutes, reason, why):
    with pytest.raises(focus.FocusError, match=why):
        make().start(minutes, reason)


def test_a_valid_session_and_no_second_one(make, clock, tmp_path):
    e = make()
    s = e.start(240, "x" * 120, apps=["com.instagram.android", "com.android.dialer", "app.auren.phone",
                                         "com.instagram.android"])
    assert s["apps"] == ["com.instagram.android"]                  # never-locked ones dropped, once each
    assert s["endsAt"] - s["startedAt"] == 240 * 60 and s["undoUntil"] == clock.t + 10
    assert e.data["apps"] == ["com.instagram.android"]             # remembered for next time
    with pytest.raises(focus.FocusError, match="already running"):
        e.start(25, "y")
    assert make(path=tmp_path / "other.json").start(25.0, "float minutes from JSON")["minutes"] == 25


def test_the_remembered_apps_and_patterns_are_the_default_and_finance_apps_are_dropped(make):
    e = make()
    e.data["apps"] = ["com.reddit.frontpage", "com.bank.app"]
    e.finance.add("com.bank.app")
    s = e.start(25, "x")
    assert s["apps"] == ["com.reddit.frontpage"] and s["desktop"] == focus.DEFAULT_DESKTOP


def test_undo_only_within_ten_seconds_and_it_leaves_no_trace(make, clock):
    e = make()
    e.start(25, "mis-tap")
    e.grace(2)
    clock.advance(9.9)
    e.undo()
    assert e.session is None and e.data["history"] == [] and e.data["bank"] == 900   # its grace came back
    e.start(25, "meant it")
    clock.advance(10)
    with pytest.raises(focus.FocusError, match="10 seconds to undo have passed"):
        e.undo()
    assert e.session is not None


def test_extend_only_lengthens(make):
    e = make()
    s = e.start(25, "x")
    end = s["endsAt"]
    e.extend(5)
    e.extend(60)
    assert s["endsAt"] == end + 65 * 60
    for bad in (4, 61, -5, 0, "10"):
        with pytest.raises(focus.FocusError, match="5 to 60"):
            e.extend(bad)
    assert s["endsAt"] == end + 65 * 60


def test_nothing_ends_a_session_early(make):
    ours = [n for n in tools.TOOLS if "focus" in n or "study" in n]
    assert "focus_start" in ours and not [n for n in ours if re.search(r"(^|_)(stop|end|cancel|quit|unlock)(_|$)", n)]
    assert "I cannot end a session early. {remaining} minutes remain, or you can use grace for a moment." in prompt.FOCUS
    e = make()
    e.start(25, "x")
    out = asyncio.run(e.command("focus-stop", ""))
    assert out.startswith("usage:") and e.session is not None
    assert not hasattr(focus.Engine, "stop")


# --- tamper ----------------------------------------------------------------------------------------------

def test_phone_control_turned_off_abandons_the_session_with_no_credit(make, clock):
    phone = Conn(control=True)
    e = make(Daemon(Hub(phone)))
    s = e.start(25, "x", apps=["com.instagram.android"])
    assert s["enforced"] is True
    e.tick()
    phone.control = False
    clock.advance(1)
    e.tick()
    assert s["status"] == "abandoned"
    assert e.lines[-1][0] == ("Focus Lock ended because accessibility access was turned off. No grace minutes "
                              "were added.")
    bank = e.data["bank"]
    clock.t = s["endsAt"]
    e.tick()                                                       # it ran to its end on the desktop
    assert e.data["history"][-1]["status"] == "abandoned" and e.data["history"][-1]["gained"] == 0
    assert e.data["bank"] == bank and e.data["earned"] == 0
    assert not [line for line, _ in e.lines if line.startswith("Session complete")]


def test_the_phone_gone_for_more_than_two_minutes_abandons_it(make, clock):
    phone = Conn(control=True)
    hub = Hub(phone)
    e = make(Daemon(hub))
    s = e.start(60, "x", apps=["com.instagram.android"])
    hub.conns.clear()                                             # the socket dropped (not control.ready off)
    e.tick()
    clock.advance(119)
    e.tick()
    assert s["status"] == "active"
    back = Conn(control=False)                                    # reconnected, its control.ready not here yet
    hub.conns.add(back)
    clock.advance(1)
    e.tick()
    back.control = True                                           # it came back in time
    e.tick()
    hub.conns.clear()
    e.tick()
    clock.advance(120)
    e.tick()
    assert s["status"] == "active"                                # exactly 2 minutes: not yet
    clock.advance(1)
    e.tick()
    assert s["status"] == "abandoned"


def test_no_tamper_when_the_phone_never_enforced_or_locks_nothing(make, clock):
    hub = Hub()
    e = make(Daemon(hub))
    s = e.start(25, "x", apps=["com.instagram.android"])          # no phone connected: never enforced
    clock.advance(600)
    e.tick()
    assert s["status"] == "active" and s["enforced"] is False
    e.data["session"] = None
    phone = Conn(control=True)
    hub.conns.add(phone)
    s = e.start(25, "desktop only", apps=[])
    phone.control = False
    e.tick()
    clock.advance(300)
    e.tick()
    assert s["status"] == "active"


def test_downtime_does_not_count_as_the_phone_gone(make, clock, tmp_path):
    phone = Conn(control=True)
    e = make(Daemon(Hub(phone)))
    s = e.start(60, "x", apps=["com.instagram.android"])
    clock.advance(600)                                            # the daemon was down 10 minutes
    again = make(Daemon(Hub()))
    again.tick()
    clock.advance(119)
    again.tick()
    assert again.session["status"] == "active" and again.session["id"] == s["id"]


# --- restart --------------------------------------------------------------------------------------------

def test_a_restart_re_arms_the_session_and_credits_one_that_ended_meanwhile(make, clock, tmp_path):
    e = make()
    s = e.start(25, "x")
    e.grace(2)
    raw = json.loads((tmp_path / "focus.json").read_text())
    assert raw["session"]["id"] == s["id"] and set(raw) >= {"bank", "earned", "day", "apps", "desktop", "history"}
    again = make()
    assert again.session["id"] == s["id"] and again.in_grace()
    clock.t = s["endsAt"] + 3600                                  # it ended an hour ago, while the daemon was down
    again.tick()
    assert again.session is None and again.data["history"][-1]["status"] == "done"
    assert again.data["history"][-1]["focusSeconds"] == 1500 - 120 and again.data["bank"] == 900 - 120
    assert again.lines == []                                      # credited quietly: no "session complete" an hour late


def test_an_unreadable_file_starts_fresh(make, tmp_path):
    (tmp_path / "focus.json").write_text("{nope")
    e = make()
    assert e.session is None and e.data["desktop"] == focus.DEFAULT_DESKTOP
    (tmp_path / "focus.json").write_text(json.dumps({"bank": 1200.0, "session": {"no": "endsAt"}, "apps": "bad"}))
    e = make()
    assert e.data["bank"] == 1200 and e.session is None and e.data["apps"] == []


# --- the phone's messages ----------------------------------------------------------------------------------

def _send(hub, conn, msg):
    return asyncio.run(focus._on_focus(hub, conn, msg))


def test_the_phone_messages_are_acked_per_the_contract(make, clock):
    phone = Conn(control=True)
    hub = Hub(phone)
    e = make(Daemon(hub))
    hub.daemon = type("D", (), {"focus": e})()
    ok = _send(hub, phone, {"type": "focus.start", "id": "r1", "minutes": 60, "reason": "Finish the DBMS assignment",
                            "apps": ["com.instagram.android"], "kind": "focus", "topic": ""})
    assert ok == {"type": "ack", "id": "r1", "status": "ok"}
    again = _send(hub, phone, {"type": "focus.start", "id": "r1", "minutes": 60, "reason": "x"})
    assert again == {"type": "ack", "id": "r1", "status": "ok", "duplicate": True}
    busy = _send(hub, phone, {"type": "focus.start", "id": "r2", "minutes": 60, "reason": "x"})
    assert busy["status"] == "error: a Focus Lock session is already running"
    assert _send(hub, phone, {"type": "focus.attempt", "id": "a1", "pkg": "com.instagram.android"}) is None
    assert e.session["tries"] == 1
    assert _send(hub, phone, {"type": "focus.extend", "id": "r3", "minutes": 15})["status"] == "ok"
    assert _send(hub, phone, {"type": "focus.grace", "id": "r4", "minutes": 3})["status"] == "ok"
    assert _send(hub, phone, {"type": "focus.grace", "id": "r5", "minutes": 1})["status"].startswith("error: ")
    clock.advance(30)
    assert _send(hub, phone, {"type": "focus.grace.end", "id": "r6"})["status"] == "ok"
    assert e.data["bank"] == 900 - 180 + 120
    assert _send(hub, phone, {"type": "focus.undo", "id": "r7"})["status"].startswith("error: the 10 seconds")
    last = hub.broadcasts[-1]
    assert last["type"] == "focus.state" and last["active"] is True and last["tries"] == 1
    assert last["endsAt"] - last["startedAt"] == 75 * 60


def test_a_short_or_reasonless_start_is_refused(make):
    phone = Conn()
    hub = Hub(phone)
    hub.daemon = type("D", (), {"focus": make(Daemon(hub))})()
    assert _send(hub, phone, {"type": "focus.start", "id": "s1", "minutes": 20, "reason": "x"})["status"] == \
        "error: a session is at least 25 minutes"
    assert _send(hub, phone, {"type": "focus.start", "id": "s2", "minutes": 25, "reason": ""})["status"].startswith(
        "error: a reason is required")


def test_without_an_engine_the_phone_hears_so():
    hub = Hub()
    hub.daemon = None
    focus.ENGINE = None
    assert _send(hub, Conn(), {"type": "focus.grace", "id": "g", "minutes": 1})["status"] == \
        "error: Focus Lock isn't running on the PC"


def test_focus_state_has_the_contract_shape_and_goes_to_each_phone_as_it_connects(make, clock):
    hub = Hub()
    e = make(Daemon(hub))
    hub.daemon = type("D", (), {"focus": e})()
    idle = e.message()
    assert idle["active"] is False and "endsAt" not in idle and "id" not in idle
    assert idle["bank"] == {"seconds": 900, "earned": 0, "perUse": 300, "earnEvery": 1500}
    assert idle["defaults"]["minutes"] == [25, 60, 90] and "com.android.dialer" in idle["neverLock"]
    e.start(25, "x", apps=["com.instagram.android"])
    msg = e.message()
    assert {"active", "id", "kind", "reason", "topic", "startedAt", "endsAt", "now", "apps", "graceUntil",
            "undoUntil", "tries", "status", "bank", "projection", "defaults", "neverLock"} <= set(msg)
    assert "desktop" not in msg and "blocked" not in msg            # the desktop is the PC's own
    assert {"desktop", "blocked"} <= set(e.view(pc=True))
    late = Conn()
    focus._on_connect(hub, late)
    assert late.sent[-1]["type"] == "focus.state" and late.sent[-1]["active"] is True
    assert focus._on_connect in focus.ON_CONNECT


def test_every_change_reaches_the_state_file(make):
    d = Daemon(Hub())
    e = make(d)
    e.start(25, "x")
    e.grace(1)
    assert d.refreshed == 2


# --- auren-ctl -----------------------------------------------------------------------------------------------

def test_the_ctl_verbs(make, clock):
    e = make()
    assert asyncio.run(e.command("focus-start", "20 too short")) == "error: a session is at least 25 minutes"
    assert asyncio.run(e.command("focus-start", "30 Write the report")).startswith("started ")
    assert e.session["reason"] == "Write the report" and e.session["minutes"] == 30
    assert asyncio.run(e.command("focus-undo", "")) == "undone"
    asyncio.run(e.command("focus-start", "25 again"))
    assert asyncio.run(e.command("focus-grace", "many")).startswith("error: grace is 1 to 5")
    assert asyncio.run(e.command("focus-grace", "2")).startswith("grace until ")
    assert e.data["bank"] == 900 - 120


# --- the desktop gate -----------------------------------------------------------------------------------------

def W(cls, title, address="0xa", monitor=0, at=(100, 50), size=(800, 600)):
    return {"class": cls, "title": title, "address": address, "monitor": monitor, "at": list(at), "size": list(size)}


@pytest.mark.parametrize("window,label", [
    (W("chromium", "Lo-fi beats - YouTube - Chromium"), "YouTube"),
    (W("chrome-youtube.com__-Default", "YouTube"), "YouTube"),
    (W("chrome-www.youtube.com__-Default", "Some video"), "YouTube"),        # a web app, by its address
    (W("brave-browser", "(3) Home / X - Brave"), "X"),
    (W("chromium", 'Someone on X: "hello" / X'), "X"),
    (W("chromium", "r/python - Reddit"), "Reddit"),
    (W("firefox", "Prime Video: Watch movies — Mozilla Firefox"), "Prime Video"),
    (W("chromium", "Netflix"), "Netflix"),
    (W("chromium", "Exploring the X11 protocol - Chromium"), None),
    (W("chromium", "YouTubeDL notes - Chromium"), None),                    # a whole word only
    (W("chromium", "Docs - Chromium"), None),
    (W("chromium", "Index - Chromium"), None),
    (W("Alacritty", "youtube-dl https://youtube.com"), None),               # terminals never
    (W("com.mitchellh.ghostty", "reddit"), None),
    (W("code", "reddit_scraper.py - YouTube clone - Visual Studio Code"), None),    # editors never
    (W("dev.zed.zed", "Netflix"), None),
    (W("jetbrains-pycharm", "YouTube"), None),
    (W("auren-mascot", "YouTube"), None),                                    # Auren never
    (W("org.quickshell", "YouTube"), None),
    (W("chromium", ""), None),
    (W("mpv", "Reddit video.mp4 - mpv"), "Reddit"),
])
def test_desktop_patterns(window, label):
    assert focus.match(window, focus.DEFAULT_DESKTOP) == label


def test_a_browser_is_never_locked_by_its_class():
    assert focus.match(W("chromium", "Docs"), ["chromium", "/Docs/"]) == "Docs"
    assert focus.match(W("chromium", "News"), ["chromium"]) is None
    assert focus.match(W("chromium", "News"), ["/[unclosed/"]) is None       # a bad regex is skipped


def test_the_gate_blocks_counts_tries_and_lets_grace_through(make, clock):
    e = make()
    mons = [{"id": 0, "name": "eDP-1", "x": 0, "y": 0}, {"id": 1, "name": "HDMI-A-1", "x": 1920, "y": 0}]
    e.evaluate(W("chromium", "Video - YouTube"), mons)
    assert e.blocked is None                                        # no session: nothing is locked
    s = e.start(25, "x")
    e.evaluate(W("code", "main.py", address="0xc"), mons)
    e.evaluate(W("chromium", "Video - YouTube", address="0xb", monitor=1, at=(2000, 40)), mons)
    assert e.blocked == {"window": "YouTube", "class": "chromium", "title": "Video - YouTube", "address": "0xb",
                         "monitor": "HDMI-A-1", "x": 80, "y": 40, "w": 800, "h": 600}
    assert s["tries"] == 1 and e.last_ok == "0xc"
    e.evaluate(W("chromium", "Another - YouTube", address="0xb", monitor=1, at=(2000, 40)), mons)
    assert s["tries"] == 1                                          # the same window, a new title: the same try
    assert e.view(pc=True)["blocked"]["title"] == "Another - YouTube"
    e.grace(1)
    e.evaluate(W("chromium", "Another - YouTube", address="0xb"), mons)
    assert e.blocked is None and e.view(pc=True)["blocked"] is None
    clock.advance(61)
    e.tick()
    e.evaluate(W("chromium", "Another - YouTube", address="0xb", monitor=1, at=(2000, 40)), mons)
    assert e.blocked is not None and s["tries"] == 1                # locked again at once; not a new try
    e.evaluate(W("code", "main.py", address="0xc"), mons)
    e.evaluate(W("chromium", "Another - YouTube", address="0xb"), mons)
    assert s["tries"] == 2


def test_not_now_goes_back_to_the_last_window_that_was_not_blocked(make, monkeypatch):
    from auren.hands import desktop
    sent = []
    monkeypatch.setattr(desktop, "dispatch", sent.append)
    e = make()
    e.last_ok = "0xc"
    assert e.not_now() == "back to the last window"
    assert sent == ['hl.dsp.focus({ window = "address:0xc" })']

    def gone(lua):
        sent.append(lua)
        if "address" in lua:
            raise desktop.DesktopError("no such window")
    monkeypatch.setattr(desktop, "dispatch", gone)
    assert e.not_now() == "back to the previous workspace"
    assert sent[-1] == 'hl.dsp.focus({ workspace = "previous" })'


# --- study ---------------------------------------------------------------------------------------------------

def test_a_study_session_checks_in_at_each_25_minute_mark_once(make, clock):
    e = make()
    s = e.start(90, "Graph algorithms", kind="study", topic="Graph algorithms")
    clock.advance(1499)
    e.tick()
    assert e.lines == []
    clock.advance(1)
    e.tick()
    e.tick()
    assert [t for t, _ in e.lines] == ["You have been at this for 25 minutes. Want a short break, or keep going?"]
    assert "focus_grace" in e.lines[0][1]
    clock.t = s["startedAt"] + 3000
    e.tick()
    assert e.lines[-1][0] == "You have been at this for 50 minutes. Want a short break, or keep going?"
    clock.t = s["endsAt"]
    e.tick()
    line, note = e.lines[-1]
    assert line.endswith("Good work. Before we close out, what did you learn in this session?")
    assert "study_save_recap" in note and "'Graph algorithms'" in note
    log = [json.loads(x) for x in focus.STUDY_LOG.read_text().splitlines()]
    assert log == [{"at": s["endsAt"], "kind": "session", "topic": "Graph algorithms", "minutes": 90, "status": "done"}]


def test_no_check_in_right_before_the_end(make, clock):
    e = make()
    s = e.start(50, "Topic", kind="study", topic="Topic")
    clock.t = s["startedAt"] + 1500
    e.tick()
    clock.t = s["endsAt"] - 30                                     # the 50-minute mark isn't before the end
    e.tick()
    assert len([t for t, _ in e.lines if t.startswith("You have been")]) == 1


def test_the_recap_is_appended_to_the_topic_note_and_the_log(make):
    first = focus.save_recap("Graph algorithms", "- BFS finds shortest paths in unweighted graphs",
                             now=datetime(2026, 12, 7, 11, 0).timestamp())
    second = focus.save_recap("Graph algorithms", "- Dijkstra needs non-negative weights",
                              now=datetime(2026, 12, 8, 9, 30).timestamp())
    assert first == second == focus.NOTES / "Graph algorithms.md"
    assert first.read_text() == ("# Graph algorithms\n\n## 2026-12-07 11:00\n\n- BFS finds shortest paths in "
                                 "unweighted graphs\n\n## 2026-12-08 09:30\n\n- Dijkstra needs non-negative weights\n")
    log = [json.loads(x) for x in focus.STUDY_LOG.read_text().splitlines()]
    assert [r["kind"] for r in log] == ["recap", "recap"] and log[0]["file"] == str(first)
    assert focus.save_recap("../../etc/passwd", "x").parent == focus.NOTES       # no way out of the folder
    with pytest.raises(focus.FocusError):
        focus.save_recap("Topic", "  ")


def test_study_stats(make):
    now = datetime(2026, 12, 7, 12, 0).timestamp()
    focus.STUDY_LOG.parent.mkdir(parents=True, exist_ok=True)
    focus.STUDY_LOG.write_text("\n".join(json.dumps(r) for r in [
        {"at": now - 8 * 86400, "kind": "session", "topic": "Old", "minutes": 50, "status": "done"},
        {"at": now - 3600, "kind": "session", "topic": "Graphs", "minutes": 50, "status": "done"},
        {"at": now - 1800, "kind": "session", "topic": "DBMS", "minutes": 25, "status": "done"},
        {"at": now - 900, "kind": "session", "topic": "Graphs", "minutes": 90, "status": "abandoned"},
        {"at": now - 60, "kind": "recap", "topic": "Graphs", "text": "x"},
    ]) + "\nnot json\n")
    assert focus.study_stats(7, now=now) == {"days": 7, "sessions": 3, "minutes": 75, "recaps": 1,
                                             "byTopic": {"Graphs": 50, "DBMS": 25}}


# --- speaking ------------------------------------------------------------------------------------------------

class Voice:
    """A daemon's speaking side: clear or not, Blindfold, and what say() was asked."""
    def __init__(self, clear=True, blindfold=False, ends="finished"):
        self.busy, self.clear, self.said, self.ends = asyncio.Lock(), clear, [], ends
        self.tools = type("T", (), {"blindfold": blindfold})()
        self._earlier, self._played, self.phone = (), True, None

    def proactive_clear(self):
        return self.clear and not self.busy.locked()

    def proactive_clear_locked(self):
        return self.clear

    async def say(self, text, watch=None):
        self.said.append(text)
        return self.ends


class Quiet:
    def __init__(self, reasons):
        self._reasons = list(reasons)

    def reasons(self):
        return self._reasons.pop(0) if self._reasons else []

    def first(self, only):
        return None


def _engine(tmp_path, daemon, quiet):
    return focus.Engine(daemon, clock=Clock(), path=tmp_path / "f.json", quiet=quiet, gate=False)


def test_a_line_is_said_once_the_quiet_rules_allow_and_the_brain_is_told(tmp_path, monkeypatch):
    monkeypatch.setattr(focus, "SPEAK_RETRY", 0.001)
    d = Voice()
    e = _engine(tmp_path, d, Quiet([["do not disturb"], ["screen locked"], []]))
    assert asyncio.run(e.speak("Session complete.", note="told")) == "said"
    assert d.said == ["Session complete."] and d._earlier == ("told",)


def test_blindfold_says_nothing(tmp_path):
    d = Voice(blindfold=True)
    assert asyncio.run(_engine(tmp_path, d, Quiet([])).speak("x")) == "blindfold"
    assert d.said == [] and d._earlier == ()


def test_a_line_never_clear_is_dropped_after_its_time(tmp_path, monkeypatch):
    monkeypatch.setattr(focus, "SPEAK_RETRY", 0.001)
    d = Voice(clear=False)
    assert asyncio.run(_engine(tmp_path, d, Quiet([])).speak("x", ttl=0.01)) == "dropped"
    assert d.said == []


def test_a_line_cut_off_by_a_quiet_rule_is_tried_again(tmp_path, monkeypatch):
    monkeypatch.setattr(focus, "SPEAK_RETRY", 0.001)
    d = Voice(ends="quiet")
    e = _engine(tmp_path, d, Quiet([]))

    async def go():
        task = asyncio.create_task(e.speak("x", ttl=5))
        while len(d.said) < 2:
            await asyncio.sleep(0)
        d.ends = "finished"
        return await task
    assert asyncio.run(go()) == "said" and len(d.said) >= 2


def test_run_needs_the_daemon():
    focus.ENGINE = None
    with pytest.raises(focus.FocusError, match="isn't running"):
        focus.run(lambda e: e.view())
    assert focus.call_phone("apps.list")["ok"] is False


def test_words():
    assert focus.minute_word(1) == "minute" and focus.minute_word(2) == "minutes"
    assert [focus.ordinal(n) for n in (1, 2, 3, 4, 11, 12, 13, 21, 22, 101)] == \
        ["1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "101st"]
    assert focus.remaining_words(0) == "no time" and focus.remaining_words(30) == "under a minute"
    assert focus.remaining_words(61) == "2 minutes" and focus.remaining_words(3900) == "1 hour 5 minutes"
    assert focus.remaining_words(7200) == "2 hours"
