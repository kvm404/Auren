"""Downloads the voice model's one big file (~100 MB) into the Hugging Face cache, where ptts finds it.

ptts can fetch it itself, but says nothing while it does and starts over when it's interrupted: on a slow line
`auren setup` looked frozen for minutes. Here it comes in pieces over a few connections, with progress. A piece
that is there is kept, so the next try goes on from it, and a connection that goes quiet is dropped and retried.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import http.client
import os
import queue
import re
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

FILE = "model.safetensors"      # the file ptts loads from the model's repo
PIECE = 2 * 1024 * 1024         # small: the last ones, on a slow connection, hold everything up
CONNECTIONS = 4
QUIET = 20                      # seconds without a byte before a connection is given up
TRIES = 4                       # for one piece, in a row
WAIT = 1                        # seconds before the second try, then twice that, ...
Progress = Callable[[int, int], None]       # bytes here, bytes in all


class _NoParts(OSError):
    """The server doesn't send parts of a file."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _describe(url: str) -> tuple[int, str] | None:
    """The file's size and SHA-256, which the Hub's own answer has (the server it redirects to doesn't), or None."""
    request = urllib.request.Request(url, method="HEAD")
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=QUIET) as r:
            headers = r.headers
    except urllib.error.HTTPError as e:
        headers = e.headers         # a redirect; anything else (a token is needed, say) doesn't have them
    size, digest = headers.get("X-Linked-Size", ""), headers.get("X-Linked-Etag", "").strip('"')
    return (int(size), digest) if size.isdigit() and re.fullmatch(r"[0-9a-f]{64}", digest) else None


class _Pieces:
    """The file as it comes in: `part`, written in place, and next to it one byte for each piece that is there."""

    def __init__(self, url: str, size: int, part: Path):
        self.url, self.size, self.part, self.done = url, size, part, part.with_suffix(".done")
        self.count = -(-size // PIECE)
        self.todo: queue.SimpleQueue[int] = queue.SimpleQueue()
        self.lock = threading.Lock()
        self.got = 0
        self.error: Exception | None = None
        here = self.done.read_bytes() if self.done.exists() and part.exists() else b""
        if len(here) != self.count:
            here = bytes(self.count)
            part.write_bytes(b"")
            self.done.write_bytes(here)
        for i, there in enumerate(here):
            if there:
                self.got += self.length(i)
            else:
                self.todo.put(i)

    def forget(self) -> None:
        self.done.unlink(missing_ok=True)
        self.part.unlink(missing_ok=True)

    def length(self, i: int) -> int:
        return min(PIECE, self.size - i * PIECE)

    def _count(self, n: int) -> None:
        with self.lock:
            self.got += n

    def _read(self, i: int) -> bytes:
        start, want, data = i * PIECE, self.length(i), bytearray()
        request = urllib.request.Request(self.url, headers={"Range": f"bytes={start}-{start + want - 1}"})
        try:
            with urllib.request.urlopen(request, timeout=QUIET) as r:       # noqa: S310 - the Hub's https URL
                if r.status != 206:
                    raise _NoParts(f"the server sent {r.status} instead of a part of the file")
                while len(data) < want and self.error is None:
                    chunk = r.read1(min(65536, want - len(data)))
                    if not chunk:
                        raise OSError("the connection was closed")
                    data += chunk
                    self._count(len(chunk))
        except BaseException:
            self._count(-len(data))
            raise
        return bytes(data)

    def work(self) -> None:
        with contextlib.suppress(queue.Empty):
            while self.error is None:
                i = self.todo.get_nowait()
                try:
                    self._fetch(i)
                except Exception as e:  # noqa: BLE001 - the thread that waits raises it
                    self.error = self.error or e

    def _fetch(self, i: int) -> None:
        for attempt in range(1, TRIES + 1):
            try:
                data = self._read(i)
                break
            except (OSError, http.client.HTTPException) as e:
                if isinstance(e, _NoParts) or attempt == TRIES or self.error is not None:
                    raise
                time.sleep(WAIT * attempt)
        if self.error is None:      # a thread that comes late, after a failure, would only write the same bytes
            for path, content, at in ((self.part, data, i * PIECE), (self.done, b"\x01", i)):
                with open(path, "r+b") as f:
                    f.seek(at)
                    f.write(content)


def fetch(cache: Path, model: str, log: Callable[[str], None], progress: Progress | None = None) -> None:
    """Put the model's big file in the cache, unless it's there. `model` is ptts's name for it,
    "hf://owner/name@revision". Nothing is done when the server doesn't say what the file is, or doesn't send
    parts of it (a mirror, or one that wants a token): ptts downloads it then."""
    m = re.fullmatch(r"hf://([\w.-]+/[\w.-]+)@([0-9a-f]+)", model)
    if not m or os.environ.get("HF_HUB_OFFLINE") == "1":
        return
    repo, revision = m.groups()
    root = cache / f"models--{repo.replace('/', '--')}"
    link = root / "snapshots" / revision / FILE
    if link.exists():
        return
    endpoint = os.environ.get("HF_ENDPOINT") or "https://huggingface.co"
    url = f"{endpoint.rstrip('/')}/{repo}/resolve/{revision}/{FILE}"
    about = _describe(url)
    if about is None:
        return
    size, digest = about
    blob = root / "blobs" / digest
    locks = cache / ".locks" / root.name
    locks.mkdir(parents=True, exist_ok=True)
    with open(locks / f"{digest}.auren.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log("another Auren is downloading it: waiting for that")
            fcntl.flock(lock, fcntl.LOCK_EX)
        if not blob.exists():
            blob.parent.mkdir(parents=True, exist_ok=True)
            pieces = _Pieces(url, size, blob.with_name(f"{digest}.part"))
            try:
                _download(pieces, digest, progress)
            except _NoParts:
                pieces.forget()
                return
            pieces.part.replace(blob)
            pieces.done.unlink()
        link.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(FileExistsError):
            link.symlink_to(Path("../../blobs") / digest)


def _download(pieces: _Pieces, digest: str, progress: Progress | None) -> None:
    threads = [threading.Thread(target=pieces.work, daemon=True) for _ in range(CONNECTIONS)]
    for t in threads:
        t.start()
    try:
        while any(t.is_alive() for t in threads) and pieces.error is None:
            if progress:
                progress(pieces.got, pieces.size)
            time.sleep(0.2)
    except BaseException as e:
        pieces.error = pieces.error or InterruptedError(str(e))     # the threads stop too
        raise
    if pieces.error is not None:
        raise pieces.error
    if progress:
        progress(pieces.size, pieces.size)
    with open(pieces.part, "rb") as f:
        right = hashlib.file_digest(f, "sha256").hexdigest() == digest
    if not right:
        pieces.forget()
        raise OSError("the file doesn't match its checksum")


class ProgressLine:
    """The progress on a terminal, on one line that is written over."""

    def __init__(self, write: Callable[[str], None], clock: Callable[[], float] = time.monotonic):
        self.write, self.clock = write, clock
        self.seen: list[tuple[float, int]] = []     # the last ten seconds, for the speed

    def __call__(self, got: int, size: int) -> None:
        now = self.clock()
        self.seen = [s for s in self.seen if now - s[0] <= 10] + [(now, got)]
        text = f"{got / 1e6:.0f} of {size / 1e6:.0f} MB"
        (then, had), span = self.seen[0], now - self.seen[0][0]
        if got >= size:
            text += "\n"
        elif span >= 1:
            speed = max(0, got - had) / (now - then)
            text += f" · {speed / 1e6:.1f} MB/s" + (f" · {_left((size - got) / speed)} left" if speed > 1000 else
                                                    " · waiting for the connection")
        self.write(f"\r\033[K  {text}")


def _left(seconds: float) -> str:
    return f"{seconds:.0f} s" if seconds < 90 else f"{seconds / 60:.0f} min"
