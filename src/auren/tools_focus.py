"""The brain's Focus Lock, study-session and where-did-I-leave-off tools (focus.py does the work).

Tools register with tools.tool at import; tools.py imports this module before the memory tools. No tool ends
a session: Focus Lock has no early end (the contract, docs/plans/focus-and-phone.md)."""

from __future__ import annotations

import re
from datetime import datetime

from . import focus, leftoff
from .tools import _run, tool


def _clock(t: float) -> str:
    return datetime.fromtimestamp(t).strftime("%H:%M")


def _match_app(name: str, listed: list[dict]) -> dict | None:
    q = name.strip().lower()
    for test in (lambda a: q in (str(a.get("name") or "").lower(), str(a.get("pkg") or "").lower()),
                 lambda a: str(a.get("name") or "").lower().startswith(q),
                 lambda a: re.search(rf"\b{re.escape(q)}\b", str(a.get("name") or "").lower())):
        hits = [a for a in listed if test(a)]
        if hits:
            return hits[0]
    return None


def _resolve(names: list[str]) -> tuple[list[str] | None, list[str], list[str]]:
    """Spoken app names -> phone packages, through the phone's apps.list. Returns (packages or None when the
    phone can't be asked, names not found, names that are never locked)."""
    res = focus.call_phone("apps.list", {}, 10)
    if not res.get("ok"):
        return None, [], []
    listed = [a for a in res.get("apps") or [] if isinstance(a, dict) and a.get("pkg")]
    finance = {a["pkg"] for a in listed if a.get("category") == "finance"}
    focus.run(lambda e: e.finance.update(finance))
    pkgs, missing, never = [], [], []
    for n in names:
        a = _match_app(n, listed)
        if a is None:
            missing.append(n)
        elif a["pkg"] in focus.NEVER_LOCK or a["pkg"] in finance:
            never.append(str(a.get("name") or a["pkg"]))
        elif a["pkg"] not in pkgs:
            pkgs.append(a["pkg"])
    return pkgs, missing, never


def _start(minutes: int, reason: str, apps: list[str] | None, desktop: list[str] | None, kind: str = "focus",
           topic: str = "") -> str:
    notes = []
    pkgs = None                                   # None: the remembered defaults
    if apps:
        pkgs, missing, never = _resolve([str(a) for a in apps])
        if pkgs is None:
            notes.append("The phone couldn't be asked for its apps (not connected), so the remembered app list "
                         "is locked instead: tell the user so.")
        else:
            if missing:
                notes.append(f"Not on the phone: {', '.join(missing)}.")
            if never:
                notes.append(f"Never locked (they stay open): {', '.join(never)}.")
    s = focus.run(lambda e: e.start(minutes, reason, pkgs, kind=kind, topic=topic, desktop=desktop))
    proj = focus.run(lambda e: e.projected())
    phone = ", ".join(s["apps"]) or "none"
    out = (f"Focus Lock started ({kind}): {s['minutes']} minutes, until {_clock(s['endsAt'])}, reason "
           f"{s['reason']!r}. Phone apps locked: {phone}. Desktop windows locked: {', '.join(s['desktop']) or 'none'}. "
           f"Finishing earns +{proj} grace {focus.minute_word(proj)}. It can be undone in the next 10 seconds "
           f"(the Undo on the phone or the desktop); after that it can't end early.")
    if not focus.run(lambda e: e._connected_control()) and s["apps"]:
        out += " No phone with Phone control is connected now: the phone locks its apps once it connects."
    return " ".join([out, *notes])


@tool()
def focus_start(minutes: int, reason: str, apps: list[str] | None = None, desktop: list[str] | None = None) -> str:
    """Start a Focus Lock session: chosen phone apps and distracting desktop windows stay locked until it ends.

    minutes: 25 to 240, in 5-minute steps (quick picks 25, 60, 90). reason: required, at most 120 characters,
    what the user is working on (shown on every lock screen), in their words. apps: phone app names as the user
    says them ("Instagram", "YouTube"), matched against the phone's installed apps; empty or omitted locks the
    remembered list from last time. If the phone isn't connected, the remembered list is used and the result
    says so. desktop: window patterns to lock on the PC (a word or phrase matched in the window title, or
    /regex/); omitted uses the remembered ones (YouTube, Instagram, Reddit, X/Twitter, Netflix, Prime Video by
    default). Terminals, editors, Auren and the browser itself are never locked, only matching pages. Dialer,
    messages, maps, authenticators, banking apps and Settings are never locked on the phone.

    Refused when a session is already running. There is no way to end a session early: it can be undone only
    within 10 seconds of starting (by the user, on the phone or the overlay), extended with focus_extend, or
    paused for 1 to 5 minutes with focus_grace."""
    return _run(_start, minutes, reason, apps, desktop)


def _status() -> dict:
    def look(e: focus.Engine) -> dict:
        e.settle()                        # a grace or session that ran out, the day's floor: saved and sent first
        e.rollover()
        v, now = e.view(), e.clock()
        bank = v["bank"]["seconds"] // 60
        if not v["active"]:
            return {"active": False, "bankMinutes": bank, "say": f"You have {bank} grace minutes in your bank."}
        left = v["endsAt"] - now
        out = {"active": True, "kind": v["kind"], "reason": v["reason"], "topic": v["topic"], "status": v["status"],
               "endsAt": _clock(v["endsAt"]), "remaining": focus.remaining_words(left),
               "remainingMinutes": max(0, int(-(-left // 60))), "bankMinutes": bank, "projection": v["projection"],
               "tries": v["tries"], "graceUntil": _clock(v["graceUntil"]) if v["graceUntil"] > now else None,
               "phoneApps": v["apps"], "say": (f"You have {bank} grace minutes in your bank, with {v['projection']} "
                                               f"more if you finish this session.")}
        if v["status"] == "abandoned":
            out["note"] = "Phone control was turned off: this session earns nothing, the desktop stays locked to its end."
        return out
    return focus.run(look)


@tool(repeatable=True)
def focus_status() -> str:
    """The Focus Lock state: whether a session runs, its reason, time left, grace minutes in the bank, how many
    finishing earns (projection), whether grace is running, and the tries on locked apps. `say` is the line to
    answer "how much grace do I have" with."""
    return _run(_status)


@tool()
def focus_grace(minutes: int) -> str:
    """Use grace: unlock the locked phone apps and desktop windows for 1 to 5 whole minutes, taken from the grace
    bank up front. One grace at a time, and only during a session. This is also the answer when the user asks
    to stop or end a session early, or wants a break: a session can't end early, grace is the way in."""
    def use(e: focus.Engine) -> str:
        s = e.grace(minutes)
        bank = e.data["bank"] // 60
        return (f"Grace for {minutes} {focus.minute_word(minutes)}: unlocked until {_clock(s['graceUntil'])}, then "
                f"locked again. Bank now {bank} {focus.minute_word(bank)}.")
    return _run(focus.run, use)


@tool()
def focus_extend(minutes: int) -> str:
    """Make the running session longer by 5 to 60 minutes. A session can't be shortened or ended early."""
    def extend(e: focus.Engine) -> str:
        s = e.extend(minutes)
        return f"Extended by {minutes} minutes: the session now ends at {_clock(s['endsAt'])}."
    return _run(focus.run, extend)


@tool()
def study_start(topic: str, minutes: int = 50, apps: list[str] | None = None) -> str:
    """Start a study session: a Focus Lock (same rules, same locks, no early end) on a topic, with a spoken
    check-in at each 25-minute mark and a recap question at the end. topic: what the user studies, in their
    words (at most 120 characters; it is the lock screen's reason and the notes' name). minutes: 25 to 240 in
    5-minute steps, 50 by default. apps: as for focus_start (omitted: the remembered list). When it starts, say
    "Study session started. Tell me what you are covering whenever you are ready." When it ends, Auren asks what
    the user learned: save their answer with study_save_recap."""
    return _run(_start, minutes, topic, apps, None, "study", topic)


@tool()
def study_save_recap(topic: str, text: str) -> str:
    """Save the recap of a study session: appended, dated, to the topic's Markdown note in ~/Documents/Auren
    Notes/Study/<topic>.md and to the study log. topic: the session's topic, as it was started. text: a short
    Markdown recap of what the user said they learned, in their words (bullets are fine). Then say "Saved to
    your study notes under <topic>." """
    def save() -> str:
        path = focus.save_recap(topic, text)
        return f"Saved to your study notes under {topic.strip()}. ({path})"
    return _run(save)


@tool(repeatable=True)
def study_stats(days: int = 7) -> str:
    """Study sessions in the last `days` days (7 by default): how many, the minutes studied (finished sessions
    only), the recaps saved, and the minutes by topic."""
    return _run(focus.study_stats, days)


@tool(repeatable=True)
def where_did_i_leave_off() -> str:
    """Where the user left off: the latest snapshot of their work (taken when a focus session ends, when the
    screen locks and when Auren stops): the windows that were open, the focused one, herdr's agents, the last
    few exchanges and the session's topic. `say` is a drafted line in the form "You left off in {app or
    project} on {file or task}, {time ago}. Next up was {next step}."; improve it from the snapshot (35 words
    at most), and leave out the next step when nothing says what it was."""
    return _run(leftoff.summary, viewer=_viewer())


def _viewer() -> str:
    """Who asks: "" for the desk, a phone's device id for a phone's turn (it sees only its own exchanges)."""
    d = getattr(focus.ENGINE, "daemon", None)
    try:
        live = d._live() if d is not None else ()
    except Exception:  # noqa: BLE001 - not the daemon (a test, a script): the desk
        return ""
    return str(live[0].device or "") if live and live[0].origin == "phone" else ""


@tool()
def reopen_where_i_left_off() -> str:
    """Reopen the apps from the latest where-I-left-off snapshot that aren't open now, each on the workspace it
    was on (the view doesn't move). Nothing is closed. Says which opened, which were already open and which
    couldn't be found."""
    return _run(leftoff.reopen)
