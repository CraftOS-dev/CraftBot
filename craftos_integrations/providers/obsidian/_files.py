"""Folders, attachments, Canvas, Bases, the Obsidian app, and the vault."""

from __future__ import annotations

import json
import os
import posixpath
import re
import secrets
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import yaml

from ._core import VaultError, err, note_summary, ok, vault_op
from ._notes import _clip, _in_folder
from .app import find_cli, open_note_uri, open_uri, run_cli
from .markdown import encode_md_path, scan_links
from .vault import (
    NOTE_EXT,
    bad_name,
    clean_folder,
    iso_time,
    normalize_rel,
    registered_vaults,
    relative_path,
    split_ext,
    walk_files,
    walk_folders,
)

STRUCTURED_EXTS = (NOTE_EXT, "canvas", "base")
CANVAS_COLORS = {
    "red": "1",
    "orange": "2",
    "yellow": "3",
    "green": "4",
    "cyan": "5",
    "purple": "6",
}
CARD_SIZE = {
    "text": (400, 200),
    "file": (400, 400),
    "link": (400, 300),
    "group": (600, 400),
}
GAP = 60


def _node_id(taken: set) -> str:
    while True:
        value = secrets.token_hex(8)
        if value not in taken:
            taken.add(value)
            return value


def _color(value: Any) -> Optional[str]:
    if value in (None, ""):
        return None
    text = str(value).strip().lower()
    if text in CANVAS_COLORS:
        return CANVAS_COLORS[text]
    if text in CANVAS_COLORS.values() or re.fullmatch(r"#[0-9a-f]{6}", text):
        return text
    raise VaultError(
        err(
            f"{value!r} is not a canvas color: use red, orange, yellow, green, cyan, purple, 1-6 or #rrggbb."
        )
    )


def _int(value: Any, default: int) -> int:
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return default


def _dump_yaml(data: Dict[str, Any]) -> str:
    return yaml.safe_dump(
        data, sort_keys=False, allow_unicode=True, default_flow_style=False, width=1000
    )


class FilesMixin:
    # ----- folders -----

    def _folder(self, folder: Any, must_exist: bool = True) -> str:
        rel = normalize_rel(str(folder or "").strip().strip("/\\"))
        if not rel:
            raise VaultError(
                err(
                    "Give a folder path inside the vault (the vault itself can't be used here)."
                )
            )
        if must_exist and not self.abs_path(rel).is_dir():
            raise VaultError(err(f"No folder called {rel} in the vault."))
        return rel

    @vault_op
    def list_folders(self, folder: Optional[str] = None) -> Dict[str, Any]:
        base = clean_folder(folder)
        entries = self.index().entries
        out = []
        for path in walk_folders(self.root):
            if not _in_folder(path, base) or path == base:
                continue
            inside = [
                e for e in entries if e.rel.lower().startswith(path.lower() + "/")
            ]
            out.append(
                {
                    "path": path,
                    "notes": sum(1 for e in inside if e.is_note),
                    "files": len(inside),
                    "direct_notes": sum(
                        1
                        for e in inside
                        if e.is_note and e.folder.lower() == path.lower()
                    ),
                }
            )
        return ok({"folders": out, "total": len(out)})

    @vault_op
    def create_folder(self, path: str) -> Dict[str, Any]:
        rel = self._folder(path, must_exist=False)
        self.check_new_path(f"{rel}/x.md")
        target = self.abs_path(rel)
        if target.is_dir():
            return ok({"path": rel, "existed": True})
        if target.exists():
            raise VaultError(err(f"{rel} is a file, not a folder."))
        target.mkdir(parents=True)
        return ok({"path": rel, "created": True})

    @vault_op
    def move_folder(
        self, folder: str, to: str, update_links: bool = True
    ) -> Dict[str, Any]:
        rel = self._folder(folder)
        dest = normalize_rel(str(to or "").strip().strip("/\\"))
        if dest is None:
            raise VaultError(err(f"{to!r} is not a folder path inside the vault."))
        if self.abs_path(dest).is_dir() and dest.lower() != rel.lower():
            dest = f"{dest}/{posixpath.basename(rel)}"
        if dest.lower() == rel.lower() and dest == rel:
            return ok({"path": rel, "unchanged": True})
        if dest.lower().startswith(rel.lower() + "/"):
            raise VaultError(err("A folder can't be moved inside itself."))
        self.check_new_path(f"{dest}/x.md")
        moves = {e.rel: dest + e.rel[len(rel) :] for e in walk_files(self.root, rel)}
        return ok(self.relocate([(rel, dest)], moves, update_links=update_links))

    @vault_op
    def delete_folder(self, folder: str, permanent: bool = False) -> Dict[str, Any]:
        rel = self._folder(folder)
        files = walk_files(self.root, rel)
        if permanent:
            shutil.rmtree(self.abs_path(rel))
            return ok({"path": rel, "deleted": "permanently", "files": len(files)})
        return ok(
            {"path": rel, "moved_to_trash": self.to_trash(rel), "files": len(files)}
        )

    # ----- attachments -----

    def _used_files(self, index: Any) -> set:
        used: set = set()
        for entry in index.entries:
            if entry.ext == NOTE_EXT:
                for link in scan_links(self.read_text(entry.rel))[0]:
                    if link.linkpath:
                        target = index.resolve(link.linkpath, entry.rel)
                        if target:
                            used.add(target.lower())
            elif entry.ext == "canvas":
                for m in re.finditer(
                    r'"file"\s*:\s*"((?:[^"\\]|\\.)*)"', self.read_text(entry.rel)
                ):
                    used.add(m.group(1).lower())
        return used

    @vault_op
    def list_attachments(
        self, folder: Optional[str] = None, unused_only: bool = False, limit: int = 100
    ) -> Dict[str, Any]:
        index = self.index()
        base = clean_folder(folder)
        files = [
            e
            for e in index.entries
            if e.ext not in STRUCTURED_EXTS and _in_folder(e.rel, base)
        ]
        used = self._used_files(index)
        out = []
        for e in files:
            is_used = e.rel.lower() in used
            if unused_only and is_used:
                continue
            out.append(
                {
                    **note_summary(e),
                    "name": e.name,
                    "type": e.ext,
                    "used": is_used,
                    "absolute_path": str(self.abs_path(e.rel)),
                }
            )
        out.sort(key=lambda x: x["modified"], reverse=True)
        limit = max(1, min(int(limit or 100), 1000))
        return ok({"attachments": out[:limit], "total": len(out)})

    @vault_op
    def attach_file(
        self,
        note: str,
        file_path: str,
        heading: Optional[str] = None,
        name: Optional[str] = None,
        embed: bool = True,
    ) -> Dict[str, Any]:
        src = Path(os.path.expanduser(str(file_path or "").strip()))
        if not src.is_file():
            raise VaultError(err(f"No file at {file_path}."))
        index = self.index()
        rel = self.resolve(note, index=index)
        settings = self.settings
        folder = settings.attachment_folder(rel)
        file_name = str(name or src.name).strip()
        if not split_ext(file_name)[1] and split_ext(src.name)[1]:
            file_name += "." + split_ext(src.name)[1]
        problem = bad_name(split_ext(file_name)[0])
        if problem:
            raise VaultError(err(problem))
        dest = self.unique_path(
            f"{folder}/{file_name}" if folder else file_name, index, vault_wide=True
        )
        self.abs_path(dest).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, self.abs_path(dest))
        self.remember_write(dest)
        after = self.index()
        style = settings.link_style
        if style["markdown"]:
            target = dest if style["format"] == "absolute" else relative_path(rel, dest)
            link = f"[{split_ext(dest)[0]}]({encode_md_path(target)})"
        else:
            if style["format"] == "absolute":
                target = dest
            elif style["format"] == "relative":
                target = relative_path(rel, dest)
            else:
                target = after.shortest_link(dest)
            link = f"[[{target}]]"
        text = ("!" if embed else "") + link
        new, line, created = self.insert(self.read_text(rel), text, heading=heading)
        self.write_text(rel, new)
        result = {"attachment": dest, "note": rel, "inserted": text, "line": line + 1}
        if created:
            result["heading_created"] = heading
        return ok(result)

    # ----- canvas -----

    def _load_canvas(self, rel: str) -> Dict[str, Any]:
        text = self.read_text(rel)
        try:
            data = json.loads(text) if text.strip() else {}
        except ValueError as exc:
            raise VaultError(err(f"{rel} is not valid JSON Canvas: {exc}"))
        if not isinstance(data, dict):
            raise VaultError(err(f"{rel} is not valid JSON Canvas."))
        data.setdefault("nodes", [])
        data.setdefault("edges", [])
        return data

    def _save_canvas(self, rel: str, data: Dict[str, Any], new: bool = False) -> None:
        self.write_text(rel, json.dumps(data, indent="\t", ensure_ascii=False), new=new)

    @staticmethod
    def _card_title(node: Dict[str, Any]) -> str:
        kind = node.get("type")
        if kind == "text":
            first = str(node.get("text") or "").strip().split("\n")[0]
            return first[:80]
        if kind == "file":
            return str(node.get("file") or "")
        if kind == "link":
            return str(node.get("url") or "")
        return str(node.get("label") or "group")

    def _place_cards(
        self,
        data: Dict[str, Any],
        cards: List[Dict[str, Any]],
        connections: List[Dict[str, Any]],
        index: Any,
    ) -> Tuple[List[str], List[str]]:
        nodes, edges = data["nodes"], data["edges"]
        taken = {str(n.get("id")) for n in nodes} | {str(e.get("id")) for e in edges}
        right = max(
            (_int(n.get("x"), 0) + _int(n.get("width"), 0) for n in nodes), default=0
        )
        start_x = right + 100 if nodes else 0
        top = min((_int(n.get("y"), 0) for n in nodes), default=0)
        labels: Dict[str, str] = {}
        new_ids: List[str] = []
        groups: List[Tuple[Dict[str, Any], List[Any]]] = []
        slot = 0
        for i, card in enumerate(cards or []):
            if not isinstance(card, dict):
                raise VaultError(
                    err("Each card is an object with text, note, url or group.")
                )
            node: Dict[str, Any] = {"id": _node_id(taken)}
            if card.get("text") is not None:
                node.update(type="text", text=str(card["text"]))
            elif card.get("note") or card.get("file"):
                rel = self.resolve(
                    card.get("note") or card.get("file"),
                    index=index,
                    exts=tuple(index.exts) or (NOTE_EXT,),
                    what="file",
                )
                node.update(type="file", file=rel)
                if card.get("heading"):
                    node["subpath"] = "#" + str(card["heading"]).lstrip("#")
            elif card.get("url"):
                node.update(type="link", url=str(card["url"]))
            elif card.get("group") is not None:
                node.update(type="group", label=str(card["group"]))
            else:
                raise VaultError(err(f"Card {i + 1} needs text, note, url or group."))
            width, height = CARD_SIZE[node["type"]]
            node["width"] = _int(card.get("width"), width)
            node["height"] = _int(card.get("height"), height)
            if card.get("x") is not None and card.get("y") is not None:
                node["x"], node["y"] = _int(card["x"], 0), _int(card["y"], 0)
            elif node["type"] != "group" or not card.get("contains"):
                col, row = slot % 3, slot // 3
                node["x"] = start_x + col * (400 + GAP)
                node["y"] = top + row * (400 + GAP)
                slot += 1
            color = _color(card.get("color"))
            if color:
                node["color"] = color
            labels[str(card.get("id") if card.get("id") is not None else i)] = node[
                "id"
            ]
            labels[str(i)] = node["id"]
            if node["type"] == "group" and card.get("contains"):
                groups.append((node, list(card["contains"])))
            nodes.append(node)
            new_ids.append(node["id"])
        existing = {str(n.get("id")) for n in nodes}
        for node, members in groups:
            inner = [
                n
                for n in nodes
                if n["id"] in {labels.get(str(m), str(m)) for m in members}
            ]
            if inner:
                pad = 40
                x0 = min(_int(n["x"], 0) for n in inner) - pad
                y0 = min(_int(n["y"], 0) for n in inner) - pad - 30
                x1 = max(_int(n["x"], 0) + _int(n["width"], 0) for n in inner) + pad
                y1 = max(_int(n["y"], 0) + _int(n["height"], 0) for n in inner) + pad
                node.update(x=x0, y=y0, width=x1 - x0, height=y1 - y0)
            else:
                node.setdefault("x", start_x)
                node.setdefault("y", top)
            # Groups sit underneath their cards.
            nodes.remove(node)
            nodes.insert(0, node)
        new_edges: List[str] = []
        sides = ("top", "right", "bottom", "left")
        for conn in connections or []:
            if not isinstance(conn, dict):
                raise VaultError(err("Each connection is an object with from and to."))
            a = labels.get(str(conn.get("from")), str(conn.get("from")))
            b = labels.get(str(conn.get("to")), str(conn.get("to")))
            if a not in existing or b not in existing:
                raise VaultError(
                    err(
                        f"Connection {conn.get('from')} -> {conn.get('to')}: no such card."
                    )
                )
            edge: Dict[str, Any] = {"id": _node_id(taken), "fromNode": a, "toNode": b}
            for key, attr in (("from_side", "fromSide"), ("to_side", "toSide")):
                if conn.get(key):
                    if conn[key] not in sides:
                        raise VaultError(
                            err(f"{key} is one of top, right, bottom, left.")
                        )
                    edge[attr] = conn[key]
            if conn.get("arrow") is False:
                edge["toEnd"] = "none"
            if conn.get("label"):
                edge["label"] = str(conn["label"])
            color = _color(conn.get("color"))
            if color:
                edge["color"] = color
            edges.append(edge)
            new_edges.append(edge["id"])
        return new_ids, new_edges

    @vault_op
    def read_canvas(self, canvas: str) -> Dict[str, Any]:
        index = self.index()
        rel = self.resolve(canvas, index=index, exts=("canvas",), what="canvas")
        data = self._load_canvas(rel)
        titles = {}
        nodes = []
        for n in data["nodes"]:
            if not isinstance(n, dict):
                continue
            titles[n.get("id")] = self._card_title(n)
            view = {
                k: n.get(k)
                for k in ("id", "type", "x", "y", "width", "height", "color")
                if n.get(k) is not None
            }
            for key in ("text", "file", "subpath", "url", "label"):
                if n.get(key) is not None:
                    view[key] = n[key]
            if n.get("type") == "file":
                view["exists"] = index.get(str(n.get("file") or "")) is not None
            nodes.append(view)
        edges = [
            {
                "id": e.get("id"),
                "from": e.get("fromNode"),
                "to": e.get("toNode"),
                "from_card": titles.get(e.get("fromNode")),
                "to_card": titles.get(e.get("toNode")),
                **({"label": e["label"]} if e.get("label") else {}),
            }
            for e in data["edges"]
            if isinstance(e, dict)
        ]
        return ok({"path": rel, "cards": nodes, "connections": edges})

    @vault_op
    def create_canvas(
        self,
        path: str,
        cards: Optional[List[Dict[str, Any]]] = None,
        connections: Optional[List[Dict[str, Any]]] = None,
        overwrite: bool = False,
    ) -> Dict[str, Any]:
        index = self.index()
        rel = self.new_note_path(path=path, ext="canvas")
        existing = index.get(rel)
        if existing and not overwrite:
            raise VaultError(
                err(
                    f"{existing.rel} already exists. Use add_to_obsidian_canvas or set overwrite.",
                    path=existing.rel,
                )
            )
        data: Dict[str, Any] = {"nodes": [], "edges": []}
        card_ids, edge_ids = self._place_cards(
            data, cards or [], connections or [], index
        )
        self._save_canvas(rel, data, new=not existing)
        return ok({"path": rel, "card_ids": card_ids, "connection_ids": edge_ids})

    @vault_op
    def add_to_canvas(
        self,
        canvas: str,
        cards: Optional[List[Dict[str, Any]]] = None,
        connections: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        index = self.index()
        rel = self.resolve(canvas, index=index, exts=("canvas",), what="canvas")
        if not cards and not connections:
            raise VaultError(err("Give cards and/or connections to add."))
        data = self._load_canvas(rel)
        card_ids, edge_ids = self._place_cards(
            data, cards or [], connections or [], index
        )
        self._save_canvas(rel, data)
        return ok({"path": rel, "card_ids": card_ids, "connection_ids": edge_ids})

    @vault_op
    def update_canvas(
        self,
        canvas: str,
        cards: Optional[List[Dict[str, Any]]] = None,
        remove_cards: Optional[List[str]] = None,
        remove_connections: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        index = self.index()
        rel = self.resolve(canvas, index=index, exts=("canvas",), what="canvas")
        data = self._load_canvas(rel)
        by_id = {str(n.get("id")): n for n in data["nodes"] if isinstance(n, dict)}
        updated = []
        for change in cards or []:
            node = by_id.get(str((change or {}).get("id")))
            if node is None:
                raise VaultError(
                    err(
                        f"No card with id {change.get('id')!r} (read_obsidian_canvas lists them)."
                    )
                )
            for key in ("text", "url", "label"):
                if change.get(key) is not None:
                    node[key] = str(change[key])
            if change.get("note"):
                node["file"] = self.resolve(
                    change["note"],
                    index=index,
                    exts=tuple(index.exts) or (NOTE_EXT,),
                    what="file",
                )
            for key in ("x", "y", "width", "height"):
                if change.get(key) is not None:
                    node[key] = _int(change[key], node.get(key, 0))
            if "color" in change:
                color = _color(change.get("color"))
                if color:
                    node["color"] = color
                else:
                    node.pop("color", None)
            updated.append(node["id"])
        gone = {str(x) for x in remove_cards or []}
        missing = gone - set(by_id)
        if missing:
            raise VaultError(err(f"No cards with ids {sorted(missing)}."))
        data["nodes"] = [n for n in data["nodes"] if str(n.get("id")) not in gone]
        drop_edges = {str(x) for x in remove_connections or []}
        before = len(data["edges"])
        data["edges"] = [
            e
            for e in data["edges"]
            if str(e.get("id")) not in drop_edges
            and str(e.get("fromNode")) not in gone
            and str(e.get("toNode")) not in gone
        ]
        self._save_canvas(rel, data)
        return ok(
            {
                "path": rel,
                "updated_cards": updated,
                "removed_cards": sorted(gone),
                "removed_connections": before - len(data["edges"]),
            }
        )

    # ----- bases -----

    def _load_base(self, rel: str) -> Dict[str, Any]:
        text = self.read_text(rel)
        try:
            data = yaml.safe_load(text) if text.strip() else {}
        except yaml.YAMLError as exc:
            raise VaultError(err(f"{rel} is not valid Bases YAML: {exc}"))
        if data is None:
            data = {}
        if not isinstance(data, dict):
            raise VaultError(err(f"{rel} is not valid Bases YAML."))
        return data

    @staticmethod
    def _check_views(views: Any) -> List[Dict[str, Any]]:
        if not isinstance(views, list):
            raise VaultError(
                err("views is a list of views like {type: table, name: All}.")
            )
        for view in views:
            if (
                not isinstance(view, dict)
                or not view.get("type")
                or not view.get("name")
            ):
                raise VaultError(
                    err("Each view needs a type (table, cards, list, map) and a name.")
                )
        return views

    @vault_op
    def list_bases(self, folder: Optional[str] = None) -> Dict[str, Any]:
        base = clean_folder(folder)
        entries = [
            e
            for e in self.index().entries
            if e.ext == "base" and _in_folder(e.rel, base)
        ]
        out = []
        for e in entries:
            try:
                views = [
                    {"name": v.get("name"), "type": v.get("type")}
                    for v in self._load_base(e.rel).get("views") or []
                    if isinstance(v, dict)
                ]
            except VaultError:
                views = []
            out.append(
                {
                    "path": e.rel,
                    "name": e.stem,
                    "views": views,
                    "modified": iso_time(e.mtime),
                }
            )
        return ok({"bases": out, "total": len(out)})

    @vault_op
    def read_base(self, base: str) -> Dict[str, Any]:
        rel = self.resolve(base, exts=("base",), what="base")
        data = self._load_base(rel)
        return ok({"path": rel, "definition": data, "yaml": self.read_text(rel)})

    @vault_op
    def create_base(
        self,
        path: str,
        filters: Any = None,
        formulas: Optional[Dict[str, str]] = None,
        properties: Optional[Dict[str, Any]] = None,
        views: Optional[List[Dict[str, Any]]] = None,
        overwrite: bool = False,
    ) -> Dict[str, Any]:
        index = self.index()
        rel = self.new_note_path(path=path, ext="base")
        existing = index.get(rel)
        if existing and not overwrite:
            raise VaultError(
                err(
                    f"{existing.rel} already exists. Use update_obsidian_base or set overwrite.",
                    path=existing.rel,
                )
            )
        data: Dict[str, Any] = {}
        if filters:
            data["filters"] = filters
        if formulas:
            data["formulas"] = formulas
        if properties:
            data["properties"] = properties
        data["views"] = self._check_views(views or [{"type": "table", "name": "Table"}])
        self.write_text(rel, _dump_yaml(data), new=not existing)
        return ok({"path": rel, "views": [v["name"] for v in data["views"]]})

    @vault_op
    def update_base(
        self,
        base: str,
        filters: Any = None,
        formulas: Optional[Dict[str, str]] = None,
        properties: Optional[Dict[str, Any]] = None,
        views: Optional[List[Dict[str, Any]]] = None,
        remove_views: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        rel = self.resolve(base, exts=("base",), what="base")
        data = self._load_base(rel)
        for key, value in (
            ("filters", filters),
            ("formulas", formulas),
            ("properties", properties),
        ):
            if value is None:
                continue
            if value in ({}, [], ""):
                data.pop(key, None)
            elif key == "filters":
                data[key] = value
            else:
                if not isinstance(value, dict):
                    raise VaultError(err(f"{key} is an object."))
                merged = dict(data.get(key) or {})
                for name, item in value.items():
                    if item is None:
                        merged.pop(name, None)
                    else:
                        merged[name] = item
                data[key] = merged
        current = [v for v in data.get("views") or [] if isinstance(v, dict)]
        if views:
            for view in self._check_views(views):
                for i, old in enumerate(current):
                    if str(old.get("name")).lower() == str(view["name"]).lower():
                        current[i] = view
                        break
                else:
                    current.append(view)
        gone = {str(n).lower() for n in remove_views or []}
        current = [v for v in current if str(v.get("name")).lower() not in gone]
        data["views"] = current
        self.write_text(rel, _dump_yaml(data))
        return ok({"path": rel, "views": [v.get("name") for v in current]})

    @vault_op
    def query_base(
        self, base: str, view: Optional[str] = None, limit: int = 100
    ) -> Dict[str, Any]:
        rel = self.resolve(base, exts=("base",), what="base")
        res = self._cli("base:query", {"path": rel, "view": view, "format": "json"})
        if "error" in res:
            return res
        output = res["result"]
        try:
            rows = json.loads(output) if output else []
        except ValueError:
            return ok({"path": rel, "view": view, "output": output})
        limit = max(1, min(int(limit or 100), 2000))
        if isinstance(rows, list):
            return ok(
                {"path": rel, "view": view, "rows": rows[:limit], "total": len(rows)}
            )
        return ok({"path": rel, "view": view, "result": rows})

    # ----- the Obsidian app -----

    def _cli_vault(self) -> str:
        root = os.path.normcase(os.path.normpath(str(self.root)))
        for vault in registered_vaults():
            if os.path.normcase(vault["path"]) == root:
                return vault["name"]
        return ""

    def _cli(
        self,
        command: str,
        params: Optional[Dict[str, Any]] = None,
        flags: Tuple[str, ...] = (),
    ) -> Dict[str, Any]:
        return run_cli(
            command,
            vault_name=self._cli_vault(),
            vault_root=self.root,
            params=params,
            flags=flags,
        )

    @vault_op
    def open_in_obsidian(
        self,
        note: Optional[str] = None,
        heading: Optional[str] = None,
        new_tab: bool = False,
    ) -> Dict[str, Any]:
        if note:
            index = self.index()
            rel = self.resolve(
                note, index=index, exts=tuple(index.exts) or (NOTE_EXT,), what="file"
            )
            target = str(self.abs_path(rel))
            if heading:
                target += "#" + str(heading).lstrip("#").strip()
            uri = open_note_uri(target, "tab" if new_tab else "")
        else:
            rel = None
            vault = self._cli_vault()
            uri = (
                f"obsidian://open?vault={quote(vault, safe='')}"
                if vault
                else open_note_uri(str(self.root))
            )
        problem = open_uri(uri)
        if problem:
            raise VaultError(err(problem))
        return ok({"opened": rel or self.vault_name, "uri": uri})

    @vault_op
    def list_commands(self, prefix: Optional[str] = None) -> Dict[str, Any]:
        res = self._cli("commands", {"filter": prefix})
        if "error" in res:
            return res
        commands = []
        for line in res["result"].splitlines():
            if not line.strip():
                continue
            cid, _, name = line.partition("\t")
            commands.append(
                {"id": cid.strip(), **({"name": name.strip()} if name.strip() else {})}
            )
        return ok({"commands": commands, "total": len(commands)})

    @vault_op
    def run_command(self, command_id: str) -> Dict[str, Any]:
        cid = str(command_id or "").strip()
        if not cid:
            raise VaultError(
                err("command_id is empty (list_obsidian_commands lists them).")
            )
        res = self._cli("command", {"id": cid})
        if "error" in res:
            return res
        return ok({"command": cid, "output": res["result"]})

    def _versions_target(self, note: str) -> str:
        index = self.index()
        return self.resolve(
            note, index=index, exts=tuple(index.exts) or (NOTE_EXT,), what="file"
        )

    @vault_op
    def list_note_versions(self, note: str) -> Dict[str, Any]:
        rel = self._versions_target(note)
        res = self._cli("diff", {"path": rel})
        if "error" in res:
            return res
        return ok({"path": rel, "versions": res["result"]})

    @vault_op
    def read_note_version(
        self, note: str, version: int, source: str = "local"
    ) -> Dict[str, Any]:
        rel = self._versions_target(note)
        command = {"local": "history:read", "sync": "sync:read"}.get(
            str(source).lower()
        )
        if not command:
            raise VaultError(
                err("source is local (File recovery) or sync (Obsidian Sync).")
            )
        res = self._cli(command, {"path": rel, "version": int(version)})
        if "error" in res:
            return res
        content, truncated = _clip(res["result"], 40_000)
        return ok(
            {
                "path": rel,
                "version": int(version),
                "source": source,
                "content": content,
                **({"truncated": True} if truncated else {}),
            }
        )

    @vault_op
    def restore_note_version(
        self, note: str, version: int, source: str = "local"
    ) -> Dict[str, Any]:
        rel = self._versions_target(note)
        command = {"local": "history:restore", "sync": "sync:restore"}.get(
            str(source).lower()
        )
        if not command:
            raise VaultError(
                err("source is local (File recovery) or sync (Obsidian Sync).")
            )
        res = self._cli(command, {"path": rel, "version": int(version)})
        if "error" in res:
            return res
        return ok(
            {
                "path": rel,
                "restored_version": int(version),
                "source": source,
                "output": res["result"],
            }
        )

    @vault_op
    def get_sync_status(self) -> Dict[str, Any]:
        res = self._cli("sync:status")
        if "error" in res:
            return res
        return ok({"status": res["result"]})

    @vault_op
    def publish_notes(
        self, note: Optional[str] = None, all_changed: bool = False
    ) -> Dict[str, Any]:
        if not note and not all_changed:
            raise VaultError(
                err(
                    "Say which note to publish, or set all_changed to publish every changed note."
                )
            )
        if all_changed:
            res = self._cli("publish:add", flags=("changed",))
            target = "all changed notes"
        else:
            target = self._versions_target(note)
            res = self._cli("publish:add", {"path": target})
        if "error" in res:
            return res
        return ok({"published": target, "output": res["result"]})

    @vault_op
    def get_publish_status(self) -> Dict[str, Any]:
        site = self._cli("publish:site")
        if "error" in site:
            return site
        changes = self._cli("publish:status")
        if "error" in changes:
            return changes
        return ok({"site": site["result"], "changes": changes["result"]})

    # ----- the vault -----

    @vault_op
    def get_vault_info(self) -> Dict[str, Any]:
        settings = self.settings
        index = self.index()
        daily = settings.periodic("daily")
        app = settings.app
        core = settings.core_plugins
        return ok(
            {
                "name": self.vault_name,
                "path": str(self.root),
                "config_folder": settings.config_dir,
                "notes": len(index.notes),
                "files": len(index.entries),
                "folders": len(walk_folders(self.root)),
                "size_bytes": sum(e.size for e in index.entries),
                "daily_notes": {
                    "enabled": settings.core_enabled("daily-notes")
                    or daily["source"] == "Periodic Notes plugin",
                    **daily,
                },
                "templates_folder": settings.templates["folder"],
                "new_notes_folder": settings.new_note_folder,
                "attachments": str(app.get("attachmentFolderPath") or "/"),
                "links": settings.link_style,
                "core_plugins": sorted(core) if core is not None else "defaults",
                "community_plugins": sorted(settings.community_plugins),
                "obsidian_cli": bool(find_cli()),
            }
        )

    def list_vaults(self) -> Dict[str, Any]:
        mine = os.path.normcase(os.path.normpath(str(self.root))) if self._cred else ""
        vaults = registered_vaults()
        for vault in vaults:
            vault["connected_here"] = os.path.normcase(vault["path"]) == mine
        return ok({"vaults": vaults, "total": len(vaults)})

    @vault_op
    def list_bookmarks(self) -> Dict[str, Any]:
        data = self.settings.json("bookmarks.json")
        items = data.get("items") if isinstance(data, dict) else None
        out: List[Dict[str, Any]] = []

        def walk(nodes: Any, group: str) -> None:
            for item in nodes or []:
                if not isinstance(item, dict):
                    continue
                kind = item.get("type")
                if kind == "group":
                    walk(
                        item.get("items"),
                        f"{group}/{item.get('title')}"
                        if group
                        else str(item.get("title") or ""),
                    )
                    continue
                view = {"type": kind}
                for key in ("path", "subpath", "query", "url", "title"):
                    if item.get(key):
                        view[key] = item[key]
                if group:
                    view["group"] = group
                out.append(view)

        walk(items, "")
        return ok({"bookmarks": out, "total": len(out)})

    @vault_op
    def add_bookmark(
        self,
        note: Optional[str] = None,
        folder: Optional[str] = None,
        search: Optional[str] = None,
        url: Optional[str] = None,
        title: Optional[str] = None,
        heading: Optional[str] = None,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {"title": title}
        if note:
            params["file"] = self._versions_target(note)
            if heading:
                params["subpath"] = "#" + str(heading).lstrip("#")
        elif folder:
            params["folder"] = self._folder(folder)
        elif search:
            params["search"] = search
        elif url:
            params["url"] = url
        else:
            raise VaultError(err("Bookmark a note, folder, search or url."))
        res = self._cli("bookmark", params)
        if "error" in res:
            return res
        return ok(
            {
                "bookmarked": {k: v for k, v in params.items() if v},
                "output": res["result"],
            }
        )
