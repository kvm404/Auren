"""Auren speaking first (src/auren/proactive/): the quiet rules, the queue, reminders, events, the briefing,
and how the daemon says it all. No desktop, no model and no clock: the probes, the event sources, the
one-off model call and the time are all given here, and the engine's rounds are run one by one."""

import asyncio
import contextlib
import datetime as dt
import json
import logging
import os
import sys
import threading
import time
import types

import pytest

from auren import daemon, memory, settings, tools
from auren.brain import BrainError, Interrupted
from auren.brain import oneoff as oneoff_mod
from auren.brain.oneoff import Call, OneOff
from auren.proactive import briefing, scheduler
from auren.proactive import engine as engine_mod
from auren.proactive import events as events_mod
from auren.proactive import state as record
from auren.proactive.events import POLL_EVERY, Events, failed_services
from auren.proactive.queue import Queue, merge
from auren.proactive.quiet import OWN_STREAM, PAUSE_AFTER, Quiet, dnd, fullscreen, locked, mic
from auren.safety import TOKEN_TTL
from auren.tools import Runtime

oneoff_run = oneoff_mod._run                    # the real one, before conftest's stand-in
linux = pytest.mark.skipif(sys.platform == "darwin", reason="speaking first is Linux only")
DAY = dt.datetime(2026, 11, 30, 9, 0)            # a Monday morning, local time


def at(h, m=0, days=0) -> float:
    return (DAY.replace(hour=h, minute=m) + dt.timedelta(days=days)).timestamp()


def on_disk() -> dict:
    return json.loads(record.path().read_text())


@pytest.fixture
def zone():
    """Set the machine's time zone for one test (TZ and time.tzset), and put it back after."""
    was = os.environ.get("TZ")

    def set_zone(name):
        os.environ["TZ"] = name
        time.tzset()
    yield set_zone
    if was is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = was
    time.tzset()


# --- the quiet rules ----------------------------------------------------------------------------------

def runner(answers: dict, exact: bool = False):
    """A fake command runner: the first word or two of the command (exact: the whole command) -> (exit code,
    stdout)."""
    calls = []

    def run(cmd):
        calls.append(cmd)
        for k, v in answers.items():
            if (cmd == k.split()) if exact else (cmd[:len(k.split())] == k.split()):
                if isinstance(v, Exception):
                    raise v
                return v
        raise FileNotFoundError(cmd[0])
    run.calls = calls
    return run


def has(*names):
    return lambda n: n in names


def test_do_not_disturb_from_mako_or_the_omarchy_shell():
    assert dnd(runner({"makoctl mode": (0, "default\ndo-not-disturb\n")}), has("makoctl"))
    assert not dnd(runner({"makoctl mode": (0, "default\n")}), has("makoctl"))
    assert dnd(runner({"omarchy-shell": (0, "on\n")}), has("omarchy-shell"))
    assert not dnd(runner({"omarchy-shell": (0, "off\n")}), has("omarchy-shell"))
    assert not dnd(runner({}), has())                                  # no switch at all: it can't be on
    with pytest.raises(RuntimeError):
        dnd(runner({"makoctl mode": (1, "")}), has("makoctl"))         # installed, but can't be read


def test_fullscreen_from_hyprland():
    def win(**w):
        return runner({"hyprctl activewindow": (0, json.dumps(w))})
    assert fullscreen(win(fullscreen=2)) and fullscreen(win(fullscreen=3))
    assert not fullscreen(win(fullscreen=0)) and not fullscreen(win(fullscreen=1))     # 1 is maximized
    assert fullscreen(win(fullscreen=True, fullscreenMode=2))
    assert not fullscreen(win(fullscreen=True, fullscreenMode=1))
    assert not fullscreen(runner({"hyprctl activewindow": (0, "{}")}))                  # no window
    with pytest.raises(RuntimeError):
        fullscreen(runner({"hyprctl activewindow": (1, "")}))


def _pactl(streams, sources=()):
    return runner({"pactl -f json list source-outputs": (0, json.dumps(streams)),
                   "pactl -f json list sources": (0, json.dumps(list(sources)))})


def _stream(own=None, source=1, corked=False, **props):
    p = dict(props)
    if own is not None:
        p[OWN_STREAM] = str(own)
    return {"source": source, "corked": corked, "properties": p}


def test_the_mic_counts_other_apps_but_not_auren_its_monitors_or_meters():
    sources = [{"index": 1, "name": "alsa_input.mic"}, {"index": 2, "name": "alsa_output.speakers.monitor"}]

    def probe(*streams):
        return mic(_pactl(list(streams), sources), own=500)
    assert not probe()
    assert not probe(_stream(500))                                     # Auren's own listen (marked, this pid)
    assert not probe(_stream(None, source=2))                          # recording the speakers
    assert not probe(_stream(None, corked=True))                       # paused
    assert not probe(_stream(None, **{"media.name": "Peak detect"}))   # pavucontrol's level meter
    assert not probe(_stream(None, **{"stream.monitor": "true"}))
    assert probe(_stream(500), _stream(None))                          # a call in another app
    assert probe(_stream(None, **{"application.process.id": "501"}))   # a recorder started from Auren's shell
    assert probe(_stream(499))                                         # another daemon's mark isn't this one


SHELL_LOCK = "omarchy-shell lock isLocked"
MONITORS = "hyprctl -j monitors"
HINT = "loginctl show-session 3 -p LockedHint"
HYPR = {"HYPRLAND_INSTANCE_SIGNATURE": "abc", "XDG_SESSION_ID": "3"}


def _monitors(*blocked):
    return (0, json.dumps([{"name": f"m{i}", "solitaryBlockedBy": b} for i, b in enumerate(blocked)]))


def test_the_screen_lock_from_logind_outside_hyprland():
    env = {"XDG_SESSION_ID": "3"}
    assert locked(runner({HINT: (0, "LockedHint=yes\n")}, exact=True), has("loginctl"), env) is True
    r = runner({HINT: (0, "LockedHint=no\n"), MONITORS: _monitors(["LOCK"])}, exact=True)
    assert locked(r, has("loginctl", "hyprctl"), env) is False         # no=unlocked; no Hyprland: not asked
    assert all(c[0] != "hyprctl" for c in r.calls)
    with pytest.raises(RuntimeError):
        locked(runner({HINT: (1, "")}, exact=True), has("loginctl"), env)
    with pytest.raises(RuntimeError):
        locked(runner({HINT: (0, "LockedHint=maybe\n")}, exact=True), has("loginctl"), env)
    with pytest.raises(RuntimeError):
        locked(runner({}), has(), {})


def test_the_screen_lock_on_hyprland_from_the_compositor_alone():
    hypr = has("hyprctl", "loginctl")
    no = (0, "LockedHint=no\n")
    assert locked(runner({MONITORS: _monitors(["LOCK"]), HINT: no}, exact=True), hypr, HYPR) is True
    assert locked(runner({MONITORS: _monitors([], ["WORKSPACE"])}, exact=True), hypr, HYPR) is False
    # A monitor without the field can't tell, whatever logind says; so can't monitors all stopped at WORKSPACE.
    for told in ((0, json.dumps([{"name": "m0"}])), _monitors(["WORKSPACE"]), (1, ""), (0, "[]")):
        with pytest.raises(RuntimeError):
            locked(runner({MONITORS: told, HINT: no}, exact=True), hypr, HYPR)


def test_the_screen_lock_on_omarchy_is_the_shell_s_answer():
    omarchy = has("omarchy-shell", "hyprctl", "loginctl")
    no = (0, "LockedHint=no\n")
    assert locked(runner({SHELL_LOCK: (0, "true\n"), MONITORS: _monitors([]), HINT: no}, exact=True),
                  omarchy, HYPR) is True
    assert locked(runner({SHELL_LOCK: (0, "false\n"), MONITORS: _monitors(["LOCK"])}, exact=True),
                  omarchy, HYPR) is False                               # the shell decides
    # The shell can't be read: quiet, even though the compositor and logind would say unlocked.
    for told in ((1, ""), (0, "dunno\n"), FileNotFoundError("omarchy-shell")):
        with pytest.raises(RuntimeError):
            locked(runner({SHELL_LOCK: told, MONITORS: _monitors([]), HINT: no}, exact=True), omarchy, HYPR)
    # Only the shell's isLocked method is asked: any other answers nothing here.
    with pytest.raises(RuntimeError):
        locked(runner({"omarchy-shell lock locked": (0, "false\n")}, exact=True), omarchy, HYPR)


def test_probes_failing_for_half_an_hour_pause_it_and_say_so_once(caplog):
    t = [0.0]
    broken = {"on": True}

    def lock():
        if broken["on"]:
            raise RuntimeError("no shell")
        return False
    q = Quiet({"screen locked": lock, "do not disturb": lambda: False}, clock=lambda: t[0])
    assert q.reasons() == ["screen locked"] and q.paused() is None
    t[0] = PAUSE_AFTER - 1
    assert q.locked() is None and q.paused() is None
    t[0] = PAUSE_AFTER
    with caplog.at_level(logging.WARNING, logger="auren"):
        assert q.paused() == "proactive paused: screen locked failing"
        assert q.paused() == "proactive paused: screen locked failing"
    assert sum("paused" in r.getMessage() for r in caplog.records) == 1
    broken["on"] = False
    assert q.locked() is False and q.paused() is None                   # it works again: not paused


def test_while_it_speaks_the_lock_and_the_mic_are_asked_side_by_side():
    slow = threading.Event()
    asked = []

    def stuck_lock():
        asked.append("lock")
        slow.wait(10)                                                  # a lock probe that hangs
        return False
    q = Quiet({"screen locked": stuck_lock, "microphone in use": lambda: True, "fullscreen": lambda: True})
    try:
        assert q.first(("screen locked", "microphone in use")) == "microphone in use"   # not held by the lock
        assert q.first(("screen locked", "microphone in use")) == "microphone in use"
        assert asked == ["lock"]                                        # still running: not started again
        q.probes["microphone in use"] = lambda: False
        slow.set()
        assert q.first(("screen locked", "microphone in use")) is None
    finally:
        slow.set()
        q.close()


def test_each_rule_is_a_reason_and_a_broken_probe_counts_as_quiet_logged_once(caplog):
    def broken():
        raise FileNotFoundError("hyprctl")
    on = {"dnd": True}
    q = Quiet({"do not disturb": lambda: on["dnd"], "fullscreen": broken, "microphone in use": lambda: False})
    with caplog.at_level(logging.WARNING, logger="auren"):
        assert q.reasons() == ["do not disturb", "fullscreen"]
        on["dnd"] = False
        assert q.reasons() == ["fullscreen"] and q.reasons() == ["fullscreen"]
    assert sum("can't tell fullscreen" in r.getMessage() for r in caplog.records) == 1
    assert q.reasons(("microphone in use",)) == []
    assert q.locked() is None                                           # no lock probe: can't tell
    assert Quiet({"screen locked": broken}).locked() is None
    assert Quiet({"screen locked": lambda: True}).locked() is True


def test_failed_user_services_for_the_briefing():
    out = "waybar.service loaded failed failed Waybar\nmako.service loaded failed failed Mako\n"
    assert failed_services(runner({"systemctl": (0, out)})) == ["waybar", "mako"]
    assert failed_services(runner({"systemctl": (1, "")})) == []
    assert failed_services(runner({})) == []                           # no systemctl: nothing to tell


# --- the queue ----------------------------------------------------------------------------------------

def it(key, kind, text, t=0.0):
    return {"key": key, "kind": kind, "text": text, "at": t}


def test_one_thing_is_said_as_it_is_and_several_become_one_utterance_reminders_first():
    one = [it("a", "job", "The Claude job x has finished.")]
    assert merge(one) == ("The Claude job x has finished.", one)
    text, named = merge([it("u", "update", "An Auren update is ready to install."),
                         it("j", "job", "The Claude job x has finished."), it("r", "reminder", "Reminder: Call Sam.")])
    assert text == ("Three things. Reminder: Call Sam. The Claude job x has finished. "
                    "An Auren update is ready to install.")
    assert [x["key"] for x in named] == ["r", "j", "u"]
    many = [it(f"j{i}", "job", f"Job {i} is done.", i) for i in range(6)]
    text, named = merge(many)
    assert text == "A few things. Job 0 is done. Job 1 is done. Job 2 is done. Job 3 is done. And 2 more."
    assert [x["key"] for x in named] == ["j0", "j1", "j2", "j3"]           # only what it names is delivered
    assert merge(many[:5])[0].endswith(" And one more.")
    assert merge([]) == ("", [])


def test_the_same_thing_is_queued_once():
    q = Queue()
    assert q.add(it("battery", "battery", "low")) and not q.add(it("battery", "battery", "low again"))
    assert len(q) == 1
    assert q.drop(lambda x: x["kind"] != "battery") and not q


# --- reminders ----------------------------------------------------------------------------------------

def test_a_due_time_is_an_instant_local_unless_it_has_an_offset_and_needs_the_hour():
    assert scheduler.parse("2026-11-30T17:00") == dt.datetime(2026, 11, 30, 17, 0).astimezone()
    assert scheduler.parse("2026-11-30T17:00").tzinfo is not None
    assert scheduler.parse("2026-11-30T17:00:45") == dt.datetime(2026, 11, 30, 17, 0).astimezone()
    utc = dt.datetime(2026, 11, 30, 17, 0, tzinfo=dt.UTC)
    assert scheduler.parse(utc.isoformat()) == utc
    for bad in ("2026-11-30", "five", ""):
        with pytest.raises(ValueError):
            scheduler.parse(bad)


def test_a_reminder_is_an_open_loop_with_a_due_time_in_the_future():
    st = memory.open_store()
    now = DAY
    with pytest.raises(ValueError, match="already passed"):
        scheduler.remind(st, "Call Sam", "2026-11-30T08:00", now)
    with pytest.raises(ValueError, match="already passed"):
        scheduler.remind(st, "Call Sam", "2026-11-30T09:00", now)          # this very minute
    r, due = scheduler.remind(st, "Call Sam", "2026-11-30T17:00", now)
    five = dt.datetime(2026, 11, 30, 17, 0).astimezone()
    assert due == five and r.due == five.strftime(scheduler.STAMP) and r.when == five
    assert f"due={r.due}" in (memory.ROOT / "loops.md").read_text()
    again, _ = scheduler.remind(st, "Call Sam", "2026-12-01T10:00", now)    # the same thing, a new time
    assert again.id == r.id and [x.when for x in scheduler.reminders(st)] == [scheduler.parse("2026-12-01T10:00")]
    assert scheduler.describe(due, now) == "17:00 today"
    assert scheduler.describe(dt.datetime(2026, 12, 1, 9, 30), now) == "09:30 tomorrow"
    assert scheduler.describe(dt.datetime(2026, 12, 4, 14, 0), now) == "14:00 on Friday 4 December 2026"


def test_a_late_reminder_says_when_it_was_for():
    r = scheduler.Reminder("abc123", "Call Sam.", "2026-11-30T17:00")
    assert scheduler.spoken(r, dt.datetime(2026, 11, 30, 17, 3)) == "Reminder: Call Sam."
    assert scheduler.spoken(r, dt.datetime(2026, 11, 30, 19, 0)) == "A reminder from 5 pm: Call Sam."
    assert scheduler.spoken(r, dt.datetime(2026, 12, 1, 8, 0)) == "A reminder from 5 pm yesterday: Call Sam."
    assert scheduler.spoken(r, dt.datetime(2026, 12, 3, 8, 0)) == "A reminder from 5 pm on Monday: Call Sam."


def test_due_times_across_the_clocks_changing_and_a_new_time_zone(zone):
    zone("America/New_York")
    first = scheduler.parse("2026-11-01T01:30-05:00")                  # the second 01:30 (EST), as written
    assert first.utcoffset() == dt.timedelta(hours=-5)
    naive = scheduler.parse("2026-11-01T01:30")                        # without an offset: the first (EDT)
    assert naive.utcoffset() == dt.timedelta(hours=-4) and naive < first
    with pytest.raises(ValueError, match="03:00"):
        scheduler.parse("2027-03-14T02:30", strict=True)               # the clocks skip it
    st = memory.open_store()
    r, due = scheduler.remind(st, "Call Sam", "2026-11-30T17:00", DAY)
    assert r.due == "2026-11-30T17:00-05:00"
    with pytest.raises(ValueError, match="doesn't happen"):
        scheduler.remind(st, "Water the plants", "2027-03-14T02:30", DAY)
    zone("Europe/London")                                              # flew to London: the instant stays
    [kept] = scheduler.reminders(st)
    assert kept.when == due
    assert scheduler.due([kept], {}, dt.datetime(2026, 11, 30, 21, 59)) == []
    assert scheduler.due([kept], {}, dt.datetime(2026, 11, 30, 22, 0)) == [kept]
    assert scheduler.spoken(kept, dt.datetime(2026, 11, 30, 23, 0)) == "A reminder from 10 pm: Call Sam."
    assert scheduler.describe(due, dt.datetime(2026, 11, 30, 12, 0)) == "22:00 today"
    old = scheduler.Reminder("x", "Old", "2026-11-30T17:00")           # stamped before offsets: local
    assert old.when.utcoffset() == dt.timedelta(0)


@linux
def test_memory_remind_tool(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "_now", lambda: DAY.timestamp())       # the clock the tool reads is given
    rt = Runtime(tmp_path / "tools.sock")
    out = rt.call("daemon", "memory_remind", {"text": "Call Sam", "when": "2026-12-01T10:00"})
    assert out[0].startswith("reminder set for 10:00 tomorrow [")
    assert [r.text for r in scheduler.reminders(memory.open_store())] == ["Call Sam"]
    past = rt.call("daemon", "memory_remind", {"text": "Call Sam", "when": "2026-11-30T08:30"})
    assert "already passed" in past[0]
    settings.CONFIG_FILE.write_text("[proactive]\ninterrupts = false\n")
    off = rt.call("daemon", "memory_remind", {"text": "Water plants", "when": "2026-11-30T17:00"})
    assert "17:00 today" in off[0] and "spoken reminders are off" in off[0]


# --- the engine, with everything given ---------------------------------------------------------------

class Clock:
    def __init__(self, t: float):
        self.t = t

    def __call__(self) -> float:
        return self.t


class World:
    """What the probes and event sources see."""

    def __init__(self):
        self.locked, self.dnd = False, False
        self.jobs, self.statuses, self.screens = {}, {}, {}
        self.power = {}
        self.update = {"state": "current"}
        self.failed = []

    def quiet(self) -> Quiet:
        return Quiet({"do not disturb": lambda: self.dnd, "screen locked": lambda: self.locked})

    def events(self, since: float = 0.0) -> Events:
        return Events(jobs=lambda: self.jobs, statuses=lambda: self.statuses, screen=lambda p: self.screens[p],
                      battery=lambda: self.power, update=lambda: self.update, since=since)


class EventCall(Call):
    """A call slot whose stop also wakes a fake call waiting on it."""

    def __init__(self):
        super().__init__()
        self.ended = threading.Event()

    def stop(self):
        super().stop()
        self.ended.set()


class FakeOneOff:
    def __init__(self, reply="Good morning. Call Sam at five.", error=None, block=False):
        self.reply, self.error, self.block, self.asked = reply, error, block, []
        self.on_ask = None
        self.entered = threading.Event()
        self.closed = False

    def call(self):
        c = EventCall()
        c.stopped = self.closed
        return c

    def stop(self):
        self.closed = True

    def ask(self, system, message, mode="auto", backup_first=False, call=None):
        self.asked.append({"message": message, "mode": mode, "backup_first": backup_first, "call": call})
        if self.on_ask:
            self.on_ask()
        if self.block:
            self.entered.set()
            call.ended.wait(10)
        if call is not None and call.stopped:
            raise Interrupted("cancelled")
        if self.error:
            raise self.error
        return self.reply, "claude"


class Host:
    def __init__(self, **settings):
        self.settings = {"proactive.briefing": True, "proactive.interrupts": True,
                         **{f"proactive.{k}": v for k, v in settings.items()}}
        self.clear = True
        self.spoken = []
        self.outcome = "heard"
        self.during = None                  # called once it is being heard, before it ends
        self.brain = types.SimpleNamespace(mode="auto", using_backup=False)

    def proactive_clear(self):
        return self.clear

    async def speak_proactive(self, text, kinds, brain, ok=None, started=None, watch=None, unheard=None):
        """The daemon's contract: ok, then started (the mark, before any audio; False: nothing said), then
        it is heard, and on "requeue" unheard (the undo) before the lock is let go."""
        if not self.clear or (ok is not None and not ok()):
            return "refused"
        if started is not None and not await started():
            return "refused"
        if self.during:
            self.during()
        self.spoken.append((text, kinds, brain))
        if self.outcome == "requeue" and unheard is not None:
            await unheard()
        return self.outcome


def make(host=None, clock=None, world=None, oneoff=None):
    world = world or World()
    e = engine_mod.Proactive(host or Host(), clock=clock or Clock(DAY.timestamp()), quiet=world.quiet(),
                             events=world.events(), oneoff=oneoff or FakeOneOff(), failed=lambda: world.failed)
    e.world = world
    return e


def drive(e, seconds: float) -> None:
    """Run the engine's rounds for `seconds` of its clock (each round says how long until the next)."""
    async def go():
        end = e.clock.t + seconds
        while e.clock.t < end:
            wait = await e.step()
            e.clock.t += wait
    asyncio.run(go())


@linux
def test_a_reminder_is_said_once_at_its_time_and_not_again_after_a_restart():
    scheduler.remind(memory.open_store(), "Call Sam", "2026-11-30T17:00", DAY)
    host, clock = Host(briefing=False), Clock(at(16, 50))
    e = make(host, clock)
    drive(e, 60)
    assert host.spoken == []                                         # not yet
    clock.t = at(17, 0)
    drive(e, 30)
    assert host.spoken == [("Reminder: Call Sam.", ["reminder"], "none")]
    drive(e, 120)
    assert len(host.spoken) == 1                                     # once
    assert [r.text for r in scheduler.reminders(memory.open_store())] == ["Call Sam"]   # the loop stays open
    later = Host(briefing=False)
    e2 = make(later, Clock(at(17, 30)))                              # the daemon started again
    drive(e2, 120)
    assert later.spoken == []
    assert on_disk()["fired"]                                        # what made it once is on disk
    scheduler.remind(memory.open_store(), "Call Sam", "2026-11-30T18:00", DAY)    # given a new time
    e2.clock.t = at(18, 0)
    drive(e2, 30)
    assert later.spoken == [("Reminder: Call Sam.", ["reminder"], "none")]


@linux
def test_a_reminder_that_came_due_while_auren_was_off_is_said_once_when_it_is_back():
    scheduler.remind(memory.open_store(), "Call Sam", "2026-11-30T17:00", DAY)
    host = Host(briefing=False)
    drive(make(host, Clock(at(8, 0, days=1))), 30)
    assert host.spoken == [("A reminder from 5 pm yesterday: Call Sam.", ["reminder"], "none")]


@linux
def test_with_interrupts_off_a_reminder_is_not_spoken():
    scheduler.remind(memory.open_store(), "Call Sam", "2026-11-30T17:00", DAY)
    host = Host(briefing=False, interrupts=False)
    e = make(host, Clock(at(17, 1)))
    drive(e, 60)
    assert host.spoken == [] and not e.queue


@linux
def test_it_waits_while_the_daemon_is_busy_and_while_a_quiet_rule_holds():
    scheduler.remind(memory.open_store(), "Call Sam", "2026-11-30T17:00", DAY)
    host = Host(briefing=False)
    e = make(host, Clock(at(17, 0)))
    host.clear = False                                               # a request, a listen, the key held
    drive(e, 60)
    assert host.spoken == [] and e.queue.kinds() == ["reminder"]
    host.clear = True
    e.world.dnd = True
    drive(e, 60)
    assert host.spoken == []
    e.world.dnd = False
    drive(e, 30)
    assert [s[0] for s in host.spoken] == ["Reminder: Call Sam."]


@linux
def test_a_probe_that_can_t_tell_keeps_it_quiet():
    scheduler.remind(memory.open_store(), "Call Sam", "2026-11-30T17:00", DAY)
    host = Host(briefing=False)
    e = make(host, Clock(at(17, 0)))
    broken = {"on": True}

    def mic_probe():
        if broken["on"]:
            raise FileNotFoundError("pactl")
        return False
    e.quiet.probes["microphone in use"] = mic_probe
    drive(e, 60)
    assert host.spoken == [] and e.queue.kinds() == ["reminder"]
    broken["on"] = False
    drive(e, 30)
    assert [s[0] for s in host.spoken] == ["Reminder: Call Sam."]


@linux
def test_it_speaks_only_after_the_way_has_been_clear_for_a_moment():
    scheduler.remind(memory.open_store(), "Call Sam", "2026-11-30T17:00", DAY)
    host = Host(briefing=False)
    e = make(host, Clock(at(17, 0)))
    asyncio.run(e.step())                                            # clear just now
    assert host.spoken == []
    e.clock.t += engine_mod.SETTLE
    asyncio.run(e.step())
    assert [s[0] for s in host.spoken] == ["Reminder: Call Sam."]


@linux
def test_things_waiting_together_are_said_as_one_utterance():
    st = memory.open_store()
    scheduler.remind(st, "Call Sam", "2026-11-30T17:00", DAY)
    scheduler.remind(st, "Water the plants", "2026-11-30T17:01", DAY)
    host = Host(briefing=False)
    e = make(host, Clock(at(17, 2)))
    e.world.power = {"battery_percent": 9, "battery_status": "Discharging"}
    drive(e, 30)
    assert host.spoken == [("Three things. Reminder: Call Sam. Reminder: Water the plants. "
                            "Your battery is at 9 percent.", ["battery", "reminder"], "none")]


@linux
def test_past_four_things_the_rest_waits_for_the_next_utterance():
    st = memory.open_store()
    for i in range(5):
        scheduler.remind(st, f"Thing {i}", f"2026-11-30T17:0{i}", DAY)
    host = Host(briefing=False)
    e = make(host, Clock(at(17, 5)))
    host.during = lambda: host.__setattr__("clear", False)           # busy again once this one is said
    drive(e, 10)
    assert host.spoken == [("A few things. Reminder: Thing 0. Reminder: Thing 1. Reminder: Thing 2. "
                            "Reminder: Thing 3. And one more.", ["reminder"], "none")]
    assert [x["text"] for x in e.queue.items] == ["Reminder: Thing 4."]
    assert len(on_disk()["fired"]) == 4 and len(on_disk()["pending"]) == 1
    host.during, host.clear = None, True
    drive(e, 10)
    assert host.spoken[-1] == ("Reminder: Thing 4.", ["reminder"], "none") and not e.queue


@linux
def test_a_refused_delivery_keeps_it_waiting():
    scheduler.remind(memory.open_store(), "Call Sam", "2026-11-30T17:00", DAY)
    host = Host(briefing=False)
    e = make(host, Clock(at(17, 0)))
    said = []

    async def refuse(text, kinds, brain, ok=None, started=None, watch=None, unheard=None):   # a press came first
        said.append(text)
        return "refused"
    host.speak_proactive = refuse
    drive(e, 10)
    assert said and e.queue.kinds() == ["reminder"]
    assert not on_disk()["fired"]


@linux
def test_the_delivery_is_marked_on_disk_as_it_starts_so_a_restart_doesn_t_say_it_again():
    scheduler.remind(memory.open_store(), "Call Sam", "2026-11-30T17:00", DAY)
    host = Host(briefing=False)
    e = make(host, Clock(at(17, 0)))
    seen = []
    host.during = lambda: seen.append((dict(on_disk()["fired"]), list(on_disk()["pending"])))
    drive(e, 10)
    assert seen and seen[0][0] and seen[0][1] == []                   # written while it was still being said
    later = Host(briefing=False)                                     # the daemon died mid-sentence
    drive(make(later, Clock(at(17, 1))), 60)
    assert later.spoken == []


@linux
def test_cut_off_by_the_talk_key_or_a_quiet_rule_it_is_said_again_later():
    scheduler.remind(memory.open_store(), "Call Sam", "2026-11-30T17:00", DAY)
    host = Host(briefing=False)
    e = make(host, Clock(at(17, 0)))
    host.outcome = "requeue"
    host.during = lambda: host.__setattr__("clear", False)
    drive(e, 10)
    assert len(host.spoken) == 1 and e.queue.kinds() == ["reminder"]
    assert not on_disk()["fired"] and on_disk()["pending"]           # undone, on disk too
    host.outcome, host.during, host.clear = "heard", None, True
    drive(e, 10)
    assert len(host.spoken) == 2 and not e.queue and on_disk()["fired"]


@linux
def test_an_update_is_marked_said_when_it_is_delivered():
    w = World()
    w.update = {"state": "available", "latest": {"tag": "v0.1.7"}}
    host = Host(briefing=False)
    e = make(host, Clock(at(10)), w)
    drive(e, 30)
    assert host.spoken == [("An Auren update is ready to install.", ["update"], "none")]
    assert on_disk()["update_said"] == "v0.1.7"
    drive(e, POLL_EVERY * 3)
    assert len(host.spoken) == 1


@linux
def test_an_update_held_by_quiet_isn_t_lost():
    w = World()
    w.update = {"state": "available", "latest": {"tag": "v0.1.7"}}
    w.dnd = True
    host = Host(briefing=False)
    e = make(host, Clock(at(10)), w)
    drive(e, POLL_EVERY * 3)
    assert host.spoken == [] and e.queue.kinds() == ["update"] and not on_disk()["update_said"]
    w.update = {"state": "error"}                                    # a status check that fails isn't "gone"
    drive(e, POLL_EVERY * 2)
    assert e.queue.kinds() == ["update"]
    w.update = {"state": "available", "latest": {"tag": "v0.1.7"}}
    w.dnd = False
    drive(e, 30)
    assert [s[1] for s in host.spoken] == [["update"]]


@linux
def test_a_reminder_or_a_job_that_holds_a_secret_is_said_plainly():
    st = memory.open_store()
    st.save("purple-otter-42", "secrets", "wifi")
    scheduler.remind(st, "Read purple-otter-42 to Sam", "2026-11-30T17:00", DAY)
    w = World()
    w.jobs = {"purple-otter-42": {"kind": None, "pane_id": "p1", "started": at(16, 59)}}
    w.screens = {"p1": "AUREN_EXIT=0\n"}
    host = Host(briefing=False)
    e = make(host, Clock(at(17, 0)), w)
    drive(e, 30)
    assert host.spoken == [("Two things. A reminder you set is due. A job has finished.", ["job", "reminder"],
                            "none")]
    saved = on_disk()
    assert not any("purple-otter-42" in x["text"] for x in saved["pending"] + saved["recent"])
    assert saved["jobs"] and "purple-otter-42" not in json.dumps(saved)   # nor a key, the jobs, metadata


# --- events -------------------------------------------------------------------------------------------

def test_an_agent_job_is_told_each_time_auren_gives_it_work_and_a_command_job_once():
    w = World()
    ev = w.events(since=50)
    state = record.fresh()
    w.jobs = {"fixer": {"kind": "claude", "pane_id": "p1", "started": 1, "asked": 1},
              "build": {"kind": None, "pane_id": "p2", "started": 2},
              "old": {"kind": None, "pane_id": "p3", "started": 3}}
    w.statuses = {"p1": "working"}
    w.screens = {"p2": "make\n", "p3": "done\nAUREN_EXIT=0\n"}
    assert ev.poll(state, 100) == []                 # "old" was over before the loop started: nothing to tell
    w.statuses = {"p1": "idle"}
    w.screens["p2"] = "make\nAUREN_EXIT=2\n"
    got = [x["text"] for x in ev.poll(state, 145)]
    assert got == ["The Claude job fixer has finished.", "The build command failed, with exit code 2."]
    assert ev.poll(state, 190) == []                 # once
    w.statuses = {"p1": "working"}                   # the user types a follow-up into the agent themselves
    ev.poll(state, 200)
    w.statuses = {"p1": "idle"}
    assert ev.poll(state, 210) == []                 # their own reply: not told again
    w.jobs["fixer"]["asked"] = 220                   # Auren gives it more work (prompt_agent)
    w.statuses = {"p1": "working"}
    ev.poll(state, 235)
    w.statuses = {"p1": "done"}
    assert [x["text"] for x in ev.poll(state, 280)] == ["The Claude job fixer has finished."]
    w.jobs = {}
    ev.poll(state, 325)
    assert state["jobs"] == {} and state["jobs_told"] == {}     # closed jobs are forgotten
    assert [r["text"] for r in state["recent"]] == ["The Claude job fixer has finished.",
                                                     "The build command failed, with exit code 2.",
                                                     "The Claude job fixer has finished."]


def test_a_job_that_started_and_ended_between_two_polls_is_told():
    w = World()
    ev = w.events(since=100)
    state = record.fresh()
    w.jobs = {"quick": {"kind": None, "pane_id": "p1", "started": 150},
              "waited": {"kind": None, "pane_id": "p2", "started": 60}}
    w.screens = {"p1": "AUREN_EXIT=0\n", "p2": "AUREN_EXIT=0\n"}
    assert [x["text"] for x in ev.poll(state, 200)] == ["The quick command has finished."]
    w.jobs["agent"] = {"kind": "codex", "pane_id": "p3", "started": 220, "asked": 220}
    w.statuses = {"p3": "idle"}
    assert [x["text"] for x in ev.poll(state, 245)] == ["The Codex job agent has finished."]
    assert state["jobs_polled"] == 245


def test_an_unreadable_jobs_file_forgets_nothing(tmp_path, monkeypatch):
    from auren.hands import herdr
    f = tmp_path / "herdr-jobs.json"
    monkeypatch.setattr(herdr, "STATE", f)
    assert events_mod.read_jobs() == {}                                # none yet
    for bad in ("[]", "{\"half\": "):
        f.write_text(bad)
        with pytest.raises(ValueError):
            events_mod.read_jobs()
    w = World()
    ev = w.events(since=100)
    state = record.fresh()
    w.jobs = {"build": {"kind": None, "pane_id": "p1", "started": 1}}
    w.screens = {"p1": "make\n"}
    ev.poll(state, 145)
    seen = dict(state["jobs"])

    def rewriting():
        raise ValueError("being rewritten")
    ev.jobs = rewriting
    assert ev.poll(state, 190) == [] and state["jobs"] == seen       # kept
    ev.jobs = lambda: w.jobs
    w.screens["p1"] = "make\nAUREN_EXIT=0\n"
    assert [x["text"] for x in ev.poll(state, 235)] == ["The build command has finished."]


def test_herdr_not_answering_tells_nothing_and_says_so_once(caplog):
    w = World()

    def gone():
        raise FileNotFoundError("herdr")
    ev = Events(jobs=lambda: {"fixer": {"kind": "claude", "pane_id": "p1", "started": 1}}, statuses=gone,
                screen=lambda p: "", battery=lambda: w.power, update=lambda: w.update)
    with caplog.at_level(logging.INFO, logger="auren"):
        assert ev.poll(record.fresh(), 1) == [] and ev.poll(record.fresh(), 2) == []
    assert sum("herdr agents unavailable" in r.getMessage() for r in caplog.records) == 1


def test_the_battery_once_per_discharge_and_an_update_until_it_is_said():
    w = World()
    ev = w.events()
    state = record.fresh()
    w.power = {"battery_percent": 30, "battery_status": "Discharging"}
    assert ev.poll(state, 1) == []
    w.power["battery_percent"] = 14
    assert [x["kind"] for x in ev.poll(state, 2)] == ["battery"]
    w.power["battery_percent"] = 10
    assert ev.poll(state, 3) == []
    assert ev.stale({"kind": "battery"}) is False
    w.power = {}
    assert ev.stale({"kind": "battery"}) is False                    # a failed read isn't charging
    w.power = {"battery_percent": 10, "battery_status": "Charging"}
    assert ev.poll(state, 4) == [] and ev.stale({"kind": "battery"})
    w.power = {"battery_percent": 10, "battery_status": "Discharging"}
    assert [x["kind"] for x in ev.poll(state, 5)] == ["battery"]          # a new discharge
    w.update = {"state": "available", "latest": {"tag": "v0.1.7"}}
    assert [x["key"] for x in ev.poll(state, 6)] == ["update:v0.1.7"]
    assert [x["key"] for x in ev.poll(state, 7)] == ["update:v0.1.7"]     # not said yet: found again
    state["update_said"] = "v0.1.7"                                       # the engine, when it is delivered
    assert ev.poll(state, 8) == []
    w.update = {"state": "available", "latest": {"tag": "v0.1.8"}}
    assert [x["key"] for x in ev.poll(state, 9)] == ["update:v0.1.8"]
    assert len([r for r in state["recent"] if r["key"] == "update:v0.1.7"]) == 1
    w.update = {"state": "error"}
    assert not ev.stale({"kind": "update"})
    w.update = {"state": "current"}
    assert ev.stale({"kind": "update"})


@linux
def test_events_are_polled_every_poll_interval_not_every_round():
    calls = []
    w = World()
    e = make(Host(briefing=False), Clock(at(10)), w)
    e.events.battery = lambda: calls.append(1) or {}
    drive(e, POLL_EVERY * 2 - 1)
    assert len(calls) == 2


@linux
def test_the_record_lock_isn_t_held_while_herdr_and_the_probes_are_asked():
    w = World()
    e = make(Host(briefing=False), Clock(at(10)), w)
    free = []

    def probe(value):
        def ask():
            got = e._lock.acquire(blocking=False)
            if got:
                e._lock.release()
            free.append(got)
            return value
        return ask
    e.events.battery = probe({})
    e.events.jobs = probe({})
    e.quiet.probes["screen locked"] = probe(False)
    drive(e, 10)
    assert free and all(free)


@linux
def test_close_waits_for_its_worker_threads_and_nothing_is_written_after(monkeypatch):
    w = World()
    e = make(Host(briefing=False), Clock(at(10)), w)
    gate, inside, done = threading.Event(), threading.Event(), threading.Event()

    def battery():
        inside.set()
        gate.wait(10)
        done.set()
        return {"battery_percent": 5, "battery_status": "Discharging"}
    e.events.battery = battery
    saves = []
    real = record.save
    monkeypatch.setattr(record, "save", lambda data, gen: saves.append(e._closed) or real(data, gen))

    async def go():
        task = asyncio.create_task(e.run())
        assert await asyncio.to_thread(inside.wait, 10)
        closing = asyncio.create_task(e.close(task))
        for _ in range(5):
            await asyncio.sleep(0)
        assert not closing.done()                                    # a worker is still in herdr
        gate.set()
        await closing
        assert done.is_set() and not e._work and task.done()
    asyncio.run(go())
    assert True not in saves                                         # the battery found was never written


# --- the briefing -------------------------------------------------------------------------------------

def test_when_a_briefing_is_due():
    s = record.fresh()
    assert briefing.due(s, at(9)) == "morning"                        # never seen
    briefing.briefed(s, at(9))
    s["last_present"] = at(9)
    assert briefing.due(s, at(9, 30)) is None                          # not twice
    s["last_present"] = at(10)
    assert briefing.due(s, at(15)) == "back"                           # more than 4 hours away
    briefing.briefed(s, at(15))
    s["last_present"] = at(15)
    assert briefing.due(s, at(15, 45)) is None
    s["last_present"] = at(8, days=1)                                  # came in at 8 the next day: briefed then
    s["briefed_day"] = briefing.day(at(8, days=1))
    s["briefed_at"] = at(8, days=1)
    s["last_present"] = at(3, 55, days=2)                              # working past 4 am into the next day
    assert briefing.due(s, at(4, 5, days=2)) is None
    s["last_present"] = at(23, days=1)
    assert briefing.due(s, at(7, days=2)) == "morning"                 # a night's sleep: a new day
    assert briefing.day(at(3, 59)) == "2026-11-29" and briefing.day(at(4)) == "2026-11-30"


def test_the_greeting_for_each_part_of_the_day():
    assert briefing.greeting(DAY.replace(hour=2), None) == "Hello, it's the middle of the night."
    assert briefing.part_of_day(DAY.replace(hour=2)) == "night"
    assert briefing.greeting(DAY.replace(hour=4), None) == "Good morning."
    assert briefing.greeting(DAY.replace(hour=13), None) == "Good afternoon."
    assert briefing.greeting(DAY.replace(hour=20), None) == "Good evening."
    assert briefing.greeting(DAY.replace(hour=2), "back") == "Welcome back."


def test_a_briefing_is_capped_at_about_sixty_words_at_a_sentence():
    long = " ".join(f"Sentence number {i} is here." for i in range(20))
    got = briefing.cap(long)
    assert len(got.split()) <= briefing.MAX_WORDS and got.endswith(".")
    assert briefing.cap("Good morning.  Nothing needs you.") == "Good morning. Nothing needs you."


@linux
def test_the_first_sight_of_the_day_brings_one_briefing_written_by_the_one_off_call():
    st = memory.open_store()
    st.save("Name is Sam", "core", pinned=True)
    scheduler.remind(st, "Call the bank", "2026-11-30T17:00", DAY)
    w = World()
    w.failed = ["waybar"]
    host, one = Host(), FakeOneOff()
    e = make(host, Clock(at(9)), w, one)
    drive(e, 30)
    assert host.spoken == [("Good morning. Call Sam at five.", ["briefing"], "claude")]
    msg = one.asked[0]["message"]
    assert "Greeting: Good morning." in msg and "Name is Sam" in msg
    assert "- Call the bank (17:00)" in msg and "Failed user services: waybar" in msg
    drive(e, 600)
    assert len(host.spoken) == 1                                       # not twice
    saved = on_disk()
    assert saved["briefed_day"] == "2026-11-30" and saved["pending"] == []


@linux
def test_back_after_more_than_four_hours_away_brings_another_and_quiet_holds_it():
    w = World()
    host, one = Host(), FakeOneOff(error=BrainError("no model"))
    e = make(host, Clock(at(9)), w, one)
    drive(e, 30)
    assert host.spoken[0][0].startswith("Good morning.") and host.spoken[0][2] == "none"   # the plain one
    w.locked = True                                                    # away: the screen locks
    drive(e, 5 * 3600)
    assert len(host.spoken) == 1
    w.locked, w.dnd = False, True                                      # back, but do not disturb is on
    drive(e, 120)
    assert len(host.spoken) == 1 and e.queue.kinds() == ["briefing"]
    w.dnd = False
    drive(e, 30)
    assert len(host.spoken) == 2 and host.spoken[1][0].startswith("Welcome back.")
    assert host.spoken[1][1] == ["briefing"]


@linux
def test_a_briefing_held_by_quiet_for_three_hours_is_dropped():
    w = World()
    w.dnd = True
    host = Host()
    e = make(host, Clock(at(9)), w)
    drive(e, 60)
    assert e.queue.kinds() == ["briefing"]
    e.clock.t += briefing.STALE - 120
    drive(e, 30)
    assert e.queue.kinds() == ["briefing"]                             # still worth saying
    e.clock.t += 60
    drive(e, POLL_EVERY + 1)
    assert not e.queue
    w.dnd = False
    drive(e, 60)
    assert host.spoken == []


@linux
def test_the_quiet_rules_are_asked_again_once_the_briefing_is_written():
    w = World()
    host, one = Host(), FakeOneOff()
    one.on_ask = lambda: setattr(w, "dnd", True)                       # do not disturb came on meanwhile
    e = make(host, Clock(at(9)), w, one)
    drive(e, 30)
    assert host.spoken == [] and e.queue.kinds() == ["briefing"]
    one.on_ask, w.dnd = None, False
    drive(e, 30)
    assert host.spoken == [("Good morning. Call Sam at five.", ["briefing"], "claude")]
    assert len(one.asked) == 1                                         # written once, kept for a while


@linux
def test_a_briefing_written_before_a_wipe_isn_t_said():
    w = World()
    host, one = Host(), FakeOneOff()
    one.on_ask = memory.wipe
    e = make(host, Clock(at(9)), w, one)
    drive(e, 10)
    assert host.spoken == [] and not e.queue


@linux
def test_a_written_briefing_that_holds_a_secret_isn_t_used():
    st = memory.open_store()
    st.save("purple-otter-42", "secrets", "wifi")
    scheduler.remind(st, "Tell Sam purple-otter-42", "2026-11-30T17:00", DAY)
    host, one = Host(interrupts=False), FakeOneOff(reply="Good morning. Your wifi key is purple-otter-42.")
    e = make(host, Clock(at(9)), oneoff=one)
    drive(e, 30)
    assert host.spoken == [("Good morning. Nothing needs you right now.", ["briefing"], "none")]
    assert "purple-otter-42" not in one.asked[0]["message"]


@linux
def test_job_news_goes_in_the_briefing_once():
    w = World()
    w.jobs = {"fixer": {"kind": "claude", "pane_id": "p1", "started": 1, "asked": 1}}
    w.statuses = {"p1": "working"}
    w.locked = True                                                    # nobody here yet
    host, one = Host(interrupts=False), FakeOneOff()
    e = make(host, Clock(at(8)), w, one)
    drive(e, 60)
    w.statuses = {"p1": "idle"}
    drive(e, 60)
    assert host.spoken == []                                           # interrupts off: not said on its own
    w.locked = False
    drive(e, 60)
    assert "- The Claude job fixer has finished." in one.asked[0]["message"]
    asked = len(one.asked)
    asyncio.run(e.brief_now())
    assert len(one.asked) == asked + 1 and "fixer" not in one.asked[-1]["message"]   # already told


@linux
def test_what_s_up_consumes_only_what_was_in_its_prompt():
    scheduler.remind(memory.open_store(), "Call Sam", "2026-11-30T17:00", DAY)
    one = FakeOneOff()
    e = make(Host(briefing=False), Clock(at(17, 1)), oneoff=one)
    late = it("job:late", "job", "The Claude job late has finished.", at(17, 1))

    def meanwhile():                                                   # a job ends while it is written
        with e._lock:
            e.queue.add(late)
            e.state.setdefault("recent", []).append({**late, "said": False})
    one.on_ask = meanwhile

    async def go():
        b = await e.brief_now()
        assert [x["kind"] for x in b.items] == ["reminder"]
        assert await e.delivered(b)
    asyncio.run(go())
    assert [x["key"] for x in e.queue.items] == ["job:late"]
    assert on_disk()["fired"] and on_disk()["briefed_day"] == "2026-11-30"
    assert [r["said"] for r in on_disk()["recent"] if r["key"] == "job:late"] == [False]     # still news


@linux
def test_with_briefing_off_no_briefing_is_queued():
    host = Host(briefing=False)
    e = make(host, Clock(at(9)))
    drive(e, 120)
    assert host.spoken == [] and not e.queue


# --- the one-off call (brain.oneoff, tests/test_oneoff.py) ---------------------------------------------

@linux
def test_a_call_that_can_t_start_leaves_the_plain_briefing(monkeypatch):
    def broken(cmd, **kwargs):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(oneoff_mod, "_run", oneoff_run)
    monkeypatch.setattr(oneoff_mod.subprocess, "Popen", broken)
    monkeypatch.setattr(oneoff_mod.shutil, "which", lambda name: "/usr/bin/" + name)
    host = Host()
    e = make(host, Clock(at(9)), oneoff=OneOff())
    drive(e, 30)
    assert len(host.spoken) == 1 and host.spoken[0][0].startswith("Good morning.") and host.spoken[0][2] == "none"


# --- the daemon ---------------------------------------------------------------------------------------

BRIEF_SAID = ["what's up", "What's up?", "whats up", "hey auren, what's up?", "brief me", "Brief me please.",
              "give me the status", "give me a briefing", "what's the status", "okay what is up",
              "give me the rundown"]
NOT_BRIEF = ["what's up with my wifi", "what's upstairs", "brief me on the lease", "turn off your memory",
             "memory off", "wipe your memory", "forget everything", "start fresh", "clear your memory",
             "what's the status of the build"]


def test_the_briefing_phrases_dont_overlap_the_other_spoken_commands():
    for s in BRIEF_SAID:
        assert daemon.BRIEF.match(s), s
        assert not (daemon.FORGET.match(s) or daemon.MEMORY_TOGGLE.match(s) or daemon.MEMORY_WIPE.match(s)), s
    for s in NOT_BRIEF:
        assert not daemon.BRIEF.match(s), s


class _Voice:
    """A voice that speaks until stopped: speak() returns when stop() is called (as the real one does)."""
    name = "test"

    def __init__(self):
        self.started, self.stopped = threading.Event(), threading.Event()
        self.spoken = []

    def speak(self, text, cancel=None):
        self.played = False
        self.cancel = cancel or threading.Event()
        if self.cancel.is_set():                                     # stopped before it began: nothing plays
            return False
        self.spoken.append(text)
        self.played = True
        self.started.set()
        return self.stopped.wait(10) and False

    def stop(self):
        self.stopped.set()
        cancel = getattr(self, "cancel", None)
        if cancel is not None:
            cancel.set()


class _Brain:
    mode, using_backup = "auto", False

    def __init__(self):
        self.asked = []

    def ask(self, text):
        self.asked.append(text)
        yield ("say", "brain says")

    def interrupt(self):
        pass


class _Harness(daemon.Daemon):
    def __init__(self, tmp_path, voice=None, real_say=False):
        self.settings = settings.load()
        memory.set_enabled(self.settings["memory.enabled"])
        self.tools = Runtime(tmp_path / "tools.sock")
        self.brain = _Brain()
        self.voice = voice
        self.real_say = real_say
        self.speak_enabled = voice is not None
        self.profile = self.listening = None
        self.vocab = []
        self.said, self.history, self.states = [], [], []
        self._request = ""
        self.state = "idle"
        self.level = types.SimpleNamespace(set=lambda v: None)

    async def say(self, text, started=None, watch=None, token=None, **extra):
        if self.voice or self.real_say:
            return await super().say(text, started=started, watch=watch, token=token, **extra)
        self._played = False
        if token is not None and token.is_set():                    # cut before a word: nothing said
            return token.why or "stopped"
        if started:
            started()
        self._played = True
        self.said.append((text, extra))
        return "finished"

    def set_state(self, state, detail="", **extra):
        self.state, self.detail = state, detail
        self.states.append((state, extra))

    def _history(self, record):
        self.history.append(record)

    def _refresh_state(self):
        pass


def harnessed(tmp_path, steps, voice=None, engine=None, real_say=False):
    async def go():
        d = _Harness(tmp_path, voice, real_say)
        d.busy = asyncio.Lock()
        d.loop = asyncio.get_running_loop()
        if engine:
            d._proactive = engine(d)
        await steps(d)
        return d
    return asyncio.run(go())


class _NoMic:
    def __init__(self, *a, **k):
        pass

    async def start(self):
        raise RuntimeError("no mic in tests")


@linux
def test_what_s_up_gives_the_briefing_now_whatever_the_quiet_rules_say(tmp_path):
    w = World()
    w.dnd = True
    one = FakeOneOff(reply="Good morning. Nothing needs you.")

    async def steps(d):
        await d.respond("what's up?", source="voice")
    d = harnessed(tmp_path, steps, engine=lambda d: make(d, Clock(at(9)), w, one))
    assert d.said == [("Good morning. Nothing needs you.", {})]
    assert d.brain.asked == []                                         # not the conversation
    rec = d.history[-1]
    assert rec["proactive"] == ["briefing"] and rec["brain"] == "claude" and rec["transcript"] == "what's up?"
    assert "Good morning. Nothing needs you." in d._earlier[-1]        # the brain hears of it next time
    assert briefing.due(d._proactive.state, at(9, 5)) is None          # it counts as the day's briefing


@linux
def test_what_s_up_goes_to_the_brain_with_briefings_off(tmp_path):
    settings.CONFIG_FILE.write_text("[proactive]\nbriefing = false\n")

    async def steps(d):
        await d.respond("what's up", source="voice")
    d = harnessed(tmp_path, steps, engine=lambda d: make(d, Clock(at(9))))
    assert d.brain.asked == ["what's up"]


@linux
def test_a_stopped_what_s_up_says_nothing(tmp_path):
    async def steps(d):
        await d.respond("brief me", source="voice")
    d = harnessed(tmp_path, steps, engine=lambda d: make(d, Clock(at(9)), oneoff=FakeOneOff(error=Interrupted("x"))))
    assert d.said == [] and d.history[-1]["reply"] == "(cancelled)"


@linux
def test_stop_stops_only_the_what_s_up_being_written_through_the_daemon(tmp_path, monkeypatch):
    one = FakeOneOff(block=True)
    held = {}
    killed = []
    monkeypatch.setattr(oneoff_mod.os, "killpg", lambda pid, sig: killed.append(pid))

    class Running:                                                     # the automatic call's process
        pid = 5150

        def kill(self):
            killed.append("leader")

    async def steps(d):
        auto = held["auto"] = d._proactive._auto = one.call()          # an automatic briefing being written
        auto.proc, auto.pgid = Running(), 5150
        await asyncio.to_thread(d._proactive.collect, at(9))          # the record loaded: what waits, waits
        with d._proactive._lock:
            d._proactive.queue.add(it("job:x", "job", "The build command has finished.", at(9)))
            held["waiting"] = sorted(x["key"] for x in d._proactive.queue.items)
        task = asyncio.create_task(d.respond("what's up", source="voice"))
        assert await asyncio.to_thread(one.entered.wait, 10)
        await d.cancel()
        await asyncio.wait_for(task, 10)
    d = harnessed(tmp_path, steps, engine=lambda d: make(d, Clock(at(9)), oneoff=one))
    assert d.said == [] and d.history[-1]["reply"] == "(cancelled)"
    assert one.asked[-1]["call"].stopped and not held["auto"].stopped
    assert killed == []                                                # the automatic call's process lives
    assert "job:x" in held["waiting"]
    assert sorted(x["key"] for x in d._proactive.queue.items) == held["waiting"]   # nothing consumed


@linux
def test_said_unprompted_like_a_reply_and_kept_in_the_history(tmp_path):
    heard = []

    async def mark():
        heard.append(1)
        return True

    async def steps(d):
        assert await d.speak_proactive("Reminder: Call Sam.", ["reminder"], "none", started=mark) == "heard"
    d = harnessed(tmp_path, steps)
    assert d.said == [("Reminder: Call Sam.", {"proactive": ["reminder"]})] and heard == [1]
    rec = d.history[-1]
    assert rec["source"] == "proactive" and rec["proactive"] == ["reminder"] and rec["reply"] == "Reminder: Call Sam."
    assert "Reminder: Call Sam." in d._earlier[-1]


@linux
def test_nothing_is_said_unprompted_while_anything_is_going_on(tmp_path):
    async def steps(d):
        d.state = "thinking"
        assert not d.proactive_clear() and await d.speak_proactive("x", ["job"]) == "refused"
        d.state = "idle"
        d.listening = object()                                         # the talk key is held
        assert await d.speak_proactive("x", ["job"]) == "refused"
        d.listening = None
        d._wipe_pending = time.monotonic()                             # waiting on "wipe your memory?"
        assert await d.speak_proactive("x", ["job"]) == "refused"
        d._wipe_pending = None
        await d.busy.acquire()                                         # a request is being answered
        assert await d.speak_proactive("x", ["job"]) == "refused"
        d.busy.release()
        assert await d.speak_proactive("x", ["job"], ok=lambda: False) == "refused"   # e.g. memory wiped
        assert d.proactive_clear()
    d = harnessed(tmp_path, steps)
    assert d.said == [] and d.history == []


@linux
def test_an_unanswered_wipe_question_holds_it_back_only_while_it_can_be_answered(tmp_path):
    async def steps(d):
        d._wipe_pending = time.monotonic() - TOKEN_TTL - 1
        assert d.proactive_clear()
        d._wipe_pending = time.monotonic()
        assert not d.proactive_clear()
    harnessed(tmp_path, steps)


@linux
def test_a_wipe_is_offered_when_only_the_proactive_record_is_left(tmp_path):
    async def steps(d):
        record.path().parent.mkdir(parents=True, exist_ok=True)
        record.path().write_text("{}")
        await d.ask_wipe("wipe your memory", "voice")
    d = harnessed(tmp_path, steps)
    assert d.said[-1][0].startswith("Wipe everything I remember about you?")


@linux
def test_a_press_of_the_talk_key_stops_it_and_it_is_said_again_later(tmp_path, monkeypatch):
    monkeypatch.setattr(daemon, "Listening", _NoMic)
    voice = _Voice()

    async def steps(d):
        d.settings["voice"] = True
        task = asyncio.create_task(d.speak_proactive("Reminder: Call Sam.", ["reminder"], "none"))
        assert await asyncio.to_thread(voice.started.wait, 10)        # it is speaking
        assert d.state == "speaking" and d.states[-1][1]["proactive"] == ["reminder"]
        await d.press()                                                # the user starts talking
        assert await task == "requeue"                                 # cut off: not heard
        assert voice.stopped.is_set() and not d.busy.locked()          # nothing holds up the request
    harnessed(tmp_path, steps, voice=voice)


@linux
def test_a_quiet_rule_coming_on_stops_it_mid_sentence(tmp_path, monkeypatch):
    monkeypatch.setattr(daemon, "WATCH_EVERY", 0.01)
    voice = _Voice()
    taken = threading.Event()

    async def steps(d):
        d.settings["voice"] = True
        task = asyncio.create_task(d.speak_proactive("Reminder: Call Sam.", ["reminder"], "none",
                                                     watch=taken.is_set))
        assert await asyncio.to_thread(voice.started.wait, 10)
        taken.set()                                                    # a call starts: the mic is taken
        assert await asyncio.wait_for(task, 10) == "requeue"
        assert voice.stopped.is_set() and not d.busy.locked()
    harnessed(tmp_path, steps, voice=voice)


@linux
def test_with_the_voice_off_stop_and_the_talk_key_end_the_bubble_at_once(tmp_path, monkeypatch):
    monkeypatch.setattr(daemon, "Listening", _NoMic)
    long = "Reminder: Call Sam about the lease, and the bank, and the plants. " * 4
    heard = []

    async def mark():
        heard.append(1)
        return True

    async def steps(d):
        d.settings["voice"] = False
        for end, want in ((d.cancel, "heard"), (d.press, "requeue")):
            task = asyncio.create_task(d.speak_proactive(long, ["reminder"], "none", started=mark))
            while d.state != "speaking":
                await asyncio.sleep(0)
            await end()
            assert await asyncio.wait_for(task, 1) == want             # not the 8 seconds of reading time
            assert not d.busy.locked()
            d.listening, d.state = None, "idle"
    harnessed(tmp_path, steps, real_say=True)
    assert heard == [1, 1]


@linux
def test_the_loop_runs_only_while_memory_and_a_proactive_setting_are_on(tmp_path, monkeypatch):
    made = []

    class Idle:
        oneoff = FakeOneOff()

        def __init__(self):
            self.closed = False

        async def run(self):
            await asyncio.Event().wait()

        async def close(self, task):
            self.closed = True
            task.cancel()
            with contextlib.suppress(BaseException):
                await task
    monkeypatch.setattr(daemon.Daemon, "_new_proactive", lambda self: made.append(Idle()) or made[-1])

    async def steps(d):
        assert d._sync_proactive() is None                             # not serving: never
        assert d._proactive_task is None
        d._serving = True
        await d._sync_proactive()
        assert d._proactive_task and len(made) == 1
        assert d._sync_proactive() is None                             # one at a time
        d.settings.update({"proactive.briefing": False, "proactive.interrupts": False})
        await d._sync_proactive()
        assert d._proactive_task is None and d._proactive is None and made[0].closed
        d.settings.update({"proactive.briefing": True})
        await d._sync_proactive()
        assert len(made) == 2
        memory.set_enabled(False)                                      # what set_memory does, then this
        await d._sync_proactive()
        assert d._proactive_task is None and made[1].closed
        assert d._sync_proactive() is None                             # nothing left to stop: no task
    harnessed(tmp_path, steps)


@linux
def test_a_wipe_starts_the_record_afresh_and_memory_off_writes_nothing():
    scheduler.remind(memory.open_store(), "Call Sam", "2026-11-30T17:00", DAY)
    host = Host(briefing=False)
    e = make(host, Clock(at(17, 0)))
    drive(e, 10)
    assert record.path().exists()
    memory.wipe()
    assert not record.path().exists()
    drive(e, 10)
    assert len(host.spoken) == 1 and not record.path().exists()       # nothing left to say, nothing written
    memory.set_enabled(False)
    data, gen = record.load()
    assert data == record.fresh() and not record.save(data, gen) and not record.path().exists()


def test_with_memory_off_what_s_up_is_an_ordinary_request(tmp_path):
    settings.CONFIG_FILE.write_text("[memory]\nenabled = false\n")

    async def steps(d):
        d._serving = True
        assert d._sync_proactive() is None                             # starts nothing
        await d.respond("what's up", source="voice")
    d = harnessed(tmp_path, steps)
    assert d._proactive is None and d.brain.asked == ["what's up"]


# --- round two: the real delivery path, the briefing's day, secrets, events ---------------------------

class _Quick(_Voice):
    """A voice that says it at once; what was on disk when its audio began is kept."""

    def speak(self, text, cancel=None):
        self.at_audio = (dict(on_disk()["fired"]), list(on_disk()["pending"]))
        self.played = True
        self.spoken.append(text)
        return True


@linux
def test_through_the_daemon_it_is_marked_before_any_audio_so_a_crash_mid_sentence_counts_as_heard(tmp_path):
    settings.CONFIG_FILE.write_text("[proactive]\nbriefing = false\n")
    scheduler.remind(memory.open_store(), "Call Sam", "2026-11-30T17:00", DAY)
    voice = _Quick()

    async def steps(d):
        d.settings["voice"] = True
        e = d._proactive
        for _ in range(20):
            if voice.spoken:
                break
            e.clock.t += await e.step()
    harnessed(tmp_path, steps, voice=voice, engine=lambda d: make(d, Clock(at(17, 0))))
    assert voice.spoken == ["Reminder: Call Sam."]
    fired, pending = voice.at_audio
    assert fired and pending == []                                     # on disk before a word played
    later = Host(briefing=False)                                       # the daemon died while it spoke
    drive(make(later, Clock(at(17, 1))), 60)
    assert later.spoken == []


@linux
def test_stop_while_what_s_up_is_marked_says_nothing_and_puts_it_back(tmp_path):
    scheduler.remind(memory.open_store(), "Call Sam", "2026-11-30T17:00", DAY)

    def engine(d):
        e = make(d, Clock(at(17, 1)), oneoff=FakeOneOff())
        real = e.delivered

        async def stopping(b):
            undo = await real(b)
            await d.cancel()                                           # Stop, as it was being marked
            return undo
        e.delivered = stopping
        return e

    async def steps(d):
        await d.respond("what's up", source="voice")
    d = harnessed(tmp_path, steps, engine=engine)
    assert d.said == [] and d.history[-1]["reply"] == "(cancelled)"
    assert not on_disk()["fired"] and on_disk()["briefed_day"] == ""   # undone before the lock was let go
    assert "reminder" in d._proactive.queue.kinds()


@linux
def test_auren_ctl_say_waits_for_what_is_being_said(tmp_path):
    async def steps(d):
        await d.busy.acquire()                                         # a reply is being said
        assert await d.command("say hello there") == "saying"
        for _ in range(5):
            await asyncio.sleep(0)
        assert d.said == []                                            # it doesn't talk over it
        d.busy.release()
        for _ in range(20):
            if d.said:
                break
            await asyncio.sleep(0)
    d = harnessed(tmp_path, steps)
    assert d.said == [("hello there", {})]


@linux
def test_with_the_voice_off_a_reply_s_bubble_isn_t_ended_early(tmp_path):
    async def steps(d):
        d.settings["voice"] = False
        task = asyncio.create_task(d.say("The answer is four."))
        while d.state != "speaking":
            await asyncio.sleep(0)
        assert d._bubble is None                                       # nothing for Stop to cut short
        d._end_say("stopped")
        for _ in range(5):
            await asyncio.sleep(0)
        assert not task.done()                                         # it keeps its reading time
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    harnessed(tmp_path, steps, real_say=True)


@linux
def test_turning_the_loop_off_mid_sentence_stops_the_voice_and_goes_idle(tmp_path, monkeypatch):
    voice = _Voice()
    made = []

    class Speaking:
        oneoff = FakeOneOff()

        def __init__(self, d):
            self.d, self.closed = d, False

        async def run(self):
            await self.d.speak_proactive("Reminder: Call Sam.", ["reminder"], "none")
            await asyncio.Event().wait()

        async def close(self, task):
            self.closed = True
            task.cancel()
            with contextlib.suppress(BaseException):
                await task
    monkeypatch.setattr(daemon.Daemon, "_new_proactive", lambda self: made.append(Speaking(self)) or made[-1])

    async def steps(d):
        d.settings["voice"] = True
        d._serving = True
        await d._sync_proactive()
        assert await asyncio.to_thread(voice.started.wait, 10)        # it is speaking
        assert d.state == "speaking"
        d.settings.update({"proactive.briefing": False, "proactive.interrupts": False})
        await d._sync_proactive()
        assert made[0].closed and voice.stopped.is_set()
        assert d.state == "idle" and not d.busy.locked()
    harnessed(tmp_path, steps, voice=voice)


def test_the_recorder_is_marked_as_auren_s_own_only_while_proactive_runs(monkeypatch):
    from auren import ears
    monkeypatch.setattr(ears, "MAC", False)
    monkeypatch.setattr(ears, "secret", lambda name: "key")
    started = []

    class Out:
        async def read(self, n):
            return b""

    async def exec_(*args, **kwargs):
        started.append(list(args))
        return types.SimpleNamespace(stdout=Out())

    async def no_stream(self, url, key):
        pass
    monkeypatch.setattr(ears.asyncio, "create_subprocess_exec", exec_)
    monkeypatch.setattr(ears.Listening, "_stream", no_stream)

    async def go():
        for tag in (True, False):
            listen = ears.Listening([], tag=tag)
            await listen.start()
            await asyncio.gather(*listen._tasks)
    asyncio.run(go())
    tagged, plain = started
    assert tagged[0] == plain[0] == "pw-record" and "-P" not in plain
    props = json.loads(tagged[tagged.index("-P") + 1])
    assert props == {OWN_STREAM: str(os.getpid())}
    sources = [{"index": 1, "name": "alsa_input.mic"}]
    assert not mic(_pactl([_stream(None, **props)], sources), own=os.getpid())   # the probe skips it
    assert mic(_pactl([_stream(None)], sources), own=os.getpid())               # the untagged one counts


@linux
def test_a_press_tags_the_recorder_only_while_the_loop_runs(tmp_path, monkeypatch):
    tags = []

    class Ears(_NoMic):
        def __init__(self, *a, tag=False, **k):
            tags.append(tag)
    monkeypatch.setattr(daemon, "Listening", Ears)

    async def steps(d):
        await d.press()                                                # memory off or loop stopped: plain
        d.listening, d.state = None, "idle"
        d._proactive = make(d, Clock(at(9)))
        await d.press()
    harnessed(tmp_path, steps)
    assert tags == [False, True]


@linux
def test_the_briefing_takes_in_the_day_until_four_across_the_clocks_changing(zone):
    zone("America/New_York")
    st = memory.open_store()
    back = dt.datetime(2026, 11, 1, 0, 55)                             # the night the clocks go back
    scheduler.remind(st, "Call Sam", "2026-11-01T03:30", back)
    e = make(Host(), Clock(back.timestamp()))
    assert [t for t, _ in e.facts(back.timestamp(), None)[1]] == ["Call Sam"]
    forward = dt.datetime(2026, 3, 8, 0, 55)                           # the night they go forward
    scheduler.remind(st, "Feed the cat", "2026-03-08T03:45", forward)
    scheduler.remind(st, "Water the plants", "2026-03-08T04:30", forward)
    e = make(Host(), Clock(forward.timestamp()))
    assert [t for t, _ in e.facts(forward.timestamp(), None)[1]] == ["Feed the cat"]


@linux
def test_a_failed_service_named_with_a_secret_is_counted_not_named():
    memory.open_store().save("purple-otter-42", "secrets", "wifi")
    w = World()
    w.failed = ["purple-otter-42.service", "waybar"]
    e = make(Host(), Clock(at(9)), w)
    assert e.facts(at(9), None)[3] == ["Failed user services: waybar, and 1 more"]
    w.failed = ["purple-otter-42.service"]
    assert e.facts(at(9), None)[3] == ["A user service failed"]


@linux
def test_a_written_briefing_kept_for_later_is_checked_again_for_secrets():
    w = World()
    host, one = Host(), FakeOneOff()
    one.on_ask = lambda: setattr(w, "dnd", True)                       # held: written, kept for later
    e = make(host, Clock(at(9)), w, one)
    drive(e, 30)
    assert host.spoken == [] and e._composed
    one.on_ask, w.dnd = None, False
    memory.open_store().save("Sam at five", "secrets", "pin")         # saved as a secret meanwhile
    drive(e, 30)
    assert len(host.spoken) == 1 and "Sam at five" not in host.spoken[0][0] and host.spoken[0][2] == "none"


@linux
def test_an_automatic_briefing_consumes_only_the_reminders_it_names():
    st = memory.open_store()
    scheduler.remind(st, "Call the bank", "2026-11-30T09:01", DAY)
    scheduler.remind(st, "Water the plants", "2026-11-30T09:01", DAY)
    host = Host()
    e = make(host, Clock(at(9, 2)), oneoff=FakeOneOff(reply="Good morning. Call the bank today."))
    drive(e, 60)
    assert [s[1] for s in host.spoken] == [["briefing", "reminder"], ["reminder"]]
    assert "Water the plants" in host.spoken[1][0]                     # not named: still said, after
    assert len(on_disk()["fired"]) == 2


@linux
def test_a_plain_briefing_names_every_reminder_and_consumes_them_all():
    st = memory.open_store()
    scheduler.remind(st, "Call the bank", "2026-11-30T09:01", DAY)
    scheduler.remind(st, "Water the plants", "2026-11-30T09:01", DAY)
    host = Host()
    e = make(host, Clock(at(9, 2)), oneoff=FakeOneOff(error=BrainError("no model")))
    drive(e, 60)
    assert [s[1:] for s in host.spoken] == [(["briefing", "reminder"], "none")]
    assert "Call the bank" in host.spoken[0][0] and "Water the plants" in host.spoken[0][0]
    assert len(on_disk()["fired"]) == 2 and not e.queue


def test_a_pane_that_can_t_be_read_doesn_t_count_as_polled_and_keys_hold_no_names():
    w = World()
    ev = w.events(since=100)
    state = record.fresh()
    w.jobs = {"quick": {"kind": None, "pane_id": "p1", "started": 150}}
    w.screens = {}                                                     # its pane can't be read
    assert ev.poll(state, 200) == [] and state["jobs_polled"] is None
    w.screens = {"p1": "AUREN_EXIT=0\n"}
    got = ev.poll(state, 400)
    assert [x["text"] for x in got] == ["The quick command has finished."]   # ran meanwhile: still news
    assert state["jobs_polled"] == 400
    assert got[0]["job"] == "quick" and "quick" not in got[0]["key"]
    assert state["jobs"] and not any("quick" in k for k in state["jobs"])


@linux
def test_an_update_said_while_the_poll_ran_isn_t_queued_again():
    w = World()
    host = Host(briefing=False)
    e = make(host, Clock(at(10)), w)

    def update():
        with e._lock:
            if e.state is not None:
                e.state["update_said"] = "v0.1.7"                      # a briefing said it meanwhile
        return {"state": "available", "latest": {"tag": "v0.1.7"}}
    e.events.update = update
    drive(e, 30)
    assert host.spoken == [] and not e.queue


def test_a_finished_agent_says_what_it_found_not_only_that_it_finished():
    """"Update me when it's done": the agent's last reply (after the task's echo) goes to a summarizer, and
    the result is said with the finish. Without a summary (none, or it fails), only the finish is said."""
    w = World()
    w.jobs = {"project-count": {"kind": "claude", "pane_id": "p1", "task": "Count my projects", "started": 1,
                                  "asked": 1}}
    w.screens = {"p1": "> Count my projects\nI looked in ~/Projects.\nYou have 14 projects: 9 active, 5 archived.\n"}
    asked = []

    def summarize(task, reply):
        asked.append((task, reply))
        return "You have 14 projects,\n 9 of them active."

    for summary, said in ((summarize, "The Claude job project-count has finished. You have 14 projects, 9 of them active."),
                          (lambda t, r: (_ for _ in ()).throw(RuntimeError("limit")),
                           "The Claude job project-count has finished."),
                          (None, "The Claude job project-count has finished.")):
        ev = Events(jobs=lambda: w.jobs, statuses=lambda: w.statuses, screen=lambda p: w.screens[p],
                    battery=dict, update=lambda: w.update, summarize=summary)
        state: dict = {}
        w.statuses = {"p1": "working"}
        assert ev.poll(state, 10.0) == []
        w.statuses = {"p1": "idle"}
        got = [e["text"] for e in ev.poll(state, 20.0) if e["kind"] == "job"]
        assert got == [said]
    assert asked == [("Count my projects", "I looked in ~/Projects.\nYou have 14 projects: 9 active, 5 archived.")]


def test_the_engine_sums_up_a_finished_job_with_the_brains_mode():
    host = Host()
    one = FakeOneOff(reply="You have 14 projects.")
    p = engine_mod.Proactive(host, oneoff=one)
    assert p._job_answer("Count my projects", "14 projects") == "You have 14 projects."
    assert one.asked[0]["mode"] == "auto" and "Count my projects" in one.asked[0]["message"]
