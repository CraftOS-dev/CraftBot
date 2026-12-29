"""Docusign provider conformance + client tests.

No network: httpx runs against a mock transport. What is real: the sign-in
with the user's own app, fields, people, reminders, limits, and errors inside
good answers.
"""

from __future__ import annotations

import base64
import time

import httpx
import pytest

import craftos_integrations.providers._rest as rest
from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.docusign import DocusignProvider
from craftos_integrations.providers.docusign.client import (
    moment,
    people_of,
    tabs_of,
)

from ._fake_api import FakeApi, Seq, check_inputs, error
from .conformance import ProviderConformance

CRED = {
    "kind": "oauth",
    "access_token": "t1",
    "client_id": "key1",
    "environment": "production",
    "base_uri": "https://na3.docusign.net",
    "account_id": "a1",
    "account_name": "Acme",
    "user_id": "u1",
    "email": "ada@acme.com",
}
API = "/restapi/v2.1/accounts/a1"
ONE = f"{API}/envelopes/e1"
GUID = "93be49ab-1f2c-4d5e-8a7b-f752070d71ec"
ME = {
    "sub": "u1",
    "name": "Ada",
    "email": "ada@acme.com",
    "accounts": [
        {
            "account_id": "a1",
            "account_name": "Acme",
            "is_default": True,
            "base_uri": "https://na3.docusign.net",
        },
        {
            "account_id": "a2",
            "account_name": "Side",
            "is_default": False,
            "base_uri": "https://eu.docusign.net",
        },
    ],
}
FAILED = {"errorDetails": {"errorCode": "INVALID", "message": "Not allowed."}}


@pytest.fixture
def api(monkeypatch):
    fake = FakeApi(monkeypatch)
    for server in ("account", "account-d"):
        fake.on("GET", f"https://{server}.docusign.com/oauth/userinfo", ME)
    fake.on("POST", f"{API}/envelopes", {"envelopeId": "e1", "status": "sent"})
    fake.on("PUT", ONE, {"envelopeId": "e1"})
    found = {"envelopeTemplates": [{"templateId": GUID, "name": "NDA"}]}
    fake.on("GET", f"{API}/templates", found)
    return fake


@pytest.fixture
def docusign(api):
    return DocusignProvider().build_client(dict(CRED), lambda _c: None)


@pytest.fixture
def page(monkeypatch):
    """The sign-in page, which the user passes at once."""
    seen = {}

    async def run(flow):
        seen["url"] = flow._build_auth_url()[0]
        return {"access_token": "t1", "refresh_token": "r1", "expires_in": 28800}

    monkeypatch.setattr(rest.OAuthFlow, "run", run)
    return seen


class TestDocusignConformance(ProviderConformance):
    provider = DocusignProvider()
    credential_fixtures = [CRED, {"account_id": "a1", "user_id": " U1 "}, {}]


# ── surface and connect ─────────────────────────────────────────────────


def test_every_operation_input_is_a_client_argument():
    check_inputs(DocusignProvider())


def test_connect_with_the_users_own_app(api, page):
    provider = DocusignProvider()
    form = {"integration_key": "key1", "environment": "Demo"}
    good, message, credential = provider.verify_token(form)
    assert good and message == "Docusign connected: ada@acme.com, Acme (demo)"
    start = "https://account-d.docusign.com/oauth/auth?client_id=key1"
    assert page["url"].startswith(start)
    assert "code_challenge_method=S256" in page["url"]
    assert "scope=signature+extended" in page["url"].replace("%20", "+")
    assert credential["base_uri"] == "https://na3.docusign.net"
    assert credential["refresh_token"] == "r1" and credential["client_id"] == "key1"
    assert provider.identity_of(credential) == "a1:u1"


def test_another_account_and_wrong_input(api, page):
    provider = DocusignProvider()
    form = {"integration_key": "key1", "docusign_account": "side"}
    credential = provider.verify_token(form)[2]
    assert credential["account_id"] == "a2"
    assert page["url"].startswith("https://account.docusign.com/")
    refused = provider.verify_token({**form, "docusign_account": "Nope"})
    assert "There are: Acme, Side." in refused[1]
    assert "Paste the integration key" in provider.verify_token({})[1]
    refused = provider.verify_token({**form, "environment": "test"})
    assert refused[1] == "The environment is production or demo."


def test_one_click_needs_craftbots_app(monkeypatch):
    monkeypatch.delenv("DOCUSIGN_SHARED_CLIENT_ID", raising=False)
    assert provider_metadata(DocusignProvider())["auth_type"] == "token"
    monkeypatch.setenv("DOCUSIGN_SHARED_CLIENT_ID", "shared")
    assert provider_metadata(DocusignProvider())["auth_type"] == "both"


def test_a_sign_in_is_renewed_where_it_was_made(api):
    saved = {}
    old = {**CRED, "environment": "demo", "refresh_token": "r1", "token_expiry": 1.0}
    client = DocusignProvider().build_client(old, saved.update)
    new = {"access_token": "t2", "refresh_token": "r2", "expires_in": 28800}
    api.on("POST", "https://account-d.docusign.com/oauth/token", new)
    api.on("GET", API, {"accountName": "Acme"})
    assert client.get_account()["result"]["environment"] == "demo"
    assert api.form(0)["client_id"] == "key1" and saved["refresh_token"] == "r2"


# ── values ──────────────────────────────────────────────────────────────


def test_dates():
    assert moment("2027-01-15T10:00:00+09:00") == "2027-01-15T01:00:00Z"
    first, last = moment("2027-01-15"), moment("2027-01-15", end=True)
    assert first[8:10] != last[8:10]
    with pytest.raises(ValueError, match="is not a date"):
        moment("Friday")


def test_fields_by_words_or_by_place():
    fields = [
        {"type": "signature", "at_text": "Signature:", "dx": 70},
        {"type": "text", "page": 2, "x": 100, "y": 200, "label": "Company"},
        {"type": "checkbox", "at_text": "[ ]", "value": True},
        {"type": "initials", "at_text": "Init", "required": False},
    ]
    tabs = tabs_of(fields)
    assert tabs["signHereTabs"] == [
        {
            "anchorString": "Signature:",
            "anchorUnits": "pixels",
            "anchorXOffset": "70",
            "anchorYOffset": "0",
            "optional": "false",
        }
    ]
    text = tabs["textTabs"][0]
    assert text["documentId"] == "1" and text["pageNumber"] == "2"
    assert text["tabLabel"] == "Company" and text["required"] == "true"
    assert tabs["checkboxTabs"][0]["selected"] == "true"
    assert tabs["initialHereTabs"][0]["optional"] == "true"


def test_a_dropdown_and_fields_that_miss_something():
    one = {"type": "dropdown", "at_text": "Size", "options": ["S", "M"], "value": "M"}
    items = tabs_of([one])["listTabs"][0]["listItems"]
    assert [i["selected"] for i in items] == ["false", "true"]
    with pytest.raises(ValueError, match="needs a place"):
        tabs_of([{"type": "text"}])
    with pytest.raises(ValueError, match="type is signature, initials"):
        tabs_of([{"type": "stamp", "at_text": "x"}])


def test_copies_go_out_after_all_signers():
    ada, bob = {"name": "Ada", "email": "a@x.y"}, {"name": "Bob", "email": "b@x.y"}
    people = people_of([ada, {**bob, "order": 2}], [{"name": "Eve", "email": "e@x.y"}])
    assert [p["routingOrder"] for p in people["signers"]] == ["1", "2"]
    assert people["carbonCopies"][0]["routingOrder"] == "3"
    assert people["carbonCopies"][0]["recipientId"] == "3"
    with pytest.raises(ValueError, match="needs a name and an email"):
        people_of([{"name": "Ada"}], None)


# ── errors and limits ───────────────────────────────────────────────────


def test_limits_that_come_as_400(api, docusign):
    code = {"errorCode": "BURST_APIINVOCATION_LIMIT_EXCEEDED", "message": "Too many"}
    api.on("DELETE", f"{API}/powerforms/p1", Seq([error(400, code), {}]))
    assert docusign.delete_powerform("p1")["ok"] and api.pauses == [30.0]
    code = {"errorCode": "HOURLY_APIINVOCATION_LIMIT_EXCEEDED", "message": "Too many"}
    later = str(int(time.time()) + 1800)
    api.on("DELETE", f"{API}/powerforms/p1", error(400, code, x_ratelimit_reset=later))
    with pytest.raises(ValueError, match="Try again in 30 min"):
        docusign.delete_powerform("p1")


def test_an_error_inside_a_good_answer(api, docusign):
    api.on("PUT", f"{API}/folders/recyclebin", {"envelopes": [{}, FAILED]})
    with pytest.raises(ValueError, match="Not allowed"):
        docusign.delete_envelopes(["e1", "e2"])
    api.on("GET", f"{ONE}/recipients", {"signers": [{"recipientId": "1"}]})
    api.on("PUT", f"{ONE}/recipients", {"recipientUpdateResults": [FAILED]})
    with pytest.raises(ValueError, match="Not allowed"):
        docusign.update_recipient("e1", "1", note="x")


# ── envelopes ───────────────────────────────────────────────────────────


def test_files_go_out_for_signature(api, docusign, tmp_path):
    source = tmp_path / "Vertrag.PDF"
    source.write_bytes(b"%PDF")
    signer = {"name": "Ada", "email": "ada@acme.com"}
    done = docusign.send_envelope(
        "Contract",
        [str(source)],
        [signer],
        remind_every_days=5,
        expires_in_days=30,
        send_at="2027-01-15T09:00:00Z",
    )
    sent = api.json()
    assert done["result"] == {"envelope_id": "e1", "status": "sent"}
    assert sent["status"] == "sent" and "emailBlurb" not in sent
    assert sent["documents"] == [
        {
            "documentId": "1",
            "name": "Vertrag.PDF",
            "fileExtension": "pdf",
            "documentBase64": base64.b64encode(b"%PDF").decode(),
        }
    ]
    assert sent["notification"]["reminders"]["reminderFrequency"] == "5"
    assert sent["notification"]["expirations"]["expireAfter"] == "30"
    rules = sent["workflow"]["scheduledSending"]["rules"]
    assert rules == [{"resumeDate": "2027-01-15T09:00:00Z"}]
    with pytest.raises(ValueError, match="needs a file and a person"):
        docusign.send_envelope("x", [str(source)], [])


def test_a_draft_sends_nothing(api, docusign, tmp_path):
    source = tmp_path / "a.txt"
    source.write_bytes(b"x")
    api.on("POST", f"{API}/envelopes", {"envelopeId": "e1", "status": "created"})
    done = docusign.send_envelope(
        "C", [str(source)], [{"name": "A", "email": "a@b.c"}], draft=True
    )
    assert api.json()["status"] == "created" and "Nothing was sent" in str(done)
    docusign.send_draft("e1")
    assert api.json() == {"status": "sent"}


def test_a_template_by_name_with_values(api, docusign):
    person = {
        "role": "Client",
        "name": "Ada",
        "email": "ada@acme.com",
        "values": {"Company": "Acme", "Agree": True},
    }
    docusign.send_template("nda", [person])
    role = api.json()["templateRoles"][0]
    assert api.json()["templateId"] == GUID and role["roleName"] == "Client"
    assert role["tabs"] == {
        "textTabs": [{"tabLabel": "Company", "value": "Acme"}],
        "checkboxTabs": [{"tabLabel": "Agree", "selected": "true"}],
    }
    with pytest.raises(ValueError, match="no template 'Lease'. Similar ones: NDA"):
        docusign.send_template("Lease", [person])
    with pytest.raises(ValueError, match="needs a role"):
        docusign.send_template(GUID, [{"name": "Ada", "email": "a@b.c"}])


def test_envelopes_are_listed_with_their_people(api, docusign):
    row = {
        "envelopeId": "e1",
        "emailSubject": "Contract",
        "status": "sent",
        "recipients": {
            "carbonCopies": [{"recipientId": "2", "name": "Bob", "routingOrder": "2"}],
            "signers": [
                {
                    "recipientId": "1",
                    "name": "Ada",
                    "routingOrder": "1",
                    "status": "sent",
                }
            ],
            "recipientCount": "2",
        },
    }
    api.on(
        "GET",
        f"{API}/envelopes",
        {"envelopes": [row], "nextUri": "/x", "totalSetSize": "9"},
    )
    found = docusign.list_envelopes(status="Sent", waiting_for_me=True)["result"]
    people = found["envelopes"][0]["people"]
    assert [p["name"] for p in people] == ["Ada", "Bob"]
    assert people[0]["does"] == "signs" and people[1]["does"] == "gets a copy"
    assert api.query()["folder_ids"] == "awaiting_my_signature"
    assert api.query()["status"] == "sent" and api.query()["from_date"]
    assert found["next_page"] == 1
    with pytest.raises(ValueError, match="status is one of"):
        docusign.list_envelopes(status="open")


def test_new_reminders_keep_the_expiry(api, docusign):
    path = f"{ONE}/notification"
    old = {"expirations": {"expireAfter": "60", "expireEnabled": "true"}}
    api.on("GET", path, {**old, "reminders": {"reminderEnabled": "false"}})
    api.on("PUT", path, {})
    docusign.update_envelope("e1", remind_after_days=2)
    assert api.json()["expirations"] == old["expirations"]
    assert api.json()["reminders"]["reminderDelay"] == "2"
    with pytest.raises(ValueError, match="at least one thing"):
        docusign.update_envelope("e1")


def test_void_and_send_again(api, docusign):
    docusign.cancel_envelope("e1", "The price changed")
    assert api.json() == {"status": "voided", "voidedReason": "The price changed"}
    docusign.resend_envelope("e1")
    assert api.query() == {"resend_envelope": "true"} and api.json() == {}


def test_history_and_answers(api, docusign):
    fields = [
        {"name": "Action", "value": "Signed"},
        {"name": "UserName", "value": "Ada"},
    ]
    api.on("GET", f"{ONE}/audit_events", {"auditEvents": [{"eventFields": fields}]})
    events = docusign.get_history("e1")["result"]["events"]
    assert events == [{"who": "Ada", "action": "Signed"}]
    form = [{"name": "Ada", "formData": [{"name": "Company", "value": "Acme"}]}]
    api.on("GET", f"{ONE}/form_data", {"recipientFormData": form})
    people = docusign.get_answers("e1")["result"]["people"]
    assert people == [{"name": "Ada", "answers": {"Company": "Acme"}}]


# ── documents and recipients ────────────────────────────────────────────


def test_the_signed_copy_gets_the_name_of_the_envelope(api, docusign, tmp_path):
    pdf = httpx.Response(
        200, content=b"%PDF", headers={"content-type": "application/pdf"}
    )
    api.on("GET", f"{ONE}/documents/combined", pdf)
    api.on("GET", ONE, {"emailSubject": "Contract: Acme/Bob"})
    done = docusign.download_documents("e1", str(tmp_path))["result"]
    assert done["file"].endswith(".pdf") and api.query(0)["certificate"] == "true"
    assert open(done["file"], "rb").read() == b"%PDF"
    packed = httpx.Response(200, content=b"PK")
    api.on("GET", f"{ONE}/documents/archive", packed)
    done = docusign.download_documents("e1", str(tmp_path), "archive", name="all")
    assert done["result"]["file"].endswith("all.zip")


def test_more_files_get_the_next_numbers(api, docusign, tmp_path):
    source = tmp_path / "b.pdf"
    source.write_bytes(b"x")
    rows = [{"documentId": "1"}, {"documentId": "4"}, {"documentId": "certificate"}]
    api.on("GET", f"{ONE}/documents", {"envelopeDocuments": rows})
    api.on("PUT", f"{ONE}/documents", {})
    docusign.add_documents("e1", [str(source)])
    assert api.json()["documents"][0]["documentId"] == "5"


def test_a_corrected_email_is_sent_again(api, docusign):
    row = {
        "recipientId": "1",
        "name": "Ada",
        "email": "old@acme.com",
        "routingOrder": "1",
    }
    api.on("GET", f"{ONE}/recipients", {"signers": [row]})
    api.on("PUT", f"{ONE}/recipients", {})
    docusign.update_recipient("e1", "1", email="ada@acme.com")
    new = {"recipientId": "1", "name": "Ada", "email": "ada@acme.com"}
    assert api.json() == {"signers": [new]}
    assert api.query() == {"resend_envelope": "true"}
    docusign.update_recipient("e1", "1", note="See page 3")
    assert api.query() == {}
    with pytest.raises(ValueError, match="no recipient 9"):
        docusign.update_recipient("e1", "9", note="x")


def test_more_people(api, docusign):
    api.on("GET", f"{ONE}/recipients", {"signers": [{"recipientId": "3"}]})
    api.on("POST", f"{ONE}/recipients", {})
    docusign.add_recipients("e1", [{"name": "Bob", "email": "b@x.y"}])
    assert api.json()["signers"][0]["recipientId"] == "4"


# ── templates, folders, PowerForms, bulk ────────────────────────────────


def test_a_template_shows_roles_and_labels(api, docusign):
    tabs = {"textTabs": [{"tabLabel": "Company", "tabId": "t"}], "signHereTabs": [{}]}
    signer = {"recipientId": "1", "roleName": "Client", "tabs": tabs}
    found = {"templateId": GUID, "name": "NDA", "recipients": {"signers": [signer]}}
    api.on("GET", f"{API}/templates/{GUID}", found)
    role = docusign.get_template("NDA")["result"]["roles"][0]
    assert role["role"] == "Client"
    assert role["fields"] == [
        {"type": "text", "label": "Company"},
        {"type": "signature"},
    ]


def test_a_template_from_a_file(api, docusign, tmp_path):
    source = tmp_path / "nda.docx"
    source.write_bytes(b"x")
    api.on("POST", f"{API}/templates", {"templateId": GUID, "name": "NDA"})
    roles = [{"role": "Client", "fields": [{"type": "signature", "at_text": "Sign"}]}]
    docusign.create_template("NDA", [str(source)], roles)
    signer = api.json()["recipients"]["signers"][0]
    assert signer["roleName"] == "Client" and "email" not in signer
    with pytest.raises(ValueError, match="roles with a name in role"):
        docusign.create_template("NDA", [str(source)], [{"name": "Ada"}])


def test_folders_by_path(api, docusign):
    tree = [
        {
            "folderId": "f1",
            "name": "Sales",
            "folders": [{"folderId": "f2", "name": "Old"}],
        },
        {
            "folderId": "f3",
            "name": "HR",
            "folders": [{"folderId": "f4", "name": "Old"}],
        },
    ]
    api.on("GET", f"{API}/folders", {"folders": tree})
    api.on("PUT", f"{API}/folders/f4", {})
    assert docusign.move_envelopes(["e1"], "hr/old")["result"]["folder_id"] == "f4"
    with pytest.raises(ValueError, match="Several folders match 'Old'"):
        docusign.move_envelopes(["e1"], "Old")


def test_one_template_to_many(api, docusign):
    signer = {"recipientId": "1", "roleName": "Employee"}
    api.on("GET", f"{API}/templates/{GUID}/recipients", {"signers": [signer]})
    lists = f"{API}/bulk_send_lists"
    api.on("POST", lists, {"listId": "l1"})
    api.on("POST", f"{lists}/l1/test", {"canBeSent": True})
    api.on("POST", f"{lists}/l1/send", {"batchId": "b1"})
    people = [
        {"name": "Ada", "email": "a@x.y", "values": {"Desk": 4}},
        {"name": "Bob", "email": "b@x.y"},
    ]
    done = docusign.bulk_send("NDA", people, "Policy")["result"]
    made = next(c for c in api.calls if c.url.path == lists)
    assert b'"initialValue":"4"' in made.content.replace(b": ", b":")
    assert done["batch_id"] == "b1" and done["envelopes"] == 2
    assert sum(p.endswith("/recipients") for p in api.paths()) == 1


def test_a_bulk_send_that_does_not_fit_leaves_nothing(api, docusign):
    lists = f"{API}/bulk_send_lists"
    api.on("POST", lists, {"listId": "l1"})
    refused = {"canBeSent": False, "validationErrorDetails": ["No role Staff"]}
    api.on("POST", f"{lists}/l1/test", refused)
    api.on("DELETE", f"{lists}/l1", {})
    with pytest.raises(ValueError, match="Nothing was sent. No role Staff"):
        docusign.bulk_send(GUID, [{"name": "A", "email": "a@b.c"}], "x", role="Staff")
    assert api.paths()[-1] == f"DELETE {lists}/l1"


def test_a_powerform_gives_a_link(api, docusign):
    link = "https://powerforms.docusign.net/x"
    form = {"powerFormId": "p1", "powerFormUrl": link, "isActive": "True"}
    api.on("POST", f"{API}/powerforms", form)
    made = docusign.create_powerform("Waiver", "NDA")["result"]
    assert made["link"] == link and made["active"] is True
    assert api.json()["signingMode"] == "email"
