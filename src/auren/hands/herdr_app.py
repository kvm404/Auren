"""The Herdr app as a place for coding agents and commands (hands/herdr.py decides which jobs go here).

The app is two programs (see `herdr-app --skill` and `hc --skill`):
- herdr-core (`hc`) runs every terminal and agent, and keeps them running with the window closed. Listing,
  reading, sending, keys, waiting and ending them all go through hc.
- the window (`herdr-app`) arranges them in spaces and tabs. Only what it shows needs it: Auren's own
  space and its tabs (named after jobs), and switching the view to a terminal.

Layout rules, as with the herdr CLI:
- Auren keeps a space of its own, named "Auren", made on demand in the background (focus false). Its id
  is remembered (~/.local/state/auren/herdr-app.json), so a project folder that happens to be called
  auren isn't taken for it. If the user closes it, the next job makes a new one.
- Every job gets its own tab there. With the window closed, a command runs in a terminal the window
  doesn't show (as the app says background workers should); an agent opens the window first, since the
  user watches it.
- hc starts its core when it isn't running, so `running()` looks for the core instead of asking hc:
  reading never starts anything.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

from ..config import STATE_DIR
from . import desktop
from .herdr import KINDS, Agent, HerdrError

SPACE_NAME = "Auren"
SPACE_FILE = STATE_DIR / "herdr-app.json"

# hc's names for programs -> Auren's agent kinds (the others are the same).
PROGRAMS = {"claude-code": "claude", "antigravity": "agy", "cursor-agent": "cursor"}
SHELLS = {"bash", "zsh", "fish", "sh", "dash", "ksh", "nu", "tcsh", "csh", "elvish", "xonsh"}

# hc treats a caller inside one of its terminals as that terminal: its runs become children that end with
# it, and its sends are tagged as coming from it. Auren is never one of those, even when started from one.
_CALLER_VARS = ("HC_TERMINAL_ID", "HC_SCOPE")


def installed() -> bool:
    from shutil import which
    return bool(which("hc") and which("herdr-app"))


def _socket() -> Path | None:
    """herdr-core's socket: HC_SOCKET, else on Linux the session's (HC_SESSION picks a core other than the
    default one)."""
    if os.environ.get("HC_SOCKET"):
        return Path(os.environ["HC_SOCKET"])
    run = os.environ.get("XDG_RUNTIME_DIR")
    if sys.platform == "darwin" or not run:
        return None
    return Path(run) / "herdr-core" / f"{os.environ.get('HC_SESSION') or 'default'}.sock"


def running() -> bool:
    """herdr-core is up. Asked without hc, which would start it."""
    path = _socket()
    if path is None:                  # macOS: a core of this user's
        return subprocess.run(["pgrep", "-u", str(os.getuid()), "-f", "herdr-core serve"],
                              capture_output=True).returncode == 0
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        try:
            s.connect(str(path))
        except OSError:
            return False
    return True


def hc(*args: str, timeout: float = 30, text: bool = False):
    """Run an hc command. JSON commands return their parsed output; text=True returns stdout (read)."""
    env = {k: v for k, v in os.environ.items() if k not in _CALLER_VARS}
    try:
        p = subprocess.run(["hc", *args], capture_output=True, text=True, timeout=timeout, env=env)
    except FileNotFoundError:
        raise HerdrError("not_installed", "the Herdr app isn't installed (hc is missing)") from None
    except subprocess.TimeoutExpired:
        raise HerdrError("timeout", f"hc {args[0]} took longer than {timeout:.0f}s") from None
    if p.returncode == 0 and text:
        return p.stdout
    try:
        data = json.loads(p.stdout if p.stdout.strip() else p.stderr)
    except json.JSONDecodeError:
        data = None
    if p.returncode != 0 or (isinstance(data, dict) and "error" in data):
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            raise HerdrError(err.get("kind") or "error", err.get("message") or "hc failed")
        raise HerdrError("error", (p.stderr or p.stdout).strip()[:300] or f"hc {args[0]} failed")
    return data if data is not None else {}


def window(*args: str, timeout: float = 15) -> dict:
    """Run a herdr-app command (ls, status, do …): these need the window."""
    try:
        p = subprocess.run(["herdr-app", *args], capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise HerdrError("not_installed", "the Herdr app isn't installed") from None
    except subprocess.TimeoutExpired:
        raise HerdrError("timeout", f"herdr-app {args[0]} took longer than {timeout:.0f}s") from None
    try:
        data = json.loads(p.stdout) if p.stdout.strip() else {}
    except json.JSONDecodeError:
        data = {}
    if p.returncode != 0:
        msg = data.get("error") if isinstance(data, dict) else None
        msg = msg or (p.stderr or p.stdout).strip()
        raise HerdrError("no_window" if "no Herdr window" in msg else "error", str(msg)[:300])
    return data


def do(command: str, **args) -> dict:
    return window("do", command, json.dumps(args))


def window_open() -> bool:
    try:
        window("status", timeout=5)
        return True
    except HerdrError:
        return False


def open_window(timeout: float = 10) -> bool:
    """Open the app's window if it isn't open, and wait until it answers."""
    if window_open():
        return True
    desktop.open_herdr_app()
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        time.sleep(0.3)
        if window_open():
            return True
    return False


# --- live state -------------------------------------------------------------------------------------

def _where(t: dict) -> tuple[str, str]:
    """(space, tab) from the `where` label the app puts on the terminals it shows."""
    space, _, tab = (t.get("labels", {}).get("where") or t.get("where") or "").rpartition(" / ")
    return space, tab


def terminals() -> list[dict]:
    """Live terminals, [] when herdr-core isn't running."""
    if not running():
        return []
    return hc("ls", "--json")["terminals"]


def agents() -> list[Agent]:
    """Terminals running a coding agent: ones that report a status, or run a program Auren knows."""
    out = []
    for t in terminals():
        kind = PROGRAMS.get(t.get("agent") or "", t.get("agent") or "")
        if "status" not in t and kind not in KINDS.values():
            continue
        space, tab = _where(t)
        out.append(Agent(name=t.get("name"), kind=kind, status=t.get("status") or "unknown", pane_id=t["address"],
                         cwd=t.get("cwd", ""), workspace=space or "none (a background terminal)", tab=tab or "none",
                         backend="app"))
    return out


def layout() -> list[dict]:
    """What the window shows, for the snapshot: spaces > tabs > terminals (background ones left out)."""
    spaces: dict[str, dict[str, list]] = {}
    for t in terminals():
        space, tab = _where(t)
        if not space:
            continue
        kind = PROGRAMS.get(t.get("agent") or "", t.get("agent") or "")
        agent = "status" in t or kind in KINDS.values()
        spaces.setdefault(space, {}).setdefault(tab, []).append({
            "pane_id": t["address"], "cwd": t.get("cwd"), "agent": kind if agent else None,
            "status": t.get("status") if agent else None})
    return [{"label": s, "tabs": [{"label": tab, "panes": panes} for tab, panes in tabs.items()]}
            for s, tabs in spaces.items()]


def live() -> set[str] | None:
    """Addresses of live terminals; None when that can't be known (herdr-core is down: its kept terminals
    come back when it starts again)."""
    if not running():
        return None
    try:
        return {t["address"] for t in hc("ls", "--json")["terminals"]}
    except HerdrError:
        return None


def screen(address: str, lines: int = 120) -> str:
    return hc("read", address, "--lines", str(lines), text=True)


def keys(address: str, *names: str) -> None:
    hc("keys", address, *names, "--json")


def get(address: str, timeout: float = 30) -> dict:
    return hc("get", address, "--json", timeout=timeout)


def _state(t: dict) -> str | None:
    """A terminal's agent status (idle, working, blocked, done, error), or None if it reports none."""
    return (t.get("status") or {}).get("state")


def prompt(address: str, text: str, wait: bool, timeout_s: int) -> str:
    """Send a prompt (hc waits for the user's unfinished draft first). Returns the agent's status: after the
    turn with wait, else "submitted"."""
    args = ["send", "--json"] + (["--wait", "--timeout", str(timeout_s)] if wait else []) + ["--", address, text]
    r = hc(*args, timeout=timeout_s + 90)          # hc may hold a send up to 60 s for the user's draft
    if not wait:
        return "submitted"
    if r.get("started") is False:
        raise HerdrError("agent_prompt_stalled", "the agent didn't start on the prompt")
    w = r.get("wait") or {}
    if w.get("reason") == "timeout":
        raise HerdrError("timeout", f"the agent was still working after {timeout_s}s")
    return w.get("status") or r.get("status") or "submitted"


def wait_ready(address: str, timeout: float = 30) -> str | None:
    """Wait until a new agent is up: it reports a status, or asks whether to trust its folder (on screen;
    not every agent reports that as blocked). Its status then, or None if neither happened in time (some
    agents report none). An agent that exits is an error, with its last lines."""
    from .herdr import _TRUST_PROMPT
    end, started = time.monotonic() + timeout, False
    while time.monotonic() < end:
        t = get(address)
        if t.get("state") != "live" or (started and _in_shell(t)):    # the tab's shell runs it, and stays when it ends
            tail = "\n".join(screen(address, 20).strip().splitlines()[-6:])
            raise HerdrError("agent_exited", f"the agent exited as it started: {tail}")
        started = started or _in_agent(t)
        if _state(t):
            return _state(t)
        if _TRUST_PROMPT.search(screen(address, 0)):
            return "blocked"
        time.sleep(0.5)
    return None


def _in_shell(t: dict) -> bool:
    """The tab's own shell is in front: the agent hasn't started yet, or has ended."""
    return (t.get("foreground") or {}).get("name") in SHELLS


def _in_agent(t: dict) -> bool:
    """Something other than the shell is in front (not known: no)."""
    name = (t.get("foreground") or {}).get("name")
    return bool(name) and name not in SHELLS


def wait_turn(address: str, timeout_s: int, started: bool = False) -> str:
    """Wait for an agent to finish the task it was started with: its status then, "blocked" if it stops to
    ask, "exited", or "timeout". Its first turn ends when its turn count leaves 0. started: it was seen
    running already (until it is, its shell in front means it's still starting, not that it ended)."""
    end = time.monotonic() + timeout_s
    while (left := end - time.monotonic()) > 0:
        t = get(address)
        state = _state(t)
        if t.get("state") != "live" or (started and _in_shell(t)):
            return "exited"
        started = started or _in_agent(t) or state is not None
        if state == "blocked" or (state in ("idle", "done", "error") and t.get("turn", 0) > 0):
            return state
        if state == "working":
            hc("wait", address, "--timeout", str(max(1, min(int(left), 30))), "--json", timeout=left + 30)
        else:
            time.sleep(0.5)           # starting up, or just past the trust question
    return "timeout"


def wait_output(address: str, text: str, timeout_s: int) -> None:
    """Wait until the terminal prints `text`. hc only matches output printed after a wait starts, so the
    caller reads the screen before and after; short waits close the gap between that read and the wait."""
    end = time.monotonic() + timeout_s
    while (left := end - time.monotonic()) > 0:
        r = hc("wait", address, "--output", text, "--timeout", str(max(1, min(int(left), 5))), "--json",
               timeout=left + 30)
        if r.get("reason") != "timeout" or text in screen(address, 200):
            return


def owned(address: str, job: str) -> bool:
    """The terminal is the one Auren made for `job` (its auren.job label), not one that got its address later.
    A terminal that's gone isn't; any other failure is raised, so the job is kept to close later."""
    try:
        return get(address, timeout=5).get("labels", {}).get("auren.job") == job
    except HerdrError as e:
        if e.code == "not_found":
            return False
        raise


def end(address: str, job: str) -> None:
    """End a job's terminal (its tab closes with it) and forget it. One that isn't the job's is left alone."""
    if not owned(address, job):
        return
    for args in (("kill", address, "--json"), ("rm", address, "--json")):
        try:
            hc(*args)
        except HerdrError as e:
            if e.code == "not_found":
                return
            if args[0] == "kill":
                raise


# --- Auren's space and tabs ---------------------------------------------------------------------------

def _known_space() -> str:
    try:
        return json.loads(SPACE_FILE.read_text()).get("space", "")
    except (OSError, json.JSONDecodeError):
        return ""


def _remember_space(space: str) -> None:
    SPACE_FILE.parent.mkdir(parents=True, exist_ok=True)
    SPACE_FILE.write_text(json.dumps({"space": space}))


def _cwd(address: str) -> str:
    """The folder a terminal is in now (its shell's or program's), not the one it started in. "" if it's gone;
    other failures are raised: guessing could start the agent in the wrong project."""
    try:
        t = get(address, timeout=5)
    except HerdrError as e:
        if e.code == "not_found":
            return ""
        raise
    return (t.get("foreground") or {}).get("cwd") or t.get("cwd") or ""


def find_space(name: str, show_window: bool = True) -> dict:
    """The user's space called `name` (case ignored), on this machine: its id, name and folder. The window
    opens for it, as it does for a new agent (unless not show_window: then a closed window is an error)."""
    if not window_open() and not (show_window and open_window()):
        raise HerdrError("no_window", "the Herdr app's window is closed" if not show_window
                                      else "the Herdr app's window wouldn't open")
    spaces = [s for s in window("ls").get("spaces", []) if not s.get("machine")]
    for s in spaces:
        if (s.get("name") or "").lower() == name.strip().lower():
            # Its own folder is only where it was made: its terminals' folder is the project it's for (on a
            # tie, the shorter one: the project, not a folder inside it)
            used = [c for tab in s.get("tabs", []) for t in tab.get("terminals", []) if (c := _cwd(t["terminal"]))]
            return s | {"folder": max(used, key=lambda c: (used.count(c), -len(c))) if used else s.get("folder", "")}
    raise HerdrError("space_not_found", f"no space called {name!r}; spaces: "
                                        + ", ".join(s.get("name") or "?" for s in spaces))


def new_tab(label: str, cwd: str, argv: list[str] | None = None, show_window: bool = False,
            space: str = "") -> tuple[str, str]:
    """A tab named `label` in Auren's space (or the user's space with that id), running argv (else a shell) in
    cwd: (tab id, terminal address). With the window closed: show_window opens it; else the shell runs in
    the background ("" for the tab)."""
    if window_open() or (show_window and open_window()):
        known = space or _known_space()
        spaces = {s["id"] for s in window("ls").get("spaces", []) if not s.get("machine")}
        args = {"folder": cwd, "focus": False, **({"argv": argv} if argv else {})}
        if space and space not in spaces:
            raise HerdrError("space_not_found", f"the space {space} isn't open any more")
        if known in spaces:
            r = do("tab.new", space=known, name=label, **args)
        else:
            r = do("space.new", name=SPACE_NAME, tab=label, machine="", **args)
            _remember_space(r["space"])
        hc("label", r["terminal"], f"auren.job={label}", "--json")
        return r["tab"], r["terminal"]
    if show_window:
        raise HerdrError("no_window", "the Herdr app's window wouldn't open")
    r = hc("run", "--bg", "--json", "--no-parent", "--cwd", cwd, "--label", f"auren.job={label}",
           *(["--", *argv] if argv else []))
    return "", r["address"]


def show(address: str) -> str:
    """Show a terminal in the app's window and bring the window up (opening it if needed). Returns what the
    user now sees. A background terminal (no tab) can't be shown."""
    opened = not window_open()
    if opened and not open_window():
        return "not shown: the Herdr app's window wouldn't open; it runs in the background"
    do("agent.focus", terminal=address)
    if not desktop.show_herdr_app():
        return "not shown: the Herdr app's window couldn't be found; it runs in the background"
    return "opened the Herdr app on it" if opened else "the Herdr app is showing it"
