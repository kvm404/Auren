"""Focus Lock and study sessions: the PC's side (docs/plans/focus-and-phone.md is the contract, docs/focus.md
the guide).

The PC is the authority. This module owns the focus clock and the grace bank (`focus.json` in STATE_DIR),
answers the phone's focus messages (`@handles`), sends `focus.state` after every change and to each phone as
it connects (ON_CONNECT), and puts the same object (plus the PC-only `desktop` and `blocked`) in state.json as
`focus` for the mascot shell's lock overlay. During a session it watches Hyprland's active window (the desktop
gate) and says the session's lines when it ends, respecting Blindfold and the quiet rules.

Everything that changes the engine runs on the daemon's loop: the phone's handlers do, `auren-ctl focus-*`
does, and the brain's tools (tools_focus.py, on their own threads) go through `run()`.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import json
import logging
import math
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from . import config
from .phone_server import ON_CONNECT, ON_CONTROL, ON_DISCONNECT, handles

log = logging.getLogger(__name__)

PATH = config.STATE_DIR / "focus.json"
STUDY_LOG = config.STATE_DIR / "study.jsonl"           # study sessions and recaps, one JSON object a line
NOTES = Path.home() / "Documents" / "Auren Notes" / "Study"   # a Markdown file per study topic

# The rules (the contract's "Focus Lock rules"). Times are seconds unless named minutes.
MIN_MINUTES, MAX_MINUTES, STEP = 25, 240, 5
QUICK = [25, 60, 90]
REASON_MAX = 120
UNDO_S = 10
FLOOR = 900                    # every day starts with at least this much grace
PER_USE = 300                  # a grace use is 1 to 5 whole minutes
EARN_EVERY, EARN = 1500, 60    # each 1500 s of completed focus earns 60 s of grace
EXTEND_MIN, EXTEND_MAX = 5, 60
GONE_S = 120                   # the enforcing phone gone this long: the session is abandoned
HISTORY = 50
CHECKIN_EVERY = 1500           # a study session's check-in, at each 25-minute mark

TICK = 1.0                     # the engine's clock: grace and session ends, tamper, check-ins
LOCK_EVERY = 30.0              # how often the screen lock and idle are looked at (a where-I-left-off snapshot)
RELOAD_EVERY = 30              # an unreadable focus.json is read again this often (seconds)
SPEAK_RETRY = 5.0              # a line that waits for the quiet rules is tried again this often
GATE_POLL = 5.0                # the desktop gate looks again at least this often (events come sooner)

# Never locked on the phone (both sides enforce; the PC drops them from `apps`). Finance apps are dropped too
# when the phone's apps.list said so (Engine.finance).
NEVER_LOCK = [
    "com.android.dialer", "com.google.android.dialer", "com.samsung.android.dialer",
    "com.android.contacts", "com.google.android.contacts", "com.samsung.android.app.contacts",
    "com.android.mms", "com.google.android.apps.messaging", "com.samsung.android.messaging",
    "com.google.android.apps.maps",
    "com.google.android.apps.authenticator2", "com.azure.authenticator", "com.authy.authy",
    "com.android.settings", "com.android.systemui",
    "com.android.launcher", "com.android.launcher3", "com.google.android.apps.nexuslauncher",
    "com.sec.android.app.launcher", "com.miui.home",
    "com.google.android.inputmethod.latin", "com.samsung.android.honeyboard", "com.touchtype.swiftkey",
    "app.auren.phone",
]

# The desktop gate. A plain pattern is a whole word or phrase, any case, in the window's title (or its class,
# for a window that isn't a browser: a web app's class is its address, "chrome-youtube.com__-Default"). A
# /regex/ is searched in the title as written; its first group, if it has one, names the window.
DEFAULT_DESKTOP = ["YouTube", "Instagram", "Reddit", "Twitter", r"/ \/ (X)(?: [-—–] [^/]*)?$/", "Netflix",
                   "Prime Video"]
TERMINALS = frozenset({
    "alacritty", "kitty", "foot", "footclient", "com.mitchellh.ghostty", "ghostty", "org.wezfurlong.wezterm",
    "wezterm", "org.kde.konsole", "konsole", "org.gnome.terminal", "gnome-terminal-server", "org.gnome.console",
    "kgx", "com.gexperts.tilix", "tilix", "terminator", "xfce4-terminal", "xterm", "uxterm", "urxvt", "st",
    "st-256color", "rio", "com.raggesilver.blackbox",
})
EDITORS = frozenset({
    "code", "code-oss", "code-url-handler", "vscodium", "codium", "cursor", "zed", "dev.zed.zed", "neovide",
    "emacs", "sublime_text", "org.gnome.texteditor", "gedit", "org.kde.kate", "kate", "windsurf", "typora",
})
BROWSERS = frozenset({
    "chromium", "google-chrome", "google-chrome-beta", "google-chrome-unstable", "brave-browser", "brave",
    "helium", "microsoft-edge", "microsoft-edge-stable", "vivaldi", "vivaldi-stable", "firefox", "zen",
    "zen-browser", "librewolf", "floorp", "org.mozilla.firefox",
})


class FocusError(ValueError):
    """A request the rules refuse; its text is the reason, said plainly."""


def minute_word(n: int) -> str:
    return "minute" if n == 1 else "minutes"


def projection(earned: int, minutes: float) -> int:
    """Grace minutes that finishing `minutes` of focus earns, with `earned` seconds carried over."""
    return math.floor((earned + minutes * 60) / EARN_EVERY)


def ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def clean_apps(apps: Any, finance: set[str] | frozenset[str] = frozenset()) -> list[str]:
    """The packages to lock: strings, once each, without the never-locked ones."""
    out: list[str] = []
    for a in apps if isinstance(apps, list) else []:
        if isinstance(a, str) and (p := a.strip()) and p not in NEVER_LOCK and p not in finance and p not in out:
            out.append(p[:200])
    return out[:200]


def _patterns(desktop: Any) -> list[str]:
    out: list[str] = []
    for p in desktop if isinstance(desktop, list) else []:
        if isinstance(p, str) and (p := p.strip()) and p not in out:
            out.append(p[:200])
    return out[:100]


def _never_locked(cls: str) -> bool:
    return (cls in TERMINALS or cls in EDITORS or cls.startswith("jetbrains-") or "auren" in cls
            or "quickshell" in cls or cls.startswith("org.omarchy"))


def match(window: dict, patterns: list[str]) -> str | None:
    """What a window is locked as ("YouTube"), or None when the desktop gate lets it be. Terminals, editors,
    Auren and the browser itself are never locked: a browser only by its page's title."""
    cls = str(window.get("class") or "").lower()
    title = str(window.get("title") or "")
    if (not cls and not title) or _never_locked(cls):
        return None
    browser = cls in BROWSERS
    for p in patterns:
        if len(p) > 2 and p.startswith("/") and p.endswith("/"):
            try:
                m = re.search(p[1:-1], title)
            except re.error:
                continue
            if m:
                return (m.group(1) if m.re.groups and m.group(1) else m.group(0)).strip()[:40] or title[:40]
            continue
        word = re.compile(rf"(?<!\w){re.escape(p)}(?!\w)", re.IGNORECASE)
        if word.search(title) or (not browser and word.search(cls)):
            return p[:40]
    return None


def _day(now: float) -> str:
    return datetime.fromtimestamp(now).strftime("%Y-%m-%d")


def _fresh() -> dict:
    return {"bank": 0, "earned": 0, "day": "", "apps": [], "desktop": list(DEFAULT_DESKTOP), "session": None,
            "history": []}


_NUM = (int, float)
_MAX = 10**11                  # no saved number is negative or past this (seconds: the year 5138)
_SESSION = {"id": str, "kind": str, "reason": str, "topic": str, "startedAt": _NUM, "endsAt": _NUM, "apps": list,
            "desktop": list, "graceUntil": _NUM, "graceUsed": _NUM, "tries": int, "status": str, "undoUntil": _NUM,
            "graceStart": _NUM, "graceSpent": _NUM, "checkins": int, "enforced": bool, "minutes": int}


def _number(v: Any) -> bool:
    """A number focus.json may hold: finite, from 0 to _MAX (JSON's 1e400 reads as inf, NaN as nan)."""
    return (isinstance(v, _NUM) and not isinstance(v, bool) and (isinstance(v, int) or math.isfinite(v))
            and 0 <= v <= _MAX)


def _parse(raw: bytes) -> dict:
    """focus.json's bytes, checked: the state, or ValueError saying what's wrong. Nothing is guessed: a field
    of the wrong kind (or a number that isn't finite and in range) is an error, not a fresh default (that would
    reset the bank or drop a session)."""
    got = json.loads(raw)
    if not isinstance(got, dict):
        raise ValueError("not a JSON object")
    d = _fresh()
    for k, v in got.items():
        if k not in d:
            continue
        if k in ("bank", "earned"):
            if not _number(v):
                raise ValueError(f"{k} isn't a number of seconds from 0 to {_MAX}")
            v = int(v)
        elif k == "session":
            if v is not None and not (isinstance(v, dict) and all(
                    isinstance(v.get(f), kind) and (kind is str or kind is list or kind is bool or _number(v[f]))
                    for f, kind in _SESSION.items())):
                raise ValueError("the session is malformed")
        elif not isinstance(v, type(d[k])):
            raise ValueError(f"{k} is the wrong kind of value")
        d[k] = v
    return d


def remaining_words(seconds: float) -> str:
    """Time left, for a line: "42 minutes", "1 hour 5 minutes", "under a minute"."""
    if seconds <= 0:
        return "no time"
    if seconds < 60:
        return "under a minute"
    h, m = divmod(math.ceil(seconds / 60), 60)
    parts = ([f"{h} hour" + ("s" if h > 1 else "")] if h else []) + ([f"{m} {minute_word(m)}"] if m else [])
    return " ".join(parts)


class Engine:
    """The focus clock and grace bank. `clock`: the wall clock (epoch seconds), injectable for tests. `daemon`:
    the auren daemon (its phone hub, its voice, its state file), or None. `quiet`: the quiet rules
    (proactive.quiet.Quiet), made when first needed. `gate`: whether to watch Hyprland during a session."""

    def __init__(self, daemon: Any = None, clock: Callable[[], float] = time.time, path: Path | None = None,
                 quiet: Any = None, gate: bool = True):
        self.daemon = daemon
        self.clock = clock
        self.path = path or PATH
        self._quiet = quiet
        self.loop: asyncio.AbstractEventLoop | None = None
        self.finance: set[str] = set()          # packages the phone's apps.list called finance (never locked)
        self.blocked: dict | None = None        # the desktop window the overlay covers now (state.json only)
        self.last_ok = ""                       # the last active window that wasn't blocked (Not now goes back)
        self._last_block = ""                   # the window the last try was counted on
        self._acked: OrderedDict[tuple[str, str], str] = OrderedDict()   # the phone's request ids, answered
        self._phones: dict[str, bool] = {}      # device id -> its Phone control, as its control.ready said
        self._lost_since: float | None = None   # since when no phone has enforced (this run only)
        self._shutdown: tuple[str, str] | None = None   # (session id, why): Phone control turned off, not yet saved
        self._wake: asyncio.TimerHandle | None = None   # the next grace or session end, settled on time
        self._away: asyncio.Task | None = None
        self._tasks: set[asyncio.Task] = set()
        self._main: asyncio.Task | None = None
        self._gate_on = gate
        self._gate: asyncio.Task | None = None
        self._poke: asyncio.Event | None = None
        self._was_away: bool | None = None      # the screen locked or idle, at the last look
        self.broken: str | None = None          # why focus.json couldn't be read: nothing changes until it can
        self._reload_at = 0.0
        self.data = self._load()

    # --- persistence -------------------------------------------------------------------------------

    def _read(self) -> dict:
        """focus.json, checked. Only a missing file is a first run (a fresh bank); anything else wrong raises
        ValueError saying what."""
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return _fresh()
        except OSError as e:
            raise ValueError(e.strerror or str(e)) from None
        return _parse(raw)

    def _load(self) -> dict:
        """At start. A file that can't be read or parsed is never reset: its bytes are copied to
        focus.json.bad-<time>, the engine refuses every change (and sends no state) until a later read works."""
        try:
            return self._read()
        except ValueError as e:
            bad = self.path.with_name(f"{self.path.name}.bad-{int(self.clock())}")
            try:
                shutil.copyfile(self.path, bad)
                kept = f"a copy is in {bad.name}"
            except OSError as ce:
                kept = f"it couldn't be copied ({ce.strerror or ce})"
            self.broken = (f"Focus Lock's saved state couldn't be read ({e}); {kept}. Fix or move {self.path.name} "
                           f"and Focus Lock picks it up again")
            log.error("focus: %s", self.broken)
            return _fresh()

    def _reload(self, now: float) -> None:
        """While broken: read focus.json again now and then; once it reads, it's the state and is sent."""
        if now < self._reload_at:
            return
        self._reload_at = now + RELOAD_EVERY
        try:
            self.data = self._read()
        except ValueError:
            return
        self.broken = None
        log.info("focus: focus.json reads again")
        self._publish()

    def save(self) -> None:
        if self.broken:
            raise FocusError(self.broken)                # never over a file that couldn't be read
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False))
        os.replace(tmp, self.path)

    @contextlib.contextmanager
    def _change(self, now: float | None = None):
        """Every change goes through here. The block changes the state; it is saved, and only once saved is it
        kept and published (every phone, state.json, the desktop gate). A refused change or a failed save puts
        everything back as it was, so nothing unsaved is kept or sent. Each change carries the day's floor."""
        if self.broken:
            raise FocusError(self.broken)
        before = copy.deepcopy(self.data), self.blocked, self._last_block
        try:
            self.floor(now)
            yield
            self.save()
        except OSError as e:
            self.data, self.blocked, self._last_block = before
            log.error("focus: focus.json not saved: %s", e)
            raise FocusError(f"Focus Lock couldn't save its state ({e.strerror or e}); nothing changed") from None
        except BaseException:
            self.data, self.blocked, self._last_block = before
            raise
        self._publish()

    # --- what the phone and the shell see -------------------------------------------------------------

    @property
    def session(self) -> dict | None:
        return self.data["session"]

    def in_grace(self, now: float | None = None) -> bool:
        s = self.session
        return bool(s and s.get("graceUntil", 0) > (self.clock() if now is None else now))

    def projected(self, now: float | None = None) -> int:
        """Grace minutes finishing the running session earns (0 when abandoned or none runs)."""
        s = self.session
        if not s or s["status"] != "active":
            return 0
        grace = s["graceUsed"] + (s["graceUntil"] - s["graceStart"] if s.get("graceUntil") else 0)
        focus_s = max(0.0, s["endsAt"] - s["startedAt"] - grace)
        return projection(self.data["earned"], focus_s / 60)

    def view(self, pc: bool = False) -> dict:
        """`focus.state` without its type. pc: what only the shell needs (desktop patterns, the blocked window;
        hidden during grace). A look changes nothing: the day's floor comes with settle(). While focus.json can't
        be read: only {error}."""
        if self.broken:
            return {"error": self.broken}
        d, s, now = self.data, self.session, self.clock()
        out: dict[str, Any] = {"active": s is not None, "now": now,
                               "bank": {"seconds": d["bank"], "earned": d["earned"], "perUse": PER_USE,
                                        "earnEvery": EARN_EVERY},
                               "defaults": {"apps": list(d["apps"]), "minutes": list(QUICK)},
                               "neverLock": list(NEVER_LOCK)}
        if s is not None:
            out.update({k: s[k] for k in ("id", "kind", "reason", "topic", "startedAt", "endsAt", "apps",
                                          "graceUntil", "undoUntil", "tries", "status")})
            out["projection"] = self.projected(now)
        if pc:
            out["desktop"] = list(s["desktop"] if s else d["desktop"])
            out["blocked"] = self.blocked if s is not None and not self.in_grace(now) else None
        return out

    def message(self) -> dict:
        return {"type": "focus.state", **self.view()}

    def _hub(self) -> Any:
        return getattr(self.daemon, "phone", None)

    def _publish(self) -> None:
        """After every saved change: sent to every phone, in state.json, and the desktop gate looks again; the
        next grace or session end is settled on time."""
        hub = self._hub()
        if hub is not None:
            hub.broadcast(self.message())
        self._refresh()
        self._manage_gate()
        self._arm()

    def _refresh(self) -> None:
        """state.json (the shell's overlay) only: what the desktop gate covers is the shell's, not saved."""
        refresh = getattr(self.daemon, "_refresh_state", None)
        if refresh is not None:
            try:
                refresh()
            except Exception:  # noqa: BLE001 - the state file is for the shell; the session goes on
                log.exception("focus: state.json not written")

    def _arm(self, least: float = 0.0) -> None:
        """A timer at the running grace's end (or the session's), so it is settled and sent then: the overlay
        is back over a blocked window the moment grace ends, not at the next tick."""
        if self._wake is not None:
            self._wake.cancel()
            self._wake = None
        s = self.session
        if s is None or self.loop is None or self.loop.is_closed():
            return
        at = s["graceUntil"] if s.get("graceUntil") else s["endsAt"]
        self._wake = self.loop.call_later(max(least, at - self.clock()), self._woken)

    def _woken(self) -> None:
        self._wake = None
        try:
            self.settle()
        except FocusError as e:
            log.error("focus: %s", e)
        if self._wake is None:          # nothing was settled (a failed save, or the clock behind): again later
            self._arm(least=TICK)

    # --- the bank ------------------------------------------------------------------------------------

    def floor(self, now: float | None = None) -> bool:
        """The first change after local midnight tops the bank up to FLOOR (only ever inside _change, which saves
        and sends it). True when the day turned."""
        now = self.clock() if now is None else now
        today = _day(now)
        if self.data["day"] == today:
            return False
        self.data["day"] = today
        self.data["bank"] = max(self.data["bank"], FLOOR)
        return True

    # --- sessions ------------------------------------------------------------------------------------

    def _connected_control(self) -> bool:
        hub = self._hub()
        return bool(hub and any(getattr(c, "control", False) for c in list(getattr(hub, "conns", ()))))

    def _current(self, session: Any, none: str) -> dict:
        """The running session, for a request about it. `session`: the id the request was made for (the phone's
        and the overlay's carry it); another id means that one ended, whatever runs now."""
        s = self.session
        if session is not None and (s is None or s["id"] != str(session)):
            raise FocusError("that session has ended")
        if s is None:
            raise FocusError(none)
        return s

    def start(self, minutes: Any, reason: Any, apps: Any = None, kind: str = "focus", topic: str = "",
              desktop: Any = None) -> dict:
        now = self.clock()
        self.settle(now)
        if self.session is not None:
            raise FocusError("a Focus Lock session is already running")
        if not isinstance(minutes, int) or isinstance(minutes, bool):
            if isinstance(minutes, float) and minutes.is_integer():
                minutes = int(minutes)
            else:
                raise FocusError("the length is whole minutes")
        if minutes < MIN_MINUTES:
            raise FocusError(f"a session is at least {MIN_MINUTES} minutes")
        if minutes > MAX_MINUTES or minutes % STEP:
            raise FocusError(f"a session is {MIN_MINUTES} to {MAX_MINUTES} minutes, in {STEP}-minute steps")
        reason = reason.strip() if isinstance(reason, str) else ""
        if not reason:
            raise FocusError("a reason is required: what are you working on?")
        if len(reason) > REASON_MAX:
            raise FocusError(f"the reason is at most {REASON_MAX} characters")
        if kind not in ("focus", "study"):
            raise FocusError("kind is focus or study")
        topic = (topic or "").strip()[:120] if isinstance(topic, str) else ""
        locked = clean_apps(self.data["apps"] if apps is None else apps, self.finance)
        patterns = _patterns(self.data["desktop"] if desktop is None else desktop)
        s = {"id": uuid.uuid4().hex[:8], "kind": kind, "reason": reason, "topic": topic, "startedAt": now,
             "endsAt": now + minutes * 60, "apps": locked, "desktop": patterns, "graceUntil": 0, "graceUsed": 0,
             "tries": 0, "status": "active",
             # the PC's own: the undo window, the grace running now, what grace cost (undo refunds it), study
             # check-ins said, whether a phone enforced it (tamper counts only then), the length asked for
             "undoUntil": now + UNDO_S, "graceStart": 0, "graceSpent": 0, "checkins": 0, "enforced": False,
             "minutes": minutes}
        s["enforced"] = bool(locked) and self._connected_control()
        with self._change(now):
            self.data["session"] = s
            self.data["apps"], self.data["desktop"] = locked, patterns     # offered next time
            self.blocked, self._last_block = None, ""
        self._lost_since = None
        log.info("focus: %s session %s started, %d min", kind, s["id"], minutes)
        return s

    def undo(self, session: Any = None) -> dict:
        now = self.clock()
        self.settle(now)
        s = self._current(session, "no session is running")
        if now >= s["undoUntil"]:
            raise FocusError("the 10 seconds to undo have passed: a session can't end early")
        with self._change(now):
            self.data["bank"] += s["graceSpent"]          # a mis-tap: whatever grace it cost comes back
            self.data["session"] = None
            self.blocked = None
        log.info("focus: session %s undone", s["id"])
        return s

    def extend(self, minutes: Any, session: Any = None) -> dict:
        now = self.clock()
        self.settle(now)                                  # one past its end has ended: nothing to extend
        s = self._current(session, "no session is running")
        if not isinstance(minutes, int) or isinstance(minutes, bool) or not EXTEND_MIN <= minutes <= EXTEND_MAX:
            raise FocusError(f"a session is extended by {EXTEND_MIN} to {EXTEND_MAX} minutes")
        with self._change(now):
            s["endsAt"] += minutes * 60
            s["minutes"] = s.get("minutes", 0) + minutes
        return s

    def grace(self, minutes: Any, session: Any = None) -> dict:
        now = self.clock()
        self.settle(now)                                  # a grace that just ran out is closed (and counted) first
        s = self._current(session, "no session is running: nothing is locked")
        if self.in_grace(now):
            raise FocusError("grace is already running: one at a time")
        if not isinstance(minutes, int) or isinstance(minutes, bool) or not 1 <= minutes <= PER_USE // 60:
            raise FocusError(f"grace is 1 to {PER_USE // 60} whole minutes")
        with self._change(now):                           # the day's floor first, then the bank is read
            have = self.data["bank"] // 60
            if have < 1:
                raise FocusError("No grace minutes left")
            if minutes > have:
                raise FocusError(f"the bank holds only {have} grace {minute_word(have)}")
            self.data["bank"] -= minutes * 60                       # up front, all of it
            s["graceStart"] = now
            s["graceUntil"] = min(now + minutes * 60, s["endsAt"])
            s["graceSpent"] += minutes * 60
        return s

    def grace_end(self, session: Any = None) -> int:
        """Grace ends now; the unused whole minutes go back to the bank. Returns the seconds refunded."""
        now = self.clock()
        self.settle(now)
        s = self._current(session, "no grace is running")
        if not self.in_grace(now):
            raise FocusError("no grace is running")
        refund = math.floor((s["graceUntil"] - now) / 60) * 60
        with self._change(now):
            self.data["bank"] += refund
            s["graceSpent"] -= refund
            s["graceUsed"] += now - s["graceStart"]
            s["graceUntil"] = s["graceStart"] = 0
        return refund

    def attempt(self) -> None:
        now = self.clock()
        self.settle(now)
        if self.session is not None:
            with self._change(now):
                self.session["tries"] += 1

    def abandon(self, why: str) -> None:
        s = self.session
        if s is None or s["status"] != "active":
            return
        with self._change():
            s["status"] = "abandoned"
        self._shutdown = None
        log.info("focus: session %s abandoned (%s)", s["id"], why)
        self._spawn(self.speak("Focus Lock ended because accessibility access was turned off. No grace minutes "
                               "were added.", ttl=900))

    def _close_grace(self, upto: float) -> None:
        s = self.session
        if s and s.get("graceUntil"):
            s["graceUsed"] += max(0.0, min(upto, s["graceUntil"]) - s["graceStart"])
            s["graceUntil"] = s["graceStart"] = 0

    def finish(self, speak: bool = True) -> dict:
        """The session reached its end: credit (unless abandoned), history, the line said."""
        s = self.session
        assert s is not None
        with self._change():
            self._close_grace(s["endsAt"])
            length = s["endsAt"] - s["startedAt"]
            focus_s = max(0, int(round(length - s["graceUsed"])))
            gained = 0
            if s["status"] == "active":
                s["status"] = "done"
                total = self.data["earned"] + focus_s
                gained = (total // EARN_EVERY) * EARN
                self.data["bank"] += gained
                self.data["earned"] = total % EARN_EVERY
            record = {k: s[k] for k in ("id", "kind", "reason", "topic", "startedAt", "endsAt", "apps", "desktop",
                                        "graceUsed", "tries", "status")}
            record.update(focusSeconds=focus_s, gained=gained)
            self.data["history"] = (self.data["history"] + [record])[-HISTORY:]
            self.data["session"] = None
            self.blocked = None
        log.info("focus: session %s %s, %d s of focus, +%d s grace", s["id"], s["status"], focus_s, gained)
        # Each of what follows on its own: one failing (the study log's disk) doesn't cost the others.
        if s["kind"] == "study":
            try:
                _append(STUDY_LOG, {"at": s["endsAt"], "kind": "session", "topic": s["topic"] or s["reason"],
                                    "minutes": round(focus_s / 60), "status": s["status"]})
            except OSError:
                log.exception("focus: study log not written")
        self._spawn(self._leftoff("session end", s))
        if speak and s["status"] == "done":
            minutes, earned = focus_s // 60, gained // 60
            line = (f"Session complete. You finished {minutes} minutes and earned {earned} grace minutes. "
                    f"Your apps are open.")
            note = None
            if s["kind"] == "study":
                topic = s["topic"] or s["reason"]
                line += " Good work. Before we close out, what did you learn in this session?"
                note = (f"Unprompted, you told the user: {line!r}. The study session on {topic!r} just ended: when "
                        f"they say what they learned, call study_save_recap with topic {topic!r} and a short "
                        f"Markdown recap of it in their words.")
            self._spawn(self.speak(line, note=note, ttl=1800))
        return record

    # --- the clock -----------------------------------------------------------------------------------

    def settle(self, now: float | None = None) -> None:
        """Whatever time has already decided, committed (saved and sent): a grace that ran out (its use counted
        up to its end), and a session past its end (tamper looked at first, as of its end, so an abandoned one
        isn't credited). Each tick does this, and so does every request before it acts."""
        now = self.clock() if now is None else now
        if self.broken:
            raise FocusError(self.broken)
        s = self.session
        if s is not None and now >= s["endsAt"]:
            self._tamper(s, s["endsAt"])
            self.finish(speak=now - s["endsAt"] < 120)       # ended while the daemon was down: credited quietly
        elif s is not None and s.get("graceUntil") and now >= s["graceUntil"]:
            with self._change(now):
                self._close_grace(now)

    def rollover(self, now: float | None = None) -> None:
        """The day's floor, saved and sent at the first look after midnight (any other change carries it too)."""
        now = self.clock() if now is None else now
        if self.data["day"] != _day(now):
            with self._change(now):
                pass

    def tick(self) -> None:
        """Once a second: settle (grace and session ends), the day's floor, then tamper and a study check-in.
        While focus.json can't be read: try reading it again."""
        now = self.clock()
        if self.broken:
            self._reload(now)
            return
        self.settle(now)
        self.rollover(now)
        s = self.session
        if s is not None:
            self._tamper(s, now)
            if self.session is not None:
                self._checkin(s, now)

    def _tamper(self, s: dict, now: float) -> None:
        """Phone control turned off (control_changed) whose abandonment couldn't be saved yet: tried again. The
        enforcing phone gone for more than GONE_S, from the moment its last connection closed (phone_left):
        abandoned."""
        if s["status"] != "active" or not s["apps"]:
            return
        if self._shutdown is not None and self._shutdown[0] == s["id"]:
            self.abandon(self._shutdown[1])
            return
        if self._connected_control():
            if not s["enforced"]:
                with self._change(now):
                    s["enforced"] = True
            self._lost_since = None
            return
        if not s["enforced"]:
            return
        if self._lost_since is None:
            self._lost_since = now               # none since the daemon started: its clock starts now
        elif now - self._lost_since > GONE_S:
            self.abandon("the phone was gone for more than 2 minutes")

    def phone_left(self, conn: Any) -> None:
        """A phone's connection closed (it's already out of the hub). The last one with Phone control: the
        2-minute clock starts now, not at the next tick, so the end's settle sees exactly how long it was gone."""
        if getattr(conn, "control", False) and not self._connected_control() and self._lost_since is None:
            self._lost_since = self.clock()

    def control_changed(self, device: str, on: bool) -> None:
        """A phone's control.ready. Turned off on a phone that had it on while an enforced session is active:
        abandoned at once, whatever the other phones report. Until that is saved it stays pending (tried again
        each tick and before the end is credited); turning control back on doesn't clear it. Turned on: the
        session is enforced from now."""
        was = self._phones.get(device)
        self._phones[device] = on
        if self.broken:
            return
        now = self.clock()
        s = self.session
        if (not on and was and s is not None and s["status"] == "active" and s["apps"] and s["enforced"]
                and now < s["endsAt"]):
            self._shutdown = (s["id"], f"Phone control turned off on {device or 'a phone'}")
        self.settle(now)
        s = self.session
        if s is None or s["status"] != "active" or not s["apps"]:
            return
        if self._shutdown is not None and self._shutdown[0] == s["id"]:
            self.abandon(self._shutdown[1])
        elif on:
            self._lost_since = None
            if not s["enforced"]:
                with self._change(now):
                    s["enforced"] = True

    def _checkin(self, s: dict, now: float) -> None:
        if s["kind"] != "study":
            return
        marks = int((now - s["startedAt"]) // CHECKIN_EVERY)
        if marks <= s["checkins"]:
            return
        with self._change(now):
            s["checkins"] = marks
        if s["endsAt"] - now < 120:          # the end is near: the recap comes instead
            return
        line = f"You have been at this for {marks * CHECKIN_EVERY // 60} minutes. Want a short break, or keep going?"
        note = (f"Unprompted, you told the user: {line!r}. A break in a study session is grace (focus_grace, 1 to "
                f"5 minutes from their bank); the session itself can't end early.")
        self._spawn(self.speak(line, note=note, ttl=300))

    # --- speaking ------------------------------------------------------------------------------------

    @property
    def quiet(self) -> Any:
        if self._quiet is None:
            from .proactive.quiet import Quiet
            self._quiet = Quiet()
        return self._quiet

    async def speak(self, text: str, note: str | None = None, ttl: float = 600) -> str:
        """Say a line unprompted once the way is clear and no quiet rule holds, trying again every SPEAK_RETRY
        seconds for `ttl`. Blindfold: nothing is said. Returns "said", "blindfold", "dropped" or "none" (no
        daemon). The brain is told with the next message (`note`, or what was said)."""
        d = self.daemon
        if d is None:
            return "none"
        from .proactive.quiet import WATCH
        end = time.monotonic() + ttl
        while True:
            if getattr(getattr(d, "tools", None), "blindfold", False):
                log.info("focus: not said (Blindfold): %s", text)
                return "blindfold"
            if d.proactive_clear() and not await asyncio.to_thread(self.quiet.reasons):
                async with d.busy:
                    if d.proactive_clear_locked():
                        end_how = await d.say(text, watch=lambda: self.quiet.first(WATCH) is not None)
                        if end_how in ("finished", "stopped") or (end_how == "failed" and d._played):
                            d._earlier += (note or f"Unprompted, you told the user: {text!r}",)
                            return "said"
            if time.monotonic() >= end:
                log.info("focus: not said (never clear): %s", text)
                return "dropped"
            await asyncio.sleep(SPEAK_RETRY)

    def _spawn(self, coro) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            coro.close()                   # no loop (a test calling the engine directly): nothing to run it
            return
        t = loop.create_task(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    async def _leftoff(self, why: str, s: dict | None = None) -> None:
        from . import leftoff
        try:
            await asyncio.to_thread(leftoff.record, why, s)
        except Exception:  # noqa: BLE001 - a snapshot is a nicety
            log.exception("focus: where-I-left-off snapshot failed")

    # --- the phone's requests ------------------------------------------------------------------------

    def answer(self, conn: Any, msg: dict) -> dict:
        """A focus request from a phone: its ack. A resent id gets the first answer again. Undo, extend, grace
        and grace.end carry `session` (the focus.state id they were made for): missing, it's refused; not the
        running one, "that session has ended". A start comes only from a phone with Phone control on."""
        kind, rid = msg.get("type"), str(msg.get("id") or "")[:64]
        key = (str(getattr(conn, "device", {}).get("id", "")), rid)
        if rid and key in self._acked:
            return {"type": "ack", "id": rid, "status": self._acked[key], "duplicate": True}
        sid = msg.get("session")
        try:
            if kind != "focus.start" and not sid:
                raise FocusError("the request doesn't say which session it's for")
            if kind == "focus.start":
                if not getattr(conn, "control", False):
                    raise FocusError("Phone control is off on this phone: turn it on to start Focus Lock")
                self.start(msg.get("minutes"), msg.get("reason"), msg.get("apps", None),
                           kind=msg.get("kind") or "focus", topic=msg.get("topic") or "")
            elif kind == "focus.undo":
                self.undo(sid)
            elif kind == "focus.extend":
                self.extend(msg.get("minutes"), sid)
            elif kind == "focus.grace":
                self.grace(msg.get("minutes"), sid)
            elif kind == "focus.grace.end":
                self.grace_end(sid)
            status = "ok"
        except FocusError as e:
            status = f"error: {e}"
        if rid:
            self._acked[key] = status
            while len(self._acked) > 200:
                self._acked.popitem(last=False)
        return {"type": "ack", "id": rid, "status": status}

    # --- auren-ctl -----------------------------------------------------------------------------------

    async def command(self, cmd: str, arg: str) -> str:
        """auren-ctl focus-grace N [ID] | focus-not-now | focus-start MIN REASON | focus-undo [ID] (no stop verb).
        ID: the session the overlay showed; another one's ended."""
        words = arg.split()
        sid = words[1] if cmd == "focus-grace" and len(words) > 1 else words[0] if cmd == "focus-undo" and words \
            else None
        try:
            if cmd == "focus-grace":
                n = int(words[0]) if words and words[0].isdigit() else -1
                s = self.grace(n, sid)
                return f"grace until {datetime.fromtimestamp(s['graceUntil']).strftime('%H:%M:%S')}"
            if cmd == "focus-not-now":
                said = await asyncio.to_thread(self.not_now)
                if self._poke is not None:
                    self._poke.set()                # the gate looks now: whether focus moved off the window
                return said
            if cmd == "focus-start":
                m, _, reason = arg.strip().partition(" ")
                s = self.start(int(m) if m.isdigit() else -1, reason)
                return f"started {s['id']}: {s['minutes']} minutes, 10 s to undo"
            if cmd == "focus-undo":
                self.undo(sid)
                return "undone"
        except FocusError as e:
            return f"error: {e}"
        return "usage: focus-grace N [ID] | focus-not-now | focus-start MIN REASON | focus-undo [ID]"

    # --- the desktop gate ----------------------------------------------------------------------------

    def evaluate(self, window: dict | None, monitors: list[dict]) -> None:
        """The active window now (hyprctl activewindow -j): blocked or let be. A newly blocked window is a try.
        During grace a matching window is still kept as blocked (the shell hides it until grace ends) so the
        overlay is back over it the moment grace ends, without waiting for the window to change; a window
        opened in grace isn't a try."""
        s, now = self.session, self.clock()
        label = match(window, s["desktop"]) if s and window and window.get("address") else None
        if s is None or not window or not window.get("address"):
            blocked, last, tries = None, self._last_block, 0
        elif label is None:
            self.last_ok = window["address"]
            blocked, last, tries = None, "", 0
        else:
            mon = next((m for m in monitors if m.get("id") == window.get("monitor")), {})
            at, size = window.get("at") or [0, 0], window.get("size") or [0, 0]
            blocked = {"window": label, "class": window.get("class") or "", "title": window.get("title") or "",
                       "address": window["address"], "monitor": mon.get("name") or "",
                       "x": at[0] - mon.get("x", 0), "y": at[1] - mon.get("y", 0), "w": size[0], "h": size[1]}
            last = window["address"]
            # a new try: a window not blocked a moment ago (not the same one after grace), outside grace
            tries = int(self._last_block != last and not self.in_grace(now))
        moved = blocked != self.blocked
        # What the overlay covers is the shell's, now, whatever happens to the try count's save.
        self.blocked, self._last_block = blocked, last
        if tries:
            try:
                with self._change(now):
                    s["tries"] += 1
                return                                          # saved and sent, the new geometry with it
            except FocusError as e:
                log.error("focus gate: the try isn't counted: %s", e)
        if moved:
            self._refresh()

    def not_now(self) -> str:
        """The overlay's Not now: back to the last window that wasn't blocked (or the previous workspace).
        Runs on a thread (hyprctl)."""
        from .hands import desktop
        if self.last_ok:
            try:
                desktop.dispatch(f"hl.dsp.focus({{ window = {desktop._lua('address:' + self.last_ok)} }})")
                return "back to the last window"
            except desktop.DesktopError:
                pass
        try:
            desktop.dispatch('hl.dsp.focus({ workspace = "previous" })')
            return "back to the previous workspace"
        except desktop.DesktopError as e:
            return f"error: {e}"

    def _manage_gate(self) -> None:
        if not self._gate_on or self.loop is None or self.loop.is_closed():
            return
        if self.session is not None:
            if self._gate is None or self._gate.done():
                self._poke = asyncio.Event()
                self._gate = self.loop.create_task(self._watch())
            elif self._poke is not None:
                self._poke.set()
        elif self._gate is not None:
            self._gate.cancel()
            self._gate = None

    async def _watch(self) -> None:
        """While a session runs: Hyprland's events (socket2) say when the active window may have changed;
        each is looked at with hyprctl, and every GATE_POLL seconds anyway."""
        events = asyncio.create_task(self._events())
        try:
            while self.session is not None:          # a look at once (a blocked window may be active already)
                assert self._poke is not None
                self._poke.clear()
                try:
                    window, monitors = await asyncio.to_thread(_active)
                    self.evaluate(window, monitors)
                except FocusError as e:
                    log.warning("focus gate: %s", e)
                except Exception as e:  # noqa: BLE001 - not on Hyprland, or it's restarting: look again later
                    log.debug("focus gate: %s", e)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._poke.wait(), GATE_POLL)
                await asyncio.sleep(0.15)                  # a burst of events is one look
        finally:
            events.cancel()

    async def _events(self) -> None:
        sig, run = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"), os.environ.get("XDG_RUNTIME_DIR")
        if not sig or not run:
            return
        try:
            reader, writer = await asyncio.open_unix_connection(f"{run}/hypr/{sig}/.socket2.sock")
        except OSError:
            return                                           # polling alone, then
        try:
            while line := await reader.readline():
                if line.split(b">>", 1)[0] in (b"activewindowv2", b"windowtitlev2", b"workspacev2",
                                               b"focusedmonv2", b"closewindow", b"movewindowv2", b"fullscreen"):
                    if self._poke is not None:
                        self._poke.set()
        finally:
            writer.close()

    # --- running in the daemon -----------------------------------------------------------------------

    def begin(self) -> None:
        """Start on the running loop (the daemon's serve()): re-arm a session from before a restart."""
        global ENGINE
        self.loop = asyncio.get_running_loop()
        ENGINE = self
        self._main = self.loop.create_task(self._run())
        if not self.broken:
            try:
                self.settle()          # serve() writes state.json next, with this in it
                self.rollover()
            except FocusError as e:
                log.error("focus: %s", e)
        self._away = self.loop.create_task(self._look_away())
        self._manage_gate()            # the gate looks at once: a blocked window may be active already
        self._arm()

    def away(self, locked: bool | None, idle: bool | None) -> None:
        """The screen lock and the desktop's idle state (None: unknown). A where-I-left-off snapshot once each
        time the user steps away: when the desktop goes idle, or locks without having gone idle first, and at
        the first look when the daemon starts with the user already away."""
        if locked is None and idle is None:
            return
        now_away = bool(locked) or bool(idle)
        if now_away and self._was_away is not True:
            self._spawn(self._leftoff("idle" if idle else "screen locked", self.session))
        self._was_away = now_away

    async def _run(self) -> None:
        while True:
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - the clock keeps going
                log.exception("focus: tick failed")
            await asyncio.sleep(TICK)

    async def _look_away(self) -> None:
        """Every LOCK_EVERY: the screen lock and idle (subprocesses that can take seconds: not on the tick)."""
        while True:
            try:
                locked = await asyncio.to_thread(self.quiet.locked)
                self.away(locked, await asyncio.to_thread(_idle))
            except Exception:  # noqa: BLE001
                log.exception("focus: the screen lock or idle state couldn't be read")
            await asyncio.sleep(LOCK_EVERY)

    async def close(self) -> None:
        """The daemon is stopping: the clock stops, the state is saved, a where-I-left-off snapshot taken."""
        global ENGINE
        for t in (self._main, self._gate, self._away, *self._tasks):
            if t is not None:
                t.cancel()
        if self._wake is not None:
            self._wake.cancel()
        if not self.broken:
            try:
                self.save()
            except OSError as e:
                log.error("focus: focus.json not saved: %s", e)
        await self._leftoff("daemon stopped", self.session)
        if ENGINE is self:
            ENGINE = None


ENGINE: Engine | None = None


def _active() -> tuple[dict | None, list[dict]]:
    from .hands import desktop
    window = json.loads(desktop.sh(["hyprctl", "activewindow", "-j"], timeout=3) or "null")
    return (window if isinstance(window, dict) and window else None), desktop.monitors()


def _idle() -> bool | None:
    """Whether the desktop is idle now (Omarchy's idle service: `omarchy-shell idle status`), None if unknown."""
    try:
        out = subprocess.run(["omarchy-shell", "idle", "status"], capture_output=True, text=True, timeout=3)
        got = json.loads(out.stdout) if out.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return got["idle"] if isinstance(got, dict) and isinstance(got.get("idle"), bool) else None


def _append(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def run(fn: Callable[[Engine], Any], timeout: float = 10.0) -> Any:
    """From a tool's thread: fn(engine) on the daemon's loop, and its result (FocusError when none runs). A call
    still queued after `timeout` is given up: it never runs, so it changes nothing. One the loop has started is
    waited for (another `timeout`): it may be saving, so its outcome is the answer, never a failure that then
    happens anyway; one still running after that is reported as still in progress."""
    eng = ENGINE
    if eng is None or eng.loop is None or eng.loop.is_closed():
        raise FocusError("Focus Lock isn't running: the Auren daemon isn't up")
    gate = threading.Lock()
    state = {"started": False, "dropped": False}

    async def go() -> Any:
        with gate:
            if state["dropped"]:
                raise FocusError("Focus Lock didn't answer in time")
            state["started"] = True
        return fn(eng)
    fut = asyncio.run_coroutine_threadsafe(go(), eng.loop)
    try:
        return fut.result(timeout)
    except TimeoutError:
        with gate:
            started = state["started"]
            state["dropped"] = not started
        if not started:
            fut.cancel()
            raise FocusError("Focus Lock didn't answer in time; nothing changed") from None
    try:
        return fut.result(timeout)
    except TimeoutError:
        raise FocusError("Focus Lock is still working on it: ask for the status in a moment") from None


def call_phone(op: str, args: dict | None = None, timeout: float = 10.0) -> dict:
    """From a tool's thread: a phone.req through the daemon's hub ({ok: false, error} without a phone)."""
    eng = ENGINE
    hub = eng._hub() if eng is not None else None
    if eng is None or eng.loop is None or hub is None:
        return {"ok": False, "error": "the phone server isn't running"}
    fut = asyncio.run_coroutine_threadsafe(hub.call(op, args or {}, timeout), eng.loop)
    try:
        return fut.result(timeout + 2)
    except TimeoutError:
        fut.cancel()
        return {"ok": False, "error": "the phone didn't answer in time"}


# --- study notes ---------------------------------------------------------------------------------------

def _safe_name(topic: str) -> str:
    name = re.sub(r"[^\w .,()&+-]+", "", topic).strip(" .")
    return re.sub(r"\s+", " ", name)[:80] or "Untitled"


def save_recap(topic: str, text: str, now: float | None = None) -> Path:
    """A study recap appended to the topic's Markdown note and to study.jsonl. Returns the note's path."""
    topic, text = topic.strip(), text.strip()
    if not topic or not text:
        raise FocusError("a recap needs its topic and its text")
    now = time.time() if now is None else now
    path = NOTES / f"{_safe_name(topic)}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    head = "" if path.exists() and path.stat().st_size else f"# {topic}\n"
    stamp = datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M")
    with path.open("a") as f:
        f.write(f"{head}\n## {stamp}\n\n{text}\n")
    _append(STUDY_LOG, {"at": now, "kind": "recap", "topic": topic, "text": text, "file": str(path)})
    return path


def study_stats(days: int = 7, now: float | None = None) -> dict:
    """Study sessions and recaps in the last `days` days, from study.jsonl."""
    now = time.time() if now is None else now
    since = now - max(1, days) * 86400
    sessions = recaps = minutes = 0
    topics: dict[str, int] = {}
    try:
        lines = STUDY_LOG.read_text().splitlines()
    except FileNotFoundError:
        lines = []
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict) or not isinstance(r.get("at"), (int, float)) or r["at"] < since:
            continue
        if r.get("kind") == "session":
            sessions += 1
            m = int(r.get("minutes") or 0) if r.get("status") == "done" else 0
            minutes += m
            topics[str(r.get("topic") or "")] = topics.get(str(r.get("topic") or ""), 0) + m
        elif r.get("kind") == "recap":
            recaps += 1
    return {"days": max(1, days), "sessions": sessions, "minutes": minutes, "recaps": recaps,
            "byTopic": dict(sorted(topics.items(), key=lambda kv: -kv[1]))}


# --- the phone ---------------------------------------------------------------------------------------

def _engine(hub: Any) -> Engine | None:
    return getattr(getattr(hub, "daemon", None), "focus", None) or ENGINE


@handles("focus.start", "focus.undo", "focus.extend", "focus.grace", "focus.grace.end", "focus.attempt")
async def _on_focus(hub: Any, conn: Any, msg: dict) -> dict | None:
    eng = _engine(hub)
    if msg.get("type") == "focus.attempt":           # no ack needed
        if eng is not None:
            with contextlib.suppress(FocusError):
                eng.attempt()
        return None
    rid = str(msg.get("id") or "")[:64]
    if eng is None:
        return {"type": "ack", "id": rid, "status": "error: Focus Lock isn't running on the PC"}
    return eng.answer(conn, msg)


def _on_connect(hub: Any, conn: Any) -> None:
    eng = _engine(hub)
    if eng is not None and not eng.broken:            # unread state is never sent as "nothing running"
        conn.send(eng.message())


def _on_disconnect(hub: Any, conn: Any) -> None:
    eng = _engine(hub)
    if eng is not None:
        eng.phone_left(conn)


def _on_control(hub: Any, conn: Any, on: bool) -> None:
    eng = _engine(hub)
    if eng is not None:
        try:
            eng.control_changed(str((getattr(conn, "device", None) or {}).get("id", "")), on)
        except FocusError as e:
            log.error("focus: Phone control change not handled: %s", e)


ON_CONNECT.append(_on_connect)
ON_CONTROL.append(_on_control)
ON_DISCONNECT.append(_on_disconnect)
