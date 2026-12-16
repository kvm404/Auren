"""WhatsApp and Discord in one step, through abu (browser.use = "abu"): find where the user has the app, open
exactly the chat they named, send into it and show it.

    c = chat.open_chat("whatsapp", "Sam")   # abu's current tab afterwards, so browser_read / _click work on it
    chat.show(c)                            # its window to the front (never fails)
    m = chat.message(c, "@[Mira] hello")    # on Discord, who each tag means
    chat.send(c, m)                         # only into that chat; when it can't tell what happened, it says so

- A chat is proven by its message box's name, and by the tab's address (which on Discord is the chat's own).
  Nothing is typed without that proof, and abu checks both again right before the first key.
- A name that fits several chats opens none, and a near miss (speech to text) is only suggested.
- A Discord tag is picked from Discord's own list and read back before Enter. One that can't be: nothing is sent.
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
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import NamedTuple
from urllib.parse import urlsplit

from .. import safety
from ..profile import Profile
from . import abu, desktop, tags
from .browser import BrowserError

log = logging.getLogger("auren.chat")

LOAD_WAIT = 30          # seconds for the app to load (WhatsApp shows a loading screen for several)
STEP_WAIT = 6           # for search results, and for a chat to open
LISTED = 10                  # the members Discord's list shows at most
TAG_WAIT = 2.5          # for Discord's list after an @: with nothing to offer, it never shows
SETTLE = 0.25           # after Control+Home or Control+A: Discord's editor notices a moment later, and drops
                        # or misplaces a key sent before that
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


def _close(said: str, names: list[str]) -> list[str]:
    """Up to three names that sound or look like what was said, the closest first."""
    want = " ".join(_words(said))

    def close(name: str) -> float:
        return max(difflib.SequenceMatcher(None, want, x).ratio() for x in (" ".join(_words(name)), *_words(name), ""))

    return sorted((n for n in names if close(n) >= 0.65), key=close, reverse=True)[:3]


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
    near = _close(said, list(dict.fromkeys([n for h in hits for n in h.names] + list(others))))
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


def _outside(app: WhatsApp | Discord, web: dict | None) -> dict | None:
    """A web-app window or desktop app of it that is on screen."""
    try:
        windows = desktop.windows()
    except Exception:  # noqa: BLE001 - without Hyprland's list, go on as if it isn't open
        log.warning("couldn't list the windows", exc_info=True)
        return None
    if w := desktop.webapp_window(web or {"url": app.url}, windows):
        return w
    for w in windows:
        cls = w.get("class") or ""
        if "__" not in cls and re.search(app.window, cls, re.I):
            return w
    return None


def _find_app(app: WhatsApp | Discord) -> Tab:
    """Use the app before an ordinary tab. Never open a second copy around a tab the user took back or
    another agent holds: WhatsApp Web would take the first one over."""
    apps = Profile().static()["apps"]
    web = desktop.webapp_for(app.url, apps)
    web = web and abu.shortcut(web)
    before = set()
    free, kept = [], ""
    for order, key in enumerate(abu.profiles(web)):
        for t in abu.tabs(key):
            before.add((key, t["tab"]))
            if not app.serves(t.get("url") or ""):
                continue
            holder = (t.get("held") or {}).get("session")
            if abu.taken(key, t["tab"]):
                kept = "the user took its tab back from auren"
            elif holder and holder != abu.SESSION:
                kept = "another agent is working in its tab"
            else:
                free.append(((t.get("window_type") != "app", not holder, order, not t.get("active")), key, t))
    if free:
        _, key, t = min(free, key=lambda f: f[0])
        if t.get("window_type") == "app":
            abu.use(key, t)
            return Tab(key, t["tab"])
    if kept:
        raise ChatError(f"{app.name} is open, but {kept}: leave it to them")
    view = desktop.current_view()
    if window := _outside(app, web):
        front = view.may_show()
        if front:
            with contextlib.suppress(Exception):
                desktop.hide_scratchpad()
                desktop.show_window(window)
        raise Outside(f"{app.name} is open in a window the browser tools can't reach{', now in front' if front else ''}: "
                      "use screen control (look_at_screen) there.")
    if web and not view.quiet:
        if opened := abu.launch_webapp(web, web["url"], before, app.serves):
            return Tab(*opened)
        raise Outside(f"Opened the {app.name} web app, but the browser tools can't reach it: use screen control "
                      "(look_at_screen) there.")
    native = next((a for a in apps.get("apps", []) if re.search(app.window, f"{a['name']} {a['id']}", re.I)), None)
    if native and view.may_show():
        desktop.launch_app(native["name"])
        raise Outside(f"Opened the {native['name']} app. The browser tools can't work in it: use screen control "
                      "(look_at_screen) there.")
    if free:
        abu.use(key, t)
        return Tab(key, t["tab"])
    abu.browser_open(app.url, show=view.show, new_tab=True)
    here = abu.page()
    abu.keep(here["browser"], here["tab"])                  # the chat's tab is no place for another page
    return Tab(here["browser"], here["tab"])


def open_chat(app: str, to: str = "", server: str = "", show_it: bool | None = None) -> Chat:
    """The app's tab (abu's current one afterwards), loaded; with `to`, that chat open in it."""
    a = _app(app)
    to, server = to.strip(), server.strip()
    if to and _own(to) and not a.has_own:
        raise ChatError(f"{a.name} has no chat with yourself: ask who to send it to")
    if show_it is not None:
        desktop.current_view().show = show_it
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


def _widen(where: Tab) -> bool:
    """Give the tab's window the screen's width: a tiled window that shares its workspace goes to an empty one.
    The view stays where it is (show() goes there). False when nothing was moved."""
    try:
        window = abu.window(where.key, where.tab, activate=True)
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


def show(c: Chat) -> str:
    """Bring the chat to the front, a narrow WhatsApp on a workspace of its own first (the user couldn't use
    it as it is), and say where it is."""
    if desktop.current_view().may_show() and c.app.narrow(c.page):
        c.moved = _widen(c.where) or c.moved
    return abu.show_tab(c.where.key, c.where.tab)


def look(app: str, to: str = "", server: str = "", show_it: bool | None = None) -> str:
    """What chat_open says: the end of the chat named, or without `to` the app's chats."""
    try:
        c = open_chat(app, to, server, show_it)
    except Outside as e:
        return str(e)
    where = show(c)
    if not c.name:
        return (f"{c.app.name}'s recent chats, not everyone (to reach someone, pass their name as `to`):\n"
                + safety.untrusted(c.app.listing(c.where, c.page), c.app.name) + c.note + "\n" + where)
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
            f"or delete, use browser_click / browser_type on these refs.{c.app.hint}{c.note}\n{where}\n"
            + safety.untrusted("\n".join(lines), c.app.name))


# --- tags (Discord) ------------------------------------------------------------------------------------

def _fits(tag: tags.Tag, who: tuple[str, str]) -> int:
    """How well a (name, username) of Discord's fits a tag as written, on _score's scale; 0 not at all, 1 only
    part of the name."""
    name, username = who
    if not tag.only and tag.said.casefold() in tags.EVERYONE:       # the whole chat, never a person of that name
        return 6 if who == (tag.said.casefold(), "") else 0
    if tag.only == "@":
        return 7 if tag.said.casefold() == username.casefold() else 0
    if tag.only == "&":
        return 0 if username else _rank(tag.said, name)
    return _score(tag.said, Hit(name, tuple(filter(None, who)), (), username=username))


def _entries(c: Chat, query: str) -> list[tuple[tuple[str, str], str]]:
    """(who, ref) for every entry of the list Discord shows for @query; [] if it shows none."""
    def entries(page: Page) -> list:
        return [(who, n.ref) for i, box in enumerate(page.nodes)
                if box.role == "listbox" and box.name.casefold().endswith(f" matching @{query}".casefold())
                for n in _under(page.nodes, i) if n.role == "option" and (who := tags.option(n.name))]
    _, found = c.where.wait(entries, TAG_WAIT)
    if found:                                   # more can arrive from Discord's server: one more look
        time.sleep(POLL)
        found = entries(c.where.read()) or found
    return found


def _who(c: Chat, box: Node, tag: tags.Tag) -> None:
    """Fill in who a tag means, from Discord's list for this chat: typed after @ in the empty box and read.
    One person or role has to fit best: nobody and several are errors, and a near miss is only suggested."""
    said = tag.said
    words = [w for w in (w.strip(".,!?:;()'\"") for w in said.split()) if w] or [said]
    offered: dict[tuple[str, str], str] = {}           # who -> the word that offered them
    everyone = not tag.only and said.casefold() in tags.EVERYONE      # "@[@here]" is a person's username

    def look(query: str) -> bool:
        """Note who @query offers; is the list full, so that others may be left out of it?"""
        c.where.act("type", ref=box.ref, text=f"@{query}", replace=True, expect={"url": c.url, "name": c.box})
        found = _entries(c, query)
        for who, _ in found:
            offered.setdefault(who, query)
        return sum(bool(username) for (_, username), _ in found) >= LISTED

    def best() -> list[tuple[str, str]]:
        if everyone:
            return [who for who in offered if who == (said.casefold(), "")]
        scores = {who: _fits(tag, who) for who in offered}
        top = max(scores.values(), default=0)
        return [who for who, score in scores.items() if top and score == top]

    full = False
    for word in words:                                  # a space closes the list: one word at a time
        cut = look(word)
        full = full or cut
        if any(_fits(tag, who) >= (7 if cut else 3) for who in offered):    # a full list: another word may add one
            break
    fits = best()
    if not fits and everyone:
        raise ChatError(f"Discord doesn't offer @{said.casefold()} in this chat (no permission?), so nothing was "
                        "sent: tell the user")
    if not fits:
        near: list[str] = []                    # near misses, to suggest: they share how the name starts
        for start in dict.fromkeys((words[0][:3], words[0][:2], words[0][:1], "")):
            near = _close(said, list(dict.fromkeys(n for who in offered for n in who if n)))
            if near or not start:
                break
            if start != words[0]:
                look(start)
        hint = " Close names (ask the user whether they meant one; don't pick):\n" + _listed(near) if near else ""
        raise ChatError(f"nobody in this chat matches “{said}”, so nothing was sent.{hint}")
    if len(fits) > 1 or (full and _fits(tag, fits[0]) == 1):        # part of a name, and not everyone was listed
        lines = [f"{tags.exact(name, username)}  ({name if username else 'a role'})" for name, username in fits[:6]]
        match = "match" if len(fits) > 1 else "may match"
        raise ChatError(f"several here {match} “{said}”, so nothing was sent: ask the user which one, then call "
                        "chat_send again with the tag shown for them.\n" + _listed(lines))
    tag.name, tag.username = fits[0]
    tag.query = _query(fits[0], offered[fits[0]])


def _query(who: tuple[str, str], word: str) -> str:
    """What to type after @ for Discord to offer them: a username finds exactly them; a role, and a bot's
    "name#1234", by the word that did."""
    return who[1] if re.fullmatch(r"[\w.]+", who[1]) else word


def _in_the_way(c: Chat, draft: str) -> ChatError:
    return ChatError("its message box already holds unsent text, so nothing was typed. Tell the user; pass "
                     "replace_draft=True only if they say to overwrite it.\n"
                     + safety.untrusted(draft[:300], "unsent text") + c.note)


def _look_up(c: Chat, box: Node, m: Message, replace_draft: bool) -> None:
    """Who every tag means. The box is only borrowed: unsent text the user let be replaced goes back, since
    nothing has been asked or sent yet."""
    had = _value(c, box)                                # as it is now: they may have typed since the page was read
    if had.strip(_BLANK) and not replace_draft:
        raise _in_the_way(c, had.strip(_BLANK))
    tagged = bool(tags.picked(had))
    if tagged:                                          # a click on a tag opens a profile: clear it with keys
        _clear(c, box)
        had = ""                                        # (and a tag can't be typed back)
    try:
        for tag in m.parts[1::2]:
            _who(c, box, tag)
    except BrowserError as e:
        with contextlib.suppress(BrowserError):
            _give_back(c, box, had.strip(_BLANK))
        if tagged:
            raise _unsent(f"{e}\nThe unsent text in the box had a tag in it, so it was cleared: tell the user.") \
                from None
        raise
    _give_back(c, box, had.strip(_BLANK))


def _give_back(c: Chat, box: Node, had: str) -> None:
    _clear(c, box)
    if had:
        c.where.act("type", ref=box.ref, text=had, replace=True, expect={"url": c.url, "name": c.box})


def _press(c: Chat, box: Node, keys: str, ready: Callable[[], None] | None = None, **params) -> None:
    """A key in the message box. If the focus is elsewhere, the box is clicked first: a click can land on a tag
    and open that person's profile, which Escape closes."""
    here = {"url": c.url, "name": c.box}                # never in a chat the user switched to meanwhile
    params.setdefault("expect", here)
    try:
        c.where.act("press", ref=box.ref, keys=keys, **params)
    except BrowserError as e:
        if getattr(e, "code", "") != "not_focused" or not getattr(e, "untouched", False):
            raise
        c.where.act("click", ref=box.ref, expect=here)
        time.sleep(POLL * 2)
        page = c.where.read()
        if len(c.app.boxes(page)) > 1 or any(n.role == "dialog" for n in page.nodes):
            c.where.act("press", keys="Escape")
            time.sleep(POLL)
        if ready:
            ready()                                     # Stop, pressed while the box was focused again
        c.where.act("press", ref=box.ref, keys=keys, **params)


def _jump(c: Chat, box: Node, keys: str) -> None:
    _press(c, box, keys)
    time.sleep(SETTLE)


def _clear(c: Chat, box: Node) -> None:
    """Empty the box with keys, as a person would: Discord doesn't notice a value set to nothing."""
    for _ in range(3):
        _jump(c, box, "Control+A")
        _press(c, box, "Backspace")
        if not _value(c, box).strip(_BLANK):
            return
    raise _unsent("not sent: its message box couldn't be cleared, so it still holds unsent text. Tell the user")


def _value(c: Chat, box: Node) -> str:
    return c.where.ask("page.inspect", ref=box.ref).get("value") or ""


def _held(c: Chat, box: Node) -> str:
    """Everything the box holds: the outline cuts long text short."""
    return (_value(c, box) or box.value) if box.value.strip(_BLANK) else ""


def _unconverted(query: str) -> str:
    """The query as typed with the rest of the message. Discord turns an exact "@username " or "@Role " into a
    tag by itself, moving the text under the cursor; only in the very same case, and its list takes any."""
    other = query.swapcase()
    return other if other != query and len(other) == len(query) else query[:-1] or query


_MATCHING = re.compile(r" matching @(.*)$", re.I)      # "Members matching @sa"


def _walk(c: Chat, box: Node, steps: int) -> None:
    """The cursor to that many steps from the start of the box."""
    _jump(c, box, "Control+Home")
    for _ in range(steps):
        _press(c, box, "ArrowRight")


def _offer(c: Chat, box: Node, word: str, who: tuple[str, str], steps: int) -> str:
    """The ref of who in Discord's list, the cursor having been moved to just after @word. The list is named for
    the word the cursor is in, so a key the editor dropped shows, and is made up for."""
    want = word.casefold()
    for _ in range(3):
        if ref := next((ref for found, ref in _entries(c, word) if found == who), None):
            return ref
        at = next((m[1].casefold() for n in c.where.read().nodes
                   if n.role == "listbox" and (m := _MATCHING.search(n.name))), None)
        if at and at != want and want.startswith(at):
            for _ in range(len(want) - len(at)):
                _press(c, box, "ArrowRight")
        else:
            _walk(c, box, steps)
    raise ChatError(f"Discord's list didn't offer {who[0]} while typing")


def _compose(c: Chat, box: Node, m: Message) -> str:
    """The message put in the box with every tag picked from Discord's list; what the box reads then.
    The whole text is typed first, into a box with no tag in it: typing starts with a click in the box's middle,
    and a click on a tag opens a profile with its own private message box. Then, from the last tag to the first,
    the cursor goes back to it with keys alone, and the person is picked."""
    pieces = [p if isinstance(p, str) else f"@{_unconverted(p.query)}" for p in m.parts]
    typed = "".join(pieces)
    r = c.where.act("type", ref=box.ref, text=typed, replace=True, expect={"url": c.url, "name": c.box})
    if r.get("check") != "ok":
        raise ChatError("the app changed the text while it was typed")
    for i in range(len(m.parts) - 2, 0, -2):
        tag, following = m.parts[i], m.parts[i + 1]
        end = len("".join(pieces[:i + 1]))
        back, forth = tags.steps(typed[end:]), tags.steps(typed[:end])
        if i == len(m.parts) - 2 and back <= forth:     # the cursor is at the end, and no tag is picked yet
            for _ in range(back):
                _press(c, box, "ArrowLeft")
        else:
            _walk(c, box, forth)
        ref = _offer(c, box, pieces[i][1:], (tag.name, tag.username), forth)
        c.where.act("click", ref=ref, expect={"url": c.url})
        picked = sum(t.picked == tag.picked for t in m.parts[i::2])         # this one and the later ones of them
        end_of_wait = time.monotonic() + STEP_WAIT / 2
        while len(tag.picked.findall(value := _value(c, box))) < picked:
            if time.monotonic() >= end_of_wait:
                raise ChatError(f"picking {tag.name} from Discord's list didn't tag them")
            time.sleep(POLL)
        after = tag.picked.split(value, maxsplit=1)[1]
        if len(after) - len(after.lstrip(" \xa0")) > len(following) - len(following.lstrip(" ")):
            _press(c, box, "Backspace")                 # the space Discord adds after a tag
    value = _value(c, box)
    if not tags.reads(value, m.parts):
        raise ChatError("the box didn't end up holding exactly that message with its tags")
    return value


def _put(c: Chat, box: Node, m: Message, ready: Callable[[], None] | None = None) -> str:
    """_compose, leaving nothing half made behind: a failure (or Stop) empties the box again."""
    try:
        value = _compose(c, box, m)
        if ready:
            ready()
        return value
    except (BrowserError, PermissionError) as e:
        try:
            _clear(c, box)
            left = "the box was cleared"
        except BrowserError:
            left = "what was typed may still be in the box"
        if isinstance(e, PermissionError):
            raise
        raise _unsent(f"not sent: {e} ({left}). Tell the user") from None


# --- sending -------------------------------------------------------------------------------------------

@dataclass
class Message:
    """What goes into a chat box. On Discord its tags are picked from Discord's list, not typed."""
    parts: list                     # text, Tag, text, ..., text (tags.parse)
    careful: bool = False           # it holds an @, so Discord's list can be open: read the box before Enter
    drafted: bool = False           # the box held exactly this already when it was last checked

    @property
    def shown(self) -> str:
        return tags.shown(self.parts)

    @property
    def plain(self) -> str:
        """With names for tags, for the judge: it is told who is tagged apart."""
        return "".join(p if isinstance(p, str) else p.name for p in self.parts)

    @property
    def tagged(self) -> str:
        """Who it tags, for the user: "Sam and Mira"."""
        people = list(dict.fromkeys((t.name, t.username) for t in self.parts[1::2]))
        shared = Counter(name for name, _ in people)
        names = [f"@{n}" if not u and n in tags.EVERYONE else f"{n} ({u})" if u and shared[n] > 1 else n
                 for n, u in people]
        return " and ".join(filter(None, [", ".join(names[:-1]), names[-1]])) if names else ""


def message(c: Chat, text: str, replace_draft: bool = False) -> Message:
    """The message for that chat, its box checked and every tag looked up: a tag that fits nobody, or several,
    is a ChatError that says so, before anything is asked or sent."""
    if c.app.name != "Discord":
        if tags.bracketed(text):
            raise ChatError(f"chat_send can't tag anyone on {c.app.name} yet, so nothing was sent: tell the user")
        m = Message([text])
    else:
        parts = tags.parse(text)
        m = Message(parts, careful=len(parts) > 1 or "@" in tags.shown(parts))
    page = check(c, m, replace_draft, c.page)
    if len(m.parts) > 1 and not m.drafted:
        _look_up(c, c.app.box_of(page, c), m, replace_draft)
    return m


def check(c: Chat, m: Message, replace_draft: bool = False, page: Page | None = None) -> Page:
    """The page (read now, or the one given), if it shows that very chat and its box holds nothing else
    unsent; else ChatError."""
    page = page or c.where.read()
    box = c.app.box_of(page, c)
    if box is None:
        raise ChatError(f"{c.app.name} doesn't show that chat any more, so nothing was sent{c.note}")
    held = _held(c, box)
    draft = held.strip(_BLANK)
    m.drafted = bool(draft) and _holds(c, held, m)
    if draft and not m.drafted and not replace_draft:
        raise _in_the_way(c, draft)
    return page


_drafted: dict[str, tuple[list, str]] = {}   # chat's url -> (the tags as written, what our draft left in its box)


def _written(m: Message) -> list:
    return [(t.said.casefold(), t.only) for t in m.parts[1::2]]


def _holds(c: Chat, value: str, m: Message) -> bool:
    """Is that message in the box already (a draft being sent)? Its tags are then the ones picked there."""
    found = m.parts[1::2]
    if not found:
        return tags.canon(value) == tags.canon(m.shown) if m.careful else value.strip(_BLANK) == m.shown.strip()
    if all(t.name for t in found):                      # looked up, or taken from the draft: only those people,
        return tags.reads(value, m.parts)               # who the user may have been asked about
    picks = tags.picked(value)
    enough = 1 if _drafted.get(c.url) == (_written(m), value) else 2    # half a name: only as we drafted it ourselves
    if len(picks) != len(found) or not all(_fits(t, who) >= enough for t, who in zip(found, picks, strict=True)):
        return False
    for tag, who in zip(found, picks, strict=True):
        tag.name, tag.username = who
        tag.query = _query(who, who[0].split()[0])      # to type it again, if the draft is gone by the yes
    if tags.reads(value, m.parts):
        return True
    for tag in found:
        tag.name = tag.username = tag.query = ""
    return False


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


def _open_for(c: Chat, m: Message, replace_draft: bool, page: Page | None) -> tuple[Page, Node]:
    """The page showing that chat, checked, and its box. If the app no longer shows the chat (the user moved on
    while auren asked), exactly that chat is opened again first."""
    if page is None:
        page = c.where.read()
        if c.app.box_of(page, c) is None:
            page, hit = c.app.search(c.where, page, "me" if c.own else c.username or c.name, c.server)
            c.moved = c.moved or hit.moved
        check(c, m, replace_draft, page)
    return page, c.app.box_of(page, c)


def _type(c: Chat, box: Node, text: str, submit: bool) -> dict:
    """The whole text at once, and abu reads it back before any Enter."""
    if tags.picked(_held(c, box)):                      # typing over tags: a click could open a profile
        _clear(c, box)
    return c.where.act("type", ref=box.ref, text=text, replace=True, submit=submit,
                       expect={"url": c.url, "name": c.box})


def draft(c: Chat, m: Message, replace_draft: bool = False, ready: Callable[[], None] | None = None) -> str:
    """Put the message in that chat's box and leave it there unsent."""
    _, box = _open_for(c, m, replace_draft, None)
    if not m.drafted:
        if ready:
            ready()
        if m.careful:
            value = _put(c, box, m, ready)
            _drafted[c.url] = (_written(m), value)
        elif _type(c, box, m.shown, False).get("check") != "ok":
            raise _unsent("typed, but the app changed the text in the box: read it and tell the user")
    return (f"drafted, not sent: it's in the message box for {c.label} on {c.app.name}"
            + (f", tagging {m.tagged}" if m.tagged else "")
            + ". To send it, call chat_send again with the same text." + c.note)


def send(c: Chat, m: Message, replace_draft: bool = False, page: Page | None = None,
         ready: Callable[[], None] | None = None) -> str:
    """Put the message in that chat's box and press Enter, once. A draft already there is only sent. page: one
    check() just read. ready: called right before the typing and before Enter, after that has taken its seconds:
    it raises if the user pressed Stop meanwhile."""
    page, box = _open_for(c, m, replace_draft, page)
    if ready:
        ready()
    if m.careful:
        if not m.drafted:
            value = _put(c, box, m, ready)
        elif not tags.reads(value := _held(c, box), m.parts):
            raise ChatError("its message box changed meanwhile, so nothing was sent. Tell the user")
        if any(n.role == "listbox" for n in c.where.read().nodes):
            _press(c, box, "Escape")                    # or Enter picks from it
        try:
            if ready:
                ready()                                 # Stop, pressed while that took its moment
            _press(c, box, "Enter", ready, expect={"url": c.url, "name": c.box, "field": box.ref, "value": value})
        except PermissionError:
            if not m.drafted:
                with contextlib.suppress(BrowserError):
                    _clear(c, box)
            raise
        except BrowserError as e:
            if getattr(e, "untouched", False):
                raise
            raise _unsure(c, str(e)) from None
    else:
        try:
            r = _type(c, box, m.shown, True)
        except BrowserError as e:
            if getattr(e, "untouched", False):
                raise                                   # abu's word that nothing went to the page
            raise _unsure(c, str(e)) from None
        if r.get("check") != "ok":                      # abu pressed nothing: the box doesn't hold just the text
            raise _unsent("typed, but didn't send: the app changed the text in the box. Read it (browser_read) and "
                          "tell the user")
    left = _left(c, box)
    if left:
        raise _unsent("not sent: after Enter the box still holds the text. Tell the user")
    if left is None:
        raise _unsent("pressed Enter, but couldn't check the box: it may have been sent. Don't send it again")
    return "sent: the message box is empty now.\n" + safety.untrusted(f"to {c.label} on {c.app.name}", "chat name") + c.note
