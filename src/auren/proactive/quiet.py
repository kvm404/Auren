"""When Auren keeps quiet: nothing unprompted is said while any of these holds.

- do not disturb is on (mako's `do-not-disturb` mode, or the Omarchy shell's notifications switch);
- the window in front is fullscreen (`hyprctl activewindow -j`);
- another app is recording from the microphone (a PipeWire capture stream; Auren's own, the pw-record
  this daemon started and marked with OWN_STREAM, isn't counted, nor are monitors of the speakers or level
  meters);
- the screen is locked (`locked`: on Omarchy the shell's lock alone, else Hyprland's session lock, else
  logind's LockedHint): nobody is there to hear it.

A probe that fails (the command is missing, it times out, its output can't be read) counts as quiet: Auren
would rather wait than speak into a call or a locked screen. It is logged once; one that has failed without
a break for PAUSE_AFTER (30 minutes) is logged again and shown in the state file and `auren-ctl status` as
"proactive paused: <probe> failing". The rules are asked once the way is clear, again just before speaking
(after a briefing was written), and the lock and the mic side by side about once a second while it speaks
(`WATCH`, `Quiet.first`): the first to say so stops it. Each probe is a plain function, so tests give their
own.
"""

from __future__ import annotations

import concurrent.futures
import json
import logging
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable

log = logging.getLogger("auren")
TIMEOUT = 3.0
OWN_STREAM = "auren.ears"       # ears.OWN_STREAM: the property Auren's pw-record carries, set to the daemon's pid
WATCH = ("screen locked", "microphone in use")     # asked while it speaks: either stops it
PAUSE_AFTER = 1800.0            # a probe failing this long, without a break, is shown as pausing proactive


def run(cmd: list[str]) -> tuple[int, str]:
    """(exit code, stdout). Raises when the command is missing or takes too long."""
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT)
    return p.returncode, p.stdout


# --- the probes, each given a runner ----------------------------------------------------------------

def dnd(runner=run, which=shutil.which) -> bool:
    """Is do not disturb on? False where there is no switch for it at all (neither makoctl nor
    omarchy-shell is installed: nothing can turn it on). Raises when an installed switch can't be read."""
    tools = [t for t in ("makoctl", "omarchy-shell") if which(t)]
    if not tools:
        return False
    if "makoctl" in tools:
        code, out = runner(["makoctl", "mode"])
        if code == 0:
            return "do-not-disturb" in out.split()
    if "omarchy-shell" in tools:
        code, out = runner(["omarchy-shell", "notifications", "isDnd"])
        if code == 0:
            return out.strip().lower() in ("on", "true", "yes", "1")
    raise RuntimeError("the do-not-disturb switch can't be read")


def fullscreen(runner=run) -> bool:
    code, out = runner(["hyprctl", "activewindow", "-j"])
    if code != 0:
        raise RuntimeError(f"hyprctl activewindow failed ({code})")
    win = json.loads(out or "{}")
    if not isinstance(win, dict):
        return False
    fs = win.get("fullscreen", 0)
    if isinstance(fs, bool):           # older Hyprland: a bool, with fullscreenMode 1 for "maximized"
        return fs and win.get("fullscreenMode", 0) != 1
    try:
        return bool(int(fs) & 2)       # 0 none, 1 maximized, 2 fullscreen, 3 both
    except (TypeError, ValueError):
        return False


def mic(runner=run, own: int | None = None) -> bool:
    """Is another app capturing from a microphone? Only the capture stream this daemon made (its pw-record,
    marked OWN_STREAM = this pid) is Auren's own: anything else recording counts, a recorder started from
    Auren's shell included."""
    own = os.getpid() if own is None else own
    code, out = runner(["pactl", "-f", "json", "list", "source-outputs"])
    if code != 0:
        raise RuntimeError(f"pactl list source-outputs failed ({code})")
    streams = json.loads(out or "[]")
    if not streams:
        return False
    code, out = runner(["pactl", "-f", "json", "list", "sources"])
    if code != 0:
        raise RuntimeError(f"pactl list sources failed ({code})")
    monitors = set()
    for s in json.loads(out or "[]"):
        name = str(s.get("name", ""))
        if name.endswith(".monitor") or s.get("monitor_of_sink") not in (None, "", "n/a"):
            monitors.add(s.get("index"))
            monitors.add(name)
    for st in streams:
        props = st.get("properties") or {}
        if st.get("corked"):
            continue                                    # paused: not recording
        if st.get("source") in monitors or str(props.get("stream.monitor", "")).lower() == "true":
            continue                                    # recording the speakers, or a level meter
        if str(props.get("media.name", "")).lower().startswith("peak detect"):
            continue                                    # pavucontrol's meters
        if str(props.get(OWN_STREAM, "")) == str(own):
            continue                                    # Auren listening
        return True
    return False


def _ask(runner, cmd: list[str]) -> tuple[int, str] | None:
    try:
        return runner(cmd)
    except Exception:  # noqa: BLE001 - one source failing leaves the others to tell
        return None


def _compositor(runner) -> bool | None:
    """Hyprland's session lock: True when a monitor is blocked by LOCK (an ext-session-lock is held, by any
    locker, even one whose client died), False when every monitor could be read and none is, None when it
    can't be told (a monitor without the solitaryBlockedBy field, every monitor stopped at WORKSPACE before
    the lock was looked at, or hyprctl failed). The same test as Omarchy's own
    /usr/share/omarchy/bin/omarchy-hyprland-session-locked."""
    got = _ask(runner, ["hyprctl", "-j", "monitors"])
    if not got or got[0] != 0:
        return None
    try:
        monitors = json.loads(got[1] or "[]")
    except ValueError:
        return None
    if not isinstance(monitors, list) or not monitors:
        return None
    blockers = [m.get("solitaryBlockedBy") if isinstance(m, dict) else None for m in monitors]
    if any(not isinstance(b, list) for b in blockers):
        return None                                 # a Hyprland that doesn't say: unknown
    if any("LOCK" in b for b in blockers):
        return True
    if any("WORKSPACE" not in b for b in blockers):
        return False
    return None


def locked(runner=run, which=shutil.which, env: dict | None = None) -> bool:
    """Is the screen locked? Raises when it can't be told (which counts as quiet, and as not seen).

    One source decides, the first of these that applies:
    - Omarchy (omarchy-shell installed): the shell's own lock, `omarchy-shell lock isLocked` (the "lock" IPC
      target of shell/plugins/lock/Service.qml: true while a lock is asked for or held). Its answer is the
      answer; when it can't be read, nothing else is asked.
    - Hyprland (HYPRLAND_INSTANCE_SIGNATURE set, hyprctl installed): the compositor's session lock (LOCK
      among a monitor's solitaryBlockedBy). A monitor without that field can't tell.
    - Elsewhere: logind's LockedHint for this session (XDG_SESSION_ID): yes is locked, no is unlocked."""
    env = os.environ if env is None else env
    if which("omarchy-shell"):
        got = _ask(runner, ["omarchy-shell", "lock", "isLocked"])
        said = got[1].strip().lower() if got and got[0] == 0 else ""
        if said in ("true", "false"):
            return said == "true"
        raise RuntimeError("omarchy-shell lock isLocked can't be read")
    if env.get("HYPRLAND_INSTANCE_SIGNATURE") and which("hyprctl"):
        held = _compositor(runner)
        if held is None:
            raise RuntimeError("hyprctl monitors doesn't say whether the session is locked")
        return held
    session = env.get("XDG_SESSION_ID", "")
    if session and which("loginctl"):
        got = _ask(runner, ["loginctl", "show-session", session, "-p", "LockedHint"])
        said = got[1].strip().lower() if got and got[0] == 0 else ""
        if said in ("lockedhint=yes", "lockedhint=no"):
            return said == "lockedhint=yes"
    raise RuntimeError("can't tell whether the screen is locked")


DEFAULT = {"do not disturb": dnd, "fullscreen": fullscreen, "microphone in use": mic, "screen locked": locked}


class Quiet:
    """The quiet rules. `probes`: name -> a function that says whether that rule holds now. `clock`: for how
    long a probe has been failing (PAUSE_AFTER)."""

    def __init__(self, probes: dict[str, Callable[[], bool]] | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self.probes = dict(DEFAULT if probes is None else probes)
        self.clock = clock
        self._lock = threading.Lock()
        self._failing: dict[str, float] = {}         # probe -> when it started failing (and hasn't worked since)
        self._told: set[str] = set()                 # paused and logged
        self._pool: concurrent.futures.ThreadPoolExecutor | None = None
        self._flying: dict[str, concurrent.futures.Future] = {}

    def _call(self, name: str) -> bool:
        """The probe's answer; a failure counts as on (quiet), and is logged once."""
        try:
            on = bool(self.probes[name]())
        except Exception as e:  # noqa: BLE001 - a probe that can't tell keeps Auren quiet
            with self._lock:
                first = name not in self._failing
                self._failing.setdefault(name, self.clock())
            if first:
                log.warning("proactive: can't tell %s (%s): keeping quiet", name, e)
            raise
        with self._lock:
            self._failing.pop(name, None)
            self._told.discard(name)
        return on

    def _check(self, name: str) -> bool:
        try:
            return self._call(name)
        except Exception:  # noqa: BLE001
            return True

    def reasons(self, only: tuple[str, ...] | None = None) -> list[str]:
        """Every rule that holds now or can't be told (empty: Auren may speak). only: just these rules."""
        return [name for name in self.probes if (only is None or name in only) and self._check(name)]

    def first(self, only: tuple[str, ...]) -> str | None:
        """While it speaks: these rules asked side by side; the first that holds (or can't be told) is
        returned as soon as it answers, without waiting for the others. None when none holds. A probe still
        running from the last time isn't started again: its answer is waited for."""
        names = [n for n in only if n in self.probes]
        if not names:
            return None
        with self._lock:
            if self._pool is None:
                self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=len(self.probes),
                                                                   thread_name_prefix="quiet")
            futs = {}
            for n in names:
                f = self._flying.get(n)
                if f is None or f.done():
                    f = self._flying[n] = self._pool.submit(self._check, n)
                futs[f] = n
        for f in concurrent.futures.as_completed(futs):
            if f.result():
                return futs[f]
        return None

    def locked(self) -> bool | None:
        """The lock rule alone (the away signal). None when it can't be told: neither here nor away."""
        if "screen locked" not in self.probes:
            return None
        try:
            return self._call("screen locked")
        except Exception:  # noqa: BLE001
            return None

    def paused(self) -> str | None:
        """ "proactive paused: <probe> failing" once a probe has failed all along for PAUSE_AFTER (logged
        once), else None. "What's up" still works meanwhile."""
        now = self.clock()
        with self._lock:
            long = sorted(n for n, since in self._failing.items() if now - since >= PAUSE_AFTER)
            new = [n for n in long if n not in self._told]
            self._told.update(new)
        for n in new:
            log.warning("proactive: paused: %s has been failing for %d minutes", n, PAUSE_AFTER // 60)
        return f"proactive paused: {', '.join(long)} failing" if long else None

    def close(self) -> None:
        with self._lock:
            pool, self._pool = self._pool, None
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)
