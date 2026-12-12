"""The daemon reads a plain yes or no itself: no brain turn, and only for what was asked last."""

import asyncio
import time
from pathlib import Path

from auren import daemon, settings
from auren.tools import TOOLS, Runtime, Tool

SESSION = daemon.SESSION


class _Brain:
    """Records what it is asked; says "ok"."""
    mode, using_backup = "auto", False

    def __init__(self):
        self.asked = []
        self.forgot = 0

    def forget(self):
        self.forgot += 1

    def ask(self, text):
        self.asked.append(text)
        yield ("say", "ok")


class _Harness(daemon.Daemon):
    """The daemon without a voice, ears or real brain: what it says, shows and records is kept."""

    def __init__(self, tmp_path: Path):
        self.settings = {"voice": True, "brain": "auto", "voiceName": "Everly", "safety": "ask"}
        self.tools = Runtime(tmp_path / "tools.sock")
        self.brain = _Brain()
        self.voice = self.profile = self.listening = None
        self.vocab = []
        self.said, self.history, self.shown = [], [], []
        self.ran = []
        self._request = "Close the calculator."          # what the user asked when the brain asked its question

    async def say(self, text):
        self.said.append(text)

    def set_state(self, state, detail="", **extra):
        self.state = state
        self.shown.append((state, detail, extra))

    def _history(self, record):
        self.history.append(record)

    def _refresh_state(self):
        pass

    def ask(self, question, kinds=(), say=None, result="ok"):
        """The brain's tool asked `question` in the current message. say: what to say if the result needs no brain."""
        turn = self.tools._session(SESSION).turn
        return self.tools.confirmations.request(SESSION, turn, question, lambda: self.ran.append(question) or result,
                                                kinds=kinds, say=say)["token"]


def _run(tmp_path, scenario, level="ask"):
    async def go():
        d = _Harness(tmp_path)
        d.busy = asyncio.Lock()
        d.loop = asyncio.get_running_loop()
        d.tools.set_level(level)
        d.tools.new_turn(SESSION)                     # the user's request, in which the brain asked
        await scenario(d)
        return d

    return asyncio.run(go())


def test_a_plain_yes_runs_what_was_asked_without_the_brain(tmp_path):
    async def scenario(d):
        d.ask("Close Calc?", {"window"}, say=lambda r: "Closed Calc.")
        await d.respond("Yes, please.", source="voice", heard_s=0.3)

    d = _run(tmp_path, scenario)
    assert d.ran == ["Close Calc?"] and d.said == ["Closed Calc."] and d.brain.asked == []
    assert d.history[-1]["brain"] == "none" and d.history[-1]["transcript"] == "Yes, please."
    assert d.history[-1]["tools"] == ["confirm_action"] and d.tools.batch(SESSION) == []


def test_the_brain_hears_about_it_with_the_next_message(tmp_path):
    async def scenario(d):
        d.ask("Close Calc?", {"window"}, say=lambda r: "Closed Calc.")
        await d.respond("yes", source="voice")
        await d.respond("what time is it", source="voice")
        await d.respond("and now?", source="voice")

    d = _run(tmp_path, scenario)
    first, second = d.brain.asked
    assert first.startswith("(You asked 'Close Calc?', the user said yes and it was done.)\n")
    assert first.endswith("what time is it") and second == "and now?"


def test_a_plain_no_drops_it_and_says_so_to_the_brain_later(tmp_path):
    async def scenario(d):
        d.ask("Delete the recordings?", {"files"})
        await d.respond("no, don't", source="voice")
        await d.respond("ok, show my windows", source="voice")

    d = _run(tmp_path, scenario)
    assert d.ran == [] and d.said == ["Okay, I won't.", "ok"] and d.tools.batch(SESSION) == []
    assert len(d.brain.asked) == 1 and "the user said no, so none of it was done" in d.brain.asked[0]


def test_one_yes_answers_every_question_waiting(tmp_path):
    async def scenario(d):
        d.ask("Close A?", {"window"}, say=lambda r: "Closed A.")
        d.ask("Close B?", {"window"}, say=lambda r: "Closed B.")
        await d.respond("yeah go ahead", source="voice")

    d = _run(tmp_path, scenario)
    assert d.ran == ["Close A?", "Close B?"] and d.said == ["Closed A. Closed B."]


def test_when_the_brain_has_more_to_do_it_is_told_what_happened(tmp_path):
    async def scenario(d):
        d.ask("Run `rm a`?", {"files"}, result="exit 0")
        d.ask("Run `rm b`?", {"files"}, result="error: no such file")
        await d.respond("yes", source="voice")

    d = _run(tmp_path, scenario, level="task")
    assert d.said == ["ok"] and len(d.brain.asked) == 1
    told = d.brain.asked[0]
    assert "The user said yes" in told and "Run `rm a`? -> done: exit 0" in told
    assert "Run `rm b`? -> FAILED: error: no such file" in told
    assert d.history[-1]["tools"] == ["confirm_action"] and d.history[-1]["transcript"] == "yes"


def test_a_brain_that_redeems_what_the_yes_already_ran_hears_it_ran(tmp_path):
    """It was told earlier to call confirm_action after a yes. The action runs once, and nothing reads as expired."""
    heard = []

    async def scenario(d):
        token = d.ask("Run `rm a`?", {"files"}, result="exit 0")

        def ask(text):
            heard.append(text)
            heard.append(d.tools.call(SESSION, "confirm_action", {"token": token})[0])
            yield ("say", "ok")

        d.brain.ask = ask
        await d.respond("yes", source="voice")

    d = _run(tmp_path, scenario)
    told, again = heard
    assert "don't call confirm_action" in told
    assert "already run" in again and "exit 0" in again and not again.startswith("error:")
    assert d.ran == ["Run `rm a`?"]


def test_a_yes_that_goes_on_is_run_by_the_brain_but_a_changed_one_is_not(tmp_path):
    """Not a plain answer, so the brain gets it: the daemon still has to read it as a yes before it can run anything."""
    heard = []

    async def scenario(d):
        for said in ("yes, and tell me when it's done", "yes, but use the other file", "what's on this page"):
            token = d.ask(f"Run `rm {len(heard)}`?", {"files"})

            def ask(text, token=token):
                heard.append(d.tools.call(SESSION, "confirm_action", {"token": token})[0])
                yield ("say", "ok")

            d.brain.ask = ask
            await d.respond(said, source="voice")

    d = _run(tmp_path, scenario)
    assert not heard[0].startswith("error:")
    assert all("isn't a yes" in h for h in heard[1:])
    assert d.ran == ["Run `rm 0`?"]


def test_an_action_whose_result_needs_the_brain_is_not_announced_as_done(tmp_path):
    async def scenario(d):
        d.ask("Close Brave?", {"window"}, result="asked brave to close, but it is still open: a dialog",
              say=lambda r: "Closed Brave." if r.startswith("closed") else None)
        await d.respond("yes", source="voice")

    d = _run(tmp_path, scenario)
    assert "Closed Brave." not in d.said and d.said == ["ok"]
    assert "still open" in d.brain.asked[0]                # the brain tells the user what really happened


def test_the_task_goes_on_after_a_yes_and_ends_with_the_next_message(tmp_path):
    async def scenario(d):
        d.ask("Run `rm a`?", {"files"})
        await d.respond("yes", source="voice")
        d.granted_after_yes = d.tools.confirmations.granted(SESSION)
        await d.respond("something else", source="voice")
        d.granted_after_next = d.tools.confirmations.granted(SESSION)

    d = _run(tmp_path, scenario, level="task")
    assert d.granted_after_yes == {"files"} and d.granted_after_next == frozenset()


def test_answering_goes_on_with_the_task(tmp_path):
    async def scenario(d):
        d.ask("Run `rm a`?", {"files"})
        await d.respond("yes", source="voice")                 # covers files for the task
        d.ask("Run `sudo ls`?", {"system"})                    # the floor still asks
        await d.respond("yes", source="voice")
        d.granted = d.tools.confirmations.granted(SESSION)

    d = _run(tmp_path, scenario, level="task")
    assert d.ran == ["Run `rm a`?", "Run `sudo ls`?"] and d.granted == {"files"}


def test_a_yes_to_something_else_is_not_an_answer(tmp_path):
    async def scenario(d):
        d.ask("Close Calc?", {"window"})
        d.tools.new_turn(SESSION)                     # the user moved on to another request first
        await d.respond("yes", source="voice")

    d = _run(tmp_path, scenario)
    assert d.ran == [] and d.brain.asked == ["yes"]   # the brain gets it, but can't run the old question with it


def test_something_shared_from_the_phone_never_answers_a_question(tmp_path):
    """A "yes" in a shared message (from another app) isn't the user's yes, nor a "start fresh" their own."""
    async def scenario(d):
        d.ask("Delete the report?", {"file"})
        await d.respond("yes", source="phone-share")
        await d.respond("start fresh", source="phone-share")

    d = _run(tmp_path, scenario)
    assert d.ran == [] and d.brain.asked == ["yes", "start fresh"] and d.brain.forgot == 0


def test_a_click_runs_what_was_shown_but_gives_the_brain_no_yes_to_redeem_on(tmp_path):
    seen = []

    async def scenario(d):
        s = d.tools._session(SESSION)
        d.tools.confirmations.request(SESSION, s.turn, "Delete the report?", lambda: seen.append((s.yes, s.turn)) or "ok")
        await d.answer(True, "button")

    _run(tmp_path, scenario)
    assert len(seen) == 1 and seen[0][0] != seen[0][1]       # while the click's action ran, no message approved


def test_a_shared_yes_cant_be_redeemed_through_the_brain_either(tmp_path):
    heard = []

    async def scenario(d):
        token = d.ask("Delete the report?", {"file"})

        def ask(text):
            heard.append(d.tools.call(SESSION, "confirm_action", {"token": token})[0])
            yield ("say", "ok")

        d.brain.ask = ask
        await d.respond("yes", source="phone-share")

    d = _run(tmp_path, scenario)
    assert d.ran == [] and "isn't a yes" in heard[0]


def test_more_than_a_plain_yes_goes_to_the_brain(tmp_path):
    async def scenario(d):
        d.ask("Close Calc?", {"window"})
        await d.respond("yes but close the other one too", source="voice")

    d = _run(tmp_path, scenario)
    assert d.ran == [] and d.brain.asked == ["yes but close the other one too"]


def test_yes_and_no_without_waiting_questions_go_to_the_brain(tmp_path):
    async def scenario(d):
        await d.respond("yes", source="voice")

    d = _run(tmp_path, scenario)
    assert d.brain.asked == ["yes"]


def test_the_buttons_answer_even_after_something_else_was_said(tmp_path):
    async def scenario(d):
        assert await d.command("yes") == "nothing is waiting for an answer"
        d.ask("Close Calc?", {"window"}, say=lambda r: "Closed Calc.")
        d.tools.new_turn(SESSION)                     # the bubble still shows the question
        assert await d.command("yes") == "approved 1"
        await asyncio.sleep(0.05)

    d = _run(tmp_path, scenario)
    assert d.ran == ["Close Calc?"] and d.said == ["Closed Calc."] and d.history[-1]["transcript"] == "yes"


def test_the_no_button_drops_the_questions(tmp_path):
    async def scenario(d):
        d.ask("Close Calc?", {"window"})
        assert await d.command("no") == "dropped 1"
        await asyncio.sleep(0.05)

    d = _run(tmp_path, scenario)
    assert d.ran == [] and d.said == ["Okay, I won't."]


def test_idle_shows_every_question_that_one_answer_covers(tmp_path):
    async def scenario(d):
        d.ask("Close A?", {"window"})
        d.idle()
        d.ask("Close B?", {"window"})
        d.idle()

    d = _run(tmp_path, scenario)
    first, last = d.shown[0], d.shown[-1]
    assert first[2]["awaiting"] and first[2]["question"] == "Close A?"
    assert last[2]["question"] == "2 things, one answer:\n• Close A?\n• Close B?" and last[2]["until"] > 0


def test_the_safety_command_sets_and_saves_the_level(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "CONFIG_FILE", tmp_path / "config.toml")

    async def scenario(d):
        assert (await d.command("safety nonsense")).startswith("usage: safety ask|task|free")
        assert await d.command("safety free") == "safety free"

    d = _run(tmp_path, scenario)
    assert d.tools.level == "free" and d.settings["safety"] == "free"
    assert settings.read((tmp_path / "config.toml").read_text())[0]["safety"] == "free"


def test_a_request_with_more_parts_goes_back_to_the_brain_after_the_yes(tmp_path):
    async def scenario(d):
        d._request = "Close the calculator and then open Spotify."
        d.ask("Close Calc?", {"window"}, say=lambda r: "Closed Calc.")
        await d.respond("yes", source="voice")

    d = _run(tmp_path, scenario)
    assert d.ran == ["Close Calc?"] and d.said == ["ok"] and "The user said yes" in d.brain.asked[0]


def test_a_second_click_on_yes_does_not_approve_what_was_asked_after_the_first(tmp_path):
    async def scenario(d):
        a = d.ask("Close A?", {"window"})
        shown = {t for t, _ in d.tools.confirmations.batch(SESSION)}
        assert shown == {a}
        await d.answer(True, "button", shown)
        d.ask("Close B?", {"window"})                     # the continuation asked something new
        await d.answer(True, "button", shown)             # a queued second click, for A only
        d.after = [p.question for p in d.tools.batch(SESSION)]

    d = _run(tmp_path, scenario)
    assert d.ran == ["Close A?"] and d.after == ["Close B?"]


def test_two_quick_yes_commands_run_it_once(tmp_path):
    async def scenario(d):
        d.ask("Close A?", {"window"}, say=lambda r: "Closed A.")
        assert await d.command("yes") == "approved 1"
        assert await d.command("yes") == "approved 1"     # both saw the same question
        await asyncio.sleep(0.1)

    d = _run(tmp_path, scenario)
    assert d.ran == ["Close A?"]


def test_a_fresh_conversation_forgets_what_was_asked_in_the_old_one(tmp_path):
    async def scenario(d):
        d.ask("Run `rm a`?", {"files"})
        await d.forget(say=False)
        await d.respond("yes", source="voice")

    d = _run(tmp_path, scenario)
    assert d.ran == [] and d.brain.forgot == 1 and d.brain.asked == ["yes"] and d.tools.batch(SESSION) == []


def test_the_replay_guard_survives_the_brain_going_on_after_a_yes(tmp_path):
    async def scenario(d):
        d.ask("Run `rm a`?", {"files"})
        await d.respond("yes", source="voice")
        d.acted = d.tools.acted(SESSION)

    d = _run(tmp_path, scenario, level="task")
    assert d.acted                                       # a backup brain must not start this request over


def test_fresh_while_someone_talks_keeps_the_listen_going(tmp_path):
    """Fresh from the panel or the phone, or a new Claude effort, during a listen: the brain restarts under it,
    and the state stays "listening" (the phone took "thinking" then "idle" for the end of its listen)."""
    async def scenario(d):
        d.listening = object()                           # a listen is open
        d.set_state("listening", "")
        await d.forget(say=False)
        d.during = d.state
        d.listening = None
        await d.forget(say=False)

    d = _run(tmp_path, scenario)
    assert d.during == "listening" and d.brain.forgot == 2 and d.state == "idle"


def test_a_request_keeps_how_long_each_tool_call_took_in_its_history_record(tmp_path, monkeypatch):
    """think_s less these is the model's share; a request with no tool calls has no steps."""
    def step(seconds):
        return lambda: time.sleep(seconds) or "ok"

    monkeypatch.setitem(TOOLS, "step_one", Tool(step(0.03), True))
    monkeypatch.setitem(TOOLS, "step_two", Tool(step(0.02), True))
    calls = ["step_one", "step_two", "step_one"]

    async def scenario(d):
        def ask(text):
            while calls:
                name = calls.pop(0)
                d.tools.call(SESSION, name, {})
                yield ("tool", name, {})
            yield ("say", "done")

        d.brain.ask = ask
        await d.respond("do it twice over", source="voice", heard_s=0.4)
        await d.respond("what time is it", source="voice")

    d = _run(tmp_path, scenario)
    with_tools, without = d.history
    steps = with_tools["steps"]
    assert [name for name, _ in steps] == ["step_one", "step_two", "step_one"]
    assert steps[0][1] >= 0.03 and steps[1][1] >= 0.02 and all(sec == round(sec, 2) for _, sec in steps)
    assert sum(sec for _, sec in steps) <= with_tools["think_s"]
    assert with_tools["tools"] == ["step_one", "step_two", "step_one"] and with_tools["brain"] == "claude"
    assert "steps" not in without and without["tools"] == []
