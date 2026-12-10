"""One-off calls to Claude, outside the conversation (decision 0004): extraction, imports, the briefing and
the heartbeat. Instructions and one message in, the model's text out.

    text = once(RULES, message)                     # Haiku: extraction, imports
    text, brain = OneOff().ask(SYSTEM, message)     # the same call, spoken: the briefing, the heartbeat

A fresh `claude -p` with no tools, no MCP servers (`--tools ""`, `--strict-mcp-config` with an empty
config), none of the user's Claude settings and no session kept, from the brain's working folder (outside
$HOME, so no CLAUDE.md is read). Claude only: no other model is asked, so what is sent goes to one place.
Raises UsageLimit on a usage limit (a session or weekly limit, a 429), Interrupted when its call was stopped,
BrainError for anything else (not installed, can't start, a timeout, an error, shutting down). An error says
what kind it was and how long the output was, never what it said: a reply or stderr can echo what it was
sent.

The message goes in on stdin from a temporary file, never a pipe, so a child that is slow to read it can't
leave the write half done. Each call has its own slot (`Call`): one call stopped never touches another. The
child runs in a session of its own; its process group is remembered, so a stop, the timeout and the end of
the call kill the whole group, even after its leader has exited. Once it is killed its pipes are read for at
most KILL_GRACE seconds more, so a descendant that slipped out of the group can't hold the caller.

Every running call is known here, so the daemon can end them: cancel() (memory.extract off, a wipe) ends the
calls made through once(); close() (shutting down) ends every one, and none starts after. A `OneOff` (the
proactive loop's) is stopped as a whole with its own stop(), after which none of its calls starts.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time

from ..config import brain_dir
from . import LIMIT_WORDS, BrainError, Interrupted, UsageLimit, speakable

TIMEOUT = 180.0             # seconds for one answer (extraction, imports)
SPOKEN_TIMEOUT = 60.0       # for something about to be said (OneOff)
KILL_GRACE = 2.0            # after a kill, how long the pipes are still read before they are given up
SLICE = 0.2                 # how often a running call looks at its stop flag
LIMITED = (*LIMIT_WORDS, "session limit", "weekly limit", "hit your limit", "429", "too many requests",
           "rate_limit", "overloaded")

_calls: set[Call] = set()   # running now
_lock = threading.Lock()
_closed = threading.Event()


def _killpg(pgid: int | None) -> None:
    """Kill everything in the process group (the call's session: start_new_session), leader or not."""
    if pgid is not None:
        with contextlib.suppress(OSError):
            os.killpg(pgid, signal.SIGKILL)


def _kill(proc: subprocess.Popen, pgid: int | None) -> None:
    _killpg(pgid)
    with contextlib.suppress(OSError):
        proc.kill()


class Call:
    """One call's process slot: `stop()` (from any thread) kills only this call's process group. `owner`:
    the OneOff it belongs to, or None for once()."""

    def __init__(self, owner: OneOff | None = None):
        self._lock = threading.Lock()
        self.owner = owner
        self.proc: subprocess.Popen | None = None
        self.pgid: int | None = None
        self.stopped = False

    def stop(self) -> None:
        with self._lock:
            self.stopped = True
            proc, pgid = self.proc, self.pgid
        if proc is not None:
            _kill(proc, pgid)               # the group even when its leader has already exited


def cancel() -> None:
    """End the once() calls running now (their callers get Interrupted, a BrainError). Later ones start as
    usual; a OneOff's calls aren't touched."""
    with _lock:
        running = [c for c in _calls if c.owner is None]
    for c in running:
        c.stop()


def close() -> None:
    """Shutting down: end every call running now, and start none after."""
    _closed.set()
    with _lock:
        running = list(_calls)
    for c in running:
        c.stop()


def closed() -> bool:
    return _closed.is_set()


def _run(cmd: list[str], text: str, timeout: float, call: Call | None = None) -> tuple[int, str, str]:
    """(exit code, stdout, stderr). BrainError when shutting down, it can't be started or it took too long;
    Interrupted when its call was stopped (even before it started)."""
    call = call or Call()
    with _lock:
        _calls.add(call)
    try:
        with tempfile.TemporaryFile() as feed:
            feed.write(text.encode("utf-8"))
            feed.seek(0)
            with call._lock:
                if _closed.is_set():
                    raise BrainError("shutting down")
                if call.stopped or (call.owner is not None and call.owner.stopped):
                    call.stopped = True
                    raise Interrupted("cancelled")
                try:
                    call.proc = proc = subprocess.Popen(cmd, stdin=feed, stdout=subprocess.PIPE,
                                                        stderr=subprocess.PIPE, cwd=brain_dir(),
                                                        start_new_session=True)
                except OSError as e:          # not installed, not executable, no such folder, out of processes
                    raise BrainError(f"{cmd[0]} can't start ({type(e).__name__})") from None
                call.pgid = proc.pid          # its own session: the group id is its pid
            try:
                result = _wait(proc, call, cmd[0], timeout)
            finally:
                _killpg(call.pgid)            # nothing of it outlives the call
    finally:
        with call._lock:
            call.proc = call.pgid = None
        with _lock:
            _calls.discard(call)
    if _closed.is_set():
        raise BrainError("shutting down")
    return result


def _wait(proc: subprocess.Popen, call: Call, name: str, timeout: float) -> tuple[int, str, str]:
    end = time.monotonic() + timeout
    killed_at: float | None = None
    while True:
        try:
            out, err = proc.communicate(timeout=SLICE)
            break
        except subprocess.TimeoutExpired:
            pass
        now = time.monotonic()
        if killed_at is None and (call.stopped or _closed.is_set() or now >= end):
            _kill(proc, call.pgid)
            killed_at = now
        elif killed_at is not None and now - killed_at >= KILL_GRACE:
            for pipe in (proc.stdout, proc.stderr):     # a descendant outside the group holds them
                with contextlib.suppress(OSError):
                    pipe.close()
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=KILL_GRACE)
            out = err = b""
            break
    if call.stopped:
        raise Interrupted("cancelled")
    if killed_at is not None and not _closed.is_set():
        raise BrainError(f"{name} took longer than {timeout:.0f}s")
    return (proc.returncode if proc.returncode is not None else -9,
            (out or b"").decode("utf-8", "replace"), (err or b"").decode("utf-8", "replace"))


def _limited(*texts: str) -> bool:
    return any(w in t.lower() for t in texts for w in LIMITED)


def claude(system: str, message: str, model: str = "haiku", timeout: float = TIMEOUT,
           call: Call | None = None) -> str:
    if shutil.which("claude") is None:
        raise BrainError("Claude Code isn't installed (no claude command)")
    cmd = ["claude", "-p", "--output-format", "json", "--model", model, "--effort", "low",
           "--settings", json.dumps({"alwaysThinkingEnabled": False}), "--system-prompt", system,
           "--tools", "", "--mcp-config", json.dumps({"mcpServers": {}}), "--strict-mcp-config",
           "--setting-sources", "local", "--no-session-persistence"]
    code, out, err = _run(cmd, message, timeout, call)
    try:
        ev = json.loads(out.strip().splitlines()[-1]) if out.strip() else {}
    except (json.JSONDecodeError, IndexError):
        ev = {}
    ev = ev if isinstance(ev, dict) else {}
    result = ev.get("result") if isinstance(ev.get("result"), str) else ""
    if code != 0 or ev.get("is_error") or not result:
        status = str(ev.get("api_error_status") or "")
        if _limited(result, err, status):
            raise UsageLimit("Claude's usage limit is reached")
        raise BrainError(f"claude failed (exit {code}; {len(out)} characters out, {len(err)} on stderr)")
    return result


def once(system: str, message: str, brain=None) -> str:
    """Haiku's answer (module docstring), whatever the brain's mode: `brain` is kept for callers."""
    return claude(system, message)


class OneOff:
    """The proactive loop's one-off calls: each with its own slot (call()), all of them stopped at once by
    stop() (the loop turned off), and the text made fit to be said."""

    def __init__(self, claude_model: str = "haiku", timeout: float = SPOKEN_TIMEOUT):
        self.claude_model, self.timeout = claude_model, timeout
        self.stopped = False
        self._lock = threading.Lock()

    def call(self) -> Call:
        """A new call's slot. After stop(), it is stopped from the start."""
        c = Call(self)
        c.stopped = self.stopped
        return c

    def stop(self) -> None:
        """Stop every call of this OneOff in progress (from any thread), and any started after: they raise
        Interrupted. For turning the loop off; Stop stops only its own call (`Call.stop`)."""
        with self._lock:
            self.stopped = True
        with _lock:
            mine = [c for c in _calls if c.owner is self]
        for c in mine:
            c.stop()

    def claude(self, system: str, message: str, call: Call | None = None) -> str:
        return claude(system, message, self.claude_model, self.timeout, call or self.call())

    def ask(self, system: str, message: str, mode: str = "auto", backup_first: bool = False,
            call: Call | None = None) -> tuple[str, str]:
        """(text, "claude") for one message. mode: the brain's mode (auto, claude, codex); backup_first: auto
        mode while Codex is standing in for Claude. Claude is asked only in auto (not standing in) or claude
        mode; in codex mode, while Codex stands in, or when Claude isn't installed, this raises BrainError at
        once, as it does when the call fails: the caller says its plain version. Interrupted when `call` (or
        the whole OneOff) is stopped."""
        call = call or self.call()
        if mode == "codex" or (mode == "auto" and backup_first):
            raise BrainError("the brain is on Codex: no one-off call")
        if not shutil.which("claude"):
            raise BrainError("claude isn't installed")
        return speakable(self.claude(system, message, call)), "claude"
