"""Google Slides provider conformance + client tests.

No network: httpx runs against a mock transport, so the requests checked here
are the real encoded ones. What is real: choosing layouts from the content,
bullets and marked words in Google's counting, places in percent, finding
slides and elements, lending local pictures to Google and taking them back,
tables, templates and theme colors.
"""

from __future__ import annotations

import inspect
import json
from typing import Any, Dict, List

import httpx
import pytest

import craftos_integrations.providers._google_api as api_mod
import craftos_integrations.providers.google_slides.client as client_mod
from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.google_slides import GoogleSlidesProvider
from craftos_integrations.providers.google_slides import _parts as part
from craftos_integrations.providers.google_slides.client import GoogleSlidesClient

from .conformance import ProviderConformance

CRED = {
    "access_token": "tok",
    "refresh_token": "ref",
    "token_expiry": 9999999999.0,
    "client_id": "cid",
    "client_secret": "sec",
    "email": "ann@acme.com",
}
DECK = "1EAYk18WDjIG-zp_0vLm3CsfQh_i8eXc67Jo2O9C6Vuc"
BASE = f"/v1/presentations/{DECK}"
WIDE, HIGH = 9_144_000, 5_143_500
PAGE = (float(WIDE), float(HIGH))


def text(words: str) -> Dict[str, Any]:
    size = part.units(words) + 1
    return {
        "textElements": [
            {"endIndex": size, "paragraphMarker": {}},
            {"endIndex": size, "textRun": {"content": words + "\n"}},
        ]
    }


def element(name: str, box=(10, 20, 40, 50), **more: Any) -> Dict[str, Any]:
    left, top, width, height = box
    return {
        "objectId": name,
        "size": {
            "width": {"magnitude": WIDE * width / 100, "unit": "EMU"},
            "height": {"magnitude": HIGH * height / 100, "unit": "EMU"},
        },
        "transform": {
            "scaleX": 1,
            "scaleY": 1,
            "translateX": WIDE * left / 100,
            "translateY": HIGH * top / 100,
            "unit": "EMU",
        },
        **more,
    }


def place(name: str, kind: str, words: str = "", index: int = 0, **more: Any):
    shape: Dict[str, Any] = {
        "shapeType": "TEXT_BOX",
        "placeholder": {"type": kind, "index": index},
    }
    if words:
        shape["text"] = text(words)
    return element(name, shape=shape, **more)


def layout(name: str, *places: Dict[str, Any], shown: str = "") -> Dict[str, Any]:
    return {
        "objectId": f"L_{name}",
        "layoutProperties": {"name": name, "displayName": shown or name.title()},
        "pageElements": list(places),
    }


LAYOUTS = [
    layout("BLANK"),
    layout("TITLE", place("a", "CENTERED_TITLE"), place("b", "SUBTITLE")),
    layout("TITLE_ONLY", place("a", "TITLE")),
    layout("TITLE_AND_BODY", place("a", "TITLE"), place("b", "BODY")),
    layout(
        "TITLE_AND_TWO_COLUMNS",
        place("a", "TITLE"),
        place("b", "BODY"),
        place("c", "BODY", index=1, box=(52, 25, 44, 60)),
    ),
]
TABLE = {
    "rows": 2,
    "columns": 2,
    "tableRows": [
        {"tableCells": [{"text": text("Year")}, {"text": text("Sales")}]},
        {"tableCells": [{"text": text("2026")}, {}]},
    ],
}


def slide(name: str, *elements: Dict[str, Any], notes: str = "") -> Dict[str, Any]:
    note = {"objectId": f"n_{name}", "shape": {"text": text(notes)} if notes else {}}
    return {
        "objectId": name,
        "slideProperties": {
            "layoutObjectId": "L_TITLE",
            "notesPage": {
                "notesProperties": {"speakerNotesObjectId": f"n_{name}"},
                "pageElements": [note],
            },
        },
        "pageElements": list(elements),
    }


ABOUT = {
    "title": "Plan",
    "pageSize": {
        "width": {"magnitude": WIDE, "unit": "EMU"},
        "height": {"magnitude": HIGH, "unit": "EMU"},
    },
    "layouts": LAYOUTS,
    "slides": [
        slide("s1", place("t1", "CENTERED_TITLE", "Acme 😀 2027"), notes="Hello"),
        slide(
            "s2",
            place("t2", "TITLE", "Goals"),
            place("b2", "BODY", "Grow. Grow more."),
            element("i2", image={"sourceUrl": "https://a.co/x.png"}),
            element("tb", table=TABLE),
        ),
        slide("s3", element("g", elementGroup={"children": [element("k", image={})]})),
    ],
}


class Seq(list):
    """One answer per call; the last one repeats."""


class Api:
    """Scripted Google: ``routes[(method, path)]`` is a body, a Response, a
    Seq of them, or a function of the request."""

    def __init__(self) -> None:
        self.routes: Dict[Any, Any] = {
            ("GET", BASE): ABOUT,
            ("POST", f"{BASE}:batchUpdate"): {"replies": [{}] * 50},
        }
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

    def changes(self, kind: str = "") -> List[Dict[str, Any]]:
        """Every request of every batchUpdate, or those of one kind."""
        out = [
            r
            for c in self.calls
            if c.url.path.endswith(":batchUpdate")
            for r in json.loads(c.content)["requests"]
        ]
        return [r[kind] for r in out if kind in r] if kind else out


@pytest.fixture
def api(monkeypatch):
    fake = Api()
    real = httpx.Client

    def request(method, url, **kwargs):
        timeout = kwargs.pop("timeout", None)
        with real(transport=httpx.MockTransport(fake), timeout=timeout) as http:
            return http.request(method, url, **kwargs)

    def get(url, follow_redirects=False, **kwargs):
        kwargs.pop("timeout", None)
        with real(transport=httpx.MockTransport(fake)) as http:
            return http.get(url, **kwargs)

    monkeypatch.setattr(api_mod.httpx, "request", request)
    monkeypatch.setattr(client_mod.httpx, "get", get)
    monkeypatch.setattr(api_mod.time, "sleep", lambda s: None)
    return fake


@pytest.fixture
def client():
    return GoogleSlidesProvider().build_client(dict(CRED), lambda c: None)


class TestGoogleSlidesConformance(ProviderConformance):
    provider = GoogleSlidesProvider()
    credential_fixtures = [CRED, {"email": " A@B.co "}, {}]


# ── surface ─────────────────────────────────────────────────────────────


def test_every_operation_input_is_a_client_argument():
    client = GoogleSlidesClient()
    for op in GoogleSlidesProvider().operations():
        method = inspect.getclosurevars(op.fn).nonlocals["method"]
        params = inspect.signature(getattr(client, method)).parameters
        assert set(op.input_schema) <= set(params), op.name
        needed = {n for n, p in params.items() if p.default is inspect.Parameter.empty}
        required = {k for k, s in op.input_schema.items() if s["required"]}
        assert required == needed, op.name


def test_sign_in_asks_for_the_drive_permission_only():
    provider = GoogleSlidesProvider()
    assert provider_metadata(provider)["auth_type"] == "oauth"
    assert provider.oauth_spec().scopes == (
        "https://www.googleapis.com/auth/drive",
        "https://www.googleapis.com/auth/userinfo.email",
    )


# ── text ────────────────────────────────────────────────────────────────


def test_marked_words_in_googles_counting():
    plain, runs = part.marked("😀 **big** and [here](https://a.co/x)")
    assert plain == "😀 big and here"
    # The emoji counts as two.
    assert runs == [
        (3, 6, {"bold": True}),
        (11, 15, {"link": {"url": "https://a.co/x"}}),
    ]


def test_lists_become_bullets_after_the_styles():
    out = part.text_requests("x", ["**One**", ["- deeper"], "Two"])
    assert [next(iter(r)) for r in out] == [
        "insertText",
        "updateTextStyle",
        "createParagraphBullets",
    ]
    assert out[0]["insertText"]["text"] == "One\n\tdeeper\nTwo"
    assert [next(iter(r)) for r in part.text_requests("x", "Plain")] == ["insertText"]
    assert part.text_requests("x", "", replace=True) == [
        {"deleteText": {"objectId": "x", "textRange": {"type": "ALL"}}}
    ]


def test_reading_bullets():
    def line(words, level=None):
        bullet = {} if level is None else {"bullet": {"nestingLevel": level}}
        return [{"paragraphMarker": bullet}, {"textRun": {"content": words + "\n"}}]

    content = {"textElements": [*line("A"), *line("B", 0), *line("C", 1), *line("")]}
    assert part.read_text(content) == "A\n- B\n  - C"
    assert part.read_text(None) == ""


def test_colors():
    assert part.color("accent1") == {"themeColor": "ACCENT1"}
    assert part.color("#f00") == {"rgbColor": {"red": 1.0, "green": 0.0, "blue": 0.0}}
    assert part.solid("white", 50)["solidFill"]["alpha"] == 0.5
    with pytest.raises(ValueError):
        part.color("mauve")


# ── places ──────────────────────────────────────────────────────────────


def test_places_in_percent_there_and_back():
    box = {"left": 10.0, "top": 20.0, "width": 40.0, "height": 50.0}
    assert part.box_of(element("e"), PAGE) == box
    made = part.placed("s", box, PAGE)
    assert part.box_of(made, PAGE) == box
    wider = {**box, "left": 0, "width": 80}
    move = part.moved(element("e"), wider, PAGE)
    assert (move["scaleX"], move["scaleY"], move["translateX"]) == (2, 1, 0)
    with pytest.raises(ValueError):
        part.placed("s", {**box, "width": 0}, PAGE)


def test_moving_keeps_a_turned_element_turned(api, client):
    turned = element("i2", image={})
    turned["transform"] = {"shearX": -1, "shearY": 1, "translateX": 0, "unit": "EMU"}
    api.routes[("GET", BASE)] = {**ABOUT, "slides": [slide("s1", turned)]}
    client.move_element(DECK, "i2", left=50)
    move = api.changes("updatePageElementTransform")[0]["transform"]
    assert (move["shearX"], move["shearY"], move["scaleX"]) == (-1, 1, 0)
    assert move["translateX"] == WIDE / 2


# ── finding things ──────────────────────────────────────────────────────


def test_slides_and_elements_are_found(client):
    assert client._slide(ABOUT, 2)["objectId"] == "s2"
    assert client._slide(ABOUT, "s3")["objectId"] == "s3"
    assert client._slide(ABOUT, -1)["objectId"] == "s3"
    with pytest.raises(ValueError, match="has 3 slides"):
        client._slide(ABOUT, 4)
    assert client._element(ABOUT, "k")[1]["objectId"] == "s3"  # inside a group
    assert client._element(ABOUT, "body", 2)[0]["objectId"] == "b2"
    assert client._element(ABOUT, "title", 1)[0]["objectId"] == "t1"
    with pytest.raises(ValueError, match="has no 'subtitle'. It has: title t2"):
        client._element(ABOUT, "subtitle", 2)


def test_reading_a_deck(api, client):
    result = client.get_presentation(DECK)["result"]
    assert result["slides"][0] == {
        "slide": 1,
        "title": "Acme 😀 2027",
        "layout": "Title",
        "notes": "Hello",
    }
    assert result["slides"][1]["text"] == "Grow. Grow more.\nYear | Sales\n2026 | "
    assert result["slides"][1]["holds"] == ["image"]
    items = client.get_slide(DECK, 2)["result"]["elements"]
    assert items[0] == {
        "id": "t2",
        "kind": "title",
        "left": 10.0,
        "top": 20.0,
        "width": 40.0,
        "height": 50.0,
        "text": "Goals",
    }
    assert items[3]["cells"] == [["Year", "Sales"], ["2026", ""]]


# ── building slides ─────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "content, name",
    [
        ({"title": "A", "subtitle": "B"}, "title"),
        ({"title": "A"}, "title"),
        ({"title": "A", "body": "B"}, "title_and_body"),
        ({"title": "A", "body": "B", "image": "x"}, "two_columns"),
        ({"title": "A", "left": "B", "right": "C"}, "two_columns"),
        ({"title": "A", "table": [[1]]}, "title_only"),
        ({"image": "x"}, "blank"),
    ],
)
def test_the_layout_follows_from_the_content(content, name):
    assert part.guess_layout(content) == name


def test_new_slides_fill_their_places(api, client):
    client.add_slides(DECK, [{"title": "A", "body": ["x", "y"]}], position=2)
    created = api.changes("createSlide")[0]
    assert created["insertionIndex"] == 1
    assert created["slideLayoutReference"] == {"layoutId": "L_TITLE_AND_BODY"}
    ids = {
        m["layoutPlaceholder"]["type"]: m["objectId"]
        for m in created["placeholderIdMappings"]
    }
    texts = {t["objectId"]: t["text"] for t in api.changes("insertText")}
    assert texts == {ids["TITLE"]: "A", ids["BODY"]: "x\ny"}
    assert not api.changes("deleteObject")  # nothing is left empty


def test_a_picture_takes_the_empty_column(api, client):
    client.add_slides(
        DECK, [{"title": "A", "body": "B", "image": "https://a.co/x.png"}]
    )
    image = api.changes("createImage")[0]
    assert part.box_of(image["elementProperties"], PAGE)["left"] == 52
    created = api.changes("createSlide")[0]["placeholderIdMappings"]
    second = next(m for m in created if m["layoutPlaceholder"]["index"] == 1)
    assert api.changes("deleteObject") == [{"objectId": second["objectId"]}]


def test_a_theme_of_its_own(api, client):
    own = [
        layout("CUSTOM_1", place("a", "TITLE"), place("b", "BODY"), shown="Content"),
        layout("CUSTOM_2", place("a", "TITLE"), shown="Cover"),
    ]
    api.routes[("GET", BASE)] = {**ABOUT, "layouts": own}
    client.add_slides(DECK, [{"title": "A", "body": "B", "table": [["x"]]}])
    assert api.changes("createSlide")[0]["slideLayoutReference"]["layoutId"] == (
        "L_CUSTOM_1"
    )
    # One wide body only: it moves over, and the table stands beside it.
    assert api.changes("updatePageElementTransform")
    table = api.changes("createTable")[0]["elementProperties"]
    assert part.box_of(table, PAGE)["left"] == 52
    client.add_slides(DECK, [{"layout": "cover", "title": "A"}])
    with pytest.raises(ValueError, match="It has: Content, Cover"):
        client.add_slides(DECK, [{"layout": "nope", "title": "A"}])
    with pytest.raises(ValueError, match="no layout with room"):
        client.add_slides(DECK, [{"title": "A", "left": "B", "right": "C"}])


@pytest.mark.parametrize(
    "content, words",
    [
        ({"titel": "A"}, "Unknown part titel"),
        ({"table": [[1]], "image": "https://a.co/x.png"}, "one image, table or chart"),
        ({"layout": "blank", "title": "A"}, "has no title"),
        ({"layout": "title_and_body", "left": "A", "right": "B"}, "no two columns"),
        ({"title": "A", "chart": {"spreadsheet": "x"}}, "chart_id"),
        ({"table": []}, None),
    ],
)
def test_wrong_slides_are_named(api, client, content, words):
    if words is None:
        client.add_slides(DECK, [content])
        return
    with pytest.raises(ValueError, match=f"Slide 1 of the list: .*{words}"):
        client.add_slides(DECK, [content])
    assert not api.changes()


def test_a_new_deck_loses_the_first_empty_slide(api, client):
    new = "N" * 30
    path = f"/v1/presentations/{new}"
    api.routes[("POST", "/v1/presentations")] = {"presentationId": new}
    api.routes[("GET", path)] = {**ABOUT, "slides": [{"objectId": "first"}]}
    api.routes[("POST", f"{path}:batchUpdate")] = {}
    result = client.create_presentation("Plan", ["Cover", {"title": "A"}])["result"]
    assert result["slides"] == 2 and result["link"].endswith(f"{new}/edit")
    assert api.changes("deleteObject")[-1] == {"objectId": "first"}
    # A mistake in a slide leaves a file, so the answer says so.
    result = client.create_presentation("Plan", [{"titel": "A"}])["result"]
    assert "not finished: Slide 1" in result["note"]


def test_notes_are_replaced(api, client):
    client.set_notes(DECK, {"1": "New", "2": "First"})
    assert api.changes("deleteText") == [
        {"objectId": "n_s1", "textRange": {"type": "ALL"}}
    ]
    assert [t["objectId"] for t in api.changes("insertText")] == ["n_s1", "n_s2"]


def test_moving_slides_counts_from_before_the_move(api, client):
    client.move_slides(DECK, [1], 3)
    client.move_slides(DECK, [3, 2], 1)
    assert api.changes("updateSlidesPosition") == [
        {"slideObjectIds": ["s1"], "insertionIndex": 3},
        {"slideObjectIds": ["s2", "s3"], "insertionIndex": 0},
    ]


# ── pictures ────────────────────────────────────────────────────────────


def test_a_local_picture_is_lent_and_taken_back(api, client, tmp_path):
    source = tmp_path / "logo.png"
    source.write_bytes(b"\x89PNG")
    api.routes[("POST", "/upload/drive/v3/files")] = {"id": "tmp1"}
    api.routes[("POST", "/drive/v3/files/tmp1/permissions")] = {}
    api.routes[("DELETE", "/drive/v3/files/tmp1")] = httpx.Response(204)
    client.add_image(DECK, 1, str(source), alt_text="Logo")
    assert api.changes("createImage")[0]["url"].endswith("&id=tmp1")
    assert api.calls[-1].method == "DELETE"
    # It is taken back as well when Google refuses the picture.
    api.routes[("POST", f"{BASE}:batchUpdate")] = httpx.Response(
        400, json={"error": {"message": "Bad picture"}}
    )
    with pytest.raises(ValueError, match="Bad picture"):
        client.add_image(DECK, 1, str(source))
    assert api.calls[-1].method == "DELETE"
    # And when the company forbids public links.
    api.routes[("POST", "/drive/v3/files/tmp1/permissions")] = httpx.Response(
        403, json={"error": {"message": "Sharing is off."}}
    )
    with pytest.raises(ValueError, match="web address instead"):
        client.add_image(DECK, 1, str(source))
    assert api.calls[-1].method == "DELETE"
    with pytest.raises(ValueError, match="PNG, JPG or GIF"):
        client.add_image(DECK, 1, "notes.txt")


def test_slide_images(api, client, tmp_path):
    for name in ("s1", "s2"):
        path = f"{BASE}/pages/{name}/thumbnail"
        api.routes[("GET", path)] = {"contentUrl": "https://thumb.example/x"}
    api.routes[("GET", "/x")] = httpx.Response(200, content=b"PNG")
    for expected in ("slide-02.png", "slide-02-2.png"):
        rows = client.save_slide_images(DECK, str(tmp_path), [2])["result"]["images"]
        assert rows[0]["slide"] == 2 and rows[0]["file"].endswith(expected)
        assert (tmp_path / expected).read_bytes() == b"PNG"


# ── changing texts ──────────────────────────────────────────────────────


def test_replacing_a_text_says_what_it_was(api, client):
    result = client.set_text(DECK, "body", ["a"], slide=2)["result"]
    assert result == {"element": "b2", "before": "Grow. Grow more."}
    assert [next(iter(r)) for r in api.changes()] == [
        "deleteText",
        "insertText",
        "createParagraphBullets",
    ]
    with pytest.raises(ValueError, match="holds no text"):
        client.set_text(DECK, "i2", "x")


def test_styling_some_words(api, client):
    client.format_text(DECK, "title", slide=1, only="2027", color="accent1")
    style = api.changes("updateTextStyle")[0]
    # "Acme 😀 2027": the emoji counts as two, so the year starts at 8.
    assert style["textRange"] == {
        "type": "FIXED_RANGE",
        "startIndex": 8,
        "endIndex": 12,
    }
    client.format_text(DECK, "b2", only="grow", bold=True)
    assert len(api.changes("updateTextStyle")) == 3
    client.format_text(DECK, "tb", font="Roboto")  # every written cell
    assert len(api.changes("updateTextStyle")) == 6
    with pytest.raises(ValueError, match="does not contain"):
        client.format_text(DECK, "b2", only="shrink", bold=True)


def test_templates(api, client):
    reply = [
        {"replaceAllShapesWithImage": {"occurrencesChanged": 1}},
        {"replaceAllText": {"occurrencesChanged": 2}},
        {"replaceAllText": {}},
    ]
    api.routes[("POST", f"{BASE}:batchUpdate")] = {"replies": reply}
    result = client.fill_template(
        DECK,
        values={"client": "Acme", "{{date}}": "Today"},
        images={"logo": "https://a.co/l.png"},
    )["result"]
    assert result["filled"] == {"logo": 1, "client": 2, "{{date}}": 0}
    assert "{{date}}" in result["note"]
    found = [r["containsText"]["text"] for r in api.changes("replaceAllText")]
    assert found == ["{{client}}", "{{date}}"]


# ── tables, look, comments ──────────────────────────────────────────────


def test_tables(api, client):
    client.add_table(DECK, 1, [["Year", None], [2026, "12"]])
    created = api.changes("createTable")[0]
    assert (created["rows"], created["columns"]) == (2, 2)
    assert [t["text"] for t in api.changes("insertText")] == ["Year", "2026", "12"]
    api.calls.clear()
    client.update_table(
        DECK,
        "table",
        [{"row": 2, "column": 2, "text": 9}, {"row": 1, "column": 1, "text": "Y"}],
        slide=2,
    )
    # Only a cell with a text is emptied first; Google refuses to empty nothing.
    assert [next(iter(r)) for r in api.changes()] == [
        "insertText",
        "deleteText",
        "insertText",
    ]
    with pytest.raises(ValueError, match="2 rows and 2 columns"):
        client.update_table(DECK, "tb", [{"row": 3, "column": 1, "text": "x"}])


def test_table_rows_come_and_go(api, client):
    result = client.change_table_size(DECK, "tb", add_rows=2, after=0)["result"]
    assert result == {"rows": 4, "columns": 2}
    inserted = api.changes("insertTableRows")[0]
    assert inserted["insertBelow"] is False and inserted["number"] == 2
    client.change_table_size(DECK, "tb", delete_columns=[1, 2])
    gone = api.changes("deleteTableColumn")
    assert [g["cellLocation"]["columnIndex"] for g in gone] == [1, 0]


def test_theme_colors_keep_the_others(api, client):
    scheme = [{"type": t, "color": {"red": 0.5}} for t in part.THEME]
    api.routes[("GET", BASE)] = {
        "masters": [
            {"objectId": "m", "pageProperties": {"colorScheme": {"colors": scheme}}}
        ]
    }
    client.set_look(DECK, {"accent": "#ff0000"})
    sent = api.changes("updatePageProperties")[0]
    colors = {
        c["type"]: c["color"] for c in sent["pageProperties"]["colorScheme"]["colors"]
    }
    assert len(colors) == 12 and colors["DARK1"] == {"red": 0.5}
    assert colors["ACCENT1"] == {"red": 1.0, "green": 0.0, "blue": 0.0}
    with pytest.raises(ValueError, match="Unknown theme color"):
        client.set_look(DECK, {"shiny": "red"})


def test_lines_may_go_up_and_left(api, client):
    client.add_line(DECK, 1, 60, 50, 10, 20, arrow=True, color="gray")
    made = api.changes("createLine")[0]["elementProperties"]
    assert (made["transform"]["scaleX"], made["transform"]["scaleY"]) == (-1, -1)
    assert made["size"]["width"]["magnitude"] == WIDE // 2
    assert api.changes("updateLineProperties")[0]["lineProperties"]["endArrow"]


def test_videos(api, client):
    for link in (
        "https://youtu.be/7U3axjORYZ0?t=3",
        "https://www.youtube.com/watch?a=b&v=7U3axjORYZ0",
    ):
        client.add_video(DECK, 1, link)
    client.add_video(DECK, 1, f"https://drive.google.com/file/d/{DECK}/view")
    made = api.changes("createVideo")
    assert [(m["source"], m["id"]) for m in made] == [
        ("YOUTUBE", "7U3axjORYZ0"),
        ("YOUTUBE", "7U3axjORYZ0"),
        ("DRIVE", DECK),
    ]


def test_comments_name_their_slide(api, client):
    head = {"author": {"displayName": "Ben"}, "content": "Right?"}
    api.routes[("GET", BASE)] = {
        "slides": [
            {"objectId": "s1"},
            {"objectId": "s2", "commentAnchors": [{"anchorId": "a"}]},
        ],
        "comments": [
            {"commentId": "c1", "anchorId": "a", "status": "OPEN", "headPost": head},
            {"commentId": "c2", "status": "RESOLVED", "headPost": head},
        ],
    }
    assert client.list_comments(DECK)["result"]["comments"] == [
        {"id": "c1", "slide": 2, "by": "Ben", "text": "Right?"}
    ]
