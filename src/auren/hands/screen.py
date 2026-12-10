"""Screen control: let the brain see the screen and use the mouse and keyboard.

The fallback for things no other tool reaches: browser permission popups
("Download multiple files: Allow"), app dialogs ("Close all tabs?"), apps with
no command line.

- look(): a JPEG of the focused monitor, scaled to IMAGE_WIDTH pixels wide. Image
  pixel coordinates are what click() takes; they are mapped back to Hyprland's
  layout coordinates (monitor position + scale).
- click(): moves the cursor with Hyprland (`hl.dsp.cursor.move`, exact, layout
  coordinates) and clicks with a small virtual mouse made through /dev/uinput
  (python-evdev; the user can write to /dev/uinput). The cursor stays there:
  Omarchy has focus-follows-mouse, so moving it back would move the keyboard focus
  away from what was just clicked.
- drag(): press at one point, move to another, release (draw shapes, move sliders and items,
  select text), optionally holding shift/ctrl/alt (Shift makes a perfect circle in Excalidraw).
  Cursor warps while a button is held don't give apps any motion, so the move is real
  relative motion from the virtual mouse, steered by reading the cursor back (pointer
  acceleration applies to it too). Held keys come from a small virtual keyboard: `wtype`
  releases its keys when it exits, so it can't hold one across a drag.
- type_text(): into the window that was last clicked (focused again first if focus has moved
  since). Pasted through the clipboard (`wl-copy`, Ctrl+V), then the clipboard is put back: `wtype`
  drops letters in Chrome and Electron apps (Discord typed "This is from Aure The permissions"), and
  a typed newline would press Enter, which sends in a chat. Terminals still get `wtype`, since Ctrl+V
  isn't paste there. The pasted text is marked sensitive, so a clipboard history doesn't keep it, and
  the old clipboard isn't put back over something the user copied meanwhile.
- press_keys(): `wtype` (Wayland virtual keyboard), into the same window. A modifier with a digit
  goes through press_code instead: wtype's keys sit on made-up keycodes, and Chromium reads the keycode
  for Ctrl+1..9, so wtype's Ctrl+2 did nothing in Brave (or picked tab 1 when it landed on KEY_1's code).
  If the virtual keyboard can't be created, fall back to wtype before any keys have been sent.
- press_code(): a shortcut by physical key (modifiers with a digit, Enter or Escape), from the virtual
  keyboard. `wtype` uploads its own keymap, so apps that read which key was pressed (event.code) rather
  than what it typed see the wrong key: Excalidraw's Shift+2 is one.
- Each `wtype` run is a new virtual keyboard, and Chromium apps take that as their focus leaving for a
  moment: a popup that closes when it loses focus (Spotify's quick search) closes. paste_after() presses a
  key and pastes in one run; keys after that go through the virtual keyboard, which stays.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from .. import notice
from . import clipboard

IMAGE_WIDTH = 1024
MOD = "ctrl"          # the shortcut modifier (Ctrl+C, Ctrl+V); Cmd on macOS

_lock = threading.Lock()
_mouse = None
_keyboard = None                     # modifiers and digits (drag holds, press_code)
_last_view: dict | None = None       # geometry of the last look(), to map image coords back
_clicked: dict | None = None         # the window the last click landed in, for typing into it


class ScreenError(RuntimeError):
    pass


class _KeyboardUnavailable(ScreenError):
    """Virtual keyboard creation failed before any key events could be sent."""


def _sh(cmd: list[str], timeout: float = 10) -> str:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:          # not installed, or hung
        raise ScreenError(f"{cmd[0]} failed: {e}") from None
    if p.returncode != 0:
        raise ScreenError(f"{cmd[0]} failed: {(p.stderr or p.stdout).strip()[:200]}")
    return p.stdout


def _focused_monitor() -> dict:
    return next(m for m in json.loads(_sh(["hyprctl", "monitors", "-j"])) if m.get("focused"))


def look() -> tuple[bytes, str]:
    """Screenshot of the focused monitor. Returns (jpeg bytes, a note on how to address it)."""
    global _last_view
    notice.clear()                         # Auren's own OSD note isn't part of what it should see
    m = _focused_monitor()
    lw, lh = round(m["width"] / m["scale"]), round(m["height"] / m["scale"])     # layout (logical) size
    factor = IMAGE_WIDTH / lw              # grim's -s scales from the monitor's layout size, not physical pixels
    with tempfile.NamedTemporaryFile(suffix=".png") as f:
        _sh(["grim", "-o", m["name"], "-s", f"{factor:.4f}", f.name])
        data, iw, ih = _with_grid(Path(f.name))
    _last_view = {"x": m["x"], "y": m["y"], "lw": lw, "lh": lh, "iw": iw, "ih": ih, "at": time.time()}
    note = (f"Screenshot of monitor {m['name']}, {iw}x{ih} pixels, with a coordinate grid: thin lines every "
            f"{GRID} pixels, numbered along the top (x) and left (y) edges. Read the target's position from those "
            "numbers (don't estimate pixels from the image size) and pass it to click_at.")
    return data, note


GRID = 50


def snapshot(window: str) -> bytes:
    """A plain JPEG of the monitor showing `window`, brought to the front first, for the judge to read: what
    it sees is where the keys will go. No grid, and the brain's click_at coordinates still refer to its own
    last look."""
    import io

    from PIL import Image as PILImage
    if _active_window() != window:
        _sh(["hyprctl", "dispatch", f'hl.dsp.focus({{ window = "address:{window}" }})'])
        time.sleep(0.15)
    if _active_window() != window:
        raise ScreenError("that window can't be brought to the front")
    m = _focused_monitor()
    factor = IMAGE_WIDTH / round(m["width"] / m["scale"])
    with tempfile.NamedTemporaryFile(suffix=".png") as f:
        _sh(["grim", "-o", m["name"], "-s", f"{factor:.4f}", f.name])
        buf = io.BytesIO()
        PILImage.open(f.name).convert("RGB").save(buf, "JPEG", quality=80)
    return buf.getvalue()


def _with_grid(png: Path) -> tuple[bytes, int, int]:
    """Draw a light, labelled grid so the model reads coordinates off the image instead of estimating them.
    Returns (jpeg, width, height) as actually captured."""
    import io

    from PIL import Image as PILImage
    from PIL import ImageDraw
    img = PILImage.open(png).convert("RGB")
    w, h = img.size
    overlay = PILImage.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    for x in range(GRID, w, GRID):
        d.line([(x, 0), (x, h)], fill=(255, 0, 255, 70 if x % (GRID * 2) else 120), width=1)
    for y in range(GRID, h, GRID):
        d.line([(0, y), (w, y)], fill=(255, 0, 255, 70 if y % (GRID * 2) else 120), width=1)
    for x in range(GRID * 2, w, GRID * 2):
        d.rectangle([x - 14, 0, x + 14, 11], fill=(0, 0, 0, 200))
        d.text((x - 12, -1), str(x), fill=(255, 255, 0, 255))
    for y in range(GRID * 2, h, GRID * 2):
        d.rectangle([0, y - 6, 24, 6 + y], fill=(0, 0, 0, 200))
        d.text((1, y - 7), str(y), fill=(255, 255, 0, 255))
    img = PILImage.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=75)
    return buf.getvalue(), w, h


def _to_layout(x: float, y: float) -> tuple[int, int]:
    v = _last_view
    if v is None or time.time() - v["at"] > 300:
        raise ScreenError("look at the screen first (look_at_screen), then click using that image's coordinates")
    if not (0 <= x <= v["iw"] and 0 <= y <= v["ih"]):
        raise ScreenError(f"({x}, {y}) is outside the {v['iw']}x{v['ih']} screenshot")
    return round(v["x"] + x * v["lw"] / v["iw"]), round(v["y"] + y * v["lh"] / v["ih"])


def _to_image(lx: int, ly: int) -> tuple[int, int]:
    """Layout coordinates back to the last screenshot's pixels: what tools report, so the brain compares
    like with like (layout numbers look 1.9x off next to the image)."""
    v = _last_view
    return round((lx - v["x"]) * v["iw"] / v["lw"]), round((ly - v["y"]) * v["ih"] / v["lh"])


def _device():
    """A virtual mouse (buttons + wheel). Kept open: a new input device takes a moment to be picked up."""
    global _mouse
    if _mouse is None:
        from evdev import UInput
        from evdev import ecodes as e
        try:
            _mouse = UInput({e.EV_KEY: [e.BTN_LEFT, e.BTN_RIGHT, e.BTN_MIDDLE],
                             e.EV_REL: [e.REL_X, e.REL_Y, e.REL_WHEEL, e.REL_HWHEEL]}, name="auren-virtual-mouse")
        except (OSError, PermissionError) as err:
            raise ScreenError(f"can't create a virtual mouse via /dev/uinput: {err}") from None
        time.sleep(0.6)
    return _mouse


def _cursor() -> tuple[int, int]:
    x, y = _sh(["hyprctl", "cursorpos"]).strip().split(",")
    return int(x), int(y)


def _move(x: int, y: int) -> None:
    out = _sh(["hyprctl", "dispatch", f"hl.dsp.cursor.move({{ x = {x}, y = {y} }})"]).strip()
    if out != "ok":
        raise ScreenError(f"couldn't move the cursor: {out}")


def view_id() -> float | None:
    """Which screenshot click_at coordinates refer to now (None: no recent look)."""
    return _last_view["at"] if _last_view else None


def active_window() -> str:
    """The focused window's address."""
    return _active_window()


def _active_window() -> str:
    try:
        return json.loads(_sh(["hyprctl", "activewindow", "-j"])).get("address", "")
    except (ScreenError, json.JSONDecodeError):
        return ""


def window(address: str) -> dict:
    """A window's class and title ({} if it's gone)."""
    try:
        wins = json.loads(_sh(["hyprctl", "clients", "-j"]))
    except (ScreenError, json.JSONDecodeError):
        return {}
    w = next((w for w in wins if w.get("address") == address), None)
    return {"class": w.get("class") or "", "title": w.get("title") or ""} if w else {}


def window_at(x: float, y: float) -> str:
    """The address of the window under pixel (x, y) of the last look ("" if that can't be told)."""
    try:
        lx, ly = _to_layout(x, y)
        wins = json.loads(_sh(["hyprctl", "clients", "-j"]))
        # Workspaces go by address: Hyprland 0.57 gives special and named ones no id (and names can repeat).
        shown = {w["address"] for m in json.loads(_sh(["hyprctl", "monitors", "-j"]))
                 for w in (m.get("activeWorkspace") or {}, m.get("specialWorkspace") or {}) if w.get("address")}
    except (ScreenError, json.JSONDecodeError, KeyError, TypeError):
        return ""
    under = [w for w in wins if w.get("mapped", True) and not w.get("hidden")
             and (w.get("workspace") or {}).get("address") in shown
             and w["at"][0] <= lx < w["at"][0] + w["size"][0] and w["at"][1] <= ly < w["at"][1] + w["size"][1]]
    return min(under, key=lambda w: w.get("focusHistoryID", 99))["address"] if under else ""


def key_target() -> str:
    """The window typed text and pressed keys go to: the one auren last clicked (in the last two minutes),
    else the focused one."""
    if _clicked and time.time() - _clicked["at"] <= 120 and _clicked["address"]:
        return _clicked["address"]
    return _active_window()


def _refocus() -> None:
    """Type into the window auren last clicked, even if the focus moved since (the user's mouse moved,
    focus follows it)."""
    target = key_target()
    if target and _active_window() != target:
        _sh(["hyprctl", "dispatch", f'hl.dsp.focus({{ window = "address:{target}" }})'])
        time.sleep(0.1)


def focus(address: str) -> None:
    """Bring a window to the front and make it where typed text and keys go."""
    global _clicked
    _sh(["hyprctl", "dispatch", f'hl.dsp.focus({{ window = "address:{address}" }})'])
    _clicked = {"address": address, "at": time.time()}
    time.sleep(0.15)


def hover(lx: int, ly: int) -> None:
    """Put the pointer at layout (lx, ly) without clicking."""
    _move(round(lx), round(ly))
    time.sleep(0.12)


def click(x: float, y: float, button: str = "left", double: bool = False, restore: bool = False) -> str:
    lx, ly = _to_layout(x, y)
    click_layout(lx, ly, button, double, restore)
    return f"{'double-' if double else ''}{button}-clicked at ({round(x)}, {round(y)}) in the screenshot"


def click_layout(lx: int, ly: int, button: str = "left", double: bool = False, restore: bool = False) -> None:
    """Click at layout (screen) coordinates: for callers that know where a window is, not a screenshot."""
    from evdev import ecodes as e
    btn = {"left": e.BTN_LEFT, "right": e.BTN_RIGHT, "middle": e.BTN_MIDDLE}.get(button)
    if btn is None:
        raise ScreenError("button must be left, right or middle")
    lx, ly = round(lx), round(ly)
    with _lock:
        dev = _device()
        before = _cursor()
        _move(lx, ly)
        time.sleep(0.12)                      # let the app see the pointer arrive (hover states)
        for _ in range(2 if double else 1):
            dev.write(e.EV_KEY, btn, 1); dev.syn()
            time.sleep(0.05)
            dev.write(e.EV_KEY, btn, 0); dev.syn()
            time.sleep(0.08)
        time.sleep(0.1)
        global _clicked
        _clicked = {"address": _active_window(), "at": time.time()}
        if restore:
            time.sleep(0.25)
            _move(*before)


_HOLD = {"shift": "KEY_LEFTSHIFT", "ctrl": "KEY_LEFTCTRL", "control": "KEY_LEFTCTRL", "alt": "KEY_LEFTALT",
         "super": "KEY_LEFTMETA", "win": "KEY_LEFTMETA"}


_DIGITS = {str(d): f"KEY_{d}" for d in range(10)}
_PHYSICAL = {**_DIGITS, "enter": "KEY_ENTER", "escape": "KEY_ESC"}       # the same key in every layout


# Keys type_keys uses to keep a code editor from changing what it types (see _guarded).
_EDIT = ("KEY_ENTER", "KEY_LEFT", "KEY_RIGHT", "KEY_HOME", "KEY_BACKSPACE")


# Every printable ASCII character as (physical key, shift) on a US keyboard, for type_keys. The keys go
# out from the virtual keyboard like a real keyboard's, so the app sees real keycodes. wtype makes up a
# keymap instead, and Chromium misread its punctuation: a " or $ that landed on Backspace's keycode
# deleted the letter before it, so Blindfold typed `echox` for `echo "$x"`.
_US = {" ": ("KEY_SPACE", False), "\t": ("KEY_TAB", False),
       **{c: (f"KEY_{c.upper()}", False) for c in "abcdefghijklmnopqrstuvwxyz"},
       **{c: (f"KEY_{c}", True) for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"},
       **{d: (k, False) for d, k in _DIGITS.items()},
       **{c: (f"KEY_{d}", True) for c, d in zip("!@#$%^&*()", "1234567890", strict=True)},
       **{c: (k, False) for c, k in zip("-=[]\\;'`,./", ("KEY_MINUS", "KEY_EQUAL", "KEY_LEFTBRACE", "KEY_RIGHTBRACE",
          "KEY_BACKSLASH", "KEY_SEMICOLON", "KEY_APOSTROPHE", "KEY_GRAVE", "KEY_COMMA", "KEY_DOT", "KEY_SLASH"), strict=True)},
       **{c: (k, True) for c, k in zip('_+{}|:"~<>?', ("KEY_MINUS", "KEY_EQUAL", "KEY_LEFTBRACE", "KEY_RIGHTBRACE",
          "KEY_BACKSLASH", "KEY_SEMICOLON", "KEY_APOSTROPHE", "KEY_GRAVE", "KEY_COMMA", "KEY_DOT", "KEY_SLASH"), strict=True)}}


def _keys():
    """A virtual keyboard: for holding modifiers during a drag, shortcuts by physical key (press_code) and
    typing (type_keys)."""
    global _keyboard
    if _keyboard is None:
        from evdev import UInput
        from evdev import ecodes as e
        from evdev.uinput import UInputError
        try:
            _keyboard = UInput({e.EV_KEY: [getattr(e, k) for k in sorted({*_HOLD.values(), *_PHYSICAL.values(), *(k for k, _ in _US.values()), *_EDIT})]},
                               name="auren-virtual-keys")
        except (OSError, UInputError) as err:
            raise _KeyboardUnavailable(f"can't create a virtual keyboard via /dev/uinput: {err}") from None
        time.sleep(0.6)
    return _keyboard


def keys_ready() -> None:
    """Make the virtual keyboard now, before keys that depend on a popup staying open: right after it was made,
    a Ctrl+K from wtype opened nothing in Spotify's web player."""
    if _keyboard is None:
        _keys()
        time.sleep(1.4)


def _glide(dev, tx: int, ty: int, steps: int, duration: float) -> None:
    """Move the pointer to layout (tx, ty) with relative motion while a button is held, in `steps` legs.
    Each leg aims at the next point on the straight line, from where the cursor really is; the gain
    (pixels moved per unit sent, which acceleration changes) is learned as it goes."""
    from evdev import ecodes as e
    sx, sy = _cursor()
    gain = 1.0
    for i in range(1, steps + 1):
        px, py = sx + (tx - sx) * i / steps, sy + (ty - sy) * i / steps
        cx, cy = _cursor()
        dx, dy = round((px - cx) / gain), round((py - cy) / gain)
        if dx or dy:
            dev.write(e.EV_REL, e.REL_X, dx); dev.write(e.EV_REL, e.REL_Y, dy); dev.syn()
            time.sleep(max(0.004, duration / steps))
            nx, ny = _cursor()
            sent, moved = abs(dx) + abs(dy), abs(nx - cx) + abs(ny - cy)
            if sent >= 3 and moved:
                gain = max(0.3, min(3.0, 0.5 * gain + 0.5 * moved / sent))
    for _ in range(12):                       # settle exactly on the target
        cx, cy = _cursor()
        if abs(tx - cx) <= 1 and abs(ty - cy) <= 1:
            break
        dx, dy = round((tx - cx) / gain) or (tx > cx) - (tx < cx), round((ty - cy) / gain) or (ty > cy) - (ty < cy)
        dev.write(e.EV_REL, e.REL_X, dx); dev.write(e.EV_REL, e.REL_Y, dy); dev.syn()
        time.sleep(0.01)


def _hold_keys(hold: str) -> list[str]:
    keys = [p.strip().lower() for p in hold.split("+") if p.strip()]
    unknown = [k for k in keys if k not in _HOLD]
    if unknown:
        raise ScreenError(f"can only hold shift, ctrl, alt or super, not {', '.join(unknown)}")
    return keys


def drag(x1: float, y1: float, x2: float, y2: float, hold: str = "", button: str = "left",
         duration: float = 0.5) -> str:
    """Press at image (x1, y1), move to (x2, y2), release. hold: '', 'shift', 'ctrl', 'alt' or 'super'
    (several with '+'), held during the whole drag."""
    _hold_keys(hold)
    lx1, ly1 = _to_layout(x1, y1)
    lx2, ly2 = _to_layout(x2, y2)
    end = _to_image(*drag_layout(lx1, ly1, lx2, ly2, hold, button, duration))
    held = f" holding {hold}" if hold.strip() else ""
    return f"dragged from ({round(x1)}, {round(y1)}) to ({end[0]}, {end[1]}) in the screenshot{held}"


def drag_layout(lx1: int, ly1: int, lx2: int, ly2: int, hold: str = "", button: str = "left",
                duration: float = 0.5) -> tuple[int, int]:
    """drag() in layout (screen) coordinates. Returns where the pointer let go."""
    from evdev import ecodes as e
    btn = {"left": e.BTN_LEFT, "right": e.BTN_RIGHT, "middle": e.BTN_MIDDLE}.get(button)
    if btn is None:
        raise ScreenError("button must be left, right or middle")
    keys = _hold_keys(hold)
    lx1, ly1, lx2, ly2 = round(lx1), round(ly1), round(lx2), round(ly2)
    with _lock:
        dev = _device()
        kb = _keys() if keys else None
        codes = [getattr(e, _HOLD[k]) for k in keys]
        _move(lx1, ly1)
        time.sleep(0.12)
        try:
            for c in codes:
                kb.write(e.EV_KEY, c, 1); kb.syn()
            dev.write(e.EV_KEY, btn, 1); dev.syn()
            time.sleep(0.08)
            steps = max(8, min(60, int((abs(lx2 - lx1) + abs(ly2 - ly1)) / 12)))
            _glide(dev, lx2, ly2, steps, duration)
            time.sleep(0.08)
        finally:                               # never leave a button or a modifier held down
            dev.write(e.EV_KEY, btn, 0); dev.syn()
            for c in reversed(codes):
                kb.write(e.EV_KEY, c, 0); kb.syn()
        time.sleep(0.1)
        global _clicked
        _clicked = {"address": _active_window(), "at": time.time()}
        return _cursor()


def scroll(x: float, y: float, direction: str = "down", amount: int = 3) -> str:
    from evdev import ecodes as e
    lx, ly = _to_layout(x, y)
    with _lock:
        dev = _device()
        _move(lx, ly)
        time.sleep(0.1)
        step = -1 if direction == "down" else 1
        for _ in range(max(1, min(amount, 20))):
            dev.write(e.EV_REL, e.REL_WHEEL, step); dev.syn()
            time.sleep(0.03)
    return f"scrolled {direction} {amount} at ({round(x)}, {round(y)}) in the screenshot"


# Window classes of terminals, where Ctrl+V isn't paste. Whole names: a web app's class is its address
# ("chrome-footlocker.com__-Default"), which can contain a terminal's name.
TERMINALS = frozenset({
    "alacritty", "kitty", "foot", "footclient", "com.mitchellh.ghostty", "ghostty", "org.wezfurlong.wezterm",
    "wezterm", "org.kde.konsole", "konsole", "org.gnome.terminal", "gnome-terminal-server", "org.gnome.console",
    "kgx", "com.gexperts.tilix", "tilix", "terminator", "xfce4-terminal", "xterm", "uxterm", "urxvt", "st",
    "st-256color", "rio", "com.raggesilver.blackbox", "herdr-app",
})


def press_code(combo: str) -> str:
    """A shortcut by physical key position, such as 'shift+2' or 'shift+enter', from the virtual keyboard
    (modifiers with a digit, Enter or Escape). These sit on the same keys in every layout, so this is safe
    whatever the user's layout."""
    from evdev import ecodes as e
    parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    if not parts or parts[-1] not in _PHYSICAL or any(p not in _HOLD for p in parts[:-1]):
        raise ScreenError(f"press_code takes modifiers and a digit, Enter or Escape, like shift+2, not {combo!r}")
    mods, key = [getattr(e, _HOLD[p]) for p in parts[:-1]], getattr(e, _PHYSICAL[parts[-1]])
    _refocus()
    with _lock:
        kb = _keys()
        try:
            for c in mods:
                kb.write(e.EV_KEY, c, 1); kb.syn()
            kb.write(e.EV_KEY, key, 1); kb.syn()
            time.sleep(0.04)
        finally:                               # never leave the digit or a modifier held down
            for c in (key, *reversed(mods)):
                kb.write(e.EV_KEY, c, 0); kb.syn()
    return f"pressed {combo}"


def paste_after(combo: str, text: str) -> None:
    """Press a shortcut, then paste text, in one wtype run: for a box the shortcut opens that closes when the
    focus leaves it (a second run would close it first). Keys after that: press_code."""
    _refocus()
    saved = clipboard.save()
    try:
        clipboard.copy(text.encode(), clipboard.TEXT)
    except clipboard.ClipboardError as err:
        raise ScreenError(f"can't paste: {err}") from None
    try:
        time.sleep(0.05)
        _sh(["wtype", *_wtype_keys(combo), "-s", "700", "-M", "ctrl", "-k", "v", "-m", "ctrl"])
        time.sleep(0.4)                       # the app reads the clipboard after the key: don't swap it out yet
    finally:
        clipboard.restore(saved, ours=text.encode())


def type_text(text: str) -> str:
    _refocus()
    try:
        window = json.loads(_sh(["hyprctl", "activewindow", "-j"])).get("class", "")
    except (ScreenError, json.JSONDecodeError):
        window = ""
    if window.lower() in TERMINALS:
        _sh(["wtype", "--", text])
        return f"typed {len(text)} characters"
    saved = clipboard.save()
    try:
        clipboard.copy(text.encode(), clipboard.TEXT)    # sensitive: a clipboard history doesn't keep what Auren types
    except clipboard.ClipboardError:
        if re.search(r"[\r\n]", text):      # typed, a line break is Enter: it could send what's above it
            raise ScreenError("can't paste (no wl-copy), and typing a line break would press Enter: type one line at a time") from None
        _sh(["wtype", "--", text])            # no wl-copy: type it, letters may drop
        return f"typed {len(text)} characters (no wl-copy, so check it came out right)"
    try:
        time.sleep(0.05)
        _sh(["wtype", "-M", "ctrl", "-k", "v", "-m", "ctrl"])
        time.sleep(0.4)                       # the app reads the clipboard after the key: don't swap it out yet
    finally:
        clipboard.restore(saved, ours=text.encode())    # unless the user copied something meanwhile
    return f"pasted {len(text)} characters"


KEY_DELAY_MS = 12       # per typed key: some apps drop letters that come faster


def _us_layout() -> bool:
    """Whether the keyboard layout is plain US, the one _US's keys are for."""
    def opt(name: str) -> str:
        return json.loads(_sh(["hyprctl", "getoption", f"input:{name}", "-j"])).get("str", "").strip()
    try:
        return opt("kb_layout") == "us" and not opt("kb_variant")
    except (ScreenError, json.JSONDecodeError):
        return False


def _tap(kb, key: int, shift: bool) -> None:
    from evdev import ecodes as e
    half = KEY_DELAY_MS / 2000
    if shift:
        kb.write(e.EV_KEY, e.KEY_LEFTSHIFT, 1); kb.syn()
    try:
        kb.write(e.EV_KEY, key, 1); kb.syn()
        time.sleep(half)
    finally:                                   # never leave a key or Shift held down
        kb.write(e.EV_KEY, key, 0); kb.syn()
        if shift:
            kb.write(e.EV_KEY, e.KEY_LEFTSHIFT, 0); kb.syn()
    time.sleep(half)


# Characters a code editor may answer by inserting more: an auto-closed bracket or quote, an auto-indent
# after a line break, a suggestion accepted by Tab or Shift+Enter.
_HELPED = re.compile(r"[\n\r\t(\[{\"'`]")
SENTINEL = "x"


def type_keys(text: str) -> str:
    """Type text as real key presses only, never through the clipboard (Blindfold mode). A line break is
    Shift+Enter, a new line in a chat or a multi-line field; a terminal has no such key (Shift+Enter runs the
    line there), so text with line breaks fails in one. On a US layout every ASCII character goes out as its
    real key from the virtual keyboard, exactly as if typed; other characters (and other layouts) go
    through wtype.

    Text a code editor would add to (brackets, quotes, line breaks, tabs) is typed so the editor can't:
    - A letter (SENTINEL) sits just after the cursor while typing, then is deleted. Monaco, CodeMirror
      and Ace only auto-close a bracket or quote before a space, a closer or the end of the line, never
      before a letter, so `(` stays `(`. It goes with Right and Backspace, not Delete, which zsh
      doesn't bind (it types `~`).
    - After each line break, whatever indent the editor added is selected (Shift+Home twice: the first
      stops where the indent ends, after a throwaway letter typed so there's always something to select)
      and deleted, then the line's own indent is typed.
    - Before a line break or Tab, a space and Backspace close any suggestion list, since Monaco accepts a
      suggestion on Tab and Shift+Enter.
    In a plain text box these are no-ops: the same text comes out."""
    from evdev import ecodes as e
    _refocus()
    lines = re.split(r"\r\n|\r|\n", text)
    if len(lines) > 1:
        try:
            app = json.loads(_sh(["hyprctl", "activewindow", "-j"])).get("class", "")
        except (ScreenError, json.JSONDecodeError):
            app = ""
        if app.lower() in TERMINALS:
            raise ScreenError("can't type line breaks in a terminal without running the line: type one line at a time")
    real = _us_layout()
    wtyped = 0
    with _lock:
        try:
            kb = _keys() if real else None
        except ScreenError:                    # no /dev/uinput: wtype it is, before any key went out
            kb, real = None, False
        guarded = bool(kb) and bool(_HELPED.search(text))

        def char(c: str) -> None:
            _tap(kb, getattr(e, _US[c][0]), _US[c][1])

        def close_suggestions() -> None:
            char(" ")
            _tap(kb, e.KEY_BACKSPACE, False)

        if guarded:
            char(SENTINEL)
            _tap(kb, e.KEY_LEFT, False)
        for i, line in enumerate(lines):
            if i:
                if kb:
                    if guarded:
                        close_suggestions()
                    _tap(kb, e.KEY_ENTER, True)
                    if guarded:                # drop the editor's auto-indent
                        char(SENTINEL)
                        _tap(kb, e.KEY_HOME, True)
                        _tap(kb, e.KEY_HOME, True)
                        _tap(kb, e.KEY_BACKSPACE, False)
                else:
                    _sh(["wtype", "-M", "shift", "-k", "Return", "-m", "shift"])
            # runs of characters the virtual keyboard has, and runs it doesn't (é, emoji)
            for run in re.findall(r"[ -~\t]+|[^ -~\t]+", line) if kb else ([line] if line else []):
                if kb and run[0] in _US:
                    for c in run:
                        if c == "\t" and guarded:
                            close_suggestions()
                        char(c)
                else:
                    _sh(["wtype", "-d", str(KEY_DELAY_MS), "--", run], timeout=10 + len(run) * KEY_DELAY_MS / 1000 * 2)
                    wtyped += len(run)
        if guarded:                            # Right, Backspace: zsh has no Delete key binding (it types ~)
            _tap(kb, e.KEY_RIGHT, False)
            _tap(kb, e.KEY_BACKSPACE, False)
    breaks = f", {len(lines) - 1} line break(s) as Shift+Enter" if len(lines) > 1 else ""
    if not wtyped:
        return f"typed {len(text)} characters as real key presses{breaks}"
    return (f"typed {len(text)} characters key by key{breaks}; {wtyped} of them through wtype"
            + ("" if real else " (the keyboard layout isn't plain US)") + ": look again to check those came through")


_KEY_NAMES = {"enter": "Return", "return": "Return", "esc": "Escape", "escape": "Escape", "tab": "Tab",
              "space": "space", "backspace": "BackSpace", "delete": "Delete", "up": "Up", "down": "Down",
              "left": "Left", "right": "Right", "home": "Home", "end": "End", "pageup": "Prior", "pagedown": "Next"}
_MODS = {"ctrl": "ctrl", "control": "ctrl", "shift": "shift", "alt": "alt", "super": "logo", "win": "logo"}


def press_keys(combo: str) -> str:
    """A key or shortcut such as 'Enter', 'Escape', 'ctrl+s', 'ctrl+shift+t', 'alt+F4'."""
    parts = [p.strip() for p in combo.split("+") if p.strip()]
    if not parts:
        raise ScreenError("no key given")
    mods = [_MODS[p.lower()] for p in parts[:-1] if p.lower() in _MODS]
    unknown = [p for p in parts[:-1] if p.lower() not in _MODS]
    if unknown:
        raise ScreenError(f"unknown modifier(s): {', '.join(unknown)}")
    if mods and parts[-1] in _DIGITS:       # Ctrl+2 and the like: by physical key (see the module docstring)
        try:
            return press_code(combo)
        except _KeyboardUnavailable:
            pass                          # no keys were sent: the existing wtype path is safe to try
    _refocus()
    _sh(["wtype", *_wtype_keys(combo)])
    return f"pressed {combo}"


def _wtype_keys(combo: str) -> list[str]:
    """wtype's arguments for a key or shortcut ('Enter', 'ctrl+k'): modifiers down, the key, modifiers up."""
    parts = [p.strip() for p in combo.split("+") if p.strip()]
    mods = [_MODS[p.lower()] for p in parts[:-1]]
    args = []
    for m in mods:
        args += ["-M", m]
    args += ["-k", _KEY_NAMES.get(parts[-1].lower(), parts[-1])]
    for m in reversed(mods):
        args += ["-m", m]
    return args


if sys.platform == "darwin":
    from ..mac.screen import *  # noqa: E402, F403 - the macOS versions of the functions above
