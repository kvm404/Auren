"""Auren speaking first (decision 0004, "Speaking first"): reminders that come due, a few events worth
hearing about (an agent job finished, the battery running low, an update ready) and a short briefing at
the start of the day or after a long time away.

It all rides on memory: nothing here runs unless `memory.enabled()` is true and the matching
`[proactive]` setting is on (`briefing`, `interrupts`, `heartbeat`). Linux only: on macOS nothing runs. With memory off
the daemon is what it was before: no task is started and no file is read or written.

    scheduler.py   reminders: open loops in loops.md with a `due=` time
    quiet.py       when Auren keeps quiet (do not disturb, fullscreen, the mic in use, the screen locked)
    events.py      jobs, battery and update, polled cheaply
    queue.py       what waits to be said, and how several things become one sentence or two
    briefing.py    when a briefing is due, what goes in it, and how it is written
    heartbeat.py   now and then, one cheap call: is anything worth saying? (off by default)
    (brain/oneoff.py: the one Haiku call outside the conversation, no other model)
    engine.py      the loop the daemon runs
    state.py       the small record that makes each thing said once
"""

from __future__ import annotations

from .. import config, memory


def active() -> bool:
    """Memory is on, and this isn't a Mac: the ground everything here stands on."""
    return not config.MAC and memory.enabled()


def briefing_on(settings: dict) -> bool:
    return active() and settings.get("proactive.briefing", True) is not False


def interrupts_on(settings: dict) -> bool:
    return active() and settings.get("proactive.interrupts", True) is not False


def heartbeat_on(settings: dict) -> bool:
    return active() and settings.get("proactive.heartbeat", False) is True


def wanted(settings: dict) -> bool:
    """Should the daemon run the proactive loop at all?"""
    return briefing_on(settings) or interrupts_on(settings) or heartbeat_on(settings)
