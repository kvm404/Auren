"""Phone control: Auren uses the paired Android phone the way a person does, through the app's
accessibility service (docs/phone.md#phone-control).

The phone reads its screen as text plus a numbered list of what can be tapped, typed into or scrolled,
like the browser tools read a page. Every action returns the screen after it. The phone does the work;
this side only sends one action at a time over the phone server's WebSocket and keeps the last list,
so a tap can be checked (its label) before it runs and named by words as well as by number.

`attach` is called by the daemon with a function that sends one action to the phone and waits for its
answer; without it (auren chat, tests) the tools say the phone isn't reachable.

Over adb (USB, or wireless debugging) there is also the mirror, a scrcpy window the user drives with the
PC's mouse and keyboard, and a screenshot for when the accessibility tree can't say what is on the screen
(a game, a video, a canvas). The accessibility service stays Auren's hands.
"""

from __future__ import annotations

import contextlib
import fcntl
import io
import json
import os
import re
import select
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

from .. import config

TIMEOUT = 20.0          # seconds an action may take on the phone (opening an app, a slow screen)
KEYS = ("back", "home", "recents", "notifications", "quick_settings", "lock")


class PhoneError(Exception):
    pass


_link: Callable[[dict, float], dict] | None = None
_items: dict[str, dict] = {}         # the last screen's numbered items: number -> {label, field, search}
_lock = threading.Lock()


def attach(link: Callable[[dict, float], dict] | None) -> None:
    global _link
    _link = link


def _call(action: str, **args) -> str:
    if _link is None:
        raise PhoneError("phone control isn't available here (it runs in the Auren daemon)")
    msg = {"action": action, **{k: v for k, v in args.items() if v not in (None, "")}}
    out = _link(msg, TIMEOUT)
    if not out.get("ok"):
        raise PhoneError(str(out.get("error") or "the phone couldn't do that"))
    items = out.get("items")
    if isinstance(items, list):
        with _lock:
            _items.clear()
            for it in items:
                if isinstance(it, dict) and it.get("n") is not None:
                    _items[str(it["n"])] = {"label": str(it.get("label") or ""), "field": bool(it.get("field")),
                                            "search": bool(it.get("search"))}
    return tidy(str(out.get("screen") or ""))


def tidy(screen: str) -> str:
    """The screen as read, with the noise of a busy tree taken out: blank lines dropped, and a line repeated
    back to back (a list of identical rows, a divider) said once with how many times."""
    out: list[tuple[str, int]] = []
    for line in screen.splitlines():
        line = line.rstrip()
        if not line.strip():
            continue
        if out and out[-1][0] == line:
            out[-1] = (line, out[-1][1] + 1)
        else:
            out.append((line, 1))
    return "\n".join(line if n == 1 else f"{line} (×{n})" for line, n in out)


def item(target: str) -> tuple[str, dict] | None:
    """The numbered item `target` names, from the last screen: its number, or words of its label (the first,
    best match: whole label, then words in it; a text field before anything else at each step, so "Message"
    is the message box, not a chat bubble that mentions a message). None if the last screen has none."""
    t = target.strip()
    with _lock:
        if t.lstrip("[").rstrip("]") in _items:
            n = t.lstrip("[").rstrip("]")
            return n, _items[n]
        low = t.lower()
        for match in (lambda lab: lab == low, lambda lab: low in lab):
            for n, it in sorted(_items.items(), key=lambda kv: not kv[1]["field"]):
                if it["label"] and match(it["label"].lower()):
                    return n, it
    return None


def resolve(target: str) -> tuple[str, dict]:
    found = item(target)
    if not found:
        raise PhoneError(f"nothing called {target!r} on the last phone screen: read it again with phone_screen")
    return found


def screen() -> str:
    return _call("screen")


def tap(target: str, long: bool = False, expect: str | None = None) -> str:
    n, it = resolve(target)
    return _call("tap", n=int(n), long=long, expect=it["label"] if expect is None else expect)


def type_text(target: str, text: str, submit: bool = False, expect: str | None = None) -> str:
    n, it = resolve(target)
    if not it["field"]:
        raise PhoneError(f"item {n} ({it['label'] or 'no label'}) isn't a text field")
    return _call("type", n=int(n), text=text, submit=submit, expect=it["label"] if expect is None else expect)


def scroll(direction: str = "down", target: str = "") -> str:
    if direction not in ("down", "up", "left", "right"):
        raise PhoneError("direction is down, up, left or right")
    n = int(resolve(target)[0]) if target else None
    return _call("scroll", direction=direction, n=n)


def key(name: str) -> str:
    name = name.strip().lower().replace(" ", "_")
    if name not in KEYS:
        raise PhoneError(f"no key {name!r}: use {', '.join(KEYS)}")
    return _call("key", key=name)


def open_app(app: str) -> str:
    if not app.strip():
        raise PhoneError("say which app")
    return _call("open", app=app.strip())


def apps(query: str = "") -> str:
    return _call("apps", query=query.strip())


# --- adb: the mirror and the screenshot --------------------------------------------------------------

MIRROR_TITLE = "Auren · Phone"
NO_SCRCPY = ("scrcpy isn't installed: install scrcpy (brew install scrcpy)" if config.MAC else
             "scrcpy isn't installed: install scrcpy (sudo pacman -S scrcpy)")
NO_ADB = ("adb isn't installed: install it (brew install android-platform-tools)" if config.MAC else
          "adb isn't installed: install it (sudo pacman -S android-tools)")
PAIRING = ("No phone is reachable over adb. Turn on Wireless debugging in Developer options and enter the pairing "
           "code to mirror your screen: on the phone, Settings → Developer options → Wireless debugging → Pair device "
           "with pairing code; then on this PC run: adb pair <ip:port> <code> (the address and code the phone shows). "
           "A USB cable with USB debugging on works too.")
_TLS = re.compile(r"^(\S+)\s+_adb-tls-connect\._tcp\.?\s+(\S+:\d+)\s*$")
_proc: subprocess.Popen | None = None      # the scrcpy this process started, reaped when it stops
STOP_WAIT = 5.0                             # seconds a closing mirror gets after each signal


def adb(args: list[str], timeout: float = 10.0) -> str:
    """Run adb; its output (stdout). Raises PhoneError when adb is missing, fails or hangs."""
    if not shutil.which("adb"):
        raise PhoneError(NO_ADB)
    try:
        p = subprocess.run(["adb", *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        raise PhoneError(f"adb {args[0]} failed: {e}") from None
    if p.returncode != 0:
        raise PhoneError(f"adb {args[0]} failed: {(p.stderr or p.stdout).strip()[:200]}")
    return p.stdout


def adb_devices(out: str) -> list[dict]:
    """`adb devices -l`: the devices ready to use (state "device"), each {serial, usb}. A USB one names its
    port ("usb:1-2"); a wireless one is an address or an mDNS name."""
    found = []
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            found.append({"serial": parts[0], "usb": any(x.startswith("usb:") for x in parts[2:])})
    return found


def adb_services(out: str) -> list[str]:
    """`adb mdns services`: the addresses of phones offering wireless debugging (_adb-tls-connect), which
    `adb connect` reaches once the PC is paired with them."""
    return [m.group(2) for line in out.splitlines() if (m := _TLS.match(line.strip()))]


def pick_device(run: Callable[[list[str]], str] = adb) -> str:
    """The phone adb should use: one on USB first, else one already connected over Wi-Fi, else one wireless
    debugging announces on the network (connected now). Raises PhoneError with the pairing steps if none."""
    ready = adb_devices(run(["devices", "-l"]))
    if usb := [d for d in ready if d["usb"]]:
        return usb[0]["serial"]
    if ready:
        return ready[0]["serial"]
    for addr in adb_services(run(["mdns", "services"])):
        try:
            said = run(["connect", addr])
        except PhoneError:
            continue
        if said.strip().startswith(("connected to", "already connected")):
            return addr
    raise PhoneError(PAIRING)


def adb_screenshot(serial: str = "", max_side: int = 1280) -> bytes:
    """The phone's screen as a JPEG, over adb (`exec-out screencap -p`), no bigger than max_side."""
    from PIL import Image as Pil

    serial = serial or pick_device()
    try:
        p = subprocess.run(["adb", "-s", serial, "exec-out", "screencap", "-p"], capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as e:
        raise PhoneError(f"adb screencap failed: {e}") from None
    if p.returncode != 0 or not p.stdout.startswith(b"\x89PNG"):
        raise PhoneError(f"adb screencap failed: {p.stderr.decode(errors='replace').strip()[:200] or 'no image'}")
    img = Pil.open(io.BytesIO(p.stdout)).convert("RGB")
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    return buf.getvalue()


def _mirror_file() -> Path:
    return config.RUNTIME_DIR / "phone-mirror.json"


@contextlib.contextmanager
def _mirror_lock():
    """One start or stop at a time, across Auren's processes (the daemon, the CLI)."""
    config.RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    with open(config.RUNTIME_DIR / "phone-mirror.lock", "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _identity(pid: int) -> tuple[str, str] | None:
    """(the executable's name, the process's start time) of a running pid, else None. A pid is reused, so a
    process is the one Auren started only when both match what was recorded at launch."""
    try:
        exe = os.readlink(f"/proc/{pid}/exe").removesuffix(" (deleted)")
        stat = Path(f"/proc/{pid}/stat").read_text()
        return os.path.basename(exe), stat.rsplit(")", 1)[1].split()[19]      # field 22: starttime
    except (OSError, IndexError):
        if Path("/proc").is_dir():
            return None
    try:                                                      # macOS: no /proc
        out = subprocess.run(["ps", "-p", str(pid), "-o", "lstart=", "-o", "comm="], capture_output=True, text=True,
                             timeout=3).stdout.rstrip("\n")
    except (OSError, subprocess.SubprocessError):
        return None
    if len(out) <= 24:
        return None
    return os.path.basename(out[24:].strip()), out[:24]


def _recorded() -> tuple[int, tuple[str, str] | None] | None:
    """The mirror's record: (pid, (exe, start time)), or (pid, None) for one an older Auren wrote without
    the identity (it can't be told from another process that got the pid since)."""
    try:
        rec = json.loads(_mirror_file().read_text())
        pid = int(rec["pid"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if "exe" not in rec or "start" not in rec:
        return pid, None
    return pid, (str(rec["exe"]), str(rec["start"]))


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:                                         # someone else's: alive
        return True
    return True


def mirror_pid() -> int | None:
    """The mirror Auren opened, if it is still running: its pid, while that pid is still the scrcpy recorded
    at launch (the executable and the start time). A record of one that has ended is removed; an older
    Auren's record (no identity) is kept while its pid is alive, as nothing can tell what that pid is now."""
    rec = _recorded()
    if rec is not None and rec[1] is None and _alive(rec[0]):
        return None
    if rec is not None and rec[1] is not None and rec[1][0] == "scrcpy" and _identity(rec[0]) == rec[1]:
        return rec[0]
    _mirror_file().unlink(missing_ok=True)
    return None


def _pidfd(pid: int) -> int | None:
    """A handle on the process itself (Linux): a signal through it can't reach another process that gets
    the pid later. None where there is none (macOS, an old kernel)."""
    try:
        return os.pidfd_open(pid)
    except (AttributeError, OSError):
        return None


def _signal(pid: int, fd: int | None, sig: int) -> None:
    with contextlib.suppress(ProcessLookupError):
        if fd is None:
            os.kill(pid, sig)
        else:
            signal.pidfd_send_signal(fd, sig)


def _ended(pid: int, ident: tuple[str, str], wait: float, fd: int | None = None) -> bool:
    """Has the process recorded as (pid, ident) ended, within wait seconds? (Its pidfd reads ready once it has.)"""
    end = time.monotonic() + wait
    while True:
        if _proc is not None and _proc.pid == pid:
            _proc.poll()                                      # reap our own child: a zombie isn't gone
        if fd is not None and select.select([fd], [], [], 0)[0]:
            return True
        if _identity(pid) != ident:
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.1)


def mirror(on: bool = True, run: Callable[[list[str]], str] = adb, popen: Callable = subprocess.Popen) -> str:
    """Open (or close) the phone's mirror: a scrcpy window titled MIRROR_TITLE, the phone kept awake while it
    is open. Only the scrcpy Auren started (its pid, executable and start time in the runtime folder) is ever
    closed, and its record goes only once it has ended."""
    with _mirror_lock():
        return _mirror(on, run, popen)


def _mirror(on: bool, run: Callable[[list[str]], str], popen: Callable) -> str:
    global _proc
    rec = _recorded()
    if rec is not None and rec[1] is None and _alive(rec[0]):
        return f"error: an older Auren opened the phone mirror (pid {rec[0]}): close its window"
    if not on:
        if mirror_pid() is None or (rec := _recorded()) is None or rec[1] is None:
            return "the phone mirror isn't open"
        pid, ident = rec
        fd = _pidfd(pid)
        try:
            # Checked again once the handle is held: the pid may have gone to another process since.
            if _identity(pid) == ident:
                for sig in (signal.SIGTERM, signal.SIGKILL):
                    _signal(pid, fd, sig)
                    if _ended(pid, ident, STOP_WAIT, fd):
                        break
                else:
                    return f"error: the phone mirror (pid {pid}) didn't close"
        finally:
            if fd is not None:
                os.close(fd)
        if _proc is not None and _proc.pid == pid:
            _proc = None
        _mirror_file().unlink(missing_ok=True)
        return "closed the phone mirror"
    if not shutil.which("scrcpy"):
        raise PhoneError(NO_SCRCPY)
    if mirror_pid() is not None:
        return f"the phone mirror is already open (the window “{MIRROR_TITLE}”)"
    serial = pick_device(run)
    # Software decoding: scrcpy's VA-API path draws nothing on some AMD laptops ("could not import DMA-BUF as
    # EGLImage", Radeon 860M with Mesa 26.3), and a phone-sized stream is cheap to decode on the CPU.
    _proc = popen(["scrcpy", "-s", serial, "--window-title", MIRROR_TITLE, "--stay-awake", "--hwdec=disabled"],
                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    ident = _identity(_proc.pid)
    if ident is None:
        raise PhoneError("scrcpy closed as soon as it started: run scrcpy in a terminal to see why")
    f = _mirror_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"pid": _proc.pid, "exe": ident[0], "start": ident[1], "serial": serial,
                             "started": time.time()}))
    return (f"opened the phone mirror (the window “{MIRROR_TITLE}”, phone {serial}): the user can click and type in it "
            "with the PC's mouse and keyboard")
