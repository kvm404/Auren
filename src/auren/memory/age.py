"""Ageing (decision 0004): a fact in core.md unused and unmentioned for 90 days leaves the core (it isn't put
in the prompt) and stays in core.md, searchable. Nothing is deleted.

Used is the latest of its `saved` and `used` dates. `used` moves on whenever memory_search returns the fact
(Store.touch), and whenever extraction finds it mentioned, updates it or sees it said again; so a fact that
comes back into use is back in the core. Pinned facts never age, nor does a line written by hand with no date.
memory.extract false doesn't stop ageing (only search then marks a fact used). A date may carry a time
(`2026-11-29T09:00:00`, what extraction writes); its day is what counts.
"""

from __future__ import annotations

import datetime

from .store import Fact

DAYS = 90


def last_used(fact: Fact) -> datetime.date | None:
    """The latest of its saved and used dates; None if it has neither (or they can't be read)."""
    got = []
    for key in ("saved", "used"):
        try:
            got.append(datetime.date.fromisoformat(fact.fields.get(key, "")[:10]))     # a date, or a time
        except ValueError:
            pass
    return max(got) if got else None


def stale(fact: Fact, today: datetime.date | None = None) -> bool:
    """Out of the core: not pinned, and unused for DAYS days."""
    if fact.pinned:
        return False
    used = last_used(fact)
    return used is not None and ((today or datetime.date.today()) - used).days >= DAYS


def fresh(facts: list[Fact], today: datetime.date | None = None) -> list[Fact]:
    """The facts that haven't aged out of the core."""
    return [f for f in facts if not stale(f, today)]
