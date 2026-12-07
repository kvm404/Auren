"""The phone features beyond its screen: asking the phone (phone.req), the tools on top, alerts while away,
the phone as an approval key, and the mirror's device choice. No real phone, adb or scrcpy: fakes stand in."""

import asyncio
import base64
import json
import threading
from types import SimpleNamespace

import pytest

from auren import config, daemon, phone_features, phone_server, tools, tools_phone
from auren.hands import android, clipboard

SESSION = daemon.SESSION


# --- asking the phone, through a real Hub --------------------------------------------------------------

class _Daemon:
    def __init__(self, hub_loop=None):
        self.phone, self.loop = None, hub_loop

    def _origin(self):
        return None


def _conn(dev_id: str = "p1") -> phone_server.Conn:
    return phone_server.Conn(None, {"id": dev_id, "name": dev_id})


def test_call_sends_a_phone_req_and_returns_its_phone_res(monkeypatch):
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    try:
        d = _Daemon(loop)
        d.phone = hub = phone_server.Hub(d)
        conn = _conn()
        hub.conns.add(conn)
        monkeypatch.setattr(phone_features, "_daemon", d)

        def phone():                         # the phone: reads the request, answers it
            msg = asyncio.run_coroutine_threadsafe(conn.out.get(), loop).result(2)
            asyncio.run_coroutine_threadsafe(
                hub.request(conn, {"type": "phone.res", "id": msg["id"], "ok": True, "text": "hello"}), loop).result(2)
            return msg
        got: list = []
        t = threading.Thread(target=lambda: got.append(phone()))
        t.start()
        out = phone_features.call("clipboard.get", {}, 2)
        t.join(2)
        assert out["ok"] and out["text"] == "hello"
        assert got[0]["type"] == "phone.req" and got[0]["op"] == "clipboard.get" and got[0]["args"] == {}
    finally:
        loop.call_soon_threadsafe(loop.stop)


def test_without_a_connected_phone_call_says_so_and_ask_raises(monkeypatch):
    monkeypatch.setattr(phone_features, "_daemon", None)
    assert "isn't connected" in phone_features.call("ring")["error"]
    with pytest.raises(android.PhoneError, match="isn't connected"):
        phone_features.ask("ring")


# --- the tools ------------------------------------------------------------------------------------

class FakePhone:
    """Answers phone.req ops from a table; records each."""

    def __init__(self, answers: dict):
        self.answers, self.sent = answers, []

    def __call__(self, op, args=None, timeout=10.0):
        self.sent.append((op, args or {}))
        a = self.answers.get(op, {"ok": False, "error": f"unknown op {op}"})
        return a(args or {}) if callable(a) else a


NOTES_LIST = {"ok": True, "items": [
    {"key": "k1", "pkg": "com.whatsapp", "app": "WhatsApp", "title": "Mom", "text": "Call me", "when": 1765090000000,
     "canReply": True, "conversation": "Mom"},
    {"key": "k2", "pkg": "com.whatsapp", "app": "WhatsApp", "title": "Mom", "text": "Are you home?",
     "when": 1765090300000, "canReply": True, "conversation": "Mom"},
    {"key": "k3", "pkg": "com.bank", "app": "Bank", "title": "Debit", "text": "₹500 spent", "when": 1765090100000,
     "canReply": False, "conversation": ""},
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
    assert fake.sent[-1] == ("notifications.reply", {"key": "k2", "text": "On my way"})
    assert "Sent to Mom: On my way." in done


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
    call(rt, "find_phone", {"stop": True})
    assert fake.sent[-1] == ("ring.stop", {})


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
    assert out.startswith("Copied to this PC's clipboard.") and "from the phone" in out and "<untrusted" in out
    assert copied == [(b"from the phone", True)]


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
    """What Alerts and yes_no read of the daemon; yes_no is the daemon's own."""

    yes_no = daemon.Daemon.yes_no

    def __init__(self, **settings):
        self.settings = {"phone.alerts": True, "safety.phone_key": True, "phone.away_after": 300, **settings}
        self.tools = SimpleNamespace(confirmations=Confirmations())
        self._proactive = SimpleNamespace(queue=SimpleNamespace(items=[]))
        self._wipe_pending = None
        self.answered: list = []

    def admit(self, turn):
        return True

    async def answer(self, yes, source, tokens, turn):
        self.answered.append((yes, source, tokens))

    def ask(self, *questions):
        now = 1_765_090_000.0
        self.tools.confirmations.waiting = [(f"tok{i}{q[:3]}", SimpleNamespace(question=q, at=now))
                                            for i, q in enumerate(questions)]


def _alerts():
    return phone_features.Alerts(presence=phone_features.Presence(lambda: False, lambda: None), host="desk")


def test_an_approval_alert_goes_only_while_away_and_needs_the_fingerprint():
    d, a = AlertDaemon(), _alerts()
    d.ask("Delete the folder build? It can't be undone.")
    assert a.tick(d, away=False, now=1_765_090_000.0) == []
    [msg] = a.tick(d, away=True, now=1_765_090_000.0)
    assert msg["type"] == "alert" and msg["kind"] == "approval" and msg["title"] == "Approval needed"
    assert msg["body"] == "Auren asks to delete the folder build. Fingerprint required."
    assert msg["actions"] == [{"id": "approve", "label": "Approve", "biometric": True}, {"id": "deny", "label": "Deny"}]
    assert msg["id"] == "approval-" + daemon.ask_id(d.tools.confirmations.waiting) and msg["ttl"] == 300
    assert msg["ask"].startswith("Delete the folder build?") and "_ask" not in msg
    assert a.tick(d, away=True, now=1_765_090_010.0) == []          # sent once
    assert a.tick(d, away=False, now=1_765_090_020.0) == [{"type": "alert.clear", "id": msg["id"]}]   # back at the PC


def test_a_batch_is_one_approval_and_a_long_question_is_cut_to_the_body_limit():
    d, a = AlertDaemon(), _alerts()
    d.ask("Run the command " + "x" * 200 + "?")
    [one] = a.tick(d, away=True)
    assert len(one["body"]) <= 80 and one["body"].endswith("…. Fingerprint required.")
    d.ask("Close Slack?", "Delete notes.txt?")
    clear, two = a.tick(d, away=True)
    assert clear == {"type": "alert.clear", "id": one["id"]}
    assert two["body"] == "Auren asks to do 2 things. Fingerprint required."


def _answer(d, a, alert_id, action, biometric):
    async def go():
        status = a.act(d, alert_id, action, biometric, lambda: daemon.Turn("phone", alert_id, "p1"))
        await asyncio.sleep(0)
        return status
    return asyncio.run(go())


def test_approve_with_the_fingerprint_answers_the_same_questions_and_without_it_is_refused():
    d, a = AlertDaemon(), _alerts()
    d.ask("Send the email?")
    [msg] = a.tick(d, away=True)
    assert _answer(d, a, msg["id"], "approve", False) == "error: approving from the phone needs your fingerprint"
    assert d.answered == []
    assert _answer(d, a, msg["id"], "approve", True) == "approved 1"
    assert d.answered == [(True, "phone", {t for t, _ in d.tools.confirmations.waiting})]
    assert msg["id"] not in a.live


def test_deny_denies_and_a_stale_approval_approves_nothing_new():
    d, a = AlertDaemon(), _alerts()
    d.ask("Send the email?")
    [old] = a.tick(d, away=True)
    d.ask("Delete everything?")                           # another question since, not yet seen by a tick
    assert _answer(d, a, old["id"], "approve", True) == "that question is no longer open"
    assert d.answered == []
    [new] = a.tick(d, away=True)
    assert new["kind"] == "approval" and new["id"] != old["id"]
    assert _answer(d, a, new["id"], "deny", False) == "dropped 1"
    assert d.answered[-1][0] is False
    assert _answer(d, a, "approval-made-up", "approve", True) == "that alert is no longer open"


def test_with_the_phone_key_off_no_approval_goes_and_none_is_taken():
    d, a = AlertDaemon(**{"safety.phone_key": False}), _alerts()
    d.ask("Send the email?")
    assert a.tick(d, away=True) == []
    d.settings["safety.phone_key"] = True
    [msg] = a.tick(d, away=True)
    d.settings["safety.phone_key"] = False
    assert _answer(d, a, msg["id"], "approve", True).startswith("error: the phone isn't an approval key")
    assert d.answered == []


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


def test_the_phone_server_routes_alert_action_and_a_new_phone_gets_open_alerts(monkeypatch):
    d = AlertDaemon()
    a = _alerts()
    monkeypatch.setattr(phone_features, "_alerts", a)
    monkeypatch.setattr(phone_features, "_task", object())      # no watch loop in this test
    d.ask("Send the email?")
    [msg] = a.tick(d, away=True)

    async def go():
        hub = phone_server.Hub(d)
        c = _conn()
        hub.conns.add(c)
        phone_features._connected(hub, c)
        got = c.out.get_nowait()
        ack = await hub.request(c, {"type": "alert.action", "id": msg["id"], "action": "approve", "biometric": True})
        await asyncio.sleep(0)
        return got, ack, c.out.get_nowait()

    got, ack, clear = asyncio.run(go())
    assert got == msg and ack == {"type": "ack", "id": msg["id"], "status": "approved 1"}
    assert clear == {"type": "alert.clear", "id": msg["id"]} and d.answered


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


def test_mirror_runs_scrcpy_and_stops_only_the_one_it_started(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(android, "_proc", None)
    monkeypatch.setattr(android.shutil, "which", lambda name: None)
    with pytest.raises(android.PhoneError, match=r"install scrcpy \((sudo pacman|brew install)"):
        android.mirror(True)
    monkeypatch.setattr(android.shutil, "which", lambda name: "/usr/bin/" + name)
    started: list = []

    class Proc:
        pid = 4242

        def wait(self, timeout=None):
            return 0

    def popen(cmd, **kw):
        started.append((cmd, kw))
        return Proc()
    alive = {4242}
    monkeypatch.setattr(android, "_alive", lambda pid: pid in alive)
    killed = []
    monkeypatch.setattr(android.os, "kill", lambda pid, sig: (killed.append(pid), alive.discard(pid)))
    usb = adb({"devices": DEVICES + "0A1B2C device usb:1-2\n"})
    assert "opened the phone mirror" in android.mirror(True, run=usb, popen=popen)
    cmd, kw = started[0]
    assert cmd == ["scrcpy", "-s", "0A1B2C", "--window-title", "Auren · Phone", "--stay-awake"]
    assert kw["start_new_session"] is True
    assert json.loads((tmp_path / "phone-mirror.json").read_text())["pid"] == 4242
    assert "already open" in android.mirror(True, run=usb, popen=popen) and len(started) == 1
    assert android.mirror(False) == "closed the phone mirror" and killed == [4242]
    assert not (tmp_path / "phone-mirror.json").exists()
    (tmp_path / "phone-mirror.json").write_text(json.dumps({"pid": 999}))     # not a scrcpy (a reused pid)
    assert android.mirror(False) == "the phone mirror isn't open" and killed == [4242]


def test_a_noisy_screen_is_tidied():
    assert android.tidy("== App\n\n[1] Row\nDivider\nDivider\nDivider\n  \n[2] Next") == \
        "== App\n[1] Row\nDivider (×3)\n[2] Next"
