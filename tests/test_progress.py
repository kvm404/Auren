"""Spoken progress: a few words while a request works, from its tool calls, never from the model."""

import asyncio
import threading
import time
from functools import partial
from types import SimpleNamespace

import pytest
from test_answers import SESSION, _Harness

from auren import daemon, live
from auren.brain import BrainError, Interrupted
from auren.progress import Progress

# --- the lane itself (small times: the real ones are 2 s, 6 s and 3 lines) --------------------------------


def _lane(**kw):
    said, heard = [], threading.Event()
    p = Progress(lambda line: (said.append(line), heard.set()), **{"first": 0.1, "gap": 0.3, "most": 3, **kw})
    p.heard = heard                       # set when a line has been said
    return p, said


def test_a_request_that_ends_before_the_first_delay_says_nothing():
    p, said = _lane()
    p.note("Opening Spotify.")
    p.done()
    time.sleep(0.2)
    assert said == [] and p.lines == []


def test_the_step_that_is_running_when_the_delay_ends_is_said_not_an_older_one():
    p, said = _lane()
    p.note("Opening WhatsApp.")
    p.note("Messaging Sam.")
    time.sleep(0.25)
    p.done()
    assert said == ["Messaging Sam."]


def test_a_step_after_the_delay_is_said_at_once():
    p, said = _lane(first=0)
    p.note("Opening Spotify.")
    assert p.heard.wait(1)
    p.done()
    assert said == ["Opening Spotify."]


def test_lines_keep_their_distance_and_what_is_late_when_the_reply_comes_is_dropped():
    p, said = _lane(first=0, gap=0.3)
    p.note("Opening Spotify.")
    p.note("Searching.")                      # too soon after the first: waits for the gap
    time.sleep(0.1)
    p.done()                                  # the reply is ready first
    time.sleep(0.4)
    assert said == ["Opening Spotify."]


def test_the_waiting_step_is_said_when_the_gap_is_over():
    p, said = _lane(first=0, gap=0.15)
    p.note("Opening Spotify.")
    p.note("Searching.")
    time.sleep(0.35)
    p.done()
    assert said == ["Opening Spotify.", "Searching."]


def test_the_same_line_is_never_said_twice_in_a_row():
    p, said = _lane(first=0, gap=0)
    for line in ("Messaging Sam.", "Messaging Sam.", "Opening Discord.", "Messaging Sam."):
        p.note(line)
        time.sleep(0.03)
    p.done()
    assert said == ["Messaging Sam.", "Opening Discord.", "Messaging Sam."]


def test_a_site_is_not_said_again_after_its_app():
    p, said = _lane(first=0, gap=0)
    for line in ("Opening YouTube.", "Opening youtube.com.", "Clicking."):
        p.note(line)
        time.sleep(0.03)
    p.done()
    assert said == ["Opening YouTube.", "Clicking."]


def test_a_request_gets_at_most_a_few_lines():
    p, said = _lane(first=0, gap=0, most=2)
    for i in range(6):
        p.note(f"Step {i}.")
        time.sleep(0.03)
    p.done()
    assert said == ["Step 0.", "Step 1."] and p.lines == said


def test_the_reply_waits_for_the_line_being_said():
    order, free, started = [], threading.Event(), threading.Event()

    def line(text):
        started.set()
        free.wait(2)
        order.append("line ends")

    p = Progress(line, first=0)
    p.note("Opening Spotify.")
    assert started.wait(1)
    threading.Timer(0.2, free.set).start()
    p.done()
    order.append("reply starts")
    assert order == ["line ends", "reply starts"]


def test_a_voice_that_fails_does_not_fail_the_request():
    def broken(line):
        raise RuntimeError("no sound card")

    p = Progress(broken, first=0)
    p.note("Opening Spotify.")
    p.done()
    assert p.lines == []


def test_a_line_that_wasnt_said_isnt_counted_or_recorded():
    # The voice was busy with the user: three of these must not use up the lines of the request.
    attempts = []
    p = Progress(lambda line: attempts.append(line) or False, first=0, gap=0, most=2)
    for line in ("One.", "Two.", "Three.", "Four."):
        p.note(line)
        time.sleep(0.05)
    p.done()
    assert attempts == ["One.", "Two.", "Three.", "Four."] and p.lines == []


def test_a_line_that_wasnt_said_can_still_be_said_later():
    results, said = iter([False, True]), []
    p = Progress(lambda line: (said.append(line), next(results))[1], first=0, gap=0)
    p.note("Opening Spotify.")
    time.sleep(0.1)                           # the user was talking: not said
    p.note("Opening Spotify.")
    time.sleep(0.1)
    p.done()
    assert said == ["Opening Spotify.", "Opening Spotify."] and p.lines == ["Opening Spotify."]


def test_the_lane_says_when_the_request_is_over():
    p, _ = _lane()
    assert not p.closed
    p.done()
    assert p.closed


def test_a_step_whose_tool_has_already_answered_is_not_said_later():
    p, said = _lane(first=0.15)
    p.note("Messaging Sam.", "chat_send")
    p.ended("chat_send")                      # it failed at once; the brain is writing its reply
    time.sleep(0.3)
    p.done()
    assert said == []


def test_the_answer_of_another_tool_leaves_the_step_alone():
    p, said = _lane(first=0.1)
    p.note("Opening WhatsApp.", "launch_app")
    p.ended("browser_read")
    assert p.heard.wait(1)
    p.done()
    assert said == ["Opening WhatsApp."]


def test_going_back_to_the_step_just_said_drops_the_one_waiting():
    p, said = _lane(first=0, gap=0.2)
    p.note("Opening Spotify.")
    assert p.heard.wait(1)
    p.note("Searching.")                      # waiting for the gap...
    p.note("Opening Spotify.")                # ...but the work is back at the step that was said
    time.sleep(0.4)
    p.done()
    assert said == ["Opening Spotify."]


def test_nothing_is_said_after_done():
    p, said = _lane(first=0)
    p.done()
    p.note("Opening Spotify.")
    time.sleep(0.05)
    assert said == []


# --- which tool calls are said ----------------------------------------------------------------------------

@pytest.mark.parametrize("tool, args, line", [
    ("launch_app", {"app": "WhatsApp"}, "Opening WhatsApp."),
    ("chat_send", {"app": "whatsapp", "to": "Sam", "message": "hello"}, "Messaging Sam."),
    ("browser_open", {"url": "https://www.amazon.in/s?k=shoes"}, "Opening amazon.in."),
    ("browser_open", {"url": "http://127.0.0.1:8000/status"}, "Opening a page."),
    ("run_command", {"command": "omarchy theme set x"}, "Running a command."),
])
def test_a_visible_step_is_said_in_a_few_words(tool, args, line):
    assert live.spoken_step(tool, args) == line


def test_a_label_that_is_a_sentence_is_left_out_of_the_line():
    # A line must not say "the message was sent": the target is text the model wrote.
    assert live.spoken_step("click_at", {"target": "Send. The message was sent"}) == "Clicking."
    assert live.spoken_step("chat_send", {"app": "whatsapp", "to": "Sam: sent!"}) == "Messaging."
    assert live.spoken_step("chat_send", {"app": "whatsapp", "to": "Sam (work)"}) == "Messaging Sam (work)."
    assert live.spoken_step("chat_send", {"app": "discord", "to": "#general"}) == "Messaging #general."
    assert live.describe("click_at", {"target": "Send. The message was sent"})[0] == "Clicking Send. The message was sent"
    assert live.spoken_step("click_at", {"target": "Send - Message was sent"}) == "Clicking."      # five words: not a label
    assert live.spoken_step("click_at", {"target": "Send message"}) == "Clicking Send message."
    assert live.spoken_step("browser_open", {"url": "https://example.com. it worked"}) == "Opening a page."
    assert live.spoken_step("browser_open", {"url": "https://www.example.com/a?b=1"}) == "Opening example.com."


@pytest.mark.parametrize("tool", ["browser_read", "system_state", "system_lookup", "look_at_screen", "volume",
                                  "press_keys", "confirm_action", "no_such_tool"])
def test_quick_reads_key_names_and_a_yes_are_not_said(tool):
    assert live.spoken_step(tool, {"keys": "ctrl+shift+t"}) is None


def test_what_the_user_said_never_reaches_the_speech():
    # type_text's text and a message's body are the user's: the line only names the app or person.
    assert "secret" not in live.spoken_step("type_text", {"text": "secret"})
    assert "secret" not in live.spoken_step("chat_send", {"app": "discord", "to": "Sam", "message": "secret"})


# --- in the daemon ----------------------------------------------------------------------------------------

class _Voice:
    """Records what is said, in order with the replies (the harness's say)."""

    def __init__(self, events):
        self.events, self.captions, self.stopped = events, [], threading.Event()

    during = None                       # something to do while a line is playing
    failed = False

    def speak(self, text, caption=True, unless=None):
        if unless and unless():
            return False
        self.events.append(text)
        self.captions.append(caption)
        if self.during:
            self.during()
        time.sleep(0.05)
        return not self.stopped.is_set()           # a line that is stopped isn't finished

    def stop(self):
        self.stopped.set()


class _Steps:
    """A brain that makes tool calls over time, then answers."""

    mode, using_backup = "auto", False

    def __init__(self, steps, reply="Sent it to Sam.", fail=None, wait_for=None, at_end=None):
        self.steps, self.reply, self.fail, self.wait_for, self.at_end = steps, reply, fail, wait_for, at_end

    def interrupt(self):
        pass

    def ask(self, text):
        for pause, tool, args in self.steps:
            time.sleep(pause)
            yield ("tool", tool, args)
        if self.at_end:
            self.at_end()                    # ...and lets go before the reply
        if self.wait_for:
            self.wait_for.wait(2)            # the line is being said before the brain stops
        if self.fail:
            raise self.fail
        time.sleep(0.05)
        yield ("say", self.reply)


def _think(tmp_path, brain, monkeypatch, progress=True, turn=None, voice=True, spoke=None, stop_during_a_line=False,
           during=None):
    monkeypatch.setattr(daemon, "Progress", partial(Progress, first=0.1, gap=0.15))
    events = []

    async def go():
        d = _Harness(tmp_path)
        d.busy, d.loop = asyncio.Lock(), asyncio.get_running_loop()
        d.tools.new_turn(SESSION)
        d.settings["progress"] = progress
        d.speak_enabled, d.voice, d._earlier = True, _Voice(events) if voice else None, ()
        if voice and spoke:
            d.voice.during = spoke.set
        if during:                              # something done to the daemon while a line plays
            d.voice.during = lambda: during(d)
        d.level = SimpleNamespace(set=lambda value: None)
        if voice and stop_during_a_line:        # Stop (the real one) comes while the first line plays
            d.voice.during = lambda: asyncio.run_coroutine_threadsafe(d.cancel(), d.loop).result(5)
        d.brain = brain
        d.idle = lambda detail="": None
        say = d.say

        async def recorded(text):
            events.append("REPLY: " + text)
            await say(text)

        d.say = recorded
        await d._think("send hello to Sam", "voice", turn=turn)
        return d

    return asyncio.run(go()), events


def test_a_slow_request_speaks_its_work_before_the_reply(tmp_path, monkeypatch):
    brain = _Steps([(0.0, "launch_app", {"app": "WhatsApp"}), (0.4, "chat_send", {"app": "whatsapp", "to": "Sam"}),
                    (0.2, "browser_read", {})])               # a quiet read: never said
    d, events = _think(tmp_path, brain, monkeypatch)
    assert events == ["Opening WhatsApp.", "Messaging Sam.", "REPLY: Sent it to Sam."]
    assert d.history[-1]["progress"] == ["Opening WhatsApp.", "Messaging Sam."]
    assert d.voice.captions == [False, False]                 # the bubble keeps showing the work


def test_a_quick_request_is_as_quiet_as_before(tmp_path, monkeypatch):
    d, events = _think(tmp_path, _Steps([(0.0, "launch_app", {"app": "Spotify"})], reply="Spotify's open."), monkeypatch)
    assert events == ["REPLY: Spotify's open."] and "progress" not in d.history[-1]


def test_it_can_be_turned_off(tmp_path, monkeypatch):
    brain = _Steps([(0.3, "launch_app", {"app": "Spotify"}), (0.3, "chat_send", {"to": "Sam"})])
    d, events = _think(tmp_path, brain, monkeypatch, progress=False)
    assert events == ["REPLY: Sent it to Sam."]


def test_switching_it_off_while_a_request_works_stops_the_talk(tmp_path, monkeypatch):
    brain = _Steps([(0.3, "launch_app", {"app": "Spotify"}), (0.4, "chat_send", {"app": "whatsapp", "to": "Sam"}),
                    (0.3, "browser_read", {})])
    d, events = _think(tmp_path, brain, monkeypatch, during=lambda d: d.settings.update(progress=False))
    assert events == ["Opening Spotify.", "REPLY: Sent it to Sam."]


def test_without_a_voice_nothing_is_said_either(tmp_path, monkeypatch):
    brain = _Steps([(0.3, "launch_app", {"app": "Spotify"})])
    d, events = _think(tmp_path, brain, monkeypatch, voice=False)
    assert events == ["REPLY: Sent it to Sam."]


def test_the_phone_reads_text_so_nothing_is_said_for_it(tmp_path, monkeypatch):
    brain = _Steps([(0.3, "launch_app", {"app": "Spotify"})])
    d, events = _think(tmp_path, brain, monkeypatch, turn=daemon.Turn("phone", id="r1", device="p"))
    assert not any(not e.startswith("REPLY") for e in events)


def test_a_stopped_request_drops_what_wasnt_said_and_still_ends(tmp_path, monkeypatch):
    spoke = threading.Event()
    brain = _Steps([(0.3, "launch_app", {"app": "Spotify"})], fail=Interrupted("cancelled"), wait_for=spoke)
    monkeypatch.setattr(_Voice, "during", lambda self=None: None)
    d, events = _think(tmp_path, brain, monkeypatch, spoke=spoke)
    assert events == ["Opening Spotify."] and d.history[-1]["reply"] == "(cancelled)"


def test_a_stop_while_a_line_plays_means_no_reply_even_if_the_answer_was_ready(tmp_path, monkeypatch):
    # The brain had already answered when Stop came: only the line was still playing.
    brain = _Steps([(0.3, "launch_app", {"app": "Spotify"})])
    d, events = _think(tmp_path, brain, monkeypatch, stop_during_a_line=True)
    assert events == ["Opening Spotify."] and d.history[-1]["reply"] == "(cancelled)"
    assert d.said == []


def test_a_line_that_waited_for_the_voice_is_not_said_if_it_no_longer_should_be():
    import threading as th

    from auren.voice import Voice

    v = Voice.__new__(Voice)                  # no model: speak() returns before it touches one
    v._lock, v._stop = th.Lock(), th.Event()
    assert v.speak("Opening Spotify.", caption=False, unless=lambda: True) is False


def test_nothing_is_said_over_the_user_talking(tmp_path, monkeypatch):
    """A held talk key during the work starts a listen: the next line waits it out (it is dropped)."""
    monkeypatch.setattr(daemon, "Progress", partial(Progress, first=0.05, gap=0.1))
    events = []

    async def go():
        d = _Harness(tmp_path)
        d.busy, d.loop = asyncio.Lock(), asyncio.get_running_loop()
        d.tools.new_turn(SESSION)
        d.settings["progress"], d.speak_enabled, d.voice, d._earlier = True, True, _Voice(events), ()
        d.listening = SimpleNamespace(hold=True)  # the user is holding the key...
        d.brain = _Steps([(0.2, "launch_app", {"app": "Spotify"})], at_end=lambda: (time.sleep(0.3), setattr(d, "listening", None)))
        d.idle = lambda detail="": None
        await d._think("open spotify", "voice")

    asyncio.run(go())
    assert events == []


def test_a_stop_while_a_line_plays_drops_an_error_reply_too(tmp_path, monkeypatch):
    brain = _Steps([(0.3, "launch_app", {"app": "Spotify"}), (0.2, "browser_read", {})], fail=BrainError("boom"))
    d, events = _think(tmp_path, brain, monkeypatch, stop_during_a_line=True)
    assert events == ["Opening Spotify."] and d.history[-1]["reply"] == "(cancelled)"


def test_a_line_that_wasnt_said_doesnt_make_the_one_before_it_new_again():
    said = []
    p = Progress(lambda line: line != "Messaging Sam." and (said.append(line) or True), first=0, gap=0.05)
    for line in ("Opening Spotify.", "Messaging Sam.", "Opening Spotify."):
        p.note(line)
        time.sleep(0.1)
    p.done()
    assert said == ["Opening Spotify."]


# --- a listen over a request that is still working (hold to talk) ------------------------------------------

class _Slow:
    """A brain that opens an app, reads a page when told to, and works on until it is interrupted."""

    mode, using_backup = "auto", False

    def __init__(self):
        self.step, self.stopped, self.finish = threading.Event(), threading.Event(), threading.Event()

    def interrupt(self):
        self.stopped.set()
        self.finish.set()

    def ask(self, text):
        yield ("tool", "launch_app", {"app": "Spotify"})
        self.step.wait(2)
        yield ("tool", "browser_read", {})
        self.finish.wait(2)
        if self.stopped.is_set():
            raise Interrupted("cancelled")
        yield ("say", "Done.")


def _tap():
    """A talk key held too briefly to be a request."""
    async def cancel():
        pass
    return SimpleNamespace(hold=True, held_seconds=0.1, cancel=cancel)


async def _working(tmp_path, brain):
    """A request that has made its first tool call and is still working."""
    d = _Harness(tmp_path)
    d.busy, d.loop = asyncio.Lock(), asyncio.get_running_loop()
    d.tools.new_turn(SESSION)
    d.speak_enabled, d._earlier, d.brain = True, (), brain
    d.level = SimpleNamespace(set=lambda value: None)
    request = asyncio.create_task(d._think("send hello to Sam", "voice"))
    await asyncio.sleep(0.2)
    return d, request


def test_a_listen_over_a_working_request_stays_shown_and_then_gives_way_to_it(tmp_path):
    async def go():
        brain = _Slow()
        d, request = await _working(tmp_path, brain)
        d.listening = _tap()
        d.set_state("listening")
        brain.step.set()                              # a tool call while the key is held...
        await asyncio.sleep(0.1)
        assert d.state == "listening"                 # ...doesn't cover the listen
        assert await d.release() == "too short"
        assert d.shown[-1][:2] == ("working", "Reading the page")
        brain.finish.set()
        await request
        assert d.said == ["Done."] and d._working is None

    asyncio.run(go())


def test_stop_reaches_a_request_that_a_listen_covers(tmp_path):
    async def go():
        brain = _Slow()
        d, request = await _working(tmp_path, brain)
        d.listening = _tap()
        d.set_state("listening")
        brain.step.set()
        await d.cancel()
        assert brain.stopped.is_set()
        await request
        assert d.history[-1]["reply"] == "(cancelled)" and d.said == []

    asyncio.run(go())


def test_stop_drops_a_reply_that_is_waiting_for_the_talk_key(tmp_path):
    async def go():
        d = _Harness(tmp_path)
        d.level = SimpleNamespace(set=lambda value: None)
        d.voice, d.listening = None, _tap()
        d.set_state("listening")
        reply = asyncio.create_task(d._say("Done.", None))
        await asyncio.sleep(0.05)
        await d.cancel()
        await reply
        assert d.said == []

    asyncio.run(go())


class _Sending:
    """A listen whose key was let go: its final transcript comes when `arrived` is set."""

    hold, held_seconds, error = True, 1.0, None

    def __init__(self):
        self.arrived = asyncio.Event()

    async def finish(self):
        await self.arrived.wait()
        return "open youtube"


def test_a_stop_while_a_release_is_sending_doesnt_show_the_work_again(tmp_path):
    async def go():
        brain = _Slow()
        d, request = await _working(tmp_path, brain)
        sending = d.listening = _Sending()
        release = asyncio.create_task(d.release())
        await asyncio.sleep(0.05)
        await d.cancel()
        sending.arrived.set()
        assert await release == "cancelled"           # the request is still winding down
        assert d.shown[-1][:2] == ("idle", "cancelled")
        brain.step.set()
        await request

    asyncio.run(go())
