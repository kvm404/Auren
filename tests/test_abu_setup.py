"""Setting up abu on a new Linux install (hands/abu_setup.py). No real abu, browser or download is used."""

import hashlib
import io
import json
import subprocess
import tarfile
from pathlib import Path

import pytest

from auren import browser_cli, config, doctor, integrations, settings, setup, tools
from auren.hands import abu, abu_client, abu_setup, browsers, desktop, obu

BRAVE = browsers.BY_KEY["brave"]


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    """A new x86_64 Linux machine with Brave, neither abu nor Open Browser Use, and a fake `abu`: `calls`
    records what it was run with, `loaded` is what its doctor says about the extension."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    monkeypatch.setattr(config, "DATA_HOME", tmp_path / "data" / "auren")
    monkeypatch.setattr(abu_setup, "_data_home", lambda: tmp_path / "data" / "auren")
    brave = tmp_path / "config" / "BraveSoftware" / "Brave-Browser"
    (brave / "Default").mkdir(parents=True)
    (brave / "Local State").write_text(json.dumps({"profile": {"last_used": "Default",
                                                               "info_cache": {"Default": {"name": "Me"}}}}))
    st = {"calls": [], "path": {}, "version": abu_setup.VERSION, "setup_fails": "", "loaded": "not_loaded", "spawned": [],
          "brave": brave}

    def run(binary, *args, timeout=30):
        st["calls"].append((binary, *args))
        if args == ("--version",):
            return 0, f"abu {st['version']}\n", ""
        if args[0] == "setup":
            if st["setup_fails"]:
                return 1, "", st["setup_fails"]
            manifest = abu_setup.manifest_path(BRAVE)
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text(json.dumps({"path": binary}))
            return 0, "", ""
        profiles = [{"name": "Me", "extension": st["loaded"]}]
        return 1, json.dumps({"browsers": [{"key": "brave", "profiles": profiles}]}), ""

    monkeypatch.setattr(abu_setup, "_run", run)
    monkeypatch.setattr(abu_setup.shutil, "which", lambda cmd, *a, **k: st["path"].get(cmd))
    monkeypatch.setattr(abu_setup.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(obu, "cli", lambda: None)
    monkeypatch.setattr(obu, "connections", lambda fresh=False: [])
    monkeypatch.setattr(abu_client, "connections", lambda: [])
    monkeypatch.setattr(browsers, "installed", lambda kind: kind == BRAVE)
    monkeypatch.setattr(browsers, "default_kind", lambda: BRAVE)
    monkeypatch.setattr(browsers, "running", lambda kind: True)
    monkeypatch.setattr(browsers, "command", lambda kind: kind.commands[0])
    monkeypatch.setattr(browsers, "flatpak", lambda kind: False)
    monkeypatch.setattr(desktop, "hide_scratchpad", lambda: False)
    monkeypatch.setattr(desktop, "spawn", lambda cmd: st["spawned"].append(cmd))
    return st


def release(monkeypatch, content=b"#!/bin/sh\n", digest=None):
    """A fake release tarball at the pinned URL."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo(f"abu-v{abu_setup.VERSION}-x86_64-linux/abu")
        info.size = len(content)
        tar.addfile(info, io.BytesIO(content))
    fetched = []
    monkeypatch.setattr(obu, "_fetch", lambda url: fetched.append(url) or buf.getvalue())
    monkeypatch.setattr(abu_setup, "SHA256", digest or hashlib.sha256(buf.getvalue()).hexdigest())
    return fetched


def config_says(text):
    settings.CONFIG_FILE.write_text(text)


def test_abu_is_for_new_x86_64_linux_installs_only(fresh, monkeypatch):
    assert abu_setup.wanted()
    monkeypatch.setattr(obu, "set_up_somewhere", lambda: True)              # it works already: kept
    assert not abu_setup.wanted()
    config_says('[browser]\nuse = "abu"\n')
    assert abu_setup.wanted()
    config_says("")
    monkeypatch.setattr(obu, "set_up_somewhere", lambda: False)
    own = obu.own_binary()                                                  # Auren installed it once: kept
    own.parent.mkdir(parents=True)
    own.write_text("")
    own.chmod(0o755)
    assert not abu_setup.wanted()
    own.unlink()
    settings.set_value("browser.use", "obu")                                # asked for
    assert not abu_setup.wanted()
    config_says("")
    monkeypatch.setattr(abu_setup.platform, "machine", lambda: "aarch64")    # no abu release
    assert not abu_setup.wanted()
    monkeypatch.setattr(abu_setup.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(abu_setup.sys, "platform", "darwin")
    assert not abu_setup.wanted()


def test_setup_downloads_registers_opens_the_store_and_switches_to_abu(fresh, monkeypatch):
    fetched = release(monkeypatch)
    result = abu_setup.setup(BRAVE)
    own = str(abu_setup.own_binary())
    v = abu_setup.VERSION
    assert fetched == [f"https://github.com/kvm404/auren-browser-use/releases/download/v{v}/"
                       f"abu-v{v}-x86_64-linux.tar.gz"]
    assert (own, "setup", "brave", "--no-open") in fresh["calls"]
    assert fresh["spawned"] == [["brave", abu_setup.STORE_URL]] and result.opened_store and not result.loaded
    assert settings.current()["browser.use"] == "abu"
    assert abu_setup.not_set_up(BRAVE) == "the abu extension isn't added in Brave"
    assert not setup.browser_ready()
    fresh["loaded"] = "loaded_from_store"
    assert abu_setup.not_set_up(BRAVE) is None and setup.browser_ready()


def test_a_download_with_the_wrong_checksum_is_not_installed(fresh, monkeypatch):
    release(monkeypatch, digest="0" * 64)
    with pytest.raises(obu.SetupError, match="checksum"):
        abu_setup.setup(BRAVE)
    assert not abu_setup.own_binary().exists() and settings.current()["browser.use"] == "obu"


def test_an_abu_on_path_is_used_and_not_downloaded(fresh, monkeypatch):
    fetched = release(monkeypatch)
    fresh["path"]["abu"] = "/bin/sh"
    fresh["loaded"] = "loaded"
    result = abu_setup.setup(BRAVE)
    assert fetched == [] and result.binary == "/bin/sh" and result.loaded
    assert fresh["spawned"] == []                       # the extension is there: no store page


def test_an_abu_on_path_older_than_the_pin_is_the_users_to_update(fresh, monkeypatch):
    fetched = release(monkeypatch)
    fresh["path"]["abu"], fresh["version"] = "/usr/bin/abu", "0.1.0"
    with pytest.raises(obu.SetupError, match=r"abu 0\.1\.0.*update it"):
        abu_setup.setup(BRAVE)
    assert fetched == [] and not any(c[1] == "setup" for c in fresh["calls"])


def test_a_failed_registration_leaves_browser_use_alone(fresh):
    fresh["path"]["abu"], fresh["setup_fails"] = "/usr/bin/abu", "Brave: not registered, starts another program"
    with pytest.raises(obu.SetupError, match="starts another program"):
        abu_setup.setup(BRAVE)
    assert settings.current()["browser.use"] == "obu" and fresh["spawned"] == []


@pytest.mark.parametrize("target", ["auren's own", "gone"])
def test_an_old_host_entry_is_removed_and_written_again_without_force(fresh, monkeypatch, target):
    fresh["path"]["abu"] = "/bin/sh"                          # any program that exists
    manifest = abu_setup.manifest_path(BRAVE)
    manifest.parent.mkdir(parents=True)
    old = str(abu_setup.own_binary()) if target == "auren's own" else "/gone/abu"
    manifest.write_text(json.dumps({"path": old}))
    before, run = [], abu_setup._run
    monkeypatch.setattr(abu_setup, "_run", lambda b, *a, **k: before.append(manifest.exists()) or run(b, *a, **k))
    abu_setup.setup(BRAVE, open_store=False)
    assert ("/bin/sh", "setup", "brave", "--no-open") in fresh["calls"]
    assert False in before and abu_setup.host_of(BRAVE) == Path("/bin/sh")
    assert settings.current()["browser.use"] == "abu"


def test_someone_elses_working_host_entry_is_left_alone(fresh):
    fresh["path"]["abu"], fresh["setup_fails"] = "/bin/sh", "Brave: not registered, starts another program"
    manifest = abu_setup.manifest_path(BRAVE)
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"path": "/bin/true"}))
    with pytest.raises(obu.SetupError, match="starts another program"):
        abu_setup.setup(BRAVE, open_store=False)
    assert abu_setup.host_of(BRAVE) == Path("/bin/true")


def test_an_open_browser_use_manifest_keeps_an_install_on_it(fresh):
    assert abu_setup.wanted()
    manifest = obu.manifest_path(BRAVE)                       # its program is gone: broken, but still theirs
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({"path": "/gone/obu"}))
    assert not abu_setup.wanted()


def test_nothing_is_switched_unless_abu_registered(fresh):
    fresh["path"]["abu"] = "/gone/abu"                        # its entry names a program that isn't there
    with pytest.raises(obu.SetupError, match="didn't register"):
        abu_setup.setup(BRAVE, open_store=False)
    assert settings.current()["browser.use"] == "obu"


def test_a_config_with_a_mistake_is_not_reported_as_switched(fresh):
    fresh["path"]["abu"] = "/bin/sh"
    config_says("[browser\n")
    with pytest.raises(obu.SetupError, match="couldn't be saved"):
        abu_setup.setup(BRAVE, open_store=False)


def test_with_nothing_connected_the_browser_abu_is_registered_with_is_started(fresh, monkeypatch):
    other = next(k for k in browsers.KINDS if k != BRAVE)
    monkeypatch.setattr(browsers, "installed", lambda kind: kind in (BRAVE, other))
    monkeypatch.setattr(browsers, "default_kind", lambda: None)              # Firefox
    assert abu._startable() is None
    monkeypatch.setattr(abu_setup, "registered", lambda kind: kind == BRAVE)
    assert abu._startable() == BRAVE
    monkeypatch.setattr(browsers, "default_kind", lambda: other)             # a default abu isn't set up in
    assert abu._startable() == BRAVE
    monkeypatch.setattr(abu_setup, "registered", lambda kind: True)
    assert abu._startable() == other


def test_auren_browser_setup_and_status_on_a_new_install(fresh, monkeypatch, capsys):
    release(monkeypatch)
    assert browser_cli.main(["setup", "brave", "--yes", "--wait", "0"]) == 0
    out = capsys.readouterr().out
    assert f"downloads abu {abu_setup.VERSION}" in out and abu_setup.STORE_URL in out and "Open Browser Use" not in out
    integrations._cache.clear()
    assert browser_cli.main([]) == 1
    out = capsys.readouterr().out
    assert "abu: " in out and "host registered · extension not installed" in out
    assert "not set up (the abu extension isn't added in Brave)" in out


def waiting_text(capsys, *args):
    """What `auren browser setup` prints up to the wait, and after it."""
    assert browser_cli.main(["setup", "brave", "--yes", "--wait", "0.01", *args]) == 1
    before, after = capsys.readouterr().out.split("Waiting up to")
    return before, after


def test_the_link_shows_while_setup_waits_not_only_after(fresh, monkeypatch, capsys):
    release(monkeypatch)
    before, after = waiting_text(capsys)
    assert fresh["spawned"] == [["brave", abu_setup.STORE_URL]]
    assert "Opening the Auren Browser Use extension in Brave" in before and abu_setup.STORE_URL in before
    assert "isn't added yet" in after and abu_setup.STORE_URL in after
    before, _ = waiting_text(capsys, "--no-open")
    assert len(fresh["spawned"]) == 1 and "Opening" not in before and abu_setup.STORE_URL in before


def test_a_browser_that_doesnt_start_leaves_the_link(fresh, monkeypatch, capsys):
    release(monkeypatch)

    def fails(args):
        raise OSError("no such program")
    monkeypatch.setattr(desktop, "spawn", fails)
    before, _ = waiting_text(capsys)
    assert "Opening" not in before and "Add the Auren Browser Use extension yourself" in before
    assert abu_setup.STORE_URL in before


@pytest.mark.parametrize("error", [desktop.DesktopError("hyprctl failed"), subprocess.TimeoutExpired("hyprctl", 10)])
def test_without_hyprland_the_page_opens_all_the_same(fresh, monkeypatch, error):
    release(monkeypatch)

    def fails():
        raise error
    monkeypatch.setattr(desktop, "hide_scratchpad", fails)
    assert abu_setup.setup(BRAVE).opened_store and fresh["spawned"] == [["brave", abu_setup.STORE_URL]]


def test_without_a_wait_setup_still_says_how_to_add_it(fresh, monkeypatch, capsys):
    release(monkeypatch)
    assert browser_cli.main(["setup", "brave", "--yes", "--wait", "0"]) == 0
    out = capsys.readouterr().out
    assert "Opening the Auren Browser Use extension in Brave" in out and out.count(abu_setup.STORE_URL) == 1


@pytest.mark.parametrize("running, says", [(True, "restart Brave"), (False, "open Brave")])
def test_an_extension_that_isnt_connected_is_told_apart_by_the_browser_running(fresh, monkeypatch, capsys, running, says):
    release(monkeypatch)
    monkeypatch.setattr(abu_setup, "loaded_profiles", lambda kind: ["Me"])
    monkeypatch.setattr(browsers, "running", lambda kind: running)
    before, after = waiting_text(capsys)
    assert says in before and says in after and fresh["spawned"] == []


def test_open_browser_use_also_leaves_the_link_when_the_browser_doesnt_start(fresh, monkeypatch):
    monkeypatch.setattr(obu, "install_binary", lambda: Path("/obu"))
    monkeypatch.setattr(obu, "register", lambda kind, binary: [])
    monkeypatch.setattr(obu, "connections", lambda *a, **k: [])
    monkeypatch.setattr(obu, "with_extension", lambda kind: [])

    def fails(args):
        raise OSError("no such program")
    monkeypatch.setattr(desktop, "spawn", fails)
    assert not obu.setup(BRAVE).opened_store


def test_a_connected_extension_is_never_called_not_installed(fresh, monkeypatch, capsys):
    release(monkeypatch)
    abu_setup.setup(BRAVE, open_store=False)
    host = abu_client.Host("k", "brave", "Brave", "Default", "Me", "", "/udd", True, 1, "/sock")
    monkeypatch.setattr(abu_client, "connections", lambda *a, **k: [host])
    browser_cli.main([])
    out = capsys.readouterr().out
    assert "connected: Me" in out and "not installed" not in out


def test_with_several_profiles_setup_says_which_one_to_add_it_in(fresh, monkeypatch, capsys):
    release(monkeypatch)
    assert browser_cli.main(["setup", "brave", "--yes", "--wait", "0.01"]) == 1
    assert "several profiles" not in capsys.readouterr().out
    brave = fresh["brave"]
    (brave / "Profile 2").mkdir()
    (brave / "Local State").write_text(json.dumps({"profile": {"last_used": "Default", "info_cache": {
        "Default": {"name": "Me"}, "Profile 2": {"name": "Work"}}}}))
    assert browser_cli.main(["setup", "brave", "--yes", "--wait", "0.01"]) == 1
    out = capsys.readouterr().out
    assert "Brave has several profiles" in out


@pytest.fixture
def on_obu(fresh, monkeypatch):
    """Someone whose browser tools run on Open Browser Use, in Brave's profile Work; `there` is where abu's
    extension is connected."""
    work = obu.Profile(BRAVE, "Profile 2", "Work")
    there = []
    monkeypatch.setattr(obu, "set_up_somewhere", lambda: True)
    monkeypatch.setattr(obu, "choose", lambda *a, **k: obu.Target(BRAVE, work))
    monkeypatch.setattr(obu, "not_set_up", lambda *a: None)
    monkeypatch.setattr(abu_client, "connections", lambda *a, **k: [
        abu_client.Host("k", "brave", "Brave", d, n, "", "/udd", n != "Other", 1, "/sock") for d, n in there])
    release(monkeypatch)
    return there


def browser_use():
    return settings.current()["browser.use"]


def steps(capsys):
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def test_the_switch_is_offered_only_to_people_on_open_browser_use(on_obu, monkeypatch, capsys):
    def offered():
        assert browser_cli.main(["switch", "--check", "--json"]) == 0
        return steps(capsys)
    assert offered() == [{"offer": True, "browser": "Brave"}]
    for key, value in (("browser.use", "abu"), ("browser.use", "obu"), ("integrations.browser", False)):
        before = settings.current()[key]
        settings.save({key: value})                 # on abu, back on the old one by choice, tools turned off
        assert offered() == [{"offer": False, "browser": ""}]
        settings.CONFIG_FILE.unlink()
        assert settings.current()[key] == before
    monkeypatch.setattr(obu, "set_up_somewhere", lambda: False)
    assert offered() == [{"offer": False, "browser": ""}]
    monkeypatch.setattr(obu, "set_up_somewhere", lambda: True)
    monkeypatch.setattr(obu, "not_set_up", lambda *a: "no extension")       # set up, but not where they work
    assert offered() == [{"offer": False, "browser": ""}]
    monkeypatch.setattr(obu, "not_set_up", lambda *a: None)
    monkeypatch.setattr(abu_setup, "supported", lambda: False)      # a Mac
    assert offered() == [{"offer": False, "browser": ""}]


def test_the_old_extension_stays_in_use_until_the_new_one_connects(on_obu, fresh, capsys):
    on_obu.append(("Default", "Me"))                # abu is connected, but not in the profile Auren works in,
    on_obu.append(("Profile 2", "Other"))           # nor in this one of a browser with its own data folder
    assert browser_cli.main(["switch", "--json", "--wait", "0.01"]) == 1
    said = steps(capsys)
    assert [s["step"] for s in said] == ["getting", "waiting", "timeout"]
    assert said[1]["opened"] and said[1]["url"] == abu_setup.STORE_URL
    assert fresh["spawned"] == [["brave", "--profile-directory=Profile 2", abu_setup.STORE_URL]]
    assert browser_use() == "obu" and abu_setup.switch_target()             # nothing changed: on offer again

    on_obu.append(("Profile 2", "Work"))
    assert browser_cli.main(["switch", "--json", "--wait", "0.01"]) == 0
    assert [s["step"] for s in steps(capsys)] == ["getting", "done"] and browser_use() == "abu"
    assert browser_cli.main(["switch"]) == 0 and "in use already" in capsys.readouterr().out


def test_a_switch_that_fails_says_why_and_changes_nothing(on_obu, fresh, capsys):
    fresh["setup_fails"] = "no space"
    assert browser_cli.main(["switch", "--json"]) == 1
    assert "no space" in steps(capsys)[-1]["error"] and browser_use() == "obu"


def test_the_setup_tool_asks_then_sets_up_abu(fresh, monkeypatch, tmp_path):
    release(monkeypatch)
    rt = tools.Runtime(tmp_path / "t.sock")
    rt.set_level("free")
    rt.new_turn("daemon")
    asked = json.loads(rt.call("daemon", "browser_setup", {"browser": "brave"})[0])
    assert asked["status"] == "needs_confirmation" and f"download abu {abu_setup.VERSION}" in asked["ask_user"]
    assert not any(c[1] == "setup" for c in fresh["calls"])
    rt.new_turn("daemon")
    [outcome] = rt.answer("daemon", True)
    assert outcome.ok and "Web Store page" in outcome.result
    assert settings.current()["browser.use"] == "abu"


def test_on_abu_bookmarks_dont_come_from_open_browser_use(fresh, monkeypatch):
    from auren.profile import collect
    monkeypatch.setattr(obu, "choose", lambda *a, **k: pytest.fail("Open Browser Use was asked"))
    config_says('[browser]\nuse = "abu"\n')
    assert collect.bookmark_file() == ("Brave", fresh["brave"] / "Default" / "Bookmarks")


def test_before_setup_the_tools_say_so_without_naming_open_browser_use(fresh):
    from auren.hands import browser
    with pytest.raises(browser.BrowserError, match="the browser tools aren't set up yet. Call browser_setup"):
        browser.ensure_connected(browser._browser())


def test_an_abu_the_user_connected_themselves_is_still_set_up_for_auren(fresh, monkeypatch, tmp_path, capsys):
    host = abu_client.Host("k", "brave", "Brave", "Default", "Me", "", str(fresh["brave"]), True, 1, "/s")
    monkeypatch.setattr(abu_client, "connections", lambda: [host])
    fresh["path"]["abu"] = "/bin/sh"
    assert browser_cli.main([]) == 1
    assert "Browser tools: not set up" in capsys.readouterr().out
    rt = tools.Runtime(tmp_path / "t.sock")
    rt.set_level("free")
    rt.new_turn("daemon")
    assert json.loads(rt.call("daemon", "browser_setup", {"browser": "brave"})[0])["status"] == "needs_confirmation"
    rt.new_turn("daemon")
    assert rt.answer("daemon", True)[0].ok and settings.current()["browser.use"] == "abu"
    assert browser_cli.main([]) == 0
    assert "Browser tools use: Brave (Me) (connected)" in capsys.readouterr().out


def test_doctor_takes_aurens_own_copy_and_names_an_old_abu(fresh, monkeypatch):
    release(monkeypatch)
    abu_setup.setup(BRAVE, open_store=False)
    line = doctor._abu_check("Optional", "/services")          # its own copy is on no PATH, and needn't be
    assert line.detail == "no browser is connected to abu right now"
    fresh["path"]["abu"], fresh["version"] = "/usr/bin/abu", "0.1.0"
    monkeypatch.setattr(doctor, "_command", lambda *a, **k: doctor.Check("Optional", "abu", doctor.OK, ""))
    line = doctor._abu_check("Optional", "/services")
    assert f"0.1.0 is older than {abu_setup.VERSION}" in line.detail and "yay -S abu-bin" in line.fix
