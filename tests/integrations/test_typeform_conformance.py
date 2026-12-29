"""Typeform provider conformance + client tests.

No network: httpx runs against a mock transport. What is real: the data
centers, forms and questions by name, changes that keep ids, summaries, CSV
files, and tokens that stay with Typeform.
"""

from __future__ import annotations

import copy
import csv

import httpx
import pytest

from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.typeform import TypeformProvider
from craftos_integrations.providers.typeform.client import (
    TypeformClient,
    field_of,
    moment,
    value_of,
)

from ._fake_api import FakeApi, Seq, check_inputs, error
from .conformance import ProviderConformance

US, EU = "https://api.typeform.com", "https://api.typeform.eu"
CRED = {"access_token": "tfp_1", "user_id": "u1", "email": "ada@acme.com", "server": US}
DEAD = {"code": "AUTHENTICATION_FAILED", "description": "authentication failed"}
CHOICES = [{"id": "c1", "ref": "s", "label": "Speed"}, {"id": "c2", "label": "Price"}]
FORM = {
    "id": "u6nXL7",
    "title": "Survey",
    "fields": [
        {"id": "f1", "ref": "r1", "type": "email", "title": "Your email?"},
        {
            "id": "f2",
            "ref": "r2",
            "type": "multiple_choice",
            "title": "What do you like?",
            "properties": {"choices": CHOICES, "randomize": True},
            "validations": {"required": True},
        },
        {
            "id": "f3",
            "ref": "r3",
            "type": "group",
            "title": "Name",
            "properties": {
                "fields": [{"id": "f4", "type": "short_text", "title": "First"}]
            },
        },
        {"id": "f5", "ref": "r5", "type": "nps", "title": "Recommend us?"},
    ],
    "logic": [{"type": "field", "ref": "r1", "actions": []}],
    "settings": {"is_public": True, "language": "en", "meta": {"title": "Old"}},
    "thankyou_screens": [{"id": "t", "ref": "default_tys", "title": "Bye"}],
    "workspace": {"href": f"{US}/workspaces/w1"},
    "_links": {
        "display": "https://acme.typeform.com/to/u6nXL7",
        "responses": "https://api.eu.typeform.com/forms/u6nXL7/responses",
    },
}
ANSWERS = "https://api.eu.typeform.com/forms/u6nXL7/responses"


def answer(field, kind, value):
    return {"field": {"id": field}, "type": kind, kind: value}


def response(number, *answers, **more):
    return {
        "response_id": f"r{number}",
        "token": f"r{number}",
        "submitted_at": "2027-01-15T10:00:00Z",
        "answers": list(answers),
        **more,
    }


@pytest.fixture
def api(monkeypatch):
    fake = FakeApi(monkeypatch)
    fake.on("GET", "/me", {"alias": "Ada", "email": "ada@acme.com"})
    fake.on(
        "GET", "/forms/u6nXL7", lambda _r: httpx.Response(200, json=copy.deepcopy(FORM))
    )
    fake.on("PUT", "/forms/u6nXL7", {**FORM})
    fake.on("GET", "/forms", {"items": [{"id": "u6nXL7", "title": "Survey"}]})
    spaces = [
        {"id": "w1", "name": "Private"},
        {"id": "w2", "name": "Marketing", "default": True},
    ]
    fake.on("GET", "/workspaces", {"items": spaces, "page_count": 1})
    fake.on("GET", "/themes", {"items": [{"id": "t1", "name": "Blue"}]})
    return fake


@pytest.fixture
def typeform(api):
    return TypeformProvider().build_client(dict(CRED), lambda _c: None)


class TestTypeformConformance(ProviderConformance):
    provider = TypeformProvider()
    credential_fixtures = [CRED, {"user_id": " U1 "}, {}]


# ── surface and connect ─────────────────────────────────────────────────


def test_every_operation_input_is_a_client_argument():
    check_inputs(TypeformProvider())


def test_connect_finds_the_data_center(api):
    provider = TypeformProvider()
    api.on("GET", f"{US}/me", error(403, DEAD))
    good, message, credential = provider.verify_token({"access_token": " tfp_1 "})
    assert good and message == "Typeform connected: ada@acme.com"
    assert credential["server"] == EU
    assert provider.identity_of(credential) == "ada@acme.com"
    api.on("GET", f"{EU}/me", error(401, DEAD))
    message = provider.verify_token({"access_token": "x"})[1]
    assert "did not accept the personal token" in message
    api.on("GET", f"{US}/me", error(403, {"description": "Missing scope"}))
    message = provider.verify_token({"access_token": "x"})[1]
    assert "Missing scope. The token has no scope" in message


def test_one_click_needs_the_public_file(monkeypatch):
    provider = TypeformProvider()
    monkeypatch.delenv("TYPEFORM_SHARED_CLIENT_ID", raising=False)
    assert provider_metadata(provider)["auth_type"] == "token"
    app = "https://craftbot.live/oauth/typeform.json"
    monkeypatch.setenv("TYPEFORM_SHARED_CLIENT_ID", app)
    assert provider_metadata(provider)["auth_type"] == "both"
    url = provider.sign_in.flow(app)._build_auth_url()[0]
    assert "client_id=https%3A%2F%2Fcraftbot.live%2Foauth%2Ftypeform.json" in url
    assert "code_challenge_method=S256" in url and "offline_access" in url


def test_a_dead_token_later_and_details_of_an_error(api, typeform):
    api.on("GET", "/themes", error(403, DEAD))
    with pytest.raises(ValueError, match="Reconnect Typeform"):
        typeform.list_themes()
    details = [{"field": "/fields/0/type", "description": "is not valid"}]
    wrong = {"code": "VALIDATION_ERROR", "description": "Bad form", "details": details}
    api.on("POST", "/forms", error(400, wrong))
    with pytest.raises(ValueError, match="Bad form; /fields/0/type is not valid"):
        typeform.create_form("T", [{"question": "Q"}])


# ── values ──────────────────────────────────────────────────────────────


def test_a_question_becomes_a_field():
    made = field_of(
        {
            "question": "Pick",
            "type": "multiple_choice",
            "choices": ["A", {"label": "B", "ref": "b"}],
            "required": True,
            "randomize": True,
            "description": "One or more",
        }
    )
    assert made == {
        "type": "multiple_choice",
        "title": "Pick",
        "validations": {"required": True},
        "properties": {
            "choices": [{"label": "A"}, {"label": "B", "ref": "b"}],
            "randomize": True,
            "description": "One or more",
        },
    }
    group = field_of({"question": "G", "type": "group", "questions": [{"title": "Q"}]})
    assert group["properties"]["fields"] == [{"type": "short_text", "title": "Q"}]
    with pytest.raises(ValueError, match="type is one of short_text"):
        field_of({"question": "Q", "type": "text"})
    with pytest.raises(ValueError, match="has no text"):
        field_of({"type": "email"})


def test_answers_as_people_read_them():
    assert value_of(answer("f", "choice", {"label": "A"})) == "A"
    assert value_of(answer("f", "choice", {"other": "Mine"})) == "Mine"
    many = {"labels": ["A", "B"], "other": "Mine"}
    assert value_of(answer("f", "choices", many)) == ["A", "B", "Mine"]
    assert value_of(answer("f", "boolean", False)) is False
    assert value_of(answer("f", "email", "a@b.c")) == "a@b.c"


def test_dates():
    assert moment("2027-01-15T10:00:00Z") == "2027-01-15T10:00:00Z"
    assert moment("2027-01-15") != moment("2027-01-15", end=True)
    assert moment(None) is None
    with pytest.raises(ValueError, match="is not a date"):
        moment("yesterday")


# ── forms by name ───────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "given",
    [
        "survey",
        "u6nXL7",
        "https://acme.typeform.com/to/u6nXL7#source=x",
        "https://admin.typeform.com/form/u6nXL7/create",
    ],
)
def test_forms_by_title_link_or_id(typeform, given):
    assert typeform._form(given)["id"] == "u6nXL7"


def test_a_form_is_kept_for_a_while_and_a_wrong_name_is_told(api, typeform):
    typeform._form("u6nXL7")
    before = len(api.calls)
    typeform._form("https://acme.typeform.com/to/u6nXL7")
    assert len(api.calls) == before
    with pytest.raises(ValueError, match="no form 'Poll'. There are: Survey"):
        typeform._form("Poll")


# ── making and changing forms ───────────────────────────────────────────


def test_a_new_form(api, typeform):
    api.on("POST", "/forms", FORM)
    made = typeform.create_form(
        "Survey",
        [{"question": "Recommend us?", "type": "nps"}],
        theme="blue",
        welcome={"title": "Hello", "button_text": "Start"},
        ending={"title": "Bye", "redirect_url": "https://acme.com"},
    )["result"]
    sent = api.json()
    assert made["link"] == "https://acme.typeform.com/to/u6nXL7"
    assert sent["workspace"] == {"href": f"{US}/workspaces/w2"}
    assert sent["theme"] == {"href": f"{US}/themes/t1"}
    assert sent["settings"] == {"is_public": True}
    assert sent["welcome_screens"][0]["properties"]["show_button"] is True
    end = sent["thankyou_screens"][0]["properties"]
    assert (
        end["button_mode"] == "redirect" and end["redirect_url"] == "https://acme.com"
    )


def test_small_changes_leave_the_questions_alone(api, typeform):
    api.on("PATCH", "/forms/u6nXL7", httpx.Response(204))
    typeform.update_form("Survey", public=False, share_text="2 minutes")
    meta = {"title": "Old", "description": "2 minutes"}
    assert api.json() == [
        {"op": "replace", "path": "/settings/is_public", "value": False},
        {"op": "replace", "path": "/settings/meta", "value": meta},
    ]
    with pytest.raises(ValueError, match="at least one thing"):
        typeform.update_form("Survey")


def test_new_questions_and_the_old_ids(api, typeform):
    new = [{"question": "Age?", "type": "number"}]
    typeform.add_questions("Survey", new, before="What do you like?")
    sent = api.json()
    assert [f.get("id") for f in sent["fields"]] == ["f1", None, "f2", "f3", "f5"]
    assert "_links" not in sent and "id" not in sent
    typeform.add_questions("Survey", new)
    assert api.json()["fields"][-1]["title"] == "Age?"


def test_a_changed_question_keeps_the_ids_of_its_choices(api, typeform):
    change = {"question": "What is best?", "choices": ["Price", "Support"]}
    typeform.update_question("Survey", "what do you like?", change)
    field = api.json()["fields"][1]
    assert field["id"] == "f2" and field["title"] == "What is best?"
    assert field["properties"]["randomize"] is True
    assert field["validations"] == {"required": True}
    assert field["properties"]["choices"] == [CHOICES[1], {"label": "Support"}]
    typeform.update_question("Survey", "First", {"required": True})
    inside = api.json()["fields"][2]["properties"]["fields"][0]
    assert inside["title"] == "First" and inside["validations"] == {"required": True}
    with pytest.raises(ValueError, match="keeps its type"):
        typeform.update_question("Survey", "First", {"type": "email"})


def test_a_deleted_question_takes_its_rules_with_it(api, typeform):
    typeform.delete_question("Survey", "r1")
    assert [f["id"] for f in api.json()["fields"]] == ["f2", "f3", "f5"]
    assert api.json()["logic"] == []
    typeform.delete_question("Survey", "f4")
    assert api.json()["fields"][2]["properties"]["fields"] == []
    with pytest.raises(ValueError, match="no question 'Nope'"):
        typeform.delete_question("Survey", "Nope")


def test_a_copy_has_no_ids(api, typeform):
    api.on("POST", "/forms", FORM)
    typeform.copy_form("Survey", "Survey B", "Marketing")
    sent = api.json()
    assert sent["title"] == "Survey B" and '"id"' not in str(sent).replace("'", '"')
    assert sent["fields"][1]["ref"] == "r2" and sent["logic"] == FORM["logic"]
    assert "thankyou_screens" not in sent or sent["thankyou_screens"] == []
    assert sent["workspace"]["href"].endswith("/w2")


def test_messages_are_changed_one_by_one(api, typeform):
    now = {"label.button.submit": "Submit", "label.button.ok": "OK"}
    api.on("GET", "/forms/u6nXL7/messages", now)
    api.on("PUT", "/forms/u6nXL7/messages", httpx.Response(204))
    typeform.update_messages("Survey", {"label.button.submit": "Send"})
    assert api.json() == {"label.button.submit": "Send", "label.button.ok": "OK"}
    with pytest.raises(ValueError, match="no message 'x'"):
        typeform.update_messages("Survey", {"x": "y"})


# ── responses ───────────────────────────────────────────────────────────


def test_responses_come_from_the_data_center_of_the_form(api, typeform):
    row = response(1, answer("f1", "email", "a@b.c"), hidden={"source": "x"})
    api.on("GET", ANSWERS, {"items": [row], "total_items": 9})
    found = typeform.list_responses("Survey", until="2027-01-15", limit=1)["result"]
    assert found["responses"][0]["answers"] == {"Your email?": "a@b.c"}
    assert found["responses"][0]["hidden"] == {"source": "x"}
    assert found["total"] == 9 and found["next"] == "r1"
    assert api.calls[-1].url.host == "api.eu.typeform.com"
    assert api.query()["response_type"] == "completed"
    with pytest.raises(ValueError, match="completed, partial or started"):
        typeform.list_responses("Survey", kind="open")


def test_a_strange_server_never_gets_the_token(typeform):
    for host in ("evil.com", "typeform.com.evil.com", "eviltypeform.com"):
        form = {"id": "x", "_links": {"responses": f"https://{host}/forms/x/responses"}}
        assert typeform._data(form) == f"{US}/forms/x"


def test_all_responses_go_into_a_file(api, typeform, tmp_path, monkeypatch):
    monkeypatch.setattr("craftos_integrations.providers.typeform.client.PAGE", 2)
    many = answer("f2", "choices", {"labels": ["Speed", "Price"]})
    gone = answer("old", "text", "kept")
    pages = [
        {"items": [response(3, many), response(2, answer("f4", "text", "Ada"))]},
        {"items": [response(1, gone, hidden={"source": "news"})]},
    ]
    api.on("GET", ANSWERS, Seq(pages))
    done = typeform.list_responses("Survey", save_to=str(tmp_path))["result"]
    assert done["saved"] == 3 and api.query()["before"] == "r2"
    with open(done["file"], encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[0]["What do you like?"] == "Speed; Price"
    assert rows[1]["First"] == "Ada" and rows[2]["old"] == "kept"
    assert rows[2]["source"] == "news" and "Name" not in rows[0]


def test_find_by_answers(api, typeform):
    api.on("POST", f"{ANSWERS}/search", Seq([error(429), {"items": []}]))
    typeform.find_responses(
        "Survey",
        answers={"What do you like?": ["Speed"], "Recommend us?": 9},
        hidden={"source": "news"},
        since="2027-01-01T00:00:00Z",
    )
    filters = api.json()["filter_group"]["filters"]
    assert filters[0] == {
        "field": "answers.f2",
        "operator": "any_of",
        "value": {"text_list": ["Speed"]},
    }
    assert filters[1]["value"] == {"number": 9} and filters[1]["operator"] == "equals"
    assert filters[2]["field"] == "hidden.source"
    assert filters[3]["value"] == {"interval": {"start": 1798761600}}
    with pytest.raises(ValueError, match="at least one thing to look for"):
        typeform.find_responses("Survey")


def test_a_summary_counts_and_averages(api, typeform):
    rows = [
        response(
            n,
            answer("f5", "number", score),
            answer("f2", "choices", {"labels": labels}),
            answer("f4", "text", name),
        )
        for n, (score, labels, name) in enumerate(
            [
                (10, ["Speed"], "Ada"),
                (9, ["Speed", "Price"], "Bob"),
                (3, ["Price"], "Eve"),
            ]
        )
    ]
    api.on("GET", ANSWERS, {"items": rows})
    found = typeform.summarize_responses("Survey")["result"]
    by_question = {q["question"]: q for q in found["questions"]}
    assert found["responses"] == 3
    nps = by_question["Recommend us?"]
    assert nps["nps"] == 33 and nps["average"] == 7.33 and nps["highest"] == 10
    assert by_question["What do you like?"]["counts"] == {"Speed": 2, "Price": 2}
    assert by_question["First"]["examples"] == ["Ada", "Bob", "Eve"]
    order = TypeformClient._count("ranking", [["A", "B"], ["A", "B"], ["B", "A"]])
    assert order == {"average_place": {"A": 1.33, "B": 1.67}}
    assert TypeformClient._count("yes_no", [True, False, True]) == {
        "counts": {"yes": 2, "no": 1}
    }


def test_files_of_people(api, typeform, tmp_path):
    api.on("GET", f"{ANSWERS}/files", httpx.Response(200, content=b"PK"))
    done = typeform.download_files("Survey", str(tmp_path))["result"]
    assert done["file"].endswith("Survey files.zip")
    api.on(
        "GET",
        f"{ANSWERS}/r1/fields/f1/files/my cv.pdf",
        httpx.Response(200, content=b"%PDF"),
    )
    path = "/forms/u6nXL7/responses/r1/fields/f1/files/my%20cv.pdf"
    done = typeform.download_files("Survey", str(tmp_path), f"https://evil.com{path}")
    assert done["result"]["file"].endswith("my cv.pdf")
    assert {c.url.host for c in api.calls} <= {
        "api.typeform.com",
        "api.eu.typeform.com",
    }
    with pytest.raises(ValueError, match="does not belong to the form"):
        typeform.download_files("Survey", str(tmp_path), "https://evil.com/x")
    api.on("GET", f"{ANSWERS}/files", httpx.Response(204))
    assert typeform.download_files("Survey", str(tmp_path))["result"]["file"] is None


# ── webhooks, workspaces, looks ─────────────────────────────────────────


def test_a_webhook_is_made_or_changed(api, typeform):
    path = "https://api.eu.typeform.com/forms/u6nXL7/webhooks/crm"
    api.on("PUT", path, {"tag": "crm"})
    with pytest.raises(ValueError, match="needs a url"):
        typeform.set_webhook("Survey", "crm")
    typeform.set_webhook("Survey", "crm", "https://example.com/tf")
    assert api.json()["event_types"] == {"form_response": True}
    old = {"url": "https://example.com/tf", "secret": "s", "enabled": True}
    api.on("GET", path, old)
    typeform.set_webhook("Survey", "crm", enabled=False)
    assert api.json()["enabled"] is False and api.json()["secret"] == "s"
    listed = "https://api.eu.typeform.com/forms/u6nXL7/webhooks"
    api.on("GET", listed, {"items": [{"tag": "crm", "secret": "s"}]})
    assert typeform.list_webhooks("Survey")["result"]["webhooks"] == [{"tag": "crm"}]


def test_forms_in_a_workspace(api, typeform):
    for forms in ({"count": 12}, [{"count": 12}]):  # Typeform documents both shapes
        api.on("GET", "/workspaces", {"items": [{"id": "w1", "forms": forms}]})
        rows = typeform.list_workspaces()["result"]["workspaces"]
        assert rows == [{"id": "w1", "forms": 12}]


def test_workspaces(api, typeform):
    api.on("PATCH", "/workspaces/w2", httpx.Response(204))
    typeform.set_workspace_member("marketing", "bob@acme.com", "viewer")
    value = {"email": "bob@acme.com", "role": "viewer"}
    assert api.json() == [{"op": "add", "path": "/members", "value": value}]
    typeform.set_workspace_member("w2", "bob@acme.com", member=False)
    assert api.json()[0]["op"] == "remove"
    with pytest.raises(ValueError, match="There are: Private, Marketing"):
        typeform.rename_workspace("Sales", "x")


def test_themes_and_pictures(api, typeform, tmp_path):
    with pytest.raises(ValueError, match="colors needs answer, button too"):
        typeform.create_theme("T", {"background": "#fff", "question": "#000"})
    api.on("GET", "/themes/t1", {"colors": {"button": "#000", "answer": "#111"}})
    api.on("PATCH", "/themes/t1", {})
    typeform.update_theme("Blue", colors={"button": "#00f"})
    assert api.json() == {"colors": {"button": "#00f", "answer": "#111"}}
    picture = tmp_path / "logo.png"
    picture.write_bytes(b"\x89PNG")
    api.on("POST", "/images", {"id": "i1", "src": "https://images.typeform.com/i1"})
    assert typeform.upload_image(str(picture))["result"]["id"] == "i1"
    assert api.json() == {"file_name": "logo.png", "image": "iVBORw=="}
    text = tmp_path / "a.txt"
    text.write_bytes(b"x")
    with pytest.raises(ValueError, match="is no picture"):
        typeform.upload_image(str(text))
