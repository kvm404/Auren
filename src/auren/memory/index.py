"""Keyword search over the memory files and history.jsonl: SQLite FTS5, ranked by BM25 (decision 0004).

The index (index.sqlite in the memory folder) is only a cache of the files. Before each search it is
brought up to date: the facts are indexed again whenever a file's mtime or size changed, and the new
lines at the end of history.jsonl are added (all of it again if the file was replaced or got shorter).
A corrupt index is deleted and built again, holding the files' lock alone (no other search reads it
meanwhile); one that is only busy (another search is writing it) is waited for, then the search fails, and
the index is kept. Its record of the files it has read keeps their names hashed. A search holds the files' lock shared
(store.reading) from reading the secrets to filtering what it found, so a secret saved meanwhile, in this
process or another, waits for it, and the next search knows it.

secrets.md is never indexed. Past exchanges that mention passwords, PINs, keys, codes or tokens, or that
fetched a secret, are left out too, and the rest is redacted. Nothing that holds the value of a secret,
saved now or ever before (guard.py), is indexed or returned: a fact, an exchange, or a file's name.
"""

from __future__ import annotations

import contextlib
import datetime
import hashlib
import json
import logging
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from .guard import Guard
from .store import SECRETS, Fact, Store, named, reading, writing

log = logging.getLogger(__name__)

VERSION = "3"                                   # 3: secure delete
NAME = "index.sqlite"
BUSY = 10_000           # ms a search waits for another that is writing the index

# What SQLite says of an index that can't be read and is built again; anything else (a lock held too
# long) is raised, and the index kept.
_CORRUPT = ("not a database", "malformed", "no such table", "no such column", "has no column")


def corrupt(e: sqlite3.DatabaseError) -> bool:
    text = str(e).lower()
    if "locked" in text or "busy" in text:
        return False
    return any(m in text for m in _CORRUPT)

# Words that say nothing about what is being looked for ("what's my sister's name").
STOP = frozenset("""a an and any are as at be been but by can did do does for from had has have he her his how i
if in is it its just me my of on or our she so that the their them then there they this to was we were what
when where which who whom why will with would you your yours about tell know remember again s t d ll m re ve
""".split())

# Secrets as people say them, which safety.mentions_secrets (made for paths and commands) misses. It errs
# on the side of leaving an exchange out: "the key to the shed" is not searched either.
SPOKEN_SECRETS = re.compile(
    r"\bpins?\b|\bpass\s?(?:word|code|phrase)s?\b|\bcredentials?\b|\bpassw?d\b"
    r"|\bkeys?\b(?!\s*(?:binds?|binding|board|stroke|press|shortcut|combo|chord))"
    r"|\b(?:2fa|otp|mfa|recovery|backup|security|verification|auth|authentication|access|login|door|alarm|gate)"
    r"\s+codes?\b"
    r"|\bcodes?\b.{0,40}\d|\d.{0,40}\bcodes?\b"
    r"|\b(?:cvv|cvc|ssn|iban|seed\s+phrase|mnemonic)\b", re.I)


@dataclass
class Hit:
    kind: str           # "fact" or "exchange"
    ref: str            # a fact: "<file>#<id>"; an exchange: "history:<byte offset>"
    at: str             # an exchange's date
    text: str           # what is shown to the brain

    @property
    def file(self) -> str:
        return self.ref.split("#", 1)[0]

    @property
    def id(self) -> str:
        return self.ref.split("#", 1)[1] if "#" in self.ref else ""


def query(words: str) -> str:
    """The FTS5 query for some words: any of them (BM25 ranks those with more first), stop words dropped."""
    terms = [t for t in re.findall(r"\w+", words.lower())]
    kept = [t for t in terms if t not in STOP] or terms
    seen: list[str] = []
    for t in kept:
        if t not in seen:
            seen.append(t)
    return " OR ".join(f'"{t}"' for t in seen)


def place(file: str) -> str:
    """A file's name as words: "people/sam-lee.md" is "people sam lee"."""
    return Path(file).with_suffix("").as_posix().replace("/", " ").replace("-", " ")


def fact_body(f: Fact) -> str:
    """What a fact is found by: its text, and the name of its file (a person's or project's name)."""
    return f"{f.text}\n{place(f.file)}"


# A secret-named assignment with a space round its "=" (GITHUB_TOKEN = x), which the redactor's NAME=value
# lets by.
SPACED_ASSIGNMENT = re.compile(
    r"\b\w*(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|PASS|CREDENTIALS?)\w*(?:\s+=\s*|=\s+)\S", re.I)


def secretive(*texts: str, guard: Guard | None = None) -> bool:
    """The one check for a secret, wherever memory shows or keeps text (the index, extraction, the Memory
    page, imports): any of them holds a saved secret's value (guard), speaks of one (safety.mentions_secrets,
    SPOKEN_SECRETS), holds a credential the profile's redactor knows (a token, a Bearer credential, a key in
    a URL, NAME=value), or a secret-named assignment with spaces (SPACED_ASSIGNMENT)."""
    from ..profile.redact import has_credential
    from ..safety import mentions_secrets
    for t in texts:
        if t and (mentions_secrets(t) or SPOKEN_SECRETS.search(t) or has_credential(t)
                  or SPACED_ASSIGNMENT.search(t)):
            return True
    return bool(guard and guard.holds(*texts))


def exchange(record: dict, guard: Guard | None = None) -> str | None:
    """A history record as it is indexed and shown, or None if it's left out, whole (guard: the secrets'
    values, which it mustn't hold; secretive)."""
    said, reply = str(record.get("transcript") or "").strip(), str(record.get("reply") or "").strip()
    if record.get("source") == "forget" or not said or "memory_secret" in (record.get("tools") or []):
        return None
    if secretive(said, reply, guard=guard):
        return None
    return f"You said: {said}\nAuren: {reply}" if reply else f"You said: {said}"


def day(at) -> str:
    """A history record's date: the daemon writes `at` as seconds since the epoch."""
    if isinstance(at, (int, float)) and not isinstance(at, bool):
        return datetime.datetime.fromtimestamp(at).date().isoformat()
    return str(at or "")[:10]


class Index:
    def __init__(self, store: Store, history: Path):
        self.store = store
        self.history = Path(history)
        self.path = store.root / NAME

    def search(self, words: str, facts: int = 5, exchanges: int = 3) -> list[Hit]:
        """The best matching facts, then the best matching past exchanges."""
        q = query(words)
        if not q:
            return []
        self.store.bury_secrets()               # a secret written by hand stays out after it's removed
        try:
            with reading(self.store.root):
                return self._search(q, facts, exchanges)
        except sqlite3.DatabaseError as e:
            if not corrupt(e):
                raise
        # Built again holding the files' lock alone: another search can't be reading (or building) it meanwhile.
        with writing(self.store.root):
            try:
                return self._search(q, facts, exchanges)     # built again by another search while this waited
            except sqlite3.DatabaseError as e:
                if not corrupt(e):
                    raise
                log.warning("memory index unreadable (%s): building it again", e)
            self.drop()
            return self._search(q, facts, exchanges)

    def _search(self, q: str, facts: int, exchanges: int) -> list[Hit]:
        """The search, the files' lock held: the guard, the index brought up to date, and what it found."""
        guard = self.store.guard()
        with contextlib.closing(self._open()) as db:
            self._sync(db, guard)
            hits = self._query(db, q, "fact", facts) + self._query(db, q, "exchange", exchanges)
        return [h for h in hits if not guard.holds(h.text, named(h.file))]

    def drop(self) -> None:
        for suffix in ("", "-journal", "-wal", "-shm"):
            with contextlib.suppress(FileNotFoundError):
                Path(f"{self.path}{suffix}").unlink()

    # --- inside --------------------------------------------------------------------------------------

    def _open(self) -> sqlite3.Connection:
        from ..config import _private
        _private(self.store.root)
        new = not self.path.exists()
        db = sqlite3.connect(self.path, timeout=BUSY / 1000)
        try:
            if new:
                self.path.chmod(0o600)
            db.execute(f"PRAGMA busy_timeout = {BUSY}")
            db.execute("PRAGMA secure_delete = ON")      # what is deleted (a secret found later) is overwritten
            db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
            db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS docs USING fts5("
                       "body, kind UNINDEXED, ref UNINDEXED, at UNINDEXED, shown UNINDEXED, tokenize='porter unicode61')")
            if self._meta(db, "version") != VERSION:
                # FTS5 takes deleted rows out of its index at once too, not at a later merge. An index from
                # before that (or before secure_delete) is emptied and rebuilt: VACUUM drops the old pages.
                db.execute("INSERT INTO docs (docs, rank) VALUES ('secure-delete', 1)")
                db.execute("DELETE FROM docs")
                db.execute("DELETE FROM meta")
                self._set(db, "version", VERSION)
                db.commit()
                db.execute("VACUUM")
        except BaseException:
            db.close()
            raise
        return db

    @staticmethod
    def _meta(db: sqlite3.Connection, key: str) -> str | None:
        row = db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    @staticmethod
    def _set(db: sqlite3.Connection, key: str, value: str) -> None:
        db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))

    def _secrets_signature(self) -> str:
        """Only when secrets.md or the tombstones changed, not what is in them (the index never holds them)."""
        out = []
        for path in (self.store.root / SECRETS, self.store.tombstones_file):
            try:
                st = path.stat()
            except OSError:
                out.append("-")
                continue
            out.append(f"{st.st_mtime_ns} {st.st_size}")
        return " ".join(out)

    def _signature(self) -> str:
        out = []
        for f in self.store.files():
            with contextlib.suppress(OSError):
                st = (self.store.root / f).stat()
                out.append([f, st.st_mtime_ns, st.st_size])
        return json.dumps(out)

    def _sync(self, db: sqlite3.Connection, guard: Guard) -> None:
        # Write-locked from the first read: two searches at once (tools run in threads, `auren memory` in
        # another process) would otherwise both read the same history offset and add its lines twice.
        db.execute("BEGIN IMMEDIATE")
        # Hashed: the files' names (a person's, a project's) aren't kept in the index as they are.
        sig = hashlib.sha256((self._signature() + "\n" + self._secrets_signature()).encode()).hexdigest()
        if self._meta(db, "files") != sig:              # a secret saved: facts are read again without it
            db.execute("DELETE FROM docs WHERE kind = 'fact'")
            db.executemany("INSERT INTO docs (body, kind, ref, at, shown) VALUES (?, 'fact', ?, '', ?)",
                           [(fact_body(f), f"{f.file}#{f.id}", f.text) for f in self.store.facts()
                            if not guard.holds(f.text, named(f.file))])
            self._set(db, "files", sig)
        secrets = self._secrets_signature()
        if self._meta(db, "secrets") != secrets:        # and past exchanges too
            self._set(db, "history", "{}")
            self._set(db, "secrets", secrets)
        self._sync_history(db, guard)
        db.commit()

    def _sync_history(self, db: sqlite3.Connection, guard: Guard) -> None:
        try:
            st = self.history.stat()
        except OSError:
            st = None
        known = json.loads(self._meta(db, "history") or "{}")
        start = int(known.get("offset", 0))
        if st is None or known.get("inode") != st.st_ino or st.st_size < start:
            db.execute("DELETE FROM docs WHERE kind = 'exchange'")
            start = 0
        if st is None:
            self._set(db, "history", "{}")
            return
        if st.st_size == start:
            return
        with self.history.open("rb") as f:
            f.seek(start)
            chunk = f.read(st.st_size - start)
        end = chunk.rfind(b"\n") + 1              # only whole lines: the daemon may be writing the last one
        rows, offset = [], start
        for raw in chunk[:end].splitlines(keepends=True):
            at = offset
            offset += len(raw)
            try:
                record = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(record, dict):
                continue
            shown = exchange(record, guard)
            if shown:
                rows.append((shown, f"history:{at}", day(record.get("at")), shown))
        db.executemany("INSERT INTO docs (body, kind, ref, at, shown) VALUES (?, 'exchange', ?, ?, ?)", rows)
        self._set(db, "history", json.dumps({"inode": st.st_ino, "offset": start + end}))

    @staticmethod
    def _query(db: sqlite3.Connection, q: str, kind: str, limit: int) -> list[Hit]:
        if limit <= 0:
            return []
        rows = db.execute("SELECT kind, ref, at, shown FROM docs WHERE docs MATCH ? AND kind = ? "
                          "ORDER BY bm25(docs) LIMIT ?", (q, kind, limit)).fetchall()
        return [Hit(*r) for r in rows]
