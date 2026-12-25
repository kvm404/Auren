"""A listen that the user forgets to send: the reminder, the send by itself, and auto-send."""

import asyncio
import json

import pytest

from auren import daemon, ears, settings
from auren.tools import Runtime

# --- when to remind and when to send ---------------------------------------------------------------

@pytest.mark.parametrize(("quiet", "heard", "autosend", "after", "what"), [
    (1.0, True, False, 5, ""),            # a short pause: keep listening
    (3.0, True, False, 5, "remind"),      # auto-send off: remind after 3 s
    (11.9, True, False, 5, "remind"),
    (12.0, True, False, 5, "send"),       # ... and send after 12 s
    (4.9, True, True, 5, ""),             # auto-send on: no reminder, its own delay
    (5.0, True, True, 5, "send"),
    (2.0, True, True, 2, "send"),
    (11.0, False, False, 5, ""),          # nothing said yet: room to think, no reminder
    (11.0, False, True, 2, ""),           # ... even with auto-send on
    (12.0, False, True, 2, "send"),       # nothing said in 12 s: stop (it ends as "didn't catch that")
])
def test_what_a_quiet_listen_does(quiet, heard, autosend, after, what):
    assert daemon.after_quiet(quiet, heard, autosend, after) == what


def test_auto_send_is_off_by_default_and_waits_five_seconds():
    values = settings.defaults()
    assert values["autosend"] is False and values["autosendAfter"] == 5


# --- counting words -----------------------------------------------------------------------------------

class _Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    c = _Clock()
    monkeypatch.setattr(ears.time, "perf_counter", c)
    return c


def _heard(session, partial="", final=None):
    """A Turn message: live text, or (final=) the end of the turn."""
    if final is not None:
        session.finals.append(final)
        session.partial = session.shown = ""
        session._turn_ended(final)
    else:
        session.partial = session.shown = partial      # held: the screen has all of it
        session._heard_live(partial)


def _listen(clock):
    s = ears.Listening([])
    s.opened_at = clock.now
    return s


def test_quiet_counts_from_the_start_until_the_first_word(clock):
    s = _listen(clock)
    clock.now += 4
    assert s.quiet_seconds == 4 and s.words == 0
    _heard(s, "open")
    clock.now += 1
    assert s.quiet_seconds == 1 and s.words == 1


def test_only_new_words_reset_the_quiet(clock):
    s = _listen(clock)
    _heard(s, "open spotify and play")
    clock.now += 2
    _heard(s, "open Spotify and")                  # a partial being revised isn't speech
    _heard(s, final="Open Spotify and play.")      # the final of what was already heard
    assert s.quiet_seconds == 2
    _heard(s, "something")                         # the next turn starts
    assert s.quiet_seconds == 0 and s.text == "Open Spotify and play. something"


def test_words_only_the_final_has_were_said_before_the_silence(clock):
    # Measured on a real stream: the live text stopped at 23 words, and the final, 10.5 s later (the
    # turn-silence end), had 26. Counting those 3 as talking pushed the 12 s send to ~22 s.
    s = _listen(clock)
    _heard(s, "and tell me are you able to do")
    clock.now += 10.5
    _heard(s, final="And tell me, are you able to do it or not?")
    assert s.quiet_seconds == 10.5 and s.words == 11
    _heard(s, "thanks")                            # talking again after it
    assert s.quiet_seconds == 0 and s.words == 12


def test_a_final_written_shorter_than_its_partial_is_not_speech(clock):
    s = _listen(clock)
    _heard(s, "set a timer for twenty five minutes")
    clock.now += 3
    _heard(s, final="Set a timer for 25 minutes.")
    assert s.quiet_seconds == 3 and s.words == 6
    _heard(s, "please")                            # the next turn's first word counts, though the final was shorter
    assert s.quiet_seconds == 0


def test_the_mic_still_speaking_holds_the_clock_until_its_words_come(clock):
    # The last words of a sentence often arrive only with the final transcript.
    s = _listen(clock)
    s._hear_level(0.1)                             # the room
    _heard(s, "are you able to do")
    clock.now += 1.5
    s._hear_level(0.6)                             # "it or not?", not written yet
    clock.now += 1
    s._hear_level(0.1)
    assert s.quiet_seconds == 1


def test_noise_holds_the_clock_for_a_moment_at_most(clock):
    s = _listen(clock)
    s._hear_level(0.1)
    _heard(s, "play music")
    for _ in range(10):                            # a loud fan or music, for 10 s after the last word
        clock.now += 1
        s._hear_level(0.5)
    assert s.quiet_seconds == 10 - ears.TAIL


def test_digital_silence_is_not_the_room(clock):
    # pw-record can start with exact zeros; taken as the room's level, any hum would count as speech.
    s = _listen(clock)
    s._hear_level(0.0)
    s._hear_level(0.15)                            # the room
    _heard(s, "open spotify")
    clock.now += 1
    s._hear_level(0.25)                            # a little louder: not speech (8 dB over the room is)
    clock.now += 1
    assert s.floor == 0.15 and s.quiet_seconds == 2


def test_sound_before_the_first_word_is_not_talking(clock):
    s = _listen(clock)
    s._hear_level(0.1)
    clock.now += 4
    s._hear_level(0.7)
    assert s.quiet_seconds == 4


# --- the daemon -------------------------------------------------------------------------------------

class _Session:
    """A listen. With `steps`, (quiet seconds, words) per check of the quiet watch; after the last, the key is
    pressed. Without, the test sets quiet_seconds and words itself."""

    def __init__(self, d, steps=None, quiet=0.0, words=0):
        self.d, self.steps = d, iter(steps) if steps is not None else None
        self.words, self.held_seconds, self.text, self.quiet = words, 1.0, "open spotify", quiet
        self.cancelled, self.hold, self.error = 0, False, None

    @property
    def quiet_seconds(self):
        if self.steps is not None:
            try:
                self.quiet, self.words = next(self.steps)
            except StopIteration:
                self.d.listening = None              # the user pressed the key (the last check sees no change)
        return self.quiet

    @quiet_seconds.setter
    def quiet_seconds(self, value):
        self.quiet = value

    async def cancel(self):
        self.cancelled += 1


class _Level:
    def set(self, value):
        pass


class _Harness(daemon.Daemon):
    def __init__(self, tmp_path, autosend=False, after=5):
        self.settings = {"voice": True, "brain": "auto", "voiceName": "Everly", "safety": "ask",
                         "autosend": autosend, "autosendAfter": after}
        self.tools = Runtime(tmp_path / "tools.sock")
        self.voice = self.profile = None
        self.listening = None
        self.level = _Level()
        self.state, self.shown, self.released, self.cancelled, self.pressed = "idle", [], 0, 0, 0
        self.fail_on = None                          # "remind" or "release": that step raises

    def set_state(self, state, detail="", **extra):
        if self.fail_on == "remind" and extra.get("remind"):
            raise OSError("disk full")
        self.state = state
        self.shown.append((state, detail, extra))

    def _refresh_state(self):
        pass

    async def release(self):
        self.listening = None
        if self.fail_on == "release":
            raise RuntimeError("speech service broke")
        self.released += 1
        self.state = "thinking"
        return "heard"

    async def cancel(self):
        self.cancelled += 1
        self.listening = None

    async def press(self, fresh=False, hold=False):
        self.pressed += 1
        self.held = hold
        return "listening"


def _watch(tmp_path, monkeypatch, steps, autosend=False, after=5, fail_on=None, hold=False):
    monkeypatch.setattr(daemon, "QUIET_TICK", 0)

    async def go():
        d = _Harness(tmp_path, autosend, after)
        d.fail_on = fail_on
        session = d.listening = _Session(d, steps)
        session.hold = hold
        await d._watch_quiet(session, fresh=False)
        return d, session

    return asyncio.run(go())


def test_off_it_reminds_once_and_then_sends(tmp_path, monkeypatch, _no_notices):
    d, _ = _watch(tmp_path, monkeypatch, [(1, 2), (3, 2), (5, 2), (9, 2), (12, 2)])
    reminders = [s for s in d.shown if s[2].get("remind")]
    assert reminders == [("listening", "open spotify", {"fresh": False, "remind": True})]
    assert d.released == 1
    assert any("Press Super+A to send" in cmd for cmd in _no_notices)


def test_talking_again_takes_the_reminder_away_and_it_can_come_back(tmp_path, monkeypatch):
    d, _ = _watch(tmp_path, monkeypatch, [(3, 2), (0.5, 4), (3.2, 4)])
    assert [s[2].get("remind", False) for s in d.shown] == [True, False, True]
    assert d.released == 0


def test_a_revised_partial_keeps_the_reminder(tmp_path):
    # AssemblyAI re-sends the live text without new words (seen on a real stream): the bubble must keep the
    # reminder, and lose it once new words come.
    d = _Harness(tmp_path)
    s = d.listening = _Session(d, quiet=4, words=2)
    d._show_listening(s, fresh=False)
    assert d.shown[-1] == ("listening", "open spotify", {"fresh": False, "remind": True}) and d._reminding
    s.quiet_seconds = 0.1
    d._show_listening(s, fresh=False)
    assert d.shown[-1] == ("listening", "open spotify", {"fresh": False}) and not d._reminding


def test_live_text_from_an_earlier_listen_changes_nothing(tmp_path):
    d = _Harness(tmp_path)
    old = _Session(d, quiet=1, words=2)
    d.listening = _Session(d)
    d._show_listening(old, fresh=False)
    assert d.shown == []


def test_on_it_sends_after_its_delay_without_a_reminder(tmp_path, monkeypatch):
    d, _ = _watch(tmp_path, monkeypatch, [(1, 2), (3, 2), (4.9, 2), (5, 2)], autosend=True, after=5)
    assert d.shown == [] and d.released == 1


def test_nothing_said_stops_after_twelve_seconds_without_a_reminder(tmp_path, monkeypatch):
    d, _ = _watch(tmp_path, monkeypatch, [(3, 0), (8, 0), (12, 0)], autosend=True, after=2)
    assert d.shown == [] and d.released == 1


def test_the_two_minute_cap_still_sends(tmp_path, monkeypatch):
    monkeypatch.setattr(daemon, "MAX_LISTEN", 0.5)
    d, _ = _watch(tmp_path, monkeypatch, [(0, 5)], autosend=True)
    assert d.released == 1


def test_a_failing_watch_stops_the_listen(tmp_path, monkeypatch, _no_notices):
    # The watch also enforces the 2-minute cap: dying silently would leave the mic open and billing.
    d, _ = _watch(tmp_path, monkeypatch, [(3, 2)], fail_on="remind")
    assert d.cancelled == 1 and d.listening is None
    assert any("Auren stopped listening" in " ".join(map(str, cmd)) for cmd in _no_notices)


def test_a_failing_send_still_closes_the_mic(tmp_path, monkeypatch):
    d, session = _watch(tmp_path, monkeypatch, [(12, 2)], fail_on="release")
    assert session.cancelled == 1 and d.state == "error"
    assert d.shown[-1][1] == "Something went wrong while listening. Please try again."


def test_the_key_pressed_just_after_a_send_by_itself_does_nothing(tmp_path, monkeypatch):
    d, _ = _watch(tmp_path, monkeypatch, [(12, 2)])

    async def press():
        return await d.command("talk")

    assert d.state == "thinking" and asyncio.run(press()) == "already sent"
    assert d.cancelled == 0 and d.pressed == 0


def test_a_slow_final_transcript_does_not_shorten_the_moment(tmp_path, monkeypatch):
    # The send waits for the final transcript (up to seconds): the moment counts from when it's done.
    now = [1000.0]
    monkeypatch.setattr(daemon.time, "monotonic", lambda: now[0])

    class Slow(_Harness):
        async def release(self):
            now[0] += 3
            return await super().release()

    monkeypatch.setattr(daemon, "QUIET_TICK", 0)

    async def go():
        d = Slow(tmp_path)
        d.listening = _Session(d, [(12, 2)])
        await d._watch_quiet(d.listening, fresh=False)
        now[0] += 1
        return d, await d.command("talk")

    d, reply = asyncio.run(go())
    assert reply == "already sent" and d.cancelled == 0 and d.pressed == 0


def test_the_key_talks_again_once_the_moment_is_over(tmp_path):
    d = _Harness(tmp_path)
    d._sent_by_itself = daemon.time.monotonic() - daemon.ALREADY_SENT - 0.1
    assert asyncio.run(d.command("talk")) == "listening" and d.pressed == 1


def test_after_nothing_was_said_the_key_is_a_new_try(tmp_path, monkeypatch):
    d, _ = _watch(tmp_path, monkeypatch, [(12, 0)])
    d.state = "idle"
    assert asyncio.run(d.command("talk")) == "listening" and d.pressed == 1


def test_the_autosend_command_saves_and_checks(tmp_path):
    async def go():
        d = _Harness(tmp_path)
        return d, [await d.command(c) for c in
                   ("autosend on", "autosend after 3", "autosend after 40", "autosend maybe", "autosend toggle")]

    d, replies = asyncio.run(go())
    assert replies[0] == "autosend on, after 5 s"
    assert replies[1] == "autosend on, after 3 s"
    assert replies[2].startswith("autosend after should be from 1 to 15")
    assert replies[3].startswith("usage:")
    assert replies[4] == "autosend off, after 3 s"
    saved, _ = settings.read(settings.CONFIG_FILE.read_text())
    assert saved["autosend"] is False and saved["autosendAfter"] == 3


# --- hold to talk: `auren-ctl start` on the key's press, `stop` on its release --------------------------

def test_a_held_key_is_never_reminded_or_sent_by_itself(tmp_path, monkeypatch):
    # Thinking for twenty seconds with the key down is not "gone quiet": only letting go sends.
    d, _ = _watch(tmp_path, monkeypatch, [(3, 2), (12, 2), (20, 2), (40, 0)], hold=True)
    assert d.shown == [] and d.released == 0


def test_a_held_key_with_auto_send_on_still_waits_for_the_release(tmp_path, monkeypatch):
    d, _ = _watch(tmp_path, monkeypatch, [(6, 2), (30, 2)], autosend=True, after=2, hold=True)
    assert d.shown == [] and d.released == 0


def test_a_held_key_still_stops_at_the_two_minute_cap(tmp_path, monkeypatch):
    # A release that never arrives must not leave the mic open and billing.
    monkeypatch.setattr(daemon, "MAX_LISTEN", 0.5)
    d, _ = _watch(tmp_path, monkeypatch, [(0, 5)], hold=True)
    assert d.released == 1


def test_start_listens_as_a_hold_and_stop_sends(tmp_path):
    async def go():
        d = _Harness(tmp_path)
        assert await d.command("start") == "listening"
        assert d.pressed == 1 and d.held is True
        d.listening = _Session(d)
        d.listening.hold = True
        assert await d.command("stop") == "heard" and d.released == 1
        return d

    asyncio.run(go())


def test_the_toggle_key_is_not_a_hold(tmp_path):
    async def go():
        d = _Harness(tmp_path)
        d.held = None
        assert await d.command("talk") == "listening"
        assert d.held is False
        return d

    asyncio.run(go())


def test_the_release_of_the_hold_key_doesnt_send_a_listen_the_toggle_key_started(tmp_path):
    async def go():
        d = _Harness(tmp_path)
        d.listening = _Session(d)                      # started by Super+A
        assert await d.command("stop") == "not holding" and d.released == 0 and d.listening is not None

    asyncio.run(go())


def test_a_release_that_overtakes_its_press_leaves_no_mic_open(tmp_path):
    """start and stop are two processes: on a release just as the hold registers, stop can arrive first."""
    async def go():
        d = _Harness(tmp_path)
        await d.command("stop")                        # nothing to send yet
        assert await d.command("start") == "already released"
        assert d.pressed == 0 and d.listening is None
        assert await d.command("start") == "listening" and d.pressed == 1      # held again at once: a new one
        d.listening = None
        await d.command("stop")
        d._let_go -= 1                                 # and an old `stop` holds nothing back
        assert await d.command("start") == "listening" and d.pressed == 2

    asyncio.run(go())


class _Mic:
    """A Listening whose mic takes a while to start."""

    made: list = []

    def __init__(self, *args, **kwargs):
        self.gate, self.cancelled, self.hold, self.held_seconds = asyncio.Event(), 0, False, 0.0
        self.text, self.words = "", 0
        _Mic.made.append(self)

    async def start(self):
        await self.gate.wait()

    async def cancel(self):
        self.cancelled += 1


def test_a_tap_that_ends_while_the_mic_starts_closes_the_mic_when_it_opens(tmp_path, monkeypatch):
    # Without this the mic and the speech connection stayed open, with nobody to stop them.
    monkeypatch.setattr(daemon, "Listening", _Mic)
    monkeypatch.setattr(daemon.Daemon, "_show", lambda self, *a, **k: None)
    _Mic.made = []

    class Real(daemon.Daemon):
        def __init__(self):
            self.settings = {"voice": True, "autosend": False, "autosendAfter": 5}
            self.tools = Runtime(tmp_path / "tools.sock")
            self.voice = self.profile = self.phone = self.listening = None
            self.vocab, self._open, self._finishing, self._hearing = [], (), {}, None
            self.level, self.state = _Level(), "idle"

        def set_state(self, state, detail="", **extra):
            self.state = state

    async def go():
        d = Real()
        pressing = asyncio.create_task(d.command("start"))
        await asyncio.sleep(0.05)                      # the mic is starting...
        assert await d.command("stop") == "too short"  # ...and the key is already up
        _Mic.made[0].gate.set()
        assert await pressing == "cancelled"
        return d

    d = asyncio.run(go())
    assert _Mic.made[0].cancelled == 2 and d.listening is None and d.state == "idle"


def test_a_reply_waits_for_a_held_key_to_come_up(tmp_path):
    """A hold started while Auren worked: the reply that arrives meanwhile plays after the key is up, not into the mic."""
    from types import SimpleNamespace

    order = []

    async def go():
        d = _Harness(tmp_path)
        d.listening = SimpleNamespace(hold=True)

        async def say(text):
            order.append("reply")

        d.say = say

        async def release():
            await asyncio.sleep(0.25)
            order.append("key up")
            d.listening = None

        await asyncio.gather(d._say("Sent it to Sam.", None), release())

    asyncio.run(go())
    assert order == ["key up", "reply"]


def test_a_mic_that_fails_to_start_after_a_tap_leaves_the_newer_hold_alone(tmp_path, monkeypatch):
    class Failing(_Mic):
        async def start(self):
            await self.gate.wait()
            raise RuntimeError("no mic")

    made = []

    def listening(*args, **kwargs):
        made.append(Failing(*args, **kwargs) if not made else _Mic(*args, **kwargs))
        return made[-1]

    monkeypatch.setattr(daemon, "Listening", listening)
    monkeypatch.setattr(daemon.Daemon, "_show", lambda self, *a, **k: None)
    monkeypatch.setattr(daemon.Daemon, "_notify", lambda self, *a, **k: None)

    class Real(daemon.Daemon):
        def __init__(self):
            self.settings = {"voice": True, "autosend": False, "autosendAfter": 5}
            self.tools = Runtime(tmp_path / "tools.sock")
            self.voice = self.profile = self.phone = self.listening = None
            self.vocab, self._open, self._finishing, self._hearing = [], (), {}, None
            self.level, self.state = _Level(), "idle"

        def set_state(self, state, detail="", **extra):
            self.state = state

    async def go():
        d = Real()
        first = asyncio.create_task(d.command("start"))
        await asyncio.sleep(0.05)
        assert await d.command("stop") == "too short"              # the tap ends while the first mic starts
        second = asyncio.create_task(d.command("start"))
        await asyncio.sleep(0.05)
        made[1].gate.set()
        assert await second == "listening"                         # the second hold is open...
        made[0].gate.set()
        assert (await first).startswith("error")                   # ...when the first mic fails
        assert d.listening is made[1]                              # and it is still the hold
        return d

    asyncio.run(go())


# --- when the speech service fails ----------------------------------------------------------------------------

def _fails(monkeypatch, server=None, url="", timeout=8, **serving):
    """A real Listening against a local speech service that behaves like `server` (or against `url`)."""
    import websockets

    async def go(url):
        monkeypatch.setattr(ears, "URL", url)
        monkeypatch.setattr(ears, "secret", lambda name: "key")
        audio = asyncio.Queue()
        session = ears.Listening([], audio=audio)
        await session.start()
        audio.put_nowait(b"\0\0" * 1600)
        await asyncio.wait([asyncio.create_task(session._done.wait())], timeout=0.5)
        text = await session.finish(timeout=timeout)
        return session, text

    async def serve():
        if server is None:
            return await go(url)
        async with websockets.serve(server, "127.0.0.1", 0, **serving) as srv:
            return await go(f"ws://127.0.0.1:{srv.sockets[0].getsockname()[1]}")

    return asyncio.run(serve())


def _refuses(reason, code=1008):
    """As AssemblyAI does it: an Error message with its reason, then a close that only points at it."""
    async def server(ws):
        await ws.send(json.dumps({"type": "Error", "error_code": code, "error": reason}))
        await ws.close(code, "See Error message for details")
    return server


@pytest.mark.parametrize(("reason", "code", "told"), [
    ("Unauthorized Connection: Too many concurrent sessions", 1008, "Wait a minute and try again."),
    ("Unauthorized Connection: Invalid API key", 1008, "Check your AssemblyAI key and account."),
    ("Unauthorized Connection: Insufficient funds", 1008, "out of credit. Add funds"),
    ("Session Cancelled: An error occurred", 3005, "had a problem. Try again"),
])
def test_a_refusal_is_told_with_what_to_do(monkeypatch, caplog, reason, code, told):
    session, text = _fails(monkeypatch, _refuses(reason, code))
    assert text == "" and told in session.error
    assert reason in caplog.text and str(code) in caplog.text       # the service's own words are kept in the log


def test_a_dropped_connection_is_told(monkeypatch):
    async def drops(ws):
        await ws.send(json.dumps({"type": "Begin"}))
        ws.transport.abort()

    session, _ = _fails(monkeypatch, drops)
    assert session.error == "Lost the connection to the speech service. Please say it again."


def test_no_network_says_to_check_it(monkeypatch):
    session, _ = _fails(monkeypatch, url="ws://127.0.0.1:1")
    assert session.error == "Can't reach the speech service. Check your internet connection."


def test_sent_before_the_connection_times_out_says_to_check_the_network_too(monkeypatch):
    import socket

    with socket.socket() as hang:                 # takes the connection and never answers
        hang.bind(("127.0.0.1", 0))
        hang.listen()
        session, _ = _fails(monkeypatch, url=f"ws://127.0.0.1:{hang.getsockname()[1]}", timeout=0.2)
    assert session.error == "Can't reach the speech service. Check your internet connection."


def test_a_connected_service_that_stays_silent_is_told(monkeypatch):
    async def silent(ws):
        await ws.send(json.dumps({"type": "Begin"}))
        await ws.wait_closed()

    session, _ = _fails(monkeypatch, silent, timeout=0.2)
    assert session.error == "The speech service didn't answer. Please say it again."


@pytest.mark.parametrize(("status", "told"), [
    (401, "Check your AssemblyAI key"),
    (429, "Wait a minute"),
    (503, "had a problem"),
])
def test_a_refused_handshake_is_told(monkeypatch, status, told):
    session, _ = _fails(monkeypatch, _refuses(""), process_request=lambda ws, request: ws.respond(status, "no"))
    assert told in session.error


def test_a_microphone_that_cant_be_opened_says_what_to_do(monkeypatch):
    async def missing(*args, **kwargs):
        raise FileNotFoundError("pw-record")

    monkeypatch.setattr(ears, "secret", lambda name: "key")
    monkeypatch.setattr(ears, "MAC", False)
    monkeypatch.setattr(ears.asyncio, "create_subprocess_exec", missing)
    with pytest.raises(RuntimeError, match="pw-record, which isn't installed"):
        asyncio.run(ears.Listening([]).start())


# --- a listen that failed: ended at once, and a part of what was said is never sent ----------------------------

def _turn(transcript, end=True):
    return json.dumps({"type": "Turn", "transcript": transcript, "end_of_turn": end})


def _serves(*turns, then="drop", before_drop=0.0):
    """Begin, the turns, then: drop the connection, close it cleanly, or wait for the send and drop or answer."""
    async def server(ws):
        await ws.send(json.dumps({"type": "Begin"}))
        for turn in turns:
            await ws.send(turn)
        if then == "close":
            await ws.close()
            return
        if then != "drop":
            async for message in ws:
                if isinstance(message, str) and "ForceEndpoint" in message:
                    break
        if then == "answer":
            await ws.send(_turn("delete the old logs but keep this week's"))
        await asyncio.sleep(before_drop)
        ws.transport.abort()
    return server


@pytest.mark.parametrize("server", [
    _serves(_turn("delete the old logs"), _turn("but keep", end=False)),               # dropped while talking
    _serves(_turn("delete the old logs"), then="drop at send"),                        # ... or before the last final
    _serves(_turn("delete the old logs"), then="close"),                               # ended by the service
])
def test_a_part_of_what_was_said_is_marked_as_cut_short(monkeypatch, server):
    session, text = _fails(monkeypatch, server)
    assert text == "delete the old logs" and session.cut_short and session.error


def test_a_drop_after_the_final_text_is_harmless(monkeypatch):
    session, text = _fails(monkeypatch, _serves(then="answer"))
    assert text == "delete the old logs but keep this week's" and not session.cut_short


def test_words_left_unfinished_by_a_silent_service_are_cut_short(monkeypatch):
    async def server(ws):
        await ws.send(json.dumps({"type": "Begin"}))
        await ws.send(_turn("delete the old logs"))
        await ws.send(_turn("but keep", end=False))
        await ws.wait_closed()

    session, text = _fails(monkeypatch, server, timeout=0.2)
    assert session.cut_short and session.error == "The speech service didn't answer. Please say it again."


class _DeadMic:
    """pw-record that exits after one chunk (the device went away)."""

    def __init__(self):
        self.stdout, self.returncode, self.chunks = self, 1, [b"\0\0" * 1600]

    async def read(self, n):
        return self.chunks.pop() if self.chunks else b""


def test_a_microphone_that_stops_by_itself_is_told(monkeypatch):
    import websockets

    async def server(ws):
        await ws.send(json.dumps({"type": "Begin"}))
        async for message in ws:
            if isinstance(message, str) and "Terminate" in message:
                ended.append(True)
                await ws.send(json.dumps({"type": "Termination"}))
                break

    async def start(*args, **kwargs):
        return _DeadMic()

    ended = []

    async def go():
        async with websockets.serve(server, "127.0.0.1", 0) as srv:
            monkeypatch.setattr(ears, "URL", f"ws://127.0.0.1:{srv.sockets[0].getsockname()[1]}")
            monkeypatch.setattr(ears, "secret", lambda name: "key")
            monkeypatch.setattr(ears, "MAC", False)
            monkeypatch.setattr(ears.asyncio, "create_subprocess_exec", start)
            session = ears.Listening([])
            await session.start()
            await asyncio.wait_for(session._done.wait(), 3)
            await asyncio.sleep(0.2)
            await session.cancel()
            return session

    session = asyncio.run(go())
    assert session.error == "The microphone stopped. Check that it's connected and try again." and session.cut_short
    assert ended == [True]                            # the service heard the session end


def test_a_listen_that_is_cancelled_has_not_failed(monkeypatch):
    import websockets

    async def server(ws):
        await ws.send(json.dumps({"type": "Begin"}))
        await ws.wait_closed()

    async def go():
        async with websockets.serve(server, "127.0.0.1", 0) as srv:
            monkeypatch.setattr(ears, "URL", f"ws://127.0.0.1:{srv.sockets[0].getsockname()[1]}")
            monkeypatch.setattr(ears, "secret", lambda name: "key")
            session = ears.Listening([], audio=asyncio.Queue())
            await session.start()
            await asyncio.sleep(0.1)
            await session.cancel()
            await asyncio.sleep(0.05)
            return session

    assert asyncio.run(go()).error is None


def test_a_failed_listen_ends_at_once_even_while_the_key_is_held(tmp_path, monkeypatch):
    monkeypatch.setattr(daemon, "QUIET_TICK", 0.01)
    monkeypatch.setattr(daemon.notice, "show", lambda *a, **k: None)
    d = _Harness(tmp_path)
    d.listening = session = _Session(d, quiet=0.0, words=2)
    session.hold, session.error = True, "Lost the connection to the speech service. Please say it again."
    asyncio.run(asyncio.wait_for(d._watch_quiet(session, fresh=False), 1))
    assert d.released == 1


@pytest.mark.parametrize(("cut_short", "sent"), [(True, []), (False, ["open spotify"])])
def test_only_a_whole_transcript_is_sent(tmp_path, monkeypatch, cut_short, sent):
    d = _Harness(tmp_path)
    asked, told = [], []

    async def respond(text, **kwargs):
        asked.append(text)

    async def finish():
        return "open spotify"

    monkeypatch.setattr(daemon.Daemon, "_notify", lambda self, *a, **k: told.append(a))
    d.respond, d._finishing = respond, {}
    d.listening = session = _Session(d, words=2)
    session.finish, session.error, session.cut_short = finish, "Lost the connection.", cut_short

    async def go():
        out = await daemon.Daemon._release(d)
        await asyncio.sleep(0)
        return out

    out = asyncio.run(go())
    assert asked == sent
    if cut_short:
        assert out == "error" and d.state == "error" and told[0][1] == "Lost the connection."


def test_a_microphone_that_dies_hands_free_sends_nothing(monkeypatch):
    """The end of the audio would have made the service finish the sentence, and hands-free sends what's final."""
    import websockets

    async def server(ws):
        await ws.send(json.dumps({"type": "Begin"}))
        async for message in ws:
            if isinstance(message, bytes):                 # what was heard before the mic died, finished
                await ws.send(_turn("delete the old logs"))

    async def start(*args, **kwargs):
        return _DeadMic()

    async def go():
        async with websockets.serve(server, "127.0.0.1", 0) as srv:
            monkeypatch.setattr(ears, "URL", f"ws://127.0.0.1:{srv.sockets[0].getsockname()[1]}")
            monkeypatch.setattr(ears, "secret", lambda name: "key")
            monkeypatch.setattr(ears, "MAC", False)
            monkeypatch.setattr(ears.asyncio, "create_subprocess_exec", start)
            ended = []
            session = ears.Listening([], on_end=lambda: ended.append(True))
            await session.start()
            await asyncio.sleep(0.3)
            text = await asyncio.wait_for(session.finish(), 1)        # known to have failed: no waiting
            return session, ended, text

    session, ended, text = asyncio.run(go())
    assert ended == [] and text == "" and session.cut_short and "microphone stopped" in session.error


def test_words_after_the_last_final_are_cut_short():
    session = ears.Listening([])
    session.error, session.partial = "Lost the connection.", "but keep"
    session._final.set()
    assert session.cut_short


@pytest.mark.parametrize(("again", "events"), [(False, ["error", "closed"]), (True, ["closed"])])
def test_a_failed_listen_reports_before_its_turn_ends_and_not_over_a_new_one(tmp_path, monkeypatch, again, events):
    """A phone names the reason from the state, so it goes out before the turn's end."""
    d, seen = _Harness(tmp_path), []
    monkeypatch.setattr(daemon.Daemon, "_notify", lambda self, *a, **k: None)
    d._close = lambda turn: seen.append("closed")
    d.set_state = lambda state, detail="", **k: seen.append(state)
    d._finishing = {}
    d.listening = session = _Session(d, words=2)

    async def finish():
        if again:
            d.listening = _Session(d)                # pressed again while this one was finishing
        return ""

    session.finish, session.error = finish, "Lost the connection."

    async def go():
        await daemon.Daemon._release(d)
        await asyncio.sleep(0)

    asyncio.run(go())
    assert seen == events


def test_microphone_selection_reconnects_without_overwriting_preference(tmp_path, monkeypatch):
    from auren import microphones

    def node(kind, name):
        return {"type": "PipeWire:Interface:Node", "info": {"props": {
            "media.class": kind, "node.name": name, "node.description": name.title()}}}

    nodes = [node("Audio/Source", "headset"), node("Audio/Source/Virtual", "virtual mic"),
             node("Audio/Sink", "speakers"), node("Audio/Source", "speakers.monitor")]
    monkeypatch.setattr(microphones, "inputs", lambda: microphones.pipewire_inputs(nodes))
    monkeypatch.setattr(ears, "MAC", False)
    monkeypatch.setattr(ears, "secret", lambda key: "test")
    commands = []

    async def record(*args, **kwargs):
        commands.append(args)
        raise OSError("stop before connecting to speech service")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", record)

    async def go():
        d = _Harness(tmp_path)
        assert json.loads(await d.command("microphones")) == [
            {"label": "Headset", "value": "headset"}, {"label": "Virtual Mic", "value": "virtual%20mic"}]
        assert (await d.command("microphone speakers")).startswith("Unknown")
        await d.command("microphone virtual%20mic")
        mic = nodes.pop(1)
        for connected in (False, True):
            if connected:
                nodes.append(mic)
            session = ears.Listening([])
            session.microphone = settings.current()["microphone"]
            assert session.microphone == "virtual%20mic"
            with pytest.raises(RuntimeError, match="Couldn't open"):
                await session.start()
        assert "--target" not in commands[0]
        assert commands[1][:3] == ("pw-record", "--target", "virtual mic")
        await d.command("microphone default")
        assert settings.current()["microphone"] == "default"

    asyncio.run(go())
