"""Optional integrations, and the defaults Auren detects.

Each integration is in one of three states:
- enabled: config.toml's `integrations.<name>` isn't false ("auto" or true);
- installed: what it needs is on this machine. Only then are its tools and its rules offered to the brain,
  except for the browser: its tools are offered whenever it's enabled, so that when it isn't set up they
  can say so and the brain can offer browser_setup;
- ready: checked when a tool runs (the browser may be closed at login and opened later), and the tool says
  what's wrong.

`auren doctor` reports all three.
"""

from __future__ import annotations

import os
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from .settings import current as settings


@dataclass(frozen=True)
class Integration:
    name: str
    what: str
    tools: frozenset[str]
    offer_unset: bool = False       # its tools are offered while it's missing too (they explain how to set it up)
    key: str = ""           # the config.toml switch, if not integrations.<name>

    @property
    def setting(self) -> str:
        return self.key or f"integrations.{self.name}"


CHAT_TOOLS = frozenset({"chat_open", "chat_send"})     # WhatsApp and Discord in one step: on abu only

INTEGRATIONS = {
    "herdr": Integration("herdr", "coding agents in herdr or the Herdr app",
                         frozenset({"list_agents", "read_agent", "prompt_agent", "start_agent", "show_agent"})),
    "browser": Integration("browser", "browser tools (Open Browser Use)",
                           frozenset({"browser_open", "browser_read", "browser_click", "browser_type", "browser_scroll",
                                      "browser_tabs", "browser_switch", "browser_close_tab", "browser_close", "browser_bookmarks",
                                      "recent_downloads"}) | CHAT_TOOLS, offer_unset=True),
    "screen": Integration("screen", "mouse control",
                          frozenset({"click_at", "drag_at", "scroll_at", "excalidraw_draw", "excalidraw_read",
                                     "spotify_play"})),
    "phone": Integration("phone", "phone remote", frozenset({"send_to_phone"}), key="phone.enabled"),
}


CACHE_FOR = 10          # seconds: installing something shows up this soon, without a check per tool call
_cache: dict[str, tuple[float, tuple[bool, str]]] = {}


def installed(name: str) -> tuple[bool, str]:
    """Whether what the integration needs is here, and if not, what's missing."""
    hit = _cache.get(name)
    if hit and time.monotonic() - hit[0] < CACHE_FOR:
        return hit[1]
    result = _installed(name)
    _cache[name] = (time.monotonic(), result)
    return result


def _installed(name: str) -> tuple[bool, str]:
    if name == "herdr":
        from .hands import herdr
        return (True, "") if herdr.installed_backends() else (False, "neither herdr nor the Herdr app is installed")
    if name == "browser":
        # Files only: this runs for every tool call. Which browser and profile is decided when a tool runs.
        from .hands import abu_setup, obu, web
        if web.using_abu():
            return (True, "") if abu_setup.cli() else (False, "abu isn't installed (auren browser setup)")
        if obu.cli() is not None and obu.set_up_somewhere():
            return True, ""
        if abu_setup.wanted():
            return False, "the browser tools aren't set up yet (auren browser setup)"
        if obu.cli() is None:
            return False, "Open Browser Use isn't installed (auren browser setup)"
        return False, "no browser has Open Browser Use and its extension yet (auren browser setup)"
    if name == "screen":
        if sys.platform == "darwin":
            from .mac.windows import trusted
            try:
                ok = trusted()
            except Exception:  # noqa: BLE001 - pyobjc missing
                ok = False
            return (True, "") if ok else (False, "Auren isn't allowed under Privacy & Security → Accessibility")
        return (True, "") if os.access("/dev/uinput", os.W_OK) else (False, "/dev/uinput isn't writable")
    if name == "phone":
        from . import phone
        return (True, "") if phone.devices() else (False, "no phone is paired (auren phone pair)")
    raise KeyError(name)


def state(name: str) -> tuple[str, str]:
    """("on" | "off" | "missing", why): off when config turns it off; missing when it's wanted but not here."""
    if settings()[INTEGRATIONS[name].setting] is False:
        return "off", "turned off in config.toml"
    ok, why = installed(name)
    return ("on", "") if ok else ("missing", why)


def active(name: str) -> bool:
    return state(name)[0] == "on"


def offered(name: str) -> bool:
    """Its tools (and rules) are offered to the brain: it's on, or missing but it can be set up here."""
    st = state(name)[0]
    return st == "on" or (st == "missing" and INTEGRATIONS[name].offer_unset and _can_set_up(name))


def _can_set_up(name: str) -> bool:
    if name == "browser":           # abu and Open Browser Use need a Chromium browser to be set up in
        from .hands import browsers
        return any(browsers.installed(k) and not browsers.flatpak(k) for k in browsers.KINDS)
    return True


def hidden_tools() -> set[str]:
    """Tools of integrations that are off or missing: the brain isn't offered them."""
    from .hands import web
    hidden = {t for n, i in INTEGRATIONS.items() if not offered(n) for t in i.tools}
    if sys.platform == "darwin" or not web.using_abu():
        hidden |= CHAT_TOOLS
    hidden.discard("start_agent")       # without herdr it opens the agent in a terminal window
    return hidden


# --- coding agents ------------------------------------------------------------------------------

AGENT_ORDER = ["claude", "codex", "opencode", "gemini", "agy", "grok", "cursor", "copilot", "kimi", "amp", "qwen",
               "pi", "muse"]
AGENT_COMMANDS = {"cursor": "cursor-agent"}         # where the command isn't the kind's name
OMARCHY_AGENT = Path.home() / ".config/omarchy/defaults/agent"


def agent_installed(kind: str) -> bool:
    return shutil.which(AGENT_COMMANDS.get(kind, kind)) is not None


def default_agent() -> str:
    """The coding agent for big jobs: agents.default, else Omarchy's default agent, else the first installed."""
    configured = str(settings()["agents.default"]).lower()
    if configured != "auto":
        return configured
    try:
        omarchy = OMARCHY_AGENT.read_text().strip().lower()
    except OSError:
        omarchy = ""
    if omarchy and agent_installed(omarchy):
        return omarchy
    return next((k for k in AGENT_ORDER if agent_installed(k)), "claude")
