"""WhatsApp and Discord in one step (hands/chat.py, and the tools chat_open and chat_send). abu is faked by a
browser that holds state: tabs, and a WhatsApp or Discord page per tab that writes its outline the way the real
sites were measured (chat list, search, open chat, quick switcher) and reacts to inputs, so the flows run
end to end. The desktop (Hyprland, launchers) is faked too: nothing here reaches a real browser or window."""

import json
import queue
import re

import pytest

from auren import integrations, live, settings, tools
from auren.brain import prompt
from auren.hands import abu, abu_client, chat, desktop, web

AbuError = abu_client.AbuError
HOST = abu_client.Host("brave-Default", "brave", "Brave", "Default", "Me", "", "/nowhere", True, 100, "/run/abu/b.sock")
KEY = HOST.key
WA_CLASS = "brave-web.whatsapp.com__-Default"
DC_CLASS = "brave-discord.com__channels_@me-Default"


def q(s) -> str:
    return json.dumps(s, ensure_ascii=False)


# --- the fake sites ---------------------------------------------------------------------------------------

class Site:
    """What a page does, as far as chat.py can tell: its outline, and what each input does to it."""

    def __init__(self):
        self.reads = 0
        self.hooks = {}                 # read number -> a function run just before that read
        self.sent = []                  # what really went out: (chat, text)
        self.drafts = {}
        self.refs = {}
        self.enter_error = None         # an AbuError raised on Enter
        self.enter_error_sends = False  # ... after the message went out
        self.keeps = False              # Enter does nothing: the text stays in the box
        self.check = "ok"               # what abu says of the box before Enter ("ok", "differs", ...)

    def ref(self, key) -> str:
        return self.refs.setdefault(key, f"e{len(self.refs) + 20}")

    def read(self) -> dict:
        self.reads += 1
        if hook := self.hooks.get(self.reads):
            hook()
        return {"url": self.url, "title": self.title, "snapshot": self.snapshot(), "truncated": False}

    def stale(self) -> AbuError:
        return AbuError("stale_ref", "that item changed", "no")

    def submit(self, chat_, box, text, expect, submit):
        if expect and (expect.get("url") != self.url or expect.get("name") != box):
            raise AbuError("expect_failed", "the page changed", "no", {"guard": "name"})
        self.drafts[chat_] = text
        if not submit:
            return {"check": "ok"}
        if self.check != "ok":
            return {"check": self.check}
        if self.enter_error and not self.enter_error_sends:
            raise self.enter_error
        if not self.keeps:
            self.sent.append((chat_, text))
            self.drafts[chat_] = ""
        if self.enter_error:
            raise self.enter_error
        return {"check": "ok"}

    def value(self, chat_) -> str:
        return self.drafts.get(chat_) or "\n"


class WhatsApp(Site):
    url = "https://web.whatsapp.com/"
    title = "web.whatsapp.com"
    BOX = "e51"

    def __init__(self, chats, open=None, contacts=(), common=(), message_hits=(), ref_on="clickable", narrow=False):
        super().__init__()
        self.chats, self.contacts, self.common, self.message_hits = list(chats), list(contacts), list(common), list(message_hits)
        self.search, self.gen, self.open = "", 0, None
        self.messages = {}
        self.ref_on = ref_on
        self.click_error = None         # raised by a click, after it opened the chat
        self.wrong_open = None          # the chat a click opens instead
        self.hide_you = False           # the own chat's header doesn't say (You)
        self.pressed = []
        self.narrow = narrow            # a window too narrow for the search box: only the chat list
        self.lag, self.filling = 0, False       # reads of a search before its chats are in
        if open:
            self.open_chat(open)

    def read(self) -> dict:
        self.filling = bool(self.search) and self.lag > 0
        self.lag -= self.filling
        return super().read()

    @property
    def search_ref(self) -> str:
        return f"e{11 + 100 * self.gen}"                # a ref read before typing is stale after it

    def entry(self, name) -> dict:
        every = [*self.chats, *self.contacts, *self.common]
        return next((e for e in every if e["name"] == name), {"name": name})

    def open_chat(self, name):
        self.open = self.entry(name)

    @staticmethod
    def label(c) -> str:
        unread = f"{c['unread']} unread messages " if c.get("unread") else ""
        return f"{unread}{c['name']}{' (You)' if c.get('own') else ''} {c.get('time', '9:41 PM')}".strip()

    def row(self, add, depth, c, key):
        label, full = self.label(c), f"{self.label(c)} {c.get('last', 'ok')}"
        ref = self.ref(key)
        self.targets[ref] = c["name"]
        on = self.ref_on
        add(depth, f"row {q(full)}" + (f" [ref={ref}]" if on == "row" else ""))
        add(depth + 1, f"gridcell {q(full)}" + (f" [focusable] [ref={ref}]" if on == "gridcell" else ""))
        if on == "clickable":
            add(depth + 2, f"clickable {q(full)} [ref={ref}]")
        add(depth + 3, f"gridcell {q(label)}")
        add(depth + 3, 'gridcell "Pinned chat"')

    def results(self) -> list[tuple[str, dict]]:
        if self.filling:
            return [("Messages", {"name": "Someone Else", "last": "nothing yet"})]
        word = self.search.strip().strip("()").lower()
        out = [("Chats", c) for c in self.chats if word in f"{c['name']}{' (you)' if c.get('own') else ''}".lower()]
        out += [("Contacts", c) for c in self.contacts if word in c["name"].lower()]
        out += [("Groups in common", c) for c in self.common if word in c["name"].lower()]
        out += [("Messages", c) for c in self.message_hits if word in c["last"].lower()]
        return out

    def snapshot(self) -> str:
        out, self.targets = [], {}

        def add(depth, text):
            out.append("  " * depth + "- " + text)

        add(0, "banner")
        if self.narrow:
            for button in ("Chats", "Calls", "Status", "Channels", "Communities", "Meta AI"):
                add(1, f'button "{button}"')
        else:
            add(1, 'button "Chats" [ref=e1] [pressed]')
            if self.search:
                add(0, f"textbox [ref={self.search_ref}]: {q(self.search)}")
            else:
                add(0, f'textbox "Search or start a new chat" [ref={self.search_ref}]')
        add(0, 'group "Chat filters" [ref=e12]')
        add(1, 'button "All" [ref=e13] [pressed]')
        add(1, 'button "Unread 3" [ref=e14]')
        add(0, "scrollable [ref=e18]")
        if self.narrow:
            add(1, 'button "Archived" [ref=e19]')
        if not self.search:
            add(1, 'grid "Chat list" [ref=e21]')
            for c in self.chats:
                self.row(add, 2, c, c["name"])
        elif rows := self.results():
            add(1, 'grid "Search results." [ref=e21]')
            for section in ("Chats", "Contacts", "Groups in common", "Messages"):
                if hits := [c for s, c in rows if s == section]:
                    add(2, f"row {q(section)}")
                    add(3, f"heading {q(section)} [level=2]")
                    for c in hits:
                        self.row(add, 2, c, f"{section}:{c['name']}")
        else:
            add(1, f'text: "No chats, contacts or messages found for {self.search}"')
        if self.open:
            self.chat_pane(add)
        elif self.narrow:
            add(0, 'heading "Voice and video calling is now available" [level=2]')
        return "\n".join(out)

    def box_name(self) -> str:
        c = self.open
        return f"Type a message to {'group ' if c.get('group') else ''}{c['name']}"

    def chat_pane(self, add):
        c = self.open
        header = (f"Group info {c['name']}" if c.get("group")
                  else f"Contact info {c['name']}" + (" (You)" if c.get("own") and not self.hide_you else ""))
        add(0, "banner")
        add(1, f"button {q(header)} [ref=e40]")
        add(1, f"text: {q(c['name'])}")
        add(1, 'button "Search" [ref=e41]')
        add(0, 'text: "12/1/2026"')
        add(0, "scrollable [ref=e43]")
        for who, text, when in self.messages.get(c["name"], []):
            add(1, "row")
            if who:
                add(2, f"text: {q(who + ' :')}")
                add(2, f"text: {q(text)}")
                add(2, f"text: {q(when)}")
            else:
                add(2, f"text: {q(text)}")
                add(2, f"button {q(when + ' Read')} [ref=e44]")
                add(3, 'image "wds-ic-delivered"')
        add(0, "contentinfo")
        add(1, 'button "Attach" [ref=e50]')
        add(1, f"textbox {q(self.box_name())} [ref={self.BOX}]: {q(self.value(c['name']))}")
        add(1, 'button "Voice message" [ref=e52]')

    def inspect(self, ref) -> dict:
        if ref == self.BOX and self.open:
            return {"name": self.box_name(), "value": self.value(self.open["name"]), "editable": True}
        raise self.stale()

    def input(self, kind, ref=None, text="", replace=True, submit=False, expect=None, keys="", observe=True):
        self.snapshot()                                  # the refs a read would hand out
        if kind == "press":
            self.pressed.append(keys)
            if keys == "Escape":
                self.open = None
            elif keys == "Enter":
                if ref != self.search_ref:
                    raise self.stale()
                if rows := self.results():
                    self.open_chat(rows[0][1]["name"])
            return {}
        if kind == "click":
            if ref not in self.targets:
                raise self.stale()
            self.open_chat(self.wrong_open or self.targets[ref])
            if self.click_error:
                raise self.click_error
            return {}
        if ref == self.search_ref:
            self.search, self.gen = text, self.gen + 1
            return {}
        if ref == self.BOX and self.open:
            return self.submit(self.open["name"], self.box_name(), text, expect, submit)
        raise self.stale()


class Discord(Site):
    """People are (display, username[, kind, unread]); folders are (server names, note); marks put an
    "unread" or "1 mention" before a server's name in the sidebar, as the real page does."""

    def __init__(self, servers=None, people=(), groups=(), open=None, fuzzy=False, folders=(), marks=None, dms=None,
                 members=(), roles=(), everyone=True):
        super().__init__()
        # The message box, as measured on the real site: what is typed is text; only picking from the @ list
        # makes a tag, and a click on the box that lands on a tag opens a profile with its own message box.
        self.members, self.roles, self.everyone = list(members), list(roles), everyone
        self.atoms, self.cursor, self.selected, self.focused = {}, 0, False, False
        self.listed, self.dismissed, self.popout, self.profiles = {}, False, False, 0
        self.jumped, self.drops = None, 0
        self.servers = servers if servers is not None else {"Book Club": ["general", "random"], "Chess": ["general"]}
        self.marks = {"Book Club": "3 mentions"} if marks is None else marks
        self.folders = list(folders)
        self.people, self.groups, self.fuzzy = list(people), list(groups), fuzzy
        self.dms = dms                          # usernames the user has a chat with (None: everyone listed)
        self.dm_lag, self.dm_filling = 0, False     # reads of the DM page before its list has entries
        self.open, self.switcher, self.escapes, self.escaped = open, None, 1, 0
        self.wrong_open = None
        self.options_ref = {}
        self.pressed = []
        self.lag, self.filling = 0, False       # reads of the switcher before it has filled
        self.faceless = set()                   # DMs whose avatar doesn't name them

    def read(self) -> dict:
        self.filling = bool(self.switcher) and self.lag > 0
        self.lag -= self.filling
        self.dm_filling = self.url.startswith("https://discord.com/channels/@me") and self.dm_lag > 0
        self.dm_lag -= self.dm_filling
        return super().read()

    @property
    def url(self) -> str:
        o = self.open
        if o is None:
            return "https://discord.com/channels/@me"
        if o[0] == "channel":
            s = list(self.servers)
            return f"https://discord.com/channels/{1000 + s.index(o[1])}/{2000 + self.servers[o[1]].index(o[2])}"
        return f"https://discord.com/channels/@me/{sum(map(ord, o[-1]))}"

    @property
    def title(self) -> str:
        o = self.open
        if o is None:
            return "Discord | Friends"
        return {"channel": f"(1) Discord | #{o[2]} | {o[1]}" if o[0] == "channel" else "",
                "dm": f"• Discord | @{o[1]}", "group": f"Discord | {o[1]}"}[o[0]]

    # --- the message box ---

    def box(self) -> list:
        """The box's contents: one string per character as a reader sees it, one (name, username) per tag."""
        chat_ = self.label()
        if chat_ not in self.atoms or self.drafts.get(chat_) != self.render(self.atoms[chat_]):
            self.atoms[chat_] = self.split(self.drafts.get(chat_) or "")
            self.cursor = len(self.atoms[chat_])
        return self.atoms[chat_]

    @staticmethod
    def split(text) -> list:
        return re.findall("[\U0001f1e6-\U0001f1ff]{2}|.(?:\u200d.|[\ufe0f\u0300-\u036f\U0001f3fb-\U0001f3ff])*",
                          text, re.S)

    @staticmethod
    def render(atoms) -> str:
        out = "".join(a if isinstance(a, str) else
                      f"@{a[0]}\n{a[1]}\n\ufeff\n" if a[1] else f"@{a[0]}\n\ufeff\n" for a in atoms)
        return "\ufeff" + out if atoms and not isinstance(atoms[0], str) else out

    def keep(self, atoms):
        self.atoms[self.label()] = atoms
        self.drafts[self.label()] = self.render(atoms)
        self.dismissed = False

    def query(self) -> str | None:
        """The word after an @ the cursor is in, as Discord's list reads it: a space closes it."""
        if not self.open or not self.focused:
            return None
        before = "".join(a if isinstance(a, str) else "\n" for a in self.box()[:self.cursor])
        m = re.search(r"(?:^|[\s(])@([^\s@]*)$", before)
        return m[1] if m else None

    def offered(self) -> tuple[str, list]:
        """The list's name and its entries, ten members at most, as (label, atom)."""
        query = self.query()
        if query is None or self.dismissed:
            return "", []
        want = query.casefold()
        people = [(f"{name} {user}", (name, user)) for name, user in self.members
                  if want in name.casefold() or want in user.casefold()][:10]
        roles = [(f"@{r} Notify users with this role who have permission to view this channel.", (r, ""))
                 for r in self.roles if want in r.casefold()]
        special = [(f"@{w} Notify everyone who has permission to view this channel.", (w, ""))
                   for w in ("everyone", "here") if self.everyone and want and w.startswith(want)]
        kind = "Members" if people else "Roles" if roles else "Options"
        return f"{kind} matching @{query}", [*people, *roles, *special]

    def convert(self, atoms) -> list:
        """What Discord makes a tag of by itself: an exact "@username " or "@Role ", in that very case."""
        exact = {user: (name, user) for name, user in self.members}
        exact |= {r: (r, "") for r in [*self.roles, "everyone", "here"]}
        out, i = [], 0
        while i < len(atoms):
            word = next((w for w in exact if atoms[i] == "@" and "".join(atoms[i + 1:i + 1 + len(w)]) == w
                         and atoms[i + 1 + len(w):i + 2 + len(w)] == [" "]), None)
            out.append(exact[word] if word else atoms[i])
            i += 1 + len(word) if word else 1
        return out

    def pick(self, atom):
        atoms, start = self.box(), self.cursor
        while atoms[start - 1] != "@":
            start -= 1
        atoms = [*atoms[:start - 1], atom, " ", *atoms[self.cursor:]]
        self.keep(atoms)
        self.cursor, self.focused = start + 1, True

    def value(self, chat_) -> str:
        return self.drafts.get(chat_) or "\n"

    def key(self, ref, keys, expect):
        expect = expect or {}
        if ref and (expect.get("url", self.url) != self.url or expect.get("name", self.box_name()) != self.box_name()):
            raise AbuError("expect_failed", "the page changed", "no", {"guard": "name"})
        if keys == "Escape" and self.popout:
            self.popout, self.focused = False, True
            return {}
        if ref == "e90" and not self.focused:
            error = AbuError("not_focused", "the focus isn't in that field", "no")
            raise error
        atoms = self.box()
        # The real editor notices a jump a moment later, and drops what comes before that.
        jumped, self.jumped = self.jumped, chat.time.monotonic() if keys in ("Control+Home", "Control+A") else None
        if jumped is not None and chat.time.monotonic() - jumped < 0.1:
            return {}
        if keys == "ArrowRight" and self.drops:
            self.drops -= 1
            return {}
        if keys == "Escape":
            self.dismissed = True
        elif keys in ("ArrowLeft", "ArrowRight", "Control+Home"):
            move = {"ArrowLeft": -1, "ArrowRight": 1, "Control+Home": -len(atoms)}[keys]
            self.cursor, self.dismissed, self.selected = max(0, min(len(atoms), self.cursor + move)), False, False
        elif keys == "Control+A":
            self.selected = True
        elif keys == "Backspace":
            gone = [] if self.selected else [*atoms[:self.cursor - 1], *atoms[self.cursor:]]
            cursor, self.selected = 0 if not gone else self.cursor - 1, False
            self.keep(gone)
            self.cursor = cursor
        elif keys == "Enter":
            if "value" in expect and expect["value"] != self.value(self.label()):
                raise AbuError("expect_failed", "the box changed", "no", {"guard": "value"})
            if self.offered()[1]:                       # the list is open: Enter picks from it
                self.pick(self.offered()[1][0][1])
                return {}
            if self.enter_error and not self.enter_error_sends:
                raise self.enter_error
            if not self.keeps:
                self.sent.append((self.label(), "".join(a if isinstance(a, str) else f"<@{a[1] or a[0]}>" for a in atoms)))
                self.keep([])
                self.cursor = 0
            if self.enter_error:
                raise self.enter_error
        return {}

    def box_name(self) -> str:
        o = self.open
        return f"Message #{o[2]}" if o[0] == "channel" else f"Message @{o[1]}" if o[0] == "dm" else f"Message {o[1]}"

    def label(self) -> str:
        o = self.open
        return f"{o[1]}/#{o[2]}" if o[0] == "channel" else f"@{o[1]}" if o[0] == "dm" else o[1]

    def options(self) -> list[tuple[str, tuple]]:
        query = "" if self.filling else self.switcher or ""
        out = []
        if query.startswith("@"):
            want = query[1:].lower()
            for display, user, *more in self.people:
                kind, unread = more[0] if more else "User", more[1] if len(more) > 1 else 0
                text = f"{display}, {kind}, {user}"            # the switcher matches the kind word too
                if want in text.lower() or (self.fuzzy and display.lower()[:1] == want[:1]):
                    badge = f" , {unread} unread message{'s' * (unread > 1)}" if unread else ""
                    out.append((text + badge, ("dm", display, user)))
            out += [(g, ("group", g)) for g in self.groups if want in g.lower()]
        elif query.startswith("#"):
            words = query[1:].lower().split()
            if 0 < len(words) <= 2:                          # a whole multi-word server name matched nothing
                for server, channels in self.servers.items():
                    for ch in channels:
                        if words[0] in ch and all(w in f"text channel {server}".lower() for w in words[1:]):
                            out.append((f"{ch}, Text Channel, {server}", ("channel", server, ch)))
        return out[:15]

    def snapshot(self) -> str:
        out, self.options_ref = [], {}

        def add(depth, text):
            out.append("  " * depth + "- " + text)

        add(0, 'navigation "Servers sidebar" [ref=e4]')
        add(1, "tree")
        add(2, "scrollable [ref=e5]")
        add(3, 'clickable "Direct Messages" [ref=e6]')
        add(3, 'group "Servers" [ref=e7]')
        add(4, "clickable [ref=e8]")                          # one with no name
        for i, server in enumerate(self.servers):
            mark = self.marks.get(server)
            add(4, f"clickable {q(f'{mark}, {server}' if mark else server)} [ref=e{11 + 10 * i}]")
        for j, (names, note) in enumerate(self.folders):      # only folders are draggable, with a treeitem in them
            add(4, f"draggable [ref=e{300 + j}]")
            add(5, f"treeitem {q(', '.join([*names, 'folder']) + (f' , {note}' if note else ''))} [ref=e{310 + j}] [level=1]")
        if self.url.startswith("https://discord.com/channels/@me"):
            add(0, 'list "Direct Messages" [ref=e150]')
            mine = [p for p in self.people if self.dms is None or p[1] in self.dms]
            for i, (display, user, *more) in enumerate([] if self.dm_filling else mine):
                unread = more[1] if len(more) > 1 else 0
                add(1, "listitem")
                add(2, f'link {q(display + " (direct message)" + (", unread" if unread else ", online"))} '
                       f'[ref=e{400 + i}] → "/channels/@me/{i}"')
                if user not in self.faceless:
                    add(3, f"image {q(user + ', online')}")
        if self.open:
            add(0, f'main "{self.title}" [ref=e59]')
            add(1, 'heading "chat" [level=2]')
            add(2, 'list "Messages in chat" [ref=e60]')
            for who, text in getattr(self, "messages", {}).get(self.label(), []):
                add(4, f"article {q(f'{who} , {text} , 9:41 PM')} [ref=e74]")
                add(5, f"heading {q(who + ' 12/1/2026, 21:41')} [level=3]")
                add(5, f"text: {q(text)}")
                if text.startswith("https://"):
                    add(5, f'link {q(text)} [ref=e147] → {q(text)}')
            add(1, "form")
            value = self.value(self.label())                    # abu's outline cuts long text
            value = value[:299] + "…" if len(value) > 300 else value
            add(2, f"textbox {q(self.box_name())} [ref=e90]: {q(value)}")
            name, entries = self.offered()
            self.listed = {}
            if entries:
                add(2, f"listbox {q(name)} [ref=e600]")
                for label, atom in entries:
                    ref = f"e{601 + len(self.listed)}"
                    self.listed[ref] = atom
                    add(3, f"option {q(label)} [ref={ref}]")
            if self.popout:
                add(0, 'dialog "profile" [ref=e700]')
                add(1, 'textbox "Message @Someone" [ref=e701]: "\\n"')
            if self.open[0] == "channel":
                add(0, 'complementary "Members" [ref=e500]')
                for i in range(80):
                    add(1, "listitem")
                    add(2, f"text: {q(f'member {i}')}")
        if self.switcher is not None:
            add(0, 'dialog "Quick Switcher" [ref=e100]')
            add(1, f'combobox "Quick Switcher" [ref=e101] [expanded]: {q(self.switcher)}')
            add(1, "listbox [ref=e103]")
            for name, target in self.options():
                ref = f"e{200 + len(self.options_ref)}"
                self.options_ref[ref] = target
                add(2, f"option {q(name)} [ref={ref}]")
        return "\n".join(out)

    def inspect(self, ref) -> dict:
        if ref == "e90" and self.open:
            return {"name": self.box_name(), "value": self.value(self.label()), "editable": True}
        raise self.stale()

    def input(self, kind, ref=None, text="", replace=True, submit=False, expect=None, keys="", observe=True):
        self.snapshot()
        if kind == "press" and (ref == "e90" or (self.popout and keys == "Escape")):
            self.pressed.append(keys)
            return self.key(ref, keys, expect)
        if kind == "press":
            self.pressed.append(keys)
            if keys == "Control+K":
                self.switcher = ""
            elif keys == "Escape" and self.switcher is not None:
                self.escaped += 1
                if self.escaped >= self.escapes:
                    self.switcher, self.escaped = None, 0
            return {}
        if kind == "click":
            if ref in self.listed:
                self.pick(self.listed[ref])
                return {}
            if ref == "e90":
                self.click_box()
                return {}
            if ref == "e6":                             # "Direct Messages" in the sidebar: the DM page
                self.open = None
                return {}
            if ref not in self.options_ref:
                raise self.stale()
            self.open, self.switcher = self.wrong_open or self.options_ref[ref], None
            return {}
        if ref == "e101" and self.switcher is not None:
            self.switcher = text
            return {}
        if ref == "e90" and self.open:
            if expect and (expect.get("url") != self.url or expect.get("name") != self.box_name()):
                raise AbuError("expect_failed", "the page changed", "no", {"guard": "name"})
            self.click_box()                            # abu clicks the field before typing into it
            atoms = self.split(text) if replace else [*self.box(), *self.split(text)]
            if not submit and (converted := self.convert(atoms)) != atoms:
                self.keep(converted)
                self.cursor = len(converted)
                return {"check": "differs"}
            out = self.submit(self.label(), self.box_name(), "".join(a for a in atoms if isinstance(a, str)),
                              expect, submit)
            if self.drafts.get(self.label()):           # not sent: the cursor is at the end of what was typed
                self.atoms[self.label()], self.cursor, self.dismissed = atoms, len(atoms), False
            return out
        raise self.stale()

    def click_box(self):
        if any(not isinstance(a, str) for a in self.box()):
            self.popout, self.profiles, self.focused = True, self.profiles + 1, False
        else:
            self.focused = True
        self.selected = False


class Browser:
    """abu's connection to one browser profile: tabs, a page behind each, and a record of every request."""

    def __init__(self):
        self.tabs, self.pages, self.calls, self.events = {}, {}, [], queue.Queue()
        self.n, self.opener, self.closed = 6, None, False

    def add(self, page, window_type="app", held=None, active=False) -> int:
        self.n += 1
        self.tabs[self.n] = {"tab": self.n, "window": 1, "window_type": window_type, "active": active or window_type == "app", "held": held}
        self.pages[self.n] = page
        return self.n

    def call(self, method, timeout=90, **p):
        self.calls.append((method, p))
        if method == "tabs.list":
            return {"tabs": [{**t, "url": self.pages[n].url, "title": self.pages[n].title} for n, t in self.tabs.items()]}
        if method == "tabs.claim":
            self.tabs[p["tab"]]["held"] = {"session": "auren", "how": "claimed"}
            return {}
        if method == "tabs.open":
            return {"tab": self.add(self.opener(p["url"]), "normal", {"session": "auren", "how": "opened"})}
        if method == "tabs.activate":
            self.tabs[p["tab"]]["active"] = True
            return {}
        if method == "turn.end":
            return {}
        page = self.pages[p["tab"]]
        if method == "page.snapshot":
            return page.read()
        if method == "page.inspect":
            return page.inspect(p["ref"])
        if method.startswith("input."):
            return page.input(method.removeprefix("input."), **{k: v for k, v in p.items() if k != "tab"})
        raise AssertionError(method)

    def sent(self, method) -> list[dict]:
        return [p for m, p in self.calls if m == method]


class World:
    def __init__(self):
        self.browser = Browser()
        self.windows = []
        self.log = []                   # what the desktop was told: ("hide",), ("show", address), ("spawn", argv), ("launch", name)
        self.apps = {"apps": [], "webapps": []}
        self.after_spawn = None
        self.show_error = None
        self.on_move = None

    def inputs(self, kind) -> list[dict]:
        return self.browser.sent(f"input.{kind}")

    def boxes(self) -> list[dict]:
        """Everything typed with Enter into a message box."""
        return [p for p in self.inputs("type") if p.get("submit")]

    def window(self, address, cls, title=""):
        self.windows.append({"address": address, "class": cls, "title": title, "mapped": True, "focusHistoryID": 5,
                             "workspace": {"name": "2"}})


class Clock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


MAKE_ROOM = desktop.make_room       # the real one: conftest replaces it in every test


def use_abu(on=True):
    if on:
        settings.CONFIG_FILE.write_text('[browser]\nuse = "abu"\n')
    else:
        settings.CONFIG_FILE.unlink(missing_ok=True)


@pytest.fixture
def world(tmp_path, monkeypatch):
    """One Brave profile connected to a fake abu, on abu, with a fake desktop and a clock that only sleeps on paper."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(settings.sys, "platform", "linux")
    for name, empty in (("_state", {"tab": None, "key": None}), ("_opened", set()), ("_cancelled", set()),
                        ("_taken", set()), ("_partial", set()), ("_conns", {}), ("_timers", {})):
        monkeypatch.setattr(abu, name, empty)
    monkeypatch.setattr(abu, "TURN_QUIET", 3600.0)
    w = World()
    monkeypatch.setattr(abu.abu_client, "connections", lambda: [HOST])
    monkeypatch.setattr(abu, "_conn", lambda h: abu._conns.setdefault(h.key, w.browser))
    monkeypatch.setattr(abu.browsers, "default_kind", lambda: None)
    monkeypatch.setattr(chat, "time", Clock())
    monkeypatch.setattr(abu, "time", chat.time)
    monkeypatch.setattr(desktop.Profile, "static", lambda self: {"apps": w.apps})
    monkeypatch.setattr(desktop, "windows", lambda: list(w.windows))
    monkeypatch.setattr(desktop, "monitors", lambda: [{"focused": True, "activeWorkspace": {"name": "2"}}])
    monkeypatch.setattr(desktop.screen, "active_window", lambda: w.log[-1][1] if w.log and w.log[-1][0] == "show" else "")
    monkeypatch.setattr(desktop, "hide_scratchpad", lambda: w.log.append(("hide",)) or False)

    def show_window(win):
        if w.show_error:
            raise w.show_error
        w.log.append(("show", win["address"]))

    def spawn(argv):
        w.log.append(("spawn", argv))
        if w.after_spawn:
            w.after_spawn()

    def dispatch(lua):
        w.log.append(("dispatch", lua))
        if w.on_move and "window.move" in lua:
            w.on_move()

    monkeypatch.setattr(desktop, "show_window", show_window)
    monkeypatch.setattr(desktop, "dispatch", dispatch)
    monkeypatch.setattr(desktop, "spawn", spawn)
    monkeypatch.setattr(desktop, "launch_app", lambda name, *a: w.log.append(("launch", name)))
    use_abu()
    yield w
    for timer in list(abu._timers.values()):
        timer.cancel()


def person(name, unread=0, own=False, last="ok"):
    return {"name": name, "unread": unread, "own": own, "last": last}


def group(name, unread=0):
    return {"name": name, "unread": unread, "group": True, "last": "ok"}


def whatsapp(world, *chats, window_type="app", windowed=True, held=None, **kw):
    page = WhatsApp(chats, **kw)
    tab = world.browser.add(page, window_type, held)
    if windowed:
        world.window(f"0x{tab}", WA_CLASS if window_type == "app" else "brave-browser", page.title)
    return page, tab


def discord(world, window_type="app", windowed=True, held=None, **kw):
    page = Discord(**kw)
    tab = world.browser.add(page, window_type, held)
    if windowed:
        world.window(f"0x{tab}", DC_CLASS if window_type == "app" else "brave-browser", page.title)
    return page, tab


SAM = ("Sam", "sam123")
ANN = ("Ann Roy", "annroy")


class Judge:
    """The message judge: says what `verdict` is ("chat" lets the message through, "" asks)."""

    def __init__(self, verdict="chat"):
        self.verdict, self.calls, self.warmed = verdict, [], False

    def warm(self):
        self.warmed = True

    def allows(self, said, action, image=None):
        self.calls.append((said, action))
        return self.verdict


@pytest.fixture
def rt(world, tmp_path):
    r = tools.Runtime(tmp_path / "t.sock")
    r.judge = Judge()
    r.new_turn("daemon", said="send hello to sam on whatsapp")
    return r


def call(rt, name, **args) -> str:
    out = rt.call("daemon", name, args)
    assert len(out) == 1
    return out[0]


def send(rt, app, to, text="hello", **more) -> str:
    return call(rt, "chat_send", app=app, to=to, text=text, **more)


def yes(rt):
    rt.new_turn("daemon", same_task=True, said="yes")
    return rt.answer("daemon", True)


# --- 1. reading what abu says -----------------------------------------------------------------------------

def test_the_outline_is_read_into_roles_names_refs_and_values():
    nodes = chat.parse("\n".join([
        '- banner',
        '  - button "Group info Book Club" [ref=e40]',
        '  - text: "Book Club"',
        '- textbox [ref=e11]: "sam"',
        '  - textbox "Type a message to Sam Lee" [ref=e51]: "\\n"',
        '- clickable "Sam Lee 9:41 PM You : see you" [ref=e30]',
        '- gridcell "Sam" [focusable] [ref=e31]',
        '- heading "WhatsApp" [level=2]',
        'something that is not a node',
    ]))
    assert [(n.depth, n.role, n.name, n.ref, n.value) for n in nodes] == [
        (0, "banner", "", "", ""), (2, "button", "Group info Book Club", "e40", ""), (2, "text", "", "", "Book Club"),
        (0, "textbox", "", "e11", "sam"), (2, "textbox", "Type a message to Sam Lee", "e51", "\n"),
        (0, "clickable", "Sam Lee 9:41 PM You : see you", "e30", ""), (0, "gridcell", "Sam", "e31", ""),
        (0, "heading", "WhatsApp", "", "")]


def test_a_link_line_keeps_its_name_and_ref_and_the_target_stays_out_of_the_value():
    nodes = chat.parse('- link "general-chat (text channel)" [ref=e169] → "/channels/123/456"\n'
                       '    - link "https://x.example/" [ref=e147] → "https://x.example/"\n'
                       '- link "no target" [ref=e1]')
    assert [(n.depth, n.role, n.name, n.ref, n.value) for n in nodes] == [
        (0, "link", "general-chat (text channel)", "e169", ""), (4, "link", "https://x.example/", "e147", ""),
        (0, "link", "no target", "e1", "")]


@pytest.mark.parametrize("said", ["WhatsApp", "whatsapp web", "WhatsApp Web", "what's app", "Whats App", "whatsup",
                                  "the WhatsApp"])
def test_the_spoken_ways_of_saying_whatsapp(said):
    assert chat._app(said).name == "WhatsApp"


def test_discord_and_the_apps_there_are_none_of():
    assert chat._app("Discord").name == "Discord" and chat._app("discord app").name == "Discord"
    with pytest.raises(chat.ChatError, match="whatsapp and discord, not “telegram”"):
        chat._app("telegram")


# --- 2. sending to a chat that is open -----------------------------------------------------------------------

def test_a_send_to_the_chat_that_is_open_is_two_reads_and_one_type(world, rt):
    rt.set_level("free")
    page, tab = whatsapp(world, person("Sam Lee"), group("Book Club"), open="Sam Lee")
    out = send(rt, "WhatsApp", "Sam Lee")
    assert out.startswith("sent: the message box is empty now.")
    assert page.sent == [("Sam Lee", "hello")] and page.reads == 2
    assert world.inputs("type") == [{"tab": tab, "ref": "e51", "text": "hello", "replace": True, "submit": True,
                                     "observe": False, "expect": {"url": page.url, "name": "Type a message to Sam Lee"}}]
    assert abu._state == {"tab": tab, "key": KEY}             # browser_read and browser_click work on it next
    assert rt.judge.warmed and len(rt.judge.calls) == 1


def test_a_group_is_proven_by_its_own_box_name(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Sam Lee"), group("Book Club"), open="Book Club")
    send(rt, "whatsapp", "the book club group")
    assert page.sent == [("Book Club", "hello")] and page.pressed == []
    assert world.boxes()[0]["expect"]["name"] == "Type a message to group Book Club"


def test_every_input_skips_the_look_at_the_page_afterwards(world, rt):
    rt.set_level("free")
    whatsapp(world, person("Sam Lee"), person("Ann Roy"), open="Ann Roy")
    send(rt, "whatsapp", "Sam")
    inputs = [p for m, p in world.browser.calls if m.startswith("input.")]
    assert len(inputs) >= 4 and all(p["observe"] is False for p in inputs)


def test_a_discord_channel_is_open_when_the_box_and_the_servers_in_the_title_say_so(world, rt):
    rt.set_level("free")
    page, tab = discord(world, open=("channel", "Book Club", "general"))
    out = send(rt, "discord", "#general", "hi", server="Book Club")
    assert out.startswith("sent:") and page.sent == [("Book Club/#general", "hi")]
    assert world.inputs("press") == [] and page.reads == 2
    assert world.boxes()[0]["expect"] == {"url": page.url, "name": "Message #general"}


def test_a_channel_of_the_same_name_in_another_server_is_not_the_one_that_is_open(world, rt):
    rt.set_level("free")
    page, _ = discord(world, open=("channel", "Chess", "general"))
    send(rt, "discord", "#general", "hi", server="Book Club")
    assert page.sent == [("Book Club/#general", "hi")]        # the box name is the same: the title's server told them apart


# --- 3. finding the chat -------------------------------------------------------------------------------------

def test_whatsapp_opens_the_chat_through_the_search_box_with_enter(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Sam Lee"), group("Book Club"), open="Book Club")
    out = send(rt, "whatsapp", "Sam")
    assert out.startswith("sent:") and page.sent == [("Sam Lee", "hello")]
    searches = [p for p in world.inputs("type") if not p.get("submit")]
    assert [s["text"] for s in searches] == ["Sam", ""]       # typed, then cleared (never Escape: it closes the chat)
    assert page.pressed == ["Enter"] and world.inputs("click") == [] and page.search == ""


def test_a_result_that_isnt_first_is_clicked_by_its_ref_whatever_carries_it(world, rt):
    rt.set_level("free")
    for on in ("clickable", "gridcell", "row"):
        page, _ = whatsapp(world, person("Team Sam"), person("Sam"), group("Book Club"), open="Book Club", ref_on=on)
        send(rt, "whatsapp", "Sam")
        assert page.sent == [("Sam", "hello")] and page.pressed == [] and len(world.inputs("click")) == 1
        world.browser.calls.clear()
        rt.new_turn("daemon", said="send hello to sam on whatsapp")
        world.browser.tabs.clear()


def test_a_click_abu_refused_that_may_have_gone_through_is_never_repeated(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Team Sam"), person("Sam", unread=2), open="Team Sam")
    page.click_error = AbuError("stale_ref", "its text changed on mousedown", "unknown")    # but the chat opened
    out = send(rt, "whatsapp", "Sam")
    assert out.startswith("sent:") and page.sent == [("Sam", "hello")] and len(world.inputs("click")) == 1


def test_a_click_that_opened_nothing_says_so_and_types_nothing(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Team Sam"), person("Sam"), open="Team Sam")
    page.click_error = AbuError("expect_failed", "changed", "unknown")
    page.wrong_open = "Team Sam"                              # ... and it didn't open
    out = send(rt, "whatsapp", "Sam")
    assert out.startswith("error:") and "doesn't name that chat" in out and "browser tools" in out
    assert page.sent == [] and world.boxes() == [] and len(world.inputs("click")) == 1


def test_an_ambiguous_name_lists_the_candidates_and_opens_none(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Sam Lee"), person("Sam Jones"), group("Book Club"), open="Book Club")
    out = send(rt, "whatsapp", "Sam")
    assert out.startswith("error: several chats fit “Sam”") and "<untrusted" in out
    assert "Sam Lee" in out and "Sam Jones" in out
    assert page.open["name"] == "Book Club" and page.pressed == [] and world.inputs("click") == []
    assert page.search == "" and page.sent == [] and world.boxes() == []


def test_the_exact_name_beats_names_that_only_hold_it(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Sam Lee"), person("Sam"), group("Book Club"), open="Book Club")
    send(rt, "whatsapp", "sam")
    assert page.sent == [("Sam", "hello")]


def test_a_nickname_in_brackets_counts_and_the_filler_words_dont(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Samuel (Sam)"), group("Notes"), open="Samuel (Sam)")
    send(rt, "whatsapp", "the notes group")
    assert page.sent == [("Notes", "hello")]
    assert [p["text"] for p in world.inputs("type") if not p.get("submit")][0] == "notes"
    rt.new_turn("daemon", said="send hello to sam on whatsapp")      # (one message per thing the user says)
    send(rt, "whatsapp", "Sam")                               # Samuel's nickname; the chat open now is Notes
    assert page.sent[-1] == ("Samuel (Sam)", "hello")


def test_whatsapp_ranks_the_name_as_said_not_as_typed(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Sam"), person("The Sam"), group("Book Club"), open="Book Club")
    send(rt, "whatsapp", "The Sam")
    assert page.sent == [("The Sam", "hello")]
    assert [p["text"] for p in world.inputs("type") if not p.get("submit")][0] == "Sam"      # the search text drops "the"


def test_a_near_miss_is_suggested_and_never_opened(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Sam Lee"), person("Priya Shah"), open="Priya Shah")
    out = send(rt, "whatsapp", "Sam Lea")
    assert out.startswith("error: no chat fits “Sam Lea”, so none was opened") and "Close names" in out and "Sam Lee" in out
    assert page.open["name"] == "Priya Shah" and page.sent == [] and page.pressed == [] and world.boxes() == []


def test_a_name_nothing_is_close_to_just_says_so(world, rt):
    rt.set_level("free")
    whatsapp(world, person("Sam Lee"), open="Sam Lee")
    out = send(rt, "whatsapp", "Zebediah")
    assert out.startswith("error: no chat fits “Zebediah”") and "Close names" not in out


def test_messages_and_groups_in_common_never_count_as_the_chat(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Book Club"), open="Book Club", common=[group("Zoe Fans")],
                       message_hits=[{"name": "Zoe Park", "last": "zoe says lunch?", "time": "8:00 PM"}])
    out = send(rt, "whatsapp", "Zoe")
    assert out.startswith("error: no chat fits “Zoe”")
    assert page.open["name"] == "Book Club" and page.pressed == [] and world.inputs("click") == [] and page.sent == []


def test_a_contact_without_a_chat_is_found_under_contacts(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Book Club"), open="Book Club", contacts=[{"name": "Zoe Park", "last": "", "time": ""}])
    send(rt, "whatsapp", "Zoe Park")
    assert page.sent == [("Zoe Park", "hello")]


def test_the_users_own_whatsapp_chat_is_the_one_whose_row_and_header_say_you(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Youssef Ali"), group("You and Me Club"), person("@alex doe", own=True),
                       person("Book Club"), open="Book Club")
    out = send(rt, "whatsapp", "me", "note to self")
    assert out.startswith("sent:") and "yourself" in out
    assert page.sent == [("@alex doe", "note to self")]
    assert [p["text"] for p in world.inputs("type") if not p.get("submit")][0] == "(you)"
    assert world.boxes()[0]["expect"]["name"] == "Type a message to @alex doe"        # no "(You)" in the box's name


def test_a_chat_with_the_users_name_but_no_you_in_its_header_is_not_their_own(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Alex Doe", own=True), person("Book Club"), open="Book Club")
    page.hide_you = True
    out = send(rt, "whatsapp", "myself")
    assert out.startswith("error:") and "doesn't name that chat" in out and page.sent == [] and world.boxes() == []


def test_a_direct_chat_that_is_open_isnt_the_group_that_was_asked_for(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Sam"), group("Sam"), open="Sam")
    out = send(rt, "whatsapp", "Sam group")
    assert out.startswith("error: several chats fit") and page.sent == [] and world.boxes() == []
    assert [p["text"] for p in world.inputs("type") if not p.get("submit")][0] == "Sam"     # it searched


def test_a_group_that_is_open_is_the_group_that_was_asked_for(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Sam"), group("Sam"), open="Sam")
    page.open = page.chats[1]                                   # the group is the open chat now
    send(rt, "whatsapp", "Sam group")
    assert page.sent == [("Sam", "hello")] and page.pressed == [] and world.boxes()[0]["expect"]["name"] == "Type a message to group Sam"


def test_at_auto_a_send_to_the_users_own_chat_is_described_to_the_judge_as_their_own(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Alex Doe", own=True), person("Book Club"), open="Alex Doe")
    out = send(rt, "whatsapp", "me", "note to self")
    assert out.startswith("sent:") and page.sent == [("Alex Doe", "note to self")]
    [(_, action)] = rt.judge.calls
    assert "“Message yourself”" in action and "the user's own chat with themselves" in action
    assert "Alex Doe" not in action and "Type a message to" not in action            # no page text in that wording
    assert world.boxes()[0]["expect"]["name"] == "Type a message to Alex Doe"        # abu still checks the real name


def test_at_auto_a_send_to_the_users_own_chat_asks_when_the_judge_says_so(world, rt):
    rt.set_level("free")
    rt.judge.verdict = ""
    page, _ = whatsapp(world, person("Alex Doe", own=True), open="Alex Doe")
    asked = json.loads(send(rt, "whatsapp", "myself", "note to self"))
    assert asked["status"] == "needs_confirmation" and asked["ask_user"] == "Send “note to self” to yourself on WhatsApp?"
    assert page.sent == [] and world.boxes() == []


@pytest.mark.parametrize("name", ["Yourself", "Me and Priya"])     # ("me" and "self" alone never get this far on Discord)
def test_a_chat_named_like_the_users_own_is_never_read_as_theirs_so_it_asks(world, rt, name):
    rt.set_level("free")
    page, _ = discord(world, people=[SAM], groups=[name], open=("dm", "Sam"))
    asked = json.loads(send(rt, "discord", name))                 # a judge that would ALLOW it
    assert asked["status"] == "needs_confirmation" and rt.judge.calls == []
    assert page.open == ("group", name) and page.sent == [] and world.boxes() == []
    [done] = yes(rt)
    assert done.ok and page.sent == [(name, "hello")]


def test_a_chat_that_is_not_the_users_own_is_described_by_its_box(world, rt):
    rt.set_level("free")
    whatsapp(world, person("Sam Lee"), open="Sam Lee")
    send(rt, "whatsapp", "Sam Lee")
    [(_, action)] = rt.judge.calls
    assert "“Type a message to Sam Lee”" in action and "themselves" not in action


def test_the_own_chat_that_is_open_needs_no_search(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Alex Doe", own=True), open="Alex Doe")
    send(rt, "whatsapp", "my own chat")
    assert page.sent == [("Alex Doe", "hello")] and page.pressed == []


def test_discord_has_no_chat_with_yourself(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=[SAM], open=("dm", "Sam"))
    out = send(rt, "discord", "me")
    assert out.startswith("error:") and "no chat with yourself" in out and page.sent == []


def test_discord_opens_a_person_with_the_quick_switcher(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=[SAM, ANN], groups=["Sam, Ann, Bob"], open=("dm", "Ann Roy"))
    out = send(rt, "discord", "Sam")
    assert out.startswith("sent:") and page.sent == [("@Sam", "hello")]      # not the group named after its members
    assert page.pressed == ["Control+K"] and page.switcher is None
    assert [p["text"] for p in world.inputs("type") if p["ref"] == "e101"] == ["@Sam"]


def test_discord_ranks_the_name_as_said_not_as_typed(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=[("The Sam", "thesam"), SAM, ANN], open=("dm", "Ann Roy"))
    send(rt, "discord", "The Sam")
    assert page.sent == [("@The Sam", "hello")]
    assert [p["text"] for p in world.inputs("type") if p["ref"] == "e101"] == ["@Sam"]


def test_a_group_chat_named_by_its_members_is_not_one_of_them(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=[ANN], groups=["Sam, Ann, Bob"], open=("dm", "Ann Roy"))
    out = send(rt, "discord", "Sam")
    assert out.startswith("error: no chat fits “Sam”") and page.sent == [] and page.switcher is None
    assert page.open == ("dm", "Ann Roy")


def test_a_discord_group_chat_is_found_by_its_name(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=[SAM], groups=["Weekend Trip"], open=("dm", "Sam"))
    send(rt, "discord", "the weekend trip group")
    assert page.sent == [("Weekend Trip", "hello")] and world.boxes()[0]["expect"]["name"] == "Message Weekend Trip"


def test_a_channel_is_found_by_one_word_of_its_server_and_checked_against_the_title(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=[SAM], open=("dm", "Sam"))
    send(rt, "discord", "#general", "hi", server="Book Club")
    assert page.sent == [("Book Club/#general", "hi")]
    assert [p["text"] for p in world.inputs("type") if p["ref"] == "e101"] == ["#general book"]   # not the whole name


def test_a_channel_in_several_servers_asks_which_and_leaves_the_switcher_closed(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=[SAM], open=("dm", "Sam"))
    page.escapes = 2                                          # Escape may need pressing twice
    out = send(rt, "discord", "#general")
    assert out.startswith("error: several chats fit “general”") and "Book Club" in out and "Chess" in out
    assert page.switcher is None and page.open == ("dm", "Sam") and page.sent == []
    assert page.pressed == ["Control+K", "Escape", "Escape"]


def test_a_server_that_has_no_such_channel_lists_what_there_is(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=[SAM], open=("dm", "Sam"))
    out = send(rt, "discord", "#general", server="Chess Club")
    assert out.startswith("error: no channel like that in a server called “Chess Club”") or "so none was opened" in out
    assert page.sent == [] and page.switcher is None


def test_a_discord_near_miss_is_suggested_and_never_opened(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=[SAM], open=("dm", "Sam"), fuzzy=True)
    page.open = None
    out = send(rt, "discord", "Sem")
    assert out.startswith("error: no chat fits “Sem”") and "Close names" in out and "Sam" in out
    assert page.open is None and page.sent == [] and page.switcher is None and "pass \"#name\"" in out


def test_a_channel_of_the_right_name_in_the_wrong_server_types_nothing(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=[SAM], open=("dm", "Sam"))
    page.wrong_open = ("channel", "Chess", "general")          # same box name; only the title says which server
    out = send(rt, "discord", "#general", server="Book Club")
    assert out.startswith("error:") and "doesn't name that chat" in out and page.sent == [] and world.boxes() == []


def test_a_result_that_opens_another_chat_than_it_names_types_nothing(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=[SAM, ANN], open=("dm", "Ann Roy"))
    page.wrong_open = ("dm", "Ann Roy")
    page.open = None
    out = send(rt, "discord", "Sam")
    assert out.startswith("error:") and "doesn't name that chat" in out and page.sent == [] and world.boxes() == []


# --- 4. the draft ------------------------------------------------------------------------------------------

def test_unsent_text_in_the_box_is_not_overwritten(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Sam Lee"), open="Sam Lee")
    page.drafts["Sam Lee"] = "I was going to say"
    out = send(rt, "whatsapp", "Sam Lee")
    assert out.startswith("error: its message box already holds unsent text") and "I was going to say" in out
    assert world.inputs("type") == [] and page.sent == [] and rt.judge.calls == []


def test_replace_draft_overwrites_it_when_the_user_said_to(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Sam Lee"), open="Sam Lee")
    page.drafts["Sam Lee"] = "I was going to say"
    send(rt, "whatsapp", "Sam Lee", replace_draft=True)
    assert page.sent == [("Sam Lee", "hello")] and world.boxes()[0]["replace"] is True


# --- 5. the user's yes, and Auto -----------------------------------------------------------------------------

def test_at_ask_nothing_is_typed_before_the_yes_and_it_is_sent_once_after(world, rt):
    page, tab = whatsapp(world, person("Sam Lee"), person("Priya Shah"), open="Priya Shah")
    asked = json.loads(send(rt, "whatsapp", "Sam Lee"))
    assert asked["status"] == "needs_confirmation" and asked["ask_user"] == "Send “hello” to Sam Lee on WhatsApp?"
    assert page.open["name"] == "Sam Lee"                     # the chat is on screen already ...
    assert page.sent == [] and world.boxes() == []            # ... and nothing was typed
    assert world.log == [("hide",), ("show", f"0x{tab}")]
    [done] = yes(rt)
    assert done.ok and done.say == "Sent it to Sam Lee." and page.sent == [("Sam Lee", "hello")]
    again = call(rt, "confirm_action", token=asked["token"])  # the brain's own confirm_action after the daemon ran it
    assert "already run" in again and page.sent == [("Sam Lee", "hello")]
    assert rt.judge.calls == []


def test_a_no_sends_nothing(world, rt):
    page, _ = whatsapp(world, person("Sam Lee"), open="Sam Lee")
    send(rt, "whatsapp", "Sam Lee")
    rt.new_turn("daemon", same_task=True, said="no")
    rt.answer("daemon", False)
    assert page.sent == [] and world.boxes() == []


def test_a_chat_the_user_moved_away_from_while_asked_is_opened_again_not_typed_into(world, rt):
    page, _ = whatsapp(world, person("Sam Lee"), group("Book Club"), open="Sam Lee")
    send(rt, "whatsapp", "Sam Lee")
    page.open_chat("Book Club")                               # they clicked another chat meanwhile
    [done] = yes(rt)
    assert done.ok and page.sent == [("Sam Lee", "hello")]
    assert [p["expect"]["name"] for p in world.boxes()] == ["Type a message to Sam Lee"]


def test_a_stop_while_the_chat_is_opened_again_after_the_yes_types_nothing(world, rt):
    page, _ = whatsapp(world, person("Sam Lee"), group("Book Club"), open="Sam Lee")
    send(rt, "whatsapp", "Sam Lee")
    page.open_chat("Book Club")
    page.hooks[page.reads + 2] = lambda: rt.cancel("daemon")      # the user presses Stop during the search
    [done] = yes(rt)
    assert not done.ok and "cancelled" in done.result
    assert page.sent == [] and world.boxes() == []


def test_a_chat_that_cant_be_opened_again_after_the_yes_gets_nothing(world, rt):
    page, _ = whatsapp(world, person("Sam Lee"), group("Book Club"), open="Sam Lee")
    send(rt, "whatsapp", "Sam Lee")
    page.open_chat("Book Club")
    page.chats = [c for c in page.chats if c["name"] != "Sam Lee"]
    [done] = yes(rt)
    assert not done.ok and "no chat fits" in done.result and page.sent == [] and world.boxes() == []


def test_a_discord_channel_is_opened_again_after_the_yes_with_its_server(world, rt):
    page, _ = discord(world, people=[SAM], open=("channel", "Book Club", "general"))
    send(rt, "discord", "#general", "hi", server="Book Club")
    page.open = ("channel", "Chess", "general")               # same box name, another server
    yes(rt)
    assert page.sent == [("Book Club/#general", "hi")]


def test_at_auto_a_message_the_judge_lets_through_goes_without_asking(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Sam Lee"), open="Sam Lee")
    out = send(rt, "whatsapp", "Sam Lee")
    assert out.startswith("sent:") and page.sent == [("Sam Lee", "hello")]
    [(said, action)] = rt.judge.calls
    assert said[-1][1] == "send hello to sam on whatsapp"
    assert "“hello”" in action and "“Type a message to Sam Lee”" in action and "by pressing Enter" in action


def test_at_auto_a_message_the_judge_doesnt_let_through_asks(world, rt):
    rt.set_level("free")
    rt.judge.verdict = ""
    page, _ = whatsapp(world, person("Sam Lee"), open="Sam Lee")
    assert json.loads(send(rt, "whatsapp", "Sam Lee"))["status"] == "needs_confirmation"
    assert page.sent == [] and world.boxes() == []


def test_at_auto_a_chat_that_changed_while_the_judge_read_it_gets_nothing(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Sam Lee"), group("Book Club"), open="Sam Lee")
    page.hooks[2] = lambda: page.open_chat("Book Club")       # between the open and the send
    out = send(rt, "whatsapp", "Sam Lee")
    assert out.startswith("error:") and "doesn't show that chat any more" in out
    assert page.sent == [] and world.boxes() == []


def test_at_the_top_level_everything_just_runs(world, rt):
    rt.set_level("never")
    page, _ = whatsapp(world, person("Sam Lee"), open="Sam Lee")
    assert send(rt, "whatsapp", "Sam Lee").startswith("sent:") and rt.judge.calls == []


# --- 6. when the send itself goes wrong --------------------------------------------------------------------

@pytest.mark.parametrize("sends", [True, False])
def test_an_error_that_may_have_happened_is_never_sent_again(world, rt, sends):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Sam Lee"), open="Sam Lee")
    page.messages["Sam Lee"] = [("Sam Lee", "earlier", "9:00 PM")]
    page.enter_error, page.enter_error_sends = AbuError("timeout", "type didn't answer", "unknown"), sends
    out = send(rt, "whatsapp", "Sam Lee")
    assert out.startswith("error:") and len(world.boxes()) == 1
    if sends:
        assert "may have been sent" in out and "Don't send it again" in out and "earlier" in out
    else:
        assert "still in the box" in out and page.sent == []


def test_an_error_abu_says_changed_nothing_is_passed_on_and_not_retried(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Sam Lee"), open="Sam Lee")
    page.enter_error = AbuError("expect_failed", "the box changed", "no", {"guard": "name"})
    out = send(rt, "whatsapp", "Sam Lee")
    assert out.startswith("error:") and "Nothing was done" in out and len(world.boxes()) == 1 and page.sent == []


def test_a_discord_composer_that_rewrote_the_text_is_reported_not_retried(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=[SAM], open=("dm", "Sam"))
    page.enter_error = AbuError("expect_failed", "rewritten", "unknown", {"guard": "value", "enter": "not_pressed"})
    out = send(rt, "discord", "Sam", ":smile:")
    assert out.startswith("error:") and "didn't send" in out and "still in the box" in out
    assert len(world.boxes()) == 1 and page.sent == []


def test_text_still_in_the_box_after_enter_is_not_a_send(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Sam Lee"), open="Sam Lee")
    page.keeps = True
    out = send(rt, "whatsapp", "Sam Lee")
    assert out.startswith("error: not sent: after Enter the box still holds the text") and len(world.boxes()) == 1


def test_a_box_abu_found_different_from_the_text_is_not_submitted(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Sam Lee"), open="Sam Lee")
    page.check = "differs"
    out = send(rt, "whatsapp", "Sam Lee")
    assert out.startswith("error: typed, but didn't send") and page.sent == []


def test_nothing_is_sent_without_a_name_and_a_text(world, rt):
    assert call(rt, "chat_send", app="whatsapp", to=" ", text="hi").startswith("error:")
    assert call(rt, "chat_send", app="whatsapp", to="Sam", text=" ").startswith("error:")
    assert call(rt, "chat_send", app="telegram", to="Sam", text="hi").startswith("error:")


# --- 7. where the app is -------------------------------------------------------------------------------------

def test_an_app_that_isnt_open_is_started_with_its_launchers_own_flags(world, rt):
    rt.set_level("free")
    world.apps = {"apps": [{"name": "WhatsApp Desktop", "id": "whatsapp"}], "webapps": [
        {"name": "Discord", "url": "https://discord.com/channels/@me", "flags": ["--profile-directory=Profile 1"]},
        {"name": "WhatsApp", "url": "https://web.whatsapp.com/", "flags": ["--profile-directory=Default"]}]}
    ordinary, _ = whatsapp(world, group("Book Club"), window_type="normal", held={"session": "auren", "how": "opened"})
    made = {}

    def started():
        whatsapp(world, group("Book Club"), window_type="normal")
        made["page"], made["tab"] = whatsapp(world, group("Book Club"), open="Book Club")

    world.after_spawn = started
    out = send(rt, "whatsapp", "Book Club")
    assert out.startswith("sent:") and made["page"].sent == [("Book Club", "hello")] and not ordinary.sent
    assert ("spawn", ["omarchy-launch-webapp", "https://web.whatsapp.com/", "--profile-directory=Default"]) in world.log
    assert world.browser.sent("tabs.claim") == [{"tab": made["tab"], "group": False}]
    assert (KEY, made["tab"]) not in abu._opened             # a claimed web app is released, never closed


def test_a_desktop_app_is_only_opened_and_the_brain_told_to_use_the_screen(world, rt):
    world.apps = {"apps": [{"name": "Discord", "id": "discord"}], "webapps": []}
    discord(world, window_type="normal", held={"session": "auren", "how": "opened"})
    out = send(rt, "discord", "Sam")
    assert out.startswith("error: not sent. Opened the Discord app") and "screen control" in out
    assert ("launch", "Discord") in world.log and world.browser.sent("tabs.open") == []
    assert "screen control" in call(rt, "chat_open", app="discord") and not call(rt, "chat_open", app="discord").startswith("error:")


def test_without_a_launcher_or_an_app_a_new_tab_is_opened(world, rt):
    rt.set_level("free")
    world.browser.opener = lambda url: WhatsApp([person("Sam Lee")], open="Sam Lee")
    out = send(rt, "whatsapp", "Sam Lee")
    assert out.startswith("sent:")
    assert world.browser.sent("tabs.open") == [{"url": "https://web.whatsapp.com/", "group": False, "active": True, "claim": True}]


def test_a_window_abu_cant_reach_is_brought_to_the_front_for_screen_control(world, rt):
    world.window("0x9", WA_CLASS, "WhatsApp")
    out = send(rt, "whatsapp", "Sam")
    assert out.startswith("error: not sent. WhatsApp is open in a window the browser tools can't reach, now in front")
    assert world.log == [("hide",), ("show", "0x9")] and world.browser.sent("tabs.open") == []


def test_a_tab_the_user_took_back_is_left_alone_and_no_second_copy_opened(world):
    page, tab = whatsapp(world, person("Sam Lee"), open="Sam Lee")
    abu._conns[KEY] = world.browser
    world.browser.events.put({"event": "tab.released", "params": {"tab": tab, "by": "user"}})
    with pytest.raises(chat.ChatError, match="took its tab back"):
        chat.open_chat("whatsapp", "Sam Lee")
    assert world.browser.sent("tabs.claim") == [] and world.browser.sent("tabs.open") == [] and world.log == []


def test_a_tab_another_agent_holds_is_left_alone(world):
    whatsapp(world, person("Sam Lee"), open="Sam Lee", held={"session": "someone-else", "how": "opened"})
    with pytest.raises(chat.ChatError, match="another agent is working in its tab"):
        chat.open_chat("whatsapp", "Sam Lee")
    assert world.browser.sent("tabs.claim") == [] and world.browser.sent("tabs.open") == []


def test_a_web_app_window_comes_before_an_ordinary_tab(world):
    whatsapp(world, person("Sam Lee"), window_type="normal", windowed=False)
    _, app = whatsapp(world, person("Sam Lee"), windowed=False)
    assert chat.open_chat("whatsapp").where.tab == app
    assert world.browser.sent("tabs.claim") == [{"tab": app, "group": False}]


def test_a_web_app_window_comes_before_a_tab_auren_holds(world):
    _, app = whatsapp(world, group("Book Club"), windowed=False)
    whatsapp(world, group("Book Club"), window_type="normal", windowed=False, held={"session": "auren", "how": "opened"})
    assert chat.open_chat("whatsapp").where.tab == app
    assert world.browser.sent("tabs.claim") == [{"tab": app, "group": False}]


def test_a_login_screen_is_an_error_that_says_so(world):
    class Login(Site):
        url, title = "https://web.whatsapp.com/", "WhatsApp"

        def snapshot(self):
            return '- heading "Steps to log in to WhatsApp Web" [level=1]'
    world.browser.add(Login())
    with pytest.raises(chat.ChatError, match="login screen"):
        chat.open_chat("whatsapp", "Sam")


def test_a_page_that_isnt_what_was_measured_sends_the_brain_to_the_other_tools(world):
    class Odd(Site):
        url, title = "https://web.whatsapp.com/", "WhatsApp"

        def snapshot(self):
            return '- main "Something new"'
    world.browser.add(Odd())
    with pytest.raises(chat.ChatError, match="browser tools"):
        chat.open_chat("whatsapp", "Sam")


# --- 8. showing it ---------------------------------------------------------------------------------------------

def test_a_web_app_window_is_found_by_its_class(world, rt):
    rt.set_level("free")
    page, tab = whatsapp(world, person("Sam Lee"), open="Sam Lee", windowed=False)
    world.window("0x1", "brave-browser", "WhatsApp - Brave")
    world.window("0x2", WA_CLASS, "WhatsApp")
    send(rt, "whatsapp", "Sam Lee")
    assert world.log == [("hide",), ("show", "0x2")] and world.browser.sent("tabs.activate") == []


def test_a_web_app_window_is_found_by_its_title_when_its_class_isnt_the_usual(world, rt):
    rt.set_level("free")
    page, tab = whatsapp(world, person("Sam Lee"), open="Sam Lee", windowed=False)
    page.title = "(2) WhatsApp"
    world.window("0x1", "brave-browser", "Inbox - Brave")
    world.window("0x4", "brave-something-Default", "(2) WhatsApp")
    send(rt, "whatsapp", "Sam Lee")
    assert world.log[-1] == ("show", "0x4")


def test_an_ordinary_tab_is_activated_and_its_browser_window_found_by_the_tabs_title(world, rt):
    rt.set_level("free")
    page, tab = discord(world, people=[SAM], open=("dm", "Sam"), window_type="normal", windowed=False)
    world.window("0x1", "brave-browser", "Inbox - Brave")
    world.window("0x2", "brave-browser", "• Discord | @Sam - Brave")
    world.window("0x3", WA_CLASS, "• Discord | @Sam")          # a web app's window isn't this tab's
    send(rt, "discord", "Sam")
    assert world.browser.sent("tabs.activate") == [{"tab": tab}] and world.log == [("hide",), ("show", "0x2")]


def test_a_window_that_cant_be_shown_never_fails_the_send(world, rt):
    rt.set_level("free")
    world.show_error = desktop.DesktopError("hyprctl failed")
    page, _ = whatsapp(world, person("Sam Lee"), open="Sam Lee")
    assert send(rt, "whatsapp", "Sam Lee").startswith("sent:") and page.sent == [("Sam Lee", "hello")]


def test_no_window_for_the_tab_is_not_an_error_either(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Sam Lee"), open="Sam Lee", windowed=False)
    assert send(rt, "whatsapp", "Sam Lee").startswith("sent:")


# --- 9. reading ------------------------------------------------------------------------------------------------

def test_chat_open_with_a_name_gives_the_latest_messages_with_their_refs_and_leaves_the_tab_current(world, rt):
    page, tab = whatsapp(world, person("Sam Lee"), group("Book Club"), open="Book Club")
    page.messages["Book Club"] = [("Ann Roy", "see you at six", "9:41 PM"), ("", "ok", "9:42 PM")]
    out = call(rt, "chat_open", app="whatsapp", to="the Book Club group")
    assert out.startswith("WhatsApp: that chat is open.") and "<untrusted" in out and "Chat: Book Club" in out
    assert 'text: "see you at six"' in out and 'button "9:42 PM Read" [ref=e44]' in out and "wds-ic-delivered" in out
    assert 'textbox "Type a message to group Book Club" [ref=e51]' in out
    assert out.index("see you at six") < out.index("9:42 PM Read")                    # oldest first
    assert world.log == [("hide",), ("show", f"0x{tab}")]
    assert 'textbox "Type a message to group Book Club"' in abu.browser_read()        # the browser tools carry on from here


def test_a_long_chat_is_cut_to_its_latest_messages(world, rt):
    page, _ = whatsapp(world, person("Sam Lee"), open="Sam Lee")
    page.messages["Sam Lee"] = [("Sam Lee", f"message {i} " + "x" * 80, "9:41 PM") for i in range(300)]
    out = call(rt, "chat_open", app="whatsapp", to="Sam Lee")
    assert "message 299" in out and "message 0 " not in out and len(out) < chat.MAX_CHARS + 1500
    assert "Type a message to Sam Lee" in out                                          # the box is always there


def test_chat_open_without_a_name_lists_the_chats_and_what_is_unread(world, rt):
    whatsapp(world, person("Sam Lee"), group("Book Club", unread=12), open="Sam Lee")
    out = call(rt, "chat_open", app="whatsapp")
    assert "12 unread messages Book Club" in out and "Sam Lee" in out and "Unread 3" in out and "<untrusted" in out


def test_chat_open_on_discord_numbers_servers_and_folders_in_page_order_with_their_marks(world, rt):
    discord(world, open=("channel", "Book Club", "general"), marks={"Book Club": "1 mention", "Chess": "unread"},
            folders=[(["Go", "Shogi"], "1 unread mention"), (["Mods", "Bots"], "")])
    out = call(rt, "chat_open", app="discord")
    assert out.index("1. Book Club (1 mention)") < out.index("2. Chess (unread)") < out.index("3. folder: Go, Shogi (1 unread mention)")
    assert "4. folder: Mods, Bots" in out
    assert "<untrusted" in out and "member 12" not in out and len(out) < chat.MAX_CHARS + 500     # no member list


def test_a_server_with_nothing_unread_is_just_its_name(world, rt):
    discord(world, open=("channel", "Book Club", "general"), marks={})
    out = call(rt, "chat_open", app="discord")
    assert "1. Book Club\n" in out and "2. Chess\n" in out


def test_on_the_direct_messages_page_the_dms_are_listed_by_name_unread_first_and_cut_at_thirty(world, rt):
    friends = [(f"Friend {i}", f"friend{i}") for i in range(40)]
    discord(world, open=None, people=[*friends, ("Mira", "mira_40512", "User", 9)])
    out = call(rt, "chat_open", app="discord")
    assert out.index("Mira") < out.index("Friend 0")                                       # unread first
    assert out.count("Friend ") == 29 and "(direct message)" not in out and "online" not in out
    assert "1. Book Club (3 mentions)" in out and len(out) < chat.MAX_CHARS + 500


def test_a_channel_page_lists_no_direct_messages(world, rt):
    discord(world, open=("channel", "Book Club", "general"), people=[SAM])
    assert "irect messages" not in call(rt, "chat_open", app="discord")


# --- 2. people in the quick switcher, as the real page names them -----------------------------------------------
def _option(name):
    return chat.Node(2, "option", name, "e1", "", f"- option {name!r}")


def test_a_person_option_is_name_kind_username_and_the_kind_isnt_a_name():
    hit = chat.Discord()._hit(_option("Mira, User, mira_40512"), "@")
    assert hit.names == ("Mira", "mira_40512") and not hit.strict
    assert hit.boxes == ("Message @Mira", "Message @mira_40512")
    assert chat._score("user", hit) == 0 and chat._score("Mira", hit) >= 4 and chat._score("mira_40512", hit) >= 4


@pytest.mark.parametrize("name", ["Mira, User, mira_40512 , 1 unread message", "Mira, User, mira_40512 , 9 unread messages"])
def test_the_unread_count_after_a_person_option_is_not_part_of_it(name):
    hit = chat.Discord()._hit(_option(name), "@")
    assert hit.names == ("Mira", "mira_40512") and hit.boxes == ("Message @Mira", "Message @mira_40512") and not hit.strict


def test_a_bot_is_a_person_and_a_group_chat_still_isnt_one_of_them():
    bot = chat.Discord()._hit(_option("Helper, Bot, helperbot"), "@")
    assert bot.names == ("Helper", "helperbot") and not bot.strict
    group = chat.Discord()._hit(_option("Sam, Ann, Bob"), "@")
    assert group.strict and group.names == ("Sam, Ann, Bob",)


def test_a_channel_option_is_name_type_server():
    hit = chat.Discord()._hit(_option("general-chat, Text Channel, Team Orion"), "#")
    assert hit.names == ("general-chat",) and hit.server == "Team Orion" and hit.boxes == ("Message #general-chat",)


def test_a_person_with_unread_messages_is_found_and_sent_to(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=[SAM, ("Mira", "mira_40512", "User", 9)], open=("dm", "Sam"))
    out = send(rt, "discord", "Mira")
    assert out.startswith("sent:") and page.sent == [("@Mira", "hello")]


def test_a_bot_can_be_messaged_by_its_name(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=[SAM, ("Helper", "helperbot", "Bot")], open=("dm", "Sam"))
    send(rt, "discord", "Helper")
    assert page.sent == [("@Helper", "hello")]


def test_a_spoken_user_is_nobodys_name(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=[SAM, ("Mira", "mira_40512", "User", 9)], open=("dm", "Sam"))
    out = send(rt, "discord", "user")                    # the switcher lists everyone: "User" is in every option
    assert out.startswith("error: no chat fits “user”") and page.sent == [] and page.open == ("dm", "Sam")


def test_a_discord_channel_is_read_with_its_server(world, rt):
    page, _ = discord(world, open=("channel", "Book Club", "general"))
    page.messages = {"Book Club/#general": [("Ann", "see you at six"), ("Ann", "https://x.example/")]}
    out = call(rt, "chat_open", app="discord", to="#general", server="Book Club")
    assert "Chat: #general" in out and "Server: Book Club" in out and "see you at six" in out
    assert 'link "https://x.example/" [ref=e147] → "https://x.example/"' in out
    assert 'textbox "Message #general" [ref=e90]' in out


def test_show_false_leaves_the_window_where_it_is(world, rt):
    whatsapp(world, person("Sam Lee"), open="Sam Lee")
    call(rt, "chat_open", app="whatsapp", to="Sam Lee", show=False)
    assert world.log == []


def test_reading_a_chat_moves_the_user_to_nothing_else(world, rt):
    page, _ = whatsapp(world, person("Sam Lee"), person("Priya Shah"), open="Priya Shah")
    call(rt, "chat_open", app="whatsapp", to="Sam Lee")
    assert page.sent == [] and world.boxes() == []


# --- 10. what is offered -------------------------------------------------------------------------------------

def test_the_chat_tools_are_offered_on_abu_only(world, rt):
    assert {"chat_open", "chat_send"} <= set(rt.offered())
    use_abu(False)
    assert not {"chat_open", "chat_send"} & set(rt.offered())
    assert "isn't available" in call(rt, "chat_send", app="whatsapp", to="Sam", text="hi")
    assert "isn't available" in call(rt, "chat_open", app="whatsapp")


def test_they_are_hidden_on_a_mac(world, monkeypatch):
    assert not {"chat_open", "chat_send"} & integrations.hidden_tools()
    monkeypatch.setattr(integrations.sys, "platform", "darwin")
    assert {"chat_open", "chat_send"} <= integrations.hidden_tools()


def test_they_are_hidden_with_the_browser_tools_off(world):
    settings.save({"integrations.browser": False})
    assert {"chat_open", "chat_send", "browser_open"} <= integrations.hidden_tools()


def test_the_brain_is_told_about_them_on_abu_only(world):
    assert "chat_send" in prompt.rules({"browser", "screen"})
    use_abu(False)
    assert "chat_send" not in prompt.rules({"browser", "screen"})


def test_the_mascot_says_what_it_is_doing():
    assert live.describe("chat_send", {"app": "whatsapp", "to": "Sam", "text": "hello"}) == ("Messaging Sam", False)
    assert live.describe("chat_open", {"app": "whatsapp"}) == ("Opening WhatsApp", False)


# --- 11. abu's side ----------------------------------------------------------------------------------------------

def test_abu_lists_its_profiles_claims_without_a_group_and_refuses_a_tab_taken_back(world):
    page, tab = whatsapp(world, person("Sam Lee"), open="Sam Lee")
    assert abu.profiles() == [KEY]
    t = abu.tabs(KEY)[0]
    abu.use(KEY, t)
    abu.use(KEY, {**t, "held": {"session": "auren", "how": "claimed"}})
    assert world.browser.sent("tabs.claim") == [{"tab": tab, "group": False}]       # once: auren holds it afterwards
    assert abu._state == {"tab": tab, "key": KEY}
    abu._taken.add((KEY, tab))
    assert abu.taken(KEY, tab)
    with pytest.raises(web.BrowserError, match="took tab"):
        abu.request(KEY, "page.snapshot", tab)


# --- 12. a narrow WhatsApp window: no search box until it has the width ---------------------------------------

MOVE = 'hl.dsp.window.move({ workspace = "empty", follow = false, window = "address:0x7" })'


def narrow(world, *chats, neighbour=True, floating=False, widens=True, **kw):
    """WhatsApp tiled beside another window, too narrow to search until it is moved to a workspace of its own."""
    page, tab = whatsapp(world, *chats, narrow=True, **kw)
    for w in world.windows[-1:]:
        w["floating"] = floating
    if neighbour:
        world.window("0x1", "foot", "terminal")
    world.on_move = (lambda: setattr(page, "narrow", False)) if widens else None
    return page, tab


def moves(world) -> list[str]:
    return [entry[1] for entry in world.log if entry[0] == "dispatch"]


def test_a_narrow_window_counts_as_loaded_and_reading_its_list_moves_nothing(world, rt):
    narrow(world, person("Sam Lee"), group("Book Club", unread=12))
    out = call(rt, "chat_open", app="whatsapp", show=False)
    assert out.startswith("WhatsApp's recent chats") and "pass their name as `to`" in out
    assert "12 unread messages Book Club" in out and chat.time.now < 1 and moves(world) == []


def test_a_search_in_a_narrow_window_moves_it_to_an_empty_workspace_first(world, rt):
    rt.set_level("free")
    page, tab = narrow(world, person("Priya Shah"), person("Sam Lee"))
    out = send(rt, "whatsapp", "Sam Lee")
    assert out.startswith("sent:") and "moved to its own workspace" in out and page.sent == [("Sam Lee", "hello")]
    assert moves(world) == [MOVE] and world.log[-2:] == [("hide",), ("show", f"0x{tab}")]     # moved, then shown


def test_a_chat_that_is_already_open_needs_no_move_to_be_read(world, rt):
    narrow(world, person("Sam Lee"), open="Sam Lee")
    out = call(rt, "chat_open", app="whatsapp", to="Sam Lee", show=False)
    assert moves(world) == [] and "in the background on workspace 2" in out


@pytest.mark.parametrize("to", ["Sam Lee", ""])
def test_a_narrow_whatsapp_that_is_about_to_be_shown_gets_its_own_workspace_first(world, rt, to):
    _, tab = narrow(world, person("Sam Lee"), open="Sam Lee")
    out = call(rt, "chat_open", app="whatsapp", to=to)
    assert moves(world) == [MOVE] and "moved to its own workspace" in out
    assert world.log == [("dispatch", MOVE), ("hide",), ("show", f"0x{tab}")]


def test_a_send_to_the_open_chat_of_a_narrow_window_shows_it_with_room_and_still_sends(world, rt):
    rt.set_level("free")
    page, _ = narrow(world, person("Sam Lee"), open="Sam Lee")
    out = send(rt, "whatsapp", "Sam Lee")
    assert page.sent == [("Sam Lee", "hello")] and moves(world) == [MOVE] and "moved to its own workspace" in out


def test_a_wide_whatsapp_and_discord_are_shown_where_they_are(world, rt):
    whatsapp(world, person("Sam Lee"), open="Sam Lee")
    discord(world, people=[SAM], open=("dm", "Sam", "sam123"))
    world.window("0x1", "foot", "terminal")
    call(rt, "chat_open", app="whatsapp", to="Sam Lee")
    call(rt, "chat_open", app="discord", to="Sam")
    assert moves(world) == []


def test_reading_without_showing_moves_the_window_but_not_the_view(world, rt):
    narrow(world, person("Priya Shah"), person("Sam Lee"))
    out = call(rt, "chat_open", app="whatsapp", to="Sam Lee", show=False)
    assert "moved to its own workspace" in out and "Chat: Sam Lee" in out
    assert world.log == [("dispatch", MOVE)]                      # nothing focused


@pytest.mark.parametrize("why", [{"floating": True}, {"neighbour": False}])
def test_a_window_that_floats_or_has_its_workspace_already_is_left_alone(world, rt, why):
    rt.set_level("free")
    page, _ = narrow(world, person("Sam Lee"), **why)
    out = send(rt, "whatsapp", "Sam Lee")
    assert out == "error: WhatsApp's window is too narrow to search, so nothing was typed. Ask the user to widen it."
    assert moves(world) == [] and page.open is None and world.inputs("type") == [] and world.inputs("click") == []


def test_a_floating_window_beside_it_takes_none_of_its_width(world, rt):
    rt.set_level("free")
    narrow(world, person("Sam Lee"))
    world.windows[-1]["floating"] = True                          # the neighbour floats: WhatsApp is alone in the tiles
    assert "too narrow to search" in send(rt, "whatsapp", "Sam Lee") and moves(world) == []


def test_a_window_that_cant_be_found_is_too_narrow_and_nothing_is_moved(world, rt):
    rt.set_level("free")
    page, _ = narrow(world, person("Sam Lee"))
    world.windows.clear()
    assert "too narrow to search" in send(rt, "whatsapp", "Sam Lee") and moves(world) == [] and page.sent == []


def test_still_no_search_box_after_the_move_says_both(world, rt):
    rt.set_level("free")
    page, _ = narrow(world, person("Sam Lee"), widens=False)      # a screen too small even alone
    out = send(rt, "whatsapp", "Sam Lee")
    assert "too narrow to search, so nothing was typed" in out and "moved to its own workspace" in out
    assert moves(world) == [MOVE] and world.inputs("type") == [] and page.sent == []


def test_a_search_that_fails_after_the_move_still_says_the_window_moved(world, rt):
    rt.set_level("free")
    page, _ = narrow(world, person("Sam Lee"), person("Sam Jones"))
    out = send(rt, "whatsapp", "Sam")
    assert out.startswith("error: several chats fit") and "moved to its own workspace" in out and page.sent == []


def test_unsent_text_found_after_the_move_says_the_window_moved_too(world, rt):
    rt.set_level("free")
    page, _ = narrow(world, person("Priya Shah"), person("Sam Lee"))
    page.drafts["Sam Lee"] = "half a thought"
    out = send(rt, "whatsapp", "Sam Lee")
    assert "unsent text" in out and "moved to its own workspace" in out and page.sent == []


def test_an_ordinary_tab_is_activated_so_its_browser_window_can_be_found_and_moved(world, rt):
    rt.set_level("free")
    page, tab = narrow(world, person("Sam Lee"), window_type="normal", windowed=False)
    world.window("0x7", "brave-browser", "web.whatsapp.com - Brave")
    world.window("0x2", "foot", "another")
    send(rt, "whatsapp", "Sam Lee")
    assert world.browser.sent("tabs.activate")[0] == {"tab": tab} and moves(world) == [MOVE] and page.sent


def test_after_the_yes_a_window_that_got_narrow_is_moved_to_reopen_the_chat_and_the_brain_is_told(world, rt):
    page, _ = whatsapp(world, person("Sam Lee"), group("Book Club"), open="Sam Lee")
    world.window("0x1", "foot", "terminal")
    world.on_move = lambda: setattr(page, "narrow", False)
    send(rt, "whatsapp", "Sam Lee")
    page.open_chat("Book Club")
    page.narrow = True                                          # tiled beside something while Auren asked
    [done] = yes(rt)
    assert done.ok and page.sent == [("Sam Lee", "hello")] and moves(world) == [MOVE]
    assert "moved to its own workspace" in done.result and done.say is None        # the brain says what happened


# --- 13. searches that haven't filled yet --------------------------------------------------------------------

def test_a_quick_switcher_that_fills_late_is_waited_for(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=[SAM, ("Mira", "mira_40512")], open=("dm", "Sam", "sam123"))
    page.lag = 4
    send(rt, "discord", "Mira")
    assert page.sent == [("@Mira", "hello")]


def test_an_empty_switcher_only_means_no_one_once_the_wait_is_over(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=[SAM], open=("dm", "Sam", "sam123"))
    out = send(rt, "discord", "Zebediah")
    assert out.startswith("error: no chat fits “Zebediah”") and chat.time.now >= chat.STEP_WAIT and page.switcher is None


def test_whatsapp_results_without_the_chats_yet_are_waited_for(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Sam Lee"), group("Book Club"), open="Book Club")
    page.lag = 4
    send(rt, "whatsapp", "Sam Lee")
    assert page.sent == [("Sam Lee", "hello")]


# --- 14. picking one of several, by what the error says to pass ---------------------------------------------------

def passed(out: str) -> list[str]:
    return re.findall(r'^to="([^"]+)"', out, re.M)


def test_several_people_are_listed_by_what_to_pass_back_and_each_opens_exactly_one(world, rt):
    rt.set_level("free")
    people = [("Sam", "sam123"), ("Sam", "sam.lee"), ("Sam Lee", "slee")]
    page, _ = discord(world, people=people, open=None, fuzzy=True)       # the real switcher lists near ones too
    out = send(rt, "discord", "Sam")
    assert "call chat_send (or chat_open) again with exactly the `to`" in out and passed(out) == ["sam123", "sam.lee"]
    rt.new_turn("daemon", said="the second one")
    assert send(rt, "discord", "sam.lee").startswith("sent:")           # not also "Sam Lee"
    assert page.open == ("dm", "Sam", "sam.lee") and page.sent == [("@Sam", "hello")]


def test_several_channels_are_listed_with_their_server_to_pass_back(world, rt):
    rt.set_level("free")
    discord(world, people=[SAM], open=None)
    out = send(rt, "discord", "#general")
    assert 'to="#general", server="Book Club"' in out and 'to="#general", server="Chess"' in out


def test_several_whatsapp_chats_are_listed_by_their_full_names(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Sam Lee"), person("Sam Jones"), group("Book Club"), open="Book Club")
    out = send(rt, "whatsapp", "Sam")
    assert passed(out) == ["Sam Lee", "Sam Jones"] and "very same name" not in out
    rt.new_turn("daemon", said="sam jones")
    send(rt, "whatsapp", "Sam Jones")
    assert page.sent == [("Sam Jones", "hello")]


def test_chats_with_the_very_same_name_are_the_users_to_open(world, rt):
    rt.set_level("free")
    whatsapp(world, person("Sam"), group("Sam"), group("Book Club"), open="Book Club")
    assert "very same name" in send(rt, "whatsapp", "Sam")


def test_the_brain_is_told_that_the_list_is_only_the_recent_chats(world):
    assert "only the recent chats" in prompt.rules({"browser", "screen"})
    for name in ("chat_open", "chat_send"):
        assert "name" in tools.TOOLS[name].fn.__doc__ and "several chats fit" in tools.TOOLS[name].fn.__doc__


# --- 15. who is who in the direct messages ------------------------------------------------------------------------

def test_the_direct_messages_carry_their_usernames_and_their_place_in_the_list(world, rt):
    page, _ = discord(world, open=None, people=[("Sam", "sam123"), ("Sam", "sam.lee", "User", 2), ("Odd One", "odd")])
    page.faceless = {"odd"}
    out = call(rt, "chat_open", app="discord")
    assert "#2 Sam (sam.lee), unread\n#1 Sam (sam123)\n#3 Odd One\n" in out
    assert "place in the user's list" in out and "pass the username as `to`" in out


# --- 16. a new window of the app doesn't go onto a full workspace ----------------------------------------------

def full(world, monkeypatch):
    monkeypatch.setattr(desktop, "make_room", MAKE_ROOM)
    monkeypatch.setattr(desktop, "monitors", lambda: [{"focused": True, "activeWorkspace": {"name": "2"}}])
    world.window("0x1", "foot", "terminal")
    world.window("0x2", "foot", "another")


def test_chat_launching_the_web_app_on_a_full_workspace_switches_first_and_says_so(world, rt, monkeypatch):
    rt.set_level("free")
    full(world, monkeypatch)
    world.apps = {"apps": [], "webapps": [{"name": "WhatsApp", "url": "https://web.whatsapp.com/"}]}
    world.after_spawn = lambda: whatsapp(world, person("Sam Lee"), open="Sam Lee")
    out = send(rt, "whatsapp", "Sam Lee")
    assert [entry[0] for entry in world.log][:3] == ["hide", "dispatch", "spawn"]
    assert world.log[1] == ("dispatch", 'hl.dsp.focus({ workspace = "empty" })') and "on an empty one" in out


def test_chat_with_the_app_open_switches_nothing(world, rt, monkeypatch):
    rt.set_level("free")
    full(world, monkeypatch)
    whatsapp(world, person("Sam Lee"), open="Sam Lee")
    out = send(rt, "whatsapp", "Sam Lee")
    assert moves(world) == [] and "empty one" not in out


# --- 17. of several people with that name, the one the user has a chat with ----------------------------------

MIRAS = [("Mira", "mira_old"), ("Mira", "mira_40512"), ("Mira", "mira7")]


def dm_clicks(world) -> int:
    return sum(p.get("ref") == "e6" for p in world.inputs("click"))


def test_the_one_with_a_chat_is_opened_and_named_by_username(world, rt):
    page, _ = discord(world, people=[*MIRAS, SAM], dms={"mira_40512", "sam123"}, open=None)
    asked = json.loads(send(rt, "discord", "Mira"))
    assert asked["ask_user"] == "Send “hello” to Mira (mira_40512) on Discord?"
    assert page.open == ("dm", "Mira", "mira_40512") and dm_clicks(world) == 0          # the list was right there
    [done] = yes(rt)
    assert done.say == "Sent it to Mira (mira_40512)." and page.sent == [("@Mira", "hello")]
    assert world.boxes()[0]["expect"]["name"] == "Message @Mira"                     # the proof is the box as ever


def test_the_judge_still_sees_the_box_as_it_is(world, rt):
    rt.set_level("free")
    discord(world, people=MIRAS, dms={"mira_40512"}, open=None)
    assert send(rt, "discord", "Mira").startswith("sent:")
    [(_, action)] = rt.judge.calls
    assert "“Message @Mira”" in action and "mira_40512" not in action


def test_away_from_the_dm_page_it_goes_there_for_the_list_and_searches_again(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=MIRAS, dms={"mira_40512"}, open=("channel", "Chess", "general"))
    page.dm_lag = 3                                             # the list arrives a moment after the page
    out = send(rt, "discord", "Mira")
    assert out.startswith("sent:") and "mira_40512" in out and page.open == ("dm", "Mira", "mira_40512")
    assert dm_clicks(world) == 1 and page.pressed.count("Control+K") == 2 and page.switcher is None
    assert [p["text"] for p in world.inputs("type") if p["ref"] == "e101"] == ["@Mira", "@Mira"]


def test_several_with_a_chat_ask_with_those_first_and_marked(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=MIRAS, dms={"mira7", "mira_40512"}, open=None)
    out = send(rt, "discord", "Mira")
    assert out.startswith("error: several chats fit") and passed(out) == ["mira_40512", "mira7", "mira_old"]
    marked = [line for line in out.splitlines() if "[you have a chat with them]" in line]
    assert len(marked) == 2 and "mira_old" not in "".join(marked)
    assert page.sent == [] and page.switcher is None and page.open is None


def test_none_with_a_chat_asks_as_before(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=[*MIRAS, SAM], dms={"sam123"}, open=None)
    out = send(rt, "discord", "Mira")
    assert passed(out) == ["mira_old", "mira_40512", "mira7"] and "[you have a chat" not in out
    assert page.sent == [] and page.open is None


def test_a_dm_list_that_cant_be_read_asks_as_before(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=MIRAS, dms=set(), open=("channel", "Chess", "general"))
    out = send(rt, "discord", "Mira")
    assert out.startswith("error: several chats fit") and dm_clicks(world) == 1 and page.sent == [] and page.switcher is None


def test_one_fit_or_a_near_miss_never_goes_looking_at_the_dms(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=[("Mira", "mira_40512"), SAM], open=("channel", "Chess", "general"), fuzzy=True)
    send(rt, "discord", "Mira")
    assert page.sent == [("@Mira", "hello")] and dm_clicks(world) == 0
    rt.new_turn("daemon", said="send hello to miro")
    page.open = ("channel", "Chess", "general")
    out = send(rt, "discord", "Miro")
    assert "Close names" in out and dm_clicks(world) == 0 and len(page.sent) == 1


def test_a_group_chat_among_the_equal_fits_is_never_passed_over(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=[("Mira", "mira_40512")], groups=["Mira"], open=None)
    out = send(rt, "discord", "Mira")
    assert out.startswith("error: several chats fit") and page.sent == [] and dm_clicks(world) == 0


def test_channels_of_the_same_name_arent_settled_by_the_dms(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=[SAM], open=("dm", "Sam", "sam123"))
    assert send(rt, "discord", "#general").startswith("error: several chats fit") and dm_clicks(world) == 0


def test_after_the_yes_the_same_person_is_reopened_by_username(world, rt):
    page, _ = discord(world, people=MIRAS, dms={"mira_40512"}, open=None)
    send(rt, "discord", "Mira")
    page.open, page.dms = ("channel", "Chess", "general"), {"mira7"}        # things changed while Auren asked
    [done] = yes(rt)
    assert done.ok and page.open == ("dm", "Mira", "mira_40512") and page.sent == [("@Mira", "hello")]
    assert [p["text"] for p in world.inputs("type") if p["ref"] == "e101"][-1] == "@mira_40512"


def test_chat_open_names_the_picked_person_by_username_too(world, rt):
    discord(world, people=MIRAS, dms={"mira_40512"}, open=None)
    out = call(rt, "chat_open", app="discord", to="Mira")
    assert "Chat: Mira" in out and "Username: mira_40512" in out


def test_someone_asked_for_by_username_is_named_by_it_in_the_question(world, rt):
    """After "which Mira?" the answer is a username: the question must show that it's that one."""
    page, _ = discord(world, people=MIRAS, dms={"mira7", "mira_40512"}, open=None)
    asked = json.loads(send(rt, "discord", "mira7"))
    assert asked["ask_user"] == "Send “hello” to Mira (mira7) on Discord?"
    assert page.open == ("dm", "Mira", "mira7")


# --- 18. a long list of fits is cut ------------------------------------------------------------------------------

def test_fifteen_people_of_a_name_are_cut_to_six_with_those_the_user_talks_to_first(world, rt):
    rt.set_level("free")
    discord(world, people=[("Mira", f"mira{i}") for i in range(15)], dms={"mira12", "mira14"}, open=None)
    out = send(rt, "discord", "Mira")
    assert passed(out)[:2] == ["mira12", "mira14"] and len(passed(out)) == 6 and "and 9 more" in out


def test_whatsapp_cuts_a_long_list_too(world, rt):
    rt.set_level("free")
    whatsapp(world, *[person(f"Sam {i}") for i in range(8)], person("Priya"), open="Priya")
    out = send(rt, "whatsapp", "Sam")
    assert len(passed(out)) == 6 and "and 2 more" in out


# --- 19. what counts as already open on Discord ----------------------------------------------------------------

def test_a_username_is_not_taken_for_the_open_chat_of_a_similar_name(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=[("Sam Lee", "slee"), ("Sam", "sam.lee")], open=("dm", "Sam Lee", "slee"))
    send(rt, "discord", "sam.lee")
    assert page.open == ("dm", "Sam", "sam.lee") and page.sent == [("@Sam", "hello")] and "Control+K" in page.pressed


@pytest.mark.parametrize("open_name, said, searched", [("Sam Lee", "sam lee", False), ("Sam Lee", "@Sam Lee", False),
                                                        ("Sam 🎉", "Sam", True), ("The Sam", "Sam", True)])
def test_a_person_counts_as_open_only_letter_for_letter(world, rt, open_name, said, searched):
    rt.set_level("free")
    page, _ = discord(world, people=[(open_name, "someone")], open=("dm", open_name, "someone"))
    call(rt, "chat_open", app="discord", to=said, show=False)
    assert ("Control+K" in page.pressed) is searched


def test_a_channel_with_its_server_still_counts_as_open_past_filler_words(world, rt):
    page, _ = discord(world, open=("channel", "Book Club", "general"))
    call(rt, "chat_open", app="discord", to="the general channel", server="the book club", show=False)
    assert page.pressed == []


# --- 20. the DM list right after a start ----------------------------------------------------------------------

def test_listing_waits_a_moment_for_the_dm_list(world, rt):
    page, _ = discord(world, people=[SAM], open=None)
    page.dm_lag = 3
    out = call(rt, "chat_open", app="discord")
    assert "#1 Sam (sam123)" in out


def test_a_dm_page_with_no_chats_is_listed_without_them(world, rt):
    discord(world, people=[SAM], dms=set(), open=None)
    out = call(rt, "chat_open", app="discord")
    assert "1. Book Club" in out and "Direct messages" not in out and chat.time.now <= chat.STEP_WAIT


# --- 21. only the browser's own windows ----------------------------------------------------------------------

def test_a_terminal_titled_like_the_tab_is_never_focused(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Sam Lee"), open="Sam Lee", window_type="normal", windowed=False)
    world.window("0x1", "foot", "web.whatsapp.com notes")
    send(rt, "whatsapp", "Sam Lee")
    assert page.sent and not [e for e in world.log if e[0] == "show"]
    world.window("0x2", "brave-browser", "web.whatsapp.com - Brave")
    rt.new_turn("daemon", said="send hello to sam lee")
    send(rt, "whatsapp", "Sam Lee")
    assert [e for e in world.log if e[0] == "show"] == [("show", "0x2")]


def test_a_terminal_titled_like_a_narrow_whatsapp_tab_is_never_moved(world, rt):
    rt.set_level("free")
    narrow(world, person("Sam Lee"), window_type="normal", windowed=False)
    world.window("0x7", "foot", "web.whatsapp.com notes")
    assert "too narrow to search" in send(rt, "whatsapp", "Sam Lee") and moves(world) == []


def test_a_web_apps_title_fallback_is_only_the_browsers_too(world, rt):
    rt.set_level("free")
    page, _ = whatsapp(world, person("Sam Lee"), open="Sam Lee", windowed=False)
    world.window("0x1", "foot", "web.whatsapp.com")
    send(rt, "whatsapp", "Sam Lee")
    assert not [e for e in world.log if e[0] == "show"]


@pytest.mark.parametrize("browser, cls", [("brave", "Brave-browser"), ("chrome", "google-chrome"), ("chromium", "chromium"),
                                          ("helium", "helium"), ("edge", "microsoft-edge"), ("vivaldi", "Vivaldi-stable")])
def test_each_browsers_window_class_holds_its_name(world, browser, cls):
    world.window("0x1", "foot", "Inbox")
    world.window("0x2", cls, "Inbox - Browser")
    t = {"tab": 1, "title": "Inbox", "url": "https://x.example/", "window_type": "normal"}
    assert abu._window_of(t, browser)["address"] == "0x2"


def test_abu_says_which_browser_a_profile_is_in(world):
    assert abu.browser_of(KEY) == "brave"



# --- 22. telling apart who was asked for ----------------------------------------------------------------------

@pytest.mark.parametrize("user", ["mira_b", "mira.b", "mira92"])
@pytest.mark.parametrize("opened", [False, True])
def test_a_username_beats_someone_displayed_as_that_very_string(world, rt, user, opened):
    rt.set_level("free")
    people = [(user, "stranger"), ("Mira", user)]
    page, _ = discord(world, people=people, dms={"stranger"}, open=("dm", user, "stranger") if opened else None)
    assert send(rt, "discord", user.upper()).startswith("sent:")
    assert page.open == ("dm", "Mira", user) and page.sent == [("@Mira", "hello")]


def test_a_plain_word_that_is_a_strangers_username_doesnt_beat_the_one_with_a_chat(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=[("Someone Else", "mira"), ("Mira", "mira_40512")], dms={"mira_40512"}, open=None)
    send(rt, "discord", "mira")
    assert page.open == ("dm", "Mira", "mira_40512")


def test_an_open_dm_doesnt_settle_it_when_the_list_holds_two_of_that_name(world, rt):
    rt.set_level("free")
    page, _ = discord(world, people=MIRAS, dms={"mira_old", "mira7"}, open=("dm", "Mira", "mira_old"))
    out = send(rt, "discord", "Mira")
    assert out.startswith("error: several chats fit") and passed(out)[:2] == ["mira_old", "mira7"] and page.sent == []


def test_a_group_chat_that_shows_up_on_the_second_search_is_not_passed_over(world, rt, monkeypatch):
    rt.set_level("free")
    page, _ = discord(world, people=MIRAS, dms={"mira_40512"}, open=("channel", "Chess", "general"))
    real = page.input

    def input_(kind, ref=None, **kw):
        if ref == "e6":                                     # a group of that name is listed once on the DM page
            page.groups = ["Mira"]
        return real(kind, ref, **kw)

    monkeypatch.setattr(page, "input", input_)
    out = send(rt, "discord", "Mira")
    assert out.startswith("error: several chats fit") and dm_clicks(world) == 1 and page.sent == []


def test_a_long_display_name_never_cuts_off_the_username(world, rt):
    name, user = "Mira Northern Lighthouse Keepers", "mira_northern_lighthouse_keepers"      # 32 each: Discord's most
    discord(world, people=[(name, user), (name, "mira7")], dms={user}, open=None)
    asked = json.loads(send(rt, "discord", name))
    assert asked["ask_user"] == f"Send “hello” to Mira Northern Lighthouse… ({user}) on Discord?"
    [done] = yes(rt)
    assert done.say == f"Sent it to Mira Northern Lighthouse… ({user})."


# --- 7. tags on Discord --------------------------------------------------------------------------------------

PEOPLE = [("Mira", "mira_7"), ("Ann Roy", "annroy"), ("Sam", "sam123"), ("Samir", "samir")]


def server(world, **kw):
    """#general of Book Club, open, with four members and a role."""
    kw.setdefault("members", PEOPLE)
    kw.setdefault("roles", ["Mods"])
    return discord(world, open=("channel", "Book Club", "general"), **kw)


def say(rt, text, **more):
    return send(rt, "discord", "#general", text, server="Book Club", **more)


def sent(page):
    return [text for _, text in page.sent]


@pytest.mark.parametrize(("text", "goes"), [
    ("@[Mira] can you look", "<@mira_7> can you look"),
    ("hey @[mira] can you look", "hey <@mira_7> can you look"),
    ("can you look @[Mira]", "can you look <@mira_7>"),
    ("@[Mira]", "<@mira_7>"),
    ("hey @sam come and join @[Ann Roy] now", "hey <@sam123> come and join <@annroy> now"),
    ("@[Mira] @[Sam]", "<@mira_7> <@sam123>"),
    ("@[Mira], @[Ann Roy]: call at 5", "<@mira_7>, <@annroy>: call at 5"),
    ("thanks (@[roy]) 🎉\nsee you @[Mira]!", "thanks (<@annroy>) 🎉\nsee you <@mira_7>!"),
    ("👨‍👩‍👧 night @[Samir]\nbring 🇮🇳 flags", "👨‍👩‍👧 night <@samir>\nbring 🇮🇳 flags"),
    ("@[Mods] please pin this", "<@Mods> please pin this"),
    ("@everyone standup now", "<@everyone> standup now"),
    ("@[mira] and again @[Mira]", "<@mira_7> and again <@mira_7>"),
])
def test_a_tag_is_picked_from_discords_list_wherever_it_stands(world, rt, text, goes):
    rt.set_level("never")
    page, _ = server(world)
    out = say(rt, text)
    assert out.startswith("sent:") and sent(page) == [goes]
    assert page.profiles == 0                               # no click ever landed on a tag


def test_nothing_is_typed_that_discord_would_turn_into_a_tag_by_itself(world, rt):
    rt.set_level("never")
    page, _ = server(world, members=[*PEOPLE, ("Raj", "12345")])
    assert page.convert(page.split("@mira_7 x"))[0] == ("Mira", "mira_7")            # the fake does what Discord does
    assert say(rt, "@[@mira_7] and @[Mods] and @everyone and @[@12345] look").startswith("sent:")
    assert sent(page) == ["<@mira_7> and <@Mods> and <@everyone> and <@12345> look"]
    assert world.inputs("type")[-1]["text"] == "@MIRA_7 and @mODS and @EVERYONE and @1234 look"


def test_the_box_is_typed_into_once_before_it_holds_a_tag(world, rt):
    rt.set_level("never")
    server(world)
    say(rt, "hey @[sam] and @[Ann Roy] hi")
    typed = [p["text"] for p in world.inputs("type")]
    assert typed == ["@sam", "@Ann", "hey @SAM123 and @ANNROY hi"] and world.boxes() == []


def test_the_question_and_the_confirmation_say_who_gets_tagged(world, rt):
    page, _ = server(world)
    asked = json.loads(say(rt, "@[roy] dinner?"))
    assert asked["ask_user"] == "Send “@Ann Roy dinner?” to #general in Book Club on Discord, tagging Ann Roy?"
    assert page.sent == [] and page.drafts.get("Book Club/#general") in (None, "")     # nothing waits in the box
    [done] = yes(rt)
    assert done.say == "Sent it to #general in Book Club, tagging Ann Roy." and sent(page) == ["<@annroy> dinner?"]


def test_the_judge_is_told_the_tags_are_real(world, rt):
    rt.set_level("free")
    server(world)
    say(rt, "@[mira] and @[sam] dinner?")
    [(_, action)] = rt.judge.calls
    assert "“Mira and Sam dinner?”" in action
    assert action.endswith("It tags Mira and Sam: that name in the text is the tag, which notifies them, "
                           "and isn't a word of the message")


def refused(world, page, out, *words):
    assert out.startswith("error:") and all(w in out for w in words), out
    assert page.sent == [] and page.drafts.get("Book Club/#general") in (None, "") and world.boxes() == []


def test_a_name_nobody_has_sends_nothing_and_offers_close_ones(world, rt):
    rt.set_level("never")
    page, _ = server(world)
    refused(world, page, say(rt, "hi @[Meera] and @[Sam]"), "nobody in this chat matches “Meera”", "Close names", "Mira")


def test_two_who_fit_are_asked_about_and_the_answer_settles_it(world, rt):
    rt.set_level("never")
    page, _ = server(world, members=[("Mira", "mira_7"), ("Mira", "mira")])
    refused(world, page, say(rt, "@[Mira] hi"), "several here match “Mira”", "@[@mira_7]", "@[@mira]")
    assert say(rt, "@[@mira] hi").startswith("sent:") and sent(page) == ["<@mira> hi"]


def test_a_person_and_a_role_of_one_name_are_told_apart(world, rt):
    rt.set_level("never")
    page, _ = server(world, members=[("Mods", "modsguy")])
    refused(world, page, say(rt, "@[Mods] hi"), "several here match", "@[@modsguy]", "@[&Mods]")
    assert say(rt, "@[&Mods] hi").startswith("sent:") and sent(page) == ["<@Mods> hi"]


def test_a_person_is_picked_by_username_past_the_ten_discord_lists(world, rt):
    rt.set_level("never")
    crowd = [(f"Sam {n}", f"sam_{n}") for n in range(10)] + [("Sam", "sam123")]
    page, _ = server(world, members=crowd)
    assert say(rt, "@[Sam] hi").startswith("error: several")           # ten others fill the list: never a guess
    assert say(rt, "@[@sam123] hi").startswith("sent:") and sent(page) == ["<@sam123> hi"]


def test_everyone_without_the_permission_sends_nothing(world, rt):
    rt.set_level("never")
    page, _ = server(world, everyone=False)
    refused(world, page, say(rt, "@[everyone] hi"), "doesn't offer @everyone")


def test_discord_not_offering_the_list_sends_nothing(world, rt, monkeypatch):
    rt.set_level("never")
    page, _ = server(world)
    monkeypatch.setattr(page, "offered", lambda: ("", []))
    refused(world, page, say(rt, "@[Mira] hi"), "nobody in this chat matches “Mira”")


def test_a_tag_that_didnt_take_sends_nothing_and_empties_the_box(world, rt, monkeypatch):
    rt.set_level("never")
    page, _ = server(world)
    real = page.pick
    picks = []

    def only_the_first(atom):
        picks.append(atom)
        if len(picks) == 1:
            real(atom)

    monkeypatch.setattr(page, "pick", only_the_first)
    out = say(rt, "@[Mira] and @[Sam] hi")
    refused(world, page, out, "didn't tag them", "the box was cleared")


def test_arrow_keys_the_editor_drops_are_made_up_for(world, rt):
    rt.set_level("never")
    page, _ = server(world)
    page.drops = 3
    assert say(rt, "@[Mira] and @[Sam] look at this please").startswith("sent:")
    assert sent(page) == ["<@mira_7> and <@sam123> look at this please"] and page.drops == 0


def test_a_box_that_wont_clear_is_said_not_left_quietly(world, rt, monkeypatch):
    rt.set_level("never")
    page, _ = server(world)
    real = page.key
    monkeypatch.setattr(page, "key", lambda ref, keys, expect: {} if keys == "Backspace" else real(ref, keys, expect))
    out = say(rt, "@[Mira] hi")
    assert out.startswith("error:") and "couldn't be cleared" in out and page.sent == []


def test_an_at_sign_that_is_meant_literally_opens_no_list_when_enter_is_pressed(world, rt):
    rt.set_level("never")
    page, _ = server(world)
    assert say(rt, "the \\@sam").startswith("sent:") and sent(page) == ["the @sam"]
    assert page.pressed[-2:] == ["Escape", "Enter"]


def test_a_draft_is_tagged_and_left_and_send_it_presses_enter_without_typing_it_again(world, rt):
    page, tab = server(world)
    out = say(rt, "@[Mira] and @[Sam] dinner?", draft=True)
    assert out.startswith("drafted, not sent:") and "tagging Mira and Sam" in out
    assert page.sent == [] and rt.judge.calls == []
    assert page.drafts["Book Club/#general"] == "\ufeff@Mira\nmira_7\n\ufeff\n and @Sam\nsam123\n\ufeff\n dinner?"
    typed = len(world.inputs("type"))
    rt.set_level("never")
    assert say(rt, "@[Mira] and @[Sam] dinner?").startswith("sent:")
    assert sent(page) == ["<@mira_7> and <@sam123> dinner?"]
    assert len(world.inputs("type")) == typed and page.profiles == 0


def test_a_draft_deleted_before_the_yes_is_written_again_with_the_same_tags(world, rt):
    page, _ = server(world)
    say(rt, "@[roy] dinner?", draft=True)
    asked = json.loads(say(rt, "@[roy] dinner?"))
    assert "tagging Ann Roy" in asked["ask_user"]
    page.drafts["Book Club/#general"] = ""                     # the user emptied the box, then said yes
    [done] = yes(rt)
    assert sent(page) == ["<@annroy> dinner?"], done


def test_send_it_opens_no_profile_when_the_focus_is_elsewhere(world, rt):
    rt.set_level("never")
    page, _ = server(world)
    say(rt, "@[Mira]", draft=True)
    page.focused = False                                       # the user clicked somewhere else meanwhile
    assert say(rt, "@[Mira]").startswith("sent:") and sent(page) == ["<@mira_7>"]
    assert page.popout is False and page.profiles == 1         # the click hit the tag: Escape closed the profile


def test_a_draft_isnt_announced_as_a_message():
    assert live.describe("chat_send", {"app": "discord", "to": "#general", "draft": True})[0] == "Drafting it for #general"
    assert live.describe("chat_send", {"app": "discord", "to": "#general"})[0] == "Messaging #general"


def test_an_enter_in_a_chat_with_a_draft_asks(world, rt):
    server(world)
    say(rt, "@[Mira] dinner?", draft=True)
    keyed = list(rt._session("daemon").keyed.values())
    assert [k.text for k in keyed] == ["@Mira dinner?"]
    rt.set_level("never")
    say(rt, "@[Mira] dinner?")
    assert rt._session("daemon").keyed == {}


def test_a_draft_holding_something_else_is_left_alone(world, rt):
    rt.set_level("never")
    page, _ = server(world)
    say(rt, "@[Mira] dinner?", draft=True)
    out = say(rt, "@[Sam] lunch?")
    assert out.startswith("error: its message box already holds unsent text") and page.sent == []
    assert say(rt, "@[Sam] lunch?", replace_draft=True).startswith("sent:")
    assert sent(page) == ["<@sam123> lunch?"] and page.profiles == 0


def test_a_long_draft_is_still_recognised_and_sent(world, rt):
    rt.set_level("never")
    page, _ = server(world)
    text = "@[Mira] " + "the plan for friday is the same as before. " * 12 + "@[Sam]"
    say(rt, text, draft=True)
    assert say(rt, text).startswith("sent:")
    assert sent(page)[0].startswith("<@mira_7> the plan") and sent(page)[0].endswith("before. <@sam123>")
    assert page.profiles == 0


def test_a_blank_line_and_a_message_without_tags_can_be_drafted(world, rt):
    rt.set_level("never")
    page, _ = server(world)
    assert say(rt, "see you at 5", draft=True).startswith("drafted, not sent:") and page.sent == []
    assert say(rt, "see you at 5").startswith("sent:") and sent(page) == ["see you at 5"]
    assert say(rt, "@[Mira] one\n\ntwo").startswith("sent:") and sent(page)[1] == "<@mira_7> one\n\ntwo"


def test_whatsapp_says_it_cant_tag_and_sends_nothing(world, rt):
    rt.set_level("never")
    page, _ = whatsapp(world, person("Sam Lee"), group("Book Club"), open="Book Club")
    out = send(rt, "whatsapp", "Book Club", "@[Sam] hi")
    assert out.startswith("error: chat_send can't tag anyone on WhatsApp yet") and page.sent == []


def test_stop_while_tagging_empties_the_box(world, rt, monkeypatch):
    rt.set_level("never")
    page, _ = server(world)
    real = page.pick

    def stop_then_pick(atom):
        monkeypatch.setattr(rt, "cancelled", lambda session: True)
        real(atom)

    monkeypatch.setattr(page, "pick", stop_then_pick)
    out = say(rt, "@[Mira] hi")
    assert "cancelled" in out and page.sent == [] and page.drafts.get("Book Club/#general") in (None, "")


MIRAS_HERE = [("Mira", "mira_7"), ("Mira K", "mirak")]
OTHER_MIRA = "\ufeff@Mira K\nmirak\n\ufeff\n dinner?"


def test_the_yes_tags_only_who_it_asked_about(world, rt):
    page, _ = server(world, members=MIRAS_HERE)
    asked = json.loads(say(rt, "@[Mira] dinner?"))
    assert "tagging Mira?" in asked["ask_user"]
    page.drafts["Book Club/#general"] = OTHER_MIRA                 # another Mira put there meanwhile
    yes(rt)
    assert page.sent == [] and page.drafts["Book Club/#general"] == OTHER_MIRA


def test_a_draft_edited_after_the_last_check_is_not_sent(world, rt, monkeypatch):
    rt.set_level("never")
    page, _ = server(world)
    say(rt, "@[Mira] dinner?", draft=True)
    real = chat._open_for                                            # the check right before sending

    def then_edited(*args):
        out = real(*args)
        page.drafts["Book Club/#general"] += " and bring the money"
        return out

    monkeypatch.setattr(chat, "_open_for", then_edited)
    out = say(rt, "@[Mira] dinner?")
    assert out.startswith("error:") and page.sent == []
    assert page.drafts["Book Club/#general"].endswith("and bring the money")      # theirs: left alone


def test_the_users_draft_is_still_there_until_the_message_replaces_it(world, rt):
    page, _ = server(world)
    page.drafts["Book Club/#general"] = "half a thought of mine"
    assert say(rt, "@[Zed] hi", replace_draft=True).startswith("error: nobody")
    assert page.drafts["Book Club/#general"] == "half a thought of mine"
    asked = json.loads(say(rt, "@[Mira] hi", replace_draft=True))
    assert "tagging Mira" in asked["ask_user"] and page.drafts["Book Club/#general"] == "half a thought of mine"
    yes(rt)
    assert sent(page) == ["<@mira_7> hi"]


def test_keys_never_go_to_a_chat_the_user_switched_to(world, rt, monkeypatch):
    rt.set_level("never")
    page, _ = server(world)
    real = page.pick

    def switched_then_pick(atom):
        real(atom)
        page.open = ("channel", "Chess", "general")                 # they clicked another channel meanwhile
        page.drafts["Chess/#general"] = "their words"

    monkeypatch.setattr(page, "pick", switched_then_pick)
    out = say(rt, "@[Mira] and @[Sam] hi")
    assert out.startswith("error:") and page.sent == []
    assert page.drafts["Chess/#general"] == "their words"


def test_a_username_is_never_read_as_the_whole_chat(world, rt):
    rt.set_level("never")
    page, _ = server(world, members=[("Harry", "here")])
    assert say(rt, "@[@here] hi").startswith("sent:") and sent(page) == ["<@here> hi"]
    assert world.inputs("type")[-1]["text"] == "@HERE hi"
    assert world.inputs("press")[-1]["expect"]["value"].startswith("\ufeff@Harry\nhere\n")


def test_the_question_names_a_ping_of_the_whole_chat(world, rt):
    server(world)
    asked = json.loads(say(rt, "@[here] dinner?"))
    assert asked["ask_user"].endswith("tagging @here?")


TWO_SAMS = [("Sam", "sam.one"), ("Sam", "sam.two")]


def test_two_of_one_name_are_told_apart(world, rt):
    page, _ = server(world, members=TWO_SAMS)
    asked = json.loads(say(rt, "@[@sam.one] pay @[@sam.two]"))
    assert asked["ask_user"].endswith("tagging Sam (sam.one) and Sam (sam.two)?")
    swapped = "﻿@Sam\nsam.two\n﻿\n pay @Sam\nsam.one\n﻿\n﻿"
    page.drafts["Book Club/#general"] = swapped
    yes(rt)
    assert page.sent == [] and page.drafts["Book Club/#general"] == swapped


def test_every_word_of_a_name_is_looked_up_when_discords_list_is_full(world, rt):
    rt.set_level("never")
    crowd = [("Sam Lee", "slee1"), *((f"Sam {i}", f"s{i}") for i in range(9)), ("Sam Lee", "slee2")]
    page, _ = server(world, members=crowd)
    out = say(rt, "@[Sam Lee] hi")
    assert out.startswith("error: several here") and "@[@slee1]" in out and "@[@slee2]" in out and page.sent == []


def test_part_of_a_name_in_a_full_list_is_asked_about(world, rt):
    rt.set_level("never")
    crowd = [("Sam Jones", "sjones"), *((f"Samir {i}", f"s{i}") for i in range(10)), ("Sam Kumar", "skumar")]
    page, _ = server(world, members=crowd)
    out = say(rt, "@[Sam] hi")
    assert out.startswith("error: several here may match") and "@[@sjones]" in out and page.sent == []


def test_send_it_sends_the_draft_auren_wrote_from_half_a_name(world, rt):
    rt.set_level("never")
    page, _ = server(world)
    say(rt, "@[roy] dinner?", draft=True)
    typed = len(world.inputs("type"))
    assert say(rt, "@[roy] dinner?").startswith("sent:") and sent(page) == ["<@annroy> dinner?"]
    assert len(world.inputs("type")) == typed                  # as it stood: nothing typed again


def test_a_draft_tagging_someone_else_of_that_name_is_not_taken_for_it(world, rt):
    rt.set_level("never")
    page, _ = server(world, members=[("Sam Jones", "sjones"), ("Sam", "sam123")])
    say(rt, "@[Sam Jones] hi", draft=True)
    out = say(rt, "@[Sam] hi", draft=True)                   # "no, tag Sam"
    assert out.startswith("error: its message box already holds unsent text")
    assert say(rt, "@[Sam] hi", draft=True, replace_draft=True).startswith("drafted")
    assert "\nsam123\n" in page.drafts["Book Club/#general"]


def test_text_typed_while_the_chat_was_being_read_is_not_written_over(world, rt, monkeypatch):
    rt.set_level("never")
    page, _ = server(world)
    real = chat.check

    def then_typed(*args):
        out = real(*args)
        page.drafts["Book Club/#general"] = "just typing"
        return out

    monkeypatch.setattr(chat, "check", then_typed)
    out = say(rt, "@[Mira] hi")
    assert out.startswith("error: its message box already holds unsent text")
    assert page.drafts["Book Club/#general"] == "just typing" and world.inputs("type") == []


def test_a_tagged_draft_cleared_for_a_lookup_that_fails_is_owned_up_to(world, rt):
    page, _ = server(world)
    say(rt, "@[Mira] dinner?", draft=True)
    out = say(rt, "@[Zed] hi", replace_draft=True)
    assert out.startswith("error: nobody") and "was cleared" in out
    assert page.drafts["Book Club/#general"] in ("", None) and page.profiles == 0


def test_stop_just_before_enter_sends_nothing(world, rt, monkeypatch):
    rt.set_level("never")
    page, _ = server(world)
    real = chat._put

    def then_stopped(*args):
        out = real(*args)
        monkeypatch.setattr(rt, "cancelled", lambda session: True)
        return out

    monkeypatch.setattr(chat, "_put", then_stopped)
    out = say(rt, "@[Mira] hi")
    assert "cancelled" in out and page.sent == [] and page.drafts.get("Book Club/#general") in (None, "")


def test_a_screen_enter_doesnt_send_a_chat_draft(world, rt, monkeypatch):
    server(world)
    say(rt, "@[Mira] dinner?", draft=True)
    [window] = rt._session("daemon").keyed
    pressed = []
    title = next(w["title"] for w in world.windows if w["address"] == window)
    monkeypatch.setattr(tools.screen, "key_target", lambda: window)
    monkeypatch.setattr(tools.screen, "window", lambda address: {"class": "brave-discord", "title": title})
    monkeypatch.setattr(tools.screen, "press_keys", lambda keys: pressed.append(keys) or "pressed")
    out = call(rt, "press_keys", keys="Enter")
    assert out.startswith("error:") and "chat_send" in out and pressed == []


def test_an_at_bracket_in_code_is_not_a_tag_on_whatsapp(world, rt):
    rt.set_level("never")
    page, _ = whatsapp(world, person("Sam"))
    assert send(rt, "whatsapp", "Sam", "run `@[0]` now").startswith("sent:")
    assert page.sent == [("Sam", "run `@[0]` now")]


def test_an_unread_badge_doesnt_drop_the_draft_guard(world, rt, monkeypatch):
    server(world)
    say(rt, "@[Mira] dinner?", draft=True)
    [window] = rt._session("daemon").keyed
    title = next(w["title"] for w in world.windows if w["address"] == window)
    pressed = []
    monkeypatch.setattr(tools.screen, "key_target", lambda: window)
    monkeypatch.setattr(tools.screen, "press_keys", lambda keys: pressed.append(keys) or "pressed")
    assert title.startswith("(1) ")                            # another message came in meanwhile
    monkeypatch.setattr(tools.screen, "window", lambda address: {"class": "brave-discord", "title": "(4)" + title[3:]})
    assert call(rt, "press_keys", keys="Enter").startswith("error:") and pressed == []


def test_stop_while_the_box_is_focused_again_for_enter_sends_nothing(world, rt, monkeypatch):
    rt.set_level("never")
    page, _ = server(world)
    say(rt, "@[Mira]", draft=True)
    page.focused = False                                       # Enter is refused once: the box isn't focused
    real = chat.time.sleep

    def sleep(seconds):
        if page.profiles:                                      # the click to focus it has happened
            monkeypatch.setattr(rt, "cancelled", lambda session: True)
        real(seconds)

    monkeypatch.setattr(chat.time, "sleep", sleep)
    out = say(rt, "@[Mira]")
    assert "cancelled" in out and page.sent == []


def test_a_persons_tag_never_stands_for_the_whole_chat(world, rt):
    rt.set_level("never")
    page, _ = server(world, members=[("here", "harry")])
    page.drafts["Book Club/#general"] = "﻿@here\nharry\n﻿\n hi"
    out = say(rt, "@[here] hi")
    assert out.startswith("error:") and page.sent == []
