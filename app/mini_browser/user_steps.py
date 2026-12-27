"""How the agent tells the user to act in the Mini Browser, in the words of
the edition this process serves (``app.edition``).

The browser edition shows each chat's browser in the chat's browser panel:
the user takes control of a tab there and presses Hand back. The terminal
edition has no live view: the browser is a window on the user's desktop, and
the user takes control of a tab in the Browser screen (Ctrl+X b, then t) and
hands it back with t. The edition is fixed per process, so every text built
from these stays the same for the whole run.
"""

from __future__ import annotations

from app import edition


def _terminal() -> bool:
    """Whether this process serves the terminal edition. Never raises: a
    broken edition value must not break the browser's messages."""
    try:
        return edition.is_terminal()
    except ValueError:
        return False


def do_in_tab(step: str) -> str:
    """Completes "tell the user to ...": do ``step`` in the agent's tab, then
    give the tab back. E.g. ``do_in_tab("solve it")``."""
    if _terminal():
        return (
            "take control of your tab in the Browser screen (Ctrl+X b, then t), "
            f"{step} in the browser window on their desktop and press t to hand "
            "it back"
        )
    return f"{step} in this chat's browser panel and press Hand back"


def install_chromium_from() -> str:
    """Completes "Install it ...": where the user installs Chromium."""
    if _terminal():
        return "from the Browser screen (Ctrl+X b, then i)"
    return "from a chat's browser panel"


def close_a_browser() -> str:
    """Completes "Wait for one of them to finish, or ...": free a browser.

    The terminal's Browser screen has no close key: closing a browser's
    desktop window closes that browser."""
    if _terminal():
        return "close one of their windows on the user's desktop"
    return "close a browser from its chat's browser panel"


def viewing_tab_in() -> str:
    """Completes "while the user is viewing it ...": where a tab is viewed."""
    if _terminal():
        return "(shown with Enter in the Browser screen, Ctrl+X b)"
    return "in this chat's browser panel"


def add_login() -> str:
    """Completes "ask the user to ...": save a login, or sign in themselves."""
    if _terminal():
        return (
            "add one in Settings > Credentials, or to sign in themselves in the "
            "browser window on their desktop after taking control of your tab "
            "in the Browser screen (Ctrl+X b, then t)"
        )
    return (
        "add one under Passwords in the browser panel, or to sign in "
        "themselves in the live view"
    )
