"""An Agent App's thumbnail: its registry row links it, the route serves only
registered app folders, and a running app's thumbnail is kept current without
ever saving a sign-in or setup screen."""

import asyncio
import json
import os
import time
from urllib.parse import parse_qs, urlsplit

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from app.agent_app import thumbnails
from app.agent_app.framework import _add_marketplace_sources
from app.ui_layer.adapters.browser_adapter import BrowserAdapter

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


def _app(root, app_id, thumbnail=True):
    root.mkdir()
    (root / "manifest.json").write_text(json.dumps({"id": app_id}), encoding="utf-8")
    if thumbnail:
        (root / "thumbnail.png").write_bytes(PNG)
    return {"path": str(root), "id": app_id, "status": "running"}


def test_registry_row_links_the_thumbnail_with_its_version(tmp_path):
    row = _app(tmp_path / "notes", "abc123")
    _add_marketplace_sources([row])
    url = urlsplit(row["thumbnail"])
    query = parse_qs(url.query)
    assert url.path == "/api/agent-app/thumbnail"
    assert query["path"] == [str(tmp_path / "notes")]
    assert query["id"] == ["abc123"]
    assert query["v"][0].isdigit()


def test_rows_without_a_thumbnail_or_folder_get_none(tmp_path):
    plain = _app(tmp_path / "plain", "p1", thumbnail=False)
    missing = {"path": str(tmp_path / "gone"), "id": "g1", "status": "missing"}
    _add_marketplace_sources([plain, missing])
    assert "thumbnail" not in plain
    assert "thumbnail" not in missing


def test_route_serves_only_registered_app_folders(tmp_path):
    registered = _app(tmp_path / "shop", "shop1")
    other = _app(tmp_path / "other", "other1")

    class Adapter:
        _framework_app_folders = {(registered["path"], registered["id"])}

    async def run():
        app = web.Application()
        app.router.add_get(
            "/api/agent-app/thumbnail",
            lambda request: BrowserAdapter._agent_app_thumbnail_handler(
                Adapter(), request
            ),
        )
        async with TestClient(TestServer(app)) as client:
            ok = await client.get(
                "/api/agent-app/thumbnail",
                params={"path": registered["path"], "id": registered["id"]},
            )
            assert ok.status == 200
            assert ok.headers["Content-Type"] == "image/png"
            assert await ok.read() == PNG
            for params in (
                {"path": registered["path"], "id": "wrong"},
                {"path": other["path"], "id": other["id"]},
                {"path": registered["path"] + "/../other", "id": registered["id"]},
                {},
            ):
                response = await client.get("/api/agent-app/thumbnail", params=params)
                assert response.status == 404, params

    asyncio.run(run())


# ------------------------------------------------------------ keeping current

HOUR = 60 * 60


def _age(path, seconds_ago):
    moment = time.time() - seconds_ago
    os.utime(path, (moment, moment))


def _built_app(root):
    """An app folder with code, built UI, data and runtime logs, all old."""
    files = [
        "manifest.json",
        "frontend/src/App.tsx",
        ".a2app/public/index.html",
        ".a2app/serve.log",
        "data/records.json",
        "pb/pb_data/data.db",
        "logs/today.log",
        "frontend/node_modules/x/index.js",
    ]
    for name in files:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")
        _age(path, 2 * HOUR)
    thumb = root / "thumbnail.png"
    thumb.write_bytes(PNG)
    _age(thumb, HOUR)
    return thumb


def test_sign_in_and_setup_screens_are_not_content():
    # Measured on real apps: a sign-in chooser, a setup step, two sign-in forms.
    assert not thumbnails.shows_content(
        {"text": 82, "controls": 4, "media": 0, "password": 0}
    )
    assert not thumbnails.shows_content(
        {"text": 175, "controls": 8, "media": 0, "password": 0}
    )
    assert not thumbnails.shows_content(
        {"text": 59, "controls": 5, "media": 0, "password": 1}
    )
    # A full sign-in page with plenty on it is still a sign-in page.
    assert not thumbnails.shows_content(
        {"text": 3000, "controls": 40, "media": 1, "password": 1}
    )
    # The app's own pages.
    assert thumbnails.shows_content(
        {"text": 5074, "controls": 36, "media": 1, "password": 0}
    )
    assert thumbnails.shows_content(
        {"text": 120, "controls": 3, "media": 1, "password": 0}
    )


def test_only_a_running_local_view_is_captured():
    view = {"status": "running", "url": "http://127.0.0.1:3115/"}
    assert thumbnails._local_view_url(view) == "http://127.0.0.1:3115/"
    assert thumbnails._local_view_url({**view, "status": "stopped"}) is None
    assert (
        thumbnails._local_view_url({**view, "connection": {"kind": "remote"}}) is None
    )
    assert thumbnails._local_view_url({**view, "separateView": True}) is None
    assert thumbnails._local_view_url({**view, "url": "https://example.com/"}) is None
    assert thumbnails._local_view_url({**view, "url": None}) is None


def test_a_missing_or_day_old_thumbnail_is_retaken(tmp_path):
    assert thumbnails.needs_capture(str(tmp_path))
    thumb = _built_app(tmp_path)
    assert not thumbnails.needs_capture(str(tmp_path))
    _age(thumb, 25 * HOUR)
    for path in tmp_path.rglob("*"):
        if path.is_file() and path != thumb:
            _age(path, 26 * HOUR)
    assert thumbnails.needs_capture(str(tmp_path))


@pytest.mark.parametrize(
    "changed", ["frontend/src/App.tsx", ".a2app/public/index.html", "manifest.json"]
)
def test_a_change_to_the_app_or_its_built_ui_is_retaken(tmp_path, changed):
    _built_app(tmp_path)
    (tmp_path / changed).write_text("new", encoding="utf-8")
    assert thumbnails.needs_capture(str(tmp_path))


@pytest.mark.parametrize(
    "changed",
    [
        "data/records.json",
        "pb/pb_data/data.db",
        "logs/today.log",
        ".a2app/serve.log",
        "frontend/node_modules/x/index.js",
    ],
)
def test_data_logs_and_dependencies_do_not_count_as_a_change(tmp_path, changed):
    _built_app(tmp_path)
    (tmp_path / changed).write_text("new", encoding="utf-8")
    assert not thumbnails.needs_capture(str(tmp_path))


def test_a_view_with_no_content_is_not_looked_at_again_until_the_app_changes(tmp_path):
    thumb = _built_app(tmp_path)
    _age(thumb, 25 * HOUR)
    checked = time.time()
    assert not thumbnails.needs_capture(str(tmp_path), checked)
    (tmp_path / "frontend/src/App.tsx").write_text("new", encoding="utf-8")
    assert thumbnails.needs_capture(str(tmp_path), checked - 1)


@pytest.fixture
def fresh_state(monkeypatch):
    for name, value in (
        ("_last_attempt", {}),
        ("_checked", {}),
        ("_failed", set()),
        ("_in_flight", set()),
        ("_rechecks", {}),
        ("_one_at_a_time", None),
    ):
        monkeypatch.setattr(thumbnails, name, value)


def _running(path):
    return {"path": str(path), "status": "running", "url": "http://127.0.0.1:3999/"}


def test_a_saved_thumbnail_republishes_the_list(tmp_path, monkeypatch, fresh_state):
    calls, republished = [], []

    async def capture(path, url):
        calls.append((path, url))
        return "saved"

    monkeypatch.setattr(thumbnails, "capture", capture)
    asyncio.run(
        thumbnails._refresh(
            [_running(tmp_path), {**_running(tmp_path / "x"), "status": "stopped"}],
            lambda: republished.append(1),
        )
    )
    assert calls == [(str(tmp_path), "http://127.0.0.1:3999/")]
    assert republished == [1]


def test_no_content_keeps_the_thumbnail_and_waits_for_a_change(
    tmp_path, monkeypatch, fresh_state
):
    calls, republished = [], []

    async def capture(path, url):
        calls.append(path)
        return "no-content"

    monkeypatch.setattr(thumbnails, "capture", capture)

    async def run():
        await thumbnails._refresh([_running(tmp_path)], lambda: republished.append(1))
        # Past the interval and unchanged: not looked at again.
        thumbnails._last_attempt[str(tmp_path)] -= thumbnails.MIN_INTERVAL_S
        await thumbnails._refresh([_running(tmp_path)], lambda: republished.append(1))

    asyncio.run(run())
    assert calls == [str(tmp_path)]
    assert republished == []
    assert not (tmp_path / "thumbnail.png").exists()


def test_a_change_inside_the_interval_is_looked_at_when_it_ends(
    tmp_path, monkeypatch, fresh_state
):
    async def capture(path, url):
        return "failed"

    monkeypatch.setattr(thumbnails, "capture", capture)
    monkeypatch.setattr(thumbnails, "MIN_INTERVAL_S", 0.05)

    async def run():
        republished = []
        thumbnails._last_attempt[str(tmp_path)] = time.time()
        await thumbnails._refresh([_running(tmp_path)], lambda: republished.append(1))
        assert str(tmp_path) in thumbnails._rechecks
        await asyncio.sleep(0.2)
        assert republished == [1]
        assert str(tmp_path) not in thumbnails._rechecks
        # After a failure the next look waits for the next list refresh.
        await thumbnails._refresh([_running(tmp_path)], lambda: republished.append(1))
        assert str(tmp_path) in thumbnails._failed
        await thumbnails._refresh([_running(tmp_path)], lambda: republished.append(1))
        assert str(tmp_path) not in thumbnails._rechecks

    asyncio.run(run())
