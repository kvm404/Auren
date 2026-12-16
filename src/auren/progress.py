"""Spoken progress: while a request works, say what it is doing, so a long wait isn't silent.

The lines come from the tool calls the brain makes ("Opening WhatsApp."), never from the model's own words, so
they can only say what is being done, not that it worked: the result is the reply's to claim, once the tools have
answered. A request that ends within FIRST_AFTER seconds says nothing extra. Later steps are spoken at most every
GAP seconds and at most MOST times, never the same line twice in a row, and what hasn't been said when the reply
is ready is dropped. The reply plays after the line being said ends.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable

log = logging.getLogger("auren")

FIRST_AFTER = 2.0     # seconds into a request before anything is said
GAP = 6.0             # at least this long between the starts of two lines
MOST = 3              # lines per request
LINE_WAIT = 4.0       # the most the reply waits for a line still being said

ENDING = re.compile(r"\.(?:com|org|net|in|io|ai|dev|app|co)(?=\.)")      # the ".com" of "Opening youtube.com."


def _same(line: str, other: str | None) -> bool:
    """Do two lines sound like the same step? "Opening YouTube." and "Opening youtube.com." do."""
    return other is not None and ENDING.sub("", line.lower()) == ENDING.sub("", other.lower())


class Progress:
    """One per request. note() from any thread with each step, ended() when a step's tool has answered, and
    done() when the brain has answered. speak(line) returns False when the line wasn't said (the voice was
    busy with the user, or stopped): it then doesn't count."""

    def __init__(self, speak: Callable[[str], object], first: float = FIRST_AFTER, gap: float = GAP,
                 most: int = MOST, clock: Callable[[], float] = time.monotonic):
        self._speak, self._first, self._gap, self._most, self._clock = speak, first, gap, most, clock
        self._begun = clock()
        self._lock = threading.Lock()
        self.closed = False                     # the request is over (done() was called)
        self._pending: str | None = None        # the latest step not said yet
        self._pending_key: str | None = None    # the tool it is the step of
        self._last: str | None = None           # the last line said
        self._last_at: float | None = None      # when it began
        self._count = 0
        self._timer: threading.Timer | None = None
        self._thread: threading.Thread | None = None
        self.lines: list[str] = []              # what was said, for the history

    def note(self, line: str, key: str | None = None) -> None:
        """The brain is starting a step (of the tool `key`). It's said when it is due; a later step replaces one
        that isn't said yet, and so does going back to the step that was said last."""
        with self._lock:
            if self.closed or self._count >= self._most:
                return
            if _same(line, self._last):
                self._pending = None
                return
            self._pending, self._pending_key = line, key
            if self._timer is None:
                self._arrange()

    def ended(self, key: str | None) -> None:
        """The tool of a step answered: if its line isn't said yet, it's over, and not worth saying."""
        with self._lock:
            if self._pending_key == key:
                self._pending = None

    def _arrange(self) -> None:
        """Say the pending step now if it is due, else when it is (the lock is held)."""
        due = self._begun + self._first
        if self._last_at is not None:
            due = max(due, self._last_at + self._gap)
        wait = due - self._clock()
        if wait <= 0:
            self._say()
            return
        self._timer = threading.Timer(wait, self._wake)
        self._timer.daemon = True
        self._timer.start()

    def _wake(self) -> None:
        with self._lock:
            self._timer = None
            if not self.closed and self._pending:
                self._say()

    def _say(self) -> None:
        line, self._pending = self._pending, None
        if line is None or _same(line, self._last):
            return
        self._last, self._last_at = line, self._clock()
        self._count += 1
        previous = self._thread
        self._thread = threading.Thread(target=self._run, args=(line, previous), daemon=True)
        self._thread.start()

    def _run(self, line: str, previous: threading.Thread | None) -> None:
        if previous:
            previous.join()                     # the voice is one speaker; GAP makes this rare
        if self.closed:
            return
        try:
            said = self._speak(line)
        except Exception:  # noqa: BLE001 - a spoken extra must never fail the request
            log.exception("couldn't say a progress line")
            said = False
        with self._lock:
            if said is False:
                self._count -= 1                # it wasn't said: it doesn't use up one of the lines...
                if self._last == line:
                    self._last = self.lines[-1] if self.lines else None      # ...and can still be said later
            else:
                self.lines.append(line)

    def done(self) -> None:
        """The brain has answered or stopped: drop what isn't said, and wait for the line being said, so the
        reply doesn't start under it."""
        with self._lock:
            self.closed = True
            self._pending = None
            if self._timer:
                self._timer.cancel()
                self._timer = None
            thread = self._thread
        if thread:
            thread.join(LINE_WAIT)
