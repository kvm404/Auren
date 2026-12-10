"""Memory off (memory.enabled = false, and always on macOS) is Auren as it was before memory: the same system
prompt and per-request message byte for byte, the same tools in the same order with the same docs, and nothing
read or written in the memory folder.

The expected text is a snapshot taken from the code before memory (fixtures/memory_off/before_memory.json,
written by generate.py next to it), not built from today's code: a change to the old rules, a tool's place or
its docs while memory is off fails here."""

import asyncio
import json
import sys
from pathlib import Path

import pytest

from auren import config, daemon, memory, proactive, server, settings, tools
from auren.brain import prompt
from auren.memory import store as store_module
from auren.tools import Runtime

sys.path.insert(0, str(Path(__file__).parent / "fixtures/memory_off"))
import generate  # noqa: E402

BEFORE = json.loads((Path(__file__).parent / "fixtures/memory_off/before_memory.json").read_text())
linux = pytest.mark.skipif(sys.platform == "darwin", reason="the snapshot is of the Linux rules")


def off():
    settings.CONFIG_FILE.write_text("[memory]\nenabled = false\n")
    assert not memory.enabled()


def saved_facts():
    st = memory.open_store()
    st.save("Name is Sam", "core", pinned=True)
    st.save("Uses Zen for work", "prefs")
    st.save("hunter22", "secrets", "router")


def now() -> dict:
    return generate.build(prompt, tools)


@linux
def test_the_prompt_and_message_are_what_they_were_before_memory():
    saved_facts()                                  # even with things saved: off means none of it is used
    off()
    got = now()
    assert got["system_prompt"] == BEFORE["system_prompt"]
    assert got["user_message"] == BEFORE["user_message"]
    for text in [*got["system_prompt"].values(), *got["user_message"].values()]:
        for word in ("Memory", "memory_", "<memory>", "Sam", "Zen", "hunter22"):
            assert word not in text


@linux
def test_switched_off_in_this_process_is_the_same_too():
    saved_facts()
    assert "<memory>" in now()["user_message"]["ask|False"]
    memory.set_enabled(False)                      # what the daemon does (config.toml still says on)
    got = now()
    assert got["system_prompt"] == BEFORE["system_prompt"] and got["user_message"] == BEFORE["user_message"]


@linux
def test_on_adds_only_the_memory_rules_and_the_memory_block():
    saved_facts()
    got = now()
    for key, before in BEFORE["system_prompt"].items():
        assert got["system_prompt"][key].replace(prompt.MEMORY + "\n\n", "", 1) == before
        assert "Sam" not in got["system_prompt"][key]          # the core isn't in the system prompt
    block = prompt.memory_block()
    assert block == "\n\n<memory>\n- Name is Sam\n</memory>"   # prefs and secrets aren't in it
    for key, before in BEFORE["user_message"].items():
        assert got["user_message"][key] == before.replace("</snapshot>", "</snapshot>" + block, 1)


@linux
def test_the_tools_are_the_ones_before_memory_in_the_same_order_with_the_same_docs(tmp_path, monkeypatch):
    got = now()["tools"]
    assert [t for t in got if t[0] not in memory.TOOLS] == BEFORE["tools"]
    names = [t[0] for t in got]
    first = min(names.index(n) for n in memory.TOOLS)
    assert set(names[first:]) == memory.TOOLS     # registered last: the others keep their places
    monkeypatch.setattr(server, "SOCKET", str(tmp_path / "no-daemon.sock"))   # never the running daemon's
    rt = Runtime(tmp_path / "tools.sock")
    with_memory = rt.offered()
    assert memory.TOOLS <= set(with_memory)
    off()
    assert rt.offered() == [n for n in with_memory if n not in memory.TOOLS]
    assert server.offered() == [n for n in tools.TOOLS if n not in memory.TOOLS]   # no daemon: its own list


@linux
def test_macos_is_off_whatever_the_setting(monkeypatch):
    saved_facts()
    monkeypatch.setattr(config, "MAC", True)
    memory.set_enabled(True)
    assert not memory.enabled()
    got = now()
    assert got["system_prompt"] == BEFORE["system_prompt"] and got["user_message"] == BEFORE["user_message"]
    assert not any(n in memory.TOOLS for n in Runtime(config.TOOLS_SOCKET).offered())


@pytest.mark.parametrize("name,args", [
    ("memory_search", {"words": "sister"}), ("memory_secret", {"name": "router"}),
    ("memory_save", {"text": "Likes tea"}), ("memory_forget", {"what": "tea"}), ("memory_pin", {"what": "tea"}),
    ("memory_remind", {"text": "Call Sam", "when": "2099-01-01T10:00"}),
])
def test_a_memory_tool_called_anyway_does_nothing(tmp_path, name, args):
    off()
    out = Runtime(tmp_path / "tools.sock").call("daemon", name, args)
    assert out == [memory.OFF]
    assert not memory.ROOT.exists()


def test_nothing_is_created_and_no_index_is_built(tmp_path, monkeypatch):
    off()
    writes = []
    monkeypatch.setattr(store_module.Store, "write", lambda self, page: writes.append(page))
    now()
    rt = Runtime(tmp_path / "tools.sock")
    rt.offered()
    for name in memory.TOOLS:
        rt.call("daemon", name, {"words": "x"} if name == "memory_search" else
                {"name": "x"} if name == "memory_secret" else {"text": "x"} if name == "memory_save" else
                {"text": "x", "when": "2099-01-01T10:00"} if name == "memory_remind" else {"what": "x"})
    assert not writes and not memory.ROOT.exists()


def test_with_memory_on_and_nothing_saved_no_folder_is_made_either():
    assert memory.enabled()
    assert "<memory>\n- Nothing saved yet.\n</memory>" in prompt.user_message("hi", "Time: 10:00")
    assert not memory.ROOT.exists()                # reading the core doesn't create the folder


@pytest.mark.parametrize("mac", [False, True])
def test_no_proactive_loop_runs_and_its_record_is_never_made(tmp_path, monkeypatch, mac):
    """Off (or a Mac): the daemon starts no proactive task, whatever [proactive] says, and nothing of it
    is read or written."""
    saved_facts()
    if mac:
        monkeypatch.setattr(config, "MAC", True)
        memory.set_enabled(True)
    else:
        off()
    with settings.CONFIG_FILE.open("a") as f:
        f.write("[proactive]\nbriefing = true\ninterrupts = true\nheartbeat = true\n")
    assert not memory.enabled() and not proactive.wanted(settings.load())
    assert not proactive.heartbeat_on(settings.load())
    made = []
    monkeypatch.setattr(daemon.Daemon, "_new_proactive", lambda self: made.append(1))

    async def go():
        d = daemon.Daemon.__new__(daemon.Daemon)
        d.settings = settings.load()
        d._serving = True                          # as serve() leaves it
        d._sync_proactive()
        return d, [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    d, tasks = asyncio.run(go())
    assert not made and d._proactive_task is None and d._proactive is None and tasks == []
    from auren.proactive import state as record
    assert record.load()[0] == record.fresh()
    assert not record.save(record.fresh(), memory.generation())
    assert not record.path().exists()


def test_the_imports_refuse_and_create_nothing(tmp_path, capsys):
    from auren.memory import cli as memory_cli
    memory.HISTORY_FILE.write_text('{"at": 1, "transcript": "remember that I like tea", "reply": "Okay."}\n')
    (tmp_path / "vault").mkdir()
    (tmp_path / "vault/note.md").write_text("- Likes tea #home\n")
    off()
    for args in (["history"], ["history", "--preview"], ["obsidian", str(tmp_path / "vault"), "--tag", "home"]):
        assert memory_cli.main(["import", *args]) == 1
    assert "Memory is off" in capsys.readouterr().err
    assert not [p.name for p in memory.ROOT.parent.iterdir() if p.name.startswith(memory.ROOT.name)]
