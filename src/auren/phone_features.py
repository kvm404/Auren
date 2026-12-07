"""The phone features beyond its screen: asking the phone things (its notifications, clipboard, photos, ringing
it), alerts while the user is away from the PC, and the phone as an approval key. docs/plans/focus-and-phone.md
has the protocol; docs/phone.md says what each does.

- `call` asks the connected phone one `phone.req` op from a tool's thread and waits for its `phone.res`.
- While the user is away from the PC (`Presence`: the screen locked, or no input for `phone.away_after`
  seconds), what Auren would say out loud (an agent or a command finished, a reminder due) also goes to the
  phone as an `alert`, and a yes/no question waiting for the user goes as an approval alert whose Approve
  needs the phone's fingerprint (`safety.phone_key`). Each is cleared (`alert.clear`) once the PC has dealt
  with it: said, answered, gone, or (an approval) the user is back.
- `alert.action` from the phone answers an approval through the daemon's own yes_no, bound to the batch
  of questions the alert was about, so an old Approve approves nothing new.

Nothing here runs until a phone connects: the hook below learns the daemon from the phone server's Hub.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import re
import socket
import subprocess
import time
from collections import deque
from collections.abc import Callable

from .hands.android import PhoneError
from .phone_server import ON_CONNECT, handles

log = logging.getLogger("auren.phone")

TICK = 15.0                 # seconds between looks at what is waiting, while a phone is connected
ALERT_TTL = 3600            # how long the phone keeps an alert that isn't an approval (seconds)
TITLE, BODY = 30, 80        # focus-copy.md's limits for an alert's title and body
APPROVAL = "approval-"      # an approval alert's id: this, then the ask id of the questions it is about

_daemon = None              # the running daemon, once a phone has connected (the Hub knows it)
_task: asyncio.Task | None = None


# --- asking the phone -------------------------------------------------------------------------------

def call(op: str, args: dict | None = None, timeout: float = 10.0) -> dict:
    """One `phone.req` op to the newest connected phone, from a tool's thread: its result ({ok, ...}). Never
    raises: no phone, a silent phone or a stopped server answer {ok: false, error}."""
    d = _daemon
    hub, loop = getattr(d, "phone", None), getattr(d, "loop", None)
    if hub is None or loop is None or loop.is_closed():
        return {"ok": False, "error": "the phone isn't connected: open the Auren app on the phone, or turn on Phone "
                                      "control there so it stays connected"}
    try:
        return asyncio.run_coroutine_threadsafe(hub.call(op, args or {}, timeout), loop).result(timeout + 5)
    except TimeoutError:
        return {"ok": False, "error": "the phone didn't answer"}


def ask(op: str, args: dict | None = None, timeout: float = 10.0) -> dict:
    """call, raising PhoneError with the phone's own words when it says no."""
    out = call(op, args, timeout)
    if not out.get("ok"):
        raise PhoneError(str(out.get("error") or f"the phone couldn't do {op}"))
    return out


# --- is the user at the PC? ---------------------------------------------------------------------------

def _run(cmd: list[str]) -> tuple[int, str]:
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=3)
    return p.returncode, p.stdout


def omarchy_idle(runner: Callable[[list[str]], tuple[int, str]] = _run) -> float | None:
    """How long the Omarchy shell says there has been no input, at least: 0 while there is, its first idle
    timeout (the screensaver's, or the lock's) once it fired. None when it can't tell (no shell, its idle
    monitor is off, e.g. stay-awake)."""
    import shutil
    if not shutil.which("omarchy-shell"):
        return None
    try:
        code, out = runner(["omarchy-shell", "idle", "status"])
        st = json.loads(out) if code == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if not isinstance(st, dict) or not st.get("enabled") or st.get("stayAwake"):
        return None
    if not st.get("idle"):
        return 0.0
    first = [float(st[k]) for k in ("screensaver", "lock") if isinstance(st.get(k), int | float) and st[k] > 0]
    return min(first) if first else 0.0


def _locked() -> bool | None:
    from .proactive import quiet
    try:
        return quiet.locked()
    except Exception:  # noqa: BLE001 - can't tell is neither here nor away
        return None


class Presence:
    """Away: the screen is locked, or there has been no input for `after` seconds. The idle time is the
    shell's first idle timeout when it fired, plus how long it has stayed idle since (the clock is
    injectable, for tests). Where neither can be told (macOS, stay-awake), the user counts as here."""

    def __init__(self, locked: Callable[[], bool | None] = _locked, idle: Callable[[], float | None] = omarchy_idle,
                 clock: Callable[[], float] = time.monotonic):
        self.locked, self.idle, self.clock = locked, idle, clock
        self._since: float | None = None        # when the input stopped, by the clock

    def away(self, after: float) -> bool:
        if self.locked():
            return True
        base = self.idle()
        if not base:
            self._since = None
            return False
        now = self.clock()
        if self._since is None:
            self._since = now - base
        return now - self._since >= after


# --- alerts ---------------------------------------------------------------------------------------

def _cut(text: str, n: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def _approval(batch: list, now: float) -> dict:
    """The alert for the yes/no questions waiting (`batch`: [(token, Pending)]), in focus-copy.md's words."""
    from .daemon import ask_id
    from .safety import TOKEN_TTL

    questions = [p.question for _, p in batch]
    if len(questions) == 1:
        action = questions[0].split("?")[0].strip()
        action = action[:1].lower() + action[1:]
    else:
        action = f"do {len(questions)} things"
    tail = ". Fingerprint required."
    body = "Auren asks to " + action
    if len(body) + len(tail) > BODY:
        body = _cut(body, BODY - len(tail))
    until = min(p.at for _, p in batch) + TOKEN_TTL
    return {"type": "alert", "id": APPROVAL + ask_id(batch), "kind": "approval", "title": "Approval needed",
            "body": body + tail,
            "actions": [{"id": "approve", "label": "Approve", "biometric": True}, {"id": "deny", "label": "Deny"}],
            "ask": "\n".join(questions), "ttl": max(1, int(until - now))}


def _clock(due: str) -> str:
    try:
        return dt.datetime.fromisoformat(due).astimezone().strftime("%H:%M")
    except (TypeError, ValueError):
        return ""


_REMINDER = re.compile(r"^(?:Reminder: |A reminder from [^:]*: )(.*?)\.?$")
_EXIT = re.compile(r"exit code (-?\d+)")


def _spoken(it: dict, host: str) -> dict | None:
    """The alert for one thing Auren has queued to say (proactive's queue), or None for kinds that aren't
    alerts (a briefing, an update, ...)."""
    text = str(it.get("text") or "")
    if it.get("kind") == "reminder":
        m = _REMINDER.match(text)
        what = m.group(1) if m else text
        when = _clock(str(it.get("due") or ""))
        tail = f" · {when}" if when else ""
        title, kind, body = "Reminder due", "reminder", _cut(what, BODY - len(tail)) + tail
    elif it.get("kind") == "job" and "failed" in it:           # a command (an agent's job has no exit)
        m = _EXIT.search(text)
        code = m.group(1) if m else ("1" if it["failed"] else "0")
        title, kind, body = "Command finished", "command", _cut(f"{it.get('job') or 'The command'} exited {code}.", BODY)
    elif it.get("kind") == "job":
        title, kind, body = "Agent finished", "agent", _cut(f"{it.get('job') or 'An agent'} finished on {host}.", BODY)
    else:
        return None
    return {"type": "alert", "id": "said-" + str(it["key"])[:56], "kind": kind, "title": title, "body": body,
            "actions": [], "ttl": ALERT_TTL}


class Alerts:
    """What the phone has been alerted to and not yet told is over (by alert id), and the step that decides
    what to send next."""

    def __init__(self, presence: Presence | None = None, host: str = ""):
        self.presence = presence or Presence()
        self.host = host or socket.gethostname()
        self.live: dict[str, dict] = {}                 # id -> the alert sent (and "_ask": an approval's ask id)
        self.cleared: deque[str] = deque(maxlen=20)     # recently cleared, for a phone that missed it

    def tick(self, daemon, away: bool, now: float | None = None) -> list[dict]:
        """The messages for the phones now: new alerts, and clears for what is over."""
        from .daemon import SESSION, ask_id

        now = time.time() if now is None else now
        s = daemon.settings
        alerts_on, key_on = s.get("phone.alerts", True) is True, s.get("safety.phone_key", True) is True
        want: dict[str, dict] = {}
        batch = daemon.tools.confirmations.batch(SESSION)
        if batch and away and key_on:
            a = _approval(batch, now)
            want[a["id"]] = {**a, "_ask": ask_id(batch)}
        engine = getattr(daemon, "_proactive", None)
        for it in list(engine.queue.items) if engine is not None and alerts_on else []:
            a = _spoken(it, self.host)
            if a and (a["id"] in self.live or away):    # once sent, it stays until it is said
                want[a["id"]] = a
        out = [{"type": "alert.clear", "id": i} for i in self.live if i not in want]
        for i in out:
            self.forget(i["id"])
        for i, a in want.items():
            if i not in self.live:
                self.live[i] = a
                out.append(shown(a))
        return out

    def forget(self, alert_id: str) -> None:
        if self.live.pop(alert_id, None) is not None:
            self.cleared.append(alert_id)

    def act(self, daemon, alert_id: str, action: str, biometric: bool, turn: Callable) -> str:
        """The phone's Approve or Deny on an alert. Approve needs the fingerprint (biometric true); both go
        through the daemon's yes_no, bound to the questions the alert showed."""
        a = self.live.get(alert_id)
        if a is None:
            return "that alert is no longer open"
        if a["kind"] != "approval":
            return "ok"
        if daemon.settings.get("safety.phone_key", True) is not True:
            return "error: the phone isn't an approval key here (safety.phone_key is off)"
        if action not in ("approve", "deny"):
            return f"error: unknown action {str(action)[:20]!r}"
        if action == "approve" and not biometric:
            return "error: approving from the phone needs your fingerprint"
        status = daemon.yes_no(action == "approve", turn(), "phone", a["_ask"])
        if status.startswith(("approved", "dropped")) or status == "that question is no longer open":
            self.forget(alert_id)
        return status


def shown(alert: dict) -> dict:
    """The alert as the phone gets it (without what only the PC keeps)."""
    return {k: v for k, v in alert.items() if not k.startswith("_")}


_alerts = Alerts()


async def _watch(daemon) -> None:
    """While a phone is connected: every TICK, whether the user is away, and what to alert or clear."""
    try:
        while (hub := daemon.phone) is not None and hub.conns:
            try:
                after = float(daemon.settings.get("phone.away_after", 300))
                away = await asyncio.to_thread(_alerts.presence.away, after)
                for msg in _alerts.tick(daemon, away):
                    hub.broadcast(msg)
            except Exception:  # noqa: BLE001 - a bad look never stops the next one
                log.exception("phone alerts failed")
            await asyncio.sleep(TICK)
    finally:
        global _task
        _task = None


def _connected(hub, conn) -> None:
    """A phone connected: it gets the alerts still open (and the clears it may have missed), and the
    watch starts if it isn't running."""
    global _daemon, _task
    _daemon = hub.daemon
    for i in _alerts.cleared:
        conn.send({"type": "alert.clear", "id": i})
    for a in _alerts.live.values():
        conn.send(shown(a))
    if _task is None:
        _task = asyncio.get_running_loop().create_task(_watch(hub.daemon))


ON_CONNECT.append(_connected)


@handles("alert.action")
async def _alert_action(hub, conn, msg: dict) -> dict:
    rid = str(msg.get("id") or "")[:64]
    status = _alerts.act(hub.daemon, rid, str(msg.get("action") or ""), msg.get("biometric") is True,
                         lambda: hub._turn(rid, conn.device))
    if rid not in _alerts.live and rid in _alerts.cleared:
        hub.broadcast({"type": "alert.clear", "id": rid})        # the other phones drop it too
    return {"type": "ack", "id": rid, "status": status}


@handles("phone.event")
async def _phone_event(hub, conn, msg: dict) -> None:
    log.info("phone %s: %s", conn.device.get("id"), str(msg.get("event") or "")[:40])
    return None
