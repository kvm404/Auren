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
import shutil
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

FILE = "model.safetensors"      # the file ptts loads from the model's repo
PIECE = 4 * 1024 * 1024
CONNECTIONS = 4
QUIET = 20                      # seconds without a byte before a connection is given up
TRIES = 4                       # for one piece, in a row
WAIT = 1                        # seconds before the second try, then twice that, ...
Progress = Callable[[int, int], None]       # bytes here, bytes in all


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _describe(url: str) -> tuple[int, str] | None:
    """The file's size and SHA-256, which the Hub's own answer has (the server it redirects to doesn't)."""
    request = urllib.request.Request(url, method="HEAD")
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=QUIET) as r:
            headers = r.headers
    except urllib.error.HTTPError as e:
        if e.code not in (301, 302, 303, 307, 308):
            raise
        headers = e.headers
    size, digest = headers.get("X-Linked-Size", ""), headers.get("X-Linked-Etag", "").strip('"')
    return (int(size), digest) if size.isdigit() and re.fullmatch(r"[0-9a-f]{64}", digest) else None


class _Pieces:
    def __init__(self, url: str, size: int, folder: Path):
        self.url, self.size, self.folder = url, size, folder
        self.count = -(-size // PIECE)
        self.todo: queue.SimpleQueue[int] = queue.SimpleQueue()
        self.lock = threading.Lock()
        self.got = 0
        self.error: Exception | None = None
        for i in range(self.count):
            if self.path(i).is_file() and self.path(i).stat().st_size == self.length(i):
                self.got += self.length(i)
            else:
                self.todo.put(i)

    def path(self, i: int) -> Path:
        return self.folder / f"{i:04d}"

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
                    raise OSError(f"the server sent {r.status} instead of a part of the file")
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
            except (OSError, http.client.HTTPException):
                if attempt == TRIES or self.error is not None:
                    raise
                time.sleep(WAIT * attempt)
        if self.error is None:
            tmp = self.path(i).with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(self.path(i))


def fetch(cache: Path, model: str, log: Callable[[str], None], progress: Progress | None = None) -> None:
    """Put the model's big file in the cache, unless it's there. `model` is ptts's name for it,
    "hf://owner/name@revision". Nothing is done when the Hub doesn't say what the file is (a mirror):
    ptts downloads it then."""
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
    folder = blob.with_name(f"{digest}.pieces")
    locks = cache / ".locks" / root.name
    locks.mkdir(parents=True, exist_ok=True)
    with open(locks / f"{digest}.auren.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log("another Auren is downloading it: waiting for that")
            fcntl.flock(lock, fcntl.LOCK_EX)
        if not blob.exists():
            folder.mkdir(parents=True, exist_ok=True)
            _download(_Pieces(url, size, folder), blob, digest, progress)
        shutil.rmtree(folder, ignore_errors=True)
        link.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(FileExistsError):
            link.symlink_to(Path("../../blobs") / digest)


def _download(pieces: _Pieces, blob: Path, digest: str, progress: Progress | None) -> None:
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
    sha, tmp = hashlib.sha256(), blob.with_name(f"{digest}.joined")
    with open(tmp, "wb") as out:
        for i in range(pieces.count):
            data = pieces.path(i).read_bytes()
            sha.update(data)
            out.write(data)
    if sha.hexdigest() != digest:
        tmp.unlink()
        shutil.rmtree(pieces.folder, ignore_errors=True)        # one of them is wrong: get them all again
        raise OSError("the download doesn't match its checksum")
    tmp.replace(blob)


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
