"""Google Sheets provider conformance + client tests.

No network: httpx runs against a mock transport, so the requests checked here
are the real encoded ones. What is real: A1 notation, finding files by link or
name, rows seen through their headings, sums, keyed updates, CSV loading,
formats and conditions, charts and pivots, sharing, export and comments.
"""

from __future__ import annotations

import inspect
import json
from typing import Any, Dict, List

import httpx
import pytest

import craftos_integrations.providers._google_api as api_mod
import craftos_integrations.providers._google_files as files_mod
from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.google_sheets import GoogleSheetsProvider
from craftos_integrations.providers.google_sheets._cells import (
    box,
    color,
    column_index,
    column_name,
    condition,
    grid_of,
    is_cells,
    line_range,
    matcher,
    number,
    number_format,
    split_range,
    typed,
    unbox,
    values_range,
)
from craftos_integrations.providers.google_sheets.client import GoogleSheetsClient

from .conformance import ProviderConformance

CRED = {
    "access_token": "tok",
    "refresh_token": "ref",
    "token_expiry": 9999999999.0,
    "client_id": "cid",
    "client_secret": "sec",
    "email": "ann@acme.com",
}
BOOK = "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms"
BASE = f"/v4/spreadsheets/{BOOK}"
SIZE = {"rowCount": 1000, "columnCount": 26}
ABOUT = {
    "spreadsheetId": BOOK,
    "properties": {"title": "Sales"},
    "sheets": [
        {
            "properties": {
                "sheetId": 7,
                "title": "Notes",
                "hidden": True,
                "gridProperties": SIZE,
            }
        },
        {
            "properties": {
                "sheetId": 0,
                "title": "Leads",
                "index": 1,
                "gridProperties": SIZE,
            },
            "tables": [
                {
                    "tableId": "t1",
                    "name": "Deals",
                    "range": {
                        "startRowIndex": 4,
                        "endRowIndex": 9,
                        "startColumnIndex": 1,
                        "endColumnIndex": 3,
                    },
                }
            ],
        },
        {
            "properties": {
                "sheetId": 3,
                "title": "Q1",
                "gridProperties": {"rowCount": 2, "columnCount": 4},
            }
        },
    ],
    "namedRanges": [
        {
            "name": "Rate",
            "namedRangeId": "n1",
            "range": {
                "sheetId": 3,
                "startRowIndex": 0,
                "endRowIndex": 1,
                "startColumnIndex": 0,
                "endColumnIndex": 1,
            },
        }
    ],
}
ROWS = [
    ["Name", "Amount", "Status", "Due"],
    ["Ava", 120, "Open", "2027-01-05"],
    ["Ben", 30, "Lost", "2026-12-01"],
    [],
    ["Cleo", 50.5, "open", "2027-02-01"],
    ["Dan", "", "Won"],
]


class Seq(list):
    """One answer per call; the last one repeats."""


class Api:
    """Scripted Google: ``routes[(method, path)]`` (path decoded) is a body, a
    Response, a Seq of them, or a function of the request."""

    def __init__(self) -> None:
        self.routes: Dict[Any, Any] = {}
        self.calls: List[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        request.read()
        self.calls.append(request)
        answer = self.routes.get((request.method, request.url.path))
        if isinstance(answer, Seq):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if callable(answer):
            answer = answer(request)
        if answer is None:
            message = f"no route {request.method} {request.url.path}"
            return httpx.Response(404, json={"error": {"message": message}})
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, json=answer)

    def bodies(self, path: str) -> List[Any]:
        return [json.loads(c.content) for c in self.calls if c.url.path == path]

    def changes(self) -> List[Dict[str, Any]]:
        """The requests of every batchUpdate, in order."""
        return [r for b in self.bodies(f"{BASE}:batchUpdate") for r in b["requests"]]

    def puts(self) -> List[Dict[str, Any]]:
        sent = self.bodies(f"{BASE}/values:batchUpdate")
        return [part for body in sent for part in body["data"]]


@pytest.fixture
def api(monkeypatch):
    fake = Api()
    fake.routes[("GET", BASE)] = ABOUT
    fake.routes[("GET", f"{BASE}/values:batchGet")] = lambda r: {
        "valueRanges": [
            {"range": x, "values": ROWS} for x in r.url.params.get_list("ranges")
        ]
    }
    fake.routes[("POST", f"{BASE}:batchUpdate")] = {"replies": [{}]}
    fake.routes[("POST", f"{BASE}/values:batchUpdate")] = {"totalUpdatedCells": 1}
    real = httpx.Client

    def request(method, url, **kwargs):
        timeout = kwargs.pop("timeout", None)
        with real(transport=httpx.MockTransport(fake), timeout=timeout) as http:
            return http.request(method, url, **kwargs)

    def get(url, follow_redirects=False, **kwargs):
        kwargs.pop("timeout", None)
        with real(
            transport=httpx.MockTransport(fake), follow_redirects=follow_redirects
        ) as http:
            return http.get(url, **kwargs)

    monkeypatch.setattr(api_mod.httpx, "request", request)
    monkeypatch.setattr(files_mod.httpx, "get", get)
    monkeypatch.setattr(api_mod.time, "sleep", lambda s: None)
    return fake


@pytest.fixture
def client():
    return GoogleSheetsProvider().build_client(dict(CRED), lambda c: None)


class TestGoogleSheetsConformance(ProviderConformance):
    provider = GoogleSheetsProvider()
    credential_fixtures = [CRED, {"email": " A@B.co "}, {}]


# ── surface ─────────────────────────────────────────────────────────────


def test_every_operation_input_is_a_client_argument():
    client = GoogleSheetsClient()
    for op in GoogleSheetsProvider().operations():
        method = inspect.getclosurevars(op.fn).nonlocals["method"]
        params = inspect.signature(getattr(client, method)).parameters
        assert set(op.input_schema) <= set(params), op.name
        needed = {n for n, p in params.items() if p.default is inspect.Parameter.empty}
        required = {k for k, s in op.input_schema.items() if s["required"]}
        assert required == needed, op.name


def test_sign_in_asks_for_the_drive_permission_only():
    provider = GoogleSheetsProvider()
    assert provider_metadata(provider)["auth_type"] == "oauth"
    assert provider.oauth_spec().scopes == (
        "https://www.googleapis.com/auth/drive",
        "https://www.googleapis.com/auth/userinfo.email",
    )


# ── notation, values, conditions ────────────────────────────────────────


def test_columns():
    assert [column_name(i) for i in (0, 25, 26, 701, 702)] == [
        "A",
        "Z",
        "AA",
        "ZZ",
        "AAA",
    ]
    assert all(column_index(column_name(i)) == i for i in range(0, 1000, 7))


@pytest.mark.parametrize(
    "text, cells",
    [
        ("A1", True),
        ("$B$2:C", True),
        ("A:C", True),
        ("2:5", True),
        ("Leads", False),
        ("A", False),
        ("5", False),
        ("A1:B2:C3", False),
        ("", False),
    ],
)
def test_cells_or_a_name(text, cells):
    assert is_cells(text) is cells


@pytest.mark.parametrize(
    "text, edges, back",
    [
        ("B2", (1, 2, 1, 2), "B2"),
        ("A1:C10", (0, 10, 0, 3), "A1:C10"),
        ("C10:A1", (0, 10, 0, 3), "A1:C10"),
        ("A:C", (None, None, 0, 3), "A:C"),
        ("A2:C", (1, None, 0, 3), "A2:C"),
        ("2:5", (1, 5, None, None), "2:5"),
    ],
)
def test_ranges_there_and_back(text, edges, back):
    names = ("startRowIndex", "endRowIndex", "startColumnIndex", "endColumnIndex")
    grid = box(text)
    assert tuple(grid.get(n) for n in names) == edges
    assert unbox(grid) == back
    assert unbox(grid, "It's") == f"'It''s'!{back}"


def test_sheet_names_are_quoted_for_the_values_api():
    assert split_range("'My ''x'' sheet'!A1") == ("My 'x' sheet", "A1")
    assert values_range("My sheet!A1:B2") == "'My sheet'!A1:B2"
    assert values_range("My sheet") == "'My sheet'"
    assert values_range("Leads") == "Leads" and values_range("A1:B2") == "A1:B2"


def test_whole_rows_or_columns_only():
    rows = line_range({"sheetId": 1, **box("5:8")})
    assert rows == {
        "sheetId": 1,
        "dimension": "ROWS",
        "startIndex": 4,
        "endIndex": 8,
    }
    assert line_range({"sheetId": 1, **box("B:C")})["dimension"] == "COLUMNS"
    for bad in ("A1:B2", "A2:B"):
        with pytest.raises(ValueError):
            line_range({"sheetId": 1, **box(bad)})


@pytest.mark.parametrize(
    "value, cell",
    [
        ("+1 415-555-0123", "'+1 415-555-0123"),
        ("007", "'007"),
        ("4111111111111111", "'4111111111111111"),
        ("0.5", "0.5"),
        ("=A1*2", "=A1*2"),
        (12, 12),
        (None, None),
        (["a", 1], "a, 1"),
    ],
)
def test_text_that_looks_like_a_number_stays_text(value, cell):
    assert typed(value) == cell


def test_text_from_a_file_never_runs_as_a_formula():
    assert typed('=IMPORTDATA("x")', formulas=False) == '\'=IMPORTDATA("x")'
    assert typed("+SUM(A1)", formulas=False) == "'+SUM(A1)"
    assert typed("-5", formulas=False) == "-5"


def test_rows_of_cells():
    assert grid_of(["a", 1]) == [["a", 1]]
    assert grid_of([["a"], ["b"]]) == [["a"], ["b"]]
    with pytest.raises(ValueError):
        grid_of([{"a": 1}])
    assert [number(x) for x in ("$1,200.50", "15%", "x", True, "")] == [
        1200.5,
        0.15,
        None,
        None,
        None,
    ]


def test_conditions_for_the_spreadsheet():
    assert condition(">", 5) == {
        "type": "NUMBER_GREATER",
        "values": [{"userEnteredValue": "5"}],
    }
    assert condition("equals", "Won")["type"] == "TEXT_EQ"
    assert condition("not_equals", 3)["type"] == "NUMBER_NOT_EQ"
    assert condition("before", "today")["values"] == [{"relativeDate": "TODAY"}]
    assert condition("empty") == {"type": "BLANK"}
    assert condition("formula", "B1>2")["values"][0]["userEnteredValue"] == "=B1>2"
    with pytest.raises(ValueError, match="needs 2 values"):
        condition("between", 1)
    with pytest.raises(ValueError, match="Unknown op"):
        condition("like", 1)


def test_colors_and_number_formats():
    assert color("#f00") == {"rgbColor": {"red": 1.0, "green": 0.0, "blue": 0.0}}
    assert color("light green") == color("#B7E1CD")
    with pytest.raises(ValueError):
        color("mauve")
    kinds = {
        "percent": "PERCENT",
        "0.00%": "PERCENT",
        "$#,##0": "CURRENCY",
        "MYR": "CURRENCY",
        "yyyy-mm-dd": "DATE",
        "hh:mm": "TIME",
        "d mmm yyyy h:mm": "DATE_TIME",
        "@": "TEXT",
        "0.000": "NUMBER",
    }
    assert {k: number_format(k)["type"] for k in kinds} == kinds


def test_row_conditions():
    find = {"n": 0, "s": 1}.__getitem__
    test = matcher({"n": {">=": 10, "<": 20}, "s": {"contains": "ACM"}}, find)
    assert test([15, "Acme"]) and not test([25, "Acme"]) and not test([15])
    assert matcher({"s": {"empty": True}}, find)([1])
    assert matcher({"n": {"in": [1, "2"]}}, find)([2])
    assert not matcher({"n": {">": 1}}, find)([""])
    assert matcher(None, find)([])


# ── files ───────────────────────────────────────────────────────────────


def test_a_file_is_found_by_link_id_or_name(api, client):
    link = f"https://docs.google.com/spreadsheets/d/{BOOK}/edit#gid=0"
    assert client._file_id(link) == client._file_id(BOOK) == BOOK
    assert not api.calls
    path = ("GET", "/drive/v3/files")
    api.routes[path] = {"files": [{"id": BOOK}]}
    assert client._file_id("Ann's budget") == BOOK
    assert "name = 'Ann\\'s budget'" in api.calls[-1].url.params["q"]
    api.routes[path] = {"files": [{"id": "a"}, {"id": "b"}]}
    with pytest.raises(ValueError, match="Several spreadsheets"):
        client._file_id("Budget")
    api.routes[path] = {"files": []}
    with pytest.raises(ValueError, match="no spreadsheet named"):
        client._file_id("Budget")


def test_overview_shows_the_first_rows(api, client):
    result = client.get_spreadsheet(BOOK)["result"]
    leads = result["sheets"][1]
    assert leads["first_rows"][0] == ROWS[0]
    assert leads["tables"] == [{"name": "Deals", "range": "'Leads'!B5:C9"}]
    assert result["named_ranges"] == {"Rate": "'Q1'!A1"}
    # A sheet with two rows must not be asked for three.
    assert api.calls[-1].url.params.get_list("ranges")[-1] == "'Q1'!1:2"


def test_new_spreadsheet_with_rows(api, client):
    api.routes[("POST", "/v4/spreadsheets")] = {
        "spreadsheetId": BOOK,
        "spreadsheetUrl": "https://x",
    }
    result = client.create_spreadsheet(
        "Sales", [{"name": "Leads", "header": ["Name"], "rows": [["+1 415 555 0123"]]}]
    )["result"]
    assert result["id"] == BOOK and "note" not in result
    assert api.puts() == [
        {"range": "'Leads'!A1", "values": [["Name"], ["'+1 415 555 0123"]]}
    ]
    assert api.changes()[0]["repeatCell"]["range"] == {"sheetId": 0, "endRowIndex": 1}
    api.routes[("POST", f"{BASE}/values:batchUpdate")] = None
    assert (
        "not filled"
        in client.create_spreadsheet("Sales", [{"name": "A", "rows": [["x"]]}])[
            "result"
        ]["note"]
    )


def test_sharing_changes_adds_and_takes_access(api, client):
    path = f"/drive/v3/files/{BOOK}/permissions"
    api.routes[("GET", path)] = {
        "permissions": [
            {"id": "p1", "role": "owner", "emailAddress": "ann@acme.com"},
            {"id": "p2", "role": "reader", "emailAddress": "Ben@acme.com"},
            {"id": "any", "role": "reader", "type": "anyone"},
        ]
    }
    access = client.share_spreadsheet(BOOK)["result"]["access"]
    assert access[1] == {"who": "Ben@acme.com", "role": "viewer"}
    assert access[2]["who"] == "anyone with the link"
    api.routes[("PATCH", f"{path}/p2")] = {}
    client.share_spreadsheet(BOOK, "ben@acme.com", "editor")
    assert api.bodies(f"{path}/p2") == [{"role": "writer"}]
    api.routes[("DELETE", f"{path}/any")] = httpx.Response(204)
    assert client.share_spreadsheet(BOOK, "anyone", "none")["ok"]
    api.routes[("POST", path)] = {}
    client.share_spreadsheet(BOOK, "new@x.co", "commenter", message="Hi")
    sent = [c for c in api.calls if c.method == "POST"][-1]
    assert sent.url.params["emailMessage"] == "Hi"
    assert json.loads(sent.content)["role"] == "commenter"
    with pytest.raises(ValueError, match="no access of their own"):
        client.share_spreadsheet(BOOK, "eve@x.co", "none")


def test_export(api, client, tmp_path):
    result = client.export_spreadsheet(BOOK, str(tmp_path / "a.csv"), "Leads")
    assert result["result"]["rows"] == 6
    text = (tmp_path / "a.csv").read_text(encoding="utf-8-sig")
    assert text.startswith("Name,Amount,Status,Due\nAva,120,Open")
    path = f"/drive/v3/files/{BOOK}"
    big = {"error": {"message": "This file is too large to be exported."}}
    api.routes[("GET", f"{path}/export")] = httpx.Response(403, json=big)
    kind = "application/pdf"
    api.routes[("GET", path)] = {
        "exportLinks": {kind: "https://docs.google.com/feeds/x?id=1&format=pdf"}
    }
    api.routes[("GET", "/feeds/x")] = httpx.Response(
        307, headers={"location": "https://signed.example/file"}
    )
    api.routes[("GET", "/file")] = httpx.Response(200, content=b"%PDF")
    assert client.export_spreadsheet(BOOK, str(tmp_path / "a.pdf"))["ok"]
    assert (tmp_path / "a.pdf").read_bytes() == b"%PDF"
    # The sign-in goes to Google only, and never to the address it points to.
    assert "authorization" not in api.calls[-1].headers
    with pytest.raises(ValueError, match="exists already"):
        client.export_spreadsheet(BOOK, str(tmp_path / "a.pdf"))


def test_import_uploads_and_converts(api, client, tmp_path):
    source = tmp_path / "Leads.csv"
    source.write_bytes(b"a,b\n1,2\n")
    api.routes[("POST", "/upload/drive/v3/files")] = {"id": BOOK, "name": "Leads"}
    assert client.import_file(str(source))["result"]["id"] == BOOK
    sent = api.calls[-1]
    edge = sent.headers["content-type"].split("boundary=")[1]
    parts = sent.content.split(f"--{edge}".encode())
    about = json.loads(parts[1].split(b"\r\n\r\n", 1)[1])
    assert about == {
        "name": "Leads",
        "mimeType": "application/vnd.google-apps.spreadsheet",
    }
    assert parts[2] == b"\r\nContent-Type: text/csv\r\n\r\na,b\n1,2\n\r\n"
    with pytest.raises(ValueError, match="must be one of"):
        client.import_file("x.docx")


# ── records ─────────────────────────────────────────────────────────────


def test_records_with_conditions_and_order(api, client):
    result = client.read_records(
        BOOK, "leads", {"Status": "open"}, columns=["Name", "Amount"], sort_by="-Amount"
    )["result"]
    assert result["matching"] == 2
    assert result["records"] == [
        {"_row": 2, "Name": "Ava", "Amount": 120},
        {"_row": 5, "Name": "Cleo", "Amount": 50.5},
    ]
    assert client.read_records(BOOK, where={"B": {">": 100}})["result"]["matching"] == 1
    page = client.read_records(BOOK, limit=1)["result"]
    assert page["next_offset"] == 1 and page["sheet"] == "Leads"  # not the hidden one
    with pytest.raises(ValueError, match="Columns: Name, Amount, Status, Due"):
        client.read_records(BOOK, where={"City": "x"})


def test_sums_by_group(api, client):
    result = client.summarize_records(
        BOOK,
        [
            {"column": "Amount"},
            {"column": "Amount", "function": "average"},
            {"function": "count"},
        ],
        group_by=["Status"],
        where={"Name": {"not_equals": "Ben"}},
    )["result"]
    assert result["rows_used"] == 3
    assert result["result"][0] == {
        "Status": "Open",
        "sum of Amount": 120,
        "average of Amount": 120,
        "rows": 1,
    }
    dan = next(r for r in result["result"] if r["Status"] == "Won")
    assert dan["sum of Amount"] == 0 and dan["average of Amount"] is None
    total = client.summarize_records(BOOK, ["Amount"])["result"]["result"]
    assert total == [{"sum of Amount": 200.5}]


def append_route() -> Any:
    return ("POST", f"{BASE}/values/'Leads'!A1:D:append")


def test_appending_by_heading(api, client):
    api.routes[append_route()] = {"updates": {"updatedRange": "Leads!A7:D7"}}
    result = client.append_records(BOOK, [{"status": "Open", "Name": "Eve"}])["result"]
    assert result == {"added_rows": 1, "range": "Leads!A7:D7"}
    assert json.loads(api.calls[-1].content) == {"values": [["Eve", "", "Open", ""]]}
    assert api.calls[-1].url.params["insertDataOption"] == "INSERT_ROWS"
    with pytest.raises(ValueError, match="no column 'City'"):
        client.append_records(BOOK, [{"City": "x"}])


def test_an_empty_sheet_gets_its_headings(api, client):
    api.routes[("GET", f"{BASE}/values:batchGet")] = {"valueRanges": [{}]}
    api.routes[("POST", f"{BASE}/values/'Leads'!A1:B:append")] = {}
    result = client.append_records(BOOK, [{"Name": "Eve", "Age": 3}])["result"]
    assert result["header_written"] == ["Name", "Age"]
    assert api.puts() == [{"range": "'Leads'!A1", "values": [["Name", "Age"]]}]


def test_updating_and_upserting(api, client):
    result = client.update_records(BOOK, {"Status": "Open"}, {"Due": "2027-03-01"})
    assert result["result"]["rows"] == [2, 5]
    assert api.puts() == [
        {"range": "'Leads'!D2", "values": [["2027-03-01"]]},
        {"range": "'Leads'!D5", "values": [["2027-03-01"]]},
    ]
    api.routes[append_route()] = {}
    result = client.upsert_records(
        BOOK, "Name", [{"Name": "ben", "Amount": 9}, {"Name": "Zoe", "Amount": 1}]
    )["result"]
    assert (result["updated"], result["added"]) == (1, 1)
    assert api.puts()[2:] == [
        {"range": "'Leads'!A3", "values": [["ben"]]},
        {"range": "'Leads'!B3", "values": [[9]]},
    ]
    with pytest.raises(ValueError, match="needs a value for 'Name'"):
        client.upsert_records(BOOK, "Name", [{"Amount": 1}])


def test_rows_are_deleted_from_the_bottom_up(api, client):
    where = {"Name": {"in": ["Ava", "Ben", "Dan"]}}
    assert client.delete_records(BOOK, where)["result"]["deleted_rows"] == 3
    spans = [c["deleteDimension"]["range"] for c in api.changes()]
    assert [(s["startIndex"], s["endIndex"]) for s in spans] == [(5, 6), (1, 3)]
    with pytest.raises(ValueError):
        client.delete_records(BOOK, {})


def test_csv_loading(api, client, tmp_path):
    source = tmp_path / "in.csv"
    source.write_text('Name;Phone\nAva;0123\n"=HYPERLINK(1)";5\n', encoding="utf-8")
    result = client.import_csv(BOOK, str(source))["result"]
    assert result == {"sheet": "in", "rows": 3, "columns": 2}
    assert api.puts()[0]["values"] == [
        ["Name", "Phone"],
        ["Ava", "'0123"],
        ["'=HYPERLINK(1)", "5"],
    ]
    same = tmp_path / "same.csv"
    same.write_text("Name,Amount,Status,Due\nEve,1,Open,\n", encoding="utf-8")
    client.import_csv(BOOK, str(same), "Leads", "append")
    # The heading is there already, so only the row goes below the last one.
    assert api.puts()[-1] == {
        "range": "'Leads'!A7",
        "values": [["Eve", "1", "Open", ""]],
    }


# ── cells ───────────────────────────────────────────────────────────────


def test_writing_starts_at_the_first_cell(api, client):
    client.write_values(
        BOOK, "Leads!B2:B2", [["a", "b"]], more=[{"range": "My sheet", "rows": [[1]]}]
    )
    assert [p["range"] for p in api.puts()] == ["'Leads'!B2", "'My sheet'!A1"]
    body = api.bodies(f"{BASE}/values:batchUpdate")[0]
    assert body["valueInputOption"] == "USER_ENTERED"
    client.write_values(BOOK, "A1", [["007"]], as_typed=False)
    assert api.puts()[-1]["values"] == [["007"]]


def test_long_ranges_are_cut_with_a_note(api, client):
    result = client.read_values(BOOK, ["Leads"], max_rows=2)["result"]
    assert len(result["values"]) == 2 and result["note"] == "The first 2 of 6 rows."


def test_finding_cells(api, client):
    result = client.find_cells(BOOK, "OPEN", "Leads", whole_cell=True)["result"]
    assert [c["cell"] for c in result["cells"]] == ["'Leads'!C2", "'Leads'!C5"]
    with pytest.raises(ValueError, match="pattern is not valid"):
        client.find_cells(BOOK, "(", regex=True)


def test_places_may_be_named(api, client):
    assert client._place(BOOK, "Rate")[0]["sheetId"] == 3
    assert client._place(BOOK, "Deals")[0]["startRowIndex"] == 4
    # Q1 is a cell and a sheet; the sheet wins.
    assert client._place(BOOK, "Q1")[0] == {"sheetId": 3}
    assert client._place(BOOK, "B2")[0]["sheetId"] == 0
    with pytest.raises(ValueError, match="Sheets: Notes, Leads, Q1"):
        client._place(BOOK, "Nope!A1")


def test_sort_keeps_the_heading(api, client):
    client.sort_rows(BOOK, "Leads", ["Status", "-Amount"])
    assert api.changes() == [
        {
            "sortRange": {
                "range": {"sheetId": 0, "startRowIndex": 1},
                "sortSpecs": [
                    {"dimensionIndex": 2, "sortOrder": "ASCENDING"},
                    {"dimensionIndex": 1, "sortOrder": "DESCENDING"},
                ],
            }
        }
    ]


def test_format_sets_only_what_was_asked(api, client):
    client.format_cells(BOOK, ["A1:B1"], bold=True, background="red", borders="outer")
    first, second = api.changes()
    assert (
        first["repeatCell"]["fields"]
        == "userEnteredFormat(textFormat.bold,backgroundColorStyle)"
    )
    assert set(second["updateBorders"]) == {"range", "top", "bottom", "left", "right"}
    with pytest.raises(ValueError):
        client.format_cells(BOOK, ["A1"])


def test_dropdown_and_checkbox(api, client):
    client.set_validation(BOOK, "C2:C", "dropdown", ["Open", "Won"], several=True)
    client.set_validation(BOOK, "C2:C", "none")
    rule = api.changes()[0]["setDataValidation"]["rule"]
    assert rule["condition"]["allowMultipleSelections"] is True
    assert rule["strict"] is True and rule["customUiMode"] == "CHIP"
    assert "rule" not in api.changes()[1]["setDataValidation"]


def test_charts_know_about_the_heading(api, client):
    client.add_chart(BOOK, "column", "Leads!A1:B6", title="T")
    client.add_chart(BOOK, "pie", "Leads!A1:B6")
    basic, pie = (c["addChart"]["chart"]["spec"] for c in api.changes())
    assert basic["basicChart"]["headerCount"] == 1
    source = basic["basicChart"]["series"][0]["series"]["sourceRange"]["sources"][0]
    assert (source["startRowIndex"], source["startColumnIndex"]) == (0, 1)
    source = pie["pieChart"]["series"]["sourceRange"]["sources"][0]
    assert source["startRowIndex"] == 1
    with pytest.raises(ValueError, match="kind is one of"):
        client.add_chart(BOOK, "radar", "A1:B6")


def test_pivot_goes_to_a_new_sheet(api, client):
    result = client.create_pivot(
        BOOK, "Leads!A1:D6", ["Status"], ["Amount"], only={"Status": ["Open"]}
    )
    assert result["result"]["pivot"] == "'Pivot of Leads'!A1"
    added, cells = api.changes()
    new = added["addSheet"]["properties"]["sheetId"]
    assert new not in (0, 3, 7) and cells["updateCells"]["start"]["sheetId"] == new
    pivot = cells["updateCells"]["rows"][0]["values"][0]["pivotTable"]
    assert pivot["rows"][0]["sourceColumnOffset"] == 2
    assert pivot["values"] == [{"sourceColumnOffset": 1, "summarizeFunction": "SUM"}]
    assert pivot["filterSpecs"][0]["filterCriteria"] == {"visibleValues": ["Open"]}


def test_a_new_sheet_gets_a_bold_frozen_heading(api, client):
    reply = {"addSheet": {"properties": {"title": "Feb", "sheetId": 55}}}
    api.routes[("POST", f"{BASE}:batchUpdate")] = {"replies": [reply]}
    client.add_sheet(BOOK, "Feb", header=["Name"], position=1)
    added, bold = api.changes()
    properties = added["addSheet"]["properties"]
    assert properties["index"] == 0
    assert properties["gridProperties"]["frozenRowCount"] == 1
    assert bold["repeatCell"]["range"] == {"sheetId": 55, "endRowIndex": 1}


# ── comments ────────────────────────────────────────────────────────────


def test_comments_name_their_cell(api, client):
    anchor = {"anchorId": "a1", "range": {**box("C5"), "sheetId": 0}}
    head = {"author": {"displayName": "Ben"}, "content": "Right?"}
    api.routes[("GET", BASE)] = {
        "sheets": [
            {"properties": {"sheetId": 0, "title": "Leads"}, "commentAnchors": [anchor]}
        ],
        "comments": [
            {"commentId": "c1", "anchorId": "a1", "status": "OPEN", "headPost": head},
            {"commentId": "c2", "status": "RESOLVED", "headPost": head},
        ],
    }
    assert client.list_comments(BOOK)["result"]["comments"] == [
        {"id": "c1", "cell": "'Leads'!C5", "by": "Ben", "text": "Right?"}
    ]
    assert len(client.list_comments(BOOK, True)["result"]["comments"]) == 2
    client.reply_comment(BOOK, "c1", resolve=True)
    assert api.changes()[-1]["addCommentReply"]["post"] == {"commentAction": "RESOLVE"}
