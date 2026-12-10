"""Browser tools through abu (auren-browser-use), for the team's trial: config.toml browser.use = "abu".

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
- Auren's tabs are the ones it opened, plus web-app windows (Discord, WhatsApp) the user has open:
  browser_tabs lists those too, and browser_switch claims one. abu works in app windows and background tabs
  without taking the user's focus. Claimed tabs are only ever released, never closed.
- abu holds the browser's debugger on a tab while it works (the "started debugging" bar). A few seconds
  after the last browser call, Auren ends the turn so abu lets go.
- Page text is untrusted: the tools layer wraps results. abu's error messages never hold page text.
"""

from __future__ import annotations

import contextlib
import json
import re
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from .. import safety
from . import abu_client, browsers
from . import browser as obu_browser
from . import obu as obu_hosts
from .browser import RISKY_CLICK, BrowserError, bookmarks, recent_downloads  # noqa: F401 - same as Open Browser Use's

SESSION = "auren"
CONNECT_WAIT = 25
MAX_CHARS = 15000           # of the page's outline (browser.py read 5,000 characters of text and up to 150 items)
EXTRA_CHARS = 3000          # of controls listed past the cut, when a page is longer than that
ALL_CHARS = 400_000         # a controls-only outline of any page (abu holds at most 5,000 refs per tab)
TURN_QUIET = 6.0            # seconds without a browser call before abu lets go of the tabs (its own idle is 30 s)
READS = {"tabs.list", "page.snapshot", "page.inspect"}      # safe to send again on a new connection

_conns: dict[str, abu_client.Connection] = {}
_state: dict = {"tab": None, "key": None}
_cut: set[tuple[str, int]] = set()                          # tabs whose last read was longer than MAX_CHARS
_timers: dict[str, threading.Timer] = {}
_REF_AT = re.compile(r"\[ref=(e\d+)\]")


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


def _choose(name: str | None = None, start: bool = True) -> abu_client.Host:
    """The browser profile to work in, by the same rules as obu.choose: a browser named by the brain or
    browser.name, a profile named by browser.profile (by folder, name or account email); else a connected
    one, preferring the user's own browser data, the default browser and its last-used profile. If none is
    connected and `start`, start the browser (or open a window in the profile) and wait for abu to connect."""
    from ..settings import current as settings
    configured = str(settings()["browser.name"]).lower()
    try:
        want_kind = browsers.resolve(name) if (name or configured != "auto") else None
        same = (configured == "auto" and not name) or (configured != "auto" and browsers.resolve(configured) == want_kind)
    except browsers.UnknownBrowser as e:
        raise BrowserError(str(e)) from None
    saved = str(settings()["browser.profile"])
    profile = saved if saved != "auto" and same else ""

    def fits(h: abu_client.Host) -> bool:
        return (want_kind is None or h.browser == want_kind.key) and (
            not profile or profile.casefold() in (h.profile_dir.casefold(), h.profile_name.casefold(), h.email.casefold()))

    hosts = [h for h in abu_client.connections() if fits(h)]
    if hosts:
        default = browsers.default_kind()
        return min(hosts, key=lambda h: (not h.default_data_dir, not default or h.browser != default.key,
                                         h.profile_dir != _last_used(h)))
    kind = want_kind or browsers.default_kind()
    if kind is None:
        raise BrowserError("no browser is connected to abu: open one where abu's extension is loaded (abu doctor)")
    not_loaded = (f"{kind.name} isn't connected to abu: load abu's extension in the profile you use "
                  f"(abu setup {kind.key}), or check with abu doctor")
    if not start or (browsers.running(kind) and not profile):
        raise BrowserError(not_loaded)
    try:
        obu_hosts.open_in(kind, _Folder(profile) if profile else None)    # a running browser opens a window there
    except obu_hosts.SetupError as e:
        raise BrowserError(str(e)) from None
    deadline = time.monotonic() + CONNECT_WAIT
    while time.monotonic() < deadline:
        time.sleep(1)
        hosts = [h for h in abu_client.connections() if fits(h)]
        if hosts:
            time.sleep(1.5)                      # let a fresh browser finish restoring its windows
            return hosts[0]
    raise BrowserError(f"I opened {kind.name}, but abu didn't connect within {CONNECT_WAIT} seconds. Is abu's "
                       "extension loaded in that profile? (abu doctor)")


class _Folder:
    """A profile folder, for obu.open_in (it needs only .dir)."""

    def __init__(self, folder: str):
        self.dir = folder


def _host(key: str) -> abu_client.Host:
    h = next((h for h in abu_client.connections() if h.key == key), None)
    if h is None:
        raise BrowserError("the browser isn't connected to abu any more (closed?): use browser_open")
    return h


def _conn(h: abu_client.Host) -> abu_client.Connection:
    c = _conns.get(h.key)
    if c is not None and c.host.socket == h.socket and c.host.pid == h.pid and not c._closed:
        return c
    if c is not None:
        c.close()
    try:
        c = abu_client.Connection(h, SESSION)
    except abu_client.AbuError as e:
        raise BrowserError(f"can't talk to abu in {_label(h)}: {e.message}") from None
    _conns[h.key] = c
    return c


def _call(key: str, method: str, timeout: float = 90, **params):
    """One request to abu in that profile. A read is sent again once on a new connection if the old one went
    away; an action never is (it may have happened)."""
    for attempt in (1, 2):
        h = _host(key)
        try:
            out = _conn(h).call(method, timeout=timeout, **params)
        except abu_client.NotConnected:
            _conns.pop(key, None)
            if attempt == 2 or method not in READS:
                raise BrowserError(f"{_label(h)} went away while auren was working in it: check the page "
                                   "before trying again") from None
        except abu_client.AbuError as e:
            raise _error(e, key, params.get("tab")) from None
        else:
            if method != "turn.end":
                _quiet(key)
            return out
    raise AssertionError("unreachable")


def _quiet(key: str) -> None:
    """Let abu go of the tabs once the brain has paused: a few seconds after the last call, end the turn
    (the browser's "started debugging" bar goes). A later call starts the next turn by itself."""
    old = _timers.pop(key, None)
    if old:
        old.cancel()
    timer = threading.Timer(TURN_QUIET, _end_turn, (key,))
    timer.daemon = True
    _timers[key] = timer
    timer.start()


def _end_turn(key: str) -> None:
    _timers.pop(key, None)
    c = _conns.get(key)
    if c is not None and not c._closed:
        with contextlib.suppress(abu_client.AbuError):
            c.call("turn.end", timeout=10)


_HINTS = {
    "stale_ref": "that item changed or went away: read the page again",
    "not_hit": "something covers that item (a popup or a banner?): read the page again, or use screen control",
    "not_focused": "the focus isn't in that field any more: read the page again",
    "expect_failed": "the page, the item or the message box changed right before it was used, so nothing was "
                     "done: read the page again and ask the user again",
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
    if e.code in ("no_tab", "not_held") and tab is not None:
        if _state["tab"] == tab and _state["key"] == key:
            _state["tab"] = None
        return BrowserError(f"tab {tab} is gone or isn't auren's. {_tab_list(key)}")
    if e.code == "held_by_other":
        return BrowserError("another agent is working in that tab: leave it to them")
    msg = _HINTS.get(e.code, f"browser: {e.message}")
    if e.applied in ("yes", "unknown"):
        msg += ". It may have happened already: read the page before trying again"
    return BrowserError(msg)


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


# --- reading ------------------------------------------------------------------------------------

def _observed(r: dict, key: str, tab: int) -> str:
    """What an action changed on the page."""
    o = r.get("observation") or {}
    text = (o.get("text") or "").strip()
    longer = " (the page is longer than auren reads: read it again to be sure)" if (key, tab) in _cut else ""
    if o.get("kind") == "none" or not text:
        return "(nothing changed in what auren reads)" + longer
    unsettled = "" if o.get("settled", True) else " (still changing)"
    if o.get("kind") == "full":
        return f"The page now{unsettled}:\n{text}"
    return f"What changed on the page{unsettled} (- before, + now):\n{text}" + longer


def browser_read(tab: int | None = None) -> str:
    key, t = _current_key(), _tab(tab)
    r = _call(key, "page.snapshot", tab=t, max_chars=MAX_CHARS)
    snapshot = (r.get("snapshot") or "").rstrip()
    lines = [f"Title: {r.get('title', '')}", f"URL: {obu_browser._mask_url(r.get('url', ''))}", "",
             "The page as an outline. Use an item's ref (like e12) with browser_click / browser_type:", snapshot]
    if r.get("truncated"):
        _cut.add((key, t))
        lines.append("… (the page is longer: what follows are its other controls)")
        lines += _controls_past(key, t, snapshot)
    else:
        _cut.discard((key, t))
    return "\n".join(lines)


def _controls_past(key: str, tab: int, shown: str) -> list[str]:
    """The controls a long page has past the cut, one per line. The last ones, when there are more than fit:
    a chat's message box is at the end of its page. Taking the controls-only outline makes it abu's baseline
    for diffs, so the full one is taken again after."""
    seen = set(_REF_AT.findall(shown))
    r = _call(key, "page.snapshot", tab=tab, interactive=True, max_chars=ALL_CHARS)
    rows = [line for line in (r.get("snapshot") or "").splitlines()
            if (m := _REF_AT.search(line)) and m.group(1) not in seen]
    _call(key, "page.snapshot", tab=tab, max_chars=MAX_CHARS)
    keep, size = [], 0
    for line in reversed(rows):
        if size + len(line) > EXTRA_CHARS:
            break
        keep.append(line)
        size += len(line)
    keep.reverse()
    if len(keep) < len(rows):
        keep.insert(0, f"… ({len(rows) - len(keep)} more controls not listed here)")
    return keep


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


class _Where:
    """A profile's folder, for browser.py's bookmark lookup."""

    def __init__(self, h: abu_client.Host):
        self.h = h

    def label(self) -> str:
        return _label(self.h)

    def profile_path(self) -> Path:
        return Path(self.h.user_data_dir) / self.h.profile_dir


def browser_open(url: str, browser: str = "") -> str:
    h = _choose(browser or None)
    if "…" in url:
        raise BrowserError("that URL is shortened for display; open bookmarks with 'bookmark:<name>' instead")
    if url.startswith("bookmark:"):
        url = obu_browser._bookmark_url(url.removeprefix("bookmark:"), _Where(h))
    elif not re.match(r"^[a-z][a-z0-9+.-]*:", url, re.I):
        url = "https://" + url
    same = next((t["tab"] for t in _mine(_tabs(h.key)) if _norm(t.get("url")) == _norm(url)), None)
    if same:
        _state.update(tab=same, key=h.key)
        return f"(tab {same} in {_label(h)}, already open: switched to it)\n" + browser_read(same)
    r = _call(h.key, "tabs.open", url=url)
    _state.update(tab=r["tab"], key=h.key)
    return f"(tab {r['tab']} in {_label(h)})\n" + browser_read(r["tab"])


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
    return msg + "\n\n" + _observed(r, key, t)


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
    r = _call(key, "input.type", tab=t, ref=ref, text=text, replace=True, submit=submit, **params)
    check = r.get("check")
    if check != "ok":
        if submit:          # abu pressed nothing: what would be sent isn't (only) what was asked for
            raise BrowserError(f"typed, but didn't send: {_NOTES.get(check, check)}. Read the page to check")
        if check == "differs" and r.get("value") is not None:
            return f"typed, but the box now reads “{str(r['value'])[:120]}”: check it"
        return f"typed, but {_NOTES.get(check, check)}: read the page to check"
    if submit:
        return "typed and submitted\n\n" + _observed(r, key, t)
    return "typed"


def browser_scroll(direction: str = "down", tab: int | None = None) -> str:
    key, t = _current_key(), _tab(tab)
    r = _call(key, "input.scroll", tab=t, direction="up" if direction == "up" else "down")
    if not r.get("moved"):
        return f"the page didn't scroll {direction} (already at the {'top' if direction == 'up' else 'end'}?)"
    seen = _observed(r, key, t)
    if seen.startswith("(nothing"):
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


def browser_switch(tab: str, browser: str = "") -> str:
    """Make one of auren's tabs, or a web-app window, the current one and read it. A web app is claimed:
    auren works in it but never closes it."""
    h = _choose(browser or None, start=False) if browser or not _state["key"] else _host(_state["key"])
    tabs = _tabs(h.key)
    t = _pick(h.key, tab, _mine(tabs) + _apps(tabs))
    if not t.get("held"):
        _call(h.key, "tabs.claim", tab=t["tab"])
    _state.update(tab=t["tab"], key=h.key)
    return f"(switched to tab {t['tab']} in {_label(h)})\n" + browser_read(t["tab"])


def _let_go(key: str, t: dict) -> str:
    """Close a tab auren opened; release one it claimed (the user's)."""
    if t["held"]["how"] == "opened":
        _call(key, "tabs.close", tab=t["tab"])
        return "closed"
    _call(key, "tabs.release", tab=t["tab"])
    return "left open (the user's)"


def browser_close_tab(tab: str = "", browser: str = "") -> str:
    key = _choose(browser or None, start=False).key if browser else _current_key()
    which = tab or (_state["tab"] if _state["key"] == key else None)
    if not which:
        raise BrowserError(f"no tab named and none is current. {_tab_list(key)}")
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
            elif _let_go(key, t) == "closed":
                closed.append(t)
            else:
                released.append(t)
        except BrowserError as e:
            failed.append((t, str(e)))
    _state["tab"] = None
    with contextlib.suppress(BrowserError):
        _call(key, "turn.end")          # the browser's "started debugging" bar goes
    out = "Closed:\n" + _fmt(closed, key) if closed else "No tabs to close that auren opened."
    if kept:
        out += "\nKept open (the current tab, the user's now):\n" + _fmt([kept], key)
    if released:
        out += "\nLeft open (the user's web apps and tabs):\n" + _fmt(released, key)
    if failed:
        out += "\nCouldn't close: " + "; ".join(f"tab {t['tab']}: {why}" for t, why in failed)
    return out
