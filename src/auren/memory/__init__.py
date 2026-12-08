"""What Auren remembers about the user (decision 0004): Markdown files in MEMORY_DIR, a keyword index
over them and history.jsonl, and the core that goes with every request.

`enabled()` is the one switch. When it is false (memory.enabled = false, and always on macOS for now)
nothing here runs: the prompt, the messages and the tool list are what they were before memory, and the
memory folder is neither read nor written. Turning it back on picks up the same files.

The switch is the same for every process that runs a brain (the daemon, `auren chat`, `auren ask`): each
reads memory.enabled from config.toml (again only when the file changed). A request takes `state()` once,
when it begins: on or off, and the generation. Its brain, the core in its message and its memory tools all
go by that one reading. `switch()` changes it, and `wipe()` deletes what is remembered; both move
`generation()` on (memory.gen, next to the memory folder), holding the files' lock alone (store.writing).
A memory tool holds that lock and LOCK for the whole of its work, and does nothing if memory is off or the
generation isn't its request's: a tool call that was running when memory went off or was wiped (an
interrupted answer's, another process's), or that belongs to a request that began before, finds it so
when it gets the lock. A process whose brain was started with another state starts it again before it
answers (its prompt and tools are fixed when it starts): the daemon, and `auren chat` before each message.

If config.toml can't be read or says something other than true or false (a mistake in it, a file that
can't be opened), memory is off, and that is logged once. So is a memory.gen that can't be read: the
generation is then taken as changed (every brain starts again) and written anew.

Memory off makes no file: nothing in the memory folder, nor next to it (memory.lock, memory.gen), unless
some are there already. Only an explicit act does: turning it on, or a wipe the user confirmed.
"""

from __future__ import annotations

import contextlib
import logging
import os
import secrets
import tempfile
import threading
from pathlib import Path

from .. import config
from ..config import HISTORY, MEMORY_DIR

log = logging.getLogger("auren.memory")

ROOT: Path = MEMORY_DIR
HISTORY_FILE: Path = HISTORY

TOOLS = frozenset({"memory_search", "memory_secret", "memory_save", "memory_forget", "memory_pin",
                   "memory_remind"})    # memory_remind: proactive/scheduler.py
OFF = "memory is off: the user turned it off (they can say \"turn your memory on\"). Nothing was saved or looked up."
CHANGED = "error: memory was turned off or wiped while this ran: nothing was done. Don't retry."
UNAVAILABLE = "Memory isn't available on this computer yet."
GEN = ".gen"                        # memory.gen: the memory folder's name with this after it

LOCK = threading.RLock()
_state: bool | None = None          # set by set_enabled (tests): None, config.toml decides
_read: tuple[tuple, bool] | None = None   # config.toml as last read: (path, inode, times, size), memory.enabled
_warned: str | None = None          # the last problem logged (each is logged once)


def enabled() -> bool:
    """Is memory on? Linux only for now; on macOS the setting is ignored."""
    if config.MAC:
        return False
    if _state is not None:
        return _state
    return _configured()


def _warn(problem: str) -> None:
    global _warned
    if problem != _warned:
        _warned = problem
        log.warning("%s: memory is off until it's fixed", problem)


def _configured() -> bool:
    """memory.enabled in config.toml, read again only when the file changed (it is asked often). No file
    yet: on (the default). A file that can't be read, isn't TOML, or says anything but true or false: off."""
    global _read
    from .. import settings
    path = settings.CONFIG_FILE
    try:
        st = path.stat()
    except FileNotFoundError:
        return True                 # no config.toml yet: the default
    except OSError as e:
        _warn(f"{path} can't be read ({type(e).__name__})")
        return False
    key = (str(path), st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size)
    if _read is not None and _read[0] == key:
        return _read[1]
    import tomlkit
    try:
        doc = tomlkit.parse(path.read_text()).unwrap()
    except (OSError, UnicodeDecodeError, ValueError, tomlkit.exceptions.TOMLKitError) as e:
        _warn(f"{path} can't be read ({type(e).__name__})")
        doc = None
    on, problem = settings.memory_on(doc)
    if problem and doc is not None:
        _warn(f"{path}: {problem}")
    _read = (key, on)
    return on


def _gen_file() -> Path:
    from .store import beside
    return beside(ROOT, GEN)


def generation() -> int | None:
    """How many times memory was turned on or off or wiped (memory.gen; 0 before the first). None if
    memory.gen is there but can't be read: a generation no turn began with."""
    path = _gen_file()
    try:
        text = path.read_text().strip()
    except FileNotFoundError:
        return 0
    except (OSError, UnicodeDecodeError):
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _bump() -> int:
    """Move generation() on (the files' lock is held alone), and return it. One that couldn't be read is
    written anew with a number no process has seen."""
    path = _gen_file()
    now = generation()
    new = now + 1 if now is not None else secrets.randbits(48) + 1
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(f"{new}\n")
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    return new


def _anything() -> bool:
    """Is there any memory: a file in the memory folder, or memory.gen or memory.tombstones next to it?
    memory.lock alone isn't (a brain started with memory on makes it, before anything is saved)."""
    from .guard import TOMBSTONES
    from .store import beside
    return open_store().has_anything() or any(beside(ROOT, s).exists() for s in (GEN, TOMBSTONES))


def _none_after_off() -> bool:
    """memory.enabled was just saved as false: is there still no memory, with none on its way? A memory
    tool already let in (it found memory on) holds the files' lock: this waits for it, and looks again.
    No memory.lock: no tool is in, and one let in from now on finds memory off."""
    from .store import LOCKFILE, beside, writing
    if _anything():
        return False
    if not beside(ROOT, LOCKFILE).exists():
        return True
    with writing(ROOT):
        return not _anything()


def state() -> tuple[bool, int]:
    """What a brain started now would be given: memory on or off, and the generation (0 when off: it
    doesn't matter then). A request takes it once, when it begins: its brain, the core in its message and
    its memory tools all go by it. Off reads nothing and makes nothing."""
    if config.MAC or not enabled():
        return False, 0
    from .store import reading, writing
    with reading(ROOT):
        on, gen = enabled(), generation()
    if not on:
        return False, 0
    if gen is None:                 # unreadable: changed, for every process; written anew
        _warn(f"{_gen_file()} can't be read")
        try:
            with LOCK, writing(ROOT):
                gen = generation()
                if gen is None:
                    gen = _bump()
                if not enabled():
                    return False, 0
        except OSError as e:
            log.warning("memory.gen can't be written (%s): memory is off", type(e).__name__)
            return False, 0
    return True, gen


def switch(on: bool) -> bool:
    """Turn memory on or off for every process: the generation moved on, after any memory tool still
    running, then memory.enabled in config.toml (if it says otherwise). False if config.toml can't be
    saved (it says what it said; the generation has moved on, which only starts brains again). Turning it
    off when there is no memory at all (no fact, no memory.gen or memory.tombstones) changes config.toml
    alone, unless a first fact turns up meanwhile (_none_after_off)."""
    global _state
    from ..settings import save
    from .store import writing
    with LOCK:
        if not on and not _anything():
            if _configured() and not save({"memory.enabled": False}):
                return False
            if _none_after_off():
                if _state is not None:
                    _state = False
                return True
            # A first fact was saved meanwhile (another process): the generation moves on, as below.
        with writing(ROOT):
            _bump()
            if _configured() != on and not save({"memory.enabled": on}):
                return False
            if _state is not None:
                _state = on
            return True


def changed() -> tuple[bool, int]:
    """memory.enabled was changed in config.toml by hand (and the daemon told, `auren config set`): that is
    a switch too. The generation moves on, as switch() moves it, and the state is as it is now. Raises
    OSError if memory.gen can't be written."""
    from .store import writing
    with LOCK:
        if not enabled() and _none_after_off():
            return False, 0
        with writing(ROOT):
            gen = _bump()
            return (True, gen) if enabled() else (False, 0)


def set_enabled(on: bool | None) -> None:
    """The switch for this process alone (tests): None, config.toml decides again. The generation moves on."""
    global _state
    from .store import writing
    with LOCK, writing(ROOT):
        _state = None if on is None else bool(on)
        _bump()


def wipe() -> bool:
    """Delete what is remembered (Store.wipe), after any memory tool still running. True if there was any.
    Asked for and confirmed by the user, it may make memory.lock, memory.gen and memory.tombstones (the
    hashes of secrets written by hand) with memory off too. An import's progress (memory.imported) goes
    too, so importing again starts from the beginning."""
    from .imports import IMPORTED
    from .store import beside, writing
    with LOCK, writing(ROOT):
        _bump()
        with contextlib.suppress(FileNotFoundError):    # an import's progress: what it saved is gone
            beside(ROOT, IMPORTED).unlink()
        return open_store().wipe()


def has_anything() -> bool:
    """Is there anything to wipe (any file in the memory folder, the index too)?"""
    return open_store().has_anything()


def open_store():
    from .store import Store
    return Store(ROOT)


def open_index():
    from .index import Index
    return Index(open_store(), HISTORY_FILE)
