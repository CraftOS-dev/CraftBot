"""Keep each running Agent App's ``thumbnail.png`` current.

The thumbnail is a screenshot of the app's live view, saved in the app's own
folder (the file the marketplace also reads as the app's preview). While an
app runs, it is captured again when it has none, when anything that shapes
the app changed after it was taken (new code, a new build), and once a day so
it follows the app's data.

A capture sees the app the way a visitor who is not signed in does: CraftBot
holds none of the app's own sign-ins, which stay in the person's browser. When
the loaded view is not the app's content (a sign-in form, or a screen with
almost nothing on it: a sign-in chooser, a first-time setup step, a blank
page), nothing is saved and the current thumbnail stays.

Captures run one at a time, in a headless Chromium child process (the same
Playwright as the Mini Browser and the PDF converter), so CraftBot's event
loop never waits on a browser. Fail-silent: a thumbnail must never get in the
way of the app.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Iterable, Literal, Optional
from urllib.parse import urlsplit

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    import logging

    logger = logging.getLogger(__name__)

FILENAME = "thumbnail.png"
# At most one capture per app in this window. An app that changes again
# inside it (being rebuilt) is looked at again when the window ends.
MIN_INTERVAL_S = 5 * 60
# A thumbnail older than this is retaken while the app runs.
MAX_AGE_S = 24 * 60 * 60
# A view with less than this on screen, and no large picture, is not the
# app's content. Measured: sign-in and setup screens show 60-180 characters
# and 4-8 controls; an app's own pages show thousands and dozens.
MIN_TEXT = 400
MIN_CONTROLS = 12
# Folders that never change what the app looks like: data, logs, runtime
# state, dependencies, references (some are also too large to walk).
_SKIP_DIRS = frozenset(
    {
        "node_modules",
        "pb_data",
        "data",
        ".a2app",
        ".git",
        "logs",
        "backups",
        "__pycache__",
        ".cache",
        "reference",
    }
)
# Inside the framework's runtime folder, only the built UI it serves counts.
_BUILT_UI = (".a2app", "public")
_WALK_LIMIT = 20_000

Outcome = Literal["saved", "no-content", "failed"]

_last_attempt: dict[str, float] = {}
# When a capture last finished with an answer (saved, or no content to save).
_checked: dict[str, float] = {}
_failed: set[str] = set()
_in_flight: set[str] = set()
_rechecks: dict[str, asyncio.TimerHandle] = {}
_one_at_a_time: Optional[asyncio.Semaphore] = None

_CHILD = r"""
import json, sys, time
cfg = json.load(open(sys.argv[1], encoding="utf-8"))
from playwright.sync_api import Error, sync_playwright

# What is on screen: visible text, visible controls, large pictures, and
# whether a password field is showing.
MEASURE = r'''() => {
  const vw = innerWidth, vh = innerHeight;
  const shown = el => {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2 || r.bottom < 0 || r.right < 0 || r.top > vh || r.left > vw) return null;
    const s = getComputedStyle(el);
    if (s.visibility === 'hidden' || s.display === 'none' || Number(s.opacity) === 0) return null;
    return r;
  };
  const controls = [...document.querySelectorAll('button,a[href],input:not([type=hidden]),select,textarea,[role=button],[role=tab],[role=link],[role=menuitem]')].filter(shown).length;
  const media = [...document.querySelectorAll('img,canvas,svg,video')].map(shown).filter(r => r && r.width >= 200 && r.height >= 150).length;
  const password = [...document.querySelectorAll('input[type=password]')].filter(shown).length;
  return { text: (document.body.innerText || '').replace(/\s+/g, ' ').trim().length, controls, media, password };
}'''

with sync_playwright() as p:
    browser = p.chromium.launch()
    try:
        page = browser.new_page(viewport={"width": 1440, "height": 810}, device_scale_factor=1.5)
        deadline = time.monotonic() + 30
        while True:
            try:
                page.goto(cfg["url"], wait_until="load", timeout=30000)
                break
            except Error:
                # An app that has just started may not answer yet.
                if time.monotonic() > deadline:
                    raise
                time.sleep(2)
        # Live data and entrance animations settle after load.
        page.wait_for_timeout(cfg["settle_ms"])
        shown = page.evaluate(MEASURE)
        page.screenshot(path=cfg["output"], type="png")
        print(json.dumps({"shown": shown}))
    finally:
        browser.close()
"""


def _local_view_url(row: dict) -> Optional[str]:
    """The running local app's own view address, or None (remote, separate view)."""
    if (
        row.get("status") != "running"
        or row.get("connection")
        or row.get("separateView")
    ):
        return None
    url = row.get("url")
    if not isinstance(url, str):
        return None
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"127.0.0.1", "localhost"}
        or not parsed.port
    ):
        return None
    return url


def shows_content(shown: dict) -> bool:
    """Whether a loaded view is the app's content. A sign-in form, or a screen
    with almost nothing on it (a sign-in chooser, a first-time setup step, a
    blank page), is not what the app looks like in use."""
    if shown.get("password", 0) > 0:
        return False
    return (
        shown.get("text", 0) >= MIN_TEXT
        or shown.get("controls", 0) >= MIN_CONTROLS
        or shown.get("media", 0) > 0
    )


def _changed_after(root: Path, moment: float) -> bool:
    """True when anything that shapes the app (its code, its built UI; not its
    data, logs or dependencies) was modified after ``moment``. Stops at the
    first newer file."""
    stack = [root, root.joinpath(*_BUILT_UI)]
    seen = 0
    while stack:
        try:
            with os.scandir(stack.pop()) as entries:
                for entry in entries:
                    seen += 1
                    if seen > _WALK_LIMIT:
                        return False
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name not in _SKIP_DIRS:
                            stack.append(Path(entry.path))
                    elif not entry.name.startswith(FILENAME):
                        if entry.stat(follow_symlinks=False).st_mtime > moment:
                            return True
        except OSError:
            continue
    return False


def needs_capture(path: str, checked: float = 0.0, now: Optional[float] = None) -> bool:
    """Missing, older than a day, or older than the app's latest change.

    ``checked`` is when a capture last found nothing to save: the app is not
    looked at again until it changes after that, or a day passes.
    """
    try:
        taken = (Path(path) / FILENAME).stat().st_mtime
    except OSError:
        taken = 0.0
    taken = max(taken, checked)
    if taken == 0.0:
        return True
    now = time.time() if now is None else now
    if now - taken > MAX_AGE_S:
        return True
    return _changed_after(Path(path), taken)


async def capture(path: str, url: str, settle_ms: int = 3000) -> Outcome:
    """Screenshot ``url`` into ``<path>/thumbnail.png`` when it shows the app's
    content. ``saved``; ``no-content`` (the current thumbnail stays); or
    ``failed`` (the app did not load, or no browser)."""
    target = Path(path) / FILENAME
    started = time.time()
    work = await asyncio.to_thread(tempfile.mkdtemp, prefix="craftbot-thumb-")
    output = os.path.join(work, FILENAME)
    cfg_path = os.path.join(work, "cfg.json")
    try:
        await asyncio.to_thread(
            Path(cfg_path).write_text,
            json.dumps({"url": url, "output": output, "settle_ms": settle_ms}),
            "utf-8",
        )
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            _CHILD,
            cfg_path,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **(
                {"creationflags": subprocess.CREATE_NO_WINDOW}
                if os.name == "nt"
                else {}
            ),
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=90)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            logger.debug(f"[AGENT_APP] thumbnail capture timed out: {path}")
            return "failed"
        try:
            shown = json.loads(
                stdout.decode("utf-8", "replace").strip().splitlines()[-1]
            )["shown"]
        except (ValueError, IndexError, KeyError, TypeError):
            detail = stderr.decode("utf-8", "replace").strip()[-300:]
            logger.debug(f"[AGENT_APP] thumbnail capture failed for {path}: {detail}")
            return "failed"
        if not shows_content(shown):
            logger.debug(
                f"[AGENT_APP] thumbnail kept for {path}: the view shows no content {shown}"
            )
            return "no-content"
        await asyncio.to_thread(_save, output, target, started)
        return "saved"
    except Exception as exc:  # a thumbnail must never break anything
        logger.debug(f"[AGENT_APP] thumbnail capture failed for {path}: {exc}")
        return "failed"
    finally:
        await asyncio.to_thread(_cleanup, work)


def _save(output: str, target: Path, taken: float) -> None:
    """Replace the thumbnail in one step, so a reader never sees a half-written
    file. It is dated when the page was loaded: a change made while the
    capture ran is newer, so the app is captured again."""
    import shutil

    staged = target.with_name(FILENAME + ".tmp")
    shutil.copyfile(output, staged)
    os.utime(staged, (taken, taken))
    os.replace(staged, target)


def _cleanup(work: str) -> None:
    import shutil

    shutil.rmtree(work, ignore_errors=True)


def _recheck(path: str, republish: Callable[[], object]) -> None:
    _rechecks.pop(path, None)
    try:
        republish()
    except Exception:
        pass


async def _refresh(rows: list[dict], republish: Optional[Callable[[], object]]) -> None:
    global _one_at_a_time
    if _one_at_a_time is None:
        _one_at_a_time = asyncio.Semaphore(1)
    saved = False
    for row in rows:
        path, url = row.get("path"), _local_view_url(row)
        if (
            not isinstance(path, str)
            or not url
            or path in _in_flight
            or path in _rechecks
        ):
            continue
        _in_flight.add(path)
        try:
            try:
                due = await asyncio.to_thread(
                    needs_capture, path, _checked.get(path, 0.0)
                )
            except Exception:
                continue
            if not due:
                continue
            wait = _last_attempt.get(path, 0.0) + MIN_INTERVAL_S - time.time()
            if wait > 0:
                # Changed again soon after the last capture: look again when
                # the window ends (not after a failure, which waits for the
                # next refresh of the app list instead of retrying on a timer).
                if republish is not None and path not in _failed:
                    _rechecks[path] = asyncio.get_running_loop().call_later(
                        wait, _recheck, path, republish
                    )
                continue
            async with _one_at_a_time:
                started = time.time()
                _last_attempt[path] = started
                outcome = await capture(path, url)
            if outcome == "failed":
                _failed.add(path)
                continue
            _failed.discard(path)
            _checked[path] = started
            saved = saved or outcome == "saved"
        finally:
            _in_flight.discard(path)
    if saved and republish is not None:
        try:
            republish()
        except Exception:
            pass


def keep_current(
    rows: Iterable[dict], republish: Optional[Callable[[], object]] = None
) -> None:
    """Schedule captures for the running apps that need one; returns at once.

    ``republish`` re-sends the app list: after a thumbnail was saved (so the
    gallery shows it), and to look again at an app that changed while it
    could not be captured yet.
    """
    try:
        asyncio.get_running_loop().create_task(_refresh(list(rows), republish))
    except RuntimeError:
        pass  # no running loop: nothing to schedule
