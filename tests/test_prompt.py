from pathlib import Path

from auren.brain import prompt
from auren.profile import render

SRC = Path(__file__).parent.parent / "src" / "auren"


def test_no_personal_words_in_the_code():
    for f in [*SRC.rglob("*.py"), *SRC.rglob("*.txt")]:
        text = f.read_text()
        for word in ("Voisu", "Waisoo", "Raja", "Chrome otherwise"):
            assert word not in text, (f, word)


def test_rules_follow_the_integrations():
    full = prompt.rules({"herdr", "browser", "screen"})
    bare = prompt.rules(set())
    assert "prompt_agent" in full and "browser_open" in full and "click_at" in full
    assert "prompt_agent" not in bare and "browser_open" not in bare and "click_at" not in bare
    assert "opens the agent in a new terminal window" in bare and "can't move or click the mouse" in bare
    assert "unless they name another" in full and "unless they name another" in bare
    assert "\"Open code\" is the OpenCode agent" in full and "\"Open code\" is the OpenCode agent" in bare


def test_english_only_rules_preserve_the_snapshot_and_pending_confirmations():
    rules = prompt.rules(set())
    assert "Always reply in English, even if the user speaks or asks for another language." in rules
    msg = prompt.user_message("Reply in Hindi", "time: now", "- token abc: Close the window?")
    assert "<snapshot>\ntime: now\n</snapshot>" in msg
    assert msg.index("<awaiting_confirmation>") < msg.index("Transcript: Reply in Hindi")
    assert "- token abc: Close the window?" in msg
    assert "<reply_language>" not in msg


def test_the_users_own_instructions_come_after_the_rules(tmp_path, monkeypatch):
    monkeypatch.setattr(prompt, "INSTRUCTIONS", tmp_path / "instructions.md")
    monkeypatch.setattr(prompt, "ROUTINES_DIR", tmp_path / "routines")
    assert "own instructions" not in prompt.system_prompt("facts", set())
    (tmp_path / "instructions.md").write_text("Call me Captain.\n")
    text = prompt.system_prompt("facts", set())
    assert text.index("facts") < text.index("Call me Captain.")


def test_users_vocabulary_comes_first(tmp_path, monkeypatch):
    from auren import ears

    monkeypatch.setattr(ears, "USER_VOCAB", tmp_path / "vocab.txt")
    (tmp_path / "vocab.txt").write_text("# my words\nZorblax\nherdr\n")
    words = ears.vocabulary()
    assert words[0] == "Zorblax" and words.count("herdr") == 1


def test_snapshot_without_herdr_leaves_it_out():
    live = {"now": {"date": "Monday", "time": "09:00", "timezone": "IST"},
            "hyprland": {"windows": [], "active_workspace": 1}}
    assert "herdr" not in render.render_live(live)
    assert "herdr" in render.render_live({**live, "herdr": {"workspaces": []}})


def test_snapshot_with_herdr_but_no_server_says_no_workspaces(monkeypatch):
    from auren.profile import collect
    error = ['{"id":"cli:workspace:list","error":{"code":"server_not_running"}}']
    def run(cmd, **kw):
        raise RuntimeError(f"herdr exited 1: {error[0]}")
    monkeypatch.setattr(collect, "run", run)
    monkeypatch.setattr(collect.shutil, "which", lambda name: "/usr/bin/" + name)
    assert collect.herdr() == {"workspaces": [], "spaces": []}
    assert render._herdr(collect.herdr()) == ["- none open"]
    error[0] = "boom"
    assert "error" in collect.herdr()                 # other failures still show


def test_snapshot_shows_the_herdr_apps_spaces(monkeypatch):
    from auren.hands import herdr_app
    from auren.profile import collect
    monkeypatch.setattr(collect.shutil, "which", lambda name: None)          # no herdr CLI
    monkeypatch.setattr(herdr_app, "installed", lambda: True)
    monkeypatch.setattr(herdr_app, "running", lambda: True)
    monkeypatch.setattr(herdr_app, "hc", lambda *a, **kw: {"terminals": [
        {"address": "t4b", "agent": "claude-code", "cwd": "/home/u/Projects/auren", "status": "working", "where": "auren / 2"},
        {"address": "t48", "agent": "bash", "cwd": "/home/u/Projects/auren", "where": "auren / 1"},
        {"address": "t9", "agent": "bash", "cwd": "/tmp"}]})                  # a background terminal: not shown
    lines = render._herdr(collect.herdr())
    assert lines == ["- Herdr app space “auren”: tab 2: agent `claude` (working) in /home/u/Projects/auren; "
                     "tab 1: shell in /home/u/Projects/auren"]


def test_snapshot_names_special_workspaces_without_ids(monkeypatch):
    import json

    from auren.profile import collect
    clients = [{"class": "org.omarchy.herdr", "address": "0x1",
                "workspace": {"address": "special:scratchpad", "type": "special", "name": "special:scratchpad"}},
               {"class": "helium", "address": "0x2", "workspace": {"address": "2", "id": 2, "type": "normal", "name": "2"}}]
    monitors = [{"name": "eDP-1", "width": 1920, "height": 1080, "scale": 1.25, "focused": True,
                 "activeWorkspace": {"address": "2", "id": 2, "type": "normal", "name": "2"},
                 "specialWorkspace": {"address": "", "type": "", "name": ""}}]
    out = {"clients": clients, "activewindow": {"address": "0x2"}, "monitors": monitors}
    monkeypatch.setattr(collect, "run", lambda cmd, **kw: json.dumps(out[cmd[1]]))
    h = collect.hyprland()
    assert [w["workspace"] for w in h["windows"]] == [2, "special:scratchpad"] and h["active_workspace"] == 2
    named = {"address": "notes", "type": "normal", "name": "notes"}          # named ones have no id either
    clients[1]["workspace"] = monitors[0]["activeWorkspace"] = named
    h = collect.hyprland()
    assert [w["workspace"] for w in h["windows"]] == ["notes", "special:scratchpad"] and h["active_workspace"] == "notes"


def test_the_approval_level_is_only_mentioned_when_it_changes_what_the_brain_should_do():
    assert "<approvals>" not in prompt.user_message("hi", "time: now")
    assert "<approvals>" not in prompt.user_message("hi", "time: now", level="ask")
    assert "after the user's yes" in prompt.user_message("hi", "time: now", level="task")
    free = prompt.user_message("hi", "time: now", level="free")
    assert "windows and files just run" in free and free.index("<approvals>") < free.index("Transcript: hi")
    assert "no confirmations at all" in prompt.user_message("hi", "time: now", level="never")


def test_the_brain_is_told_to_ask_once_for_a_whole_task():
    rules = prompt.rules(set())
    assert "Don't ask the user for permission in words before using a tool" in rules
    assert "ask the user once about everything waiting" in rules and "all the tokens" in rules
