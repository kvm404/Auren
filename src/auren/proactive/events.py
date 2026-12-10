"""Events worth saying: a herdr job Auren started finished or failed, the battery running low, an Auren
update ready. Polled every POLL_EVERY seconds, cheaply: herdr is asked only when Auren has jobs, and a
command job's screen is read only until its exit is known.

- Jobs: Auren's own job records (herdr-jobs.json, read only) against what was last seen (the proactive
  record's `jobs`). An agent job that was seen working and is now idle or done has finished; a command job
  that was seen running and now shows its exit marker has finished (exit 0) or failed. One already over
  when first seen is told only if it started after the previous poll (or, with none, after the loop
  started): it ran between two polls. One that started earlier was likely waited for and told in the
  reply. An agent job is told only for work Auren gave it (its record's `asked`, newer than the last one
  told, kept in the record's `jobs_told`): the user can go on typing to the agent themselves, and those
  replies are theirs, not news. Each time Auren gives it more work, its finish is told. A herdr-jobs.json that
  can't be read or parsed (it is being rewritten) keeps the previous observation: nothing is forgotten,
  and a poll where herdr or a pane couldn't be read doesn't count as one (`jobs_polled` stays), so a job
  that ran meanwhile is still news next time. A job's name is in its text and in `job`, never in a key:
  keys (the record's `jobs`, an event's key) carry a hash of it, so a name the engine hides (it holds a
  saved secret) isn't written anyway.
- Battery: under LOW percent while discharging, once per discharge (plugging in starts a new one).
- Update: `auren update`'s status says one is available. It is found again on every poll until it has
  been said (the engine sets `update_said` when it is delivered), so a held alert is never lost; a status
  check that fails doesn't make it stale.

Each event is an item for the queue: {"key", "kind", "text", "at"}. The key makes it said once.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Callable

log = logging.getLogger("auren")
POLL_EVERY = 45.0
LOW = 15
EXIT = re.compile(r"AUREN_EXIT=(\d+)")
RECENT_FOR = 24 * 3600          # events kept for the briefing this long
ANSWER_CHARS = 4000             # of a finished agent's last reply, what the summary reads (its end)
SAID_CHARS = 400                # the most of that summary that is said


def read_jobs() -> dict:
    """herdr-jobs.json as it is (never written here: herdr.jobs() would drop closed tabs from it)."""
    from ..hands import herdr
    try:
        text = herdr.STATE.read_text()
    except FileNotFoundError:
        return {}
    data = json.loads(text)                     # ValueError while it is being rewritten: read again next time
    if not isinstance(data, dict):
        raise ValueError("herdr-jobs.json isn't a table of jobs")
    return data


def agent_statuses() -> dict[str, str]:
    """pane id (herdr) or terminal address (the Herdr app) -> the agent's status (idle, working, blocked,
    done). One that isn't running has no agents; one that runs and doesn't answer raises (try again later)."""
    from ..hands import herdr, herdr_app
    out: dict[str, str] = {}
    try:
        out |= {a["pane_id"]: a.get("agent_status", "unknown")
                for a in herdr.herdr("agent", "list", timeout=10)["agents"]}
    except herdr.HerdrError as e:
        if e.code not in ("server_not_running", "not_installed") or not herdr_app.installed():
            raise                              # herdr only, as before: no answer is no answer
    # Auren's own app jobs only, each checked as its own (a new core gives out the same addresses);
    # "unknown" where that can't be read now (the core is down or slow): the job stays as it was.
    records = read_jobs()                      # while it's rewritten this raises: the callers read again later
    mine = {r["pane_id"]: name for name, r in records.items()
            if isinstance(r, dict) and r.get("backend") == "app" and r.get("pane_id")}
    if not mine:
        return out
    if not (herdr_app.installed() and herdr_app.running()):
        return out | dict.fromkeys(mine, "unknown")
    live = {t["address"]: t for t in herdr_app.terminals()}
    if not live and not herdr_app.running():    # it stopped just now: not known, not gone
        return out | dict.fromkeys(mine, "unknown")
    for address, name in mine.items():
        if address not in live:
            continue                                # gone
        try:
            if herdr_app.owned(address, str(name)):
                out[address] = live[address].get("status") or "unknown"
        except herdr.HerdrError:
            out[address] = "unknown"
    return out


def pane_text(pane_id: str) -> str:
    from ..hands import herdr, herdr_app
    if ":" not in pane_id:                     # a Herdr app terminal (t5j), not a herdr pane (w1:p2)
        if not herdr_app.running():            # reading would start its core: read again later
            raise herdr.HerdrError("server_not_running", "the Herdr app's core isn't running")
        name = next((n for n, r in read_jobs().items() if isinstance(r, dict) and r.get("pane_id") == pane_id), "")
        if not herdr_app.owned(pane_id, str(name)):
            return ""                          # another terminal has its address now: nothing of the job's
        return herdr._read(pane_id, 200, "app")
    return herdr.herdr("pane", "read", pane_id, "--source", "recent-unwrapped", "--lines", "200", raw=True,
                       timeout=10)


def power() -> dict:
    from ..profile.collect import power as read
    return read() or {}


def update_status() -> dict:
    from .. import update
    return update.status()


def item(key: str, kind: str, text: str, at: float, **extra) -> dict:
    return {"key": key, "kind": kind, "text": text, "at": at, **extra}


class Events:
    def __init__(self, jobs: Callable[[], dict] = read_jobs, statuses: Callable[[], dict] = agent_statuses,
                 screen: Callable[[str], str] = pane_text, battery: Callable[[], dict] = power,
                 update: Callable[[], dict] = update_status, since: float = 0.0,
                 summarize: Callable[[str, str], str] | None = None):
        self.jobs, self.statuses, self.screen = jobs, statuses, screen
        self.summarize = summarize              # (task, the agent's answer) -> what to say of it (a one-off call)
        self.battery, self.update = battery, update
        self.since = since                      # when the loop started: a job started after it is news
        self._failing: set[str] = set()

    def _soft(self, name: str, fn, default):
        try:
            got = fn()
        except Exception as e:  # noqa: BLE001 - a missing herdr or battery is normal
            if name not in self._failing:
                self._failing.add(name)
                log.info("proactive: %s unavailable: %s", name, e)
            return default
        self._failing.discard(name)
        return got

    def poll(self, state: dict, now: float) -> list[dict]:
        """New events since the last poll (the record is brought up to date)."""
        out = self._jobs(state, now) + self._battery(state, now) + self._update(state, now)
        recent = [r for r in state.get("recent", []) if now - r.get("at", 0) < RECENT_FOR]
        known = {r.get("key") for r in recent}
        state["recent"] = (recent + [{**e, "said": False} for e in out if e["key"] not in known])[-30:]
        return out

    # --- jobs -----------------------------------------------------------------------------------------

    def _jobs(self, state: dict, now: float) -> list[dict]:
        records = self._soft("herdr jobs", self.jobs, None)
        if not isinstance(records, dict):
            return []                             # unreadable now: keep what was seen
        seen: dict = state.setdefault("jobs", {})
        told: dict = state.setdefault("jobs_told", {})
        since = state.get("jobs_polled") or self.since
        keys = {_key(name, rec): (name, rec) for name, rec in records.items() if isinstance(rec, dict)}
        for k in [k for k in seen if k not in keys]:
            del seen[k]                           # closed, or a new job took the name
        for k in [k for k in told if k not in keys]:
            del told[k]
        out: list[dict] = []
        if self._job_events(keys, seen, told, since, now, out):
            state["jobs_polled"] = now            # every job was read: the next poll looks from here
        return out

    def _job_events(self, keys: dict, seen: dict, told: dict, since: float, now: float, out: list[dict]) -> bool:
        """What finished, into `out`. False if herdr or a pane couldn't be read (try again next time)."""
        statuses = None
        whole = True
        for key, (name, rec) in keys.items():
            before = seen.get(key)
            new = before is None and _started(rec) > since      # began and ended between two polls
            if rec.get("kind"):
                if statuses is None:
                    statuses = self._soft("herdr agents", self.statuses, None)
                    if statuses is None:
                        return False              # herdr isn't answering: try again next time
                now_is = statuses.get(rec.get("pane_id", ""))
                if now_is == "unknown" and rec.get("backend") == "app":
                    whole = False                 # the Herdr app couldn't say now: as it was, read again next time
                    continue
                if now_is is None:
                    seen.pop(key, None)           # the agent is gone (its tab was closed)
                    continue
                if (before == "working" or new) and now_is in ("idle", "done"):
                    seen[key] = "idle"
                    asked = _num(rec.get("asked"))
                    if asked <= told.get(key, 0):
                        continue                  # the user's own follow-up, or work already told
                    told[key] = asked             # once per piece of work Auren gave it (prompt_agent)
                    said = f"{_who(name, rec)} has finished."
                    if answer := self._answer(rec):
                        said += " " + answer
                    out.append(item(f"job:{key}:{now:.0f}", "job", said, now, job=name))
                else:
                    seen[key] = "working" if now_is in ("working", "blocked") else "idle"
            elif before not in ("finished", "failed"):
                text = self._soft("herdr screen", lambda r=rec: self.screen(r.get("pane_id", "")), None)
                if text is None:
                    whole = False
                    continue
                m = list(EXIT.finditer(text))
                if not m:
                    seen[key] = "running"
                    continue
                code = int(m[-1].group(1))
                seen[key] = "finished" if code == 0 else "failed"
                if before == "running" or new:
                    said = (f"The {name} command has finished." if code == 0 else
                            f"The {name} command failed, with exit code {code}.")
                    out.append(item(f"job:{key}", "job", said, now, job=name, failed=code != 0))
        return whole

    def _answer(self, rec: dict) -> str:
        """What a finished agent found, in a sentence or two: its last reply on screen, put in spoken words by
        `summarize`. Empty when there is no summarizer, the screen can't be read or the call fails: then
        only that it finished is said (asking it is still there: read_agent)."""
        if self.summarize is None:
            return ""
        from ..hands import herdr
        screen = self._soft("herdr screen", lambda: self.screen(rec.get("pane_id", "")), None)
        if not screen:
            return ""
        task = str(rec.get("task") or "")
        reply = herdr.reply_after(screen, task)[-ANSWER_CHARS:]
        if not reply.strip():
            return ""
        try:
            return " ".join(self.summarize(task, reply).split())[:SAID_CHARS]
        except Exception as e:  # noqa: BLE001 - a failed summary leaves "has finished"
            log.info("proactive: couldn't sum up a finished job (%s)", type(e).__name__)
            return ""

    # --- battery and update ------------------------------------------------------------------------

    def _battery(self, state: dict, now: float) -> list[dict]:
        p = self._soft("battery", self.battery, {})
        pct, status = p.get("battery_percent"), str(p.get("battery_status", ""))
        if pct is None:
            return []
        if status.lower() != "discharging":
            state["battery_warned"] = False         # charging: the next discharge can warn again
            return []
        if pct < LOW and not state.get("battery_warned"):
            state["battery_warned"] = True
            return [item("battery", "battery", f"Your battery is at {pct} percent.", now, percent=pct)]
        return []

    def _update(self, state: dict, now: float) -> list[dict]:
        s = self._soft("update status", self.update, {})
        if s.get("state") != "available":
            return []
        latest = s.get("latest") or {}
        version = str(latest.get("tag") or latest.get("short") or latest.get("commit") or "")
        if not version or state.get("update_said") == version:
            return []
        return [item(f"update:{version}", "update", "An Auren update is ready to install.", now, version=version)]

    # --- what is no longer true ----------------------------------------------------------------------

    def stale(self, it: dict) -> bool:
        """An item that isn't worth saying any more: the battery is charging again, the update is gone."""
        if it.get("kind") == "battery":
            p = self._soft("battery", self.battery, None)
            status = str(p.get("battery_status", "")).lower() if isinstance(p, dict) else ""
            return status not in ("", "discharging")    # a failed read isn't news that it is charging
        if it.get("kind") == "update":
            s = self._soft("update status", self.update, None)
            return isinstance(s, dict) and s.get("state") in ("current", "done")
        return False


def _key(name: str, rec: dict) -> str:
    """A job's key: a hash of its name and when it started (the name itself is never in a key)."""
    return hashlib.sha256(f"{name}@{rec.get('started', 0)}".encode()).hexdigest()[:12]


def _num(value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _started(rec: dict) -> float:
    return _num(rec.get("started"))


def _who(name: str, rec: dict) -> str:
    kind = str(rec.get("kind") or "").capitalize()
    return f"The {kind} job {name}" if kind else f"The job {name}"


def failed_services(runner=None) -> list[str]:
    """The user's systemd services that have failed (for the briefing). Empty when it can't be told."""
    from .quiet import run
    runner = runner or run
    try:
        code, out = runner(["systemctl", "--user", "list-units", "--type=service", "--state=failed",
                            "--no-legend", "--plain"])
    except Exception:  # noqa: BLE001
        return []
    if code != 0:
        return []
    return [line.split()[0].removesuffix(".service") for line in out.splitlines() if line.strip()]
