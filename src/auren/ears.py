"""The ears: AssemblyAI streaming (STT 3.7 Realtime Agent), one turn at a time (decision 0002).

    session = Listening(vocab)
    await session.start()        # a turn starts: mic + websocket open, partial text arrives
    text = await session.finish()  # sent (the talk key again, auto-send): final text in ~0.4 s

Connection settings (see docs/decisions/0002-speech-to-text.md):
- speech_model assemblyai-stt-3-7-realtime-agent, without a `prompt` (see the decision)
- language_codes ["en"]: Auren is English-only. It only biases the model, so another script can still come back
- min/max_turn_silence 10000 so pauses never end the turn; sending it does (ForceEndpoint). A hands-free
  turn (one tap, from the phone) uses short silences instead, and its first finished sentence ends it
- keyterms_prompt (≤100 terms) in the URL
- audio messages 50-1000 ms; the connection is open only while a turn is listening (billed per second)

What comes back is corrected() before anything reads it. A live (partial) transcript is a guess the service
may still revise, so `text`, what the screen shows, has the words two partials in a row agree on. It has the
whole of the latest when nothing agrees (a turn's first guess: a screen still empty reads as not heard) and
once no newer one has come for SETTLE seconds.

`quiet_seconds` is how long no new words have come in (since the start, before the first word). The daemon
uses it to remind the user to send, or to send by itself (auto-send). It counts words, not loudness, so a
fan or music in the room doesn't keep a turn open. Only live (partial) words count: a final transcript comes
only on sending (ForceEndpoint) or after 10 s of silence (the turn-silence setting), and the words it adds were
said before that silence. Those last words of a sentence often show up only in the final (~2 s of speech,
measured on the user's clips), so for up to TAIL seconds after the last new word, a mic that still sounds
like speech holds the clock too.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import signal
import sys
import time
from collections.abc import Callable
from urllib.parse import unquote, urlencode

import numpy as np
import websockets

from . import microphones
from .config import CONFIG_DIR, DATA, MAC, secret
from .live import loudness

log = logging.getLogger("auren")
USER_VOCAB = CONFIG_DIR / "vocab.txt"     # the user's own words (names, projects), most important first
RATE, CHUNK = 16000, 1600                  # 50 ms of 16-bit mono
MIN_SEND, MAX_SEND = 1600, 32000           # AssemblyAI wants 50-1000 ms per message
URL = "wss://streaming.assemblyai.com/v3/ws"
TAIL = 2.5                                 # seconds after the last new word in which a loud mic still counts as talking
SPEECH_ABOVE = 0.2                         # loudness over the quietest moment so far that counts as speech (8 dB)
SETTLE = 1.5                               # seconds without a newer partial before all of it is shown (they come ~1 s apart)

# What the service keeps writing wrong, whatever vocabulary it is given (decision 0002). It writes the name
# "Cloud Code", capitalized: "the cloud code in this repo" is left alone. "workspace too" is the number only
# first, or right after a preposition: "on this workspace too" means "also".
FIXES = [(re.compile(pattern), written) for pattern, written in (
    (r"\b[Hh]erder\b", "herdr"),
    (r"\bCloud [Cc]ode\b", "Claude Code"),
    (r"\b[Hh]yperland\b", "Hyprland"),
    (r"(?i)(^|\b(?:in|on|to|into|onto|from) )(workspace) too\b", r"\1\2 2"),
)]


def corrected(text: str) -> str:
    """A transcript with the words the service keeps getting wrong put right."""
    for pattern, written in FIXES:
        text = pattern.sub(written, text)
    return text


def agreed(previous: str, latest: str) -> str:
    """The words `latest` starts with that `previous` had too. Case, and punctuation around a word, aren't a change."""
    def bare(word: str) -> str:
        return word.strip(".,?!;:\"'…").lower()

    words, same = latest.split(), 0
    for a, b in zip(previous.split(), words, strict=False):
        if bare(a) != bare(b):
            break
        same += 1
    return " ".join(words[:same])


def read_terms(path) -> list[str]:
    """The words in a vocabulary file: one per line, blank lines and # comments skipped."""
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        return []
    return [ln.strip() for ln in lines if ln.strip() and not ln.startswith("#")]


def vocabulary(profile=None, limit: int = 100) -> list[str]:
    """Terms to bias recognition toward: the user's own (~/.config/auren/vocab.txt), the base list, then
    names from this laptop."""
    terms = read_terms(USER_VOCAB) + read_terms(DATA / "vocab.txt")
    own = len(terms)             # what the user chose is kept as typed; only names from the laptop are filtered
    if profile is not None:      # most useful first: bookmarks, web apps, projects, then apps
        s = profile.static()
        for names in (s.get("bookmarks") or {}).values() if isinstance(s.get("bookmarks"), dict) else []:
            terms += [n.split("/")[-1] for n in names]
        apps = s.get("apps", {}) if isinstance(s.get("apps"), dict) else {}
        terms += [a["name"] for a in apps.get("webapps", [])]
        terms += [p["name"] for p in s.get("projects", [])[:15]] if isinstance(s.get("projects"), list) else []
        terms += [a["name"] for a in apps.get("apps", [])]
    seen, out = set(), []
    for i, t in enumerate(terms):
        k = t.lower()
        if k not in seen and 2 <= len(t) <= 40 and (i < own or not k.startswith(("libreoffice ", "openjdk"))):
            seen.add(k)
            out.append(t)
    return out[:limit]


def connection_params(vocab: list[str], hands_free: bool = False) -> dict:
    """The query parameters of the streaming connection."""
    silence = (1200, 2500) if hands_free else (10000, 10000)
    params = {"sample_rate": RATE, "encoding": "pcm_s16le", "speech_model": "assemblyai-stt-3-7-realtime-agent",
              "language_codes": json.dumps(["en"]),
              "min_turn_silence": silence[0], "max_turn_silence": silence[1]}
    if vocab:
        params["keyterms_prompt"] = json.dumps(vocab[:100])
    return params


def why_failed(error: Exception | None, said: str, connected: bool) -> str:
    """The speech service failed: what went wrong and what to do next, for the user. `said` is the service's own
    reason (its Error message, else the close reason), `connected` whether the socket ever opened. Its reasons:
    https://www.assemblyai.com/docs/streaming/common-session-errors-and-closures"""
    said = said.lower()
    status = getattr(getattr(error, "response", None), "status_code", None)      # refused at the handshake
    code = getattr(getattr(error, "rcvd", None), "code", None)                   # closed with this code
    # Despite its words, "concurrent sessions" is the limit on new sessions in one minute.
    if "too many concurrent sessions" in said or status == 429:
        return "Too many requests to the speech service. Wait a minute and try again."
    if "insufficient funds" in said:
        return "Your AssemblyAI account is out of credit. Add funds and try again."
    if "unauthorized" in said or status in (401, 403) or code == 1008:
        return ("The speech service rejected the connection. Check your AssemblyAI key and account. "
                "The key is in ~/.config/auren/secrets.env.")
    if not connected and status is None:
        return "Can't reach the speech service. Check your internet connection."
    if not said and (error is None or isinstance(error, (OSError, websockets.ConnectionClosed))) and connected:
        return "Lost the connection to the speech service. Please say it again."
    return "The speech service had a problem. Try again in a moment."


class Listening:
    """One turn of listening. With on_end it is hands-free: on_end is called when the user stops talking.
    With `audio`, the sound comes from that queue (16 kHz mono s16le chunks, then None at the end: the phone's
    microphone) instead of this PC's microphone."""

    def __init__(self, vocab: list[str], on_partial: Callable[[str], None] | None = None, source: list[str] | None = None,
                 on_level: Callable[[float], None] | None = None, on_end: Callable[[], None] | None = None,
                 audio: asyncio.Queue[bytes | None] | None = None):
        self.vocab, self.on_partial, self.on_level, self.on_end = vocab, on_partial, on_level, on_end
        self.microphone = "default"
        self.source = source or []           # extra pw-record args (e.g. --target) for testing
        self.audio = audio
        self.mic: asyncio.subprocess.Process | None = None
        self.ws = None
        self.queue: asyncio.Queue[bytes | None] = asyncio.Queue()
        self.finals: list[str] = []
        self.partial = ""                    # the turn in progress (empty again once it's final)
        self.shown = ""                      # as much of it as the screen shows
        self._settle: asyncio.TimerHandle | None = None
        self.opened_at = 0.0
        self.words = 0                       # words heard so far: the final turns' and the most of the live one's
        self.last_word_at = 0.0              # when a live word last came in
        self._final_words = 0                # words in the final turns
        self._live_words = 0                 # the most words the live turn has had
        self.last_voice_at = 0.0             # when the mic last sounded like speech
        self.floor = 1.0                     # the quietest mic level so far (the room's noise)
        self.released_at = 0.0
        self._tasks: list[asyncio.Task] = []
        self._done = asyncio.Event()
        self._final = asyncio.Event()     # a final turn arrived after the turn was sent
        self.error: str | None = None        # why it failed, as the user is told
        self.server_error = ""               # the service's own words for it
        self._broke_listening = False        # it failed before the listen was sent
        self._cancelled = False
        self.hold = False                    # a held key: only its release sends (no reminder, no send by itself)

    async def start(self) -> None:
        key = secret("ASSEMBLYAI_API_KEY")
        if not key:
            raise RuntimeError("No AssemblyAI key. Add ASSEMBLYAI_API_KEY to ~/.config/auren/secrets.env.")
        self.opened_at = time.perf_counter()
        if self.audio is not None:
            self._tasks.append(asyncio.create_task(self._read_audio()))
        else:
            # The mic starts first so nothing said while the socket connects is lost.
            try:
                if MAC:
                    command = [sys.executable, "-m", "auren.mac.audio", self.microphone, str(RATE)]
                else:
                    source = self.source
                    if not source and self.microphone != "default" and self.microphone in await asyncio.to_thread(microphones.inputs):
                        source = ["--target", unquote(self.microphone)]
                    command = ["pw-record", *source, "--raw", "--rate", str(RATE), "--channels", "1", "--format", "s16", "-"]
                self.mic = await asyncio.create_subprocess_exec(
                    *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
                if MAC and await self.mic.stdout.read(1) != b"1":
                    raise RuntimeError("Core Audio input did not open")
            except FileNotFoundError as e:
                raise RuntimeError("Recording needs pw-record, which isn't installed. "
                                   "Install PipeWire's audio tools.") from e
            except (OSError, RuntimeError) as e:
                raise RuntimeError("Couldn't open the microphone. Check your input device and try again.") from e
            self._tasks.append(asyncio.create_task(self._read_mic()))
        self._tasks.append(asyncio.create_task(self._stream(f"{URL}?{urlencode(connection_params(self.vocab, self.on_end is not None))}", key)))

    async def _read_mic(self) -> None:
        while chunk := await self.mic.stdout.read(CHUNK):
            await self._heard_chunk(chunk)
        if not (self.released_at or self._cancelled):          # nobody stopped it
            log.warning("the microphone stopped by itself")
            self._fail("The microphone stopped. Check that it's connected and try again.")
            self._done.set()      # finish() has nothing to wait for
        await self.queue.put(None)         # the session still ends properly (_receive ignores what comes back)

    async def _read_audio(self) -> None:
        while (chunk := await self.audio.get()) is not None:
            if chunk:
                await self._heard_chunk(chunk)
        await self.queue.put(None)

    async def _heard_chunk(self, chunk: bytes) -> None:
        await self.queue.put(chunk)
        if len(chunk) >= 2:
            samples = np.frombuffer(chunk[: len(chunk) // 2 * 2], dtype=np.int16) / 32768.0
            level = loudness(samples)
            self._hear_level(level)
            if self.on_level:
                self.on_level(level)

    async def _stream(self, url: str, key: str) -> None:
        failed: Exception | None = None
        try:
            async with websockets.connect(url, additional_headers={"Authorization": key}, open_timeout=10) as ws:
                self.ws = ws
                self._note_error(json.loads(await ws.recv()))     # Begin, or why it is refusing

                async def send():
                    pending = bytearray()
                    while (chunk := await self.queue.get()) is not None:
                        pending.extend(chunk)
                        while len(pending) >= MIN_SEND:
                            n = min(len(pending), MAX_SEND)
                            await ws.send(bytes(pending[:n]))
                            del pending[:n]
                    if pending:                                   # pad the tail to the 50 ms minimum
                        await ws.send(bytes(pending) + b"\0" * (MIN_SEND - len(pending)))
                    await ws.send(json.dumps({"type": "ForceEndpoint"}))
                    await ws.send(json.dumps({"type": "Terminate"}))

                sender = asyncio.create_task(send())
                try:
                    await self._receive(ws)
                    if self.released_at:                          # else the sender waits for a mic that's still on
                        await sender
                finally:
                    # The stream can end, fail or be cancelled with the sender still waiting on the queue.
                    sender.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await sender
        except Exception as e:  # noqa: BLE001 - reported to the user, never crashes the daemon
            failed = e
        finally:
            over = not (self.released_at or self._cancelled or self.error)    # it ended while still listening
            if failed or (not self._cancelled and (over or self.server_error and not self._final.is_set())):
                self._stream_failed(failed)
            self._done.set()

    def _stream_failed(self, error: Exception | None) -> None:
        close = getattr(error, "rcvd", None)
        said = self.server_error or (close.reason if close else "")
        log.warning("speech service failed: %s%s", f"{type(error).__name__}: {error}" if error else "session ended",
                    f" (it said: {self.server_error})" if self.server_error else "")
        self._fail(why_failed(error, said, self.ws is not None))

    def _fail(self, why: str) -> None:
        """Something listening needs stopped working. The first reason is the one kept."""
        if not self.error:
            self.error, self._broke_listening = why, not self.released_at

    @property
    def cut_short(self) -> bool:
        """It failed before all that was said came back, so the text is a part of it at most: never send that."""
        if self.on_end and self.finals:       # hands-free sends its first finished sentence, and it has that
            return False
        return bool(self.error) and (self._broke_listening or bool(self.partial) or not self._final.is_set())

    def _note_error(self, msg: dict) -> None:
        if msg.get("type") == "Error" or "error" in msg:
            self.server_error = str(msg.get("error") or msg)

    async def _receive(self, ws) -> None:
        """The transcripts, until the service ends the session."""
        async for raw in ws:
            msg = json.loads(raw)
            if msg.get("type") == "Turn":
                if self.error:            # listening already failed: nothing heard after that counts
                    continue
                text = corrected(msg.get("transcript", ""))
                if msg.get("end_of_turn"):
                    self._unsettle()
                    self.finals.append(text.strip())
                    self.partial = self.shown = ""
                    self._turn_ended(text)
                    if self.released_at:
                        self._final.set()
                    elif self.on_end and text.strip():
                        self.on_end()
                elif text:
                    self._unsettle()
                    self.shown, self.partial = agreed(self.partial, text) or text, text
                    self._heard_live(text)
                    if self.on_partial:          # after counting: the daemon reads quiet_seconds
                        self.on_partial(text)
                    self._settle = asyncio.get_running_loop().call_later(SETTLE, self._settled)
            elif msg.get("type") == "Termination":
                break
            else:
                self._note_error(msg)

    def _settled(self) -> None:
        """No newer partial for a while: this one is as good as it gets until the final, so show all of it."""
        self.shown = self.partial
        if self.on_partial:
            self.on_partial(self.partial)

    def _unsettle(self) -> None:
        if self._settle:
            self._settle.cancel()

    def _heard_live(self, text: str) -> None:
        """A live transcript of the turn in progress. More words than it had reset the quiet clock; a partial
        being revised (the same or fewer words) isn't the user speaking."""
        n = len(text.split())
        if n > self._live_words:
            self._live_words, self.last_word_at = n, time.perf_counter()
        self.words = self._final_words + self._live_words

    def _turn_ended(self, text: str) -> None:
        """A final transcript: counted as it is written (it may add the turn's last words, or write "twenty five"
        as "25"), but it doesn't reset the clock. It comes on sending or after 10 s of silence, so its words were
        said before that."""
        self._final_words += len(text.split())
        self._live_words = 0
        self.words = self._final_words

    @property
    def text(self) -> str:
        """What the screen shows: the final turns, and self.shown of the one in progress."""
        return " ".join(t for t in (*self.finals, self.shown) if t).strip()

    def _hear_level(self, level: float) -> None:
        if level > 0:                        # exact zeros are digital silence (the stream starting), not the room
            self.floor = min(self.floor, level)
        if level >= self.floor + SPEECH_ABOVE:
            self.last_voice_at = time.perf_counter()

    @property
    def quiet_seconds(self) -> float:
        """How long no new words have come in; before the first word, how long it has been listening. Up to
        TAIL after the last new word, a mic that still sounds like speech counts as words not written yet."""
        if not self.last_word_at:
            return time.perf_counter() - self.opened_at
        talking = min(self.last_voice_at, self.last_word_at + TAIL)
        return time.perf_counter() - max(self.last_word_at, talking)

    async def finish(self, timeout: float = 8) -> str:
        """The turn is sent: stop the mic, let the last audio and ForceEndpoint through, return the text."""
        self.released_at = time.perf_counter()
        if self.mic and self.mic.returncode is None:
            self.mic.send_signal(signal.SIGINT)
        if self.audio is not None:
            self.audio.put_nowait(None)          # the end of the phone's sound: the rest goes through
        # Return as soon as the final turn is in; don't wait for the connection to close. A hands-free turn
        # already has its final: wait briefly for the session to end cleanly instead, since sessions the
        # service never sees end count against its limit on concurrent sessions for a while.
        if self.on_end and self.finals:
            waits, timeout = [asyncio.create_task(self._done.wait())], 1.5
        else:
            waits = [asyncio.create_task(self._final.wait()), asyncio.create_task(self._done.wait())]
        done, pending = await asyncio.wait(waits, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
        unfinished = self.partial and not self.on_end          # words on screen whose final never came
        if not done and (not self.finals or unfinished):
            log.warning("speech service didn't answer within %ss", timeout)
            self._fail("The speech service didn't answer. Please say it again." if self.ws
                       else why_failed(None, "", connected=False))
        await self.cancel()
        return " ".join(f for f in self.finals if f).strip()

    async def cancel(self) -> None:
        self._cancelled = True               # what stops from here on was stopped on purpose
        if self.audio is not None:
            self.audio.put_nowait(None)
        if self.mic and self.mic.returncode is None:
            self.mic.send_signal(signal.SIGINT)
            try:
                await asyncio.wait_for(self.mic.wait(), 2)
            except TimeoutError:
                self.mic.kill()
        for t in self._tasks:
            if not t.done():
                t.cancel()
        self._unsettle()                     # after them: a last partial can come while the mic stops

    @property
    def held_seconds(self) -> float:
        return (self.released_at or time.perf_counter()) - self.opened_at
