"""Live signals for the mascot: what auren is doing, in words, and how loud it is.

- describe(tool, args): a short phrase for a tool call ("Opening WhatsApp"), shown in the
  mascot's speech bubble while auren works, and whether it is using the mouse.
- Level: the loudness of the mic while listening and of the voice while speaking, 0..1, and the
  shape of a mouth saying it, written 20-25 times a second to $XDG_RUNTIME_DIR/auren/level
  (same-length writes in place, so a reader never sees an empty file). The mascot bounces to it.
"""

from __future__ import annotations

import math
import os
import re
from urllib.parse import urlsplit

import numpy as np

from .config import RUNTIME_DIR

LEVEL_FILE = RUNTIME_DIR / "level"
SHUT = (0.0, 0.0, 0.5)    # (level, jaw, lips) when nothing is heard

MOUSE_TOOLS = {"look_at_screen", "click_at", "drag_at", "scroll_at", "type_text", "press_keys"}

_PHRASES = {
    "system_state": "Checking your system",
    "system_lookup": "Looking that up",
    "system_info": "Checking your system",
    "launch_app": "Opening {app}",
    "focus_window": "Switching to {window}",
    "move_window": "Moving {window}",
    "switch_workspace": "Going to workspace {workspace}",
    "close_window": "Closing {window}",
    "open_url": "Opening a page",
    "open_path": "Opening a file",
    "screenshot": "Taking a screenshot",
    "volume": "Changing the volume",
    "brightness": "Changing the brightness",
    "media": "Controlling the music",
    "notify": "Sending a notification",
    "set_reminder": "Setting a reminder",
    "toggle": "Switching {feature}",
    "lock_screen": "Locking the screen",
    "list_agents": "Checking your agents",
    "read_agent": "Reading {agent}",
    "prompt_agent": "Asking {agent}",
    "start_agent": "Starting an agent",
    "run_command": "Running a command",
    "job_status": "Checking the job",
    "close_job": "Closing a job",
    "show_agent": "Showing the agent",
    "browser_open": "Opening a page",
    "browser_read": "Reading the page",
    "browser_click": "Clicking on the page",
    "browser_type": "Typing in the browser",
    "browser_scroll": "Scrolling the page",
    "browser_tabs": "Listing the tabs",
    "browser_switch": "Switching tabs",
    "browser_close_tab": "Closing the tab",
    "browser_close": "Closing the tabs",
    "browser_bookmarks": "Looking at bookmarks",
    "recent_downloads": "Checking downloads",
    "chat_open": "Opening {app}",
    "chat_send": "Messaging {to}",
    "look_at_screen": "Looking at your screen",
    "click_at": "Clicking {target}",
    "drag_at": "Dragging: {target}",
    "scroll_at": "Scrolling",
    "type_text": "Typing",
    "press_keys": "Pressing {keys}",
    "confirm_action": "Doing it",
    "spotify_play": "Finding it on Spotify",
    "send_to_phone": "Sending it to your phone",
    "browser_setup": "Setting up the browser",
    "excalidraw_draw": "Drawing it",
    "excalidraw_read": "Reading the drawing",
}


# What a name in a spoken line may be made of: one short label, never a sentence the model or a page wrote.
LABEL = re.compile(r"[\w#@&'()+-]+(?: [\w#@&'()+-]+){0,2}")      # up to three words
HOST = re.compile(r"(?:[a-z0-9-]+\.)+[a-z]{2,}")                 # a name: a numeric address reads badly


def describe(tool: str, args: dict | None = None, speech: bool = False) -> tuple[str, bool]:
    """('Opening WhatsApp', uses_mouse) for a tool call. speech: the line is spoken, so an argument that isn't
    a plain label (it has a full stop, a colon...) is left out."""
    args = args or {}
    phrase = _PHRASES.get(tool, "Working")
    fields = {k: str(v)[:28] for k, v in args.items() if isinstance(v, (str, int, float)) and str(v).strip()}
    if speech:
        fields = {k: v for k, v in fields.items() if LABEL.fullmatch(v)}
    if tool in ("browser_open", "open_url") and (url := str(args.get("url") or "")):
        try:
            host = urlsplit(url if "://" in url else "//" + url).hostname
            if host and not url.startswith("bookmark:") and (not speech or HOST.fullmatch(host)):
                phrase = "Opening " + host.removeprefix("www.")
        except ValueError:
            pass
    if tool == "spotify_play" and args.get("action") in ("now_playing", "status"):
        phrase = "Checking Spotify"                                      # nothing to find: it is asked what's on
    elif tool == "spotify_play" and args.get("action") == "open":
        phrase = "Opening it in Spotify"                                 # a link: nothing is searched for
    elif tool == "chat_send" and args.get("draft"):
        phrase = "Drafting it for {to}"                                  # nothing is sent
    if tool in ("chat_open", "chat_send"):
        fields["app"] = {"whatsapp": "WhatsApp", "discord": "Discord"}.get(fields.get("app", "").lower(), "chat")
    if fields.get("target", "").removeprefix("e").isdigit():      # "click 7" (an item number from a page read) says nothing
        del fields["target"]
    if "{" in phrase:
        try:
            phrase = phrase.format(**fields)
        except KeyError:              # the argument wasn't given: drop the placeholder
            phrase = phrase.split(" {")[0]
    return phrase, tool in MOUSE_TOOLS


# The notice an action gets when the mascot isn't showing it (notice.py): screen control by what it uses,
# anything else Auren does with the sparkles. None for quick reads (many, and nothing to see), for what
# shows its own feedback (volume, brightness, notifications, the lock screen) and for screenshots, which
# would capture the notice.
SCREEN_KINDS = {"click_at": "click", "drag_at": "mouse", "scroll_at": "mouse", "type_text": "keyboard",
                "press_keys": "keyboard"}
NO_NOTICE = {"system_state", "system_lookup", "system_info", "list_agents", "read_agent", "job_status",
             "browser_read", "browser_scroll", "browser_bookmarks", "recent_downloads", "look_at_screen",
             "screenshot", "volume", "brightness", "notify", "lock_screen"}


# Steps that aren't said aloud while Auren works (progress.py): key names read badly, and a yes says nothing.
UNSPOKEN = {"press_keys", "confirm_action"}


def spoken_step(tool: str, args: dict | None = None) -> str | None:
    """What to say while this tool call runs ("Opening WhatsApp."), or None for quick reads and the like."""
    if tool in UNSPOKEN or not notice_kind(tool):
        return None
    return describe(tool, args, speech=True)[0] + "."


def notice_kind(tool: str) -> str | None:
    if tool in SCREEN_KINDS:
        return SCREEN_KINDS[tool]
    from .tools import TOOLS
    return "auren" if tool in TOOLS and tool not in NO_NOTICE else None


def loudness(samples: np.ndarray) -> float:
    """0..1 from float samples in -1..1: about -50 dB is silence, -10 dB is loud speech."""
    if samples.size == 0:
        return 0.0
    rms = float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))
    if rms <= 1e-6:
        return 0.0
    return min(1.0, max(0.0, (20 * math.log10(rms) + 50) / 40))


def envelope(samples: np.ndarray, rate: int, per_second: int = 20) -> list[float]:
    step = max(1, rate // per_second)
    return [loudness(samples[i:i + step]) for i in range(0, len(samples), step)]


# Where a voice's energy sits says what the mouth is doing: "ah" is strong in the middle, "ee" has a hole there
# and energy above it, "oo" fades out going up, "mm" has only the bottom and "s" only the top.
BANDS = ((80, 450), (450, 1100), (1100, 1800), (1800, 3500), (4000, 9000))     # Hz


def _ramp(low: float, high: float, x: float) -> float:
    return min(1.0, max(0.0, (x - low) / (high - low)))


def mouth(samples: np.ndarray, rate: int) -> tuple[float, float]:
    """The mouth shape for a moment of speech: (jaw, lips), how open it is and how round (0) or wide (1).
    The thresholds, in dB, are measured on Auren's own voices."""
    loud = _ramp(0.2, 0.65, loudness(samples))
    if loud == 0:
        return 0.0, 0.5
    power = np.abs(np.fft.rfft(samples * np.hanning(samples.size))) ** 2
    hz = np.fft.rfftfreq(samples.size, 1 / rate)
    bottom, *middle, high, hiss = (10 * math.log10(float(power[(hz >= a) & (hz < b)].sum()) + 1e-12)
                                   for a, b in BANDS)
    middle = max(middle)
    if hiss > max(bottom, middle):                      # s, sh, f: teeth together
        return 0.12 * loud, 0.65
    drop = _ramp(-18, -2, middle - bottom)              # the jaw drops for "ah", not for "ee" or "oo"
    voiced = _ramp(-26, -19, max(middle, high) - bottom)         # m, n: the lips are shut
    spread = _ramp(-4, 4, high - middle)                # "ee" against "oo"
    return loud * voiced * (0.3 + 0.7 * drop), 0.55 * drop + (1 - drop) * (0.1 + 0.8 * spread)


def mouths(samples: np.ndarray, rate: int, per_second: int = 20) -> list[tuple[float, float]]:
    step = max(1, rate // per_second)
    return [mouth(samples[i:i + step], rate) for i in range(0, len(samples), step)]


class Level:
    """Writes the current level and mouth shape to LEVEL_FILE, as "level jaw lips". Thread-safe enough: one
    small pwrite per call."""

    def __init__(self, path=LEVEL_FILE):
        self.path = path
        self._fd: int | None = None
        self._last: tuple[float, ...] | None = None

    def set(self, level: float, jaw: float = 0.0, lips: float = 0.5) -> None:
        value = tuple(round(min(1.0, max(0.0, v)), 3) for v in (level, jaw, lips))
        if value == self._last:
            return
        self._last = value
        try:
            if self._fd is None:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self._fd = os.open(self.path, os.O_WRONLY | os.O_CREAT, 0o600)
            os.pwrite(self._fd, (" ".join(f"{v:.3f}" for v in value) + "\n").encode(), 0)
        except OSError:
            self._fd = None
