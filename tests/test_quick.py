"""Exact commands (volume, brightness, media) are done by the daemon itself: no brain turn, and only whole sentences."""

import pytest
from test_answers import SESSION, _Brain, _run

from auren import daemon, quick, tools
from auren.hands import desktop as hands_desktop
from auren.mac import desktop as mac_desktop
from auren.profile import collect

_LINUX_MEDIA = hands_desktop.media         # the real one, before the fakes below replace it


# --- the grammar -----------------------------------------------------------------------------------

@pytest.mark.parametrize("text, tool, args", [
    ("volume up", "volume", {"action": "up"}),
    ("volume down", "volume", {"action": "down"}),
    ("turn the volume up", "volume", {"action": "up"}),
    ("put the volume down", "volume", {"action": "down"}),
    ("turn up the volume", "volume", {"action": "up"}),
    ("turn down the volume", "volume", {"action": "down"}),
    ("volume up by 15", "volume", {"action": "up", "amount": 15}),
    ("volume down by 10 percent", "volume", {"action": "down", "amount": 10}),
    ("increase the volume", "volume", {"action": "up"}),
    ("raise volume by 20", "volume", {"action": "up", "amount": 20}),
    ("decrease the volume by 10%", "volume", {"action": "down", "amount": 10}),
    ("lower the volume", "volume", {"action": "down"}),
    ("reduce the volume by 5 percent", "volume", {"action": "down", "amount": 5}),
    ("set the volume to 40", "volume", {"action": "set", "amount": 40}),
    ("set volume to 40 percent", "volume", {"action": "set", "amount": 40}),
    ("set the volume to 0", "volume", {"action": "set", "amount": 0}),
    ("increase the brightness to 100%", "brightness", {"action": "set", "amount": 100}),
    ("Increase the brightness to 100%.", "brightness", {"action": "set", "amount": 100}),
    ("lower the volume to 30 percent", "volume", {"action": "set", "amount": 30}),
    ("raise the volume to 50", "volume", {"action": "set", "amount": 50}),
    ("turn up the volume to 80", "volume", {"action": "set", "amount": 80}),
    ("turn down the brightness to 20 percent", "brightness", {"action": "set", "amount": 20}),
    ("decrease the volume to 10", "volume", {"action": "set", "amount": 10}),
    ("reduce the brightness to 0", "brightness", {"action": "set", "amount": 0}),
    ("Increase the volume to full.", "volume", {"action": "set", "amount": 100}),
    ("set the volume to 100", "volume", {"action": "set", "amount": 100}),
    ("volume up by 100", "volume", {"action": "up", "amount": 100}),
    ("volume to full", "volume", {"action": "set", "amount": 100}),
    ("raise the volume to max", "volume", {"action": "set", "amount": 100}),
    ("increase the volume to maximum", "volume", {"action": "set", "amount": 100}),
    ("turn up the volume to full", "volume", {"action": "set", "amount": 100}),
    ("mute", "volume", {"action": "mute"}),
    ("unmute", "volume", {"action": "mute"}),
    ("mute the volume", "volume", {"action": "mute"}),
    ("unmute the sound", "volume", {"action": "mute"}),
    ("brightness up", "brightness", {"action": "up"}),
    ("turn the brightness down", "brightness", {"action": "down"}),
    ("brightness down by 30", "brightness", {"action": "down", "amount": 30}),
    ("increase the brightness by 20 percent", "brightness", {"action": "up", "amount": 20}),
    ("lower brightness", "brightness", {"action": "down"}),
    ("set the brightness to 70", "brightness", {"action": "set", "amount": 70}),
    ("brightness to max", "brightness", {"action": "set", "amount": 100}),
    ("pause", "media", {"action": "pause"}),
    *[(f"{verb} the {noun}", "media", {"action": action})
      for verb, action in (("pause", "pause"), ("resume", "play"))
      for noun in ("music", "song", "playback", "media")],
    ("resume", "media", {"action": "play"}),
    ("play", "media", {"action": "play"}),
    *[(f"{head} {noun}", "media", {"action": action})
      for head, action in (("next", "next"), ("skip", "next"), ("skip this", "next"), ("previous", "previous"))
      for noun in ("song", "track")],
])
def test_each_shape_is_matched_with_its_tool_and_arguments(text, tool, args):
    fast = quick.match(text)
    assert fast and (fast.tool, fast.args) == (tool, args)


def test_mute_and_unmute_say_which_state_they_want():
    assert quick.match("mute").muted is True and quick.match("unmute the volume").muted is False
    assert quick.match("volume down").muted is None


@pytest.mark.parametrize("text, tool, args", [
    ("Hey Orange, volume down.", "volume", {"action": "down"}),
    ("Okay, Auren, mute", "volume", {"action": "mute"}),
    ("um, so aaron turn the volume up", "volume", {"action": "up"}),
    ("Hey Orrin, pause!", "media", {"action": "pause"}),
    ("Hey Auren, volume down!", "volume", {"action": "down"}),
    ("Volume down.", "volume", {"action": "down"}),
    ("Can you decrease the volume by 10%?", "volume", {"action": "down", "amount": 10}),
    ("Could you please lower the brightness?", "brightness", {"action": "down"}),
    ("would you pause the music", "media", {"action": "pause"}),
    ("Please mute", "volume", {"action": "mute"}),
    ("Mute, please.", "volume", {"action": "mute"}),
    ("Hey Oren, can you please skip this song, please?", "media", {"action": "next"}),
    ("VOLUME   DOWN", "volume", {"action": "down"}),
    ("Set the volume to 50%.", "volume", {"action": "set", "amount": 50}),
    ("Next song...", "media", {"action": "next"}),
])
def test_lead_ins_punctuation_and_case_dont_matter(text, tool, args):
    fast = quick.match(text)
    assert fast and (fast.tool, fast.args) == (tool, args)


@pytest.mark.parametrize("text", [
    "shut up", "don't mute", "turn down the offer", "why did the volume go down?", "next",
    "volume down and play jazz", "mute the call", "pause the agent", "play some music", "set volume to 150",
    # "play music" would resume whatever the shell's player is, a paused video too: the brain picks what to play
    "play music", "play the music", "Hey Auren, play music please", "play some music in the code workspace",
    "volume up by a lot", "skip", "turn it up", "stop",
    # anything a sentence adds, or leaves out, goes to the brain
    "", "please", "hey auren", "volume", "brightness", "the volume", "mute it", "mute that", "unmute the call",
    "pause it", "pause that song", "resume the podcast", "play some jazz", "play despacito", "play it",
    "play the next song", "next one", "skip the song", "skip it", "previous", "go back", "louder", "quieter",
    "make it louder", "volume down a bit", "volume down a little please", "turn the volume down a bit",
    "the volume is too loud", "what is the volume", "is the volume muted", "volume up and down",
    "volume up. brightness down.", "volume down, then mute", "mute and pause", "mute the sound of the call",
    "change the wallpaper", "next theme", "set the theme to dark", "brightness mute", "mute the brightness",
    "set the volume", "set the volume to", "set the volume to loud", "volume to 50", "volume to 30",
    "brightness to 100", "increase the volume to ten", "lower the volume to loud", "raise the volume to a hundred",
    "increase the volume by to 50", "raise it to 50", "lower the volume to it",
    "hey auren what's the volume", "so um okay", "auren auren volume down", "can you volume down tomorrow",
    "could you could you mute",
    # the video isn't the player: the media tool acts on the active player, whatever it plays
    "pause the video", "resume the video", "Please pause the video.",
    # a mark that isn't speech: dropping it could change what was said
    "set volume to -35%", "volume down by −10%", "“mute”", '"mute"', "(mute)", "mute: now", "volume - down", "volume—down",
    "mute/unmute", "set the volume to 50% [loud]", "volume down by 10 – 20", "mute…", "pause; play",
])
def test_anything_else_goes_to_the_brain(text):
    assert quick.match(text) is None


@pytest.mark.parametrize("text, hit", [
    ("set the volume to 0", True), ("set the volume to 100", True), ("set the brightness to 0", True),
    ("volume up by 100", True), ("volume down by 1", True),
    ("increase the brightness to 101", False), ("lower the volume to 1000", False), ("lower the volume to 0", True),
    ("set the volume to 101", False), ("set the volume to 1000", False), ("set the volume to 999999", False),
    ("set the volume to " + "9" * 5000, False), ("volume up by 101", False), ("volume down by 100000", False),
    ("set the volume to ten", False), ("set the volume to fifty percent", False), ("volume down by five", False),
    ("set the volume to 2.5", False), ("set the volume to 1,000", False), ("set the volume to 5 0", False),
    ("set the volume to 50th", False), ("set the volume to ٥٠", False),
    # the volume tool takes 0 for "the usual step": "by 0" would move it by that
    ("volume up by 0", False), ("brightness down by 0", False), ("lower the volume by 0 percent", False),
])
def test_an_amount_is_digits_from_zero_to_a_hundred(text, hit):
    assert bool(quick.match(text)) is hit


def test_what_it_says_back():
    said = {text: quick.match(text).reply for text in (
        "volume down", "turn up the volume", "brightness up", "set the volume to 40", "volume to max", "mute",
        "unmute", "pause", "resume", "play", "next track", "previous song", "skip this song")}
    assert said == {
        "volume down": "Volume down.", "turn up the volume": "Volume up.", "brightness up": "Brightness up.",
        "set the volume to 40": "Volume set to 40 percent.", "volume to max": "Volume set to 100 percent.",
        "mute": "Muted.", "unmute": "Unmuted.", "pause": "Paused.", "resume": "Playing.", "play": "Playing.",
        "next track": "Next one.", "previous song": "Previous one.", "skip this song": "Next one."}


# --- what counts as done ---------------------------------------------------------------------------

def test_what_the_media_tools_say_when_there_is_no_player_is_not_done(monkeypatch):
    """Both platforms' wording is pinned here: if one changes, a failure must not turn into "Playing."."""
    monkeypatch.setattr(hands_desktop, "sh", lambda cmd, **kw: '{"hasPlayer": false}')
    nobody = _LINUX_MEDIA("pause")
    monkeypatch.setattr(mac_desktop, "_player", lambda: None)
    nobody_on_mac = mac_desktop.media("pause")
    assert nobody.startswith(quick.NOTHING_PLAYING) and nobody_on_mac.startswith(quick.NOTHING_PLAYING)
    assert not quick.done(nobody) and not quick.done(nobody_on_mac)

    monkeypatch.setattr(hands_desktop, "sh", lambda cmd, **kw: '{"hasPlayer": true, "identity": "Spotify"}')
    monkeypatch.setattr(mac_desktop, "_player", lambda: "Spotify")
    monkeypatch.setattr(mac_desktop, "osascript", lambda script, **kw: "")
    assert quick.done(_LINUX_MEDIA("pause")) and quick.done(mac_desktop.media("pause"))


def test_an_error_of_the_tool_layer_is_not_done(monkeypatch, tmp_path):
    def broken(action, amount=None):
        raise hands_desktop.DesktopError("no audio server")

    monkeypatch.setattr(tools.desktop, "volume", broken)
    (result,) = tools.Runtime(tmp_path / "tools.sock").call(SESSION, "volume", {"action": "up"})
    assert result.startswith("error: ") and not quick.done(result)
    assert not quick.done("error: no tool called volume") and quick.done("volume volume: 0.45")
    assert not quick.done("nothing is playing (no media player open)") and not quick.done("error: the player can't next")


# --- the daemon ------------------------------------------------------------------------------------

class _Desk:
    """The sound, the screen light and the player, faked: what they were asked is kept, nothing real is touched."""
    answers = {"volume": "volume volume: 0.45", "brightness": "brightness down 10%", "media": "pause sent to Spotify"}

    def __init__(self):
        self.calls = []
        self.results = dict(self.answers)
        self.audio = {"volume_percent": 45, "muted": False}

    def tool(self, name):
        def run(*args):
            self.calls.append((name, *args))
            return self.results[name]
        return run


@pytest.fixture(autouse=True)
def desk(monkeypatch):
    """Every test here: no volume, brightness or media of this machine is ever touched."""
    desk = _Desk()
    for name in desk.answers:
        monkeypatch.setattr(tools.desktop, name, desk.tool(name))
    monkeypatch.setitem(collect.LIVE, "audio", lambda: desk.audio)
    return desk


class _NoBrain(_Brain):
    def ask(self, text):
        raise AssertionError(f"the brain was asked: {text!r}")
        yield


def _user_lines(d):
    return [text for who, text in d.tools._session(SESSION).said if who == "user"]


def _without_brain(tmp_path, scenario, **kw):
    async def go(d):
        d.brain = _NoBrain()
        await scenario(d)

    return _run(tmp_path, go, **kw)


def test_how_long_the_tool_took_is_in_the_record(tmp_path, desk):
    async def scenario(d):
        await d.respond("volume down", source="voice")
        await d.respond("play", source="voice")
        desk.audio = {"volume_percent": 45, "muted": True}
        await d.respond("mute", source="voice")                    # already: no tool call, no steps

    d = _without_brain(tmp_path, scenario)
    volume, play, already = d.history
    assert [(name, type(sec)) for name, sec in volume["steps"]] == [("volume", float)] and len(volume["steps"]) == 1
    assert [name for name, _ in play["steps"]] == ["media"] and "steps" not in already and already["tools"] == []


def test_a_yes_to_a_question_has_no_steps_of_the_request_before_it(tmp_path, desk):
    async def scenario(d):
        d.tools.call(SESSION, "volume", {"action": "up"})          # the request that asked: its steps are its own
        d.ask("Close Calc?", {"window"}, say=lambda r: "Closed Calc.")
        await d.respond("yes", source="voice")

    d = _without_brain(tmp_path, scenario)
    assert d.said == ["Closed Calc."] and d.history[-1]["brain"] == "none" and "steps" not in d.history[-1]


def test_volume_down_is_done_without_the_brain(tmp_path, desk):
    async def scenario(d):
        d.turn_before = d.tools._session(SESSION).turn
        await d.respond("Hey Orange, volume down.", source="voice", heard_s=0.4)

    d = _without_brain(tmp_path, scenario)
    assert desk.calls == [("volume", "down", None)] and d.said == ["Volume down."]
    last = d.history[-1]
    assert last["brain"] == "none" and last["tools"] == ["volume"] and last["transcript"] == "Hey Orange, volume down."
    assert last["reply"] == "Volume down." and last["heard_s"] == 0.4 and "think_s" in last
    assert d.tools._session(SESSION).turn == d.turn_before + 1 and _user_lines(d) == ["Hey Orange, volume down."]
    assert ("working", "Changing the volume") == d.shown[0][:2] and d.shown[0][2]["tool"] == "volume"


@pytest.mark.parametrize("text, call, said", [
    ("decrease the volume by 10%", ("volume", "down", 10), "Volume down."),
    ("set the volume to 0", ("volume", "set", None), "Volume set to 0 percent."),
    ("raise the volume to max", ("volume", "set", 100), "Volume set to 100 percent."),
    ("brightness down by 30", ("brightness", "down", 30), "Brightness down."),
    ("turn the brightness up", ("brightness", "up", 10), "Brightness up."),
    ("pause the music", ("media", "pause"), "Paused."),
    ("resume", ("media", "play"), "Playing."),
    ("skip this song", ("media", "next"), "Next one."),
    ("previous track", ("media", "previous"), "Previous one."),
])
def test_each_tool_gets_its_arguments_and_the_reply_is_short(tmp_path, desk, text, call, said):
    async def scenario(d):
        await d.respond(text, source="voice")

    d = _without_brain(tmp_path, scenario)
    assert desk.calls == [call] and d.said == [said] and d.history[-1]["brain"] == "none"


def test_the_brain_hears_about_it_with_the_next_message(tmp_path, desk):
    async def scenario(d):
        await d.respond("volume down", source="voice")
        d.brain = _Brain()
        await d.respond("a bit more", source="voice")
        await d.respond("and again", source="voice")

    d = _without_brain(tmp_path, scenario)
    first, second = d.brain.asked
    assert first == "(The user said 'volume down' and it was done (volume volume: 0.45).)\na bit more"
    assert second == "and again" and d.said == ["Volume down.", "ok", "ok"]


def test_something_shared_from_the_phone_always_goes_to_the_brain(tmp_path, desk):
    async def scenario(d):
        await d.respond("volume down", source="phone-share")
        await d.respond("mute", source="phone-share")

    d = _run(tmp_path, scenario)
    assert d.brain.asked == ["volume down", "mute"] and desk.calls == []


@pytest.mark.parametrize("name, said, failure", [
    ("volume", "volume down", "error: wpctl isn't installed"),
    ("brightness", "brightness up", "error: unexpected OSError: no backlight"),
    ("media", "pause", "nothing is playing (no media player open)"),
    ("media", "next song", "nothing is playing (Spotify and Music aren't open)"),
    ("media", "skip this track", "error: the player can't next"),
])
def test_when_it_didnt_work_the_brain_gets_the_request_once_and_nothing_is_said_first(tmp_path, desk, name, said,
                                                                                      failure):
    desk.results[name] = failure

    async def scenario(d):
        d.turn_before = d.tools._session(SESSION).turn
        await d.respond(said, source="voice", heard_s=0.5)

    d = _run(tmp_path, scenario)
    s = d.tools._session(SESSION)
    # a failure may have changed something first, so the brain is told it was tried; with no player open nothing did
    note = "" if failure.startswith(quick.NOTHING_PLAYING) else (
        f"(The user said {said!r}; Auren's own shortcut for it failed ({failure}), so it may or may not have "
        "been done: check before repeating it.)\n")
    assert len(desk.calls) == 1 and d.brain.asked == [f"{note}{said}"]
    assert d.said == ["ok"] and [h["brain"] for h in d.history] == ["claude"] and d.history[-1]["transcript"] == said
    # the user's message reaches the judge once, the way it would without the shortcut; the brain's turn is a
    # fresh one (so the failed try doesn't count as having acted), one after the shortcut's own
    assert _user_lines(d) == [said] and s.turn == d.turn_before + 2 and not s.acted
    assert d._earlier == ()                                             # the brain's turn took the note


def test_what_the_brain_hears_of_a_failed_try_is_its_first_line_and_short(tmp_path, desk):
    desk.results["volume"] = "error: unexpected OSError: " + "x" * 300 + "\nTraceback (most recent call last):\n  ..."

    async def scenario(d):
        await d.respond("volume down", source="voice")

    d = _run(tmp_path, scenario)
    (heard,) = d.brain.asked
    assert "Traceback" not in heard and "x" * 90 in heard and "x" * 100 not in heard
    assert heard.endswith("check before repeating it.)\nvolume down")


def test_a_question_the_brain_asks_after_a_failed_try_is_about_this_request(tmp_path, desk):
    """_think leaves what was asked alone when it has the text already counted: the shortcut sets it."""
    desk.results["media"] = "nothing is playing (no media player open)"

    async def scenario(d):
        d._request = "Close the calculator and then open Spotify."          # the request of an earlier question
        d.ask("Close Calc?", {"window"})                                    # still waiting; the new question replaces it

        def asks(text):
            d.ask("Open Spotify?", {"app"})
            yield ("say", "Spotify isn't open. Open it?")

        d.brain.ask = asks
        await d.respond("play", source="voice")

    d = _run(tmp_path, scenario)
    assert d._request == "play" and [p.question for p in d.tools.batch(SESSION)] == ["Open Spotify?"]


def test_an_older_question_still_waiting_keeps_its_own_request(tmp_path, desk):
    """The brain asked nothing new: what is waiting was asked about another request."""
    desk.results["media"] = "nothing is playing (no media player open)"

    async def scenario(d):
        d._request = "Close the calculator and then open Spotify."
        d.ask("Close Calc?", {"window"})
        await d.respond("play", source="voice")

    d = _run(tmp_path, scenario)
    assert d._request == "Close the calculator and then open Spotify."
    assert [p.question for p in d.tools.batch(SESSION)] == ["Close Calc?"] and d.said == ["ok"]


def test_without_a_question_after_a_failed_try_nothing_is_left_of_the_old_request(tmp_path, desk):
    desk.results["media"] = "nothing is playing (no media player open)"

    async def scenario(d):
        d._request = "Close the calculator and then open Spotify."
        await d.respond("play", source="voice")

    d = _run(tmp_path, scenario)
    assert d._request == "" and d.said == ["ok"]


def test_a_stop_during_the_brain_after_a_failed_try_leaves_what_was_asked_alone(tmp_path, desk):
    from auren.brain import Interrupted
    desk.results["media"] = "nothing is playing (no media player open)"

    async def scenario(d):
        def stopped(text):
            d.tools.cancel(SESSION)
            raise Interrupted()
            yield

        d.brain.ask = stopped
        await d.respond("pause", source="voice")

    d = _run(tmp_path, scenario)
    assert d._request == "Close the calculator." and d.history[-1]["reply"] == "(cancelled)"


def test_the_note_about_a_failed_try_is_told_once(tmp_path, desk):
    desk.results["volume"] = "error: the read-back failed"

    async def scenario(d):
        await d.respond("volume down", source="voice")
        await d.respond("and then?", source="voice")

    d = _run(tmp_path, scenario)
    first, second = d.brain.asked
    assert first.startswith("(The user said 'volume down'; Auren's own shortcut for it failed (error: the read-back")
    assert second == "and then?"


def test_with_no_player_open_the_brain_just_gets_the_request(tmp_path, desk):
    desk.results["media"] = "nothing is playing (no media player open)"

    async def scenario(d):
        await d.respond("Pause the music, please", source="voice")
        d.left = d._earlier

    d = _run(tmp_path, scenario)
    assert d.brain.asked == ["Pause the music, please"] and d.left == ()


def test_mute_when_it_already_is_does_nothing_and_says_so(tmp_path, desk):
    desk.audio = {"volume_percent": 45, "muted": True}

    async def scenario(d):
        await d.respond("mute", source="voice")
        d.brain = _Brain()
        await d.respond("ok, what now", source="voice")

    d = _without_brain(tmp_path, scenario)
    assert desk.calls == [] and d.said == ["It's already muted.", "ok"]
    assert d.history[0]["brain"] == "none" and d.history[0]["tools"] == [] and d.history[0]["reply"] == "It's already muted."
    assert d.brain.asked == ["(The user said 'mute'; the sound was already muted, so nothing was done.)\nok, what now"]


def test_unmute_when_it_already_isnt_muted_does_nothing_and_says_so(tmp_path, desk):
    async def scenario(d):
        await d.respond("Unmute the sound please", source="voice")

    d = _without_brain(tmp_path, scenario)
    assert desk.calls == [] and d.said == ["It's already unmuted."]


@pytest.mark.parametrize("text, muted, reply", [("mute", False, "Muted."), ("unmute", True, "Unmuted.")])
def test_mute_and_unmute_toggle_once_when_the_state_differs(tmp_path, desk, text, muted, reply):
    desk.audio = {"volume_percent": 45, "muted": muted}

    async def scenario(d):
        await d.respond(text, source="voice")

    d = _without_brain(tmp_path, scenario)
    assert desk.calls == [("volume", "mute", None)] and d.said == [reply]
    assert d.history[-1]["tools"] == ["volume"] and d.history[-1]["brain"] == "none"


@pytest.mark.parametrize("audio", [
    {"error": "RuntimeError: wpctl exited 1: no server"}, {"volume_percent": 45}, {"muted": "yes"}, {}])
def test_when_the_state_cant_be_read_the_brain_decides(tmp_path, desk, audio):
    desk.audio = audio

    async def scenario(d):
        await d.respond("mute", source="voice")

    d = _run(tmp_path, scenario)
    assert desk.calls == [] and d.said == ["ok"] and _user_lines(d) == ["mute"]
    (heard,) = d.brain.asked                                    # it is told the shortcut couldn't tell, and checks itself
    assert "can't tell if the sound is muted" in heard and heard.endswith("check before repeating it.)\nmute")


def test_a_question_waiting_cant_be_answered_by_the_brain_after_a_quick_command(tmp_path, desk):
    """The user moved on to something else, so what was asked before is no longer theirs to answer by a yes in
    the brain's hands (the rule for any message in between); the bubble's buttons still answer it."""
    heard = []

    async def scenario(d):
        token = d.ask("Close Calc?", {"window"}, say=lambda r: "Closed Calc.")
        await d.respond("volume down", source="voice")
        d.after_quick = (d.said[:], [p.question for p in d.tools.batch(SESSION)], d.tools.answerable(SESSION))

        def ask(text):
            heard.append(d.tools.call(SESSION, "confirm_action", {"token": token})[0])
            yield ("say", "ok")

        d.brain = _Brain()
        d.brain.ask = ask
        await d.respond("yes, and tell me the time", source="voice")      # a yes the daemon reads as one, but late
        d.waiting_after = [p.question for p in d.tools.batch(SESSION)]
        await d.respond("yes", source="voice")                             # not an answer to it any more either
        d.after_yes = d.ran[:]
        await d.answer(True, "button")

    d = _without_brain(tmp_path, scenario)
    assert d.after_quick == (["Volume down."], ["Close Calc?"], False)    # kept, and not answerable by a spoken yes
    assert len(heard) == 2 and all("said something else since you asked" in h for h in heard)
    assert d.waiting_after == ["Close Calc?"] and d.after_yes == []
    assert d.ran == ["Close Calc?"] and d.said[-1] == "Closed Calc."      # the button still answers what the bubble shows


def test_a_plain_yes_still_answers_a_question_through_the_daemon(tmp_path, desk):
    """The shortcut is checked after the answer: a yes to a question just asked never reaches the quick table."""
    async def scenario(d):
        d.ask("Close Calc?", {"window"}, say=lambda r: "Closed Calc.")
        await d.respond("okay", source="voice")

    d = _without_brain(tmp_path, scenario)
    assert d.ran == ["Close Calc?"] and d.said == ["Closed Calc."] and desk.calls == []


def test_stop_during_the_call_says_nothing_and_leaves_the_brain_out(tmp_path, desk, monkeypatch):
    async def scenario(d):
        def stop_meanwhile(*args):
            desk.calls.append(("volume", *args))
            d.tools.cancel(SESSION)                     # Stop, while the tool runs
            return "volume volume: 0.40"

        monkeypatch.setattr(tools.desktop, "volume", stop_meanwhile)
        await d.respond("volume down", source="voice")
        d.brain = _Brain()
        await d.respond("what happened", source="voice")

    d = _without_brain(tmp_path, scenario)
    assert d.said == ["ok"] and d.history[0]["reply"] == "(cancelled)" and d.history[0]["brain"] == "none"
    assert d.history[0]["tools"] == ["volume"] and [name for name, _ in d.history[0]["steps"]] == ["volume"]
    assert d.brain.asked == ["(The user said 'volume down' and then stopped you; it may have been done.)\nwhat happened"]


def test_a_stop_before_the_command_started_doesnt_block_it(tmp_path, desk):
    async def scenario(d):
        d.tools.cancel(SESSION)                         # an old Stop: the next message starts clean
        await d.respond("volume up", source="voice")

    d = _without_brain(tmp_path, scenario)
    assert desk.calls == [("volume", "up", None)] and d.said == ["Volume up."]


def test_a_sentence_that_isnt_exact_reaches_the_brain_unchanged(tmp_path, desk):
    said = ["volume down and play jazz", "mute the call", "Why did the volume go down?", "play some music", "next"]

    async def scenario(d):
        d.counted = []
        for text in said:
            await d.respond(text, source="voice")
            d.counted.append(_user_lines(d).count(text))

    d = _run(tmp_path, scenario)
    assert d.brain.asked == said and desk.calls == [] and d.counted == [1] * len(said)
    assert [h["brain"] for h in d.history] == ["claude"] * len(said) and d.said == ["ok"] * len(said)


def test_typed_and_phone_requests_are_done_too(tmp_path, desk):
    async def scenario(d):
        await d.respond("pause", source="typed")
        await d.respond("play", source="phone")

    d = _without_brain(tmp_path, scenario)
    assert desk.calls == [("media", "pause"), ("media", "play")] and d.said == ["Paused.", "Playing."]
    assert [h["source"] for h in d.history] == ["typed", "phone"]


# --- "dance" goes to the mascot ------------------------------------------------------------------------

@pytest.mark.parametrize("text", ["dance", "Dance!", "Hey Auren, can you dance for me?", "do a little dance please",
                                  "Show me your moves.", "let me see you dance", "Another dance", "So dance again please",
                                  "Can you dance more?", "one more dance", "Can you make it dance?", "keep dancing"])
def test_a_request_to_dance(text):
    assert quick.is_dance(text) and quick.match(text) is None


@pytest.mark.parametrize("text", ["", "play dance music", "dance music", "search for dance classes", "how do I dance",
                                  "dance and close the browser", "don't dance", "stop dancing", 'type "dance"'])
def test_anything_longer_goes_to_the_brain(text):
    assert not quick.is_dance(text)


@pytest.mark.parametrize("on_screen, reply", [
    (True, "Watch this!"), (False, "My mascot isn't on screen. Show it, and ask me again.")])
def test_dance_asks_the_mascot_without_the_brain(tmp_path, desk, monkeypatch, on_screen, reply):
    monkeypatch.setattr(daemon.notice, "mascot_on_screen", lambda: on_screen)

    async def scenario(d):
        await d.respond("dance", source="voice")
        d.told = await d.command("dance")

    d = _without_brain(tmp_path, scenario)
    assert d.said == [reply] and d.history[0]["brain"] == "none" and bool(d._dance) == on_screen
    assert d.told == ("dancing" if on_screen else "the mascot isn't on screen")


@pytest.mark.parametrize("on_screen", [True, False])
def test_the_brain_can_make_it_dance_however_it_is_asked(tmp_path, desk, monkeypatch, on_screen):
    monkeypatch.setattr(daemon.notice, "mascot_on_screen", lambda: on_screen)

    async def scenario(d):
        d.tools.dance = d._ask_dance                                # as Daemon.__init__ does
        assert "dance" in d.tools.offered()
        d.told = "".join(map(str, d.tools.call(SESSION, "dance", {})))

    d = _run(tmp_path, scenario)
    assert bool(d._dance) == on_screen and d.told.startswith("error:") != on_screen


def test_the_daemon_gives_its_brain_the_dance(monkeypatch):
    monkeypatch.setattr(daemon, "Profile", lambda: None)
    monkeypatch.setattr(daemon, "vocabulary", lambda profile: [])
    monkeypatch.setattr(daemon.notice, "mascot_on_screen", lambda: True)
    d = daemon.Daemon(speak=False)
    d.tools.call(SESSION, "dance", {})
    assert "dance" in d.tools.offered() and d._dance


def test_without_a_daemon_no_dance_is_offered(tmp_path):
    assert "dance" not in tools.Runtime(tmp_path / "tools.sock").offered()


def test_something_shared_from_the_phone_never_makes_it_dance(tmp_path, desk, monkeypatch):
    monkeypatch.setattr(daemon.notice, "mascot_on_screen", lambda: True)

    async def scenario(d):
        await d.respond("dance", source="phone-share")

    d = _run(tmp_path, scenario)
    assert d.brain.asked and not d._dance
