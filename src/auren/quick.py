"""Exact commands the daemon runs itself, without the brain: volume, brightness and media.

The whole sentence has to be one of these, after lowercasing, dropping the punctuation of speech (, . ? ! %)
and dropping the polite lead-ins ("hey Auren, can you ... please"). A keyword inside a longer sentence never
matches, and neither does anything that needs a thought ("it", "that", a song's name, a spelled-out number) or
any other mark (a minus sign, quotes, a dash, a colon, brackets: dropping them could change what was said, as
in "set volume to -35%"): the brain gets those. A wrong match is worse than a miss, so the table is small.

    volume|brightness   [turn|put] [the] X up|down [by N [percent]]
                        increase|raise|turn up|decrease|lower|reduce|turn down [the] X [by N [percent]]
                        set|increase|raise|turn up|decrease|lower|reduce|turn down [the] X to N [percent]
                        [set|increase|raise|turn up] [the] X to full|max|maximum
    volume              mute, unmute, mute|unmute [the] volume|sound
    media               pause|resume [the music|song|playback|media], play,
                        next song|track, skip [this] song|track, previous song|track
                        (a bare "next", "skip" or "previous" goes to the brain, and so does "play music":
                        the media tool resumes whatever player is paused, a video included)

"Dance" (is_dance) is one of these too, but no tool runs it: the daemon passes it to the mascot.

N is digits, 0 to 100 (up and down need at least 1: the volume tool takes 0 for "the usual step").
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# What a sentence may hold. Any other mark is dropped by match() below, which could change what was said ("-35%").
_SPEECH = re.compile(r"[\w\s'’,.?!%]*")
# What speech recognition makes of "Auren".
_LEAD = re.compile(r"(?:(?:hey|okay|ok|um|uh|so) )*(?:(?:auren|oren|aaron|orin|orange|orrin) )?(?:please )?"
                   r"(?:(?:can|could|would) you )?(?:please )?")
_WHAT = r"(?:the )?(?P<what>volume|brightness)"
_BY = r"(?: by (?P<n>[0-9]{1,3})(?: percent)?)?"
_LEVEL = (
    re.compile(rf"(?:(?:turn|put) )?{_WHAT} (?P<dir>up|down){_BY}"),
    re.compile(rf"(?P<dir>increase|raise|turn up|decrease|lower|reduce|turn down) {_WHAT}{_BY}"),
)
_SET = re.compile(rf"(?:set|increase|raise|turn up|decrease|lower|reduce|turn down) {_WHAT} to "
                  rf"(?P<n>[0-9]{{1,3}})(?: percent)?")
_MAX = re.compile(rf"(?:(?:set|increase|raise|turn up) )?{_WHAT} to (?:full|max|maximum)")
_MUTE = re.compile(r"(?P<mute>mute|unmute)(?: (?:the )?(?:volume|sound))?")
_PLAYER = r"(?: the (?:music|song|playback|media))?"             # not "video": the tool acts on the active player
_MEDIA = (
    (re.compile(rf"pause{_PLAYER}"), "pause"),
    (re.compile(rf"resume{_PLAYER}|play"), "play"),
    (re.compile(r"(?:next|skip(?: this)?) (?:song|track)"), "next"),
    (re.compile(r"previous (?:song|track)"), "previous"),
)
_DANCE = re.compile(r"(?:dance|start dancing|(?:do|show (?:me|us)) (?:a|a little|your|your little) dance|"
                    r"show (?:me|us) your (?:dance )?moves|let me see you dance|"
                    r"dance (?:again|(?:some |once |one )?more|one more time)|keep dancing|"
                    r"(?:(?:do|show (?:me|us)) )?(?:another|one more) dance|"
                    r"make (?:it|the mascot|your mascot|neri|veyra) dance(?: again)?)(?: for (?:me|us))?")
_SAID = {"pause": "Paused.", "play": "Playing.", "next": "Next one.", "previous": "Previous one."}


@dataclass(frozen=True)
class Quick:
    tool: str
    args: dict
    reply: str                      # said when it worked (the replies are English: the reply language is retired)
    muted: bool | None = None       # mute or unmute: the state asked for. The tool only toggles, so look first


def _plain(text: str) -> str | None:
    """The sentence in lower case, without punctuation and polite words. None if it holds a mark that may mean something."""
    if not _SPEECH.fullmatch(text):
        return None
    said = " ".join(re.sub(r"[^\w' ]+", " ", text.lower().replace("’", "'")).split())
    return re.sub(r" please$", "", said[_LEAD.match(said).end():])


def is_dance(text: str) -> bool:
    """Is this whole sentence a request for the mascot to dance?"""
    return bool(_DANCE.fullmatch(_plain(text) or ""))


def match(text: str) -> Quick | None:
    """The exact command this whole sentence is, or None (the brain takes it)."""
    said = _plain(text)
    if said is None:
        return None
    for pattern in _LEVEL:
        if m := pattern.fullmatch(said):
            return _step(m)
    if m := _SET.fullmatch(said):
        return _set(m["what"], int(m["n"]))
    if m := _MAX.fullmatch(said):
        return _set(m["what"], 100)
    if m := _MUTE.fullmatch(said):
        on = m["mute"] == "mute"
        return Quick("volume", {"action": "mute"}, "Muted." if on else "Unmuted.", muted=on)
    for pattern, action in _MEDIA:
        if pattern.fullmatch(said):
            return Quick("media", {"action": action}, _SAID[action])
    return None


def _step(m: re.Match) -> Quick | None:
    what, up = m["what"], m["dir"] in ("up", "turn up", "increase", "raise")
    action = "up" if up else "down"
    args = {"action": action}
    if m["n"] is not None:
        if not 1 <= int(m["n"]) <= 100:
            return None
        args["amount"] = int(m["n"])
    return Quick(what, args, f"{what.capitalize()} {action}.")


def _set(what: str, amount: int) -> Quick | None:
    if not 0 <= amount <= 100:
        return None
    return Quick(what, {"action": "set", "amount": amount}, f"{what.capitalize()} set to {amount} percent.")


NOTHING_PLAYING = "nothing is playing"      # what the media tool says when no player is open


def done(result: str) -> bool:
    """Did the tool do it? Not if it says error, or says no player is open."""
    return not result.startswith(("error:", NOTHING_PLAYING))
