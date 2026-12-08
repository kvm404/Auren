"""Writes before_memory.json: the brain's system prompt, its per-request message and the tool list as
Auren built them before memory. test_memory_off.py checks that memory off gives the same bytes.

It was run against b9d51d6, the commit memory is built on, in a separate checkout:

    git worktree add /tmp/before-memory <commit>
    cd /tmp/before-memory && uv run python <this repo>/tests/fixtures/memory_off/generate.py \
        > <this repo>/tests/fixtures/memory_off/before_memory.json
    git worktree remove /tmp/before-memory

Run it again only when a change outside memory is meant to change these (and check the diff). Linux only:
the rules differ on macOS. Nothing of the user's is read: config, state and cache are temp folders.
"""

import inspect
import json
import os
import sys
import tempfile
from pathlib import Path

STATIC = "# Static context\n\nThe machine: a test box."
ACTIVE = [[], ["herdr"], ["browser"], ["herdr", "browser"], ["herdr", "browser", "screen"],
          ["herdr", "browser", "screen", "phone"]]
LEVELS = ["ask", "task", "free", "never"]
PENDING = ["", "- t0k3n1: Close the window \"Notes\"?"]


def build(prompt, tools) -> dict:
    """The snapshot, with the user's own instructions and a routine in a temp folder (put back after)."""
    parts = Path(tempfile.mkdtemp())
    (parts / "routines").mkdir()
    (parts / "instructions.md").write_text("Call me captain.\n")
    (parts / "routines/morning.md").write_text("# Morning\n\nOpen the calendar.\n")
    old = prompt.INSTRUCTIONS, prompt.ROUTINES_DIR
    prompt.INSTRUCTIONS, prompt.ROUTINES_DIR = parts / "instructions.md", parts / "routines"
    try:
        return _build(prompt, tools)
    finally:
        prompt.INSTRUCTIONS, prompt.ROUTINES_DIR = old


def _build(prompt, tools) -> dict:
    return {
        "system_prompt": {",".join(a): prompt.system_prompt(STATIC, set(a)) for a in ACTIVE},
        "user_message": {f"{level}|{bool(p)}": prompt.user_message("open the notes", "Time: 10:00", pending=p,
                                                                     level=level)
                         for level in LEVELS for p in PENDING},
        "tools": [[name, inspect.getdoc(t.fn) or "", str(inspect.signature(t.fn))] for name, t in tools.TOOLS.items()],
    }


if __name__ == "__main__":
    home = Path(tempfile.mkdtemp())
    for var in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR"):
        os.environ[var] = str(home / var.lower())
    os.environ["HOME"] = str(home)
    from auren import tools
    from auren.brain import prompt
    json.dump(build(prompt, tools), sys.stdout, indent=1, ensure_ascii=False)
    sys.stdout.write("\n")
