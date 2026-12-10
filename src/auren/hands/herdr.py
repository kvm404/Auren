"""herdr tools: find, read, prompt and start coding agents; run commands in panes.

Layout rules (see docs/hands.md):
- auren keeps its own herdr workspace, labelled "auren", created on demand in
  the background (--no-focus). If the user closes it, the next job recreates it.
- Every job auren starts gets its own tab there, named after the job; an agent
  in it gets the same name.
- The user's own workspaces are never changed. Their agents are found live
  (by name, kind, project folder or workspace/tab label) and only prompted or
  read.
- auren only closes tabs it created, tracked in ~/.local/state/auren/herdr-jobs.json.
- An agent waiting at an approval question is reported, never answered
  automatically.
- Giving an agent a task (start_agent, prompt_agent with show=True) switches
  herdr's view to it and brings herdr's window up, so the user sees it work.
- No herdr server (Omarchy 4.6 doesn't start one at login) means no agents.
  Starting a job starts one, headless.

The Herdr app (hands/herdr_app.py) is the other place agents run, with the same rules. Agents are found
in both; new jobs go where herdr.use in config.toml says (auto: the app when its core runs, see
backend()). A job remembers which one it's in.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..config import STATE_DIR
from . import desktop

WORKSPACE_LABEL = "auren"
STATE = STATE_DIR / "herdr-jobs.json"

# Spoken names -> herdr agent kinds (`herdr agent start --kind`).
KINDS = {
    "claude": "claude", "claude code": "claude", "cloud code": "claude", "claude-code": "claude",
    "codex": "codex", "opencode": "opencode", "open code": "opencode",
    "antigravity": "agy", "agy": "agy", "gemini": "gemini", "grok": "grok", "muse": "muse",
    "cursor": "cursor", "copilot": "copilot", "kimi": "kimi", "pi": "pi", "amp": "amp", "qwen": "qwen",
}

# Footer lines agent TUIs draw under the reply (Codex, Claude Code, OpenCode).
_FOOTER = re.compile(
    r"^\s*(›\s|[>❯]\s*$|─|━|╭|╰|│\s*$|\?\s+for shortcuts|←|⚠\s+\d+h limit|Worked for |✻ \S+ for \d|"
    r".*\b(Context \d+% used|esc to interrupt|for shortcuts|bypass permissions|accept edits)\b|"
    r"\s{40,}\S)")                     # a hint drawn on the right (Claude Code's effort, Codex's limits)
# Claude Code's input box: a rule above it, its prompt, a rule, then the user's own status line. The reply
# ends there.
_INPUT_BOX = re.compile(r"^\s*─{8,}\s*$")


class HerdrError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code, self.message = code, message


def herdr(*args: str, timeout: float = 30, raw: bool = False):
    """Run a herdr CLI command; return parsed JSON `result` (or raw text)."""
    try:
        p = subprocess.run(["herdr", *args], capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise HerdrError("not_installed", "herdr is not installed") from None
    except subprocess.TimeoutExpired:
        raise HerdrError("timeout", f"herdr {' '.join(args[:2])} took longer than {timeout:.0f}s") from None
    if p.returncode != 0:
        try:
            err = json.loads(p.stderr).get("error", {})
            raise HerdrError(err.get("code", "error"), err.get("message", p.stderr.strip()))
        except (json.JSONDecodeError, AttributeError):
            msg = (p.stderr or p.stdout).strip()
            if "connect" in msg.lower() or "socket" in msg.lower():
                raise HerdrError("not_running", "herdr isn't running (start it with: omarchy launch terminal herdr)") from None
            raise HerdrError("error", msg[:300]) from None
    if raw:
        return p.stdout
    if not p.stdout.strip():          # some commands (pane run) print nothing on success
        return {}
    return json.loads(p.stdout).get("result", {})


# --- live state -------------------------------------------------------------------

@dataclass
class Agent:
    name: str | None
    kind: str
    status: str
    pane_id: str
    cwd: str
    workspace: str
    tab: str
    focused: bool = False
    backend: str = "cli"             # "cli": herdr's own server; "app": the Herdr app (pane_id is hc's address)

    def describe(self) -> str:
        where = self.cwd.replace(str(Path.home()), "~", 1)
        label = f"`{self.name}`" if self.name else self.pane_id
        place = "Herdr app space" if self.backend == "app" else "workspace"
        return f"{label} ({self.kind}, {self.status}) in {where} [{place} “{self.workspace}”, tab “{self.tab}”]"


def _app():
    """hands/herdr_app, imported late: it imports this module."""
    from . import herdr_app
    return herdr_app


def installed_backends() -> list[str]:
    """Which of the herdr CLI ("cli") and the Herdr app ("app") are on this machine."""
    return [b for b, here in (("app", _app().installed()), ("cli", bool(shutil.which("herdr")))) if here]


def _cli_running() -> bool:
    try:
        return bool(json.loads(herdr("status", "server", "--json", raw=True, timeout=5)).get("running"))
    except (HerdrError, json.JSONDecodeError):
        return False


def backend() -> str:
    """Where new jobs go: herdr.use (app or cli) if that one is installed; with auto, the one that runs (the
    app first), else the one installed (the app first)."""
    from ..settings import current as settings
    have = installed_backends()
    want = str(settings()["herdr"])
    if want in have or len(have) < 2:
        return want if want in have else (have[0] if have else "cli")
    if _app().running():
        return "app"
    return "cli" if _cli_running() else "app"


def agents() -> list[Agent]:
    """Agents in herdr and in the Herdr app, whichever is running; their names are Auren's job names when
    Auren started them (hc has no names for tabs the window made)."""
    live = _cli_agents()
    if _app().installed():
        live += _app().agents()
    kept, unsure = _checked_jobs()
    named = {(j.backend, j.pane_id): j.name for j in kept if j.name not in unsure}
    for a in live:
        a.name = a.name or named.get((a.backend, a.pane_id))
    return live


def _cli_agents() -> list[Agent]:
    try:
        listed = herdr("workspace", "list")["workspaces"]
    except HerdrError as e:
        if e.code in ("server_not_running", "not_installed"):
            return []
        raise
    ws = {w["workspace_id"]: w.get("label") or w["workspace_id"] for w in listed}
    tabs = {t["tab_id"]: t.get("label") or t["tab_id"] for t in herdr("tab", "list")["tabs"]}
    return [Agent(name=a.get("name"), kind=a["agent"], status=a.get("agent_status", "unknown"),
                  pane_id=a["pane_id"], cwd=a.get("foreground_cwd") or a.get("cwd", ""),
                  workspace=ws.get(a["workspace_id"], a["workspace_id"]), tab=tabs.get(a["tab_id"], a["tab_id"]),
                  focused=a.get("focused", False))
            for a in herdr("agent", "list")["agents"]]


def resolve(target: str, hint: str = "", live: list[Agent] | None = None) -> Agent:
    """Find one agent from what the user said: a name, pane id, kind ("codex",
    "claude code") and/or a hint (project folder, workspace or tab label)."""
    live = agents() if live is None else live
    t = target.strip().lower()
    exact = [a for a in live if t and (t == (a.name or "") or t == a.pane_id.lower())]
    if len(exact) == 1:
        return exact[0]
    kind = KINDS.get(t, t if t in KINDS.values() else None)
    pool = exact or [a for a in live if kind is None or a.kind == kind]       # the same name in herdr and the app
    if hint:
        h = hint.strip().lower()
        named = [a for a in pool if a.name and a.name == h]           # the job's own name decides
        narrowed = named or [a for a in pool if h in a.cwd.lower() or h in a.workspace.lower() or h in a.tab.lower()
                    or h in (a.name or "")]
        pool = narrowed or pool
    if len(pool) == 1:
        return pool[0]
    if not pool:
        running = "; ".join(a.describe() for a in live) or "none"
        raise HerdrError("agent_not_found", f"no {target or 'matching'} agent is running. Running agents: {running}")
    raise HerdrError("ambiguous", "which one? " + "; ".join(a.describe() for a in pool))


def screen(pane_or_agent: str, lines: int = 120) -> str:
    return herdr("agent" if not re.fullmatch(r"w\w+:p\w+", pane_or_agent) else "pane", "read", pane_or_agent,
                 "--source", "recent-unwrapped", "--lines", str(lines), raw=True)


def _read(pane: str, lines: int, backend: str) -> str:
    return _app().screen(pane, lines) if backend == "app" else screen(pane, lines)


def reply_after(text: str, prompt: str) -> str:
    """The agent's answer to `prompt`: what follows the last echo of the prompt,
    without the TUI footer. Falls back to the screen's tail."""
    lines = text.splitlines()
    key = " ".join(prompt.split())[:40]
    start = 0
    for i in range(len(lines) - 1, -1, -1):
        if key and key in " ".join(lines[i].split()):
            start = i + 1
            break
    else:
        lines = lines[-40:]
    rest = lines[start:]
    rest = rest[:next((i for i, l in enumerate(rest) if _INPUT_BOX.match(l)), len(rest))]
    body = [l for l in rest if not _FOOTER.match(l)]
    while body and not body[-1].strip():
        body.pop()
    while body and not body[0].strip():
        body.pop(0)
    return "\n".join(l.rstrip() for l in body).strip()


# --- jobs auren owns ---------------------------------------------------------------

@dataclass
class Job:
    name: str
    tab_id: str
    pane_id: str
    cwd: str
    kind: str | None = None          # agent kind, or None for a plain command
    task: str = ""                   # the last task Auren gave it (a follow-up replaces the first)
    started: float = field(default_factory=time.time)
    backend: str = "cli"             # where it runs (Agent.backend); tab_id is "" for an app job in the background
    asked: float = 0.0               # when Auren last gave it work, whose finish is told once
                                     # (proactive/events.py); what the user types to it themselves leaves it


def _load_jobs() -> dict[str, Job]:
    if not STATE.exists():
        return {}
    return {k: Job(**v) for k, v in json.loads(STATE.read_text()).items()}


def _save_jobs(jobs: dict[str, Job]) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps({k: asdict(v) for k, v in jobs.items()}, indent=1))


def jobs() -> list[Job]:
    """auren's jobs whose tab (in the app: terminal) still exists; closed ones are forgotten. Where that
    can't be known (the server is down), jobs are kept."""
    return _checked_jobs()[0]


def _checked_jobs() -> tuple[list[Job], set[str]]:
    """jobs(), and the names of those whose terminal couldn't be checked as theirs (kept, but not to be
    given to a terminal)."""
    all_jobs = _load_jobs()
    live: dict[str, set[str] | None] = {}
    if any(j.backend == "cli" for j in all_jobs.values()):
        try:
            live["cli"] = {t["tab_id"] for t in herdr("tab", "list")["tabs"]}
        except HerdrError:
            live["cli"] = None
    if any(j.backend == "app" for j in all_jobs.values()):
        live["app"] = _app().live()
    alive = {k: j for k, j in all_jobs.items()
             if live.get(j.backend) is None or (j.pane_id if j.backend == "app" else j.tab_id) in live[j.backend]}
    unsure: set[str] = set()
    if live.get("app") is None:                # couldn't be listed: kept, but not checked as theirs either
        unsure = {k for k, j in alive.items() if j.backend == "app"}
    else:
        # A new core (another HC_SESSION, its state reset) gives out the same addresses: a terminal is the job's
        # only if it carries the job's label. Where that can't be checked, the job is kept to check again.
        for k, j in list(alive.items()):
            try:
                if j.backend == "app" and not _app().owned(j.pane_id, j.name):
                    del alive[k]
            except HerdrError:
                unsure.add(k)
    if alive.keys() != all_jobs.keys():
        _save_jobs(alive)
    return list(alive.values()), unsure


def _slug(text: str, taken: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:24] or "job"
    if not base[0].isalpha():
        base = "j-" + base
    name, n = base, 2
    while name in taken:
        name, n = f"{base[:28]}-{n}", n + 1
    return name


_FILLER = {"a", "an", "the", "to", "of", "in", "into", "for", "and", "on", "with", "please", "write", "make",
           "create", "file", "this", "that", "my", "me", "short", "small", "new", "it", "is", "about",
           "read", "summarize", "summary", "use", "exactly", "line", "lines", "one", "two", "three", "can", "you", "ask"}


def _task_name(task: str) -> str:
    """A short job name from a task: 'Write a short poem about Omarchy into…' -> 'poem-omarchy'."""
    words = [w for w in re.findall(r"[a-z0-9]+", task.lower()) if w not in _FILLER and not w.isdigit()]
    return "-".join(words[:2])


def _start_server(timeout: float = 3) -> None:
    """Start herdr's server headless and wait until it answers. On Linux it's started the way Omarchy
    starts apps (uwsm-app, else a systemd scope of its own), outside Auren's service: restarting Auren
    stops everything in its cgroup, and that would take the user's agents with it."""
    if sys.platform == "darwin":
        cmd = ["herdr", "server"]
    elif shutil.which("uwsm-app"):
        cmd = ["uwsm-app", "--", "herdr", "server"]
    else:
        cmd = ["systemd-run", "--user", "--scope", "herdr", "server"]
    desktop.spawn(cmd)
    end = time.monotonic() + timeout
    while (left := end - time.monotonic()) > 0:
        time.sleep(0.1)
        try:          # each probe gets only the time that's left: a stalled server mustn't hold it for 30 s
            if json.loads(herdr("status", "server", "--json", raw=True, timeout=max(left, 0.5))).get("running"):
                return
        except (HerdrError, json.JSONDecodeError):
            pass
    raise HerdrError("server_not_running", "herdr's server wouldn't start; the user can open herdr and ask again")


def _auren_workspace(cwd: str) -> str:
    try:
        listed = herdr("workspace", "list")["workspaces"]
    except HerdrError as e:
        if e.code != "server_not_running":
            raise
        _start_server()
        listed = herdr("workspace", "list")["workspaces"]
    for w in listed:
        if w.get("label") == WORKSPACE_LABEL:
            return w["workspace_id"]
    return herdr("workspace", "create", "--label", WORKSPACE_LABEL, "--cwd", cwd, "--no-focus")["workspace"]["workspace_id"]


def _find_workspace(name: str) -> dict:
    """The user's herdr workspace called `name` (case ignored): its id and name."""
    try:
        listed = herdr("workspace", "list")["workspaces"]
    except HerdrError as e:
        if e.code != "server_not_running":
            raise
        listed = []
    for w in listed:
        if (w.get("label") or "").lower() == name.strip().lower():
            # a workspace has no folder of its own: the one most of its panes are in
            tabs = {t["tab_id"] for t in herdr("tab", "list")["tabs"] if t["workspace_id"] == w["workspace_id"]}
            used = [p["cwd"] for p in herdr("pane", "list")["panes"] if p["tab_id"] in tabs and p.get("cwd")]
            return {"id": w["workspace_id"], "name": w["label"], "folder": max(used, key=lambda c: (used.count(c), -len(c))) if used else ""}
    raise HerdrError("space_not_found", f"no herdr workspace called {name!r}; workspaces: "
                                        + (", ".join(w.get("label") or "?" for w in listed) or "none"))


def _new_tab(label: str, cwd: str, workspace: str = "") -> tuple[str, str]:
    ws = workspace or _auren_workspace(cwd)
    r = herdr("tab", "create", "--workspace", ws, "--label", label, "--cwd", cwd, "--no-focus")
    return r["tab"]["tab_id"], r["root_pane"]["pane_id"]


def _show(*focus: str) -> str:
    """Put a pane in front of the user: herdr's view switches to it (focus is the herdr command, like
    "tab", "focus", tab_id) and herdr's window comes up from the scratchpad, or opens if herdr isn't in
    a window. Returns what the user now sees, for the brain to report truthfully. Best effort: the
    task goes ahead even if this fails."""
    try:
        opened = None if desktop.herdr_is_open() else desktop.open_herdr()
        herdr(*focus)
        if not desktop.show_herdr(opened):
            return "not shown: herdr's window couldn't be found or opened; the agent runs in the background"
        return "opened herdr on it" if opened else "herdr is showing it"
    except Exception as e:  # noqa: BLE001 - showing is a nicety; never let it stop the task
        return f"not shown ({str(e)[:80]}); the agent runs in the background"


def _show_agent(a: Agent) -> str:
    """_show for an agent, in herdr or in the Herdr app."""
    if a.backend != "app":
        return _show("agent", "focus", a.pane_id)
    try:
        return _app().show(a.pane_id)
    except Exception as e:  # noqa: BLE001 - as in _show
        return f"not shown ({str(e)[:80]}); the agent runs in the background"


def _wait_for_shell(pane_id: str, timeout: float = 10, backend: str = "cli") -> None:
    """A new pane's shell needs a moment before it prints a prompt."""
    end = time.time() + timeout
    while time.time() < end:
        if _read(pane_id, 5, backend).strip():
            return
        time.sleep(0.2)


# --- launching an agent: model, effort, folder trust ------------------------------------

# Effort words as spoken -> each CLI's levels.
_EFFORT_WORDS = {"min": "minimal", "minimum": "minimal", "minimal": "minimal", "low": "low", "med": "medium",
                 "medium": "medium", "normal": "medium", "high": "high", "x high": "xhigh", "x-high": "xhigh",
                 "xhigh": "xhigh", "extra high": "xhigh", "very high": "xhigh", "max": "max", "maximum": "max",
                 "highest": "max"}
EFFORTS = {"claude": ("low", "medium", "high", "xhigh", "max"),
           "codex": ("minimal", "low", "medium", "high", "xhigh")}
_CLAUDE_FAMILIES = ("opus", "sonnet", "haiku", "fable")


def _effort(kind: str, effort: str) -> str:
    said = " ".join(effort.lower().replace("effort", "").split())
    level = _EFFORT_WORDS.get(said, said)
    levels = EFFORTS[kind]
    if kind == "claude" and level == "minimal":
        level = "low"
    if kind == "codex" and level == "max":
        level = "xhigh"             # Codex's highest
    if level not in levels:
        raise HerdrError("bad_effort", f"{kind} takes effort {', '.join(levels)}, not {effort!r}")
    return level


def claude_model(model: str) -> str:
    """A Claude model as said -> what `claude --model` takes: "Opus 5.5" -> claude-opus-5-5, "sonnet" ->
    sonnet (the latest), a full id as is."""
    m = model.strip().lower()
    if m.startswith("claude-") or "/" in m:
        return m.replace(" ", "")
    words = re.sub(r"\bclaude\b", " ", m).replace("point", ".").strip()
    hit = re.fullmatch(rf"({'|'.join(_CLAUDE_FAMILIES)})\s*-?\s*(\d+)(?:\s*[.\- ]\s*(\d+))?(\[1m\])?", words)
    if hit:
        family, major, minor, ctx = hit.groups()
        return f"claude-{family}-{major}" + (f"-{minor}" if minor else "") + (ctx or "")
    return re.sub(r"\s+", "-", words)


def codex_model(model: str) -> str:
    """A Codex model as said -> its slug: "GPT 6.1 Sol" -> gpt-6.1-sol."""
    m = " ".join(model.strip().lower().replace(" point ", ".").split())
    m = re.sub(r"\bgpt\s*-?\s*(?=\d)", "gpt-", m)
    return re.sub(r"\s*-?\s+", "-", m)


# Continue the agent's last session in its folder. Codex's is a subcommand: it goes first.
RESUME = {"claude": ["--continue"], "codex": ["resume", "--last"], "opencode": ["--continue"],
          "agy": ["--continue"], "grok": ["--continue"], "pi": ["--continue"], "kimi": ["--continue"]}
# Run without asking before commands and edits (the user's "full permissions").
FULL_ACCESS = {"claude": ["--dangerously-skip-permissions"], "agy": ["--dangerously-skip-permissions"],
               "codex": ["--dangerously-bypass-approvals-and-sandbox"], "opencode": ["--auto"],
               "grok": ["--always-approve"], "kimi": ["--yolo"]}


def agent_flags(kind: str, model: str = "", effort: str = "", resume: bool = False, full_access: bool = False,
                task: str = "") -> tuple[list[str], dict]:
    """Command-line flags that start `kind` with that model and effort, its last session (resume) and
    without asking (full_access), and what they set."""
    model, effort = model.strip(), effort.strip()
    for what, value in (("task", task.strip()), ("model", model)):
        if value.startswith("-"):           # it would be read as a flag, like --dangerously-skip-permissions
            raise HerdrError(f"bad_{what}", f"a {what} can't start with '-'")
    args: list[str] = []
    chosen: dict = {}
    if resume:
        if kind not in RESUME:
            raise HerdrError("no_resume", f"Auren can't resume {kind}'s last session; only "
                                          + ", ".join(sorted(RESUME)) + "'s")
        if kind == "codex" and task:       # its prompt would be read as the session to resume
            raise HerdrError("no_resume_task", "Codex can't take a task as it resumes: start it with resume, "
                                               "then prompt it")
        args += RESUME[kind]
        chosen["resumed"] = "its last session"
    if full_access:
        if kind not in FULL_ACCESS:
            raise HerdrError("no_full_access", f"Auren can't start {kind} with full permissions; only "
                                               + ", ".join(sorted(FULL_ACCESS)))
        args += FULL_ACCESS[kind]
        chosen["permissions"] = "full: it won't ask before commands or edits"
    if kind == "claude":
        if model:
            chosen["model"] = claude_model(model)
            args += ["--model", chosen["model"]]
        if effort:
            chosen["effort"] = _effort(kind, effort)
            args += ["--effort", chosen["effort"]]
    elif kind == "codex":
        if model:
            chosen["model"] = codex_model(model)
            args += ["--model", chosen["model"]]
        if effort:
            chosen["effort"] = _effort(kind, effort)
            args += ["-c", f"model_reasoning_effort={chosen['effort']}"]
    else:
        if effort:
            raise HerdrError("no_effort", f"Auren can't set the effort of {kind}; only Claude Code's and Codex's")
        if model:
            if kind not in ("gemini", "agy"):      # OpenCode's TUI has no --model, so it would fail to start
                raise HerdrError("no_model", f"Auren can't pick the model of {kind} when starting it; only Claude "
                                             "Code's, Codex's, Gemini's and Antigravity's (agy)")
            chosen["model"] = model.replace(" ", "-")
            args += ["--model", chosen["model"]]
    return args, chosen


def _claude_config() -> Path:
    d = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(d) / ".claude.json" if d else Path.home() / ".claude.json"


def _codex_config() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml"


def _write_atomic(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        if path.exists():
            os.chmod(tmp, path.stat().st_mode & 0o777)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def trust_folder(kind: str, cwd: str) -> bool:
    """Mark `cwd` trusted in the agent's own config, the way answering "Yes, I trust this folder" does,
    so it starts without asking. Only Claude Code and Codex ask. True if something was written."""
    if kind == "claude":
        path = _claude_config()
        try:
            data = json.loads(path.read_text()) if path.exists() else {}
        except (OSError, json.JSONDecodeError):
            return False                        # never overwrite a config we can't read
        project = data.setdefault("projects", {}).setdefault(cwd, {})
        if project.get("hasTrustDialogAccepted"):
            return False
        project["hasTrustDialogAccepted"] = True
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_atomic(path, json.dumps(data, indent=2, ensure_ascii=False))
        return True
    if kind == "codex":
        path = _codex_config()
        try:
            text = path.read_text() if path.exists() else ""
            projects = tomllib.loads(text).get("projects", {})
        except (OSError, tomllib.TOMLDecodeError):
            return False
        if cwd in projects:                     # trusted already, or the user said no: theirs to keep
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        sep = "" if not text or text.endswith("\n\n") else ("\n" if text.endswith("\n") else "\n\n")
        _write_atomic(path, f'{text}{sep}[projects.{json.dumps(cwd)}]\ntrust_level = "trusted"\n')
        return True
    return False


# The folder-trust question Claude Code and Codex ask on their first start in a folder.
_TRUST_PROMPT = re.compile(r"trust (this|the) (folder|files|contents|directory)|Do you trust|Quick safety check", re.I)
_OPTION = re.compile(r"^\s*([❯›>])?\s*(?:\d+\.\s*)?(Yes|No)\b", re.I)


def _trust_keys(text: str) -> list[str] | None:
    """The keys that answer yes to a trust question on screen: arrows from the highlighted option to the
    "Yes" one, then Enter. [] if there's no question; None if it can't be read (no guessing: Enter on
    the wrong option quits the agent, and Claude Code highlights "No, exit" first)."""
    lines = text.splitlines()[-30:]
    if not _TRUST_PROMPT.search("\n".join(lines)):
        return []
    options = [m for m in map(_OPTION.match, lines) if m]
    cursor = next((i for i, m in enumerate(options) if m.group(1)), None)
    yes = next((i for i, m in enumerate(options) if m.group(2).lower() == "yes"), None)
    if cursor is None or yes is None:
        return None
    step = "down" if yes > cursor else "up"
    return [step] * abs(yes - cursor) + ["enter"]


def _accept_trust_prompt(pane_id: str, backend: str = "cli") -> bool:
    """If the agent is asking whether to trust its folder, answer yes. True if it was asked."""
    for _ in range(2):
        try:
            keys = _trust_keys(_read(pane_id, 40, backend))
        except HerdrError:
            return False
        if keys == []:
            return False
        if keys is None:
            raise HerdrError("trust_prompt", "the agent is asking whether to trust its folder and Auren couldn't "
                                             "read the choices; the user has to answer it in herdr")
        if backend == "app":
            _app().keys(pane_id, *keys)
        else:
            herdr("pane", "send-keys", pane_id, *keys)
        time.sleep(1.5)
        try:
            if _trust_keys(_read(pane_id, 40, backend)) == []:
                return True
        except HerdrError:
            return True
    raise HerdrError("trust_prompt", "the agent still asks whether to trust its folder; the user has to answer it in herdr")


_BYPASS_PROMPT = re.compile(r"Bypass Permissions mode", re.I)


def _asks_to_bypass(pane_id: str, backend: str, task: str = "") -> dict:
    """Claude Code asks once, before it starts without permission prompts, whether the user accepts that
    ("No, exit" first). It's the user's to answer: the result says it waits for them. task: one that isn't
    on the agent's command line, so it wasn't sent."""
    try:
        text = _read(pane_id, 40, backend)
    except HerdrError:
        return {}
    if not _BYPASS_PROMPT.search(text):
        return {}
    then = (" The task wasn't sent: send it with prompt_agent once they have" if task
            else " Its task, if any, starts once they have")
    return {"status": "blocked", "note": "Claude Code asks the user to accept Bypass Permissions mode before it "
                                         "starts; they answer it in its tab." + then,
            "screen": "\n".join(text.splitlines()[-15:])}


# --- tools ---------------------------------------------------------------------------

def list_agents() -> str:
    live = agents()
    saved = _load_jobs()                       # agents() checked them: a job's name is on its own terminal only
    mine = {(a.backend, a.pane_id) for a in live
            if (j := saved.get(a.name or "")) and (j.backend, j.pane_id) == (a.backend, a.pane_id)}
    if not live:
        return "No coding agents are running in herdr."
    return "\n".join(("[auren job] " if (a.backend, a.pane_id) in mine else "") + a.describe() for a in live)


def read_agent(agent: str, hint: str = "", lines: int = 80) -> str:
    a = resolve(agent, hint)
    text = _read(a.pane_id, lines, a.backend)
    return f"{a.describe()}\n---\n" + "\n".join(text.splitlines()[-lines:])


def _tail(a: Agent, lines: int = 25) -> str:
    return "\n".join(_read(a.pane_id, 40, a.backend).splitlines()[-lines:])


def _mark_asked(pane_id: str, text: str) -> None:
    """Auren gave its own job work it will tell the result of once it finishes (proactive/events.py)."""
    all_jobs = _load_jobs()
    for j in all_jobs.values():
        if j.pane_id == pane_id:
            j.asked, j.task = time.time(), text
            _save_jobs(all_jobs)
            return


def prompt_agent(agent: str, text: str, hint: str = "", wait: bool = True, timeout_s: int = 600,
                 show: bool = False) -> dict:
    """Send a prompt to a running agent. With wait, return its reply once it settles. show: switch the
    user's view to the agent first. A prompt to an Auren job whose reply isn't returned here is marked,
    so its finish is told later."""
    a = resolve(agent, hint)
    if a.status == "blocked":
        return {"agent": a.describe(), "status": "blocked",
                "note": "the agent is waiting at an approval or question; ask the user", "screen": _tail(a)}
    view = _show_agent(a) if show else ""
    try:
        if a.backend == "app":
            status = _app().prompt(a.pane_id, text, wait, timeout_s)
        else:
            args = ["agent", "prompt", a.pane_id, text]
            if wait:
                args += ["--wait", "--timeout", str(timeout_s * 1000)]
            status = herdr(*args, timeout=timeout_s + 30).get("agent", {}).get("agent_status", "submitted")
    except HerdrError as e:
        if e.code in ("timeout", "agent_prompt_stalled"):
            _mark_asked(a.pane_id, text)
            return {"agent": a.describe(), "status": e.code, "note": "the prompt may have been delivered; do not resend blindly",
                    "screen": _tail(a)} | ({"view": view} if view else {})
        raise
    if not (wait and status in ("idle", "done")):          # a reply returned here is told in Auren's answer
        _mark_asked(a.pane_id, text)
    out = {"agent": a.describe(), "status": status} | ({"view": view} if view else {})
    if wait:
        full = _read(a.pane_id, 200, a.backend)
        out["reply"] = reply_after(full, text) if status in ("idle", "done") else ""
        if status == "blocked":
            out["note"] = "the agent stopped at an approval or question; ask the user"
            out["screen"] = "\n".join(full.splitlines()[-25:])
    return out


def start_agent(kind: str = "", cwd: str = "", name: str = "", task: str = "",
                wait: bool = False, timeout_s: int = 1800, agent_args: list[str] | None = None,
                show: bool = False, model: str = "", effort: str = "", space: str = "",
                resume: bool = False, full_access: bool = False) -> dict:
    """Start a new agent in its own tab of the auren workspace (or of the user's space or workspace named
    `space`), optionally with a first task. show: switch the user's view to the new tab once the agent runs
    (not before: keys the user is still typing would land in the tab's shell). kind: empty for the user's
    default agent. model, effort: as the user said them ("opus 5.5", "high"); empty for the agent's own
    default. cwd: empty for the space's folder, else home. resume: continue its last session in that folder.
    full_access: start it without its permission prompts. The folder is trusted first, so the agent doesn't
    stop to ask."""
    if not kind.strip():
        from ..integrations import default_agent
        kind = default_agent()
    asked = kind.strip().lower()
    kind = KINDS.get(asked)                 # only coding agents: never just any command that's installed
    if kind is None:
        raise HerdrError("bad_kind", f"{asked} isn't a coding agent Auren knows ({', '.join(sorted(set(KINDS.values())))})")
    use = backend()
    where = (_app().find_space(space, show) if use == "app" else _find_workspace(space)) if space.strip() else {}
    cwd = str(Path(os.path.expanduser(cwd or where.get("folder") or "~")).resolve())
    if not Path(cwd).is_dir():
        raise HerdrError("bad_cwd", f"folder does not exist: {cwd}")
    # a model, effort or flag it can't take fails before a tab opens
    flags, chosen = agent_flags(kind, model, effort, resume, full_access, task)
    taken = {a.name for a in agents() if a.name} | set(_load_jobs())
    name = _slug(name or _task_name(task) or Path(cwd).name or kind, taken)
    try:
        trust_folder(kind, cwd)
    except OSError:
        pass                                   # it asks instead; answered below
    if where:
        chosen["space"] = where["name"]
    if use == "app":
        return _start_in_app(name, kind, cwd, [*flags, *(agent_args or [])], task, wait, timeout_s, show,
                             where.get("id", "")) | chosen
    tab_id, pane_id = _new_tab(name, cwd, where.get("id", ""))
    all_jobs = _load_jobs()
    all_jobs[name] = Job(name=name, tab_id=tab_id, pane_id=pane_id, cwd=cwd, kind=kind, task=task)
    _save_jobs(all_jobs)
    _wait_for_shell(pane_id)
    args = [*flags, *(agent_args or [])]
    try:
        herdr("agent", "start", name, "--kind", kind, "--pane", pane_id, "--timeout", "60000",
              *(["--", *args] if args else []), timeout=90)
    except HerdrError:
        if not _accept_trust_prompt(pane_id):  # stuck at the trust question: answer it and go on
            raise
    _accept_trust_prompt(pane_id)
    view = _show("tab", "focus", tab_id) if show else ""
    out = {"job": name, "kind": kind, "cwd": cwd, "tab": tab_id, "pane": pane_id, "status": "started", **chosen}
    if view:
        out["view"] = view
    if full_access and kind == "claude" and (asks := _asks_to_bypass(pane_id, "cli", task)):
        return out | asks
    if task:
        out.update(prompt_agent(name, task, wait=wait, timeout_s=timeout_s))
    return out


def _start_in_app(name: str, kind: str, cwd: str, args: list[str], task: str, wait: bool, timeout_s: int,
                  show: bool, space: str = "") -> dict:
    """start_agent in the Herdr app. The task goes on the agent's command line, as when there's no herdr
    (a prompt sent to an agent that's still starting can be lost), so it starts on it once it's up,
    even after the trust question. With show the window opens for it (the user watches agents); without (Blindfold)
    a closed window stays closed and the agent runs in the background."""
    from ..integrations import AGENT_COMMANDS, agent_installed
    from .desktop import TASK_FLAG
    if not agent_installed(kind):
        raise HerdrError("not_installed", f"{kind} isn't installed")
    app = _app()
    # Codex's shared background server would run its commands outside hc (hc --skill).
    argv = [AGENT_COMMANDS.get(kind, kind), *(["--no-daemon"] if kind == "codex" else []), *args]
    if task:
        argv += [TASK_FLAG[kind], task] if kind in TASK_FLAG else [task]
    tab_id, pane_id = app.new_tab(name, cwd, argv, show_window=show, space=space)
    all_jobs = _load_jobs()
    all_jobs[name] = Job(name=name, tab_id=tab_id, pane_id=pane_id, cwd=cwd, kind=kind, task=task, backend="app")
    _save_jobs(all_jobs)
    started = app.wait_ready(pane_id) is not None       # it reported a status or asked something: it's running
    _accept_trust_prompt(pane_id, "app")
    out = {"job": name, "kind": kind, "cwd": cwd, "tab": tab_id, "pane": pane_id, "status": "started"}
    if show:
        out["view"] = _show_agent(Agent(name, kind, "", pane_id, cwd, "", "", backend="app"))
    # The task is on its command line, not sent by prompt_agent: its finish is told later unless replied here.
    if kind == "claude" and "--dangerously-skip-permissions" in args and (asks := _asks_to_bypass(pane_id, "app")):
        if task:
            _mark_asked(pane_id, task)
        return out | asks
    if task and not wait:
        _mark_asked(pane_id, task)
        out["status"] = "working on the task"
    elif task:
        status = app.wait_turn(pane_id, timeout_s, started)
        full = app.screen(pane_id, 200)
        out["status"] = status
        out["reply"] = reply_after(full, task) if status in ("idle", "done") else ""
        if status in ("blocked", "timeout"):
            _mark_asked(pane_id, task)
        if status in ("blocked", "timeout", "exited"):
            out["note"] = {"blocked": "the agent stopped at an approval or question; ask the user",
                           "timeout": "the agent is still working on it", "exited": "the agent exited"}[status]
            out["screen"] = "\n".join(full.splitlines()[-25:])
    return out


def run_command(command: str, cwd: str = "~", name: str = "", wait: bool = False, timeout_s: int = 600,
                keep: bool = False) -> dict:
    """Run a shell command in its own tab of the auren workspace. A command that finishes while we
    wait has its tab closed again (its output is in the result) unless keep=True."""
    cwd = str(Path(os.path.expanduser(cwd)).resolve())
    taken = {j.name for j in jobs()}
    name = _slug(name or command.split()[0], taken)
    use = backend()
    tab_id, pane_id = _app().new_tab(name, cwd) if use == "app" else _new_tab(name, cwd)
    all_jobs = _load_jobs()
    all_jobs[name] = Job(name=name, tab_id=tab_id, pane_id=pane_id, cwd=cwd, task=command, backend=use)
    _save_jobs(all_jobs)
    # The marker is split in the typed text, so only the command's own output matches it.
    line = f'{command}; echo "AUREN""_EXIT=$?"'
    if use == "app":
        _wait_for_shell(pane_id, backend="app")
        _app().hc("send", "--json", "--", pane_id, line)
    else:
        _wait_for_shell(pane_id)
        herdr("pane", "run", pane_id, line)
    out = {"job": name, "cwd": cwd, "pane": pane_id, "status": "running"}
    if wait:
        out.update(command_result(name, timeout_s))
        if out["status"] == "finished" and not keep:
            close_job(name)
            out["tab"] = "closed (finished)"
    return out


_EXIT = re.compile(r"AUREN_EXIT=(\d+)")


def command_result(job: str, timeout_s: int = 0) -> dict:
    """Exit code and output of a run_command job (waits up to timeout_s for it to finish)."""
    j = next((x for x in jobs() if x.name == job), None)
    if j is None:
        raise HerdrError("job_not_found", f"no auren job called {job}")
    if timeout_s and j.backend == "app":
        if not _EXIT.search(_read(j.pane_id, 200, "app")):
            _app().wait_output(j.pane_id, "AUREN_EXIT=", timeout_s)
    elif timeout_s:
        try:
            herdr("pane", "wait-output", j.pane_id, "--regex", r"AUREN_EXIT=\d+", "--timeout", str(timeout_s * 1000),
                  timeout=timeout_s + 10)
        except HerdrError as e:
            if e.code != "timeout":
                raise
    text = _read(j.pane_id, 200, j.backend)
    m = list(_EXIT.finditer(text))
    if not m:
        return {"status": "running", "output_tail": "\n".join(text.splitlines()[-20:])}
    before = text[:m[-1].start()].splitlines()
    return {"status": "finished", "exit_code": int(m[-1].group(1)), "output_tail": "\n".join(before[-30:])}


def close_job(job: str) -> str:
    """Close a tab auren created. Refuses anything else."""
    all_jobs = _load_jobs()
    j = all_jobs.get(job)
    if j is None:
        raise HerdrError("not_ours", f"{job} is not a auren job; auren only closes tabs it created")
    if j.backend == "app":
        _app().end(j.pane_id, j.name)
    else:
        try:
            herdr("tab", "close", j.tab_id)
        except HerdrError as e:
            if e.code not in ("tab_not_found", "not_found"):
                raise
    del all_jobs[job]
    _save_jobs(all_jobs)
    return f"closed {job}"


def focus(agent: str, hint: str = "") -> str:
    """Switch the view to an agent's pane and bring herdr's (or the Herdr app's) window up, opening it if needed."""
    a = resolve(agent, hint)
    return f"{_show_agent(a)}: {a.describe()}"
