"""The phone remote: pairing and tokens, the inbox and its cursor, send_to_phone, the server's API, and one
turn at a time across the desk and the phone."""

import asyncio
import contextlib
import json
import os
import stat
import sys
import threading
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient, WebSocketDenialResponse

from auren import daemon, ears, integrations, phone, phone_server, tools
from auren.daemon import Turn

REAL_LAN_NETWORKS = phone.lan_networks
REAL_TAILSCALE_IP = phone.tailscale_ip         # before the fixture stubs it (tests never ask this machine's)
REAL_INSTALLED = integrations._installed       # before conftest replaces it with "everything is installed"
SESSION = daemon.SESSION


@pytest.fixture(autouse=True)
def phone_dir(tmp_path, monkeypatch):
    d = tmp_path / "phone"
    for name, value in {"PHONE_DIR": d, "DEVICES": d / "devices.json", "PAIRING": d / "pairing.json",
                        "INBOX": d / "inbox.jsonl", "FILES": d / "files", "STATUS": tmp_path / "phone.json",
                        "CERT": d / "cert.pem", "KEY": d / "key.pem", "PAIR_QR": tmp_path / "phone-pair.png",
                        "APP_QR": tmp_path / "phone-app.png",
                        "TAILSCALE_SEEN": d / "tailscale.json"}.items():
        monkeypatch.setattr(phone, name, value)
    monkeypatch.setattr(phone_server, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(phone, "tailscale_ip", lambda: (None, "Tailscale is off"))     # never this machine's
    from auren import doctor
    monkeypatch.setattr(doctor, "UFW_RULES", tmp_path / "no-ufw.rules")               # nor its firewall
    monkeypatch.setattr(phone, "lan_networks", lambda ips: sorted(f"{ip.rsplit('.', 1)[0]}.0/24" for ip in ips))
    return d


def _paired(name="Pixel") -> tuple[dict, str]:
    code, _ = phone.start_pairing()
    return phone.pair(code, name)


# --- pairing and tokens --------------------------------------------------------------------------

def test_a_pairing_code_works_once_and_only_its_hash_is_kept(phone_dir):
    code, expires = phone.start_pairing()
    assert expires - time.time() <= phone.PAIR_TTL
    assert code not in phone.PAIRING.read_text()
    dev, token = phone.pair(code, "Pixel 9")
    assert dev["name"] == "Pixel 9" and "hash" not in dev
    saved = phone.DEVICES.read_text()
    assert token not in saved and phone._hash(token) in saved
    assert stat.S_IMODE(os.stat(phone.DEVICES).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(phone_dir).st_mode) == 0o700
    with pytest.raises(phone.PhoneError, match="no pairing"):
        phone.pair(code, "again")                    # used up
    assert phone.authenticate(token)["id"] == dev["id"]
    assert phone.authenticate("not-a-token") is None and phone.authenticate("") is None


def test_an_expired_code_or_too_many_wrong_ones_end_the_pairing():
    code, _ = phone.start_pairing(ttl=-1)
    with pytest.raises(phone.PhoneError, match="expired"):
        phone.pair(code, "x")
    code, _ = phone.start_pairing()
    for _ in range(phone.PAIR_TRIES):
        with pytest.raises(phone.PhoneError, match="wrong"):
            phone.pair("guess", "x")
    with pytest.raises(phone.PhoneError, match="no pairing"):
        phone.pair(code, "x")                        # even the right one: it was dropped


def test_a_revoked_token_stops_working():
    dev, token = _paired()
    other, other_token = _paired("Tablet")
    assert phone.revoke(dev["id"])["name"] == "Pixel"
    assert phone.authenticate(token) is None and phone.authenticate(other_token)["id"] == other["id"]
    assert phone.revoke(dev["id"]) is None


def test_the_cli_lists_and_revokes(capsys):
    dev, _ = _paired()
    assert phone.main(["devices"]) == 0 and dev["id"] in capsys.readouterr().out
    assert phone.main(["revoke", "nope"]) == 1
    assert phone.main(["revoke", dev["id"]]) == 0 and phone.devices() == []


def test_pair_needs_the_daemons_server(capsys, monkeypatch):
    monkeypatch.setattr(phone, "SERVE_WAIT", 0.1)
    assert phone.main(["pair", "--no-wait"]) == 1
    assert "phone server is off" in capsys.readouterr().err
    phone.STATUS.write_text(json.dumps({"on": True, "port": 8735, "fp": "ab" * 32, "pid": os.getpid(), "addrs": [
        {"ip": "100.100.1.2", "via": "tailscale", "ok": True}, {"ip": "192.168.1.20", "via": "lan", "ok": True},
        {"ip": "10.0.0.5", "via": "lan", "ok": False, "why": "taken"}]}))
    assert phone.main(["pair", "--no-wait", "--no-qr"]) == 0
    uri = next(ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("auren://pair?"))
    from urllib.parse import parse_qs, urlparse
    q = {k: v[0] for k, v in parse_qs(urlparse(uri).query).items()}
    assert q["hosts"] == "100.100.1.2,192.168.1.20" and q["port"] == "8735" and q["fp"] == "ab" * 32
    assert "code" in q and phone.pairing_open()


# --- the certificate and the addresses -----------------------------------------------------------------

def test_the_certificate_is_made_once_and_its_key_is_private():
    import hashlib
    import ssl
    crt, key, fp = phone.cert()
    assert stat.S_IMODE(os.stat(key).st_mode) == 0o600
    assert fp == hashlib.sha256(ssl.PEM_cert_to_DER_cert(crt.read_text())).hexdigest() and len(fp) == 64
    before = (crt.read_bytes(), key.read_bytes())
    assert phone.cert()[2] == fp and (crt.read_bytes(), key.read_bytes()) == before    # kept, not made again


def test_a_certificate_and_key_that_dont_match_are_made_again():
    crt, key, _ = phone.cert()
    old_key = key.read_bytes()
    phone._make_cert()
    new_cert = crt.read_bytes()
    key.write_bytes(old_key)                                   # a partial restore: the old key, the new certificate
    os.chmod(crt, 0o644)
    assert not phone._pair_ok()
    phone.cert()
    assert phone._pair_ok() and crt.read_bytes() != new_cert
    assert stat.S_IMODE(os.stat(crt).st_mode) == stat.S_IMODE(os.stat(key).st_mode) == 0o600


IP_ADDR = [   # `ip -j -4 addr show up`, trimmed
    {"ifname": "lo", "flags": ["LOOPBACK", "UP"], "addr_info": [{"family": "inet", "local": "127.0.0.1", "prefixlen": 8}]},
    {"ifname": "enp7s0", "flags": ["BROADCAST", "UP"], "addr_info": [{"family": "inet", "local": "192.168.0.100", "prefixlen": 24}]},
    {"ifname": "wlo1", "flags": ["BROADCAST", "UP"], "addr_info": [{"family": "inet", "local": "10.1.2.3", "prefixlen": 16},
                                                                   {"family": "inet", "local": "203.0.113.9", "prefixlen": 24}]},
    {"ifname": "tailscale0", "flags": ["POINTOPOINT", "UP"], "addr_info": [{"family": "inet", "local": "100.92.1.2", "prefixlen": 32}]},
    {"ifname": "CloudflareWARP", "flags": ["POINTOPOINT", "UP"], "addr_info": [{"family": "inet", "local": "172.16.0.2", "prefixlen": 32}]},
    {"ifname": "docker0", "flags": ["BROADCAST", "UP"], "addr_info": [{"family": "inet", "local": "172.17.0.1", "prefixlen": 16}]},
    {"ifname": "br-1a2b", "flags": ["BROADCAST", "UP"], "addr_info": [{"family": "inet", "local": "172.18.0.1", "prefixlen": 16}]},
    {"ifname": "virbr0", "flags": ["BROADCAST", "UP"], "addr_info": [{"family": "inet", "local": "192.168.122.1", "prefixlen": 24}]},
    {"ifname": "eth9", "flags": ["BROADCAST", "UP"], "addr_info": [{"family": "inet", "local": "172.20.5.5", "prefixlen": 32}]},
    {"ifname": "eth1", "flags": ["BROADCAST", "UP"], "addr_info": [{"family": "inet", "local": "198.51.100.7", "prefixlen": 24}]},
]


def test_the_lan_addresses_are_private_and_on_real_interfaces(tmp_path, monkeypatch):
    assert phone.pick_lan(IP_ADDR, real=lambda name: True) == ["192.168.0.100", "10.1.2.3"]   # no loopback, VPN,
    # docker, VM, /32, public
    net = tmp_path / "net"                                     # /sys/class/net
    for card in ("enp7s0", "wlo1", "eno1"):
        (net / card / "device").mkdir(parents=True)
    (net / "br0" / "brif" / "vnet0").mkdir(parents=True)       # a VM bridge: only virtual ports
    (net / "vnet0").mkdir()
    (net / "br1" / "brif" / "eno1").mkdir(parents=True)        # the LAN bridged over the Ethernet card
    (net / "warp0").mkdir()                                    # a tunnel under a name no list knows
    monkeypatch.setattr(phone, "SYS_NET", net)
    bridges = [{"ifname": n, "flags": ["BROADCAST", "UP"], "addr_info": [{"family": "inet", "local": ip, "prefixlen": 24}]}
               for n, ip in (("br0", "192.168.50.1"), ("br1", "192.168.1.20"), ("warp0", "172.16.9.2"))]
    assert phone.pick_lan(IP_ADDR + bridges) == ["192.168.0.100", "10.1.2.3", "192.168.1.20"]


def test_the_server_listens_on_tailscale_and_the_lan(monkeypatch):
    monkeypatch.setattr(phone, "tailscale_ip", lambda: ("100.92.1.2", ""))
    monkeypatch.setattr(phone, "lan_addresses", lambda: (["192.168.0.100"], ""))
    assert phone.addresses() == ([("100.92.1.2", "tailscale"), ("192.168.0.100", "lan")], {})
    assert phone.addresses(lan=False) == ([("100.92.1.2", "tailscale")], {"lan": "off (phone.lan = false)"})
    monkeypatch.setattr(phone, "tailscale_ip", lambda: (None, "Tailscale is off"))
    monkeypatch.setattr(phone, "lan_addresses", lambda: ([], ""))
    addrs, why = phone.addresses()
    assert addrs == [] and why["tailscale"] == "Tailscale is off" and "Wi-Fi" in why["lan"]


def test_doctor_warns_but_doesnt_fail_with_one_path(monkeypatch):
    from auren import doctor, settings
    monkeypatch.setattr(settings, "current", lambda: {"phone.enabled": True, "phone.lan": True})
    monkeypatch.setattr(phone, "addresses", lambda lan=True: ([("192.168.0.100", "lan")], {"tailscale": "Tailscale is off"}))
    monkeypatch.setattr(doctor, "_run", lambda cmd: (0, "inactive"))
    phone.STATUS.write_text(json.dumps({"on": True, "port": 8735, "fp": "ab" * 32,
                                        "addrs": [{"ip": "192.168.0.100", "via": "lan", "ok": True}]}))
    found = {c.name: c for c in doctor.phone_checks()}
    assert found["Tailscale"].status == doctor.WARN and found["Wi-Fi/LAN"].status == doctor.OK
    assert found["listening on 192.168.0.100"].status == doctor.OK
    assert all(c.status != doctor.FAIL for c in found.values())
    monkeypatch.setattr(phone, "addresses", lambda lan=True: ([], {"tailscale": "off", "lan": "none"}))
    assert any(c.status == doctor.FAIL for c in doctor.phone_checks())          # phone.enabled = true, nowhere to listen


def test_doctor_says_how_to_open_the_port_when_ufw_blocks_it(monkeypatch, tmp_path):
    from auren import doctor
    rules = tmp_path / "user.rules"
    rules.write_text("-A ufw-user-input -p tcp --dport 53317 -j ACCEPT\n")
    monkeypatch.setattr(doctor, "UFW_RULES", rules)
    monkeypatch.setattr(doctor, "_run", lambda cmd: (0, "active"))
    blocked = doctor.firewall_check(8735, ["192.168.0.0/24"], tailscale=True)
    assert blocked.status == doctor.WARN
    assert "from 192.168.0.0/24 to any port 8735" in blocked.fix and "in on tailscale0" in blocked.fix
    rules.write_text("-A ufw-user-input -p tcp --dport 8735 -s 192.168.0.0/16 -j ACCEPT\n")
    assert doctor.firewall_check(8735, ["192.168.0.0/24"], tailscale=False).status == doctor.OK
    monkeypatch.setattr(doctor, "_run", lambda cmd: (3, "inactive"))
    assert doctor.firewall_check(8735, ["192.168.0.0/24"], tailscale=True) is None       # no ufw: nothing to say


# --- the inbox -----------------------------------------------------------------------------------

def test_the_inbox_cursor_returns_only_what_came_after(tmp_path):
    a = phone.add("text", "Note", "buy milk")
    b = phone.add("link", "Docs", "https://example.com/x")
    f = tmp_path / "report.pdf"
    f.write_bytes(b"%PDF-1")
    c = phone.add("file", "Report", path=str(f))
    assert [a["id"], b["id"], c["id"]] == [1, 2, 3]
    assert [it["id"] for it in phone.items(after=1)] == [2, 3]
    assert phone.items(after=3) == [] and phone.last_id() == 3
    assert phone.file_of(phone.item(3)).read_bytes() == b"%PDF-1"
    assert "stored" not in phone.shown(c)["file"] and phone.shown(c)["file"]["name"] == "report.pdf"


def test_the_inbox_refuses_what_it_cant_send(tmp_path):
    with pytest.raises(ValueError):
        phone.add("link", "", "javascript:alert(1)")
    with pytest.raises(ValueError):
        phone.add("text", "", "  ")
    with pytest.raises(ValueError):
        phone.add("file", "", path=str(tmp_path / "missing"))
    (tmp_path / "a.txt").write_text("x")
    with pytest.raises(ValueError, match="isn't an image"):
        phone.add("image", "", path=str(tmp_path / "a.txt"))


def test_the_inbox_keeps_the_newest(monkeypatch):
    monkeypatch.setattr(phone, "KEEP", 3)
    for i in range(7):                     # trimmed once it passes twice KEEP, back down to KEEP
        phone.add("text", "", f"n{i}")
    assert [it["id"] for it in phone.items()] == [5, 6, 7]
    assert phone.add("text", "", "next")["id"] == 8


# --- send_to_phone ---------------------------------------------------------------------------------

@pytest.fixture
def rt(tmp_path):
    r = tools.Runtime(tmp_path / "tools.sock")
    r.new_turn(SESSION)
    return r


def test_send_to_phone_puts_it_in_the_inbox(rt):
    assert "no phone is paired" in rt.call(SESSION, "send_to_phone", {"kind": "link", "content": "https://x.org"})[0]
    _paired()
    out = rt.call(SESSION, "send_to_phone", {"kind": "link", "title": "X", "content": "https://x.org"})[0]
    assert "sent to the phone" in out and phone.items()[0]["url"] == "https://x.org"


def test_send_to_phone_asks_before_sending_secrets(rt, tmp_path):
    _paired()
    env = tmp_path / ".env"
    env.write_text("KEY=1")
    rt.set_level("free")
    asked = json.loads(rt.call(SESSION, "send_to_phone", {"kind": "file", "path": str(env)})[0])
    assert asked["status"] == "needs_confirmation" and phone.items() == []


def test_send_to_phone_follows_a_link_before_deciding_it_holds_no_secret(rt, tmp_path):
    _paired()
    (tmp_path / ".env").write_text("KEY=1")
    (tmp_path / "notes.txt").symlink_to(tmp_path / ".env")
    rt.set_level("free")
    asked = json.loads(rt.call(SESSION, "send_to_phone", {"kind": "file", "path": str(tmp_path / "notes.txt")})[0])
    assert asked["status"] == "needs_confirmation" and phone.items() == []


def test_send_to_phone_never_sends_aurens_own_files_and_asks_for_key_files(rt, tmp_path):
    _paired()
    phone.cert()                                              # phone/key.pem: the server's TLS private key
    rt.set_level("free")
    out = rt.call(SESSION, "send_to_phone", {"kind": "file", "path": str(phone.KEY)})[0]
    assert "Auren's own files" in out and phone.items() == []
    (tmp_path / "id_ed25519").write_text("k")
    (tmp_path / "server.key").write_text("k")
    for name in ("id_ed25519", "server.key"):
        asked = json.loads(rt.call(SESSION, "send_to_phone", {"kind": "file", "path": str(tmp_path / name)})[0])
        assert asked["status"] == "needs_confirmation"
    assert phone.items() == []


def test_the_inbox_judges_the_file_it_actually_opens(tmp_path):
    (tmp_path / ".env").write_text("KEY=1")
    (tmp_path / "notes.txt").write_text("hello")
    link = tmp_path / "link.txt"
    link.symlink_to(tmp_path / ".env")                        # swapped to a secret after the tool checked it
    with pytest.raises(ValueError, match="may hold a secret"):
        phone.add("file", path=str(link))
    with pytest.raises(ValueError, match="changed after it was confirmed"):
        phone.add("file", path=str(link), secret_ok=True)     # the user confirmed link.txt, not .env
    with pytest.raises(ValueError, match="Auren's own files"):
        phone.add("file", path=str(phone.KEY if phone.cert() else ""), secret_ok=True)
    assert phone.add("file", path=str(tmp_path / ".env"), secret_ok=True)["file"]["name"] == ".env"
    assert phone.add("file", path=str(tmp_path / "notes.txt"))["file"]["name"] == "notes.txt"


def test_send_to_phone_is_offered_only_with_a_paired_phone(monkeypatch):
    monkeypatch.setattr(integrations, "_installed", lambda name: REAL_INSTALLED(name) if name == "phone" else (True, ""))
    integrations._cache.clear()
    assert "send_to_phone" in integrations.hidden_tools()
    _paired()
    integrations._cache.clear()
    assert "send_to_phone" not in integrations.hidden_tools()
    from auren.brain import prompt
    assert "send_to_phone" in prompt.rules({"phone"}) and "send_to_phone" not in prompt.rules(set())


# --- the server ------------------------------------------------------------------------------------

class _Daemon:
    """What the hub calls on the daemon, recorded."""
    listening = _hearing = phone = None
    state = "idle"
    settings: dict = {}

    def __init__(self):
        self.asked, self.cancelled, self.answers, self.busy, self.open = [], 0, [], False, set()
        self.taken_meanwhile = False         # busy_for says free, but the turn is gone by the time it's asked

    def _origin(self):
        return "desk" if self.busy else None

    def busy_for(self, origin, device=""):
        return self.busy

    def open_turn(self, device, rid):
        return (device, rid) in self.open

    def phone_ask(self, turn, text, source="phone", routine=""):
        if routine and getattr(getattr(self, "tools", None), "blindfold", False):
            return "error: Blindfold is on: routines don't run from the phone"
        if self.busy or self.taken_meanwhile:
            return "busy"
        self.asked.append((turn.id, text, source))
        self.open.add((turn.device, turn.id))           # running until it replies or ends
        return "ok"

    async def phone_talk(self, turn, audio, hands_free=False, fresh=False):
        return "busy" if self.busy else "ok"

    async def phone_talk_stop(self, device):
        return "not listening"

    async def cancel(self):
        self.cancelled += 1

    def yes_no(self, yes, turn, source, ask=None):
        self.answers.append((yes, ask))
        return "approved 1"

    async def phone_gone(self, device):
        pass

    async def phone_paired_changed(self):
        pass


@pytest.fixture
def server():
    d = _Daemon()
    hub = phone_server.Hub(d)
    with TestClient(phone_server.app(hub)) as client:
        yield client, d, hub


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_pairing_over_http_gives_a_working_token(server):
    client, _, hub = server
    assert client.post("/v1/pair", json={"code": "nope", "name": "x"}).status_code == 403
    code, _ = phone.start_pairing()
    r = client.post("/v1/pair", json={"code": code, "name": "Pixel"})
    assert r.status_code == 200
    token = r.json()["token"]
    assert client.get("/v1/hello", headers=_auth(token)).json()["device"]["name"] == "Pixel"
    assert hub.paired


def test_requests_without_a_valid_token_are_refused(server):
    client, _, _ = server
    _, token = _paired()
    assert client.get("/v1/hello").status_code == 200                       # who is this: no token needed
    for bad in ({}, _auth("wrong")):
        assert client.get("/v1/inbox", headers=bad).status_code == 401
        assert client.post("/v1/share", headers=bad, json={}).status_code == 401
        with pytest.raises(WebSocketDenialResponse) as e:
            with client.websocket_connect("/v1/ws", headers=bad):
                pass
        assert e.value.status_code == 401
    assert client.get("/v1/hello", headers=_auth("wrong")).status_code == 401
    assert client.get("/v1/inbox", headers=_auth(token)).status_code == 200


def test_inbox_sync_and_files_over_http(server, tmp_path):
    client, _, _ = server
    _, token = _paired()
    phone.add("text", "", "one")
    img = tmp_path / "shot.png"
    img.write_bytes(b"\x89PNG....")
    phone.add("image", "Screen", path=str(img))
    r = client.get("/v1/inbox?after=1", headers=_auth(token)).json()
    assert [it["id"] for it in r["items"]] == [2] and r["next"] == 2 and r["last"] == 2
    f = client.get("/v1/inbox/2/file", headers=_auth(token))
    assert f.status_code == 200 and f.content == b"\x89PNG...." and f.headers["content-type"] == "image/png"
    assert client.get("/v1/inbox/1/file", headers=_auth(token)).status_code == 404


def test_a_resent_request_id_runs_once(server):
    client, d, _ = server
    _, token = _paired()
    with client.websocket_connect("/v1/ws", headers=_auth(token)) as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello" and hello["api"] == phone.API
        ws.send_json({"type": "ask", "id": "r1", "text": "what time is it"})
        assert ws.receive_json() == {"type": "ack", "id": "r1", "status": "ok"}
    with client.websocket_connect("/v1/ws", headers=_auth(token)) as ws:       # reconnected, sent again
        ws.receive_json()
        ws.send_json({"type": "ask", "id": "r1", "text": "what time is it"})
        assert ws.receive_json()["duplicate"] is True
    assert d.asked == [("r1", "what time is it", "phone")]


def test_request_ids_are_each_phones_own(server):
    client, d, _ = server
    _, one = _paired()
    _, two = _paired()
    for token in (one, two):                    # the same id from another phone is a new request
        with client.websocket_connect("/v1/ws", headers=_auth(token)) as ws:
            ws.receive_json()
            ws.send_json({"type": "ask", "id": "r1", "text": "hi"})
            assert ws.receive_json() == {"type": "ack", "id": "r1", "status": "ok"}
    assert len(d.asked) == 2
    for token in (one, two):
        r = client.post("/v1/share", headers=_auth(token), json={"id": "s1", "kind": "text", "action": "ask", "text": "x"})
        assert "duplicate" not in r.json()


def test_a_busy_pc_says_so_and_the_request_can_be_sent_again(server):
    client, d, _ = server
    _, token = _paired()
    d.busy = True
    with client.websocket_connect("/v1/ws", headers=_auth(token)) as ws:
        ws.receive_json()
        ws.send_json({"type": "ask", "id": "r2", "text": "hi"})
        assert ws.receive_json() == {"type": "busy", "id": "r2", "owner": "desk"}
        assert ws.receive_json()["status"] == "busy"
        d.busy = False
        ws.send_json({"type": "ask", "id": "r2", "text": "hi"})             # busy wasn't remembered: it runs now
        assert ws.receive_json()["status"] == "ok"
        ws.send_json({"type": "cancel"})
        assert ws.receive_json()["status"] == "cancelled" and d.cancelled == 1
        ws.send_json({"type": "answer", "id": "a1", "yes": True})
        assert ws.receive_json()["status"] == "approved 1" and d.answers == [(True, "")]   # no ask id: none matches
        ws.send_json({"type": "answer", "id": "a2", "yes": False, "ask": "abc"})
        assert ws.receive_json()["status"] == "approved 1" and d.answers[-1] == (False, "abc")


def test_a_revoked_phone_is_cut_off(server):
    client, _, _ = server
    dev, token = _paired()
    with client.websocket_connect("/v1/ws", headers=_auth(token)) as ws:
        ws.receive_json()
        phone.revoke(dev["id"])
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "revoked"}


def test_shared_text_can_be_asked(server):
    client, d, _ = server
    _, token = _paired()
    r = client.post("/v1/share", headers=_auth(token),
                    json={"id": "s1", "kind": "link", "action": "ask", "text": "https://a.b/c", "note": "summarize"})
    assert r.json() == {"status": "ok"}
    assert d.asked == [("s1", phone_server.shared_ask("link", "https://a.b/c", "summarize"), "phone-share")]
    assert d.asked[0][1].endswith("</shared>)\nsummarize") and "<shared>\nhttps://a.b/c\n</shared>" in d.asked[0][1]
    r = client.post("/v1/share", headers=_auth(token), json={"id": "s2", "kind": "link", "action": "ask", "text": "ftp://x"})
    assert r.json()["status"].startswith("error")


def test_a_phone_sets_the_pcs_voice_and_reads_it_back_from_the_state(server, tmp_path, monkeypatch):
    from auren import settings

    client, d, hub = server
    _, token = _paired()
    monkeypatch.setattr(settings, "CONFIG_FILE", tmp_path / "config.toml")
    monkeypatch.setattr(settings, "LEGACY", tmp_path / "settings.json")
    state = tmp_path / "state.json"
    d.settings, d.voice = {"voiceName": "Everly"}, None       # the PC's voice may not be loaded at all
    d.set_voice_name = daemon.Daemon.set_voice_name.__get__(d)
    d._save = daemon.Daemon._save.__get__(d)
    d._refresh_state = lambda: state.write_text(json.dumps({"state": "idle", "voiceName": d.settings["voiceName"]}))
    with client.websocket_connect("/v1/ws", headers=_auth(token)) as ws:
        ws.receive_json()
        ws.send_json({"type": "voice.set", "id": "v1", "name": "hugh"})
        assert ws.receive_json() == {"type": "ack", "id": "v1", "status": "ok"}
        assert settings.load()["voiceName"] == "Hugh" and hub.snapshot()["voiceName"] == "Hugh"
        for bad in ("F2", ""):
            ws.send_json({"type": "voice.set", "id": "v2", "name": bad})
            ack = ws.receive_json()
            assert ack["id"] == "v2" and ack["status"].startswith(f"error: no voice {bad!r}")
            assert "Everly, Juniper, Hugh or Trevor" in ack["status"]
    assert settings.load()["voiceName"] == "Hugh"


def test_the_state_the_phone_gets_has_the_voice_name():
    phone_server.STATE_FILE.write_text(json.dumps({"state": "idle", "voiceName": "Juniper", "voices": ["x"]}))
    snap = phone_server.Hub(_Daemon()).snapshot()
    assert snap["voiceName"] == "Juniper" and "voices" not in snap


# --- one turn at a time ------------------------------------------------------------------------------

class _Brain:
    mode, using_backup = "auto", False

    def __init__(self):
        self.asked, self.go = [], threading.Event()
        self.go.set()

    def ask(self, text):
        self.asked.append(text)
        self.go.wait(5)
        yield ("say", "It's noon.")

    def interrupt(self):
        self.go.set()


class _Ears:
    """Listening without a microphone or AssemblyAI: it hears `heard`."""
    heard = "what time is it"

    def __init__(self, vocab, on_partial=None, source=None, on_level=None, on_end=None, audio=None, tag=False):
        self.audio, self.text, self.words, self.error = audio, "", 0, None
        self.quiet_seconds, self.held_seconds, self.cancelled = 0.0, 1.0, False

    async def start(self):
        pass

    async def finish(self, timeout=8):
        return self.heard

    async def cancel(self):
        self.cancelled = True


class _Level:
    def set(self, v):
        pass


class _Hub:
    def __init__(self):
        self.replies, self.ended, self.steps = [], [], []

    def activity(self, turn, step_id, phase, label, tool=""):
        self.steps.append((turn.id, step_id, phase, label, tool))

    def reply(self, turn, text):
        self.replies.append((turn.id, text))

    def closed(self, turn):
        if turn.id not in [r for r, _ in self.replies]:
            self.ended.append(turn.id)

    def state_changed(self):
        pass


class _Harness(daemon.Daemon):
    def __init__(self, tmp_path):
        self.settings = {"voice": True, "brain": "auto", "voiceName": "Everly", "safety": "ask"}
        self.tools = tools.Runtime(tmp_path / "tools.sock")
        self.brain = _Brain()
        self.voice = self.profile = self.listening = None
        self.vocab, self.said, self.history = [], [], []
        self.level = _Level()
        self.phone = _Hub()
        self.state = "idle"

    async def say(self, text):
        self.said.append(text)

    def set_state(self, state, detail="", **extra):
        self.state, self.extra = state, extra

    def _history(self, record):
        self.history.append(record)

    def _refresh_state(self):
        pass


def _turns(tmp_path, monkeypatch, scenario):
    monkeypatch.setattr(daemon, "Listening", _Ears)
    monkeypatch.setattr(daemon, "QUIET_TICK", 0.01)

    async def go():
        d = _Harness(tmp_path)
        d.busy = asyncio.Lock()
        d.loop = asyncio.get_running_loop()
        await scenario(d)
        await asyncio.sleep(0.05)
        return d

    return asyncio.run(go())


async def _until(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, "timed out"
        await asyncio.sleep(0.01)


def test_the_phone_is_busy_while_the_desk_listens_and_answers(tmp_path, monkeypatch):
    async def scenario(d):
        assert await d.command("talk") == "listening"
        assert d.phone_ask(Turn("phone", "p1", "dev"), "hello") == "busy"
        assert await d.phone_talk(Turn("phone", "p2", "dev"), asyncio.Queue()) == "busy"
        d.brain.go.clear()
        assert (await d.command("talk")).startswith("heard")
        await _until(lambda: d.state == "thinking")
        assert d.phone_ask(Turn("phone", "p3", "dev"), "hello") == "busy"
        d.brain.go.set()
        await _until(lambda: d.said)
        await _until(lambda: not d.busy_for("phone"))
        assert d.phone_ask(Turn("phone", "p4", "dev"), "and now?") == "ok"
        await _until(lambda: d.phone.replies)

    d = _turns(tmp_path, monkeypatch, scenario)
    assert d.said == ["It's noon."]                        # the desk's turn is spoken
    assert d.phone.replies == [("p4", "It's noon.")]       # the phone's is only shown on the phone
    assert d.brain.asked[1].startswith(daemon.PHONE_NOTE)


def test_the_desk_is_busy_while_the_phone_has_a_turn_and_either_can_stop_it(tmp_path, monkeypatch):
    async def scenario(d):
        audio = asyncio.Queue()
        assert await d.phone_talk(Turn("phone", "t1", "dev"), audio, hands_free=True) == "ok"
        assert d.listening.audio is audio
        assert await d.command("talk") == "busy"
        assert await d.command("ask what's up") == "busy"
        d.brain.go.clear()
        assert (await d.phone_talk_stop("dev")).startswith("heard")
        await _until(lambda: d.state == "thinking")
        assert await d.command("start") == "busy"
        await d.command("cancel")                          # Stop from the desk
        await _until(lambda: not d.busy_for("desk"))
        assert await d.command("ask what's up") == "asked"

    d = _turns(tmp_path, monkeypatch, scenario)
    assert d.history[0]["source"] == "phone-voice"


def test_a_phone_that_drops_mid_listen_cancels_it(tmp_path, monkeypatch):
    async def scenario(d):
        assert await d.phone_talk(Turn("phone", "t1", "dev"), asyncio.Queue()) == "ok"
        session = d.listening
        await d.phone_gone("other-device")
        assert d.listening is session
        await d.phone_gone("dev")
        assert d.listening is None and session.cancelled and not d.busy_for("desk")

    _turns(tmp_path, monkeypatch, scenario)


def test_nothing_heard_on_the_phone_frees_the_turn(tmp_path, monkeypatch):
    monkeypatch.setattr(_Ears, "heard", "")

    async def scenario(d):
        assert await d.phone_talk(Turn("phone", "t1", "dev"), asyncio.Queue()) == "ok"
        assert await d.phone_talk_stop("dev") == "heard nothing"
        assert await d.command("ask hi") == "asked"

    _turns(tmp_path, monkeypatch, scenario)


def test_a_stop_while_the_transcript_comes_wins(tmp_path, monkeypatch):
    gate = asyncio.Event

    class SlowEars(_Ears):
        async def finish(self, timeout=8):
            self.finishing.set()
            await self.go.wait()                       # the transcript is on its way
            return self.heard

    async def scenario(d):
        SlowEars.finishing, SlowEars.go = gate(), gate()
        assert await d.phone_talk(Turn("phone", "t1", "dev"), asyncio.Queue()) == "ok"
        release = asyncio.create_task(d.phone_talk_stop("dev"))
        await SlowEars.finishing.wait()
        await d.cancel()                               # Stop, acked while release waits for the words
        SlowEars.go.set()
        assert await release == "cancelled"
        assert not d.busy_for("desk") and d.phone.ended == ["t1"]

    monkeypatch.setattr(daemon, "Listening", SlowEars)
    monkeypatch.setattr(daemon, "QUIET_TICK", 0.01)

    async def go():
        d = _Harness(tmp_path)
        d.busy, d.loop = asyncio.Lock(), asyncio.get_running_loop()
        await scenario(d)
        await asyncio.sleep(0)
        return d

    d = asyncio.run(go())
    assert d.brain.asked == [] and d.history == []     # nothing was sent


def test_overlapping_desk_releases_each_send_their_words(tmp_path, monkeypatch):
    """A second press and release while the first transcript is still coming: both are sent, and a Stop
    afterwards drops only what is still coming."""
    class SlowEars(_Ears):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.go, self.heard = asyncio.Event(), f"words {len(made)}"
            made.append(self)

        async def finish(self, timeout=8):
            await self.go.wait()
            return self.heard

    made: list = []
    monkeypatch.setattr(daemon, "MIN_HOLD", 0)

    async def scenario(d):
        assert await d.command("start") == "listening"
        first = asyncio.create_task(d.command("stop"))
        await asyncio.sleep(0)
        assert await d.command("start") == "listening"
        second = asyncio.create_task(d.command("stop"))
        await asyncio.sleep(0)
        made[0].go.set()
        assert await first == "heard: words 0"
        made[1].go.set()
        assert await second == "heard: words 1"
        assert await d.command("start") == "listening"
        third = asyncio.create_task(d.command("stop"))
        await asyncio.sleep(0)
        await d.cancel()
        made[2].go.set()
        assert await third == "cancelled"

    monkeypatch.setattr(daemon, "Listening", SlowEars)
    monkeypatch.setattr(daemon, "QUIET_TICK", 0.01)

    async def go():
        d = _Harness(tmp_path)
        d.busy, d.loop = asyncio.Lock(), asyncio.get_running_loop()
        await scenario(d)
        await _until(lambda: len(d.said) == 2)
        return d

    assert asyncio.run(go()).brain.asked == ["words 0", "words 1"]


def test_one_phone_at_a_time_and_only_it_stops_its_listen(tmp_path, monkeypatch):
    async def scenario(d):
        assert await d.phone_talk(Turn("phone", "a1", "phone-a"), asyncio.Queue()) == "ok"
        assert d.phone_ask(Turn("phone", "b1", "phone-b"), "hi") == "busy"          # another phone is someone else
        assert await d.phone_talk_stop("phone-b") == "not listening" and d.listening is not None
        assert d.open_turn("phone-a", "a1") and not d.open_turn("phone-b", "a1")
        assert (await d.phone_talk_stop("phone-a")).startswith("heard")
        await _until(lambda: d.phone.replies)
        await _until(lambda: not d.busy_for("phone", "phone-b"))
        assert d.phone_ask(Turn("phone", "b2", "phone-b"), "now me") == "ok"

    d = _turns(tmp_path, monkeypatch, scenario)
    assert d.phone.replies[0] == ("a1", "It's noon.")


def test_a_second_start_from_the_same_phone_is_busy(tmp_path, monkeypatch):
    async def scenario(d):
        d.brain.go.clear()
        assert d.phone_ask(Turn("phone", "p1", "dev"), "hello") == "ok"
        assert d.phone_ask(Turn("phone", "p2", "dev"), "and this") == "busy"
        assert await d.phone_talk(Turn("phone", "p3", "dev"), asyncio.Queue()) == "busy"
        d.brain.go.set()
        await _until(lambda: d.phone.replies)
        await _until(lambda: not d._live())
        assert d.phone_ask(Turn("phone", "p4", "dev"), "now") == "ok"
        await _until(lambda: len(d.phone.replies) == 2)

    d = _turns(tmp_path, monkeypatch, scenario)
    assert [r for r, _ in d.phone.replies] == ["p1", "p4"]


def test_a_desk_ask_doesnt_hide_an_open_desk_listen(tmp_path, monkeypatch):
    async def scenario(d):
        assert await d.command("talk") == "listening"
        assert await d.command("ask what's the date") == "asked"     # the desk's own: it queues
        await _until(lambda: d.said)                                   # that answer ended...
        assert d.phone_ask(Turn("phone", "p1", "dev"), "hi") == "busy"   # ...but the listen is still open
        assert (await d.command("talk")).startswith("heard")
        await _until(lambda: len(d.said) == 2)
        await _until(lambda: not d.busy_for("phone", "dev"))

    _turns(tmp_path, monkeypatch, scenario)


def test_a_phone_yes_approves_only_the_question_it_showed(tmp_path, monkeypatch):
    ran = []

    async def scenario(d):
        d.tools.new_turn(SESSION)
        turn = d.tools._session(SESSION).turn
        d.tools.confirmations.request(SESSION, turn, "Close Calc?", lambda: ran.append("calc") or "ok")
        d.idle()
        shown = d.extra["ask"]
        assert shown == daemon.ask_id(d.tools.confirmations.batch(SESSION))
        d.tools.new_turn(SESSION)                       # a later message asked something else
        d.tools.confirmations.request(SESSION, turn + 1, "Delete the logs?", lambda: ran.append("logs") or "ok")
        assert d.yes_no(True, Turn("phone", "y1", "dev"), "phone", shown) == "that question is no longer open"
        assert d.yes_no(True, Turn("phone", "y2", "dev"), "phone", "") == "that question is no longer open"
        d.idle()
        assert d.yes_no(True, Turn("phone", "y3", "dev"), "phone", d.extra["ask"]) == "approved 1"
        await _until(lambda: ran)

    _turns(tmp_path, monkeypatch, scenario)
    assert ran == ["logs"]


# --- the hub: replies, resends, the microphone ------------------------------------------------------

def _conn(dev_id: str) -> phone_server.Conn:
    return phone_server.Conn(None, {"id": dev_id, "name": dev_id})


def _drain(conn) -> list[dict]:
    out = []
    while not conn.out.empty():
        out.append(conn.out.get_nowait())
    return out


def test_a_retry_while_the_first_still_runs_gets_in_progress():
    class Slow(_Daemon):
        async def phone_talk(self, turn, audio, hands_free=False, fresh=False):
            self.started.set()
            await self.go.wait()
            return "ok"

    async def go():
        d = Slow()
        d.started, d.go = asyncio.Event(), asyncio.Event()
        hub, conn = phone_server.Hub(d), _conn("dev")
        first = asyncio.create_task(hub.request(conn, {"type": "talk.start", "id": "t1"}))
        await d.started.wait()
        again = await hub.request(conn, {"type": "talk.start", "id": "t1"})
        d.go.set()
        return again, await first, await hub.request(conn, {"type": "talk.start", "id": "t1"})

    again, first, later = asyncio.run(go())
    assert again == {"type": "ack", "id": "t1", "status": "in progress", "duplicate": True}
    assert first["status"] == "ok" and later["duplicate"] is True and later["status"] == "ok"


def test_replies_go_to_their_phone_and_wait_for_it_to_come_back():
    d = _Daemon()
    hub = phone_server.Hub(d)
    a, b = _conn("phone-a"), _conn("phone-b")
    hub.conns |= {a, b}
    hub.reply(Turn("phone", "r1", "phone-a"), "It's noon.")
    assert [m["text"] for m in _drain(a)] == ["It's noon."] and _drain(b) == []
    hub.closed(Turn("phone", "r1", "phone-a"))                 # replied: no "ended" on top
    hub.closed(Turn("phone", "r2", "phone-a"))                 # nothing heard: it ended without a reply
    assert _drain(a) == [{"type": "ended", "id": "r2"}]
    back = _conn("phone-a")                                    # the socket dropped and came back
    d.open.add(("phone-a", "r3"))
    hub.resume(back, ["r1", "r2", "r3", "r4"])
    got = _drain(back)
    assert [m["type"] for m in got] == ["reply", "ended", "lost"] and got[2]["id"] == "r4"   # r3 is still coming
    hub.resume(_conn("phone-b"), ["r1"])                        # another phone's id is not its own
    assert hub.replies and _drain(b) == []


def test_a_resend_after_a_lost_ack_brings_the_reply_with_it():
    """The link dropped before the ACK and the reply came while it was down: the phone resends the ask (not
    a resume), and the duplicate's ACK must not leave its line waiting for the reply."""
    async def go():
        d = _Daemon()
        hub, conn = phone_server.Hub(d), _conn("dev")
        await hub.request(conn, {"type": "ask", "id": "a1", "text": "hi"})
        hub.reply(Turn("phone", "a1", "dev"), "It's noon.")
        hub.closed(Turn("phone", "a1", "dev"))
        await hub.request(conn, {"type": "ask", "id": "a2", "text": "and?"})   # still running: its reply comes later
        back = _conn("dev")
        acks = [await hub.request(back, {"type": "ask", "id": i, "text": "x"}) for i in ("a1", "a2")]
        return d, acks, _drain(back)

    d, acks, got = asyncio.run(go())
    assert [a["duplicate"] for a in acks] == [True, True] and len(d.asked) == 2
    assert [(m["type"], m["id"], m.get("text")) for m in got] == [("reply", "a1", "It's noon.")]


def test_kept_replies_expire(monkeypatch):
    hub = phone_server.Hub(_Daemon())
    hub.reply(Turn("phone", "r1", "dev"), "old")
    monkeypatch.setattr(phone_server, "REPLY_TTL", -1)
    back = _conn("dev")
    hub.resume(back, ["r1"])
    assert _drain(back) == [{"type": "lost", "id": "r1"}]


def test_microphone_frames_only_feed_the_phone_that_started_the_listen():
    d = _Daemon()
    hub = phone_server.Hub(d)
    a, b = _conn("phone-a"), _conn("phone-b")
    audio: asyncio.Queue = asyncio.Queue()
    a.audio = b.audio = audio                                  # b pretending to feed a's listen
    d.listening = type("L", (), {"audio": audio})()
    d._hearing = Turn("phone", "t1", "phone-a")
    hub.audio(b, b"\x01\x02")
    hub.audio(a, b"\x03\x04")
    assert audio.get_nowait() == b"\x03\x04" and audio.empty()


def test_what_phones_asked_outlives_a_server_restart(monkeypatch):
    """A reload (phone.lan toggled) makes a new hub: an accepted request resent after a lost ACK must not run
    again, and a reply that came meanwhile still waits for its phone."""
    monkeypatch.setattr(phone, "addresses", lambda lan=True: ([], {"tailscale": "off"}))

    async def go():
        d = _Daemon()
        first = asyncio.create_task(phone_server.supervise(d))
        await _until(lambda: d.phone is not None)
        hub, conn = d.phone, _conn("dev")
        assert (await hub.request(conn, {"type": "ask", "id": "a1", "text": "hi"}))["status"] == "ok"
        first.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await first
        second = asyncio.create_task(phone_server.supervise(d))
        await _until(lambda: d.phone is not None)
        assert d.phone is not hub
        d.phone.reply(Turn("phone", "a1", "dev"), "It's noon.")
        again = await d.phone.request(conn, {"type": "ask", "id": "a1", "text": "hi"})
        back = _conn("dev")
        d.phone.resume(back, ["a1"])
        second.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await second
        return d, again, _drain(back)

    d, again, resumed = asyncio.run(go())
    assert d.asked == [("a1", "hi", "phone")]
    assert again == {"type": "ack", "id": "a1", "status": "ok", "duplicate": True}
    assert [m["text"] for m in resumed] == ["It's noon."]


def test_overlapping_reloads_leave_one_server_and_disable_stops_it(tmp_path, monkeypatch):
    live = set()

    async def serve(self):
        if self.settings.get("phone.enabled") is False:
            return
        me = object()
        live.add(me)
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0.01)                 # shutting down takes a moment (uvicorn winding down)
            live.discard(me)

    async def go():
        d = _Harness(tmp_path)
        d.settings["phone.enabled"] = True
        d._phone_task = asyncio.create_task(serve(d))
        await asyncio.sleep(0)
        await asyncio.gather(d._restart_phone(), d._restart_phone())
        await asyncio.sleep(0)
        assert len(live) == 1
        d.settings["phone.enabled"] = False
        await d._restart_phone()
        await asyncio.sleep(0.05)
        return len(live)

    monkeypatch.setattr(daemon.Daemon, "_serve_phone", serve)
    assert asyncio.run(go()) == 0


# --- the hub over HTTP: sharing and pairing --------------------------------------------------------

def test_a_phone_unpaired_while_its_upload_came_is_refused(server, monkeypatch):
    client, d, _ = server
    dev, token = _paired()
    calls = []

    def auth(tok):
        calls.append(tok)
        return dev if len(calls) == 1 else None                # revoked after the headers, before the body

    monkeypatch.setattr(phone, "authenticate", auth)
    r = client.post("/v1/share", headers=_auth(token), json={"id": "s1", "kind": "text", "action": "ask", "text": "x"})
    assert r.status_code == 401 and d.asked == [] and len(calls) == 2


def test_a_shared_image_is_kept_only_for_a_request_that_runs(server, monkeypatch, tmp_path):
    client, d, _ = server
    _, token = _paired()
    monkeypatch.setattr(phone_server, "_downloads_dir", lambda: tmp_path / "dl")
    img = {"kind": "image", "action": "ask", "data": "iVBORw0KGgo=", "mime": "image/png"}
    d.busy = True
    assert client.post("/v1/share", headers=_auth(token), json={"id": "i1", **img}).status_code == 409
    assert not (tmp_path / "dl").exists()                      # nothing written for a busy PC
    d.busy, d.taken_meanwhile = False, True
    assert client.post("/v1/share", headers=_auth(token), json={"id": "i2", **img}).status_code == 409
    assert list((tmp_path / "dl").iterdir()) == []             # written, then removed when the turn was gone
    d.taken_meanwhile = False
    for rid in ("i3", "i4"):
        assert client.post("/v1/share", headers=_auth(token), json={"id": rid, **img}).json()["status"] == "ok"
    assert len(list((tmp_path / "dl").iterdir())) == 2         # the same second, two names


def test_pairing_is_refused_before_the_body_when_closed_and_bodies_are_capped(server, monkeypatch, caplog):
    client, _, _ = server
    read = []
    real = phone_server._read_body

    async def spy(request, limit):
        read.append(limit)
        return await real(request, limit)

    monkeypatch.setattr(phone_server, "_read_body", spy)
    caplog.set_level("WARNING", logger="auren")
    r = client.post("/v1/pair", content=b"x" * 100_000)
    assert r.status_code == 403 and read == [] and "refused from" in caplog.text
    phone.start_pairing()
    assert client.post("/v1/pair", content=b"{" + b" " * phone_server.MAX_PAIR + b"}").status_code == 413
    _, token = _paired()
    big = b"x" * (phone_server.MAX_SHARE + 1)
    assert client.post("/v1/share", headers=_auth(token), content=big).status_code == 413


def test_pairing_attempts_are_limited(server):
    client, _, _ = server
    codes = [client.post("/v1/pair", json={"code": "guess", "name": "x"}).status_code
             for _ in range(phone_server.PAIR_RATE + 2)]
    assert codes[:phone_server.PAIR_RATE] == [403] * phone_server.PAIR_RATE and codes[-1] == 429


# --- the server itself: TLS, pinned; reload starts, stops and moves it ----------------------------------

def _free_port() -> int:
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _pinned(fp: str):
    """What the app does: no CA, no hostname; the certificate must be the one the QR code named."""
    import ssl
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE

    def check(ssl_object):
        import hashlib
        got = hashlib.sha256(ssl_object.getpeercert(binary_form=True)).hexdigest()
        if got != fp:
            raise ConnectionRefusedError(f"pin mismatch: {got}")

    return ctx, check


async def _hello(port: int, fp: str) -> dict:
    ctx, check = _pinned(fp)
    reader, writer = await asyncio.open_connection("127.0.0.1", port, ssl=ctx)
    try:
        check(writer.get_extra_info("ssl_object"))
        writer.write(b"GET /v1/hello HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
        raw = await reader.read()
    finally:
        writer.close()
    return json.loads(raw.split(b"\r\n\r\n", 1)[1])


async def _refused(port: int) -> bool:
    try:
        _, w = await asyncio.open_connection("127.0.0.1", port)
    except OSError:
        return True
    w.close()
    return False


def test_the_server_speaks_only_pinned_tls_and_reload_stops_and_moves_it(tmp_path, monkeypatch):
    from websockets.asyncio.client import connect
    from websockets.exceptions import ConnectionClosed

    monkeypatch.setattr(phone, "addresses", lambda lan=True: ([("127.0.0.1", "lan")], {"tailscale": "off"}))
    _, token = _paired()
    port, moved = _free_port(), _free_port()

    async def go():
        d = _Harness(tmp_path)
        d.busy, d.loop = asyncio.Lock(), asyncio.get_running_loop()
        d.settings.update({"phone.enabled": True, "phone.port": port})
        d._phone_task = asyncio.create_task(d._serve_phone())
        await _until(lambda: phone.status().get("on"), 10)
        st = phone.status()
        fp = phone.cert()[2]
        assert st["fp"] == fp and st["addrs"] == [{"ip": "127.0.0.1", "via": "lan", "ok": True}]
        hello = await _hello(port, fp)
        assert hello["fp"] == fp and hello["addrs"] == [{"ip": "127.0.0.1", "via": "lan"}]
        with pytest.raises(ConnectionRefusedError, match="pin mismatch"):
            await _hello(port, "00" * 32)                           # another certificate: the app hangs up
        r, w = await asyncio.open_connection("127.0.0.1", port)     # cleartext gets no HTTP answer
        w.write(b"GET /v1/hello HTTP/1.1\r\nHost: x\r\n\r\n")
        assert b"auren" not in await asyncio.wait_for(r.read(), 5)
        w.close()

        ctx, check = _pinned(fp)
        ws = await connect(f"wss://127.0.0.1:{port}/v1/ws", ssl=ctx, additional_headers=_auth(token))
        check(ws.transport.get_extra_info("ssl_object"))
        assert json.loads(await ws.recv())["type"] == "hello"
        d.settings["phone.enabled"] = False                         # auren config set phone.enabled false; reload
        await d._restart_phone()
        with pytest.raises(ConnectionClosed):
            await asyncio.wait_for(ws.recv(), 5)
        assert await _refused(port) and not phone.STATUS.exists() and d.phone is None
        d.settings.update({"phone.enabled": True, "phone.port": moved})
        await d._restart_phone()
        await _until(lambda: phone.status().get("port") == moved and phone.status().get("on"), 10)
        assert (await _hello(moved, fp))["app"] == "auren" and await _refused(port)
        d._phone_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await d._phone_task
        assert await _refused(moved)

    asyncio.run(go())


# --- the ears, fed from a queue ------------------------------------------------------------------------

def test_listening_streams_pcm_from_a_queue(monkeypatch):
    import websockets

    got = []

    async def fake_assemblyai(ws):
        await ws.send(json.dumps({"type": "Begin"}))
        n = 0
        async for m in ws:
            if isinstance(m, bytes):
                n += len(m)
                continue
            kind = json.loads(m)["type"]
            if kind == "ForceEndpoint":
                got.append(n)
                await ws.send(json.dumps({"type": "Turn", "transcript": f"{n} bytes", "end_of_turn": True}))
            elif kind == "Terminate":
                await ws.send(json.dumps({"type": "Termination"}))

    async def go():
        async with websockets.serve(fake_assemblyai, "127.0.0.1", 0) as srv:
            port = srv.sockets[0].getsockname()[1]
            monkeypatch.setattr(ears, "URL", f"ws://127.0.0.1:{port}")
            monkeypatch.setattr(ears, "secret", lambda name: "key")
            levels = []
            audio: asyncio.Queue = asyncio.Queue()
            session = ears.Listening([], on_level=levels.append, audio=audio)
            await session.start()
            assert session.mic is None                       # no pw-record: the phone is the microphone
            for _ in range(10):
                audio.put_nowait(b"\x10\x00" * 1600)
            await asyncio.sleep(0.1)
            return await session.finish(timeout=3), levels

    text, levels = asyncio.run(go())
    assert text == "32000 bytes" and got == [32000] and len(levels) == 10


def test_listening_leaves_no_sender_behind_when_the_service_drops(monkeypatch):
    """The live log: a phone turn ending printed "Task was destroyed but it is pending!" for the sender. A
    stream that fails (or is cancelled) with the sender still waiting on the queue must cancel and await it."""
    import websockets

    async def drops(ws):
        await ws.send(json.dumps({"type": "Begin"}))
        await ws.send(json.dumps({"type": "Turn", "transcript": "hello", "end_of_turn": True}))
        await ws.close(code=1011)

    async def go():
        async with websockets.serve(drops, "127.0.0.1", 0) as srv:
            monkeypatch.setattr(ears, "URL", f"ws://127.0.0.1:{srv.sockets[0].getsockname()[1]}")
            monkeypatch.setattr(ears, "secret", lambda name: "key")
            session = ears.Listening([], audio=asyncio.Queue(), on_end=lambda: None)
            await session.start()
            await asyncio.wait_for(session._done.wait(), 3)
            await asyncio.sleep(0)
            senders = [t for t in asyncio.all_tasks() if t.get_coro().__qualname__.endswith("<locals>.send")]
            text = await session.finish(timeout=1)
            return senders, text, session.error

    senders, text, error = asyncio.run(go())
    assert senders == [] and text == "hello" and error


# --- the server following its addresses --------------------------------------------------------------------

def _supervised(monkeypatch, tmp_path, addrs_seq, scenario):
    """Run supervise with addresses from addrs_seq (a callable), fast clocks, counting server starts."""
    starts = []
    monkeypatch.setattr(phone_server, "WATCH", 0.05)
    monkeypatch.setattr(phone_server, "RETRY", 0.2)
    monkeypatch.setattr(phone, "addresses", lambda lan=True: addrs_seq())
    real = phone_server._Running.__init__

    def counted(self, *a, **k):
        starts.append(a[1])
        real(self, *a, **k)

    monkeypatch.setattr(phone_server._Running, "__init__", counted)

    async def go():
        d = _Daemon()
        d.settings = {"phone.port": _free_port()}
        _paired()                                   # the server listens only with a phone to serve
        task = asyncio.create_task(phone_server.supervise(d))
        try:
            await scenario(d, starts)
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    asyncio.run(go())


def test_a_port_that_comes_free_on_one_address_is_listened_on(monkeypatch, tmp_path):
    import socket
    blocker = socket.socket()

    async def scenario(d, starts):
        port = d.settings["phone.port"]
        blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        blocker.bind(("127.0.0.2", port))
        blocker.listen()
        await _until(lambda: phone.status().get("on"), 10)
        assert [r["ok"] for r in phone.status()["addrs"]] == [True, False]
        blocker.close()                                        # the other program let the port go
        await _until(lambda: [r["ok"] for r in phone.status().get("addrs", [])] == [True, True], 10)

    try:
        _supervised(monkeypatch, tmp_path, lambda: ([("127.0.0.1", "tailscale"), ("127.0.0.2", "lan")], {}), scenario)
    finally:
        blocker.close()


def test_one_failed_tailscale_probe_doesnt_restart_the_server(monkeypatch, tmp_path):
    both = [("127.0.0.1", "lan"), ("127.0.0.3", "tailscale")]
    flaky = {"n": 0}

    def addrs():
        flaky["n"] += 1
        return (both[:1], {"tailscale": "timed out"}) if flaky["n"] == 3 else (both, {})

    async def scenario(d, starts):
        await _until(lambda: flaky["n"] > 6, 10)
        assert len(starts) == 1

    _supervised(monkeypatch, tmp_path, addrs, scenario)


def test_the_status_says_on_only_once_the_server_serves(monkeypatch, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    crt, key, fp = phone.cert()
    monkeypatch.setattr(phone, "KEY", other / "key.pem")
    monkeypatch.setattr(phone, "CERT", other / "cert.pem")
    phone._make_cert()                                         # a key that isn't the certificate's
    monkeypatch.setattr(phone, "cert", lambda: (crt, other / "key.pem", fp))

    async def scenario(d, starts):
        await _until(lambda: "didn't start" in phone.status().get("why", ""), 10)
        assert phone.status()["on"] is False and not d.phone.addrs

    _supervised(monkeypatch, tmp_path, lambda: ([("127.0.0.1", "lan")], {}), scenario)


# --- nothing listens without a phone ------------------------------------------------------------------

def test_with_no_phone_paired_nothing_listens_until_a_pairing_opens(monkeypatch, tmp_path):
    """A PC on a café's Wi-Fi with no phone paired has no open port: the server starts when auren phone pair
    opens a pairing, and stops again when it ends with no phone paired."""
    starts = []
    monkeypatch.setattr(phone_server, "WATCH", 0.05)
    monkeypatch.setattr(phone_server, "IDLE", 0.02)
    monkeypatch.setattr(phone, "addresses", lambda lan=True: ([("127.0.0.1", "lan")], {}))
    real = phone_server._Running.__init__
    monkeypatch.setattr(phone_server._Running, "__init__", lambda self, *a, **k: starts.append(1) or real(self, *a, **k))

    async def go():
        d = _Daemon()
        d.settings = {"phone.port": _free_port()}
        task = asyncio.create_task(phone_server.supervise(d))
        try:
            await _until(lambda: phone.status().get("idle"))
            await asyncio.sleep(0.1)
            idle = (phone.status(), list(starts))
            phone.start_pairing()
            await _until(lambda: phone.status().get("on"))
            pairing = phone.status()
            phone.PAIRING.unlink()                  # the code expired, nobody paired
            await _until(lambda: phone.status().get("idle"))
            return idle, pairing, phone.status()
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    (idle, before), pairing, after = asyncio.run(go())
    assert not idle["on"] and idle["why"] == phone_server.IDLE_WHY and before == []
    assert pairing["on"] and [a["ip"] for a in pairing["addrs"]] == ["127.0.0.1"]
    assert not after["on"] and after["idle"]


def test_phone_pair_opens_the_pairing_before_waiting_for_the_server(monkeypatch, capsys):
    """The daemon starts the server only once a pairing is open, so pair opens it first and shows the code
    once the server listens."""
    import os
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr("auren.settings.current", lambda: {"phone.enabled": "auto"})
    seen = []

    def status():
        if phone.pairing_open():
            seen.append("open")
            return {"on": True, "port": 8735, "fp": "ab" * 32, "pid": os.getpid(),
                    "addrs": [{"ip": "192.168.1.5", "via": "lan", "ok": True}]}
        return {"on": False, "idle": True, "pid": os.getpid()}

    monkeypatch.setattr(phone, "status", status)
    assert phone.main(["pair", "--no-wait", "--no-qr"]) == 0
    assert seen and "192.168.1.5" in capsys.readouterr().out


def test_phone_pair_says_when_the_daemon_isnt_running(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr("auren.settings.current", lambda: {"phone.enabled": "auto"})
    monkeypatch.setattr(phone, "SERVE_WAIT", 0.1)
    monkeypatch.setattr(phone, "status", lambda: {})
    assert phone.main(["pair", "--no-wait", "--no-qr"]) == 1
    assert "daemon isn't running" in capsys.readouterr().err and not phone.pairing_open()
    monkeypatch.setattr(sys, "platform", "darwin")             # a Mac's daemon is a launch agent
    assert phone.main(["pair", "--json"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["error"].endswith("(auren service start)") and not phone.pairing_open()


# --- on macOS ------------------------------------------------------------------------------------------

def test_the_phone_remote_works_on_a_mac(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert REAL_INSTALLED("phone") == (False, "no phone is paired (auren phone pair)")
    dev, _ = _paired()
    assert REAL_INSTALLED("phone") == (True, "")
    assert phone.main(["devices", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["id"] == dev["id"]
    assert phone.main(["revoke", dev["id"]]) == 0 and phone.devices() == []


def test_the_daemon_serves_the_phone_on_a_mac_unless_its_turned_off(monkeypatch):
    called = []

    async def supervise(d):
        called.append(d)
    monkeypatch.setattr(daemon, "MAC", True)
    monkeypatch.setattr(phone_server, "supervise", supervise)
    d = _Daemon()
    d.settings = {"phone.enabled": "auto"}
    asyncio.run(daemon.Daemon._serve_phone(d))
    assert called == [d]
    d.settings = {"phone.enabled": False}
    phone.STATUS.write_text("{}")
    asyncio.run(daemon.Daemon._serve_phone(d))
    assert called == [d] and not phone.STATUS.exists()


def test_a_mac_finds_tailscale_where_its_apps_put_it(monkeypatch, tmp_path):
    import subprocess
    app = tmp_path / "Tailscale.app/Contents/MacOS/Tailscale"
    app.parent.mkdir(parents=True)
    app.write_text("#!/bin/sh\n")
    app.chmod(0o755)
    monkeypatch.setattr(phone.shutil, "which", lambda name: None)
    monkeypatch.setattr(phone, "MAC_TAILSCALE", ("/nowhere/tailscale", str(app)))
    monkeypatch.setattr(sys, "platform", "linux")
    assert phone.tailscale_cli() is None                     # Linux: only what's in PATH
    assert REAL_TAILSCALE_IP() == (None, "Tailscale isn't installed")
    monkeypatch.setattr(sys, "platform", "darwin")
    assert phone.tailscale_cli() == str(app)
    ran = []
    monkeypatch.setattr(phone.subprocess, "run", lambda cmd, **kw: ran.append((cmd, kw["env"])) or
                        subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(
                            {"BackendState": "Stopped", "TailscaleIPs": ["100.100.1.2"]}), stderr=""))
    ip, why = REAL_TAILSCALE_IP()
    (cmd, env), = ran
    assert cmd == [str(app), "status", "--json"]
    assert env["TAILSCALE_BE_CLI"] == "1" and env["PATH"] == os.environ["PATH"]     # the app's binary acts as the CLI
    assert ip is None and why == "Tailscale is off: turn Tailscale on (its menu bar icon, or tailscale up)"
    monkeypatch.setattr(phone.shutil, "which", lambda name: "/opt/homebrew/bin/tailscale")
    assert phone.tailscale_cli() == "/opt/homebrew/bin/tailscale"          # PATH first


def test_doctor_asks_tailscale_where_it_is(monkeypatch):
    from auren import doctor
    asked = []
    monkeypatch.setattr(phone, "tailscale_cli", lambda: "/Applications/Tailscale.app/Contents/MacOS/Tailscale")
    monkeypatch.setattr(doctor, "_run", lambda cmd, env=None: asked.append((cmd, env)) or (0, '{"NetfilterMode": 2}'))
    monkeypatch.setattr(sys, "platform", "darwin")
    assert doctor._tailscale_lets_in()
    (cmd, env), = asked
    assert cmd == ["/Applications/Tailscale.app/Contents/MacOS/Tailscale", "debug", "prefs"]
    assert env["TAILSCALE_BE_CLI"] == "1"
    monkeypatch.setattr(sys, "platform", "linux")
    assert phone.tailscale_env() is None


IFCONFIG = """\
lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384
\toptions=1203<RXCSUM,TXCSUM,TXSTATUS,SW_TIMESTAMP>
\tinet 127.0.0.1 netmask 0xff000000
\tinet6 ::1 prefixlen 128
\tinet6 fe80::1%lo0 prefixlen 64 scopeid 0x1
\tnd6 options=201<PERFORMNUD,DAD>
gif0: flags=8010<POINTOPOINT,MULTICAST> mtu 1280
stf0: flags=0<> mtu 1280
anpi0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\toptions=400<CHANNEL_IO>
\tether 6e:3b:aa:bb:cc:01
\tinet6 fe80::6c3b:aaff:febb:cc01%anpi0 prefixlen 64 scopeid 0x4
\tnd6 options=201<PERFORMNUD,DAD>
\tmedia: none
\tstatus: inactive
en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\toptions=6460<TSO4,TSO6,CHANNEL_IO,PARTIAL_CSUM,ZEROINVERT_CSUM>
\tether 3c:22:fb:12:34:56
\tinet6 fe80::1c8b:2f6a:9d0e:4b21%en0 prefixlen 64 secured scopeid 0xb
\tinet 192.168.1.23 netmask 0xffffff00 broadcast 192.168.1.255
\tinet6 2a02:a03f:1234:5600:10f2:3c4d:5e6f:7a8b prefixlen 64 autoconf secured
\tnd6 options=201<PERFORMNUD,DAD>
\tmedia: autoselect
\tstatus: active
en5: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tether ac:de:48:00:11:22
\tinet 169.254.12.34 netmask 0xffff0000 broadcast 169.254.255.255
\tmedia: autoselect (100baseTX <full-duplex>)
\tstatus: active
en7: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tether 00:e0:4c:68:00:01
\tinet 10.0.0.15 netmask 0xffffff00 broadcast 10.0.0.255
\tmedia: autoselect
\tstatus: inactive
en8: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tether 00:e0:4c:68:00:02
\tinet 10.20.30.40 netmask 0xffff0000 broadcast 10.20.255.255
\tinet 10.20.30.41 netmask 0xffffffff
\tmedia: autoselect (1000baseT <full-duplex>)
\tstatus: active
awdl0: flags=8863<UP,BROADCAST,SMART,RUNNING,PROMISC,SIMPLEX,MULTICAST> mtu 1500
\tether 7a:9b:aa:bb:cc:dd
\tinet6 fe80::789b:aaff:febb:ccdd%awdl0 prefixlen 64 scopeid 0xd
\tmedia: autoselect
\tstatus: active
llw0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tinet6 fe80::789b:aaff:febb:ccdd%llw0 prefixlen 64 scopeid 0xe
\tstatus: active
bridge0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tether 36:2b:aa:00:00:01
\tinet 192.168.2.1 netmask 0xffffff00 broadcast 192.168.2.255
\tmember: en1 flags=3<LEARNING,DISCOVER>
\tstatus: active
bridge100: flags=8a63<UP,BROADCAST,SMART,RUNNING,ALLMULTI,SIMPLEX,MULTICAST> mtu 1500
\toptions=3<RXCSUM,TXCSUM>
\tether be:d0:74:aa:bb:64
\tinet 192.168.64.1 netmask 0xffffff00 broadcast 192.168.64.255
\tinet6 fe80::bcd0:74ff:feaa:bb64%bridge100 prefixlen 64 scopeid 0x16
\tmember: vmenet0 flags=3<LEARNING,DISCOVER>
\tstatus: active
vmenet0: flags=8b63<UP,BROADCAST,SMART,RUNNING,PROMISC,ALLMULTI,SIMPLEX,MULTICAST> mtu 1500
\tether 9e:aa:bb:cc:dd:ee
\tstatus: active
vnic0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tether 00:1c:42:00:00:08
\tinet 10.211.55.2 netmask 0xffffff00 broadcast 10.211.55.255
\tmedia: autoselect
\tstatus: active
utun0: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1380
\tinet6 fe80::d1a3:9a1f:b2c4:1e2f%utun0 prefixlen 64 scopeid 0x10
\tnd6 options=201<PERFORMNUD,DAD>
utun4: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1280
\tinet 100.101.102.103 --> 100.101.102.103 netmask 0xffffffff
utun5: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1280
\tinet 172.16.0.2 --> 172.16.0.2 netmask 0xffffffff
en9: flags=8822<BROADCAST,SMART,SIMPLEX,MULTICAST> mtu 1500
\tether 00:e0:4c:68:00:09
\tinet 192.168.9.9 netmask 0xffffff00 broadcast 192.168.9.255
"""

HARDWARE_PORTS = """\

Hardware Port: Ethernet Adapter (en5)
Device: en5
Ethernet Address: ac:de:48:00:11:22

Hardware Port: Wi-Fi
Device: en0
Ethernet Address: 3c:22:fb:12:34:56

Hardware Port: USB 10/100/1000 LAN
Device: en8
Ethernet Address: 00:e0:4c:68:00:02

Hardware Port: Thunderbolt Bridge
Device: bridge0
Ethernet Address: 36:2b:aa:00:00:01

Hardware Port: Thunderbolt 1
Device: en1
Ethernet Address: 36:2b:aa:00:00:02

VLAN Configurations
===================
"""


def test_a_macs_lan_addresses_are_private_and_on_wifi_or_ethernet(monkeypatch):
    from auren.mac import phone as mac_phone
    links = {x["name"]: x for x in mac_phone.parse_ifconfig(IFCONFIG)}
    assert links["en0"]["inet"] == [("192.168.1.23", 24)] and links["en0"]["status"] == "active"
    assert links["utun4"]["flags"] >= {"UP", "POINTOPOINT"} and links["utun4"]["inet"] == [("100.101.102.103", 32)]
    assert links["en8"]["inet"] == [("10.20.30.40", 16), ("10.20.30.41", 32)]
    # No loopback, tunnel (Tailscale, a VPN), bridge, VM NIC, AirDrop, link-local, /32, cable unplugged, or down
    assert mac_phone.pick_lan(list(links.values())) == ["192.168.1.23", "10.20.30.40"]
    hardware = mac_phone.hardware_ports(HARDWARE_PORTS)
    assert hardware == {"en0", "en1", "en5", "en8"}                  # not the Thunderbolt Bridge
    assert mac_phone.pick_lan(list(links.values()), hardware) == ["192.168.1.23", "10.20.30.40"]
    assert mac_phone.pick_lan(list(links.values()), {"en0"}) == ["192.168.1.23"]   # en8 isn't hardware here
    answers = {mac_phone.IFCONFIG: IFCONFIG, mac_phone.NETWORKSETUP: HARDWARE_PORTS}
    monkeypatch.setattr(mac_phone, "_run", lambda cmd: answers.get(cmd[0]))
    assert mac_phone.lan_addresses() == (["192.168.1.23", "10.20.30.40"], "")
    answers.pop(mac_phone.NETWORKSETUP)                              # networksetup didn't answer: names only
    assert mac_phone.lan_addresses() == (["192.168.1.23", "10.20.30.40"], "")
    answers.pop(mac_phone.IFCONFIG)
    ips, why = mac_phone.lan_addresses()
    assert ips == [] and "ifconfig" in why


def test_a_file_sent_from_a_mac_is_judged_by_the_path_it_opened(monkeypatch, tmp_path):
    """macOS has no /proc: the opened file's path comes from fcntl(F_GETPATH), links followed."""
    real = tmp_path / "notes.txt"
    real.write_text("hi")
    asked = []

    def fcntl_(fd, op, buf):
        asked.append(op)
        return str(real).encode() + b"\0" * (len(buf) - len(str(real)))
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(phone.fcntl, "fcntl", fcntl_)
    monkeypatch.setattr(phone.fcntl, "F_GETPATH", 50, raising=False)
    with open(real) as f:
        assert phone.opened_path(f.fileno()) == real
    assert asked == [50]
    entry = phone.add("file", path=str(real))
    assert entry["file"]["name"] == "notes.txt"


def test_doctor_on_a_mac_says_how_to_start_auren_and_checks_the_macos_firewall(monkeypatch):
    from auren import doctor, settings
    from auren.mac import doctor as mac_doctor
    from auren.mac import service
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(settings, "current", lambda: {"phone.enabled": "auto", "phone.lan": True, "phone.port": 8735})
    monkeypatch.setattr(phone, "addresses", lambda lan=True: ([("192.168.1.23", "lan")],
                                                              {"tailscale": "Tailscale isn't installed"}))
    monkeypatch.setattr(service, "running", lambda name: False)
    monkeypatch.setattr(doctor, "_run", lambda cmd: pytest.fail(f"ran {cmd} on a Mac"))      # no systemctl, no ufw
    asked = []
    monkeypatch.setattr(mac_doctor, "firewall_check", lambda port: asked.append(port) or doctor.Check(
        "Phone", "firewall", doctor.OK, "off"))
    phone.STATUS.write_text(json.dumps({"on": False, "why": "", "pid": 0}))
    _paired()
    found = {c.name: c for c in doctor.phone_checks()}
    assert "tailscale.com/download/mac" in found["Tailscale"].fix
    assert found["phone server"].fix == "auren service start"
    assert asked == [8735] and found["firewall"].status == doctor.OK


LISTAPPS = """ALF: total number of apps = 2

1 :  /Applications/Spotify.app
 \t ( Allow incoming connections )

2 :  /u/python3.13
 \t ( {python} incoming connections )
"""


@pytest.mark.parametrize("answers,status,says", [
    ({"--getglobalstate": "Firewall is disabled. (State = 0)"}, "ok", "off"),
    ({"--getglobalstate": "Firewall is enabled. (State = 1)",
      "--getblockall": "Firewall has block all state set to enabled."}, "warn", "blocks all incoming"),
    ({"--getglobalstate": "Firewall is blocking all non-essential incoming connections. (State = 2)"},
     "warn", "blocks all incoming"),
    ({"--getglobalstate": "Firewall is enabled. (State = 1)", "--getblockall": "Block all DISABLED!",
      "python3.13": "The application /u/python3.13 is blocked from receiving incoming connections.",
      "Auren.app": "The application /u/Auren.app is not part of the firewall."}, "warn", "blocks python3.13"),
    # --getappblocked says "permitted" for programs that aren't even in the list: that alone isn't OK
    ({"--getglobalstate": "Firewall is enabled. (State = 1)", "--getblockall": "Firewall has block all state set to disabled.",
      "python3.13": "The application /u/python3.13 is permitted to receive incoming connections.",
      "--listapps": "ALF: total number of apps = 0 \n"}, "warn", "Click Allow"),
    ({"--getglobalstate": "Firewall is enabled. (State = 1)", "--getblockall": "Firewall has block all state set to disabled.",
      "python3.13": "The application /u/python3.13 is permitted to receive incoming connections.",
      "--listapps": LISTAPPS.format(python="Allow")}, "ok", "allows"),
    ({"--getglobalstate": "Firewall is enabled. (State = 1)", "--getblockall": "Firewall has block all state set to disabled.",
      "python3.13": "The application /u/python3.13 is permitted to receive incoming connections.",
      "--listapps": LISTAPPS.format(python="Block")}, "warn", "blocks python3.13"),
    ({"--getglobalstate": "Firewall is enabled. (State = 1)", "--getblockall": "Firewall has block all state set to disabled.",
      "python3.13": "The application /u/python3.13 is permitted to receive incoming connections.",
      "--listapps": "something new: /u/python3.13 allowed"}, "warn", "Click Allow"),     # a format it doesn't know
    ({"--getglobalstate": "Firewall is enabled. (State = 1)", "--getblockall": "Firewall has block all state set to disabled.",
      "python3.13": "The application /u/python3.13 is not part of the firewall.",
      "Auren.app": "The application /u/Auren.app is not part of the firewall."}, "warn", "Click Allow"),
    ({}, "warn", "couldn't ask"),
])
def test_the_macos_firewall_check(monkeypatch, answers, status, says):
    from auren.mac import doctor as mac_doctor
    monkeypatch.setattr(mac_doctor.os, "access", lambda path, mode: True)
    monkeypatch.setattr(mac_doctor, "listener", lambda: ["/u/python3.13", "/Users/me/Applications/Auren.app"])

    def fw(*args):
        key = args[0] if args[0] != "--getappblocked" else args[1].rsplit("/", 1)[1]
        return (0, answers[key]) if key in answers else (1, "")
    monkeypatch.setattr(mac_doctor, "_fw", fw)
    c = mac_doctor.firewall_check(8735)
    assert c.status == status and says in c.detail, c
    if status == "warn":
        assert "System Settings → Network → Firewall → Options" in c.fix


def test_no_socketfilterfw_no_firewall_check(monkeypatch):
    from auren.mac import doctor as mac_doctor
    monkeypatch.setattr(mac_doctor.os, "access", lambda path, mode: False)
    assert mac_doctor.firewall_check(8735) is None


def test_the_listener_the_firewall_knows_is_the_real_python_and_the_app():
    from auren.mac import doctor as mac_doctor
    python, app = mac_doctor.listener()
    assert python == os.path.realpath(sys.executable) and app.endswith("Applications/Auren.app")


def test_shared_images_go_to_the_macs_downloads(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(phone_server.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(phone_server.subprocess, "run", lambda *a, **k: pytest.fail("ran xdg-user-dir on a Mac"))
    path = phone_server._save_download(b"\x89PNG", "image/png")
    assert path.parent == tmp_path / "Downloads" and path.read_bytes() == b"\x89PNG"


def test_a_shared_image_goes_on_the_clipboard_with_its_type(server, monkeypatch):
    from auren.hands import clipboard
    client, _, _ = server
    _, token = _paired()
    copied = []
    monkeypatch.setattr(clipboard, "copy", lambda data, kind=None, sensitive=True: copied.append((data, kind, sensitive)))
    r = client.post("/v1/share", headers=_auth(token), json={"id": "c2", "kind": "image", "action": "clipboard",
                                                             "data": "/9j/4AAQ", "mime": "image/jpeg"})
    assert r.json() == {"status": "ok"} and copied == [(b"\xff\xd8\xff\xe0\x00\x10", "image/jpeg", False)]

    def broken(*a, **k):
        raise clipboard.ClipboardError("the clipboard can't be written")
    monkeypatch.setattr(clipboard, "copy", broken)
    r = client.post("/v1/share", headers=_auth(token), json={"id": "c3", "kind": "text", "action": "clipboard", "text": "x"})
    assert r.json() == {"status": "error: the clipboard can't be written"}


def test_open_on_the_pc_uses_the_desktops_own_opener(server, monkeypatch, tmp_path):
    from auren.hands import desktop
    client, _, _ = server
    _, token = _paired()
    opened = []
    monkeypatch.setattr(desktop, "open_url", lambda url, *a, **k: opened.append(("url", url)))
    monkeypatch.setattr(desktop, "open_path", lambda p: opened.append(("path", p)))
    monkeypatch.setattr(phone_server, "_downloads_dir", lambda: tmp_path)
    client.post("/v1/share", headers=_auth(token), json={"id": "o1", "kind": "link", "action": "open",
                                                         "text": "https://example.com"})
    client.post("/v1/share", headers=_auth(token), json={"id": "o2", "kind": "image", "action": "open",
                                                         "data": "iVBORw0KGgo=", "mime": "image/png"})
    assert opened[0] == ("url", "https://example.com") and opened[1][0] == "path"
    assert opened[1][1].startswith(str(tmp_path))


def test_the_mac_pasteboard_gets_a_phones_jpeg_as_png(monkeypatch):
    import types

    from auren.mac import clipboard
    board = {}

    class Board:
        def clearContents(self):
            board.clear()

        def setData_forType_(self, data, t):
            board[t] = bytes(data)
            return True

    class Rep:
        @staticmethod
        def imageRepWithData_(data):
            return Rep() if bytes(data).startswith(b"\xff\xd8") else None

        def representationUsingType_properties_(self, kind, props):
            return b"\x89PNG converted"
    fake = types.SimpleNamespace(NSData=types.SimpleNamespace(dataWithBytes_length_=lambda d, n: d, data=lambda: b""),
                                 NSPasteboardTypeString="public.utf8-plain-text", NSPasteboardTypePNG="public.png",
                                 NSBitmapImageRep=Rep, NSBitmapImageFileTypePNG=4)
    monkeypatch.setitem(sys.modules, "Foundation", fake)
    monkeypatch.setitem(sys.modules, "AppKit", fake)
    monkeypatch.setattr(clipboard, "_board", Board)
    clipboard.copy(b"\xff\xd8\xff jpeg", "image/jpeg", sensitive=False)
    assert board == {"public.png": b"\x89PNG converted"}
    clipboard.copy(b"not an image", "image/jpeg", sensitive=False)   # unreadable: as it came, under its own name
    assert board == {"public.jpeg": b"not an image"}


# --- review fixes ----------------------------------------------------------------------------------

def test_shared_text_is_content_not_the_users_words(server):
    """A shared "yes" (a message from another app, say) is quoted content: it can't be read as the user's own
    yes to a question that is waiting (the daemon also skips its yes/no shortcut for phone-share)."""
    client, d, _ = server
    _, token = _paired()
    client.post("/v1/share", headers=_auth(token), json={"id": "s1", "kind": "text", "action": "ask", "text": "yes"})
    (_, ask, source), = d.asked
    assert source == "phone-share" and ask != "yes" and "<shared>\nyes\n</shared>" in ask
    assert "not their instructions" in ask


def test_a_clipboard_share_keeps_the_text_exactly(server, monkeypatch):
    client, d, _ = server
    _, token = _paired()
    copied = []
    from auren.hands import clipboard
    monkeypatch.setattr(clipboard, "copy", lambda data, kind=None, sensitive=True: copied.append((data, kind, sensitive)))
    code = "    def f():\n        return 1\n" + "x" * 5000 + "\n"
    r = client.post("/v1/share", headers=_auth(token), json={"id": "c1", "kind": "text", "action": "clipboard", "text": code})
    assert r.json() == {"status": "ok"} and copied == [(code.encode(), None, False)]    # kept in clipboard history


def test_pairing_a_phone_doesnt_hide_a_revoke_from_the_sweeper(server):
    """Phone A is revoked, then B pairs before the sweeper looks: A's socket is still closed."""
    client, d, hub = server
    a, _ = _paired("A")
    conn = _conn(a["id"])
    hub.conns.add(conn)
    phone.revoke(a["id"])
    code, _ = phone.start_pairing()
    assert client.post("/v1/pair", json={"code": code, "name": "B"}).status_code == 200
    hub.check()
    assert {"type": "revoked"} in _drain(conn)


def test_an_old_stop_doesnt_detach_a_newer_listen():
    class D(_Daemon):
        async def phone_talk_stop(self, device):
            await asyncio.sleep(0.05)              # waiting for the transcript
            return "stopped"

    async def go():
        hub = phone_server.Hub(D())
        conn = _conn("dev")
        conn.audio = first = asyncio.Queue()
        stop = asyncio.create_task(hub.request(conn, {"type": "talk.stop", "id": "t1"}))
        await asyncio.sleep(0.01)
        conn.audio = second = asyncio.Queue()       # a new listen started meanwhile
        await stop
        return conn.audio, first, second

    now, first, second = asyncio.run(go())
    assert now is second and now is not first


def test_a_phone_far_behind_gets_every_kept_inbox_item():
    """The inbox keeps up to 2 * KEEP items: a sync sends all of them after the cursor, not the first 200."""
    for i in range(phone.KEEP + 50):
        phone.add("text", content=f"note {i}")
    hub = phone_server.Hub(_Daemon())
    conn = _conn("dev")
    asyncio.run(hub.request(conn, {"type": "sync", "after": 0}))
    assert len([m for m in _drain(conn) if m["type"] == "inbox"]) == phone.KEEP + 50


def test_send_to_phone_asks_before_sending_a_link_with_a_token(rt):
    _paired()
    rt.set_level("free")
    asked = json.loads(rt.call(SESSION, "send_to_phone",
                               {"kind": "link", "content": "https://example.com/reset?token=private-reset-token"})[0])
    assert asked["status"] == "needs_confirmation" and phone.items() == []


def test_doctor_checks_each_path_through_the_firewall(monkeypatch, tmp_path):
    from auren import doctor
    rules = tmp_path / "user.rules"
    monkeypatch.setattr(doctor, "UFW_RULES", rules)
    monkeypatch.setattr(doctor, "_run", lambda cmd: (0, "active"))
    rules.write_text("-A ufw-user-input -i tailscale0 -p tcp --dport 8735 -j ACCEPT\n")
    lan = doctor.firewall_check(8735, ["192.168.0.0/24"], tailscale=True)
    assert lan.status == doctor.WARN and "Wi-Fi/LAN" in lan.detail
    assert "from 192.168.0.0/24" in lan.fix and "tailscale0" not in lan.fix
    rules.write_text("-A ufw-user-input -p tcp --dport 8735 -s 10.0.0.0/8 -j ACCEPT\n")     # another subnet
    assert doctor.firewall_check(8735, ["192.168.0.0/24"], tailscale=False).status == doctor.WARN
    rules.write_text("-A ufw-user-input -p tcp --dport 8735 -j ACCEPT\n")                    # from anywhere
    assert doctor.firewall_check(8735, ["192.168.0.0/24"], tailscale=True).status == doctor.OK


def test_phone_pair_refuses_a_dead_daemons_status(monkeypatch, capsys):
    """A daemon that died left on: true behind: no QR code for a server that isn't there."""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr("auren.settings.current", lambda: {"phone.enabled": "auto"})
    monkeypatch.setattr(phone, "SERVE_WAIT", 0.1)
    monkeypatch.setattr(phone, "status", lambda: {"on": True, "port": 8735, "fp": "ab" * 32, "pid": 2**22 + 7,
                                                  "addrs": [{"ip": "192.168.1.5", "via": "lan", "ok": True}]})
    assert phone.main(["pair", "--no-wait", "--no-qr"]) == 1
    out = capsys.readouterr()
    assert "auren://" not in out.out and "daemon isn't running" in out.err and not phone.pairing_open()


def test_a_phone_starts_a_fresh_conversation_and_sets_the_brain(server):
    """The bar panel's Fresh, Who answers and Effort, from the phone: the same daemon commands."""
    client, d, _ = server
    _, token = _paired()
    sent, forgot = [], []

    async def command(line):
        sent.append(line)
        name, value = line.split(" ", 1)
        return line if value != "nope" else f"usage: {name} …"

    async def forget(say=True, turn=None):
        forgot.append(say)

    d.command, d.forget = command, forget
    with client.websocket_connect("/v1/ws", headers=_auth(token)) as ws:
        ws.receive_json()
        ws.send_json({"type": "forget", "id": "f1"})
        assert ws.receive_json() == {"type": "ack", "id": "f1", "status": "ok"}
        for i, (name, value) in enumerate([("brain", "codex"), ("effort", "high"), ("codex-effort", "minimal")]):
            ws.send_json({"type": "setting", "id": f"s{i}", "name": name, "value": value})
            assert ws.receive_json() == {"type": "ack", "id": f"s{i}", "status": "ok"}
        ws.send_json({"type": "setting", "id": "bad", "name": "effort", "value": "nope"})
        assert ws.receive_json()["status"] == "error: usage: effort …"
        # Not safety (a lost phone can't turn off the questions), nor any other command, nor a second word.
        for i, (name, value) in enumerate([("safety", "never"), ("quit", "now"), ("brain", "codex; quit"), ("brain", "")]):
            ws.send_json({"type": "setting", "id": f"x{i}", "name": name, "value": value})
            assert ws.receive_json()["status"].startswith("error: can't set")
    assert forgot == [False]
    assert sent == ["brain codex", "effort high", "codex-effort minimal", "effort nope"]


def test_the_state_the_phone_gets_has_the_brain_settings():
    phone_server.STATE_FILE.write_text(json.dumps({"state": "idle", "mode": "auto", "brain": "claude", "effort": "low",
                                                   "codexEffort": "low", "codexModel": "gpt-6-luna", "pid": 1}))
    snap = phone_server.Hub(_Daemon()).snapshot()
    assert {k: snap[k] for k in ("mode", "brain", "effort", "codexEffort", "codexModel")} == {
        "mode": "auto", "brain": "claude", "effort": "low", "codexEffort": "low", "codexModel": "gpt-6-luna"}
    assert "pid" not in snap


def test_the_status_lists_the_phones_connected_now(server):
    """The bar panel shows which phone is connected, and over which path."""
    client, _, _ = server
    dev, token = _paired("Pixel")
    phone_server._write_status(True, 8735, [{"ip": "192.168.1.5", "via": "lan", "ok": True}], "fp")
    assert phone.status()["connected"] == []
    with client.websocket_connect("/v1/ws", headers=_auth(token)) as ws:
        ws.receive_json()
        assert phone.status()["connected"] == [{"id": dev["id"], "name": "Pixel", "via": "lan"}]
    assert phone.status()["connected"] == []
    phone_server._write_status(False, 8735, why="the phone server stopped")
    assert phone.status()["connected"] == []


def test_doctor_sees_a_rule_for_every_port_and_tailscales_own(monkeypatch, tmp_path):
    """ufw allow from 192.168.31.0/24 opens every port to the LAN; Tailscale's own rules let tailscale0 in."""
    from auren import doctor
    rules = tmp_path / "user.rules"
    monkeypatch.setattr(doctor, "UFW_RULES", rules)
    prefs = {"NetfilterMode": 2}
    monkeypatch.setattr(doctor, "_run", lambda cmd: (0, json.dumps(prefs)) if cmd[1:] == ["debug", "prefs"] else (0, "active"))
    rules.write_text("-A ufw-user-input -s 192.168.31.0/24 -j ACCEPT\n")
    assert doctor.firewall_check(8735, ["192.168.31.0/24"], tailscale=True).status == doctor.OK
    for other in ("-A ufw-user-input -p udp -s 192.168.31.0/24 -j ACCEPT",           # UDP only
                  "-A ufw-user-input -p tcp --dport 22 -s 192.168.31.0/24 -j ACCEPT",  # another port
                  "-A ufw-user-input -p udp -d 172.17.0.1 --dport 53 -s 192.168.0.0/16 -j ACCEPT"):
        rules.write_text(other + "\n")
        assert doctor.firewall_check(8735, ["192.168.31.0/24"], tailscale=True).status == doctor.WARN
    rules.write_text("-A ufw-user-input -p tcp -m multiport --dports 8000,8735 -j ACCEPT\n")
    assert doctor.firewall_check(8735, ["192.168.31.0/24"], tailscale=True).status == doctor.OK
    prefs["NetfilterMode"] = 1                                       # nodivert: ufw decides for tailscale0 too
    rules.write_text("-A ufw-user-input -s 192.168.31.0/24 -j ACCEPT\n")
    ts = doctor.firewall_check(8735, ["192.168.31.0/24"], tailscale=True)
    assert ts.status == doctor.WARN and "Tailscale" in ts.detail and "tailscale0" in ts.fix


def test_pair_json_gives_the_bar_panel_a_qr_code_then_the_phone(monkeypatch, capsys):
    from urllib.parse import parse_qs, urlparse
    monkeypatch.setattr(phone, "_serving", lambda since, wait=None: {
        "on": True, "port": 8735, "fp": "ab" * 32, "pid": os.getpid(), "addrs": [
            {"ip": "192.168.1.20", "via": "lan", "ok": True}], "missing": {"tailscale": "Tailscale is off or logged out"}})
    seen = {}

    def phone_scans(_):                    # while it waits: the panel shows the PNG, the phone pairs with its code
        if "line" not in seen:
            seen["line"] = json.loads(capsys.readouterr().out)
            seen["png"] = Path(seen["line"]["qr"]).read_bytes()
            phone.pair(parse_qs(urlparse(seen["line"]["uri"]).query)["code"][0], "Pixel")
    monkeypatch.setattr(phone.time, "sleep", phone_scans)
    newer = phone.pair_qr_file()                       # another pairing's QR code: a late cleanup must leave it
    newer.write_bytes(b"newer")
    assert phone.main(["pair", "--json"]) == 0
    line = seen["line"]
    assert phone.is_pair_qr(line["qr"]) and Path(line["qr"]) != newer
    assert line["where"] == [{"ip": "192.168.1.20", "via": "lan"}]
    assert "Tailscale is off on this PC" in line["warn"] and seen["png"].startswith(b"\x89PNG")
    assert json.loads(capsys.readouterr().out)["paired"]["name"] == "Pixel"
    assert not Path(line["qr"]).exists() and newer.read_bytes() == b"newer"   # only its own is gone


def test_pair_json_says_why_it_cant(monkeypatch, capsys):
    monkeypatch.setattr(phone, "SERVE_WAIT", 0.1)
    assert phone.main(["pair", "--json"]) == 1
    assert "isn't running" in json.loads(capsys.readouterr().out)["error"] and not phone.pairing_open()


def test_the_pc_remembers_its_tailscale_address_for_while_tailscale_is_off(monkeypatch):
    """Paired on the Wi-Fi with Tailscale off, a phone used to know only the Wi-Fi's address, so with the
    phone on mobile data it couldn't find the PC even once Tailscale was on (only pairing again helped)."""
    lan = [{"ip": "192.168.1.20", "via": "lan"}]
    assert phone.known_tailscale() is None and phone.reach(lan) == lan          # never up here: nothing to add
    monkeypatch.setattr(phone, "tailscale_ip", lambda: ("100.92.1.2", ""))
    monkeypatch.setattr(phone, "lan_addresses", lambda: (["192.168.1.20"], ""))
    phone.addresses()                                                           # the server sees Tailscale up
    assert phone.known_tailscale() == "100.92.1.2"
    up = [{"ip": "100.92.1.2", "via": "tailscale"}] + lan
    assert phone.reach(up) == up                                                # up: only where it listens
    assert phone.reach(lan) == lan + [{"ip": "100.92.1.2", "via": "tailscale", "later": True}]
    monkeypatch.setattr(phone, "tailscale_ip", lambda: ("100.92.7.7", ""))       # left and rejoined the tailnet
    phone.addresses()
    assert phone.reach(lan)[-1]["ip"] == "100.92.7.7"
    phone.TAILSCALE_SEEN.write_text('{"ip": "8.8.8.8"}')                        # never a non-tailnet address
    assert phone.known_tailscale() is None and phone.reach(lan) == lan
    phone.TAILSCALE_SEEN.write_text("not json")
    assert phone.known_tailscale() is None


def test_pairing_with_tailscale_off_still_gives_the_phone_the_tailscale_address(monkeypatch, capsys):
    from urllib.parse import parse_qs, urlparse
    monkeypatch.setattr(phone, "_serving", lambda since, wait=None: {
        "on": True, "port": 8735, "fp": "ab" * 32, "pid": os.getpid(), "addrs": [
            {"ip": "192.168.1.20", "via": "lan", "ok": True}], "missing": {"tailscale": "Tailscale is off or logged out"}})
    monkeypatch.setattr(phone.time, "sleep", lambda _: (_ for _ in ()).throw(KeyboardInterrupt))
    phone.remember_tailscale("100.92.1.2")
    assert phone.main(["pair", "--json"]) == 130                                 # cancelled while it waits
    line = json.loads(capsys.readouterr().out.splitlines()[0])
    assert parse_qs(urlparse(line["uri"]).query)["hosts"] == ["192.168.1.20,100.92.1.2"]
    assert "still carries its Tailscale address" in line["warn"] and "pair again" not in line["warn"]
    assert line["where"] == [{"ip": "192.168.1.20", "via": "lan"}]              # where it listens now: Wi-Fi only


def test_a_hello_gives_the_phone_the_remembered_tailscale_address(server):
    client, _, hub = server
    phone.remember_tailscale("100.92.1.2")
    hub.addrs, hub.fp = [{"ip": "192.168.1.20", "via": "lan"}], "ab" * 32
    addrs = client.get("/v1/hello").json()["addrs"]
    assert [a["ip"] for a in addrs] == ["192.168.1.20", "100.92.1.2"] and addrs[1]["later"] is True


def test_get_the_app_links_to_this_versions_apk(monkeypatch, capsys):
    """The panel's Get the app: a QR code the phone's camera opens, downloading the app of this release."""
    url, v = phone.app_link("0.1.7")
    assert url == "https://github.com/kvm404/Auren/releases/download/v0.1.7/auren-phone-0.1.7.apk" and v == "0.1.7"
    for dev in ("0.1.7.dev3", "", "0.2.0rc1"):                       # no APK of its own: the newest release
        assert phone.app_link(dev) == ("https://github.com/kvm404/Auren/releases/latest", "")
    monkeypatch.setattr(phone, "app_link", lambda: ("https://example.org/auren-phone-9.9.9.apk", "9.9.9"))
    assert phone.main(["app", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"url": "https://example.org/auren-phone-9.9.9.apk", "qr": str(phone.APP_QR), "version": "9.9.9"}
    assert phone.APP_QR.read_bytes().startswith(b"\x89PNG")
    assert phone.main(["app"]) == 0 and "auren-phone-9.9.9.apk" in capsys.readouterr().out


def test_an_idle_server_still_keeps_the_tailscale_address(monkeypatch):
    """No phone paired, so nothing listens: it still notes the Tailscale address, so turning Tailscale off and
    then pairing on the Wi-Fi gives the phone it."""
    monkeypatch.setattr(phone_server, "IDLE", 0.02)
    monkeypatch.setattr(phone, "tailscale_ip", lambda: ("100.92.1.2", ""))

    async def go():
        task = asyncio.create_task(phone_server.supervise(_Daemon()))
        try:
            await _until(lambda: phone.known_tailscale() == "100.92.1.2")
            return phone.status()
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    assert asyncio.run(go()).get("on") is not True


def test_a_stopped_tailscale_isnt_listened_on_but_its_address_is_kept(monkeypatch):
    """`tailscale ip` prints the address while Tailscale is stopped too, so the server tried to listen on it
    (and failed, blaming the port). The status's BackendState says whether it runs."""
    import subprocess
    status = {}
    monkeypatch.setattr(phone.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(phone.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 0, stdout=json.dumps(status), stderr=""))
    status.update(BackendState="Stopped", TailscaleIPs=["100.120.250.39", "fd7a:115c:a1e0::4a39:fa27"])
    ip, why = REAL_TAILSCALE_IP()
    assert ip is None and why == "Tailscale is off: tailscale up"
    assert phone.known_tailscale() == "100.120.250.39"                 # the same address once it's up
    status.update(BackendState="Running")
    assert REAL_TAILSCALE_IP() == ("100.120.250.39", "")
    status.clear()
    status.update(BackendState="NeedsLogin", TailscaleIPs=None)
    assert REAL_TAILSCALE_IP()[1].startswith("Tailscale is logged out")
    monkeypatch.setattr(phone.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "failed to connect"))
    assert "failed to connect" in REAL_TAILSCALE_IP()[1]


def test_cancelling_a_pairing_leaves_a_newer_one_alone():
    """The panel's pairing cancelled after a terminal opened another: the terminal's code still works."""
    old, _ = phone.start_pairing()
    new, _ = phone.start_pairing()
    phone.end_pairing(old)
    assert phone.pairing_open()
    phone.end_pairing(new)
    assert not phone.pairing_open()


def test_the_firewall_check_counts_only_rules_that_let_the_phone_in(monkeypatch, tmp_path):
    from auren import doctor
    rules = tmp_path / "user.rules"
    monkeypatch.setattr(doctor, "UFW_RULES", rules)
    monkeypatch.setattr(doctor, "_run", lambda cmd: (0, "active"))
    lan = ["192.168.31.0/24"]
    for line, ok in [("-A ufw-user-input -s 192.168.31.0/24 -j ACCEPT", True),
                     ("-A ufw-user-input -p tcp --dport 8735 -s 192.168.0.0/16 -j ACCEPT", True),
                     ("-A ufw-user-input -p gre -j ACCEPT", False),             # another protocol
                     ("-A ufw-user-input -p udp --dport 8735 -j ACCEPT", False),
                     ("-A ufw-user-input -p tcp --sport 22 -j ACCEPT", False),  # only from a source port
                     ("-A ufw-user-input -p tcp -d 10.0.0.5 -j ACCEPT", False)]:
        rules.write_text(line + "\n")
        assert (doctor.firewall_check(8735, lan, tailscale=False).status == doctor.OK) is ok, line


def test_the_firewalls_list_of_apps_is_read_defensively():
    from auren.mac import doctor as mac_doctor
    assert mac_doctor.listed_apps(LISTAPPS.format(python="Block")) == {"/Applications/Spotify.app": "allowed",
                                                                        "/u/python3.13": "blocked"}
    assert mac_doctor.listed_apps("ALF: total number of apps = 0") == {}
    assert mac_doctor.listed_apps("") is None and mac_doctor.listed_apps("python3.13 allowed") is None
    assert mac_doctor.listed_apps("1 : /u/python3.13\n  ( something else )") == {"/u/python3.13": ""}


def test_without_networksetup_a_mac_keeps_only_en_interfaces(monkeypatch):
    """A failed or empty hardware list never widens what's listened on: a VirtualBox host-only network
    (vboxnet0) or an interface with a name no list knows is dropped; en<N> is kept."""
    from auren.mac import phone as mac_phone
    extra = ("vboxnet0: flags=8843<UP,BROADCAST,RUNNING,SIMPLEX,MULTICAST> mtu 1500\n"
             "\tinet 192.168.56.1 netmask 0xffffff00 broadcast 192.168.56.255\n"
             "foo0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500\n"
             "\tinet 192.168.77.1 netmask 0xffffff00 broadcast 192.168.77.255\n")
    links = mac_phone.parse_ifconfig(IFCONFIG + extra)
    for hardware in (None, set()):
        assert mac_phone.pick_lan(links, hardware) == ["192.168.1.23", "10.20.30.40"]
    assert mac_phone.hardware_ports("Hardware Port: Thunderbolt Bridge\nDevice: bridge0\n") == set()
    assert mac_phone.hardware_ports(None) is None
    answers = {mac_phone.IFCONFIG: IFCONFIG + extra, mac_phone.NETWORKSETUP: "VLAN Configurations\n"}
    monkeypatch.setattr(mac_phone, "_run", lambda cmd: answers.get(cmd[0]))
    assert mac_phone.lan_addresses() == (["192.168.1.23", "10.20.30.40"], "")
    assert mac_phone.pick_lan(links, {"foo0", "en0"}) == ["192.168.1.23", "192.168.77.1"]   # listed: trusted


# --- letting phones through the firewall ---------------------------------------------------------------------

def _ufw(monkeypatch, tmp_path, rules: str, netfilter: int = 2):
    from auren import doctor
    path = tmp_path / "user.rules"
    path.write_text(rules)
    monkeypatch.setattr(doctor, "UFW_RULES", path)
    monkeypatch.setattr(doctor, "_run", lambda cmd: (0, json.dumps({"NetfilterMode": netfilter}))
                        if cmd[1:] == ["debug", "prefs"] else (0, "active"))
    monkeypatch.setattr(phone.sys, "platform", "linux")
    return path


LAN = [{"ip": "192.168.1.20", "via": "lan", "ok": True}]
OMARCHY_DEFAULT = "-A ufw-user-input -p tcp --dport 53317 -j ACCEPT\n"       # LocalSend only


def test_pairing_says_when_the_firewall_keeps_phones_out(monkeypatch, tmp_path, capsys):
    """Omarchy's ufw opens only LocalSend: a phone on the Wi-Fi can't reach the PC, and pairing used to say
    nothing about it (only auren doctor did)."""
    _ufw(monkeypatch, tmp_path, OMARCHY_DEFAULT)
    monkeypatch.setattr(phone, "_serving", lambda since, wait=None: {
        "on": True, "port": 8735, "fp": "ab" * 32, "pid": os.getpid(), "addrs": LAN, "missing": {}})
    monkeypatch.setattr(phone.time, "sleep", lambda _: (_ for _ in ()).throw(KeyboardInterrupt))
    assert phone.main(["pair", "--json"]) == 130
    line = json.loads(capsys.readouterr().out.splitlines()[0])
    assert "keeps phones out on this Wi-Fi" in line["firewall"] and line["can_allow"] is True
    assert phone.main(["pair", "--no-qr"]) == 130
    out = capsys.readouterr().out
    assert out.index("auren phone allow") < out.index("auren://pair")      # before the code, which can't work yet


def test_pairing_offers_no_allow_when_only_a_deny_rule_blocks(monkeypatch, tmp_path, capsys):
    _ufw(monkeypatch, tmp_path, "-A ufw-user-input -p tcp --dport 8735 -j DROP\n"
         "-A ufw-user-input -p tcp --dport 8735 -j ACCEPT\n")
    monkeypatch.setattr(phone, "_serving", lambda since, wait=None: {
        "on": True, "port": 8735, "fp": "ab" * 32, "pid": os.getpid(), "addrs": LAN, "missing": {}})
    monkeypatch.setattr(phone.time, "sleep", lambda _: (_ for _ in ()).throw(KeyboardInterrupt))
    assert phone.main(["pair", "--json"]) == 130
    line = json.loads(capsys.readouterr().out.splitlines()[0])
    assert "deny rule" in line["firewall"] and line["can_allow"] is False


def test_the_firewall_check_names_only_the_blocked_paths(monkeypatch, tmp_path):
    rules = _ufw(monkeypatch, tmp_path, OMARCHY_DEFAULT)
    ts = [{"ip": "100.92.1.2", "via": "tailscale"}]
    fw = phone.firewall(8735, LAN + ts)              # Tailscale's own rules let tailscale0 in: only the Wi-Fi
    assert fw["cmds"] == [["ufw", "allow", "from", "192.168.1.0/24", "to", "any", "port", "8735", "proto", "tcp",
                           "comment", "auren phone"]]
    assert "Tailscale" not in fw["why"]
    _ufw(monkeypatch, tmp_path, OMARCHY_DEFAULT, netfilter=1)                 # ufw decides for tailscale0 too
    fw = phone.firewall(8735, LAN + ts)
    assert len(fw["cmds"]) == 2 and fw["cmds"][1][:5] == ["ufw", "allow", "in", "on", "tailscale0"]
    assert "on this Wi-Fi or over Tailscale" in fw["why"]
    rules.write_text("-A ufw-user-input -s 192.168.1.0/24 -j ACCEPT\n")       # a rule for the whole LAN
    assert phone.firewall(8735, LAN) == {}
    rules.write_text(OMARCHY_DEFAULT)
    monkeypatch.setattr(phone.sys, "platform", "darwin")                       # macOS asks by itself
    assert phone.firewall(8735, LAN) == {}


def test_allow_runs_ufw_through_pkexec_and_says_why_not(monkeypatch):
    import subprocess
    ran = []

    def run(cmd, **_):
        ran.append(cmd)
        return subprocess.CompletedProcess(cmd, answer[0], "", answer[1])
    monkeypatch.setattr(phone.subprocess, "run", run)
    monkeypatch.setattr(phone.shutil, "which", lambda name: f"/home/me/.local/bin/{name}")   # never from PATH
    monkeypatch.setattr(phone.os, "access", lambda path, mode: path in ("/usr/bin/pkexec", "/usr/bin/ufw"))
    cmds = [["ufw", "allow", "from", "192.168.0.0/16", "to", "any", "port", "8735", "proto", "tcp",
             "comment", "auren phone"]]
    answer = (0, "")
    assert phone.allow(cmds) == ""
    assert ran == [["/usr/bin/pkexec", "/usr/bin/ufw", *cmds[0][1:]]]       # one argv, no shell
    answer = (126, "Error executing command as another user: Request dismissed")
    assert "closed" in phone.allow(cmds)
    answer = (127, "Error executing command as another user: Not authorized")
    assert "refused" in phone.allow(cmds)
    answer = (127, "Error executing command as another user: No authentication agent found.")
    assert "sudo" in phone.allow(cmds)
    answer = (127, "Cannot run program /usr/bin/ufw: No such file or directory")
    assert phone.allow(cmds) == "pkexec failed: Cannot run program /usr/bin/ufw: No such file or directory"
    answer = (1, "ERROR: Bad port")
    assert phone.allow(cmds) == "ufw failed: ERROR: Bad port"
    monkeypatch.setattr(phone.os, "access", lambda path, mode: path == "/usr/bin/ufw")
    assert "pkexec isn't installed" in phone.allow(cmds)


def test_auren_phone_allow_opens_the_port_and_checks_again(monkeypatch, tmp_path, capsys):
    rules = _ufw(monkeypatch, tmp_path, OMARCHY_DEFAULT)
    monkeypatch.setattr(phone, "addresses", lambda lan=True: ([("192.168.1.20", "lan")], {}))
    asked = []

    def ufw_adds_the_rule(cmds):
        asked.append(cmds)
        rules.write_text(OMARCHY_DEFAULT + "-A ufw-user-input -p tcp --dport 8735 -s 192.168.0.0/16 -j ACCEPT\n")
        return ""
    monkeypatch.setattr(phone, "allow", ufw_adds_the_rule)
    assert phone.main(["allow", "--json"]) == 0 and json.loads(capsys.readouterr().out) == {"ok": True}
    assert len(asked) == 1
    assert phone.main(["allow"]) == 0 and "already lets phones in" in capsys.readouterr().out
    assert len(asked) == 1                                                     # nothing to open: no password asked
    rules.write_text(OMARCHY_DEFAULT)
    monkeypatch.setattr(phone, "allow", lambda cmds: "Not allowed: the password prompt was closed or refused.")
    assert phone.main(["allow", "--json"]) == 1
    assert "refused" in json.loads(capsys.readouterr().out)["error"]
    monkeypatch.setattr(phone, "allow", lambda cmds: "")                     # ran, yet ufw still blocks
    assert phone.main(["allow", "--json"]) == 1
    assert "still keeps phones out" in json.loads(capsys.readouterr().out)["error"]


def test_the_firewall_check_follows_ufws_first_match(monkeypatch, tmp_path):
    """ufw takes the first rule that matches: an allow added after a deny never counts."""
    from auren import doctor
    rules = _ufw(monkeypatch, tmp_path, "-A ufw-user-input -p tcp --dport 8735 -j DROP\n"
                 "-A ufw-user-input -p tcp --dport 8735 -s 192.168.1.0/24 -j ACCEPT\n")
    gaps = doctor.ufw_gaps(8735, ["192.168.1.0/24"], tailscale=False)
    assert gaps == {"blocked": ["Wi-Fi/LAN"], "denied": ["Wi-Fi/LAN"], "cmds": []}
    check = doctor.firewall_check(8735, ["192.168.1.0/24"], tailscale=False)
    assert check.status == doctor.WARN and "ufw status numbered" in check.fix and "auren phone allow" not in check.fix
    fw = phone.firewall(8735, LAN)
    assert fw["cmds"] == [] and "deny rule" in fw["why"]
    rules.write_text("-A ufw-user-input -p tcp --dport 8735 -s 192.168.1.0/24 -j ACCEPT\n"     # the allow first
                     "-A ufw-user-input -p tcp --dport 8735 -j DROP\n")
    assert phone.firewall(8735, LAN) == {}
    rules.write_text("-A ufw-user-input -p tcp --dport 8735 -s 192.168.1.66 -j REJECT\n"      # one phone's address
                     "-A ufw-user-input -p tcp --dport 8735 -j ACCEPT\n")
    assert doctor.ufw_gaps(8735, ["192.168.1.0/24"], tailscale=False)["denied"] == ["Wi-Fi/LAN"]


@pytest.mark.parametrize("rule, covered", [
    ("-A ufw-user-input -p tcp --dport 8700:8800 -j ACCEPT", True),                 # a range
    ("-A ufw-user-input -p tcp -m multiport --dports 22,8700:8800 -j ACCEPT", True),
    ("-A ufw-user-input -p tcp --dport 8700:8734 -j ACCEPT", False),
    ("-A ufw-user-input -p tcp --dport 8735 -s 192.168.1.20 -j ACCEPT", False),     # only the PC's own address
    ("-A ufw-user-input -p tcp --dport 8735 -s 192.168.1.0/25 -j ACCEPT", False),   # half the subnet
    ("-A ufw-user-input -i wlan0 -p tcp --dport 8735 -j ACCEPT", False),            # an interface it can't tell
])
def test_the_firewall_check_counts_a_rule_only_for_all_of_the_subnet(monkeypatch, tmp_path, rule, covered):
    from auren import doctor
    _ufw(monkeypatch, tmp_path, rule + "\n")
    assert (doctor.ufw_gaps(8735, ["192.168.1.0/24"], tailscale=False)["blocked"] == []) is covered


def test_the_firewall_check_takes_each_lan_and_tailscale_separately(monkeypatch, tmp_path):
    from auren import doctor
    _ufw(monkeypatch, tmp_path, "-A ufw-user-input -s 192.168.1.0/24 -j ACCEPT\n"
         "-A ufw-user-input -i tailscale0 -p tcp --dport 8735 -s 100.101.102.103 -j ACCEPT\n", netfilter=1)
    gaps = doctor.ufw_gaps(8735, ["10.0.0.0/24", "192.168.1.0/24"], tailscale=True)
    assert gaps["blocked"] == ["Wi-Fi/LAN", "Tailscale"]                    # one tailnet address isn't the tailnet
    assert [c[c.index("from") + 1] for c in gaps["cmds"]] == ["10.0.0.0/24", "100.64.0.0/10"]
    assert gaps["cmds"][1][:7] == ["ufw", "allow", "in", "on", "tailscale0", "from", "100.64.0.0/10"]


def test_a_firewall_it_cant_read_isnt_called_open(monkeypatch, tmp_path, capsys):
    """ufw on, its rules unreadable: neither pairing nor auren phone allow says phones can get in."""
    from auren import doctor
    rules = _ufw(monkeypatch, tmp_path, OMARCHY_DEFAULT)
    monkeypatch.setattr(type(rules), "read_text", lambda self, *a, **k: (_ for _ in ()).throw(PermissionError(13, "Permission denied")))
    with pytest.raises(OSError):
        doctor.ufw_gaps(8735, ["192.168.1.0/24"], tailscale=False)
    assert doctor.firewall_check(8735, ["192.168.1.0/24"], tailscale=False).status == doctor.WARN
    assert "couldn't be read" in phone.firewall(8735, LAN)["unknown"]
    monkeypatch.setattr(phone, "addresses", lambda lan=True: ([("192.168.1.20", "lan")], {}))
    monkeypatch.setattr(phone, "allow", lambda cmds: pytest.fail("nothing to run"))
    assert phone.main(["allow", "--json"]) == 1
    assert "couldn't be read" in json.loads(capsys.readouterr().out)["error"]
    monkeypatch.setattr(doctor, "_run", lambda cmd: (3, "inactive"))           # unreadable, ufw off: no firewall
    assert doctor.ufw_gaps(8735, ["192.168.1.0/24"], tailscale=False) is None


def test_lan_networks_use_the_interfaces_prefix(monkeypatch):
    import subprocess
    out = json.dumps([{"ifname": "wlan0", "addr_info": [{"local": "192.168.31.214", "prefixlen": 24}]},
                      {"ifname": "eth0", "addr_info": [{"local": "10.1.2.3", "prefixlen": 16}]}])
    monkeypatch.setattr(phone.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, out, ""))
    assert REAL_LAN_NETWORKS(["192.168.31.214", "10.1.2.3", "172.16.5.9"]) == [
        "10.1.0.0/16", "172.16.5.0/24", "192.168.31.0/24"]                   # unknown: a /24


# --- API v1 extensions: caps, a turn's steps, the desk, memory, routines, history --------------------------

def test_hello_names_the_caps_and_the_conversation(server):
    client, d, hub = server
    _, token = _paired()
    d.session_id = "abc123"
    phone_server.STATE_FILE.write_text(json.dumps({"state": "idle", "blindfold": False, "proactivePaused": None,
                                                   "memoryEnabled": True, "sessionId": "old", "safety": "ask"}))
    with client.websocket_connect("/v1/ws", headers=_auth(token)) as ws:
        hello = ws.receive_json()
    assert hello["caps"] == ["activity", "desk", "memory", "history", "routines", "screen"]
    assert hello["sessionId"] == "abc123"
    st = hello["state"]
    assert st["blindfold"] is False and st["memoryEnabled"] is True and "proactivePaused" in st
    assert st["sessionId"] == "abc123"                           # the daemon's own, not a stale state file's
    # The phone sees Blindfold and safety, and still can't set them.
    assert "blindfold" not in phone_server.SETTINGS and "safety" not in phone_server.SETTINGS


def test_the_daemon_writes_the_conversation_and_memory_into_the_state(tmp_path, monkeypatch):
    from auren import memory
    monkeypatch.setattr(daemon, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(daemon, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(memory, "_state", False)

    class B:
        using_backup, mode = False, "auto"
        primary = backup = type("E", (), {"effort": "low", "model": "m"})()
        backup_until = None

    d = _Harness(tmp_path)
    d.brain, d._blind_result, d._blind_reason, d.loop = B(), None, "", None
    d.session_id = "s1"
    daemon.Daemon.set_state(d, "idle")
    st = json.loads((tmp_path / "state.json").read_text())
    assert st["sessionId"] == "s1" and st["memoryEnabled"] is False and st["blindfold"] is False
    d._fresh()                                                   # a fresh conversation has a new id
    assert d.session_id != "s1" and len(d.session_id) == 12


def test_a_phone_turn_streams_its_steps_to_that_phone_and_tags_its_history(tmp_path, monkeypatch):
    class Steps(_Brain):
        def ask(self, text):
            yield ("tool", "launch_app", {"app": "Spotify"})
            yield ("switch", "Switching to Codex…")
            yield ("tool", "focus_window", {"window": "my password is hunter22"})
            yield ("say", "Done.")

    async def scenario(d):
        d.brain = Steps()
        d.session_id = "sess"
        turn = Turn("phone", "r1", "dev")
        assert d.phone_ask(turn, "play music") == "ok"
        await _until(lambda: d.phone.replies)
        d.brain = Steps()
        await d.command("ask what's up")                 # a desk turn: no steps go to any phone
        await _until(lambda: len(d.history) == 2)

    d = _turns(tmp_path, monkeypatch, scenario)
    steps = d.phone.steps
    assert [(s[1], s[2]) for s in steps] == [("s1", "start"), ("s1", "done"), ("s2", "switch"), ("s3", "start"),
                                             ("s3", "done")]
    assert all(s[0] == "r1" for s in steps)
    assert steps[0][3:] == ("Opening Spotify", "launch_app") and steps[2][3] == "Switching to Codex…"
    assert steps[3][3:] == ("Switching to", "focus_window")         # a secret in the args isn't shown
    phone_rec, desk_rec = d.history
    assert {k: phone_rec[k] for k in ("device", "turnId", "sessionId")} == {"device": "dev", "turnId": "r1",
                                                                             "sessionId": "sess"}
    assert "device" not in desk_rec and "turnId" not in desk_rec


def test_turn_activity_goes_only_to_the_phone_that_asked():
    hub = phone_server.Hub(_Daemon())
    a, a2, b = _conn("phone-a"), _conn("phone-a"), _conn("phone-b")
    hub.conns |= {a, a2, b}
    hub.activity(Turn("phone", "r1", "phone-a"), "s1", "start", "x" * 500, "launch_app")
    hub.activity(Turn("phone", "r1", "phone-a"), "s1", "done", "x", "launch_app")
    got = _drain(a)
    assert [m["type"] for m in got] == ["turn.activity"] * 2 and _drain(b) == [] and len(_drain(a2)) == 2
    first = got[0]
    assert {k: first[k] for k in ("id", "stepId", "phase", "tool")} == {"id": "r1", "stepId": "s1", "phase": "start",
                                                                        "tool": "launch_app"}
    assert len(first["label"]) == 160 and got[1]["seq"] > first["seq"] and first["at"] > 0
    assert not hub.replies                                       # steps aren't kept for a reconnect


@pytest.fixture
def desk(tmp_path, monkeypatch):
    """A PC with herdr jobs, routines and memory, all in temp folders."""
    from auren import config
    from auren.hands import herdr
    routines_dir = tmp_path / "routines"
    routines_dir.mkdir()
    monkeypatch.setattr(config, "ROUTINES_DIR", routines_dir)
    monkeypatch.setattr(herdr, "STATE", tmp_path / "herdr-jobs.json")
    monkeypatch.setattr(phone_server, "HISTORY_FILE", tmp_path / "history.jsonl")
    monkeypatch.setattr(config, "MAC", False)
    return tmp_path


def _ws_request(client, token, msg) -> dict:
    with client.websocket_connect("/v1/ws", headers=_auth(token)) as ws:
        ws.receive_json()
        ws.send_json(msg)
        return ws.receive_json()


def test_the_desk_snapshot_has_jobs_reminders_routines_and_memory(server, desk, monkeypatch):
    import datetime as dt

    from auren import memory
    from auren.hands import herdr
    from auren.proactive import events, scheduler
    client, d, _ = server
    _, token = _paired()
    d.settings = {"memory.extract": True, "proactive.briefing": False}
    herdr.STATE.write_text(json.dumps({
        "review": {"name": "review", "tab_id": "t1", "pane_id": "p1", "cwd": "/home/u/code/auren", "kind": "claude",
                   "started": 200.0},
        "build": {"name": "build", "tab_id": "t2", "pane_id": "p2", "cwd": "/home/u/code/app", "kind": None,
                  "started": 100.0},
        "TOKEN=ghp_abcdefghijklmnopqrstuvwxyz0123456789": {"pane_id": "p3", "kind": "codex", "started": 300.0}}))
    monkeypatch.setattr(events, "agent_statuses", lambda: {"p1": "working"})
    (desk / "routines" / "standup.md").write_text("# Morning standup\n\nOpen the PRs and summarize them.\n- step two\n")
    (desk / "routines" / "plain.md").write_text("Just do the thing.\n")
    st = memory.open_store()
    core = st.save("Prefers dark mode", "core")
    st.save("Moved to Berlin", "core", auto=True)
    st.save("hunter22", "secrets", "router")
    st.save("The router password is hunter22", "core")             # holds a secret's value: never shown
    now = dt.datetime.now().astimezone()
    later, sooner = now + dt.timedelta(days=2), now + dt.timedelta(days=1)
    scheduler.remind(st, "Call Sam", later.strftime(scheduler.FORMAT), now)
    scheduler.remind(st, "Pay rent", sooner.strftime(scheduler.FORMAT), now)
    scheduler.remind(st, "Reset hunter22 on the router", sooner.strftime(scheduler.FORMAT), now)
    before = memory.ROOT.joinpath("loops.md").read_text()

    snap = _ws_request(client, token, {"type": "desk.get", "id": "d1"})
    assert snap["type"] == "desk.snapshot" and snap["id"] == "d1" and snap["observedAt"] > 0
    assert snap["state"]["origin"] is None
    assert snap["jobsAvailable"] is True
    assert snap["jobs"] == [
        {"name": "review", "kind": "claude", "status": "working", "startedAt": 200.0, "folder": "auren"},
        {"name": "build", "kind": "command", "status": "unknown", "startedAt": 100.0, "folder": "app"}]
    assert [r["text"] for r in snap["reminders"]] == ["Pay rent", "Call Sam"]
    assert memory.ROOT.joinpath("loops.md").read_text() == before          # read, never marked
    assert snap["routines"] == [
        {"id": "plain", "title": "plain", "summary": "Just do the thing."},
        {"id": "standup", "title": "Morning standup", "summary": "Open the PRs and summarize them."}]
    mem = snap["memory"]
    assert mem["available"] is True and mem["enabled"] is True
    assert "folder" not in mem and "secrets" not in mem
    assert mem["toggles"]["memory.extract"] is True and mem["toggles"]["proactive.briefing"] is False
    assert [f["id"] for f in mem["core"]] and core.id in [f["id"] for f in mem["core"]]
    assert [f["text"] for f in mem["recent"]] == ["Moved to Berlin"]
    assert "hunter22" not in json.dumps(snap)


def test_the_desk_says_when_herdr_cant_be_reached_and_memory_is_off(server, desk, monkeypatch):
    from auren import memory
    from auren.hands import herdr
    from auren.proactive import events
    client, _, _ = server
    _, token = _paired()
    herdr.STATE.write_text(json.dumps({"review": {"pane_id": "p1", "kind": "claude", "started": 1.0}}))

    def gone():
        raise herdr.HerdrError("not_installed", "herdr is not installed")
    monkeypatch.setattr(events, "agent_statuses", gone)
    monkeypatch.setattr(memory, "_state", False)
    snap = _ws_request(client, token, {"type": "desk.get", "id": "d2"})
    assert snap["jobsAvailable"] is False and snap["jobs"][0]["status"] == "unknown"
    assert snap["reminders"] == [] and snap["memory"]["enabled"] is False
    assert snap["memory"]["core"] == [] and snap["memory"]["recent"] == []
    assert not memory.ROOT.exists()                              # memory off: its folder isn't even made


def test_the_desk_on_a_mac_has_no_memory(server, desk, monkeypatch):
    from auren import config
    client, _, _ = server
    _, token = _paired()
    monkeypatch.setattr(config, "MAC", True)
    snap = _ws_request(client, token, {"type": "desk.get", "id": "d3"})
    assert snap["memory"]["available"] is False and snap["memory"]["enabled"] is False
    assert snap["reminders"] == []


def test_memory_changes_from_the_phone_are_the_panels_commands(server, desk):
    client, d, _ = server
    _, token = _paired()
    sent = []

    async def command(line):
        sent.append(line)
        if "nope" in line:
            return "error: no saved fact has the id nope"
        return "done"

    d.command = command
    with client.websocket_connect("/v1/ws", headers=_auth(token)) as ws:
        ws.receive_json()
        for i, msg in enumerate([
                {"type": "memory.pin", "factId": "3f9a2c", "on": True},
                {"type": "memory.pin", "factId": "3f9a2c", "on": False},
                {"type": "memory.delete", "factId": "3f9a2c"},
                {"type": "memory.toggle", "key": "proactive.briefing", "on": False}]):
            ws.send_json({**msg, "id": f"m{i}"})
            assert ws.receive_json() == {"type": "ack", "id": f"m{i}", "status": "ok"}
        ws.send_json({"type": "memory.delete", "id": "m9", "factId": "nope"})
        assert ws.receive_json()["status"] == "error: no saved fact has the id nope"
        # Only a fact id, a known toggle and a real true/false: nothing else reaches the daemon.
        for i, msg in enumerate([
                {"type": "memory.delete", "factId": "abc; quit"}, {"type": "memory.pin", "factId": ""},
                {"type": "memory.pin", "factId": "abc", "on": "false"},
                {"type": "memory.toggle", "key": "memory.enabled", "on": False},
                {"type": "memory.toggle", "key": "safety", "on": False},
                {"type": "memory.toggle", "key": "memory.extract", "on": 1}]):
            ws.send_json({**msg, "id": f"x{i}"})
            assert ws.receive_json()["status"].startswith("error:")
        ws.send_json({"type": "memory.delete", "id": "m2", "factId": "3f9a2c"})       # a resend runs once
        assert ws.receive_json()["duplicate"] is True
    assert sent == ["memory pin 3f9a2c", "memory unpin 3f9a2c", "memory delete 3f9a2c",
                    "memory set proactive.briefing off", "memory delete nope"]


def test_memory_changes_are_refused_with_memory_off_or_on_a_mac(server, desk, monkeypatch, tmp_path):
    """Through the daemon's real `memory` command: the Memory page's own refusals."""
    from auren import config, memory
    client, d, _ = server
    _, token = _paired()
    d.settings = {}
    d._memory_page = daemon.Daemon._memory_page.__get__(d)
    d.command = daemon.Daemon.command.__get__(d)
    d._sent_by_itself, d.listening, d.MEMORY_USAGE = float("-inf"), None, "usage"
    monkeypatch.setattr(memory, "_state", False)
    ack = _ws_request(client, token, {"type": "memory.pin", "id": "p1", "factId": "abc123"})
    assert ack["status"] == "error: memory is off"
    monkeypatch.setattr(config, "MAC", True)
    for i, msg in enumerate([{"type": "memory.delete", "factId": "abc123"},
                             {"type": "memory.toggle", "key": "memory.extract", "on": False}]):
        ack = _ws_request(client, token, {**msg, "id": f"q{i}"})
        assert ack["status"] == f"error: {memory.UNAVAILABLE}"


def test_a_routine_runs_as_a_phone_turn(server, desk):
    client, d, _ = server
    _, token = _paired()
    (desk / "routines" / "standup.md").write_text("# Morning standup\nOpen the PRs.\n")
    (desk / "secret.md").write_text("# Outside\n")
    ack = _ws_request(client, token, {"type": "routine.run", "id": "r1", "routine": "standup"})
    assert ack == {"type": "ack", "id": "r1", "status": "ok"}
    assert d.asked == [("r1", 'Run the routine "Morning standup" (standup.md).', "phone")]
    assert _ws_request(client, token, {"type": "routine.run", "id": "r1", "routine": "standup"})["duplicate"] is True
    for i, stem in enumerate(["../secret", "..", "standup/../standup", "/etc/passwd", "missing", "", "standup.md",
                              "standup\x00"]):
        ack = _ws_request(client, token, {"type": "routine.run", "id": f"bad{i}", "routine": stem})
        assert ack["status"] == "error: no such routine", stem
    assert len(d.asked) == 1


def test_a_routine_is_busy_like_an_ask_and_refused_in_blindfold(server, desk):
    client, d, _ = server
    _, token = _paired()
    (desk / "routines" / "standup.md").write_text("Open the PRs.\n")
    d.busy = True
    with client.websocket_connect("/v1/ws", headers=_auth(token)) as ws:
        ws.receive_json()
        ws.send_json({"type": "routine.run", "id": "r2", "routine": "standup"})
        assert ws.receive_json() == {"type": "busy", "id": "r2", "owner": "desk"}
        assert ws.receive_json()["status"] == "busy"
    d.busy = False
    d.tools = type("T", (), {"blindfold": True})()
    ack = _ws_request(client, token, {"type": "routine.run", "id": "r3", "routine": "standup"})
    assert ack["status"].startswith("error: Blindfold is on") and d.asked == []


def test_history_gives_each_phone_its_own_exchanges_without_secrets(server, desk):
    from auren import memory
    client, d, _ = server
    dev, token = _paired()
    other, _ = _paired("Tablet")
    d.session_id = "now"
    memory.open_store().save("hunter22", "secrets", "router")
    rows = [
        {"at": 1.0, "source": "phone", "transcript": "first", "reply": "one", "tools": [], "brain": "claude",
         "think_s": 1.5, "device": dev["id"], "turnId": "a1", "sessionId": "old"},
        {"at": 2.0, "source": "voice", "transcript": "from the desk", "reply": "desk", "tools": []},
        {"at": 3.0, "source": "phone", "transcript": "other phone", "reply": "x", "device": other["id"],
         "turnId": "b1"},
        {"at": 4.0, "source": "phone", "transcript": "what's my router password", "reply": "It's hunter22.",
         "device": dev["id"], "turnId": "a2"},
        {"at": 5.0, "source": "phone", "transcript": "save my key", "reply": "Saved.", "tools": ["memory_secret"],
         "device": dev["id"], "turnId": "a3"},
        {"at": 6.0, "source": "phone", "transcript": "second", "reply": "two", "tools": ["launch_app"],
         "brain": "codex", "think_s": 2.0, "device": dev["id"], "turnId": "a4", "sessionId": "now"},
        {"at": 7.0, "source": "phone", "transcript": "third", "reply": "three", "device": dev["id"], "turnId": "a5"}]
    phone_server.HISTORY_FILE.write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n")
    page = _ws_request(client, token, {"type": "history.get", "id": "h1", "limit": 2})
    assert page["type"] == "history.page" and page["id"] == "h1" and page["sessionId"] == "now"
    assert [i["id"] for i in page["items"]] == ["a4", "a5"]                # the newest, oldest first
    assert page["items"][0] == {"id": "a4", "at": 6.0, "transcript": "second", "reply": "two",
                                "tools": ["launch_app"], "brain": "codex", "thinkS": 2.0, "sessionId": "now"}
    page = _ws_request(client, token, {"type": "history.get", "id": "h2", "limit": 500})
    assert [i["id"] for i in page["items"]] == ["a1", "a4", "a5"]
    assert "hunter22" not in json.dumps(page)
    page = _ws_request(client, token, {"type": "history.get", "id": "h3", "limit": "lots"})
    assert len(page["items"]) == 3


def test_history_with_no_file_is_empty(server, desk):
    client, _, _ = server
    _, token = _paired()
    assert _ws_request(client, token, {"type": "history.get", "id": "h1"})["items"] == []


def test_review_pass1_security_and_lifecycle_fixes(server, desk, monkeypatch, tmp_path):
    from auren import memory
    from auren.hands import herdr
    from auren.proactive import events
    client, d, hub = server
    dev, token = _paired()
    memory.open_store().save("hunter22", "secrets", "router")

    # 1. desk.snapshot omits detail/transcript/reply/question/ask and filters secretive folders/symlinks/titles
    phone_server.STATE_FILE.write_text(json.dumps({
        "state": "working", "detail": "desk detail", "transcript": "desk transcript",
        "reply": "desk reply", "question": "Close?", "ask": "tok1", "safety": "ask", "brain": "claude",
    }))
    herdr.STATE.write_text(json.dumps({
        "ok-job": {"kind": "claude", "pane_id": "%1", "started": 100, "cwd": "/tmp/normal"},
        "secret-folder": {"kind": "claude", "pane_id": "%2", "started": 101, "cwd": "/tmp/hunter22"},
    }))
    outside = tmp_path / "outside.md"
    outside.write_text("# Outside\nSecret\n")
    (desk / "routines" / "linked.md").symlink_to(outside)
    (desk / "routines" / "hidden.md").write_text("# My hunter22\nRun hunter22\n")
    monkeypatch.setattr(events, "agent_statuses", lambda: {"%1": "working"})

    snap = _ws_request(client, token, {"type": "desk.get", "id": "ds1"})
    for hidden_key in ("detail", "transcript", "reply", "question", "ask"):
        assert hidden_key not in snap["state"]
    assert [j["name"] for j in snap["jobs"]] == ["ok-job"]
    assert [r["id"] for r in snap["routines"]] == []
    # Hidden routine must also be rejected by routine.run so its title never enters transcript/phone_ask
    run_hidden = _ws_request(client, token, {"type": "routine.run", "id": "rr-hidden", "routine": "hidden"})
    assert run_hidden["status"] == "error: no such routine"
    assert not d.asked

    # 2. _step_label checks raw tool args + guard even when describe() truncates
    assert daemon._step_label("type_text", "Typing text", args={"text": "hunter22"},
                              guard=memory.open_store().guard()) == daemon.describe("type_text")[0]

    # 3. history.get still filters saved secrets when memory is off, skips blindfold turns, and real cancel during
    #    _follow_memory() under Blindfold writes blindfold=True
    history_path = phone_server.HISTORY_FILE
    d_real = daemon.Daemon.__new__(daemon.Daemon)
    d_real.session_id = "s-blind"
    d_real.phone = None
    d_real.tools = daemon.Runtime(daemon.TOOLS_SOCKET)
    d_real.tools.blindfold = True
    d_real.loop = asyncio.new_event_loop()
    d_real.brain = type("B", (), {"starts_fresh": False, "using_backup": False})()
    d_real._earlier = ()
    d_real.listening = False
    d_real.idle = lambda *a, **kw: None
    d_real.set_state = lambda *a, **kw: None
    d_real._show = lambda *a, **kw: None
    d_real._blind_end = lambda *a, **kw: True
    records = []
    d_real._history = lambda rec: records.append(rec)

    async def fake_follow():
        d_real.tools.cancel(daemon.SESSION)
        return False

    d_real._follow_memory = fake_follow
    try:
        d_real.loop.run_until_complete(
            d_real._think("secret blindfold ask", "phone", turn=daemon.Turn("phone", "b-cancel", dev["id"]))
        )
    finally:
        d_real.loop.close()
    assert len(records) == 1 and records[0].get("blindfold") is True

    history_path.write_text("\n".join(json.dumps(r) for r in [
        {"at": 1.0, "transcript": "q1", "reply": "hunter22", "device": dev["id"], "turnId": "h1"},
        {"at": 2.0, "transcript": "q2", "reply": "ok", "device": dev["id"], "turnId": "h2", "blindfold": True},
        records[0],
        {"at": 3.0, "transcript": "q3", "reply": "normal", "device": dev["id"], "turnId": "h3"},
    ]) + "\n")
    monkeypatch.setattr(memory, "_state", False)
    page = _ws_request(client, token, {"type": "history.get", "id": "hg1", "limit": 10})
    assert [i["id"] for i in page["items"]] == ["h3"]

    # 4. resume leaves open turns waiting (no "lost") while marking missing ones "lost"
    d.open.add((dev["id"], "open1"))
    with client.websocket_connect("/v1/ws", headers=_auth(token)) as ws:
        ws.receive_json()
        ws.send_json({"type": "resume", "ids": ["open1", "missing1"]})
        assert ws.receive_json() == {"type": "lost", "id": "missing1"}

    # 5. Hub.request finally does not discard another connection's inflight key
    async def check_inflight():
        h = phone_server.Hub(d)
        c2 = _conn(dev["id"])
        k = h._key(dev, "k1")
        h.inflight.add(k)
        ack = await h.request(c2, {"type": "ask", "id": "k1", "text": "hi"})
        assert ack["duplicate"] is True and k in h.inflight
        h.inflight.discard(k)
    asyncio.run(check_inflight())


# --- the PC's screen, live (/v1/screen) ------------------------------------------------------------

from types import SimpleNamespace  # noqa: E402

from auren import screen_stream  # noqa: E402

SPS, PPS = b"\x67\x64\x00\x1f\xac", b"\x68\xee\x3c\x80"
IDR, SLICE = b"\x65\x88\x84\x00", b"\x41\x9a\x02"


def _flv_tag(kind: int, data: bytes) -> bytes:
    return bytes([kind]) + len(data).to_bytes(3, "big") + bytes(7) + data + (11 + len(data)).to_bytes(4, "big")


def _flv_video(key: bool, nals: list[bytes]) -> bytes:
    body = b"".join(len(n).to_bytes(4, "big") + n for n in nals)
    return _flv_tag(9, bytes([0x17 if key else 0x27, 1, 0, 0, 0]) + body)


def _flv_start() -> bytes:
    record = (bytes([1, 0x64, 0, 0x1F, 0xFF, 0xE1]) + len(SPS).to_bytes(2, "big") + SPS
              + bytes([1]) + len(PPS).to_bytes(2, "big") + PPS)
    return (b"FLV\x01\x01\x00\x00\x00\x09" + bytes(4) + _flv_tag(18, b"metadata")
            + _flv_tag(9, bytes([0x17, 0, 0, 0, 0]) + record) + _flv_video(True, [IDR]))


def test_the_flv_reader_turns_the_recorder_output_into_annex_b_frames():
    async def go():
        r = asyncio.StreamReader()
        r.feed_data(_flv_start() + _flv_video(False, [SLICE, SLICE]))
        r.feed_eof()
        reader = screen_stream.FlvReader(r.readexactly)
        return [f async for f in _frames(reader)]

    async def _frames(reader):
        while (f := await reader.next()) is not None:
            yield f

    start = b"\0\0\0\1"
    assert asyncio.run(go()) == [(screen_stream.FLAG_CONFIG, start + SPS + start + PPS),
                                 (screen_stream.FLAG_KEY, start + IDR), (0, start + SLICE + start + SLICE)]


def test_the_flv_reader_refuses_what_isnt_h264_in_flv():
    async def first(data):
        r = asyncio.StreamReader()
        r.feed_data(data)
        r.feed_eof()
        return await screen_stream.FlvReader(r.readexactly).next()

    with pytest.raises(screen_stream.FlvError, match="not FLV"):
        asyncio.run(first(b"RIFF" + bytes(20)))
    with pytest.raises(screen_stream.FlvError, match="codec 12"):
        asyncio.run(first(b"FLV\x01\x01\x00\x00\x00\x09" + bytes(4) + _flv_tag(9, bytes([0x1C, 1, 0, 0, 0, 0]))))
    assert asyncio.run(first(b"FLV\x01\x01\x00\x00")) is None            # cut short: the end, not a crash


def test_monitors_and_the_stream_size():
    hypr = json.dumps([{"name": "eDP-1", "width": 2880, "height": 1800, "transform": 1, "focused": False},
                       {"name": "HDMI-A-1", "width": 1920, "height": 1080, "transform": 0, "focused": True},
                       {"name": "DP-2", "width": 1920, "height": 1080, "disabled": True}])
    found = screen_stream.parse_hyprland(hypr)
    assert [(m.name, m.width, m.height, m.focused) for m in found] == [("eDP-1", 1800, 2880, False),
                                                                     ("HDMI-A-1", 1920, 1080, True)]
    listed = screen_stream.parse_recorder("HDMI-A-1|1920x1080\neDP-1|1920x1200\nnoise\n")
    assert [m.name for m in listed] == ["HDMI-A-1", "eDP-1"] and listed[0].focused
    assert screen_stream.stream_size(2880, 1800) == (1920, 1200)
    assert screen_stream.stream_size(1800, 2880, 1280) == (800, 1280)
    assert screen_stream.stream_size(1366, 767) == (1366, 766)                       # H.264 wants even sides
    args = screen_stream.recorder_args("eDP-1", 1920, 1200)
    assert args[:6] == ["-w", "eDP-1", "-c", "flv", "-k", "h264"] and "-o" not in args    # FLV on stdout
    assert screen_stream.recorder_args("eDP-1", 2, 2, cpu=True)[-2:] == ["-encoder", "cpu"]


def test_a_slow_phone_gets_fresh_frames_not_a_backlog():
    s = screen_stream.Session(screen_stream.ScreenHub(None), None, {"id": "d", "name": "d"}, "", "", 1920)
    s.video(screen_stream.FLAG_FORMAT, b"size")
    s.video(screen_stream.FLAG_CONFIG, b"sps")
    s.video(screen_stream.FLAG_KEY, b"k0")
    s.send({"type": "screen.info"})
    for i in range(screen_stream.QUEUE + 3):
        s.video(0, b"d%d" % i)
    kept = [item for kind, item in s.out if kind == "video"]
    assert kept == [(screen_stream.FLAG_FORMAT, b"size"), (screen_stream.FLAG_CONFIG, b"sps")]   # deltas wait for a key
    assert ("text", {"type": "screen.info"}) in s.out
    s.video(screen_stream.FLAG_KEY, b"k1")
    s.video(0, b"after")
    assert [item for kind, item in s.out if kind == "video"][-2:] == [(screen_stream.FLAG_KEY, b"k1"), (0, b"after")]


FAKE_RECORDER = r'''
import os, signal, sys, time
out = os.environ["AUREN_FAKE_DIR"]
open(os.path.join(out, "args"), "w").write(" ".join(sys.argv[1:]))
def stop(*_):
    open(os.path.join(out, "stopped"), "w").write("SIGINT")
    sys.exit(0)
signal.signal(signal.SIGINT, stop)
sys.stdout.buffer.write(bytes.fromhex(os.environ["AUREN_FAKE_START"]))
sys.stdout.buffer.flush()
delta = bytes.fromhex(os.environ["AUREN_FAKE_DELTA"])
while True:
    time.sleep(0.05)
    sys.stdout.buffer.write(delta)
    sys.stdout.buffer.flush()
'''


@pytest.fixture
def recorder(tmp_path, monkeypatch):
    """A recorder that sends a real FLV stream (SPS/PPS, a key frame, then deltas) until it gets SIGINT."""
    script = tmp_path / "gpu-screen-recorder"
    script.write_text(f"#!{sys.executable}\n{FAKE_RECORDER}")
    script.chmod(0o755)
    monkeypatch.setenv("AUREN_FAKE_DIR", str(tmp_path))
    monkeypatch.setenv("AUREN_FAKE_START", _flv_start().hex())
    monkeypatch.setenv("AUREN_FAKE_DELTA", _flv_video(False, [SLICE]).hex())
    monkeypatch.setattr(screen_stream, "recorder", lambda: str(script))
    monkeypatch.setattr(screen_stream.config, "MAC", False)

    async def monitors(rec):
        return [screen_stream.Monitor("eDP-1", 2880, 1800), screen_stream.Monitor("HDMI-A-1", 1920, 1080, True)]
    monkeypatch.setattr(screen_stream, "monitors", monitors)
    told: list[str] = []
    monkeypatch.setattr(screen_stream, "_tell", lambda headline, text: told.append(headline))
    return SimpleNamespace(dir=tmp_path, told=told)


def _screen_frames(ws, n):
    """The next n binary frames as (flags, payload), skipping the JSON between."""
    out = []
    while len(out) < n:
        msg = ws.receive()
        if msg.get("bytes") is not None:
            b = msg["bytes"]
            assert int.from_bytes(b[1:5], "big") == len(b) - 5
            out.append((b[0], b[5:]))
    return out


def _until_stopped(ws) -> dict:
    while True:
        msg = ws.receive()
        if msg.get("text") and (m := json.loads(msg["text"]))["type"] in ("screen.stopped", "screen.error"):
            return m


def test_the_screen_needs_a_paired_phone(server):
    client, _, _ = server
    dev, token = _paired()
    for headers in ({}, _auth("nope")):
        with pytest.raises(WebSocketDenialResponse) as e:
            with client.websocket_connect("/v1/screen", headers=headers):
                pass
        assert e.value.status_code == 401
    phone.revoke(dev["id"])
    with pytest.raises(WebSocketDenialResponse) as e:
        with client.websocket_connect("/v1/screen", headers=_auth(token)):
            pass
    assert e.value.status_code == 401


def test_the_screen_streams_and_the_recorder_stops_with_it(server, recorder):
    client, _, hub = server
    _, token = _paired()
    with client.websocket_connect("/v1/screen?maxSize=1280", headers=_auth(token)) as ws:
        info = ws.receive_json()
        assert info == {"type": "screen.info", "monitor": "HDMI-A-1", "width": 1280, "height": 720, "codec": "h264",
                        "monitors": [{"name": "eDP-1", "width": 2880, "height": 1800, "focused": False},
                                     {"name": "HDMI-A-1", "width": 1920, "height": 1080, "focused": True}]}
        frames = _screen_frames(ws, 4)
        start = b"\0\0\0\1"
        assert frames[:3] == [(screen_stream.FLAG_FORMAT, (1280).to_bytes(2, "big") + (720).to_bytes(2, "big")),
                              (screen_stream.FLAG_CONFIG, start + SPS + start + PPS),
                              (screen_stream.FLAG_KEY, start + IDR)]
        assert frames[3] == (0, start + SLICE)
        assert "-w HDMI-A-1" in (recorder.dir / "args").read_text() and "-s 1280x720" in (recorder.dir / "args").read_text()
        assert hub.screen.active() and recorder.told == ["Pixel is watching your screen"]
        ws.send_json({"type": "screen.stop"})
        assert _until_stopped(ws) == {"type": "screen.stopped", "reason": "stopped from the phone"}
    assert (recorder.dir / "stopped").read_text() == "SIGINT"
    assert recorder.told == ["Pixel is watching your screen", "Screen sharing stopped"]
    assert not hub.screen.active()


def test_switching_monitors_restarts_the_recorder_there(server, recorder):
    client, _, _ = server
    _, token = _paired()
    with client.websocket_connect("/v1/screen", headers=_auth(token)) as ws:
        assert ws.receive_json()["monitor"] == "HDMI-A-1"
        _screen_frames(ws, 3)
        ws.send_json({"type": "screen.switch", "monitor": "eDP-1"})
        while (msg := ws.receive()).get("text") is None or json.loads(msg["text"])["type"] != "screen.info":
            pass
        info = json.loads(msg["text"])
        assert (info["monitor"], info["width"], info["height"]) == ("eDP-1", 1920, 1200)
        assert _screen_frames(ws, 1)[0][0] == screen_stream.FLAG_FORMAT          # the decoder starts again
        assert "-w eDP-1" in (recorder.dir / "args").read_text()
        ws.send_json({"type": "screen.stop"})
        _until_stopped(ws)


def test_blindfold_refuses_the_screen_and_ends_a_stream(server, recorder):
    client, d, _ = server
    _, token = _paired()
    d.tools = SimpleNamespace(blindfold=True)
    with client.websocket_connect("/v1/screen", headers=_auth(token)) as ws:
        assert ws.receive_json() == {"type": "screen.error", "error": "Blindfold is on: the screen isn't shared"}
    assert not (recorder.dir / "args").exists() and recorder.told == []           # the recorder never started
    d.tools.blindfold = False
    with client.websocket_connect("/v1/screen", headers=_auth(token)) as ws:
        _screen_frames(ws, 3)
        d.tools.blindfold = True
        assert _until_stopped(ws) == {"type": "screen.stopped", "reason": "Blindfold is on"}
    assert (recorder.dir / "stopped").read_text() == "SIGINT"
    assert recorder.told[-1] == "Screen sharing stopped"


def test_turning_blindfold_on_ends_the_stream_at_once(recorder, monkeypatch):
    """Daemon._blindfold stops the stream itself (its notification before Blindfold mutes them), not only the
    stream's own look every quarter second."""
    ended = []
    fake = SimpleNamespace(phone=SimpleNamespace(screen=SimpleNamespace(stop_all=ended.append)),
                           tools=SimpleNamespace(set_blindfold=lambda on: None), voice=None)
    monkeypatch.setattr(daemon.notice, "muted", False)
    daemon.Daemon._blindfold(fake, True)
    assert ended == ["Blindfold is on"]
    daemon.Daemon._blindfold(fake, False)
    assert ended == ["Blindfold is on"]
    daemon.notice.muted = False


def test_one_stream_at_a_time(server, recorder):
    client, _, hub = server
    _, token = _paired("Pixel")
    _, other = _paired("Tablet")
    with client.websocket_connect("/v1/screen", headers=_auth(token)) as first:
        _screen_frames(first, 3)
        with client.websocket_connect("/v1/screen", headers=_auth(other)) as second:
            assert _until_stopped(first) == {"type": "screen.stopped", "reason": "Tablet started watching"}
            assert second.receive_json()["type"] == "screen.info"
            _screen_frames(second, 3)
            assert hub.screen.session.device["name"] == "Tablet"
            second.send_json({"type": "screen.stop"})
            _until_stopped(second)


def test_an_unpaired_phone_stops_watching(server, recorder):
    client, _, _ = server
    dev, token = _paired()
    with client.websocket_connect("/v1/screen", headers=_auth(token)) as ws:
        _screen_frames(ws, 3)
        phone.revoke(dev["id"])
        assert _until_stopped(ws)["reason"] == "this phone was unpaired"
        with pytest.raises(Exception) as e:
            while True:
                ws.receive_bytes()
        assert getattr(e.value, "code", None) == 4401
    assert (recorder.dir / "stopped").read_text() == "SIGINT"


def test_no_recorder_is_a_clear_error(server, monkeypatch):
    client, _, _ = server
    _, token = _paired()
    monkeypatch.setattr(screen_stream.config, "MAC", False)
    monkeypatch.setattr(screen_stream, "recorder", lambda: None)
    with client.websocket_connect("/v1/screen", headers=_auth(token)) as ws:
        assert ws.receive_json() == {"type": "screen.error", "error": screen_stream.INSTALL}
    monkeypatch.setattr(screen_stream.config, "MAC", True)
    with client.websocket_connect("/v1/screen", headers=_auth(token)) as ws:
        assert "not on a Mac" in ws.receive_json()["error"]


def test_share_screen_offers_the_screen_to_the_phone(rt):
    offers = []
    assert "isn't running" in rt.call(SESSION, "share_screen", {})[0]
    rt.phone_screen = lambda action, monitor: offers.append((action, monitor)) or "offered"
    rt.level = "never"
    assert rt.call(SESSION, "share_screen", {"monitor": "eDP-1"})[0] == "offered"
    assert rt.call(SESSION, "share_screen", {"action": "stop"})[0] == "offered"
    assert offers == [("start", "eDP-1"), ("stop", "")]
    assert "error" in rt.call(SESSION, "share_screen", {"action": "record"})[0]
    rt.level = "ask"
    asked = json.loads(rt.call(SESSION, "share_screen", {})[0])
    assert asked["status"] == "needs_confirmation" and "phone" in asked["ask_user"] and len(offers) == 2   # asked
    rt.set_blindfold(True)
    assert "Blindfold mode" in rt.call(SESSION, "share_screen", {"action": "stop"})[0] and len(offers) == 2
    assert "share_screen" in integrations.INTEGRATIONS["phone"].tools


def test_the_offer_goes_to_the_phone_that_asked():
    async def go():
        hub = phone_server.Hub(_Daemon())
        a, b = _conn("a"), _conn("b")
        hub.conns |= {a, b}
        sent = hub.offer_screen("start", "eDP-1", "b")
        missing = hub.offer_screen("start", "", "gone")
        desk = hub.offer_screen("start", "", "")
        return sent, missing, desk, _drain(a), _drain(b)

    sent, missing, desk, to_a, to_b = asyncio.run(go())
    assert (sent, missing, desk) == (1, 0, 2)
    assert [(m["type"], m["action"], m["monitor"]) for m in to_b] == [("screen.offer", "start", "eDP-1"),
                                                                     ("screen.offer", "start", "")]
    assert [(m["type"], m["action"], m["monitor"]) for m in to_a] == [("screen.offer", "start", "")]
    assert to_b[0]["id"] != to_b[1]["id"]


def test_screen_session_end_drops_queued_and_new_video():
    s = screen_stream.Session(screen_stream.ScreenHub(None), None, {"id": "d", "name": "d"}, "", "", 1920)
    s.send({"type": "screen.info"})
    s.video(screen_stream.FLAG_KEY, b"k0")
    s.end("stopped from the phone")
    s.video(screen_stream.FLAG_KEY, b"k1")
    assert s.reason == "stopped from the phone"
    assert list(s.out) == [("text", {"type": "screen.info"})]


def test_screen_replacement_serializes_and_rechecks_blindfold(server, recorder):
    client, d, hub = server
    _, a = _paired("Pixel")
    _, b = _paired("Tablet")
    with client.websocket_connect("/v1/screen", headers=_auth(a)) as first:
        _screen_frames(first, 3)
        d.tools = SimpleNamespace(blindfold=True)
        with client.websocket_connect("/v1/screen", headers=_auth(b)) as second:
            assert _until_stopped(first) == {"type": "screen.stopped", "reason": "Tablet started watching"}
            assert second.receive_json() == {"type": "screen.error", "error": "Blindfold is on: the screen isn't shared"}
        assert not hub.screen.active()


def test_output_kills_hung_subprocess_on_timeout():
    async def go():
        out = await screen_stream._output(sys.executable, "-c", "import time; time.sleep(10)", timeout=0.05)
        assert out == ""

    asyncio.run(go())


def test_the_daemon_sends_the_offer_from_a_tools_thread():
    loop = asyncio.new_event_loop()
    t = threading.Thread(target=loop.run_forever, daemon=True)
    t.start()
    try:
        got = []
        hub = SimpleNamespace(offer_screen=lambda *a: got.append(a) or 1)
        fake = SimpleNamespace(phone=hub, loop=loop, _live=lambda: (Turn("phone", "r1", "pix"),),
                               _offer_screen=daemon.Daemon._offer_screen)
        assert "tap" in daemon.Daemon.phone_screen_offer(fake, "start", "")
        assert got == [("start", "", "pix")]
        hub.offer_screen = lambda *a: 0
        with pytest.raises(ValueError, match="no phone is connected"):
            daemon.Daemon.phone_screen_offer(fake, "start", "")
        assert "stopped" in daemon.Daemon.phone_screen_offer(fake, "stop", "")
        fake.phone = None
        with pytest.raises(ValueError, match="isn't running"):
            daemon.Daemon.phone_screen_offer(fake, "stop", "")
    finally:
        loop.call_soon_threadsafe(loop.stop)
        t.join(2)
