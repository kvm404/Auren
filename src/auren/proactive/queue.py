"""What waits to be said, and how it becomes one short utterance.

Items wait while Auren keeps quiet (quiet.py) and while it is busy: listening, thinking, speaking,
answering, waiting on a yes or no, or with the talk key held. Each has a key, so the same thing is queued
once. When the way is clear, what is waiting is said at once: one item as it is, several as "A few
things." and up to MAX_SAID of them, reminders first. Only the items an utterance names are delivered by
it; the ones it only counts stay queued.
"""

from __future__ import annotations

MAX_SAID = 4
ORDER = {"reminder": 0, "job": 1, "battery": 2, "update": 3}
COUNTS = {2: "Two things.", 3: "Three things."}


class Queue:
    def __init__(self, items: list[dict] | None = None):
        self.items: list[dict] = list(items or [])

    def __len__(self) -> int:
        return len(self.items)

    def __bool__(self) -> bool:
        return bool(self.items)

    def add(self, it: dict) -> bool:
        """Queue it, unless the same key is already waiting. True if it was added."""
        if any(x["key"] == it["key"] for x in self.items):
            return False
        self.items.append(it)
        return True

    def drop(self, keep) -> list[dict]:
        """Remove the items `keep(item)` is false for; returns what was removed."""
        gone = [x for x in self.items if not keep(x)]
        self.items = [x for x in self.items if keep(x)]
        return gone

    def kinds(self) -> list[str]:
        return [x["kind"] for x in self.items]

    def take(self, keys: set[str]) -> None:
        """They were said: remove them."""
        self.items = [x for x in self.items if x["key"] not in keys]


def ordered(items: list[dict]) -> list[dict]:
    return sorted(items, key=lambda x: (ORDER.get(x["kind"], 9), x.get("at", 0)))


def merge(items: list[dict]) -> tuple[str, list[dict]]:
    """One short utterance for what is waiting (briefings are composed elsewhere), and the items it names:
    only those are delivered by it. Past MAX_SAID the rest are counted ("And one more.") and stay queued,
    to be said next."""
    named = [x for x in ordered(items) if x.get("text", "").strip()]
    said = [x["text"].strip() for x in named]
    if not said:
        return "", []
    if len(said) == 1:
        return said[0], named
    head = COUNTS.get(len(said), "A few things.")
    rest = len(said) - MAX_SAID
    text = " ".join([head, *said[:MAX_SAID]])
    if rest > 0:
        text += f" And {rest} more." if rest > 1 else " And one more."
    return text, named[:MAX_SAID]
