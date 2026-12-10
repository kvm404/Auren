import pytest

from auren import settings


@pytest.fixture(autouse=True)
def _own_config(tmp_path_factory, monkeypatch):
    """Tests never read the developer's own ~/.config/auren/config.toml."""
    d = tmp_path_factory.mktemp("config")
    monkeypatch.setattr(settings, "CONFIG_FILE", d / "config.toml")
    monkeypatch.setattr(settings, "LEGACY", d / "settings.json")


@pytest.fixture(autouse=True)
def _own_herdr_jobs(tmp_path_factory, monkeypatch):
    """Tests never read or write the developer's own herdr-jobs.json (prompt_agent marks jobs in it)."""
    from auren.hands import herdr
    monkeypatch.setattr(herdr, "STATE", tmp_path_factory.mktemp("state") / "herdr-jobs.json")


@pytest.fixture(autouse=True)
def _no_old_voice_model(tmp_path_factory, monkeypatch):
    """Tests never delete the developer's own old voice model (voice.retire_old_model)."""
    from auren import voice
    d = tmp_path_factory.mktemp("data")
    monkeypatch.setattr(voice, "old_model", lambda: d / "models/supertonic-3")


@pytest.fixture(autouse=True)
def _every_integration(monkeypatch):
    """Tool tests don't depend on what's installed here (test_integrations covers that)."""
    from auren import integrations
    monkeypatch.setattr(integrations, "_installed", lambda name: (True, ""))
    monkeypatch.setattr(integrations, "_cache", {})


@pytest.fixture(autouse=True)
def _no_herdr_app(monkeypatch):
    """Tests never reach the developer's own Herdr app: it counts as not installed (test_herdr_app fakes it)."""
    from auren.hands import herdr_app
    monkeypatch.setattr(herdr_app, "installed", lambda: False)
    monkeypatch.setattr(herdr_app, "running", lambda: False)


@pytest.fixture(autouse=True)
def _no_notices(monkeypatch):
    """Nothing pops up on the developer's screen: notices are recorded in notice.shown instead."""
    from auren import notice
    shown = []
    monkeypatch.setattr(notice, "_spawn", shown.append)
    monkeypatch.setattr(notice, "_seen", [0.0, False])
    monkeypatch.setattr(notice, "_osd_at", 0.0)
    monkeypatch.setattr(notice, "_opening", [])
    monkeypatch.setattr(notice, "_mascot_running", lambda: False)
    monkeypatch.setattr(notice, "muted", False)          # a Blindfold test turns it on; never for the next test
    monkeypatch.setattr(notice, "shown", shown, raising=False)
    return shown


@pytest.fixture(autouse=True)
def _both_brains(monkeypatch):
    """Brain tests don't depend on which of claude and codex are installed here (a Mac with only Codex
    would otherwise answer everything with Codex)."""
    from auren import brain
    monkeypatch.setattr(brain, "_installed", lambda command: True)


@pytest.fixture(autouse=True)
def _no_judge(monkeypatch):
    """No real Claude Code judge starts in tests: with none, every message asks (test_judge covers it)."""
    from auren.brain import judge
    monkeypatch.setattr(judge.Judge, "_spawn", lambda self: None)


@pytest.fixture(autouse=True)
def _no_oneoff(tmp_path_factory, monkeypatch):
    """No real one-off Claude call (extraction) starts in tests: each fails (test_extract fakes them). Each
    test starts with oneoff not closed (the daemon closes it on shutdown)."""
    import threading

    from auren.brain import BrainError, oneoff

    def missing(*args, **kwargs):
        raise BrainError("not in tests")
    monkeypatch.setattr(oneoff, "_run", missing)
    monkeypatch.setattr(oneoff, "_closed", threading.Event())
    monkeypatch.setattr(oneoff, "brain_dir", lambda: tmp_path_factory.mktemp("oneoff"))


@pytest.fixture(autouse=True)
def _own_memory(tmp_path_factory, monkeypatch):
    """Tests never read or write the developer's own memory folder or history: both live in a temp folder."""
    from auren import memory
    d = tmp_path_factory.mktemp("state")
    monkeypatch.setattr(memory, "ROOT", d / "memory")
    monkeypatch.setattr(memory, "HISTORY_FILE", d / "history.jsonl")
    monkeypatch.setattr(memory, "_state", None)       # config.toml decides, unless a test sets it
    monkeypatch.setattr(memory, "_read", None)        # and nothing is kept from another test's config.toml
    return d
