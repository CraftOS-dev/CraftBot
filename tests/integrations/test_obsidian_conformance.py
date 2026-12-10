"""Obsidian provider conformance + vault, connect, CLI and listener tests.

Everything runs on a real temporary vault on disk (notes, a .obsidian
settings folder, Obsidian's vault list), so what is tested is what ships:
link resolution and rewriting on rename and move, surgical property edits,
tags, tasks in the Tasks plugin and Dataview formats with recurrence,
daily and periodic notes from the vault's settings and templates,
attachments, Canvas, Bases, the trash, search syntax, the Obsidian CLI
(its subprocess faked), and the listener (watched folders, the watch tag,
the agent's own edits left out, cursor round trip).
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import subprocess
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List

import pytest

import craftos_integrations.providers.obsidian._files as files_mod
import craftos_integrations.providers.obsidian.app as app_mod
import craftos_integrations.providers.obsidian.listener as listener_mod
import craftos_integrations.providers.obsidian.vault as vault_mod
from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.obsidian import ObsidianProvider
from craftos_integrations.providers.obsidian.client import (
    ObsidianClient,
    ObsidianConfig,
)
from craftos_integrations.providers.obsidian.listener import ObsidianListener
from craftos_integrations.providers.obsidian.markdown import (
    edit_properties,
    note_properties,
    parse_task_text,
    property_lines,
    scan_inline_tags,
    scan_links,
)
from craftos_integrations.providers.obsidian.moment import format_moment, week_of_year

from .conformance import ProviderConformance


def run(coro):
    return asyncio.run(coro)


def write(root: Path, rel: str, text: str) -> Path:
    path = root.joinpath(*rel.split("/"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def read(root: Path, rel: str) -> str:
    return root.joinpath(*rel.split("/")).read_text(encoding="utf-8")


def age(path: Path, seconds: float) -> None:
    ts = time.time() - seconds
    os.utime(path, (ts, ts))


@pytest.fixture
def vault(tmp_path, monkeypatch) -> Path:
    root = tmp_path / "Work Vault"
    cfg = root / ".obsidian"
    cfg.mkdir(parents=True)
    (cfg / "app.json").write_text(
        json.dumps(
            {
                "newFileLocation": "folder",
                "newFileFolderPath": "Inbox",
                "attachmentFolderPath": "./assets",
            }
        ),
        encoding="utf-8",
    )
    (cfg / "daily-notes.json").write_text(
        json.dumps(
            {
                "folder": "Daily",
                "format": "YYYY/MM/YYYY-MM-DD",
                "template": "Templates/Daily",
            }
        ),
        encoding="utf-8",
    )
    (cfg / "templates.json").write_text(
        json.dumps({"folder": "Templates"}), encoding="utf-8"
    )
    (cfg / "types.json").write_text(
        json.dumps(
            {"types": {"pages": "number", "read": "checkbox", "authors": "multitext"}}
        ),
        encoding="utf-8",
    )
    write(
        root,
        "Templates/Daily.md",
        "---\ntype: daily\n---\n# {{date:dddd, MMMM Do}}\n\n## Log\n",
    )
    write(
        root,
        "Templates/Project.md",
        "---\nstatus: active\n---\n# {{title}}\n\nStarted {{date:YYYY}}\n",
    )
    write(
        root,
        "Projects/Website relaunch.md",
        '---\nstatus: active\ndue: 2026-12-20\n# keep this comment\nowner: "[[Ada Lovelace]]"\ntags:\n  - project\n---\n'
        "# Website relaunch\n\nLed by [[Ada Lovelace|Ada]]. See [[Plan#Phase 1]].\n\n"
        "## Tasks\n- [ ] Draft the brief 📅 2026-12-10 #work\n- [x] Kickoff ✅ 2026-12-01\n\n"
        "## Notes\nAda Lovelace said hi. #idea\n\n```\n[[Not a link]] #notatag\n```\n",
    )
    write(
        root,
        "Projects/Plan.md",
        "# Plan\n\n## Phase 1\nShip it. Back to [[Website relaunch]].\n",
    )
    write(
        root,
        "People/Ada Lovelace.md",
        "---\naliases:\n  - Ada\n---\n# Ada\n\nWorks on ![[diagram.png]].\n",
    )
    write(root, "People/assets/diagram.png", "png")
    write(root, "Archive/Plan.md", "# Old plan\n")
    write(root, "Lonely.md", "Nobody links here.\n")
    write(root, ".hidden/secret.md", "hidden")
    registry = tmp_path / "obsidian" / "obsidian.json"
    registry.parent.mkdir()
    registry.write_text(
        json.dumps(
            {
                "vaults": {
                    "a1b2c3d4e5f60718": {
                        "path": str(root),
                        "ts": 1765000000000,
                        "open": True,
                    },
                    "ffffffffffffffff": {
                        "path": str(tmp_path / "Gone"),
                        "ts": 1766000000000,
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(vault_mod, "registry_files", lambda: [registry])
    return root


def make_client(root: Path) -> ObsidianClient:
    client = ObsidianClient()
    client.bind_credential(
        {
            "vault_path": str(root),
            "vault_name": root.name,
            "vault_id": "a1b2c3d4e5f60718",
        },
        lambda c: None,
    )
    return client


def res(envelope: Dict[str, Any]) -> Any:
    assert envelope.get("ok") is True, envelope
    return envelope["result"]


# ── conformance ─────────────────────────────────────────────────────────


class TestObsidianConformance(ProviderConformance):
    provider = ObsidianProvider()
    credential_fixtures = [
        {"vault_path": "C:\\Users\\Ada\\Work Vault", "vault_name": "Work Vault"},
        {"vault_path": "/home/ada/Notes/", "vault_name": "Notes"},
        {},
    ]


def test_identity_and_alias():
    provider = ObsidianProvider()
    assert provider.identity_of({"vault_path": "/home/Ada/Notes/"}) == "/home/ada/notes"
    assert provider.identity_of({}) is None
    assert provider.default_alias({"vault_name": "Work Vault"}) == "Work Vault"
    assert provider.default_alias({"vault_path": "/x/Second Brain"}) == "Second Brain"


def test_connect_ui_metadata():
    meta = provider_metadata(ObsidianProvider())
    assert meta["auth_type"] == "token"
    assert [f["key"] for f in meta["fields"]] == ["vault"]
    assert meta["fields"][0]["placeholder"].startswith("(optional")
    assert any("Command line interface" in step for step in meta["connect_help"])


def test_operation_inputs_match_client_signatures(vault):
    client = make_client(vault)
    ops = ObsidianProvider().operations()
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
    assert 15 <= len([op for op in ops if "obsidian" in op.tags]) <= 25


# ── connecting a vault ──────────────────────────────────────────────────


def test_connect_empty_picks_the_vault_opened_last(vault):
    ok, message, cred = ObsidianProvider().verify_token({"vault": ""})
    assert ok, message
    assert cred == {
        "vault_path": str(vault),
        "vault_name": "Work Vault",
        "vault_id": "a1b2c3d4e5f60718",
    }
    assert "Work Vault" in message


def test_connect_by_name_id_link_and_path(vault, tmp_path):
    provider = ObsidianProvider()
    assert provider.verify_token({"vault": "work vault"})[2]["vault_path"] == str(vault)
    assert provider.verify_token({"vault": "a1b2c3d4e5f60718"})[2]["vault_path"] == str(
        vault
    )
    assert provider.verify_token({"vault": "obsidian://open?vault=Work%20Vault"})[2][
        "vault_path"
    ] == str(vault)
    other = tmp_path / "Side"
    (other / ".obsidian").mkdir(parents=True)
    ok, _, cred = provider.verify_token({"vault": str(other)})
    assert ok and cred["vault_name"] == "Side" and cred["vault_id"] == ""


def test_connect_refusals(vault, tmp_path):
    provider = ObsidianProvider()
    ok, message, _ = provider.verify_token({"vault": "Personal"})
    assert not ok and "Work Vault" in message
    plain = tmp_path / "Plain folder"
    plain.mkdir()
    ok, message, _ = provider.verify_token({"vault": str(plain)})
    assert not ok and "Open it once in Obsidian" in message
    ok, message, _ = provider.verify_token({"vault": str(tmp_path / "nope" / "x")})
    assert not ok and "No folder" in message


def test_connect_without_any_vaults(monkeypatch, tmp_path):
    monkeypatch.setattr(vault_mod, "registry_files", lambda: [tmp_path / "none.json"])
    ok, message, _ = ObsidianProvider().verify_token({"vault": ""})
    assert not ok and "full path" in message


def test_missing_vault_folder_is_explained(tmp_path):
    client = make_client(tmp_path / "Moved away")
    assert "connect it again" in client.list_notes()["error"]


# ── markdown building blocks ───────────────────────────────────────────


def test_moment_formats_and_weeks():
    d = date(2026, 12, 7)
    assert format_moment(d, "YYYY/MM/YYYY-MM-DD") == "2026/12/2026-12-07"
    assert format_moment(d, "dddd, MMMM Do [week] ww") == "Monday, December 7th week 50"
    assert format_moment(date(2027, 1, 1), "gggg-[W]ww") == "2027-W01"
    assert format_moment(date(2027, 1, 1), "GGGG-[W]WW") == "2026-W53"
    day = date(2024, 12, 20)
    for _ in range(800):
        iso_year, iso_week, _ = day.isocalendar()
        assert week_of_year(day, 1, 4) == (iso_week, iso_year)
        day += timedelta(days=1)


def test_properties_read_as_yaml_1_2_and_edit_surgically():
    text = "---\nanswer: no\ncode: 007\n# comment\nlist: [a, b]\ndone: true\n---\nBody"
    props, problem = note_properties(text)
    assert problem is None
    assert props == {"answer": "no", "code": "007", "list": ["a", "b"], "done": True}
    out = edit_properties(
        text, updates={"status": "[[Ada]]", "due": "2026-12-20", "tags": ["x"]}
    )
    assert "answer: no\ncode: 007\n# comment\nlist: [a, b]\ndone: true\n" in out
    assert 'status: "[[Ada]]"\ndue: 2026-12-20\ntags:\n  - x\n---\nBody' in out
    assert edit_properties("---\nonly: 1\n---\nBody", remove=["only"]) == "Body"
    assert property_lines("empty", []) == ["empty: []"]
    renamed = edit_properties(
        "---\nDeadline: 2026-01-01 # c\n---\n", rename={"deadline": "due"}
    )
    assert renamed.startswith("---\ndue: 2026-01-01 # c\n")


def test_links_and_tags_skip_code():
    text = (
        '---\nup: "[[Index]]"\n---\n[[A|alias]] ![[img.png|300]] [[B#Head]] [x](Sub%20Dir/C.md)\n'
        "`[[code]]` #real #nested/tag a#not #123 #2026plan\n```\n[[fenced]] #fenced\n```\n# Heading\n"
        "[web](https://obsidian.md)"
    )
    links, external = scan_links(text)
    assert [(link.linkpath, link.embed) for link in links] == [
        ("Index", False),
        ("A", False),
        ("img.png", True),
        ("B", False),
        ("Sub Dir/C.md", False),
    ]
    assert links[3].subpath == "#Head" and links[1].display == "alias"
    assert external[0].url == "https://obsidian.md"
    assert [t.tag for t in scan_inline_tags(text)] == ["real", "nested/tag", "2026plan"]


def test_task_fields_in_both_formats():
    fields = parse_task_text(
        "Pay rent ⏫ 🔁 every month 📅 2026-12-01 ✅ 2026-11-30 #home ^b1"
    )
    assert fields["due"] == "2026-12-01" and fields["done"] == "2026-11-30"
    assert fields["priority"] == "high" and fields["recurrence"] == "every month"
    assert fields["description"] == "Pay rent #home"
    assert (
        parse_task_text("Call [due:: 2026-12-03] (priority:: high)")["due"]
        == "2026-12-03"
    )


# ── notes ───────────────────────────────────────────────────────────────


def test_list_and_read(vault):
    client = make_client(vault)
    listed = res(client.list_notes(folder="Projects", sort="name", descending=False))
    assert [n["path"] for n in listed["notes"]] == [
        "Projects/Plan.md",
        "Projects/Website relaunch.md",
    ]
    assert all(".hidden" not in n["path"] for n in res(client.list_notes())["notes"])
    note = res(client.read_note("Website relaunch"))
    assert note["path"] == "Projects/Website relaunch.md"
    assert note["properties"]["due"] == "2026-12-20"
    assert note["tags"] == ["project", "work", "idea"]
    assert {"link": "Plan", "path": "Projects/Plan.md"} in note["links"]
    assert {"link": "Ada Lovelace", "path": "People/Ada Lovelace.md"} in note["links"]
    assert note["headings"][1] == {"level": 2, "text": "Tasks", "line": 13}
    section = res(client.read_note("[[Website relaunch]]", section="Tasks"))
    assert section["content"].startswith("## Tasks\n- [ ] Draft")
    assert res(client.read_note("Website relaunch", max_chars=10))["truncated"] is True


def test_resolve_refuses_to_guess_and_to_escape(vault):
    client = make_client(vault)
    ambiguous = client.read_note("Plan")
    assert sorted(ambiguous["details"]["matches"]) == [
        "Archive/Plan.md",
        "Projects/Plan.md",
    ]
    assert res(client.read_note("Projects/Plan"))["path"] == "Projects/Plan.md"
    assert (
        res(client.read_note(str(vault / "Projects" / "Plan.md")))["path"]
        == "Projects/Plan.md"
    )
    assert "outside the vault" in client.read_note(str(vault.parent / "x.md"))["error"]
    assert "not a path inside" in client.read_note("../secret")["error"]
    assert "hidden folder" in client.read_note(".hidden/secret")["error"]
    assert client.read_note("Websit relaunch")["details"]["similar"] == [
        "Projects/Website relaunch.md"
    ]


def test_create_note_defaults_templates_and_types(vault):
    client = make_client(vault)
    made = res(
        client.create_note(
            name="Idea",
            content="Hello",
            properties={"pages": "12", "read": "yes", "authors": "Ada"},
        )
    )
    assert made["path"] == "Inbox/Idea.md" and made["link"] == "[[Idea]]"
    assert (
        read(vault, "Inbox/Idea.md")
        == "---\npages: 12\nread: true\nauthors:\n  - Ada\n---\nHello"
    )
    assert "already exists" in client.create_note(name="Idea")["error"]
    templated = res(
        client.create_note(
            path="Projects/Shop", template="Project", content="Notes here"
        )
    )
    text = read(vault, templated["path"])
    assert text.startswith("---\nstatus: active\n---\n# Shop\n\nStarted 20")
    assert text.endswith("\n\nNotes here")
    assert "can't contain" in client.create_note(name="What? Now")["error"]


def test_append_prepend_and_headings(vault):
    client = make_client(vault)
    rel = "Projects/Website relaunch.md"
    res(client.append_to_note(rel, "- [ ] Review copy", heading="Tasks"))
    text = read(vault, rel)
    assert "- [x] Kickoff ✅ 2026-12-01\n- [ ] Review copy\n\n## Notes" in text
    added = res(client.append_to_note(rel, "Decided to ship.", heading="Decisions"))
    assert added["heading_created"] == "Decisions"
    assert read(vault, rel).endswith("```\n\n## Decisions\nDecided to ship.\n")
    res(client.prepend_to_note(rel, "> [!note] Draft"))
    assert "tags:\n  - project\n---\n> [!note] Draft\n\n# Website relaunch" in read(
        vault, rel
    )
    res(client.append_to_note("Lonely", "Second paragraph."))
    assert read(vault, "Lonely.md") == "Nobody links here.\n\nSecond paragraph.\n"


def test_edit_replace_section_and_update(vault):
    client = make_client(vault)
    rel = "Projects/Plan.md"
    assert "not in" in client.edit_note(rel, "missing", "x")["error"]
    res(client.edit_note(rel, "Ship it.", "Ship it in March."))
    assert "Ship it in March." in read(vault, rel)
    res(client.replace_section(rel, "Phase 1", "New plan."))
    assert read(vault, rel) == "# Plan\n\n## Phase 1\nNew plan.\n"
    res(client.update_note("Website relaunch", "Fresh body"))
    text = read(vault, "Projects/Website relaunch.md")
    assert text.startswith("---\nstatus: active") and text.endswith("---\nFresh body")


def test_rename_updates_every_kind_of_link(vault):
    client = make_client(vault)
    write(
        vault,
        "Maps/Board.canvas",
        json.dumps(
            {
                "nodes": [
                    {
                        "id": "1",
                        "type": "file",
                        "file": "People/Ada Lovelace.md",
                        "x": 0,
                        "y": 0,
                        "width": 1,
                        "height": 1,
                    }
                ],
                "edges": [],
            }
        ),
    )
    write(
        vault,
        "Notes/Refs.md",
        "[A](../People/Ada%20Lovelace.md) and [[People/Ada Lovelace]]\n`[[Ada Lovelace]]`\n",
    )
    out = res(client.rename_note("Ada Lovelace", "Ada King"))
    assert out["moved"] == [
        {"from": "People/Ada Lovelace.md", "to": "People/Ada King.md"}
    ]
    site = read(vault, "Projects/Website relaunch.md")
    assert 'owner: "[[Ada King]]"' in site and "[[Ada King|Ada]]" in site
    refs = read(vault, "Notes/Refs.md")
    assert "[A](../People/Ada%20King.md) and [[People/Ada King]]" in refs
    assert "`[[Ada Lovelace]]`" in refs  # code is left alone
    assert (
        json.loads(read(vault, "Maps/Board.canvas"))["nodes"][0]["file"]
        == "People/Ada King.md"
    )
    assert out["links_updated"] == 5


def test_rename_to_a_shared_name_writes_the_path(vault):
    client = make_client(vault)
    write(vault, "Notes/Solo.md", "# Solo\n")
    write(vault, "Index.md", "See [[Solo]] and [[Solo#Top|top]].\n")
    res(client.rename_note("Notes/Solo", "Plan"))
    assert read(vault, "Index.md") == "See [[Notes/Plan]] and [[Notes/Plan#Top|top]].\n"
    # Other notes' [[Plan]] links still mean the Plan they meant before.
    assert "[[Plan#Phase 1]]" in read(vault, "Projects/Website relaunch.md")


def test_move_keeps_bare_links_and_fixes_relative_ones(vault):
    client = make_client(vault)
    write(vault, "Projects/Sub/Child.md", "[up](../Plan.md) [[Plan#Phase 1]]\n")
    write(vault, "Index.md", "[[Projects/Sub/Child]] and [[Child]]\n")
    out = res(client.move_note("Projects/Sub/Child", "Archive/"))
    assert out["moved"][0]["to"] == "Archive/Child.md"
    assert read(vault, "Index.md") == "[[Archive/Child]] and [[Child]]\n"
    assert read(vault, "Archive/Child.md").startswith("[up](../Projects/Plan.md)")
    res(client.move_note("Archive/Child.md", "Done/Child done.md"))
    assert read(vault, "Index.md") == "[[Done/Child done]] and [[Child done]]\n"


def test_trash_restore_and_permanent(vault):
    client = make_client(vault)
    out = res(client.delete_note("Projects/Plan"))
    assert out["moved_to_trash"] == ".trash/Projects/Plan.md"
    assert out["now_unresolved_links_in"] == ["Projects/Website relaunch.md"]
    items = res(client.list_trash())["items"]
    assert items[0]["original_path"] == "Projects/Plan.md" and items[0]["deleted"]
    assert (
        res(client.restore_note(".trash/Projects/Plan.md"))["restored"]
        == "Projects/Plan.md"
    )
    assert (vault / "Projects" / "Plan.md").is_file()
    res(client.delete_note("Lonely", permanent=True))
    assert (
        not (vault / "Lonely.md").exists()
        and not (vault / ".trash" / "Lonely.md").exists()
    )


def test_line_endings_and_bom_are_kept(vault):
    client = make_client(vault)
    path = vault / "Win.md"
    path.write_bytes(b"\xef\xbb\xbfLine one\r\nLine two\r\n")
    res(client.append_to_note("Win", "- item"))
    assert path.read_bytes() == b"\xef\xbb\xbfLine one\r\nLine two\r\n\r\n- item\r\n"


# ── search ──────────────────────────────────────────────────────────────


def test_search_syntax(vault):
    client = make_client(vault)

    def paths(query: str) -> List[str]:
        return [r["path"] for r in res(client.search_notes(query))["results"]]

    assert paths("ada said") == ["Projects/Website relaunch.md"]
    assert set(paths('"back to"')) == {"Projects/Plan.md"}
    assert "Projects/Plan.md" not in paths("plan -archive -ship")
    assert paths("tag:#project") == ["Projects/Website relaunch.md"]
    assert paths("path:Archive plan") == ["Archive/Plan.md"]
    assert set(paths("[status:active]")) == {
        "Projects/Website relaunch.md",
        "Templates/Project.md",
    }
    assert paths("[status:active] -path:Templates") == ["Projects/Website relaunch.md"]
    assert set(paths("Nobody OR /Old\\s+plan/")) == {"Lonely.md", "Archive/Plan.md"}
    assert paths("task-todo:brief") == ["Projects/Website relaunch.md"]
    assert paths("task-done:brief") == []
    hit = res(client.search_notes("kickoff"))["results"][0]
    assert hit["matches"] == [{"line": 15, "text": "- [x] Kickoff ✅ 2026-12-01"}]


def test_find_by_properties(vault):
    client = make_client(vault)
    write(
        vault, "Books/A.md", "---\npages: 300\nauthors: [Ada, Bob]\nread: false\n---\n"
    )
    write(vault, "Books/B.md", "---\npages: 120\nauthors: [Cy]\nread: true\n---\n")
    found = res(client.find_notes_by_properties({"authors": "ada"}))["notes"]
    assert [n["path"] for n in found] == ["Books/A.md"]
    found = res(
        client.find_notes_by_properties(
            {"pages": {"gte": 100}}, sort_by="pages", descending=True
        )
    )["notes"]
    assert [n["path"] for n in found] == ["Books/A.md", "Books/B.md"]
    found = res(
        client.find_notes_by_properties(
            {"due": {"lte": "2026-12-31"}, "tags": "#project"}, fields=["due"]
        )
    )["notes"]
    assert found[0]["properties"] == {"due": "2026-12-20"}
    assert len(res(client.find_notes_by_properties({"read": True}))["notes"]) == 1
    assert (
        "Unknown condition"
        in client.find_notes_by_properties({"pages": {"bigger": 1}})["error"]
    )


def test_open_notes_from_workspace(vault):
    (vault / ".obsidian" / "workspace.json").write_text(
        json.dumps(
            {
                "main": {
                    "type": "split",
                    "children": [
                        {
                            "type": "tabs",
                            "children": [
                                {
                                    "id": "l1",
                                    "type": "leaf",
                                    "state": {
                                        "type": "markdown",
                                        "state": {"file": "Projects/Plan.md"},
                                    },
                                },
                                {
                                    "id": "l2",
                                    "type": "leaf",
                                    "state": {
                                        "type": "markdown",
                                        "state": {"file": "Lonely.md"},
                                    },
                                },
                            ],
                        }
                    ],
                },
                "active": "l2",
                "lastOpenFiles": ["Lonely.md", "Projects/Plan.md"],
            }
        ),
        encoding="utf-8",
    )
    out = res(make_client(vault).get_open_notes())
    assert out["active_note"] == "Lonely.md"
    assert out["open_tabs"] == ["Projects/Plan.md", "Lonely.md"]


# ── links ───────────────────────────────────────────────────────────────


def test_backlinks_outgoing_unresolved_orphans(vault):
    client = make_client(vault)
    back = res(client.get_backlinks("Ada Lovelace", include_unlinked=True))
    assert back["backlinks"][0]["path"] == "Projects/Website relaunch.md"
    assert back["links"] == 2
    assert back["unlinked_mentions"][0]["text"] == "Ada Lovelace said hi. #idea"
    images = res(client.get_backlinks("People/assets/diagram.png"))
    assert images["backlinks"][0]["mentions"][0]["embed"] is True
    out = res(client.get_outgoing_links("Ada Lovelace"))
    assert out["links"][0]["path"] == "People/assets/diagram.png"
    write(vault, "Draft.md", "[[Nowhere]] [[Nowhere]]")
    unresolved = res(client.list_unresolved_links())["unresolved"]
    assert unresolved[0] == {
        "link": "Nowhere",
        "count": 2,
        "sources": [{"path": "Draft.md", "line": 1}, {"path": "Draft.md", "line": 1}],
    }
    orphans = [n["path"] for n in res(client.list_orphan_notes())["orphans"]]
    assert "Lonely.md" in orphans and "Projects/Plan.md" not in orphans


# ── properties and tags ─────────────────────────────────────────────────


def test_properties_ops(vault):
    client = make_client(vault)
    rel = "Projects/Website relaunch.md"
    out = res(client.set_properties(rel, {"status": "paused", "pages": "40"}))
    assert out["properties"]["status"] == "paused" and out["properties"]["pages"] == 40
    assert "# keep this comment" in read(vault, rel)
    out = res(client.remove_properties(rel, ["pages", "missing"]))
    assert "pages" not in out["properties"] and out["not_present"] == ["missing"]
    listed = {p["name"]: p for p in res(client.list_properties())["properties"]}
    assert listed["due"]["type"] == "date" and listed["status"]["notes"] == 2
    renamed = res(client.rename_property("status", "state"))
    assert renamed["renamed_in"] == 2
    assert "state: paused" in read(vault, rel)


def test_tag_ops(vault):
    client = make_client(vault)
    rel = "Projects/Website relaunch.md"
    assert res(client.add_tags(rel, ["#area/work", "project"]))["tags"][:2] == [
        "project",
        "area/work",
    ]
    assert "not a valid tag" in client.add_tags(rel, ["two words"])["error"]
    removed = res(client.remove_tags(rel, ["idea", "project"]))
    assert removed["removed"] == 2
    assert "Ada Lovelace said hi.\n" in read(vault, rel)
    write(vault, "Other.md", "#area/home and #area\n")
    out = res(client.rename_tag("area", "life"))
    assert out["occurrences"] == 3
    assert read(vault, "Other.md") == "#life/home and #life\n"
    tags = {t["tag"]: t["notes"] for t in res(client.list_tags())["tags"]}
    assert tags["#life/work"] == 1 and "#area" not in tags


# ── tasks ───────────────────────────────────────────────────────────────


def test_list_tasks_filters(vault):
    client = make_client(vault)
    open_tasks = res(client.list_tasks())["tasks"]
    assert [t["description"] for t in open_tasks] == ["Draft the brief #work"]
    task = open_tasks[0]
    assert (
        task["ref"] == "Projects/Website relaunch.md:14" and task["due"] == "2026-12-10"
    )
    assert task["heading"] == "Tasks" and task["tags"] == ["#work"]
    assert (
        res(client.list_tasks(status="done"))["tasks"][0]["done_date"] == "2026-12-01"
    )
    assert res(client.list_tasks(due_from="2026-12-11"))["total"] == 0
    assert res(client.list_tasks(tag="work", due_to="2026-12-10"))["total"] == 1
    assert res(client.list_tasks(overdue=True))["total"] == (
        1 if date.today().isoformat() > "2026-12-10" else 0
    )


def test_add_task_goes_to_todays_daily_note_from_template(vault):
    client = make_client(vault)
    out = res(
        client.add_task(
            "Call Bob", due="2026-12-24", priority="high", tags=["phone"], heading="Log"
        )
    )
    today = date.today()
    rel = f"Daily/{today:%Y}/{today:%m}/{today:%Y-%m-%d}.md"
    assert out["path"] == rel
    text = read(vault, rel)
    assert text.startswith(
        "---\ntype: daily\n---\n# " + format_moment(today, "dddd, MMMM Do")
    )
    assert "## Log\n- [ ] Call Bob #phone ⏫ 📅 2026-12-24" in text
    assert out["ref"] == f"{rel}:7"  # right under "## Log" (line 6)


def test_tasks_plugin_conventions_and_recurrence(vault):
    (vault / ".obsidian" / "community-plugins.json").write_text(
        '["obsidian-tasks-plugin"]', encoding="utf-8"
    )
    plugin = vault / ".obsidian" / "plugins" / "obsidian-tasks-plugin"
    plugin.mkdir(parents=True)
    (plugin / "data.json").write_text(
        json.dumps({"globalFilter": "#task"}), encoding="utf-8"
    )
    client = make_client(vault)
    write(
        vault,
        "Chores.md",
        "# Chores\n- [ ] #task Water plants 🔁 every week 📅 2026-12-01\n- [ ] not a task for Tasks\n",
    )
    tasks = res(client.list_tasks(note="Chores"))["tasks"]
    assert len(tasks) == 1
    out = res(client.complete_task("Chores.md:2"))
    lines = read(vault, "Chores.md").split("\n")
    assert lines[1] == "- [ ] #task Water plants 🔁 every week 📅 2026-12-08"
    assert (
        lines[2]
        == f"- [x] #task Water plants 🔁 every week 📅 2026-12-01 ✅ {date.today().isoformat()}"
    )
    assert out["ref"] == "Chores.md:3"
    added = res(client.add_task("Sweep", note="Chores"))
    assert added["task"] == "- [ ] #task Sweep"
    write(vault, "Odd.md", "- [ ] #task Pay 🔁 every month on the 1st 📅 2026-12-01\n")
    assert "only repeats" in res(client.complete_task("Odd.md:1"))["warning"]


def test_complete_update_delete_with_moved_lines(vault):
    client = make_client(vault)
    rel = "Projects/Website relaunch.md"
    res(client.prepend_to_note(rel, "Intro line"))
    out = res(client.complete_task(f"{rel}:14", match="draft the brief"))
    assert out["task"].startswith("- [x] Draft the brief 📅 2026-12-10 #work")
    reopened = res(client.complete_task(out["ref"], done=False))
    assert reopened["task"] == "- [ ] Draft the brief 📅 2026-12-10 #work"
    upd = res(
        client.update_task(
            out["ref"],
            new_text="Draft the final brief",
            due="2026-12-12",
            priority="low",
        )
    )
    # Tags stay in the description; fields go after it (the Tasks plugin's order).
    assert upd["task"] == "- [ ] Draft the final brief #work 🔽 📅 2026-12-12"
    cleared = res(client.update_task(out["ref"], due="none", status="in progress"))
    assert cleared["task"] == "- [/] Draft the final brief #work 🔽"
    assert "is not a task" in client.complete_task(f"{rel}:1")["error"]
    res(client.delete_task(out["ref"], match="final brief"))
    assert "final brief" not in read(vault, rel)


def test_dataview_style_is_kept(vault):
    client = make_client(vault)
    write(vault, "Dv.md", "- [ ] Call [due:: 2026-12-03]\n")
    out = res(client.update_task("Dv.md:1", due="2026-12-05"))
    assert out["task"] == "- [ ] Call [due:: 2026-12-05]"


# ── daily and periodic notes, templates ─────────────────────────────────


def test_daily_notes(vault):
    client = make_client(vault)
    out = res(client.get_daily_note(date="2026-12-07"))
    assert out["path"] == "Daily/2026/12/2026-12-07.md" and out["created"] is True
    assert out["content"].startswith("# Monday, December 7th")
    assert out["properties"] == {"type": "daily"}
    res(client.append_to_daily_note("Met Ada.", heading="Log", date="2026-12-07"))
    assert read(vault, out["path"]).endswith("## Log\nMet Ada.\n")
    assert (
        res(client.get_daily_note(date="2026-12-08", create=False))["exists"] is False
    )
    listed = res(
        client.list_daily_notes(
            start_date="2026-12-01", end_date="2026-12-10", include_content=True
        )
    )
    assert [n["date"] for n in listed["notes"]] == ["2026-12-07"]
    assert "Met Ada." in listed["notes"][0]["content"]


def test_periodic_notes_plugin(vault):
    (vault / ".obsidian" / "community-plugins.json").write_text(
        '["periodic-notes"]', encoding="utf-8"
    )
    plugin = vault / ".obsidian" / "plugins" / "periodic-notes"
    plugin.mkdir(parents=True)
    (plugin / "data.json").write_text(
        json.dumps(
            {
                "weekly": {
                    "enabled": True,
                    "folder": "Weeks",
                    "format": "gggg-[W]ww",
                    "template": "",
                }
            }
        ),
        encoding="utf-8",
    )
    out = res(make_client(vault).get_periodic_note("weekly", date="2026-12-09"))
    assert out["path"] == "Weeks/2026-W50.md" and out["date"] == "2026-12-06"
    assert "period is one of" in make_client(vault).get_periodic_note("hourly")["error"]


def test_templates(vault):
    client = make_client(vault)
    names = [t["name"] for t in res(client.list_templates())["templates"]]
    assert names == ["Daily", "Project"]
    out = res(client.insert_template("Lonely", "Project", heading="Brief"))
    text = read(vault, "Lonely.md")
    assert text.startswith("---\nstatus: active\n---\nNobody links here.")
    assert "## Brief\n# Lonely\n" in text and out["inserted_at_line"] > 1


# ── folders and attachments ────────────────────────────────────────────


def test_folders(vault):
    client = make_client(vault)
    folders = {f["path"]: f for f in res(client.list_folders())["folders"]}
    assert folders["Projects"]["notes"] == 2 and ".hidden" not in folders
    assert res(client.create_folder("Areas/Health"))["created"] is True
    moved = res(client.move_folder("Projects", "Archive"))
    assert moved["moved"] == [{"from": "Projects", "to": "Archive/Projects"}]
    # [[Plan]] still means the Plan beside it, so the link is left as written.
    assert "[[Plan#Phase 1]]" in read(vault, "Archive/Projects/Website relaunch.md")
    links = res(client.get_outgoing_links("Archive/Projects/Website relaunch"))["links"]
    assert {"Plan": "Archive/Projects/Plan.md"}.items() <= {
        x["link"]: x["path"] for x in links
    }.items()
    trashed = res(client.delete_folder("Areas"))
    assert trashed["moved_to_trash"] == ".trash/Areas"


def test_attachments(vault, tmp_path):
    client = make_client(vault)
    src = tmp_path / "chart.png"
    src.write_bytes(b"png")
    out = res(client.attach_file("Projects/Plan", str(src), heading="Phase 1"))
    assert out["attachment"] == "Projects/assets/chart.png"
    assert out["inserted"] == "![[chart.png]]"
    assert read(vault, "Projects/Plan.md") == (
        "# Plan\n\n## Phase 1\nShip it. Back to [[Website relaunch]].\n\n![[chart.png]]\n"
    )
    again = res(client.attach_file("Lonely", str(src)))
    # A second chart.png would make the first note's [[chart.png]] ambiguous.
    assert again["attachment"] == "assets/chart 1.png"
    assert again["inserted"] == "![[chart 1.png]]"
    listed = {a["path"]: a for a in res(client.list_attachments())["attachments"]}
    assert listed["People/assets/diagram.png"]["used"] is True
    write(vault, "unused.pdf", "pdf")
    assert [
        a["path"] for a in res(client.list_attachments(unused_only=True))["attachments"]
    ] == ["unused.pdf"]


# ── canvas and bases ────────────────────────────────────────────────────


def test_canvas(vault):
    client = make_client(vault)
    out = res(
        client.create_canvas(
            "Maps/Launch",
            cards=[
                {"id": "goal", "text": "# Launch", "color": "green"},
                {"id": "plan", "note": "Projects/Plan"},
                {"group": "Scope", "contains": ["goal", "plan"]},
            ],
            connections=[{"from": "goal", "to": "plan", "label": "drives"}],
        )
    )
    data = json.loads(read(vault, "Maps/Launch.canvas"))
    assert data["nodes"][0]["type"] == "group" and data["nodes"][0]["width"] > 800
    assert data["edges"][0]["label"] == "drives" and len(out["card_ids"]) == 3
    seen = res(client.read_canvas("Launch"))
    assert {c["type"] for c in seen["cards"]} == {"text", "file", "group"}
    assert seen["connections"][0]["from_card"] == "# Launch"
    added = res(
        client.add_to_canvas(
            "Maps/Launch.canvas", cards=[{"url": "https://obsidian.md"}]
        )
    )
    link = next(
        n
        for n in json.loads(read(vault, "Maps/Launch.canvas"))["nodes"]
        if n["id"] == added["card_ids"][0]
    )
    assert link["x"] >= 100
    res(
        client.update_canvas(
            "Launch",
            cards=[{"id": out["card_ids"][0], "text": "Ship"}],
            remove_cards=[out["card_ids"][1]],
        )
    )
    data = json.loads(read(vault, "Maps/Launch.canvas"))
    assert data["edges"] == [] and any(n.get("text") == "Ship" for n in data["nodes"])
    assert (
        "canvas color"
        in client.create_canvas("Bad", cards=[{"text": "x", "color": "pink"}])["error"]
    )


def test_bases(vault, monkeypatch):
    client = make_client(vault)
    res(
        client.create_base(
            "Reading",
            filters={"and": ['file.hasTag("book")']},
            views=[{"type": "table", "name": "All", "order": ["file.name"]}],
        )
    )
    assert res(client.read_base("Reading"))["definition"]["views"][0]["name"] == "All"
    res(
        client.update_base(
            "Reading",
            formulas={"left": "pages - read"},
            views=[{"type": "cards", "name": "Cards"}],
            remove_views=["All"],
        )
    )
    data = res(client.read_base("Reading.base"))["definition"]
    assert data["formulas"] == {"left": "pages - read"} and [
        v["name"] for v in data["views"]
    ] == ["Cards"]
    assert res(client.list_bases())["bases"][0]["views"] == [
        {"name": "Cards", "type": "cards"}
    ]
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return {"ok": True, "result": '[{"path": "Books/A.md", "pages": 300}]'}

    monkeypatch.setattr(files_mod, "run_cli", fake_run)
    rows = res(client.query_base("Reading", view="Cards"))
    assert rows["rows"] == [{"path": "Books/A.md", "pages": 300}]
    assert calls[0][0] == "base:query" and calls[0][1]["params"] == {
        "path": "Reading.base",
        "view": "Cards",
        "format": "json",
    }
    assert calls[0][1]["vault_name"] == "Work Vault"


# ── the Obsidian app ────────────────────────────────────────────────────


class FakeProc:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout, self.stderr, self.returncode = stdout, stderr, returncode


def test_cli_runner(monkeypatch, tmp_path):
    monkeypatch.setattr(app_mod, "find_cli", lambda: "C:/Obsidian/Obsidian.com")
    seen = []

    def fake(args, **kwargs):
        seen.append((args, kwargs))
        return FakeProc(stdout="Error: Command not found")

    monkeypatch.setattr(app_mod.subprocess, "run", fake)
    out = app_mod.run_cli(
        "command",
        vault_name="Work Vault",
        vault_root=tmp_path,
        params={"id": "x:y", "skip": None},
        flags=("open",),
    )
    assert out["error"] == "Obsidian: Command not found"
    assert seen[0][0] == [
        "C:/Obsidian/Obsidian.com",
        "vault=Work Vault",
        "command",
        "id=x:y",
        "open",
    ]
    assert (
        seen[0][1]["cwd"] == str(tmp_path) and seen[0][1]["stdin"] is subprocess.DEVNULL
    )
    monkeypatch.setattr(
        app_mod.subprocess, "run", lambda a, **k: FakeProc(stdout="done\n")
    )
    assert app_mod.run_cli("sync:status") == {"ok": True, "result": "done"}
    monkeypatch.setattr(
        app_mod.subprocess,
        "run",
        lambda a, **k: FakeProc(stderr="cannot connect", returncode=1),
    )
    assert "cannot connect" in app_mod.run_cli("sync:status")["error"]

    def slow(a, **k):
        raise subprocess.TimeoutExpired(a, 1)

    monkeypatch.setattr(app_mod.subprocess, "run", slow)
    assert "did not answer" in app_mod.run_cli("sync:status")["error"]


def test_cli_missing_explains_how_to_turn_it_on(vault, monkeypatch):
    monkeypatch.setattr(app_mod, "find_cli", lambda: None)
    out = make_client(vault).run_command("app:reload")
    assert "Settings > General > Command line interface" in out["error"]


def test_find_cli_uses_the_console_redirector_on_windows(monkeypatch, tmp_path):
    exe = tmp_path / "Obsidian.exe"
    com = tmp_path / "Obsidian.com"
    exe.write_text("")
    com.write_text("")
    monkeypatch.setattr(app_mod.sys, "platform", "win32")
    monkeypatch.setattr(app_mod.shutil, "which", lambda name: str(exe))
    assert app_mod.find_cli() == str(exe)[:-4] + ".com"


def test_app_ops_through_the_cli(vault, monkeypatch):
    client = make_client(vault)
    calls = []
    outputs = {
        "commands": "editor:toggle-bold\tToggle bold\ndaily-notes\tOpen today's daily note\n",
        "history:read": "old text",
        "publish:site": "slug: work",
        "publish:status": "new: a.md",
    }

    def fake_run(command, **kwargs):
        calls.append((command, kwargs.get("params"), tuple(kwargs.get("flags") or ())))
        return {"ok": True, "result": outputs.get(command, "ok")}

    monkeypatch.setattr(files_mod, "run_cli", fake_run)
    commands = res(client.list_commands(prefix="editor"))["commands"]
    assert commands[0] == {"id": "editor:toggle-bold", "name": "Toggle bold"}
    assert res(client.run_command("daily-notes"))["output"] == "ok"
    assert (
        res(client.read_note_version("Plan.md" if False else "Projects/Plan", 2))[
            "content"
        ]
        == "old text"
    )
    res(client.restore_note_version("Projects/Plan", 2, source="sync"))
    res(client.publish_notes(all_changed=True))
    assert res(client.get_publish_status()) == {
        "site": "slug: work",
        "changes": "new: a.md",
    }
    res(client.add_bookmark(note="Projects/Plan", heading="Phase 1", title="Plan"))
    assert ("history:read", {"path": "Projects/Plan.md", "version": 2}, ()) in calls
    assert ("sync:restore", {"path": "Projects/Plan.md", "version": 2}, ()) in calls
    assert ("publish:add", None, ("changed",)) in calls
    assert (
        "bookmark",
        {"title": "Plan", "file": "Projects/Plan.md", "subpath": "#Phase 1"},
        (),
    ) in calls
    assert (
        "source is local"
        in client.read_note_version("Projects/Plan", 1, source="cloud")["error"]
    )


def test_open_in_obsidian(vault, monkeypatch):
    opened = []
    monkeypatch.setattr(files_mod, "open_uri", lambda uri: opened.append(uri))
    out = res(
        make_client(vault).open_in_obsidian(
            "Projects/Plan", heading="Phase 1", new_tab=True
        )
    )
    assert out["opened"] == "Projects/Plan.md"
    assert opened[0].startswith("obsidian://open?path=") and opened[0].endswith(
        "Plan.md%23Phase%201&paneType=tab"
    )
    res(make_client(vault).open_in_obsidian())
    assert opened[1] == "obsidian://open?vault=Work%20Vault"


def test_vault_info_vaults_and_bookmarks(vault, monkeypatch):
    monkeypatch.setattr(files_mod, "find_cli", lambda: None)
    (vault / ".obsidian" / "bookmarks.json").write_text(
        json.dumps(
            {
                "items": [
                    {
                        "type": "group",
                        "title": "Work",
                        "items": [{"type": "file", "path": "Projects/Plan.md"}],
                    },
                    {"type": "search", "query": "tag:#x"},
                ]
            }
        ),
        encoding="utf-8",
    )
    client = make_client(vault)
    info = res(client.get_vault_info())
    assert info["name"] == "Work Vault" and info["notes"] == 7
    assert (
        info["daily_notes"]["format"] == "YYYY/MM/YYYY-MM-DD"
        and info["new_notes_folder"] == "Inbox"
    )
    assert info["obsidian_cli"] is False
    vaults = res(client.list_vaults())["vaults"]
    assert vaults[0]["connected_here"] is True and vaults[1]["exists"] is False
    marks = res(client.list_bookmarks())["bookmarks"]
    assert marks == [
        {"type": "file", "path": "Projects/Plan.md", "group": "Work"},
        {"type": "search", "query": "tag:#x"},
    ]


def test_send_message_appends_to_a_note(vault):
    out = run(make_client(vault).send_message("Lonely", "From the agent"))
    assert out["ok"] is True
    assert read(vault, "Lonely.md").endswith("From the agent\n")


# ── listener ────────────────────────────────────────────────────────────


def collector():
    events = []

    async def emit(event):
        events.append(event)

    return events, emit


def test_listener_idles_without_settings(vault, monkeypatch):
    monkeypatch.setattr(listener_mod, "load_settings", lambda: ObsidianConfig())
    slept = []

    async def fake_sleep(s):
        slept.append(s)

    monkeypatch.setattr(listener_mod.asyncio, "sleep", fake_sleep)
    events, emit = collector()
    listener = ObsidianListener(make_client(vault), None, emit)
    run(listener.start())
    assert slept == [listener_mod.IDLE_SECONDS] and events == []
    assert ObsidianListener(make_client(vault), {"since": 5}, emit).cursor() == {
        "since": 5
    }


def test_listener_reports_new_notes_and_tagged_lines(vault, monkeypatch):
    monkeypatch.setattr(
        listener_mod,
        "load_settings",
        lambda: ObsidianConfig(watch_folders=["Inbox"], watch_tag="agent"),
    )
    client = make_client(vault)
    write(vault, "Inbox/Old.md", "already here")
    events, emit = collector()
    listener = ObsidianListener(client, None, emit)
    run(listener.start())
    assert events == []  # first run is the baseline
    listener._since = time.time() - 600
    listener._last_check = 0
    age(write(vault, "Inbox/Clip.md", "---\nsource: web\n---\nA clipped page"), 120)
    age(write(vault, "Projects/Plan.md", "# Plan\n- [ ] book flights #agent\n"), 120)
    res(client.create_note(path="Inbox/Mine", content="agent wrote this"))
    mine = vault / "Inbox" / "Mine.md"
    stamp = time.time() - 120
    os.utime(mine, (stamp, stamp))
    client.remember_write("Inbox/Mine.md")
    run(listener.start())
    bodies = [e["messageBody"] for e in events]
    assert len(events) == 2
    assert bodies[0].startswith(
        "New note in the Obsidian vault Work Vault: Inbox/Clip.md\n\nA clipped page"
    )
    assert (
        bodies[1]
        == "New lines tagged #agent in the Obsidian vault Work Vault, note Projects/Plan.md:\n- [ ] book flights #agent"
    )
    assert events[1]["raw"]["trigger"] == "watch_tag"
    cursor = listener.cursor()
    again = ObsidianListener(client, json.loads(json.dumps(cursor)), emit)
    again._since = time.time() - 600
    run(again.start())
    assert len(events) == 2  # nothing repeats after a restart
