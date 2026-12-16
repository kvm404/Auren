"""Tags (@mentions) in a Discord message: how the brain writes them, and how Discord's message box shows them.

The brain writes a tag as @[Name]. A plain @name counts too, so a tag never goes out as ordinary text.
@[@username] means exactly that person and @[&Role] exactly that role, for when a name fits several. Only
picking someone from Discord's list makes a real tag: typed or pasted text is just text. A picked tag reads back
from the box as "@Name\\nusername\\n\\ufeff\\n" (a role, @everyone or @here: "@Name\\n\\ufeff\\n")."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

EVERYONE = ("everyone", "here")

# Code and links keep their @: Discord tags nobody there. "\@" is an at-sign that tags nobody, but typed
# @everyone and @here notify people with or without a tag, so those two can't be escaped.
_TAG = re.compile(r"(?P<kept>```.*?```|`[^`\n]*`|https?://\S+)"
                  r"|\\@(?P<loud>everyone|here)\b"
                  r"|(?P<literal>\\@)"
                  r"|(?<![\w@\\./])@(?:\[(?P<name>[^\]\n]+)\]|(?![\w.]*/)(?P<word>[^\W\d](?:[\w.]*\w)?))", re.S)
_PICKED = re.compile(r"@([^@\n\ufeff]+)\n(?:([^@\n\ufeff]+)\n)?\ufeff\n")
_JOINED = "\u200c\u200d\ufe0e\ufe0f"
_VIRAMAS = "\u094d\u09cd\u0acd\u0b4d\u0c4d\u0d4d"      # the Indic scripts whose conjuncts the cursor crosses at once


@dataclass
class Tag:
    said: str               # what the text calls them
    name: str = ""          # as Discord shows them, once looked up
    username: str = ""      # "" for a role, @everyone and @here
    query: str = ""         # what to type after @ for Discord to offer them
    only: str = ""          # "@": said is a username, "&": said is a role

    @property
    def picked(self) -> re.Pattern:
        """Finds it picked in the box. A person by their username, which is theirs alone: the box may draw the
        name otherwise than the list did (an emoji in it)."""
        if self.username:
            return re.compile(rf"@[^@\ufeff]*?\n{re.escape(self.username)}\n\ufeff\n")
        return re.compile(re.escape(f"@{self.name}\n\ufeff\n"))


def parse(text: str) -> list:
    """The message as text, Tag, text, ..., text: the tags are every second part."""
    parts, plain, end = [], "", 0
    for m in _TAG.finditer(text):
        plain += text[end:m.start()]
        end = m.end()
        said = (m["name"] or m["word"] or m["loud"] or "").strip()
        only = said[:1] if said[:1] in ("@", "&") else ""
        said = said.lstrip("@&").strip()
        if said:
            parts += [plain, Tag(said, only=only)]
            plain = ""
        else:
            plain += "@" if m["literal"] else m[0]
    return [*parts, plain + text[end:]]


def bracketed(text: str) -> bool:
    """Does the text write a tag as @[Name]? Code and links don't count."""
    return any(m["name"] for m in _TAG.finditer(text))


def exact(name: str, username: str) -> str:
    """The tag that means only this one."""
    if username:
        return f"@[@{username}]"
    return f"@[{name}]" if name in EVERYONE else f"@[&{name}]"


def shown(parts: list) -> str:
    """The message as it reads in the box."""
    return "".join(p if isinstance(p, str) else f"@{p.name or p.said}" for p in parts)


def canon(text: str) -> str:
    """Text as compared with what a box holds: the editor's invisible characters and spacing don't count (as
    abu compares a rich text field)."""
    text = re.sub(r"[\u200b-\u200d\u2060\ufeff]", "", text)
    text = re.sub(r"[^\S\n]+", " ", text)
    return re.sub(r"\s*\n\s*", "\n", text).strip()


def reads(value: str, parts: list) -> bool:
    """Does the box hold exactly this message, every tag in it picked? Each tag has to stand in its own place:
    two people can be shown by the same name."""
    want = list(parts)
    for i in range(1, len(parts), 2):
        value, found = parts[i].picked.subn(f"\0{i}\0", value, count=1)
        if not found:
            return False
        want[i] = f"\0{i}\0"
    return canon(value) == canon("".join(want))


def picked(value: str) -> list[tuple[str, str]]:
    """(name, username) of every tag picked in the box, in order."""
    return [(m[1], m[2] or "") for m in _PICKED.finditer(value)]


def option(label: str) -> tuple[str, str] | None:
    """(name, username) of an entry in Discord's list; a role, @everyone and @here have no username."""
    if label.startswith("@"):
        m = re.match(r"@(.+?) Notify ", label)      # "@time Refer to a time…" and the like tag nobody
        return (m[1], "") if m else None
    name, _, username = label.rpartition(" ")
    return (name, username) if name else None


def steps(text: str) -> int:
    """How many presses of an arrow key cross this text: one for each character as a reader sees it."""
    count, before, flags = 0, "", 0
    for ch in text:
        flag = "\U0001f1e6" <= ch <= "\U0001f1ff"               # two regional indicators make one flag
        flags = flags + 1 if flag else 0
        joined = (ch in _JOINED or before == "\u200d" or unicodedata.category(ch).startswith("M")
                  or "\U0001f3fb" <= ch <= "\U0001f3ff" or "\U000e0020" <= ch <= "\U000e007f"
                  or (before and before in _VIRAMAS and unicodedata.category(ch) == "Lo")
                  or (flag and flags % 2 == 0))
        count += not joined
        before = ch
    return count
