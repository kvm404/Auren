import pytest

from auren.hands import desktop as d

WINDOWS = [
    {"address": "0x1", "class": "brave-browser", "initialClass": "brave-browser", "title": "GitHub - auren",
     "workspace": {"id": 1, "name": "1"}, "focusHistoryID": 1, "mapped": True},
    {"address": "0x2", "class": "foot", "initialClass": "foot", "title": "arch: PROJECTS",
     "workspace": {"id": -98, "name": "special:scratchpad"}, "focusHistoryID": 0, "mapped": True},
    {"address": "0x3", "class": "Spotify", "initialClass": "Spotify", "title": "Song - Artist",
     "workspace": {"id": 3, "name": "3"}, "focusHistoryID": 2, "mapped": True},
]


class FakeProfile:
    def static(self):
        return {"apps": {
            "apps": [{"name": "Visual Studio Code", "id": "com.microsoft.VSCode", "wmclass": "Code"},
                     {"name": "Obsidian", "id": "md.obsidian.Obsidian"},
                     {"name": "Files", "id": "org.gnome.Nautilus"}],
            "webapps": [{"name": "YT Music", "id": "YT Music", "url": "https://music.youtube.com/"},
                        {"name": "WhatsApp", "id": "WhatsApp", "url": "https://web.whatsapp.com/"}],
            "tuis": [], "not_installed": ["Firefox", "Spotify"]}}


@pytest.fixture(autouse=True)
def fake_windows(monkeypatch):
    monkeypatch.setattr(d, "windows", lambda: WINDOWS)


def test_find_window_by_class_title_and_case():
    assert d.find_window("spotify")["address"] == "0x3"
    assert d.find_window("brave")["address"] == "0x1"
    assert d.find_window("github")["address"] == "0x1"       # title words
    with pytest.raises(d.DesktopError, match="Open windows"):
        d.find_window("discord")


def test_find_app_names_and_spoken_words():
    p = FakeProfile()
    assert d.find_app("VS Code", p)["id"] == "com.microsoft.VSCode"
    assert d.find_app("music", p)["kind"] == "webapp"
    assert d.find_app("obsidian", p)["name"] == "Obsidian"
    assert d.find_app("file manager", p)["name"] == "Files"


def test_find_app_not_installed():
    with pytest.raises(d.DesktopError, match="Firefox is not installed"):
        d.find_app("firefox", FakeProfile())
    with pytest.raises(d.DesktopError, match="no installed app"):
        d.find_app("notion", FakeProfile())


@pytest.mark.parametrize("name", ["Twitter", "X", "x.com", "twitter.com"])
def test_x_never_matches_an_app_starting_with_x(name):
    apps = FakeProfile().static()["apps"]
    apps["apps"].append({"name": "XTerm", "id": "xterm"})
    profile = FakeProfile()
    profile.static = lambda: {"apps": apps}
    with pytest.raises(d.DesktopError, match="no installed app"):
        d.find_app(name, profile)
    apps["webapps"].append({"name": "X", "id": "X", "url": "https://x.com/"})
    assert d.find_app(name, profile)["name"] == "X"


def test_shortcuts_match_the_host_and_keep_youtube_music_separate():
    apps = FakeProfile().static()["apps"]
    apps["webapps"].append({"name": "YouTube", "id": "YouTube", "url": "https://www.youtube.com/"})
    assert d.webapp_for("https://youtube.com/watch?v=1", apps)["name"] == "YouTube"
    assert d.webapp_for("https://music.youtube.com/", apps)["name"] == "YT Music"
    assert d.webapp_for("https://youtube.com.example/?to=www.youtube.com", apps) is None


def test_close_window_reports_when_app_refuses(monkeypatch):
    monkeypatch.setattr(d, "dispatch", lambda lua: None)
    monkeypatch.setattr(d.time, "sleep", lambda s: None)
    out = d.close_window("brave")                       # window list never changes: the app showed a dialog
    assert "still open" in out and "dialog" in out


def test_close_window_confirms_when_gone(monkeypatch):
    calls = {"n": 0}
    def wins():
        calls["n"] += 1
        return WINDOWS if calls["n"] == 1 else [w for w in WINDOWS if w["address"] != "0x1"]
    monkeypatch.setattr(d, "windows", wins)
    monkeypatch.setattr(d, "dispatch", lambda lua: None)
    monkeypatch.setattr(d.time, "sleep", lambda s: None)
    assert d.close_window("brave").startswith("closed brave-browser")


def test_herdr_window_is_the_terminal_herdr_runs_in(monkeypatch):
    wins = [dict(w, pid=p) for w, p in zip(WINDOWS, (100, 200, 300), strict=True)]
    monkeypatch.setattr(d, "windows", lambda: wins)
    monkeypatch.setattr(d, "_herdr_clients", lambda: [202])
    monkeypatch.setattr(d, "_parent", {202: 201, 201: 200, 200: 1}.get)     # foot -> shell -> herdr
    assert d.herdr_window()["address"] == "0x2"
    monkeypatch.setattr(d, "_herdr_clients", lambda: [])
    assert d.herdr_window() is None


def test_herdr_window_with_one_terminal_process_for_all_windows(monkeypatch):
    monkeypatch.setattr(d, "_herdr_clients", lambda: [202])
    monkeypatch.setattr(d, "_parent", {202: 200, 200: 1}.get)
    monkeypatch.setattr(d, "windows", lambda: [dict(w, pid=200) for w in WINDOWS])
    assert d.herdr_window()["address"] == "0x2"           # the one on the scratchpad
    monkeypatch.setattr(d, "windows", lambda: [dict(w, pid=200) for w in WINDOWS if w["address"] != "0x2"])
    assert d.herdr_window() is None                       # can't tell which: don't guess


def test_herdr_clients_skip_the_server_and_one_off_commands(monkeypatch):
    monkeypatch.setattr(d, "sh", lambda cmd, check=True: "4415 /usr/bin/herdr server\n936038 herdr\n"
                                                         "937000 herdr agent list\n938000 herdr --session work\n"
                                                         "939000 herdr session attach work\n")
    assert d._herdr_clients() == [936038, 938000, 939000]


@pytest.mark.parametrize("showing, toggles", [
    ([""], True),                              # hidden: show it
    (["special:scratchpad"], False),           # showing on the focused monitor
    (["", "special:scratchpad"], False),       # showing on another monitor: don't move it
])
def test_show_herdr_opens_the_scratchpad_only_when_hidden(monkeypatch, showing, toggles):
    sent = []
    monkeypatch.setattr(d, "herdr_window", lambda: WINDOWS[1])
    monkeypatch.setattr(d, "monitors", lambda: [{"focused": i == 0, "specialWorkspace": {"name": n}}
                                                for i, n in enumerate(showing)])
    monkeypatch.setattr(d, "dispatch", sent.append)
    assert d.show_herdr()
    assert sent[-1] == 'hl.dsp.focus({ window = "address:0x2" })'
    assert (sent[0] == 'hl.dsp.workspace.toggle_special("scratchpad")') == toggles and len(sent) == 1 + toggles


def test_open_herdr_launches_it_and_waits_for_the_new_window(monkeypatch):
    new = {"address": "0x9", "class": "com.mitchellh.ghostty", "workspace": {"id": 1, "name": "1"}}
    lists = iter([WINDOWS, WINDOWS, WINDOWS + [new]])                      # before, still loading, mapped
    spawned = []
    monkeypatch.setattr(d, "windows", lambda: next(lists))
    monkeypatch.setattr(d, "herdr_is_open", lambda: True)
    monkeypatch.setattr(d, "hide_scratchpad", lambda: False)
    monkeypatch.setattr(d, "spawn", spawned.append)
    monkeypatch.setattr(d.time, "sleep", lambda s: None)
    assert d.open_herdr()["address"] == "0x9"
    assert spawned == [["omarchy-launch-terminal", "herdr"]]


def test_role_words_open_the_users_default_app():
    class WithDefaults(FakeProfile):
        def static(self):
            s = super().static()
            s["apps"]["apps"].append({"name": "Brave", "id": "brave-browser"})
            s["defaults"] = {"browser": "brave-browser", "file_manager": "org.gnome.Nautilus"}
            return s

    assert d.find_app("browser", WithDefaults())["name"] == "Brave"
    assert d.find_app("files", WithDefaults())["name"] == "Files"


@pytest.mark.parametrize("kind", ["rm", "bash", "sh -c", "python3"])
def test_without_herdr_only_coding_agents_open_in_a_terminal(kind, monkeypatch):
    monkeypatch.setattr(d, "terminal_run", lambda *a, **k: pytest.fail("ran a command"))
    with pytest.raises(d.DesktopError, match="isn't a coding agent"):
        d.start_in_terminal(kind, "/tmp", "anything")


def test_a_coding_agent_opens_with_its_own_command(monkeypatch, tmp_path):
    import json

    from auren import integrations
    ran = []
    monkeypatch.setattr(integrations, "agent_installed", lambda kind: True)
    monkeypatch.setattr(d, "terminal_run", lambda line, path, title: ran.append(line) or "Terminal")
    out = json.loads(d.start_in_terminal("cursor", str(tmp_path), "fix the 'tests'"))
    assert out["started"] == "cursor" and ran == ["cursor-agent 'fix the '\"'\"'tests'\"'\"''"]


def test_an_agent_opens_in_omarchys_terminal_in_its_folder(monkeypatch, tmp_path):
    import json

    from auren import integrations
    spawned = []
    monkeypatch.setattr(integrations, "agent_installed", lambda kind: True)
    monkeypatch.setattr(d, "spawn", spawned.append)
    out = json.loads(d.start_in_terminal("cursor", str(tmp_path), "say hi"))
    assert out["where"] == "a new terminal window"
    assert spawned == [["omarchy-launch-terminal", f"--dir={tmp_path}", "-e", "sh", "-c", "cursor-agent 'say hi'"]]


@pytest.mark.parametrize("kind, line", [("opencode", "opencode --prompt 'say hi'"),
                                        ("agy", "agy --prompt-interactive 'say hi'"),
                                        ("opencode", "opencode")])
def test_agents_that_read_a_bare_argument_otherwise_get_the_task_in_a_flag(kind, line, monkeypatch, tmp_path):
    from auren import integrations
    ran = []
    monkeypatch.setattr(integrations, "agent_installed", lambda kind: True)
    monkeypatch.setattr(d, "terminal_run", lambda line, path, title: ran.append(line) or "terminal")
    d.start_in_terminal(kind, str(tmp_path), "say hi" if " " in line else "")
    assert ran == [line]


def test_a_web_app_is_launched_with_its_launchers_own_flags(monkeypatch):
    """The launcher says which browser profile it opens in: dropping that opens the wrong one."""
    spawned = []
    monkeypatch.setattr(d, "spawn", spawned.append)
    monkeypatch.setattr(d, "hide_scratchpad", lambda: False)
    app = {"name": "WhatsApp", "id": "WhatsApp", "url": "https://web.whatsapp.com/", "kind": "webapp"}
    monkeypatch.setattr(d, "find_app", lambda name, profile=None: {**app, "flags": ["--profile-directory=Profile 1"]})
    d.launch_app("whatsapp")
    monkeypatch.setattr(d, "find_app", lambda name, profile=None: app)
    d.launch_app("whatsapp")
    assert spawned == [
        ["omarchy-launch-webapp", "https://web.whatsapp.com/", "--profile-directory=Profile 1"],
        ["omarchy-launch-webapp", "https://web.whatsapp.com/"]]


def test_the_launchers_flags_are_collected_with_its_address(tmp_path, monkeypatch):
    from auren.profile import collect
    (tmp_path / "WhatsApp.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=WhatsApp\n"
        "Exec=omarchy-launch-webapp https://web.whatsapp.com/ --profile-directory=Default\n")
    (tmp_path / "Music.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Music\nExec=omarchy-launch-webapp https://music.example/\n")
    (tmp_path / "Plain.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Plain\nExec=chromium --app=https://plain.example/ --user-data-dir=/x\n")
    monkeypatch.setattr(collect, "DESKTOP_DIRS", [tmp_path])
    web = {a["name"]: a for a in collect.apps()["webapps"]}
    assert web["WhatsApp"]["url"] == "https://web.whatsapp.com/" and web["WhatsApp"]["flags"] == ["--profile-directory=Default"]
    assert "flags" not in web["Music"]
    assert web["Plain"]["flags"] == ["--user-data-dir=/x"]


# --- a new window doesn't go onto a full workspace ------------------------------------------------------------

MAKE_ROOM = d.make_room           # the real one: conftest replaces it in every test
EMPTY = 'hl.dsp.focus({ workspace = "empty" })'


def _win(address, ws="2", cls="foot", title="shell", **more):
    return {"address": address, "class": cls, "initialClass": cls, "title": title, "mapped": True, "floating": False,
            "focusHistoryID": 3, "workspace": {"name": ws}, **more}


class Hypr:
    """Hyprland faked: what is open, which workspace is in front, and (in order) what was dispatched and started."""

    def __init__(self, monkeypatch, *windows, special="", running=()):
        self.windows, self.log, self.running = list(windows), [], set(running)
        monkeypatch.setattr(d, "make_room", MAKE_ROOM)
        monkeypatch.setattr(d, "windows", lambda: list(self.windows))
        monkeypatch.setattr(d, "monitors", lambda: [{"focused": False, "activeWorkspace": {"name": "7"}},
                                                    {"focused": True, "activeWorkspace": {"name": "2"},
                                                     "specialWorkspace": {"name": special}}])
        monkeypatch.setattr(d, "dispatch", lambda lua: self.log.append(lua))
        monkeypatch.setattr(d, "hide_scratchpad", lambda: False)
        monkeypatch.setattr(d, "spawn", lambda cmd: self.log.append(cmd[0]))
        monkeypatch.setattr(d.time, "sleep", lambda s: None)
        from auren.hands import browsers
        monkeypatch.setattr(browsers, "running", lambda kind: kind.key in self.running)
        monkeypatch.setattr(browsers, "default_kind", lambda: browsers.BY_KEY["brave"])
        monkeypatch.setattr(browsers, "command", lambda kind: kind.key)
        d.room_note()


FULL = (_win("0xa"), _win("0xb"))


@pytest.mark.parametrize("windows, switches", [
    ((), False),
    ((_win("0xa"),), False),
    (FULL, True),
    ((*FULL, _win("0xc")), True),
    ((_win("0xa"), _win("0xb", floating=True)), False),           # a floating window takes no tile
    ((_win("0xa"), _win("0xb", mapped=False)), False),
    ((_win("0xa"), _win("0xb", ws="3")), False),                  # another workspace
    ((_win("0xa", ws="7"), _win("0xb", ws="7")), False),          # another monitor's, not the focused one
    ((_win("0xa", fullscreen=2),), True),                         # one window that covers the screen
    ((_win("0xa", fullscreen=1, floating=True),), True),
])
def test_only_a_workspace_with_two_tiled_windows_or_a_full_screen_one_is_full(monkeypatch, windows, switches):
    h = Hypr(monkeypatch, *windows)
    assert d.make_room() is switches
    assert h.log == ([EMPTY] if switches else [])
    assert d.room_note() == ("\n(the workspace was full, so it's on an empty one)" if switches else "")
    assert d.room_note() == ""                                    # said once


def test_with_the_scratchpad_showing_nothing_is_switched(monkeypatch):
    h = Hypr(monkeypatch, *FULL, special="special:scratchpad")    # the window would open in the scratchpad
    d.make_room()
    assert h.log == []


def test_a_hyprland_that_cant_be_asked_switches_nothing_and_fails_nothing(monkeypatch):
    Hypr(monkeypatch, *FULL)
    monkeypatch.setattr(d, "monitors", lambda: (_ for _ in ()).throw(d.DesktopError("no hyprland")))
    d.make_room()
    assert d.room_note() == ""


def test_on_a_mac_there_are_no_workspaces_to_switch(monkeypatch):
    h = Hypr(monkeypatch, *FULL)
    monkeypatch.setattr(d.sys, "platform", "darwin")
    d.make_room()
    assert h.log == []


APPS = {"apps": [{"name": "Obsidian", "id": "md.obsidian.Obsidian"}],
        "webapps": [{"name": "WhatsApp", "id": "WhatsApp", "url": "https://web.whatsapp.com/"},
                    {"name": "YT Music", "id": "YT Music", "url": "https://music.youtube.com/"}],
        "tuis": [{"name": "Btop", "id": "btop", "command": "btop"}]}


def _apps(monkeypatch):
    monkeypatch.setattr(d, "Profile", lambda: type("P", (), {"static": lambda self: {"apps": APPS, "defaults": {}}})())


@pytest.mark.parametrize("app, launcher", [("obsidian", "omarchy-launch-or-focus"),
                                           ("whatsapp", "omarchy-launch-webapp"),
                                           ("btop", "omarchy-launch-or-focus-tui")])
def test_launching_on_a_full_workspace_switches_first_then_starts_the_app(monkeypatch, app, launcher):
    _apps(monkeypatch)
    h = Hypr(monkeypatch, *FULL)
    d.launch_app(app)
    assert h.log == [EMPTY, launcher]


@pytest.mark.parametrize("app, window", [
    ("obsidian", _win("0xc", cls="obsidian")),
    ("obsidian", _win("0xc", cls="x", title="notes - Obsidian")),          # launch-or-focus takes the title too
    ("whatsapp", _win("0xc", ws="3", cls="brave-web.whatsapp.com__-Default", title="(2) chats")),
    ("btop", _win("0xc", cls="org.omarchy.btop")),
    ("yt music", _win("0xc", cls="brave-music.youtube.com__-Default", title="My songs")),   # only the class tells
])
def test_an_app_that_is_open_already_is_only_focused(monkeypatch, app, window):
    _apps(monkeypatch)
    h = Hypr(monkeypatch, *FULL, window)
    d.launch_app(app)
    assert EMPTY not in h.log


def test_launching_x_ignores_a_browser_title_and_focuses_only_the_apps_class(monkeypatch):
    app = {"name": "X", "kind": "webapp", "url": "https://x.com/", "flags": ["--profile-directory=Profile 1"]}
    monkeypatch.setattr(d, "find_app", lambda name: app)
    h = Hypr(monkeypatch, _win("0xb", cls="brave-browser", title="Home / X"),
             _win("0xd", cls="brave-x.com__-Default"))
    d.launch_app("Twitter")
    assert h.log == [EMPTY, "omarchy-launch-webapp"]
    h.windows.append(_win("0xa", initialClass="brave-twitter.com__home-Profile_1"))
    d.launch_app("Twitter")
    assert h.log[-1] == 'hl.dsp.focus({ window = "address:0xa" })'
    d.launch_app("X", "4", follow=False)
    assert h.log[-1] == 'hl.dsp.window.move({ workspace = "4", follow = false, window = "address:0xa" })'


def test_only_the_web_apps_own_new_window_is_moved(monkeypatch):
    _apps(monkeypatch)
    h = Hypr(monkeypatch, *FULL)
    arriving = iter([_win("0xc", cls="brave-browser", title="WhatsApp"), _win("0xd", cls="brave-web.whatsapp.com__-Default")])
    monkeypatch.setattr(d.time, "sleep", lambda s: h.windows.append(next(arriving)))
    d.launch_app("whatsapp", "3")
    assert h.log == ["omarchy-launch-webapp", 'hl.dsp.window.move({ workspace = "3", follow = true, window = "address:0xd" })']


def test_a_named_workspace_is_used_as_before(monkeypatch):
    _apps(monkeypatch)
    h = Hypr(monkeypatch, *FULL)
    monkeypatch.setattr(d, "_wait_new_window", lambda before: _win("0xn"))
    d.launch_app("obsidian", "3")
    assert h.log == ["omarchy-launch-or-focus", 'hl.dsp.window.move({ workspace = "3", follow = true, window = "address:0xn" })']


@pytest.mark.parametrize("said", ["empty", "an empty workspace", "Empty Workspace", "a new workspace"])
def test_an_empty_workspace_can_be_named(monkeypatch, said):
    _apps(monkeypatch)
    h = Hypr(monkeypatch, _win("0xc", cls="obsidian"))
    monkeypatch.setattr(d, "_wait_new_window", lambda before: _win("0xn"))
    d.launch_app("obsidian", said)
    d.move_window("obsidian", said)
    assert [x for x in h.log if "window.move" in x] == [
        'hl.dsp.window.move({ workspace = "empty", follow = true, window = "address:0xn" })',
        'hl.dsp.window.move({ workspace = "empty", follow = false, window = "address:0xc" })']


@pytest.mark.parametrize("args, running, switches", [
    ({"app_mode": True}, ("brave",), True),              # a web-app window is always a new one
    ({"app_mode": True, "browser": "brave"}, ("brave",), True),
    ({}, (), True),                                      # a closed browser opens a window
    ({}, ("brave",), False),                             # a running one a tab
    ({"browser": "chrome"}, ("brave",), True),
    ({"browser": "brave"}, ("brave",), False),
])
def test_opening_an_address_switches_only_when_a_window_is_sure_to_appear(monkeypatch, args, running, switches):
    h = Hypr(monkeypatch, *FULL, running=running)
    d.open_url("example.com", **args)
    assert (h.log[0] == EMPTY) is switches


def test_with_a_default_browser_auren_doesnt_know_a_tab_is_assumed(monkeypatch):
    from auren.hands import browsers
    h = Hypr(monkeypatch, *FULL)
    monkeypatch.setattr(browsers, "default_kind", lambda: None)       # Firefox, say: can't tell if it runs
    d.open_url("example.com")
    assert EMPTY not in h.log


def test_opening_a_file_never_switches(monkeypatch, tmp_path):
    h = Hypr(monkeypatch, *FULL)
    d.open_path(str(tmp_path))
    assert h.log == ["xdg-open"]


@pytest.mark.parametrize("url, running, switches", [(None, ("brave",), True), (None, (), True),
                                                     ("https://x.example/", ("brave",), False),
                                                     ("https://x.example/", (), True)])
def test_the_browser_auren_starts_for_its_tools_gets_room_too(monkeypatch, url, running, switches):
    from auren.hands import browsers, obu
    h = Hypr(monkeypatch, *FULL, running=running)
    monkeypatch.setattr(obu.shutil, "which", lambda cmd: None)
    obu.open_in(browsers.BY_KEY["brave"], None, url)
    assert h.log == ([EMPTY, "brave"] if switches else ["brave"])


def test_a_new_terminal_window_gets_room(monkeypatch, tmp_path):
    from auren import integrations
    from auren.hands import herdr
    h = Hypr(monkeypatch, *FULL)
    monkeypatch.setattr(integrations, "agent_installed", lambda kind: True)
    monkeypatch.setattr(herdr, "trust_folder", lambda kind, path: None)
    d.start_in_terminal("claude", str(tmp_path))
    assert h.log == [EMPTY, "omarchy-launch-terminal"]


def test_herdrs_window_and_the_herdr_apps_get_room_when_they_are_opened(monkeypatch):
    h = Hypr(monkeypatch, *FULL)
    monkeypatch.setattr(d, "herdr_is_open", lambda: True)
    d.open_herdr(timeout=0)
    d.open_herdr_app()
    assert h.log[:2] == [EMPTY, "omarchy-launch-terminal"] and h.log[2] == EMPTY and h.log[3] in ("uwsm-app", "systemd-run")


def test_spotifys_windows_get_room_too(monkeypatch):
    from auren.hands import spotify
    h = Hypr(monkeypatch, *FULL)
    monkeypatch.setattr(spotify, "_entries", lambda: ({"id": "spotify"}, {"url": "https://open.spotify.com/"}))
    spotify._start_app()
    monkeypatch.setattr(spotify.time, "sleep", lambda s: None)
    with pytest.raises(spotify.SpotifyError):
        spotify._web_open()
    assert h.log == [EMPTY, "uwsm-app", EMPTY, "omarchy-launch-webapp"]


def test_a_tools_result_says_the_window_went_to_an_empty_workspace(monkeypatch, tmp_path):
    from auren import tools
    _apps(monkeypatch)
    Hypr(monkeypatch, *FULL)
    rt = tools.Runtime(tmp_path / "t.sock")
    rt.new_turn("daemon")
    out = rt.call("daemon", "launch_app", {"app": "obsidian"})[0]
    assert out == "opened Obsidian\n(the workspace was full, so it's on an empty one)"
    assert "empty" not in rt.call("daemon", "open_path", {"path": str(tmp_path)})[0]


def test_an_approved_action_that_switched_says_so_to_the_brain(monkeypatch, tmp_path):
    from auren import tools
    Hypr(monkeypatch, *FULL)
    rt = tools.Runtime(tmp_path / "t.sock")
    rt.new_turn("daemon")
    rt.confirmations.request("daemon", 1, "Open it?", lambda: (d.make_room(), '{"exit_code": 1}')[1],
                             kinds={"window"}, say=lambda r: "Done.")
    rt.confirmations.request("daemon", 1, "Open that too?", lambda: (d.make_room(), "opened")[1], kinds={"window"},
                             say=lambda r: "Done.")
    rt.new_turn("daemon", same_task=True)
    [failed] = rt.answer("daemon", True)
    assert not failed.ok and "on an empty one" in failed.result           # still read as the failure it is
    rt.confirmations.request("daemon", 2, "Open it?", lambda: (d.make_room(), "opened")[1], say=lambda r: "Done.")
    rt.new_turn("daemon", same_task=True)
    [done] = rt.answer("daemon", True)
    assert done.ok and "on an empty one" in done.result and done.say is None


def test_media_the_player_cant_do_is_an_error_even_though_the_command_exits_cleanly(monkeypatch):
    """The shell's media service answers "unhandled" (exit 0) when the player has no such control."""
    calls, reply = [], ["unhandled\n"]

    def sh(cmd, **kw):
        calls.append(cmd)
        return '{"hasPlayer": true, "identity": "Brave"}' if cmd[2] == "status" else reply[0]

    monkeypatch.setattr(d, "sh", sh)
    assert d.media("next") == "error: the player can't next"
    reply[0] = "  Unhandled \n"
    assert d.media("pause") == "error: the player can't pause"
    reply[0] = "ok\n"
    assert d.media("play_pause") == "playPause sent to Brave"
    assert calls[1] == ["omarchy-shell", "media", "next"] and calls[-1] == ["omarchy-shell", "media", "playPause"]


def test_set_volume_rounds_the_level_it_starts_from(monkeypatch):
    """0.29 is 28.999999999999996 as a float: truncated, it was 28, and setting 30 stepped +2 to land on 31."""
    calls = []

    def sh(cmd, **kw):
        calls.append(cmd)
        return "Volume: 0.29\n"

    monkeypatch.setattr(d, "sh", sh)
    assert d.volume("set", 30) == "volume volume: 0.29"
    assert ["omarchy-audio-output-volume", "+1"] in calls


def test_a_browser_auren_started_for_a_url_taking_focus_isnt_the_user_moving(monkeypatch):
    h = Hypr(monkeypatch, _win("0xa", ws="5", cls="brave-browser", title="Example - Brave"))
    here = ["2"]
    monkeypatch.setattr(d, "monitors", lambda: [{"focused": True, "activeWorkspace": {"name": here[0]}}])
    monkeypatch.setattr(d.screen, "active_window", lambda: "0xa")
    view = d.View(here="2")
    token = d.view.set(view)
    try:
        d.open_url("example.com")
        here[0] = "5"                   # the browser takes focus after the launcher has returned
        assert view.may_show() and view.here == "5"
    finally:
        d.view.reset(token)
    assert h.log


def test_focusing_an_open_web_app_comes_out_from_under_the_scratchpad(monkeypatch):
    Hypr(monkeypatch, _win("0xa", cls="chrome-x.com__-Default", title="Home / X"))
    order = []
    monkeypatch.setattr(d, "hide_scratchpad", lambda: order.append("hide") or True)
    monkeypatch.setattr(d, "show_window", lambda w: order.append("show"))
    monkeypatch.setattr(d, "find_app", lambda name: {"name": "X", "kind": "webapp", "url": "https://x.com/"})
    d.launch_app("x")
    assert order == ["hide", "show"]


def test_twitter_names_no_window_just_for_an_x_in_its_title(monkeypatch):
    Hypr(monkeypatch, _win("0xa", cls="imv", title="plan 1920 x 1080.png"))
    with pytest.raises(d.DesktopError, match="no window matches"):
        d.find_window("twitter")


def test_a_launch_explains_the_focus_moving_for_a_few_seconds_only(monkeypatch):
    Hypr(monkeypatch, _win("0xa", ws="5", cls="brave-browser"))
    here, now = ["2"], [100.0]
    monkeypatch.setattr(d, "monitors", lambda: [{"focused": True, "activeWorkspace": {"name": here[0]}}])
    monkeypatch.setattr(d.screen, "active_window", lambda: "0xa")
    monkeypatch.setattr(d.time, "monotonic", lambda: now[0])
    view = d.View(here="2")
    token = d.view.set(view)
    try:
        d.moved({"kind": "app", "name": "brave"})
        here[0], now[0] = "5", 160.0                # a minute later they go to their own browser window
        assert not view.may_show()
    finally:
        d.view.reset(token)
