"""Reminders: open loops in loops.md that have a due time.

A reminder is an ordinary open loop with one more field in its comment, the instant it is due, kept with
its UTC offset:

    - Call Sam about the lease <!-- id=3f9a2c saved=2026-11-29 due=2026-11-29T17:00+01:00 -->

So a reminder stays at its instant when the machine's time zone changes. A time given without an offset is
local; in the hour the clocks go back it is the first of the two (fold=0), and a time the clocks skip is
refused, with the next one that exists. A stamp without an offset (written before offsets were kept) is
read as local time. Nothing else is kept about it: when Auren has said it, the proactive
record (state.py) notes the fact's id and that due time, so it is said once, across restarts too. One that
came due while Auren wasn't running is said once when it is back. The loop stays open until the user is
done with it (or it is forgotten); giving it a new time makes it due again.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass

from ..memory.store import Store, writing

FORMAT = "%Y-%m-%dT%H:%M"           # how a time is shown and asked for
STAMP = "%Y-%m-%dT%H:%M%:z"         # how a due time is kept: with its UTC offset, an instant
LOOPS = "loops.md"


@dataclass(frozen=True)
class Reminder:
    id: str
    text: str
    due: str                    # as written: 2026-11-29T17:00+01:00 (or, from before offsets, 2026-11-29T17:00)

    @property
    def when(self) -> dt.datetime:
        return parse(self.due)

    def key(self) -> str:
        return f"reminder:{self.id}:{self.due}"


def local(when: dt.datetime) -> dt.datetime:
    """An aware time from `when`: a naive one is this machine's local time (fold=0 if it's ambiguous)."""
    return when.astimezone() if when.tzinfo is None else when


def exists(naive: dt.datetime) -> bool:
    """Does this local wall time happen? Not in the hour the clocks skip when they go forward."""
    back = naive.astimezone().astimezone().replace(tzinfo=None, fold=0)
    return back == naive.replace(fold=0)


def next_existing(naive: dt.datetime) -> dt.datetime:
    """The first local wall time after a skipped one that does happen (02:30 on a spring-forward night:
    03:00)."""
    t = naive.replace(second=0, microsecond=0)
    for _ in range(24 * 60):
        t += dt.timedelta(minutes=1)
        if exists(t):
            return t
    return t


def parse(text: str, strict: bool = False) -> dt.datetime:
    """A due time, as an aware datetime: an ISO date and time. One with a UTC offset is that instant,
    wherever the machine is later; one without is local time, and in the hour that happens twice when the
    clocks go back, the first of the two (fold=0). strict: a local time the clocks skip is refused
    (ValueError, naming the next time that exists). Seconds are dropped. ValueError if it isn't a time."""
    text = (text or "").strip()
    if not text:
        raise ValueError("no time given")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise ValueError("a date alone isn't a time: give the hour too, as YYYY-MM-DDTHH:MM")
    try:
        when = dt.datetime.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{text!r} isn't a time: give it as YYYY-MM-DDTHH:MM") from None
    when = when.replace(second=0, microsecond=0)
    if when.tzinfo is None:
        when = when.replace(fold=0)
        if strict and not exists(when):
            later = next_existing(when)
            raise ValueError(f"{when.strftime(FORMAT)} doesn't happen here: the clocks go forward then. The next "
                             f"time that does is {later.strftime(FORMAT)}")
        when = when.astimezone()
    return when


def remind(store: Store, text: str, when: str, now: dt.datetime) -> tuple[Reminder, dt.datetime]:
    """Save `text` as an open loop due at `when` (see parse), which must be after `now`. It is kept with its
    UTC offset. The same text already open is given the new time, not doubled."""
    due = parse(when, strict=True)
    now = local(now)
    if due <= now.replace(second=0, microsecond=0):
        shown = due.astimezone().strftime(FORMAT)
        raise ValueError(f"{shown} has already passed (it is {now.astimezone().strftime(FORMAT)} now): "
                         "give a time in the future")
    stamp = due.strftime(STAMP)
    with writing(store.root):
        fact = store.save(text, "loops")
        fact = store._change(fact, lambda page, f: f.fields.update(due=stamp))
    return Reminder(fact.id, fact.text, stamp), due


def reminders(store: Store) -> list[Reminder]:
    """Every open loop with a readable due time. One whose time can't be read is skipped."""
    out = []
    for f in store.facts([LOOPS]):
        stamp = f.fields.get("due", "")
        if not stamp:
            continue
        try:
            parse(stamp)
        except ValueError:
            continue
        out.append(Reminder(f.id, f.text, stamp))
    return out


def due(found: list[Reminder], fired: dict, now: dt.datetime) -> list[Reminder]:
    """The reminders whose time has come and that weren't said yet (at this due time), soonest first."""
    now = local(now)
    ready = [r for r in found if r.when <= now and fired.get(r.id) != r.due]
    return sorted(ready, key=lambda r: r.when)


def next_due(found: list[Reminder], fired: dict, now: dt.datetime) -> dt.datetime | None:
    now = local(now)
    later = [r.when for r in found if r.when > now and fired.get(r.id) != r.due]
    return min(later) if later else None


def spoken(r: Reminder, now: dt.datetime) -> str:
    """What Auren says. One said late (Auren wasn't running, or it had to wait) says when it was for."""
    text = r.text.rstrip(".!?")
    now = local(now).astimezone()
    was = r.when.astimezone()                   # shown in the machine's time zone now
    if now - was >= dt.timedelta(minutes=10):
        when = was.strftime("%-I:%M %p").replace(":00 ", " ").lower()
        if was.date() != now.date():
            when += " " + ("yesterday" if was.date() == now.date() - dt.timedelta(days=1)
                           else was.strftime("on %A"))
        return f"A reminder from {when}: {text}."
    return f"Reminder: {text}."


def tidy_fired(fired: dict, found: list[Reminder]) -> dict:
    """Forget what was fired for loops that are gone or closed (a wipe, a forget, a done)."""
    ids = {r.id for r in found}
    return {k: v for k, v in fired.items() if k in ids}


def describe(due: dt.datetime, now: dt.datetime) -> str:
    """'17:00 today', '09:30 tomorrow', '14:00 on Friday 4 December', in local time."""
    due, now = local(due).astimezone(), local(now).astimezone()
    clock = due.strftime("%H:%M")
    if due.date() == now.date():
        return f"{clock} today"
    if due.date() == now.date() + dt.timedelta(days=1):
        return f"{clock} tomorrow"
    return f"{clock} on {due.strftime('%A')} {due.day} {due.strftime('%B %Y')}"
