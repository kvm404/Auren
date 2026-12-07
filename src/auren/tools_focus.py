"""The brain's Focus Lock, study-session and where-did-I-leave-off tools (focus.py does the work).

Tools register with tools.tool at import; tools.py imports this module before the memory tools."""

from __future__ import annotations

from .tools import tool  # noqa: F401
