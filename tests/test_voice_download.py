"""The voice model's download (voice_download.py), from a server here that can drop, stall and lie."""

import hashlib
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from auren import voice_download as vd
from auren.voice_download import fetch  # conftest replaces the module's own

DATA = os.urandom(1_000_003)
SHA = hashlib.sha256(DATA).hexdigest()
MODEL = "hf://gradium/phonon@abc123"


class Hub:
    def __init__(self):
        self.data, self.sha, self.describes, self.parts = DATA, SHA, True, True
        self.ranges: list[int] = []             # where each request for a piece started
        self.bad = lambda start, nth: None      # "drop", "stall" or a status, for the nth request of a piece
        hub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_HEAD(self):
                if hub.describes is None:
                    return self.send_error(401)
                self.send_response(302)
                self.send_header("Location", "/nowhere")
                if hub.describes:
                    self.send_header("X-Linked-Size", str(len(hub.data)))
                    self.send_header("X-Linked-Etag", f'"{hub.sha}"')
                self.end_headers()

            def do_GET(self):
                assert self.path == "/gradium/phonon/resolve/abc123/model.safetensors"
                start, end = map(int, self.headers["Range"].removeprefix("bytes=").split("-"))
                hub.ranges.append(start)
                bad = hub.bad(start, hub.ranges.count(start))
                if isinstance(bad, int):
                    return self.send_error(bad)
                part = hub.data[start:end + 1]
                self.send_response(206 if hub.parts else 200)
                self.send_header("Content-Length", str(len(part)))
                self.end_headers()
                if bad:
                    self.wfile.write(part[:1000])
                    self.wfile.flush()
                    if bad == "stall":
                        time.sleep(1)
                    return None
                self.wfile.write(part)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def hub(monkeypatch):
    h = Hub()
    monkeypatch.setenv("HF_ENDPOINT", f"http://127.0.0.1:{h.server.server_port}")
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY", "HF_HUB_OFFLINE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(vd, "PIECE", 100_000)
    monkeypatch.setattr(vd, "QUIET", 0.3)
    monkeypatch.setattr(vd, "WAIT", 0.01)
    yield h
    h.server.shutdown()


def model_file(cache):
    return cache / "models--gradium--phonon/snapshots/abc123/model.safetensors"


def test_the_file_lands_where_ptts_looks_and_isnt_fetched_twice(hub, tmp_path):
    seen = []
    fetch(tmp_path, MODEL, print, lambda got, size: seen.append((got, size)))
    f = model_file(tmp_path)
    assert f.read_bytes() == DATA and f.is_symlink() and f.resolve().name == SHA
    assert [p.name for p in f.resolve().parent.iterdir()] == [SHA]              # no pieces left
    assert seen[-1] == (len(DATA), len(DATA)) and [g for g, _ in seen] == sorted(g for g, _ in seen)
    n = len(hub.ranges)
    fetch(tmp_path, MODEL, print)
    assert len(hub.ranges) == n == 11


@pytest.mark.parametrize("bad", ["drop", "stall", 503])
def test_a_connection_that_drops_or_goes_quiet_is_retried(hub, tmp_path, bad):
    hub.bad = lambda start, nth: bad if start == 300_000 and nth <= 2 else None
    fetch(tmp_path, MODEL, print)
    assert model_file(tmp_path).read_bytes() == DATA and hub.ranges.count(300_000) == 3


def test_the_next_try_goes_on_from_the_pieces_that_came(hub, tmp_path):
    hub.bad = lambda start, nth: "drop" if start == 900_000 else None          # one piece never comes
    with pytest.raises(OSError):
        fetch(tmp_path, MODEL, print)
    assert not model_file(tmp_path).exists()
    hub.bad, hub.ranges = (lambda start, nth: None), []
    first = []
    fetch(tmp_path, MODEL, print, lambda got, size: first.append(got))
    assert 900_000 in hub.ranges and len(hub.ranges) <= 4 and first[0] >= 600_000   # others were still on the way
    assert model_file(tmp_path).read_bytes() == DATA


def test_a_file_that_isnt_the_right_one_is_thrown_away(hub, tmp_path):
    hub.sha = "0" * 64
    with pytest.raises(OSError, match="checksum"):
        fetch(tmp_path, MODEL, print)
    assert not model_file(tmp_path).exists()
    assert not list((tmp_path / "models--gradium--phonon/blobs").iterdir())


def test_two_at_once_download_it_once(hub, tmp_path):
    threads = [threading.Thread(target=fetch, args=(tmp_path, MODEL, lambda line: None)) for _ in range(3)]
    [t.start() for t in threads]
    [t.join(10) for t in threads]
    assert model_file(tmp_path).read_bytes() == DATA and len(hub.ranges) == 11


def test_a_full_disk_keeps_what_came(hub, tmp_path, monkeypatch):
    real, full = vd._Pieces._read, [True]

    def read(self, i):
        if full[0] and i == 9:
            raise OSError(28, "No space left on device")
        return real(self, i)
    monkeypatch.setattr(vd._Pieces, "_read", read)
    with pytest.raises(OSError, match="No space"):
        fetch(tmp_path, MODEL, print)
    blobs = tmp_path / "models--gradium--phonon/blobs"
    assert sum(p.stat().st_size for p in blobs.iterdir()) <= len(DATA) + 11       # never two copies
    full[0], hub.ranges = False, []
    fetch(tmp_path, MODEL, print)
    assert model_file(tmp_path).read_bytes() == DATA and len(hub.ranges) <= 4


def test_a_server_that_sends_only_whole_files_is_left_to_ptts(hub, tmp_path):
    hub.parts = False
    fetch(tmp_path, MODEL, print)
    assert not model_file(tmp_path).exists() and not list((tmp_path / "models--gradium--phonon/blobs").iterdir())


def test_what_the_hub_doesnt_describe_is_left_to_ptts(hub, tmp_path, monkeypatch):
    hub.describes = False
    fetch(tmp_path, MODEL, print)
    hub.describes = None                        # a token is needed
    fetch(tmp_path, MODEL, print)
    fetch(tmp_path, "/a/local/folder", print)
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    fetch(tmp_path, MODEL, print)
    assert not hub.ranges and not list(tmp_path.iterdir())


def test_the_progress_line_says_how_long_it_takes_and_when_nothing_comes():
    out, now = [], [0.0]
    line = vd.ProgressLine(out.append, lambda: now[0])
    line(10_000_000, 100_000_000)
    assert out[-1].endswith("  10 of 100 MB")
    now[0] = 5
    line(20_000_000, 100_000_000)
    assert out[-1].endswith("20 of 100 MB · 2.0 MB/s · 40 s left")
    now[0] = 16
    line(20_000_000, 100_000_000)
    now[0] = 20
    line(20_000_000, 100_000_000)
    assert out[-1].endswith("0.0 MB/s · waiting for the connection")
    line(100_000_000, 100_000_000)
    assert out[-1].endswith("100 of 100 MB\n")
