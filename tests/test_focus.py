"""Focus Lock's engine (focus.py): the grace bank, sessions, tamper, restart, the phone's messages and the
desktop gate. Every time is a fake clock's: nothing here waits on the wall clock."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime

import pytest

from auren import focus, phone_server, tools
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
    """What the engine reaches on the daemon: the hub and the state file (and what a real Hub asks of it)."""
    def __init__(self, hub=None):
        self.phone, self.refreshed, self.focus = hub, 0, None

    def _refresh_state(self) -> None:
        self.refreshed += 1

    def _origin(self):
        return None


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

def test_phone_control_turned_off_abandons_the_session_at_once_with_no_credit(make, clock):
    d = Daemon()
    hub = d.phone = phone_server.Hub(d)
    e = d.focus = make(d)
    a, b = (phone_server.Conn(None, {"id": i, "name": i}) for i in ("a", "b"))
    hub.conns |= {a, b}

    async def control(conn, on):
        await hub.request(conn, {"type": "control.ready", "on": on})
    asyncio.run(control(a, True))
    asyncio.run(control(b, True))
    s = e.start(25, "x", apps=["com.instagram.android"])
    assert s["enforced"] is True and focus._on_control in phone_server.ON_CONTROL
    asyncio.run(control(a, False))                                # b still has it on: abandoned all the same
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


def test_phone_control_turned_off_stays_pending_until_its_abandonment_is_saved(make, clock, monkeypatch):
    phone = Conn(control=True)
    e = make(Daemon(Hub(phone)))
    s = e.start(60, "x", apps=["com.instagram.android"])
    e.control_changed("p1", True)
    real_save = e.save

    def full():
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(e, "save", full)
    with pytest.raises(focus.FocusError, match="couldn't save"):
        e.control_changed("p1", False)
    assert e.session["status"] == "active"                        # not saved: not kept
    with pytest.raises(focus.FocusError, match="couldn't save"):
        e.control_changed("p1", True)                             # control back on: the shutdown still counts
    assert e.session["status"] == "active"
    clock.advance(5)
    with pytest.raises(focus.FocusError):
        e.tick()
    monkeypatch.setattr(e, "save", real_save)
    e.tick()                                                      # tried again: saved now
    assert e.session["status"] == "abandoned"
    assert json.loads(e.path.read_text())["session"]["status"] == "abandoned"
    clock.t = s["endsAt"]
    e.tick()
    assert e.data["history"][-1]["gained"] == 0


def test_a_pending_shutdown_is_settled_before_the_end_is_credited(make, clock, monkeypatch):
    e = make(Daemon(Hub(Conn(control=True))))
    s = e.start(25, "x", apps=["com.instagram.android"])
    e.control_changed("p1", True)
    real_save = e.save
    monkeypatch.setattr(e, "save", lambda: (_ for _ in ()).throw(OSError(5, "I/O error")))
    with pytest.raises(focus.FocusError):
        e.control_changed("p1", False)
    monkeypatch.setattr(e, "save", real_save)
    clock.t = s["endsAt"] + 2                                       # no tick until past the end
    e.tick()
    rec = e.data["history"][-1]
    assert rec["status"] == "abandoned" and rec["gained"] == 0 and e.data["earned"] == 0


@pytest.mark.parametrize("gone_for,status", [(120.5, "abandoned"), (119.5, "done")])
def test_the_two_minutes_run_from_the_moment_the_phone_left(make, clock, gone_for, status):
    phone = Conn(control=True)
    hub = Hub(phone)
    e = make(Daemon(hub))
    hub.daemon = type("D", (), {"focus": e})()
    s = e.start(25, "x", apps=["com.instagram.android"])
    clock.t = s["endsAt"] - 130
    e.tick()
    clock.t = s["endsAt"] - gone_for
    hub.conns.discard(phone)                                       # its socket closed (phone_server's finally)
    for hook in phone_server.ON_DISCONNECT:
        hook(hub, phone)
    clock.t = s["endsAt"] + 0.7                                    # the first tick after it is late
    e.tick()
    assert e.data["history"][-1]["status"] == status
    assert focus._on_disconnect in phone_server.ON_DISCONNECT


def test_a_phone_back_before_two_minutes_is_not_tamper(make, clock):
    phone = Conn(control=True)
    hub = Hub(phone)
    e = make(Daemon(hub))
    s = e.start(25, "x", apps=["com.instagram.android"])
    clock.t = s["endsAt"] - 300
    hub.conns.discard(phone)
    e.phone_left(phone)
    clock.advance(60)
    hub.conns.add(phone)                                           # back
    e.tick()
    clock.t = s["endsAt"] - 100
    hub.conns.discard(phone)
    e.phone_left(phone)                                            # gone again: the clock starts over
    clock.t = s["endsAt"]
    e.tick()
    assert e.data["history"][-1]["status"] == "done"


def test_only_a_phone_that_had_control_on_turning_it_off_is_tamper(make, clock):
    phone = Conn(control=True)
    e = make(Daemon(Hub(phone)))
    s = e.start(25, "x", apps=["com.instagram.android"])
    e.control_changed("new", False)                               # a phone never heard with it on
    assert s["status"] == "active"
    e.control_changed("p1", True)
    e.control_changed("p1", False)
    assert s["status"] == "abandoned"
    desk = make(Daemon(Hub()), path=e.path.with_name("desk.json"))
    d = desk.start(25, "desktop only", apps=[])
    desk.control_changed("p1", True)
    desk.control_changed("p1", False)                             # it locks nothing on the phone
    assert d["status"] == "active" and d["enforced"] is False


def test_a_phone_gone_before_the_end_is_settled_before_credit(make, clock):
    hub = Hub(Conn(control=True))
    e = make(Daemon(hub))
    s = e.start(25, "x", apps=["com.instagram.android"])
    hub.conns.clear()
    clock.t = s["endsAt"] - 121                                    # gone from here
    e.tick()
    clock.t = s["endsAt"] + 30                                     # the next tick is past the end (a stall)
    e.tick()
    rec = e.data["history"][-1]
    assert rec["status"] == "abandoned" and rec["gained"] == 0 and e.data["earned"] == 0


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


def _with_session(**bad) -> bytes:
    s = {"id": "f00d1234", "kind": "focus", "reason": "x", "topic": "", "startedAt": DAY1, "endsAt": DAY1 + 1500,
         "apps": [], "desktop": [], "graceUntil": 0, "graceUsed": 0, "tries": 0, "status": "active",
         "undoUntil": DAY1 + 10, "graceStart": 0, "graceSpent": 0, "checkins": 0, "enforced": False, "minutes": 25}
    return json.dumps({"bank": 900, "session": {**s, **bad}}).encode()


@pytest.mark.parametrize("bad", [b"{nope", b"[]", b'{"bank": "lots"}', b'{"bank": 1200, "apps": "bad"}',
                                 b'{"session": {"no": "endsAt"}}', b"\xff\xfe",
                                 b'{"bank": 1e400}', b'{"bank": NaN}', b'{"earned": -Infinity}', b'{"bank": -60}',
                                 b'{"bank": 1' + b"0" * 400 + b"}", _with_session(endsAt=float("nan")),
                                 _with_session(graceUntil=1e400), _with_session(tries=-1)])
def test_a_bad_file_is_kept_and_nothing_is_saved_or_sent_until_it_reads(make, clock, tmp_path, bad):
    f = tmp_path / "focus.json"
    f.write_bytes(bad)
    phone = Conn(control=True)
    hub = Hub(phone)
    e = make(Daemon(hub))
    hub.daemon = type("D", (), {"focus": e})()
    assert e.broken and (tmp_path / f"focus.json.bad-{int(clock.t)}").read_bytes() == bad
    with pytest.raises(focus.FocusError, match="saved state couldn't be read"):
        e.start(25, "x")
    assert _send(hub, phone, {"type": "focus.grace", "id": "g", "session": "f00d1234", "minutes": 1})["status"] \
        .startswith("error: Focus Lock's saved state couldn't be read")
    assert asyncio.run(e.command("focus-start", "25 x")).startswith("error: Focus Lock's saved state")
    e.tick()
    clock.advance(31)
    e.tick()
    focus._on_connect(hub, phone)
    assert f.read_bytes() == bad and hub.broadcasts == [] and phone.sent == []      # no "nothing running" sent
    assert e.view(pc=True) == {"error": e.broken}
    f.write_text(json.dumps({"bank": 1200, "earned": 30}))                          # fixed by hand
    e.tick()
    assert e.broken                                                                 # not read again yet
    clock.advance(31)
    e.tick()
    assert e.broken is None and e.data["bank"] == 1200 and hub.broadcasts[-1]["bank"]["seconds"] == 1200
    e.start(25, "x")
    assert json.loads(f.read_text())["session"]["reason"] == "x"


def test_a_file_that_cannot_be_read_is_never_written_over(make, clock, tmp_path, monkeypatch):
    f = tmp_path / "focus.json"
    f.write_text(json.dumps({"bank": 4000}))
    real_read, real_copy = focus.Path.read_bytes, focus.shutil.copyfile

    def read_bytes(path):
        if path == f:
            raise PermissionError(13, "Permission denied")        # injected: whatever the test runs as
        return real_read(path)

    def copyfile(src, dst):
        if src == f:
            raise PermissionError(13, "Permission denied")
        return real_copy(src, dst)
    monkeypatch.setattr(focus.Path, "read_bytes", read_bytes)
    monkeypatch.setattr(focus.shutil, "copyfile", copyfile)
    e = make()
    assert e.broken and "Permission denied" in e.broken and "couldn't be copied" in e.broken
    with pytest.raises(focus.FocusError):
        e.save()
    with pytest.raises(focus.FocusError):
        e.start(25, "x")
    monkeypatch.undo()
    assert json.loads(f.read_text()) == {"bank": 4000}
    f.unlink()
    assert make().broken is None                                   # only a missing file is a first run


def test_a_change_that_cannot_be_saved_is_not_kept_or_sent(make, clock, monkeypatch):
    phone = Conn()
    hub = Hub(phone)
    d = Daemon(hub)
    e = make(d)
    hub.daemon = type("D", (), {"focus": e})()
    s = e.start(25, "x")
    before, sent, refreshed = json.loads(json.dumps(e.data)), len(hub.broadcasts), d.refreshed

    def full():
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(e, "save", full)
    with pytest.raises(focus.FocusError, match="couldn't save its state .No space left on device.; nothing changed"):
        e.grace(2)
    assert _send(hub, phone, {"type": "focus.extend", "id": "x1", "session": s["id"], "minutes": 5})["status"].startswith(
        "error: Focus Lock couldn't save")
    assert e.data == before and e.session["id"] == s["id"] and not e.in_grace()
    assert len(hub.broadcasts) == sent and d.refreshed == refreshed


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
    sid = e.session["id"]
    assert _send(hub, phone, {"type": "focus.extend", "id": "r3", "session": sid, "minutes": 15})["status"] == "ok"
    assert _send(hub, phone, {"type": "focus.grace", "id": "r4", "session": sid, "minutes": 3})["status"] == "ok"
    assert _send(hub, phone, {"type": "focus.grace", "id": "r5", "session": sid, "minutes": 1})["status"] \
        .startswith("error: ")
    clock.advance(30)
    assert _send(hub, phone, {"type": "focus.grace.end", "id": "r6", "session": sid})["status"] == "ok"
    assert e.data["bank"] == 900 - 180 + 120
    assert _send(hub, phone, {"type": "focus.undo", "id": "r7", "session": sid})["status"].startswith(
        "error: the 10 seconds")
    last = hub.broadcasts[-1]
    assert last["type"] == "focus.state" and last["active"] is True and last["tries"] == 1
    assert last["endsAt"] - last["startedAt"] == 75 * 60


def test_a_request_for_a_session_that_has_ended_is_refused(make, clock):
    phone = Conn()
    hub = Hub(phone)
    e = make(Daemon(hub))
    hub.daemon = type("D", (), {"focus": e})()
    s = e.start(25, "x")
    for kind, extra in (("focus.undo", {}), ("focus.grace", {"minutes": 1}), ("focus.grace.end", {}),
                        ("focus.extend", {"minutes": 5})):
        ack = _send(hub, phone, {"type": kind, "id": kind, "session": "0ld5e551", **extra})
        assert ack["status"] == "error: that session has ended", kind
    assert asyncio.run(e.command("focus-undo", "0ld5e551")) == "error: that session has ended"
    assert asyncio.run(e.command("focus-grace", "1 0ld5e551")) == "error: that session has ended"
    assert asyncio.run(e.command("focus-grace", f"1 {s['id']}")).startswith("grace until ")
    assert _send(hub, phone, {"type": "focus.grace.end", "id": "e1", "session": s["id"]})["status"] == "ok"
    clock.t = s["endsAt"] + 1                                      # no tick since its end
    ack = _send(hub, phone, {"type": "focus.extend", "id": "late", "session": s["id"], "minutes": 30})
    assert ack["status"] == "error: that session has ended"
    assert e.session is None and e.data["history"][-1]["id"] == s["id"]      # it can't be revived


def test_a_request_settles_what_time_already_decided(make, clock):
    e = make()
    s = e.start(25, "x")
    e.grace(2)
    clock.advance(150)                                             # it ran out 30 s ago; no tick since
    e.grace(1)
    assert s["graceUsed"] == pytest.approx(120) and s["graceStart"] == clock.t
    clock.t = s["endsAt"] + 5
    with pytest.raises(focus.FocusError, match="no session is running"):
        e.extend(10)
    assert e.session is None and e.data["history"][-1]["status"] == "done"


def test_midnight_is_saved_and_sent_once_whatever_looks_first(make, clock, tmp_path):
    hub = Hub()
    e = make(Daemon(hub))
    s = e.start(25, "x")
    e.grace(5)
    clock.t = s["endsAt"]
    e.tick()
    assert e.data["bank"] == 600
    clock.t = DAY2
    assert e.view()["bank"]["seconds"] == 600                      # a look changes nothing
    e.tick()
    assert hub.broadcasts[-1]["bank"]["seconds"] == 900
    assert json.loads((tmp_path / "focus.json").read_text())["bank"] == 900


def test_a_phone_request_without_its_session_is_refused(make, clock):
    phone = Conn(control=True)
    hub = Hub(phone)
    e = make(Daemon(hub))
    hub.daemon = type("D", (), {"focus": e})()
    e.start(25, "x")
    e.grace(1)
    for kind, extra in (("focus.grace.end", {}), ("focus.undo", {}), ("focus.extend", {"minutes": 5}),
                        ("focus.grace", {"minutes": 1})):
        before = json.loads(json.dumps(e.data))
        for missing in ({}, {"session": ""}, {"session": None}):
            ack = _send(hub, phone, {"type": kind, "id": kind + str(missing), **missing, **extra})
            assert ack["status"] == "error: the request doesn't say which session it's for", kind
        assert e.data == before, kind                              # nothing done
    assert asyncio.run(e.command("focus-undo", "")) == "undone"   # the desktop's own verbs may leave it out


def test_a_phone_with_phone_control_off_cannot_start_a_session(make):
    off, on = Conn(control=False, device="p1"), Conn(control=True, device="p2")
    hub = Hub(off, on)
    e = make(Daemon(hub))
    hub.daemon = type("D", (), {"focus": e})()
    start = {"type": "focus.start", "minutes": 25, "reason": "x", "apps": ["com.instagram.android"]}
    assert _send(hub, off, {**start, "id": "s1"})["status"] == \
        "error: Phone control is off on this phone: turn it on to start Focus Lock"
    assert e.session is None
    assert _send(hub, on, {**start, "id": "s2"})["status"] == "ok" and e.session["enforced"] is True


def test_a_short_or_reasonless_start_is_refused(make):
    phone = Conn(control=True)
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
    e.rollover()                                                     # the day's floor (the first tick does it)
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
    d = Daemon(Hub())
    e = make(d)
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
    e.evaluate(W("chromium", "Another - YouTube", address="0xb", monitor=1, at=(2000, 40)), mons)
    assert e.view(pc=True)["blocked"] is None                       # let through during grace
    refreshed = d.refreshed
    clock.advance(61)
    e.tick()                                                        # grace ends: no new window event
    assert d.refreshed > refreshed and e.view(pc=True)["blocked"]["x"] == 80
    assert s["tries"] == 1                                          # locked again at once; not a new try
    e.grace(1)
    e.evaluate(W("chromium", "Third - YouTube", address="0xd"), mons)
    assert s["tries"] == 1                                          # opened during grace: not a try
    e.grace_end()
    assert e.view(pc=True)["blocked"]["address"] == "0xd"
    e.evaluate(W("code", "main.py", address="0xc"), mons)
    e.evaluate(W("chromium", "Another - YouTube", address="0xb"), mons)
    assert s["tries"] == 2


def test_what_the_gate_covers_does_not_wait_for_the_try_count_to_save(make, clock, monkeypatch):
    d = Daemon(Hub())
    e = make(d)
    mons = [{"id": 0, "name": "eDP-1", "x": 0, "y": 0}]
    e.start(25, "x")
    monkeypatch.setattr(e, "save", lambda: (_ for _ in ()).throw(OSError(28, "No space left on device")))
    refreshed = d.refreshed
    e.evaluate(W("chromium", "Video - YouTube"), mons)
    assert e.view(pc=True)["blocked"]["window"] == "YouTube" and d.refreshed == refreshed + 1
    assert e.session["tries"] == 0                                  # the try isn't counted: it couldn't be saved
    e.evaluate(W("code", "main.py", address="0xc"), mons)
    assert e.view(pc=True)["blocked"] is None and d.refreshed == refreshed + 2      # and it lets go


def test_the_overlay_is_back_when_grace_ends_without_waiting_for_a_tick(make, clock):
    d = Daemon(Hub())
    e = make(d)
    mons = [{"id": 0, "name": "eDP-1", "x": 0, "y": 0}]

    async def go():
        e.loop = asyncio.get_running_loop()                          # no _run: nothing ticks
        e.start(25, "x")
        e.evaluate(W("chromium", "Video - YouTube"), mons)
        g = e.grace(1)
        assert e.view(pc=True)["blocked"] is None and e._wake is not None
        assert e._wake.when() - e.loop.time() == pytest.approx(60, abs=0.5)
        clock.t = g["graceUntil"] - 0.05
        e._arm()                                                     # as if armed 50 ms before the end
        clock.t = g["graceUntil"]
        refreshed = d.refreshed
        await asyncio.sleep(0.3)
        return refreshed
    refreshed = asyncio.run(asyncio.wait_for(go(), 5))
    assert not e.in_grace() and d.refreshed > refreshed
    assert e.view(pc=True)["blocked"]["window"] == "YouTube"


def test_the_gate_looks_at_once_when_it_starts(make, monkeypatch):
    monkeypatch.setattr(focus, "GATE_POLL", 3600)                  # no poll would come in time
    mons = [{"id": 0, "name": "eDP-1", "x": 0, "y": 0}]
    monkeypatch.setattr(focus, "_active", lambda: (W("chromium", "Video - YouTube"), mons))
    e = make(Daemon(Hub()))
    e._gate_on = True

    async def no_events():
        return None
    monkeypatch.setattr(e, "_events", no_events)

    async def go():
        e.loop = asyncio.get_running_loop()
        s = e.start(25, "x")
        for _ in range(200):
            if e.blocked:
                break
            await asyncio.sleep(0.005)
        e._gate.cancel()
        return s
    s = asyncio.run(asyncio.wait_for(go(), 5))
    assert e.blocked["window"] == "YouTube" and s["tries"] == 1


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
    s["endsAt"] += 60                                              # 51 minutes (as if extended by one)
    clock.t = s["startedAt"] + 1500
    e.tick()
    clock.t = s["startedAt"] + 3000                                # the 50-minute mark, a minute from the end
    e.tick()
    assert s["checkins"] == 2
    assert len([t for t, _ in e.lines if t.startswith("You have been")]) == 1


def test_a_study_log_that_cannot_be_written_costs_neither_the_recap_question_nor_the_snapshot(
        make, clock, monkeypatch, tmp_path):
    (tmp_path / "a-folder").mkdir()
    monkeypatch.setattr(focus, "STUDY_LOG", tmp_path / "a-folder")  # appending to it fails
    e = make()
    snaps = []
    e._leftoff = lambda why, s=None: (snaps.append(why), _nothing())[1]
    s = e.start(25, "Topic", kind="study", topic="Topic")
    clock.t = s["endsAt"]
    e.tick()
    assert e.data["history"][-1]["status"] == "done" and snaps == ["session end"]
    assert e.lines[-1][0].endswith("what did you learn in this session?")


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
    def __init__(self, clear=True, blindfold=False, ends: str | list[str] = "finished"):
        self.busy, self.clear, self.said, self.ends = asyncio.Lock(), clear, [], ends
        self.tools = type("T", (), {"blindfold": blindfold})()
        self._earlier, self._played, self.phone = (), True, None

    def proactive_clear(self):
        return self.clear and not self.busy.locked()

    def proactive_clear_locked(self):
        return self.clear

    async def say(self, text, watch=None):
        self.said.append(text)
        return self.ends.pop(0) if isinstance(self.ends, list) else self.ends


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
    d = Voice(ends=["quiet", "finished"])
    e = _engine(tmp_path, d, Quiet([]))
    assert asyncio.run(asyncio.wait_for(e.speak("x", ttl=5), 2)) == "said"
    assert d.said == ["x", "x"]


def test_run_needs_the_daemon():
    focus.ENGINE = None
    with pytest.raises(focus.FocusError, match="isn't running"):
        focus.run(lambda e: e.view())
    assert focus.call_phone("apps.list")["ok"] is False


def test_a_tool_call_the_loop_never_got_to_changes_nothing(make):
    e = make()
    loop = asyncio.new_event_loop()                                # not running: the call isn't answered
    e.loop, focus.ENGINE = loop, e
    try:
        with pytest.raises(focus.FocusError, match="didn't answer in time"):
            focus.run(lambda eng: eng.start(25, "x"), timeout=0.05)
        loop.run_until_complete(asyncio.sleep(0.01))               # the loop gets to it late
        assert e.session is None
    finally:
        focus.ENGINE = None
        loop.close()


def test_a_tool_call_that_started_is_waited_for_not_reported_failed(make, tmp_path):
    import threading
    import time as _time
    e = make()
    loop = asyncio.new_event_loop()
    runner = threading.Thread(target=loop.run_forever, daemon=True)
    runner.start()
    e.loop, focus.ENGINE = loop, e
    real_save = e.save

    def slow_save():
        _time.sleep(0.6)                                           # a slow disk: past the caller's timeout
        real_save()
    e.save = slow_save
    try:
        s = focus.run(lambda eng: eng.start(25, "x"), timeout=0.4)   # started at once, done at 0.6 s
        assert s["reason"] == "x" and e.session is s                 # what happened is the answer
        e.save = lambda: _time.sleep(1.0)
        with pytest.raises(focus.FocusError, match="still working on it"):
            focus.run(lambda eng: eng.grace(1), timeout=0.1)         # still saving after twice the timeout
    finally:
        loop.call_soon_threadsafe(loop.stop)
        runner.join(5)
        focus.ENGINE = None
        loop.close()


def test_a_snapshot_once_each_time_the_user_steps_away(make):
    e = make()
    snaps = []
    e._leftoff = lambda why, s=None: (snaps.append(why), _nothing())[1]
    for locked, idle in [(False, False), (False, True), (False, True), (True, True),   # idle, then locked: one
                         (False, False), (True, None),                              # locked, idle unknown
                         (None, None), (False, False), (None, None), (True, False)]:
        e.away(locked, idle)
    assert snaps == ["idle", "screen locked", "screen locked"]


def test_a_snapshot_when_the_daemon_starts_with_the_user_already_away(make):
    e = make()
    snaps = []
    e._leftoff = lambda why, s=None: (snaps.append(why), _nothing())[1]
    e.away(None, None)                                             # unknown: nothing
    e.away(False, True)                                            # the first look: already idle
    e.away(False, True)
    assert snaps == ["idle"]


def test_the_idle_state_comes_from_omarchy_shell(monkeypatch):
    class Done:
        def __init__(self, rc, out):
            self.returncode, self.stdout = rc, out
    asked = []

    def run(cmd, **kw):
        asked.append(cmd)
        return outs.pop(0)
    monkeypatch.setattr(focus.subprocess, "run", run)
    outs = [Done(0, '{"idle": true, "inhibited": false}'), Done(0, "{}"), Done(1, ""), Done(0, "garbage")]
    assert [focus._idle() for _ in range(4)] == [True, None, None, None]
    assert asked[0] == ["omarchy-shell", "idle", "status"]


def test_words():
    assert focus.minute_word(1) == "minute" and focus.minute_word(2) == "minutes"
    assert [focus.ordinal(n) for n in (1, 2, 3, 4, 11, 12, 13, 21, 22, 101)] == \
        ["1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "101st"]
    assert focus.remaining_words(0) == "no time" and focus.remaining_words(30) == "under a minute"
    assert focus.remaining_words(61) == "2 minutes" and focus.remaining_words(3900) == "1 hour 5 minutes"
    assert focus.remaining_words(7200) == "2 hours"
