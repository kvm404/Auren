"""The one-off Claude call (src/auren/brain/oneoff.py) that extraction, imports, the briefing and the
heartbeat share: Claude alone, no tools or MCP, the message from a file, one slot per call, the whole process
group killed. No real model: the process is a fake, or `true` / `sleep`."""

import json
import signal
import subprocess
import types

import pytest

from auren.brain import BrainError, Interrupted, UsageLimit, oneoff
from auren.brain.oneoff import OneOff

REAL_RUN = oneoff._run                           # conftest stands in for it in every test; these use it


@pytest.fixture
def real(monkeypatch):
    monkeypatch.setattr(oneoff, "_run", REAL_RUN)


def test_ask_is_claude_alone_and_any_failure_leaves_the_plain_one(monkeypatch):
    monkeypatch.setattr(oneoff.shutil, "which", lambda name: "/usr/bin/" + name)
    o = OneOff()
    calls = []
    failure = {"error": None}

    def claude(system, message, call=None):
        calls.append("claude")
        if failure["error"]:
            raise failure["error"]
        return "**Good morning.** Nothing new."
    o.claude = claude
    assert not hasattr(o, "codex") and not hasattr(oneoff, "codex")   # no other model to fall back on
    assert o.ask("s", "m") == ("Good morning. Nothing new.", "claude") and calls == ["claude"]
    for err in (UsageLimit("limit"), BrainError("claude failed")):
        failure["error"] = err
        calls.clear()
        with pytest.raises(BrainError):
            o.ask("s", "m")
        assert calls == ["claude"]                                   # tried once, nothing else
    failure["error"] = None
    calls.clear()
    for kw in ({"mode": "codex"}, {"backup_first": True}):           # the brain is on Codex: not even Claude
        with pytest.raises(BrainError):
            o.ask("s", "m", **kw)
    assert calls == []
    assert o.ask("s", "m", mode="claude")[1] == "claude"
    monkeypatch.setattr(oneoff.shutil, "which", lambda name: None)
    calls.clear()
    with pytest.raises(BrainError, match="isn't installed"):
        o.ask("s", "m")
    assert calls == []
    monkeypatch.setattr(oneoff.shutil, "which", lambda name: "/usr/bin/" + name)
    failure["error"] = Interrupted("cancelled")
    with pytest.raises(Interrupted):
        o.ask("s", "m")


def _claude_says(monkeypatch, code, out, err=""):
    monkeypatch.setattr(oneoff.shutil, "which", lambda name: "/usr/bin/claude")
    sent = []

    def run(cmd, text, timeout, call=None):
        sent.append({"cmd": cmd, "text": text, "timeout": timeout, "call": call})
        return code, out, err
    monkeypatch.setattr(oneoff, "_run", run)
    return sent


def test_the_spoken_call_runs_without_tools_settings_or_a_session_with_its_own_slot(monkeypatch):
    sent = _claude_says(monkeypatch, 0, json.dumps({"result": "Good morning.", "is_error": False}))
    o = OneOff()
    c = o.call()
    assert o.claude("system", "facts", c) == "Good morning."
    (s,) = sent
    cmd = s["cmd"]
    assert cmd[:2] == ["claude", "-p"] and cmd[cmd.index("--model") + 1] == "haiku" and s["text"] == "facts"
    assert s["call"] is c and s["timeout"] == oneoff.SPOKEN_TIMEOUT
    for flag in ("--no-session-persistence", "--strict-mcp-config"):
        assert flag in cmd
    assert cmd[cmd.index("--tools") + 1] == "" and json.loads(cmd[cmd.index("--mcp-config") + 1]) == {"mcpServers": {}}
    assert cmd[cmd.index("--setting-sources") + 1] == "local"


@pytest.mark.parametrize("out,err", [
    (json.dumps({"is_error": True, "result": "Claude usage limit reached"}), ""),
    (json.dumps({"is_error": True, "result": "You've hit your limit · resets 3pm"}), ""),
])
def test_the_spoken_call_knows_a_limit(monkeypatch, out, err):
    _claude_says(monkeypatch, 1, out, err)
    with pytest.raises(UsageLimit):
        OneOff().claude("system", "facts")


class _Pipe:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class _Ran:
    """A process that ends at once; what it was started with is kept."""
    pid = 777
    returncode = 0
    made = []

    def __init__(self, cmd, stdin=None, **kwargs):
        self.cmd, self.stdin, self.kwargs = cmd, stdin, kwargs
        self.fed = stdin.read() if hasattr(stdin, "read") else stdin
        self.stdout, self.stderr = _Pipe(), _Pipe()
        _Ran.made.append(self)

    def communicate(self, input=None, timeout=None):
        assert input is None                                         # nothing written down a pipe
        return b"out", b""

    def poll(self):
        return 0

    def kill(self):
        pass

    def wait(self, timeout=None):
        return 0


def test_the_message_goes_in_from_a_file_and_the_group_is_killed_after_its_leader_exits(real, monkeypatch):
    killed = []
    _Ran.made = []
    monkeypatch.setattr(oneoff.subprocess, "Popen", _Ran)
    monkeypatch.setattr(oneoff.os, "killpg", lambda pid, sig: killed.append((pid, sig)))
    message = "facts " * 100_000                                       # more than a pipe holds
    assert oneoff._run(["claude", "-p"], message, 60) == (0, "out", "")
    p = _Ran.made[0]
    assert p.stdin is not subprocess.PIPE and hasattr(p.stdin, "fileno")       # a file, not a pipe
    assert p.fed == message.encode()
    assert p.kwargs["start_new_session"] is True
    assert killed == [(777, signal.SIGKILL)]                           # the group, though the leader is gone


def test_after_stop_no_call_of_that_one_off_starts_even_one_made_before(real, monkeypatch):
    _Ran.made = []
    monkeypatch.setattr(oneoff.subprocess, "Popen", _Ran)
    o = OneOff()
    early = o.call()
    o.stop()
    for c in (early, o.call()):
        with pytest.raises(Interrupted):
            oneoff._run(["claude", "-p"], "facts", 60, c)
    assert _Ran.made == []
    assert oneoff._run(["claude", "-p"], "facts", 60, OneOff().call())[0] == 0   # another OneOff isn't touched


def test_a_call_that_can_t_start_fails_without_saying_why_in_words(real, monkeypatch):
    def broken(cmd, **kwargs):
        raise PermissionError(13, "Permission denied: /secret/path")
    monkeypatch.setattr(oneoff.subprocess, "Popen", broken)
    with pytest.raises(BrainError, match="can't start") as e:
        oneoff._run(["claude", "-p"], "facts", 60)
    assert "secret" not in str(e.value) and "PermissionError" in str(e.value)


def test_a_stopped_call_is_interrupted_and_each_call_stops_alone(real):
    o = OneOff()
    mine, other = o.call(), o.call()
    mine.stop()
    with pytest.raises(Interrupted):
        oneoff._run(["true"], "", 10, mine)
    assert oneoff._run(["true"], "", 10, other)[0] == 0               # another call isn't touched
    o.stop()                                                         # the loop turned off: every call
    with pytest.raises(Interrupted):
        oneoff._run(["true"], "", 10, o.call())


def test_cancel_leaves_a_one_off_s_calls_and_close_ends_them(real, monkeypatch):
    o = OneOff()
    spoken, plain = o.call(), oneoff.Call()
    with oneoff._lock:
        oneoff._calls.update({spoken, plain})
    try:
        oneoff.cancel()                                              # memory.extract off: extraction only
        assert plain.stopped and not spoken.stopped
        oneoff.close()                                               # shutting down: every one
        assert spoken.stopped
        with pytest.raises(BrainError, match="shutting down"):
            oneoff._run(["true"], "", 10, OneOff().call())
    finally:
        with oneoff._lock:
            oneoff._calls.difference_update({spoken, plain})


class _Stuck:
    """A process whose leader exits when killed, while a descendant outside its group keeps its pipes
    open: communicate() never returns."""
    pid = 4242
    made = []

    def __init__(self, cmd, **kwargs):
        self.kwargs = kwargs
        self.stdout, self.stderr = _Pipe(), _Pipe()
        self.on_wait = None
        self.returncode = None
        _Stuck.made.append(self)

    def communicate(self, input=None, timeout=None):
        if self.on_wait:
            self.on_wait()
        raise subprocess.TimeoutExpired("x", timeout)

    def poll(self):
        return self.returncode

    def kill(self):
        self.returncode = -9                                         # the leader is gone

    def wait(self, timeout=None):
        if self.returncode is None:
            raise subprocess.TimeoutExpired("x", timeout)
        return self.returncode


def _stuck(monkeypatch, step):
    killed = []
    t = [0.0]

    def tick():
        t[0] += step
        return t[0]
    _Stuck.made = []
    _Stuck.after_exit = after = []                                   # group kills once the leader had exited

    def killpg(pid, sig):
        killed.append((pid, sig))
        if any(p.returncode is not None for p in _Stuck.made):
            after.append((pid, sig))
    monkeypatch.setattr(oneoff.subprocess, "Popen", _Stuck)
    monkeypatch.setattr(oneoff.os, "killpg", killpg)
    monkeypatch.setattr(oneoff, "time", types.SimpleNamespace(monotonic=tick))
    return killed, t


def test_stop_kills_the_call_s_whole_process_group_and_gives_up_its_pipes_after_the_grace(real, monkeypatch):
    killed, t = _stuck(monkeypatch, 0.5)
    c = OneOff().call()
    real_init = _Stuck.__init__

    def init(self, cmd, **kwargs):
        real_init(self, cmd, **kwargs)
        self.on_wait = c.stop                                        # Stop, while it runs
    monkeypatch.setattr(_Stuck, "__init__", init)
    with pytest.raises(Interrupted):
        oneoff._run(["claude", "-p"], "facts", 60, c)
    p = _Stuck.made[0]
    assert p.kwargs["start_new_session"] is True
    assert (4242, signal.SIGKILL) in killed
    assert p.stdout.closed and p.stderr.closed                       # given up, not waited on forever
    assert p.returncode == -9 and (4242, signal.SIGKILL) in _Stuck.after_exit    # the group, after the leader
    assert t[0] < oneoff.KILL_GRACE * 4


def test_a_call_that_takes_too_long_is_killed_and_fails(real, monkeypatch):
    killed, t = _stuck(monkeypatch, 5.0)
    with pytest.raises(BrainError, match="took longer"):
        oneoff._run(["claude", "-p"], "facts", 60)
    assert (4242, signal.SIGKILL) in killed and (4242, signal.SIGKILL) in _Stuck.after_exit
    assert t[0] < 60 + oneoff.KILL_GRACE * 4 + 20
