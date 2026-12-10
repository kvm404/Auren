"""The auren daemon: push-to-talk → ears → brain → voice.

    auren daemon            # run in the foreground (later: a systemd user service)
    auren-ctl talk          # Super+A: start listening; press again to stop and send
    auren-ctl talk-fresh    # Super+Shift+A: the same, in a fresh conversation
    auren-ctl listen        # hands-free (a phone button): start listening; it sends when you stop talking
    auren-ctl listen-fresh  # the same, in a fresh conversation
    auren-ctl start|stop    # push-to-talk (press / release), used by holding the mascot
    auren-ctl ask <text>    # a typed request through the same pipeline (spoken reply)
    auren-ctl say <text> | cancel | status | quit
    auren-ctl forget        # a fresh conversation (also by voice: "start fresh", "forget everything")
    auren-ctl voice on|off|toggle     # spoken replies (off: replies only in the mascot's bubble)
    auren-ctl voice-name Everly|Juniper|Hugh|Trevor [sample] # which voice (says the sample, or a short default one)
    auren-ctl voice-load              # speak now if the voice wasn't there yet (auren voice-model sends this)
    auren-ctl tts speed 1.1 | volume 0.8 | pause 0.2 | reset   # how the voice speaks
    auren-ctl brain auto|claude|codex # which brain answers (saved in ~/.config/auren/config.toml)
    auren-ctl effort low|medium|high|xhigh|max   # Claude's effort (restarts it: a fresh conversation)
    auren-ctl safety ask|task|free|never    # how much it asks before risky actions (saved in config.toml)
    auren-ctl autosend on|off|toggle  # send by itself when you stop talking (off: remind you to press Super+A)
    auren-ctl autosend after 5        # seconds without new words before auto-send sends (1 to 15)
    auren-ctl blindfold on|off|toggle # Blindfold mode, only for the blindfold test (docs/blindfold.md)
    auren-ctl yes | no                # answer the question(s) it is waiting on (the bubble's buttons do this)
    auren-ctl reload                  # re-read config.toml and the vocabulary (auren config and auren vocab send this)

Commands arrive on a Unix socket ($XDG_RUNTIME_DIR/auren/auren.sock). The current
state (idle, listening, thinking, working, speaking, error) is written to
$XDG_RUNTIME_DIR/auren/state.json for the mascot and the bar plugin (with the
live transcript, what auren is doing, and the sentence being spoken), and the
loudness to $XDG_RUNTIME_DIR/auren/level. When the mascot isn't running, the
Omarchy OSD shows short messages instead. Every exchange is logged to
~/.local/state/auren/history.jsonl.

The phone remote (phone_server.py) talks to the same pipeline. One turn runs at a time, from listening to
the end of the answer: while the desk has one, the phone gets "busy", and the other way round. Stop works
from both. A phone's turn is answered on the phone, as text: the PC doesn't speak it or show notices.
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import hashlib
import itertools
import json
import logging
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass

from . import memory, notice, proactive
from .brain import Brain, BrainError, Interrupted, prompt
from .config import LOCK, MAC, RUNTIME_DIR, SOCKET, STATE_DIR, STATE_FILE, TOOLS_SOCKET
from .ears import Listening, vocabulary
from .hands.herdr import installed_backends
from .live import Level, describe, notice_kind
from .profile import Profile
from .safety import LEVELS, TOKEN_TTL, parse_answer
from .settings import BY_FLAT as SETTING_KEYS
from .settings import HERDR_USES
from .settings import load as load_settings
from .settings import save as save_settings
from .tools import Outcome, Runtime
from .voice import TUNING, VOICES, tuning

SESSION = "daemon"          # the daemon's tool session (an `auren chat` has its own)
log = logging.getLogger("auren")
MIN_HOLD = 0.35          # shorter key taps are ignored
MAX_LISTEN = 120         # seconds; listening stops by itself (the speech service bills per second)
# When the user stops talking (no new words; see ears.Listening.quiet_seconds). With auto-send off, it reminds
# them to press the key, then sends by itself; nothing said at all ends the listen the same way.
REMIND_AFTER = 3         # seconds without new words: "Press Super+A to send"
SEND_AFTER = 12          # seconds without new words: send what was heard
QUIET_TICK = 0.2         # how often a listen checks for quiet
# Seconds between tries to download the voice when it failed (offline: a laptop's Wi-Fi isn't up yet); the
# last one repeats until it works.
VOICE_RETRY = (30, 60, 120, 300, 600)
RESTART_EXIT = 75        # macOS: the daemon restarts itself to turn on a permission (the launch agent starts it again)
EXTRACT_IDLE = 5 * 60    # seconds without a request, then what was said is looked over for memories
ALREADY_SENT = 2         # seconds after a send by itself (of something heard) in which the talk key does nothing
BLINDFOLD_TIMEOUT = 300  # seconds a Blindfold request may take before it's stopped and shown as failed
WATCH_EVERY = 1.0        # seconds between quiet checks (the lock, the mic) while Auren says something unprompted
# Said on its own, these start a fresh conversation instead of going to the brain.
FORGET = re.compile(r"^\W*(?:(?:ok(?:ay)?|hey|auren)\W+)*(?:start (?:fresh|over|a new conversation)|new conversation|"
                    r"forget (?:everything|all that|it all|our conversation)|clear (?:your|the) memory|reset (?:yourself|the conversation))"
                    r"\W*(?:please)?\W*$", re.I)
# With memory on, "clear your memory" sounds like a wipe: the brain is asked what was meant.
CLEAR_MEMORY = re.compile(r"\bclear (?:your|the) memory\b", re.I)
# The memory commands below are the user's own words, said or typed on their own: whole words, and nothing
# after them but "please" and a full stop. A question ("memory off?") or a quotation isn't one.
_LEAD = r"^\s*(?:(?:ok(?:ay)?|hey|auren)[\s,]+)*(?:please[\s,]+)?"
_TAIL = r"(?:[\s,]+please)?[\s.!]*$"
# These turn memory on or off (memory.enabled): "turn off your memory", "turn your memory back on",
# "memory off". Never sent to the brain.
MEMORY_TOGGLE = re.compile(_LEAD + r"(?:(?:turn|switch)\s+(?:back\s+)?(?P<a>on|off)\s+(?:your|the)\s+memory"
                           r"|(?:turn|switch)\s+(?:your|the)\s+memory\s+(?:back\s+)?(?P<b>on|off)"
                           r"|(?:(?:your|the)\s+)?memory\s+(?P<c>on|off))" + _TAIL, re.I)
# This deletes what is remembered, after asking: always, at every approval level. Only the user's own yes,
# the very next thing they say, goes ahead (Daemon._wipe_pending).
MEMORY_WIPE = re.compile(_LEAD + r"(?:wipe|erase|delete)\s+(?:all\s+(?:of\s+)?)?(?:your|the)\s+memory"
                         r"(?:\s+(?:about|of)\s+me)?" + _TAIL, re.I)
# This asks for the briefing now (proactive/briefing.py), quiet rules or not: "what's up", "brief me", "give
# me the status". Only while memory and proactive.briefing are on; otherwise it goes to the brain as before.
BRIEF = re.compile(_LEAD + r"(?:what'?s\s+up|what\s+is\s+up|brief\s+me|give\s+me\s+(?:the|a)\s+"
                   r"(?:status|briefing|rundown)|what'?s\s+the\s+status)(?:\s+(?:today|now))?"
                   r"(?:[\s,]+please)?[\s.!?]*$", re.I)


# A request with more than one part ("close it and open Spotify"): after a yes to one part, the brain must go on.
PHONE_KEYS = ("phone.enabled", "phone.port", "phone.lan")    # a reload that changes one restarts the phone server
# Told to the brain with a request from the phone: the user isn't at the laptop, and reads the reply.
PHONE_NOTE = "(From the user's phone: they may be away from the laptop. Your reply is shown on the phone as text.)"
COMPOUND = re.compile(r"\b(?:and|then|also|after|afterwards|before|while|plus|next|too|as well)\b|[,;]|[.?!]\s*\S", re.I)


@dataclass(eq=False)
class Turn:
    """One request, from its listen (or typed text) to the end of its answer."""
    origin: str = "desk"        # "desk" (keys, mascot, auren-ctl) or "phone"
    id: str = ""                # the phone's request id
    device: str = ""            # the phone's device id
    open: bool = True           # until the answer ends (or nothing was heard, or it was cancelled)


def _step_label(tool: str, doing: str, args=None, guard=None) -> str:
    """A step's label for the phone: describe()'s phrase, or the tool's bare phrase when either the
    phrase or the raw tool arguments look like a secret."""
    from .memory.index import secretive
    raw = json.dumps(args, ensure_ascii=False) if args else ""
    return describe(tool)[0] if secretive(doing, raw, guard=guard) else doing


def blindfold_result(reply: str) -> tuple[bool, str]:
    """The brain's status in Blindfold mode: "ok" is done; "failed: why" (or anything else, which is then
    the reason) is a failure. Returns (ok, reason)."""
    text = reply.strip().strip("\"'`“”‘’")
    if re.fullmatch(r"ok[.!]?", text, re.I):
        return True, ""
    if m := re.match(r"failed\b\W*(.*)", text, re.I | re.S):
        return False, m.group(1).strip() or "failed"
    return False, text or "no reply"
class _Cut(threading.Event):
    """One utterance's own stop flag (Daemon._say_token), and why it was stopped: "stopped" (Stop),
    "preempted" (the talk key), "quiet" (a quiet rule while it was said)."""
    why: str | None = None

    def cut(self, why: str) -> None:
        if not self.is_set():
            self.why = why
            self.set()


def _once(fn):
    """fn, callable once (from any thread); later calls do nothing."""
    lock, done = threading.Lock(), []

    def call() -> None:
        with lock:
            if done:
                return
            done.append(True)
        fn()
    return call


def _in_use(lock: asyncio.Lock) -> bool:
    """Held, or about to be by a request already waiting for it."""
    return lock.locked() or any(not w.cancelled() for w in (getattr(lock, "_waiters", None) or ()))


def _claude_change(effort: str | None, model: str | None) -> str:
    return " and ".join(x for x in (effort and f"{effort} effort", model and f"model {model}") if x)


class Busy(asyncio.Lock):
    """One request at a time (Daemon.busy). What was left for between answers (a reload or a memory switch
    that came over the socket while an answer held it) is done as soon as it is taken next, before whatever
    took it: no request waiting for it is answered first, and the answer that asked for it (`auren config
    set` run by the brain) never waits for itself."""

    def __init__(self, between=None):
        super().__init__()
        self.between = between

    async def __aenter__(self):
        await self.acquire()
        if self.between is not None:
            try:
                await self.between()
            except BaseException:
                self.release()
                raise


class Daemon:
    _open: tuple[Turn, ...] = ()          # admitted turns, oldest first: while one is open, anyone else gets "busy"
    _hearing: Turn | None = None          # the turn the current listen belongs to
    _finishing: dict = {}                 # listens whose transcript release() waits for -> their turns (a Stop
                                          # empties it; always replaced, never changed in place)
    phone = None                          # the phone server's hub (phone_server.Hub), when it runs
    focus = None                          # Focus Lock's engine (focus.Engine), from serve() on
    phone_requests = None                 # what phones asked (phone_server.Requests): kept across its restarts
    session_id = ""                       # this conversation's id (state.json `sessionId`): new with each fresh one
    _phone_lock: asyncio.Lock | None = None
    _request = ""                       # what the user asked, when Auren answered with questions (not told to the brain again)
    _wipe_pending: float | None = None  # when "wipe your memory?" was asked (monotonic): only the next message answers it
    _memory_seen: tuple[bool, int] | None = None   # memory.state() the brain was started with (None: not looked yet)
    _reload_later = False                 # a reload left for between answers (Busy)
    _memory_applied: bool | None = None   # memory.enabled() as last applied: switched to, or moved on by a reload
    _handover_until: float | None = None  # the end of Codex's turn that a state refresh is set for
    _earlier: tuple[str, ...] = ()       # what happened to answers the brain wasn't told of yet (told with the next message)
    _sent_by_itself = float("-inf")       # when a listen last ended without the key (quiet), time.monotonic()
    _reminding = False                    # the "Press Super+A to send" reminder is up (state.json `remind`)
    _quiet_watch: asyncio.Task | None = None   # the current listen's _watch_quiet (kept: the loop holds tasks weakly)
    _voice_task: asyncio.Task | None = None    # _fetch_voice, while the voice is missing (one at a time)
    _voice_wake: asyncio.Event | None = None   # set by voice-load: try the cache now, not after the wait
    _blind_result: str | None = None     # Blindfold: how the last request ended, "ok" or "failed" (None: none yet, or one runs)
    _blind_reason = ""
    _proactive = None                     # proactive.engine.Proactive, while its loop runs (memory on, Linux)
    _proactive_paused: str | None = None  # "proactive paused: <probe> failing" (state.json proactivePaused)
    _proactive_task: asyncio.Task | None = None
    _serving = False                      # serve() has started: only then does the proactive loop run
    _sync_task: asyncio.Task | None = None     # the latest sync_proactive (kept: the loop holds tasks weakly)
    _sync_lock: asyncio.Lock | None = None     # one start or stop of the proactive loop at a time
    _on_audio = None                      # called once, from the voice's thread, when what is said starts playing
    _say_token: _Cut | None = None        # what is being said now (or about to be): Stop, the talk key, quiet cut it
    _played = False                       # the last say() was heard: some of its audio played, or its bubble showed
    _bubble: asyncio.Event | None = None  # set to end an unprompted bubble at once (Stop, the talk key)
    _brief_token: object | None = None    # the "what's up" being written; Stop clears it
    _extract_timer: asyncio.TimerHandle | None = None   # extraction after EXTRACT_IDLE seconds without a request
    _extracting: asyncio.Task | None = None    # the extraction round running now (memory/extract.py)
    _extract_again = False                # asked for while one ran: another round once it ends
    _extract_upto: int | None = None      # how far in history.jsonl the next round reads (None: to the end)

    def __init__(self, speak: bool = True):
        self.settings = load_settings()
        self.session_id = uuid.uuid4().hex[:12]
        self._memory_seen = memory.state()          # config.toml decides, in every process (memory/__init__)
        self._memory_applied = memory.enabled()
        self.profile = Profile()
        self.tools = Runtime(TOOLS_SOCKET)           # serving from serve() on
        self.tools.phone_screen = self.phone_screen_offer
        self.tools.redeem_guard = self._fingerprint_guard
        self.tools.set_memory(SESSION, self._memory_seen)      # its brain's prompt and tools go by it
        s = self.settings
        self.tools.level = s["safety"]
        self.voice = None                             # before _blindfold, which stops it
        self._blindfold(s["blindfold"])
        self.brain = Brain(self.tools, SESSION, mode=s["brain"], effort=s["effort"], claude_model=s["brain.claude_model"],
                           codex_model=s["brain.codex_model"], codex_effort=s["brain.codex_effort"])
        self._keys_lock = threading.Lock()            # macOS: one talk-key tap at a time (_listen_for_keys)
        self.speak_enabled = speak                    # False: started with --quiet, the voice isn't even loaded
        self.vocab = vocabulary(self.profile)
        self.listening: Listening | None = None
        self.state, self.detail = "starting", ""
        self.busy = Busy(self._between)
        self._waiting_for_busy: set[asyncio.Task] = set()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.level = Level()

    # --- state ---------------------------------------------------------------------

    def set_state(self, state: str, detail: str = "", **extra) -> None:
        self.state, self.detail = state, detail
        RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({"state": state, "detail": detail, "since": time.time(), "pid": os.getpid(),
                                   "brain": "codex" if self.brain.using_backup else "claude",
                                   "mode": self.brain.mode, "effort": self.brain.primary.effort, "codexModel": self.brain.backup.model,
                                   "codexEffort": self.brain.backup.effort, "voice": self.voice_on,
                                   "safety": self.tools.chosen,          # the user's level, also in Blindfold
                                   "blindfold": self.tools.blindfold, "blindfoldResult": self._blind_result,
                                   "blindfoldReason": self._blind_reason,
                                   "voiceName": self.voice.name if self.voice else self.settings["voiceName"],
                                   "voices": list(VOICES),
                                   "tts": tuning(self.settings), "autosend": self.autosend,
                                   "autosendAfter": self.autosend_after, "origin": self._origin(),
                                   "proactivePaused": self._proactive_paused, "sessionId": self.session_id,
                                   "memoryEnabled": memory.enabled(),
                                   "focus": self.focus.view(pc=True) if self.focus else None,
                                   "herdr": self.settings.get("herdr", "auto"), "herdrs": installed_backends(), **extra}))
        tmp.replace(STATE_FILE)
        if self.phone:
            self.phone.state_changed()
        if state != "listening":           # partial transcripts would flood the log
            log.info("state %s %s", state, detail[:120])
        self._watch_handover()

    def _watch_handover(self) -> None:
        """Codex answers for Claude only until Brain.RETRY_AFTER is up: rewrite the state then, or an idle
        daemon leaves the panel showing Codex (and its effort) while Claude would answer."""
        until = self.brain.backup_until
        if until is None or until == self._handover_until or self.loop is None:
            return
        self._handover_until = until
        self.loop.call_later(max(0.0, until - time.time()) + 0.5, self._refresh_state)

    @property
    def autosend(self) -> bool:
        return bool(self.settings.get("autosend", False))

    @property
    def autosend_after(self) -> float:
        return float(self.settings.get("autosendAfter", 5))

    @property
    def voice_on(self) -> bool:
        return bool(self.voice and self.speak_enabled and self.settings["voice"])

    def _refresh_state(self) -> None:
        """A setting changed: rewrite the state file so the mascot and the bar see it."""
        try:
            extra = {k: v for k, v in json.loads(STATE_FILE.read_text()).items()
                     if k not in ("state", "detail", "since", "pid", "brain", "mode", "effort", "codexModel", "codexEffort",
                                  "voice", "voiceName", "voices", "tts", "safety", "autosend", "autosendAfter", "origin",
                                  "blindfold", "blindfoldResult", "blindfoldReason", "proactivePaused",
                                  "sessionId", "memoryEnabled", "focus", "herdr", "herdrs")}
        except (OSError, json.JSONDecodeError):
            extra = {}
        self.set_state(self.state, self.detail, **extra)

    # --- turns: one at a time, from the desk or the phone ---------------------------------------------

    def _live(self) -> tuple[Turn, ...]:
        self._open = tuple(t for t in self._open if t.open)
        return self._open

    def _origin(self) -> str | None:
        live = self._live()
        return live[0].origin if live else None

    def busy_for(self, origin: str, device: str = "") -> bool:
        """Is someone else's turn under way? Someone is the desk, or one phone: a second phone is someone else.
        The same someone's next request queues behind its first (the brain answers one at a time)."""
        return any((t.origin, t.device) != (origin, device) for t in self._live())

    def admit(self, turn: Turn) -> bool:
        """Start this turn, unless someone else has one open: then it's refused (busy). A new turn never
        replaces an open one: each stays counted until it closes."""
        if self.busy_for(turn.origin, turn.device):
            return False
        self._open = (*self._live(), turn)
        return True

    def open_turn(self, device: str, rid: str) -> bool:
        """Is this phone's request still being heard or answered (so its reply is still to come)?"""
        return any(t.origin == "phone" and t.device == device and t.id == rid for t in self._live())

    def _phone_turn(self) -> bool:
        return self._origin() == "phone"

    def _needs_fingerprint(self, yes: bool, signed: bool, turn: Turn | None, tokens) -> bool:
        """A yes from the phone that isn't the signed alert.action (the phone's answer button, its chat, its
        speech) can't approve a question the phone was sent as a fingerprint approval (phone_features)."""
        if not yes or signed or turn is None or turn.origin != "phone":
            return False
        from . import phone_features
        return phone_features.needs_fingerprint(tokens)

    def _fingerprint_guard(self, tokens: list[str]) -> str | None:
        """The brain's confirm_action, from the tools' thread: on a phone's turn, refused for those questions."""
        origin = next((t.origin for t in self._open if t.open), None)     # read only: _live() writes
        from . import phone_features
        return phone_features.FINGERPRINT if origin == "phone" and phone_features.needs_fingerprint(tokens) else None

    def _show(self, *args, **kwargs) -> None:
        if not self._phone_turn():           # the user is at the phone: nothing pops up on the PC
            notice.show(*args, **kwargs)

    def _notify(self, *args, **kwargs) -> None:
        if not self._phone_turn():
            notice.notify(*args, **kwargs)

    def _desk_refused(self) -> str:
        notice.show("Auren is busy with your phone", "auren", 2000)
        return "busy"

    def _from_thread(self, state: str, detail: str = "", **extra) -> None:
        self.loop.call_soon_threadsafe(lambda: self.set_state(state, detail, **extra))

    # --- warm-up ------------------------------------------------------------------------

    async def warm_up(self) -> None:
        """Load the voice and start the brain (Claude's process; none in codex mode). Neither failing stops
        the daemon: without the voice, replies show in the mascot's bubble; a brain that didn't start is
        retried on the first request."""
        t = time.perf_counter()
        problems = []
        if self.speak_enabled:
            from .voice import VoiceModelMissing
            try:
                await self._load_voice()
            except VoiceModelMissing:
                # An update that changed the voice model (Supertonic to Phonon in 0.1.7): a package update (yay)
                # runs no setup, so the daemon fetches the new model itself, in the background. Replies show as
                # text until it's ready.
                self._start_fetch()
                problems.append("downloading the voice: replies are text until it's ready")
            except Exception as e:  # noqa: BLE001 - run text-only rather than not at all
                log.error("voice didn't load, replies are text only: %s", e)
                problems.append(f"voice off ({str(e)[:80]})")
        try:
            await asyncio.to_thread(self.brain.warm)
        except Exception as e:  # noqa: BLE001
            log.error("brain didn't start: %s", e)
            problems.append(f"brain didn't start ({str(e)[:80]})")
        log.info("ready in %.1fs (vocabulary %d terms)", time.perf_counter() - t, len(self.vocab))
        self.set_state("idle", "; ".join(problems))

    async def _load_voice(self) -> None:
        from .voice import Voice
        voice = await asyncio.to_thread(Voice, on_level=self.level.set, on_sentence=self._caption)
        voice.tune(self.settings)
        try:
            voice.set_voice(self.settings["voiceName"])
        except ValueError as e:
            log.warning("%s", e)
        self.voice = voice
        from .voice import retire_old_model
        await asyncio.to_thread(retire_old_model, log.info)   # an update from Supertonic: its 380 MB go

    def _start_fetch(self, cached: bool = False) -> None:
        self._voice_wake = asyncio.Event()
        if cached:
            self._voice_wake.set()
        self._voice_task = asyncio.create_task(self._fetch_voice(announce=not cached))

    async def _fetch_voice(self, announce: bool = True) -> None:
        """Download the voice model and its voices, then speak with them (replies were text until then).
        While that fails it keeps trying (VOICE_RETRY); a voice-load (`auren voice-model` filled the cache)
        tries the cache at once."""
        from .voice import VoiceModelMissing, download_model
        if announce:
            log.info("the voice model isn't downloaded: downloading it now (about 100 MB)")
            self._notify("Auren", "Downloading Auren's new voice (about 100 MB). Replies show as text until it's ready.",
                         always=True)
        for attempt in itertools.count():
            try:
                if self._voice_wake.is_set():
                    self._voice_wake.clear()
                    with contextlib.suppress(VoiceModelMissing):
                        await self._load_voice()
                if not self.voice:
                    await asyncio.to_thread(download_model, log.info)
                    await self._load_voice()
                break
            except Exception as e:  # noqa: BLE001 - offline, the Hub down: text only until it works
                wait = VOICE_RETRY[min(attempt, len(VOICE_RETRY) - 1)]
                log.error("couldn't download the voice, replies are text only; trying again in %d s: %s", wait, e)
                if attempt == 0:
                    self._notify("Auren", "Couldn't download Auren's voice yet (offline?). It keeps trying; replies "
                                 "are text until then.", always=True)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._voice_wake.wait(), wait)
        log.info("voice downloaded and loaded")
        if self.state == "idle" and "downloading the voice" in self.detail:
            self.set_state("idle", "; ".join(p for p in self.detail.split("; ") if not p.startswith("downloading the voice")))

    def _voice_load(self) -> str:
        """voice-load: speak with the voice now if it wasn't there (`auren voice-model` just fetched it), not
        after the next try or a restart."""
        if self.voice:
            return "voice loaded"
        if not self.speak_enabled:
            return "voice off (started with --quiet)"
        if self._voice_task and not self._voice_task.done():
            self._voice_wake.set()
        else:
            self._start_fetch(cached=True)
        return "loading the voice"

    # --- commands -----------------------------------------------------------------------

    async def command(self, line: str) -> str:
        cmd, _, arg = line.strip().partition(" ")
        if cmd.startswith("focus-"):                 # Focus Lock's verbs (focus.Engine.command)
            return await self.focus.command(cmd, arg) if self.focus else "error: Focus Lock isn't running"
        if cmd == "phone-key-enroll":                # the desktop only: a phone's messages never reach command()
            from . import phone_features
            return phone_features.open_enrollment()
        if cmd in ("talk", "talk-fresh", "listen", "listen-fresh") and not self.listening and time.monotonic() - self._sent_by_itself < ALREADY_SENT:
            return "already sent"                    # pressed to send just as the quiet sent it: not a new listen or a stop
        if cmd in ("talk", "talk-fresh", "listen", "listen-fresh") and not self.listening and self.state in ("thinking", "working"):
            await self.cancel()                      # the talk key stops an answer in progress
            return "stopped"
        if cmd in ("talk", "talk-fresh", "listen", "listen-fresh", "start", "stop") and self.busy_for("desk"):
            return self._desk_refused()              # the phone is talking or being answered
        if cmd == "talk":
            return await (self.release() if self.listening else self.press())
        if cmd == "talk-fresh":
            return await (self.release() if self.listening else self.press(fresh=True))
        if cmd in ("listen", "listen-fresh"):
            return await (self.release() if self.listening else self.press(cmd == "listen-fresh", hands_free=True))
        if cmd == "start":
            return await self.press()
        if cmd == "stop":
            return await self.release()
        if cmd == "voice-name":
            name, _, sample = arg.strip().partition(" ")
            try:
                name = self.set_voice_name(name)
            except ValueError as e:
                return str(e)
            if self.voice and self.state == "idle":
                asyncio.create_task(self._say_locked(sample.strip() or f"Hi, this is {name}."))
            return "voice " + name
        if cmd == "tts":
            return self._tts(arg.split())
        if cmd == "voice-load":
            return self._voice_load()
        if cmd == "cancel":
            await self.cancel()
            return "cancelled"
        if cmd == "ask" and arg:
            turn = Turn("desk")
            if not self.admit(turn):
                return self._desk_refused()
            asyncio.create_task(self.respond(arg, source="typed", turn=turn))
            return "asked"
        if cmd == "say" and arg:
            asyncio.create_task(self._say_locked(arg))
            return "saying"
        if cmd == "forget":
            asyncio.create_task(self.forget())
            return "forgetting"
        if cmd == "voice":
            want = {"on": True, "off": False, "toggle": not self.settings["voice"]}.get(arg.strip())
            if want is None:
                return "usage: voice on|off|toggle"
            self._save({"voice": want})
            if not want and self.voice:
                self.voice.stop()
            self._refresh_state()
            return "voice " + ("on" if want else "off")
        if cmd == "brain":
            mode = arg.strip()
            if mode not in Brain.MODES:
                return "usage: brain auto|claude|codex"
            self.brain.mode = mode
            self._save({"brain": mode})
            asyncio.create_task(self._warm())
            self._refresh_state()
            return "brain " + mode
        if cmd == "effort":
            level = arg.strip()
            if level not in Brain.EFFORTS:
                return "usage: effort " + "|".join(Brain.EFFORTS)
            self._save({"effort": level})
            asyncio.create_task(self._set_claude(effort=level))
            return "effort " + level
        if cmd == "codex-effort":
            level = arg.strip()
            if level not in Brain.CODEX_EFFORTS:
                return "usage: codex-effort " + "|".join(Brain.CODEX_EFFORTS)
            self.brain.set_codex(self.brain.backup.model, level)      # from the next request, no fresh start
            self._save({"brain.codex_effort": level})
            self._refresh_state()
            return "codex-effort " + level
        if cmd == "safety":
            level = arg.strip()
            if level not in LEVELS:
                return "usage: safety " + "|".join(LEVELS)
            self.tools.set_level(level)
            self._save({"safety": level})
            self._refresh_state()
            return "safety " + level
        if cmd == "autosend":
            return self._autosend(arg.split())
        if cmd == "herdr":
            use = arg.strip()
            if use not in HERDR_USES:
                return "usage: herdr " + "|".join(HERDR_USES)
            self._save({"herdr": use})           # the tools read it from config.toml at their next job
            self._refresh_state()
            return "herdr " + use
        if cmd == "blindfold":
            want = {"on": True, "off": False, "toggle": not self.tools.blindfold}.get(arg.strip())
            if want is None:
                return "usage: blindfold on|off|toggle"
            self._save({"blindfold": want})
            self._blindfold(want)
            self._refresh_state()
            return "blindfold " + ("on" if want else "off")
        if cmd in ("yes", "no"):
            return self.yes_no(cmd == "yes", Turn("desk"), "button")
        if cmd == "status":
            return json.dumps({"state": self.state, "detail": self.detail,
                               "brain": "codex" if self.brain.using_backup else "claude",
                               "mode": self.brain.mode, "effort": self.brain.primary.effort,
                               "voice": self.voice_on, "safety": self.tools.chosen, "blindfold": self.tools.blindfold,
                               "proactivePaused": self._proactive_paused})
        if cmd == "reload":
            return await self._reload()
        if cmd == "memory" and arg.split()[:1] not in (["on"], ["off"]):
            return await self._memory_page(arg)     # the panel's Memory page
        if cmd == "memory":                     # auren memory on|off: answered once it's done
            want = {"on": True, "off": False}.get(arg.strip())
            if want is None:
                return "usage: memory on|off"
            if not MAC and _in_use(self.busy):   # the answer in progress may be the one that ran it
                # Written now, as `config set` writes it: the last write wins. Only applying it (the
                # generation, Claude started again) waits, for the reload between answers.
                if not await asyncio.to_thread(save_settings, {"memory.enabled": want}):
                    return (f"I couldn't turn my memory {'on' if want else 'off'}: my settings file has a "
                            "mistake in it (auren config edit).")
                self._do_later()
                return f"Memory turns {'on' if want else 'off'} after the current answer."
            return await self.set_memory(want, say=False)
        if cmd == "permissions" and MAC:          # macOS asks this process, the one that needs them
            return await self._permissions(arg.strip())
        if cmd == "quit":
            asyncio.get_running_loop().call_later(0.1, self.loop.stop)
            return "bye"
        return f"unknown command: {cmd}"

    def yes_no(self, yes: bool, turn: Turn, source: str, ask: str | None = None, signed: bool = False) -> str:
        """The answer buttons (the mascot's, auren-ctl yes|no, the phone's). The phone names the question it
        answers (`ask`, from the state it showed): a yes meant for another batch approves nothing.
        signed: the phone's fingerprint-signed alert.action, already verified (phone_features)."""
        waiting = self.tools.confirmations.batch(SESSION)
        if not waiting:
            self._wipe_pending = None           # a wipe is only ever answered in words
            return "nothing is waiting for an answer"
        if ask is not None and ask != ask_id(waiting):
            return "that question is no longer open"
        if self._needs_fingerprint(yes, signed, turn, [t for t, _ in waiting]):
            from .phone_features import FINGERPRINT
            return "error: " + FINGERPRINT
        if not self.admit(turn):
            return "busy" if turn.origin == "phone" else self._desk_refused()
        # Only what is shown now: a second click, or a question asked meanwhile, isn't covered by this one.
        asyncio.create_task(self.answer(yes, source, {t for t, _ in waiting}, turn, signed))
        return ("approved " if yes else "dropped ") + str(len(waiting))

    # --- the phone (phone_server.Hub calls these) --------------------------------------------------

    def _second_start(self, turn: Turn) -> bool:
        """The phone asks or starts again while its own turn is open: a second start is busy (it doesn't
        queue behind the first, as the desk's own does)."""
        return any(t.origin == "phone" and t.device == turn.device for t in self._live())

    def phone_ask(self, turn: Turn, text: str, source: str = "phone", routine: str = "") -> str:
        if routine and self.tools.blindfold:
            return "error: Blindfold is on: routines don't run from the phone"
        if self._second_start(turn) or not self.admit(turn):
            return "busy"
        asyncio.create_task(self.respond(text, source=source, turn=turn, routine=routine))
        return "ok"

    async def phone_talk(self, turn: Turn, audio: asyncio.Queue, hands_free: bool = False, fresh: bool = False) -> str:
        if self.listening or self.state in ("thinking", "working") or self._second_start(turn) or not self.admit(turn):
            return "busy"
        out = await self.press(fresh, hands_free, turn=turn, audio=audio)
        return "ok" if out == "listening" else out

    def _hears(self, device: str) -> bool:
        h = self._hearing
        return bool(h and h.open and h.origin == "phone" and h.device == device)

    async def phone_talk_stop(self, device: str) -> str:
        if not self.listening or not self._hears(device):       # only the phone that started it ends it
            return "not listening"
        return await self.release()

    async def phone_gone(self, device: str) -> None:
        """A phone disconnected: a listen it was feeding can't go on (nor the transcript it was waiting for)."""
        finishing = any(t.origin == "phone" and t.device == device for t in self._finishing.values())
        if (self.listening and self._hears(device)) or finishing:
            await self.cancel()

    def phone_screen_offer(self, action: str, monitor: str = "") -> str:
        """share_screen, from a tool's thread: the offer goes to the phone that asked (on a phone turn), else to
        every connected phone. Raises when no phone can get it."""
        hub, loop = self.phone, self.loop
        if hub is None or loop is None:
            raise ValueError("the phone remote isn't running: pair a phone with auren phone pair")
        live = self._live()
        device = live[0].device if live and live[0].origin == "phone" else ""
        sent = asyncio.run_coroutine_threadsafe(self._offer_screen(hub, action, monitor, device), loop).result(5)
        if action == "stop":
            return "stopped showing the screen on the phone"
        if not sent:
            raise ValueError("no phone is connected: open the Auren app on the phone first")
        return (f"offered the screen{' (' + monitor + ')' if monitor else ''} to the phone: it shows once the user "
                "taps Watch there")

    @staticmethod
    async def _offer_screen(hub, action: str, monitor: str, device: str) -> int:
        return hub.offer_screen(action, monitor, device)

    def phone_control(self, action: dict, timeout: float) -> dict:
        """One phone action for the phone tools, which run on the tool server's threads: it goes to the phone
        over the server's loop, and this thread waits for the answer."""
        hub, loop = self.phone, self.loop
        if hub is None or loop is None:
            return {"ok": False, "error": "the phone server isn't running (auren doctor, Phone section)"}
        try:
            return asyncio.run_coroutine_threadsafe(hub.control(action, timeout), loop).result(timeout + 5)
        except TimeoutError:
            return {"ok": False, "error": "the phone didn't answer"}

    async def phone_paired_changed(self) -> None:
        """The first phone was paired or the last one unpaired: Claude's tools and rules change with it, and
        they're fixed when it starts, so it starts again (a fresh conversation), between answers."""
        async with self.busy:
            self._fresh()
            await asyncio.to_thread(self.brain.forget)
            log.info("phone paired or unpaired: fresh conversation, with send_to_phone %s",
                     "offered" if self.phone and self.phone.paired else "left out")

    def _save(self, changes: dict) -> None:
        """Use these settings now and write only them to config.toml: edits made to the file since the
        last reload stay as they are."""
        self.settings.update(changes)
        save_settings(changes)

    LATER = "Auren picks it up after the current answer"

    async def _reload(self) -> str:
        """Apply config.toml and the vocabulary as they are now (after `auren config set`, `auren vocab add`
        or an edit). New words are used from the next press. The settings are read and applied holding the
        lock: at once if no answer is going, or else as soon as it ends, before any request waiting for it
        (Busy), and this says so without waiting (the answer may be the one that asked for it). Two reloads
        are applied one after the other, each with the file as it is then."""
        vocab = vocabulary(self.profile)
        vocab_changed, self.vocab = vocab != self.vocab, vocab
        if _in_use(self.busy):
            self._do_later()
            return self.LATER
        async with self.busy:
            reply = await self._apply_settings()
        return "Auren picked up the new words" if vocab_changed and reply == "no changes" else reply

    def _do_later(self) -> None:
        """Leave a reload for when the answer in progress ends (Busy.between): config.toml as it is then,
        everything in it (memory.enabled, Claude's model and effort...). Something takes the lock then, so it
        is done even if no request is waiting."""
        self._reload_later = True

        async def take():
            async with self.busy:
                pass
        task = asyncio.create_task(take())
        self._waiting_for_busy.add(task)
        task.add_done_callback(self._waiting_for_busy.discard)

    async def _between(self) -> None:
        """The reload left for between answers (the lock was just taken), all of it applied here: whatever
        took the lock goes by it."""
        if not self._reload_later:
            return
        self._reload_later = False
        try:
            reply = await self._apply_settings()
        except Exception as e:  # noqa: BLE001 - the request that took the lock still goes on
            log.error("reload left for after the answer failed: %s", type(e).__name__)
            return
        if reply.startswith("error"):
            log.warning("reload after the answer: %s", reply)

    async def _apply_settings(self) -> str:
        """The reload itself (the lock is held): config.toml as it is now, all of it applied before the lock
        goes to anyone else (Claude's model or effort too). Nothing is written back to it. memory.enabled
        otherwise than last applied (by hand, `auren config set`, `auren memory` during an answer) is a
        switch: the generation moves on, for every process, and Claude starts again. One that failed
        (memory.gen couldn't be written) is tried again by the next reload."""
        new = load_settings()
        changed = [k for k in new if new[k] != self.settings.get(k)]
        on = memory.enabled()
        switch = not MAC and on != self._memory_applied        # macOS: memory is off whatever it says
        if not changed and not switch:
            return "no changes"
        old, self.settings = self.settings, new
        if MAC and (new["keys.talk"], new["keys.talk_fresh"]) != (old["keys.talk"], old["keys.talk_fresh"]):
            self._listen_for_keys()
        if new["safety"] != old["safety"]:
            self.tools.set_level(new["safety"])
        if new["blindfold"] != old.get("blindfold", False):
            self._blindfold(new["blindfold"])
        if self.voice:
            if new["voiceName"] != old["voiceName"]:
                try:
                    self.voice.set_voice(new["voiceName"])
                except ValueError as e:
                    log.warning("config: %s", e)
                    self.settings["voiceName"] = self.voice.name
            self.voice.tune(new)
            if old["voice"] and not new["voice"]:
                self.voice.stop()
        self.brain.mode = new["brain"]
        self.brain.set_codex(new["brain.codex_model"], new["brain.codex_effort"])
        if any(new.get(k) != old.get(k) for k in PHONE_KEYS):
            asyncio.create_task(self._restart_phone())
        if any(k.startswith("proactive.") for k in changed):
            self._sync_proactive()
        self._refresh_state()
        effort = new["effort"] if new["effort"] != old["effort"] else None
        model = new["brain.claude_model"] if new["brain.claude_model"] != old["brain.claude_model"] else None
        reply, shown = "Auren picked it up", False
        if switch:
            shown = self._busy_state(f"Turning memory {'on' if on else 'off'}…")
            try:
                await asyncio.to_thread(memory.changed)
            except OSError as e:            # not applied: the next reload tries again
                log.warning("memory.gen can't be written: %s", type(e).__name__)
                reply = f"error: memory couldn't be switched ({type(e).__name__}); Claude started again"
            else:
                self._memory_applied = on
            self._sync_proactive()                 # the loop follows memory, switched or not
        if effort or model:
            what = _claude_change(effort, model)
            shown = self._busy_state(f"Switching to {what}…") or shown
            self._fresh()
            await self._restart_brain(self.brain.set_claude, effort, model)
            log.info("claude: %s (fresh conversation)", what)
            self._history({"at": time.time(), "source": "forget", "transcript": "", "reply": f"({what})",
                           "tools": [], "brain": self._brain_name()})
        if switch:
            # After set_claude: the brain started again is the one with the new model and effort.
            await self._start_over("memory switched in config.toml, fresh conversation")
        elif not (effort or model) and new["brain"] != old["brain"]:
            try:
                await asyncio.to_thread(self.brain.warm)
            except Exception as e:  # noqa: BLE001 - retried on the next request
                log.error("brain didn't start: %s", e)
        if shown and not self.listening:
            self.idle()                     # what takes the lock next sets its own state
        return reply

    def _busy_state(self, detail: str) -> bool:
        """'thinking' while settings are applied, unless a listen is showing (it keeps its state)."""
        if self.listening:
            return False
        self.set_state("thinking", detail)
        return True

    def set_voice_name(self, name: str) -> str:
        """Pick the voice (`auren-ctl voice-name`, the bar, a phone's voice.set): one setting, which the phone
        also speaks with. Works without the PC's voice loaded. Returns the name; ValueError for an unknown one."""
        try:
            name = SETTING_KEYS["voiceName"].check(name)
        except ValueError as e:
            raise ValueError(f"no voice {name!r}: choose {e}") from None
        if self.voice:
            self.voice.set_voice(name)
        self._save({"voiceName": name})
        self._refresh_state()
        return name

    def _autosend(self, words: list[str]) -> str:
        """autosend on | off | toggle | after 5"""
        usage = "usage: autosend on|off|toggle | autosend after 1..15"
        if len(words) == 2 and words[0] == "after":
            try:
                after = SETTING_KEYS["autosendAfter"].check(words[1])
            except ValueError as e:
                return f"autosend after should be {e}"
            self._save({"autosendAfter": after})
        elif len(words) == 1 and words[0] in ("on", "off", "toggle"):
            self._save({"autosend": not self.autosend if words[0] == "toggle" else words[0] == "on"})
        else:
            return usage
        self._refresh_state()
        return f"autosend {'on' if self.autosend else 'off'}, after {self.autosend_after:g} s"

    def _tts(self, words: list[str]) -> str:
        """tts speed 1.1 | volume 0.8 | pause 0.2 (several at once is fine) | reset"""
        if words == ["reset"]:
            values = tuning()
        else:
            if not words or len(words) % 2 or any(k not in TUNING for k in words[::2]):
                return "usage: tts speed {1}..{2} | volume {4}..{5} | pause {7}..{8} | reset".format(
                    *TUNING["speed"], *TUNING["volume"], *TUNING["pause"])
            values = tuning({**self.settings, **dict(zip(words[::2], words[1::2], strict=True))})
        self._save(values)
        if self.voice:
            self.voice.tune(values)
        self._refresh_state()
        return "tts " + " ".join(f"{k} {v}" for k, v in values.items())

    async def press(self, fresh: bool = False, hands_free: bool = False, turn: Turn | None = None,
                    audio: asyncio.Queue | None = None) -> str:
        if self.listening:
            return "already listening"
        turn = turn or Turn("desk")
        if not self.admit(turn):
            return self._desk_refused()
        self._hearing = turn
        self._blind_start()
        self._end_say("preempted")       # talking over auren interrupts it
        if fresh:                        # restart the brain while the user speaks; the answer waits for it
            asyncio.create_task(self._forget_quietly())
        def ended() -> None:                 # hands-free: the user stopped talking, so send it
            if self.listening is session:
                asyncio.create_task(self.release())
        session = self.listening = Listening(self.vocab, on_level=self.level.set, on_end=ended if hands_free else None,
                                             tag=self._proactive is not None,
                                             audio=audio)
        session.on_partial = lambda _text: self._show_listening(session, fresh)
        self._reminding = False
        try:
            await self.listening.start()
        except Exception as e:  # noqa: BLE001
            self.listening = None
            if self._blind_end(False, f"couldn't start listening: {e}"):
                self._close(turn)
                return f"error: {e}"
            self._notify("Auren couldn't start listening", str(e), "error")
            self._close(turn)
            self.set_state("error", str(e))
            return f"error: {e}"
        self.set_state("listening", "", fresh=fresh)
        self._show("Listening (fresh start)…" if fresh else "Listening…", "listening", 1200)
        self._quiet_watch = asyncio.create_task(self._watch_quiet(session, fresh))
        return "listening"

    def _quiet_action(self, session: Listening) -> str:
        return after_quiet(session.quiet_seconds, session.words > 0, self.autosend, self.autosend_after)

    def _show_listening(self, session: Listening, fresh: bool, what: str | None = None) -> None:
        """What this listen heard so far, with the reminder if it's due. New live text and the quiet watch
        both write it, so a revised partial (no new words) keeps a reminder that is still due."""
        if self.listening is not session:                # a partial arriving after the send, or an older listen
            return
        self._reminding = (self._quiet_action(session) if what is None else what) == "remind"
        self.set_state("listening", session.text, fresh=fresh, **({"remind": True} if self._reminding else {}))

    async def _watch_quiet(self, session: Listening, fresh: bool) -> None:
        """While this listen lasts: remind the user to send when they go quiet, and send by itself after a
        while (auto-send: after its own delay), so a forgotten key press doesn't leave the mic open. It also
        enforces MAX_LISTEN, so if it fails, it stops the listen rather than leave the mic open."""
        try:
            await self._watch_quiet_until_sent(session, fresh)
        except Exception as e:  # noqa: BLE001 - logged and reported; the listen must not outlive its watch
            log.exception("the quiet watch failed: stopping this listen")
            if self.listening is session:
                await self.cancel()
            else:                                            # it failed in release(): its mic may still be open
                await session.cancel()
                if self.listening is None:                   # not if the user started another listen meanwhile
                    self.level.set(0)
                    self.set_state("error", f"listening failed: {e}"[:200])
            self._notify("Auren stopped listening", str(e)[:200], "error")

    async def _watch_quiet_until_sent(self, session: Listening, fresh: bool) -> None:
        while self.listening is session:
            await asyncio.sleep(QUIET_TICK)
            if self.listening is not session:
                return
            quiet, heard = session.quiet_seconds, session.words > 0
            what = after_quiet(quiet, heard, self.autosend, self.autosend_after)
            if session.held_seconds >= MAX_LISTEN:
                log.info("listening stopped after %ss", MAX_LISTEN)
                what = "send"
            elif what == "send":
                how = "nothing said" if not heard else "auto-send" if self.autosend else "sending by itself"
                log.info("%s after %.1fs without new words", how, quiet)
            if what == "send":
                # Stamped before and after: a press while the final transcript comes in, or just as the answer
                # starts, was meant to send this listen, not to start another or stop the answer. With nothing
                # heard there's nothing to answer, and a press is a new try.
                if heard:
                    self._sent_by_itself = time.monotonic()
                await self.release()
                if heard:
                    self._sent_by_itself = time.monotonic()
                return
            if (what == "remind") != self._reminding:      # due now, or talking again took it away
                self._show_listening(session, fresh, what)
                if self._reminding:
                    self._show("Press Super+A to send", "listening", 3000)

    async def _set_claude(self, effort: str | None = None, model: str | None = None) -> None:
        what = _claude_change(effort, model)
        async with self.busy:              # after the current answer, if there is one
            if not self.listening:         # under a listen, it keeps the listen's state (see forget)
                self.set_state("thinking", f"Switching to {what}…")
            self._fresh()
            await self._restart_brain(self.brain.set_claude, effort, model)
            log.info("claude: %s (fresh conversation)", what)
            self._history({"at": time.time(), "source": "forget", "transcript": "", "reply": f"({what})",
                           "tools": [], "brain": self._brain_name()})
        if not self.listening:
            self.idle()

    async def _warm(self) -> None:
        """After a mode change: start Claude if the mode now uses it, stop it if not (between answers)."""
        async with self.busy:
            try:
                await asyncio.to_thread(self.brain.warm)
            except Exception as e:  # noqa: BLE001 - retried on the next request
                log.error("brain didn't start: %s", e)

    async def _restart_brain(self, fn, *args) -> None:
        """A brain call that (re)starts Claude: one that can't start (not installed, say) is logged, and
        the next request says why. It mustn't leave the state stuck on "Starting fresh…"."""
        try:
            await asyncio.to_thread(fn, *args)
        except BrainError as e:
            log.error("brain didn't start: %s", e)

    MEMORY_USAGE = ("usage: memory on|off|status|recent [n]|core|pin <id>|unpin <id>|delete <id>|folder|open"
                    "|set <toggle> on|off")

    async def _memory_page(self, arg: str) -> str:
        """The panel's Memory page (memory/page.py; docs/ipc.md). Replies JSON for status, recent and core,
        a line for the rest; one starting `error:` is a failure."""
        from .memory import page
        sub, _, rest = arg.strip().partition(" ")
        rest = rest.strip()
        try:
            if sub == "status":
                return page.dumps(await asyncio.to_thread(page.status, self.settings))
            if sub == "recent":
                n = int(rest) if rest.isdigit() else page.RECENT
                return page.dumps(await asyncio.to_thread(page.recent, n))
            if sub == "core":
                return page.dumps(await asyncio.to_thread(page.core_facts))
            if sub in ("pin", "unpin") and rest:
                return await asyncio.to_thread(page.pin, rest, sub == "pin")
            if sub == "delete" and rest:
                return await asyncio.to_thread(page.delete, rest)
            if sub == "folder":
                return str(memory.ROOT)
            if sub == "open":
                return await asyncio.to_thread(page.open_folder)
            if sub == "set":
                key, _, value = rest.partition(" ")
                want = {"on": True, "off": False}.get(value.strip())
                key = key if "." in key else f"memory.{key}"
                if key not in page.TOGGLES or want is None:
                    return "usage: memory set " + "|".join(page.TOGGLES) + " on|off"
                was = self.settings.get(key, True) is True
                if not await asyncio.to_thread(save_settings, {key: want}):
                    return f"error: couldn't write {key} to config.toml"
                self.settings[key] = want
                if key == "memory.extract":
                    from .memory import extract
                    if not want:
                        self._extract_cancel()
                    elif not was:               # what was said while it was off is never looked over
                        await asyncio.to_thread(extract.skip_to_end, memory.HISTORY_FILE)
                return f"{key} {'on' if want else 'off'}"
        except (OSError, ValueError) as e:      # page.Refused too
            return f"error: {e}"
        return self.MEMORY_USAGE

    # --- extraction (memory/extract.py) ------------------------------------------------------

    def _extract_later(self) -> None:
        """An exchange was had with memory on: extraction runs once no request came for EXTRACT_IDLE seconds."""
        loop = self.loop
        if loop is None or MAC:
            return
        if self._extract_timer:
            self._extract_timer.cancel()
        self._extract_timer = loop.call_later(EXTRACT_IDLE, self._extract_idle)

    def _extract_idle(self) -> None:
        """EXTRACT_IDLE seconds after the last exchange: extraction runs if nothing else does now (no answer,
        no listen); otherwise it waits as long again."""
        self._extract_timer = None
        if self.busy.locked() or self.listening:
            self._extract_later()
            return
        self._extract_now()

    def _extract_cancel(self) -> None:
        """memory.extract off, or a wipe: no round is started later, and the model call running now ends (its
        round stops; extract.run checks the generation and memory.extract before every call and write)."""
        from .brain import oneoff
        if self._extract_timer:
            self._extract_timer.cancel()
            self._extract_timer = None
        self._extract_again = False
        if self._extracting and not self._extracting.done():
            oneoff.cancel()

    def _extract_pending(self) -> bool:
        return bool(self._extract_timer or self._extract_again
                    or (self._extracting and not self._extracting.done()))

    def _history_size(self) -> int:
        """history.jsonl's size now: what an old conversation said ends here (a fresh one starts)."""
        from .memory import extract
        return extract.history_size(memory.HISTORY_FILE)

    def _extract_now(self, upto: int | None = None) -> None:
        """Run extraction now, in a thread, beside whatever else runs (a request, a fresh conversation). upto:
        read history.jsonl only so far (its size before a fresh conversation began). Memory off or
        memory.extract false: nothing is started (extract.run looks again)."""
        from .memory import extract
        if self._extract_timer:
            self._extract_timer.cancel()
            self._extract_timer = None
        if MAC or self.loop is None or not extract.wanted():
            return
        if self._extracting and not self._extracting.done():
            if self._extract_again:             # two asked for: the further one
                self._extract_upto = None if None in (upto, self._extract_upto) else max(upto, self._extract_upto)
            else:
                self._extract_upto = upto
            self._extract_again = True
            return
        self._extract_upto = upto

        async def go() -> None:
            while True:
                self._extract_again = False
                upto = self._extract_upto
                try:
                    n = await asyncio.to_thread(extract.run, self.brain, None, memory.HISTORY_FILE, upto)
                    if n:
                        log.info("extraction saved or changed %d memories", n)
                except Exception as e:  # noqa: BLE001 - extraction never takes the daemon down
                    log.error("extraction failed: %s", type(e).__name__)
                if not self._extract_again:
                    return
        self._extracting = self.loop.create_task(go())

    def _brain_name(self) -> str:
        return "codex" if self.brain.using_backup else "claude"

    def _fresh(self) -> None:
        """A new conversation: what was asked in the old one can't be answered, and its notes are gone."""
        self._earlier, self._request, self._wipe_pending = (), "", None
        self.session_id = uuid.uuid4().hex[:12]
        self.tools.forget(SESSION)

    async def _forget_quietly(self) -> None:
        async with self.busy:
            self._extract_now(self._history_size())     # what the old conversation said is looked over
            await self._start_over()

    async def _start_over(self, why: str = "fresh conversation", state: tuple[bool, int] | None = None) -> None:
        """A fresh conversation, Claude started again (the lock is held): after a change to what it's told.
        state: the memory state it starts with (memory.state(), read now if not given)."""
        self._fresh()
        self._memory_seen = state or await asyncio.to_thread(memory.state)     # what the new one starts with
        self.tools.set_memory(SESSION, self._memory_seen)
        await self._restart_brain(self.brain.forget)
        log.info(why)
        self._history({"at": time.time(), "source": "forget", "transcript": "", "reply": f"({why})",
                       "tools": [], "brain": self._brain_name()})

    def _memory_stale(self, now: tuple[bool, int]) -> bool:
        """Was the brain started with memory otherwise (on or off, or before a wipe while on)?"""
        seen = self._memory_seen
        return seen is not None and (seen[0] != now[0] or (now[0] and seen[1] != now[1]))

    async def _follow_memory(self) -> bool:
        """Memory turned on or off, or wiped, by another process (`auren memory` with no daemon, an edit and
        no reload): Claude starts again before it answers (the lock is held). The state is read once: the
        request's brain, its core and its memory tools all go by it. True if Claude started again."""
        now = await asyncio.to_thread(memory.state)
        again = self._memory_seen is not None and self._memory_stale(now)
        if again:
            await self._start_over(f"memory {'on' if now[0] else 'off'} or wiped elsewhere, fresh conversation",
                                   state=now)
        self._memory_seen = now
        self.tools.set_memory(SESSION, now)
        return again

    async def set_memory(self, on: bool, turn: Turn | None = None, say: bool = True) -> str:
        """Turn memory on or off ("turn off your memory", auren memory off, a reload), as one step holding
        the lock, so a request waiting for it is answered after the whole switch: config.toml is changed (if
        it says otherwise) and the generation moved on (memory.switch, for every process), and Claude starts
        again, since its prompt and tools change. The files are kept. If config.toml can't be saved,
        nothing changes."""
        if MAC:
            await self._after_switch(memory.UNAVAILABLE, turn, say)
            return memory.UNAVAILABLE
        async with self.busy:
            return await self._set_memory_now(on, turn, say)

    async def _set_memory_now(self, on: bool, turn: Turn | None = None, say: bool = True) -> str:
        """set_memory, the lock held."""
        reply = await self._switch_memory_now(on)
        await self._after_switch(reply, turn, say)
        return reply

    async def _after_switch(self, reply: str, turn: Turn | None, say: bool) -> None:
        if say and not self.listening:
            await self._say(reply, turn)
        elif not self.listening:
            self.idle()

    async def _switch_memory_now(self, on: bool) -> str:
        """set_memory itself, the lock held."""
        self._wipe_pending = None
        now = await asyncio.to_thread(memory.state)
        if now[0] == on and not self._memory_stale(now):
            return f"My memory is already {'on' if on else 'off'}."
        if not self.listening:
            self.set_state("thinking", f"Turning memory {'on' if on else 'off'}…")
        try:
            done = await asyncio.to_thread(self._switch_memory, on)
        except OSError as e:                    # memory.gen can't be written: config.toml wasn't changed
            log.warning("memory switch failed: %s", type(e).__name__)
            return f"error: I couldn't turn my memory {'on' if on else 'off'} ({type(e).__name__})."
        if not done:
            return (f"I couldn't turn my memory {'on' if on else 'off'}: my settings file has a mistake "
                    "in it (auren config edit).")
        self._sync_proactive()
        await self._start_over(f"memory {'on' if on else 'off'}, fresh conversation")
        return ("Okay, memory's on." if on else
                "Okay, memory's off. I won't remember or look up anything until you turn it back on.")

    def _switch_memory(self, on: bool) -> bool:
        """After any memory tool still running (an interrupted answer's, another process's), which then
        finds memory as it is now."""
        if not memory.switch(on):
            return False
        self.settings["memory.enabled"] = self._memory_applied = on
        return True

    async def ask_wipe(self, text: str, source: str, heard_s: float | None = None, turn: Turn | None = None) -> None:
        """"Wipe your memory": asked first at every approval level, Full access too. Only the user's own yes,
        the next thing they say (respond), deletes it; the brain is never asked, nor told of the question."""
        async with self.busy:
            await self._ask_wipe_now(text, source, heard_s, turn)

    async def _ask_wipe_now(self, text: str, source: str, heard_s: float | None, turn: Turn | None) -> None:
        """ask_wipe, the lock held."""
        t0 = time.perf_counter()
        self.tools.new_turn(SESSION, said=text)
        self._wipe_pending = None
        if MAC:
            reply = memory.UNAVAILABLE
        elif not await asyncio.to_thread(self._anything_to_wipe):
            reply = "There's nothing in my memory to wipe."
        else:
            reply = "Wipe everything I remember about you? This can't be undone."
            self._wipe_pending = time.monotonic()
        await self._finish_answer(text, source, heard_s, t0, reply, [], turn)

    def _anything_to_wipe(self) -> bool:
        """Saved memories, or what was said with memory on that extraction hasn't looked over yet (a round
        waiting or running)."""
        from .memory import extract
        if memory.has_anything() or self._extract_pending():
            return True
        on, gen = memory.state()
        return on and extract.unread(gen, memory.HISTORY_FILE)

    async def _wipe(self, yes: bool, said: str, source: str, heard_s: float | None, turn: Turn) -> None:
        """The answer to "wipe everything I remember?" (the lock is held). A yes wipes it, and Claude starts
        again without the old core, before any request waiting for the lock."""
        t0 = time.perf_counter()
        self.tools.new_turn(SESSION, said=said)
        if not yes:
            await self._finish_answer(said, source, heard_s, t0, "Okay, I won't.", [], turn)
            return
        self.set_state("working", "Wiping my memory", transcript=said)
        self._extract_cancel()                  # what wasn't looked over yet never is (a new generation)
        await asyncio.to_thread(memory.wipe)
        log.info("memory wiped")
        # Always, memory on or off: whatever this brain was started with (memory switched off by hand since,
        # say), the next request finds one that never saw what was wiped.
        await self._start_over("memory wiped, fresh conversation")
        await self._finish_answer(said, source, heard_s, t0, "Done. My memory of you is wiped.", [], turn)

    async def release(self) -> str:
        session, self.listening = self.listening, None
        if session is None:
            return "not listening"
        turn = self._hearing or Turn("desk")
        self.level.set(0)
        if session.held_seconds < MIN_HOLD:
            await session.cancel()
            if self.tools.blindfold:
                return self._blind_default("key tap", turn)
            self._close(turn)
            self.set_state("idle", "key tap ignored")
            return "too short"
        t = time.perf_counter()
        self._finishing = {**self._finishing, session: turn}     # another press may finish alongside it
        try:
            text = await session.finish()
        finally:
            stopped = session not in self._finishing
            self._finishing = {s: t for s, t in self._finishing.items() if s is not session}
        if stopped:                          # Stop came while the transcript was coming: nothing is sent
            self._close(turn)
            return "cancelled"
        heard_in = time.perf_counter() - t
        if not text and self.tools.blindfold:
            return self._blind_default(f"mic: {session.error}" if session.error else "heard nothing", turn)
        if session.error and not text:
            self._notify("Auren couldn't hear you", session.error, "error")
            self._close(turn)
            self.set_state("error", session.error)
            return "error"
        if not text:
            self._show("Didn't catch that", "unheard")
            self._close(turn)
            self.set_state("idle", "heard nothing")
            return "heard nothing"
        log.info("heard (%.2fs after release): %s", heard_in, text)
        source = "phone-voice" if turn.origin == "phone" else "voice"
        asyncio.create_task(self.respond(text, source=source, heard_s=heard_in, turn=turn))
        return "heard: " + text

    async def cancel(self) -> None:
        running = self.listening is not None or bool(self._finishing) or self.state in ("listening", "thinking", "working")
        if self.listening or self._finishing:
            # The turn is the one heard now: a newer press while this awaits isn't this Stop's to close.
            session, hearing = self.listening, self._hearing
            self.listening, self._finishing = None, {}
            if session:
                await session.cancel()
            if hearing:
                self._close(hearing)            # an answer in progress closes its own turn when it ends
        self.level.set(0)
        self._brief_token = None                     # a "what's up" being written isn't said
        if self.state in ("thinking", "working"):     # an answer in progress: stop the brain and its tools
            self.tools.cancel(SESSION)
            if self._proactive:
                self._proactive.stop_requested()       # "what's up" being written
            await asyncio.to_thread(self.brain.interrupt)
            self._show("Stopped", "stopped")
        self._wipe_pending = None
        self._end_say("stopped")
        if not (running and self._blind_end(False, "cancelled")):
            self.set_state("idle", "cancelled")

    # --- answering ------------------------------------------------------------------------

    async def forget(self, say: bool = True, turn: Turn | None = None) -> None:
        async with self.busy:
            await self._forget_now(say, turn)

    async def _forget_now(self, say: bool = True, turn: Turn | None = None) -> None:
        """forget, the lock held."""
        # Fresh (the panel, the phone) while someone is talking: the brain restarts under the listen, which
        # keeps its state, or the phone would take "thinking" for the end of its listen and stop recording.
        if not self.listening:
            self.set_state("thinking", "Starting fresh…")
        self._fresh()
        self._extract_now(self._history_size())     # what the old conversation said is looked over first
        await self._restart_brain(self.brain.forget)
        log.info("fresh conversation")
        self._history({"at": time.time(), "source": "forget", "transcript": "", "reply": "(fresh conversation)",
                       "tools": [], "brain": self._brain_name()})
        if self.listening:
            return
        if say:
            await self._say("Okay, fresh start. I've forgotten our conversation.", turn)
        else:
            self.idle()

    async def respond(self, text: str, source: str, heard_s: float | None = None, turn: Turn | None = None,
                      routine: str = "") -> None:
        """Answer a request. Its turn (admitted by the caller) stays open until the answer ends."""
        turn = turn or Turn("desk")
        try:
            if self.tools.blindfold:
                if routine:
                    if self.phone:
                        self.phone.closed(turn)
                    return
                await self._respond_blind(text, source, heard_s, turn)
                return
            own = source != "phone-share"
            async with self.busy:                          # one request at a time; later ones wait
                # Read with what was left for between answers applied (a memory switch among it).
                if own and FORGET.match(text) and not (memory.enabled() and CLEAR_MEMORY.search(text)):
                    await self._forget_now(turn=turn)
                    return
                if own and (m := MEMORY_TOGGLE.match(text)):
                    on = (m["a"] or m["b"] or m["c"]).lower() == "on"
                    if MAC:
                        await self._after_switch(memory.UNAVAILABLE, turn, True)
                    else:
                        await self._set_memory_now(on, turn)
                    return
                if own and MEMORY_WIPE.match(text):
                    await self._ask_wipe_now(text, source, heard_s, turn)
                    return
                if own and self._proactive and proactive.briefing_on(self.settings) and BRIEF.match(text):
                    await self._brief_now(text, source, heard_s, turn)
                    return
                # A plain yes or no to what it just asked is read here, not by the brain: the user's own words
                # are the proof, and nothing waits for a model to turn them into a tool call. Something shared
                # from the phone isn't their words: it never answers a question, whatever it says.
                # "Wipe your memory?" is answered by the next message only: anything else drops it.
                asked, self._wipe_pending = self._wipe_pending, None
                fresh = asked is not None and time.monotonic() - asked <= TOKEN_TTL
                if own and fresh and (answer := parse_answer(text)):
                    await self._wipe(answer == "yes", text, source, heard_s, turn)
                elif own and self.tools.answerable(SESSION) and (answer := parse_answer(text)):
                    await self._answer(answer == "yes", source, text, heard_s, turn=turn)
                else:
                    await self._think(text, source, heard_s, turn=turn)
        finally:
            self._close(turn)

    def _blind_default(self, why: str, turn: Turn) -> str:
        """Blindfold: the talk key without words (a double tap, silence, or a mic that failed) means the default
        job, answering the question on screen; the screen is all it needs."""
        log.info("blindfold: no words (%s), answering what's on screen", why)
        asyncio.create_task(self.respond(prompt.BLINDFOLD_DEFAULT, source="voice", turn=turn))
        return "heard: " + prompt.BLINDFOLD_DEFAULT

    async def _respond_blind(self, text: str, source: str, heard_s: float | None, turn: Turn) -> None:
        """Blindfold mode: no questions to answer (it asks none), nothing said; the bar shows how it went."""
        self._blind_start()
        if FORGET.match(text):
            await self.forget(say=False, turn=turn)
            self._blind_end(True)
            return
        async with self.busy:
            await self._think(text, source, heard_s, turn=turn)

    def _close(self, turn: Turn) -> None:
        if turn.open:
            turn.open = False
            self._live()
            if self.phone:
                self.phone.state_changed()        # the phone sees the turn is over (the state may not change)
                if turn.origin == "phone":
                    self.phone.closed(turn)       # a turn that ended without a reply says so (no endless wait)

    async def answer(self, yes: bool, source: str, tokens: set[str] | None = None, turn: Turn | None = None,
                     signed: bool = False) -> None:
        """A yes or no that didn't come as words (the bubble's buttons, auren-ctl yes|no, the phone), to these questions."""
        turn = turn or Turn("desk")
        try:
            async with self.busy:
                self._wipe_pending = None
                await self._answer(yes, source, tokens=tokens, turn=turn, signed=signed)
        finally:
            self._close(turn)

    async def _answer(self, yes: bool, source: str, text: str = "", heard_s: float | None = None,
                      tokens: set[str] | None = None, turn: Turn | None = None, signed: bool = False) -> None:
        waiting = [(t, p) for t, p in self.tools.confirmations.batch(SESSION) if tokens is None or t in tokens]
        batch = [p for _, p in waiting]
        if not batch:
            return
        said = text or ("yes" if yes else "no")
        t0 = time.perf_counter()
        if self._needs_fingerprint(yes, signed, turn, [t for t, _ in waiting]):    # still waiting for it
            await self._finish_answer(said, source, heard_s, t0, "Approve that one with your fingerprint, from the "
                                      "notification on your phone.", [], turn)
            return
        # The user's answer is a message, which is what lets the tokens run; it goes on with the task, so what an
        # earlier yes covered (level "task") stays covered. The judge reads it too: a "no" takes back what was asked.
        self.tools.new_turn(SESSION, same_task=True, said=said)
        asked = [p.question for p in batch]
        if not yes:
            self.tools.answer(SESSION, False, tokens)
            self._earlier += (f"You asked {'; '.join(repr(q) for q in asked)} and the user said no, so none of it was done.",)
            await self._finish_answer(said, source, heard_s, t0, "Okay, I won't.", [], turn)
            return
        self.set_state("working", "Doing it", transcript=said)
        self._show("Doing it", "auren", always=True)
        outcomes = await asyncio.to_thread(self.tools.answer, SESSION, True, tokens)
        if self.tools.cancelled(SESSION):             # stopped meanwhile: what was running finished, nothing more
            self._earlier += ("The user said yes and then stopped you; some of it may have run.",)
            self._history({"at": time.time(), "source": source, "transcript": said, "reply": "(cancelled)",
                           "tools": ["confirm_action"], "heard_s": heard_s, "brain": "none", **self._phone_tag(turn)})
            return
        if outcomes and all(o.ok and o.say for o in outcomes) and self._request and not COMPOUND.search(self._request):
            self._earlier += (f"You asked {'; '.join(repr(q) for q in asked)}, the user said yes and it was done.",)
            await self._finish_answer(said, source, heard_s, t0, " ".join(o.say for o in outcomes), ["confirm_action"],
                                      turn)
            return
        # Anything else: the brain sees what happened, so it can go on with the task or say how it went.
        await self._think(said, source, heard_s, brain_text=_followup(outcomes, len(batch)), same_task=True,
                          already=["confirm_action"], turn=turn)

    async def _finish_answer(self, said: str, source: str, heard_s: float | None, t0: float, reply: str,
                             tools: list[str], turn: Turn | None = None) -> None:
        log.info("answered %r without the brain (%.2fs): %s", said, time.perf_counter() - t0, reply)
        self.tools.replied(SESSION, reply)
        self._history({"at": time.time(), "source": source, "transcript": said, "reply": reply, "tools": tools,
                       "heard_s": heard_s, "think_s": round(time.perf_counter() - t0, 2), "brain": "none",
                       **self._phone_tag(turn)})
        await self._say(reply, turn)

    async def _think(self, text: str, source: str, heard_s: float | None = None, brain_text: str | None = None,
                     same_task: bool = False, already: list[str] | None = None, turn: Turn | None = None) -> None:
        """Ask the brain (the lock is held). text: what the user said; brain_text: what the brain gets, if not that."""
        t0 = time.perf_counter()
        blind = self.tools.blindfold          # as it was when the request came in
        # Counted here, before "thinking" shows: a cancel from now on sticks (the worker can't undo it), the
        # wait for the memory files below included. The judge reads what the user said once: an answer's
        # follow-up (brain_text) was counted by _answer.
        said = "" if brain_text is not None else text
        self.tools.new_turn(SESSION, same_task=same_task, said=said)  # once per user message, whichever brain answers
        self.set_state("thinking", text, transcript=text)
        self._show("Thinking…", "thinking")
        if await self._follow_memory():          # the memory state this request goes by, taken once
            self.tools.heard(SESSION, said)      # a fresh conversation began in it: what was said still counts
        if self.tools.cancelled(SESSION):        # stopped during that wait: the brain isn't asked at all
            log.info("cancelled before the brain was asked")
            self._history({"at": time.time(), "source": source, "transcript": text, "reply": "(cancelled)",
                           "tools": list(already or []), "heard_s": heard_s,
                           "think_s": round(time.perf_counter() - t0, 2), "brain": "none",
                           **({"blindfold": True} if blind else {}), **self._phone_tag(turn)})
            if not self.listening and not (blind and self._blind_end(False, "cancelled")):
                self.idle("cancelled")
            return
        earlier, self._earlier = self._earlier, ()
        to_brain = (brain_text or text) if not earlier else f"({' '.join(earlier)})\n{brain_text or text}"
        if turn and turn.origin == "phone":
            to_brain = f"{PHONE_NOTE}\n{to_brain}"
        tools = list(already or [])
        reply = ""
        if getattr(self.brain, "starts_fresh", False):     # Claude's conversation is full: a fresh one begins with this
            self._extract_now(self._history_size())

        def progress(state: str, detail: str, **extra) -> None:
            # Checked on the loop, where cancel() runs: once stopped, events still in the stream
            # mustn't bring back "working" over idle, or over a new listen.
            if not self.tools.cancelled(SESSION):
                self.set_state(state, detail, **extra)

        # The phone that asked sees each step as it happens (turn.activity): a step starts with its tool and
        # is done when the next one starts, the brain switches, or the answer ends.
        on_phone = turn if turn and turn.origin == "phone" else None
        steps = itertools.count(1)
        step: list[tuple[str, str, str]] = []           # the phone's step in progress: (id, label, tool)

        def activity(step_id: str, phase: str, label: str, tool: str = "") -> None:
            self.loop.call_soon_threadsafe(self._activity, on_phone, step_id, phase, label, tool)

        def step_done() -> None:
            if step:
                sid, label, tool = step.pop()
                activity(sid, "done", label, tool)

        def run() -> str:
            said = ""
            guard = None
            if on_phone and not MAC:
                from . import memory
                from .memory.store import reading
                store = memory.open_store()
                if (store.root / "secrets.md").is_file():
                    with reading(store.root):
                        guard = store.guard()
            try:
                for ev in self.brain.ask(to_brain):
                    if ev[0] == "tool":
                        tools.append(ev[1])
                        args = ev[2] if len(ev) > 2 else {}
                        doing, mouse = describe(ev[1], args)
                        self.loop.call_soon_threadsafe(lambda d=doing, t=ev[1], m=mouse: progress(
                            "working", d, tool=t, mouse=m, transcript=text))
                        if (kind := notice_kind(ev[1])) and not self.tools.cancelled(SESSION):
                            self._show(doing, kind, always=True)      # actions show on the OSD with the bubble up too
                        if on_phone:
                            step_done()
                            step.append((f"s{next(steps)}", _step_label(ev[1], doing, args=args, guard=guard), ev[1]))
                            activity(step[0][0], "start", *step[0][1:])
                    elif ev[0] == "switch":
                        self.loop.call_soon_threadsafe(lambda d=ev[1]: progress("thinking", d))
                        if on_phone:
                            step_done()
                            activity(f"s{next(steps)}", "switch", str(ev[1]))
                    elif ev[0] == "say":
                        said = ev[1]
            finally:
                if on_phone:
                    step_done()
            return said

        try:
            reply = await self._run_brain(run, BLINDFOLD_TIMEOUT if blind else None)
        except (Interrupted, TimeoutError) as e:
            timed_out = isinstance(e, TimeoutError)
            self._earlier = earlier + self._earlier        # the brain never got them
            log.info("%s while %s", "timed out" if timed_out else "cancelled", "working" if tools else "thinking")
            self._history({"at": time.time(), "source": source, "transcript": text,
                           "reply": "(timed out)" if timed_out else "(cancelled)",
                           "tools": tools, "heard_s": heard_s, "think_s": round(time.perf_counter() - t0, 2),
                           "brain": "codex" if self.brain.using_backup else "claude",
                           **({"blindfold": True} if blind else {}), **self._phone_tag(turn)})
            if not self.listening:            # the talk key may already have started the next listen
                if not (blind and self._blind_end(False, f"timed out after {BLINDFOLD_TIMEOUT}s" if timed_out else "cancelled")):
                    self.idle("cancelled")
            return
        except BrainError as e:
            self._earlier = earlier + self._earlier
            reply = ("failed: brain error: " if blind else "Sorry, my brain hit an error: ") + str(e)[:120]
            log.error("brain error: %s", e)
        except Exception as e:            # noqa: BLE001 - Blindfold shows red rather than being stuck on "thinking"
            if not blind:
                raise
            reply = f"failed: {type(e).__name__}: {str(e)[:100]}"
            log.exception("blindfold request failed")
        think_s = time.perf_counter() - t0
        if brain_text is None:                    # what the user asked, if this reply asked them something
            self._request = text if self.tools.batch(SESSION) else ""
        log.info("reply (%.2fs, tools %s): %s", think_s, tools, reply)
        self.tools.replied(SESSION, reply)
        self._history({"at": time.time(), "source": source, "transcript": text, "reply": reply, "tools": tools,
                       "heard_s": heard_s, "think_s": round(think_s, 2),
                       "brain": "codex" if self.brain.using_backup else "claude",
                       **({"blindfold": True} if blind else {}), **self._phone_tag(turn)})
        if blind:
            self._blind_end(*blindfold_result(reply))
        elif reply:
            await self._say(reply, turn)
        else:
            if turn and turn.origin == "phone" and self.phone:
                self.phone.reply(turn, "")
            self.idle()

    def _activity(self, turn: Turn, step_id: str, phase: str, label: str, tool: str) -> None:
        """One step of a phone turn's work, to that phone (on the loop; nothing once it was stopped)."""
        if self.phone and turn.open and not self.tools.cancelled(SESSION):
            self.phone.activity(turn, step_id, phase, label, tool)

    async def _say(self, text: str, turn: Turn | None) -> None:
        """The reply to a turn: a phone's is shown on the phone as text (it may read it out itself), not spoken here."""
        if turn and turn.origin == "phone":
            if self.phone:
                self.phone.reply(turn, text)
            self.idle()
            return
        await self.say(text)

    async def _run_brain(self, run, limit: float | None) -> str:
        """run() in a thread. Past `limit` seconds, the brain and its tools are stopped, and TimeoutError is
        raised once the thread has finished (it can't be killed, and a tool may be mid-action)."""
        work = asyncio.ensure_future(asyncio.to_thread(run))
        if limit is None:
            return await work
        try:
            return await asyncio.wait_for(asyncio.shield(work), limit)
        except TimeoutError:
            self.tools.cancel(SESSION)
            await asyncio.to_thread(self.brain.interrupt)
            with contextlib.suppress(Exception):
                await work
            raise

    # --- Blindfold mode (docs/blindfold.md) ---------------------------------------------------------

    def _blindfold(self, on: bool) -> None:
        """Turn Blindfold on or off, from the next request: the approval level is "never" while it's on (the
        user's own stays saved), nothing shows on screen or is said, and the bar's result starts blank."""
        if on and (screen := getattr(self.phone, "screen", None)):
            screen.stop_all("Blindfold is on")          # its notification shows before Blindfold mutes them
        self.tools.set_blindfold(on)
        notice.muted = on
        if on and self.voice:
            self.voice.stop()
        self._blind_result, self._blind_reason = None, ""

    def _blind_start(self) -> None:
        """A request starts: the bar's last green or red goes (it's dim while this one runs)."""
        if self.tools.blindfold:
            self._blind_result, self._blind_reason = None, ""

    def _blind_end(self, ok: bool, reason: str = "") -> bool:
        """In Blindfold mode, end the request as ok or failed (the bar turns green or red; the reason is the
        hover text). False, doing nothing, when Blindfold is off."""
        if not self.tools.blindfold:
            return False
        reason = " ".join(reason.split())[:120]
        self._blind_result, self._blind_reason = ("ok" if ok else "failed"), reason
        log.info("blindfold %s%s", self._blind_result, f": {reason}" if reason else "")
        self.idle(reason)
        return True

    async def _say_locked(self, text: str) -> None:
        """`auren-ctl say` and a voice's sample: said holding the lock, like a reply, so they never talk over
        (or take the place of) something being said."""
        async with self.busy:
            await self.say(text)

    async def say(self, text: str, started=None, watch=None, token: _Cut | None = None, **extra) -> str:
        """Speak it (or show it, with the voice off). The caller holds the lock. extra: more for the state
        file while it is said (`proactive`, for something Auren says unprompted). started: called once, on the
        loop, when it starts to be heard (the first sentence's audio, or the bubble showing). watch: blocking,
        asked about every WATCH_EVERY seconds while it is said; True ends it ("quiet"). token: this
        utterance's stop flag, when the caller made it already (it may be cut before a word is said: then
        nothing is); otherwise one is made here. `_played` says afterwards whether any of it was heard.

        Returns how it ended: "finished"; "stopped" (Stop), "preempted" (the talk key) or "quiet" (watch);
        "failed" (the voice broke before or while playing). Cancelling this stops the voice, waits for it
        (so nothing goes on playing after the lock is let go) and goes back to idle."""
        if self.tools.blindfold:                # nothing is said or shown (the history has it); something
            self._played = False                # unprompted counts as kept quiet, and waits
            self.idle(self.detail if self.state == "idle" else "")
            return "quiet"
        own = token is None
        token = token or _Cut()
        if own:
            self._say_token = token
        self._played = False
        loop = asyncio.get_running_loop()
        heard = _once(started) if started else None

        def from_voice() -> None:                   # the voice's thread: the first sentence is being heard
            with contextlib.suppress(RuntimeError):     # the loop is closing
                loop.call_soon_threadsafe(heard)
        self._say_extra = extra
        self._on_audio = from_voice if heard else None
        watcher = asyncio.create_task(self._watch_say(watch, token)) if watch else None
        try:
            if token.is_set():                      # cut before it began: nothing of it is said
                return token.why or "stopped"
            if not self.voice_on:
                return await self._show_reply(text, extra, token, heard)
            self._reply = text
            self.set_state("speaking", "", reply=text, **extra)
            work = asyncio.ensure_future(asyncio.to_thread(self.voice.speak, text, token))
            try:
                finished = await asyncio.shield(work)
            except asyncio.CancelledError:
                token.cut("stopped")
                self.voice.stop()
                with contextlib.suppress(BaseException):
                    await work
                if self.state == "speaking":
                    self.idle("interrupted")
                raise
            self._played = bool(getattr(self.voice, "played", finished))
            if heard and self._played:
                heard()                             # if the caption hasn't come yet
            end = token.why or ("finished" if finished else "failed")
            if self.state == "speaking":
                self.idle("" if end == "finished" else "interrupted")
            return end
        finally:
            self._on_audio = None
            if own and self._say_token is token:
                self._say_token = None
            if watcher:
                watcher.cancel()

    async def _show_reply(self, text: str, extra: dict, token: _Cut, heard=None) -> str:
        """With the voice off: the reply in the mascot's bubble, for as long as it takes to read. Something
        said unprompted (`proactive` in extra) ends at once on Stop and the talk key (`_end_say`), letting the
        lock go; a reply's bubble stays its time, as it always has."""
        early = bool(extra.get("proactive"))
        bubble = asyncio.Event()
        if early:
            self._bubble = bubble
        self._notify("Auren", text)
        self.set_state("speaking", text, reply=text, silent=True, **extra)
        self._played = True
        if heard:
            heard()
        read = min(8.0, 1.5 + len(text) / 18)      # time to read it in the mascot's bubble
        if early:
            try:
                await asyncio.wait_for(bubble.wait(), timeout=read)
            except TimeoutError:
                pass
            finally:
                if self._bubble is bubble:
                    self._bubble = None
        else:
            await asyncio.sleep(read)
        if self.state == "speaking":
            self.idle()
        return (token.why or "finished") if early else "finished"

    def _end_say(self, why: str) -> None:
        """Stop what is being said, or is about to be (Stop: "stopped", the talk key: "preempted", a quiet
        rule: "quiet"): its own token is cut, so a voice that hasn't started yet doesn't start."""
        token = self._say_token
        if token is not None:
            token.cut(why)
        if self.voice:
            self.voice.stop()
        if self._bubble is not None:
            self._bubble.set()

    async def _watch_say(self, watch, token: _Cut) -> None:
        """While it is said: if `watch()` says so (the screen locked, the mic taken), stop it."""
        while not token.is_set():
            if await asyncio.to_thread(watch):
                if not token.is_set():
                    token.cut("quiet")
                    if self.voice:
                        self.voice.stop()
                    if self._bubble is not None:
                        self._bubble.set()
                return
            await asyncio.sleep(WATCH_EVERY)

    def _caption(self, sentence: str) -> None:
        """The voice started a new sentence: show it in the mascot's bubble."""
        heard = self._on_audio
        if heard:
            heard()
        self._from_thread("speaking", sentence, reply=getattr(self, "_reply", ""), **getattr(self, "_say_extra", {}))

    def idle(self, detail: str = "") -> None:
        """Back to idle; if the brain asked yes/no questions that are still open, say so for the mascot: all of
        them in `question`, since one answer covers them."""
        waiting = self.tools.batch(SESSION)
        if waiting:
            question = waiting[0].question if len(waiting) == 1 else (
                f"{len(waiting)} things, one answer:\n" + "\n".join("• " + p.question for p in waiting))
            self.set_state("idle", detail, awaiting=True, question=question,
                           until=min(p.at for p in waiting) + TOKEN_TTL,
                           ask=ask_id(self.tools.confirmations.batch(SESSION)))
        else:
            self.set_state("idle", detail)

    def _phone_tag(self, turn: Turn | None) -> dict:
        """What a phone turn's history line carries, so `history.get` gives each phone its own exchanges."""
        if turn and turn.origin == "phone":
            return {"device": turn.device, "turnId": turn.id, "sessionId": self.session_id}
        return {}

    def _history(self, record: dict) -> None:
        """One line in history.jsonl. An exchange had with memory on and memory.extract true carries its
        generation (`memory`), which extraction goes by (otherwise the line is as it was, and is never looked
        over). A file whose last line was cut short gets a newline first, so this one is a line of its own."""
        seen = self._memory_seen
        if seen and seen[0] and self.settings.get("memory.extract", True) is True \
                and record.get("source") != "forget" and record.get("transcript") \
                and not str(record.get("reply", "")).startswith("(cancelled"):
            record = {**record, "memory": seen[1]}
            self._extract_later()
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with (STATE_DIR / "history.jsonl").open("a+b") as f:
            line = (json.dumps(record, ensure_ascii=False) + "\n").encode()
            if f.seek(0, os.SEEK_END):
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":
                    line = b"\n" + line
            f.write(line)

    def _listen_for_keys(self) -> None:
        """macOS: the talk keys come from an event tap here (on Omarchy they are Hyprland bindings). A press
        goes through the socket, like auren-ctl's."""
        from .ctl import send
        from .mac import hotkey
        with self._keys_lock:              # the reload (loop thread) and _keys_once_allowed (a worker) both call this
            if getattr(self, "_hotkeys", None):
                self._hotkeys.stop()
            self._hotkeys = hotkey.start({"talk": self.settings["keys.talk"],
                                          "talk-fresh": self.settings["keys.talk_fresh"]},
                                         lambda command: send(command, timeout=10),
                                         on_lost=lambda keys: self.loop.call_soon_threadsafe(self._keys_lost, keys))

    def _keys_lost(self, keys) -> None:
        """macOS, on the loop thread: the tap `keys` had to stay off (Accessibility taken away by tccutil reset
        or in System Settings, or macOS kept stopping it)."""
        asyncio.create_task(self._drop_keys(keys))

    async def _drop_keys(self, keys) -> None:
        """Drop the tap `keys`, if it's still the current one (a reload may have put a new one in its place),
        and wait for Accessibility again as at a start without it. A tap left in place would make every key
        press wait on it. The lock can be held for seconds (a tap starting): never on the loop thread."""
        def drop() -> bool:
            with self._keys_lock:
                if keys is None or getattr(self, "_hotkeys", None) is not keys:
                    return False
                keys.stop()
                self._hotkeys = None
                return True
        if not await asyncio.get_running_loop().run_in_executor(None, drop):
            return
        log.warning("Accessibility is off: the talk keys stop until it's allowed again")
        task = getattr(self, "_keys_task", None)
        if not task or task.done():
            self._keys_task = asyncio.create_task(self._keys_once_allowed())

    async def _keys_watchdog(self, every: float = 5.0) -> None:
        """macOS: notice Accessibility taken away while the talk keys are on, before the tap slows the
        keyboard down. This process's answer can be stale, so a no is checked with a new process first."""
        from .mac import permissions
        loop = asyncio.get_running_loop()
        while True:
            await asyncio.sleep(every)
            keys = getattr(self, "_hotkeys", None)
            if not keys or await loop.run_in_executor(None, permissions.accessibility):
                continue
            fresh = await loop.run_in_executor(None, permissions.fresh)
            if fresh.get("accessibility") is False:
                await self._drop_keys(keys)

    async def _keys_once_allowed(self, every: float = 2.0) -> None:
        """macOS: the talk keys couldn't start (Accessibility not allowed yet). Wait for the user to allow it,
        then start them, so the setup window's Allow is enough and no restart is needed. The setup window's
        check wakes it as soon as it sees Accessibility allowed (_keys_wake)."""
        from .mac import permissions
        loop = asyncio.get_running_loop()
        self._keys_wake = asyncio.Event()
        self._keys_failed = False
        failed = rounds = 0
        while not getattr(self, "_hotkeys", None):
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._keys_wake.wait(), every)
            self._keys_wake.clear()
            if getattr(self, "_hotkeys", None):          # a reload started them meanwhile
                return
            if not await loop.run_in_executor(None, permissions.accessibility):
                # This process can keep saying no after Accessibility was allowed again (after a reset): ask a
                # new one now and then (every 10 s for ten minutes, then every minute), and restart for it.
                # Through the setup window's check, which also forgets a restart made for an earlier grant.
                rounds += 1
                if rounds % (5 if rounds <= 300 else 30) == 0:
                    grants = self._grants()
                    grants.forget_fresh()
                    now = await loop.run_in_executor(None, grants.check)
                    if "accessibility" in now.get("waiting", []) and not getattr(self, "_hotkeys", None):
                        self._plan_restart(now["waiting"])
            else:
                await loop.run_in_executor(None, self._listen_for_keys)
                if self._hotkeys:
                    log.info("Accessibility was allowed: the talk keys are on")
                    return
                failed += 1                   # allowed, yet the tap fails (or a key isn't a shortcut)
                if failed >= 3:
                    log.error("the talk keys still can't start: a restart may turn them on (auren doctor)")
                    self._keys_failed = True
                    return
                every = max(every, 10.0)

    # --- macOS: noticing permissions given while Auren runs -----------------------------------------

    def _grants(self):
        from .mac import permissions
        if getattr(self, "_grants_now", None) is None:
            self._grants_now = permissions.Grants()
        return self._grants_now

    async def _permissions(self, what: str) -> str:
        """`permissions [status|<name>]`: ask for them (all, or one), or only say how they are. The answer has
        what a new process already has ("waiting": a restart turns it on), what Auren restarts for once it's
        idle ("restarting"), and what a restart was tried for already but didn't turn on ("restart")."""
        from .mac import permissions
        loop = asyncio.get_running_loop()
        grants = self._grants()
        if what != "status":
            ask = (lambda: permissions.request_one(what)) if what in permissions.PANES else permissions.request
            await loop.run_in_executor(None, ask)
            grants.forget_fresh()
            if what in ("", *permissions.LATER):
                self._watch_grants()
        now = await loop.run_in_executor(None, grants.check)
        keys = bool(getattr(self, "_hotkeys", None))
        if keys:
            grants.done("keys")
        waiter = getattr(self, "_keys_task", None)
        if not keys and now.get("accessibility") and getattr(self, "_keys_wake", None):
            self._keys_wake.set()              # allowed just now: start the keys at once, not on the next round
        restarting, stuck = self._plan_restart(now.get("waiting", []))
        return json.dumps({**now, "program": permissions.program(), "talk_keys": keys,
                           "keys_waiting": bool(waiter and not waiter.done()),
                           "restarting": restarting, "restart": stuck})

    def _plan_restart(self, waiting: list[str]) -> tuple[list[str], list[str]]:
        """(what Auren restarts for once it's idle, what a restart can't turn on: the user's Restart button).
        One restart per grant: one that didn't help isn't tried again."""
        from .mac import hotkey, service
        grants = self._grants()
        names = list(waiting)
        if getattr(self, "_keys_failed", False) and not getattr(self, "_hotkeys", None) and hotkey.valid(
                {"talk": self.settings["keys.talk"], "talk-fresh": self.settings["keys.talk_fresh"]}):
            names.append("keys")
        tried = grants.tried()
        due = [n for n in names if n not in tried]
        if due and service.managed("daemon"):
            self._restart_for = sorted({*getattr(self, "_restart_for", ()), *due})
            if not getattr(self, "_restart_task", None):
                self._restart_task = asyncio.create_task(self._restart_when_idle())
            due = []
        return sorted(getattr(self, "_restart_for", ())), [n for n in names if n in tried] + due

    def _quiet(self) -> bool:
        """Nothing is going on that a restart would cut off: no turn, listen, answer or open question. A failed
        listen stays at "error" until the next turn: that's quiet too, or a restart could wait forever."""
        return (self.state in ("idle", "error") and not self.listening and not self._live() and not self.busy.locked()
                and not self.tools.batch(SESSION))

    async def _restart_when_idle(self, every: float = 1.0, settle: int = 3) -> None:
        """Restart (launchd starts the daemon again, as the launch agent says for a failed exit) once Auren
        has been idle for `settle` checks in a row, so a permission given meanwhile is turned on."""
        quiet = 0
        while quiet < settle:
            await asyncio.sleep(every)
            quiet = quiet + 1 if self._quiet() else 0
        names = list(self._restart_for)
        self._grants().mark(names)
        log.info("restarting to turn on %s", ", ".join(names))
        self.exit_code = RESTART_EXIT
        self.loop.stop()

    def _watch_grants(self, every: float = 3.0, for_s: float = 600) -> None:
        """After an Allow: check for a while even with the setup window closed, so a grant made in System
        Settings is noticed by itself. (The talk keys' waiter does that for Accessibility for as long as
        the keys are off: macOS shows its own prompt when Auren starts without it.)"""
        old = getattr(self, "_grant_watch", None)
        if old and not old.done():
            return

        async def watch():
            loop = asyncio.get_running_loop()
            end = time.monotonic() + for_s
            from .mac import permissions
            while time.monotonic() < end:
                await asyncio.sleep(every)
                now = await loop.run_in_executor(None, self._grants().check)
                self._plan_restart(now.get("waiting", []))
                if all(permissions.allowed(n, now.get(n)) for n in permissions.LATER) or getattr(
                        self, "_restart_task", None):
                    return
        self._grant_watch = asyncio.create_task(watch())

    # --- speaking first (proactive/) -----------------------------------------------------------------

    def _sync_proactive(self) -> asyncio.Task | None:
        """Start or stop the proactive loop to match the settings (sync_proactive, as a task). None when
        there is nothing to do: with memory off and no loop, no task is made at all."""
        task = self._proactive_task
        running = task is not None and not task.done()
        wanted = self._serving and proactive.wanted(self.settings)
        if not (self._sync_lock and self._sync_lock.locked()) and (
                (wanted and running) or (not wanted and self._proactive is None and task is None)):
            return None
        self._sync_task = asyncio.create_task(self.sync_proactive())
        return self._sync_task

    async def sync_proactive(self) -> None:
        """Run the proactive loop exactly while it is wanted: memory on, briefing or interrupts on, Linux.
        With memory off nothing of it is made: no task, no file. Stopping it stops what it is saying and
        waits for all of its work, threads included, before a new one can start."""
        self._sync_lock = self._sync_lock or asyncio.Lock()
        async with self._sync_lock:
            engine, task = self._proactive, self._proactive_task
            running = task is not None and not task.done()
            if self._serving and proactive.wanted(self.settings):
                if running:
                    return
                if engine is not None:                      # its loop ended: let it finish first
                    await engine.close(task)
                self._proactive = self._new_proactive()
                self._proactive_task = asyncio.create_task(self._proactive.run())
            elif engine is not None or task is not None:
                self._proactive_task = self._proactive = None
                if self._proactive_paused:
                    self.proactive_paused(None)
                if engine is not None:
                    await engine.close(task)
                elif running:
                    task.cancel()
                log.info("proactive: stopped")

    def proactive_paused(self, why: str | None) -> None:
        """The loop says a quiet probe has failed all along for half an hour (or works again): show it."""
        self._proactive_paused = why
        self._refresh_state()

    def _new_proactive(self):
        from .proactive.engine import Proactive
        return Proactive(self)

    def proactive_clear(self) -> bool:
        """Nothing is going on that speaking up would cut into: no listen (the talk key held), no turn, no
        answer, no transcript on its way, no question waiting (a yes/no, the wipe question)."""
        return not self.busy.locked() and self.proactive_clear_locked()

    async def speak_proactive(self, text: str, kinds: list[str], brain: str = "none", ok=None, started=None,
                              watch=None, unheard=None) -> str:
        """Say something unprompted, holding the lock like a reply, and keep it in the history like one
        (source "proactive") once it is heard. ok: asked holding the lock, before anything is kept or said
        (memory still on, not wiped, the setting still on). started: awaited holding the lock, before any
        audio: it marks what is said as delivered, durably, and returns False if it couldn't (then nothing is
        said). unheard: awaited, still holding the lock, when the talk key or a quiet rule cut it off, or it
        failed before any audio played: it undoes the mark. A daemon that dies between the two has had it
        heard. watch: see say().

        Returns "refused" (the way isn't clear any more, or ok or started said no: nothing was said or kept),
        "heard" (it was said, through or until Stop dismissed it, or Stop came before a word of it) or
        "requeue" (the talk key, a quiet rule or a failure cut it off: it is to be said again later)."""
        if not self.proactive_clear() or not memory.enabled():
            return "refused"
        async with self.busy:
            if not self.proactive_clear_locked() or not memory.enabled() or (ok is not None and not ok()):
                return "refused"
            token = self._say_token = _Cut()        # Stop and the talk key reach it from here on
            try:
                if started is not None and not await started():
                    return "refused"

                def heard() -> None:
                    log.info("proactive (%s): %s", ", ".join(kinds), text)
                    self._history({"at": time.time(), "source": "proactive", "proactive": kinds, "transcript": "",
                                   "reply": text, "tools": [], "brain": brain})
                    self._earlier += (f"Unprompted, you told the user: {text!r}",)
                end = await self.say(text, started=heard, watch=watch, token=token, proactive=kinds)
                again = end in ("preempted", "quiet") or (end == "failed" and not self._played)
                if again and unheard is not None:
                    await unheard()
            finally:
                if self._say_token is token:
                    self._say_token = None
        if end != "finished":
            log.info("proactive: %s", end)
        return "requeue" if again else "heard"

    def proactive_clear_locked(self) -> bool:
        """proactive_clear but for the lock, which the caller may hold. An unanswered wipe question holds it
        back only while it can still be answered (TOKEN_TTL)."""
        asked = self._wipe_pending
        wipe_open = asked is not None and time.monotonic() - asked <= TOKEN_TTL
        return (self.state in ("idle", "error") and not self.listening and not self._live() and not self._finishing
                and not wipe_open and not self.tools.batch(SESSION))

    async def brief(self, text: str, source: str, heard_s: float | None = None, turn: Turn | None = None) -> None:
        """ "What's up": the briefing now, written by a one-off model call (not the conversation), whatever
        the quiet rules say. What was waiting to be said is in it. It is delivered as something said
        unprompted is (speak_proactive): marked before any audio, undone if the talk key cuts it off or it
        fails before a word, and kept in the history once it is heard."""
        async with self.busy:
            await self._brief_now(text, source, heard_s, turn)

    async def _brief_now(self, text: str, source: str, heard_s: float | None = None,
                         turn: Turn | None = None) -> None:
        """brief, the lock held."""
        t0 = time.perf_counter()
        self.tools.new_turn(SESSION, said=text)
        self._wipe_pending = None
        engine = self._proactive
        if engine is None:                      # turned off while this waited for the lock
            reply = "My briefings are off."
            self._briefed(text, source, heard_s, t0, reply, "none", turn)
            await self._say(reply, turn)
            return
        self.set_state("thinking", text, transcript=text)
        self._show("Thinking…", "thinking")
        token = self._brief_token = object()
        try:
            b = await engine.brief_now()
        except Interrupted:
            b = None
        cut = self._say_token = _Cut()          # Stop and the talk key reach it from here on
        undo = None
        try:
            if self._may_brief(engine, b, token):
                undo = await engine.delivered(b)
            # Stop may have come meanwhile, the talk key may be held, memory may have been wiped or turned
            # off, briefings turned off: then nothing of it is said or kept.
            if undo is None or cut.is_set() or not self._may_brief(engine, b, token):
                if undo is not None:
                    await engine.undelivered(undo)
                if self._brief_token is token:
                    self._brief_token = None
                self._history({"at": time.time(), "source": source, "transcript": text, "reply": "(cancelled)",
                               "tools": [], "heard_s": heard_s, "proactive": ["briefing"], "brain": "none",
                               **self._phone_tag(turn)})
                if not self.listening:
                    self.idle("cancelled")
                return
            self._brief_token = None
            reply, brain = b.text, b.brain

            def heard() -> None:
                self._briefed(text, source, heard_s, t0, reply, brain, turn)
            if turn and turn.origin == "phone":
                heard()
                await self._say(reply, turn)
                return
            end = await self.say(reply, started=heard, token=cut)
            if end in ("preempted", "quiet") or (end == "failed" and not self._played):
                await engine.undelivered(undo)
        finally:
            if self._say_token is cut:
                self._say_token = None

    def _may_brief(self, engine, b, token) -> bool:
        """May the "what's up" just written be said? Not after Stop (it clears _brief_token), with the talk key
        held, with memory off or wiped since, or with briefings (or the whole loop) turned off meanwhile."""
        return (b is not None and self._brief_token is token and not self.listening and self._proactive is engine
                and memory.enabled() and memory.generation() == b.gen and proactive.briefing_on(self.settings))

    def _briefed(self, text: str, source: str, heard_s, t0: float, reply: str, brain: str,
                 turn: Turn | None = None) -> None:
        """A briefing is being heard: kept in the history and told to the brain with the next message."""
        log.info("briefing (%.2fs, %s): %s", time.perf_counter() - t0, brain, reply)
        self.tools.replied(SESSION, reply)
        self._history({"at": time.time(), "source": source, "transcript": text, "reply": reply, "tools": [],
                       "heard_s": heard_s, "think_s": round(time.perf_counter() - t0, 2),
                       "proactive": ["briefing"], "brain": brain, **self._phone_tag(turn)})
        self._earlier += (f"The user asked {text!r} and you gave this briefing: {reply!r}",)

    # --- server -------------------------------------------------------------------------------

    async def serve(self) -> None:
        self.loop = asyncio.get_running_loop()
        from .hands import android
        android.attach(self.phone_control)
        if SOCKET.exists():                   # left over from a crash: we hold the lock, so it isn't in use
            SOCKET.unlink()

        async def client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            line = (await reader.readline()).decode().strip()
            try:
                reply = await self.command(line) if line else "empty"
            except Exception as e:  # noqa: BLE001
                log.exception("command failed")
                reply = f"error: {e}"
            writer.write((reply + "\n").encode())
            await writer.drain()
            writer.close()

        self.tools.start()
        from . import focus
        self.focus = focus.Engine(self)
        self.focus.begin()
        server = await asyncio.start_unix_server(client, path=str(SOCKET))
        os.chmod(SOCKET, 0o600)
        self.set_state("starting")
        asyncio.create_task(self.warm_up())
        self._phone_task = asyncio.create_task(self._serve_phone())
        self._serving = True
        self._sync_proactive()
        log.info("listening on %s", SOCKET)
        if MAC:
            self._listen_for_keys()
            if not self._hotkeys:
                self._keys_task = asyncio.create_task(self._keys_once_allowed())
            asyncio.create_task(self._keys_watchdog())
        try:
            async with server:
                await server.serve_forever()
        finally:                              # shutting down: the proactive loop's calls and workers end first
            self._serving = False
            if self.focus is not None:
                await self.focus.close()
            engine, task = self._proactive, self._proactive_task
            self._proactive = self._proactive_task = None
            if engine is not None:
                await engine.close(task)
            await self._shut_extraction()

    async def _shut_extraction(self) -> None:
        """Shutting down: no extraction round starts, the model call running now ends, and the round's thread
        is waited for (a few seconds at most; it stops before writing anything, extract.run)."""
        from .brain import oneoff
        from .memory import extract
        if self._extract_timer:
            self._extract_timer.cancel()
            self._extract_timer = None
        self._extract_again = False
        oneoff.close()
        await asyncio.to_thread(extract.wait, 5.0)


    async def _restart_phone(self) -> None:
        """phone.enabled, phone.port or phone.lan changed: stop the server (its sockets and the phones'
        connections close) and start it again as the settings now say, or not at all."""
        # One restart at a time: two at once could each start a server, and only one would be tracked (and
        # stopped by a later disable).
        self._phone_lock = self._phone_lock or asyncio.Lock()
        async with self._phone_lock:
            old = getattr(self, "_phone_task", None)
            if old:
                old.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await old
            self._phone_task = asyncio.create_task(self._serve_phone())

    async def _serve_phone(self) -> None:
        """The phone remote's server, on the Tailscale and private LAN addresses, while phone.enabled isn't false."""
        if self.settings.get("phone.enabled") is False:
            from .phone import STATUS
            STATUS.unlink(missing_ok=True)
            return
        try:
            from .phone_server import supervise
            await supervise(self)
        except Exception:  # noqa: BLE001 - the phone failing never takes the desk down
            log.exception("the phone server stopped")


def ask_id(batch: list[tuple[str, object]]) -> str:
    """Which yes/no question this is: the same batch of tokens, the same id. Not the tokens themselves (they
    are what a yes redeems), only a digest."""
    return hashlib.sha256(",".join(sorted(t for t, _ in batch)).encode()).hexdigest()[:12]


def after_quiet(quiet: float, heard: bool, autosend: bool, autosend_after: float) -> str:
    """What a listen does after `quiet` seconds without new words: "send", "remind" or "" (keep listening).
    heard: whether any words came at all (before that, the quiet is counted from the start)."""
    if heard and autosend:
        return "send" if quiet >= autosend_after else ""
    if quiet >= SEND_AFTER:
        return "send"
    return "remind" if heard and quiet >= REMIND_AFTER else ""


def _followup(outcomes: list[Outcome], asked: int) -> str:
    """What the brain is told after the user's yes ran its questions (it didn't make that call itself)."""
    lines = [f"- {o.question or 'a question'} -> {'done' if o.ok else 'FAILED'}: {o.result[:1500]}" for o in outcomes]
    if len(outcomes) < asked:
        lines.append(f"- {asked - len(outcomes)} more were not run because of the failure: look again and ask again.")
    return ("(The user said yes to what you asked. This is what happened:\n" + "\n".join(lines)
            + "\nGo on with their task if there is more to do; otherwise tell them how it went in a sentence or two.)")


def take_lock():
    """Only one daemon at a time: hold an exclusive lock for as long as this process runs."""
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    f = open(LOCK, "a+")  # noqa: SIM115 - kept open on purpose: closing it releases the lock. "a+": don't wipe the holder's pid
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        return None
    f.truncate(0)
    f.write(str(os.getpid()))
    f.flush()
    return f


def main(speak: bool = True) -> int:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S",
                        handlers=[logging.StreamHandler(), logging.FileHandler(STATE_DIR / "daemon.log")])
    lock = take_lock()
    if lock is None:
        log.error("another auren daemon is already running (%s)", LOCK)
        return 0                              # not a failure: systemd shouldn't keep restarting it
    d = Daemon(speak=speak)
    d.exit_code = 0
    try:
        asyncio.run(d.serve())
    except (KeyboardInterrupt, RuntimeError):
        pass
    finally:
        try:
            d.set_state("off")
        except Exception:  # noqa: BLE001
            pass
        d.brain.stop()
        d.tools.stop()
        from .phone import STATUS as PHONE_STATUS
        PHONE_STATUS.unlink(missing_ok=True)
        if SOCKET.exists():
            SOCKET.unlink()
        lock.close()
    return d.exit_code
