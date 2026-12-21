"""auren browser: see and set up the browser tools (abu on a new Linux install, else Open Browser Use).

    auren browser                      which browsers have it, which profiles are connected, which one Auren uses
    auren browser setup [BROWSER]      set it up in a browser (default: your default browser)
        --yes                          don't ask before downloading (for scripts and agents that asked already)
        --no-open                      don't open the extension's Web Store page
        --wait SECONDS                 how long to wait for the extension to connect (default 180; 0: don't)
    auren browser use BROWSER [PROFILE]   always use this browser (and profile); `use auto` goes back to choosing
"""

from __future__ import annotations

import argparse
import sys

from . import settings
from .hands import abu_client, abu_setup, browsers, obu, web
from .hands.browser import BrowserError


def _bold(s: str) -> str:
    return f"\033[1m{s}\033[0m" if sys.stdout.isatty() else s


def status() -> int:
    from .hands import abu
    on_abu = abu_setup.wanted()
    backend, tool = (abu_setup, "abu") if on_abu else (obu, "Open Browser Use")
    binary = backend.cli()
    if binary:
        own = " (Auren's copy)" if binary == str(backend.own_binary()) else ""
        print(f"{tool}: {binary} {backend.version_of(binary)}{own}")
    else:
        print(f"{tool}: not installed")
    conns = abu_client.connections() if on_abu else obu.connections(fresh=True)
    default = browsers.default_kind()
    shown = False
    for kind in browsers.KINDS:
        if not browsers.installed(kind):
            continue
        shown = True
        name = kind.name + (" (default)" if kind == default else "")
        parts = []
        live = ([h.profile_name for h in conns if h.browser == kind.key] if on_abu else
                [c.profile.name if c.profile else "a profile" for c in conns if c.kind == kind])
        if browsers.flatpak(kind):
            parts.append("a Flatpak: not supported")
        elif not backend.registered(kind) and not live:
            parts.append("not set up" if obu.readable(kind) else
                         "its folder can't be read (macOS: Full Disk Access), so its setup can't be seen")
        else:
            parts.append("host registered" if backend.registered(kind) else "host connected")
            ext = abu_setup.loaded_profiles(kind) if on_abu else [p.name for p in obu.with_extension(kind)]
            if ext:
                parts.append("extension in " + ", ".join(ext))
            elif not obu.readable(kind):
                parts.append("its folder can't be read (macOS: Full Disk Access), so the extension can't be seen")
            elif not live:              # a new extension connects before the browser writes it to its profile
                parts.append("extension not installed")
            if live:
                parts.append("connected: " + ", ".join(live))
            elif ext:
                parts.append("not connected" + ("" if browsers.running(kind) else " (not running)"))
        print(f"  {name:<24} " + " · ".join(parts))
    if not shown:
        print("  no Chromium browser is installed")
    st, why = _integration()
    if st == "off":
        print(_bold("Browser tools: turned off") + " (auren browser setup turns them on)")
        return 0
    if on_abu and not web.using_abu():              # abu may be connected, but the tools don't use it yet
        print(_bold("Browser tools: not set up") + ": auren browser setup")
        return 1
    try:
        target = abu._target(None) if on_abu else obu.choose()
    except (browsers.UnknownBrowser, BrowserError) as e:
        print(_bold("Browser tools: ") + str(e))
        return 1
    if isinstance(target, abu_client.Host):
        label, connected = abu._label(target), True
    else:
        missing = backend.not_set_up(target.kind, target.profile)
        if missing:
            print(_bold("Browser tools: not set up") + f" ({missing}): auren browser setup")
            return 1
        label, connected = target.label(), bool(target.conn)
    print(_bold("Browser tools use: ") + label + (" (connected)" if connected else " (opened when needed)"))
    return 0


def _integration() -> tuple[str, str]:
    from . import integrations
    integrations._cache.clear()
    return integrations.state("browser")


def setup(name: str | None, yes: bool, open_store: bool, wait: float) -> int:
    try:
        kind = obu.setup_choice(name)
    except browsers.UnknownBrowser as e:
        print(f"auren browser setup: {e}", file=sys.stderr)
        return 1
    print(f"Setting up the browser tools in {_bold(kind.name)}.")
    on_abu = abu_setup.wanted()
    backend, tool = (abu_setup, "Auren Browser Use") if on_abu else (obu, "Open Browser Use")
    have = backend.cli()
    if have is None or not backend.registered(kind):
        if not on_abu:
            print(f"This downloads Open Browser Use {obu.VERSION} (github.com/iFurySt/open-browser-use, checksum checked)\n"
                  f"into {obu.own_binary().parent} and registers it with {kind.name}.")
        elif have is None:
            print(f"This downloads abu {abu_setup.VERSION} (github.com/kvm404/auren-browser-use, checksum checked)\n"
                  f"into {abu_setup.own_binary().parent} and registers it with {kind.name}.")
        else:
            print(f"This registers abu ({have}) with {kind.name}.")
        if not yes:
            if not sys.stdin.isatty():
                print("Run it with --yes to go ahead without asking.", file=sys.stderr)
                return 2
            if input("Go ahead? [Y/n] ").strip().lower() not in ("", "y", "yes"):
                print("Nothing changed.")
                return 1

    def added() -> bool:
        return bool(abu_setup.loaded_profiles(kind) if on_abu else obu.with_extension(kind))

    def how_to_add(opened: bool) -> None:
        if opened:
            print(f"\nOpening the {tool} extension in {kind.name}: click its \"Add to …\" button, then \"Add extension\".")
            if len(obu.profiles(kind)) > 1:
                print(f"{kind.name} has several profiles: add it in the one Auren should work in.")
            print(f"To add it yourself, open this link in {kind.name}:\n  {backend.STORE_URL}")
        else:
            print(f"\nAdd the {tool} extension yourself: open this link in {kind.name}.\n  {backend.STORE_URL}")

    def to_connect() -> str:
        return f"restart {kind.name}" if browsers.running(kind) else f"open {kind.name}"

    def waiting(opened: bool) -> None:
        if opened or not added():
            how_to_add(opened)
        else:
            print(f"\nThe extension is already in {kind.name}: {to_connect()} so it connects.")
        print(f"Waiting up to {wait:.0f} s for the extension to connect…", flush=True)

    if on_abu:
        if have is None:
            print("Downloading abu…", flush=True)
    else:
        print("Downloading Open Browser Use…" if obu.installed_version() != obu.VERSION else "", end="", flush=True)
    try:
        result = backend.setup(kind, open_store=open_store, wait=wait, on_wait=waiting)
    except obu.SetupError as e:
        print(f"auren browser setup: {e}", file=sys.stderr)
        return 1
    if settings.current()["integrations.browser"] is False:
        settings.save({"integrations.browser": "auto"})
        print("Turned the browser tools on (integrations.browser = auto).")
    if result.connected:
        print(_bold("Done: ") + f"Auren's browser tools work in {result.connected.label()}. "
              f"A running Auren offers them from its next fresh conversation ({settings.fresh_key()}).")
        return 0
    if not added():
        if wait > 0:
            print(f"The extension isn't added yet. Add it in {kind.name}, then run `auren browser` to check:\n"
                  f"  {backend.STORE_URL}")
        else:
            how_to_add(result.opened_store)
            print("Then run `auren browser` to check.")
        return 1 if wait > 0 else 0
    print(f"The extension is installed but hasn't connected: {to_connect()}, then run `auren browser`.")
    return 1 if wait > 0 else 0


def use(name: str, profile: str | None) -> int:
    if name.lower() == "auto":
        settings.save({"browser.name": "auto", "browser.profile": "auto"})
        print("Auren chooses the browser again: a connected one, preferring your default browser.")
        return 0
    try:
        kind = browsers.resolve(name)
    except browsers.UnknownBrowser as e:
        print(f"auren browser use: {e}", file=sys.stderr)
        return 1
    if profile:
        p = obu.find_profile(kind, profile)
        if p is None:
            names = ", ".join(x.label() for x in obu.profiles(kind)) or "none yet"
            print(f"auren browser use: {kind.name} has no profile {profile!r} (profiles: {names})", file=sys.stderr)
            return 1
        profile = p.dir
    settings.save({"browser.name": kind.key, "browser.profile": profile or "auto"})
    print(f"The browser tools use {kind.name}" + (f", profile {profile}" if profile else "") + ".")
    backend = abu_setup if abu_setup.wanted() else obu
    why = backend.not_set_up(kind, obu.find_profile(kind, profile) if profile else None)
    if why:
        print(f"Not set up there yet ({why}): auren browser setup {kind.key}")
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="auren browser", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("status")
    s = sub.add_parser("setup")
    s.add_argument("browser", nargs="?")
    s.add_argument("--yes", "-y", action="store_true")
    s.add_argument("--no-open", action="store_true")
    s.add_argument("--wait", type=float, default=180)
    u = sub.add_parser("use")
    u.add_argument("browser")
    u.add_argument("profile", nargs="?")
    a = ap.parse_args(argv)
    if a.cmd in (None, "status"):
        return status()
    if a.cmd == "setup":
        return setup(a.browser, a.yes, not a.no_open, max(0.0, a.wait))
    return use(a.browser, a.profile)
