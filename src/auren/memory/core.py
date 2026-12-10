"""The core: what is always in the prompt, read from core.md and kept within a token budget.

Pinned facts come first, then the others, most recently used or saved first, until the budget is
spent. A fact unused for 90 days has aged out (age.py). What doesn't fit, or aged out, stays in core.md
and can still be found with memory_search. A fact that holds a secret's value (copied into core.md by hand, say) is left out. The secrets and the core are read holding
the files' lock shared (store.reading), so a secret saved meanwhile isn't missed, and nothing is read if
memory is off by then, or was switched or wiped since the request began (its generation, `gen`).
"""

from __future__ import annotations

from . import age
from .store import Fact, Store, reading

BUDGET = 500            # tokens


def tokens(text: str) -> int:
    """A cheap estimate: about four characters a token for English."""
    return (len(text) + 3) // 4


def picked(store: Store, budget: int = BUDGET, gen: int | None = None) -> list[Fact] | None:
    """The core's facts; None if memory is off, or its generation isn't `gen` (when given)."""
    from .. import memory
    if not memory.enabled():
        return None
    if not store.root.is_dir():     # nothing saved (or wiped since `gen`): no lock, nothing made
        return [] if gen is None or memory.generation() == gen else None
    with reading(store.root):
        if not memory.enabled() or (gen is not None and memory.generation() != gen):
            return None
        guard = store.guard()
        facts = age.fresh([f for f in store.facts(["core.md"]) if not guard.holds(f.text)])
    pinned = [f for f in facts if f.pinned]
    rest = sorted((f for f in facts if not f.pinned),
                  key=lambda f: f.fields.get("used") or f.fields.get("saved") or "", reverse=True)
    out, spent = [], 0
    for f in pinned + rest:
        cost = tokens(f"- {f.text}\n")
        if spent + cost > budget:
            if f.pinned:
                continue        # a long pinned fact doesn't push out the shorter ones after it
            break
        out.append(f)
        spent += cost
    return out


def render(store: Store, budget: int = BUDGET, gen: int | None = None) -> str | None:
    """The core as it goes in a message; None if memory is off (picked)."""
    facts = picked(store, budget, gen)
    return None if facts is None else "\n".join(f"- {f.text}" for f in facts)
