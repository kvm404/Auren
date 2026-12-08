"""auren memory: the switch and a look at what is remembered.

  auren memory status     # on or off, how many files, the core's size
  auren memory on | off   # memory.enabled in config.toml: the daemon switches, after the answer in progress
                          # (Claude starts again); an open `auren chat` starts again before its next answer
  auren memory show       # core.md as it is
  auren memory path       # the memory folder
  auren memory import history | obsidian [vault]   # facts from past conversations or notes, previewed first
                          # (memory/imports.py)
"""

from __future__ import annotations

import sys

USAGE = "usage: auren memory on|off|status|show|path|import"
SWITCH_WAIT = 120       # seconds: the switch waits for the answer in progress


def main(args: list[str]) -> int:
    from .. import config, memory
    cmd = args[0] if args else "status"
    if cmd == "import":
        from .imports import main as import_main
        return import_main(args[1:])
    if len(args) > 1 or cmd not in ("on", "off", "status", "show", "path"):
        print(USAGE, file=sys.stderr)
        return 2
    if cmd == "path":
        print(memory.ROOT)
        return 0
    if cmd in ("on", "off"):
        return _switch(cmd)
    if cmd == "show":
        core = memory.ROOT / "core.md"
        if not core.is_file():
            print("core.md is empty (nothing saved yet)")
            return 0
        print(core.read_text(encoding="utf-8"), end="")
        return 0
    from .core import BUDGET, render, tokens
    st = memory.open_store()
    state = "on" if memory.enabled() else ("off (macOS: not available yet)" if config.MAC else "off")
    print(f"memory: {state}")
    print(f"folder: {memory.ROOT}")
    print(f"files: {st.count()}")
    print(f"core: about {tokens(render(st) or '')} of {BUDGET} tokens")
    return 0


def _switch(cmd: str) -> int:
    """The daemon does it, as one step (daemon.set_memory); without a daemon, here (memory.switch): for when
    it starts, and for an open `auren chat`, which follows it."""
    from .. import config, memory
    from ..ctl import send
    if config.MAC:
        print(memory.UNAVAILABLE, file=sys.stderr)
        return 1
    try:
        reply = send(f"memory {cmd}", timeout=SWITCH_WAIT)
    except TimeoutError:
        print(f"Auren is busy: memory turns {cmd} when the answer in progress ends", file=sys.stderr)
        return 0
    except OSError:
        reply = ""
    if reply and not reply.startswith("unknown command"):
        failed = reply.startswith(("I couldn't", "error"))
        print(reply, file=sys.stderr if failed else sys.stdout)
        return 1 if failed else 0
    from ..settings import CONFIG_FILE
    try:
        done = memory.switch(cmd == "on")
    except OSError as e:
        print(f"memory couldn't be switched: {memory.GEN.lstrip('.')} can't be written ({type(e).__name__})",
              file=sys.stderr)
        return 1
    if not done:
        print(f"{CONFIG_FILE} has a mistake in it: fix it first (auren config edit)", file=sys.stderr)
        return 1
    print(f"memory {cmd} (used when Auren starts)")
    return 0
