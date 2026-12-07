"""The brain's phone tools beyond its screen: send, notifications, ring, clipboard, photos, mirror
(phone_features.py does the work). Tools register with tools.tool at import; tools.py imports this module
before the memory tools."""

from __future__ import annotations

from .tools import tool  # noqa: F401
