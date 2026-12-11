"""WhatsApp and Discord in one step, through abu (browser.use = "abu"): find where the user has the app, open
exactly the chat they named, send into it and show it.

    c = chat.open_chat("whatsapp", "Sam")   # abu's current tab afterwards, so browser_read / _click work on it
    chat.show(c)                            # its window to the front (never fails)
    chat.send(c, "hello")                   # only into that chat; when it can't tell what happened, it says so

- A chat is proven by its message box's name, and by the tab's address (which on Discord is the chat's own).
  Nothing is typed without that proof, and abu checks both again right before the first key.
- A name that fits several chats opens none, and a near miss (speech to text) is only suggested.
- After an input that may have happened, nothing is sent again: the page is read and reported.
- What each site is expected to look like is in its class below. When it isn't there, the error says to use the
  browser tools or screen control: nothing is guessed.
- A desktop app, or a window abu can't reach, is only brought to the front.

Names and messages from the page reach the model wrapped as untrusted.
"""

from __future__ import annotations

import contextlib
import difflib
import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import NamedTuple
from urllib.parse import urlsplit

from .. import safety
from ..profile import Profile
from . import abu, desktop
from .browser import BrowserError

log = logging.getLogger("auren.chat")

LOAD_WAIT = 30          # seconds for the app to load (WhatsApp shows a loading screen for several)
LAUNCH_WAIT = 20        # for a web app auren launched to appear in abu
STEP_WAIT = 6           # for search results, and for a chat to open
POLL = 0.25
MAX_CHARS = 4000        # of the latest messages, or of the chat list
ELSEWHERE = "use the browser tools (browser_read, browser_click) or screen control instead"
NARROW = "WhatsApp's window is too narrow to search, so nothing was typed. Ask the user to widen it."
MOVED = "(WhatsApp's window was too narrow to search: it was moved to its own workspace. Tell the user.)"
_BLANK = " \t\r\n\u200b\ufeff"      # what an empty message box holds


class ChatError(BrowserError):
    untouched = True        # nothing went to a message box (the tools layer then doesn't count a message as used)


class Outside(ChatError):
    """The app is only in a window the browser tools can't reach: brought to the front, for screen control."""


# --- reading a page ------------------------------------------------------------------------------------

class Node(NamedTuple):
    depth: int
    role: str
    name: str
    ref: str
    value: str
    line: str


_STR = r'"(?:[^"\\]|\\.)*"'
# - role "name" [ref=e1] [flags] → "where a link goes": value
_LINE = re.compile(rf'^(\s*)- ([\w-]+)(?: ({_STR}))?((?: \[[^\]]*\])*)(?: → {_STR})?(?::\s*(.*))?$')


def _string(s: str | None) -> str:
    if s and s.startswith('"'):
        with contextlib.suppress(ValueError):
            return str(json.loads(s))
    return s or ""


def parse(snapshot: str) -> list[Node]:
    """abu's outline, a node a line: indent, role, "name", [ref=e1] and other flags, : "value"."""
    out = []
    for line in snapshot.splitlines():
        if m := _LINE.match(line):
            ref = re.search(r"\[ref=(\w+)\]", m[4])
            out.append(Node(len(m[1]), m[2], _string(m[3]), ref[1] if ref else "", _string(m[5]), line))
    return out


def _find(nodes: list[Node], role: str, name: str = r".*") -> int | None:
    """The first node of that role whose whole name matches."""
    return next((i for i, n in enumerate(nodes) if n.role == role and re.fullmatch(name, n.name, re.S)), None)


def _under(nodes: list[Node], i: int) -> list[Node]:
    """What is inside nodes[i]."""
    end = next((j for j in range(i + 1, len(nodes)) if nodes[j].depth <= nodes[i].depth), len(nodes))
    return nodes[i + 1:end]


@dataclass
class Page:
    url: str
    title: str
    nodes: list[Node]


@dataclass(frozen=True)
class Tab:
    key: str            # abu's browser profile
    tab: int

    def ask(self, method: str, **params):
        return abu.request(self.key, method, self.tab, **params)

    def act(self, kind: str, **params):
        """An input, without the look at the page abu would take after it: auren reads what it needs itself."""
        return self.ask(f"input.{kind}", observe=False, **params)

    def read(self) -> Page:
        r = self.ask("page.snapshot", max_chars=abu.ALL_CHARS, interactive=False)
        return Page(r.get("url") or "", r.get("title") or "", parse(r.get("snapshot") or ""))

    def wait(self, ready: Callable[[Page], object], seconds: float) -> tuple[Page, object]:
        """Read until `ready` gives something true, or the time is up."""
        end = time.monotonic() + seconds
        while True:
            page = self.read()
            got = ready(page)
            if got or time.monotonic() >= end:
                return page, got
            time.sleep(POLL)

    def settled(self, results: Callable[[Page], list[Hit] | None]) -> tuple[Page, list[Hit]]:
        """Search results, once two reads in a row show the same ones."""
        seen: list = []

        def same(page: Page) -> bool:
            now = results(page)
            seen.append(None if now is None else [h.shown for h in now])
            return now is not None and len(seen) > 1 and seen[-1] == seen[-2]

        page, _ = self.wait(same, STEP_WAIT)
        return page, results(page) or []


def _go(where: Tab, kind: str, **params) -> None:
    """An input that opens a chat. If abu fails it but it may have gone through (WhatsApp's rows with an unread
    badge change their own text on mousedown, so abu refuses the click, and the chat opens anyway), it is never
    repeated: the message box tells whether the chat is open."""
    try:
        where.act(kind, **params)
    except BrowserError as e:
        if getattr(e, "untouched", False):
            raise
        log.info("%s may have gone through (%s): reading the page, not repeating it", kind, e)


def _fit(lines: list[str]) -> list[str]:
    """As many of the first lines as fit MAX_CHARS."""
    out, size = [], 0
    for line in lines:
        size += len(line) + 1
        if size > MAX_CHARS and out:
            break
        out.append(line[:MAX_CHARS])
    return out


# --- names ---------------------------------------------------------------------------------------------

_ARTICLES = {"the", "a", "an", "my", "our"}
_KINDS = {"group", "chat", "channel", "dm", "conversation", "server"}
_ME = {"me", "myself", "self", "my chat", "my own chat", "own chat", "self chat", "note to self", "message yourself"}
_HANDLE = re.compile(r"[_.\d]")     # in what was asked: a username, not a name anyone says


def _words(s: str) -> list[str]:
    return re.findall(r"\w+", s.casefold())         # emoji and punctuation don't count


def _own(said: str) -> bool:
    """The user's chat with themselves."""
    return " ".join(_words(said)) in _ME or said.casefold().rstrip().endswith("(you)")


def _plain(said: str) -> str:
    """What was said without filler ("the notes group" -> "notes"), for a search box."""
    keep = [w for w in said.split() if w.casefold().strip(".,!?") not in _ARTICLES | _KINDS]
    return " ".join(keep).strip(" .,!?") or said.strip()


def _rank(said: str, name: str) -> int:
    """How well a chat's name fits what was said: 6 letter for letter (the username "sam.lee" isn't "Sam Lee"),
    5 the same words, 4 but for "the" and the like, 3 but for filler words ("group"), 2 as its nickname in
    brackets, 1 it holds every word said, 0 not."""
    if said.strip().casefold() == name.strip().casefold():
        return 6
    have = _words(name)
    meant = [w for w in _words(said) if w not in _ARTICLES]
    bare = [w for w in meant if w not in _KINDS]
    if not bare or not have:
        return 0
    if have == _words(said):
        return 5
    if have == meant:
        return 4
    if have == bare:
        return 3
    if any(_words(x) == bare for x in re.findall(r"\(([^()]*)\)", name)):
        return 2
    return int(all(w in have for w in bare))


@dataclass
class Hit:
    """A chat that is open or that a search found."""
    shown: str                      # as the app lists it
    names: tuple[str, ...]          # what it can be called
    boxes: tuple[str, ...]          # the message box names that prove it is open
    ref: str = ""
    server: str = ""                # Discord: a channel's server
    first: bool = False             # WhatsApp: Enter in the search box opens it
    own: bool = False               # WhatsApp: the user's chat with themselves
    strict: bool = False            # a group named by its members: one member's name doesn't mean the group
    again: str = ""                 # what to pass to get exactly this one: to="…" (and server="…")
    moved: bool = False             # its window was moved to its own workspace to search it
    username: str = ""              # Discord: a person's
    chats: bool = False             # the user has a direct message chat with them
    picked: bool = False            # taken for being the only one of that name the user has a chat with


def _score(said: str, hit: Hit) -> int:
    if _HANDLE.search(said) and said.strip().casefold() == hit.username.casefold():
        return 7                    # a username is one person's, a display name anyone's
    best = max(_rank(said, n) for n in hit.names)
    return best if best >= 3 or not hit.strict else 0


def _listed(lines: list[str]) -> str:
    return safety.untrusted("\n".join(lines), "chat names")


def _to(name: str) -> str:
    return f"to={json.dumps(name, ensure_ascii=False)}"


def _choices(hits: list[Hit]) -> str:
    """What to pass back for each, six at most (put those the user has a chat with first)."""
    lines = [f"{h.again}  (listed as: {h.shown})" + ("  [you have a chat with them]" if h.chats else "") for h in hits[:6]]
    if len(hits) > 6:
        lines.append(f"and {len(hits) - 6} more")
    return _listed(lines)


def _tied(said: str, hits: list[Hit]) -> list[Hit]:
    """The hits that fit best, when more than one does."""
    best = max((_score(said, h) for h in hits), default=0)
    fits = [h for h in hits if best and _score(said, h) == best]
    return fits if len(fits) > 1 else []


def _pick(said: str, hits: list[Hit], others: list[str] = ()) -> Hit:
    """The one chat that fits best. Several fit equally: ask which. None fits: only suggest close names,
    taken also from `others` the app showed."""
    best = max((_score(said, h) for h in hits), default=0)
    if best:
        fits = [h for h in hits if _score(said, h) == best]
        if len(fits) == 1:
            return fits[0]
        twins = " Chats with the very same name can only be opened by the user." if len({h.again for h in fits}) < len(fits) else ""
        raise ChatError(f"several chats fit “{said}”, so none was opened: ask the user which one, then call chat_send "
                        f"(or chat_open) again with exactly the `to` (and server) shown for it.{twins}\n" + _choices(fits))
    want = " ".join(_words(said))

    def close(name: str) -> float:
        return max(difflib.SequenceMatcher(None, want, x).ratio() for x in (" ".join(_words(name)), *_words(name), ""))

    names = dict.fromkeys([n for h in hits for n in h.names] + list(others))
    near = sorted((n for n in names if close(n) >= 0.65), key=close, reverse=True)[:3]
    hint = " Close names (ask the user whether they meant one; don't pick):\n" + _listed(near) if near else ""
    raise ChatError(f"no chat fits “{said}”, so none was opened.{hint}")


# --- WhatsApp Web --------------------------------------------------------------------------------------

class WhatsApp:
    name = "WhatsApp"
    said = r"wh?ats?(app|up)"                   # the ways speech to text writes it, letters only
    host = "web.whatsapp.com"
    url = "https://web.whatsapp.com/"
    window = r"whatsapp|zapzap|whatsie"         # a desktop app's window class, name or id
    has_own = True
    hint = " A message with a delivery tick (wds-ic-…) is one the user sent."
    _BOX = "Type a message to "
    _WHEN = re.compile(r"\s+(\d{1,2}:\d{2}(\s*[ap]\.?m\.?)?|yesterday|today|(mon|tues|wednes|thurs|fri|satur|sun)day"
                       r"|\d{1,4}[./-]\d{1,2}[./-]\d{1,4})$", re.I)

    def serves(self, url: str) -> bool:
        return urlsplit(url).netloc == self.host

    def loaded(self, page: Page) -> bool:
        """A chat, or the chats: a narrow window has no search box, only its list."""
        return (bool(self.boxes(page)) or self._search_box(page) is not None
                or _find(page.nodes, "group", "Chat filters") is not None or _find(page.nodes, "grid", "Chat list") is not None)

    def logged_out(self, page: Page) -> bool:
        screen = r"scan to log ?in|log ?in ?to whatsapp|steps to log in|link with phone number"
        return any(re.search(screen, f"{n.name} {n.value}", re.I) for n in page.nodes)

    def boxes(self, page: Page) -> list[Node]:
        return [n for n in page.nodes if n.role == "textbox" and n.name.startswith(self._BOX)]

    def named(self, box: str) -> str:
        return box.removeprefix(self._BOX).removeprefix("group ")

    def narrow(self, page: Page) -> bool:
        """Too narrow to be of use: no search box, the chats shrunk to avatars."""
        return self._search_box(page) is None

    def server_of(self, page: Page, box: str) -> str:
        return ""

    def _is_own(self, page: Page, name: str) -> bool:
        """The open chat is the user's own: its header says so (its box doesn't)."""
        return _find(page.nodes, "button", re.escape(f"Contact info {name} (You)")) is not None

    def box_of(self, page: Page, c: Chat) -> Node | None:
        """The message box of chat c, if the page shows that very chat."""
        if page.url != c.url or self._is_own(page, c.name) != c.own:
            return None
        return next((b for b in reversed(self.boxes(page)) if b.name == c.box), None)

    def shows(self, page: Page, hit: Hit) -> Node | None:
        return next((b for b in reversed(self.boxes(page))
                     if b.name in hit.boxes and self._is_own(page, self.named(b.name)) == hit.own), None)

    def already(self, page: Page, said: str, server: str) -> Hit | None:
        """The chat that is open, if its box names exactly what was said: then nothing is searched. "Sam group"
        isn't the direct chat with Sam."""
        group = "group" in _words(said)
        for box in self.boxes(page):
            name = self.named(box.name)
            own = self._is_own(page, name)
            if own if _own(said) else (not own and _rank(said, name) >= 3
                                       and (not group or box.name.startswith(f"{self._BOX}group "))):
                return Hit(name, (name,), (box.name,), own=own)
        return None

    def _search_box(self, page: Page) -> Node | None:
        """The chat search: it has a name only while empty, but is always above the filters."""
        i = _find(page.nodes, "group", "Chat filters")
        if i is None:
            i = _find(page.nodes, "button", "All")
        above = page.nodes[:i] if i is not None else [n for n in page.nodes if n.name == "Search or start a new chat"]
        return next((n for n in reversed(above) if n.role == "textbox" and not n.name.startswith(self._BOX)), None)

    def _rows(self, nodes: list[Node], grid: int) -> list[tuple[Node, list[Node]]]:
        inside = _under(nodes, grid)
        return [(n, _under(inside, i)) for i, n in enumerate(inside) if n.role == "row"]

    def _cell(self, inside: list[Node]) -> tuple[str, str]:
        """A row's chat: the cell nested in its cell reads "12 unread messages Book Club 9:00 PM". (that, name)"""
        cells = [n.name for n in inside if n.role == "gridcell"]
        if not cells:
            return "", ""
        shown = cells[1] if len(cells) > 1 else cells[0]       # a contact with no history may be only its name
        name = re.sub(r"^\d+ unread messages? ", "", shown)
        return shown, self._WHEN.sub("", name).strip() or name.strip()

    def _results(self, page: Page) -> list[Hit] | None:
        """The chats and contacts a search lists (never its "Messages" or "Groups in common" hits); None
        while there are none to read yet, [] when WhatsApp says it found nothing."""
        grid = _find(page.nodes, "grid", r"Search results\.?")
        if grid is None:
            box = self._search_box(page)
            nothing = box is not None and box.value.strip() and any(
                re.match(r"no (chats|contacts|results|messages)[\w ,]* found", n.name or n.value, re.I) for n in page.nodes)
            return [] if nothing else None
        hits, section, first = [], "", True
        for row, inside in self._rows(page.nodes, grid):
            if heading := next((n for n in inside if n.role == "heading"), None):
                section = heading.name                      # a section's row, not a result
                continue
            shown, name = self._cell(inside)
            is_first, first = first, False
            if section not in ("Chats", "Contacts") or not name:
                continue
            own = name.endswith(" (You)")
            name = name.removesuffix(" (You)")
            if section == "Contacts" and any(h.names == (name,) and h.own == own for h in hits):
                continue
            ref = next((n.ref for n in inside if n.ref and n.role == "clickable"), "") or next(
                (n.ref for n in inside if n.ref and n.role == "gridcell" and "[focusable]" in n.line), row.ref)
            groups = () if own else (f"{self._BOX}group {name}",)
            hits.append(Hit(shown, (name,), (self._BOX + name, *groups), ref, first=is_first, own=own,
                            again=_to("me" if own else name)))
        return hits or None

    def search(self, where: Tab, page: Page, said: str, server: str) -> tuple[Page, Hit]:
        """Open the chat through the search box. A narrow window has none: it is given its own workspace first."""
        box = self._search_box(page)
        if box is None:
            return self._search_wider(where, said)
        grid = _find(page.nodes, "grid", "Chat list")
        others = [name for _, inside in self._rows(page.nodes, grid) if (name := self._cell(inside)[1])] \
            if grid is not None else []
        own = _own(said)
        try:
            where.act("type", ref=box.ref, text="(you)" if own else _plain(said), replace=True)
            page, hits = where.settled(self._results)
            if own:
                hit = next((h for h in hits if h.own), None)
                if hit is None:
                    raise ChatError(f"didn't find the user's own “(You)” chat: {ELSEWHERE}")
            else:
                hit = _pick(said, [h for h in hits if not h.own], others)
            if hit.first and (box := self._search_box(page)):
                _go(where, "press", ref=box.ref, keys="Enter")      # opens the first result
            elif hit.ref:
                _go(where, "click", ref=hit.ref)
            else:
                raise ChatError(f"found the chat, but its result can't be clicked: {ELSEWHERE}")
            page, shown = where.wait(lambda p: self.shows(p, hit), STEP_WAIT)
        finally:
            self._clear(where, page)
        if not shown:
            raise ChatError("opened a result, but the message box doesn't name that chat, so nothing was typed: "
                            f"{ELSEWHERE}")
        return page, hit

    def _search_wider(self, where: Tab, said: str) -> tuple[Page, Hit]:
        if not _widen(where):
            raise ChatError(NARROW)
        try:
            page, box = where.wait(self._search_box, STEP_WAIT)
            if box is None:
                raise ChatError(NARROW)
            page, hit = self.search(where, page, said, "")
        except BrowserError as e:
            raise ChatError(f"{e}\n{MOVED}") from None      # whatever else, the user hears their window moved
        hit.moved = True
        return page, hit

    def _clear(self, where: Tab, page: Page) -> None:
        """Put the chat list back (not with Escape, which closes the open chat)."""
        box = self._search_box(page)
        if box is not None and box.value.strip():
            with contextlib.suppress(BrowserError):
                where.act("type", ref=box.ref, text="", replace=True)

    def latest(self, page: Page) -> list[Node]:
        """The message area: what is between the chat's header and its footer."""
        foot = _find(page.nodes, "contentinfo")
        head = _find(page.nodes, "button", r"(Contact|Group) info .*")
        if foot is None or head is None:
            return []
        banner = next((i for i in range(head - 1, -1, -1)
                       if page.nodes[i].role == "banner" and page.nodes[i].depth < page.nodes[head].depth), head)
        return page.nodes[banner + len(_under(page.nodes, banner)) + 1:foot]

    def listing(self, where: Tab, page: Page) -> str:
        if _find(page.nodes, "grid", r"Search results\.?") is not None:       # a search was left open
            self._clear(where, page)
            page, _ = where.wait(lambda p: _find(p.nodes, "grid", "Chat list") is not None, STEP_WAIT)
        grid = _find(page.nodes, "grid", "Chat list")
        if grid is None:
            raise ChatError(f"couldn't find WhatsApp's chat list: {ELSEWHERE}")
        unread = [n.name for n in page.nodes if n.role == "button" and re.fullmatch(r"Unread \d+", n.name)]
        head = [f"Filter button: {unread[0]} (chats with unread messages)"] if unread else []
        rows = [row.name for row, _ in self._rows(page.nodes, grid) if row.name]
        return "\n".join(_fit([*head, "Chats, as listed (newest first):", *rows]))


# --- Discord Web ---------------------------------------------------------------------------------------

def _mark(said: str) -> tuple[str, str]:
    """("@" | "#" | "", name)"""
    return (said[0], said[1:].strip()) if said[:1] in ("@", "#") else ("", said)


class Discord:
    name = "Discord"
    said = r"discord"
    host = "discord.com"
    url = "https://discord.com/channels/@me"
    window = r"discord|vesktop|legcord|webcord"
    has_own = False
    hint = ""

    def serves(self, url: str) -> bool:
        u = urlsplit(url)                       # not the rest of discord.com (its site, the developer pages)
        return u.netloc in (self.host, f"ptb.{self.host}", f"canary.{self.host}") and u.path.startswith(
            ("/channels", "/app", "/login", "/register"))

    def loaded(self, page: Page) -> bool:
        return _find(page.nodes, "navigation", "Servers sidebar") is not None or bool(self.boxes(page))

    def logged_out(self, page: Page) -> bool:
        return urlsplit(page.url).path.startswith(("/login", "/register"))

    def boxes(self, page: Page) -> list[Node]:
        return [n for n in page.nodes if n.role == "textbox" and n.name.startswith("Message ")]

    def named(self, box: str) -> str:
        return box.removeprefix("Message ").removeprefix("@")

    def narrow(self, page: Page) -> bool:
        return False

    def server_of(self, page: Page, box: str) -> str:
        """A channel's server, from the title "Discord | #general | Book Club" (its box doesn't say)."""
        parts = re.sub(r"^(\(\d+\)|•)\s*", "", page.title).split(" | ")
        return " | ".join(parts[2:]) if box.startswith("Message #") and len(parts) > 2 else ""

    def box_of(self, page: Page, c: Chat) -> Node | None:
        if page.url != c.url:
            return None
        return next((b for b in reversed(self.boxes(page)) if b.name == c.box), None)

    def shows(self, page: Page, hit: Hit) -> Node | None:
        box = next((b for b in reversed(self.boxes(page)) if b.name in hit.boxes), None)
        if box is None or not hit.server:
            return box
        server = self.server_of(page, box.name)
        return box if server and (hit.server == server or hit.server.endswith(f", {server}")) else None

    def already(self, page: Page, said: str, server: str) -> Hit | None:
        mark, want = _mark(said)
        for box in reversed(self.boxes(page)):
            shown_mark, name = _mark(box.name.removeprefix("Message "))
            # A person or group only by the very name: "sam.lee" isn't an open "Sam Lee". When unsure, search.
            if (mark and mark != shown_mark) or _rank(want, name) < (3 if shown_mark == "#" else 6):
                continue
            # The box only shows a display name: it can't prove a username, nor which of two chats of that name.
            if shown_mark == "@" and (_HANDLE.search(want)
                                      or sum(n.casefold() == name.casefold() for n, *_ in self._dm_entries(page)) > 1):
                continue
            at = self.server_of(page, box.name)
            # Many servers have a #general and its box says nothing of which: a channel is only taken as open
            # when the server was named too. A person or group has none.
            if (shown_mark == "#") != bool(server) or server and _rank(server, at) < 3:
                continue
            return Hit(name, (name,), (box.name,), server=at)
        return None

    def _switcher(self, page: Page) -> int | None:
        return _find(page.nodes, "dialog", "Quick Switcher")

    def _options(self, page: Page, mark: str) -> list[Hit] | None:
        """The quick switcher's results; None while there are none: it may simply not have filled yet."""
        i = self._switcher(page)
        if i is None:
            return None
        return [self._hit(n, mark) for n in _under(page.nodes, i) if n.role == "option" and n.name and n.ref] or None

    _UNREAD = re.compile(r"\s*,\s*\d+ unread messages?$")

    def _hit(self, option: Node, mark: str) -> Hit:
        parts = option.name.split(", ")
        if mark == "#":                                     # "channel, type, server"
            server = ", ".join(parts[2:] or parts[1:])
            return Hit(option.name, (parts[0],), (f"Message #{parts[0]}",), option.ref, server=server,
                       again=f"{_to('#' + parts[0])}, server={json.dumps(server, ensure_ascii=False)}")
        base = self._UNREAD.sub("", option.name)            # "Mira, User, mira_40512 , 9 unread messages"
        parts = base.split(", ")
        if kinds := [i for i, p in enumerate(parts[1:-1], 1) if p in ("User", "Bot")]:      # a person: name, kind, username
            names = tuple(p for i, p in enumerate(parts) if i not in kinds)                 # the kind is no name
            return Hit(option.name, names, tuple(f"Message @{p}" for p in names), option.ref, again=_to(names[-1]),
                       username=names[-1])
        return Hit(option.name, (base,), (f"Message @{base}", f"Message {base}"), option.ref, strict=len(parts) > 1,
                   again=_to(base))

    def search(self, where: Tab, page: Page, said: str, server: str) -> tuple[Page, Hit]:
        """Open the chat through the quick switcher (Ctrl+K): "@name" lists people and group chats, "#name" text
        channels. A channel's server narrows it by one word of its name (the whole of it matches nothing)."""
        mark, want = _mark(said)                    # want: the name as said, which is what results are ranked by
        typed = _plain(want)
        if mark == "#" or server:
            word = max((w for w in _words(server) if w not in _ARTICLES | _KINDS), key=len, default="")
            queries = [f"#{typed} {word}", f"#{typed}"] if word else [f"#{typed}"]
        else:
            queries = [f"@{typed}"]
        try:
            for query in queries:
                page, hits = self._ask_switcher(where, page, query)
                there = hits
                if server:
                    best = max((_rank(server, h.server) for h in hits), default=0)
                    there = [h for h in hits if best and _rank(server, h.server) == best]
                if any(_score(want, h) for h in there):
                    break
            if server and hits and not there:
                raise ChatError(f"no channel like that in a server called “{server}”, so none was opened. There are:\n"
                                + _choices(hits))
            page, there = self._prefer_chats(where, page, queries[0], want, there)
            try:
                hit = _pick(want, there)
            except ChatError as e:
                if queries[0].startswith("@"):
                    raise ChatError(f"{e}\n(Only people and group chats were searched: pass \"#name\" for a channel.)") from None
                raise
            _go(where, "click", ref=hit.ref)
            page, shown = where.wait(lambda p: self._switcher(p) is None and self.shows(p, hit), STEP_WAIT)
            if not shown:
                raise ChatError("opened a result, but the message box doesn't name that chat, so nothing was typed: "
                                f"{ELSEWHERE}")
        except BrowserError:
            self._close(where)
            raise
        return page, hit

    def _ask_switcher(self, where: Tab, page: Page, query: str) -> tuple[Page, list[Hit]]:
        """Type a query into the quick switcher, opening it if needed, and give what it lists."""
        if self._switcher(page) is None:
            where.act("press", keys="Control+K")
            page, _ = where.wait(lambda p: self._switcher(p) is not None, STEP_WAIT)
        i = self._switcher(page)
        combo = next((n for n in _under(page.nodes, i) if n.role == "combobox"), None) if i is not None else None
        if combo is None:
            raise ChatError(f"couldn't open Discord's quick switcher: {ELSEWHERE}")
        where.act("type", ref=combo.ref, text=query, replace=True)
        return where.settled(lambda p: self._options(p, query[0]))

    def _prefer_chats(self, where: Tab, page: Page, query: str, want: str, hits: list[Hit]) -> tuple[Page, list[Hit]]:
        """Several people fit equally (half a server can be called the same). The user means one they talk with, and
        the direct message list says who: exactly one such is taken. Else they are asked, those listed first."""
        tied = _tied(want, hits)
        # Only between people (channels have no username); a group chat among them isn't Auren's to pass over.
        if not tied or not all(h.username for h in tied):
            return page, hits
        users = self._dm_users(page)
        if not users:                                           # not the DM page behind the switcher: go there
            self._close(where)
            users = self._visit_dms(where)
            if not users:
                return page, hits
            page, hits = self._ask_switcher(where, where.read(), query)
            tied = _tied(want, hits)
            if not all(h.username for h in tied):               # the same goes for what it lists now
                return page, hits
        theirs = [h for h in tied if h.username in users]
        for h in theirs:
            h.chats = True
        if len(theirs) == 1:
            theirs[0].picked = True
            return page, theirs
        return page, theirs + [h for h in hits if h not in theirs]

    def _visit_dms(self, where: Tab) -> set[str]:
        """Show the direct message page and give the usernames in its list (empty if that can't be done)."""
        with contextlib.suppress(BrowserError):
            page = where.read()
            bar = _find(page.nodes, "navigation", "Servers sidebar")
            inside = _under(page.nodes, bar) if bar is not None else []
            i = _find(inside, "clickable", r"(.*, )?Direct Messages")
            if i is not None:
                _go(where, "click", ref=inside[i].ref)
                _, users = where.wait(self._dm_users, STEP_WAIT / 2)
                return users
        return set()

    def _close(self, where: Tab) -> None:
        """Never leave the switcher open. Escape can take two presses."""
        with contextlib.suppress(BrowserError):
            for _ in range(3):
                if self._switcher(where.read()) is None:
                    return
                where.act("press", keys="Escape")

    def latest(self, page: Page) -> list[Node]:
        i = _find(page.nodes, "list", r"Messages in .*")
        return [] if i is None else _under(page.nodes, i)

    _MARK = r"unread|\d+ (?:unread )?mentions?|\d+ unread messages?"

    def _servers(self, page: Page) -> list[str]:
        """The sidebar's servers and folders in page order: "Team Orion (1 mention)", "folder: a, b, c". A plain
        server is a named clickable with its unread or mention words before the name; only a folder is a treeitem
        ("a, b, c, folder", its marks after)."""
        bar = _find(page.nodes, "navigation", "Servers sidebar")
        if bar is None:
            raise ChatError(f"couldn't find Discord's server list: {ELSEWHERE}")
        inside = _under(page.nodes, bar)
        group = _find(inside, "group", "Servers")
        out, folder = [], None
        for n in _under(inside, group) if group is not None else []:
            if folder is not None and n.depth > folder:
                continue                                    # what an open folder holds
            folder = n.depth if n.role == "treeitem" else None
            if n.role == "treeitem":
                tail = re.search(rf"\s*,\s*({self._MARK})$", n.name, re.I)
                name = n.name[:tail.start()] if tail else n.name
                label, marks = "folder: " + name.removesuffix(", folder"), tail[1] if tail else ""
            elif n.role == "clickable" and n.name:
                parts, marks = n.name.split(", "), []
                while len(parts) > 1 and re.fullmatch(self._MARK, parts[0].strip(), re.I):
                    marks.append(parts.pop(0).strip())
                label, marks = ", ".join(parts), ", ".join(marks)
            else:
                continue
            out.append(f"{len(out) + 1}. {label}" + (f" ({marks})" if marks else ""))
        return out

    def _dm_entries(self, page: Page) -> list[tuple[str, str, bool, bool]]:
        """(name, username, unread, is a group) of each chat in the direct message list, top first: `link "Mira
        (direct message), unread"`, its avatar `image "mira_40512, online"`."""
        i = _find(page.nodes, "list", "Direct Messages")
        inside = _under(page.nodes, i) if i is not None else []
        out = []
        for j, n in enumerate(inside):
            if n.role != "link" or not (m := re.match(r"(.+?) \((direct|group)[^()]*\)(.*)$", n.name, re.I)):
                continue
            avatar = next((x.name.split(",")[0] for x in _under(inside, j) if x.role in ("image", "img")), "")
            user = avatar if re.fullmatch(r"[a-z0-9._]{2,32}", avatar) else ""
            out.append((m[1], user, "unread" in m[3].lower(), m[2].lower() == "group"))
        return out

    def _dm_users(self, page: Page) -> set[str]:
        return {user for _, user, _, group in self._dm_entries(page) if user and not group}

    def _dms(self, page: Page) -> list[str]:
        """The direct message list for the user: unread first, 30 at most, each with its username and its place from
        the top ("he's the second one")."""
        found = [(not unread, place, name + (f" ({user})" if user else "") + (", unread" if unread else ""))
                 for place, (name, user, unread, _) in enumerate(self._dm_entries(page), 1)]
        return [f"#{place} {text}" for _, place, text in sorted(found)[:30]]

    def listing(self, where: Tab, page: Page) -> str:
        out = ["Servers and folders, in sidebar order:", *self._servers(page)]
        on_dms = urlsplit(page.url).path.startswith("/channels/@me")
        if on_dms and not self._dm_entries(page):           # right after a start the list comes a moment later
            page, _ = where.wait(self._dm_entries, STEP_WAIT / 2)
        if on_dms and (dms := self._dms(page)):
            out += ["Direct messages, unread first (#n is its place in the user's list from the top; to open one, pass the "
                    "username as `to`):", *dms]
        return "\n".join(_fit(out))


APPS = (WhatsApp(), Discord())


# --- the app, the chat ---------------------------------------------------------------------------------

@dataclass
class Chat:
    app: WhatsApp | Discord
    where: Tab
    page: Page              # as read when it was opened
    name: str = ""          # as its box names it ("#general", "Sam Lee"); "" when only the app was opened
    box: str = ""           # the message box's name: the proof
    server: str = ""
    own: bool = False
    moved: bool = False     # its window was moved to its own workspace: said with every result
    username: str = ""      # Discord: the person's, to open exactly them again
    picked: bool = False    # one of several of that name, or asked for by username: say which

    @property
    def note(self) -> str:
        return f"\n{MOVED}" if self.moved else ""

    @property
    def url(self) -> str:
        return self.page.url

    @property
    def label(self) -> str:
        """Who it goes to, for the user."""
        if self.own:
            return "yourself"
        if self.picked:
            room = 57 - len(self.username)      # chat_send cuts at 60: shorten the name, never the username
            name = self.name if len(self.name) <= room else self.name[:room - 1] + "…"
            return f"{name} ({self.username})"
        return f"{self.name} in {self.server}" if self.server else self.name


def _app(name: str) -> WhatsApp | Discord:
    letters = re.sub(r"[^a-z]", "", name.casefold())
    if app := next((a for a in APPS if re.search(a.said, letters)), None):
        return app
    raise ChatError(f"chat_open and chat_send work with whatsapp and discord, not “{name}”")


def _outside(app: WhatsApp | Discord) -> dict | None:
    """A web-app window or desktop app of it that is on screen."""
    try:
        windows = desktop.windows()
    except Exception:  # noqa: BLE001 - without Hyprland's list, go on as if it isn't open
        log.warning("couldn't list the windows", exc_info=True)
        return None
    for w in windows:
        cls = w.get("class") or ""
        if f"-{app.host}__" in cls or ("__" not in cls and re.search(app.window, cls, re.I)):
            return w
    return None


def _arrived(app: WhatsApp | Discord) -> Tab:
    """The tab of the web app auren just launched, once abu lists it."""
    end = time.monotonic() + LAUNCH_WAIT
    while time.monotonic() < end:
        time.sleep(POLL * 2)
        for key in abu.profiles():
            if t := next((t for t in abu.tabs(key) if app.serves(t.get("url") or "") and not t.get("held")), None):
                abu.use(key, t)
                return Tab(key, t["tab"])
    raise Outside(f"Opened the {app.name} web app, but the browser tools can't reach it: use screen control "
                  "(look_at_screen) there.")


def _start(app: WhatsApp | Discord) -> Tab:
    """No tab abu can work in. A window of the app's is only brought forward; else open the app: the user's web
    app launcher, else the desktop app, else a new tab."""
    if window := _outside(app):
        with contextlib.suppress(Exception):
            desktop.hide_scratchpad()
            desktop.show_window(window)
        raise Outside(f"{app.name} is open in a window the browser tools can't reach, now in front: use screen "
                      "control (look_at_screen) there.")
    apps = Profile().static()["apps"]
    if web := next((a for a in apps.get("webapps", []) if urlsplit(a.get("url", "")).netloc == app.host), None):
        desktop.hide_scratchpad()
        desktop.make_room()
        # Not launch-or-focus: that takes any window with the app's name in its title for the app.
        desktop.spawn(["omarchy-launch-webapp", web["url"], *web.get("flags", [])])
        return _arrived(app)
    if native := next((a for a in apps.get("apps", []) if re.search(app.window, f"{a['name']} {a['id']}", re.I)), None):
        desktop.launch_app(native["name"])
        raise Outside(f"Opened the {native['name']} app. The browser tools can't work in it: use screen control "
                      "(look_at_screen) there.")
    abu.browser_open(app.url)
    here = abu.page()
    return Tab(here["browser"], here["tab"])


def _find_app(app: WhatsApp | Discord) -> Tab:
    """Where the user has the app, claimed and current: auren's own tab on it, else a web-app window, else an
    ordinary tab. A copy auren may not use (taken back, or another agent's) is left alone, and then no second
    one is opened: WhatsApp Web would take the first one over."""
    free, kept = [], ""
    for order, key in enumerate(abu.profiles()):
        for t in abu.tabs(key):
            if not app.serves(t.get("url") or ""):
                continue
            holder = (t.get("held") or {}).get("session")
            if abu.taken(key, t["tab"]):
                kept = "the user took its tab back from auren"
            elif holder and holder != abu.SESSION:
                kept = "another agent is working in its tab"
            else:
                free.append(((not holder, t.get("window_type") != "app", order, not t.get("active")), key, t))
    if free:
        _, key, t = min(free, key=lambda f: f[0])
        abu.use(key, t)
        return Tab(key, t["tab"])
    if kept:
        raise ChatError(f"{app.name} is open, but {kept}: leave it to them")
    return _start(app)


def open_chat(app: str, to: str = "", server: str = "") -> Chat:
    """The app's tab (abu's current one afterwards), loaded; with `to`, that chat open in it."""
    a = _app(app)
    to, server = to.strip(), server.strip()
    if to and _own(to) and not a.has_own:
        raise ChatError(f"{a.name} has no chat with yourself: ask who to send it to")
    where = _find_app(a)
    page, _ = where.wait(lambda p: a.loaded(p) or a.logged_out(p), LOAD_WAIT)
    if not a.loaded(page):
        if a.logged_out(page):
            raise ChatError(f"{a.name} shows its login screen: the user has to log in first")
        raise ChatError(f"{a.name} didn't finish loading: try again, or {ELSEWHERE}")
    if not to:
        return Chat(a, where, page)
    hit = a.already(page, to, server)
    if hit is None:
        page, hit = a.search(where, page, to, server)
    box = a.shows(page, hit).name
    return Chat(a, where, page, a.named(box), box, a.server_of(page, box), own=hit.own, moved=hit.moved,
                username=hit.username,
                picked=hit.picked or hit.username.casefold() == to.lstrip("@").casefold() != "")


def _window_of(t: dict, browser: str) -> dict | None:
    """The Hyprland window showing that tab: a web app's by its class (then title), a browser's by its title. By
    title only that browser's windows count: a terminal titled like the tab is never touched."""
    title = t.get("title") or ""
    windows = [w for w in desktop.windows() if w.get("mapped", True)]
    by_title = [w for w in windows if title and (w.get("title") or "").startswith(title)
                and browser in (w.get("class") or "").lower()]
    if t.get("window_type") == "app":
        mark = f"-{urlsplit(t.get('url') or '').netloc}__"
        hits = [w for w in windows if mark in (w.get("class") or "")] or by_title
    else:                                           # a browser's window, not a web app's
        hits = [w for w in by_title if "__" not in (w.get("class") or "")]
    return min(hits, key=lambda w: (not (w.get("title") or "").startswith(title), w.get("focusHistoryID", 99)),
               default=None)


def _window(where: Tab) -> dict | None:
    """The window showing that tab. An ordinary tab is made its browser window's active one first: the window is
    found by its title."""
    t = next(t for t in abu.tabs(where.key) if t["tab"] == where.tab)
    if t.get("window_type") != "app":
        where.ask("tabs.activate")
    for _ in range(3):                              # the window's title follows the tab a moment later
        if window := _window_of(t, abu.browser_of(where.key)):
            return window
        time.sleep(POLL)
    return None


def _widen(where: Tab) -> bool:
    """Give the tab's window the screen's width: a tiled window that shares its workspace goes to an empty one.
    The view stays where it is (show() goes there). False when nothing was moved."""
    try:
        window = _window(where)
        if window is None or window.get("floating"):
            return False
        if not any(w["address"] != window["address"] and w.get("mapped", True) and not w.get("floating")
                   and w["workspace"]["name"] == window["workspace"]["name"] for w in desktop.windows()):
            return False                            # it has the width already: moving it would change nothing
        desktop.move_window(window, "empty", follow=False)
        return True
    except Exception:  # noqa: BLE001 - the caller then says the window is too narrow
        log.warning("couldn't move the window", exc_info=True)
        return False


def show(c: Chat) -> None:
    """Bring the window with the chat to the front, a narrow WhatsApp on a workspace of its own first (the user
    could not use it as it is). A nicety: it never fails what was asked for."""
    try:
        if c.app.narrow(c.page):
            c.moved = _widen(c.where) or c.moved
        desktop.hide_scratchpad()
        if window := _window(c.where):
            desktop.show_window(window)
        else:
            log.info("no window found for the %s tab", c.app.name)
    except Exception:  # noqa: BLE001
        log.warning("couldn't show the %s window", c.app.name, exc_info=True)


def look(app: str, to: str = "", server: str = "", show_it: bool = True) -> str:
    """What chat_open says: the end of the chat named, or without `to` the app's chats."""
    try:
        c = open_chat(app, to, server)
    except Outside as e:
        return str(e)
    if show_it:
        show(c)
    if not c.name:
        return (f"{c.app.name}'s recent chats, not everyone (to reach someone, pass their name as `to`):\n"
                + safety.untrusted(c.app.listing(c.where, c.page), c.app.name) + c.note)
    page = c.page
    if not c.app.latest(page):                      # they can arrive a moment after the box
        page, _ = c.where.wait(c.app.latest, STEP_WAIT / 2)
    box = c.app.box_of(page, c)
    if box is None:
        raise ChatError(f"{c.app.name} moved on to something else while auren was reading: try again")
    messages = _fit([n.line for n in reversed(c.app.latest(page))])[::-1]
    lines = [f"Chat: {c.name}", *([f"Server: {c.server}"] if c.server else []),
             *([f"Username: {c.username}"] if c.picked else []),
             *(['(the user\'s own chat: to="me")'] if c.own else []),
             "Latest messages, oldest first:", *(messages or ["(none shown)"]), box.line.strip()]
    return (f"{c.app.name}: that chat is open. chat_send takes the same name as `to`. To reply to a message, react "
            f"or delete, use browser_click / browser_type on these refs.{c.app.hint}{c.note}\n"
            + safety.untrusted("\n".join(lines), c.app.name))


# --- sending -------------------------------------------------------------------------------------------

def check(c: Chat, text: str, replace_draft: bool = False, page: Page | None = None) -> Page:
    """The page (read now, or the one given), if it shows that very chat and its box holds nothing else
    unsent; else ChatError."""
    page = page or c.where.read()
    box = c.app.box_of(page, c)
    if box is None:
        raise ChatError(f"{c.app.name} doesn't show that chat any more, so nothing was sent{c.note}")
    draft = box.value.strip(_BLANK)
    if draft and draft != text.strip() and not replace_draft:
        raise ChatError("its message box already holds unsent text, so nothing was typed. Tell the user; pass "
                        "replace_draft=True only if they say to overwrite it.\n"
                        + safety.untrusted(draft[:300], "unsent text") + c.note)
    return page


def _unsent(message: str) -> ChatError:
    """An error after something may have gone to the box."""
    e = ChatError(message)
    e.untouched = False
    return e


def _unsure(c: Chat, why: str) -> ChatError:
    """The input failed after it may have happened: never send again. Say what the chat shows now."""
    try:
        page = c.where.read()
    except BrowserError:
        page = None
    box = c.app.box_of(page, c) if page else None
    if box is not None and box.value.strip(_BLANK):
        said = f"not sent, the text is still in the box ({why}). Tell the user; don't retry blindly"
    else:
        said = f"it may have been sent ({why}). Don't send it again: tell the user to check"
    if box is not None and (seen := _fit([n.line for n in reversed(c.app.latest(page))])[::-1]):
        said += "\nThe latest messages now:\n" + safety.untrusted("\n".join(seen), c.app.name)
    return _unsent(said)


def _left(c: Chat, box: Node) -> str | None:
    """What the box holds after Enter, once it is empty or the time is up; None if that can't be read."""
    end = time.monotonic() + STEP_WAIT / 2
    while True:
        try:
            value = c.where.ask("page.inspect", ref=box.ref).get("value")
        except BrowserError:
            value = None
        if value is None:                           # the box was drawn anew: look for it
            with contextlib.suppress(BrowserError):
                found = c.app.box_of(c.where.read(), c)
                value = found.value if found else None
        left = None if value is None else value.strip(_BLANK)
        if left == "" or time.monotonic() >= end:
            return left
        time.sleep(POLL)


def send(c: Chat, text: str, replace_draft: bool = False, page: Page | None = None,
         ready: Callable[[], None] | None = None) -> str:
    """Type text into that chat's box and press Enter, once. page: one check() just read. If the app no longer
    shows the chat (the user moved on while auren asked), exactly that chat is opened again first. ready: called
    right before the typing, after that has taken its seconds: it raises if the user pressed Stop meanwhile."""
    if page is None:
        page = c.where.read()
        if c.app.box_of(page, c) is None:
            page, hit = c.app.search(c.where, page, "me" if c.own else c.username or c.name, c.server)
            c.moved = c.moved or hit.moved
        check(c, text, replace_draft, page)
    box = c.app.box_of(page, c)
    if ready:
        ready()
    try:
        r = c.where.act("type", ref=box.ref, text=text, replace=True, submit=True, expect={"url": c.url, "name": c.box})
    except BrowserError as e:
        if getattr(e, "untouched", False):
            raise                                   # abu's word that nothing went to the page
        raise _unsure(c, str(e)) from None
    if r.get("check") != "ok":                      # abu pressed nothing: the box doesn't hold just the text
        raise _unsent("typed, but didn't send: the app changed the text in the box. Read it (browser_read) and tell "
                      "the user")
    left = _left(c, box)
    if left:
        raise _unsent("not sent: after Enter the box still holds the text. Tell the user")
    if left is None:
        raise _unsent("pressed Enter, but couldn't check the box: it may have been sent. Don't send it again")
    return "sent: the message box is empty now.\n" + safety.untrusted(f"to {c.label} on {c.app.name}", "chat name") + c.note
