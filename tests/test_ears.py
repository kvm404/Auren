import asyncio
import json

import pytest

from auren import ears


def test_the_connection_is_pinned_to_english():
    # Auren is English-only; unpinned, an Indian accent can come back as Hindi script.
    assert json.loads(ears.connection_params([])["language_codes"]) == ["en"]


def test_the_connection_keeps_push_to_talk_and_the_model():
    params = ears.connection_params(["herdr"])
    assert params["speech_model"] == "assemblyai-stt-3-7-realtime-agent"
    assert params["min_turn_silence"] == params["max_turn_silence"] == 10000
    assert json.loads(params["keyterms_prompt"]) == ["herdr"]


def test_the_vocabulary_is_capped_at_100_terms():
    assert len(json.loads(ears.connection_params([f"w{i}" for i in range(150)])["keyterms_prompt"])) == 100


def test_hands_free_turns_end_on_a_short_silence():
    assert ears.connection_params([])["min_turn_silence"] == 10000          # push-to-talk: the key ends the turn
    params = ears.connection_params([], hands_free=True)
    assert params["min_turn_silence"] < params["max_turn_silence"] <= 3000


@pytest.mark.parametrize("heard, written", [
    ("Ask the Codex pane in Herder to review it.", "Ask the Codex pane in herdr to review it."),
    ("Prompt Cloud Code to fix the tests.", "Prompt Claude Code to fix the tests."),
    ("Take a screenshot of this Hyperland window.", "Take a screenshot of this Hyprland window."),
    ("Open GitHub in Workspace too.", "Open GitHub in Workspace 2."),
    ("Move it to workspace too", "Move it to workspace 2"),
    ("Workspace too.", "Workspace 2."),
    ("Move it from workspace too to workspace five.", "Move it from workspace 2 to workspace five."),
])
def test_the_words_the_service_gets_wrong_are_put_right(heard, written):
    assert ears.corrected(heard) == written


@pytest.mark.parametrize("heard", [
    "Open it on this workspace too.",            # "too" means also
    "Move that window to the other workspace too",
    "Close the music workspace too.",
    "Open Discord, and the workspace, too.",
    "Move this workspace to five.",
    "The herders moved their sheep.",
    "Fix the cloud code in this repo.",
])
def test_other_words_are_left_as_heard(heard):
    assert ears.corrected(heard) == heard


def test_only_the_words_two_partials_agree_on_are_shown():
    assert ears.agreed("", "Open my") == ""
    assert ears.agreed("open my", "Open my, GitHub") == "Open my,"          # case and punctuation aren't a change
    assert ears.agreed("review the voice", "review the Voisu pull request") == "review the"
    assert ears.agreed("review the Voisu pull request", "review the") == "review the"
    assert ears.agreed("set the scale to 1.5", "set the scale to 15") == "set the scale to"


class Socket:
    """The service's messages, with a pause (seconds) wherever the list has a number."""

    def __init__(self, *messages):
        self.messages = messages

    async def __aiter__(self):
        for m in self.messages:
            if isinstance(m, float):
                await asyncio.sleep(m)
            else:
                yield json.dumps({"type": "Turn", "transcript": m[0], "end_of_turn": m[1:] == ("final",)})


def test_live_text_shows_a_first_guess_then_only_what_holds_until_nothing_newer_comes(monkeypatch):
    monkeypatch.setattr(ears, "SETTLE", 0.05)
    seen = []

    async def listen():
        session = ears.Listening([])
        session.on_partial = lambda _text: seen.append(session.text)
        await session._receive(Socket(("Prom",), ("Prompt cloud",), ("Prompt Cloud code to",), ("Prompt Cloud Code to fix",), 0.1,
                                      ("Prompt Claude Code to fix it.", "final"), 0.1))
        return session

    session = asyncio.run(listen())
    assert seen == ["Prom", "Prompt cloud",          # nothing to agree with: the guess, never an empty screen
                    "Prompt", "Prompt Claude Code to", "Prompt Claude Code to fix"]        # the last: it settled
    assert session.text == "Prompt Claude Code to fix it."
    assert session.words == 6                                                               # counted from all of it
