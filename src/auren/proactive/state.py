"""The proactive record: `.proactive.json` in the memory folder (so a wipe removes it with the rest).

It holds only what makes each thing said once: which reminders have fired, which job states were seen,
whether the battery warning was given this discharge, which update was mentioned, when the last briefing
was and when the user was last seen, how many heartbeat remarks were said today, and what is waiting
to be said. Everything else comes from the
memory files themselves, so the record can be deleted at any time.

It is written atomically, holding memory.LOCK, and only while memory is on and in the generation it was
read in: after memory is turned off nothing is written, and after a wipe the old record isn't put back.
"""

from __future__ import annotations

import json
import logging

from .. import memory

log = logging.getLogger("auren")
NAME = ".proactive.json"


def path():
    return memory.ROOT / NAME


def fresh() -> dict:
    return {"fired": {}, "jobs": {}, "jobs_told": {}, "battery_warned": False, "update_said": "", "briefed_day": "",
            "briefed_at": None, "last_present": None, "pending": [], "recent": [], "jobs_polled": None,
            "heartbeat": {}}


def load() -> tuple[dict, int]:
    """The record and the memory generation it belongs to. A missing or broken file is a fresh record."""
    with memory.LOCK:
        gen = memory.generation()
        data = fresh()
        if not memory.enabled():
            return data, gen
        try:
            got = json.loads(path().read_text(encoding="utf-8"))
        except FileNotFoundError:
            return data, gen
        except (OSError, ValueError) as e:
            log.warning("proactive: %s unreadable, starting afresh: %s", NAME, e)
            return data, gen
        if isinstance(got, dict):
            for k, v in got.items():
                if k in data and (data[k] is None or isinstance(v, type(data[k]))):
                    data[k] = v
        return data, gen


def save(data: dict, gen: int) -> bool:
    """Write the record. False (nothing written) when memory is off or was wiped or switched since `gen`."""
    from ..config import _private
    from ..memory.store import _write_text
    with memory.LOCK:
        if not memory.enabled() or memory.generation() != gen:
            return False
        _private(memory.ROOT)
        _write_text(path(), json.dumps(data, ensure_ascii=False, indent=1))
        return True
