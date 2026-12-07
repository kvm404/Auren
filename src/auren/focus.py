"""Focus Lock: a timed session that locks chosen phone apps (and desktop windows), with a grace bank.

The PC owns the clock and the bank ($XDG_STATE_HOME/auren/focus.json); the phone enforces what it's told
(`focus.state`) and reports back. docs/plans/focus-and-phone.md has the rules and the protocol."""

from __future__ import annotations

from .phone_server import ON_CONNECT, handles  # noqa: F401
