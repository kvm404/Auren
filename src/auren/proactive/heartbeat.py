"""The heartbeat (decision 0004, "Speaking first"): now and then, one cheap model call asks whether
anything is worth saying, and Auren says it, or keeps silent.

`[proactive] heartbeat` turns it on (off by default: it spends the user's Claude allowance unprompted).
Like everything here it needs memory on, and it never runs on macOS.

- A beat comes every `heartbeat_minutes` (30), the first one that long after the loop starts, so a
  restart doesn't bring a call. The engine's round drives it (`sync`), with the engine's clock.
- At most `daily_cap` (3) remarks a day are heard, with days starting at 4 am, as for the briefing. Once
  the day's remarks are heard, no call is made until the next day.
- A beat is put off, without a call, while the daemon is busy or a quiet rule holds, and tried again
  every RETRY seconds until the way is clear.
- The call (brain/oneoff.py, the engine's OneOff with a call slot of its own, so a Stop of the briefing never
  stops it nor the other way round) gets the time, the core, the open loops and the recent events. It
  answers NOTHING, and Auren keeps silent, or one short remark, which is queued like any other item (kind
  "heartbeat") and said through the same quiet rules. Only Claude is asked, never Codex: when the call fails
  or is limited, or the brain is on Codex, the beat is skipped and nothing is said.
- Secrets: a loop, an event or a core line that holds a secret's value (memory/guard.py) is left out of
  the call, and a remark that holds one is dropped. A remark is checked again just before it is said
  (`ready`), and so before it reaches the speech or the history.
- Just before it is said it also checks that memory is still on, in the generation the remark was written
  in (not wiped or switched off and on since), that the heartbeat is still on and the day's cap not
  reached. A remark left in the record by an earlier run of the daemon isn't said.
- It is delivered as everything else is (engine.py): marked as it starts to be heard (`marked`, which
  counts it toward the day's cap), and put back by the talk key or a quiet rule (`unmarked`), so only a
  remark heard counts. A remark taken into a briefing isn't counted: the briefing says what matters.
- Turned off (the setting, memory off, the loop stopped) while a beat runs: the call is stopped, its
  task cancelled and awaited, thread and all (`close`), and nothing it found is said. Its threads are the
  engine's, so the engine's close() waits for them too.

Its one record is `heartbeat` in the proactive record: {"day": <the day>, "said": <remarks heard that day>}.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import datetime as dt
import logging

from .. import memory
from ..brain import BrainError, Interrupted
from ..brain.oneoff import Call
from . import briefing, heartbeat_on, scheduler

log = logging.getLogger("auren")
RETRY = 60.0                    # seconds before a beat put off (busy, quiet) is tried again
MAX_WORDS = 30
NOTHING = "NOTHING"
KIND = "heartbeat"

SYSTEM = f"""You are Auren, a voice assistant on the user's Linux laptop. Every so often you are shown \
what you know: the time, what you remember about the user, their open loops and what happened recently. \
Decide whether one thing is worth saying to them out loud right now, unprompted.

- Most of the time nothing is: then answer exactly {NOTHING}, and nothing else.
- Speak only for something useful and timely: an open loop that is due soon or forgotten, a job that \
finished and wasn't mentioned, a problem with the machine. Never small talk, never a greeting, never \
"just checking in".
- If you speak: one or two short spoken sentences, at most {MAX_WORDS} words. No lists, no markdown, no \
emojis, no ids, no file paths. Speak to the user as "you".
- Use only the facts given. Don't invent anything, and don't repeat what you were told you already said."""


def interval(settings: dict) -> float:
    return float(settings.get("proactive.heartbeat_minutes", 30)) * 60.0


def cap(settings: dict) -> int:
    return int(settings.get("proactive.daily_cap", 3))


def said_today(state: dict, now: float) -> int:
    hb = state.get("heartbeat") or {}
    return int(hb.get("said", 0)) if hb.get("day") == briefing.day(now) else 0


def remark(text: str) -> str | None:
    """The model's answer as a remark, or None for nothing worth saying."""
    text = " ".join((text or "").split())
    if not text or text.strip(" .!\"'`*").upper() == NOTHING:
        return None
    return briefing.cap(text, MAX_WORDS)


def _local(due: str) -> str:
    """A loop's due time as local "YYYY-MM-DD HH:MM" (it may be kept with an offset), or as written."""
    try:
        d = dt.datetime.fromisoformat(due)
    except ValueError:
        return due.replace("T", " ")
    return (d.astimezone() if d.tzinfo else d).strftime("%Y-%m-%d %H:%M")


def message(when: dt.datetime, core: str, loops: list[str], events: list[str], said: list[str]) -> str:
    lines = [f"Now: {when.strftime('%A %d %B, %H:%M')}",
             "What you know about the user:\n" + (core.strip() or "- nothing saved"),
             "Open loops:\n" + ("\n".join(f"- {x}" for x in loops) if loops else "- none"),
             "Recent events:\n" + ("\n".join(f"- {x}" for x in events) if events else "- none")]
    if said:
        lines.append("Already said to the user today:\n" + "\n".join(f"- {x}" for x in said))
    return "\n".join(lines)


class Heartbeat:
    """The heartbeat of one proactive engine. `engine` gives the host (settings, brain, proactive_clear),
    the quiet rules, the one-off calls, the record, the queue and its worker threads."""

    def __init__(self, engine):
        self.engine = engine
        self._task: asyncio.Task | None = None
        self._call: Call | None = None              # the beat's call, while it runs
        self._next: float | None = None
        self._made: dict[str, int] = {}             # remark key -> the memory generation it was written in
        self._said: list[str] = []                  # today's remarks, so the next call doesn't repeat one
        self._said_day = ""

    @property
    def on(self) -> bool:
        return heartbeat_on(self.engine.host.settings)

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def allowed(self) -> bool:
        """May a remark be said now? (The engine asks it of each item of this kind, as for its settings.)"""
        e = self.engine
        return self.on and said_today(e.state or {}, e.clock()) < cap(e.host.settings)

    # --- driven by the engine's round ---------------------------------------------------------------

    async def sync(self, now: float) -> None:
        """Start a beat when one is due, and stop everything when the heartbeat is off."""
        if not self.on:
            if self._task is not None or self._next is not None or self._made:
                await self.close()
            return
        if self.running:
            return
        if self._task is not None:
            task, self._task = self._task, None
            if not task.cancelled() and task.exception() is not None:
                log.error("heartbeat: a beat failed", exc_info=task.exception())
        if self._next is None:
            self._next = now + interval(self.engine.host.settings)
            return
        if now < self._next:
            return
        self._next = now + interval(self.engine.host.settings)
        self._task = asyncio.create_task(self.beat(now))

    async def close(self) -> None:
        """Stop: the call in progress is stopped, its task cancelled and awaited (its thread too), and no
        remark of it is left waiting."""
        task, self._task, self._next = self._task, None, None
        if task is not None and not task.done():
            self._stop_call()
            task.cancel()
        if task is not None:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self._made.clear()
        e = self.engine
        with e._lock:
            dropped = e.queue.drop(lambda it: it.get("kind") != KIND)
        if dropped and not e._closed:
            with contextlib.suppress(asyncio.CancelledError):
                await self._thread(e._save)

    def _stop_call(self) -> None:
        call = self._call
        if call is not None:
            call.stop()

    async def _thread(self, fn, *args):
        """fn in one of the engine's worker threads (its close() waits for them). Cancelled meanwhile, it
        stops the call and waits for the thread before going."""
        e = self.engine
        if e._closed:
            raise asyncio.CancelledError
        f = e._pool.submit(fn, *args)
        e._work.add(f)
        f.add_done_callback(e._work.discard)
        fut = asyncio.wrap_future(f)
        try:
            return await asyncio.shield(fut)
        except asyncio.CancelledError:
            self._stop_call()
            with contextlib.suppress(BaseException):
                await fut
            raise

    # --- one beat -----------------------------------------------------------------------------------

    async def beat(self, now: float) -> str:
        """One beat. Returns what came of it: off, capped, deferred, failed, nothing, secret, changed, queued."""
        e = self.engine
        if not self.on:
            return "off"
        if said_today(e.state or {}, now) >= cap(e.host.settings):
            return "capped"
        if not e.host.proactive_clear():
            self._next = now + RETRY
            return "deferred"
        reasons = await self._thread(e.quiet.reasons)
        if reasons:
            self._next = now + RETRY
            log.debug("heartbeat: put off (%s)", ", ".join(reasons))
            return "deferred"
        got = await self._thread(self._facts, now)
        if got is None:
            return "off"
        gen, text = got
        brain = getattr(e.host, "brain", None)
        self._call = call = e.oneoff.call()
        try:
            answer, used = await self._thread(e.oneoff.ask, SYSTEM, text, getattr(brain, "mode", "auto"),
                                              bool(getattr(brain, "using_backup", False)), call)
        except Interrupted:
            return "off"
        except BrainError as err:                   # Claude failed or limited, or the brain on Codex: skip the beat
            log.info("heartbeat: skipped, Claude didn't answer: %s", err)
            return "failed"
        finally:
            self._call = None
        if call.stopped:
            return "off"
        said = remark(answer)
        if said is None:
            log.info("heartbeat: nothing worth saying (%s)", used)
            return "nothing"
        return await self._thread(self._queue, said, gen, now)

    def _facts(self, now: float) -> tuple[int, str] | None:
        """(generation, the message for the call), everything holding a secret left out. None if memory
        is off (blocking: files)."""
        e = self.engine
        when = dt.datetime.fromtimestamp(now)
        with memory.LOCK:
            if not memory.enabled() or not self.on:
                return None
            gen = memory.generation()
            st = memory.open_store()
            guard = st.guard()
            from ..memory import core as core_mod
            from ..memory import store as store_mod
            core = "\n".join(line for line in core_mod.render(st).splitlines() if not guard.holds(line))
            loops = []
            for f in st.facts([scheduler.LOOPS]):
                if guard.holds(f.text, store_mod.named(f.file)):
                    continue
                due = _local(f.fields.get("due", ""))
                loops.append(f"{f.text} (due {due})" if due else f.text)
        with e._lock:
            events = [f"{r['text']}{'' if r.get('said') else ' (not yet told)'}"
                      for r in (e.state or {}).get("recent", []) if r.get("text")]
            today = briefing.day(now)
            if self._said_day != today:
                self._said_day, self._said = today, []
            said = list(self._said)
        events = [x for x in events if not guard.holds(x)][-10:]
        said = [x for x in said if not guard.holds(x)]
        return gen, message(when, core, loops[:20], events, said)

    def _queue(self, text: str, gen: int, now: float) -> str:
        """Queue the remark (blocking: the guard and the write)."""
        e = self.engine
        with memory.LOCK:
            if not memory.enabled() or memory.generation() != gen or not self.on:
                return "changed"
            if memory.open_store().guard().holds(text):
                log.warning("heartbeat: a remark held a secret: dropped")
                return "secret"
        with e._lock:
            if e._closed or memory.generation() != e.gen:
                return "changed"
            key = f"{KIND}:{now:.0f}"
            e.queue.drop(lambda it: it.get("kind") != KIND)          # one remark waits at a time: the newest
            e.queue.add({"key": key, "kind": KIND, "text": text, "at": now})
            self._made = {key: gen}
        e._save()
        log.info("heartbeat: queued a remark")
        return "queued"

    # --- just before it is said, and once it is heard ----------------------------------------------

    def ready(self, items: list[dict], now: float) -> list[dict]:
        """`items` without the remarks that mustn't be said now (they leave the queue): memory off, wiped or
        switched since it was written, the heartbeat off, the day's cap reached, too old, a secret in it, or
        a briefing waiting with it (which says what matters). Blocking (the guard, the write): the engine
        runs it in a worker thread just before it delivers."""
        if not any(x.get("kind") == KIND for x in items):
            return items
        e = self.engine
        briefing_waits = any(x.get("kind") == "briefing" for x in items)
        ok = self.allowed() and memory.enabled() and not briefing_waits
        guard = None
        if ok:
            with memory.LOCK:
                guard = memory.open_store().guard() if memory.enabled() else None
        stale = interval(e.host.settings)
        gen = memory.generation()

        def keep(x: dict) -> bool:
            if x.get("kind") != KIND:
                return True
            return bool(ok and guard is not None and self._made.get(x["key"]) == gen
                        and now - x.get("at", 0) < stale and not guard.holds(x.get("text", "")))
        out = [x for x in items if keep(x)]
        if len(out) != len(items):
            with e._lock:
                e.queue.drop(keep)
                for x in items:
                    if not keep(x):
                        self._made.pop(x["key"], None)
            e._save()
        return out

    def marked(self, state: dict, items: list[dict], now: float, briefed: bool) -> dict | None:
        """They are being heard (engine.mark, which holds the engine's lock): a remark among them counts
        toward today's cap. Returns what unmarked() needs, or None if nothing was counted. A remark taken
        into a briefing isn't counted."""
        mine = [x for x in items if x.get("kind") == KIND]
        if not mine:
            return None
        if briefed:
            for x in mine:
                self._made.pop(x["key"], None)
            return None
        texts = [x.get("text", "") for x in mine]
        was = copy.deepcopy(state.get("heartbeat") or {})
        today = briefing.day(now)
        state["heartbeat"] = {"day": today, "said": said_today(state, now) + len(texts)}
        if self._said_day != today:
            self._said_day, self._said = today, []
        self._said.extend(texts)
        return {"was": was, "texts": texts}

    def unmarked(self, state: dict, undo: dict | None) -> None:
        """It wasn't heard after all (engine.undo, holding the engine's lock): it doesn't count, and it is
        queued again with its key, so it may still be said."""
        if not undo:
            return
        state["heartbeat"] = undo["was"]
        for t in undo["texts"]:
            if t in self._said:
                self._said.remove(t)
