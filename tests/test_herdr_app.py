"""The Herdr app as a place for agents and commands (hands/herdr_app.py), with hc and the window faked."""

import json

import pytest
from test_herdr import CLAUDE_TRUST

from auren import settings
from auren.hands import herdr, herdr_app
from auren.hands.herdr import HerdrError


class FakeApp:
    """hc and herdr-app: terminals by address, the window's spaces, and every call made."""

    def __init__(self):
        self.calls: list[tuple] = []
        self.window_open = True
        self.spaces: list[dict] = []
        self.terms: dict[str, dict] = {}
        self.screens: dict[str, list[str]] = {}       # address -> screens to show, one per read (the last repeats)
        self.statuses: dict[str, list[tuple]] = {}    # address -> (state, turn) per get (the last repeats)
        self.sent: list[tuple] = []
        self.labels: dict[str, dict] = {}            # address -> its labels
        self.foreground: dict[str, list[str]] = {}    # address -> its foreground program per get (the last repeats)
        self.now_in: dict[str, str] = {}              # address -> the folder its program is in now (else where it started)

    def screen(self, address: str) -> str:
        shots = self.screens.get(address, [""])
        return shots.pop(0) if len(shots) > 1 else shots[0]

    def hc(self, *args, **kw):
        self.calls.append(("hc", *args))
        cmd = args[0]
        if cmd == "ls":
            return {"terminals": list(self.terms.values())}
        if cmd == "read":
            return self.screen(args[1])
        if cmd == "get":
            shots = self.statuses.get(args[1], [(None, 0)])
            state, turn = shots.pop(0) if len(shots) > 1 else shots[0]
            fg = self.foreground.get(args[1], ["claude"])
            return {"state": "live", "turn": turn, "status": {"state": state} if state else None,
                    "cwd": self.terms.get(args[1], {}).get("cwd", ""), "labels": self.labels.get(args[1], {}),
                    "foreground": {"name": fg.pop(0) if len(fg) > 1 else fg[0], "cwd": self.now_in.get(args[1])}}
        if cmd == "label":
            key, _, value = args[2].partition("=")
            self.labels.setdefault(args[1], {})[key] = value
            return {}
        if cmd == "send":
            self.sent.append(args[args.index("--") + 1:])
            if "--wait" in args:
                return {"started": True, "status": "working", "wait": {"reason": "status", "status": "idle"}}
            return {"started": True}
        if cmd == "run":
            self.terms["t9"] = {"address": "t9", "agent": "bash", "cwd": "/tmp"}
            self.labels["t9"] = dict([args[args.index("--label") + 1].split("=", 1)])
            return {"address": "t9", "state": "live"}
        if cmd in ("keys", "kill", "rm", "wait"):
            return {}
        raise AssertionError(f"unexpected hc {args}")

    def window(self, *args, **kw):
        self.calls.append(("app", *args))
        if not self.window_open:
            raise HerdrError("no_window", "no Herdr window")
        if args[0] == "status":
            return {}
        if args[0] == "ls":
            return {"spaces": self.spaces}
        command, params = args[1], json.loads(args[2])
        if command == "space.new":
            self.spaces.append({"id": "sp1", "name": params["name"], "machine": None})
            return {"space": "sp1", "tab": "tb1", "terminal": "t5"}
        if command == "tab.new":
            return {"space": params["space"], "tab": "tb2", "terminal": "t6"}
        if command == "agent.focus":
            return {"ok": True}
        raise AssertionError(f"unexpected herdr-app {args}")

    def did(self, command: str) -> dict | None:
        """The params of the last `herdr-app do <command>`, or None."""
        hits = [json.loads(c[3]) for c in self.calls if c[:3] == ("app", "do", command)]
        return hits[-1] if hits else None


@pytest.fixture
def app(monkeypatch, tmp_path):
    fake = FakeApp()
    monkeypatch.setattr(herdr_app, "installed", lambda: True)
    monkeypatch.setattr(herdr_app, "running", lambda: True)
    monkeypatch.setattr(herdr_app, "hc", fake.hc)
    monkeypatch.setattr(herdr_app, "window", fake.window)
    monkeypatch.setattr(herdr_app, "SPACE_FILE", tmp_path / "herdr-app.json")
    monkeypatch.setattr(herdr_app.time, "sleep", lambda s: None)
    monkeypatch.setattr(herdr_app.desktop, "show_herdr_app", lambda: True)
    monkeypatch.setattr(herdr.time, "sleep", lambda s: None)
    monkeypatch.setattr(herdr, "STATE", tmp_path / "herdr-jobs.json")
    monkeypatch.setattr(herdr.shutil, "which", lambda name: None)          # no herdr CLI
    monkeypatch.setattr(herdr, "trust_folder", lambda kind, cwd: False)
    return fake


# --- which one new jobs go to ---------------------------------------------------------------------------

@pytest.fixture
def both(monkeypatch):
    up = {"app": False, "cli": False}
    monkeypatch.setattr(herdr_app, "installed", lambda: True)
    monkeypatch.setattr(herdr.shutil, "which", lambda name: "/usr/bin/herdr")
    monkeypatch.setattr(herdr_app, "running", lambda: up["app"])
    monkeypatch.setattr(herdr, "_cli_running", lambda: up["cli"])
    return up


def test_auto_picks_the_one_that_runs_the_app_first(both):
    assert herdr.backend() == "app"                  # neither runs: the app
    both["cli"] = True
    assert herdr.backend() == "cli"
    both["app"] = True
    assert herdr.backend() == "app"


def test_a_chosen_one_wins_while_it_is_installed(both, monkeypatch):
    both["app"] = True
    settings.save({"herdr": "cli"})
    assert herdr.backend() == "cli"
    monkeypatch.setattr(herdr.shutil, "which", lambda name: None)        # herdr uninstalled
    assert herdr.backend() == "app"
    assert herdr.installed_backends() == ["app"]


# --- agents ---------------------------------------------------------------------------------------------

def test_agents_are_the_terminals_running_one(app, monkeypatch):
    app.terms = {
        "t4b": {"address": "t4b", "agent": "claude-code", "cwd": "/p/auren", "status": "working", "where": "auren / 2"},
        "t48": {"address": "t48", "agent": "bash", "cwd": "/p/auren", "where": "auren / 1"},
        "t4q": {"address": "t4q", "agent": "antigravity", "cwd": "/p/socials", "status": "done", "where": "a / b / 1"},
        "t7": {"address": "t7", "agent": "codex", "cwd": "/p/x"},                          # no status yet, no tab
    }
    herdr._save_jobs({"notes": herdr.Job("notes", "", "t7", "/p/x", "codex", backend="app")})
    app.labels["t7"] = {"auren.job": "notes"}
    live = {a.pane_id: a for a in herdr.agents()}
    assert set(live) == {"t4b", "t4q", "t7"}
    assert (live["t4b"].kind, live["t4b"].workspace, live["t4b"].tab) == ("claude", "auren", "2")
    assert (live["t4q"].kind, live["t4q"].workspace) == ("agy", "a / b")         # the space's name has " / " in it
    assert live["t7"].name == "notes" and live["t7"].status == "unknown"
    assert "Herdr app space “auren”" in live["t4b"].describe()
    assert herdr.resolve("notes").pane_id == "t7"


def test_reading_never_starts_the_core(app, monkeypatch):
    monkeypatch.setattr(herdr_app, "running", lambda: False)
    assert herdr.list_agents() == "No coding agents are running in herdr."
    assert herdr_app.live() is None
    assert app.calls == []


def test_running_looks_for_the_core_without_hc(monkeypatch, tmp_path):
    import socket
    monkeypatch.undo()                                   # the real running(), not conftest's
    monkeypatch.setattr(herdr_app.sys, "platform", "linux")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("HC_SESSION", "t")
    monkeypatch.setattr(herdr_app.subprocess, "run", lambda *a, **kw: pytest.fail("ran a program"))
    assert herdr_app.running() is False
    (tmp_path / "herdr-core").mkdir()
    with socket.socket(socket.AF_UNIX) as s:
        s.bind(str(tmp_path / "herdr-core/t.sock"))
        s.listen()
        assert herdr_app.running() is True


def test_hc_never_runs_as_the_terminal_auren_was_started_in(monkeypatch):
    seen = {}
    def run(cmd, **kw):
        seen.update(kw["env"])
        return type("P", (), {"returncode": 0, "stdout": "{}", "stderr": ""})()
    monkeypatch.setenv("HC_TERMINAL_ID", "t4b")
    monkeypatch.setenv("HC_SCOPE", "x")
    monkeypatch.setattr(herdr_app.subprocess, "run", run)
    herdr_app.hc("ls", "--json")
    assert "HC_TERMINAL_ID" not in seen and "HC_SCOPE" not in seen


def test_hc_errors_keep_their_kind(monkeypatch):
    err = json.dumps({"error": {"kind": "not_found", "message": 'no terminal "t99"'}})
    monkeypatch.setattr(herdr_app.subprocess, "run",
                        lambda *a, **kw: type("P", (), {"returncode": 3, "stdout": "", "stderr": err})())
    with pytest.raises(HerdrError) as e:
        herdr_app.hc("read", "t99", text=True)
    assert e.value.code == "not_found"


# --- starting agents ------------------------------------------------------------------------------------

def test_an_agent_starts_in_aurens_space_with_its_task(app, monkeypatch, tmp_path):
    monkeypatch.setattr("auren.integrations.agent_installed", lambda kind: True)
    app.statuses["t5"] = [("blocked", 0), ("working", 0), ("idle", 1)]
    app.screens["t5"] = [CLAUDE_TRUST, CLAUDE_TRUST, "› ", "❯ say pong\n● pong\n❯ "]
    out = herdr.start_agent("claude", str(tmp_path), name="pong", task="say pong", wait=True, timeout_s=60,
                            show=True, model="haiku")
    new = app.did("space.new")
    assert new["name"] == "Auren" and new["tab"] == "pong" and new["focus"] is False and new["machine"] == ""
    assert new["argv"] == ["claude", "--model", "haiku", "say pong"] and new["folder"] == str(tmp_path)
    assert ("hc", "keys", "t5", "down", "enter", "--json") in app.calls          # the trust question, answered
    assert app.did("agent.focus") == {"terminal": "t5"} and out["view"] == "the Herdr app is showing it"
    assert out["status"] == "idle" and out["reply"] == "● pong" and out["model"] == "haiku"
    assert herdr._load_jobs()["pong"].backend == "app"
    assert json.loads(herdr_app.SPACE_FILE.read_text()) == {"space": "sp1"}


def test_the_next_job_goes_to_the_same_space(app, monkeypatch, tmp_path):
    monkeypatch.setattr("auren.integrations.agent_installed", lambda kind: True)
    herdr_app.SPACE_FILE.write_text('{"space": "sp1"}')
    app.spaces = [{"id": "sp1", "name": "Auren", "machine": None}]
    app.statuses["t6"] = [("idle", 0)]
    out = herdr.start_agent("opencode", str(tmp_path), name="x", task="fix it")
    assert app.did("space.new") is None
    assert app.did("tab.new")["space"] == "sp1" and app.did("tab.new")["argv"] == ["opencode", "--prompt", "fix it"]
    assert out["status"] == "working on the task"


def test_a_space_named_auren_that_isnt_aurens_is_left_alone(app, monkeypatch, tmp_path):
    monkeypatch.setattr("auren.integrations.agent_installed", lambda kind: True)
    app.spaces = [{"id": "spUser", "name": "auren", "machine": None}]      # the user's repo called auren
    app.statuses["t5"] = [("idle", 0)]
    herdr.start_agent("claude", str(tmp_path), name="x")
    assert app.did("space.new") is not None and app.did("tab.new") is None


def test_an_agent_that_isnt_installed_opens_no_tab(app, monkeypatch, tmp_path):
    monkeypatch.setattr("auren.integrations.agent_installed", lambda kind: False)
    with pytest.raises(HerdrError, match="isn't installed"):
        herdr.start_agent("codex", str(tmp_path))
    assert app.did("space.new") is None


def test_an_agent_opens_the_window_when_it_is_closed(app, monkeypatch, tmp_path):
    monkeypatch.setattr("auren.integrations.agent_installed", lambda kind: True)
    app.window_open = False
    opened = []
    def open_app():
        opened.append(1)
        app.window_open = True
    monkeypatch.setattr(herdr_app.desktop, "open_herdr_app", open_app)
    app.statuses["t5"] = [("idle", 0)]
    out = herdr.start_agent("claude", str(tmp_path), name="x", show=True)
    assert opened == [1] and out["tab"] == "tb1"


# --- commands -------------------------------------------------------------------------------------------

def test_a_command_runs_in_a_tab_and_its_tab_closes_when_done(app, tmp_path):
    app.spaces = [{"id": "sp1", "name": "Auren", "machine": None}]
    herdr_app.SPACE_FILE.write_text('{"space": "sp1"}')
    app.terms["t6"] = {"address": "t6", "agent": "bash"}
    app.screens["t6"] = ["$ ", "$ ", "$ ls; echo \"AUREN\"\"_EXIT=$?\"\na.txt\nAUREN_EXIT=0\n$ "]
    out = herdr.run_command("ls", str(tmp_path), wait=True, timeout_s=10)
    assert app.sent == [("t6", 'ls; echo "AUREN""_EXIT=$?"')]
    assert out["status"] == "finished" and out["exit_code"] == 0 and "a.txt" in out["output_tail"]
    assert ("hc", "kill", "t6", "--json") in app.calls and out["tab"] == "closed (finished)"


def test_with_the_window_closed_a_command_runs_in_the_background(app, tmp_path):
    app.window_open = False
    app.screens["t9"] = ["$ "]
    out = herdr.run_command("make", str(tmp_path))
    run = next(c for c in app.calls if c[:2] == ("hc", "run"))
    assert "--no-parent" in run and "auren.job=make" in run
    assert out["pane"] == "t9" and herdr._load_jobs()["make"].tab_id == ""


def test_jobs_are_forgotten_when_their_terminal_is_gone(app, monkeypatch):
    herdr._save_jobs({"a": herdr.Job("a", "tb1", "t5", "/", backend="app"),
                      "b": herdr.Job("b", "tb2", "t6", "/", backend="app")})
    app.terms = {"t6": {"address": "t6", "agent": "bash"}}
    app.labels["t6"] = {"auren.job": "b"}
    assert [j.name for j in herdr.jobs()] == ["b"]
    monkeypatch.setattr(herdr_app, "running", lambda: False)          # the core is down: nothing is forgotten
    herdr._save_jobs({"a": herdr.Job("a", "tb1", "t5", "/", backend="app")})
    assert [j.name for j in herdr.jobs()] == ["a"]


# --- prompting ------------------------------------------------------------------------------------------

def test_prompting_waits_for_the_turn_and_reads_the_reply(app):
    app.terms = {"t4b": {"address": "t4b", "agent": "claude-code", "cwd": "/p", "status": "idle", "where": "s / 1"}}
    app.screens["t4b"] = ["❯ what time is it\n● Noon.\n❯ "]
    out = herdr.prompt_agent("claude", "what time is it", show=True)
    assert app.sent == [("t4b", "what time is it")] and out["reply"] == "● Noon." and out["status"] == "idle"


def test_a_prompt_that_times_out_says_so(app, monkeypatch):
    app.terms = {"t4b": {"address": "t4b", "agent": "claude-code", "cwd": "/p", "status": "working", "where": "s / 1"}}
    def slow(*args, **kw):
        if args[0] == "send":
            return {"started": True, "wait": {"reason": "timeout", "status": "working"}}
        return FakeApp.hc(app, *args, **kw)
    monkeypatch.setattr(herdr_app, "hc", slow)
    out = herdr.prompt_agent("claude", "long job", timeout_s=5)
    assert out["status"] == "timeout" and "do not resend" in out["note"]


def test_a_blocked_agent_is_never_typed_into(app):
    app.terms = {"t4b": {"address": "t4b", "agent": "claude-code", "cwd": "/p", "status": "blocked", "where": "s / 1"}}
    out = herdr.prompt_agent("claude", "yes")
    assert out["status"] == "blocked" and app.sent == []


# --- what the review found ------------------------------------------------------------------------------

def test_only_coding_agents_start(app, monkeypatch, tmp_path):
    monkeypatch.setattr("auren.integrations.agent_installed", lambda kind: True)
    for kind in ("reboot", "/tmp/script.sh"):
        with pytest.raises(HerdrError, match="isn't a coding agent"):
            herdr.start_agent(kind, str(tmp_path))
    assert app.did("space.new") is None


def test_codex_runs_without_its_shared_server(app, monkeypatch, tmp_path):
    monkeypatch.setattr("auren.integrations.agent_installed", lambda kind: True)
    app.statuses["t5"] = [("idle", 0)]
    herdr.start_agent("codex", str(tmp_path), name="x", task="hi", effort="high")
    assert app.did("space.new")["argv"] == ["codex", "--no-daemon", "-c", "model_reasoning_effort=high", "hi"]
    assert app.labels["t5"] == {"auren.job": "x"}


def test_a_terminal_that_isnt_the_jobs_is_never_ended(app):
    herdr._save_jobs({"old": herdr.Job("old", "tb1", "t5", "/", backend="app")})
    app.terms = {"t5": {"address": "t5", "agent": "bash"}}
    app.labels["t5"] = {}                                  # the user's terminal now has that address
    assert herdr.close_job("old") == "closed old"
    assert not any(c[:2] in (("hc", "kill"), ("hc", "rm")) for c in app.calls)


def test_the_same_name_in_both_needs_the_hint():
    from auren.hands.herdr import Agent
    live = [Agent("review", "codex", "idle", "w1:p1", "/p/voisu", "PROJECTS", "1"),
            Agent("review", "claude", "idle", "t7", "/p/auren", "Auren", "review", backend="app")]
    with pytest.raises(HerdrError) as e:
        herdr.resolve("review", live=live)
    assert e.value.code == "ambiguous"
    assert herdr.resolve("review", hint="Auren", live=live).pane_id == "t7"


def test_an_agent_that_ends_during_its_task_is_reported(app, monkeypatch, tmp_path):
    monkeypatch.setattr("auren.integrations.agent_installed", lambda kind: True)
    app.statuses["t5"] = [(None, 0), ("working", 0), (None, 0)]
    app.foreground["t5"] = ["bash", "claude", "claude", "bash"]      # its shell first, then the agent, then back
    out = herdr.start_agent("claude", str(tmp_path), name="x", task="hi", wait=True, timeout_s=30)
    assert out["status"] == "exited" and out["note"] == "the agent exited"


def test_a_slow_start_is_not_an_exit(app, monkeypatch, tmp_path):
    monkeypatch.setattr("auren.integrations.agent_installed", lambda kind: True)
    monkeypatch.setattr(herdr_app, "wait_ready", lambda address, timeout=30: None)     # nothing reported in time
    app.statuses["t5"] = [(None, 0), (None, 0), ("working", 0), ("idle", 1)]
    app.foreground["t5"] = [None, "bash", "claude"]                    # unknown, its shell still starting, then up
    app.screens["t5"] = ["❯ hi\n● hello"]
    out = herdr.start_agent("claude", str(tmp_path), name="x", task="hi", wait=True, timeout_s=30)
    assert out["status"] == "idle" and out["reply"] == "● hello"


def test_a_job_is_kept_when_its_terminal_cant_be_checked(app, monkeypatch):
    herdr._save_jobs({"a": herdr.Job("a", "tb1", "t5", "/", backend="app")})
    app.terms = {"t5": {"address": "t5", "agent": "bash"}}
    def flaky(*args, **kw):
        if args[0] == "get":
            raise HerdrError("timeout", "hc get took longer than 30s")
        return FakeApp.hc(app, *args, **kw)
    monkeypatch.setattr(herdr_app, "hc", flaky)
    with pytest.raises(HerdrError, match="timeout"):
        herdr.close_job("a")
    assert "a" in herdr._load_jobs()


# --- where, which session, which permissions --------------------------------------------------------------

def test_an_agent_opens_in_the_users_space_and_its_folder(app, monkeypatch, tmp_path):
    monkeypatch.setattr("auren.integrations.agent_installed", lambda kind: True)
    # the space was made from another folder; its terminals are in the project (one is Auren's from before)
    app.spaces = [{"id": "spU", "name": "auren-browser-use", "folder": "/home/u/Projects/auren", "machine": None,
                   "tabs": [{"terminals": [{"terminal": "t1"}, {"terminal": "t2"}]}, {"terminals": [{"terminal": "t3"}]}]}]
    app.terms = {"t1": {"address": "t1", "agent": "bash", "cwd": str(tmp_path)},
                 "t2": {"address": "t2", "agent": "bash", "cwd": "/home/u"},          # started at home, then cd'd
                 "t3": {"address": "t3", "agent": "claude-code", "cwd": "/home/u/Projects/auren"}}
    app.now_in["t2"] = str(tmp_path)
    app.statuses["t6"] = [("idle", 0)]
    out = herdr.start_agent("claude", name="x", space="Auren-Browser-Use", resume=True)
    new = app.did("tab.new")
    assert new["space"] == "spU" and new["folder"] == str(tmp_path) and new["argv"] == ["claude", "--continue"]
    assert app.did("space.new") is None and not herdr_app.SPACE_FILE.exists()     # not taken for Auren's own
    assert out["space"] == "auren-browser-use" and out["resumed"]


def test_a_space_that_isnt_there_opens_nothing(app, monkeypatch, tmp_path):
    monkeypatch.setattr("auren.integrations.agent_installed", lambda kind: True)
    app.spaces = [{"id": "spU", "name": "Socials", "folder": "/", "machine": None}]
    with pytest.raises(HerdrError, match="no space called 'klasp'; spaces: Socials"):
        herdr.start_agent("claude", space="klasp")
    assert app.did("tab.new") is None and app.did("space.new") is None


def test_resume_and_full_access_flags(app, monkeypatch, tmp_path):
    monkeypatch.setattr("auren.integrations.agent_installed", lambda kind: True)
    app.statuses["t5"] = [("idle", 0)]
    herdr.start_agent("codex", str(tmp_path), name="x", resume=True, full_access=True)
    assert app.did("space.new")["argv"] == ["codex", "--no-daemon", "resume", "--last",
                                            "--dangerously-bypass-approvals-and-sandbox"]
    assert herdr.agent_flags("agy", full_access=True)[0] == ["--dangerously-skip-permissions"]
    with pytest.raises(HerdrError, match="as it resumes"):          # its prompt would name the session
        herdr.start_agent("codex", str(tmp_path), resume=True, task="go on")
    with pytest.raises(HerdrError) as e:
        herdr.agent_flags("pi", full_access=True)
    assert e.value.code == "no_full_access"


def test_a_hint_that_is_the_jobs_name_picks_it():
    from auren.hands.herdr import Agent
    live = [Agent(None, "claude", "idle", "t4b", "/p/auren", "auren", "2", backend="app"),
            Agent("auren", "claude", "idle", "t5", "/p/auren", "Auren", "auren", backend="app")]
    assert herdr.resolve("claude", hint="auren", live=live).pane_id == "t5"


def test_full_access_asks_first_unless_the_level_is_full_access(tmp_path, monkeypatch):
    from auren import tools
    started = []
    monkeypatch.setattr(tools, "_start_agent", lambda *a: started.append(a) or "started")
    rt = tools.Runtime(tmp_path / "t.sock")
    rt.new_turn("daemon")
    asked = json.loads(rt.call("daemon", "start_agent", {"kind": "agy", "full_access": True})[0])
    assert asked["status"] == "needs_confirmation" and "full permissions" in asked["ask_user"] and not started
    assert rt.call("daemon", "start_agent", {"kind": "agy"})[0] == "started"           # a normal start asks nothing
    rt.set_level("never")
    assert rt.call("daemon", "start_agent", {"kind": "agy", "full_access": True})[0] == "started"
    assert started[-1][-1] is True


CLAUDE_BYPASS = """ WARNING: Claude Code running in Bypass Permissions mode
 In Bypass Permissions mode, Claude Code will not ask for your approval before running potentially dangerous commands.
 ❯ 1. No, exit
   2. Yes, I accept
 Enter to confirm · Esc to cancel"""


def test_claudes_bypass_warning_is_left_to_the_user(app, monkeypatch, tmp_path):
    monkeypatch.setattr("auren.integrations.agent_installed", lambda kind: True)
    app.statuses["t5"] = [("blocked", 0)]
    app.screens["t5"] = [CLAUDE_BYPASS]
    out = herdr.start_agent("claude", str(tmp_path), name="x", task="fix it", wait=True, full_access=True)
    assert out["status"] == "blocked" and "Bypass Permissions" in out["note"] and out["permissions"]
    assert not any(c[:2] == ("hc", "keys") for c in app.calls) and app.sent == []      # never answered for them


def test_a_task_or_model_is_never_read_as_a_flag(app, monkeypatch, tmp_path):
    monkeypatch.setattr("auren.integrations.agent_installed", lambda kind: True)
    for kw in ({"task": "--dangerously-bypass-approvals-and-sandbox"}, {"task": " -x"}, {"model": "--yolo"}):
        with pytest.raises(HerdrError, match="can't start with '-'"):
            herdr.start_agent("codex" if "task" in kw else "agy", str(tmp_path), **kw)
    assert app.did("space.new") is None


def test_the_bypass_note_says_whether_the_task_still_has_to_be_sent(monkeypatch):
    monkeypatch.setattr(herdr, "_read", lambda pane, lines, backend: CLAUDE_BYPASS)
    assert "wasn't sent" in herdr._asks_to_bypass("w1:p1", "cli", task="fix it")["note"]
    assert "starts once" in herdr._asks_to_bypass("t5", "app")["note"]
    monkeypatch.setattr(herdr, "_read", lambda pane, lines, backend: "❯ ")
    assert herdr._asks_to_bypass("t5", "app") == {}


def test_a_new_core_reusing_a_jobs_address_doesnt_get_its_name(app):
    herdr._save_jobs({"fix-api": herdr.Job("fix-api", "", "t7", "/p", "claude", backend="app")})
    app.terms = {"t7": {"address": "t7", "agent": "claude-code", "cwd": "/p", "status": "idle"}}    # not Auren's
    assert [a.name for a in herdr.agents()] == [None]
    assert herdr.jobs() == [] and herdr._load_jobs() == {}
    with pytest.raises(HerdrError, match="not_ours"):
        herdr.close_job("fix-api")
    assert not any(c[:2] in (("hc", "kill"), ("hc", "rm")) for c in app.calls)


def test_a_job_that_cant_be_checked_is_kept_but_names_nothing(app, monkeypatch):
    herdr._save_jobs({"fix-api": herdr.Job("fix-api", "", "t7", "/p", "claude", backend="app")})
    app.terms = {"t7": {"address": "t7", "agent": "claude-code", "cwd": "/p", "status": "idle"}}
    timeouts = []
    def slow(*args, **kw):
        if args[0] == "get":
            timeouts.append(kw.get("timeout"))
            raise HerdrError("timeout", "hc get took longer than 5s")
        return FakeApp.hc(app, *args, **kw)
    monkeypatch.setattr(herdr_app, "hc", slow)
    assert "fix-api" not in herdr.list_agents()
    assert "fix-api" in herdr._load_jobs() and timeouts == [5]                # one short check per request


def test_a_space_whose_folders_cant_be_read_starts_nothing(app, monkeypatch):
    monkeypatch.setattr("auren.integrations.agent_installed", lambda kind: True)
    app.spaces = [{"id": "spU", "name": "klasp", "folder": "/home/u", "machine": None,
                   "tabs": [{"terminals": [{"terminal": "t1"}]}]}]
    def slow(*args, **kw):
        if args[0] == "get":
            raise HerdrError("timeout", "hc get took longer than 5s")
        return FakeApp.hc(app, *args, **kw)
    monkeypatch.setattr(herdr_app, "hc", slow)
    with pytest.raises(HerdrError, match="timeout"):
        herdr.start_agent("claude", space="klasp")
    assert app.did("tab.new") is None


def test_jobs_kept_while_the_core_cant_list_name_nothing(app, monkeypatch):
    herdr._save_jobs({"fix-api": herdr.Job("fix-api", "", "t7", "/p", "claude", backend="app")})
    app.terms = {"t7": {"address": "t7", "agent": "claude-code", "cwd": "/unrelated", "status": "idle"}}
    monkeypatch.setattr(herdr_app, "live", lambda: None)              # the listing for jobs fails meanwhile
    assert [a.name for a in herdr.agents()] == [None] and "fix-api" in herdr._load_jobs()


# --- told when it finishes (proactive/events.py) ----------------------------------------------------------

def test_finished_app_agents_are_told_without_a_herdr_server(app, monkeypatch):
    from auren.proactive import events
    def no_server(*args, **kw):
        raise HerdrError("server_not_running", "no herdr server")
    monkeypatch.setattr(herdr, "herdr", no_server)
    herdr._save_jobs({"fix": herdr.Job("fix", "", "t5", "/p", "claude", backend="app")})
    app.terms = {"t5": {"address": "t5", "agent": "claude-code", "status": "done"},
                 "t6": {"address": "t6", "agent": "claude-code", "status": "done"}}       # the user's own
    app.labels["t5"] = {"auren.job": "fix"}
    assert events.agent_statuses() == {"t5": "done"}
    app.screens["t5"] = ["❯ fix it\n● fixed"]
    assert events.pane_text("t5") == "❯ fix it\n● fixed"


def test_a_reused_address_is_never_told_as_the_job(app, monkeypatch):
    from auren.proactive import events
    monkeypatch.setattr(herdr, "herdr", lambda *a, **k: (_ for _ in ()).throw(HerdrError("server_not_running", "")))
    herdr._save_jobs({"fix": herdr.Job("fix", "", "t5", "/p", "claude", backend="app")})
    app.terms = {"t5": {"address": "t5", "agent": "claude-code", "status": "done"}}       # a new core's t5
    assert events.agent_statuses() == {}


def test_while_the_apps_core_is_down_a_job_stays_as_it_was(app, monkeypatch, tmp_path):
    from auren.proactive import events
    monkeypatch.setattr(herdr, "herdr", lambda *a, **k: (_ for _ in ()).throw(HerdrError("server_not_running", "")))
    herdr._save_jobs({"fix": herdr.Job("fix", "", "t5", "/p", "claude", backend="app", asked=5.0)})
    monkeypatch.setattr(herdr_app, "running", lambda: False)
    assert events.agent_statuses() == {"t5": "unknown"}
    rec = {"pane_id": "t5", "kind": "claude", "backend": "app", "asked": 5.0, "started": 1.0}
    seen, out = {"fix": "working"}, []
    ev = events.Events(jobs=lambda: {"fix": rec}, statuses=lambda: {"t5": "unknown"}, screen=lambda p: "")
    assert ev._job_events({"fix": ("fix", rec)}, seen, {}, 0.0, 10.0, out) is False
    assert seen == {"fix": "working"} and out == []                  # not taken for gone: told once it's back
    ev.statuses = lambda: {"t5": "done"}
    ev._job_events({"fix": ("fix", rec)}, seen, {}, 0.0, 20.0, out)
    assert len(out) == 1 and "finished" in out[0]["text"]


def test_blindfold_never_opens_the_window_for_a_space(app, monkeypatch, tmp_path):
    monkeypatch.setattr("auren.integrations.agent_installed", lambda kind: True)
    app.window_open = False
    opened = []
    monkeypatch.setattr(herdr_app, "open_window", lambda: opened.append(1) or False)
    with pytest.raises(HerdrError, match="window is closed"):
        herdr.start_agent("claude", space="Socials", show=False)
    assert opened == []


def test_with_herdr_only_no_answer_is_still_no_answer(monkeypatch):
    from auren.proactive import events
    def no_server(*args, **kw):
        raise HerdrError("server_not_running", "no herdr server")
    monkeypatch.setattr(herdr, "herdr", no_server)
    with pytest.raises(HerdrError):                    # conftest: the Herdr app isn't installed
        events.agent_statuses()


def test_a_task_on_the_command_line_is_told_when_no_reply_came_back(app, monkeypatch, tmp_path):
    monkeypatch.setattr("auren.integrations.agent_installed", lambda kind: True)
    app.statuses["t5"] = [("working", 0)]
    herdr.start_agent("claude", str(tmp_path), name="bg", task="fix it")
    assert herdr._load_jobs()["bg"].asked > 0
    herdr_app.SPACE_FILE.unlink()
    app.spaces = []
    app.statuses["t5"] = [("working", 0), ("idle", 1)]
    app.screens["t5"] = ["❯ say pong\n● pong\n❯ "]
    herdr.start_agent("claude", str(tmp_path), name="fg", task="say pong", wait=True, timeout_s=30)
    assert herdr._load_jobs()["fg"].asked == 0                     # its reply was in the answer already


def test_a_jobs_file_being_rewritten_is_read_again_later(app, monkeypatch):
    from auren import phone_server
    from auren.proactive import events
    herdr._save_jobs({"fix": herdr.Job("fix", "", "t5", "/p", "claude", backend="app")})
    real = events.read_jobs
    calls = []
    def flaky():
        calls.append(1)
        if len(calls) > 1:
            raise ValueError("half written")
        return real()
    monkeypatch.setattr(events, "read_jobs", flaky)
    available, rows = phone_server.desk_jobs()
    assert available is False and [r["status"] for r in rows] == ["unknown"]     # not "gone": read again later


def test_a_command_jobs_output_is_read_only_from_its_own_running_terminal(app, monkeypatch):
    from auren.proactive import events
    herdr._save_jobs({"build": herdr.Job("build", "", "t9", "/p", None, backend="app")})
    app.screens["t9"] = ["make\nAUREN_EXIT=0"]
    app.terms = {"t9": {"address": "t9", "agent": "bash"}}
    assert events.pane_text("t9") == ""                                  # not labelled: another's now
    app.labels["t9"] = {"auren.job": "build"}
    assert "AUREN_EXIT=0" in events.pane_text("t9")
    monkeypatch.setattr(herdr_app, "running", lambda: False)
    reads = len([c for c in app.calls if c[:2] == ("hc", "read")])
    with pytest.raises(HerdrError):
        events.pane_text("t9")
    assert len([c for c in app.calls if c[:2] == ("hc", "read")]) == reads     # never starts the core


def test_a_core_that_stops_between_checks_isnt_taken_for_gone(app, monkeypatch):
    from auren.proactive import events
    monkeypatch.setattr(herdr, "herdr", lambda *a, **k: (_ for _ in ()).throw(HerdrError("server_not_running", "")))
    herdr._save_jobs({"fix": herdr.Job("fix", "", "t5", "/p", "claude", backend="app")})
    up = iter([True, False, False])
    monkeypatch.setattr(herdr_app, "running", lambda: next(up))
    assert events.agent_statuses() == {"t5": "unknown"}
