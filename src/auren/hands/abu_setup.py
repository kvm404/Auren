"""Setting up abu (github.com/kvm404/auren-browser-use), what a new Linux install's browser tools run on.

Auren uses an `abu` on PATH (the AUR package), else puts a pinned, checksummed release in its data folder.
`abu setup` registers it as the browser's native host, the user adds the extension from the Chrome Web Store,
and `abu doctor --json` says how far that got. The names match obu.py's, so callers can hold either one.
"""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path

from . import abu_client, browsers, obu
from .obu import SetupError

VERSION = "0.1.3"
RELEASE = "https://github.com/kvm404/auren-browser-use/releases/download/v{v}/abu-v{v}-x86_64-linux.tar.gz"
SHA256 = "fc69264834c6bc296582ef12e50c5617ddd70cd65d79b16b440163e74e15a209"
STORE_URL = "https://chromewebstore.google.com/detail/bmmgmgfkcpleokihmkckkpmfkipageam"
HOST_NAME = "dev.auren.abu"


def supported() -> bool:
    """abu is released for x86_64 Linux only."""
    return sys.platform == "linux" and platform.machine().lower() in ("x86_64", "amd64")


def _chose_obu() -> bool:
    """config.toml names obu itself (the default is obu too, and means nothing was chosen)."""
    from .. import settings
    try:
        return tomllib.loads(settings.CONFIG_FILE.read_text()).get("browser", {}).get("use") == "obu"
    except (OSError, ValueError, AttributeError):
        return False


def wanted() -> bool:
    """Whether the browser tools are, or are to be, abu. browser.use says so, or nothing here says Open Browser
    Use: config.toml doesn't name it, Auren never installed its copy, no browser has its host manifest (whether
    or not it works today), and it works in none."""
    from . import web
    return web.using_abu() or (supported() and not _chose_obu() and not os.access(obu.own_binary(), os.X_OK)
                               and not any(obu.host_of(k) for k in browsers.KINDS) and not obu.set_up_somewhere())


def switch_target() -> obu.Target | None:
    """Someone on Open Browser Use who could move to abu: the browser and profile their tools use now. None if
    they are on abu, chose Open Browser Use by name, turned the browser tools off, or abu can't work there."""
    from .. import settings
    from . import web
    if (not supported() or web.using_abu() or _chose_obu() or settings.current()["integrations.browser"] is False
            or not obu.set_up_somewhere()):
        return None
    try:
        target = obu.choose()
    except browsers.UnknownBrowser:
        return None
    return None if browsers.flatpak(target.kind) or obu.not_set_up(target.kind, target.profile) else target


# --- the binary -----------------------------------------------------------------------------------

def _data_home() -> Path:
    from .. import config
    return config.DATA_HOME


def own_binary() -> Path:
    return _data_home() / "abu" / "abu"


def cli() -> str | None:
    """The abu to run: one on PATH, else Auren's own copy."""
    found = shutil.which("abu")
    if found:
        return found
    own = own_binary()
    return str(own) if os.access(own, os.X_OK) else None


def _run(binary: str, *args: str, timeout: float = 30) -> tuple[int, str, str]:
    try:
        p = subprocess.run([binary, *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)
    return p.returncode, p.stdout, p.stderr


def version_of(binary: str) -> str:
    m = re.search(r"\d+\.\d+\.\d+", _run(binary, "--version", timeout=5)[1])
    return m.group(0) if m else "?"


def outdated(version: str) -> bool:
    """Older than the pinned release (or unreadable)."""
    def parts(v: str) -> tuple[int, ...]:
        return tuple(int(x) for x in v.split("."))
    return version == "?" or parts(version) < parts(VERSION)


def install_binary() -> Path:
    """Download the pinned release into Auren's data folder (once), checking its hash."""
    target = own_binary()
    if os.access(target, os.X_OK) and not outdated(version_of(str(target))):
        return target
    if not supported():
        raise SetupError(f"abu has no release for {platform.machine()}")
    try:
        data = obu._fetch(RELEASE.format(v=VERSION))
    except (OSError, http.client.HTTPException) as e:
        raise SetupError(f"couldn't download abu ({e})") from None
    digest = hashlib.sha256(data).hexdigest()
    if digest != SHA256:
        raise SetupError(f"the abu download didn't match its checksum (got {digest[:12]}…): not installed")
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            member = next((m for m in tar.getmembers() if m.isfile() and Path(m.name).name == "abu"), None)
            if member is None:
                raise SetupError("the abu download has no abu binary in it")
            binary = tar.extractfile(member).read()
    except tarfile.TarError as e:
        raise SetupError(f"the abu download is broken ({e})") from None
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".abu.")     # two setups at once don't collide
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(binary)
        os.chmod(tmp, 0o755)
        os.replace(tmp, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    return target


def _usable_binary() -> str:
    """The abu to set a browser up with. One on PATH that's too old is the user's to update: a second copy next
    to it would fight it for the browser's host entry."""
    found = shutil.which("abu")
    if not found:
        return str(install_binary())
    version = version_of(found)
    if outdated(version):
        raise SetupError(f"{found} is abu {version}, and Auren needs {VERSION} or newer: update it "
                         "(on Arch: yay -S abu-bin), then run this again")
    return found


# --- what's set up ----------------------------------------------------------------------------------

def manifest_path(kind: browsers.Kind) -> Path:
    base = browsers.config_dir(kind) or (browsers.config_home() / kind.config_dirs[0])
    return base / "NativeMessagingHosts" / f"{HOST_NAME}.json"


def host_of(kind: browsers.Kind) -> Path | None:
    """The host program the browser's manifest names, if the manifest is there."""
    try:
        return Path(json.loads(manifest_path(kind).read_text())["path"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def registered(kind: browsers.Kind) -> bool:
    host = host_of(kind)
    return host is not None and os.access(host, os.X_OK)


def loaded_profiles(kind: browsers.Kind) -> list[str]:
    """Names of the profiles that have abu's extension on, as `abu doctor` sees them."""
    binary = cli()
    if binary is None:
        return []
    try:                    # it exits 1 while anything is left to do, so only its output counts
        report = json.loads(_run(binary, "doctor", "--json")[1])
        return [p["name"] for b in report["browsers"] if b["key"] == kind.key
                for p in b["profiles"] if p["extension"].startswith("loaded")]
    except (ValueError, KeyError, TypeError, AttributeError):
        return []


def connected(kind: browsers.Kind, profile: obu.Profile | None = None) -> abu_client.Host | None:
    return next((h for h in abu_client.connections()
                 if h.browser == kind.key and (profile is None or h.default_data_dir and h.profile_dir == profile.dir)),
                None)


def not_set_up(kind: browsers.Kind, profile: obu.Profile | None = None) -> str | None:
    """Why the browser tools can't work in this browser yet (None if they can)."""
    if not browsers.installed(kind):
        return f"{kind.name} isn't installed"
    if cli() is None:
        return "abu isn't installed"
    if connected(kind, profile):
        return None                     # connected proves it, whatever the files say
    if not registered(kind):
        return f"abu isn't registered with {kind.name}"
    loaded = loaded_profiles(kind)
    if profile is not None and profile.name not in loaded:
        return f"the abu extension isn't added (or is turned off) in {kind.name}'s {profile.label()} profile"
    if not loaded:
        return f"the abu extension isn't added in {kind.name}"
    return None


# --- setup ------------------------------------------------------------------------------------------

@dataclass
class SetupResult:
    kind: browsers.Kind
    binary: str
    opened_store: bool
    loaded: bool            # the extension is in a profile
    connected: abu_client.Host | None

    def summary(self) -> str:
        parts = [f"abu: {self.binary}", f"registered with {self.kind.name}"]
        if self.connected:
            parts.append(f"connected: {self.connected.browser_name}, profile {self.connected.profile_name}")
        elif self.loaded:
            parts.append(f"not connected yet: open a {self.kind.name} window (restart {self.kind.name} if it was open)")
        elif self.opened_store:
            parts.append(f"opened the extension's Web Store page in {self.kind.name} ({STORE_URL}): "
                         "the user clicks its Add button")
        else:
            parts.append(f"the user adds the extension in {self.kind.name}: {STORE_URL}")
        return "; ".join(parts)


def _use_abu() -> None:
    from .. import settings
    if not settings.save({"browser.use": "abu"}):
        raise SetupError(f"{settings.CONFIG_FILE} has a mistake in it, so the switch to abu couldn't be saved: "
                         "fix it and run this again")


def setup(kind: browsers.Kind, open_store: bool = True, wait: float = 0, on_wait=None,
          profile: obu.Profile | None = None, switching: bool = False) -> SetupResult:
    """Set up abu for one browser (in one profile, if given): the binary, its host registration, then the
    extension. browser.use is set to abu once the browser has it registered; when switching from Open Browser
    Use, only once the extension is connected, so the tools work on the old one until then."""
    if not browsers.installed(kind):
        raise SetupError(f"{kind.name} isn't installed")
    if browsers.flatpak(kind):
        raise SetupError(f"{kind.name} is a Flatpak here; abu needs a normally installed browser")
    binary = _usable_binary()
    args = ["setup", kind.key, "--no-open"]     # Auren opens the store page: abu's guide is for Load unpacked
    host = host_of(kind)
    if host is not None and (not host.exists()
                             or Path(os.path.realpath(host)).is_relative_to(os.path.realpath(_data_home()))):
        # A copy Auren put there before, or a program that is gone: remove that one entry so abu writes it again.
        # Not --force: abu would apply it to every data folder of this browser, entries that aren't ours too.
        manifest_path(kind).unlink(missing_ok=True)
    code, out, err = _run(binary, *args, timeout=60)
    if code != 0:
        raise SetupError(f"`abu {' '.join(args)}` failed: {(out + err).strip()}")
    if not registered(kind):                    # abu skips a Snap browser and still succeeds
        raise SetupError(f"abu didn't register itself with {kind.name}: {(out + err).strip()}")
    if not switching:
        _use_abu()
    conn = connected(kind, profile)
    names = [] if conn else loaded_profiles(kind)
    loaded = conn is not None or (profile.name in names if profile else bool(names))
    opened = False
    if not loaded and open_store:
        with contextlib.suppress(OSError):          # it didn't start: the user gets the link
            obu.open_in(kind, profile, STORE_URL)
            opened = True
    if conn is None and wait > 0:
        if on_wait:
            on_wait(opened)
        deadline = time.monotonic() + wait
        while (conn := connected(kind, profile)) is None and time.monotonic() < deadline:
            time.sleep(1)
    if switching and conn is not None:
        _use_abu()
    return SetupResult(kind, binary, opened, loaded or conn is not None, conn)
