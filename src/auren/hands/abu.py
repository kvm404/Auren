"""Browser tools through abu (auren-browser-use): config.toml browser.use = "abu", what new Linux installs use.

The same functions as browser.py (tools.py reaches them through web.py), on abu's socket protocol
(abu_client.py, vendored from the auren-browser-use repo):
- One connection per browser profile, kept open, in the session "auren". abu knows each profile exactly
  (browser, profile, account email), so choosing one is a filter over its connections.
- Pages are read as abu's accessibility snapshot. Items are refs (e12) that stay valid while the element
  lives: a later read doesn't renumber them, so pin() is the ref itself, and abu refuses a ref whose element
  went away or changed its role or name (stale_ref). Words of a label are looked up with abu's find.
- Every action returns what changed on the page (a diff), not the whole page again.
- A confirmed action carries a `guard` (abu's `expect`): abu checks the page, the element's name and the
  message box right before it sends the input, in one step, so nothing can change between the check and
  the click. The tools layer builds it; browser.py (Open Browser Use) takes the argument and ignores it.
- Auren's tabs are the ones it opened, plus web-app windows (Discord, WhatsApp): browser_tabs lists those too,
  and browser_switch claims one. Unless a browser is named, browser_open uses the site's installed web app,
  starting it if needed. Pages are shown unless the request is quiet or the user moved on. Claimed tabs are only ever released, never closed.
- A tab the user takes back in abu's popup (a tab.released event) is left alone until their next message:
  it isn't claimed again, and an action on it says why.
- abu holds the browser's debugger on a tab while it works (the "started debugging" bar). A few seconds
  after the last browser call, Auren ends the turn so abu lets go.
- Page text is untrusted: the tools layer wraps results. abu's error messages never hold page text.
- chat.py (WhatsApp and Discord in one step) works in these tabs through profiles(), tabs(), taken(), use() and
  request() (and browser_of() for its windows), so it shares this connection, these errors and the end of the turn.
"""

from __future__ import annotations

import contextlib
import json
import logging
import queue
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

from .. import safety
from . import abu_client, abu_setup, browsers, desktop, screen
from . import browser as obu_browser
from . import obu as obu_hosts
from .browser import RISKY_CLICK, BrowserError  # noqa: F401 - same as Open Browser Use's

log = logging.getLogger("auren.abu")

SESSION = "auren"
CONNECT_WAIT = 25
MAX_CHARS = 15000           # of the page's outline shown (browser.py read 5,000 characters of text and up to 150 items)
EXTRA_CHARS = 3000          # of controls listed past that, when a page is longer
ALL_CHARS = 400_000         # what abu is asked for: the whole page (it holds at most 5,000 refs a tab), so that the
                            # changes it reports after an action cover all of it, not just what was shown
TURN_QUIET = 6.0            # seconds without a browser call before abu lets go of the tabs (its own idle is 30 s)
READS = {"tabs.list", "page.snapshot", "page.inspect"}      # safe to send again on a new connection

_conns: dict[str, abu_client.Connection] = {}
_state: dict = {"tab": None, "key": None}
_opened: set[tuple[str, int]] = set()                       # (host key, tab) of tabs auren opened itself: the only ones it closes
_fresh: set[tuple[str, int]] = set()                        # those of this request: its next page loads in the same one
_kept: set[tuple[str, int]] = set()                         # tabs with something waiting on them this request: see keep()
_timers: dict[str, threading.Timer] = {}
_timer_lock = threading.Lock()
_cancelled: set[str] = set()                                # hosts where the user pressed Cancel on the debugging bar
_taken: set[tuple[str, int]] = set()                        # (host key, tab) the user took back in abu's popup
_events_lock = threading.Lock()                             # an event off the queue is noted before anyone else looks
_partial: set[tuple[str, int]] = set()                      # tabs whose last read was cut by abu: not the whole page
_ROLE = re.compile(r"^\s*- (\w+)")
# abu's interactive roles (extension/src/snapshot.ts)
_CONTROLS = {"button", "link", "textbox", "searchbox", "checkbox", "radio", "combobox", "listbox", "option", "menuitem",
             "menuitemcheckbox", "menuitemradio", "tab", "switch", "slider", "spinbutton", "treeitem", "DisclosureTriangle",
             "Date", "DateTime", "InputTime", "ColorWell", "clickable"}


# --- connecting --------------------------------------------------------------------------------------

def _label(h: abu_client.Host) -> str:
    return f"{h.browser_name} ({h.profile_name})" if h.profile_name else h.browser_name


def _last_used(h: abu_client.Host) -> str | None:
    """The profile folder the browser lists as last used in this host's own user-data-dir."""
    try:
        state = json.loads((Path(h.user_data_dir) / "Local State").read_text())
        return state["profile"]["last_used"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _wanted(name: str | None) -> tuple[browsers.Kind | None, str]:
    """The browser and profile asked for, by a name in the call or by browser.name and browser.profile."""
    from ..settings import current as settings
    configured = str(settings()["browser.name"]).lower()
    name = (name or "").strip()
    try:
        if name and name.lower() not in browsers.ALIASES:
            for prefix in (*browsers.ALIASES, *browsers.BY_KEY):
                if name.lower().startswith(prefix + " "):
                    profile = name[len(prefix):].strip()
                    if profile.startswith("(") and profile.endswith(")"):
                        profile = profile[1:-1].strip()
                    if profile:
                        return browsers.resolve(prefix), profile
        want_kind = browsers.resolve(name) if (name or configured != "auto") else None
        same = (configured == "auto" and not name) or (configured != "auto" and browsers.resolve(configured) == want_kind)
    except browsers.UnknownBrowser as e:
        raise BrowserError(str(e)) from None
    saved = str(settings()["browser.profile"])
    return want_kind, saved if saved != "auto" and same else ""


def _connected(want_kind: browsers.Kind | None, profile: str) -> list[abu_client.Host]:
    """The connected profiles that fit, the preferred first."""
    def fits(h: abu_client.Host) -> bool:
        return (want_kind is None or h.browser == want_kind.key) and (
            not profile or profile.casefold() in (h.profile_dir.casefold(), h.profile_name.casefold(), h.email.casefold()))

    hosts = [h for h in abu_client.connections() if fits(h)]
    default = browsers.default_kind() if hosts else None
    return sorted(hosts, key=lambda h: (not h.default_data_dir, not default or h.browser != default.key,
                                        h.profile_dir != _last_used(h)))


def _startable() -> browsers.Kind | None:
    """The browser to start when none is connected and none is named: the default one, unless abu is registered
    with another and not with it (a Firefox default, or abu set up elsewhere)."""
    default = browsers.default_kind()
    ready = [k for k in browsers.KINDS if browsers.installed(k) and abu_setup.registered(k)]
    return default if default in ready or not ready else ready[0]


def _target(name: str | None) -> abu_client.Host | obu_hosts.Target:
    """The connected profile to work in, or which one to start. Bookmarks can be read before starting it."""
    want_kind, profile = _wanted(name)
    if hosts := _connected(want_kind, profile):
        return hosts[0]
    kind = want_kind or _startable()
    if kind is None:
        raise BrowserError("no browser is connected to abu: open one where abu's extension is loaded (auren browser)")
    prof = None
    if profile:
        prof = obu_hosts.find_profile(kind, profile)
        if prof is None:
            names = ", ".join(x.label() for x in obu_hosts.profiles(kind)) or "none found"
            raise BrowserError(f"{kind.name} has no profile called {profile!r} (its profiles: {names}); "
                               "fix browser.profile, or: auren config set browser.profile auto")
    return obu_hosts.Target(kind, prof)


def _choose(name: str | None = None, start: bool = True) -> abu_client.Host:
    """Pick a profile, starting the browser if needed, and wait for abu to connect."""
    target = _target(name)
    if isinstance(target, abu_client.Host):
        return target
    kind, prof = target.kind, target.profile
    if not start or (browsers.running(kind) and prof is None):
        raise BrowserError(f"{kind.name} isn't connected to abu: add abu's extension in the profile you use "
                           f"(auren browser setup {kind.key}), or check with: auren browser")
    try:
        desktop.moved({"kind": "app", "name": kind.key})
        obu_hosts.open_in(kind, prof)             # a running browser opens a window in that profile
    except obu_hosts.SetupError as e:
        raise BrowserError(str(e)) from None
    deadline = time.monotonic() + CONNECT_WAIT
    while time.monotonic() < deadline:
        time.sleep(1)
        hosts = [h for h in abu_client.connections()
                 if h.browser == kind.key and h.default_data_dir and (prof is None or h.profile_dir == prof.dir)]
        if hosts:
            time.sleep(1.5)                      # let a fresh browser finish restoring its windows
            return hosts[0]
    raise BrowserError(f"I opened {kind.name}, but abu didn't connect within {CONNECT_WAIT} seconds. Is abu's "
                       "extension added in that profile? (auren browser)")


def _host(key: str) -> abu_client.Host:
    h = next((h for h in abu_client.connections() if h.key == key), None)
    if h is None:
        raise BrowserError("the browser isn't connected to abu any more (closed?): use browser_open")
    return h


def _conn(h: abu_client.Host) -> abu_client.Connection:
    c = _conns.get(h.key)
    if c is not None and c.host.socket == h.socket and c.host.pid == h.pid and not c.closed:
        return c
    if c is not None:
        c.close()
    try:
        c = abu_client.Connection(h, SESSION)
    except abu_client.NotConnected:
        raise                                    # _call may try a read again
    except abu_client.AbuError as e:
        raise BrowserError(f"can't talk to abu in {_label(h)}: {e.message}") from None
    _conns[h.key] = c
    return c


def _call(key: str, method: str, timeout: float = 90, **params):
    """One request to abu in that profile. A read is sent again once on a new connection if the old one went
    away; an action never is (it may have happened)."""
    for attempt in (1, 2):
        h = _host(key)
        _read_events(key)
        try:
            out = _conn(h).call(method, timeout=timeout, **params)
        except abu_client.NotConnected:
            _conns.pop(key, None)
            if attempt == 2 or method not in READS:
                raise BrowserError(f"{_label(h)} went away while auren was working in it: check the page "
                                   "before trying again") from None
        except abu_client.AbuError as e:
            _quiet(key)
            raise _error(e, key, params.get("tab")) from None
        else:
            if method != "turn.end":
                _quiet(key)
            return out
    raise AssertionError("unreachable")


def _read_events(key: str, opener: int | None = None) -> int | None:
    """Note Cancels and take-backs. Just after an input, also look for a tab it opened."""
    opened = None
    c = _conns.get(key)
    with _events_lock:
        while c is not None:
            try:
                msg = c.events.get_nowait()
            except queue.Empty:
                break
            event, params = (msg or {}).get("event"), (msg or {}).get("params") or {}
            if event == "debugger.detached" and params.get("reason") == "canceled_by_user":
                _cancelled.add(key)
            elif event == "tab.released" and params.get("by") == "user":
                _taken.add((key, params.get("tab")))
            elif event == "tab.opened" and opener is not None and params.get("opener") == opener:
                opened = params["tab"]
    return opened


def _watch_cancel(key: str) -> bool:
    """Has the user pressed Cancel on the browser's debugging bar? abu says so in an event. Then Auren must not
    end the turn: that is what lets abu attach again, so it is left to the user's next message."""
    _read_events(key)
    return key in _cancelled


def _taken_error(key: str, tab) -> BrowserError | None:
    """The error for a tab the user took back, which auren leaves alone until their next message; else None."""
    _read_events(key)
    if str(tab).strip().isdigit() and (key, int(tab)) in _taken:
        return BrowserError(f"the user took tab {int(tab)} back from auren: don't go back to it, leave it to them")
    return None


def _quiet(key: str) -> None:
    """Let abu go of the tabs once the brain has paused: a few seconds after the last call, end the turn
    (the browser's "started debugging" bar goes). A later call starts the next turn by itself."""
    timer = threading.Timer(TURN_QUIET, lambda: _end_turn(key, timer))
    timer.daemon = True
    with _timer_lock:
        old = _timers.get(key)
        _timers[key] = timer
    if old:
        old.cancel()
    timer.start()


def _end_turn(key: str, timer: threading.Timer | None = None) -> None:
    with _timer_lock:
        if timer is not None and _timers.get(key) is not timer:
            return                               # a later call replaced this timer while it was starting
        _timers.pop(key, None)
    if _watch_cancel(key):
        return
    c = _conns.get(key)
    if c is not None and not c.closed:
        with contextlib.suppress(abu_client.AbuError):
            c.call("turn.end", timeout=10, keep_cancel=True)       # a Cancel that just came stays


def new_turn() -> None:
    """The user said something new: let go of the tabs, and a Cancel from the debugging bar or a tab they took
    back is over. Each profile is reset on its own thread, so one that is slow doesn't hold up the others."""
    _fresh.clear()
    _kept.clear()
    with _timer_lock:
        timers = list(_timers.values())
        _timers.clear()
    for t in timers:
        t.cancel()
    with _events_lock:
        for key, c in tuple(_conns.items()):
            if c.closed:
                continue
            while True:                          # a Cancel or a take back from before is old news
                try:
                    c.events.get_nowait()
                except queue.Empty:
                    break
            _cancelled.discard(key)
            threading.Thread(target=_reset, args=(c,), daemon=True).start()
        _taken.clear()


def _reset(c: abu_client.Connection) -> None:
    with contextlib.suppress(abu_client.AbuError):
        c.call("turn.end", timeout=10)


_GUARDS = ("url", "title", "name", "field", "value", "same_form", "changed")      # abu's names for `expect` checks
_HINTS = {
    "stale_ref": "that item changed or went away: read the page again",
    "not_hit": "something covers that item (a popup or a banner?): read the page again, or use screen control",
    "not_focused": "the focus isn't in that field any more: read the page again",
    "expect_failed": "the page, the item or the message box changed right before it was used: read the page again "
                     "and try once more",
    "dialog_open": "the page shows a dialog (alert, confirm or 'Leave site?'): ask the user to answer it, or use "
                   "screen control",
    "blocked_site": "abu's site list blocks this page (~/.config/abu/config.toml)",
    "unsupported_page": "abu can't work in this page (browser pages, the Web Store, files, other extensions)",
    "extension_frame": "another extension (a password manager's menu?) has a frame in this page, so it can't be "
                       "read or used now: ask the user to close it, or reload the page",
    "user_cancelled": "the user cancelled auren's debugging in this tab: don't retry, ask them",
    "debugger_busy": "DevTools or another extension is debugging this tab: ask the user to close it",
    "upload_denied": "that file is outside the folders abu may upload from",
}


def _error(e: abu_client.AbuError, key: str, tab) -> BrowserError:
    if e.code == "not_held" and (taken := _taken_error(key, tab)):
        return taken
    if e.code in ("no_tab", "not_held") and tab is not None:
        if _state["tab"] == tab and _state["key"] == key:
            _state["tab"] = None
        return BrowserError(f"tab {tab} is gone or isn't auren's. {_tab_list(key)}")
    if e.code == "held_by_other":
        return BrowserError("another agent is working in that tab: leave it to them")
    if e.code == "user_cancelled":
        _cancelled.add(key)
    if (e.data or {}).get("enter") == "not_pressed":        # input.type: the text went in, no Enter reached the page
        return BrowserError("typed, but didn't send: the page changed it right before Enter. Read the box, and send "
                            "it only if it still says the right thing")
    msg = _HINTS.get(e.code, f"browser: {e.message}")
    if e.code == "expect_failed" and (guard := (e.data or {}).get("guard")) in _GUARDS:
        msg += f" (the check that failed: {guard})"
    if e.applied in ("yes", "unknown"):
        msg += ". It may have happened already: read the page before trying again"
    elif e.applied == "no":
        msg += ". Nothing was done"
    error = BrowserError(msg)
    error.untouched = e.applied == "no"          # abu's word that no input went to the page
    error.code = e.code
    return error


# --- tabs -----------------------------------------------------------------------------------------

def _tabs(key: str) -> list[dict]:
    return _call(key, "tabs.list")["tabs"]


def _mine(tabs: list[dict]) -> list[dict]:
    return [t for t in tabs if (t.get("held") or {}).get("session") == SESSION]


def _apps(tabs: list[dict]) -> list[dict]:
    """Web-app windows (Discord, WhatsApp, ...) nobody holds: auren may claim them."""
    return [t for t in tabs if t.get("window_type") == "app" and not t.get("held")]


def _current_key() -> str:
    return _state["key"] or _choose(start=False).key


def _tab(tab: int | None) -> int:
    t = tab or _state["tab"]
    if not t:
        raise BrowserError(f"no browser tab selected. {_tab_list(_state['key'])}")
    if taken := _taken_error(_state["key"], t):
        raise taken
    return int(t)


def _fmt(tabs: list[dict], key: str) -> str:
    here = _state["key"] == key
    return "\n".join(f"[{t['tab']}] {(t.get('title') or '(no title)')[:70]} — "
                     f"{obu_browser._mask_url(t.get('url') or '')[:90]}"
                     f"{' (current)' if here and t['tab'] == _state['tab'] else ''}" for t in tabs)


def _tab_list(key: str | None, wrap: bool = True) -> str:
    """What to do next, with auren's tabs. Never starts the browser, and never fails."""
    if key is None:
        return "Use browser_open for a page, or browser_tabs to see what is open."
    try:
        tabs = _mine(_tabs(key))
    except BrowserError:
        return "Use browser_open for a page, or browser_tabs to see what is open."
    if not tabs:
        return "Auren has no tabs open: use browser_open."
    rows = _fmt(tabs, key)
    return "Auren's tabs (use browser_switch to pick one):\n" + (safety.untrusted(rows, "web page titles") if wrap else rows)


def _pick(key: str, which, tabs: list[dict]) -> dict:
    w = str(which).strip().lower()
    if not tabs:
        raise BrowserError("auren has no tabs open: use browser_open")
    if w.isdigit():
        hits = [t for t in tabs if str(t["tab"]) == w]
    else:
        words = w.split()
        hits = [t for t in tabs if words and all(x in f"{t.get('title', '')} {t.get('url', '')}".lower() for x in words)]
    if len(hits) == 1:
        return hits[0]
    raise BrowserError(f"{'several tabs match' if hits else 'no tab matches'} '{which}': name one by its number.\n"
                       + safety.untrusted(_fmt(hits or tabs, key), "web page titles"))


# --- for a module that works in a tab itself (chat.py) ------------------------------------------------

def _app_profile(h: abu_client.Host, web: dict) -> bool:
    """A shortcut's --profile-directory names a folder, never another profile's display name."""
    folder = desktop.webapp_flag(web, "profile-directory")
    data = desktop.webapp_flag(web, "user-data-dir")
    return (h.user_data_dir == data if data else h.default_data_dir) and (not folder or h.profile_dir == folder)


def shortcut(web: dict) -> dict:
    """The web app shortcut as auren runs it: one with no profile of its own opens in browser.profile's."""
    kind, profile = _wanted(None)
    if not profile or desktop.webapp_flag(web, "profile-directory") or desktop.webapp_flag(web, "user-data-dir"):
        return web
    kind = kind or browsers.default_kind()
    if kind and (found := obu_hosts.find_profile(kind, profile)):
        return {**web, "flags": [*web.get("flags", []), f"--profile-directory={found.dir}"]}
    return web


def profiles(web: dict | None = None) -> list[str]:
    """A shortcut with profile flags goes by them; else, like ordinary tabs, by the configured browser and profile."""
    if web and (desktop.webapp_flag(web, "profile-directory") or desktop.webapp_flag(web, "user-data-dir")):
        return [h.key for h in _connected(None, "") if _app_profile(h, web)]
    return [h.key for h in _connected(*_wanted(None)) if not web or _app_profile(h, web)]


def browser_of(key: str) -> str:
    """Which browser a profile is in (brave, chrome, …): its windows' class holds that name."""
    return _host(key).browser


def tabs(key: str) -> list[dict]:
    return _tabs(key)


def taken(key: str, tab: int) -> bool:
    """Did the user take this tab back? Then it is left alone until their next message."""
    return _taken_error(key, tab) is not None


def use(key: str, t: dict) -> None:
    """Make a tab (as tabs() lists it) the current one, claiming it unless auren holds it already. A claimed
    tab is only ever released, never closed."""
    if (t.get("held") or {}).get("session") != SESSION:
        _call(key, "tabs.claim", tab=t["tab"], group=False)
    _state.update(tab=t["tab"], key=key)


def keep(key: str, tab: int) -> None:
    """Something is waiting on this page (typed text, a question about it): don't load another page over it."""
    _fresh.discard((key, tab))
    _kept.add((key, tab))


def request(key: str, method: str, tab: int, **params):
    """One abu request about a tab, with the browser tools' errors and end of turn."""
    if error := _taken_error(key, tab):
        raise error
    return _call(key, method, tab=tab, **params)


# --- showing a tab ------------------------------------------------------------------------------------

# What a browser puts after the tab's title: its name (Edge: "and 2 more pages - Personal - …" first).
_SUFFIX = r"(?: and \d+ more pages?(?: [-–—] [^-–—]+)?)?(?: [-–—] [^-–—]+)?$"


def _window_of(t: dict, browser: str, profile: str = "") -> dict | None:
    """A web app by its class, a browser by its active tab's title. Of windows titled alike, the one focused
    last: one auren just made is, and otherwise they show the same page."""
    title = t.get("title") or ""
    wins = [w for w in desktop.windows() if w.get("mapped", True)]
    if t.get("window_type") == "app":
        # An app window's class names its site and profile, not the browser ("chrome-x.com__-Default" in Helium).
        app = {"url": t.get("url") or "", "flags": [f"--profile-directory={profile}"]}
        hits = [w for w in wins if desktop.webapp_window(app, [w])]
        if len(hits) != 1:                  # two windows of one site, or the page went to another site
            hits = [w for w in hits or wins if title and w.get("title") == title
                    and ("__" in (w.get("class") or "") or browser in (w.get("class") or "").lower())]
    else:                                   # only that browser's: a terminal titled like the tab is never touched
        hits = [w for w in wins if title and re.match(re.escape(title) + _SUFFIX, w.get("title") or "")
                and browser in (w.get("class") or "").lower() and "__" not in w["class"]]
    return min(hits, key=lambda w: w.get("focusHistoryID", 99), default=None)


def window(key: str, tab: int, activate: bool) -> dict | None:
    """In the background, identify the window by the tab already active in it."""
    tabs = _tabs(key)
    t = next(t for t in tabs if t["tab"] == tab)
    if not t.get("active"):
        if activate:
            request(key, "tabs.activate", tab)
        elif t["window_type"] != "app":
            t = next((x for x in tabs if x["window"] == t["window"] and x.get("active")), t)
    for attempt in range(3):                 # the window title can lag behind activation
        if attempt:
            time.sleep(0.15)
        if w := _window_of(t, browser_of(key), _host(key).profile_dir):
            return w
    return None


def show_tab(key: str, tab: int) -> str:
    """Bring the tab forward when wanted. abu emulates focus, so only the desktop can confirm it."""
    view = desktop.current_view()
    front = view.may_show()
    try:
        w = window(key, tab, front)
        if w and front and view.may_show():
            if not w["workspace"]["name"].startswith("special:"):
                desktop.hide_scratchpad()
            desktop.show_window(w)
            if (any(t["tab"] == tab and t.get("active") for t in _tabs(key))
                    and screen.active_window() == w["address"] and desktop.workspace() == w["workspace"]["name"]):
                return "on screen"
        if not view.may_show():
            return "in the background" + (f" on workspace {w['workspace']['name']}" if w else "")
    except Exception:  # noqa: BLE001 - a window that can't be shown doesn't prevent reading the page
        log.warning("couldn't show tab %s", tab, exc_info=True)
    return "couldn't be brought forward" if front else "in the background"


# --- reading ------------------------------------------------------------------------------------

def _observed(r: dict) -> str:
    """What an action changed on the page (all of it: abu compares the whole page, not just what was shown). A
    page that an action went to is shown as a read shows it, not whole."""
    o = r.get("observation") or {}
    text = (o.get("text") or "").strip()
    if o.get("kind") == "none" or not text:
        return "(nothing on the page changed)"
    unsettled = "" if o.get("settled", True) else " (still changing)"
    if o.get("kind") == "full":
        shown, more = _shown(text)
        return f"The page now{unsettled}:\n" + "\n".join([shown, *more])
    if len(text) > MAX_CHARS:
        cut = text.rfind("\n", 0, MAX_CHARS)
        text = text[:cut if cut > 0 else MAX_CHARS] + "\n… (more changes than fit: read the page)"
    return f"What changed on the page{unsettled} (- before, + now):\n{text}"


def _shown(snapshot: str) -> tuple[str, list[str]]:
    """What the brain is given of a page's outline: the first MAX_CHARS (cut at a line), and for a longer page the
    controls past that: the last ones that fit EXTRA_CHARS, since a chat's message box is at the end of its page."""
    if len(snapshot) <= MAX_CHARS:
        return snapshot, []
    cut = snapshot.rfind("\n", 0, MAX_CHARS)
    cut = cut if cut > 0 else MAX_CHARS
    rest = [line for line in snapshot[cut:].splitlines()
            if "[ref=" in line and (m := _ROLE.match(line)) and m.group(1) in _CONTROLS]
    keep, size = [], 0
    for line in reversed(rest):
        if size + len(line) > EXTRA_CHARS:
            break
        keep.append(line)
        size += len(line)
    keep.reverse()
    if len(keep) < len(rest):
        keep.insert(0, f"… ({len(rest) - len(keep)} more controls not listed here)")
    return snapshot[:cut], keep


def browser_read(tab: int | None = None, *, fresh: bool = False) -> str:
    key, t = _current_key(), _tab(tab)
    r = _call(key, "page.snapshot", tab=t, max_chars=ALL_CHARS)
    if fresh:                           # a web app can finish loading before it draws its first controls
        end = time.monotonic() + 3
        for _ in range(8):
            outline = r.get("snapshot") or ""
            if len(outline) >= 80 or any((m := _ROLE.match(line)) and m[1] in _CONTROLS
                                         for line in outline.splitlines()):
                break
            time.sleep(0.25)
            left = end - time.monotonic()
            if left <= 0:
                break
            r = request(key, "page.snapshot", t, max_chars=ALL_CHARS, timeout=left)
    shown, more = _shown((r.get("snapshot") or "").rstrip())
    lines = [f"Title: {r.get('title', '')}", f"URL: {obu_browser._mask_url(r.get('url', ''))}", "",
             "The page as an outline. Use an item's ref (like e12) with browser_click / browser_type:", shown]
    if more:
        lines += ["… (the page is longer: its other controls follow, the last ones that fit)", *more]
    if r.get("truncated"):
        _partial.add((key, t))
        lines.append("… (the page is too long to read to the end)")
    else:
        _partial.discard((key, t))
    return "\n".join(lines)


_REF = re.compile(r"\[?(?:ref=)?e?(\d+)\]?")


def _ref(key: str, tab: int, target: str) -> str:
    """The ref a target names: a ref (e12), its number (12), or words of its label (looked up with abu's
    find: exactly that name first, then a name holding the words)."""
    target = str(target).strip()
    m = _REF.fullmatch(target)
    if m:
        return f"e{m.group(1)}"
    want = target.casefold()
    refs = _call(key, "page.snapshot", tab=tab, find=target, max_chars=4000).get("refs") or {}
    words = re.findall(r"\w+", want)
    for test in (lambda n: n == want, lambda n: want in n,
                 lambda n: bool(words) and all(w in re.findall(r"\w+", n) for w in words)):
        hits = [ref for ref, info in refs.items() if test((info.get("name") or "").casefold())]
        if hits:
            return hits[0]
    raise BrowserError(f"nothing on the page matches '{target}': read the page and use an item's ref")


# --- tools ----------------------------------------------------------------------------------------

def _norm(u: str):
    p = urlsplit(u or "")
    return (p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/"), p.query, p.fragment)


def _app_page(url: str):
    """The address within an app, allowing for a redirect from e.g. youtube.com to www.youtube.com."""
    host = desktop.web_host(url)
    _, _, path, query, fragment = _norm(url)
    if host == "x.com" and path == "/home":
        path = ""
    return host, path, query, fragment


def launch_webapp(web: dict, url: str, before: set[tuple[str, int]],
                  matches: Callable[[str], bool]) -> tuple[str, int] | None:
    """Wait for the shortcut's new app tab. An ordinary tab can be on the very same page."""
    default = browsers.default_kind()
    aside = not desktop.current_view().may_show()           # they moved on: it opens out of their way
    seen = {w["address"] for w in desktop.windows()} if aside else set()
    desktop.start_webapp(web, url, aside=aside)
    end = time.monotonic() + CONNECT_WAIT
    while time.monotonic() < end:
        time.sleep(0.5)
        for h in abu_client.connections():
            if (default and h.browser != default.key) or not _app_profile(h, web):
                continue
            for t in _apps(_tabs(h.key)):
                if (h.key, t["tab"]) in before or taken(h.key, t["tab"]):
                    continue
                if matches(t.get("url") or ""):
                    use(h.key, t)
                    if aside and (w := desktop.webapp_window(web, [w for w in desktop.windows()
                                                                   if w["address"] not in seen])):
                        desktop.move_window(w, "empty")
                    return h.key, t["tab"]
    return None


def _open_webapp(web: dict, url: str, new_tab: bool) -> str | None:
    """Work in the site's installed app, starting it if needed. None when a browser tab is the right place: a
    request that mustn't change the screen, with the app closed or showing something else."""
    before, found = set(), []
    web = shortcut(web)
    page = _app_page(url)
    opening = page[1:] == ("", "", "") or page == _app_page(web["url"])     # "open YouTube": no page in particular
    view = desktop.current_view()
    for key in profiles(web):
        for t in _tabs(key):
            before.add((key, t["tab"]))
            if t.get("window_type") == "app" and desktop.web_host(t.get("url") or "") == page[0]:
                found.append((key, t))
    if found:       # the window already on that page, else the one auren is in, else one it holds, else another
        def rank(f: tuple[str, dict]) -> tuple[bool, bool, int]:
            holder = (f[1].get("held") or {}).get("session")
            return (_app_page(f[1]["url"]) != page, (f[0], f[1]["tab"]) != (_state["key"], _state["tab"]),
                    0 if holder == SESSION else 1 if holder is None else 2)
        key, t = min(found, key=rank)
        there = opening or _app_page(t["url"]) == page
        if there or not (new_tab or view.quiet or (key, t["tab"]) in _kept):      # else what it shows stays
            tab = t["tab"]
            if error := _taken_error(key, tab):
                raise error
            if t.get("held") and t["held"]["session"] != SESSION:
                raise BrowserError("another agent is working in that tab: leave it to them")
            use(key, t)
            return _read_tab(key, tab, f": working in the {web['name']} web app", navigate="" if there else url)
    if view.quiet:
        return None
    if not found and (w := desktop.webapp_window(web, desktop.windows())):
        if view.may_show():
            desktop.hide_scratchpad()
            desktop.show_window(w)
        raise BrowserError(f"The {web['name']} web app is open but abu can't reach it. Use screen control there.")
    # The new app window can already have redirected, for instance to a login page.
    if opened := launch_webapp(web, url, before, lambda at: desktop.web_host(at) == page[0]):
        return _read_tab(*opened, f": working in the {web['name']} web app", fresh=True)
    raise BrowserError(f"I started the {web['name']} web app, but abu couldn't reach its window. Use screen control there.")


def _read_tab(key: str, tab: int, note: str = "", *, navigate: str = "", fresh: bool = False) -> str:
    where = show_tab(key, tab)
    if navigate:
        request(key, "page.navigate", tab, url=navigate)
    page = browser_read(tab, fresh=fresh)
    return f"(tab {tab} in {_label(_host(key))}{note})\n{where}\n{page}"


class _Where:
    """A profile's folder, for browser.py's bookmark lookup."""

    def __init__(self, h: abu_client.Host):
        self.h = h

    def label(self) -> str:
        return _label(self.h)

    def profile_path(self) -> Path:
        return Path(self.h.user_data_dir) / self.h.profile_dir


def _own_window(browser: str) -> bool:
    """Should a page get a window of its own, on an empty workspace, rather than a tab in the browser's last
    window? Yes when the user's screen is filled, unless that last window has a workspace to itself already."""
    try:
        wins = [w for w in desktop.windows() if w.get("mapped", True)]
    except desktop.DesktopError:
        return False
    ours = [w for w in wins if browser in (w.get("class") or "").lower() and "__" not in w["class"]]
    if ours:
        last = min(ours, key=lambda w: w.get("focusHistoryID", 0))
        if sum(w["workspace"]["name"] == last["workspace"]["name"] for w in wins) == 1:
            return False
    return desktop.make_room()


def browser_open(url: str, browser: str = "", show: bool | None = None, new_tab: bool = False) -> str:
    view = desktop.current_view()
    if show is not None:                    # it holds for the rest of the request
        view.show = show
    if "…" in url:
        raise BrowserError("that URL is shortened for display; open bookmarks with 'bookmark:<name>' instead")
    if url.startswith("bookmark:"):
        target = _target(browser)
        where = _Where(target) if isinstance(target, abu_client.Host) else obu_browser.Link(target)
        url = obu_browser._bookmark_url(url.removeprefix("bookmark:"), where)
    elif not browser and url.lower() in ("twitter", "x"):
        url = "https://x.com"
    elif not re.match(r"^[a-z][a-z0-9+.-]*:", url, re.I):
        url = "https://" + url
    if not browser and (web := desktop.webapp_for(url)):
        if result := _open_webapp(web, url, new_tab):
            return result
    try:
        h = _choose(browser or None, start=not view.quiet)
    except BrowserError as e:
        if not view.quiet:
            raise
        raise BrowserError(f"{e}. To open it on the computer, pass show=True") from None
    tabs = _tabs(h.key)
    mine = _mine(tabs)
    if not browser:
        app = next((t for t in [*mine, *_apps(tabs)] if t.get("window_type") == "app"
                    and _norm(t.get("url")) == _norm(url) and not taken(h.key, t["tab"])), None)
        if app:
            use(h.key, app)
            return _read_tab(h.key, app["tab"], ": working in the web-app window already open, which stays the user's")
    same = next((t["tab"] for t in mine if t.get("window_type") != "app" and _norm(t.get("url")) == _norm(url)), None)
    if same:
        _state.update(tab=same, key=h.key)
        return _read_tab(h.key, same, ", already open: switched to it")
    current = (h.key, _state["tab"])
    if (not new_tab and _state["key"] == h.key and current in _fresh
            and any(t["tab"] == current[1] and t.get("window_type") != "app" for t in mine)):
        return _read_tab(*current, ": the tab opened for this request, now on this page", navigate=url)
    # abu hands back a tab already showing the page, the user's own too (claimed, so never navigated or closed).
    # Not an app window when a browser was named, nor a tab they took back.
    there = [t for t in tabs if _norm(t.get("url")) == _norm(url)]
    own = {}
    if any((browser and t.get("window_type") == "app") or taken(h.key, t["tab"]) for t in there):
        own["new_tab"] = True
    front = view.may_show()
    if not any(t.get("window_type") == "normal" for t in tabs):
        if view.quiet:
            raise BrowserError("no browser window is open for a background tab (to open one on the computer, "
                               "pass show=True)")
        desktop.moved({"kind": "app", "name": h.browser})
    if front and (not there or own) and _own_window(h.browser):
        own["new_window"] = True
    r = _call(h.key, "tabs.open", url=url, group=False, active=front, claim=True, **own)
    if "new_window" in own and not r.get("new_window"):
        desktop.room_note()     # an older abu put the tab in the window there was: nothing to say about workspaces
    if not r.get("reused"):                                  # abu can hand back one auren held (after a redirect)
        _opened.add((h.key, r["tab"]))
        _fresh.add((h.key, r["tab"]))
    _state.update(tab=r["tab"], key=h.key)
    return _read_tab(h.key, r["tab"], ": the tab they already had open, which stays theirs"
                     if r.get("reused") == "claimed" else "")


def resolve(target: str, tab: int | None = None) -> str:
    """The ref a target names, looked up once: words of a label can name another item the next time they are
    looked up, so tools.py checks and acts on this ref."""
    key, t = _current_key(), _tab(tab)
    return _ref(key, t, target)


def _name_of(key: str, tab: int, ref: str) -> str:
    return _call(key, "page.inspect", tab=tab, ref=ref).get("name") or ""


def browser_click(target: str, tab: int | None = None, expect_download: bool = False, guard: dict | None = None) -> str:
    """Click an item. `guard` (abu's expect: url, name, field, value, same_form) is checked by abu right before
    the click; the item's own name is always part of it, so what is clicked is what was named."""
    key, t = _current_key(), _tab(tab)
    ref = _ref(key, t, target)
    expect = dict(guard or {})
    expect.setdefault("name", _name_of(key, t, ref))
    r = _call(key, "input.click", timeout=120 if expect_download else 90, tab=t, ref=ref, expect=expect,
              expect_download=expect_download)
    msg = f"clicked “{expect['name'][:60]}”"
    if expect_download:
        d = r.get("download")
        if not d:
            return msg + ("; no download started within 60 s. The browser is probably showing its own popup (for "
                          "example 'Download multiple files: Allow / Block'), which auren can't click. Ask the user to "
                          "answer it, then check recent_downloads.")
        if d.get("state") != "complete":
            return msg + f"; a download started but hasn't finished ({d.get('note') or d.get('state')}): check recent_downloads"
        return msg + f"; downloaded {d.get('path')}"
    return msg + "\n\n" + _after_input(key, t, r)


def _after_input(key: str, tab: int, result: dict) -> str:
    # abu already holds a page-opened tab as claimed. It never goes in _opened.
    if (child := _read_events(key, opener=tab)) and not _taken_error(key, child):
        _state.update(key=key, tab=child)
        try:
            return _read_tab(key, child, ", opened by the page", fresh=True)
        except BrowserError:        # it closed again (a payment popup, a download): the input still happened
            _state.update(tab=tab)
    return _observed(result)


def label_of(target: str, tab: int | None = None) -> str | None:
    """The name of the item `target` names, without clicking (for the safety check); None if it's gone."""
    key, t = _current_key(), _tab(tab)
    try:
        return _name_of(key, t, _ref(key, t, target))
    except BrowserError:
        return None


def pin(target: str, is_field: bool = False, tab: int | None = None) -> str | None:
    """The ref itself: it never moves to another element, and abu refuses it once the element changed."""
    key, t = _current_key(), _tab(tab)
    try:
        ref = _ref(key, t, target)
        info = _call(key, "page.inspect", tab=t, ref=ref)
    except BrowserError:
        return None
    return ref if (info.get("editable") or not is_field) else None


def page() -> dict:
    """The auren tab now: browser, tab and address (what a confirmation is bound to), and its title."""
    key, t = _current_key(), _tab(None)
    now = next((x for x in _tabs(key) if x["tab"] == t), None)
    if now is None:
        raise BrowserError(f"tab {t} is gone. {_tab_list(key)}")
    return {"browser": key, "tab": t, "url": now.get("url") or "", "title": now.get("title") or ""}


def value_of(target: str, tab: int | None = None) -> str | None:
    key, t = _current_key(), _tab(tab)
    try:
        return _call(key, "page.inspect", tab=t, ref=_ref(key, t, target)).get("value")
    except BrowserError:
        return None


def same_box(button: str, field: str, tab: int | None = None) -> bool:
    """Does this button send this field: abu puts both in the same form or composer box."""
    key, t = _current_key(), _tab(tab)
    try:
        a = _call(key, "page.inspect", tab=t, ref=_ref(key, t, button)).get("form")
        b = _call(key, "page.inspect", tab=t, ref=_ref(key, t, field)).get("form")
    except BrowserError:
        return False
    return a is not None and a == b


def field_of(target: str, tab: int | None = None) -> dict | None:
    """A field's label and whether it's a search box; None if it's gone or isn't a field."""
    key, t = _current_key(), _tab(tab)
    try:
        info = _call(key, "page.inspect", tab=t, ref=_ref(key, t, target))
    except BrowserError:
        return None
    if not info.get("editable"):
        return None
    return {"label": info.get("name") or "", "search": bool(info.get("search"))}


_NOTES = {"lines": "the box joined the lines (typed as one line)",
          "differs": "the box reads differently from what was typed",
          "unchecked": "couldn't check what the box holds (it may have added to existing text)"}


def browser_type(target: str, text: str, submit: bool = False, tab: int | None = None, guard: dict | None = None) -> str:
    """Type into a field (replacing what it holds), read it back, and with submit press Enter once, only when
    the box holds exactly the text. `guard`: as for browser_click, checked before the first key."""
    key, t = _current_key(), _tab(tab)
    ref = _ref(key, t, target)
    params = {"expect": guard} if guard else {}
    if not submit:
        keep(key, t)
    r = _call(key, "input.type", tab=t, ref=ref, text=text, replace=True, submit=submit, **params)
    check = r.get("check")
    if check != "ok":
        if submit:          # abu pressed nothing: what would be sent isn't (only) what was asked for
            raise BrowserError(f"typed, but didn't send: {_NOTES.get(check, check)}. Read the page to check")
        if check == "differs" and r.get("value") is not None:
            return f"typed, but the box now reads “{str(r['value'])[:120]}”: check it"
        return f"typed, but {_NOTES.get(check, check)}: read the page to check"
    if submit:
        return "typed and submitted\n\n" + _after_input(key, t, r)
    return "typed"


def browser_scroll(direction: str = "down", tab: int | None = None) -> str:
    key, t = _current_key(), _tab(tab)
    r = _call(key, "input.scroll", tab=t, direction="up" if direction == "up" else "down")
    if not r.get("moved"):
        return f"the page didn't scroll {direction} (already at the {'top' if direction == 'up' else 'end'}?)"
    seen = _observed(r)
    if seen.startswith("(nothing"):
        if (key, t) in _partial:
            return f"scrolled {direction}. Nothing new in what auren reads, but the page is longer than it can read"
        return f"scrolled {direction}. The outline auren reads has no new items: it already holds the whole page"
    return f"scrolled {direction}\n\n{seen}"


def browser_tabs(browser: str = "") -> str:
    """Auren's tabs, and the web-app windows it can work in."""
    h = _choose(browser or None, start=False) if browser or not _state["key"] else _host(_state["key"])
    tabs = _tabs(h.key)
    mine, apps = _mine(tabs), _apps(tabs)
    out = f"Auren's tabs in {_label(h)}:\n{_fmt(mine, h.key)}" if mine else f"auren has no tabs open in {_label(h)}"
    if apps:
        out += "\nWeb apps open (browser_switch works in one):\n" + _fmt(apps, h.key)
    return out


def browser_switch(tab: str, browser: str = "", show: bool | None = None) -> str:
    """Make one of auren's tabs, or a web-app window, the current one and read it. A web app is claimed:
    auren works in it but never closes it."""
    h = _choose(browser or None, start=False) if browser or not _state["key"] else _host(_state["key"])
    tabs = _tabs(h.key)
    if taken := _taken_error(h.key, tab):        # by number: an ordinary tab taken back isn't there to pick
        raise taken
    t = _pick(h.key, tab, _mine(tabs) + _apps(tabs))
    if taken := _taken_error(h.key, t["tab"]):   # by words
        raise taken
    if show is not None:
        desktop.current_view().show = show
    use(h.key, t)
    return _read_tab(h.key, t["tab"])


def _let_go(key: str, t: dict) -> str:
    """Close a tab auren opened itself; release any other (a web app it claimed, or a tab that the user's own page
    opened: abu holds those as "opened" too, but they are the user's)."""
    if (key, t["tab"]) in _opened and t["held"]["how"] == "opened":
        _call(key, "tabs.close", tab=t["tab"])
        _opened.discard((key, t["tab"]))
        return "closed"
    _call(key, "tabs.release", tab=t["tab"])
    return "left open (the user's)"


def browser_close_tab(tab: str = "", browser: str = "") -> str:
    key = _choose(browser or None, start=False).key if browser else _current_key()
    which = tab or (_state["tab"] if _state["key"] == key else None)
    if not which:
        raise BrowserError(f"no tab named and none is current. {_tab_list(key)}")
    if taken := _taken_error(key, which):
        raise taken
    t = _pick(key, which, _mine(_tabs(key)))
    how = _let_go(key, t)
    if _state["tab"] == t["tab"] and _state["key"] == key:
        _state["tab"] = None
    return f"tab {t['tab']} {how}. {_tab_list(key, wrap=False)}"


def browser_close(keep_current: bool = False) -> str:
    key = _state["key"]
    if key is None:
        try:
            key = _choose(start=False).key
        except BrowserError:
            return "no auren tabs are open (the browser isn't connected)"
    tabs = _mine(_tabs(key))
    kept = next((t for t in tabs if t["tab"] == _state["tab"]), None) if keep_current else None
    if keep_current and kept is None:
        _state["tab"] = None
        raise BrowserError(f"no current tab to keep, so nothing was closed. {_tab_list(key)}")
    closed, released, failed = [], [], []
    for t in tabs:
        try:
            if t is kept:
                _call(key, "tabs.release", tab=t["tab"])
                _opened.discard((key, t["tab"]))
            elif _let_go(key, t) == "closed":
                closed.append(t)
            else:
                released.append(t)
        except BrowserError as e:
            failed.append((t, str(e)))
    if kept and any(t is kept for t, _ in failed):
        kept = None
    _state["tab"] = None
    if not _watch_cancel(key):
        with contextlib.suppress(BrowserError):
            _call(key, "turn.end", keep_cancel=True)      # the browser's "started debugging" bar goes
    out = "Closed:\n" + _fmt(closed, key) if closed else "No tabs to close that auren opened."
    if kept:
        out += "\nKept open (the current tab, the user's now):\n" + _fmt([kept], key)
    if released:
        out += "\nLeft open (not opened by auren: the user's web apps and tabs):\n" + _fmt(released, key)
    if failed:
        out += "\nCouldn't close: " + "; ".join(f"tab {t['tab']}: {why}" for t, why in failed)
    return out


# --- the profile's own files: bookmarks and downloads ----------------------------------------------------

def _profile_in_use(browser: str) -> _Where:
    """The profile auren's current tab is in (when no other browser is named), else the one _choose picks."""
    if not browser and _state["key"]:
        return _Where(_host(_state["key"]))
    return _Where(_choose(browser or None, start=False))


def profile_for_files() -> _Where | obu_browser.Link:
    """The profile the tools would use, to read its files: it needn't be started or connected."""
    target = _target(None)
    return _Where(target) if isinstance(target, abu_client.Host) else obu_browser.Link(target)


def bookmarks(query: str = "", browser: str = "") -> str:
    """Bookmarks of the profile abu is connected to (those of Open Browser Use's choice when none is)."""
    try:
        where = _profile_in_use(browser)
    except BrowserError:
        return obu_browser.bookmarks(query, browser)
    words = query.lower().split()
    hits = [(n, u) for n, u in obu_browser._bookmarks(where) if all(w in n.lower() for w in words)]
    if not hits:
        return f"no {where.label()} bookmarks match '{query}'"
    return "\n".join(f"{n} → {obu_browser._mask_url(u)}" for n, u in hits[:30]) + \
        "\n(open one with browser_open('bookmark:<name>'))"


def recent_downloads(browser: str = "", minutes: int = 30) -> str:
    """Files in the download folder of the profile abu is connected to (abu itself reports only downloads that
    started while auren held a tab)."""
    try:
        where = _profile_in_use(browser)
    except BrowserError:
        return obu_browser.recent_downloads(browser, minutes)
    folder = obu_browser.download_dir(where)
    cutoff = time.time() - minutes * 60
    files = sorted((f for f in folder.iterdir() if f.is_file() and f.stat().st_mtime > cutoff),
                   key=lambda f: -f.stat().st_mtime) if folder.is_dir() else []
    return "\n".join(f"{f} ({f.stat().st_size // 1024} KB)" for f in files[:15]) or f"no downloads in the last {minutes} minutes"
