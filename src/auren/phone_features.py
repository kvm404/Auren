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
  of questions the alert was about, so an old Approve approves nothing new. Approve must be signed by the
  phone's approval key (`key.register`: an Android Keystore key that only a strong fingerprint unlocks)
  over the alert's single-use challenge; a plain `answer` yes for that batch is refused.

Nothing here runs until a phone connects: the hook below learns the daemon from the phone server's Hub.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import datetime as dt
import json
import logging
import re
import secrets
import socket
import subprocess
import time
from collections import deque
from collections.abc import Callable

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from . import config, phone
from .hands.android import PhoneError
from .phone_server import ON_CONNECT, handles

log = logging.getLogger("auren.phone")

TICK = 15.0                 # seconds between looks at what is waiting, while a phone is connected
ALERT_TTL = 3600            # how long the phone keeps an alert that isn't an approval (seconds)
TITLE, BODY = 30, 80        # focus-copy.md's limits for an alert's title and body
APPROVAL = "approval-"      # an approval alert's id: this, then the ask id of the questions it is about

SLACK = 5.0                 # seconds a tool's thread waits past a call's own timeout
KEYS_FILE = config.STATE_DIR / "phone-keys.json"     # each device's approval key (protocol v2, 1)
SIGNED = "auren-approval\n{id}\n{action}\n{challenge}"  # what the phone's key signs

_daemon = None              # the running daemon, once a phone has connected (the Hub knows it)
_task: asyncio.Task | None = None


# --- asking the phone -------------------------------------------------------------------------------

NOT_CONNECTED = ("the phone isn't connected: open the Auren app on the phone, or turn on Phone control there so it "
                 "stays connected")


async def _send(hub, op: str, args: dict, timeout: float, device: str, deadline: float) -> dict:
    """On the loop: the op to `device`'s phone (the newest connected one if ""), unless the caller has given
    up meanwhile (`deadline`, by the monotonic clock). The result says which phone answered (`_device`)."""
    if time.monotonic() >= deadline:
        return {"ok": False, "error": "the phone didn't answer"}
    if not device:
        newest = sorted(hub.conns, key=lambda c: c.since)
        device = newest[-1].device["id"] if newest else ""
    if not device:
        return {"ok": False, "error": NOT_CONNECTED}
    return {**await hub.call(op, args, timeout, device=device), "_device": device}


def call(op: str, args: dict | None = None, timeout: float = 10.0, device: str = "") -> dict:
    """One `phone.req` op to `device`'s phone (else the newest connected one), from a tool's thread: its
    result ({ok, ..., _device}). Never raises: no phone, a silent phone or a stopped server answer
    {ok: false, error}. A call given up on is cancelled, and never sent late."""
    d = _daemon
    hub, loop = getattr(d, "phone", None), getattr(d, "loop", None)
    if hub is None or loop is None or loop.is_closed():
        return {"ok": False, "error": NOT_CONNECTED}
    wait = timeout + SLACK
    fut = asyncio.run_coroutine_threadsafe(_send(hub, op, args or {}, timeout, device, time.monotonic() + wait), loop)
    try:
        return fut.result(wait)
    except TimeoutError:
        fut.cancel()
        return {"ok": False, "error": "the phone didn't answer"}


def ask(op: str, args: dict | None = None, timeout: float = 10.0, device: str = "") -> dict:
    """call, raising PhoneError with the phone's own words when it says no."""
    out = call(op, args, timeout, device)
    if not out.get("ok"):
        raise PhoneError(str(out.get("error") or f"the phone couldn't do {op}"))
    return out


# --- the approval key ----------------------------------------------------------------------------------

def _keys() -> dict:
    try:
        data = json.loads(KEYS_FILE.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _public_key(b64: str) -> ec.EllipticCurvePublicKey:
    """A P-256 public key from base64 X.509 SubjectPublicKeyInfo DER. Raises ValueError."""
    try:
        key = serialization.load_der_public_key(base64.b64decode(b64, validate=True))
    except (binascii.Error, ValueError, TypeError) as e:
        raise ValueError(f"not a public key: {e}") from None
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError("not an EC P-256 key")
    return key


def register_key(device: str, public_key: str, alg: str) -> str:
    """key.register: a device's approval key, kept if it has none. The same key again is fine; another one
    is refused (a phone that lost its key pairs again, as a new device)."""
    if alg != "ES256":
        return "error: the approval key must be ES256"
    try:
        _public_key(public_key)
    except ValueError as e:
        return f"error: {e}"
    keys = _keys()
    have = keys.get(device, {}).get("publicKey")
    if have:
        return "ok" if have == public_key else ("error: a different approval key is registered: pair the phone "
                                                "again to replace it")
    paired = {d["id"] for d in phone.devices()}
    keys = {k: v for k, v in keys.items() if k in paired}       # unpaired phones' keys go
    keys[device] = {"publicKey": public_key, "alg": alg, "at": time.time()}
    phone._write(KEYS_FILE, json.dumps(keys, indent=1))
    log.info("phone %s: approval key registered", device)
    return "ok"


def verify(device: str, alert_id: str, action: str, challenge: str, signature: str) -> str | None:
    """Why the phone's signature doesn't approve this (None: it does)."""
    have = _keys().get(device, {}).get("publicKey")
    if not have:
        return "error: this phone has no approval key: open the Auren app with a fingerprint set up, then try again"
    if not signature:
        return "error: the approval isn't signed with your fingerprint"
    try:
        sig = base64.b64decode(signature, validate=True)
        _public_key(have).verify(sig, SIGNED.format(id=alert_id, action=action, challenge=challenge).encode(),
                                 ec.ECDSA(hashes.SHA256()))
    except (binascii.Error, ValueError, InvalidSignature):
        return "error: the fingerprint signature doesn't match"
    return None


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
    """The alert for the yes/no questions waiting (`batch`: [(token, Pending)]), in focus-copy.md's words: the
    body names the first and counts the rest; `detail` and `ask` hold every question in full."""
    from .daemon import ask_id
    from .safety import TOKEN_TTL

    questions = [p.question for _, p in batch]
    action = questions[0].split("?")[0].strip()
    action = action[:1].lower() + action[1:]
    more = f" (+{len(questions) - 1} more)" if len(questions) > 1 else ""
    tail = ". Fingerprint required."
    body = _cut("Auren asks to " + action, BODY - len(tail) - len(more)) + more + tail
    detail = questions[0] if len(questions) == 1 else "\n".join("• " + q for q in questions)
    return {"type": "alert", "id": APPROVAL + ask_id(batch), "kind": "approval", "title": "Approval needed",
            "body": body, "detail": detail,
            "actions": [{"id": "approve", "label": "Approve", "biometric": True}, {"id": "deny", "label": "Deny"}],
            "ask": "\n".join(questions), "challenge": base64.b64encode(secrets.token_bytes(32)).decode(),
            "_until": min(p.at for _, p in batch) + TOKEN_TTL, "_ask": ask_id(batch)}


def _clock(due: str) -> str:
    try:
        return dt.datetime.fromisoformat(due).astimezone().strftime("%H:%M")
    except (TypeError, ValueError):
        return ""


_REMINDER = re.compile(r"^(?:Reminder: |A reminder from [^:]*: )(.*?)\.?$")
_EXIT = re.compile(r"exit code (-?\d+)")


def _spoken(it: dict, host: str, now: float) -> dict | None:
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
            "actions": [], "_until": now + ALERT_TTL}


def keyed_devices(daemon) -> set[str]:
    """The connected phones that have an approval key: only they can approve, so only then do approvals go."""
    conns = getattr(getattr(daemon, "phone", None), "conns", None) or ()
    keys = _keys()
    return {c.device["id"] for c in conns if c.device["id"] in keys}


class Alerts:
    """What the phone has been alerted to and not yet told is over (by alert id), and the step that decides
    what to send next."""

    def __init__(self, presence: Presence | None = None, host: str = ""):
        self.presence = presence or Presence()
        self.host = host or socket.gethostname()
        self.live: dict[str, dict] = {}                 # id -> the alert sent, with what only the PC keeps (_...)
        self.cleared: deque[str] = deque(maxlen=20)     # recently cleared, for a phone that missed it
        self.keyed: deque[str] = deque(maxlen=50)       # ask ids sent as approvals: a plain yes can't answer them
        self.used: deque[str] = deque(maxlen=200)       # challenges already spent
        self.away = False                               # the last look's answer

    def tick(self, daemon, away: bool, now: float | None = None) -> list[dict]:
        """The messages for the phones now: new alerts, and clears for what is over (answered, said, expired,
        changed, or no longer wanted)."""
        from .daemon import SESSION, ask_id

        now = time.time() if now is None else now
        self.away = away
        s = daemon.settings
        alerts_on, key_on = s.get("phone.alerts", True) is True, s.get("safety.phone_key", True) is True
        want: set[str] = set()
        new: list[dict] = []
        batch = daemon.tools.confirmations.batch(SESSION)
        if batch and away and key_on and keyed_devices(daemon):
            i = APPROVAL + ask_id(batch)
            want.add(i)
            if i not in self.live:
                new.append(_approval(batch, now))     # one already past its questions' expiry is dropped below
        engine = getattr(daemon, "_proactive", None)
        for it in list(engine.queue.items) if engine is not None and alerts_on else []:
            i = "said-" + str(it.get("key"))[:56]
            if i in self.live or away:                  # once sent, it stays until it is said
                want.add(i)
                if i not in self.live and (a := _spoken(it, self.host, now)):
                    new.append(a)
        want -= {i for i, a in self.live.items() if a["_until"] <= now}
        out = [{"type": "alert.clear", "id": i} for i in self.live if i not in want]
        for m in out:
            self.forget(m["id"])
        for a in new:
            if a["id"] in want and a["_until"] > now:
                self.live[a["id"]] = a
                if a["kind"] == "approval":
                    self.keyed.append(a["_ask"])
                out.append(shown(a, now))
        return out

    def forget(self, alert_id: str) -> None:
        a = self.live.pop(alert_id, None)
        if a is not None:
            self.cleared.append(alert_id)
            if a.get("challenge"):
                self.used.append(a["challenge"])

    def act(self, daemon, device: str, msg: dict, turn: Callable) -> str:
        """The phone's Approve or Deny on an alert. Approve must be signed by this phone's approval key over
        the alert's challenge; both go through the daemon's yes_no, bound to the questions the alert showed.
        Busy leaves the alert open, so the phone can try again."""
        alert_id, action = str(msg.get("id") or ""), str(msg.get("action") or "")
        a = self.live.get(alert_id)
        if a is None:
            return "that alert is no longer open"
        if a["kind"] != "approval":
            return "ok"
        if daemon.settings.get("safety.phone_key", True) is not True:
            return "error: the phone isn't an approval key here (safety.phone_key is off)"
        if action not in ("approve", "deny"):
            return f"error: unknown action {action[:20]!r}"
        if a["_until"] <= time.time():
            self.forget(alert_id)
            return "error: that approval has expired"
        if action == "approve":
            if msg.get("biometric") is not True:
                return "error: approving from the phone needs your fingerprint"
            challenge = str(msg.get("challenge") or a["challenge"])
            if challenge != a["challenge"] or challenge in self.used:
                return "error: that approval has expired: approve the newer one"
            if why := verify(device, alert_id, action, challenge, str(msg.get("signature") or "")):
                return why
        status = daemon.yes_no(action == "approve", turn(), "phone", a["_ask"])
        if status != "busy":
            self.forget(alert_id)                       # answered, or gone: its challenge is spent either way
        return status

    def refuses(self, daemon, yes: bool) -> str | None:
        """A plain `answer` yes from a phone, for questions sent as a fingerprint approval: refused."""
        from .daemon import SESSION, ask_id
        if not yes:
            return None
        try:
            batch = daemon.tools.confirmations.batch(SESSION)
        except AttributeError:
            return None
        if batch and ask_id(batch) in self.keyed:
            return "error: approve it with your fingerprint from the notification"
        return None


def shown(alert: dict, now: float | None = None) -> dict:
    """The alert as the phone gets it: without what only the PC keeps, its ttl counted from its expiry."""
    now = time.time() if now is None else now
    return {**{k: v for k, v in alert.items() if not k.startswith("_")}, "ttl": max(1, int(alert["_until"] - now))}


_alerts = Alerts()


def answer_refused(daemon, yes: bool) -> str | None:
    """For phone_server's `answer`: why a phone's plain answer can't be taken (None: it can)."""
    return _alerts.refuses(daemon, yes)


async def _watch(daemon) -> None:
    """While a phone is connected: every TICK, whether the user is away, and what to alert or clear."""
    try:
        while (hub := getattr(daemon, "phone", None)) is not None and hub.conns:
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
    """A phone connected: what is open is brought up to date first (the questions waiting, the settings, the
    last look at whether the user is away), then this phone gets the recent clears and the alerts still open,
    and the watch starts if it isn't running."""
    global _daemon, _task
    _daemon = d = hub.daemon
    try:
        changed = _alerts.tick(d, _alerts.away)
    except Exception:  # noqa: BLE001 - a daemon without alerts (tests, a stopped one): nothing to bring up
        changed = []
    for m in changed:
        for c in list(hub.conns):
            if c is not conn:
                c.send(m)
    for i in _alerts.cleared:
        conn.send({"type": "alert.clear", "id": i})
    now = time.time()
    for a in _alerts.live.values():
        conn.send(shown(a, now))
    if _task is None:
        _task = asyncio.get_running_loop().create_task(_watch(d))


ON_CONNECT.append(_connected)


@handles("alert.action")
async def _alert_action(hub, conn, msg: dict) -> dict:
    rid = str(msg.get("id") or "")[:64]
    status = _alerts.act(hub.daemon, conn.device["id"], {**msg, "id": rid}, lambda: hub._turn(rid, conn.device))
    if rid not in _alerts.live and rid in _alerts.cleared:
        hub.broadcast({"type": "alert.clear", "id": rid})        # the other phones drop it too
    return {"type": "ack", "id": rid, "status": status}


@handles("key.register")
async def _key_register(hub, conn, msg: dict) -> dict:
    rid = str(msg.get("id") or "")[:64]
    status = await asyncio.to_thread(register_key, conn.device["id"], str(msg.get("publicKey") or ""),
                                     str(msg.get("alg") or ""))
    return {"type": "ack", "id": rid, "status": status}


@handles("phone.event")
async def _phone_event(hub, conn, msg: dict) -> None:
    log.info("phone %s: %s", conn.device.get("id"), str(msg.get("event") or "")[:40])
    return None
