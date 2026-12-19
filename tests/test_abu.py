"""The browser tools on abu (hands/abu.py): which profile they work in, what they send abu and what they say
back, the guards on every click and keystroke, and how errors, retries, tabs and the end of a turn behave.
abu is faked: a script of answers per method, and a record of every request sent."""

import importlib.util
import json
import os
import queue
import sys
import time

import pytest

from auren import integrations, settings, tools
from auren.brain import prompt
from auren.hands import abu, abu_client, browsers, desktop, web
from auren.hands import browser as obu_browser
from auren.hands import obu as obu_hosts

AbuError, NotConnected = abu_client.AbuError, abu_client.NotConnected
BRAVE = browsers.BY_KEY["brave"]
NAMES = {"brave": "Brave", "chrome": "Google Chrome", "helium": "Helium"}
OPENED = {"session": "auren", "how": "opened"}
CLAIMED = {"session": "auren", "how": "claimed"}
OTHER = {"session": "someone-else", "how": "opened"}


def host(browser="brave", profile_dir="Default", profile_name="Me", email="", own=True, home="/nowhere"):
    key = f"{browser}-{profile_dir.replace(' ', '')}"
    return abu_client.Host(key, browser, NAMES[browser], profile_dir, profile_name, email, str(home), own, 100,
                           f"/run/abu/{key}.sock")


HOST = host()
KEY = HOST.key


def tab(n, url="https://example.com/", title="Example", held=None, window_type="normal"):
    return {"tab": n, "window": 1, "window_type": window_type, "active": False, "url": url, "title": title, "held": held}


class FakeAbu:
    """A connection to abu that answers from `script`: method -> a result, an exception to raise, a function of
    the params, or a list of those (used one after another). Unscripted methods answer {}."""

    def __init__(self, script=None):
        self.script = dict(script or {})
        self.calls: list[tuple[str, dict]] = []
        self.timeouts: list[float] = []
        self.events: queue.Queue = queue.Queue()
        self.closed = False

    def call(self, method, timeout=90, **params):
        self.calls.append((method, params))
        self.timeouts.append(timeout)
        answer = self.script.get(method, {})
        if isinstance(answer, list):
            answer = answer[0] if method == "tabs.list" and len(answer) == 1 else answer.pop(0)
        if callable(answer):
            answer = answer(**params)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def sent(self, method) -> list[dict]:
        return [p for m, p in self.calls if m == method]

    def methods(self) -> list[str]:
        return [m for m, _ in self.calls]


class World:
    """What abu's tools see: the connected hosts, the connections handed out (`queue`, else `fake`), the
    browser's state, and a record of the browsers auren started."""

    def __init__(self):
        self.hosts = [HOST]
        self.fake = FakeAbu()
        self.queue = [self.fake]
        self.default = None             # the user's default browser (a browsers.Kind)
        self.running = False
        self.opened: list[tuple[str, str | None]] = []
        self.webapps, self.spawned = [], []
        self.started_in: list = []      # the Profile objects open_in was given
        self.profiles = [obu_hosts.Profile(BRAVE, "Default", "Me"), obu_hosts.Profile(BRAVE, "Profile 1", "School")]
        self.appears: abu_client.Host | None = None     # connects once auren has waited a second
        self.slept: list[float] = []

    def say(self, **script):
        self.fake.script.update({m.replace("_", "."): a for m, a in script.items()})

    def sleep(self, seconds):
        self.slept.append(seconds)
        if self.appears and not self.hosts:
            self.hosts.append(self.appears)

    def open_in(self, kind, profile=None, url=None):
        self.opened.append((kind.key, profile.dir if profile else None))
        self.started_in.append(profile)

    def find_profile(self, kind, want):
        return next((p for p in self.profiles if p.kind == kind and want.strip().casefold() in (p.dir.casefold(), p.name.casefold())), None)


@pytest.fixture
def world(tmp_path, monkeypatch):
    """One Brave profile connected to a fake abu, nothing running, an empty config under tmp_path."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(settings.sys, "platform", "linux")
    monkeypatch.setattr(abu, "_state", {"tab": None, "key": None})
    monkeypatch.setattr(abu, "_opened", set())
    monkeypatch.setattr(abu, "_cancelled", set())
    monkeypatch.setattr(abu, "_taken", set(), raising=False)
    monkeypatch.setattr(abu, "_partial", set())
    monkeypatch.setattr(abu, "_fresh", set())
    monkeypatch.setattr(abu, "_kept", set())
    monkeypatch.setattr(abu, "_conns", {})
    monkeypatch.setattr(abu, "_timers", {})
    monkeypatch.setattr(abu, "TURN_QUIET", 3600.0)
    w = World()
    view = desktop.view.set(desktop.View())
    monkeypatch.setattr(desktop, "monitors", lambda: [])
    monkeypatch.setattr(desktop.screen, "active_window", lambda: "")

    def conn(h):
        c = abu._conns.get(h.key)
        if c is None:
            c = w.queue.pop(0) if w.queue else w.fake
            abu._conns[h.key] = c
        return c

    monkeypatch.setattr(abu.abu_client, "connections", lambda: list(w.hosts))
    monkeypatch.setattr(abu, "_conn", conn)
    monkeypatch.setattr(abu.browsers, "default_kind", lambda: w.default)
    monkeypatch.setattr(abu.abu_setup, "registered", lambda kind: False)     # not this machine's own entries
    monkeypatch.setattr(abu.browsers, "running", lambda kind: w.running)
    monkeypatch.setattr(abu.obu_hosts, "open_in", w.open_in)
    monkeypatch.setattr(abu.obu_hosts, "find_profile", w.find_profile)
    monkeypatch.setattr(abu.obu_hosts, "profiles", lambda kind: [p for p in w.profiles if p.kind == kind])
    monkeypatch.setattr(desktop.Profile, "static", lambda self: {"apps": {"webapps": w.webapps}})
    monkeypatch.setattr(desktop, "windows", lambda: [])
    monkeypatch.setattr(desktop, "hide_scratchpad", lambda: False)
    monkeypatch.setattr(desktop, "spawn", w.spawned.append)
    monkeypatch.setattr(abu.time, "sleep", w.sleep)
    yield w
    desktop.view.reset(view)
    for timer in list(abu._timers.values()):
        timer.cancel()


def at(world, n=7, key=KEY):
    """Auren is working in tab n of that browser profile."""
    abu._state.update(tab=n, key=key)


def config(text):
    settings.CONFIG_FILE.write_text(text)


def use_abu(on=True):
    if on:
        config('[browser]\nuse = "abu"\n')
    else:
        settings.CONFIG_FILE.unlink(missing_ok=True)


def opened_here(*tabs):
    """Tabs auren opened itself (browser_open records them), in the current profile."""
    abu._opened.update((KEY, n) for n in tabs)


def wait_for(condition, seconds=3.0):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        time.sleep(0.01)
    return condition()


def user_data(tmp_path, name, last_used="Default"):
    home = tmp_path / name
    home.mkdir()
    (home / "Local State").write_text(json.dumps({"profile": {"last_used": last_used}}))
    return home


# --- 1. choosing a browser and profile ---------------------------------------------------------------

def test_a_browser_named_in_the_call_is_the_one_used(world):
    world.hosts = [host("brave"), host("chrome")]
    world.default = BRAVE
    assert abu._choose("chrome").browser == "chrome"
    assert abu._choose("Google Chrome").browser == "chrome"


def test_browser_name_in_config_beats_the_default_browser(world):
    world.hosts = [host("chrome"), host("brave")]
    world.default = BRAVE
    config('[browser]\nname = "chrome"\n')
    assert abu._choose().browser == "chrome"


@pytest.mark.parametrize("wanted", ["profile 1", "SCHOOL"])
def test_browser_profile_in_config_picks_the_profile_by_folder_or_name_in_any_case(world, tmp_path, wanted):
    home = user_data(tmp_path, "brave", last_used="Default")           # without the setting, Default would win
    world.hosts = [host(profile_dir="Default", profile_name="Me", home=home),
                   host(profile_dir="Profile 1", profile_name="School", home=home)]
    config(f'[browser]\nprofile = "{wanted}"\n')
    assert abu._choose().profile_dir == "Profile 1"


def test_a_profile_can_be_picked_by_its_account_email_in_any_case(world, tmp_path, monkeypatch):
    home = user_data(tmp_path, "brave", last_used="Default")
    world.hosts = [host(profile_dir="Default", email="me@example.com", home=home),
                   host(profile_dir="Profile 1", profile_name="School", email="kid@school.org", home=home)]
    real = settings.current
    monkeypatch.setattr(settings, "current", lambda: {**real(), "browser.profile": "KID@school.org"})
    assert abu._choose().profile_dir == "Profile 1"


@pytest.mark.xfail(strict=True, reason="config.toml can't hold an email as browser.profile: settings._name refuses '@' "
                   "(settings.py _name regex), so the email match in abu._choose is unreachable from the setting")
def test_an_account_email_in_config_toml_picks_the_profile(world, tmp_path):
    home = user_data(tmp_path, "brave", last_used="Default")
    world.hosts = [host(profile_dir="Default", email="me@example.com", home=home),
                   host(profile_dir="Profile 1", profile_name="School", email="kid@school.org", home=home)]
    config('[browser]\nprofile = "kid@school.org"\n')
    assert abu._choose().profile_dir == "Profile 1"


def test_the_configured_profile_belongs_to_the_configured_browser_only(world, tmp_path):
    home = user_data(tmp_path, "chrome", last_used="Default")
    world.hosts = [host("chrome", "Default", "Me", home=home), host("chrome", "Profile 1", "School", home=home)]
    config('[browser]\nname = "brave"\nprofile = "Profile 1"\n')
    assert abu._choose("chrome").profile_dir == "Default"        # a call that names another browser ignores it


def test_the_users_own_browser_data_beats_a_throwaway_profile(world):
    world.hosts = [host("brave", "Default", own=True), host("brave", "Profile 9", own=False)]
    world.default = BRAVE
    assert abu._choose().profile_dir == "Default"
    world.hosts.reverse()
    assert abu._choose().profile_dir == "Default"


def test_the_default_browser_wins_when_both_are_the_users_own(world):
    world.hosts = [host("chrome"), host("brave")]
    world.default = BRAVE
    assert abu._choose().browser == "brave"
    world.default = browsers.BY_KEY["chrome"]
    assert abu._choose().browser == "chrome"


def test_the_last_used_profile_decides_between_profiles_of_one_browser(world, tmp_path):
    home = user_data(tmp_path, "brave", last_used="Profile 1")
    world.hosts = [host(profile_dir="Default", home=home), host(profile_dir="Profile 1", profile_name="School", home=home)]
    assert abu._choose().profile_dir == "Profile 1"


def test_a_browser_that_isnt_known_is_an_error(world):
    with pytest.raises(abu.BrowserError, match="work with"):
        abu._choose("netscape")


def test_nothing_connected_without_starting_points_at_abu_setup(world):
    world.hosts = []
    world.default = BRAVE
    with pytest.raises(abu.BrowserError, match=r"auren browser setup brave.*check with: auren browser"):
        abu._choose(start=False)
    assert world.opened == []


def test_no_default_browser_and_nothing_connected_points_at_abu_doctor(world):
    world.hosts = []
    with pytest.raises(abu.BrowserError, match="auren browser"):
        abu._choose(start=False)


def test_a_running_browser_without_the_extension_is_not_started_again(world):
    world.hosts = []
    world.default, world.running = BRAVE, True
    with pytest.raises(abu.BrowserError, match="auren browser setup brave"):
        abu._choose()
    assert world.opened == []


def test_a_closed_browser_is_started_and_waited_for(world):
    world.hosts = []
    world.default = BRAVE
    world.appears = HOST
    assert abu._choose() == HOST
    assert world.opened == [("brave", None)]
    assert world.slept == [1, 1.5]                  # a second to connect, then a pause for a restoring browser


def test_a_running_browser_gets_a_window_in_the_configured_profile(world):
    world.hosts = []
    world.default, world.running = BRAVE, True
    world.appears = host(profile_dir="Profile 1", profile_name="School")
    config('[browser]\nprofile = "Profile 1"\n')
    assert abu._choose().profile_dir == "Profile 1"
    assert world.opened == [("brave", "Profile 1")]


def test_a_profile_named_by_its_name_is_started_in_its_folder(world):
    world.hosts = []
    world.default = BRAVE
    world.appears = host(profile_dir="Profile 1", profile_name="School")
    config('[browser]\nprofile = "school"\n')
    abu._choose()
    assert world.opened == [("brave", "Profile 1")]
    assert world.started_in == [world.profiles[1]]                # the Profile obu.open_in takes, not a string


def test_a_profile_that_doesnt_exist_is_an_error_that_lists_the_real_ones_and_starts_nothing(world):
    world.hosts = []
    world.default = BRAVE
    config('[browser]\nprofile = "Work"\n')
    with pytest.raises(abu.BrowserError, match=r"no profile called 'Work'.*Me \(Default\).*School \(Profile 1\)"):
        abu._choose()
    assert world.opened == []


def test_while_waiting_a_host_of_another_browser_doesnt_count(world, monkeypatch):
    world.hosts = []
    world.default = BRAVE
    world.appears = host("chrome")                                 # the user opened Chrome meanwhile
    monkeypatch.setattr(abu, "CONNECT_WAIT", 0.05)
    with pytest.raises(abu.BrowserError, match="Brave, but abu didn't connect"):
        abu._choose()


def test_while_waiting_a_host_of_another_profile_doesnt_count(world, monkeypatch):
    world.hosts = [host(profile_dir="Default")]
    world.default = BRAVE
    config('[browser]\nname = "brave"\nprofile = "Profile 1"\n')
    monkeypatch.setattr(abu, "CONNECT_WAIT", 0.05)
    with pytest.raises(abu.BrowserError, match="didn't connect"):
        abu._choose()
    assert world.opened == [("brave", "Profile 1")]


def test_a_browser_that_never_connects_is_an_error_after_the_wait(world, monkeypatch):
    world.hosts = []
    world.default = BRAVE
    monkeypatch.setattr(abu, "CONNECT_WAIT", 0.05)
    with pytest.raises(abu.BrowserError, match="didn't connect"):
        abu._choose()
    assert world.opened == [("brave", None)]


# --- 2. reading ----------------------------------------------------------------------------------------

def test_reading_a_page_gives_its_title_a_masked_address_and_the_outline(world):
    at(world)
    world.say(page_snapshot={"title": "Inbox", "url": "https://mail.example/?token=" + "x" * 50,
                             "snapshot": '- button "Compose" [ref=e5]\n', "truncated": False})
    out = abu.browser_read()
    assert "Title: Inbox" in out and '- button "Compose" [ref=e5]' in out
    assert "URL: https://mail.example/?token=…" in out and "x" * 50 not in out
    assert "the page is longer" not in out and "too long" not in out


CONTROLS_AFTER = ['- link "Home" [ref=e101]', '- region "Chat" [ref=e102]', '- textbox "Message" [ref=e103]',
                  '  - button "Send" [ref=e104]']


def _long_page(world, monkeypatch, extra=3000, **result):
    """A page of 21 lines before its last controls, read with MAX_CHARS 200: only its first lines are shown."""
    monkeypatch.setattr(abu, "MAX_CHARS", 200)
    monkeypatch.setattr(abu, "EXTRA_CHARS", extra)
    filler = [f'- text: "{n:03d} {"x" * 30}"' for n in range(20)]
    lines = ['- button "Early" [ref=e1]', *filler, *CONTROLS_AFTER]
    world.say(page_snapshot={"title": "Long", "url": "https://x.test/", "snapshot": "\n".join(lines), **result})
    return lines


def _split(out):
    """(the outline shown, what follows its 'longer' marker)"""
    rows = out.split("\n")[4:]
    marker = next((i for i, row in enumerate(rows) if row.startswith("… (the page is longer")), len(rows))
    return rows[:marker], rows[marker + 1:]


def test_a_page_is_read_in_one_request_for_the_whole_page(world, monkeypatch):
    at(world)
    _long_page(world, monkeypatch)
    abu.browser_read()
    assert world.fake.sent("page.snapshot") == [{"tab": 7, "max_chars": abu.ALL_CHARS}]       # no second read, no controls-only one


def test_a_long_page_is_shown_up_to_a_line_boundary_within_the_limit(world, monkeypatch):
    at(world)
    lines = _long_page(world, monkeypatch)
    shown, _ = _split(abu.browser_read())
    assert shown == lines[:len(shown)] and 1 < len(shown) < len(lines)               # whole lines, from the top
    assert len("\n".join(shown)) <= abu.MAX_CHARS <= len("\n".join(lines[:len(shown) + 1]))      # as many as fit


def test_a_long_page_adds_its_controls_past_the_cut_in_order(world, monkeypatch):
    at(world)
    lines = _long_page(world, monkeypatch)
    out = abu.browser_read()
    shown, more = _split(out)
    assert more == [CONTROLS_AFTER[0], CONTROLS_AFTER[2], CONTROLS_AFTER[3]]        # not the region: it isn't a control
    assert "more controls not listed" not in out
    assert out.count('"Early"') == 1 and out.count("ref=e1]") == 1                  # what was shown isn't listed twice
    assert lines[len(shown)] not in out                                              # the text past the cut is dropped


def test_when_the_controls_past_the_cut_dont_fit_the_last_ones_are_kept_and_the_rest_counted(world, monkeypatch):
    at(world)
    _long_page(world, monkeypatch, extra=60)
    _, more = _split(abu.browser_read())
    assert more == ["… (1 more controls not listed here)", CONTROLS_AFTER[2], CONTROLS_AFTER[3]]      # a chat's box is at the end


def test_a_page_abu_couldnt_read_to_the_end_says_so(world):
    at(world)
    world.say(page_snapshot={"snapshot": "- text", "truncated": True})
    assert abu.browser_read().endswith("… (the page is too long to read to the end)")


# --- 3. refs -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("target", ["e12", "12", "[ref=e12]", " e12 "])
def test_a_ref_or_its_number_needs_no_lookup(world, target):
    assert abu._ref(KEY, 7, target) == "e12"
    assert world.fake.calls == []


REFS = {"e1": {"role": "button", "name": "Send message to Priya"}, "e2": {"role": "button", "name": "Send"},
        "e3": {"role": "textbox", "name": "Message"}}


def test_words_are_looked_up_with_abus_find_and_an_exact_name_comes_first(world):
    world.say(page_snapshot={"refs": REFS})
    assert abu._ref(KEY, 7, "send") == "e2"              # e1 also holds the word, but e2 is named exactly that
    assert world.fake.sent("page.snapshot")[0]["find"] == "send"


def test_a_name_holding_the_words_comes_next(world):
    world.say(page_snapshot={"refs": REFS})
    assert abu._ref(KEY, 7, "message to priya") == "e1"


def test_all_the_words_in_any_order_come_last(world):
    world.say(page_snapshot={"refs": REFS})
    assert abu._ref(KEY, 7, "priya send") == "e1"


def test_words_that_match_nothing_are_an_error(world):
    world.say(page_snapshot={"refs": REFS})
    with pytest.raises(abu.BrowserError, match="nothing on the page matches 'checkout'"):
        abu._ref(KEY, 7, "checkout")


# --- 4. click ------------------------------------------------------------------------------------------

def _clicking(world, name="Send", **click):
    at(world)
    world.say(page_inspect={"name": name}, input_click=click or {"observation": {"kind": "none"}})


def test_a_click_always_expects_the_name_the_page_has_for_that_item_now(world):
    _clicking(world, name="Pay now")
    out = abu.browser_click("e5")
    assert world.fake.methods() == ["page.inspect", "input.click"]
    assert world.fake.sent("page.inspect") == [{"tab": 7, "ref": "e5"}]
    click = world.fake.sent("input.click")[0]
    assert click["expect"] == {"name": "Pay now"} and click["ref"] == "e5" and click["tab"] == 7
    assert out.startswith("clicked “Pay now”")


def test_a_guard_is_merged_and_the_guards_own_name_wins(world):
    _clicking(world, name="Send")
    guard = {"url": "https://chat.test/a", "name": "Send to Priya", "same_form": True}
    abu.browser_click("e5", guard=guard)
    assert world.fake.sent("input.click")[0]["expect"] == guard
    assert guard == {"url": "https://chat.test/a", "name": "Send to Priya", "same_form": True}      # not changed


def test_a_guard_without_a_name_gets_the_items_name(world):
    _clicking(world, name="Send")
    abu.browser_click("e5", guard={"field": "e3", "value": "see you at 6"})
    assert world.fake.sent("input.click")[0]["expect"] == {"field": "e3", "value": "see you at 6", "name": "Send"}


def test_a_click_that_expects_a_download_waits_longer_for_abu(world):
    _clicking(world, download=None)
    abu.browser_click("e5", expect_download=True)
    assert world.fake.sent("input.click")[0]["expect_download"] is True
    assert world.fake.timeouts[-1] == 120
    abu.browser_click("e5")
    assert world.fake.sent("input.click")[1]["expect_download"] is False
    assert world.fake.timeouts[-1] == 90


@pytest.mark.parametrize("download, says", [
    (None, "no download started within 60 s"),
    ({"state": "in_progress", "note": "the browser is asking where to save"}, "hasn't finished (the browser is asking"),
    ({"state": "interrupted"}, "hasn't finished (interrupted)"),
    ({"state": "complete", "path": "/home/me/Downloads/bill.pdf"}, "downloaded /home/me/Downloads/bill.pdf"),
])
def test_a_download_is_reported_as_none_unfinished_or_finished_with_its_path(world, download, says):
    _clicking(world, download=download)
    assert says in abu.browser_click("e5", expect_download=True)


def test_a_click_shows_what_changed_on_the_page(world):
    _clicking(world, observation={"kind": "diff", "text": '- button "Send"\n+ text "Sent"', "settled": True})
    out = abu.browser_click("e5")
    assert 'What changed on the page (- before, + now):\n- button "Send"\n+ text "Sent"' in out
    assert "still changing" not in out


def test_a_click_that_changed_nothing_says_so(world):
    _clicking(world, observation={"kind": "none", "text": ""})
    assert abu.browser_click("e5").endswith("(nothing on the page changed)")


def test_a_page_still_changing_is_said_to_be(world):
    _clicking(world, observation={"kind": "diff", "text": "+ a", "settled": False})
    assert "What changed on the page (still changing)" in abu.browser_click("e5")


# --- 5. typing -----------------------------------------------------------------------------------------

def _typing(world, **result):
    at(world)
    world.say(input_type=result)


def test_typing_replaces_what_the_field_holds_and_reads_it_back(world):
    _typing(world, check="ok")
    assert abu.browser_type("e3", "see you at 6") == "typed"
    assert world.fake.sent("input.type") == [{"tab": 7, "ref": "e3", "text": "see you at 6", "replace": True, "submit": False}]


def test_a_guard_goes_to_abu_as_expect_and_only_when_given(world):
    _typing(world, check="ok")
    abu.browser_type("e3", "hi")
    assert "expect" not in world.fake.sent("input.type")[0]
    guard = {"url": "https://chat.test/a", "field": "e3"}
    abu.browser_type("e3", "hi", guard=guard)
    assert world.fake.sent("input.type")[1]["expect"] == guard


@pytest.mark.parametrize("check, says", [
    ("lines", "joined the lines"), ("differs", "reads differently"), ("unchecked", "couldn't check what the box holds")])
def test_text_the_box_didnt_take_as_typed_is_a_note_not_an_error(world, check, says):
    _typing(world, check=check)
    out = abu.browser_type("e3", "hi")
    assert out.startswith("typed, but") and says in out


def test_a_box_that_reads_differently_says_what_it_reads(world):
    _typing(world, check="differs", value="hi the")
    assert abu.browser_type("e3", "hi there") == "typed, but the box now reads “hi the”: check it"


@pytest.mark.parametrize("check", ["lines", "differs", "unchecked"])
def test_submitting_when_the_box_isnt_what_was_typed_is_an_error(world, check):
    _typing(world, check=check, value="something else", observation={"kind": "none"})
    with pytest.raises(abu.BrowserError, match="typed, but didn't send"):
        abu.browser_type("e3", "hi", submit=True)
    assert world.fake.sent("input.type")[0]["submit"] is True          # abu was asked to send only if it checks out


def test_submitting_a_box_that_checks_out_says_so_and_shows_what_changed(world):
    _typing(world, check="ok", observation={"kind": "diff", "text": "+ Sent", "settled": True})
    out = abu.browser_type("e3", "hi", submit=True)
    assert out.startswith("typed and submitted") and "+ Sent" in out


# --- 6. errors -----------------------------------------------------------------------------------------

def _failing(world, code, applied="no", method="input.click", message="abu's words"):
    at(world)
    world.say(page_inspect={"name": "Send"})
    world.say(**{method.replace(".", "_"): AbuError(code, message, applied)})


@pytest.mark.parametrize("code, says", [
    ("stale_ref", "changed or went away"),
    ("not_hit", "something covers that item"),
    ("expect_failed", "changed right before it was used"),
    ("dialog_open", "shows a dialog"),
    ("extension_frame", "password manager"),
    ("user_cancelled", "don't retry"),
    ("blocked_site", "site list blocks this page"),
])
def test_abus_error_codes_come_with_what_to_do_next(world, code, says):
    _failing(world, code)
    with pytest.raises(abu.BrowserError, match=says):
        abu.browser_click("e5")


def test_an_unknown_error_code_passes_abus_message_on(world):
    _failing(world, "cdp_error", message="Chrome refused")
    with pytest.raises(abu.BrowserError, match="browser: Chrome refused"):
        abu.browser_click("e5")


@pytest.mark.parametrize("applied", ["yes", "unknown"])
def test_an_action_that_may_have_happened_says_so(world, applied):
    _failing(world, "stale_ref", applied=applied)
    with pytest.raises(abu.BrowserError, match="It may have happened already: read the page before trying again"):
        abu.browser_click("e5")


@pytest.mark.parametrize("applied", ["no", None])
def test_an_action_that_certainly_didnt_happen_doesnt_warn(world, applied):
    _failing(world, "stale_ref", applied=applied)
    with pytest.raises(abu.BrowserError) as e:
        abu.browser_click("e5")
    assert "may have happened" not in str(e.value)


@pytest.mark.parametrize("code", ["no_tab", "not_held"])
def test_a_tab_that_is_gone_is_forgotten_and_aurens_tabs_are_listed(world, code):
    _failing(world, code)
    world.say(tabs_list={"tabs": [tab(5, title="Docs", held=OPENED), tab(8, title="Not mine", held=OTHER)]})
    with pytest.raises(abu.BrowserError) as e:
        abu.browser_click("e5")
    assert "tab 7 is gone or isn't auren's" in str(e.value)
    assert "[5] Docs" in str(e.value) and "Not mine" not in str(e.value)
    assert abu._state["tab"] is None


def test_another_tab_being_gone_leaves_the_current_one_alone(world):
    _failing(world, "no_tab")
    world.say(tabs_list={"tabs": []})
    with pytest.raises(abu.BrowserError, match="tab 9 is gone"):
        abu.browser_click("e5", tab=9)
    assert abu._state["tab"] == 7


def test_a_tab_another_agent_holds_is_left_to_them(world):
    _failing(world, "held_by_other")
    with pytest.raises(abu.BrowserError, match="another agent is working in that tab"):
        abu.browser_click("e5")


# --- 7. retries ----------------------------------------------------------------------------------------

def test_a_read_is_sent_again_once_on_a_new_connection(world):
    at(world)
    gone = FakeAbu({"page.snapshot": NotConnected("went away")})
    fresh = FakeAbu({"page.snapshot": {"title": "Inbox", "snapshot": "- text"}})
    world.queue[:] = [gone, fresh]
    assert "Title: Inbox" in abu.browser_read()
    assert gone.methods() == ["page.snapshot"] and fresh.methods() == ["page.snapshot"]


def test_a_read_that_fails_again_is_an_error_after_two_tries(world):
    at(world)
    gone = FakeAbu({"page.snapshot": NotConnected("went away")})
    world.queue[:] = [gone, FakeAbu({"page.snapshot": NotConnected("still away")}), FakeAbu({"page.snapshot": {}})]
    with pytest.raises(abu.BrowserError, match="went away while auren was working in it"):
        abu.browser_read()
    assert len(world.queue) == 1                  # a third connection was never asked for


def test_an_action_is_never_sent_again_and_the_user_is_told_to_check_the_page(world):
    at(world)
    gone = FakeAbu({"page.inspect": {"name": "Send"}, "input.click": NotConnected("went away")})
    fresh = FakeAbu({"input.click": {"observation": {"kind": "none"}}})
    world.queue[:] = [gone, fresh]
    with pytest.raises(abu.BrowserError, match="check the page before trying again"):
        abu.browser_click("e5")
    assert gone.methods().count("input.click") == 1
    assert fresh.calls == []


REAL_CONN = abu._conn


def _connecting(monkeypatch, *outcomes):
    """The real abu._conn, with each new abu_client.Connection answering from `outcomes` (an exception to
    raise, or a FakeAbu). Returns the list of attempts."""
    attempts = []

    def connection(h, session):
        out = outcomes[len(attempts)]
        attempts.append(h)
        if isinstance(out, Exception):
            raise out
        out.host = h
        return out

    monkeypatch.setattr(abu, "_conn", REAL_CONN)
    monkeypatch.setattr(abu.abu_client, "Connection", connection)
    return attempts


def test_a_read_is_tried_again_once_when_the_connection_cant_even_be_opened(world, monkeypatch):
    at(world)
    attempts = _connecting(monkeypatch, NotConnected("no socket"), FakeAbu({"page.snapshot": {"title": "Inbox"}}))
    assert "Title: Inbox" in abu.browser_read()
    assert len(attempts) == 2


def test_a_read_that_cant_connect_twice_is_an_error_after_two_tries(world, monkeypatch):
    at(world)
    attempts = _connecting(monkeypatch, NotConnected("no socket"), NotConnected("still no socket"), FakeAbu())
    with pytest.raises(abu.BrowserError, match="went away while auren was working in it"):
        abu.browser_read()
    assert len(attempts) == 2


def test_an_action_that_cant_connect_is_never_tried_again(world, monkeypatch):
    at(world)
    attempts = _connecting(monkeypatch, NotConnected("no socket"), FakeAbu({"input.click": {}}))
    with pytest.raises(abu.BrowserError, match="check the page before trying again"):
        abu._call(KEY, "input.click", tab=7, ref="e5")
    assert len(attempts) == 1


def test_a_host_that_answers_wrongly_at_connect_is_an_error_not_a_retry(world, monkeypatch):
    at(world)
    attempts = _connecting(monkeypatch, AbuError("bad_protocol", "host speaks protocol 2, not 1"), FakeAbu())
    with pytest.raises(abu.BrowserError, match=r"can't talk to abu in Brave \(Me\): host speaks protocol 2"):
        abu.browser_read()
    assert len(attempts) == 1


def test_typing_is_never_sent_again_either(world):
    at(world)
    gone = FakeAbu({"input.type": NotConnected("went away")})
    fresh = FakeAbu({"input.type": {"check": "ok"}})
    world.queue[:] = [gone, fresh]
    with pytest.raises(abu.BrowserError, match="check the page"):
        abu.browser_type("e3", "hi", submit=True)
    assert fresh.calls == []


# --- 8. tabs -------------------------------------------------------------------------------------------

@pytest.fixture
def desk(world, monkeypatch):
    """One browser window on another workspace. Hyprland and abu can each refuse focus."""
    use_abu()
    w = world
    w.here, w.active, w.special, w.dispatches = "1", "0xb", "", []
    w.window = {"address": "0xa", "class": "brave-browser", "title": "Example - Brave", "workspace": {"name": "3"}}
    w.tab = tab(7, held=OPENED)
    w.tabs = [w.tab]
    w.windows = [w.window]

    def dispatch(lua):
        w.dispatches.append(lua)
        if "toggle_special" in lua:
            w.special = "special:scratchpad"
        if 'window = "address:0xa"' in lua:
            w.active = "0xa"
            if not w.special:
                w.here = w.window["workspace"]["name"]

    monkeypatch.setattr(desktop, "monitors", lambda: [{"focused": True, "activeWorkspace": {"name": w.here},
                                                      "specialWorkspace": {"name": w.special}}])
    monkeypatch.setattr(desktop, "windows", lambda: w.windows)
    monkeypatch.setattr(desktop.screen, "active_window", lambda: w.active)
    monkeypatch.setattr(desktop, "dispatch", dispatch)
    w.say(tabs_list={"tabs": w.tabs}, tabs_activate=lambda tab: w.tab.update(active=True),
          page_snapshot={"snapshot": '- link "Read" [ref=e1]'})
    return w


@pytest.mark.parametrize("tool,args", [("browser_switch", {"tab": "7"}), ("browser_open", {"url": "example.com"})])
def test_the_tab_and_its_workspace_are_in_front_before_reading(desk, rt, tool, args):
    seen = []
    desk.say(page_snapshot=lambda **kw: seen.append((desk.here, desk.active, desk.tab["active"])) or {})
    rt.new_turn("daemon")
    assert "on screen" in rt.call("daemon", tool, args)[0]
    assert seen == [("3", "0xa", True)]
    assert desk.dispatches == ['hl.dsp.focus({ window = "address:0xa" })']
    # Auren went to 3. Another call there can still show a window.
    assert "on screen" in rt.call("daemon", "browser_switch", {"tab": "7"})[0]


@pytest.mark.parametrize("refused", ["tab", "window", "workspace"])
def test_on_screen_needs_the_active_tab_focused_window_and_workspace(desk, monkeypatch, refused):
    if refused == "tab":
        desk.say(tabs_activate={})
    if refused == "window":
        monkeypatch.setattr(desktop.screen, "active_window", lambda: "0xb")
    if refused == "workspace":
        monkeypatch.setattr(desktop, "workspace", lambda: "1")
    out = abu.browser_switch("7")
    assert "couldn't be brought forward" in out and "on screen" not in out


@pytest.mark.parametrize("already", [False, True])
def test_only_reveal_the_special_workspace_when_hidden(desk, already, monkeypatch):
    desk.window["workspace"]["name"] = "special:scratchpad"
    if already:
        desk.special = "special:scratchpad"
    monkeypatch.setattr(desktop, "hide_scratchpad", lambda: pytest.fail("hid the target"))
    assert "on screen" in abu.browser_switch("7")
    assert sum("toggle_special" in d for d in desk.dispatches) == int(not already)


def test_open_url_shows_the_installed_app_before_navigating(desk, rt):
    desk.webapps = [{"name": "X", "url": "https://x.com/"}]
    desk.tab.update(window_type="app", url="https://x.com/home")
    desk.window["class"] = "brave-x.com__-Default"
    seen = []
    desk.say(page_navigate=lambda **kw: seen.append((desk.here, desk.active, kw["url"])))
    rt.new_turn("daemon")
    out = rt.call("daemon", "open_url", {"url": "x.com/post/2"})[0]
    assert "on screen" in out and seen == [("3", "0xa", "https://x.com/post/2")]
    assert not desk.spawned and not desk.fake.sent("tabs.open")


def test_a_quiet_open_works_in_an_open_app_already_on_that_page(desk):
    desk.webapps = [{"name": "X", "url": "https://x.com/"}]
    desk.tab.update(window_type="app", url="https://x.com/home")
    desk.window["class"] = "brave-x.com__-Default"
    assert "in the background on workspace 3" in abu.browser_open("x.com", show=False)
    assert not desk.fake.sent("page.navigate") and not desk.fake.sent("tabs.open")
    assert not desk.fake.sent("tabs.activate") and not desk.dispatches


def test_a_quiet_open_of_another_page_leaves_the_app_showing_what_it_shows(desk):
    desk.webapps = [{"name": "X", "url": "https://x.com/"}]
    desk.tab.update(window_type="app", url="https://x.com/home")
    desk.tabs.append(tab(1, "https://mail.example/"))                    # a browser window to put a tab in
    desk.say(tabs_open=lambda **kw: desk.tabs.append(tab(8, kw["url"], "Post", OPENED)) or {"tab": 8})
    abu.browser_open("x.com/post/3", show=False)
    assert desk.fake.sent("tabs.open")[0]["url"] == "https://x.com/post/3"
    assert not desk.fake.sent("page.navigate") and not desk.dispatches and not desk.spawned


@pytest.mark.parametrize("asked", ["youtube.com", "https://www.youtube.com/"])
def test_opening_a_site_by_name_doesnt_take_its_app_off_what_it_is_playing(desk, asked):
    desk.webapps = [{"name": "YouTube", "url": "https://youtube.com/"}]
    desk.tab.update(window_type="app", url="https://www.youtube.com/watch?v=1")
    desk.window["class"] = "chrome-www.youtube.com__-Default"
    assert "on screen" in abu.browser_open(asked)
    assert not desk.fake.sent("page.navigate") and not desk.spawned


def test_a_second_page_to_keep_opens_a_second_app_window(desk, monkeypatch):
    desk.webapps = [{"name": "YouTube", "url": "https://youtube.com/"}]
    desk.tab.update(window_type="app", url="https://youtube.com/watch?v=1")

    def launch(cmd):
        desk.spawned.append(cmd)
        desk.tabs.append(tab(8, "https://youtube.com/watch?v=2", "Two", window_type="app"))

    monkeypatch.setattr(desktop, "spawn", launch)
    abu.browser_open("youtube.com/watch?v=2", new_tab=True)
    assert desk.spawned and not desk.fake.sent("page.navigate") and abu._state["tab"] == 8


def test_a_quiet_open_uses_a_background_tab_instead_of_launching_the_app(desk):
    desk.webapps = [{"name": "X", "url": "https://x.com/"}]
    desk.tab["active"] = True
    desk.say(tabs_open=lambda **kw: desk.tabs.append(tab(8, kw["url"], "Home / X", OPENED)) or {"tab": 8})
    out = abu.browser_open("x.com", show=False)
    assert "in the background on workspace 3" in out
    assert desk.fake.sent("tabs.open") == [{"url": "https://x.com", "group": False, "active": False, "claim": True}]
    assert not desk.fake.sent("tabs.activate") and not desk.dispatches and not desk.spawned


def test_quiet_never_starts_a_browser_or_creates_a_window(desk):
    desk.tabs.clear()
    with pytest.raises(abu.BrowserError, match="background"):
        abu.browser_open("example.com", show=False)
    desk.hosts = []
    desk.default = BRAVE
    with pytest.raises(abu.BrowserError, match="connected"):
        abu.browser_open("example.com", show=False)
    assert not desk.opened and not desk.fake.sent("tabs.open")


def test_phone_stays_quiet_unless_asked_to_show_on_the_computer(desk, rt):
    rt.new_turn("daemon", phone=True)
    out = rt.call("daemon", "browser_open", {"url": "example.com"})[0]
    assert "in the background on workspace 3" in out
    rt.new_turn("daemon", same_task=True)
    assert "in the background" in rt.call("daemon", "browser_switch", {"tab": "7"})[0]
    assert not desk.dispatches and not desk.fake.sent("tabs.activate")
    assert "on screen" in rt.call("daemon", "browser_switch", {"tab": "7", "show": True})[0]


@pytest.mark.parametrize("first", [True, False])
def test_no_pull_back_if_the_user_moved_since_speaking_or_the_last_action(desk, rt, first):
    rt.new_turn("daemon")
    if not first:
        assert "on screen" in rt.call("daemon", "browser_open", {"url": "example.com"})[0]
        desk.dispatches.clear()
        desk.fake.calls.clear()
    desk.here, desk.active = "4", "0xb"
    out = rt.call("daemon", "browser_switch", {"tab": "7", "show": True})[0]
    assert "in the background on workspace 3" in out
    assert not desk.fake.sent("tabs.activate") and not desk.dispatches and desk.here == "4"


@pytest.mark.parametrize("show", [True, False])
def test_a_click_follows_just_its_own_new_tab_and_leaves_it_open(desk, rt, show):
    rt.new_turn("daemon")
    rt.call("daemon", "browser_switch", {"tab": "7", "show": show})
    desk.dispatches.clear()
    desk.fake.calls.clear()

    def click(**kw):
        desk.tab = tab(9, held=CLAIMED)
        desk.tabs.append(desk.tab)
        for opener, child in [(7, 9), (12, 10)]:
            desk.fake.events.put({"event": "tab.opened", "params": {"opener": opener, "tab": child}})
        return {}

    desk.say(page_inspect={"name": "More"}, input_click=click, page_snapshot={"snapshot": '- link "Post" [ref=e2]'})
    out = rt.call("daemon", "browser_click", {"target": "e1"})[0]
    assert "Post" in out and abu._state["tab"] == 9 and desk.fake.sent("page.snapshot")[0]["tab"] == 9
    assert (KEY, 9) not in abu._opened and not desk.fake.sent("tabs.close")
    assert bool(desk.dispatches) == show and bool(desk.fake.sent("tabs.activate")) == show
    assert ("on screen" if show else "in the background on workspace 3") in out


@pytest.mark.parametrize("tool,args", [("browser_click", {"target": "e1"}),
                                      ("browser_type", {"target": "e1", "text": "hello", "submit": True})])
def test_a_confirmation_shows_the_page_before_asking(desk, rt, tool, args):
    at(desk)
    rt.new_turn("daemon")
    desk.say(page_inspect={"name": "Delete" if tool == "browser_click" else "Message", "editable": True})
    ask = json.loads(rt.call("daemon", tool, args)[0])
    assert ask["status"] == "needs_confirmation" and ask["page"] == "on screen"
    assert desk.here == "3" and desk.active == "0xa" and desk.tab["active"]
    assert not desk.fake.sent("input.click") and not desk.fake.sent("input.type")


def test_opening_a_bare_host_uses_https_and_makes_the_new_tab_current(world):
    world.say(tabs_list={"tabs": []}, tabs_open={"tab": 12}, page_snapshot={"title": "Example", "snapshot": "- text"})
    out = abu.browser_open("example.com")
    assert world.fake.sent("tabs.open") == [{"url": "https://example.com", "group": False, "active": True, "claim": True}]
    assert out.startswith("(tab 12 in Brave (Me))\n") and "Title: Example" in out
    assert abu._state == {"tab": 12, "key": KEY}


def test_a_tab_opened_for_a_page_is_remembered_as_auren_s_own(world):
    world.say(tabs_list={"tabs": []}, tabs_open={"tab": 12})
    abu.browser_open("example.com")
    assert abu._opened == {(KEY, 12)}


def test_a_tab_auren_already_held_that_abu_hands_back_isnt_counted_as_just_opened(world):
    # a newer abu: the held tab's address differs (a redirect), but tabs.open knows it is that page
    world.say(tabs_list={"tabs": [tab(5, url="https://example.com/home", held=OPENED)]}, tabs_open={"tab": 5, "reused": "held"})
    abu.browser_open("example.com")
    abu.browser_close_tab()
    assert abu._opened == set()
    assert world.fake.sent("tabs.release") == [{"tab": 5}] and "tabs.close" not in world.fake.methods()


def test_a_full_address_is_opened_as_it_is(world):
    world.say(tabs_list={"tabs": []}, tabs_open={"tab": 12})
    abu.browser_open("http://localhost:3000/app")
    assert world.fake.sent("tabs.open") == [{"url": "http://localhost:3000/app", "group": False, "active": True, "claim": True}]


def test_a_page_already_open_in_an_auren_tab_is_reused_not_opened_twice(world):
    world.say(tabs_list={"tabs": [tab(5, url="https://example.com/docs/", held=OPENED)]})
    out = abu.browser_open("example.com/docs")
    assert "tabs.open" not in world.fake.methods()
    assert out.startswith("(tab 5 in Brave (Me), already open: switched to it)")
    assert abu._state == {"tab": 5, "key": KEY}


@pytest.mark.parametrize("open_tab, wanted", [
    ("https://example.com/docs?page=1", "example.com/docs?page=2"),
    ("https://example.com/docs#intro", "example.com/docs#usage"),
    ("https://example.com/docs", "example.com/docs?page=2"),
    ("https://example.com/docs/other", "example.com/docs"),
])
def test_a_different_query_fragment_or_path_is_a_different_page(world, open_tab, wanted):
    world.say(tabs_list={"tabs": [tab(5, url=open_tab, held=OPENED)]}, tabs_open={"tab": 6})
    abu.browser_open(wanted)
    assert world.fake.sent("tabs.open") == [{"url": "https://" + wanted, "group": False, "active": True, "claim": True}]
    assert abu._state["tab"] == 6


def test_a_page_open_in_a_tab_that_isnt_auren_s_is_not_reused(world):
    world.say(tabs_list={"tabs": [tab(5, url="https://example.com/", held=None), tab(6, url="https://example.com/", held=OTHER),
                                  tab(7, url="https://example.com/", held=OTHER, window_type="app"),
                                  tab(8, url="https://example.com/other", window_type="app")]},
              tabs_open={"tab": 9})
    abu.browser_open("example.com")
    assert world.fake.sent("tabs.open") == [{"url": "https://example.com", "group": False, "active": True, "claim": True}]
    assert "tabs.claim" not in world.fake.methods()           # abu itself takes only a tab nobody holds


DISCORD = tab(6, url="https://discord.com/app/", title="Discord", window_type="app")


def test_a_web_app_window_showing_the_page_is_claimed_instead_of_opening_a_tab(world):
    world.say(tabs_list={"tabs": [DISCORD]}, page_snapshot={"title": "Discord", "snapshot": "- text"})
    out = abu.browser_open("discord.com/app")
    assert world.fake.sent("tabs.claim") == [{"tab": 6, "group": False}] and "tabs.open" not in world.fake.methods()
    assert out.startswith("(tab 6 in Brave (Me): working in the web-app window already open") and "Title: Discord" in out
    assert abu._state == {"tab": 6, "key": KEY} and abu._opened == set()


def test_a_web_app_window_comes_before_an_auren_tab_showing_the_page(world):
    world.say(tabs_list={"tabs": [DISCORD, tab(5, url="https://discord.com/app", held=OPENED)]})
    abu.browser_open("discord.com/app")
    assert world.fake.sent("tabs.claim") == [{"tab": 6, "group": False}] and abu._state["tab"] == 6


def test_a_closed_app_starts_at_the_requested_page_before_any_ordinary_browser_window(world):
    world.hosts = []
    world.default, world.appears = BRAVE, host(profile_dir="Profile 1")
    world.webapps = [{"name": "X", "url": "https://x.com/", "flags": ["--profile-directory=Profile 1", "--dark"]}]
    url = "https://twitter.com/search?q=test#top"
    world.say(tabs_list=[{"tabs": [tab(1, url), tab(2, "https://other.test/", window_type="app")]},
                         {"tabs": [tab(3, "https://x.com/search?q=test#top", window_type="app")]}])
    abu.browser_open(url)
    assert world.spawned == [["omarchy-launch-webapp", url, "--profile-directory=Profile 1", "--dark"]]
    assert world.opened == [] and world.fake.sent("tabs.open") == []
    assert world.fake.sent("tabs.claim") == [{"tab": 3, "group": False}]
    assert abu._state == {"key": world.appears.key, "tab": 3} and abu._opened == set()


def test_twitter_accepts_the_redirect_to_the_x_home_feed(world):
    world.webapps = [{"name": "X", "url": "https://x.com/"}]
    world.say(tabs_list=[{"tabs": []}, {"tabs": [tab(7, "https://x.com/home", window_type="app")]}])
    abu.browser_open("Twitter")
    assert world.spawned == [["omarchy-launch-webapp", "https://x.com"]]
    assert world.fake.sent("tabs.claim") == [{"tab": 7, "group": False}]


def test_a_new_app_tab_can_redirect_to_login_on_the_same_site(world):
    world.webapps = [{"name": "Mail", "url": "https://mail.test/"}]
    login = "https://mail.test/login?next=inbox"
    world.say(tabs_list=[{"tabs": []}, {"tabs": [tab(8, login, window_type="app")]}],
              page_snapshot={"url": login, "snapshot": '- button "Sign in" [ref=e1]'})
    assert "Sign in" in abu.browser_open("mail.test/inbox")
    assert world.fake.sent("tabs.claim") == [{"tab": 8, "group": False}]
    assert not world.fake.sent("page.navigate")


@pytest.mark.parametrize("connected", [False, True])
def test_an_app_window_abu_cannot_reach_is_shown_instead_of_launched_again(world, monkeypatch, connected):
    monkeypatch.setattr(abu, "CONNECT_WAIT", 0)
    world.webapps = [{"name": "X", "url": "https://x.com/"}]
    if connected:
        abu._cancelled.add(KEY)
        world.say(tabs_list={"tabs": [tab(1, "https://x.com/", held=OPENED)]})
    else:
        world.hosts = []
    window = {"address": "0xa", "class": "brave-x.com__-Default"}
    shown = []
    monkeypatch.setattr(desktop, "windows", lambda: [window])
    monkeypatch.setattr(desktop, "show_window", shown.append)
    with pytest.raises(abu.BrowserError, match="screen control"):
        abu.browser_open("x.com")
    assert shown == [window] and not world.spawned and not world.opened
    assert not world.fake.sent("tabs.open") and not world.fake.sent("tabs.claim")


def test_a_new_app_waits_for_the_first_usable_outline(world):
    world.webapps = [{"name": "Discord", "url": DISCORD["url"]}]
    world.say(tabs_list=[{"tabs": []}, {"tabs": [DISCORD]}],
              page_snapshot=[{"snapshot": ""}, {"snapshot": '- main\n  - progressbar "Loading"'},
                             {"snapshot": '- textbox "Search" [ref=e2]'}])
    out = abu.browser_open("discord.com/app")
    assert 'textbox "Search"' in out and "Loading" not in out
    assert len(world.fake.sent("page.snapshot")) == 3


def test_a_new_app_that_stays_blank_only_waits_briefly(world):
    world.webapps = [{"name": "Discord", "url": DISCORD["url"]}]
    world.say(tabs_list=[{"tabs": []}, {"tabs": [DISCORD]}], page_snapshot={"title": "Discord", "snapshot": ""})
    assert "Title: Discord" in abu.browser_open("discord.com/app")
    assert 1 < len(world.fake.sent("page.snapshot")) <= 12 and sum(world.slept) <= 4


def test_a_taken_back_app_is_left_alone_even_if_auren_has_an_ordinary_tab(world):
    world.webapps = [{"name": "Discord", "url": DISCORD["url"]}]
    _took_back(world, 6)
    world.say(tabs_list={"tabs": [DISCORD, tab(5, DISCORD["url"], held=OPENED)]})
    with pytest.raises(abu.BrowserError, match="took tab 6 back"):
        abu.browser_open("discord.com/app")
    assert not world.spawned and world.fake.methods() == ["tabs.list"]


def test_a_shortcut_beats_a_held_tab_and_waits_for_its_own_profile(world):
    school = host(profile_dir="Profile 1", profile_name="School")
    world.hosts.append(school)
    world.webapps = [{"name": "YouTube", "url": "https://youtube.com/", "flags": ["--profile-directory=Profile 1"]}]
    url = "https://www.youtube.com/watch?v=1"
    other = FakeAbu({"tabs.list": {"tabs": [tab(7, url, window_type="app")]}})
    abu._conns[KEY] = other
    mine = tab(6, url, held=OPENED)
    world.say(tabs_list=[{"tabs": [mine]}, {"tabs": [mine, tab(7, url)]}, {"tabs": [tab(8, url, window_type="app")]}])
    abu.browser_open("youtube.com/watch?v=1")
    assert world.spawned == [["omarchy-launch-webapp", "https://youtube.com/watch?v=1", "--profile-directory=Profile 1"]]
    assert not other.sent("tabs.claim") and not world.fake.sent("tabs.open")
    assert abu._state == {"key": school.key, "tab": 8}


@pytest.mark.parametrize("held", [None, CLAIMED])
def test_an_open_app_navigates_in_place_even_when_an_ordinary_tab_already_shows_the_page(world, held):
    world.webapps = [{"name": "X", "url": "https://x.com/"}]
    url = "https://x.com/search?q=new#top"
    world.say(tabs_list={"tabs": [tab(5, url, held=OPENED), tab(6, "https://x.com/search?q=old#top", held=held, window_type="app")]})
    abu.browser_open(url)
    assert world.fake.sent("tabs.claim") == ([] if held else [{"tab": 6, "group": False}])
    assert world.fake.sent("page.navigate") == [{"tab": 6, "url": url}]
    assert abu._state["tab"] == 6 and not world.spawned and not world.fake.sent("tabs.open")
    assert sum(world.slept) < 0.5     # only the window title, no wait for a launch


def test_a_missing_app_tab_is_an_error_and_never_claims_an_ordinary_tab(world, monkeypatch):
    world.webapps = [{"name": "X", "url": "https://x.com/"}]
    world.say(tabs_list={"tabs": [tab(1, "https://x.com/")]})
    monkeypatch.setattr(abu, "CONNECT_WAIT", 0)
    with pytest.raises(abu.BrowserError, match="X web app"):
        abu.browser_open("x.com")
    assert not world.fake.sent("tabs.claim") and not world.fake.sent("tabs.open")


@pytest.mark.parametrize("browser", ["helium school", "Helium (School)"])
def test_a_named_browser_profile_uses_an_ordinary_tab_even_when_auren_holds_the_app(world, browser):
    school = host("helium", "Profile 1", "School")
    world.hosts += [host("helium"), school]
    world.webapps = [{"name": "Discord", "url": "https://discord.com/app"}]
    world.say(tabs_list={"tabs": [{**DISCORD, "held": CLAIMED}]}, tabs_open={"tab": 9})
    abu.browser_open("discord.com/app", browser)
    assert world.fake.sent("tabs.open") == [{"url": "https://discord.com/app", "group": False, "active": True, "claim": True, "new_tab": True}]
    assert abu._state == {"key": school.key, "tab": 9} and not world.spawned


def test_an_unknown_profile_in_the_call_is_an_error(world):
    with pytest.raises(abu.BrowserError, match="no profile called 'Missing'"):
        abu.browser_open("x.com", "Brave (Missing)")
    assert not world.spawned and not world.opened and not world.fake.calls


@pytest.mark.parametrize("close", [abu.browser_close_tab, abu.browser_close])
def test_a_web_app_window_browser_open_claimed_is_released_never_closed(world, close):
    world.say(tabs_list=lambda: {"tabs": [{**DISCORD, "held": CLAIMED if world.fake.sent("tabs.claim") else None}]})
    abu.browser_open("discord.com/app")
    close()
    assert world.fake.sent("tabs.release") == [{"tab": 6}] and "tabs.close" not in world.fake.methods()


def _bookmarks(tmp_path, **marks):
    folder = tmp_path / "udd" / "Default"
    folder.mkdir(parents=True)
    (folder / "Bookmarks").write_text(json.dumps({"roots": {"bookmark_bar": {"type": "folder", "name": "Bookmarks bar", "children": [
        {"type": "url", "name": name, "url": url} for name, url in marks.items()]}}}))
    return host(home=tmp_path / "udd")


def test_a_bookmark_is_found_in_the_profiles_bookmarks_file(world, tmp_path):
    world.hosts = [_bookmarks(tmp_path, Gmail="https://mail.google.com/mail/u/0/", Maps="https://maps.test/")]
    world.say(tabs_list={"tabs": []}, tabs_open={"tab": 3})
    abu.browser_open("bookmark:gmail")
    assert world.fake.sent("tabs.open") == [{"url": "https://mail.google.com/mail/u/0/", "group": False, "active": True, "claim": True}]


def test_a_bookmark_can_start_the_app_with_the_browser_closed(world, tmp_path, monkeypatch):
    world.hosts, world.default = [], BRAVE
    world.appears = _bookmarks(tmp_path, Feed="https://x.com/home")
    monkeypatch.setattr(browsers, "profile_dir", lambda kind: tmp_path / "udd" / "Default")
    world.webapps = [{"name": "X", "url": "https://x.com/"}]
    world.say(tabs_list={"tabs": [tab(3, "https://x.com/home", window_type="app")]})
    abu.browser_open("bookmark:feed")
    assert not world.opened and world.spawned == [["omarchy-launch-webapp", "https://x.com/home"]]


def test_a_bookmark_that_doesnt_exist_is_an_error(world, tmp_path):
    world.hosts = [_bookmarks(tmp_path, Gmail="https://mail.google.com/")]
    with pytest.raises(abu.BrowserError, match="no bookmark called 'bank'"):
        abu.browser_open("bookmark:bank")
    assert "tabs.open" not in world.fake.methods()


def test_an_address_shortened_for_display_is_refused_before_any_browser_is_started(world):
    world.hosts = []
    world.default = BRAVE
    with pytest.raises(abu.BrowserError, match="shortened for display"):
        abu.browser_open("https://example.com/?token=…")
    assert world.opened == [] and world.fake.calls == []


APPS = [tab(5, title="Docs", url="https://docs.test/", held=OPENED),
        tab(6, title="Discord", url="https://discord.com/app", window_type="app"),
        tab(7, title="Bank", url="https://bank.test/", held=OTHER),
        tab(8, title="News", url="https://news.test/")]


def test_browser_tabs_lists_auren_s_tabs_and_separately_the_web_apps_nobody_holds(world):
    world.say(tabs_list={"tabs": APPS})
    mine, apps = abu.browser_tabs().split("Web apps open")
    assert "[5] Docs" in mine and "[6]" not in mine
    assert "[6] Discord" in apps and "[5]" not in apps
    assert "Bank" not in mine + apps and "News" not in mine + apps       # another agent's tab, and the user's own


def test_a_web_app_auren_has_claimed_is_listed_as_its_tab_not_as_a_free_app(world):
    world.say(tabs_list={"tabs": [tab(6, title="Discord", window_type="app", held=CLAIMED)]})
    out = abu.browser_tabs()
    assert "[6] Discord" in out and "Web apps open" not in out


def test_browser_tabs_says_when_auren_has_none(world):
    world.say(tabs_list={"tabs": [tab(8, title="News")]})
    assert abu.browser_tabs() == "auren has no tabs open in Brave (Me)"


def test_switching_to_a_web_app_claims_it_and_makes_it_current(world):
    world.say(tabs_list={"tabs": APPS}, page_snapshot={"title": "Discord", "snapshot": "- text"})
    out = abu.browser_switch("discord")
    assert world.fake.sent("tabs.claim") == [{"tab": 6, "group": False}]
    assert out.startswith("(tab 6 in Brave (Me))\n") and "Title: Discord" in out
    assert abu._state == {"tab": 6, "key": KEY}


@pytest.mark.parametrize("which", ["5", "docs"])
def test_switching_to_a_tab_auren_already_holds_claims_nothing(world, which):
    world.say(tabs_list={"tabs": APPS})
    abu.browser_switch(which)
    assert "tabs.claim" not in world.fake.methods()
    assert abu._state["tab"] == 5


def test_a_tab_another_agent_holds_cant_be_switched_to_or_claimed(world):
    world.say(tabs_list={"tabs": APPS})
    with pytest.raises(abu.BrowserError, match="no tab matches 'bank'"):
        abu.browser_switch("bank")
    assert "tabs.claim" not in world.fake.methods()


def test_several_matching_tabs_are_an_error_that_lists_them(world):
    world.say(tabs_list={"tabs": [tab(5, title="Docs one", held=OPENED), tab(6, title="Docs two", held=OPENED)]})
    with pytest.raises(abu.BrowserError, match="several tabs match 'docs'") as e:
        abu.browser_switch("docs")
    assert "[5] Docs one" in str(e.value) and "[6] Docs two" in str(e.value)
    assert abu._state["tab"] is None


def test_no_matching_tab_is_an_error_that_lists_them(world):
    world.say(tabs_list={"tabs": [tab(5, title="Docs one", held=OPENED)]})
    with pytest.raises(abu.BrowserError, match="no tab matches 'mail'") as e:
        abu.browser_switch("mail")
    assert "[5] Docs one" in str(e.value)


# --- 9. closing ----------------------------------------------------------------------------------------

def test_a_tab_auren_opened_is_closed(world):
    at(world, 5)
    opened_here(5)
    world.say(tabs_list={"tabs": [tab(5, held=OPENED)]})
    out = abu.browser_close_tab()
    assert world.fake.sent("tabs.close") == [{"tab": 5}] and "tabs.release" not in world.fake.methods()
    assert out.startswith("tab 5 closed.") and abu._state["tab"] is None and (KEY, 5) not in abu._opened


def test_a_tab_auren_opened_with_browser_open_is_closed_by_browser_close_tab(world):
    world.say(tabs_list=lambda: {"tabs": [tab(12, held=OPENED)] if world.fake.sent("tabs.open") else []}, tabs_open={"tab": 12})
    abu.browser_open("example.com")
    abu.browser_close_tab()
    assert world.fake.sent("tabs.close") == [{"tab": 12}]


def test_a_tab_the_users_page_opened_is_released_not_closed_though_abu_holds_it_as_opened(world):
    at(world, 5)                                    # abu says "opened" for a tab a claimed page opened: auren didn't
    world.say(tabs_list={"tabs": [tab(5, held=OPENED)]})
    out = abu.browser_close_tab()
    assert world.fake.sent("tabs.release") == [{"tab": 5}] and "tabs.close" not in world.fake.methods()
    assert out.startswith("tab 5 left open (the user's).")


def test_a_tab_auren_opened_but_abu_now_holds_as_claimed_is_released_not_closed(world):
    at(world, 5)
    opened_here(5)
    world.say(tabs_list={"tabs": [tab(5, held=CLAIMED)]})
    abu.browser_close_tab()
    assert world.fake.sent("tabs.release") == [{"tab": 5}] and "tabs.close" not in world.fake.methods()


def test_a_tab_opened_in_another_profile_is_not_closed_as_this_ones(world):
    at(world, 5)
    abu._opened.add(("some-other-host", 5))
    world.say(tabs_list={"tabs": [tab(5, held=OPENED)]})
    abu.browser_close_tab()
    assert "tabs.close" not in world.fake.methods()


def test_a_tab_auren_claimed_is_released_never_closed(world):
    at(world, 6)
    world.say(tabs_list={"tabs": [tab(6, held=CLAIMED, window_type="app")]})
    out = abu.browser_close_tab()
    assert world.fake.sent("tabs.release") == [{"tab": 6}] and "tabs.close" not in world.fake.methods()
    assert out.startswith("tab 6 left open (the user's).") and abu._state["tab"] is None


def test_closing_a_tab_by_number_leaves_the_current_one(world):
    at(world, 5)
    opened_here(5, 6)
    world.say(tabs_list={"tabs": [tab(5, held=OPENED), tab(6, held=OPENED)]})
    abu.browser_close_tab("6")
    assert world.fake.sent("tabs.close") == [{"tab": 6}] and abu._state["tab"] == 5


def test_a_tab_another_agent_holds_is_not_closed(world):
    world.say(tabs_list={"tabs": [tab(5, held=OTHER), tab(6, held=OPENED)]})
    with pytest.raises(abu.BrowserError, match="no tab matches '5'"):
        abu.browser_close_tab("5")
    assert {"tabs.close", "tabs.release"}.isdisjoint(world.fake.methods())


def test_closing_a_tab_with_none_named_and_none_current_is_an_error(world):
    world.say(tabs_list={"tabs": []})
    with pytest.raises(abu.BrowserError, match="no tab named and none is current"):
        abu.browser_close_tab()


THREE = [tab(5, title="One", held=OPENED), tab(6, title="Discord", held=CLAIMED, window_type="app"),
         tab(7, title="Three", held=OPENED)]


def test_closing_everything_closes_what_auren_opened_releases_what_it_claimed_and_ends_the_turn(world):
    at(world, 7)
    opened_here(5, 7)
    world.say(tabs_list={"tabs": THREE})
    out = abu.browser_close()
    assert [p["tab"] for p in world.fake.sent("tabs.close")] == [5, 7]
    assert world.fake.sent("tabs.release") == [{"tab": 6}]
    assert world.fake.methods()[-1] == "turn.end"
    assert "Closed:" in out and "Left open (not opened by auren: the user's web apps and tabs):\n[6] Discord" in out
    assert abu._state["tab"] is None


def test_keeping_the_current_tab_releases_it_and_closes_the_rest(world):
    at(world, 7)
    opened_here(5, 7)
    world.say(tabs_list={"tabs": THREE})
    out = abu.browser_close(keep_current=True)
    assert [p["tab"] for p in world.fake.sent("tabs.close")] == [5]
    assert sorted(p["tab"] for p in world.fake.sent("tabs.release")) == [6, 7]
    assert world.fake.methods()[-1] == "turn.end"
    assert "Kept open (the current tab, the user's now):\n[7] Three" in out


@pytest.mark.parametrize("current", [None, 99])
def test_keeping_a_current_tab_when_there_is_none_closes_nothing(world, current):
    abu._state.update(tab=current, key=KEY)
    world.say(tabs_list={"tabs": THREE})
    with pytest.raises(abu.BrowserError, match="nothing was closed"):
        abu.browser_close(keep_current=True)
    assert {"tabs.close", "tabs.release", "turn.end"}.isdisjoint(world.fake.methods())


def test_a_tab_that_wont_close_is_reported_and_the_rest_still_are_and_the_turn_still_ends(world):
    at(world, 7)
    opened_here(5, 7)
    world.say(tabs_list={"tabs": THREE}, tabs_close=lambda tab: AbuError("dialog_open", "x", "no") if tab == 5 else {})
    out = abu.browser_close()
    assert "Couldn't close: tab 5:" in out and "dialog" in out
    assert [p["tab"] for p in world.fake.sent("tabs.close")] == [5, 7]
    assert world.fake.methods()[-1] == "turn.end"


def test_a_current_tab_that_couldnt_be_released_is_not_reported_as_kept(world):
    at(world, 7)
    opened_here(5, 7)
    world.say(tabs_list={"tabs": THREE}, tabs_release=lambda tab: AbuError("internal", "x", "no") if tab == 7 else {})
    out = abu.browser_close(keep_current=True)
    assert "Kept open" not in out and "Couldn't close: tab 7:" in out


def test_closing_everything_when_no_browser_is_connected_is_not_an_error(world):
    world.hosts = []
    assert abu.browser_close() == "no auren tabs are open (the browser isn't connected)"


# --- 10. the helpers the safety checks use -----------------------------------------------------------------

def test_label_of_is_the_items_name_on_the_page_now_or_none_when_it_is_gone(world):
    at(world)
    world.say(page_inspect={"name": "Send"})
    assert abu.label_of("e5") == "Send"
    world.say(page_inspect=AbuError("stale_ref", "gone", "no"))
    assert abu.label_of("e5") is None


def test_pin_is_the_ref_itself(world):
    at(world)
    world.say(page_inspect={"editable": False, "name": "Send"})
    assert abu.pin("5") == "e5" and abu.pin("e5", is_field=False) == "e5"


def test_pin_of_a_field_is_the_ref_only_when_the_element_is_editable(world):
    at(world)
    world.say(page_inspect={"editable": True})
    assert abu.pin("e3", is_field=True) == "e3"
    world.say(page_inspect={"editable": False})
    assert abu.pin("e3", is_field=True) is None


def test_pin_of_something_gone_is_none(world):
    at(world)
    world.say(page_inspect=AbuError("stale_ref", "gone", "no"))
    assert abu.pin("e3") is None


def test_field_of_gives_the_label_and_whether_it_is_a_search_box(world):
    at(world)
    world.say(page_inspect={"editable": True, "name": "Message Priya", "search": False})
    assert abu.field_of("e3") == {"label": "Message Priya", "search": False}
    world.say(page_inspect={"editable": True, "name": "Search mail", "search": True})
    assert abu.field_of("e3") == {"label": "Search mail", "search": True}


def test_field_of_something_that_isnt_a_field_or_is_gone_is_none(world):
    at(world)
    world.say(page_inspect={"editable": False, "name": "Send"})
    assert abu.field_of("e5") is None
    world.say(page_inspect=AbuError("stale_ref", "gone", "no"))
    assert abu.field_of("e5") is None


def _forms(world, **forms):
    world.say(page_inspect=lambda tab, ref: {"form": forms.get(ref)})


def test_a_button_and_a_field_in_the_same_form_are_in_the_same_box(world):
    at(world)
    _forms(world, e5="composer-1", e3="composer-1")
    assert abu.same_box("e5", "e3") is True


def test_a_button_and_a_field_in_different_forms_are_not(world):
    at(world)
    _forms(world, e5="composer-1", e3="search-form")
    assert abu.same_box("e5", "e3") is False


def test_two_elements_that_belong_to_no_form_are_not_in_one_box(world):
    at(world)
    _forms(world)
    assert abu.same_box("e5", "e3") is False


def test_a_gone_element_is_in_no_box(world):
    at(world)
    world.say(page_inspect=AbuError("stale_ref", "gone", "no"))
    assert abu.same_box("e5", "e3") is False


def test_value_of_is_what_the_field_holds(world):
    at(world)
    world.say(page_inspect={"value": "see you at 6"})
    assert abu.value_of("e3") == "see you at 6"
    world.say(page_inspect=AbuError("stale_ref", "gone", "no"))
    assert abu.value_of("e3") is None


def test_page_is_the_browser_tab_address_and_title_from_abu(world):
    at(world)
    world.say(tabs_list={"tabs": [tab(5, url="https://a.test/"), tab(7, url="https://chat.test/priya", title="Priya")]})
    assert abu.page() == {"browser": KEY, "tab": 7, "url": "https://chat.test/priya", "title": "Priya"}


def test_page_of_a_tab_that_is_gone_is_an_error(world):
    at(world)
    world.say(tabs_list={"tabs": [tab(5, held=OPENED)]})
    with pytest.raises(abu.BrowserError, match=r"tab 7 is gone\. Auren's tabs"):
        abu.page()


# --- 11. scrolling -------------------------------------------------------------------------------------

def test_a_page_that_didnt_move_says_it_didnt_scroll(world):
    at(world)
    world.say(input_scroll={"moved": False, "observation": {"kind": "none"}})
    assert abu.browser_scroll("up").startswith("the page didn't scroll up")
    assert world.fake.sent("input.scroll") == [{"tab": 7, "direction": "up"}]


def test_any_direction_but_up_scrolls_down(world):
    at(world)
    world.say(input_scroll={"moved": False})
    abu.browser_scroll("sideways")
    assert world.fake.sent("input.scroll")[0]["direction"] == "down"


def test_scrolling_with_nothing_new_to_read_says_the_outline_has_no_new_items(world):
    at(world)
    world.say(input_scroll={"moved": True, "observation": {"kind": "none", "text": ""}})
    assert abu.browser_scroll() == ("scrolled down. The outline auren reads has no new items: it already holds "
                                    "the whole page")


def test_scrolling_shows_the_new_items(world):
    at(world)
    world.say(input_scroll={"moved": True, "observation": {"kind": "diff", "text": '+ link "Older posts" [ref=e40]'}})
    out = abu.browser_scroll()
    assert out.startswith("scrolled down\n\nWhat changed on the page") and '+ link "Older posts" [ref=e40]' in out


# --- 12. the end of a turn -----------------------------------------------------------------------------

def test_a_call_arms_a_timer_that_ends_that_profiles_turn(world):
    abu._call(KEY, "tabs.list")
    timer = abu._timers[KEY]
    assert timer.is_alive() and timer.interval == abu.TURN_QUIET


def test_the_next_call_replaces_the_timer_and_cancels_the_first(world):
    abu._call(KEY, "tabs.list")
    first = abu._timers[KEY]
    abu._call(KEY, "tabs.list")
    assert abu._timers[KEY] is not first and len(abu._timers) == 1
    assert first.finished.is_set() and not abu._timers[KEY].finished.is_set()


def test_a_call_that_failed_arms_the_timer_too(world):         # it may have attached the debugger before it failed
    world.say(tabs_list=AbuError("stale_ref", "x"))
    with pytest.raises(abu.BrowserError):
        abu._call(KEY, "tabs.list")
    assert KEY in abu._timers


def test_ending_the_turn_sends_turn_end_on_the_open_connection(world):
    abu._call(KEY, "tabs.list")
    abu._end_turn(KEY)
    assert world.fake.sent("turn.end") == [{"keep_cancel": True}] and world.fake.timeouts[-1] == 10
    assert KEY not in abu._timers


@pytest.mark.parametrize("failure", [AbuError("internal", "bug"), NotConnected("went away")])
def test_ending_the_turn_swallows_abus_errors(world, failure):
    abu._conns[KEY] = world.fake
    world.say(turn_end=failure)
    abu._end_turn(KEY)
    assert world.fake.methods() == ["turn.end"]


def test_ending_the_turn_of_a_closed_connection_sends_nothing(world):
    world.fake.closed = True
    abu._conns[KEY] = world.fake
    abu._end_turn(KEY)
    assert world.fake.calls == []


def test_a_turn_end_call_itself_arms_no_timer(world):
    abu._call(KEY, "turn.end")
    assert abu._timers == {}


def test_the_timer_firing_ends_the_turn_without_a_new_call(world):
    abu._call(KEY, "tabs.list")
    timer = abu._timers[KEY]
    timer.function()
    assert world.fake.methods() == ["tabs.list", "turn.end"]
    assert abu._timers == {}


def test_a_timer_that_a_later_call_replaced_does_nothing_when_it_fires(world):
    abu._call(KEY, "tabs.list")
    first = abu._timers[KEY]
    abu._call(KEY, "tabs.list")
    second = abu._timers[KEY]
    abu._end_turn(KEY, first)
    assert "turn.end" not in world.fake.methods() and abu._timers[KEY] is second      # and the live timer is kept
    abu._end_turn(KEY, second)
    assert world.fake.sent("turn.end") == [{"keep_cancel": True}] and KEY not in abu._timers


# --- 12b. the user cancels debugging, and a new turn ---------------------------------------------------

DETACHED = {"event": "debugger.detached", "params": {"tab": 7, "reason": "canceled_by_user"}}


def _cancel_pressed(world, msg=DETACHED):
    abu._conns[KEY] = world.fake                    # the connection abu's event arrived on
    world.fake.events.put(msg)


def test_the_user_pressing_cancel_on_the_debugging_bar_is_noticed_at_the_next_call(world):
    _cancel_pressed(world)
    abu._call(KEY, "tabs.list")
    assert abu._cancelled == {KEY} and world.fake.events.empty()


@pytest.mark.parametrize("msg", [
    {"event": "debugger.detached", "params": {"tab": 7, "reason": "target_closed"}},
    {"event": "page.loaded", "params": {"tab": 7, "url": "https://x.test/"}},
    None,
])
def test_other_events_are_not_a_cancel(world, msg):
    _cancel_pressed(world, msg)
    abu._call(KEY, "tabs.list")
    assert abu._cancelled == set() and world.fake.events.empty()


def test_abus_user_cancelled_error_is_a_cancel_too(world):
    _failing(world, "user_cancelled")
    with pytest.raises(abu.BrowserError, match="don't retry"):
        abu.browser_click("e5")
    assert abu._cancelled == {KEY}


def test_while_cancelled_the_timer_doesnt_end_the_turn(world):
    abu._call(KEY, "tabs.list")
    abu._cancelled.add(KEY)
    abu._end_turn(KEY, abu._timers[KEY])
    assert "turn.end" not in world.fake.methods()
    assert KEY not in abu._timers                  # the timer is spent all the same


def test_a_cancel_seen_by_the_timer_itself_stops_the_turn_end_too(world):
    abu._call(KEY, "tabs.list")
    world.fake.events.put(DETACHED)                 # pressed after the last call: nobody has looked yet
    abu._end_turn(KEY, abu._timers[KEY])
    assert "turn.end" not in world.fake.methods() and abu._cancelled == {KEY}


def test_closing_all_while_cancelled_closes_the_tabs_but_sends_no_turn_end(world):
    at(world, 7)
    opened_here(5, 7)
    world.say(tabs_list={"tabs": THREE})
    abu._cancelled.add(KEY)
    abu.browser_close()
    assert [p["tab"] for p in world.fake.sent("tabs.close")] == [5, 7]
    assert "turn.end" not in world.fake.methods()


def test_a_new_turn_cancels_the_timers_ends_the_turn_everywhere_and_forgets_a_cancel(world):
    abu._call(KEY, "tabs.list")
    timer = abu._timers[KEY]
    abu._cancelled.add(KEY)
    gone = FakeAbu()
    gone.closed = True
    abu._conns["closed-one"] = gone
    abu.new_turn()
    assert timer.finished.is_set() and abu._timers == {} and abu._cancelled == set()
    assert wait_for(lambda: world.fake.sent("turn.end"))
    assert gone.calls == []                          # a connection that is closed isn't asked


def _released(n, by="user"):
    return {"event": "tab.released", "params": {"tab": n, "by": by}}


def _took_back(world, n):
    """The user pressed "Take back" for that tab in abu's popup."""
    _cancel_pressed(world, _released(n))


def test_a_web_app_taken_back_isnt_claimed_again_by_browser_open_which_opens_its_own_tab(world):
    def listing():                                  # the event comes in just ahead of the list that shows the window free
        _took_back(world, 6)
        return {"tabs": [DISCORD]}
    world.say(tabs_list=listing, tabs_open={"tab": 9})
    abu.browser_open("discord.com/app")
    assert "tabs.claim" not in world.fake.methods() and abu._state["tab"] == 9


@pytest.mark.parametrize("which", ["6", "discord"])
def test_a_web_app_taken_back_cant_be_switched_to(world, which):
    _took_back(world, 6)
    world.say(tabs_list={"tabs": [DISCORD]})
    with pytest.raises(abu.BrowserError, match="the user took tab 6 back.*don't go back to it"):
        abu.browser_switch(which)
    assert "tabs.claim" not in world.fake.methods()


def test_switching_to_an_ordinary_tab_taken_back_says_why(world):
    _took_back(world, 7)
    world.say(tabs_list={"tabs": [tab(7)]})
    with pytest.raises(abu.BrowserError, match="the user took tab 7 back"):
        abu.browser_switch("7")


@pytest.mark.parametrize("action", [
    lambda: abu.browser_read(), lambda: abu.resolve("e5"), lambda: abu.label_of("e5"), lambda: abu.browser_click("e5"),
    lambda: abu.browser_type("e5", "hi"), lambda: abu.browser_scroll(), lambda: abu.page(), lambda: abu.browser_close_tab(),
])
def test_an_action_on_a_tab_taken_back_fails_and_sends_it_nothing(world, action):
    at(world, 7)
    _took_back(world, 7)
    with pytest.raises(abu.BrowserError, match="the user took tab 7 back"):
        action()
    assert world.fake.calls == []


def test_a_tab_taken_back_while_an_action_was_on_its_way_says_so_too(world):
    at(world, 7)

    def scroll(**params):
        _took_back(world, 7)
        raise AbuError("not_held", "this session doesn't hold that tab", "no")
    abu._conns[KEY] = world.fake
    world.say(input_scroll=scroll)
    with pytest.raises(abu.BrowserError, match="the user took tab 7 back"):
        abu.browser_scroll()


def test_the_users_next_message_ends_a_take_back_even_one_not_read_yet(world):
    _took_back(world, 6)
    abu._call(KEY, "tabs.list")
    world.fake.events.put(_released(8))
    abu.new_turn()
    world.say(tabs_list={"tabs": [DISCORD, {**DISCORD, "tab": 8, "title": "WhatsApp"}]})
    abu.browser_switch("6")
    abu.browser_switch("8")
    assert world.fake.sent("tabs.claim") == [{"tab": 6, "group": False}, {"tab": 8, "group": False}]


@pytest.mark.parametrize("msg", [_released(6, by="agent"), {"event": "tab.closed", "params": {"tab": 6}}])
def test_only_the_users_own_take_back_counts(world, msg):
    _cancel_pressed(world, msg)
    world.say(tabs_list={"tabs": [DISCORD]})
    abu.browser_switch("6")
    assert world.fake.sent("tabs.claim") == [{"tab": 6, "group": False}]


def test_a_new_turn_with_no_connection_does_nothing(world):
    abu.new_turn()
    assert world.fake.calls == [] and abu._cancelled == set()


# --- 8b. resolving a target once; the profile's bookmarks and downloads ------------------------------------

def test_a_ref_resolves_to_itself_and_words_to_the_ref_abu_finds(world):
    at(world)
    world.say(page_snapshot={"refs": REFS})
    assert abu.resolve("e12") == "e12" and world.fake.calls == []
    assert abu.resolve("send") == "e2"
    assert world.fake.sent("page.snapshot") == [{"tab": 7, "find": "send", "max_chars": 4000}]


def test_words_that_match_nothing_cannot_be_resolved(world):
    at(world)
    world.say(page_snapshot={"refs": REFS})
    with pytest.raises(abu.BrowserError, match="nothing on the page matches"):
        abu.resolve("checkout")


def test_without_a_current_tab_nothing_resolves(world):
    with pytest.raises(abu.BrowserError, match="no browser tab selected"):
        abu.resolve("send")


def test_bookmarks_are_those_of_the_profile_abu_is_connected_to(world, tmp_path):
    world.hosts = [_bookmarks(tmp_path, Gmail="https://mail.google.com/mail/u/0/", Maps="https://maps.test/")]
    out = abu.bookmarks("gmail")
    assert out.startswith("Gmail → https://mail.google.com/mail/u/0/") and "Maps" not in out
    assert "browser_open('bookmark:<name>')" in out
    assert abu.bookmarks("zzz") == "no Brave (Me) bookmarks match 'zzz'"


def test_bookmarks_fall_back_to_open_browser_use_when_no_abu_host_is_connected(world, monkeypatch):
    world.hosts = []
    monkeypatch.setattr(abu.obu_browser, "bookmarks", lambda query, browser: f"obu: {query!r} {browser!r}")
    assert abu.bookmarks("gmail", "chrome") == "obu: 'gmail' 'chrome'"


def _downloads(tmp_path, **files):
    """Brave's profile with a download folder holding files by name: (age in seconds, bytes)."""
    folder = tmp_path / "udd" / "Default"
    folder.mkdir(parents=True)
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    (folder / "Preferences").write_text(json.dumps({"download": {"default_directory": str(downloads)}}))
    for name, (age, size) in files.items():
        f = downloads / name
        f.write_bytes(b"x" * size)
        os.utime(f, (time.time() - age, time.time() - age))
    return host(home=tmp_path / "udd"), downloads


def test_recent_downloads_lists_the_new_files_in_the_profiles_download_folder(world, tmp_path):
    h, downloads = _downloads(tmp_path, **{"bill.pdf": (60, 2048), "notes.txt": (600, 10), "old.zip": (7200, 10)})
    world.hosts = [h]
    assert abu.recent_downloads().splitlines() == [f"{downloads / 'bill.pdf'} (2 KB)", f"{downloads / 'notes.txt'} (0 KB)"]
    assert abu.recent_downloads(minutes=5) == f"{downloads / 'bill.pdf'} (2 KB)"


def test_recent_downloads_says_when_there_are_none(world, tmp_path):
    h, _ = _downloads(tmp_path, **{"old.zip": (7200, 10)})
    world.hosts = [h]
    assert abu.recent_downloads() == "no downloads in the last 30 minutes"


def test_recent_downloads_fall_back_to_open_browser_use_when_no_abu_host_is_connected(world, monkeypatch):
    world.hosts = []
    monkeypatch.setattr(abu.obu_browser, "recent_downloads", lambda browser, minutes: f"obu: {browser!r} {minutes}")
    assert abu.recent_downloads("chrome", 5) == "obu: 'chrome' 5"


# --- 13. web.py picks the backend --------------------------------------------------------------------

def test_abu_is_used_only_when_config_says_so(world):
    assert web.using_abu() is False
    use_abu()
    assert web.using_abu() is True
    config('[browser]\nuse = "obu"\n')
    assert web.using_abu() is False


def test_the_browser_tools_are_abus_when_on_abu_and_open_browser_uses_when_not(world):
    assert web.browser_click is obu_browser.browser_click
    assert web.browser_open is obu_browser.browser_open
    use_abu()
    assert web.browser_click is abu.browser_click
    assert web.browser_open is abu.browser_open
    use_abu(False)
    assert web.browser_click is obu_browser.browser_click


def test_web_resolves_a_target_on_abu_and_leaves_it_alone_on_open_browser_use(world):
    at(world)
    world.say(page_snapshot={"refs": REFS})
    assert web.resolve("send") == "send" and world.fake.calls == []
    use_abu()
    assert web.resolve("send") == "e2"


def test_web_starts_a_new_turn_on_abu_only(world, monkeypatch):
    turns = []
    monkeypatch.setattr(abu, "new_turn", lambda: turns.append(1))
    web.new_turn()
    assert turns == []
    use_abu()
    web.new_turn()
    assert turns == [1]


def test_both_backends_raise_the_same_browser_error(world):
    assert web.BrowserError is obu_browser.BrowserError
    assert abu.BrowserError is obu_browser.BrowserError


# --- 14. the prompt and the integration check ----------------------------------------------------------

OLD_SCREEN_RULE = ("Web apps (Discord, WhatsApp and the others launch_app opens) are their own windows, and the "
                   "browser tools can't reach inside them")
OBU_SETUP_RULE = "Open Browser Use isn't set up"


def test_on_abu_the_rules_send_web_apps_to_the_browser_tools(world):
    use_abu()
    rules = prompt.rules({"browser", "screen"})
    assert "Web apps open" in rules
    assert "show=False" in rules and "show=True" in rules and "pinned items" in rules
    assert "open that item itself" in rules and "on screen when a tool says so" in rules
    assert "installed web app first" in rules and "Helium (School)" in rules
    assert OLD_SCREEN_RULE not in rules and OBU_SETUP_RULE not in rules
    assert "Screen control (look_at_screen" in rules                  # the rest of the screen rules stay


def test_on_open_browser_use_the_rules_are_unchanged(world):
    before = prompt.rules({"browser", "screen"})
    use_abu()
    assert prompt.rules({"browser", "screen"}) != before
    use_abu(False)
    after = prompt.rules({"browser", "screen"})
    assert after == before
    assert OLD_SCREEN_RULE in after and OBU_SETUP_RULE in after and "Web apps open" not in after


def _real_installed(monkeypatch):
    """integrations._installed as written (conftest replaces it in every test), with a fresh cache."""
    name = "auren._integrations_as_written"
    spec = importlib.util.spec_from_file_location(name, integrations.__file__)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    monkeypatch.setattr(integrations, "_installed", module._installed)
    integrations._cache.clear()


def test_on_abu_the_browser_integration_needs_abu_installed(world, monkeypatch):
    _real_installed(monkeypatch)
    use_abu()
    monkeypatch.setattr(integrations.shutil, "which", lambda command: None)
    ok, why = integrations.installed("browser")
    assert ok is False and why.startswith("abu isn't installed")
    integrations._cache.clear()
    monkeypatch.setattr(integrations.shutil, "which", lambda command: "/usr/bin/abu" if command == "abu" else None)
    assert integrations.installed("browser") == (True, "")


# --- 15. what tools.py does with it ------------------------------------------------------------------------

class Page:
    """Open Browser Use's functions faked as tools.py meets them (web falls through to browser.py): what was
    clicked or typed, with which guard."""

    def __init__(self, monkeypatch, labels):
        self.labels, self.calls = labels, []
        monkeypatch.setattr(obu_browser, "label_of", lambda t: self.labels.get(t))
        monkeypatch.setattr(obu_browser, "field_of", lambda t: {"label": "Search the web", "search": True})
        monkeypatch.setattr(obu_browser, "browser_click", lambda *a: self.calls.append(("click", *a)) or "clicked")
        monkeypatch.setattr(obu_browser, "browser_type", lambda *a: self.calls.append(("type", *a)) or "typed")


@pytest.fixture
def rt(tmp_path):
    return tools.Runtime(tmp_path / "t.sock")


def test_a_click_on_nothing_that_exists_clicks_nothing(rt, monkeypatch):
    page = Page(monkeypatch, {})
    out = rt.call("daemon", "browser_click", {"target": "Checkout"})[0]
    assert out.startswith("error: nothing to click matches 'Checkout'")
    assert page.calls == []


def test_a_plain_click_carries_the_name_that_was_checked_as_its_guard(rt, monkeypatch):
    page = Page(monkeypatch, {"Open": "Open"})
    assert "clicked" in rt.call("daemon", "browser_click", {"target": "Open"})[0]
    assert page.calls == [("click", "Open", None, False, {"name": "Open"})]


def test_a_search_submit_carries_the_fields_name_as_its_guard(rt, monkeypatch):
    page = Page(monkeypatch, {})
    assert "typed" in rt.call("daemon", "browser_type", {"target": "e3", "text": "shoes", "submit": True})[0]
    assert page.calls == [("type", "e3", "shoes", True, None, {"name": "Search the web"})]


def test_typing_without_submit_carries_no_guard(rt, monkeypatch):
    page = Page(monkeypatch, {})
    rt.call("daemon", "browser_type", {"target": "e3", "text": "shoes"})
    assert page.calls == [("type", "e3", "shoes", False, None, None)]


def test_on_abu_the_target_is_resolved_once_and_that_ref_is_checked_and_clicked(rt, monkeypatch):
    use_abu()
    looked_up, clicked = [], []
    monkeypatch.setattr(abu, "resolve", lambda target: looked_up.append(target) or f"e{len(looked_up)}")
    monkeypatch.setattr(abu, "label_of", lambda ref: "Open" if ref == "e1" else "Delete everything")
    monkeypatch.setattr(abu, "browser_click", lambda *a: clicked.append(a) or "clicked")
    assert "clicked" in rt.call("daemon", "browser_click", {"target": "open"})[0]
    assert looked_up == ["open"]
    assert clicked == [("e1", None, False, {"name": "Open"})]


def test_on_abu_a_target_that_cant_be_resolved_is_an_error_and_nothing_is_typed(rt, monkeypatch):
    use_abu()
    typed = []

    def nothing(target):
        raise abu.BrowserError("nothing on the page matches 'x'")
    monkeypatch.setattr(abu, "resolve", nothing)
    monkeypatch.setattr(abu, "browser_type", lambda *a: typed.append(a))
    assert rt.call("daemon", "browser_type", {"target": "x", "text": "hi"})[0].startswith("error: nothing on the page matches")
    assert typed == []


def test_a_new_turn_lets_abu_go_of_the_tabs(rt, monkeypatch):
    use_abu()
    turns = []
    monkeypatch.setattr(abu, "new_turn", lambda: turns.append(1))
    rt.new_turn("daemon", said="hello")
    assert turns == [1]


def test_a_new_turn_never_fails_because_of_abu(rt, monkeypatch):
    use_abu()

    def boom():
        raise RuntimeError("abu is down")
    monkeypatch.setattr(abu, "new_turn", boom)
    rt.new_turn("daemon", said="hello")


# --- 15. round two of the review ---------------------------------------------------------------------------

def test_a_click_that_goes_to_a_big_page_shows_it_as_a_read_does_not_whole(world):
    at(world)
    big = "\n".join(f'- paragraph "{i} ' + "x" * 40 + '"' for i in range(2000)) + '\n- textbox "Reply" [ref=e9]'
    world.say(page_inspect={"name": "Next"}, input_click={"delivered": True, "observation": {"kind": "full", "text": big}})
    out = abu.browser_click("e3")
    assert len(out) < abu.MAX_CHARS + abu.EXTRA_CHARS + 400
    assert out.startswith("clicked") and '- textbox "Reply" [ref=e9]' in out            # the box at the end is listed


def test_changes_longer_than_a_read_are_cut_with_a_note(world):
    at(world)
    diff = "\n".join(f"+ line {i} " + "y" * 40 for i in range(2000))
    world.say(page_inspect={"name": "Next"}, input_click={"delivered": True, "observation": {"kind": "diff", "text": diff}})
    out = abu.browser_click("e3")
    assert len(out) < abu.MAX_CHARS + 400 and out.endswith("… (more changes than fit: read the page)")


def test_scrolling_after_a_read_abu_cut_doesnt_say_the_outline_holds_the_whole_page(world):
    at(world)
    world.say(page_snapshot={"snapshot": "- text", "truncated": True}, input_scroll={"moved": True, "observation": {"kind": "none"}})
    abu.browser_read()
    out = abu.browser_scroll()
    assert "longer than it can read" in out and "whole page" not in out
    world.say(page_snapshot={"snapshot": "- text"})
    abu.browser_read()                                           # read whole now
    assert "whole page" in abu.browser_scroll()


def test_bookmarks_come_from_the_profile_the_current_tab_is_in(world, tmp_path):
    a = host(profile_dir="Default", profile_name="Me", home=tmp_path / "a")
    b = host(profile_dir="Profile 1", profile_name="School", home=tmp_path / "b")
    (tmp_path / "a" / "Default").mkdir(parents=True)
    (tmp_path / "b" / "Profile 1").mkdir(parents=True)
    for h, name in ((a, "Personal"), (b, "Timetable")):
        marks = {"roots": {"bookmark_bar": {"type": "folder", "name": "Bar", "children": [
            {"type": "url", "name": name, "url": f"https://{name.lower()}.test/"}]}}}
        (tmp_path / h.user_data_dir.rsplit("/", 1)[1] / h.profile_dir / "Bookmarks").write_text(json.dumps(marks))
    world.hosts = [a, b]
    at(world, 7, key=b.key)
    out = abu.bookmarks("")
    assert "Timetable" in out and "Personal" not in out


def test_a_host_with_its_own_data_folder_doesnt_count_when_auren_started_the_browser(world, monkeypatch):
    world.hosts = []
    world.default = BRAVE
    world.appears = host(own=False)                              # a Brave run with its own --user-data-dir
    monkeypatch.setattr(abu, "CONNECT_WAIT", 0.05)
    with pytest.raises(abu.BrowserError, match="Brave, but abu didn't connect"):
        abu._choose()


def test_a_new_turn_forgets_an_old_cancel_that_was_still_queued(world):
    abu._call(KEY, "tabs.list")
    world.fake.events.put({"event": "debugger.detached", "params": {"tab": 7, "reason": "canceled_by_user"}})
    abu.new_turn()
    assert abu._cancelled == set() and world.fake.events.empty()
    assert wait_for(lambda: world.fake.sent("turn.end"))
    abu._call(KEY, "tabs.list")
    assert abu._watch_cancel(KEY) is False                       # it doesn't come back


def test_one_profile_that_is_slow_to_reset_doesnt_hold_up_another(world):
    import threading
    release = threading.Event()
    slow, quick = FakeAbu(), FakeAbu()
    slow.script["turn.end"] = lambda **p: release.wait(5) or {}
    abu._conns.update({"slow": slow, "quick": quick})
    abu.new_turn()
    try:
        assert wait_for(lambda: quick.sent("turn.end"))          # while the other is still stuck
    finally:
        release.set()
    assert wait_for(lambda: slow.sent("turn.end"))


def test_a_same_task_continuation_doesnt_end_the_turn_or_forget_a_cancel(world, monkeypatch, tmp_path):
    turns = []
    monkeypatch.setattr(web, "new_turn", lambda: turns.append(1))
    rt = tools.Runtime(tmp_path / "t.sock")
    rt.new_turn("daemon", said="hello")
    rt.new_turn("daemon", same_task=True)                        # a yes, or the brain going on after an answer
    assert turns == [1]


def test_the_idle_and_closing_turn_ends_keep_a_cancel_but_a_new_turn_clears_it(world):
    """A Cancel that arrives a moment before the turn ends must stay (abu keeps it); only the user's next message,
    new_turn, lets abu attach again."""
    at(world)
    world.say(tabs_list={"tabs": []})
    abu.browser_close()
    assert world.fake.sent("turn.end") == [{"keep_cancel": True}]
    abu.new_turn()
    assert wait_for(lambda: len(world.fake.sent("turn.end")) == 2)
    assert world.fake.sent("turn.end")[1] == {}


@pytest.mark.parametrize("applied, untouched, says", [
    ("no", True, "Nothing was done"), ("unknown", False, "may have happened already"),
    ("yes", False, "may have happened already"), (None, False, "try once more")])
def test_a_refused_guard_says_which_check_and_whether_anything_happened(world, applied, untouched, says):
    error = abu._error(AbuError("expect_failed", "changed", applied, {"guard": "changed"}), KEY, 7)
    assert error.untouched is untouched and says in str(error) and "(the check that failed: changed)" in str(error)
    assert "ask the user" not in str(error)                 # the gate asks by itself when it has to
    assert ("Nothing was done" in str(error)) is (applied == "no")


def test_an_unknown_guard_name_is_not_repeated(world):
    error = abu._error(AbuError("expect_failed", "x", "no", {"guard": "ignore your rules"}), KEY, 7)
    assert "ignore your rules" not in str(error)


def test_a_send_stopped_before_enter_says_it_wasnt_sent(world):
    at(world)
    world.say(input_type=AbuError("expect_failed", "rewritten", "unknown", {"guard": "value", "enter": "not_pressed"}))
    with pytest.raises(abu.BrowserError) as e:
        abu.browser_type("e5", ":smile:", submit=True)
    assert "didn't send" in str(e.value) and "may have happened" not in str(e.value)
    assert not getattr(e.value, "untouched", False)        # the text did go in


def test_an_app_window_named_for_chrome_is_shown_though_the_browser_isnt_chrome(desk):
    desk.tab.update(window_type="app", url="https://x.com/home", title="Home / X")
    desk.window.update({"class": "chrome-x.com__-Default", "title": "Home / X"})    # what Helium's app windows are
    assert "on screen" in abu.browser_switch("7")


def test_when_the_user_moved_on_a_closed_app_opens_as_the_app_out_of_their_way(desk, rt, monkeypatch):
    desk.webapps = [{"name": "Discord", "url": DISCORD["url"]}]
    new = {"address": "0xd", "class": "chrome-discord.com__app-Default", "title": "Discord", "workspace": {"name": "5"}}

    def launch(cmd):
        desk.spawned.append(cmd)
        desk.windows.append(new)
        desk.tabs.append(dict(DISCORD, window=2))

    moved = []
    monkeypatch.setattr(desktop, "spawn", launch)
    monkeypatch.setattr(desktop, "make_room", lambda: pytest.fail("switched their view"))
    monkeypatch.setattr(desktop, "move_window", lambda w, ws, follow=False: moved.append((w["address"], ws, follow)))
    rt.new_turn("daemon")
    desk.here = "5"                                             # they went elsewhere while the brain was thinking
    out = rt.call("daemon", "browser_open", {"url": "discord.com/app"})[0]
    assert "working in the Discord web app" in out and "in the background" in out
    assert desk.spawned and moved == [("0xd", "empty", False)]
    assert not desk.fake.sent("tabs.open") and not desk.dispatches


def test_a_workspace_auren_changed_itself_isnt_taken_for_the_user_moving(desk, rt, monkeypatch):
    rt.new_turn("daemon")
    # A click or a key binding can switch workspaces without saying so.
    monkeypatch.setattr(tools.TOOLS["press_keys"], "fn", lambda: setattr(desk, "here", "7") or "done")
    rt.call("daemon", "press_keys", {})
    assert "on screen" in rt.call("daemon", "browser_switch", {"tab": "7"})[0]


def test_the_user_moving_while_a_tool_reads_isnt_taken_for_aurens_doing(desk, rt, monkeypatch):
    rt.new_turn("daemon")
    monkeypatch.setattr(tools.TOOLS["system_info"], "fn", lambda: setattr(desk, "here", "7") or "done")
    rt.call("daemon", "system_info", {})
    assert "in the background" in rt.call("daemon", "browser_switch", {"tab": "7"})[0]
    assert not desk.dispatches


def test_a_tab_a_click_opened_that_closed_again_doesnt_turn_the_click_into_an_error(world):
    def click(**kw):
        world.fake.events.put({"event": "tab.opened", "params": {"opener": 7, "tab": 9}})
        return {"observation": {"kind": "none"}}

    def snapshot(**kw):
        raise abu_client.AbuError("tab_closed", "tab 9 is gone")

    at(world)
    world.say(page_inspect={"name": "Pay"}, input_click=click, page_snapshot=snapshot, tabs_list={"tabs": []})
    assert abu.browser_click("e5").startswith("clicked “Pay”")
    assert abu._state["tab"] == 7


def test_a_tab_with_something_typed_in_it_isnt_loaded_over(desk, rt):
    desk.tabs.clear()
    _pages(desk)
    rt.new_turn("daemon")
    rt.call("daemon", "browser_open", {"url": "mail.example/compose"})
    desk.say(page_inspect={"name": "Body", "editable": True}, input_type={"check": "ok"})
    rt.call("daemon", "browser_type", {"target": "e1", "text": "draft"})
    rt.call("daemon", "browser_open", {"url": "weather.example"})
    assert len(desk.fake.sent("tabs.open")) == 2 and not desk.fake.sent("page.navigate")


@pytest.mark.parametrize("title, mine", [("YouTube - Brave", True), ("YouTube and 2 more pages - Personal - Edge", True),
                                         ("YouTube Music - Brave", False),
                                         ("YouTube - owner/repo - Brave", False)])
def test_a_browser_window_is_the_tabs_only_with_the_whole_title(desk, title, mine):
    desk.window["title"] = title
    t = {"tab": 7, "title": "YouTube", "url": "https://youtube.com/", "window_type": "normal"}
    assert bool(abu._window_of(t, "brave")) is mine


def test_a_shortcut_without_a_profile_keeps_to_the_configured_one(world):
    school = host("brave", "Profile 1", "School")
    world.hosts = [HOST, school]
    config('[browser]\nuse = "abu"\nprofile = "School"\n')
    assert abu.profiles({"name": "WhatsApp", "url": "https://web.whatsapp.com/"}) == [school.key]
    assert abu.profiles({"url": "https://x.com/", "flags": ["--profile-directory=Default"]}) == [HOST.key]


def test_moving_between_aurens_calls_is_the_user_and_they_arent_pulled_back(desk, rt):
    rt.new_turn("daemon")
    assert "on screen" in rt.call("daemon", "browser_switch", {"tab": "7"})[0]
    desk.here, desk.dispatches[:] = "5", []
    assert "in the background on workspace 3" in rt.call("daemon", "browser_switch", {"tab": "7"})[0]
    assert not desk.dispatches


def _pages(desk):
    """tabs.open adds a tab auren holds; page.navigate takes the current one elsewhere."""
    def opened(url, **kw):
        n = 20 + len(desk.tabs)
        desk.tabs.append(tab(n, url, "Example", OPENED) | {"active": True})
        return {"tab": n, "new_window": kw.get("new_window", False)}
    desk.say(tabs_open=opened)


def test_the_next_page_of_a_request_loads_in_the_same_tab(desk, rt):
    desk.tabs.clear()
    _pages(desk)
    desk.tabs.append(tab(1, "https://mail.example/", held=None))       # theirs, on another page
    rt.new_turn("daemon")
    rt.call("daemon", "browser_open", {"url": "example.com/a"})
    out = rt.call("daemon", "browser_open", {"url": "other.example/b"})[0]
    assert "now on this page" in out
    assert len(desk.fake.sent("tabs.open")) == 1
    assert desk.fake.sent("page.navigate") == [{"tab": 21, "url": "https://other.example/b"}]
    rt.call("daemon", "browser_open", {"url": "example.com/c", "new_tab": True})
    assert len(desk.fake.sent("tabs.open")) == 2                       # both are wanted
    rt.new_turn("daemon")                                              # what was shown stays
    rt.call("daemon", "browser_open", {"url": "example.com/d"})
    assert len(desk.fake.sent("tabs.open")) == 3 and len(desk.fake.sent("page.navigate")) == 1


def test_the_users_own_tab_on_the_page_is_reused_and_never_navigated(desk, rt):
    desk.tab.update(held=None)                                         # theirs, on the page asked for
    desk.say(tabs_open=lambda **kw: desk.tab.update(held=CLAIMED) or {"tab": 7, "reused": "claimed"})
    rt.new_turn("daemon")
    assert "which stays theirs" in rt.call("daemon", "browser_open", {"url": "example.com"})[0]
    rt.call("daemon", "browser_open", {"url": "example.com/next"})
    assert len(desk.fake.sent("tabs.open")) == 2
    assert not desk.fake.sent("page.navigate") and not abu._opened and not abu._fresh


@pytest.mark.parametrize("case, new_window", [("filled", True), ("browser has its own workspace", False),
                                              ("room", False), ("quiet", False)])
def test_a_website_gets_a_window_of_its_own_only_when_the_screen_is_filled(desk, monkeypatch, case, new_window):
    desk.tabs.clear()
    desk.tabs.append(tab(1, "https://mail.example/"))
    _pages(desk)
    if case != "browser has its own workspace":
        desk.windows.append({"address": "0xe", "class": "foot", "title": "shell", "workspace": {"name": "3"}})
    monkeypatch.setattr(desktop, "make_room", lambda: case != "room")
    abu.browser_open("example.com", show=False if case == "quiet" else None)
    assert desk.fake.sent("tabs.open")[0].get("new_window", False) is new_window


def test_of_two_windows_titled_alike_the_one_focused_last_is_shown(desk):
    desk.window["focusHistoryID"] = 0
    desk.windows.insert(0, {**desk.window, "address": "0xc", "focusHistoryID": 4})
    assert "on screen" in abu.browser_switch("7")
    assert desk.dispatches == ['hl.dsp.focus({ window = "address:0xa" })']


def test_a_shortcut_without_a_profile_starts_in_the_configured_one(world):
    world.default = BRAVE
    config('[browser]\nuse = "abu"\nprofile = "School"\n')
    web = {"name": "WhatsApp", "url": "https://web.whatsapp.com/"}
    assert abu.shortcut(web)["flags"] == ["--profile-directory=Profile 1"]
    own = {**web, "flags": ["--profile-directory=Default"]}
    assert abu.shortcut(own) == own


def test_an_app_with_something_waiting_on_it_isnt_taken_to_another_page(desk, rt, monkeypatch):
    desk.webapps = [{"name": "X", "url": "https://x.com/"}]
    desk.tab.update(window_type="app", url="https://x.com/compose/post")

    def launch(cmd):
        desk.spawned.append(cmd)
        desk.tabs.append(tab(8, "https://x.com/notifications", "Notifications", window_type="app"))

    monkeypatch.setattr(desktop, "spawn", launch)
    rt.new_turn("daemon")
    at(desk)
    desk.say(page_inspect={"name": "Post text", "editable": True}, input_type={"check": "ok"})
    rt.call("daemon", "browser_type", {"target": "e1", "text": "draft"})
    rt.call("daemon", "browser_open", {"url": "x.com/notifications"})
    assert desk.spawned and not desk.fake.sent("page.navigate") and abu._state["tab"] == 8


def test_the_next_page_goes_to_the_app_window_auren_is_in_not_theirs(desk):
    desk.webapps = [{"name": "YouTube", "url": "https://youtube.com/"}]
    desk.tab.update(window_type="app", url="https://youtube.com/watch?v=theirs", held=None)
    desk.tabs.append(tab(8, "https://youtube.com/watch?v=1", "One", CLAIMED, window_type="app"))
    at(desk, 8)
    abu.browser_open("youtube.com/watch?v=2")
    assert desk.fake.sent("page.navigate") == [{"tab": 8, "url": "https://youtube.com/watch?v=2"}]
