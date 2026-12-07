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
import json
import logging
import math
import os
import re
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from . import config
from .phone_server import ON_CONNECT, handles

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
LOCK_EVERY = 30.0              # how often the screen lock is looked at (a where-I-left-off snapshot)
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
        self._control: dict[int, bool] = {}     # id(conn) -> its Phone control, at the last look
        self._lost_since: float | None = None   # since when no phone has enforced (this run only)
        self._tasks: set[asyncio.Task] = set()
        self._main: asyncio.Task | None = None
        self._gate_on = gate
        self._gate: asyncio.Task | None = None
        self._poke: asyncio.Event | None = None
        self._was_locked: bool | None = None
        self.data = self._load()

    # --- persistence -------------------------------------------------------------------------------

    def _load(self) -> dict:
        d = _fresh()
        try:
            got = json.loads(self.path.read_text())
        except FileNotFoundError:
            return d
        except (OSError, ValueError) as e:
            log.warning("focus.json unreadable (%s): starting from a fresh bank", e)
            return d
        if isinstance(got, dict):
            for k, v in got.items():
                if k == "session":
                    d[k] = v if isinstance(v, dict) and isinstance(v.get("endsAt"), (int, float)) else None
                elif k in ("bank", "earned") and isinstance(v, (int, float)):
                    d[k] = int(v)
                elif k in d and isinstance(v, type(d[k])):
                    d[k] = v
        return d

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False))
        os.replace(tmp, self.path)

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
        """`focus.state` without its type. pc: what only the shell needs (desktop patterns, the blocked window)."""
        d, s, now = self.data, self.session, self.clock()
        self.floor(now)                # a look after midnight sees the day's floor (saved with the next change)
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

    def changed(self) -> None:
        """After every change: saved, sent to every phone, in state.json, and the desktop gate looks again."""
        self.save()
        hub = self._hub()
        if hub is not None:
            hub.broadcast(self.message())
        refresh = getattr(self.daemon, "_refresh_state", None)
        if refresh is not None:
            try:
                refresh()
            except Exception:  # noqa: BLE001 - the state file is for the shell; the session goes on
                log.exception("focus: state.json not written")
        self._manage_gate()

    # --- the bank ------------------------------------------------------------------------------------

    def floor(self, now: float | None = None) -> bool:
        """At the first look after local midnight, the bank is at least FLOOR. True when it changed."""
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

    def start(self, minutes: Any, reason: Any, apps: Any = None, kind: str = "focus", topic: str = "",
              desktop: Any = None) -> dict:
        now = self.clock()
        self.floor(now)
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
        self.data["session"] = s
        self.data["apps"], self.data["desktop"] = locked, patterns     # offered next time
        self.blocked, self._last_block = None, ""
        self._lost_since = None
        self.changed()
        log.info("focus: %s session %s started, %d min", kind, s["id"], minutes)
        return s

    def undo(self) -> dict:
        now, s = self.clock(), self.session
        if s is None:
            raise FocusError("no session is running")
        if now >= s["undoUntil"]:
            raise FocusError("the 10 seconds to undo have passed: a session can't end early")
        self.data["bank"] += s["graceSpent"]          # a mis-tap: whatever grace it cost comes back
        self.data["session"] = None
        self.blocked = None
        self.changed()
        log.info("focus: session %s undone", s["id"])
        return s

    def extend(self, minutes: Any) -> dict:
        s = self.session
        if s is None:
            raise FocusError("no session is running")
        if not isinstance(minutes, int) or isinstance(minutes, bool) or not EXTEND_MIN <= minutes <= EXTEND_MAX:
            raise FocusError(f"a session is extended by {EXTEND_MIN} to {EXTEND_MAX} minutes")
        s["endsAt"] += minutes * 60
        s["minutes"] = s.get("minutes", 0) + minutes
        self.changed()
        return s

    def grace(self, minutes: Any) -> dict:
        now, s = self.clock(), self.session
        self.floor(now)
        if s is None:
            raise FocusError("no session is running: nothing is locked")
        if self.in_grace(now):
            raise FocusError("grace is already running: one at a time")
        if not isinstance(minutes, int) or isinstance(minutes, bool) or not 1 <= minutes <= PER_USE // 60:
            raise FocusError(f"grace is 1 to {PER_USE // 60} whole minutes")
        have = self.data["bank"] // 60
        if have < 1:
            raise FocusError("No grace minutes left")
        if minutes > have:
            raise FocusError(f"the bank holds only {have} grace {minute_word(have)}")
        self.data["bank"] -= minutes * 60                       # up front, all of it
        s["graceStart"] = now
        s["graceUntil"] = min(now + minutes * 60, s["endsAt"])
        s["graceSpent"] += minutes * 60
        self.changed()
        return s

    def grace_end(self) -> int:
        """Grace ends now; the unused whole minutes go back to the bank. Returns the seconds refunded."""
        now, s = self.clock(), self.session
        if s is None or not self.in_grace(now):
            raise FocusError("no grace is running")
        refund = math.floor((s["graceUntil"] - now) / 60) * 60
        self.data["bank"] += refund
        s["graceSpent"] -= refund
        s["graceUsed"] += now - s["graceStart"]
        s["graceUntil"] = s["graceStart"] = 0
        self.changed()
        return refund

    def attempt(self) -> None:
        if self.session is not None:
            self.session["tries"] += 1
            self.changed()

    def abandon(self, why: str) -> None:
        s = self.session
        if s is None or s["status"] != "active":
            return
        s["status"] = "abandoned"
        log.info("focus: session %s abandoned (%s)", s["id"], why)
        self.changed()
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
        self.changed()
        log.info("focus: session %s %s, %d s of focus, +%d s grace", s["id"], s["status"], focus_s, gained)
        if s["kind"] == "study":
            _append(STUDY_LOG, {"at": s["endsAt"], "kind": "session", "topic": s["topic"] or s["reason"],
                                "minutes": round(focus_s / 60), "status": s["status"]})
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

    def tick(self) -> None:
        """Once a second: the day's floor, grace and session ends, a study check-in, tamper."""
        now = self.clock()
        dirty = self.floor(now)
        s = self.session
        if s is not None and s.get("graceUntil") and now >= s["graceUntil"]:
            self._close_grace(now)
            dirty = True
        if s is not None and now >= s["endsAt"]:
            self.finish(speak=now - s["endsAt"] < 120)       # ended while the daemon was down: credited quietly
            return
        if s is not None:
            self._tamper(s, now)
            if self.session is not None:
                self._checkin(s, now)
        if dirty:
            self.changed()

    def _tamper(self, s: dict, now: float) -> None:
        hub = self._hub()
        conns = list(getattr(hub, "conns", ())) if hub is not None else []
        seen = {id(c): bool(getattr(c, "control", False)) for c in conns}
        turned_off = any(self._control.get(k) and not on for k, on in seen.items())
        self._control = seen
        if s["status"] != "active" or not s["apps"]:
            return
        if any(seen.values()):
            if not s["enforced"]:
                s["enforced"] = True
                self.save()
            self._lost_since = None
            return
        if not s["enforced"]:
            return
        if turned_off:
            self.abandon("Phone control turned off")
            return
        if self._lost_since is None:
            self._lost_since = now
        elif now - self._lost_since > GONE_S:
            self.abandon("the phone was gone for more than 2 minutes")

    def _checkin(self, s: dict, now: float) -> None:
        if s["kind"] != "study":
            return
        marks = int((now - s["startedAt"]) // CHECKIN_EVERY)
        if marks <= s["checkins"]:
            return
        s["checkins"] = marks
        self.save()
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
        """A focus request from a phone: its ack. A resent id gets the first answer again."""
        kind, rid = msg.get("type"), str(msg.get("id") or "")[:64]
        key = (str(getattr(conn, "device", {}).get("id", "")), rid)
        if rid and key in self._acked:
            return {"type": "ack", "id": rid, "status": self._acked[key], "duplicate": True}
        try:
            if kind == "focus.start":
                self.start(msg.get("minutes"), msg.get("reason"), msg.get("apps", None),
                           kind=msg.get("kind") or "focus", topic=msg.get("topic") or "")
            elif kind == "focus.undo":
                self.undo()
            elif kind == "focus.extend":
                self.extend(msg.get("minutes"))
            elif kind == "focus.grace":
                self.grace(msg.get("minutes"))
            elif kind == "focus.grace.end":
                self.grace_end()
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
        """auren-ctl focus-grace N | focus-not-now | focus-start MIN REASON | focus-undo (no stop verb)."""
        try:
            if cmd == "focus-grace":
                n = int(arg.strip()) if arg.strip().isdigit() else -1
                s = self.grace(n)
                return f"grace until {datetime.fromtimestamp(s['graceUntil']).strftime('%H:%M:%S')}"
            if cmd == "focus-not-now":
                return await asyncio.to_thread(self.not_now)
            if cmd == "focus-start":
                m, _, reason = arg.strip().partition(" ")
                s = self.start(int(m) if m.isdigit() else -1, reason)
                return f"started {s['id']}: {s['minutes']} minutes, 10 s to undo"
            if cmd == "focus-undo":
                self.undo()
                return "undone"
        except FocusError as e:
            return f"error: {e}"
        return "usage: focus-grace N | focus-not-now | focus-start MIN REASON | focus-undo"

    # --- the desktop gate ----------------------------------------------------------------------------

    def evaluate(self, window: dict | None, monitors: list[dict]) -> None:
        """The active window now (hyprctl activewindow -j): blocked or let be. A newly blocked window is a try."""
        s, now = self.session, self.clock()
        before = self.blocked
        label = match(window, s["desktop"]) if s and window and window.get("address") else None
        if s is None or not window or not window.get("address"):
            self.blocked = None
        elif label is None:
            self.last_ok, self._last_block = window["address"], ""
            self.blocked = None
        elif self.in_grace(now):
            self.blocked = None
        else:
            mon = next((m for m in monitors if m.get("id") == window.get("monitor")), {})
            at, size = window.get("at") or [0, 0], window.get("size") or [0, 0]
            self.blocked = {"window": label, "class": window.get("class") or "", "title": window.get("title") or "",
                            "address": window["address"], "monitor": mon.get("name") or "",
                            "x": at[0] - mon.get("x", 0), "y": at[1] - mon.get("y", 0), "w": size[0], "h": size[1]}
            if self._last_block != window["address"]:        # a new try (not the same one after grace)
                self._last_block = window["address"]
                s["tries"] += 1
        if self.blocked != before:
            self.changed()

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
            while self.session is not None:
                assert self._poke is not None
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._poke.wait(), GATE_POLL)
                self._poke.clear()
                await asyncio.sleep(0.15)                  # a burst of events is one look
                try:
                    window, monitors = await asyncio.to_thread(_active)
                except Exception as e:  # noqa: BLE001 - not on Hyprland, or it's restarting: look again later
                    log.debug("focus gate: %s", e)
                    continue
                self.evaluate(window, monitors)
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
        self.floor()
        self.save()                    # serve() writes state.json next, with this in it
        self._manage_gate()

    async def _run(self) -> None:
        next_lock = 0.0
        while True:
            try:
                self.tick()
                if time.monotonic() >= next_lock:
                    next_lock = time.monotonic() + LOCK_EVERY
                    locked = await asyncio.to_thread(self.quiet.locked)
                    if locked and self._was_locked is False:
                        self._spawn(self._leftoff("screen locked", self.session))
                    if locked is not None:
                        self._was_locked = locked
            except Exception:  # noqa: BLE001 - the clock keeps going
                log.exception("focus: tick failed")
            await asyncio.sleep(TICK)

    async def close(self) -> None:
        """The daemon is stopping: the clock stops, the state is saved, a where-I-left-off snapshot taken."""
        global ENGINE
        for t in (self._main, self._gate, *self._tasks):
            if t is not None:
                t.cancel()
        self.save()
        await self._leftoff("daemon stopped", self.session)
        if ENGINE is self:
            ENGINE = None


ENGINE: Engine | None = None


def _active() -> tuple[dict | None, list[dict]]:
    from .hands import desktop
    window = json.loads(desktop.sh(["hyprctl", "activewindow", "-j"], timeout=3) or "null")
    return (window if isinstance(window, dict) and window else None), desktop.monitors()


def _append(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def run(fn: Callable[[Engine], Any], timeout: float = 10.0) -> Any:
    """From a tool's thread: fn(engine) on the daemon's loop, and its result (FocusError when none runs)."""
    eng = ENGINE
    if eng is None or eng.loop is None or eng.loop.is_closed():
        raise FocusError("Focus Lock isn't running: the Auren daemon isn't up")

    async def go() -> Any:
        return fn(eng)
    return asyncio.run_coroutine_threadsafe(go(), eng.loop).result(timeout)


def call_phone(op: str, args: dict | None = None, timeout: float = 10.0) -> dict:
    """From a tool's thread: a phone.req through the daemon's hub ({ok: false, error} without a phone)."""
    eng = ENGINE
    hub = eng._hub() if eng is not None else None
    if eng is None or eng.loop is None or hub is None:
        return {"ok": False, "error": "the phone server isn't running"}
    return asyncio.run_coroutine_threadsafe(hub.call(op, args or {}, timeout), eng.loop).result(timeout + 2)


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
            eng.attempt()
        return None
    rid = str(msg.get("id") or "")[:64]
    if eng is None:
        return {"type": "ack", "id": rid, "status": "error: Focus Lock isn't running on the PC"}
    return eng.answer(conn, msg)


def _on_connect(hub: Any, conn: Any) -> None:
    eng = _engine(hub)
    if eng is not None:
        conn.send(eng.message())


ON_CONNECT.append(_on_connect)
