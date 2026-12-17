"""auren doctor: what works on this machine, what doesn't, and how to fix it.

Checks run read-only and fast. Commands are looked up twice: in this shell's PATH and in the PATH
of the systemd user session the daemon runs in (tools installed by version managers such as mise
are often only in the first).
"""

from __future__ import annotations

import contextlib
import ipaddress
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from . import config
from .config import CONFIG_DIR, DATA_HOME, secret

OK, WARN, FAIL = "ok", "warn", "fail"
HYPRLAND_MIN = (0, 56)        # Hyprland's Lua dispatchers (hl.dsp.*), which the window tools use


@dataclass
class Check:
    group: str
    name: str
    status: str
    detail: str = ""
    fix: str = ""


def _run(cmd: list[str], timeout: float = 5, env: dict | None = None) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
        return p.returncode, (p.stdout or p.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def service_path() -> str | None:
    """PATH as the systemd user services see it."""
    code, out = _run(["systemctl", "--user", "show-environment"])
    if code:
        return None
    for line in out.splitlines():
        if line.startswith("PATH="):
            return line[5:]
    return None


def _command(group: str, cmd: str, why: str, svc_path: str | None, required: bool = True, fix: str = "") -> Check:
    here = shutil.which(cmd)
    bad = FAIL if required else WARN
    if not here:
        return Check(group, cmd, bad, f"not installed ({why})", fix or f"install {cmd}")
    if svc_path is not None and not shutil.which(cmd, path=svc_path):
        return Check(group, cmd, bad, f"found at {here}, but not in the PATH systemd services get",
                     "link it into ~/.local/bin, or run: systemctl --user import-environment PATH")
    return Check(group, cmd, OK, here)


def _version(text: str) -> tuple[int, ...]:
    parts = []
    for p in text.lstrip("v").split("."):
        digits = "".join(c for c in p if c.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts)


# Hyprland's modmask bits, in the order key names are written (Super+Ctrl+Alt+A)
MODS = ((64, "Super"), (1, "Shift"), (4, "Ctrl"), (8, "Alt"))
TALK_KEYS = {"talk": "Super+A", "talk-fresh": "Super+Shift+A"}           # what auren setup adds
SPARE_KEYS = {"talk": "Super+Alt+A", "talk-fresh": "Super+Ctrl+Alt+A"}    # its alternative, free on Omarchy 4.5
NO_TALK = "no binding named \"Auren: talk …\" (doctor finds Auren's keys by the names auren setup gives them)"
NO_TALK_FIX = "run auren setup again to add them, or add the lines it prints to ~/.config/hypr/bindings.lua"


def _key_name(b: dict) -> str:
    key = b.get("key") or f"code:{b.get('keycode', 0)}"
    return "+".join([name for bit, name in MODS if b.get("modmask", 0) & bit] + [key.upper() if len(key) == 1 else key])


def talk_keys(binds: list[dict]) -> list[Check]:
    """The keys that run auren-ctl talk and talk-fresh, found by the descriptions auren setup gives
    them ("Auren: talk ..."): Hyprland reports Lua binds as __lua, without their command. A key that
    also runs another binding warns: Hyprland runs both (Omarchy 4.5 put Select all on Super+A)."""
    g = "Install"
    ours = [b for b in binds if (b.get("description") or "").startswith("Auren: talk")]
    if not ours:
        return [Check(g, "talk key", WARN, NO_TALK, NO_TALK_FIX)]
    out = []
    for which in ("talk", "talk-fresh"):
        mine = [b for b in ours if ("fresh" in b["description"]) == (which == "talk-fresh") and not b.get("release")]
        if not mine:
            if which == "talk":
                out.append(Check(g, "talk key", WARN, NO_TALK, NO_TALK_FIX))
            continue
        b = mine[0]
        name = _key_name(b)
        same = [o for o in binds if o not in ours and _key_name(o) == name
                and o.get("submap", "") == b.get("submap", "") and bool(o.get("release")) == bool(b.get("release"))]
        label = "talk key" if which == "talk" else "fresh-conversation key"
        if same:
            others = ", ".join(f'"{o.get("description") or o.get("dispatcher", "?")}"' for o in same)
            hypr = name.upper().replace("+", " + ")
            fix = f'add hl.unbind("{hypr}") above Auren\'s binding in ~/.config/hypr/bindings.lua'
            if name != SPARE_KEYS[which]:
                fix += f", or move Auren to {SPARE_KEYS[which]}"
            out.append(Check(g, label, WARN, f"{name} also runs {others}: both happen on each press", fix))
        else:
            known = name in (TALK_KEYS[which], SPARE_KEYS[which])
            out.append(Check(g, label, OK, name if known else f"{name} (the docs say {TALK_KEYS[which]})"))
    return out


def checks() -> list[Check]:
    if sys.platform == "darwin":
        from .mac.doctor import checks as mac_checks
        return mac_checks()
    out: list[Check] = []
    svc = service_path()
    if svc is None:
        out.append(Check("Session", "systemd user session", WARN, "systemctl --user didn't answer"))

    # --- desktop ---------------------------------------------------------------------------------
    g = "Desktop"
    code, ver = _run(["omarchy", "version"])
    out.append(Check(g, "Omarchy", OK, ver) if code == 0 and ver else
               Check(g, "Omarchy", FAIL, "not found: Auren is made for Omarchy", "https://omarchy.org"))
    code, raw = _run(["hyprctl", "version", "-j"])
    try:
        hv = json.loads(raw).get("version", "") if code == 0 else ""
    except json.JSONDecodeError:
        hv = ""
    if not hv:
        out.append(Check(g, "Hyprland", FAIL, "hyprctl didn't answer", "run this inside your Hyprland session"))
    elif _version(hv) < HYPRLAND_MIN:
        out.append(Check(g, "Hyprland", FAIL, f"{hv}: Auren needs {'.'.join(map(str, HYPRLAND_MIN))} or newer",
                         "update Omarchy (omarchy update)"))
    else:
        out.append(Check(g, "Hyprland", OK, hv))
    for cmd, why in (("wtype", "typing"), ("wl-copy", "pasting typed text"), ("grim", "screenshots"), ("xdg-settings", "default browser"),
                     ("qs", "the mascot")):
        out.append(_command(g, cmd, why, svc))

    # --- audio and speech ------------------------------------------------------------------------------
    g = "Audio"
    for cmd, why in (("pw-record", "the microphone"), ("pw-cat", "the voice"), ("wpctl", "volume")):
        out.append(_command(g, cmd, why, svc))
    code, mic = _run(["wpctl", "inspect", "@DEFAULT_AUDIO_SOURCE@"])
    name = next((ln.split("=", 1)[1].strip().strip('"') for ln in mic.splitlines() if "node.description" in ln), "")
    out.append(Check(g, "microphone", OK, name or "default source") if code == 0 else
               Check(g, "microphone", FAIL, "no default microphone", "pick one in Omarchy's audio settings"))
    out += _shared(svc)
    out += phone_checks()

    # --- install ----------------------------------------------------------------------------------
    g = "Install"
    ctl = DATA_HOME / "bin/auren-ctl"
    out.append(Check(g, "auren-ctl", OK, str(ctl)) if os.access(ctl, os.X_OK) else
               Check(g, "auren-ctl", FAIL, f"{ctl} missing", "auren setup"))
    code, raw = _run(["hyprctl", "binds", "-j"])
    try:
        binds = json.loads(raw) if code == 0 else None
    except json.JSONDecodeError:
        binds = None
    if isinstance(binds, list):          # no Hyprland: the Desktop group already says so
        out += talk_keys(binds)
    out += units()
    return out


def units() -> list[Check]:
    """Auren's two services: installed (by install.sh in your config, or by the package in /usr), their
    program there, running. A package install with an install.sh unit left over runs the old program."""
    g = "Install"
    out = []
    own = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd/user"
    for unit in ("auren", "auren-mascot"):
        f = next((d / f"{unit}.service" for d in (own, config.PACKAGE_UNITS) if (d / f"{unit}.service").exists()), None)
        if f is None:
            out.append(Check(g, unit, FAIL, "service not installed", config.REINSTALL))
            continue
        exe = next((ln.split("=", 1)[1].split()[0] for ln in f.read_text().splitlines() if ln.startswith("ExecStart=")), "")
        state = _run(["systemctl", "--user", "is-active", unit])[1] or "unknown"
        if config.PACKAGED and f.parent == own:
            out.append(Check(g, unit, WARN, f"{f} (from install.sh) overrides the package's service",
                             "auren setup (it replaces the install.sh copy)"))
        elif exe and not os.access(exe, os.X_OK):
            out.append(Check(g, unit, FAIL, f"its program {exe} is missing", config.REINSTALL))
        else:
            out.append(Check(g, unit, OK if state == "active" else WARN, state,
                             "" if state == "active" else f"systemctl --user start {unit}"))
    return out


def _shared(svc: str | None, mac: bool = False) -> list[Check]:
    """The checks that are the same on Omarchy and macOS: the speech key, the voice, the brains, the
    optional integrations."""
    out: list[Check] = []
    g = "Audio"
    has_key = bool(secret("ASSEMBLYAI_API_KEY"))
    out.append(Check(g, "speech-to-text key", OK, "AssemblyAI") if has_key else
               Check(g, "speech-to-text key", FAIL, "no AssemblyAI key",
                     f"add ASSEMBLYAI_API_KEY=… to {CONFIG_DIR / 'secrets.env'}"))
    try:
        from .voice import VOICES, missing
        lost = missing()
        out.append(Check(g, "voice model", OK, f"Phonon 31m, {', '.join(VOICES)}") if not lost else
                   Check(g, "voice model", WARN, "not downloaded: replies will be text only", "auren voice-model")
                   if "model" in lost else
                   Check(g, "voice model", WARN, f"voices not downloaded yet: {', '.join(lost)}", "auren voice-model"))
    except ImportError as e:
        out.append(Check(g, "voice model", WARN, f"voice library missing ({e})", config.REINSTALL))

    # --- brain -------------------------------------------------------------------------------------
    g = "Brain"
    claude = _command(g, "claude", "Claude Code, the main brain", svc, required=False,
                      fix="install Claude Code and log in (claude)")
    codex = _command(g, "codex", "Codex, the backup brain", svc, required=False, fix="install Codex and log in (codex)")
    out += [claude, codex]
    if claude.status != OK and codex.status != OK:
        out.append(Check(g, "a brain", FAIL, "neither Claude Code nor Codex can run", "install one of them"))

    # --- optional integrations ------------------------------------------------------------------------
    from . import integrations
    from .hands import obu, web

    g = "Optional"
    fixes = {"herdr": "https://herdr.dev, or turn it off: auren config set integrations.herdr false",
             "browser": "auren browser setup, or turn it off: auren config set integrations.browser false",
             "screen": ("auren permissions, then turn Auren on under Privacy & Security → Accessibility" if mac
                        else "add a udev rule giving your user access to /dev/uinput (see README)")}
    for name, i in integrations.INTEGRATIONS.items():
        if name == "phone":
            continue                     # its own group (phone_checks)
        if mac and name == "screen":        # its Accessibility check runs here, in the terminal: the Permissions
            continue                        # section has the daemon's own
        st, why = integrations.state(name)
        if st == "off":
            out.append(Check(g, i.what, OK, "turned off"))
        elif name == "browser" and web.using_abu():
            out.append(_abu_check(g, svc))
        elif st == "missing":
            wanted = integrations.settings()[i.setting] is True
            left = ("its tools offer to set it up" if i.offer_unset and integrations._can_set_up(name)
                    else "agents start in a terminal window instead" if name == "herdr" else "its tools are left out")
            out.append(Check(g, i.what, FAIL if wanted else WARN, f"{why}: {left}", fixes[name]))
        elif name == "herdr":
            out.append(_herdr_check(g, i.what, mac))
        elif name == "browser":
            target = obu.choose()
            binary = obu.cli() or ""
            if binary != str(obu.own_binary()) and svc is not None and not shutil.which(Path(binary).name, path=svc):
                out.append(Check(g, i.what, WARN, f"{binary} isn't in the PATH Auren's services get",
                                 "auren browser setup (installs Auren's own copy)"))
            else:
                out.append(Check(g, i.what, OK, target.label() + (" (connected)" if target.conn else
                                 " (not connected: it opens when needed)")))
        else:
            out.append(Check(g, i.what, OK, "on"))
    agent = integrations.default_agent()
    out.append(Check(g, "default coding agent", OK if integrations.agent_installed(agent) else WARN, agent,
                     "" if integrations.agent_installed(agent) else f"install {agent}, or: auren config set agents.default <agent>"))
    from .profile.collect import project_folders
    folders = project_folders()
    out.append(Check(g, "project folders", OK if folders else WARN,
                     ", ".join(str(f).replace(str(Path.home()), "~") for f in folders) or "none found",
                     "" if folders else 'auren config set projects.folders "~/where/they/are"'))

    return out


def _abu_check(g: str, svc: str | None) -> Check:
    """The browser tools when browser.use is abu: Open Browser Use's checks and fixes don't apply."""
    from .hands import abu_client
    found = _command(g, "abu", "browser.use is abu", svc, required=False,
                     fix="install abu (https://github.com/kvm404/auren-browser-use), or: auren config set browser.use obu")
    if found.status != OK:
        return found
    what = "browser tools (abu)"
    hosts = abu_client.connections()
    if not hosts:
        return Check(g, what, WARN, "no browser is connected to abu right now",
                     "open your browser, or check abu's extension with: abu doctor")
    return Check(g, what, OK, ", ".join(f"{h.browser_name}, profile {h.profile_name}" for h in hosts) + " (connected)")


def _herdr_check(g: str, what: str, mac: bool) -> Check:
    """Where new agents go, and whether it runs (not running is fine: starting a job starts it)."""
    from .hands import herdr, herdr_app
    from .settings import current as settings
    use, want = herdr.backend(), str(settings()["herdr"])
    if want not in ("auto", use):
        return Check(g, what, WARN, f"herdr.use is {want}, but that isn't installed: new agents go to "
                                    f"{'the Herdr app' if use == 'app' else 'herdr'}", "auren config set herdr.use auto")
    if use == "app":
        running = herdr_app.running()
        return Check(g, what, OK if running else WARN, "the Herdr app" + ("" if running else ", not running"),
                     "" if running else "open the Herdr app")
    if _run(["herdr", "workspace", "list"])[0] != 0:
        return Check(g, what, WARN, "herdr, installed but not running",
                     "open it: run herdr in a terminal" if mac else "open it: omarchy-launch-terminal herdr")
    return Check(g, what, OK, "herdr")


def phone_checks() -> list[Check]:
    """The phone remote: off by config, its VPN paths (Tailscale, NetBird) and the same Wi-Fi/LAN, each address
    the server listens on, and the phones. One missing path is a warning, not a failure: another still works."""
    from . import phone
    from .settings import current as settings
    g = "Phone"
    mac = sys.platform == "darwin"
    conf = settings()
    if conf["phone.enabled"] is False:
        return [Check(g, "phone remote", OK, "turned off")]
    wanted = conf["phone.enabled"] is True
    lan = conf.get("phone.lan", True) is not False
    out = []
    addrs, missing = phone.addresses(lan)
    by_via = {via: ip for ip, via in addrs}
    states = {via: (by_via.get(via), missing.get(via, "")) for via in phone.VPNS}
    shown = [via for via, (ip, why) in states.items() if ip or (why and "isn't installed" not in why)]
    if not shown:                       # neither installed: one optional hint, as before
        states["tailscale"] = (None, states["tailscale"][1] or "Tailscale isn't installed")
        shown = ["tailscale"]
    for via in shown:
        ip, why = states[via]
        name = phone.VPN_NAMES[via]
        if ip:
            out.append(Check(g, name, OK, ip))
            continue
        if "isn't installed" in why:
            fix = ("install Tailscale (tailscale.com/download/mac, or the App Store) and turn it on" if mac else
                   "install Tailscale (omarchy install tailscale) and run: tailscale up") if via == "tailscale" else \
                  ("install NetBird and turn it on" if mac else "install NetBird and run: netbird up")
        else:
            fix = phone.tailscale_up() if via == "tailscale" else phone.netbird_up()
        detail = why or f"{name} is off"
        if "isn't installed" not in detail and not phone.known_vpn(via):
            detail += f" for now (phones learn the {name} address the next time they connect after it's on)"
        out.append(Check(g, name, WARN, detail, fix))
    lan_ips = [ip for ip, via in addrs if via == "lan"]
    if not lan:
        out.append(Check(g, "Wi-Fi/LAN", OK, "off (phone.lan = false): VPN only"))
    else:
        out.append(Check(g, "Wi-Fi/LAN", OK, ", ".join(lan_ips)) if lan_ips else Check(
            g, "Wi-Fi/LAN", WARN, f"{missing.get('lan', 'none')}: the phone works only over a VPN", ""))
    if not addrs:
        out.append(Check(g, "phone server", FAIL if wanted else WARN, "nowhere to listen: no VPN and no Wi-Fi/LAN",
                         "turn Tailscale or NetBird on, or join a Wi-Fi network"))
    st = phone.status()
    if mac:
        from .mac import service
        daemon_up = service.running("daemon") or st.get("pid")
        restart, start = "auren service restart", "auren service start"
    else:
        daemon_up = _run(["systemctl", "--user", "is-active", "auren"])[1] == "active" or st.get("pid")
        restart, start = "systemctl --user restart auren", "systemctl --user start auren"
    if st.get("on"):
        for a in st.get("addrs") or []:
            path = phone.VPN_NAMES.get(a.get("via"), "Wi-Fi/LAN")
            out.append(Check(g, f"listening on {a['ip']}", OK, f"port {st['port']}, HTTPS ({path})")
                       if a.get("ok") else Check(g, f"listening on {a['ip']}", WARN, a.get("why", ""), "set phone.port"))
        if st.get("fp"):
            out.append(Check(g, "certificate", OK, f"self-signed, pinned by the app (SHA-256 {st['fp'][:16]}…)"))
    elif st.get("idle") and not phone.devices():
        out.append(Check(g, "phone server", OK, "not listening until a phone is paired (pairing one starts it)"))
    elif addrs:
        out.append(Check(g, "phone server", WARN, st.get("why") or "the Auren daemon isn't running",
                         restart if daemon_up else start))
    if mac:
        from .mac.doctor import firewall_check as mac_firewall
        fw = mac_firewall(int(conf.get("phone.port") or 8735)) if addrs else None
    else:
        vpns = phone.vpn_links([{"ip": ip, "via": via} for ip, via in addrs if via in phone.VPN_NAMES])
        fw = firewall_check(int(conf.get("phone.port") or 8735), phone.lan_networks(lan_ips), vpns) \
            if addrs else None
    if fw:
        out.append(fw)
    paired = phone.devices()
    out.append(Check(g, "paired phones", OK if paired else WARN,
                     ", ".join(f"{d['name']} ({d['id']})" for d in paired) or "none: send_to_phone is left out",
                     "" if paired else "menu bar icon → Phone… → Pair a phone, or auren phone pair" if mac
                     else "auren phone pair"))
    return out


UFW_RULES = Path("/etc/ufw/user.rules")


def firewall_check(port: int, lan_nets: list[str], vpns: list[dict]) -> Check | None:
    """Omarchy turns ufw on, and ufw drops incoming connections, so a phone can't reach the server until the port
    is allowed. `lan_nets`: the subnets the server listens on (phone.lan_networks); `vpns`: the active VPN paths
    (phone.vpn_links). None when ufw isn't running."""
    try:
        gaps = ufw_gaps(port, lan_nets, vpns)
    except OSError as e:
        return Check("Phone", "firewall", WARN, f"ufw is on, but its rules couldn't be read ({e.strerror or e})",
                     "sudo ufw status")
    if gaps is None:
        return None
    if not gaps["blocked"]:
        return Check("Phone", "firewall", OK, f"ufw allows port {port}")
    unknown = gaps.get("unknown") or []
    known = [p for p in gaps["blocked"] if p not in unknown]
    if unknown and not known:
        return Check("Phone", "firewall", WARN, f"couldn't check the firewall for {' and '.join(unknown)}: its"
                     " local interface couldn't be verified", "check that `ip -4 addr` works and the VPN is up")
    fix = []
    if gaps["cmds"]:
        fix.append("auren phone allow, or: " + "; ".join("sudo " + shlex.join(c) for c in gaps["cmds"]))
    if gaps["denied"]:
        fix.append(f"a ufw deny rule comes first over {' and '.join(gaps['denied'])}: find it with"
                   " sudo ufw status numbered, and delete it")
    detail = f"ufw blocks port {port} over {' and '.join(known)}: the phone can't reach this PC that way"
    if unknown:
        detail += f" (couldn't check {' and '.join(unknown)})"
    return Check("Phone", "firewall", WARN, detail, "; ".join(fix))


TAILNET = ipaddress.ip_network("100.64.0.0/10")


def _ports(spec: str) -> list[tuple[int, int]]:
    """iptables' --dport(s): "8735", "8000,8735", "8700:8800" -> inclusive ranges."""
    out = []
    for part in spec.split(","):
        a, _, b = part.partition(":")
        with contextlib.suppress(ValueError):
            out.append((int(a), int(b or a)))
    return out


def _decides(source, path, allow: bool) -> bool:
    """Does a rule from `source` (None: anywhere) decide `path`: an allow for all of it, a deny for any of it?"""
    if source is None:
        return True
    if source.version != path.version:
        return False
    return path.subnet_of(source) if allow else path.overlaps(source)


def ufw_gaps(port: int, lan_nets: list[str], vpns: list[dict]) -> dict | None:
    """Where ufw keeps phones out of `port`: {"blocked": the paths ("Wi-Fi/LAN", "Tailscale", "NetBird"),
    "denied": those of them a deny rule blocks (an allow added after it wouldn't count), "cmds": the ufw
    commands that open just this port on the other blocked ones}. None when ufw isn't running; OSError when it
    is but its rules can't be read (they're world-readable, so this needs no root)."""
    try:
        rules = UFW_RULES.read_text()
    except FileNotFoundError:
        return None
    except OSError:
        if _run(["systemctl", "is-active", "ufw"])[1] != "active":
            return None
        raise
    if _run(["systemctl", "is-active", "ufw"])[1] != "active":
        return None
    # ufw takes the first rule that matches, so each path is decided by the first rule that lets in all of it
    # (an allow) or keeps out any of it (a deny). Each LAN subnet separately: a rule for another subnet, or for
    # part of this one, doesn't open it. Each VPN path separately, on its verified interface and source subnet:
    # Tailscale's own firewall rules (on unless tailscale up --netfilter-mode=off/nodivert) let everything on
    # tailscale0 in, before ufw sees it.
    from . import phone
    nets = {ipaddress.ip_network(n, strict=False): None for n in lan_nets}     # None: no rule decided it yet
    paths = []                                  # [via, interface, source network, decision | None]
    unknown = []                                # VPN paths whose interface couldn't be verified
    for v in vpns if isinstance(vpns, list) else []:
        via, iface, net = v.get("via"), v.get("iface"), v.get("net")
        if via not in phone.VPN_NAMES:
            continue
        if isinstance(net, str):
            try:
                net = ipaddress.ip_network(net, strict=False)
            except ValueError:
                net = None
        if not iface or not isinstance(net, (ipaddress.IPv4Network, ipaddress.IPv6Network)):
            label = phone.VPN_NAMES[via]
            if label not in unknown:
                unknown.append(label)
            continue
        decided = True if via == "tailscale" and _tailscale_lets_in() else None
        paths.append([via, iface, net, decided])
    # A rule scoped to a VPN interface never decides a LAN path, even while that VPN is offline or not
    # discovered: tailscale0 and NetBird's default wt0 stay excluded alongside any active VPN interfaces.
    vpn_ifaces = {p[1] for p in paths} | {"tailscale0", "wt0"}
    for line in rules.splitlines():
        target = re.search(r"-j (ACCEPT|DROP|REJECT)\b", line)
        if not line.startswith("-A ufw-user-input") or not target:
            continue
        allow = target[1] == "ACCEPT"
        dport = re.search(r"--dports? (\S+)", line)
        if dport and not any(a <= port <= b for a, b in _ports(dport[1])):
            continue
        proto = re.search(r"-p (\S+)", line)
        # An allow narrowed to one destination address or a source port isn't counted; a deny is, to be safe.
        if proto and proto[1] not in ("tcp", "all") or allow and re.search(r"-d \S|--sports? ", line):
            continue
        dev = re.search(r"-i (\S+)", line)
        src = re.search(r"-s (\S+)", line)
        try:
            net = ipaddress.ip_network(src[1], strict=False) if src else None
        except ValueError:
            continue
        for p in paths:
            if p[3] is None and (not dev or dev[1] == p[1]) and _decides(net, p[2], allow):
                p[3] = allow
        for n in nets:
            # An allow on another interface isn't counted (it might not be this one); a deny is, to be safe.
            if nets[n] is None and (not dev or not allow and dev[1] not in vpn_ifaces) and _decides(net, n, allow):
                nets[n] = allow
    cmds = [["ufw", "allow", "from", str(n), "to", "any", "port", str(port), "proto", "tcp", "comment", "auren phone"]
            for n, ok in nets.items() if ok is None]
    for _via, iface, net, ok in paths:
        if ok is None:
            cmds.append(["ufw", "allow", "in", "on", iface, "from", str(net), "to", "any", "port", str(port),
                         "proto", "tcp", "comment", "auren phone"])
    lifted = (("Wi-Fi/LAN", list(nets.values())), *((phone.VPN_NAMES[p[0]], [p[3]]) for p in paths))
    blocked = [label for label, oks in lifted if any(ok is not True for ok in oks)]
    out = {"blocked": blocked + [u for u in unknown if u not in blocked],
           "denied": [label for label, oks in lifted if False in oks], "cmds": cmds}
    if unknown:
        out["unknown"] = unknown
    return out


def _tailscale_lets_in() -> bool:
    """Does Tailscale's own firewall rule (ts-input: accept all on tailscale0) run ahead of ufw's?"""
    from . import phone
    cmd = [phone.tailscale_cli() or "tailscale", "debug", "prefs"]
    env = phone.tailscale_env()            # the Mac app's binary is the CLI only with TAILSCALE_BE_CLI=1
    code, out = _run(cmd, env=env) if env else _run(cmd)
    try:
        return code == 0 and json.loads(out).get("NetfilterMode") == 2      # 2: on (1: nodivert, 0: off)
    except (ValueError, AttributeError):
        return False


SYMBOL = {OK: "\033[32m✓\033[0m", WARN: "\033[33m!\033[0m", FAIL: "\033[31m✗\033[0m"}


def problems(results: list[Check]) -> list[Check]:
    """What's worth showing right after setup: failures, and warnings except the optional phone's (a machine
    without Tailscale always has one, and `auren doctor` still lists it)."""
    return [c for c in results if c.status == FAIL or c.status == WARN and c.group != "Phone"]


def main(problems_only: bool = False) -> int:
    results = checks()
    shown = problems(results) if problems_only else results
    group = None
    for c in shown:
        if c.group != group:
            group = c.group
            print(f"\033[1m{group}\033[0m")
        print(f"  {SYMBOL[c.status]} {c.name}" + (f": {c.detail}" if c.detail else ""))
        if c.fix and c.status != OK:
            print(f"      fix: {c.fix}")
    failed = sum(c.status == FAIL for c in results)
    if failed:
        print(f"\n{failed} problem(s)")
    elif not problems_only:                  # after setup, "ready" is setup's to say
        print("\nAuren can run here.")
    return 1 if failed else 0
