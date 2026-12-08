"""auren memory import: facts from history.jsonl and from an Obsidian vault (decision 0004, plan PR 3).

    auren memory import history [--preview] [--restart] [--batch N]
    auren memory import obsidian [vault] [--folder F]... [--tag T]... [--preview] [--batch N]

Both read their source in batches. Each batch goes through `extract` (memory.extract.facts: the one-off
model call extraction makes, which writes nothing), and the facts it would add are shown before anything is
saved: only a "yes" saves that batch, anything else stops there with nothing written for it. `--preview`
shows every batch and saves nothing.

Only additions are kept: an import reads the past, so it never updates, replaces or closes a fact saved
since (nor marks one as used). Saving goes only through memory.extract.apply, holding memory.LOCK and the
files' lock alone, as a memory tool does: a fact already saved isn't doubled, and nothing is saved if memory
was turned off, or switched or wiped, since the import began (its generation, taken before anything is
read or shown). What extraction leaves out stays out (secrets, health and money without "remember"), and an
addition is also left out here if it holds a saved secret's value or looks like a password, key or token
(index.secretive, the one detector, and NAME = value). History goes through
index.exchange first, as search does: exchanges about secrets are never read.

The history import can be resumed: how far it got is kept in `memory.imported`, next to the memory folder,
written after the batch it follows is saved (so only while memory is on, after a "yes"). It is the import's
own; extraction's checkpoint (memory/.extracted) is never moved. A history.jsonl that was replaced or got
shorter starts again from its beginning. A wipe removes memory.imported too.

Memory off (or macOS): both commands say so and stop before reading anything, and make no file.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sys
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from .extract import Exchange, Op, apply, facts
from .store import _normal, beside, writing

IMPORTED = ".imported"          # memory.imported: the memory folder's name with this after it
BATCH = 20                      # history exchanges, or note chunks, a batch
CHUNK = 4000                    # characters of a note given as one exchange
USAGE = ("usage: auren memory import history [--preview] [--restart] [--batch N]\n"
         "       auren memory import obsidian [vault] [--folder F]... [--tag T]... [--preview] [--batch N]")

# The one place the importer gets its facts from: extract(exchanges, store=, ask=) -> list[Op].
extract = facts


# --- what is kept --------------------------------------------------------------------------------------

def secret_like(*texts: str, guard=None) -> bool:
    """Does any of these hold a saved secret's value, or look like a password, PIN, key or token? The one
    detector, index.secretive."""
    from .index import secretive
    return secretive(*texts, guard=guard)


@dataclass
class Picked:
    new: list[Op]               # additions to be saved
    known: int = 0              # already saved (the same words), or a change to a saved fact
    secret: int = 0             # left out: they hold or look like a secret


def keep(ops: list[Op], store, seen: set[str]) -> Picked:
    """The additions that would be saved: not secret, not saved already (nor earlier in this import), each
    once. `seen` gathers the ones kept."""
    guard = store.guard()
    have = {_normal(f.text) for f in store.facts()} | seen
    out = Picked([])
    for op in ops:
        if op.op != "add":
            out.known += 1
            continue
        if secret_like(op.text, op.name, guard=guard):
            out.secret += 1
            continue
        key = _normal(op.text)
        if not key or key in have:
            out.known += 1
            continue
        have.add(key)
        out.new.append(op)
    seen |= {_normal(op.text) for op in out.new}
    return out


# --- saving --------------------------------------------------------------------------------------------

class Changed(Exception):
    """Memory was turned off, switched or wiped since the import began: nothing more is saved."""


def _same(gen: int | None) -> bool:
    from .. import memory
    return memory.enabled() and gen is not None and memory.generation() == gen


def save(ops: list[Op], gen: int | None, progress: dict | None = None) -> int:
    """Apply these (memory.extract.apply: looked at again against the files as they are now) and, after
    them, the progress; the number saved. Raises Changed if memory is off or its generation isn't `gen`."""
    from .. import memory
    if not _same(gen):
        raise Changed
    done = apply(ops, store=memory.open_store(), gen=gen)
    if done is None:
        raise Changed
    if progress is not None:
        _save_progress(progress, gen)
    return len(done)


def progress_file() -> Path:
    from .. import memory
    return beside(memory.ROOT, IMPORTED)


def read_progress() -> dict:
    try:
        got = json.loads(progress_file().read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def _save_progress(progress: dict, gen: int | None) -> None:
    """memory.imported, under the files' lock with memory on in `gen`. Another import that got further in
    the same history (another process, meanwhile) is kept: progress never goes back."""
    from .. import memory
    with memory.LOCK, writing(memory.ROOT):
        if not _same(gen):
            return
        now = read_progress()
        new, old = progress.get("history") or {}, now.get("history") or {}
        if (new and old and old.get("head") == new.get("head")
                and isinstance(old.get("at"), int) and old["at"] > new.get("at", 0)):
            return
        _write_progress({**now, **progress})


def _write_progress(progress: dict) -> None:
    """memory.imported, written atomically (the files' lock is held, and memory is on)."""
    path = progress_file()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(progress, f)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


# --- the preview and the question ----------------------------------------------------------------------

def _show(got: Picked, what: str, out) -> None:
    out(f"\n{what}: {len(got.new)} new fact{'s' if len(got.new) != 1 else ''}")
    for i, op in enumerate(got.new, 1):
        out(f"  {i}. {op.describe()}")
    notes = []
    if got.known:
        notes.append(f"{got.known} already saved")
    if got.secret:
        notes.append(f"{got.secret} left out: {'they look' if got.secret > 1 else 'it looks'} like a secret")
    if notes:
        out("  (" + "; ".join(notes) + ")")


def _yes(ask, prompt: str) -> bool:
    from ..safety import parse_answer
    try:
        answer = ask(prompt)
    except (EOFError, KeyboardInterrupt):
        return False
    answer = (answer or "").strip()
    return answer.lower() == "y" or parse_answer(answer) == "yes"


def _batches(items: list, size: int) -> Iterator[list]:
    for i in range(0, len(items), size):
        yield items[i:i + size]


@dataclass
class Result:
    saved: int = 0
    shown: int = 0              # facts shown
    stopped: bool = False       # declined, memory changed, or no model answered
    failed: bool = False        # memory changed meanwhile, or no model answered


CHANGED = "Memory was turned off or wiped meanwhile: nothing more was saved."


def run(batches: Iterator[tuple[str, list[Exchange], dict | None]], gen: int | None, preview: bool, ask, out,
        model=None) -> Result:
    """Each batch (what it is, its exchanges, the progress once it's saved): extracted, shown, and saved on a
    yes, if memory is still on in generation `gen`. A batch with nothing new moves the progress on only
    together with the next one saved. `model(system, message) -> str` stands in for the model call."""
    from .. import memory
    from ..brain import BrainError
    st = memory.open_store()
    res = Result()
    seen: set[str] = set()
    behind = None                   # the progress of batches with nothing new after the last one saved
    for what, exchanges, progress in batches:
        if not _same(gen):
            out(CHANGED)
            res.stopped = res.failed = True
            return res
        try:
            ops = extract([ex for ex in exchanges if ex.said], store=st, ask=model) if exchanges else []
        except BrainError as e:            # UsageLimit too: stop here; what was saved keeps its place
            out(f"No model answered ({str(e)[:200]}): stopped; nothing from this batch was saved. "
                "Run it again to go on from here.")
            if behind is not None and res.saved and not preview:
                with contextlib.suppress(Changed):
                    save([], gen, behind)
            res.stopped = res.failed = True
            return res
        got = keep(ops, st, seen)
        if not got.new:
            behind = progress
            continue
        behind = None
        _show(got, what, out)
        res.shown += len(got.new)
        if preview:
            continue
        if not _yes(ask, "Save these? [y/N] "):
            out("Stopped: nothing from this batch was saved.")
            res.stopped = True
            return res
        try:
            res.saved += save(got.new, gen, progress)
        except Changed:
            out(CHANGED)
            res.stopped = res.failed = True
            return res
    if behind is not None and res.saved and not preview:    # after a yes: the rest had nothing new
        with contextlib.suppress(Changed):
            save([], gen, behind)
    return res


def _done(res: Result, preview: bool, out) -> int:
    if preview:
        out(f"\nPreview: {res.shown} fact{'s' if res.shown != 1 else ''} would be saved. Nothing was saved.")
        return 1 if res.failed else 0
    if not res.shown and not res.failed:
        out("Nothing new to import.")
        return 0
    if res.shown:
        out(f"\nSaved {res.saved} fact{'s' if res.saved != 1 else ''}.")
    return 1 if res.failed else 0


# --- history.jsonl -------------------------------------------------------------------------------------

def _hash(line: bytes) -> str:
    return hashlib.sha256(line).hexdigest()[:16]


def _line_before(data: bytes, at: int) -> bytes:
    """The line that ends at `at` (with its newline)."""
    return data[data.rfind(b"\n", 0, at - 1) + 1:at] if at > 0 else b""


def _resume(data: bytes, seen: dict) -> int:
    """Where to go on from: the offset saved, if history.jsonl is the same file (its first line) and still
    holds what was read up to there (the line before it); else its beginning."""
    at = seen.get("at", 0)
    if not isinstance(at, int) or isinstance(at, bool) or at <= 0 or at > len(data) or data[at - 1:at] != b"\n":
        return 0
    head = data[:data.find(b"\n") + 1]
    if seen.get("head") != _hash(head) or seen.get("before") != _hash(_line_before(data, at)):
        return 0
    return at


def history_batches(path: Path, size: int, restart: bool = False) -> Iterator[tuple[str, list[Exchange], dict]]:
    """history.jsonl from where the last import stopped, `size` exchanges a batch. Exchanges index.exchange
    leaves out (about secrets, forgotten, a secret saved) aren't given to the model."""
    from .. import memory
    from .index import day, exchange
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return
    head = _hash(data[:data.find(b"\n") + 1])
    start = 0 if restart else _resume(data, read_progress().get("history") or {})
    guard = memory.open_store().guard()
    records: list[tuple[int, str, Exchange | None]] = []        # (end offset, day, exchange)
    at = start
    for raw in data[start:].splitlines(keepends=True):
        if not raw.endswith(b"\n"):                 # a line still being written: next time
            break
        at += len(raw)
        try:
            record = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        said, reply = str(record.get("transcript") or "").strip(), str(record.get("reply") or "").strip()
        ok = exchange(record, guard) is not None and reply != "(cancelled)"
        records.append((at, day(record.get("at")), Exchange(said, reply, record.get("at") or "", at) if ok else None))
    for n, batch in enumerate(_batches(records, size), 1):
        days = [d for _, d, _ in batch if d]
        span = f"{days[0]} to {days[-1]}" if days and days[0] != days[-1] else (days[0] if days else "")
        what = f"History, batch {n} ({len(batch)} exchanges{', ' + span if span else ''})"
        end = batch[-1][0]
        progress = {"history": {"at": end, "head": head, "before": _hash(_line_before(data, end))}}
        yield what, [ex for _, _, ex in batch if ex is not None], progress


def _gen() -> int | None:
    """The generation the import goes by, taken before anything is read or shown."""
    from .. import memory
    return memory.generation()


def import_history(preview: bool = False, restart: bool = False, size: int = BATCH,
                   ask=input, out=print, model=None) -> int:
    from .. import memory
    gen = _gen()
    path = memory.HISTORY_FILE
    if not path.is_file():
        out(f"There is no history to import ({path}).")
        return 0
    res = run(history_batches(path, size, restart), gen, preview, ask, out, model)
    return _done(res, preview, out)


# --- Obsidian ------------------------------------------------------------------------------------------

_TAG = re.compile(r"(?<![\w&/#])#([A-Za-z0-9_][\w/-]*)")
_FENCE = re.compile(r"^\s*(```|~~~)")


def vaults() -> list[Path]:
    """The vaults Obsidian knows (its obsidian.json, the Flatpak's too), the open one first."""
    from .. import config
    places = [config._xdg("XDG_CONFIG_HOME", config.HOME / ".config") / "obsidian/obsidian.json",
              config.HOME / ".var/app/md.obsidian.Obsidian/config/obsidian/obsidian.json"]
    found: list[tuple[bool, Path]] = []
    for place in places:
        try:
            known = json.loads(place.read_text(encoding="utf-8")).get("vaults") or {}
        except (OSError, UnicodeDecodeError, ValueError, AttributeError):
            continue
        for v in known.values() if isinstance(known, dict) else ():
            if isinstance(v, dict) and isinstance(v.get("path"), str) and Path(v["path"]).is_dir():
                found.append((not v.get("open"), Path(v["path"])))
    seen, out = set(), []
    for _, p in sorted(found, key=lambda x: x[0]):
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


@dataclass
class Note:
    file: str                   # relative to the vault
    body: str                   # without its front matter
    tags: set[str]


def _split(raw: str) -> tuple[str, str]:
    """A note's front matter (between --- lines at its top) and its body."""
    if raw.startswith("---\n"):
        end = raw.find("\n---", 4)
        if end != -1:
            return raw[4:end], raw[end + 4:].lstrip("\n")
    return "", raw


def _front_tags(front: str) -> set[str]:
    tags: set[str] = set()
    lines = front.splitlines()
    for i, line in enumerate(lines):
        key, _, rest = line.partition(":")
        if key.strip().lower() not in ("tags", "tag"):
            continue
        rest = rest.strip()
        if rest:
            tags |= {t.strip(" '\"#") for t in rest.strip("[]").split(",")}
        for more in lines[i + 1:]:
            m = re.match(r"^\s*-\s*(.+)$", more)
            if not m:
                break
            tags.add(m[1].strip(" '\"#"))
    return {t.lower() for t in tags if t}


def _body_tags(body: str) -> set[str]:
    tags, fenced = set(), False
    for line in body.splitlines():
        if _FENCE.match(line):
            fenced = not fenced
            continue
        if not fenced:
            tags |= {t.lower() for t in _TAG.findall(line)}
    return tags


def notes(vault: Path) -> list[Note]:
    """The vault's Markdown notes, its hidden folders (.obsidian, .trash) left out."""
    out = []
    for p in sorted(vault.rglob("*.md")):
        rel = p.relative_to(vault)
        if any(part.startswith(".") for part in rel.parts) or not p.is_file():
            continue
        try:
            raw = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        front, body = _split(raw)
        out.append(Note(rel.as_posix(), body, _front_tags(front) | _body_tags(body)))
    return out


def _tagged(note: Note, tag: str) -> bool:
    """A tag picks itself and the tags under it (#area picks #area/home)."""
    tag = tag.lstrip("#").lower()
    return any(t == tag or t.startswith(tag + "/") for t in note.tags)


def _in(note: Note, folder: str) -> bool:
    folder = folder.strip("/")
    return not folder or note.file == folder or note.file.startswith(folder + "/")


def _hidden(text: str, guard) -> bool:
    """A name not to read or show: it holds a saved secret's value, or looks like a secret."""
    return secret_like(text, guard=guard)


def readable(all_notes: list[Note], guard) -> list[Note]:
    """The notes an import may read: not those whose path says they hold secrets (passwords.md) or holds a
    saved secret's value. Their tags too: a tag like that is dropped from the note."""
    out = []
    for n in all_notes:
        if _hidden(n.file, guard):
            continue
        out.append(Note(n.file, n.body, {t for t in n.tags if not _hidden(t, guard)}))
    return out


def select(all_notes: list[Note], folders: list[str], tags: list[str]) -> list[Note]:
    """The notes in any of these folders or with any of these tags."""
    return [n for n in all_notes if any(_in(n, f) for f in folders) or any(_tagged(n, t) for t in tags)]


def _summary(all_notes: list[Note], out) -> None:
    folders: dict[str, int] = {}
    tags: dict[str, int] = {}
    for n in all_notes:
        top = n.file.split("/", 1)[0] if "/" in n.file else "(top level)"
        folders[top] = folders.get(top, 0) + 1
        for t in n.tags:
            tags[t] = tags.get(t, 0) + 1
    out("Folders: " + ", ".join(f"{f} ({c})" for f, c in sorted(folders.items())))
    if tags:
        out("Tags: " + ", ".join(f"#{t} ({c})" for t, c in sorted(tags.items())))


def chunks(body: str, size: int = CHUNK) -> list[str]:
    """A note's body in pieces of at most about `size` characters, split between paragraphs."""
    out, now = [], ""
    for para in re.split(r"\n\s*\n", body.strip()):
        if now and len(now) + len(para) + 2 > size:
            out.append(now)
            now = ""
        now = f"{now}\n\n{para}" if now else para
        while len(now) > size:
            out.append(now[:size])
            now = now[size:]
    if now.strip():
        out.append(now)
    return out


def import_obsidian(vault: str | None, folders: list[str], tags: list[str], preview: bool = False,
                    size: int = BATCH, ask=input, out=print, model=None) -> int:
    from .. import memory
    gen = _gen()
    if vault:
        root = Path(vault).expanduser()
    else:
        known = vaults()
        if not known:
            print("No Obsidian vault found: name it (auren memory import obsidian ~/Notes)", file=sys.stderr)
            return 1
        root = known[0]
    if not root.is_dir():
        print(f"{root} isn't a folder", file=sys.stderr)
        return 1
    guard = memory.open_store().guard()
    all_notes = readable(notes(root), guard)
    if not all_notes:
        out(f"There are no notes in {root}.")
        return 0
    if not folders and not tags:
        out(f"Vault: {root}")
        _summary(all_notes, out)
        try:
            picked = (ask("Import which folders or #tags (separated by spaces; nothing cancels)? ") or "").split()
        except (EOFError, KeyboardInterrupt):
            picked = []
        if not picked:
            out("Nothing was imported.")
            return 0
        tags = [p for p in picked if p.startswith("#")]
        folders = [p for p in picked if not p.startswith("#")]
    chosen = select(all_notes, folders, tags)
    if not chosen:
        out("No notes match.")
        return 0
    out(f"{len(chosen)} note{'s' if len(chosen) != 1 else ''} from {root}")

    # A line that holds or looks like a secret is left out before the model sees the note (extraction would
    # otherwise leave out the whole piece it is in).
    pieces = [(x.file, c) for x in chosen
              for c in chunks("\n".join(line for line in x.body.splitlines() if not _hidden(line, guard)))]

    def batches():
        for n, batch in enumerate(_batches(pieces, size), 1):
            files = list(dict.fromkeys(f for f, _ in batch))
            names = ", ".join(files[:3]) + (", ..." if len(files) > 3 else "")
            yield f"Obsidian, batch {n} ({names})", [Exchange(said=c) for _, c in batch], None
    return _done(run(batches(), gen, preview, ask, out, model), preview, out)


# --- the command ---------------------------------------------------------------------------------------

def main(args: list[str]) -> int:
    from .. import config, memory
    if not args or args[0] not in ("history", "obsidian"):
        print(USAGE, file=sys.stderr)
        return 2
    source, rest = args[0], args[1:]
    preview = restart = False
    size = BATCH
    folders: list[str] = []
    tags: list[str] = []
    vault: str | None = None
    i = 0
    try:
        while i < len(rest):
            a = rest[i]
            if a == "--preview":
                preview = True
            elif a == "--restart" and source == "history":
                restart = True
            elif a == "--batch":
                i += 1
                size = int(rest[i])
                if size < 1:
                    raise ValueError
            elif a in ("--folder", "--tag") and source == "obsidian":
                i += 1
                (folders if a == "--folder" else tags).append(rest[i])
            elif source == "obsidian" and vault is None and not a.startswith("--"):
                vault = a
            else:
                raise ValueError
            i += 1
    except (IndexError, ValueError):
        print(USAGE, file=sys.stderr)
        return 2
    if config.MAC:
        print(memory.UNAVAILABLE, file=sys.stderr)
        return 1
    if not memory.enabled():
        print("Memory is off, so nothing was imported: turn it on first (auren memory on).", file=sys.stderr)
        return 1
    if source == "history":
        return import_history(preview, restart, size)
    return import_obsidian(vault, folders, tags, preview, size)
