"""What is never shown, indexed or put in a prompt: the values of the saved secrets, and of every secret
ever saved.

A secret now in secrets.md is found in a text three ways:
- as it is, anywhere, inside a longer word too (spaces collapsed, case ignored), whatever its length:
  "!@#" in "the sticker is !@#", "purple-otter-42" in "xxpurple-otter-42xx";
- as words: runs of letters and digits, case ignored, anything else (spaces, punctuation, `=`, `/`, `-`)
  only a boundary between them. "entry=739", "739/740" and "sticker=purple-otter-42" hold 739 and
  purple-otter-42, and so does a file's name (people/purple-otter.md holds "Purple Otter");
- as the words of its file-name form (store.slug: "Café Door" is caf-door), which a person's or project's
  file named after it has, and of that form cut to 60 characters, as a long name's file is.

Every value saved is kept, as salted SHA-256 hashes, in `memory.tombstones` next to the memory folder (mode
0600), and stays there when the secret is forgotten or changed, and after a wipe: past conversations that
held an old password stay out of search. The file is a first line `salt <hex>`, then one line per hash:
`<hash> <n>`, the hash of a value's words (or of its file-name form's words), n of them, and `<hash> =<n>`,
the hash of the whole value as it is, n pieces between spaces. A text's runs of n words, and its runs of n
pieces (each with up to two characters taken off either end: "!@#." and "`!@#`" hold !@#), are hashed and
looked for. So any value, one with no letter or digit in it too, stays out once it's gone, but only as
words or as whole pieces: a forgotten purple-otter-42 inside a longer word (xxxpurple-otter-42xxx) is not
found, as a hash can't be looked for inside a word.
"""

from __future__ import annotations

import hashlib
import re

TOMBSTONES = ".tombstones"          # memory.tombstones: the memory folder's name with this after it
_WORD = re.compile(r"[^\W_]+")
_SLUG = re.compile(r"[a-z0-9]+")
TRIM = 2                            # characters taken off either end of a piece, at most
SLUG_MAX = 60                       # a file-name form is cut to this many characters (store.slug)


def normal(value: str) -> str:
    """A text as its exact form is compared: spaces collapsed, and case ignored."""
    return " ".join(str(value).split()).casefold()


def words(text: str) -> tuple[str, ...]:
    """A value or a text as words: the runs of letters and digits, case ignored."""
    return tuple(_WORD.findall(str(text).casefold()))


def slug_words(text: str) -> tuple[str, ...]:
    """The words of a value's file-name form (store.slug): only a to z and 0 to 9 are kept."""
    return tuple(_SLUG.findall(str(text).lower()))


def cut_words(text: str) -> tuple[str, ...]:
    """The words of a value's file-name form as a file is named: cut to SLUG_MAX characters (a long
    value's file holds only its first 60)."""
    return tuple(_SLUG.findall("-".join(slug_words(text))[:SLUG_MAX]))


def forms(value: str) -> set[tuple[str, ...]]:
    """A value as words: its own, its file-name form's, and that form cut as a file name is."""
    return {w for w in (words(value), slug_words(value), cut_words(value)) if w}


def digest(salt: bytes, value: tuple[str, ...] | str) -> str:
    """A value's words (a tuple), or its whole normal form (a str), hashed as the tombstones keep them."""
    text = " ".join(value) if isinstance(value, tuple) else "=" + value
    return hashlib.sha256(salt + text.encode()).hexdigest()


def marks(salt: bytes, value: str) -> list[tuple[str, str]]:
    """The tombstone lines for a value: (hash, `n` or `=n`)."""
    out = []
    for w in forms(value):
        out.append((digest(salt, w), str(len(w))))
    if flat := normal(value):
        out.append((digest(salt, flat), f"={len(flat.split(' '))}"))
    return out


def _pieces(run: list[str]) -> set[str]:
    """A run of pieces as it is, and with up to TRIM characters taken off either end."""
    text = " ".join(run)
    return {text[i:len(text) - j] for i in range(TRIM + 1) for j in range(TRIM + 1) if len(text) - j > i}


class Guard:
    def __init__(self, values: list[str] = (), salt: bytes = b"", buried: dict[int, set[str]] | None = None,
                 raw: dict[int, set[str]] | None = None):
        self.exact = sorted({normal(v) for v in values} - {""})
        self.current: dict[int, set[tuple[str, ...]]] = {}
        for v in values:
            for w in forms(v):
                self.current.setdefault(len(w), set()).add(w)
        self.salt = salt
        self.buried = {n: hashes for n, hashes in (buried or {}).items() if n > 0 and hashes}
        self.raw = {n: hashes for n, hashes in (raw or {}).items() if n > 0 and hashes}

    def __bool__(self) -> bool:
        return bool(self.exact or self.current or self.buried or self.raw)

    def holds(self, *texts: str) -> bool:
        """Does any of these texts (a fact, an exchange, a file's name) hold a secret's value?"""
        return any(self._holds(t) for t in texts if t)

    def _holds(self, text: str) -> bool:
        flat = normal(text)
        if any(v in flat for v in self.exact):
            return True
        for have in {words(text), slug_words(text)}:
            for n in set(self.current) | set(self.buried):
                current, buried = self.current.get(n, ()), self.buried.get(n, ())
                for i in range(len(have) - n + 1):
                    run = have[i:i + n]
                    if run in current or (buried and digest(self.salt, run) in buried):
                        return True
        if self.raw:
            pieces = flat.split(" ")
            for n, hashes in self.raw.items():
                for i in range(len(pieces) - n + 1):
                    if any(digest(self.salt, p) in hashes for p in _pieces(pieces[i:i + n])):
                        return True
        return False
