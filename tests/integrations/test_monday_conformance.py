"""monday.com provider conformance + client, connect and listener tests.

No network: requests are faked at the client's transport (a small GraphQL
endpoint that answers by the root field asked for). What is real: the
headers (API-Version, raw personal token vs Bearer), OAuth refresh with
rotating refresh tokens, rate-limit retries and the daily limit, partial
data, column values by title with type conversion and people lookups,
item filters and paging, multipart uploads, downloads, docs, both connect
paths, and the listener (one request per check, dedup, own-change
filtering, plan-based interval).
"""

from __future__ import annotations

import asyncio
import inspect
import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import pytest

import craftos_integrations.providers.monday.client as client_mod
import craftos_integrations.providers.monday.listener as listener_mod
import craftos_integrations.providers.monday.provider as provider_mod
from craftos_integrations.config import ConfigStore
from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.monday import MondayProvider
from craftos_integrations.providers.monday.client import (
    API_URL,
    API_VERSION,
    FILE_URL,
    TOKEN_URL,
    MondayClient,
    MondayConfig,
    activity_line,
    block_text,
    column_labels,
    item_view,
    plain_column_value,
    resolve_column,
    text_to_html,
)
from craftos_integrations.providers.monday.listener import (
    MondayListener,
    interval_minutes,
)

from .conformance import ProviderConformance

TOKEN_CRED = {
    "access_token": "eyJ.personal",
    "auth_kind": "token",
    "user_id": "4012",
    "email": "Ada@Example.com",
    "name": "Ada Lovelace",
    "account_id": "9001",
    "account_name": "Acme",
    "account_slug": "acme",
    "tier": "standard",
}
OAUTH_CRED = {
    **TOKEN_CRED,
    "access_token": "eyJ.oauth",
    "auth_kind": "oauth",
    "refresh_token": "r1",
    "token_expiry": 9999999999.0,
}

COLUMNS = [
    {"id": "name", "title": "Name", "type": "name"},
    {
        "id": "status",
        "title": "Status",
        "type": "status",
        "settings": {
            "labels": [{"id": 0, "label": "Working on it"}, {"id": 1, "label": "Done"}]
        },
    },
    {"id": "person", "title": "Owner", "type": "people"},
    {"id": "date4", "title": "Due date", "type": "date"},
    {"id": "timeline", "title": "Timeline", "type": "timeline"},
    {"id": "check", "title": "Approved", "type": "checkbox"},
    {"id": "tags", "title": "Tags", "type": "tags"},
    {"id": "files", "title": "Files", "type": "file"},
    {"id": "text", "title": "Notes", "type": "text"},
]


def run(coro):
    return asyncio.run(coro)


class FakeResponse:
    def __init__(self, status: int = 200, body: Any = None, headers=None):
        self.status_code = status
        self._body = body
        self.headers = headers or {}
        self.text = json.dumps(body) if body is not None else ""

    def json(self):
        if self._body is None:
            raise ValueError("no body")
        return self._body


Handler = Callable[[str, Dict[str, Any]], Any]


class FakeMonday:
    """monday's endpoints. ``answers`` maps a root field name to a handler
    (query, variables) -> data, or to a FakeResponse to return as is."""

    def __init__(self) -> None:
        self.answers: Dict[str, Any] = {}
        self.requests: List[Dict[str, Any]] = []
        self.token_posts: List[Dict[str, Any]] = []
        self.uploads: List[Dict[str, Any]] = []
        self.queue: List[FakeResponse] = []

    def calls(self, field: str) -> List[Dict[str, Any]]:
        return [
            r
            for r in self.requests
            if f"{field}(" in r["query"] or f"{field} " in r["query"]
        ]

    def post(self, url, json=None, data=None, files=None, headers=None, timeout=None):
        headers = headers or {}
        if url == TOKEN_URL:
            self.token_posts.append(dict(data or {}))
            n = len(self.token_posts) + 1
            return FakeResponse(
                200,
                {
                    "access_token": f"eyJ.fresh{n}",
                    "refresh_token": f"r{n}",
                    "expires_in": 86400,
                },
            )
        if url == FILE_URL:
            name, fh, mime = files["variables[file]"]
            self.uploads.append(
                {
                    "query": data["query"],
                    "name": name,
                    "bytes": fh.read(),
                    "mime": mime,
                    "headers": headers,
                }
            )
            return FakeResponse(
                200,
                {
                    "data": {
                        "add_file_to_column": {"id": "77", "name": name},
                        "add_file_to_update": {"id": "78"},
                    }
                },
            )
        assert url == API_URL
        record = {
            "query": json["query"],
            "variables": json.get("variables") or {},
            "headers": headers,
        }
        self.requests.append(record)
        if self.queue:
            return self.queue.pop(0)
        data: Dict[str, Any] = {}
        for field, handler in self.answers.items():
            if (
                f"{field}(" in record["query"]
                or f"{field} " in record["query"]
                or f"{field} {{" in record["query"]
            ):
                if isinstance(handler, FakeResponse):
                    return handler
                data.update(handler(record["query"], record["variables"]))
        return FakeResponse(200, {"data": data})


def boards_with_columns(query, variables):
    return {"boards": [{"id": "1", "columns": COLUMNS, "top_group": {"id": "topics"}}]}


@pytest.fixture
def api(monkeypatch):
    fake = FakeMonday()
    monkeypatch.setattr(client_mod.httpx, "post", fake.post)
    monkeypatch.setattr(client_mod.time, "sleep", lambda s: None)
    return fake


@pytest.fixture
def no_app(monkeypatch):
    monkeypatch.setattr(
        ConfigStore, "get_oauth", classmethod(lambda cls, key, default="": "")
    )


@pytest.fixture
def app_configured(monkeypatch):
    values = {"MONDAY_SHARED_CLIENT_ID": "cid", "MONDAY_SHARED_CLIENT_SECRET": "secret"}
    monkeypatch.setattr(
        ConfigStore,
        "get_oauth",
        classmethod(lambda cls, key, default="": values.get(key, "")),
    )


def make_client(
    cred: Optional[Dict[str, Any]] = None, persisted: Optional[List] = None
) -> MondayClient:
    client = MondayClient()
    sink = persisted if persisted is not None else []
    client.bind_credential(dict(cred or TOKEN_CRED), sink.append)
    return client


class TestMondayConformance(ProviderConformance):
    provider = MondayProvider()
    credential_fixtures = [TOKEN_CRED, {"user_id": " 77 ", "account_id": "A1"}, {}]


# ── identity and connect UI ─────────────────────────────────────────────


def test_identity_and_default_alias():
    provider = MondayProvider()
    assert provider.identity_of(TOKEN_CRED) == "9001:4012"
    assert provider.identity_of({"user_id": "5"}) == "5"
    assert provider.identity_of({}) is None
    assert provider.identity_of(None) is None
    assert provider.default_alias(TOKEN_CRED) == "Ada@Example.com"


def test_connect_ui_is_token_until_the_app_is_configured(no_app):
    meta = provider_metadata(MondayProvider())
    assert meta["auth_type"] == "token"
    assert [f["key"] for f in meta["fields"]] == ["api_token"]
    assert any("Developers" in step for step in meta["connect_help"])
    assert meta["supports_listening"] is True
    assert [f["key"] for f in meta["config_fields"]] == [
        "notifications",
        "watch_boards",
        "include_my_changes",
        "check_minutes",
    ]


def test_connect_ui_offers_sign_in_with_the_app(app_configured):
    assert provider_metadata(MondayProvider())["auth_type"] == "both"


def test_operation_inputs_match_client_signatures():
    client = make_client()
    ops = MondayProvider().operations()
    assert 30 <= len(ops) <= 75
    for op in ops:
        method = inspect.getclosurevars(op.fn).nonlocals.get("method")
        assert method, op.name
        signature = inspect.signature(getattr(client, method)).parameters
        assert set(op.input_schema) <= set(signature), op.name
        required = {k for k, v in op.input_schema.items() if v.get("required")}
        no_default = {
            n for n, p in signature.items() if p.default is inspect.Parameter.empty
        }
        assert no_default <= required, op.name
    assert 15 <= len([op for op in ops if "monday" in op.tags]) <= 25


# ── connect paths ───────────────────────────────────────────────────────


ME = {
    "id": "4012",
    "name": "Ada Lovelace",
    "email": "ada@example.com",
    "account": {"id": "9001", "name": "Acme", "slug": "acme", "tier": "Pro"},
}


def test_token_connect_reads_the_user_and_account(api):
    api.answers["me"] = lambda q, v: {"me": ME}
    ok, message, cred = MondayProvider().verify_token({"api_token": " Bearer eyJ.tok "})
    assert ok is True
    assert "ada@example.com" in message and "Acme" in message
    assert cred["access_token"] == "eyJ.tok" and cred["auth_kind"] == "token"
    assert cred["account_id"] == "9001" and cred["tier"] == "pro"
    headers = api.requests[0]["headers"]
    assert headers["Authorization"] == "eyJ.tok"  # personal tokens go without "Bearer"
    assert headers["API-Version"] == API_VERSION


def test_token_connect_rejects_a_bad_token(api):
    api.queue.append(FakeResponse(401, {"errors": [{"message": "Not Authenticated"}]}))
    ok, message, cred = MondayProvider().verify_token({"api_token": "nope"})
    assert ok is False and cred is None
    assert "Developers" in message
    ok, message, _ = MondayProvider().verify_token({})
    assert ok is False and "Paste" in message


class FakeFlow:
    instances: List["FakeFlow"] = []
    result: Dict[str, Any] = {}

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        FakeFlow.instances.append(self)

    async def run(self):
        return dict(FakeFlow.result)


def test_sign_in_needs_the_app(no_app):
    identity, cred, message = run(MondayProvider().run_login())
    assert cred is None and "API token" in message


def test_sign_in_uses_pkce_and_keeps_the_refresh_token(
    api, app_configured, monkeypatch
):
    FakeFlow.instances = []
    FakeFlow.result = {
        "access_token": "eyJ.o",
        "refresh_token": "r1",
        "expires_in": 86400,
    }
    monkeypatch.setattr(provider_mod, "OAuthFlow", FakeFlow)
    api.answers["me"] = lambda q, v: {"me": ME}
    identity, cred, message = run(MondayProvider().run_login())
    assert identity == "9001:4012"
    assert cred["auth_kind"] == "oauth" and cred["refresh_token"] == "r1"
    assert cred["token_expiry"] > 0
    flow = FakeFlow.instances[0].kwargs
    assert flow["use_pkce"] is True
    assert flow["extra_auth_params"] == {"force_install_if_needed": "true"}
    assert api.requests[0]["headers"]["Authorization"] == "Bearer eyJ.o"


# ── transport ───────────────────────────────────────────────────────────


def test_oauth_401_refreshes_once_and_saves_the_rotated_token(api, app_configured):
    persisted: List[Dict[str, Any]] = []
    client = make_client(OAUTH_CRED, persisted)
    api.queue.append(FakeResponse(401, {"errors": [{"message": "expired"}]}))
    api.answers["me"] = lambda q, v: {"me": ME}
    res = run(client.get_account())
    assert res["ok"] is True
    assert api.token_posts[0]["grant_type"] == "refresh_token"
    assert api.token_posts[0]["refresh_token"] == "r1"
    assert api.token_posts[0]["client_secret"] == "secret"
    assert persisted[-1]["refresh_token"] == "r2"
    assert api.requests[-1]["headers"]["Authorization"] == "Bearer eyJ.fresh2"


def test_expiring_oauth_token_refreshes_before_the_call(api, app_configured):
    client = make_client({**OAUTH_CRED, "token_expiry": 1.0})
    api.answers["me"] = lambda q, v: {"me": ME}
    run(client.get_account())
    assert len(api.token_posts) == 1
    assert api.requests[0]["headers"]["Authorization"] == "Bearer eyJ.fresh2"


def test_personal_token_401_asks_to_reconnect(api):
    api.queue.append(FakeResponse(401, {}))
    res = run(make_client().get_account())
    assert "Reconnect" in res["error"]
    assert api.token_posts == []


def test_rate_limits_are_retried(api, monkeypatch):
    waits: List[float] = []
    monkeypatch.setattr(client_mod.time, "sleep", waits.append)
    api.queue.append(
        FakeResponse(
            200,
            {
                "errors": [
                    {
                        "message": "Complexity budget exhausted",
                        "extensions": {
                            "code": "COMPLEXITY_BUDGET_EXHAUSTED",
                            "retry_in_seconds": 7,
                        },
                    }
                ]
            },
        )
    )
    api.queue.append(FakeResponse(429, {}, headers={"Retry-After": "3"}))
    api.answers["teams"] = lambda q, v: {"teams": [{"id": "1", "name": "Ops"}]}
    res = run(make_client().list_teams())
    assert res == {"ok": True, "result": [{"id": "1", "name": "Ops"}]}
    assert waits == [7.0, 3.0]


def test_daily_limit_is_reported_not_retried(api):
    api.queue.append(
        FakeResponse(
            200,
            {
                "errors": [
                    {
                        "message": "Daily limit",
                        "extensions": {"code": "DAILY_LIMIT_EXCEEDED"},
                    }
                ]
            },
        )
    )
    res = run(make_client().list_teams())
    assert "daily API limit" in res["error"]
    assert len(api.requests) == 1


def test_partial_data_comes_with_warnings(api):
    api.queue.append(
        FakeResponse(
            200,
            {"data": {"teams": [{"id": "1"}]}, "errors": [{"message": "users hidden"}]},
        )
    )
    res = run(make_client().list_teams())
    assert res["result"] == [{"id": "1"}]
    assert res["warnings"] == ["users hidden"]


def test_graphql_errors_become_the_message(api):
    api.queue.append(
        FakeResponse(
            200,
            {
                "errors": [
                    {"message": "Board not found", "extensions": {"code": "NotFound"}}
                ]
            },
        )
    )
    res = run(make_client().archive_board("1"))
    assert res["error"] == "Board not found"


# ── column values ───────────────────────────────────────────────────────


def test_plain_column_values():
    assert plain_column_value("status", "Done") == {"label": "Done"}
    assert plain_column_value("status", 1) == {"index": 1}
    assert plain_column_value("dropdown", ["A", "B"]) == {"labels": ["A", "B"]}
    assert plain_column_value("date", "2026-12-10") == {"date": "2026-12-10"}
    assert plain_column_value("date", "2026-12-10 13:30") == {
        "date": "2026-12-10",
        "time": "13:30:00",
    }
    assert plain_column_value("timeline", "2026-12-01 to 2026-12-10") == {
        "from": "2026-12-01",
        "to": "2026-12-10",
    }
    assert plain_column_value("checkbox", True) == {"checked": "true"}
    assert plain_column_value("checkbox", False) == {}
    assert plain_column_value("email", "a@b.com") == {
        "email": "a@b.com",
        "text": "a@b.com",
    }
    assert plain_column_value("long_text", "hi") == {"text": "hi"}
    assert plain_column_value("numbers", 3) == "3"
    assert plain_column_value("board_relation", ["12", 13]) == {"item_ids": [12, 13]}
    assert plain_column_value("text", None) == ""
    assert plain_column_value("status", None) == {}
    assert plain_column_value("status", {"index": 2}) == {"index": 2}


def test_resolve_column_and_labels():
    assert resolve_column(COLUMNS, "status")["title"] == "Status"
    assert resolve_column(COLUMNS, "Due date")["id"] == "date4"
    assert resolve_column(COLUMNS, "due DATE")["id"] == "date4"
    assert resolve_column(COLUMNS, "Missing") is None
    assert column_labels(COLUMNS[1]) == ["Working on it", "Done"]
    assert column_labels(
        {"settings": json.dumps({"labels": {"0": "A", "1": "B"}})}
    ) == ["A", "B"]


def test_create_item_converts_values_by_title(api):
    api.answers["boards"] = boards_with_columns
    api.answers["users"] = lambda q, v: {
        "users": [{"id": "55", "email": "bob@example.com", "name": "Bob"}]
        if v.get("e")
        else [{"id": "66", "name": "Cleo"}]
    }
    api.answers["create_or_get_tag"] = lambda q, v: {"create_or_get_tag": {"id": "91"}}
    api.answers["create_item"] = lambda q, v: {
        "create_item": {"id": "500", "name": v["n"]}
    }
    res = run(
        make_client().create_item(
            "1",
            "Proposal",
            values={
                "Status": "Done",
                "Owner": ["me", "bob@example.com", "Cleo"],
                "Due date": "2026-12-10",
                "Approved": True,
                "Tags": "urgent",
                "notes": "x",
            },
            create_labels=True,
        )
    )
    assert res["result"]["id"] == "500"
    sent = api.calls("create_item")[0]["variables"]
    values = json.loads(sent["v"])
    assert values == {
        "status": {"label": "Done"},
        "person": {
            "personsAndTeams": [
                {"id": 4012, "kind": "person"},
                {"id": 55, "kind": "person"},
                {"id": 66, "kind": "person"},
            ]
        },
        "date4": {"date": "2026-12-10"},
        "check": {"checked": "true"},
        "tags": {"tag_ids": [91]},
        "text": "x",
    }
    assert sent["c"] is True and sent["b"] == "1"


def test_unknown_column_lists_the_board_columns(api):
    api.answers["boards"] = boards_with_columns
    res = run(make_client().create_item("1", "X", values={"Budget": 5}))
    assert "Budget" in res["error"]
    assert {
        "id": "status",
        "title": "Status",
        "type": "status",
        "labels": ["Working on it", "Done"],
    } in res["details"]["columns"]
    assert api.calls("create_item") == []


def test_unknown_person_is_an_error(api):
    api.answers["boards"] = boards_with_columns
    api.answers["users"] = lambda q, v: {"users": []}
    res = run(
        make_client().create_item("1", "X", values={"Owner": "nobody@example.com"})
    )
    assert "nobody@example.com" in res["error"]


def test_update_item_finds_the_board_and_renames(api):
    api.answers["items"] = lambda q, v: {"items": [{"id": "5", "board": {"id": "1"}}]}
    api.answers["boards"] = boards_with_columns
    api.answers["change_multiple_column_values"] = lambda q, v: {
        "change_multiple_column_values": {"id": "5", "name": "New"}
    }
    client = make_client()
    res = run(client.update_item("5", {"name": "New", "Status": 0}))
    assert res["ok"] is True
    sent = api.calls("change_multiple_column_values")[0]["variables"]
    assert sent["b"] == "1" and json.loads(sent["v"]) == {
        "name": "New",
        "status": {"index": 0},
    }
    # The board is remembered for the next update.
    run(client.update_item("5", {"Notes": "y"}))
    assert len([r for r in api.requests if "board { id }" in r["query"]]) == 1


def test_clear_values_uses_each_type_empty_value(api):
    api.answers["items"] = lambda q, v: {"items": [{"id": "5", "board": {"id": "1"}}]}
    api.answers["boards"] = boards_with_columns
    api.answers["change_multiple_column_values"] = lambda q, v: {
        "change_multiple_column_values": {"id": "5"}
    }
    run(make_client().clear_item_values("5", ["Notes", "Status", "Files"]))
    sent = json.loads(api.calls("change_multiple_column_values")[0]["variables"]["v"])
    assert sent == {"text": "", "status": {}, "files": {"clear_all": True}}


# ── items ───────────────────────────────────────────────────────────────


def _item(i: int, status: str) -> Dict[str, Any]:
    return {
        "id": str(i),
        "name": f"Item {i}",
        "group": {"id": "topics", "title": "This week"},
        "board": {"id": "1", "name": "Launch"},
        "column_values": [
            {
                "id": "status",
                "type": "status",
                "text": status,
                "value": None,
                "column": {"title": "Status"},
            },
            {
                "id": "text",
                "type": "text",
                "text": "",
                "value": None,
                "column": {"title": "Notes"},
            },
        ],
    }


def test_list_items_builds_rules_and_filters_where(api):
    pages = [
        {"cursor": "c2", "items": [_item(1, "Done"), _item(2, "Stuck")]},
        {"cursor": None, "items": [_item(3, "Stuck")]},
    ]

    def boards(q, v):
        if "items_page" in q:
            return {"boards": [{"items_page": pages[0]}]}
        return boards_with_columns(q, v)

    api.answers["boards"] = boards
    api.answers["next_items_page"] = lambda q, v: {"next_items_page": pages[1]}
    res = run(
        make_client().list_items(
            "1",
            group_id="topics",
            name_contains="Item",
            assigned_to_me=True,
            where={"status": "stuck"},
        )
    )
    assert [i["id"] for i in res["result"]["items"]] == ["2", "3"]
    assert res["result"]["items"][0]["values"] == {"Status": "Stuck"}
    first = next(r for r in api.requests if "items_page(" in r["query"])
    rules = first["variables"]["q"]["rules"]
    assert {
        "column_id": "group",
        "compare_value": ["topics"],
        "operator": "any_of",
    } in rules
    assert {
        "column_id": "name",
        "compare_value": ["Item"],
        "operator": "contains_text",
    } in rules
    assert {
        "column_id": "person",
        "compare_value": ["assigned_to_me"],
        "operator": "any_of",
    } in rules
    assert api.calls("next_items_page")[0]["variables"]["c"] == "c2"


def test_list_items_without_people_column_explains(api):
    api.answers["boards"] = lambda q, v: {
        "boards": [{"id": "1", "columns": [COLUMNS[0]]}]
    }
    res = run(make_client().list_items("1", assigned_to_me=True))
    assert "people column" in res["error"]


def test_search_items_uses_recent_boards(api):
    def boards(q, v):
        if "items_page" in q:
            return {
                "boards": [
                    {
                        "id": "1",
                        "name": "Sales",
                        "items_page": {
                            "items": [
                                {
                                    "id": "9",
                                    "name": "Acme deal",
                                    "group": {"title": "Q4"},
                                }
                            ]
                        },
                    }
                ]
            }
        return {
            "boards": [
                {"id": "1", "name": "Sales", "type": "board"},
                {"id": "2", "type": "sub_items_board"},
            ]
        }

    api.answers["boards"] = boards
    res = run(make_client().search_items("Acme"))
    assert res["result"]["items"][0] == {
        "id": "9",
        "name": "Acme deal",
        "board_id": "1",
        "board": "Sales",
        "group": "Q4",
        "url": None,
        "updated_at": None,
    }
    search = next(r for r in api.requests if "items_page(" in r["query"])
    assert search["variables"]["b"] == ["1"]  # subitem boards are not searched


def test_get_item_full_view():
    item = {
        **_item(1, "Done"),
        "subitems": [_item(2, "Stuck")],
        "assets": [{"id": "7", "name": "a.pdf"}],
        "creator": {"name": "Ada"},
    }
    view = item_view(item, full=True)
    assert view["group"] == "This week" and view["board_id"] == "1"
    assert view["columns"][1] == {
        "id": "text",
        "title": "Notes",
        "type": "text",
        "text": "",
        "value": None,
    }
    assert view["subitems"][0]["values"] == {"Status": "Stuck"}
    assert view["files"] == [{"id": "7", "name": "a.pdf"}] and view["creator"] == "Ada"


def test_move_to_board_defaults_to_the_top_group(api):
    api.answers["boards"] = boards_with_columns
    api.answers["move_item_to_board"] = lambda q, v: {"move_item_to_board": {"id": "5"}}
    run(make_client().move_item_to_board("5", "1"))
    assert api.calls("move_item_to_board")[0]["variables"] == {
        "b": "1",
        "g": "topics",
        "i": "5",
    }


def test_subitem_values_use_the_subitem_board(api):
    def items(q, v):
        return {
            "items": [
                {
                    "subitems": [],
                    "board": {"columns": [{"settings": {"boardIds": [222]}}]},
                }
            ]
        }

    api.answers["items"] = items
    api.answers["boards"] = boards_with_columns
    api.answers["create_subitem"] = lambda q, v: {"create_subitem": {"id": "600"}}
    res = run(make_client().create_subitem("5", "Draft", {"Status": "Done"}))
    assert res["result"]["id"] == "600"
    columns_lookup = next(r for r in api.requests if "columns { id title" in r["query"])
    assert columns_lookup["variables"]["b"] == ["222"]


# ── boards and columns ──────────────────────────────────────────────────


def test_create_status_column_with_labels(api):
    api.answers["create_status_column"] = lambda q, v: {
        "create_status_column": {"id": "prio"}
    }
    run(make_client().create_column("1", "Priority", "status", labels=["High", "Low"]))
    labels = api.calls("create_status_column")[0]["variables"]["defaults"]["labels"]
    assert labels == [
        {"label": "High", "color": "working_orange", "index": 0},
        {"label": "Low", "color": "done_green", "index": 1},
    ]


def test_create_dropdown_and_plain_columns(api):
    api.answers["create_dropdown_column"] = lambda q, v: {
        "create_dropdown_column": {"id": "d"}
    }
    api.answers["create_column"] = lambda q, v: {"create_column": {"id": "c"}}
    client = make_client()
    run(client.create_column("1", "Team", "dropdown", labels=["A"]))
    run(client.create_column("1", "Notes", "long_text"))
    assert api.calls("create_dropdown_column")[0]["variables"]["defaults"] == {
        "labels": [{"label": "A"}]
    }
    assert api.calls("create_column")[0]["variables"]["ct"] == "long_text"


def test_get_board_summarizes_columns(api):
    api.answers["boards"] = lambda q, v: {
        "boards": [{"id": "1", "name": "Launch", "columns": COLUMNS[:2]}]
    }
    res = run(make_client().get_board("1"))
    assert res["result"]["columns"][1] == {
        "id": "status",
        "title": "Status",
        "type": "status",
        "labels": ["Working on it", "Done"],
    }


def test_update_board_sends_one_call_per_attribute(api):
    api.answers["update_board"] = lambda q, v: {"update_board": "{}"}
    res = run(make_client().update_board("1", name="N", description="D"))
    assert res["result"]["updated"] == ["name", "description"]
    assert [c["variables"]["a"] for c in api.calls("update_board")] == [
        "name",
        "description",
    ]


def test_activity_lines():
    change = {
        "event": "update_column_value",
        "data": json.dumps(
            {
                "pulse_name": "Launch",
                "column_title": "Status",
                "value": {"label": {"text": "Done"}},
                "previous_value": {"label": {"text": "Working on it"}},
            }
        ),
    }
    assert activity_line(change) == "Launch: Status changed (Working on it -> Done)"
    assert (
        activity_line({"event": "create_pulse", "data": '{"pulse_name": "New"}'})
        == "Item created: New"
    )
    assert (
        activity_line({"event": "batch_change_pulses_owner", "data": "{}"})
        == "Batch change items owner"
    )


# ── updates, notifications ──────────────────────────────────────────────


def test_post_update_sends_html_and_mentions(api):
    api.answers["create_update"] = lambda q, v: {"create_update": {"id": "8"}}
    run(
        make_client().post_update(
            "5",
            "Hi <team> & all\nline two\n\nNext",
            reply_to="3",
            mention_user_ids=["55"],
        )
    )
    sent = api.calls("create_update")[0]["variables"]
    assert sent["b"] == "<p>Hi &lt;team&gt; &amp; all<br>line two</p><p>Next</p>"
    assert sent["p"] == "3" and sent["m"] == [{"id": "55", "type": "User"}]
    assert text_to_html("") == ""


def test_notification_resolves_the_person(api):
    api.answers["users"] = lambda q, v: {
        "users": [{"id": "55", "email": "bob@example.com"}]
    }
    api.answers["create_notification"] = lambda q, v: {
        "create_notification": {"text": v["x"]}
    }
    res = run(make_client().send_notification("bob@example.com", "Please review", "5"))
    assert res["ok"] is True
    assert api.calls("create_notification")[0]["variables"] == {
        "u": "55",
        "t": "5",
        "x": "Please review",
    }


# ── files ───────────────────────────────────────────────────────────────


def test_upload_goes_to_the_first_files_column(api, tmp_path):
    api.answers["items"] = lambda q, v: {"items": [{"id": "5", "board": {"id": "1"}}]}
    api.answers["boards"] = boards_with_columns
    path = tmp_path / "brief.pdf"
    path.write_bytes(b"%PDF")
    res = run(make_client().upload_file("5", str(path)))
    assert res["ok"] is True
    upload = api.uploads[0]
    assert 'column_id: "files"' in upload["query"] and 'item_id: "5"' in upload["query"]
    assert "$file: File!" in upload["query"]
    assert upload["bytes"] == b"%PDF" and upload["mime"] == "application/pdf"
    assert upload["headers"]["API-Version"] == API_VERSION
    assert (
        "No file"
        in run(make_client().upload_file("5", str(tmp_path / "missing"), "files"))[
            "error"
        ]
    )


def test_upload_without_files_column_explains(api, tmp_path):
    api.answers["items"] = lambda q, v: {"items": [{"id": "5", "board": {"id": "1"}}]}
    api.answers["boards"] = lambda q, v: {
        "boards": [{"id": "1", "columns": COLUMNS[:2]}]
    }
    path = tmp_path / "a.txt"
    path.write_text("x")
    assert "Files column" in run(make_client().upload_file("5", str(path)))["error"]


class FakeStream:
    def __init__(self, chunks: List[bytes]):
        self.chunks = chunks
        self.status_code = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_bytes(self):
        yield from self.chunks


def test_download_into_a_folder_keeps_the_name(api, tmp_path, monkeypatch):
    api.answers["assets"] = lambda q, v: {
        "assets": [
            {"id": "7", "name": "scan.pdf", "public_url": "https://files.example/7"}
        ]
    }
    monkeypatch.setattr(
        client_mod.httpx, "stream", lambda method, url, **kw: FakeStream([b"ab", b"c"])
    )
    (tmp_path / "scan.pdf").write_bytes(b"old")
    res = run(make_client().download_file("7", str(tmp_path)))
    saved = Path(res["result"]["path"])
    assert saved.name == "scan (1).pdf" and saved.read_bytes() == b"abc"


# ── docs ────────────────────────────────────────────────────────────────


def test_read_doc_falls_back_to_the_object_id_and_converts_blocks(api):
    blocks = [
        {
            "type": "large_title",
            "content": json.dumps({"deltaFormat": [{"insert": "Plan"}]}),
        },
        {
            "type": "bulleted_list",
            "content": json.dumps({"deltaFormat": [{"insert": "Ship"}]}),
        },
        {
            "type": "check_list",
            "content": json.dumps(
                {"checked": True, "deltaFormat": [{"insert": "Done"}]}
            ),
        },
        {"type": "divider", "content": "{}"},
    ]

    def docs(q, v):
        if "object_ids" in q:
            return {"docs": [{"id": "3", "name": "Plan", "blocks": blocks}]}
        return {"docs": []}

    api.answers["docs"] = docs
    res = run(make_client().read_doc("999"))
    assert res["result"]["text"] == "# Plan\n- Ship\n[x] Done\n---"
    assert (
        block_text(
            {
                "type": "code",
                "content": json.dumps({"deltaFormat": [{"insert": "x=1"}]}),
            }
        )
        == "```\nx=1\n```"
    )


def test_create_doc_writes_the_markdown(api):
    api.answers["create_doc"] = lambda q, v: {"create_doc": {"id": "3", "url": "u"}}
    api.answers["add_content_to_doc_from_markdown"] = lambda q, v: {
        "add_content_to_doc_from_markdown": {"success": False, "error": "bad markdown"}
    }
    res = run(make_client().create_doc("1", "Plan", "# Goals"))
    assert (
        res["result"]["id"] == "3" and res["result"]["content_error"] == "bad markdown"
    )
    location = api.calls("create_doc")[0]["variables"]["l"]
    assert location == {
        "workspace": {"workspace_id": "1", "name": "Plan", "kind": "private"}
    }


# ── listener ────────────────────────────────────────────────────────────


class ListenerClient:
    def __init__(self, data: Dict[str, Any], tier: str = "standard"):
        self.data = data
        self.tier = tier
        self.user_id = "4012"
        self.polls: List[tuple] = []
        self.resolved: List[List[str]] = []

    async def resolve_boards(self, entries):
        self.resolved.append(list(entries))
        return {
            "ok": True,
            "result": {
                "ids": {e: "1" for e in entries if e == "Launch"},
                "missing": [],
            },
        }

    async def poll_activity(self, since, board_ids, notifications):
        self.polls.append((since, board_ids, notifications))
        return {"ok": True, "result": self.data}


def _config(monkeypatch, **kw):
    cfg = MondayConfig(**kw)
    monkeypatch.setattr(listener_mod, "load_settings", lambda: cfg)
    return cfg


async def _no_sleep(seconds):
    return None


def test_listener_idles_without_anything_to_watch(monkeypatch):
    _config(monkeypatch, notifications=False)
    slept: List[float] = []

    async def sleep(s):
        slept.append(s)

    monkeypatch.setattr(listener_mod.asyncio, "sleep", sleep)
    client = ListenerClient({})
    run(MondayListener(client, None, lambda e: None).start())
    assert slept == [listener_mod.IDLE_SECONDS] and client.polls == []


def test_listener_reports_notifications_and_board_changes(monkeypatch):
    _config(monkeypatch, notifications=True, watch_boards=["Launch"])
    monkeypatch.setattr(listener_mod.asyncio, "sleep", _no_sleep)
    data = {
        "notifications": [
            {
                "id": "n1",
                "title": "",
                "text": "Bob mentioned you",
                "created_at": "2026-12-06T10:00:00Z",
                "creators": [{"id": "55", "name": "Bob"}],
                "item": {
                    "id": "5",
                    "name": "Proposal",
                    "board": {"id": "1", "name": "Launch"},
                },
                "update": {"id": "8", "text_body": "@Ada can you check?"},
            }
        ],
        "boards": [
            {
                "id": "1",
                "name": "Launch",
                "activity_logs": [
                    {
                        "id": "a2",
                        "event": "create_pulse",
                        "data": '{"pulse_name": "Mine"}',
                        "user_id": "4012",
                    },
                    {
                        "id": "a1",
                        "event": "create_pulse",
                        "data": '{"pulse_name": "New"}',
                        "user_id": "55",
                    },
                ],
            }
        ],
    }
    events: List[Dict[str, Any]] = []

    async def emit(event):
        events.append(event)

    client = ListenerClient(data)
    listener = MondayListener(client, {"since": 1.0}, emit)
    run(listener.start())
    assert client.resolved == [["Launch"]]
    assert len(client.polls) == 1 and client.polls[0][1:] == (["1"], True)
    texts = [e.get("text") or e.get("message", {}).get("text") for e in events]
    flat = json.dumps(events)
    assert "Bob mentioned you" in flat and "@Ada can you check?" in flat
    assert "Item created: New" in flat and "Mine" not in flat  # own change left out
    assert len(texts) == 2
    # The same ids are not reported twice on the next (overlapping) check.
    listener._since = 1.0
    events.clear()
    run(listener.start())
    assert events == []
    assert {"n:n1", "a:a1", "a:a2"} <= set(listener.cursor()["seen"])


def test_listener_starts_from_now_and_waits_for_the_interval(monkeypatch):
    _config(monkeypatch, notifications=True)
    slept: List[float] = []

    async def sleep(s):
        slept.append(s)

    monkeypatch.setattr(listener_mod.asyncio, "sleep", sleep)
    client = ListenerClient({})
    listener = MondayListener(client, None, lambda e: None)
    run(listener.start())  # first run: from now
    assert client.polls == [] and listener.cursor()["since"] > 0
    run(listener.start())  # not due yet
    assert client.polls == [] and slept == [listener_mod.IDLE_SECONDS]


def test_interval_follows_the_plan():
    assert interval_minutes(MondayConfig(), "free") == 30
    assert interval_minutes(MondayConfig(), "standard") == 10
    assert interval_minutes(MondayConfig(), "enterprise") == 5
    assert interval_minutes(MondayConfig(), "") == 10
    assert interval_minutes(MondayConfig(check_minutes=1), "free") == 2
    assert interval_minutes(MondayConfig(check_minutes=15), "pro") == 15


def test_listener_keeps_a_cursor_it_never_used():
    cursor = {"since": 5.0, "seen": ["n:1"], "boards": {}, "watch": []}
    assert MondayListener(object(), cursor, lambda e: None).cursor() == cursor
