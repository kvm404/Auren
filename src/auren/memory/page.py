"""What the panel's Memory page shows and changes (the daemon's `memory ...` socket commands, docs/ipc.md):
the master switch and the toggles (status), the recent automatic saves (recent, delete), the core (core,
pin, unpin), and the folder (folder, open).

Every listing leaves out secrets and any fact that holds or speaks of one (index.secretive). With memory
off, only `status` and `folder` answer (from config.toml alone): the memory folder is neither read nor made,
and memory turned off while one waits for the files' lock gets nothing (it looks again once it holds it). A change holds
memory.LOCK and the files' lock alone, as a memory tool does, so it can't land after memory was turned off
or wiped by another process.
"""

from __future__ import annotations

import json
import shutil
import subprocess

from .. import config, memory
from . import age, core
from .index import secretive
from .store import Fact, Store, named, reading, writing

TOGGLES = ("memory.extract", "proactive.briefing", "proactive.interrupts", "proactive.heartbeat")
RECENT = 20


class Refused(ValueError):
    """The reply is an error the panel shows."""


def _on() -> Store:
    if config.MAC:
        raise Refused(memory.UNAVAILABLE)
    if not memory.enabled():
        raise Refused("memory is off")
    return memory.open_store()


def _row(f: Fact, **extra) -> dict:
    return {"id": f.id, "text": f.text, "file": f.file, "saved": f.fields.get("saved", ""),
            "used": f.fields.get("used", ""), "pinned": f.pinned, **extra}


def status(settings: dict) -> dict:
    """The switch, the toggles and where the folder is; how many facts, with memory on."""
    on = not config.MAC and memory.enabled()
    out = {"available": not config.MAC, "enabled": on, "folder": str(memory.ROOT),
           "toggles": {k: bool(settings.get(k)) for k in TOGGLES}}
    if on:
        store = memory.open_store()
        if store.root.is_dir():
            with reading(store.root):
                if not memory.enabled():
                    return {**out, "enabled": False}
                facts = store.facts()
                out.update(facts=len(facts), secrets=len(store.facts(["secrets.md"])),
                           auto=sum(1 for f in facts if "auto" in f.fields))
        else:
            out.update(facts=0, secrets=0, auto=0)
    return out


def recent(limit: int = RECENT) -> list[dict]:
    """The facts extraction saved or changed, newest first."""
    store = _on()
    if not store.root.is_dir():
        return []
    with reading(store.root):
        if not memory.enabled():
            raise Refused("memory is off")
        guard = store.guard()
        facts = [f for f in store.facts() if "auto" in f.fields and not secretive(f.text, named(f.file), guard=guard)]
    facts.sort(key=lambda f: (f.fields.get("auto", ""), f.fields.get("saved", "")), reverse=True)
    return [_row(f, auto=f.fields.get("auto", "")) for f in facts[:max(1, limit)]]


def core_facts() -> list[dict]:
    """core.md: each fact, pinned first, with whether it goes in the prompt now (`in_prompt`: false when it
    doesn't fit the budget, or `aged`: unused for 90 days)."""
    store = _on()
    if not store.root.is_dir():
        return []
    picked = core.picked(store) or []
    shown = {f.key for f in picked}
    with reading(store.root):
        if not memory.enabled():
            raise Refused("memory is off")
        guard = store.guard()
        facts = [f for f in store.facts(["core.md"]) if not secretive(f.text, guard=guard)]
    facts.sort(key=lambda f: not f.pinned)
    return [_row(f, in_prompt=f.key in shown, aged=age.stale(f)) for f in facts]


def _change(fid: str, how) -> str:
    store = _on()
    fid = fid.strip().lower()
    if not fid:
        raise Refused("which one? give its id")
    with memory.LOCK, writing(store.root):
        if not memory.enabled():
            raise Refused("memory is off")
        hits = [f for f in store.facts() if f.id == fid]
        if not hits:
            raise Refused(f"no saved fact has the id {fid}")
        if len(hits) > 1:
            raise Refused(f"more than one fact has the id {fid} (copied by hand): change it in the file")
        return how(store, hits[0])


def pin(fid: str, on: bool = True) -> str:
    def how(store: Store, f: Fact) -> str:
        got = store.pin(f, on)
        return f"{'pinned' if on else 'unpinned'} {got.id}"
    return _change(fid, how)


def delete(fid: str) -> str:
    """Forget one fact (a recent automatic save's delete button)."""
    def how(store: Store, f: Fact) -> str:
        store.remove(f)
        return f"deleted {f.id}"
    return _change(fid, how)


def open_folder() -> str:
    """Open the memory folder in the file manager, with memory on; nothing is made if it isn't there yet."""
    _on()
    if not memory.ROOT.is_dir():
        raise Refused("nothing is saved yet: the memory folder isn't there")
    opener = shutil.which("xdg-open")
    if opener is None:
        raise Refused(f"no xdg-open: the folder is {memory.ROOT}")
    subprocess.Popen([opener, str(memory.ROOT)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return f"opened {memory.ROOT}"


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False)
