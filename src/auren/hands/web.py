"""Which backend the browser tools run on: Open Browser Use (browser.py), or abu (abu.py) when config.toml
says browser.use = "abu" (the team's trial; the setting is hidden until abu's extension is published).

tools.py calls web.<name>. Both modules have the same functions and raise browser.BrowserError, so the
confirmations and the message judge work the same on either. Read on every call: a change to config.toml
takes effect at the next tool call.
"""

from __future__ import annotations

from . import browser
from .browser import RISKY_CLICK, BrowserError  # noqa: F401 - the same on both backends


def using_abu() -> bool:
    from ..settings import current
    return current().get("browser.use") == "abu"


def __getattr__(name: str):
    if using_abu():
        from . import abu
        return getattr(abu, name)
    return getattr(browser, name)
