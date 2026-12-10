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


def resolve(target: str) -> str:
    """The item a target names, looked up once (words of a label can name another item the next time): abu's
    ref for it. Open Browser Use's numbers and pins are looked up as before."""
    if using_abu():
        from . import abu
        return abu.resolve(target)
    return target


def new_turn() -> None:
    """The user said something new (abu lets go of the tabs, and a Cancel on the debugging bar is over)."""
    if using_abu():
        from . import abu
        abu.new_turn()


def __getattr__(name: str):
    if using_abu():
        from . import abu
        return getattr(abu, name)
    return getattr(browser, name)
