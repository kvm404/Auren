"""Which brain runs: Claude's process only when the mode uses it, models from config."""

import time

import pytest

from auren import brain as b
from auren import settings


class _Proc:
    def __init__(self):
        self.alive = True

    def poll(self):
        return None if self.alive else 0


def _brain(monkeypatch, mode):
    started = []

    def start(self):
        started.append(self.model)
        self.proc = _Proc()

    def stop(self):
        if self.proc:
            self.proc.alive = False
        self.proc = None

    monkeypatch.setattr(b.ClaudeBrain, "start", start)
    monkeypatch.setattr(b.ClaudeBrain, "stop", stop)
    monkeypatch.setattr(b, "_installed", lambda command: True)
    return b.Brain(None, mode=mode, claude_model="sonnet", codex_model="gpt-x", codex_effort="medium"), started


def test_codex_mode_doesnt_start_claude(monkeypatch):
    brain, started = _brain(monkeypatch, "codex")
    brain.warm()
    brain.forget()
    assert started == [] and brain.primary.proc is None
    assert (brain.backup.model, brain.backup.effort) == ("gpt-x", "medium")


def test_switching_mode_starts_and_stops_claude(monkeypatch):
    brain, started = _brain(monkeypatch, "auto")
    brain.warm()
    brain.warm()                                  # already running: left alone
    assert started == ["sonnet"]
    brain.mode = "codex"
    brain.warm()
    assert brain.primary.proc is None
    brain.mode = "claude"
    brain.warm()
    assert started == ["sonnet", "sonnet"]


def test_auto_uses_codex_when_claude_code_isnt_installed(monkeypatch):
    brain, started = _brain(monkeypatch, "auto")
    monkeypatch.setattr(b, "_installed", lambda command: command == "codex")
    asked = []
    monkeypatch.setattr(brain.backup, "ask", lambda t: iter([("say", asked.append(t) or "hi")]))
    brain.warm()
    assert started == [] and brain.using_backup and brain.backup_until is None
    assert list(brain.ask("hello")) == [("say", "hi")] and asked == ["hello"]
    monkeypatch.setattr(b, "_installed", lambda command: True)        # Claude Code installed later
    assert not brain.using_backup


def test_a_missing_brain_command_is_a_brain_error(tmp_path, monkeypatch):
    import pytest
    monkeypatch.setattr(b, "brain_dir", lambda: tmp_path)
    monkeypatch.setattr(b.ClaudeBrain, "_command", lambda self: ["auren-no-such-claude"])
    with pytest.raises(b.BrainError, match="isn't installed"):
        b.ClaudeBrain(None).start()


def test_claude_model_and_effort_restart_it(monkeypatch):
    brain, started = _brain(monkeypatch, "auto")
    brain.warm()
    brain.set_claude(model="opus")
    assert started == ["sonnet", "opus"] and brain.primary.effort == "low"
    brain.set_claude(effort="high")
    assert brain.primary.effort == "high" and brain.primary.model == "opus"
    brain.set_codex("gpt-y", "xhigh")
    assert (brain.backup.model, brain.backup.effort) == ("gpt-y", "xhigh")


def test_model_settings_are_checked(tmp_path, monkeypatch):
    import pytest

    assert settings.CODEX_EFFORTS == b.Brain.CODEX_EFFORTS
    assert settings.set_value("brain.claude_model", "claude-haiku-5-5") == "claude-haiku-5-5"
    with pytest.raises(ValueError):
        settings.set_value("brain.claude_model", "haiku; rm -rf")
    with pytest.raises(ValueError):
        settings.set_value("brain.codex_effort", "max")


def _claude(tmp_path, monkeypatch, *mode):
    import sys
    from pathlib import Path

    from auren.tools import Runtime

    monkeypatch.setattr(b, "brain_dir", lambda: tmp_path)
    monkeypatch.setattr(b.ClaudeBrain, "_command",
                        lambda self: [sys.executable, str(Path(__file__).with_name("fake_claude.py")), *mode])
    c = b.ClaudeBrain(Runtime(tmp_path / "t.sock"))
    c.profile = type("P", (), {"live_context": lambda self: ""})()
    return c


def _stop_after(c, seconds):
    """Stop `seconds` after the message reached Claude (not before: that's a different case)."""
    import threading
    import time

    def stop():
        deadline = time.monotonic() + 5
        while not c._sent and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(seconds)
        c.interrupt()
    threading.Thread(target=stop, daemon=True).start()


def test_a_stop_keeps_the_conversation(tmp_path, monkeypatch):
    import pytest

    c = _claude(tmp_path, monkeypatch)
    try:
        _stop_after(c, 0.5)
        with pytest.raises(b.Interrupted):
            list(c.ask("remember PINEAPPLE, then answer slowly"))
        proc = c.proc
        assert proc is not None and proc.poll() is None          # same process: the context is still there
        said = [e for e in c.ask("what was the word?") if e[0] == "say"]
        assert "PINEAPPLE" in said[0][1] and c.proc is proc
    finally:
        c.stop()


def test_claude_that_doesnt_stop_is_killed(tmp_path, monkeypatch):
    import pytest

    monkeypatch.setattr(b, "INTERRUPT_GRACE", 0.5)
    c = _claude(tmp_path, monkeypatch, "stubborn")
    try:
        _stop_after(c, 0.3)
        with pytest.raises(b.Interrupted):
            list(c.ask("answer slowly"))
        assert c.proc is None                                     # killed: the next request starts afresh
    finally:
        c.stop()


def test_a_stop_before_the_message_is_sent_keeps_it_unsent(tmp_path, monkeypatch):
    import pytest

    c = _claude(tmp_path, monkeypatch)
    try:
        c.start()
        c.profile = type("P", (), {"live_context": lambda self: c.interrupt() or ""})()   # stopped while preparing
        with pytest.raises(b.Interrupted):
            list(c.ask("remember PINEAPPLE"))
        c.profile = type("P", (), {"live_context": lambda self: ""})()
        said = [e for e in c.ask("what was the word?") if e[0] == "say"]
        assert "PINEAPPLE" not in said[0][1]                       # Claude never got it
    finally:
        c.stop()


def test_past_max_context_starts_a_fresh_conversation(tmp_path, monkeypatch):
    c = _claude(tmp_path, monkeypatch)
    try:
        c.start()
        proc = c.proc
        c.context_tokens = b.MAX_CONTEXT + 1
        said = [e for e in c.ask("hello") if e[0] == "say"]
        assert b.MAX_CONTEXT == 80_000
        assert said and c.proc is not proc and c.proc is not None
        assert c.context_tokens <= b.MAX_CONTEXT
    finally:
        c.stop()


def test_a_stop_with_nothing_in_progress_does_nothing(tmp_path, monkeypatch):
    c = _claude(tmp_path, monkeypatch)
    try:
        c.start()
        proc = c.proc
        c.interrupt()
        said = [e for e in c.ask("hello") if e[0] == "say"]
        assert said and c.proc is proc
    finally:
        c.stop()


def test_a_stop_while_claude_isnt_reading_kills_it(tmp_path, monkeypatch):
    import threading
    import time

    import pytest

    monkeypatch.setattr(b, "INTERRUPT_GRACE", 0.3)
    c = _claude(tmp_path, monkeypatch, "deaf")
    try:
        c.start()
        c.profile = type("P", (), {"live_context": lambda self: "x" * 1_000_000})()   # more than the pipe holds
        threading.Thread(target=lambda: (time.sleep(0.3), c.interrupt()), daemon=True).start()
        with pytest.raises(b.Interrupted):
            list(c.ask("hello"))
        assert c.proc is None                                     # the next request starts afresh
    finally:
        c.stop()


def test_forget_clears_codex_even_when_claude_cant_start(monkeypatch):
    import pytest
    brain, _ = _brain(monkeypatch, "claude")
    brain.backup.history.append(("old question", "old answer"))

    def cant(self):
        raise b.BrainError("Claude Code isn't installed (no claude command)")
    monkeypatch.setattr(b.ClaudeBrain, "start", cant)
    with pytest.raises(b.BrainError):
        brain.forget()
    assert not brain.backup.history


def test_a_brain_that_cant_start_doesnt_leave_the_daemon_stuck():
    import asyncio

    from auren.daemon import Daemon

    def cant():
        raise b.BrainError("no claude command")
    asyncio.run(Daemon._restart_brain(None, cant))        # logged, not raised


def test_each_codex_turn_has_its_own_reply_file(monkeypatch, tmp_path):
    """Two Codex runs at once (`auren ask` and the daemon) mustn't read each other's reply."""
    import types
    fake = tmp_path / "bin" / "codex"
    fake.parent.mkdir()
    fake.write_text('#!/bin/sh\nwhile [ "$1" != "--output-last-message" ]; do shift; done\n'
                    'echo "$2" >> "$(dirname "$2")/seen"\necho "Mine." > "$2"\ncat >/dev/null\n')
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}:/usr/bin:/bin")
    monkeypatch.setattr(b, "brain_dir", lambda: tmp_path)
    runtime = types.SimpleNamespace(socket=tmp_path / "t.sock", level="ask", summary=lambda s: "",
                                    cancelled=lambda s: False)
    c = b.CodexBrain(runtime)
    monkeypatch.setattr(c.profile, "static_context", lambda: "")
    monkeypatch.setattr(c.profile, "live_context", lambda: "")
    assert [e for e in c.ask("hello") if e[0] == "say"] == [("say", "Mine.")]
    list(c.ask("again"))
    files = (tmp_path / "seen").read_text().split()
    assert len(files) == 2 and files[0] != files[1]
    assert not [p for p in tmp_path.iterdir() if p.name.startswith("codex-last")]     # removed after reading


def test_the_brain_folder_is_made_private(monkeypatch, tmp_path):
    from auren import config
    loose = tmp_path / "brain"
    loose.mkdir(mode=0o755)
    loose.chmod(0o755)
    assert config._private(loose) == loose and loose.stat().st_mode & 0o777 == 0o700
    monkeypatch.setattr(config.os, "getuid", lambda: 12345)       # someone else made it first
    with pytest.raises(RuntimeError, match="isn't a folder of yours"):
        config._private(loose)


@pytest.mark.parametrize(("said", "limit"), [
    ("You've hit your weekly limit · resets 11:30pm (Asia/Kolkata)", True),
    ("You've hit your session limit · resets 4pm", True),
    ("You've hit your Opus limit", True),
    ("You've hit your monthly spend limit", True),
    ("You've reached your Fable 5 limit", True),
    ("Claude AI usage limit reached", True),
    ("Failed to authenticate: OAuth session expired and could not be refreshed", False),
    ("the request hit a time limit", False),
])
def test_what_counts_as_a_usage_limit(said, limit):
    assert bool(b.LIMIT.search(said)) is limit


@pytest.mark.parametrize(("error", "name", "told"), [
    ("Claude Code isn't installed (no claude command)", "Claude",
     "Claude Code isn't installed. Install it, then ask again."),
    ("You've hit your weekly limit · resets 11:30pm (Asia/Kolkata)", "Claude",
     "Claude's usage limit is reached. It resets at 11:30pm."),
    ("You've hit your weekly limit · resets Oct 28, 5pm (Asia/Kolkata)", "Claude",
     "Claude's usage limit is reached. It resets Oct 28, 5pm."),
    ('{"type": "error", "message": "You\'ve hit your usage limit."}', "Codex",
     "Codex's usage limit is reached. Try again later."),
    ("Credit balance is too low", "Claude", "Claude's API credit has run out. Add credit, then ask again."),
    ("Failed to authenticate: OAuth session expired and could not be refreshed", "Claude",
     "Claude couldn't sign in. Run claude in a terminal and type /login."),
    ('codex failed: {"type": "turn.failed", "error": {"message": "401 Unauthorized"}}', "Codex",
     "Codex couldn't sign in. Run codex login in a terminal."),
    ("API Error: Connection error.", "Claude", "Claude can't be reached. Check your internet connection."),
    ("API Error: 529 Overloaded", "Claude", "Claude is having trouble right now. Try again in a minute."),
    ("codex failed: stream disconnected before completion: 503 Service Unavailable", "Codex",
     "Codex is having trouble right now. Try again in a minute."),
    ('the brain process stopped: Traceback (most recent call last):\n  File "x.py"', "Claude",
     "Something went wrong while I was working on that. Please ask again."),
])
def test_a_brain_error_is_told_in_plain_words(error, name, told):
    assert b.explain(b.BrainError(error), name) == told


def test_a_failed_backup_says_why_claude_wasnt_used(monkeypatch):
    brain, _ = _brain(monkeypatch, "auto")
    assert brain.explain(b.BrainError("API Error: Connection error.")).startswith("Claude can't be reached")
    brain.limited_since = time.time()
    assert brain.explain(b.BrainError("codex failed: stream disconnected")) == (
        "Claude's usage limit is reached, and Codex couldn't take over. "
        "Codex can't be reached. Check your internet connection.")


def test_codex_keeps_what_it_said_went_wrong(tmp_path, monkeypatch):
    import types

    fake = tmp_path / "bin" / "codex"
    fake.parent.mkdir()
    fake.write_text('#!/bin/sh\ncat >/dev/null\n'
                    'echo \'{"type": "turn.failed", "error": {"message": "401 Unauthorized"}}\'\nexit 1\n')
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}:/usr/bin:/bin")
    monkeypatch.setattr(b, "brain_dir", lambda: tmp_path)
    runtime = types.SimpleNamespace(socket=tmp_path / "t.sock", level="ask", summary=lambda s: "",
                                    cancelled=lambda s: False)
    c = b.CodexBrain(runtime)
    monkeypatch.setattr(c.profile, "static_context", lambda: "")
    monkeypatch.setattr(c.profile, "live_context", lambda: "")
    with pytest.raises(b.BrainError, match="401 Unauthorized"):
        list(c.ask("hello"))
