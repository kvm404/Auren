"""The PC's screen, live on the phone (/v1/screen): gpu-screen-recorder captures a monitor as H.264 in FLV on its
stdout, this reads the FLV and sends each frame to the phone as Annex-B H.264, and the app decodes it with
MediaCodec. Modelled on Flux's remote desktop (internal/core/flv.go, remotedesktop.go).

Binary frames to the phone are `[flags: 1 byte][size: 4 bytes BE][payload]`. Flags: CONFIG (the SPS and PPS),
KEY (a frame a decoder can start at), FORMAT (the video size: width and height as 2 BE uint16, always first after
the recorder (re)starts). Text frames are JSON:

    to the phone    {"type": "screen.info", "monitors": [...], "monitor", "width", "height", "codec": "h264"}
                    {"type": "screen.error", "error"}       nothing will be shown (no recorder, Blindfold, a Mac)
                    {"type": "screen.stopped", "reason"}    the stream ended (Blindfold came on, another phone, Stop)
    from the phone  {"type": "screen.switch", "monitor"}    {"type": "screen.stop"}

Privacy: one stream at a time (a new one ends the old), none while Blindfold is on (turning it on ends the one
running at once), a desktop notification when a stream starts and when it ends that Blindfold or the mascot
don't hide, and the recorder is stopped whenever the stream ends, however it ends.

Frames wait in a short queue for the phone: a slow link (Tailscale over mobile data) drops stale frames and waits
for the next key frame, rather than falling seconds behind.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import shutil
import signal
import struct
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from . import config, notice, phone

log = logging.getLogger("auren")

RECORDER = "gpu-screen-recorder"
INSTALL = "watching the PC screen needs gpu-screen-recorder: sudo pacman -S gpu-screen-recorder"
FLAG_CONFIG, FLAG_KEY, FLAG_FORMAT = 1, 2, 4
MAX_TAG = 16 << 20          # the largest FLV tag read
QUEUE = 12                  # video frames waiting for the phone before the stale ones are dropped
SIZE, MIN_SIZE, MAX_SIZE = 1920, 640, 3840      # the longest side of the stream, by default and allowed
WATCH = 0.25                # seconds between looks at Blindfold
REVOKE_EVERY = 4            # looks at Blindfold per look at whether the phone is still paired
STOP_WAIT = 3.0             # seconds the recorder gets to stop on SIGINT before it is killed
START_WAIT = 8.0            # seconds the recorder gets to send its first frame


class FlvError(Exception):
    pass


def frame(flags: int, payload: bytes) -> bytes:
    return struct.pack(">BI", flags, len(payload)) + payload


def format_payload(width: int, height: int) -> bytes:
    return struct.pack(">HH", width, height)


def avc_config(b: bytes) -> tuple[bytes, int]:
    """An AVCDecoderConfigurationRecord: its SPS and PPS units in Annex-B form, and the size of the NAL lengths."""
    if len(b) < 7:
        raise FlvError("the H.264 sequence header is not valid")
    length_size = (b[4] & 3) + 1
    out, i = bytearray(), 5
    for n_mask in (0x1F, 0xFF):              # the SPS count has 5 bits, the PPS count 8
        if i >= len(b):
            raise FlvError("the H.264 sequence header is not valid")
        n, i = b[i] & n_mask, i + 1
        for _ in range(n):
            if i + 2 > len(b):
                raise FlvError("the H.264 sequence header is not valid")
            size = int.from_bytes(b[i:i + 2], "big")
            if i + 2 + size > len(b):
                raise FlvError("the H.264 sequence header is not valid")
            out += b"\0\0\0\1" + b[i + 2:i + 2 + size]
            i += 2 + size
    return bytes(out), length_size


def annex_b(b: bytes, length_size: int) -> bytes:
    """NAL units with length prefixes, as NAL units with start codes."""
    out, i = bytearray(), 0
    while i < len(b):
        if i + length_size > len(b):
            raise FlvError("an H.264 frame ends inside a NAL unit length")
        size = int.from_bytes(b[i:i + length_size], "big")
        i += length_size
        if i + size > len(b):
            raise FlvError("an H.264 NAL unit is longer than its frame")
        out += b"\0\0\0\1" + b[i:i + size]
        i += size
    return bytes(out)


class FlvReader:
    """The H.264 video of an FLV stream, frame by frame (other tags are skipped). `read(n)` reads exactly n bytes
    (asyncio.StreamReader.readexactly)."""

    def __init__(self, read: Callable[[int], Awaitable[bytes]]):
        self.read, self.started, self.length_size = read, False, 4

    async def next(self) -> tuple[int, bytes] | None:
        """The next frame as (flags, Annex-B data), or None at the end of the stream."""
        try:
            if not self.started:
                await self._header()
                self.started = True
            while True:
                hdr = await self.read(11)
                size = int.from_bytes(hdr[1:4], "big")
                if size > MAX_TAG:
                    raise FlvError(f"an FLV tag of {size} bytes")
                data = (await self.read(size + 4))[:size]     # then the previous tag's size
                if hdr[0] == 9 and (got := self._video(data)) is not None:
                    return got
        except asyncio.IncompleteReadError:
            return None

    async def _header(self) -> None:
        h = await self.read(9)
        if h[:3] != b"FLV":
            raise FlvError("the stream is not FLV")
        offset = int.from_bytes(h[5:9], "big")
        if not 9 <= offset <= 1024:
            raise FlvError(f"an FLV header of {offset} bytes")
        await self.read(offset - 9 + 4)

    def _video(self, b: bytes) -> tuple[int, bytes] | None:
        if len(b) < 5:
            return None
        if b[0] & 0x80:
            raise FlvError("the stream uses enhanced FLV")
        if (codec := b[0] & 0x0F) != 7:
            raise FlvError(f"the stream has video codec {codec}, not H.264")
        if b[1] == 0:                       # the sequence header
            data, self.length_size = avc_config(b[5:])
            return FLAG_CONFIG, data
        if b[1] == 1:                       # NAL units (after 3 bytes of composition time)
            data = annex_b(b[5:], self.length_size)
            return (FLAG_KEY if b[0] >> 4 == 1 else 0, data) if data else None
        return None                         # the end of the sequence


# --- monitors -------------------------------------------------------------------------------------


@dataclass
class Monitor:
    name: str
    width: int
    height: int
    focused: bool = False

    def row(self) -> dict:
        return {"name": self.name, "width": self.width, "height": self.height, "focused": self.focused}


def parse_hyprland(text: str) -> list[Monitor]:
    """`hyprctl monitors -j`: the monitors that are on, as the screen shows them (a rotated one is taller)."""
    out = []
    for m in json.loads(text or "[]"):
        if not isinstance(m, dict) or m.get("disabled") or not m.get("name"):
            continue
        w, h = int(m.get("width") or 0), int(m.get("height") or 0)
        if int(m.get("transform") or 0) % 2:
            w, h = h, w
        if w > 0 and h > 0:
            out.append(Monitor(str(m["name"]), w, h, bool(m.get("focused"))))
    return out


def parse_recorder(text: str) -> list[Monitor]:
    """`gpu-screen-recorder --list-monitors`: lines of `name|WxH`."""
    out = []
    for line in (text or "").splitlines():
        name, _, size = line.strip().partition("|")
        w, _, h = size.partition("x")
        if name and w.isdigit() and h.isdigit():
            out.append(Monitor(name, int(w), int(h)))
    if out and not any(m.focused for m in out):
        out[0].focused = True
    return out


def stream_size(width: int, height: int, limit: int = SIZE) -> tuple[int, int]:
    """The size to record at: within `limit` on its longest side, both sides even (H.264 needs that)."""
    scale = min(1.0, limit / width, limit / height)
    return max(2, int(width * scale) // 2 * 2), max(2, int(height * scale) // 2 * 2)


def recorder_args(name: str, width: int, height: int, cpu: bool = False) -> list[str]:
    """Flux's flags: H.264 in FLV, constant quality, a key frame every 2 s, the cursor drawn."""
    return ["-w", name, "-c", "flv", "-k", "h264", "-s", f"{width}x{height}", "-f", "30",
            "-bm", "qp", "-q", "high", "-keyint", "2", "-cursor", "yes", "-fallback-cpu-encoding", "yes",
            "-v", "no", *(["-encoder", "cpu"] if cpu else [])]      # no -o: stdout


def recorder() -> str | None:
    return shutil.which(RECORDER) or (f"/usr/bin/{RECORDER}" if os.access(f"/usr/bin/{RECORDER}", os.X_OK) else None)


async def _output(*cmd: str, timeout: float = 5) -> str:
    p = None
    try:
        p = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE,
                                                 stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(p.communicate(), timeout)
    except (OSError, TimeoutError):
        return ""
    finally:
        if p is not None and p.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                p.kill()
            with contextlib.suppress(Exception):
                await p.wait()
    return out.decode(errors="replace") if p.returncode == 0 else ""


async def monitors(rec: str) -> list[Monitor]:
    """Hyprland's monitors, else the ones the recorder can capture."""
    with contextlib.suppress(ValueError, TypeError):
        if found := parse_hyprland(await _output("hyprctl", "monitors", "-j")):
            return found
    return parse_recorder(await _output(rec, "--list-monitors"))


def unsupported() -> str:
    """Why this PC can't show its screen ("" when it can)."""
    if config.MAC:
        return "watching the PC screen works on Linux (Hyprland) only, not on a Mac yet"
    if not recorder():
        return INSTALL
    return ""


# --- the stream -----------------------------------------------------------------------------------


class Session:
    """One phone watching the screen, over its own /v1/screen socket."""

    def __init__(self, hub: ScreenHub, ws, device: dict, token: str, monitor: str, limit: int):
        self.hub, self.ws, self.device, self.token = hub, ws, device, token
        self.want, self.limit = monitor, limit
        self.out: deque[tuple[str, object]] = deque()       # ("text", dict) or ("video", (flags, bytes))
        self.ready = asyncio.Event()
        self.done = asyncio.Event()
        self.reason = ""                    # why it is ending ("" until it is)
        self.proc: asyncio.subprocess.Process | None = None
        self.switching = False
        self.need_key = False
        self.dropped = 0
        self.live = False                   # a frame went out: the start notification was shown
        self.told = False                   # the stop notification was shown
        self.closed = asyncio.Event()       # run() is over: the recorder is stopped

    # --- what goes out

    def send(self, msg: dict) -> None:
        self.out.append(("text", msg))
        self.ready.set()

    def video(self, flags: int, data: bytes) -> None:
        """A frame for the phone. When the phone falls behind, the frames waiting are stale: they go, and so does
        every frame until the next key frame (a decoder can't start between). The size and SPS/PPS always stay."""
        if self.reason:
            return
        if sum(1 for k, _ in self.out if k == "video") >= QUEUE:
            self.out = deque(i for i in self.out if i[0] != "video" or i[1][0] & (FLAG_CONFIG | FLAG_FORMAT))
            self.need_key = True
            self.dropped += 1
        if self.need_key and not flags & (FLAG_KEY | FLAG_CONFIG | FLAG_FORMAT):
            return
        if flags & FLAG_KEY:
            self.need_key = False
        self.out.append(("video", (flags, data)))
        self.ready.set()

    async def _writer(self) -> None:
        while not self.reason:
            await self.ready.wait()
            self.ready.clear()
            while self.out and not self.reason:
                kind, item = self.out.popleft()
                if kind == "text":
                    await self.ws.send_text(json.dumps(item))
                elif not self.reason:
                    await self.ws.send_bytes(frame(*item))

    # --- what comes in

    async def _reader(self) -> None:
        while True:
            event = await self.ws.receive()
            if event["type"] == "websocket.disconnect":
                self.end("")
                return
            try:
                msg = json.loads(event.get("text") or "")
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            if msg.get("type") == "screen.stop":
                self.end("stopped from the phone")
                return
            if msg.get("type") == "screen.switch":
                self.want = str(msg.get("monitor") or "")[:64]
                self.switching = True
                self._stop_recorder()

    async def _watch(self) -> None:
        n = 0
        while True:
            await asyncio.sleep(WATCH)
            if self.hub.blind():
                self.end("Blindfold is on")
                return
            n += 1
            if n % REVOKE_EVERY == 0 and not await asyncio.to_thread(phone.authenticate, self.token):
                self.end("this phone was unpaired")
                return

    # --- the recorder

    async def _pump(self) -> None:
        rec = recorder()
        cpu = False
        while not self.reason:
            found = await monitors(rec)
            if not found:
                self.send({"type": "screen.error", "error": "no monitor to show (is the desktop session running?)"})
                return self.end("no monitor")
            mon = next((m for m in found if m.name == self.want), None) or next(
                (m for m in found if m.focused), found[0])
            w, h = stream_size(mon.width, mon.height, self.limit)
            self.send({"type": "screen.info", "monitors": [m.row() for m in found], "monitor": mon.name,
                       "width": w, "height": h, "codec": "h264"})
            self.switching = False
            got, why = await self._record(rec, mon.name, w, h, cpu)
            if self.reason:
                return
            if self.switching:
                continue
            if not got and not cpu:
                log.info("screen: the recorder sent nothing (%s): trying its CPU encoder", why or "no reason")
                cpu = True
                continue
            if not got:
                self.send({"type": "screen.error", "error": f"the screen recorder didn't start: {why or 'no frames'}"[:300]})
                return self.end("the recorder didn't start")
            return self.end(f"the recorder stopped{': ' + why if why else ''}"[:200])

    async def _record(self, rec: str, name: str, w: int, h: int, cpu: bool) -> tuple[bool, str]:
        """Run the recorder until it ends or is stopped. Returns whether it sent a frame, and its last error line."""
        try:
            proc = await asyncio.create_subprocess_exec(
                rec, *recorder_args(name, w, h, cpu), stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True)
        except OSError as e:
            return False, str(e)
        self.proc = proc
        errors: deque[str] = deque(maxlen=3)

        async def drain() -> None:
            async for line in proc.stderr:
                if text := line.decode(errors="replace").strip():
                    errors.append(text)

        stderr = asyncio.create_task(drain())
        reader, got = FlvReader(proc.stdout.readexactly), False
        try:
            while not self.reason:
                tag = await (reader.next() if got else asyncio.wait_for(reader.next(), START_WAIT))
                if tag is None or self.reason:
                    break
                if not got:
                    got = True
                    self.video(FLAG_FORMAT, format_payload(w, h))
                    self._started(name)
                self.video(*tag)
        except (FlvError, TimeoutError) as e:
            errors.append(str(e) or "it sent no frame in time")
        finally:
            await self._kill(proc)
            stderr.cancel()
            if self.proc is proc:
                self.proc = None
        why = next((e for e in reversed(errors) if "error" in e.lower()), errors[-1] if errors else "")
        return got, why

    def _stop_recorder(self) -> None:
        if self.proc and self.proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                self.proc.send_signal(signal.SIGINT)

    @staticmethod
    async def _kill(proc: asyncio.subprocess.Process) -> None:
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.send_signal(signal.SIGINT)
            try:
                await asyncio.wait_for(proc.wait(), STOP_WAIT)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()

    # --- start and end

    def _started(self, monitor: str) -> None:
        if not self.live:
            self.live = True
            log.info("screen: %s is watching %s", self.device["name"], monitor)
            _tell(f"{self.device['name']} is watching your screen", f"Auren is streaming {monitor} to your phone.")

    def end(self, reason: str) -> None:
        """End the stream (once): drop pending video, stop the recorder, and wake the writer/run()."""
        if not self.reason:
            self.reason = reason or "the phone disconnected"
            self.out = deque(i for i in self.out if i[0] == "text")
            self._stop_recorder()
            self.ready.set()
            self.done.set()

    def stopped_notice(self) -> None:
        if self.live and not self.told:
            self.told = True
            _tell("Screen sharing stopped", f"{self.device['name']} no longer sees your screen ({self.reason}).")

    async def run(self) -> None:
        tasks = [asyncio.create_task(t) for t in (self._writer(), self._reader(), self._watch(), self._pump())]
        for t in tasks:
            t.add_done_callback(self._ended)
        try:
            await self.done.wait()
        finally:
            self.end("")
            tasks[0].cancel()
            pump = tasks[3]
            with contextlib.suppress(Exception, asyncio.CancelledError):
                await asyncio.wait_for(asyncio.shield(pump), STOP_WAIT + 1)   # its recorder stops
            for t in tasks[1:]:
                t.cancel()
            if self.proc:
                await self._kill(self.proc)
            self.stopped_notice()
            if self.reason != "the phone disconnected":
                self.out = deque(i for i in self.out if i[0] == "text")      # what it said, not stale video
                self.send({"type": "screen.stopped", "reason": self.reason})
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(self._flush(), 2)
            for t in tasks:
                with contextlib.suppress(BaseException):
                    await t

    def _ended(self, task: asyncio.Task) -> None:
        """A part of the stream ended on its own (the phone's socket broke, a bug): the stream ends too."""
        if not task.cancelled() and (e := task.exception()):
            if not isinstance(e, (OSError, RuntimeError)) and type(e).__name__ not in ("WebSocketDisconnect",
                                                                                        "ClientDisconnected"):
                log.error("screen stream failed", exc_info=e)
            self.end("")

    async def _flush(self) -> None:
        while self.out:
            kind, item = self.out.popleft()
            if kind == "text":
                await self.ws.send_text(json.dumps(item))


def _tell(headline: str, text: str) -> None:
    """A notification Blindfold's mute and the mascot don't hide: the screen being watched is always shown."""
    was, notice.muted = notice.muted, False
    try:
        notice.notify(headline, text, "auren", always=True)
        notice.show(headline, "auren", 2500, always=True)
    finally:
        notice.muted = was


class ScreenHub:
    """The one /v1/screen stream there may be."""

    def __init__(self, daemon):
        self.daemon = daemon
        self.session: Session | None = None
        self._serve_lock = asyncio.Lock()

    def blind(self) -> bool:
        return bool(getattr(getattr(self.daemon, "tools", None), "blindfold", False))

    def active(self) -> bool:
        return self.session is not None and not self.session.reason

    async def serve(self, ws, device: dict, token: str) -> None:
        """A phone's /v1/screen socket, already authenticated: the stream runs until it ends."""
        q = getattr(ws, "query_params", {}) or {}
        try:
            limit = max(MIN_SIZE, min(MAX_SIZE, int(q.get("maxSize") or SIZE)))
        except ValueError:
            limit = SIZE
        await ws.accept()
        async with self._serve_lock:
            if old := self.session:              # one stream at a time: the new one replaces it
                old.end(f"{device['name']} started watching" if old.device["id"] != device["id"] else "replaced")
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(old.closed.wait(), STOP_WAIT + 3)
            # Re-check after waiting so Blindfold turning on during replacement refuses cleanly.
            why = "Blindfold is on: the screen isn't shared" if self.blind() else unsupported()
            if why:
                await ws.send_text(json.dumps({"type": "screen.error", "error": why}))
                await ws.close(1000)
                return
            s = Session(self, ws, device, token, str(q.get("monitor") or "")[:64], limit)
            self.session = s
        try:
            await s.run()
        finally:
            if self.session is s:
                self.session = None
            s.closed.set()
            with contextlib.suppress(Exception):
                await ws.close(4401 if s.reason == "this phone was unpaired" else 1000)

    def stop_all(self, reason: str) -> None:
        """End the stream now (Blindfold came on, the server stops). Called on the daemon's loop. The stop
        notification shows at once, before Blindfold mutes notifications."""
        if s := self.session:
            s.end(reason)
            s.stopped_notice()
