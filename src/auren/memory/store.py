"""The memory files: plain Markdown in MEMORY_DIR, the source of truth (decision 0004).

    core.md              always in the prompt (core.py keeps it within budget)
    prefs.md  loops.md
    people/<name>.md  projects/<name>.md
    secrets.md           mode 0600; never indexed, never searched, never in the prompt

A fact is one Markdown list item. What the store needs to find it again sits in an HTML comment at the
end of the line, which Markdown viewers (Obsidian, a browser) don't show:

    - Uses Zen for work and Chrome for banking <!-- id=3f9a2c saved=2026-11-29 used=2026-12-02 -->
    - Likes short answers <!-- id=8d2c11 saved=2026-11-29 pinned -->
    - Fixed the router <!-- id=a71e02 saved=2026-11-02 closed=2026-11-20 -->
    - Lives in Lisbon <!-- id=51bb07 saved=2026-10-01 replaced=c02d9e -->

The comment holds `key=value` pairs and bare flags: `id` (6 hex characters), `saved` and `used` (dates),
`pinned`, `auto` (when extraction last saved or changed it, to the second, as its `saved` is: memory/extract.py;
the Memory page lists these),
and `closed` (a finished loop) or `replaced` (the id of the fact that took its place). Closed
and replaced facts stay in the file, for the record, but aren't searched or put in the prompt. A list
item written by hand without a comment is a fact too: its id (12 hex characters) comes from its file and
text, and the comment is written the next time the store saves that file. Headings and any other lines are
kept as they are.

In secrets.md a fact is `- name: value`. The store writes the value as a JSON string (`- wifi: "a  b"`),
so that it comes back exactly as it was given: spaces, `<!--` and any character included. A value
written by hand without the quotes is taken as it is.

Every write goes to a temporary file in the same folder and is renamed over the old one, so a crash
leaves the old file or the new one, never half of one. Files are mode 0600 in a folder of mode 0700.
A fact is in one place: the same id with the same text, read twice (a pin that stopped half way), is one
fact, the first copy (core.md's), and forgetting it removes every copy. The same id with other texts (an id
copied by hand) is that many facts: forgetting or pinning by that id asks which one.

Next to the memory folder, not in it (a wipe removes the folder whole, and memory off creates nothing in
it), are:

    memory.lock          an flock: each change holds it alone (writing), and a search or the core read
                         for a prompt holds it shared (reading), so the daemon, `auren ask` and `auren chat`
                         (other processes) don't write over each other's changes, nor read half of one
    memory.tombstones    a salted hash of every secret value ever saved (guard.py), so that what was said
                         about one stays out of search after it is forgotten or changed, and after a wipe
    memory.gen           a number moved on each time memory is turned on or off or wiped (memory/__init__)
"""

from __future__ import annotations

import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import re
import secrets as _random
import shutil
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path

from .guard import SLUG_MAX, TOMBSTONES, Guard, marks

PLACES = ("core", "prefs", "loops", "people", "projects", "secrets")
NAMED = ("people", "projects")             # one file per person or project
SECRETS = "secrets.md"
TITLES = {"core": "Core", "prefs": "Preferences", "loops": "Open loops", "secrets": "Secrets"}

_ITEM = re.compile(r"^(?P<lead>\s*[-*]\s+)(?P<text>.*?)\s*(?:<!--(?P<meta>[^>]*)-->)?\s*$")
LOCKFILE = ".lock"                         # memory.lock: the memory folder's name with this after it
_held = threading.local()                  # this thread's holds, by lock file: ["read" or "write", how deep]


def beside(root: Path, suffix: str) -> Path:
    """A file next to the memory folder (memory.lock, memory.tombstones, memory.gen)."""
    root = Path(root)
    return root.with_name(root.name + suffix)


@contextlib.contextmanager
def _locked(root: Path, exclusive: bool):
    path = beside(root, LOCKFILE)
    holds = _held.__dict__.setdefault("holds", {})
    key = os.path.realpath(path)            # a symlinked parent and its own path are the same lock
    if held := holds.get(key):              # re-entered within a thread, on these files: a read inside a write is fine
        if exclusive and held[0] != "write":
            raise RuntimeError("a change to the memory files can't begin while they are only being read")
        held[1] += 1
        try:
            yield
        finally:
            held[1] -= 1
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    while True:
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
            try:                            # removed by hand while this waited: take the new one
                same = os.fstat(fd).st_ino == os.stat(path).st_ino
            except FileNotFoundError:
                same = False
        except BaseException:
            os.close(fd)
            raise
        if same:
            break
        os.close(fd)
    holds[key] = ["write" if exclusive else "read", 1]
    try:
        yield
    finally:
        del holds[key]
        os.close(fd)                        # releases the flock


def writing(root: Path):
    """One change to the memory files at a time, across threads and processes (an exclusive flock on
    memory.lock; each thread opens its own, so threads wait for each other too). Re-entrant within a thread."""
    return _locked(root, True)


def reading(root: Path):
    """Read the memory files with no change half done: a shared flock on memory.lock (reads go together,
    a change waits for them). Re-entrant within a thread, and inside writing() too."""
    return _locked(root, False)


def today() -> str:
    return datetime.date.today().isoformat()


def now() -> str:
    """The time to the second (2026-11-29T10:04:31): what extraction marks its saves with (`auto`, and their
    `saved`), so the newest of a day's sorts first. A date alone reads as that day (age.py)."""
    return datetime.datetime.now().isoformat(timespec="seconds")


@dataclass
class Fact:
    text: str
    file: str                              # relative to the memory folder: "prefs.md", "people/sam.md"
    fields: dict[str, str] = field(default_factory=dict)
    lead: str = "- "

    @property
    def id(self) -> str:
        return self.fields.get("id") or hashlib.sha1(f"{self.file}\n{self.text}".encode()).hexdigest()[:12]

    @property
    def key(self) -> tuple[str, str]:
        """What makes two lines one fact (a copy left by a pin that stopped half way): its id and its text
        exactly as written (hashed): `wifi: !@#` and `wifi: $%^` under one copied id are two facts."""
        return self.id, hashlib.sha256(self.text.encode()).hexdigest()

    @property
    def handle(self) -> str:
        """The fact alone, for when another has its id (a copied line): its id, a dot, and a hash of its
        file and text. Store.find takes it."""
        return f"{self.id}.{hashlib.sha256(f'{self.file}\n{self.text}'.encode()).hexdigest()[:8]}"

    @property
    def pinned(self) -> bool:
        return "pinned" in self.fields

    @property
    def active(self) -> bool:
        return "closed" not in self.fields and "replaced" not in self.fields

    @property
    def secret(self) -> bool:
        return self.file == SECRETS

    @property
    def name(self) -> str:
        """A secret's name (the part before the colon)."""
        return self.text.split(":", 1)[0].strip()

    @property
    def value(self) -> str:
        """A secret's value, exactly as it was saved (the part after the colon)."""
        raw = self.text.split(":", 1)[1].strip() if ":" in self.text else ""
        if raw.startswith('"'):
            with contextlib.suppress(ValueError):
                got = json.loads(raw)
                if isinstance(got, str):
                    return got
        return raw

    def line(self) -> str:
        fields = {"id": self.id, **self.fields}
        meta = " ".join(k if v == "" else f"{k}={v}" for k, v in fields.items())
        return f"{self.lead}{self.text} <!-- {meta} -->"


def parse_fields(meta: str) -> dict[str, str]:
    out = {}
    for part in meta.split():
        k, _, v = part.partition("=")
        out[k] = v
    return out


def parse_line(line: str, file: str) -> Fact | None:
    m = _ITEM.match(line)
    if not m or not m["text"]:
        return None
    return Fact(m["text"], file, parse_fields(m["meta"] or ""), m["lead"])


@dataclass
class Page:
    """One file: its lines, with the facts parsed."""
    file: str
    lines: list[str | Fact]

    @property
    def facts(self) -> list[Fact]:
        return [x for x in self.lines if isinstance(x, Fact)]

    def text(self) -> str:
        return "".join((x.line() if isinstance(x, Fact) else x) + "\n" for x in self.lines)


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if not s:
        raise ValueError("a name is needed (the person or project)")
    return s[:SLUG_MAX]


def where_file(where: str, name: str = "") -> str:
    where = (where or "core").strip().lower()
    if where not in PLACES:
        raise ValueError(f"where must be one of {', '.join(PLACES)}")
    if where in NAMED:
        return f"{where}/{slug(name)}.md"
    return SECRETS if where == "secrets" else f"{where}.md"


def named(file: str) -> str:
    """The name in a person's or project's file name ("people/purple-otter.md": purple-otter), which the
    guard looks at; the other files' names are fixed."""
    return file.rsplit("/", 1)[1].removesuffix(".md") if "/" in file else ""


def one_line(text: str) -> str:
    """A fact's text as it is written: one line, with no comment markers that would hide its id."""
    return " ".join(text.replace("<!--", "").replace("-->", "").split())


def encode(value: str) -> str:
    """A secret's value as it is written: a JSON string on one line, with nothing that ends a comment."""
    return json.dumps(value, ensure_ascii=True).replace("<", "\\u003c").replace(">", "\\u003e")


def _write_text(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:       # mkstemp makes it 0600
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    os.chmod(path, 0o600)


def _normal(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))


class Store:
    def __init__(self, root: Path):
        self.root = Path(root)

    # --- reading -----------------------------------------------------------------------------------

    def files(self) -> list[str]:
        """The fact files, secrets.md left out (relative paths, sorted)."""
        if not self.root.is_dir():
            return []
        found = [p.relative_to(self.root).as_posix() for p in self.root.rglob("*.md") if p.is_file()]
        return sorted(f for f in found if f != SECRETS and not f.startswith("."))

    def read(self, file: str) -> Page:
        """One file. A fact there twice (its id and text) is the first one (the other is dropped when it's
        saved); the same id with another text is another fact."""
        try:
            raw = (self.root / file).read_text(encoding="utf-8")
        except FileNotFoundError:
            return Page(file, [])
        lines: list[str | Fact] = []
        seen = set()
        for line in raw.splitlines():
            fact = parse_line(line, file)
            if fact and fact.key in seen:
                continue
            if fact:
                seen.add(fact.key)
            lines.append(fact if fact else line)
        return Page(file, lines)

    def facts(self, files: list[str] | None = None, inactive: bool = False) -> list[Fact]:
        """The facts of these files (all of them but secrets.md), each once (its id and text): the first
        file's (core.md)."""
        out, seen = [], set()
        for file in self.files() if files is None else files:
            for x in self.read(file).facts:
                if x.key not in seen and (inactive or x.active):
                    out.append(x)
                seen.add(x.key)
        return out

    def find(self, what: str, secrets: bool = False) -> list[Fact]:
        """Facts by id, or else those whose text has all of the words (secrets by name only)."""
        what = what.strip()
        pool = self.facts() + (self.facts([SECRETS]) if secrets else [])
        if "." in what and (handled := [f for f in pool if f.handle == what.lower()]):
            return handled
        exact = [f for f in pool if f.id == what.lower()]
        if exact:
            return exact
        words = _normal(what).split()
        if not words:
            return []
        hits = []
        for f in pool:
            have = set(_normal(f.name if f.secret else f"{f.file} {f.text}").split())
            if all(w in have for w in words):
                hits.append(f)
        return hits

    def secret(self, name: str) -> Fact | None:
        """One secret, by its name: exact first, else the only one whose name has all the words."""
        pool = self.facts([SECRETS])
        want = _normal(name)
        exact = [f for f in pool if _normal(f.name) == want]
        if exact:
            return exact[0]
        words = want.split()
        hits = [f for f in pool if words and all(w in _normal(f.name).split() for w in words)]
        return hits[0] if len(hits) == 1 else None

    def secret_names(self) -> list[str]:
        return [f.name for f in self.facts([SECRETS])]

    def secret_values(self) -> list[str]:
        return [v for v in (f.value for f in self.facts([SECRETS], inactive=True)) if v.strip()]

    @property
    def tombstones_file(self) -> Path:
        return beside(self.root, TOMBSTONES)

    def tombstones(self) -> tuple[bytes, dict[int, set[str]], dict[int, set[str]]]:
        """The salt and the hashes of every secret value saved: of its words, by number of words, and of
        the value as it is, by number of pieces (guard.py)."""
        try:
            lines = self.tombstones_file.read_text(encoding="utf-8").splitlines()
        except (FileNotFoundError, UnicodeDecodeError):
            return b"", {}, {}
        salt, buried, raw = b"", {}, {}
        for line in lines:
            parts = line.split()
            if len(parts) != 2:
                continue
            if parts[0] == "salt":
                with contextlib.suppress(ValueError):
                    salt = bytes.fromhex(parts[1])
            elif parts[1].isdigit():
                buried.setdefault(int(parts[1]), set()).add(parts[0])
            elif parts[1].startswith("=") and parts[1][1:].isdigit():
                raw.setdefault(int(parts[1][1:]), set()).add(parts[0])
        return salt, buried, raw

    def guard(self) -> Guard:
        """What must never be shown: the secrets' values now, and every one saved before."""
        return Guard(self.secret_values(), *self.tombstones())

    @staticmethod
    def _kept(salt: bytes, buried: dict, raw: dict) -> set[tuple[str, str]]:
        return ({(h, str(n)) for n, hs in buried.items() for h in hs}
                | {(h, f"={n}") for n, hs in raw.items() for h in hs})

    def bury(self, values: list[str]) -> None:
        """Add these values to the tombstones (those already there are kept once)."""
        values = [v for v in values if str(v).strip()]
        if not values:
            return
        with writing(self.root):
            salt, buried, raw = self.tombstones()
            path = self.tombstones_file
            try:
                old = path.read_text(encoding="utf-8").splitlines()
            except (FileNotFoundError, UnicodeDecodeError):
                old = []
            if not salt:
                salt = os.urandom(16)
                old = [f"salt {salt.hex()}"]
            kept, new = self._kept(salt, buried, raw), []
            for v in values:
                for mark in marks(salt, v):
                    if mark not in kept:
                        kept.add(mark)
                        new.append(" ".join(mark))
            if new or not path.exists():
                _write_text(path, "".join(line + "\n" for line in old + new))

    def bury_secrets(self) -> None:
        """Keep the hashes of each secret now in secrets.md (one written by hand too): done before anything
        that changes the files, and before a search, so a value written there by hand stays out after it's
        forgotten, changed or wiped."""
        values = self.secret_values()
        if not values:
            return
        salt, buried, raw = self.tombstones()
        if salt and all(m in self._kept(salt, buried, raw) for v in values for m in marks(salt, v)):
            return
        self.bury(values)

    def count(self) -> int:
        return len(self.files()) + (1 if (self.root / SECRETS).is_file() else 0)

    def has_anything(self) -> bool:
        """Is there anything in the memory folder to wipe: any file at all, the index included."""
        return self.root.is_dir() and any(p.is_file() or p.is_symlink() for p in self.root.rglob("*"))

    # --- writing -----------------------------------------------------------------------------------

    def write(self, page: Page) -> None:
        """Save one file atomically: a temporary file next to it, renamed over it."""
        from ..config import _private
        path = self.root / page.file
        _private(self.root)
        if path.parent != self.root:
            _private(path.parent)
        _write_text(path, page.text())

    def save(self, text: str, where: str = "core", name: str = "", pinned: bool = False, auto: bool = False) -> Fact:
        """Add a fact (the same text already there is kept, not doubled). For a secret, `name` is its name
        and `text` its value, kept exactly as it is. auto: saved by extraction (marked `auto`)."""
        file = where_file(where, name)
        value = text
        if file == SECRETS and auto:
            raise ValueError("extraction never saves secrets")
        if file == SECRETS:
            if not value.strip():
                raise ValueError("nothing to save")
            name = one_line(name.replace(":", " "))
            if not name:
                raise ValueError("a secret needs a name (what it's for)")
            text = f"{name}: {encode(value)}"
        else:
            text = one_line(text)
            if not text:
                raise ValueError("nothing to save")
        with writing(self.root):
            self.bury_secrets()
            if file == SECRETS:
                self.bury([value])
            page = self.read(file)
            if not page.lines:
                title = TITLES.get(where.strip().lower()) or " ".join(name.split())
                page.lines += [f"# {title}", ""]
            for f in page.facts:
                same = (_normal(f.name) == _normal(name)) if file == SECRETS else (_normal(f.text) == _normal(text))
                if f.active and same:
                    f.text = text
                    f.fields["used"] = today()
                    if pinned:
                        f.fields["pinned"] = ""
                    self.write(page)
                    return f
            fact = Fact(text, file, {"id": self._new_id(), "saved": now() if auto else today(),
                                     **({"pinned": ""} if pinned else {}), **({"auto": now()} if auto else {})})
            page.lines.append(fact)
            self.write(page)
            return fact

    def _new_id(self) -> str:
        taken = {f.id for f in self.facts(inactive=True) + self.facts([SECRETS], inactive=True)}
        while True:
            new = _random.token_hex(6)          # 48 bits, as wide as an id taken from the text
            if new not in taken:
                return new

    def _change(self, fact: Fact, how) -> Fact:
        """Apply `how(page, fact)` to the fact as it is in its file now."""
        with writing(self.root):
            self.bury_secrets()
            page = self.read(fact.file)
            for f in page.facts:
                if f.key == fact.key:
                    how(page, f)
                    self.write(page)
                    return f
        raise ValueError("that memory is gone")

    def remove(self, fact: Fact) -> None:
        """Forget a fact: every copy of its id, in whichever file."""
        with writing(self.root):
            self.bury_secrets()
            if not self._drop(fact, self.files() + [SECRETS]):
                raise ValueError("that memory is gone")

    def _drop(self, fact: Fact, files: list[str]) -> list[str]:
        """Remove this fact, every copy of it (its id and text), from these files (writing() held); the files
        it was in."""
        out = []
        for file in files:
            page = self.read(file)
            kept = [x for x in page.lines if not (isinstance(x, Fact) and x.key == fact.key)]
            if len(kept) != len(page.lines):
                page.lines = kept
                self.write(page)
                self._tidy(file)
                out.append(file)
        return out

    def _tidy(self, file: str) -> None:
        """A person's or project's file with no facts left (only its heading) is removed (writing() held)."""
        page = self.read(file)
        if "/" in file and all(isinstance(x, str) and (not x.strip() or x.startswith("#")) for x in page.lines):
            with contextlib.suppress(OSError):
                (self.root / file).unlink()

    def pin(self, fact: Fact, on: bool = True) -> Fact:
        """Pin a fact (kept in the core, first): one in another file moves to core.md."""
        if fact.secret:
            raise ValueError("secrets can't be pinned")
        if not on:
            return self._change(fact, lambda page, f: f.fields.pop("pinned", None))
        with writing(self.root):
            self.bury_secrets()
            core = self.read("core.md")
            there = next((f for f in core.facts if f.key == fact.key), None)
            if there is None:
                now = next((f for f in self.read(fact.file).facts if f.key == fact.key), None)
                if now is None:
                    raise ValueError("that memory is gone")
                if not core.lines:
                    core.lines += [f"# {TITLES['core']}", ""]
                there = Fact(now.text, "core.md", {"id": now.id, **now.fields, "pinned": ""})
                core.lines.append(there)
                self.write(core)        # the new copy first: a failed write leaves the old one where it was
            elif not there.pinned:
                there.fields["pinned"] = ""
                self.write(core)
            # Then the old copy, and any other: a pin that stopped here is done again without a second copy.
            self._drop(there, [f for f in self.files() if f != "core.md"])
            return there

    def touch(self, facts: list[Fact]) -> None:
        """Mark facts as used today (search returned them): written only when the date changes."""
        day = today()
        by_file: dict[str, set[tuple[str, str]]] = {}
        for f in facts:
            if f.fields.get("used") != day:
                by_file.setdefault(f.file, set()).add(f.key)
        if not by_file:
            return
        with writing(self.root):
            for file, ids in by_file.items():
                page = self.read(file)
                for f in page.facts:
                    if f.key in ids:
                        f.fields["used"] = day
                self.write(page)

    def update(self, fact: Fact, text: str, auto: bool = False) -> Fact:
        """New words for a fact (auto: by extraction, which marks it and counts it as used)."""
        def how(page: Page, f: Fact) -> None:
            f.text = one_line(text)
            if auto:
                f.fields.update(used=today(), auto=now())
        return self._change(fact, how)

    def close(self, fact: Fact) -> Fact:
        """A finished loop: kept in the file, no longer searched or in the core."""
        return self._change(fact, lambda page, f: f.fields.update(closed=today()))

    def replace(self, fact: Fact, text: str, auto: bool = False) -> Fact:
        """A fact that is no longer true: the new one is saved and the old one marked as replaced by it."""
        with writing(self.root):
            new = Fact(one_line(text), fact.file, {"id": self._new_id(), "saved": now() if auto else today(),
                                                   **({"auto": now()} if auto else {})})

            def swap(page: Page, f: Fact) -> None:
                f.fields["replaced"] = new.id
                page.lines.insert(page.lines.index(f) + 1, new)
            self._change(fact, swap)
            return new

    def wipe(self) -> bool:
        """Delete everything remembered: the memory folder, index included. True if there was anything in
        it. The tombstones stay (they hold no value, only hashes): history.jsonl still has what was said,
        and old secrets in it stay out of search; a secret written by hand is added to them first."""
        with writing(self.root):
            if not self.root.is_dir():
                return False
            found = self.has_anything()
            self.bury_secrets()
            shutil.rmtree(self.root)
            return found

