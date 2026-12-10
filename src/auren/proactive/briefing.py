"""The briefing: 15 to 20 seconds, at most about 60 words, the one reply allowed several sentences.

When (`due`):
- the first time the user is seen on a new day (days start at DAY_STARTS, 4 am), after at least
  FIRST_GAP without them: so working past 4 am doesn't bring one on mid-session;
- when they are back after more than AWAY (4 hours), and the last briefing was more than AWAY ago.

"Seen" is the away signal: the screen isn't locked (quiet.locked: on Omarchy the shell's lock alone,
else Hyprland's session lock, else logind's LockedHint) while the daemon runs.
The last time they were seen is kept in the proactive record, so a suspended laptop, a powered-off one
and a stopped daemon all count as time away, by the wall clock. Omarchy locks the screen after a few idle
minutes, so a long time unlocked means someone is there.

What goes in (`facts`): the time and part of the day, the core of what is remembered, loops due today
(and any overdue), the jobs that finished or failed since the last briefing, and the machine's problems
(battery low, an update ready, user services that failed). A one-off Haiku call (brain/oneoff.py) writes it;
if no model answers, it is put together here from the same facts.

The automatic one waits for quiet like anything else (it is queued), for up to STALE; "what's up" is
answered at once. Loops and news that hold a saved secret's value are left out, and a written briefing that
holds one isn't used (the plain one is).
"""

from __future__ import annotations

import datetime as dt
import re
import time

DAY_STARTS = 4                  # hours: before this it is still the day before
FIRST_GAP = 3600.0              # seconds away before a new day's first sight brings a briefing
AWAY = 4 * 3600.0
MAX_WORDS = 60
STALE = 3 * 3600.0              # an automatic briefing held this long (quiet all along) is dropped

SYSTEM = """You are Auren, a voice assistant on the user's Linux laptop. Write the short spoken briefing \
the user gets at the start of their day or when they come back.

- Start with the greeting you are given. Then say what matters from the facts, most important first: \
reminders and loops due today, jobs that finished or failed, then problems with the machine.
- At most 60 words, about 15 to 20 seconds aloud. Plain spoken sentences: no lists, no markdown, no emojis, \
no ids, no file paths.
- Use only the facts given. Don't invent anything, and don't mention what is missing. If there is \
nothing to report, say so in one short sentence after the greeting.
- Speak to the user as "you". Use what you know about them only to choose and phrase things, not to \
repeat it back."""


def day(at: float) -> str:
    """The day `at` (epoch seconds) belongs to, local time, with days starting at DAY_STARTS."""
    return (dt.datetime.fromtimestamp(at) - dt.timedelta(hours=DAY_STARTS)).date().isoformat()


def day_ends(when: dt.datetime) -> dt.datetime:
    """When the day `when` belongs to ends: the next DAY_STARTS (4 am) on the local wall clock. It is made
    from the local date and the time zone's own rules for that date (mktime), not from the offset in force
    now, so it is right on the days the clocks change."""
    wall = when.astimezone().replace(tzinfo=None) - dt.timedelta(hours=DAY_STARTS)
    nxt = wall.date() + dt.timedelta(days=1)
    at = time.mktime((nxt.year, nxt.month, nxt.day, DAY_STARTS, 0, 0, 0, 0, -1))
    return dt.datetime.fromtimestamp(at).astimezone()


def named(text: str, thing: str) -> bool:
    """Does the briefing `text` name `thing` (a reminder's text)? Two thirds of its words (those of three
    letters or more) are in it; a model may reword the rest."""
    words = {w for w in re.findall(r"[a-z0-9]+", thing.lower()) if len(w) >= 3}
    if not words:
        return bool(thing.strip()) and thing.strip().lower() in text.lower()
    have = set(re.findall(r"[a-z0-9]+", text.lower()))
    return 3 * len(words & have) >= 2 * len(words)


def due(state: dict, now: float) -> str | None:
    """Is a briefing due now that the user is seen? "morning", "back", or None. The caller checked that
    they are present (`now` is a sight of them) and hasn't yet recorded it as last_present."""
    last = state.get("last_present")
    gap = float("inf") if last is None else now - last
    at = state.get("briefed_at")
    if state.get("briefed_day") != day(now) and gap >= FIRST_GAP:
        return "morning"
    if gap > AWAY and (at is None or now - at > AWAY):
        return "back"
    return None


def briefed(state: dict, now: float) -> None:
    state["briefed_day"], state["briefed_at"] = day(now), now


def part_of_day(when: dt.datetime) -> str:
    """night (midnight to DAY_STARTS), morning, afternoon or evening."""
    h = when.hour
    if h < DAY_STARTS:
        return "night"
    return "morning" if h < 12 else "afternoon" if h < 18 else "evening"


def greeting(when: dt.datetime, why: str | None) -> str:
    if why == "back":
        return "Welcome back."
    if part_of_day(when) == "night":
        return "Hello, it's the middle of the night."      # "good night" is a goodbye
    return f"Good {part_of_day(when)}."


def facts(now: dt.datetime, why: str | None, core: str, loops: list[tuple[str, str]], news: list[str],
          machine: list[str]) -> str:
    """The message for the model: one fact per line. loops: (text, due as HH:MM or 'overdue')."""
    lines = [f"Greeting: {greeting(now, why)}",
             f"Now: {now.strftime('%A %d %B, %H:%M')} ({part_of_day(now)})"]
    if why == "back":
        lines.append("The user has been away for a few hours.")
    lines.append("What you know about the user:\n" + (core.strip() or "- nothing saved"))
    lines.append("Due today:\n" + ("\n".join(f"- {t} ({when})" for t, when in loops) if loops else "- nothing"))
    lines.append("Since the last briefing:\n" + ("\n".join(f"- {n}" for n in news) if news else "- nothing"))
    lines.append("The machine:\n" + ("\n".join(f"- {m}" for m in machine) if machine else "- all fine"))
    return "\n".join(lines)


def fallback(now: dt.datetime, why: str | None, loops: list[tuple[str, str]], news: list[str],
             machine: list[str]) -> str:
    """The briefing put together without a model, from the same facts."""
    parts = [greeting(now, why)]
    if loops:
        names = [t.rstrip(".") for t, _ in loops[:3]]
        more = f", and {len(loops) - 3} more" if len(loops) > 3 else ""
        parts.append("Due today: " + "; ".join(names) + more + ".")
    parts += news[:3]
    parts += [m if m.endswith(".") else m + "." for m in machine[:2]]
    if len(parts) == 1:
        parts.append("Nothing needs you right now.")
    return cap(" ".join(parts))


def cap(text: str, words: int = MAX_WORDS) -> str:
    """At most `words` words, cut after the last whole sentence that fits (else at the limit)."""
    text = " ".join(text.split())
    if len(text.split()) <= words:
        return text
    cut = " ".join(text.split()[:words])
    ends = [m.end() for m in re.finditer(r"[.!?](?=\s|$)", cut)]
    if ends and ends[-1] > len(cut) // 3:
        return cut[:ends[-1]]
    return cut.rstrip(",;:") + "."
