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


def _cmd(route, args="", summary="x"):
    return {"route": route, "args": args, "summary": summary, "sudo": False}


LOOK_COMMANDS = [_cmd("omarchy theme list", "[--folders]"), _cmd("omarchy theme set", "<theme-name>"),
                 _cmd("omarchy theme bg next"), _cmd("omarchy font list"), _cmd("omarchy font set", "<font-name>"),
                 _cmd("omarchy bar", "use <id> | reset | defaults | position [top|bottom|left|right] | "
                                     "background [opaque|glassy|none|cycle] | put <id> [placement] | get <id> <key>"),
                 _cmd("omarchy webapp install", "<name> <url>")]


def _static(commands, themes=("Aether", "Tokyo Night", "Rose Pine"), machine=None):
    s = {"machine": machine or {"omarchy": "4.6.1", "user": "u", "home": "/home/u"},
         "apps": {"apps": [], "webapps": [], "tuis": []}, "shell": {"aliases": [], "functions": []},
         "omarchy_commands": commands}
    if themes is not None:
        s["themes"] = themes
    return s


def _look_line(s):
    lines = [l for l in render.render_static(s).splitlines() if l.startswith("- Look and feel")]
    assert len(lines) <= 1
    return lines[0] if lines else None


def test_the_static_context_names_the_look_and_feel_commands():
    line = _look_line(_static(LOOK_COMMANDS))
    for command in ("`omarchy theme list [--folders]`", "`omarchy theme set <theme-name>`", "`omarchy theme bg next`",
                    "`omarchy font list`", "`omarchy font set <font-name>`", "`omarchy bar position [top|bottom|left|right]`"):
        assert command in line
    assert "omarchy bar use" not in line and "background [" not in line and "put <id>" not in line   # only the position
    assert "omarchy webapp install" not in line                      # only the look-and-feel ones
    assert "run_command" in line and "no lookup" in line
    assert "wallpapers backgrounds" in line and "`omarchy theme bg next` changes the wallpaper" in line
    assert "Aether, Tokyo Night, Rose Pine" in line and 'omarchy theme set "Tokyo Night"' in line
    text = render.render_static(_static(LOOK_COMMANDS))
    assert text.index("How things work here") < text.index("Look and feel") < text.index("The user's shell has")


def test_the_look_and_feel_line_only_names_commands_this_omarchy_has():
    old = _look_line(_static([_cmd("omarchy theme list"), _cmd("omarchy theme set", "<theme-name>")]))
    assert "`omarchy theme set <theme-name>`" in old and "Tokyo Night" in old
    assert "font" not in old and "bar" not in old and "wallpaper" not in old      # no bg next: no wallpaper claim
    fonts_only = _look_line(_static([_cmd("omarchy font list")], themes=["Aether"]))
    assert "`omarchy font list`" in fonts_only and "theme" not in fonts_only      # no theme set: no theme names


def test_the_bar_is_named_only_when_its_route_has_a_position():
    others = [_cmd("omarchy theme set", "<theme-name>")]
    assert "bar" not in _look_line(_static([*others, _cmd("omarchy bar", "use <id> | reset | defaults")]))
    assert "position" not in _look_line(_static([*others, _cmd("omarchy bar", "position")]))
    assert "`omarchy bar position [left|right]`" in _look_line(_static([*others, _cmd("omarchy bar", "position [left|right]")]))


def test_no_look_and_feel_line_without_the_commands():
    assert _look_line(_static([_cmd("omarchy webapp install")])) is None
    assert _look_line(_static([])) is None
    assert _look_line(_static({"error": "RuntimeError: omarchy exited 1"})) is None
    text = render.render_static(_static({"error": "RuntimeError: omarchy exited 1"}))           # and no crash
    assert "Look and feel" not in text and "How things work here" in text


def test_the_look_and_feel_line_copes_with_missing_theme_names():
    for themes in (None, [], {"error": "RuntimeError: omarchy exited 1"}):
        line = _look_line(_static(LOOK_COMMANDS, themes=themes))
        assert "`omarchy theme set <theme-name>`" in line and "Installed themes" not in line


def test_a_mac_gets_no_look_and_feel_line():
    mac = {"macos": "15.1", "user": "u", "home": "/Users/u", "cpu": "M2", "threads": 8, "ram_gb": 16}
    text = render.render_static(_static(LOOK_COMMANDS, machine=mac))
    assert "Look and feel" not in text and "omarchy" not in text.lower()


def test_theme_names_are_capped_at_forty():
    names = [f"Theme {i}" for i in range(55)]
    line = _look_line(_static(LOOK_COMMANDS, themes=names))
    assert "Theme 39" in line and "Theme 40" not in line
    assert "`omarchy theme list` for the rest" in line
    exactly = _look_line(_static(LOOK_COMMANDS, themes=names[:40]))
    assert "Theme 39" in exactly and "for the rest" not in exactly


def test_the_themes_collector_reads_omarchy_theme_list(monkeypatch):
    from auren.profile import collect
    calls = []
    monkeypatch.setattr(collect, "run", lambda cmd, **kw: calls.append(cmd) or "Aether\nCatppuccin Latte\n\nTokyo Night\n")
    assert collect.themes() == ["Aether", "Catppuccin Latte", "Tokyo Night"]
    assert calls == [["omarchy", "theme", "list"]]
    assert "themes" in collect.STATIC

    def boom(cmd, **kw):
        raise RuntimeError("omarchy exited 127")
    monkeypatch.setattr(collect, "run", boom)
    assert "error" in collect.themes()


def test_the_themes_collector_drops_the_star_an_unset_omarchy_path_prints(monkeypatch):
    from auren.profile import collect
    monkeypatch.setattr(collect, "run", lambda cmd, **kw: "*\nAether\n  \nTokyo Night\n")
    assert collect.themes() == ["Aether", "Tokyo Night"]


def test_installing_a_theme_rebuilds_the_cached_static_part():
    from auren import profile
    assert Path.home() / ".config/omarchy/themes" in profile.WATCHED


def test_a_dangling_link_in_a_watched_folder_doesnt_stop_the_fingerprint(tmp_path, monkeypatch):
    import os

    from auren import profile
    themes = tmp_path / "themes"
    themes.mkdir()
    (themes / "gone").symlink_to(tmp_path / "nowhere")                  # a theme link whose target was removed
    (themes / ".hidden").write_text("x")
    kept = themes / "tokyo"
    kept.write_text("x")
    os.utime(kept, (3_000_000_000, 3_000_000_000))
    monkeypatch.setattr(profile, "_watched", lambda: [themes, tmp_path / "missing"])
    assert profile._fingerprint() == {str(themes): 3_000_000_000}


def test_the_rules_say_when_media_is_the_tool_and_when_it_isnt():
    for rules in (prompt.rules(None), prompt.rules(set()), prompt.rules({"herdr", "browser", "screen"})):
        assert "The media tool pauses, resumes, skips and goes back on whichever player is active" in rules
        assert "a browser video included" in rules and "play on its own (meaning continue)" in rules
        # paused music in a music player is resumed; anything else gets a song started; a video is never music
        assert ("if the snapshot's Status line shows music paused in a music player (Spotify), resume it with media; "
                "otherwise start music with spotify_play") in rules
        assert "Never resume a browser video as music." in rules
        assert ("If spotify_play isn't there or can't start anything, say so and ask what they'd like to hear "
                "instead.") in rules
        assert rules.index("To play something in Spotify use spotify_play") < rules.index("The media tool pauses")
        assert rules.index("otherwise start music with spotify_play") < rules.index("Only use installed apps")


def test_the_mac_rules_keep_that_guidance_and_their_own_changes():
    import importlib

    from auren import config
    mac = config.MAC
    config.MAC = True
    try:
        importlib.reload(prompt)
        text = prompt.rules(set())
        assert "(a Mac, macOS)" in text and "On this Mac keyboard shortcuts use Cmd" in text
        assert "resume it with media; otherwise start music with spotify_play" in text
    finally:
        config.MAC = mac
        importlib.reload(prompt)
    assert ("(a Mac, macOS)" in prompt.rules(set())) is mac                  # back as it was for the other tests


def test_the_media_tool_says_it_acts_on_whichever_player_is_active():
    from auren import tools
    doc = " ".join(tools.TOOLS["media"].fn.__doc__.split())
    assert "whichever player is active" in doc and "browser video" in doc
    assert "resumes what is already paused (a paused Spotify track too)" in doc
    assert "can't start music or a named song: for that use spotify_play" in doc
