"""Where did I leave off: a snapshot of the work context, kept when a focus or study session ends, once each
time the user steps away (the desktop goes idle, or the screen locks), and when the daemon stops; said back
and reopened on request (tools_focus.py).

A snapshot: {at, why, windows: [{class, title, workspace}], focusedWindow, herdrAgents (when herdr runs),
lastExchanges (the last three of history.jsonl for each place they were had: {device, user, auren}, device ""
for the desk, a phone's id for that phone; never one that holds or speaks of a secret, by the phone history's
filter), focus (the session's kind, reason and topic)}. Browser tabs are left out: Open Browser Use lists only
Auren's own tabs, not the user's. The last KEEP are kept in STATE_DIR/leftoff.jsonl, in the order they were
taken.

Read back (summary), a snapshot shows only the asker's own exchanges (the desk's to the desk, a phone's to that
phone, as the phone's history does), filtered for secrets again; one saved without its device is left out.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from . import config

log = logging.getLogger(__name__)

PATH = config.STATE_DIR / "leftoff.jsonl"
HISTORY = config.HISTORY
KEEP = 20
REOPEN_MAX = 8                      # apps reopened at most (each waits for its window)
_SAVING = threading.Lock()          # snapshots are taken on threads: one read-modify-replace at a time

PRETTY = {"code": "VS Code", "code-oss": "VS Code", "cursor": "Cursor", "zed": "Zed", "dev.zed.zed": "Zed",
          "com.mitchellh.ghostty": "Ghostty", "alacritty": "Alacritty", "kitty": "kitty",
          "org.gnome.nautilus": "Files", "obsidian": "Obsidian", "chromium": "Chromium",
          "google-chrome": "Chrome", "brave-browser": "Brave", "firefox": "Firefox"}


def _skip(cls: str) -> bool:
    return not cls or "auren" in cls or "quickshell" in cls


def _windows() -> tuple[list[dict], dict | None]:
    from .hands import desktop
    wins, focused = [], None
    for w in desktop.windows():
        cls = str(w.get("class") or "")
        if not w.get("mapped", True) or _skip(cls.lower()):
            continue
        item = {"class": cls, "title": str(w.get("title") or "")[:200],
                "workspace": str((w.get("workspace") or {}).get("name") or "")}
        wins.append(item)
        if w.get("focusHistoryID") == 0:
            focused = item
    return wins[:40], focused


def _agents() -> list[dict]:
    from . import integrations
    from .hands import herdr
    if not integrations.active("herdr"):
        return []
    return [{"name": a.name or a.pane_id, "kind": a.kind, "status": a.status, "cwd": a.cwd,
             "workspace": a.workspace, "tab": a.tab} for a in herdr.agents()][:20]


def _secret_filter() -> tuple[bool, Any]:
    """(whether the phone history's secret filter can be had, its guard)."""
    from . import phone_server
    try:
        return True, phone_server._guard(even_when_off=True)
    except Exception as e:  # noqa: BLE001 - no filter, no exchanges
        log.debug("leftoff: no secret filter (%s)", e)
        return False, None


def _secret(user: str, auren: str, guard: Any) -> bool:
    from . import phone_server
    return phone_server._secretive(user, auren, guard=guard)


def _exchanges(path: Path | None = None, n: int = 3) -> list[dict]:
    """The last n exchanges in history.jsonl for each device (the desk is ""): {device, user, auren}, each cut to
    200 characters, oldest first. One that holds or speaks of a secret (phone_server's filter for the phone's
    history), used memory_secret or ran under Blindfold is left out whole; if the filter can't be had, none
    are kept."""
    ok, guard = _secret_filter()
    if not ok:
        return []
    path = path or HISTORY
    try:
        with path.open("rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 65536))
            tail = f.read().decode(errors="replace").splitlines()
    except OSError:
        return []
    out: list[dict] = []
    per: dict[str, int] = {}
    for line in reversed(tail):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict) or not (r.get("transcript") or r.get("reply")) or r.get("blindfold"):
            continue
        device = str(r.get("device") or "")
        if per.get(device, 0) >= n:
            continue
        said, reply = str(r.get("transcript") or ""), str(r.get("reply") or "")
        tools = r.get("tools") if isinstance(r.get("tools"), list) else []
        if "memory_secret" in tools or _secret(said, reply, guard):
            continue
        out.append({"device": device, "user": said[:200], "auren": reply[:200]})
        per[device] = per.get(device, 0) + 1
        if len(out) >= 4 * n:
            break
    return out[::-1]


def shown(snap: dict, viewer: str = "") -> dict:
    """A snapshot as `viewer` (the desk: "", a phone: its id) may see it: only their own exchanges, each looked
    at for secrets again (a snapshot may predate a secret, or the filter); one without its device (saved before
    devices were kept) is left out."""
    ok, guard = _secret_filter()
    mine = []
    got = snap.get("lastExchanges")
    for x in got if ok and isinstance(got, list) else []:
        if (isinstance(x, dict) and x.get("device") == viewer and isinstance(x.get("user"), str)
                and isinstance(x.get("auren"), str) and not _secret(x["user"], x["auren"], guard)):
            mine.append({"user": x["user"], "auren": x["auren"]})
    return {**snap, "lastExchanges": mine}


def snapshot(why: str, session: dict | None = None, now: float | None = None) -> dict:
    """The work context now. Each part that can't be had is left empty."""
    snap: dict[str, Any] = {"at": time.time() if now is None else now, "why": why, "windows": [],
                            "focusedWindow": None, "herdrAgents": [], "lastExchanges": _exchanges(), "focus": None}
    try:
        snap["windows"], snap["focusedWindow"] = _windows()
    except Exception as e:  # noqa: BLE001 - not on Hyprland: no windows
        log.debug("leftoff: no windows (%s)", e)
    try:
        snap["herdrAgents"] = _agents()
    except Exception as e:  # noqa: BLE001
        log.debug("leftoff: no herdr agents (%s)", e)
    if session:
        snap["focus"] = {"kind": session.get("kind"), "reason": session.get("reason"), "topic": session.get("topic"),
                         "status": session.get("status")}
    return snap


def save(snap: dict) -> None:
    """Kept with the others, in the order they were taken (`at`), the newest KEEP."""
    with _SAVING:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        kept = sorted([*load(), snap], key=lambda s: s["at"])[-KEEP:]
        tmp = PATH.with_name(PATH.name + ".tmp")
        tmp.write_text("".join(json.dumps(s, ensure_ascii=False) + "\n" for s in kept))
        os.replace(tmp, PATH)


def load() -> list[dict]:
    try:
        lines = PATH.read_text().splitlines()
    except FileNotFoundError:
        return []
    out = []
    for line in lines:
        try:
            s = json.loads(line)
        except ValueError:
            continue
        if isinstance(s, dict) and isinstance(s.get("at"), (int, float)):
            out.append(s)
    return out


def record(why: str, session: dict | None = None) -> dict:
    snap = snapshot(why, session)
    save(snap)
    return snap


def latest() -> dict | None:
    """The newest snapshot that shows some work (a window, an agent or a session)."""
    for s in reversed(load()):
        if s.get("focusedWindow") or s.get("windows") or s.get("herdrAgents") or s.get("focus"):
            return s
    return None


def ago(seconds: float) -> str:
    if seconds < 120:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)} minutes ago"
    if seconds < 2 * 3600:
        return "about an hour ago"
    if seconds < 86400:
        return f"about {int(seconds // 3600)} hours ago"
    if seconds < 2 * 86400:
        return "yesterday"
    return f"{int(seconds // 86400)} days ago"


def _app(cls: str) -> str:
    c = cls.lower()
    if c in PRETTY:
        return PRETTY[c]
    if c.startswith(("chrome-", "brave-", "msedge-")) and "__" in c:     # a web app: its site
        return c.split("-", 1)[1].split("__")[0]
    return cls.rsplit(".", 1)[-1][:40] or cls


def _segments(title: str) -> list[str]:
    for sep in (" — ", " - ", " – "):
        if sep in title:
            return [p.strip() for p in title.split(sep) if p.strip()]
    return [title.strip()] if title.strip() else []


def summary(now: float | None = None, viewer: str = "") -> dict:
    """The spoken summary (focus-copy.md section 8) of the latest snapshot, and what it was made from, as
    `viewer` may see it (shown)."""
    now = time.time() if now is None else now
    s = latest()
    if s is None:
        return {"say": "I don't have a snapshot of where you left off yet.", "snapshot": None}
    s = shown(s, viewer)
    w = s.get("focusedWindow") or (s.get("windows") or [None])[0]
    focus = s.get("focus") or {}
    app_or_project, file_or_task = "", ""
    if w:
        parts = _segments(w.get("title") or "")
        app_or_project = parts[1] if len(parts) >= 3 else _app(w.get("class") or "")
        file_or_task = parts[0] if parts else ""
    if focus.get("topic") or focus.get("reason"):
        file_or_task = file_or_task or focus.get("topic") or focus.get("reason")
        app_or_project = app_or_project or ("your study session" if focus.get("kind") == "study" else "Focus Lock")
    line = f"You left off in {app_or_project or 'your desktop'} on {file_or_task or 'what was open'}, {ago(now - s['at'])}."
    waiting = [a for a in s.get("herdrAgents") or [] if a.get("status") in ("blocked", "done")]
    if waiting:
        a = waiting[0]
        line += f" Next up was checking {a['name']}, which is {'waiting for you' if a['status'] == 'blocked' else 'done'}."
    return {"say": line, "snapshot": s}


def _candidates(cls: str) -> list[str]:
    c = cls.lower()
    out = [cls]
    if c.startswith(("chrome-", "brave-", "msedge-")) and "__" in c:
        out.append(c.split("-", 1)[1].split("__")[0].split(".")[0])     # chrome-youtube.com__-Default -> youtube
    elif "." in c:
        out.append(c.rsplit(".", 1)[-1])                              # org.gnome.Nautilus -> nautilus
    return out


def reopen() -> dict:
    """Relaunch the apps of the latest snapshot that aren't open now, on their workspaces (launch_app), without
    moving the view. Nothing is closed."""
    from .hands import desktop
    s = latest()
    if s is None:
        return {"opened": [], "failed": [], "alreadyOpen": [], "note": "no snapshot yet"}
    open_now = {str(w.get("class") or "").lower() for w in desktop.windows()}
    opened, failed, already, tried = [], [], [], set()
    for w in s.get("windows") or []:
        cls = str(w.get("class") or "")
        if not cls or cls.lower() in tried or _skip(cls.lower()):
            continue
        tried.add(cls.lower())
        if cls.lower() in open_now:
            already.append(cls)
            continue
        if len(opened) + len(failed) >= REOPEN_MAX:
            break
        ws = w.get("workspace") or None
        for name in _candidates(cls):
            try:
                opened.append(desktop.launch_app(name, workspace=ws if ws and not ws.startswith("special") else None,
                                                 follow=False))
                break
            except desktop.DesktopError:
                continue
        else:
            failed.append(cls)
    return {"opened": opened, "failed": failed, "alreadyOpen": already}
