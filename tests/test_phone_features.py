"""The phone features beyond its screen: asking the phone (phone.req), the tools on top, alerts while away,
the phone as an approval key, and the mirror's device choice. No real phone, adb or scrcpy: fakes stand in."""

import asyncio
import base64
import concurrent.futures
import json
import threading
import time
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from auren import config, daemon, phone, phone_features, phone_server, tools, tools_phone
from auren.hands import android, clipboard

SESSION = daemon.SESSION
KEY = ec.generate_private_key(ec.SECP256R1())          # the phone's approval key (the Keystore's, on a phone)


@pytest.fixture(autouse=True)
def _own_keys(tmp_path, monkeypatch):
    """Approval keys go in the test's folder: conftest doesn't isolate STATE_DIR."""
    monkeypatch.setattr(phone_features, "KEYS_FILE", tmp_path / "phone-keys.json")


def _pub(key=KEY) -> str:
    der = key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(der).decode()


def _sign(alert_id: str, action: str, challenge: str, key=KEY) -> str:
    signed = f"auren-approval\n{alert_id}\n{action}\n{challenge}".encode()
    return base64.b64encode(key.sign(signed, ec.ECDSA(hashes.SHA256()))).decode()


def _register(device: str = "p1", key=KEY, alg: str = "ES256", paired=("p1", "p2")) -> str:
    with pytest.MonkeyPatch.context() as m:
        m.setattr(phone, "devices", lambda: [{"id": i, "name": i} for i in paired])
        return phone_features.register_key(device, key if isinstance(key, str) else _pub(key), alg)


# --- asking the phone, through a real Hub --------------------------------------------------------------

class _Daemon:
    def __init__(self, hub_loop=None):
        self.phone, self.loop = None, hub_loop

    def _origin(self):
        return None


def _conn(dev_id: str = "p1") -> phone_server.Conn:
    return phone_server.Conn(None, {"id": dev_id, "name": dev_id})


@pytest.fixture
def loop():
    """An event loop running in its own thread, as the daemon's: started before the test, stopped, joined and
    closed after it."""
    lp = asyncio.new_event_loop()
    running = threading.Event()
    t = threading.Thread(target=lambda: (lp.call_soon(running.set), lp.run_forever()), daemon=True)
    t.start()
    assert running.wait(2)
    yield lp
    lp.call_soon_threadsafe(lp.stop)
    t.join(2)
    assert not t.is_alive()
    lp.close()


def _on(lp, coro, timeout: float = 2):
    return asyncio.run_coroutine_threadsafe(coro, lp).result(timeout)


def _hub(lp, monkeypatch, *ids: str):
    """A real Hub on the loop, with phones connected (the last one newest), as phone_features finds it."""
    d = _Daemon(lp)
    d.phone = hub = phone_server.Hub(d)
    conns = {}
    for i in ids:
        conns[i] = c = _conn(i)
        c.since = len(conns)
        hub.conns.add(c)
    monkeypatch.setattr(phone_features, "_daemon", d)
    return hub, conns


def _respond(lp, hub, conn, **res) -> concurrent.futures.Future:
    """The phone, on its own thread: reads one request and answers it. The future holds the request it read,
    or whatever went wrong."""
    done: concurrent.futures.Future = concurrent.futures.Future()

    def run():
        try:
            msg = _on(lp, conn.out.get())
            _on(lp, hub.request(conn, {"type": "phone.res", "id": msg["id"], "ok": True, **res}))
            done.set_result(msg)
        except BaseException as e:  # noqa: BLE001 - handed to the test through the future
            done.set_exception(e)
    threading.Thread(target=run, daemon=True).start()
    return done


def test_call_sends_a_phone_req_and_returns_its_phone_res(loop, monkeypatch):
    hub, conns = _hub(loop, monkeypatch, "p1")
    phone_side = _respond(loop, hub, conns["p1"], text="hello")
    out = phone_features.call("clipboard.get", {}, 2)
    sent = phone_side.result(2)
    assert out["ok"] and out["text"] == "hello" and out["_device"] == "p1"
    assert sent["type"] == "phone.req" and sent["op"] == "clipboard.get" and sent["args"] == {}


def test_a_call_goes_to_the_phone_named_and_never_another(loop, monkeypatch):
    hub, conns = _hub(loop, monkeypatch, "p1", "p2")             # p2 is the newest
    phone_side = _respond(loop, hub, conns["p1"], dismissed=1)
    out = phone_features.call("notifications.dismiss", {"keys": ["k1"]}, 2, device="p1")
    assert phone_side.result(2)["op"] == "notifications.dismiss" and out["_device"] == "p1"
    assert conns["p2"].out.empty()
    gone = phone_features.call("ring.stop", {}, 1, device="p3")         # not connected: no other phone instead
    assert not gone["ok"] and "isn't connected" in gone["error"]
    assert conns["p1"].out.empty() and conns["p2"].out.empty()


def test_a_call_given_up_on_is_never_sent_late(loop, monkeypatch):
    hub, conns = _hub(loop, monkeypatch, "p1")
    monkeypatch.setattr(phone_features, "SLACK", 0.05)
    busy = threading.Event()
    loop.call_soon_threadsafe(lambda: (busy.set(), time.sleep(0.4)))   # the loop is stuck meanwhile
    assert busy.wait(2)
    out = phone_features.call("ring", {"seconds": 60}, 0.05)
    assert out == {"ok": False, "error": "the phone didn't answer"}
    _on(loop, asyncio.sleep(0.05))                                     # the loop is free again
    assert conns["p1"].out.empty() and not hub._controls
    late = _on(loop, phone_features._send(hub, "ring", {}, 1, "p1", time.monotonic() - 1))
    assert late == {"ok": False, "error": "the phone didn't answer"} and conns["p1"].out.empty()


def test_without_a_connected_phone_call_says_so_and_ask_raises(monkeypatch):
    monkeypatch.setattr(phone_features, "_daemon", None)
    assert "isn't connected" in phone_features.call("ring")["error"]
    with pytest.raises(android.PhoneError, match="isn't connected"):
        phone_features.ask("ring")


class _Joining(set):
    """hub.conns that notes what each phone had been sent by the time it joined."""

    def __init__(self):
        super().__init__()
        self.queued: list = []

    def add(self, conn):
        self.queued.append([m["type"] for m in list(conn.out._queue)])
        super().add(conn)


def test_a_phone_has_its_hello_before_anything_can_reach_it(tmp_path, monkeypatch):
    from starlette.testclient import TestClient
    d = tmp_path / "phone"
    for name, value in {"PHONE_DIR": d, "DEVICES": d / "devices.json", "PAIRING": d / "pairing.json",
                        "INBOX": d / "inbox.jsonl", "FILES": d / "files", "STATUS": tmp_path / "phone.json"}.items():
        monkeypatch.setattr(phone, name, value)
    monkeypatch.setattr(phone_server, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(phone_features, "_task", object())          # no watch loop in this test
    code, _ = phone.start_pairing()
    _, token = phone.pair(code, "Pixel")
    class Desk(_Daemon):
        settings: dict = {}
        state = "idle"

        async def phone_gone(self, device):
            pass
    hub = phone_server.Hub(Desk())
    hub.conns = _Joining()
    with TestClient(phone_server.app(hub)) as client, \
            client.websocket_connect("/v1/ws", headers={"Authorization": f"Bearer {token}"}) as ws:
        assert ws.receive_json()["type"] == "hello"
    assert hub.conns.queued == [["hello"]]                            # queued before it joined hub.conns


# --- the tools ------------------------------------------------------------------------------------

class FakePhone:
    """Answers phone.req ops from a table; records each."""

    def __init__(self, answers: dict, newest: str = "p1"):
        self.answers, self.sent, self.devices, self.newest = answers, [], [], newest

    def __call__(self, op, args=None, timeout=10.0, device=""):
        self.sent.append((op, args or {}))
        self.devices.append(device)
        a = self.answers.get(op, {"ok": False, "error": f"unknown op {op}"})
        return {**(a(args or {}) if callable(a) else a), "_device": device or self.newest}


NOTES_LIST = {"ok": True, "items": [      # Android's shape: conversation a string ("" outside a conversation)
    {"key": "k1", "pkg": "com.whatsapp", "app": "WhatsApp", "title": "Mom", "text": "Call me", "when": 1765090000000,
     "postTime": 1765090000000, "canReply": True, "conversation": "Mom"},
    {"key": "k2", "pkg": "com.whatsapp", "app": "WhatsApp", "title": "Mom", "text": "Are you home?",
     "when": 1765090300000, "postTime": 1765090300123, "canReply": True, "conversation": "Mom"},
    {"key": "k3", "pkg": "com.bank", "app": "Bank", "title": "Debit", "text": "₹500 spent", "when": 1765090100000,
     "postTime": 1765090100000, "canReply": False, "conversation": ""},
]}


@pytest.fixture
def rt(tmp_path):
    r = tools.Runtime(tmp_path / "tools.sock")
    r.new_turn(SESSION)
    return r


def call(rt, name, args=None):
    return rt.call(SESSION, name, args or {})


@pytest.fixture
def fake(monkeypatch):
    p = FakePhone({"notifications.list": NOTES_LIST, "notifications.reply": {"ok": True},
                   "notifications.dismiss": lambda a: {"ok": True, "dismissed": len(a.get("keys", [])) or 7},
                   "ring": {"ok": True}, "ring.stop": {"ok": True}, "clipboard.set": {"ok": True},
                   "clipboard.get": {"ok": True, "text": "from the phone"}})
    monkeypatch.setattr(phone_features, "call", p)
    tools_phone._last.clear()
    yield p
    tools_phone._last.clear()


def test_notifications_are_grouped_by_conversation_newest_first_and_untrusted(rt, fake):
    out = call(rt, "phone_notifications", {"since_minutes": 60})[0]
    assert fake.sent[0] == ("notifications.list", {"sinceMinutes": 60, "limit": 50})
    assert out.startswith("<untrusted") and "3 notifications" in out
    mom, bank = out.index("WhatsApp · Mom: 2"), out.index("Bank · Debit: 1")
    assert mom < bank                                         # Mom's newest is the newest of all
    assert out.index("Are you home?") < out.index("Call me")  # newest first inside the group
    assert "(reply key: k2)" in out and "reply key: k3" not in out


def test_a_conversation_that_isnt_a_string_falls_back_to_the_title(rt, monkeypatch):
    items = [{"key": k, "app": "Chat", "title": "Sam", "text": "hi", "when": 1, "canReply": True, "conversation": c}
             for k, c in zip("abcd", (True, {"title": "x"}, None, "  "), strict=True)]
    monkeypatch.setattr(phone_features, "call", FakePhone({"notifications.list": {"ok": True, "items": items},
                                                           "notifications.reply": {"ok": True}}))
    out = call(rt, "phone_notifications")[0]
    assert "Chat · Sam: 4" in out and "True" not in out and "{" not in out
    rt.set_level("never")
    assert call(rt, "phone_reply", {"key": "b", "text": "yo"})[0] == "Sent to Sam: yo."


def test_no_notifications_says_nothing_new(rt, monkeypatch):
    monkeypatch.setattr(phone_features, "call", FakePhone({"notifications.list": {"ok": True, "items": []}}))
    assert call(rt, "phone_notifications")[0] == tools_phone.NOTHING


def test_a_reply_asks_first_then_sends_through_the_confirmation(rt, fake):
    call(rt, "phone_notifications")
    rt.set_level("ask")
    asked = json.loads(call(rt, "phone_reply", {"key": "k2", "text": "On my way"})[0])
    assert asked["status"] == "needs_confirmation" and "Mom" in asked["ask_user"]
    assert all(op != "notifications.reply" for op, _ in fake.sent)        # nothing sent before the yes
    rt.new_turn(SESSION)                                                    # the user's yes
    done = call(rt, "confirm_action", {"token": asked["token"]})[0]
    assert fake.sent[-1] == ("notifications.reply", {"key": "k2", "text": "On my way", "postTime": 1765090300123})
    assert fake.devices[-1] == "p1"                                        # the phone it was read from
    assert "Sent to Mom: On my way." in done


def test_reply_and_dismiss_go_to_the_phone_each_notification_came_from(rt, monkeypatch):
    p = FakePhone({"notifications.list": NOTES_LIST, "notifications.reply": {"ok": True},
                   "notifications.dismiss": lambda a: {"ok": True, "dismissed": len(a.get("keys", [])) or 3}},
                  newest="p1")
    monkeypatch.setattr(phone_features, "call", p)
    call(rt, "phone_notifications")                     # read from p1
    p.newest = "p2"                                     # another phone connects since: it's the newest now
    rt.set_level("never")
    call(rt, "phone_reply", {"key": "k1", "text": "ok"})
    assert p.sent[-1][1]["postTime"] == 1765090000000 and p.devices[-1] == "p1"
    with tools_phone._last_lock:
        tools_phone._last["k3"]["_device"] = "p3"       # as if k3 had come from a third phone
    assert call(rt, "phone_dismiss", {"keys": "k1, k2, k3"})[0] == "dismissed 3 notifications"
    assert p.sent[-2:] == [("notifications.dismiss", {"keys": ["k1", "k2"]}), ("notifications.dismiss", {"keys": ["k3"]})]
    assert p.devices[-2:] == ["p1", "p3"]


def test_a_reply_at_full_access_sends_and_one_that_cant_says_where_to_answer(rt, fake):
    call(rt, "phone_notifications")
    rt.set_level("never")
    assert call(rt, "phone_reply", {"key": "k1", "text": "ok"})[0] == "Sent to Mom: ok."
    assert call(rt, "phone_reply", {"key": "k3", "text": "ok"})[0] == \
        "I cannot reply to that one from here. Open Bank on your phone to answer."
    assert call(rt, "phone_reply", {"key": "nope", "text": "ok"})[0].startswith("error: that key isn't")


def test_dismiss_names_keys_from_the_last_list_or_everything(rt, fake):
    call(rt, "phone_notifications")
    assert call(rt, "phone_dismiss", {"keys": "k1, k3"})[0] == "dismissed 2 notifications"
    assert fake.sent[-1] == ("notifications.dismiss", {"keys": ["k1", "k3"]})
    call(rt, "phone_dismiss", {"everything": True})
    assert fake.sent[-1] == ("notifications.dismiss", {"all": True})
    assert call(rt, "phone_dismiss", {"keys": "zz"})[0].startswith("error: that key isn't")


def test_find_phone_rings_and_says_the_copy_line(rt, fake):
    assert call(rt, "find_phone")[0] == "Ringing your phone now. Tap Stop ringing on the screen when you find it."
    assert fake.sent[-1] == ("ring", {"seconds": 60})
    fake.newest = "p2"                                  # another phone is newest by the time Stop comes
    call(rt, "find_phone", {"stop": True})
    assert fake.sent[-1] == ("ring.stop", {}) and fake.devices[-1] == "p1"     # the one that rang


def test_find_phone_reports_the_phones_error(rt, monkeypatch):
    monkeypatch.setattr(phone_features, "call", FakePhone({}))
    assert call(rt, "find_phone")[0] == "error: unknown op ring"


def test_clipboard_both_ways(rt, fake, monkeypatch):
    monkeypatch.setattr(clipboard, "text", lambda kind=None: "from the PC")
    copied = []
    monkeypatch.setattr(clipboard, "copy", lambda data, kind=None, sensitive=True: copied.append((data, sensitive)))
    assert "phone's clipboard" in call(rt, "phone_clipboard_set")[0]
    assert fake.sent[-1] == ("clipboard.set", {"text": "from the PC"})
    out = call(rt, "phone_clipboard_get", {"to_pc": True})[0]
    assert out == "copied 14 characters to the PC clipboard"            # the text itself never reaches the brain
    assert copied == [(b"from the phone", True)]
    shown = call(rt, "phone_clipboard_get")[0]
    assert "from the phone" in shown and "<untrusted" in shown


def test_clipboard_to_the_pc_that_fails_says_why_without_the_text(rt, fake, monkeypatch):
    def broken(data, kind=None, sensitive=True):
        raise clipboard.ClipboardError("no wl-copy")
    monkeypatch.setattr(clipboard, "copy", broken)
    out = call(rt, "phone_clipboard_get", {"to_pc": True})[0]
    assert out == "error: not copied to this PC's clipboard: no wl-copy" and "from the phone" not in out


def test_a_secret_for_the_phones_clipboard_asks_first(rt, fake):
    rt.set_level("free")
    asked = json.loads(call(rt, "phone_clipboard_set", {"text": "wifi password: hunter2"})[0])
    assert asked["status"] == "needs_confirmation"
    assert all(op != "clipboard.set" for op, _ in fake.sent)


def test_photos_are_saved_in_the_notes_folder_and_shown_and_notes_never_overwrite(rt, monkeypatch, tmp_path):
    jpeg = b"\xff\xd8\xff\xe0fake-jpeg"
    monkeypatch.setattr(tools_phone, "NOTES", tmp_path / "notes")
    monkeypatch.setattr(phone_features, "call", FakePhone({"photos.latest": lambda a: {"ok": True, "photos": [
        {"name": f"IMG_{i}.jpg", "takenAt": 1, "mime": "image/jpeg", "data": base64.b64encode(jpeg).decode()}
        for i in range(a["count"])]}}))
    out = call(rt, "phone_photo_to_notes", {"count": 2, "title": "Whiteboard"})
    assert "Saved 2 photos" in out[0] and len(out) == 3
    assert all(isinstance(i, tools.Image) and i.data == jpeg and i.format == "jpeg" for i in out[1:])
    saved = sorted((tmp_path / "notes/attachments").iterdir())
    assert len(saved) == 2 and all(p.read_bytes() == jpeg for p in saved) and "Whiteboard" in saved[0].name
    first = call(rt, "save_note", {"title": "Whiteboard / sprint", "markdown": "- a\n- b"})[0]
    second = call(rt, "save_note", {"title": "Whiteboard / sprint", "markdown": "# Mine\nkept"})[0]
    a, b = (tmp_path / "notes/Whiteboard sprint.md"), (tmp_path / "notes/Whiteboard sprint 2.md")
    assert str(a) in first and str(b) in second
    assert a.read_text() == "# Whiteboard / sprint\n\n- a\n- b\n" and b.read_text() == "# Mine\nkept\n"


def test_a_save_never_overwrites_even_a_file_made_after_it_looked(rt, monkeypatch, tmp_path):
    monkeypatch.setattr(tools_phone, "NOTES", tmp_path / "notes")
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes/Note.md").write_text("mine\n")
    (tmp_path / "notes/Note 2.md").write_text("also mine\n")
    real_open = open
    made: list = []

    def racing_open(path, mode="r", *a, **kw):          # another save creates "Note 3.md" first, once
        if "x" in mode and str(path).endswith("Note 3.md") and not made:
            made.append(path)
            with real_open(path, "w") as f:
                f.write("theirs\n")
        return real_open(path, mode, *a, **kw)
    monkeypatch.setattr("builtins.open", racing_open)
    out = call(rt, "save_note", {"title": "Note", "markdown": "new"})[0]
    assert out == f"saved the note: {tmp_path / 'notes/Note 4.md'}"
    assert (tmp_path / "notes/Note.md").read_text() == "mine\n"
    assert (tmp_path / "notes/Note 2.md").read_text() == "also mine\n"
    assert (tmp_path / "notes/Note 3.md").read_text() == "theirs\n"
    assert (tmp_path / "notes/Note 4.md").read_text() == "# Note\n\nnew\n"


def test_the_new_tools_belong_to_the_phone_integration():
    from auren import integrations
    new = {"phone_notifications", "phone_reply", "phone_dismiss", "find_phone", "phone_clipboard_set",
           "phone_clipboard_get", "phone_photo_to_notes", "save_note", "phone_mirror", "phone_look"}
    assert new <= integrations.INTEGRATIONS["phone"].tools and new <= set(tools.TOOLS)


# --- away ---------------------------------------------------------------------------------------------

class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_away_is_a_locked_screen_or_no_input_for_long_enough():
    clock, idle, locked = Clock(), [0.0], [False]
    p = phone_features.Presence(locked=lambda: locked[0], idle=lambda: idle[0], clock=clock)
    assert not p.away(300)
    idle[0] = 150.0                       # the shell's first idle timeout fired: 150 s without input so far
    assert not p.away(300)
    clock.t += 149
    assert not p.away(300)
    clock.t += 1
    assert p.away(300)
    idle[0] = 0.0                         # input again
    assert not p.away(300)
    locked[0] = True
    assert p.away(300)
    locked[0], idle[0] = None, None       # neither can be told: here
    assert not p.away(300)


def test_omarchy_idle_reads_the_shells_idle_status(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/" + name)

    def status(**kw):
        st = {"enabled": True, "stayAwake": False, "idle": False, "screensaver": 150, "lock": 300, **kw}
        return lambda cmd: (0, json.dumps(st))
    assert phone_features.omarchy_idle(status()) == 0.0
    assert phone_features.omarchy_idle(status(idle=True)) == 150.0
    assert phone_features.omarchy_idle(status(idle=True, screensaver=0)) == 300.0
    assert phone_features.omarchy_idle(status(enabled=False, stayAwake=True)) is None
    assert phone_features.omarchy_idle(lambda cmd: (1, "")) is None


# --- alerts and the approval key -------------------------------------------------------------------------

class Confirmations:
    def __init__(self):
        self.waiting: list = []

    def batch(self, sid):
        return list(self.waiting)


class AlertDaemon:
    """What Alerts and yes_no read of the daemon; yes_no is the daemon's own. Phone p1 is connected."""

    yes_no = daemon.Daemon.yes_no

    def __init__(self, **settings):
        self.settings = {"phone.alerts": True, "safety.phone_key": True, "phone.away_after": 300, **settings}
        self.tools = SimpleNamespace(confirmations=Confirmations())
        self._proactive = SimpleNamespace(queue=SimpleNamespace(items=[]))
        self.phone = SimpleNamespace(conns=[_conn("p1")])
        self._wipe_pending = None
        self.answered: list = []
        self.free = True
        self.at = time.time()

    def admit(self, turn):
        return self.free

    async def answer(self, yes, source, tokens, turn):
        self.answered.append((yes, source, tokens))

    def ask(self, *questions, ago: float = 0.0):
        self.at = time.time() - ago
        self.tools.confirmations.waiting = [(f"tok{i}{q[:3]}", SimpleNamespace(question=q, at=self.at))
                                            for i, q in enumerate(questions)]


def _alerts():
    return phone_features.Alerts(presence=phone_features.Presence(lambda: False, lambda: None), host="desk")


@pytest.fixture
def keyed():
    """Phone p1 has registered its approval key."""
    assert _register("p1") == "ok"


def _answer(d, a, alert: dict, action: str, biometric: bool = True, device: str = "p1", **over):
    """The phone's alert.action, signed by KEY over the alert's challenge (unless `over` says otherwise)."""
    msg = {"id": alert["id"], "action": action, "biometric": biometric}
    if action == "approve":
        msg["signature"] = _sign(alert["id"], action, alert["challenge"])
    msg.update(over)

    async def go():
        status = a.act(d, device, msg, lambda: daemon.Turn("phone", alert["id"], device))
        await asyncio.sleep(0)
        return status
    return asyncio.run(go())


def test_an_approval_alert_goes_only_while_away_to_a_keyed_phone_and_needs_the_fingerprint():
    d, a = AlertDaemon(), _alerts()
    d.ask("Delete the folder build? It can't be undone.")
    assert a.tick(d, away=True, now=d.at) == []                      # no phone has an approval key yet
    assert _register("p1") == "ok"
    assert a.tick(d, away=False, now=d.at) == []
    [msg] = a.tick(d, away=True, now=d.at)
    assert msg["type"] == "alert" and msg["kind"] == "approval" and msg["title"] == "Approval needed"
    assert msg["body"] == "Auren asks to delete the folder build. Fingerprint required."
    assert msg["detail"] == "Delete the folder build? It can't be undone."
    assert msg["actions"] == [{"id": "approve", "label": "Approve", "biometric": True}, {"id": "deny", "label": "Deny"}]
    assert msg["id"] == "approval-" + daemon.ask_id(d.tools.confirmations.waiting) and msg["ttl"] == 300
    assert msg["ask"].startswith("Delete the folder build?") and "_ask" not in msg and "_until" not in msg
    assert len(base64.b64decode(msg["challenge"])) == 32
    assert a.tick(d, away=True, now=d.at + 10) == []                 # sent once
    assert a.tick(d, away=False, now=d.at + 20) == [{"type": "alert.clear", "id": msg["id"]}]   # back at the PC


def test_every_question_of_a_batch_is_shown_and_a_long_one_is_cut_to_the_body_limit(keyed):
    d, a = AlertDaemon(), _alerts()
    d.ask("Run the command " + "x" * 200 + "?")
    [one] = a.tick(d, away=True)
    assert len(one["body"]) <= 80 and one["body"].endswith("…. Fingerprint required.")
    assert one["detail"] == "Run the command " + "x" * 200 + "?"                  # the full text, for the phone
    d.ask("Close Slack?", "Delete notes.txt?", "Run the command " + "y" * 200 + "?")
    clear, three = a.tick(d, away=True)
    assert clear == {"type": "alert.clear", "id": one["id"]}
    assert len(three["body"]) <= 80
    assert three["body"] == "Auren asks to close Slack (+2 more). Fingerprint required."
    assert three["detail"] == "• Close Slack?\n• Delete notes.txt?\n• Run the command " + "y" * 200 + "?"
    assert three["ask"] == "Close Slack?\nDelete notes.txt?\nRun the command " + "y" * 200 + "?"


def test_approve_with_a_signed_fingerprint_answers_the_same_questions(keyed):
    d, a = AlertDaemon(), _alerts()
    d.ask("Send the email?")
    [msg] = a.tick(d, away=True)
    assert _answer(d, a, msg, "approve") == "approved 1"
    assert d.answered == [(True, "phone", {t for t, _ in d.tools.confirmations.waiting})]
    assert msg["id"] not in a.live


@pytest.mark.parametrize(("why", "over", "device", "said"), [
    ("no fingerprint", {"biometric": False}, "p1", "error: approving from the phone needs your fingerprint"),
    ("no signature", {"signature": ""}, "p1", "error: the approval isn't signed with your fingerprint"),
    ("not base64", {"signature": "%%%"}, "p1", "error: the fingerprint signature doesn't match"),
    ("another key", {"signature": "OTHER"}, "p1", "error: the fingerprint signature doesn't match"),
    ("signed for deny", {"signature": "DENY"}, "p1", "error: the fingerprint signature doesn't match"),
    ("a phone without a key", {}, "p2", "error: this phone has no approval key"),
    ("an old challenge", {"challenge": "T0xE"}, "p1", "error: that approval has expired: approve the newer one"),
])
def test_an_approval_that_isnt_signed_right_is_refused(keyed, why, over, device, said):
    d, a = AlertDaemon(), _alerts()
    d.ask("Send the email?")
    [msg] = a.tick(d, away=True)
    if over.get("signature") == "OTHER":
        over = {"signature": _sign(msg["id"], "approve", msg["challenge"], ec.generate_private_key(ec.SECP256R1()))}
    elif over.get("signature") == "DENY":
        over = {"signature": _sign(msg["id"], "deny", msg["challenge"])}
    assert _answer(d, a, msg, "approve", device=device, **over).startswith(said), why
    assert d.answered == [] and msg["id"] in a.live                  # nothing approved; still open to sign right


def test_a_signed_approval_used_once_never_approves_again(keyed):
    d, a = AlertDaemon(), _alerts()
    d.ask("Send the email?")
    [first] = a.tick(d, away=True)
    signed = _sign(first["id"], "approve", first["challenge"])
    assert _answer(d, a, first, "approve", signature=signed) == "approved 1"
    d.ask("Send the email?")                                          # the very same question, asked again
    [again] = a.tick(d, away=True)
    assert again["id"] == first["id"] and again["challenge"] != first["challenge"]
    replay = {"signature": signed, "challenge": first["challenge"]}
    assert _answer(d, a, again, "approve", **replay) == "error: that approval has expired: approve the newer one"
    assert _answer(d, a, again, "approve", signature=signed) == "error: the fingerprint signature doesn't match"
    assert len(d.answered) == 1


def test_an_approval_past_its_questions_expiry_is_refused_and_cleared(keyed):
    d, a = AlertDaemon(), _alerts()
    d.ask("Send the email?")
    [msg] = a.tick(d, away=True)
    a.live[msg["id"]]["_until"] = time.time() - 1      # its questions' 5 minutes are up
    assert _answer(d, a, msg, "approve") == "error: that approval has expired"
    assert d.answered == [] and msg["id"] not in a.live
    d.ask("Send the email?", ago=400)                                 # sent late: expired before it goes
    assert a.tick(d, away=True) == []


def test_busy_keeps_the_alert_open_and_the_phone_can_try_again(keyed):
    d, a = AlertDaemon(), _alerts()
    d.ask("Send the email?")
    [msg] = a.tick(d, away=True)
    d.free = False                                                    # a turn of the desk's is running
    assert _answer(d, a, msg, "approve") == "busy"
    assert msg["id"] in a.live and msg["challenge"] not in a.used and d.answered == []
    assert a.tick(d, away=True) == []                                 # no clear: the phone keeps it
    d.free = True
    assert _answer(d, a, msg, "approve") == "approved 1"


def test_deny_needs_no_signature_and_a_stale_approval_approves_nothing_new(keyed):
    d, a = AlertDaemon(), _alerts()
    d.ask("Send the email?")
    [old] = a.tick(d, away=True)
    d.ask("Delete everything?")                           # another question since, not yet seen by a tick
    assert _answer(d, a, old, "approve") == "that question is no longer open"
    assert d.answered == []
    [new] = a.tick(d, away=True)                          # the old one was dropped when it was answered
    assert new["kind"] == "approval" and new["id"] != old["id"]
    assert _answer(d, a, new, "deny", biometric=False) == "dropped 1"
    assert d.answered[-1][0] is False
    assert _answer(d, a, {"id": "approval-made-up", "challenge": "x"}, "approve") == "that alert is no longer open"


def test_with_the_phone_key_off_no_approval_goes_and_none_is_taken(keyed):
    d, a = AlertDaemon(**{"safety.phone_key": False}), _alerts()
    d.ask("Send the email?")
    assert a.tick(d, away=True) == []
    d.settings["safety.phone_key"] = True
    [msg] = a.tick(d, away=True)
    d.settings["safety.phone_key"] = False
    assert _answer(d, a, msg, "approve").startswith("error: the phone isn't an approval key")
    assert d.answered == []


def test_a_plain_yes_cant_answer_what_went_as_a_fingerprint_approval(keyed):
    d, a = AlertDaemon(), _alerts()
    d.ask("Send the email?")
    assert a.refuses(d, True) is None                    # not sent to the phone as an approval: a yes may answer
    a.tick(d, away=True)
    assert a.refuses(d, True) == "error: approve it with your fingerprint from the notification"
    assert a.refuses(d, False) is None                   # no is always fine
    d.ask("Something else?")
    assert a.refuses(d, True) is None


def test_the_phone_servers_answer_refuses_a_plain_yes_for_a_fingerprint_approval(keyed, monkeypatch):
    d, a = AlertDaemon(), _alerts()
    monkeypatch.setattr(phone_features, "_alerts", a)
    d.ask("Send the email?")
    a.tick(d, away=True)
    ask = daemon.ask_id(d.tools.confirmations.waiting)

    async def go():
        hub = phone_server.Hub(d)
        c = _conn()
        hub.conns.add(c)
        yes = await hub.request(c, {"type": "answer", "id": "a1", "yes": True, "ask": ask})
        no = await hub.request(c, {"type": "answer", "id": "a2", "yes": False, "ask": ask})
        await asyncio.sleep(0)
        return yes, no

    yes, no = asyncio.run(go())
    assert yes["status"] == "error: approve it with your fingerprint from the notification"
    assert no["status"] == "dropped 1" and d.answered == [(False, "phone", {t for t, _ in d.tools.confirmations.waiting})]


def test_a_key_is_registered_once_per_phone_and_must_be_p256(tmp_path):
    assert _register("p1", alg="RS256") == "error: the approval key must be ES256"
    assert _register("p1", key="bm90IGEga2V5").startswith("error: not a public key")
    assert _register("p1", key=ec.generate_private_key(ec.SECP384R1())) == "error: not an EC P-256 key"
    assert not phone_features.KEYS_FILE.exists()
    assert _register("p1") == "ok"
    assert _register("p1") == "ok"                       # sent again on every connect: the same key is fine
    other = ec.generate_private_key(ec.SECP256R1())
    assert _register("p1", key=other) == ("error: a different approval key is registered: pair the phone again to "
                                          "replace it")
    assert _register("p2", key=other, paired=("p2",)) == "ok"       # p1 was unpaired since: its key goes
    keys = json.loads(phone_features.KEYS_FILE.read_text())
    assert set(keys) == {"p2"} and keys["p2"]["publicKey"] == _pub(other)
    assert phone_features.KEYS_FILE.stat().st_mode & 0o777 == 0o600


def test_key_register_is_answered_through_the_phone_server():
    d = AlertDaemon()

    async def go():
        hub = phone_server.Hub(d)
        c = _conn("p1")
        hub.conns.add(c)
        with pytest.MonkeyPatch.context() as m:
            m.setattr(phone, "devices", lambda: [{"id": "p1", "name": "p1"}])
            return await hub.request(c, {"type": "key.register", "id": "k1", "publicKey": _pub(), "alg": "ES256"})

    assert asyncio.run(go()) == {"type": "ack", "id": "k1", "status": "ok"}
    assert json.loads(phone_features.KEYS_FILE.read_text())["p1"]["publicKey"] == _pub()


def test_what_auren_would_say_goes_to_the_phone_while_away_and_clears_once_said():
    d, a = AlertDaemon(), _alerts()
    q = d._proactive.queue.items
    q += [{"key": "r1", "kind": "reminder", "text": "Reminder: stretch.", "at": 0, "id": "r1",
           "due": "2026-12-07T17:00+00:00"},
          {"key": "job:build", "kind": "job", "text": "The build command failed, with exit code 2.", "at": 0,
           "job": "build", "failed": True},
          {"key": "job:claude:5", "kind": "job", "text": "Claude has finished.", "at": 0, "job": "Claude"},
          {"key": "brief", "kind": "briefing", "text": "Good morning", "at": 0}]
    assert a.tick(d, away=False) == []                 # at the PC: Auren says it there
    sent = {m["kind"]: m for m in a.tick(d, away=True)}
    assert set(sent) == {"reminder", "command", "agent"}
    assert sent["reminder"]["title"] == "Reminder due" and sent["reminder"]["body"].startswith("stretch · ")
    assert sent["command"]["title"] == "Command finished" and sent["command"]["body"] == "build exited 2."
    assert sent["agent"]["title"] == "Agent finished" and sent["agent"]["body"] == "Claude finished on desk."
    assert a.tick(d, away=False) == []                 # back, but not said yet: they stay
    del q[0]                                           # the reminder was said
    assert a.tick(d, away=False) == [{"type": "alert.clear", "id": sent["reminder"]["id"]}]
    d.settings["phone.alerts"] = False
    assert {m["id"] for m in a.tick(d, away=True)} == {sent["command"]["id"], sent["agent"]["id"]}


def test_the_phone_server_routes_alert_action_and_a_new_phone_gets_open_alerts(keyed, monkeypatch):
    d = AlertDaemon()
    a = _alerts()
    monkeypatch.setattr(phone_features, "_alerts", a)
    monkeypatch.setattr(phone_features, "_task", object())      # no watch loop in this test
    d.ask("Send the email?", ago=100)
    [msg] = a.tick(d, away=True)

    async def go():
        hub = phone_server.Hub(d)
        c = _conn()
        hub.conns.add(c)
        phone_features._connected(hub, c)
        got = c.out.get_nowait()
        ack = await hub.request(c, {"type": "alert.action", "id": msg["id"], "action": "approve", "biometric": True,
                                    "signature": _sign(msg["id"], "approve", msg["challenge"])})
        await asyncio.sleep(0)
        return got, ack, c.out.get_nowait()

    got, ack, clear = asyncio.run(go())
    assert {**got, "ttl": 0} == {**msg, "ttl": 0} and 195 <= got["ttl"] <= 200     # ttl from the questions' expiry
    assert ack == {"type": "ack", "id": msg["id"], "status": "approved 1"}
    assert clear == {"type": "alert.clear", "id": msg["id"]} and d.answered


def test_a_reconnecting_phone_gets_only_what_is_still_open(keyed, monkeypatch):
    d, a = AlertDaemon(), _alerts()
    monkeypatch.setattr(phone_features, "_alerts", a)
    monkeypatch.setattr(phone_features, "_task", object())
    d.ask("Send the email?")
    [approval] = a.tick(d, away=True)
    d._proactive.queue.items.append({"key": "r1", "kind": "reminder", "text": "Reminder: stretch.", "at": 0})
    [reminder] = a.tick(d, away=True)
    d.tools.confirmations.waiting = []                  # answered at the PC; no tick has run since

    async def go():
        hub = phone_server.Hub(d)
        stays, comes = _conn("p2"), _conn("p1")
        hub.conns |= {stays, comes}
        phone_features._connected(hub, comes)
        return [comes.out.get_nowait() for _ in range(comes.out.qsize())], stays.out.get_nowait()

    got, told = asyncio.run(go())
    assert got[0] == {"type": "alert.clear", "id": approval["id"]}          # the recent clear first
    assert [m["id"] for m in got[1:]] == [reminder["id"]]                   # the approval isn't replayed
    assert told == {"type": "alert.clear", "id": approval["id"]}            # the phone already there drops it too


# --- the mirror ------------------------------------------------------------------------------------------

DEVICES = "List of devices attached\n"


def adb(answers: dict):
    calls = []

    def run(args):
        calls.append(args)
        return answers.get(args[0], "")
    run.calls = calls
    return run


def test_mirror_picks_usb_first_then_a_connected_wireless_one_then_wireless_debugging():
    both = DEVICES + ("192.168.1.5:41235 device product:x model:Pixel transport_id:2\n"
                      "0A1B2C device usb:1-2 product:x model:Pixel transport_id:1\n")
    assert android.pick_device(adb({"devices": both})) == "0A1B2C"
    wifi = DEVICES + "adb-0A1B-xyz._adb-tls-connect._tcp device product:x transport_id:3\n0B offline\n"
    assert android.pick_device(adb({"devices": wifi})) == "adb-0A1B-xyz._adb-tls-connect._tcp"
    run = adb({"devices": DEVICES, "mdns": "List of discovered mdns services\n"
               "adb-0A1B-xyz\t_adb-tls-pairing._tcp\t192.168.1.5:37001\n"
               "adb-0A1B-xyz\t_adb-tls-connect._tcp\t192.168.1.5:41235\n",
               "connect": "connected to 192.168.1.5:41235\n"})
    assert android.pick_device(run) == "192.168.1.5:41235"
    assert run.calls[-1] == ["connect", "192.168.1.5:41235"]


def test_no_device_gives_the_pairing_steps():
    run = adb({"devices": DEVICES, "mdns": "List of discovered mdns services\n"})
    with pytest.raises(android.PhoneError, match="Pair device with pairing code") as e:
        android.pick_device(run)
    assert "adb pair <ip:port> <code>" in str(e.value)


@pytest.fixture
def scrcpy(monkeypatch, tmp_path):
    """scrcpy on the PATH, a fake process table (pid -> (executable, start time)) and kill."""
    monkeypatch.setattr(config, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(android, "_proc", None)
    monkeypatch.setattr(android, "STOP_WAIT", 0.05)
    monkeypatch.setattr(android.shutil, "which", lambda name: "/usr/bin/" + name)
    procs: dict = {}
    monkeypatch.setattr(android, "_identity", lambda pid: procs.get(pid))
    killed: list = []
    stubborn: set = set()

    def kill(pid, sig):
        killed.append((pid, sig))
        if pid not in stubborn:
            procs.pop(pid, None)
    monkeypatch.setattr(android.os, "kill", kill)
    started: list = []

    def popen(cmd, **kw):
        started.append((cmd, kw))
        procs[4242] = ("scrcpy", "777")
        return SimpleNamespace(pid=4242, poll=lambda: None, wait=lambda timeout=None: 0)
    return SimpleNamespace(procs=procs, killed=killed, stubborn=stubborn, started=started, popen=popen,
                           record=tmp_path / "phone-mirror.json")


def test_mirror_runs_scrcpy_and_stops_only_the_one_it_started(scrcpy, monkeypatch):
    monkeypatch.setattr(android.shutil, "which", lambda name: None)
    with pytest.raises(android.PhoneError, match=r"install scrcpy \((sudo pacman|brew install)"):
        android.mirror(True)
    monkeypatch.setattr(android.shutil, "which", lambda name: "/usr/bin/" + name)
    usb = adb({"devices": DEVICES + "0A1B2C device usb:1-2\n"})
    assert "opened the phone mirror" in android.mirror(True, run=usb, popen=scrcpy.popen)
    cmd, kw = scrcpy.started[0]
    assert cmd == ["scrcpy", "-s", "0A1B2C", "--window-title", "Auren · Phone", "--stay-awake"]
    assert kw["start_new_session"] is True
    rec = json.loads(scrcpy.record.read_text())
    assert (rec["pid"], rec["exe"], rec["start"]) == (4242, "scrcpy", "777")
    assert "already open" in android.mirror(True, run=usb, popen=scrcpy.popen) and len(scrcpy.started) == 1
    assert android.mirror(False) == "closed the phone mirror" and scrcpy.killed == [(4242, android.signal.SIGTERM)]
    assert not scrcpy.record.exists()
    assert (config.RUNTIME_DIR / "phone-mirror.lock").exists()


def test_a_reused_pid_is_never_stopped(scrcpy):
    scrcpy.record.write_text(json.dumps({"pid": 999, "exe": "scrcpy", "start": "777"}))
    scrcpy.procs[999] = ("scrcpy", "901")                      # a newer scrcpy, not the one recorded
    assert android.mirror(False) == "the phone mirror isn't open"
    scrcpy.record.write_text(json.dumps({"pid": 999, "exe": "scrcpy", "start": "777"}))
    scrcpy.procs[999] = ("bash", "777")                        # another program altogether
    assert android.mirror(False) == "the phone mirror isn't open"
    scrcpy.record.write_text(json.dumps({"pid": 999, "exe": "bash", "start": "777"}))    # a record not of scrcpy
    assert android.mirror(False) == "the phone mirror isn't open"
    assert scrcpy.killed == [] and not scrcpy.record.exists()


def test_a_mirror_that_wont_close_keeps_its_record(scrcpy):
    usb = adb({"devices": DEVICES + "0A1B2C device usb:1-2\n"})
    android.mirror(True, run=usb, popen=scrcpy.popen)
    scrcpy.stubborn.add(4242)
    assert android.mirror(False) == "error: the phone mirror (pid 4242) didn't close"
    assert scrcpy.killed == [(4242, android.signal.SIGTERM), (4242, android.signal.SIGKILL)]
    assert json.loads(scrcpy.record.read_text())["pid"] == 4242          # still known, to stop later
    scrcpy.stubborn.clear()
    assert android.mirror(False) == "closed the phone mirror" and not scrcpy.record.exists()


def test_starting_and_stopping_the_mirror_take_turns(scrcpy):
    usb = adb({"devices": DEVICES + "0A1B2C device usb:1-2\n"})
    inside = threading.Event()
    release = threading.Event()

    def slow_popen(cmd, **kw):
        inside.set()
        assert release.wait(2)
        return scrcpy.popen(cmd, **kw)
    opened = concurrent.futures.Future()
    threading.Thread(target=lambda: opened.set_result(android.mirror(True, run=usb, popen=slow_popen)),
                     daemon=True).start()
    assert inside.wait(2)
    closed = concurrent.futures.Future()
    threading.Thread(target=lambda: closed.set_result(android.mirror(False)), daemon=True).start()
    time.sleep(0.1)
    assert not closed.done()                                   # waits for the start to finish
    release.set()
    assert "opened the phone mirror" in opened.result(2)
    assert closed.result(2) == "closed the phone mirror"       # and then stops the one it started


def test_identity_reads_this_process(tmp_path):
    import os
    import sys
    exe, start = android._identity(os.getpid())
    assert exe == os.path.basename(os.path.realpath(sys.executable)) and start.isdigit()
    assert android._identity(2 ** 22 + 1) is None


def test_a_noisy_screen_is_tidied():
    assert android.tidy("== App\n\n[1] Row\nDivider\nDivider\nDivider\n  \n[2] Next") == \
        "== App\n[1] Row\nDivider (×3)\n[2] Next"
