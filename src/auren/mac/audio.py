"""Core Audio through sounddevice. Run capture in a fresh process because PortAudio caches
its device list at initialization. Refreshing it in the daemon would interrupt playback.
"""

from __future__ import annotations

import json
import sys
import threading
from collections import Counter
from urllib.parse import quote


def input_devices(devices) -> dict[str, tuple[str, int]]:
    # shortcut: identical names follow enumeration order, use Core Audio UIDs if PortAudio exposes them.
    seen = Counter()
    result = {}
    for device in devices:
        if device["max_input_channels"] > 0:
            name = device["name"]
            seen[name] += 1
            key = f"mac:{seen[name]}:{quote(name, safe='')}"
            label = name if seen[name] == 1 else f"{name} ({seen[name]})"
            result[key] = (label, device["index"])
    return result


def main() -> None:
    import sounddevice as sd

    devices = input_devices(sd.query_devices())
    if len(sys.argv) == 1:
        print(json.dumps({key: label for key, (label, _) in devices.items()}))
        return
    _, key, rate = sys.argv
    device = devices.get(key, ("", None))[1]
    with sd.RawInputStream(device=device, samplerate=int(rate), channels=1, dtype="int16", blocksize=800) as stream:
        # Signal a successful open before the daemon starts the speech session.
        sys.stdout.buffer.write(b"1")
        sys.stdout.buffer.flush()
        while True:
            data, _ = stream.read(800)
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass


class Player:
    """32-bit float mono to the default output. Writes don't block: the audio is queued and played by
    PortAudio's callback. close() then wait() lets it finish; kill() cuts it off."""

    def __init__(self, rate: int):
        import sounddevice as sd

        self.stdin = self
        self._buf = bytearray()
        self._lock = threading.Lock()
        self._closed = False
        self._killed = False
        self._drained = threading.Event()
        self._teardown = threading.Lock()
        self._done = False
        self._stream = sd.RawOutputStream(samplerate=rate, channels=1, dtype="float32", callback=self._play)
        self._stream.start()

    def _play(self, out, frames, when, status) -> None:     # PortAudio's thread
        n = len(out)
        with self._lock:
            chunk = bytes(self._buf[:n])
            del self._buf[:n]
            done = self._closed and not self._buf
        out[:len(chunk)] = chunk
        if len(chunk) < n:
            out[len(chunk):] = b"\0" * (n - len(chunk))
        if done:
            self._drained.set()

    # the stdin side
    def write(self, data: bytes) -> int:
        if self._killed:
            raise BrokenPipeError("the player was stopped")
        with self._lock:
            self._buf.extend(data)
        return len(data)

    def flush(self) -> None:
        if self._killed:
            raise BrokenPipeError("the player was stopped")

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if not self._buf:
                self._drained.set()

    # the process side
    def wait(self, timeout: float | None = None) -> int:
        self._drained.wait(timeout)
        self._finish()
        return 0

    def poll(self) -> int | None:
        return 0 if self._killed or self._drained.is_set() else None

    def kill(self) -> None:
        self._killed = True
        with self._lock:
            self._buf.clear()
            self._closed = True
        self._drained.set()
        self._finish(abort=True)

    def _finish(self, abort: bool = False) -> None:
        """Stop and close the stream, once: wait() (the speaking thread) and kill() (a cancel) can both get
        here at the same time, and PortAudio mustn't close one stream from two threads. abort drops what the
        device still has queued; stop plays it out."""
        with self._teardown:
            if self._done:
                return
            self._done = True
            try:
                (self._stream.abort if abort else self._stream.stop)()
                self._stream.close()
            except Exception:  # noqa: BLE001 - the device went away
                pass
