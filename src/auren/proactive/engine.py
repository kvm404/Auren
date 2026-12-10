"""The proactive loop the daemon runs (only while memory is on and briefing, interrupts or the heartbeat
is on, on Linux). The heartbeat (heartbeat.py) is driven from its round and delivered like the rest.

Every TICK seconds it looks for reminders that came due (loops.md is read again only when it changes),
and every events.POLL_EVERY seconds it polls the events and checks whether the user is there (the away
signal, briefing.py). What it finds is queued. While something waits, it checks every PENDING_TICK
whether the daemon is clear (`host.proactive_clear()`: idle, no listen, no turn, no answer, no question
waiting); once it has been clear for SETTLE seconds it asks the quiet rules, and if none holds, it says
what is waiting as one utterance (`host.speak_proactive`), which the daemon speaks holding its lock, like
a reply. A briefing is written first (a one-off model call), and the quiet rules are asked again after
it, just before speaking.

Delivery is at most once. What an utterance names is marked delivered, and the mark written, holding the
daemon's lock just before any of its audio is played, so a daemon that dies while it is said never says it
again. Stop counts as heard (dismissed). A press of the talk key, a quiet rule that comes on while it
speaks (the lock, the mic), or a failure before any audio played undoes the mark, still holding the lock,
and puts it back in the queue; a daemon that dies between the mark and the undo has had it heard. Items
past what one utterance names ("And one more.") stay queued, and a briefing consumes only the reminders it
names. Each item's kind is checked against its setting when it is said, so turning interrupts off leaves
a briefing free to go and the reverse.

Nothing blocking runs on the event loop: the record, memory and the probes are read in worker threads,
which the engine tracks, so `close()` returns only after every one of them is done. The record's lock is
held only for work in memory, never across a probe, a herdr call or a write.

The host is the daemon. Tests give a fake one, a clock, quiet probes and events of their own.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import copy
import datetime as dt
import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from .. import memory
from ..brain import BrainError, Interrupted
from ..brain.oneoff import Call, OneOff
from . import briefing, interrupts_on, scheduler
from . import briefing_on as _briefing_on
from . import state as record
from .events import POLL_EVERY, Events, failed_services
from .heartbeat import KIND as HEARTBEAT
from .heartbeat import Heartbeat
from .queue import Queue, merge
from .quiet import WATCH, Quiet

log = logging.getLogger("auren")
TICK = 5.0
PENDING_TICK = 1.0
SETTLE = 3.0                    # seconds the daemon must have been clear before Auren speaks up
QUIET_BACKOFF = 10.0            # after a quiet rule held, seconds before the rules are asked again
SAVE_PRESENT_EVERY = 300.0      # last_present is written at most this often (it's kept in memory meanwhile)
COMPOSED_FOR = 600.0            # a briefing written but not yet said is kept this long
POLLED = ("jobs", "jobs_told", "jobs_polled", "battery_warned")     # what an events poll changes in the record
# Said instead of an item whose text holds a saved secret's value.
JOB_SYSTEM = """A coding agent the user started has finished. From the end of its screen, tell the user what it
found or did, in one or two short spoken sentences: the actual result (the numbers, names or outcome they
asked for), not that it finished. Plain words for a voice: no markdown, lists, code or file paths unless one
is the answer. If it only asks the user something or is stuck, say what it needs. Nothing else."""
GENERIC = {"reminder": "A reminder you set is due.", "job": "A job has finished.",
           "battery": "Your battery is low.", "update": "An Auren update is ready to install."}


@dataclass
class Brief:
    """A requested briefing, written and not yet said: `delivered()` consumes what was in its prompt."""
    text: str
    brain: str
    items: list[dict]
    at: float
    gen: int
    keys: frozenset = field(default_factory=frozenset)      # what was waiting when it was written
    said: dict = field(default_factory=dict)                # what it names (compose): reminder ids, news keys


class Proactive:
    def __init__(self, host, clock: Callable[[], float] = time.time, quiet: Quiet | None = None,
                 events: Events | None = None, oneoff: OneOff | None = None,
                 failed: Callable[[], list[str]] = failed_services):
        self.host, self.clock = host, clock
        self.quiet = quiet or Quiet()
        self.oneoff = oneoff or OneOff(claude_model="haiku")
        self.events = events or Events(since=clock(), summarize=self._job_answer)
        self.failed = failed
        self._lock = threading.Lock()           # the record and the queue, for work in memory only
        self._collecting = threading.Lock()     # one collect at a time
        self._saving = threading.Lock()         # one write at a time, in order
        self.state: dict | None = None          # loaded in a worker thread, by the first collect
        self.gen: int | None = None
        self.queue = Queue()
        self._loops_key: tuple | None = None
        self._reminders: list[scheduler.Reminder] = []
        self._next_events = 0.0
        self._next_quiet = 0.0
        self._clear_since: float | None = None
        self._saved_present = 0.0
        self._composed: tuple[str, str, float, frozenset, int, dict] | None = None
        self._closed = False
        self._paused: str | None = None         # "proactive paused: <probe> failing", while one is
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="proactive")
        self._work: set[concurrent.futures.Future] = set()
        self._auto: Call | None = None          # the automatic briefing's call, while it is written
        self._asked: Call | None = None         # "what's up"'s call, while it is written
        self.heartbeat = Heartbeat(self)

    # --- settings -----------------------------------------------------------------------------------------

    @property
    def briefing_on(self) -> bool:
        return _briefing_on(self.host.settings)

    @property
    def interrupts_on(self) -> bool:
        return interrupts_on(self.host.settings)

    def allowed(self, kind: str) -> bool:
        """May an item of this kind be said now? (Checked when it is said, not only when it is queued.)"""
        if kind == HEARTBEAT:
            return self.heartbeat.allowed()
        return self.briefing_on if kind == "briefing" else self.interrupts_on

    # --- worker threads -----------------------------------------------------------------------------------

    async def _thread(self, fn, *args):
        """Run fn in a worker the engine tracks (close() waits for it)."""
        if self._closed:
            raise asyncio.CancelledError
        f = self._pool.submit(fn, *args)
        self._work.add(f)
        f.add_done_callback(self._work.discard)
        return await asyncio.wrap_future(f)

    async def close(self, task: asyncio.Task | None = None) -> None:
        """Stop for good: every call in progress is killed, the loop is cancelled, and this returns once
        every worker thread has finished. Nothing is written after it."""
        self._closed = True
        self.oneoff.stop()
        self.quiet.close()
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except BaseException:  # noqa: BLE001 - cancelled, or a round that failed: it is over either way
                pass
        await self.heartbeat.close()
        while self._work:
            await asyncio.wait([asyncio.wrap_future(f) for f in list(self._work)])
        self._pool.shutdown(wait=False)

    # --- the record ---------------------------------------------------------------------------------------

    def _ensure(self) -> bool:
        """The record is loaded and of this memory generation (a wipe or an off-and-on starts from the record
        as it is now: gone, after a wipe). Blocking. False once closed."""
        if self.state is not None and memory.generation() == self.gen:
            return not self._closed
        data, gen = record.load()
        with self._lock:
            if self._closed:
                return False
            self.state, self.gen = data, gen
            self.queue = Queue(data["pending"])
            self._loops_key, self._reminders, self._composed = None, [], None
            self._saved_present = data.get("last_present") or 0.0
        return True

    def _save(self) -> None:
        """Write the record (blocking). Never once closed, nor into another generation (state.save)."""
        with self._saving:
            with self._lock:
                if self._closed or self.state is None:
                    return
                self.state["pending"] = self.queue.items
                data, gen = copy.deepcopy(self.state), self.gen
            record.save(data, gen)

    # --- what may be said ---------------------------------------------------------------------------------

    def _job_answer(self, task: str, reply: str) -> str:
        """A finished agent's answer, as one or two sentences to say (events.py; a worker thread). The text
        goes through the secret guard with the rest of the item (_safe)."""
        brain = getattr(self.host, "brain", None)
        text, _ = self.oneoff.ask(JOB_SYSTEM, f"The task it was given:\n{task or '(not known)'}\n\n"
                                              f"The end of its screen:\n{reply}",
                                  mode=getattr(brain, "mode", "auto"),
                                  backup_first=bool(getattr(brain, "using_backup", False)))
        return text

    def _guard(self):
        """The memory secret guard, or None when memory is off."""
        with memory.LOCK:
            if not memory.enabled():
                return None
            return memory.open_store().guard()

    def _safe(self, it: dict, guard) -> dict:
        """The item, with its text replaced by a plain one if it, or any of what it carries (a job's name),
        holds a saved secret's value; what carries one is left out. (Keys hold no names: events.py hashes
        them.)"""
        if guard is None:
            return it
        held = [k for k, v in it.items() if k not in ("key", "kind") and isinstance(v, str) and guard.holds(v)]
        if not held:
            return it
        out = {k: v for k, v in it.items() if k not in held or k == "text"}
        out["text"] = GENERIC.get(it["kind"], "Something needs you.")
        return out

    # --- collecting (in a worker thread) ------------------------------------------------------------------

    def _read_reminders(self) -> list[scheduler.Reminder] | None:
        with memory.LOCK:
            if not memory.enabled():
                return None
            path = memory.ROOT / scheduler.LOOPS
            try:
                st = path.stat()
                key = (st.st_mtime_ns, st.st_size, st.st_ino)
            except FileNotFoundError:
                key = None
            if key != self._loops_key:
                self._reminders = scheduler.reminders(memory.open_store()) if key else []
                self._loops_key = key
            return self._reminders

    def collect(self, now: float) -> None:
        """Queue what has come up since the last call (blocking: files and probes)."""
        with self._collecting:
            if self._closed or not memory.enabled() or not self._ensure():
                return
            found = self._read_reminders()
            if found is None:
                return
            when = dt.datetime.fromtimestamp(now).astimezone()
            due_now = scheduler.due(found, self.state["fired"], when)
            guard = self._guard() if due_now else None
            dirty = False
            with self._lock:
                if memory.generation() != self.gen:
                    return
                fired = self.state["fired"]
                tidy = scheduler.tidy_fired(fired, found)
                if tidy != fired:
                    self.state["fired"], fired, dirty = tidy, tidy, True
                current = {r.key() for r in found}
                if self.queue.drop(lambda it: it["kind"] != "reminder" or it["key"] in current):
                    dirty = True                          # done, forgotten or given another time meanwhile
                for r in scheduler.due(found, fired, when):
                    if self.interrupts_on:
                        it = {"key": r.key(), "kind": "reminder", "text": scheduler.spoken(r, when), "at": now,
                              "id": r.id, "due": r.due}
                        dirty |= self.queue.add(self._safe(it, guard))
                    else:                                 # spoken reminders are off: it's in the briefing
                        fired[r.id] = r.due
                        dirty = True
                poll = now >= self._next_events
                if poll:
                    self._next_events = now + POLL_EVERY
                    snapshot = copy.deepcopy(self.state)
            if poll:
                dirty |= self._poll(snapshot, now)
            if dirty:
                self._save()

    def _poll(self, snapshot: dict, now: float) -> bool:
        """Events, what went stale, and whether the user is here, asked with the record unlocked (herdr and
        the probes take seconds), then merged in. True if the record changed enough to write."""
        found = self.events.poll(snapshot, now)
        with self._lock:
            waiting = list(self.queue.items)
        stale = {it["key"] for it in waiting if self.events.stale(it)}
        here = self.quiet.locked() is False
        guard = self._guard() if found else None
        with self._lock:
            if self._closed or memory.generation() != self.gen:
                return False
            before = json.dumps({k: v for k, v in self.state.items() if k != "last_present"}, sort_keys=True)
            for k in POLLED:
                if k in snapshot:
                    self.state[k] = snapshot[k]
            said = {r.get("key") for r in self.state.get("recent", []) if r.get("said")}
            plain = {e["key"]: self._safe(e, guard) for e in found}     # the record is on disk too
            self.state["recent"] = [{**plain.get(r.get("key"), r), "said": r.get("said") or r.get("key") in said}
                                    for r in snapshot.get("recent", [])]
            count = len(self.queue)
            for e in found:
                if e["kind"] == "update" and e.get("version") == self.state.get("update_said"):
                    continue                              # said meanwhile (a briefing): not news any more
                if self.interrupts_on:
                    self.queue.add(self._safe(e, guard))
            self.queue.drop(lambda it: it["key"] not in stale)
            self.queue.drop(lambda it: it["kind"] != "briefing" or (now - it["at"] < briefing.STALE and self.briefing_on))
            if not self.interrupts_on:                   # turned off meanwhile: only a briefing may still wait
                self.queue.drop(lambda it: it["kind"] in ("briefing", HEARTBEAT))
            dirty = len(self.queue) != count
            if here:
                dirty |= self._seen(now)
            after = json.dumps({k: v for k, v in self.state.items() if k != "last_present"}, sort_keys=True)
            return dirty or before != after

    def _seen(self, now: float) -> bool:
        why = briefing.due(self.state, now) if self.briefing_on else None
        if why and self.queue.add({"key": "briefing", "kind": "briefing", "text": "", "at": now, "why": why}):
            log.info("proactive: a briefing is due (%s)", why)
        self.state["last_present"] = now
        if now - self._saved_present >= SAVE_PRESENT_EVERY or why:
            self._saved_present = now
            return True
        return False

    # --- delivery marks (in worker threads) ---------------------------------------------------------------

    def mark(self, items: list[dict], now: float, gen: int, briefed: bool = False,
             news: frozenset | set = frozenset()) -> dict | None:
        """They are about to be heard: reminders are marked fired, an update as said, and they leave the
        queue; a briefing (an item of kind briefing, or briefed) marks the day, and the recent events in its
        prompt (`news`) as said. Written at once. Returns what undo() needs to put it all back, or None if
        nothing was marked (closed, or memory changed meanwhile)."""
        with self._lock:
            if self._closed or self.state is None or gen != self.gen or memory.generation() != gen:
                return None
            st = self.state
            undo = {"gen": gen, "items": [dict(x) for x in items], "fired": {}, "update_said": st.get("update_said"),
                    "briefed": (st.get("briefed_day"), st.get("briefed_at")), "recent": []}
            for x in items:
                if x["kind"] == "reminder":
                    undo["fired"][x["id"]] = st["fired"].get(x["id"])
                    st["fired"][x["id"]] = x["due"]
                elif x["kind"] == "update" and x.get("version"):
                    st["update_said"] = x["version"]
            keys = {x["key"] for x in items}
            everything = briefed or any(x["kind"] == "briefing" for x in items)
            undo["heartbeat"] = self.heartbeat.marked(st, items, now, everything)
            if everything:
                briefing.briefed(st, now)
            for r in st.get("recent", []):
                if not r.get("said") and (r.get("key") in news or r.get("key") in keys):
                    r["said"] = True
                    undo["recent"].append(r.get("key"))
            self.queue.take(keys)
            self._composed = None
        self._save()
        return undo

    def undo(self, undo: dict | None) -> None:
        """It wasn't heard after all (the talk key, a quiet rule, a failure): back as it was, and queued."""
        if not undo:
            return
        with self._lock:
            if self._closed or self.state is None or undo["gen"] != self.gen or memory.generation() != self.gen:
                return
            st = self.state
            for rid, was in undo["fired"].items():
                if was is None:
                    st["fired"].pop(rid, None)
                else:
                    st["fired"][rid] = was
            st["update_said"] = undo["update_said"]
            st["briefed_day"], st["briefed_at"] = undo["briefed"]
            self.heartbeat.unmarked(st, undo.get("heartbeat"))
            back = set(undo["recent"])
            for r in st.get("recent", []):
                if r.get("key") in back:
                    r["said"] = False
            for x in undo["items"]:
                self.queue.add(x)
        self._save()

    # --- speaking (on the loop) ---------------------------------------------------------------------------

    async def step(self) -> float:
        """One round: collect, and speak if the way is clear. Returns the seconds until the next round."""
        now = self.clock()
        await self._thread(self.collect, now)
        self._show_paused(self.quiet.paused())
        await self.heartbeat.sync(now)
        if not self._ready() or not memory.enabled():
            self._clear_since = None
            return TICK
        if not self.host.proactive_clear():
            self._clear_since = None
            return PENDING_TICK
        if self._clear_since is None:
            self._clear_since = now
        if now - self._clear_since < SETTLE or now < self._next_quiet:
            return PENDING_TICK
        if await self._quiet(now):
            return PENDING_TICK
        await self.deliver(now)
        return PENDING_TICK

    def _show_paused(self, why: str | None) -> None:
        """Tell the daemon (the state file, `auren-ctl status`) when a probe failing all along pauses it."""
        if why != self._paused:
            self._paused = why
            show = getattr(self.host, "proactive_paused", None)
            if callable(show):
                show(why)

    def _ready(self) -> list[dict]:
        """What is waiting and may be said now (its setting is on)."""
        with self._lock:
            return [dict(x) for x in self.queue.items if self.allowed(x["kind"])]

    async def _quiet(self, now: float) -> bool:
        reasons = await self._thread(self.quiet.reasons)
        if reasons:
            self._next_quiet = now + QUIET_BACKOFF
            log.debug("proactive: keeping quiet (%s)", ", ".join(reasons))
        return bool(reasons)

    async def deliver(self, now: float) -> bool:
        """Say what is waiting, as one utterance. False if it couldn't be said now (it keeps waiting)."""
        items = self._ready()
        gen = self.gen
        if not items or gen is None:
            return False
        items = await self._thread(self.heartbeat.ready, items, now)
        if not items:
            return False
        keys = frozenset(x["key"] for x in items)
        brief = next((x for x in items if x["kind"] == "briefing"), None)
        news: frozenset = frozenset()
        if brief:
            got = await self._written(now, brief, keys, gen)
            if got is None:
                return False
            text, brain, said = got
            # A briefing consumes what else was waiting, but of the reminders only those it names.
            named = [x for x in items if x["kind"] != "reminder" or x.get("id") in said.get("ids", ())]
            news = frozenset(said.get("news", ()))
            if not memory.enabled() or memory.generation() != gen:      # wiped or turned off while it was written
                self._composed = None
                return False
            if await self._quiet(now):                     # it took a while: is the way still clear?
                return False
        else:
            guard = await self._thread(self._guard)
            text, named = merge([self._safe(x, guard) for x in items])
            brain = "none"
        if not text or not named:
            return False
        kinds = sorted({x["kind"] for x in named})
        need = {x["key"] for x in named}
        marked: list[dict] = []

        def ok() -> bool:
            """Still to be said: not closed, the same memory, the settings on, and all of it still waiting
            (a "what's up" said meanwhile has consumed a briefing written for the same things)."""
            with self._lock:
                waiting = {x["key"] for x in self.queue.items}
            return (not self._closed and memory.enabled() and memory.generation() == gen
                    and all(self.allowed(k) for k in kinds) and need <= waiting)

        async def started() -> bool:                        # holding the daemon's lock, before any audio
            if self._closed:
                return False
            undo = await self._thread(self.mark, named, now, gen, False, news)
            if undo is None:
                return False
            marked.append(undo)
            return True

        async def unheard() -> None:                        # still holding it: cut off, or failed unheard
            if marked and not self._closed:
                await self._thread(self.undo, marked.pop())

        def watch() -> bool:                                # from a thread, while it is said
            return self.quiet.first(WATCH) is not None

        outcome = await self.host.speak_proactive(text, kinds, brain, ok=ok, started=started, watch=watch,
                                                  unheard=unheard)
        return outcome == "heard"

    async def _written(self, now: float, brief: dict, keys: frozenset, gen: int) -> tuple[str, str, dict] | None:
        """The automatic briefing's (text, brain, what it names): the one written for the same things a
        little earlier, if its text still holds no saved secret, else a new one. None when stopped."""
        c = self._composed
        if c and c[3] == keys and c[4] == gen and now - c[2] < COMPOSED_FOR:
            guard = await self._thread(self._guard)
            if guard is None or not guard.holds(c[0]):
                return c[0], c[1], c[5]
            self._composed = None                          # a secret saved since it was written
        self._auto = call = self.oneoff.call()
        try:
            text, brain, said = await self._thread(self.compose, now, brief.get("why"), call)
        except Interrupted:
            return None
        finally:
            self._auto = None
        self._composed = (text, brain, now, keys, gen, said)
        return text, brain, said

    # --- the briefing --------------------------------------------------------------------------------------

    def facts(self, now: float, why: str | None) -> tuple[str, list, list, list, dict]:
        """(core, loops due today, news, machine, refs) for a briefing (blocking: files and probes). refs:
        "ids", each loop's reminder id, and "news", each news line's recent key, in the same order. What
        holds a saved secret's value is left out."""
        when = dt.datetime.fromtimestamp(now).astimezone()
        core = ""
        loops: list[tuple[str, str]] = []
        ids: list[str] = []
        guard = None
        with memory.LOCK:
            if memory.enabled():
                from ..memory import core as core_mod
                st = memory.open_store()
                guard = st.guard()
                core = core_mod.render(st)
                today_ends = briefing.day_ends(when)
                for r in sorted(scheduler.reminders(st), key=lambda r: r.when):
                    if r.when < today_ends and not guard.holds(r.text):
                        loops.append((r.text, r.when.astimezone().strftime("%H:%M") if r.when > when else "overdue"))
                        ids.append(r.id)
        with self._lock:
            state = self.state or {}
            since = state.get("briefed_at") or 0
            recent = [(r["text"], r.get("key")) for r in state.get("recent", [])
                      if r.get("kind") == "job" and not r.get("said") and r.get("at", 0) > since]
        if guard is not None:
            recent = [(t, k) for t, k in recent if not guard.holds(t)]
        machine = []
        p = self.events._soft("battery", self.events.battery, None) or {}
        if str(p.get("battery_status", "")).lower() == "discharging" and p.get("battery_percent", 100) < 20:
            machine.append(f"Battery at {p['battery_percent']} percent and not charging")
        if (self.events._soft("update status", self.events.update, None) or {}).get("state") == "available":
            machine.append("An Auren update is ready to install")
        bad = self.failed()
        if bad:
            plain = [b for b in bad if guard is None or not guard.holds(b)]
            if plain:
                hidden = len(bad) - len(plain)
                machine.append("Failed user services: " + ", ".join(plain[:4])
                               + (f", and {hidden} more" if hidden else ""))
            else:
                machine.append("A user service failed")
        return core, loops, [t for t, _ in recent], machine, {"ids": ids, "news": [k for _, k in recent]}

    def compose(self, now: float, why: str | None, call: Call | None = None) -> tuple[str, str, dict]:
        """(briefing, which brain wrote it: claude or none, what it names). What it names: "ids", the
        reminders it says (a model's: those whose words are in it; the plain one's: the first three), and
        "news", the jobs in its prompt. Raises Interrupted when stopped. A model's briefing that holds a saved
        secret's value isn't used: the plain one is."""
        when = dt.datetime.fromtimestamp(now).astimezone()
        core, loops, news, machine, refs = self.facts(now, why)
        message = briefing.facts(when, why, core, loops, news, machine)
        brain = getattr(self.host, "brain", None)
        mode = getattr(brain, "mode", "auto")
        backup = bool(getattr(brain, "using_backup", False))
        said_news = frozenset(refs["news"])
        try:
            text, used = self.oneoff.ask(briefing.SYSTEM, message, mode=mode, backup_first=backup, call=call)
            text = briefing.cap(text)
            guard = self._guard()
            if text and not (guard is not None and guard.holds(text)):
                ids = frozenset(i for (t, _), i in zip(loops, refs["ids"], strict=True) if briefing.named(text, t))
                return text, used, {"ids": ids, "news": said_news}
            if text:
                log.warning("proactive: the written briefing held a saved secret: using the plain one")
        except Interrupted:
            raise
        except BrainError as e:
            log.warning("proactive: the briefing call failed, using the plain one: %s", e)
        return (briefing.fallback(when, why, loops, news, machine), "none",
                {"ids": frozenset(refs["ids"][:3]), "news": frozenset(refs["news"][:3])})

    async def brief_now(self) -> Brief:
        """ "What's up": a briefing now, whatever the quiet rules say (the daemon holds its lock). Nothing is
        consumed until the daemon says it (`delivered`), and then only what was waiting when it was
        written. Raises Interrupted on Stop (`stop_requested`)."""
        now = self.clock()
        self._asked = call = self.oneoff.call()
        try:
            await self._thread(self.collect, now)
            items = [x for x in self._ready()]
            gen = self.gen
            text, brain, said = await self._thread(self.compose, now, None, call)
        except asyncio.CancelledError:
            call.stop()
            raise
        finally:
            self._asked = None
        if call.stopped:
            raise Interrupted("cancelled")
        return Brief(text, brain, items, now, gen if gen is not None else -1, frozenset(x["key"] for x in items),
                     said)

    def stop_requested(self) -> None:
        """Stop: the "what's up" being written, if any (the automatic one is left alone)."""
        call = self._asked
        if call is not None:
            call.stop()

    async def delivered(self, b: Brief) -> dict | None:
        """The requested briefing is about to be said (the daemon holds its lock, before any audio): what was
        waiting when it was written leaves the queue (of the reminders, only those it names), the jobs in its
        prompt are marked said, and the day is briefed. Returns what `undelivered` needs, or None if nothing
        could be marked (closed, memory changed): then it isn't said."""
        ids = b.said.get("ids", ())
        with self._lock:
            items = [dict(x) for x in self.queue.items
                     if x["key"] in b.keys and (x["kind"] != "reminder" or x.get("id") in ids)]
        if self._closed:
            return None
        return await self._thread(self.mark, items, b.at, b.gen, True, frozenset(b.said.get("news", ())))

    async def undelivered(self, undo: dict | None) -> None:
        """It wasn't heard after all (Stop or the talk key before a word, a failure): put it all back."""
        if undo and not self._closed:
            await self._thread(self.undo, undo)

    # --- the loop ----------------------------------------------------------------------------------------

    async def run(self) -> None:
        try:
            await self._rounds()
        finally:
            await self.heartbeat.close()          # a beat in progress is stopped and awaited, thread and all

    async def _rounds(self) -> None:
        log.info("proactive: started (briefing %s, interrupts %s)",
                 "on" if self.briefing_on else "off", "on" if self.interrupts_on else "off")
        while not self._closed:
            try:
                wait = await self.step()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - one bad round never stops the loop
                log.exception("proactive: a round failed")
                wait = TICK
            await asyncio.sleep(wait)
