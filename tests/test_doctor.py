"""auren doctor's talk-key check, from `hyprctl binds -j` output."""

from auren.doctor import FAIL, OK, WARN, Check, talk_keys


def bind(mods: int, key: str, description: str, release: bool = False) -> dict:
    return {"modmask": mods, "key": key, "keycode": 0, "submap": "", "release": release,
            "description": description, "dispatcher": "__lua", "arg": "1"}


TALK = bind(64, "A", "Auren: talk (press again to send)")
FRESH = bind(65, "A", "Auren: talk in a fresh conversation")
SELECT_ALL = bind(64, "A", "Select all")


def test_default_keys_unbound_first():
    checks = talk_keys([TALK, FRESH, bind(68, "A", "Audio")])
    assert [(c.name, c.status, c.detail) for c in checks] == [
        ("talk key", OK, "Super+A"), ("fresh-conversation key", OK, "Super+Shift+A")]


def test_select_all_left_bound():
    checks = talk_keys([SELECT_ALL, TALK, FRESH])
    talk = checks[0]
    assert talk.status == WARN and '"Select all"' in talk.detail
    assert 'hl.unbind("SUPER + A")' in talk.fix and "Super+Alt+A" in talk.fix
    assert checks[1].status == OK


def test_spare_keys():
    checks = talk_keys([SELECT_ALL, bind(72, "A", "Auren: talk (press again to send)"),
                        bind(76, "A", "Auren: talk in a fresh conversation")])
    assert [(c.status, c.detail) for c in checks] == [(OK, "Super+Alt+A"), (OK, "Super+Ctrl+Alt+A")]


def test_spare_key_clash_suggests_only_the_unbind():
    checks = talk_keys([bind(72, "A", "Something else"), bind(72, "A", "Auren: talk (press again to send)")])
    assert checks[0].status == WARN and "move Auren" not in checks[0].fix


def test_other_free_key_is_fine_but_named():
    checks = talk_keys([bind(0, "F8", "Auren: talk (hold)"), bind(0, "F8", "Auren: send (release)", release=True),
                        bind(1, "F8", "Auren: talk in a fresh conversation")])
    assert [(c.status, c.detail) for c in checks] == [
        (OK, "F8 (the docs say Super+A)"), (OK, "Shift+F8 (the docs say Super+Shift+A)")]


def test_no_binding():
    checks = talk_keys([SELECT_ALL])
    assert [(c.name, c.status) for c in checks] == [("talk key", WARN)]
    assert "auren setup" in checks[0].fix


def test_the_package_s_services_are_found_and_an_old_one_is_named(tmp_path, monkeypatch):
    from auren import config, doctor
    pkg, own = tmp_path / "usr/lib/systemd/user", tmp_path / "config/systemd/user"
    pkg.mkdir(parents=True)
    own.mkdir(parents=True)
    for unit in ("auren", "auren-mascot"):
        (pkg / f"{unit}.service").write_text("[Service]\nExecStart=/bin/sh daemon\n")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(config, "PACKAGE_UNITS", pkg)
    monkeypatch.setattr(config, "PACKAGED", True)
    monkeypatch.setattr(doctor, "_run", lambda cmd, timeout=5: (0, "active"))
    assert [c.status for c in doctor.units()] == [OK, OK]
    (own / "auren.service").write_text("[Service]\nExecStart=/old/venv/bin/auren daemon\n")
    first = doctor.units()[0]
    assert first.status == WARN and "install.sh" in first.detail and first.fix.startswith("auren setup")


def abu_line(monkeypatch, in_shell, in_services, hosts):
    from auren import doctor, integrations
    from auren.hands import abu_client, web
    monkeypatch.setattr(web, "using_abu", lambda: True)
    monkeypatch.setattr(integrations, "INTEGRATIONS", {"browser": integrations.INTEGRATIONS["browser"]})
    monkeypatch.setattr(integrations, "state", lambda name: ("on", ""))
    monkeypatch.setattr(doctor.shutil, "which", lambda cmd, mode=0, path=None:
                        f"/bin/{cmd}" if cmd == "abu" and (in_services if path else in_shell) else None)
    monkeypatch.setattr(abu_client, "connections", lambda: hosts)
    [line] = [c for c in doctor._shared("/services") if c.group == "Optional" and
              c.name in ("abu", "browser tools (abu)", "browser tools (Open Browser Use)")]
    return line


def test_on_abu_a_connected_browser_is_named_without_the_account(monkeypatch):
    from auren.hands.abu_client import Host
    host = Host("k", "brave", "Brave", "Default", "Me", "me@example.com", "/udd", True, 1, "/sock")
    line = abu_line(monkeypatch, True, True, [host])
    assert (line.name, line.status, line.detail) == ("browser tools (abu)", OK, "Brave, profile Me (connected)")


def test_on_abu_what_s_wrong_is_about_abu_not_open_browser_use(monkeypatch):
    for in_shell, in_services, says in [(False, False, "not installed"), (True, False, "not in the PATH"),
                                        (True, True, "no browser is connected to abu")]:
        line = abu_line(monkeypatch, in_shell, in_services, [])
        assert line.status == WARN and says in line.detail and "Open Browser Use" not in line.detail + line.fix


def report(monkeypatch, capsys, results, **kw):
    from auren import doctor
    monkeypatch.setattr(doctor, "checks", lambda: results)
    code = doctor.main(**kw)
    return code, capsys.readouterr().out


MIXED = [Check("Desktop", "Hyprland", OK, "0.57"), Check("Desktop", "wtype", WARN, "missing", "pacman -S wtype"),
         Check("Audio", "microphone", OK, "built-in"), Check("Audio", "voice model", FAIL, "missing", "auren voice-model"),
         Check("Phone", "Tailscale", WARN, "off", "tailscale up"), Check("Phone", "phone server", FAIL, "no network")]


def test_after_setup_only_problems_show(monkeypatch, capsys):
    code, out = report(monkeypatch, capsys, MIXED, problems_only=True)
    assert code == 1
    assert "wtype" in out and "pacman -S wtype" in out and "voice model" in out and "phone server" in out
    assert "Hyprland" not in out and "microphone" not in out            # what works isn't listed
    assert "Tailscale" not in out                                       # the optional phone's warning isn't either
    assert "1 problem(s)" not in out and "2 problem(s)" in out


def test_after_setup_a_clean_report_says_nothing(monkeypatch, capsys):
    clean = [Check("Desktop", "Hyprland", OK, "0.57"), Check("Phone", "Tailscale", WARN, "off", "tailscale up")]
    assert report(monkeypatch, capsys, clean, problems_only=True) == (0, "")


def test_after_setup_a_warning_is_listed_and_setup_says_ready(monkeypatch, capsys):
    warned = [Check("Desktop", "Hyprland", OK, "0.57"), Check("Desktop", "wtype", WARN, "missing", "pacman -S wtype")]
    code, out = report(monkeypatch, capsys, warned, problems_only=True)
    assert code == 0 and "wtype" in out and "Hyprland" not in out
    assert "Auren can run here" not in out


def test_auren_doctor_still_lists_everything(monkeypatch, capsys):
    code, out = report(monkeypatch, capsys, MIXED)
    assert code == 1 and all(c.name in out for c in MIXED)
    clean = [Check("Desktop", "Hyprland", OK, "0.57")]
    assert report(monkeypatch, capsys, clean)[1].endswith("Auren can run here.\n")
