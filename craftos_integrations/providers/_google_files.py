"""Files in Google Drive, shared by the Google Sheets and Slides integrations.

Underscore prefix: the autoloader skips this module. ``GoogleFiles`` is mixed
into a client that has ``GoogleApi``. It finds a file by link, id or name, and
lists, copies, exports, imports, shares and trashes files of one kind::

    class GoogleSheetsClient(GoogleFiles, GoogleApi, GoogleApiClientMixin, ...):
        FILE_TYPE = "application/vnd.google-apps.spreadsheet"
        FILE_WORD = "spreadsheet"
"""

from __future__ import annotations

import json as jsonlib
import re
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from ..helpers import Result
from ._google_api import clean, compact, fail, ok

FILES = "https://www.googleapis.com/drive/v3/files"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
_SHARED = {"supportsAllDrives": True}
_FIELDS = "id,name,webViewLink,modifiedTime,owners(emailAddress),shared"
_MOST_BYTES = 100 * 1024 * 1024
_FILE_SECONDS = 300.0

ROLES = {"viewer": "reader", "commenter": "commenter", "editor": "writer"}


def quoted(text: Any) -> str:
    """A string inside a Drive search query."""
    return "'" + str(text).replace("\\", "\\\\").replace("'", "\\'") + "'"


def write_new(file: str, data: bytes) -> str:
    """Save to a file that does not exist yet; returns its full path."""
    target = Path(file).expanduser()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as handle:
            handle.write(data)
    except FileExistsError:
        raise ValueError(f"{target} exists already. Choose another name.") from None
    except OSError as e:
        raise ValueError(f"Could not write {target}: {e.strerror or e}") from None
    return str(target.resolve())


def read_local(file: str) -> bytes:
    source = Path(file).expanduser()
    try:
        if source.stat().st_size > _MOST_BYTES:
            raise ValueError(f"{source} is larger than 100 MB, Google's limit.")
        return source.read_bytes()
    except OSError as e:
        raise ValueError(f"Could not read {source}: {e.strerror or e}") from None


def lean_file(row: Dict[str, Any]) -> Dict[str, Any]:
    owners = row.get("owners") or []
    return compact(
        {
            "id": row.get("id"),
            "name": row.get("name"),
            "link": row.get("webViewLink"),
            "changed": row.get("modifiedTime"),
            "owner": owners[0].get("emailAddress") if owners else None,
            "shared": row.get("shared") or None,
        }
    )


class GoogleFiles:
    """Drive calls for one kind of Google file."""

    FILE_TYPE = ""
    FILE_WORD = "file"

    def _file_id(self, value: Any) -> str:
        """The id behind a link, an id or an exact name."""
        text = str(value or "").strip()
        if not text:
            raise ValueError(f"Say which {self.FILE_WORD}: link, id or name.")
        link = re.search(r"/d/([\w-]{20,})", text) or re.search(
            r"[?&]id=([\w-]{20,})", text
        )
        if link:
            return link[1]
        if re.fullmatch(r"[\w-]{25,}", text):
            return text
        found = self._google(  # type: ignore[attr-defined]
            "GET",
            FILES,
            params={
                "q": f"name = {quoted(text)} and mimeType = {quoted(self.FILE_TYPE)} "
                "and trashed = false",
                "fields": f"files({_FIELDS})",
                "orderBy": "modifiedTime desc",
                "pageSize": 10,
                "includeItemsFromAllDrives": True,
                **_SHARED,
            },
        )
        if "error" in found:
            raise ValueError(found["error"])
        rows = found["result"].get("files") or []
        if not rows:
            raise ValueError(
                f"There is no {self.FILE_WORD} named '{text}'. Give its link, or list "
                "the files first."
            )
        if len(rows) > 1:
            links = ", ".join(str(r.get("webViewLink")) for r in rows[:5])
            raise ValueError(
                f"Several {self.FILE_WORD}s are named '{text}'. Say which: {links}"
            )
        return rows[0]["id"]

    def _files(
        self,
        search: Optional[str],
        containing: Optional[str],
        mine: bool,
        folder: Optional[str],
        limit: int,
        page: Optional[str],
    ) -> Result:
        query = [f"mimeType = {quoted(self.FILE_TYPE)}", "trashed = false"]
        if search:
            query += [f"name contains {quoted(w)}" for w in str(search).split()]
        if containing:
            query.append(f"fullText contains {quoted(containing)}")
        if mine:
            query.append("'me' in owners")
        if folder:
            query.append(f"{quoted(self._folder_id(folder))} in parents")
        found = self._google(  # type: ignore[attr-defined]
            "GET",
            FILES,
            params={
                "q": " and ".join(query),
                "fields": f"nextPageToken,files({_FIELDS})",
                # Google sorts a text search by itself and refuses an order.
                "orderBy": None if containing else "modifiedTime desc",
                "pageSize": min(max(int(limit), 1), 100),
                "pageToken": page,
                "includeItemsFromAllDrives": True,
                **_SHARED,
            },
        )
        if "error" in found:
            return found
        body = found["result"]
        return ok(
            clean(
                {
                    "files": [lean_file(r) for r in body.get("files") or []],
                    "next_page": body.get("nextPageToken"),
                }
            )
        )

    @staticmethod
    def _folder_id(value: str) -> str:
        link = re.search(r"/folders/([\w-]{15,})", str(value))
        return link[1] if link else str(value).strip()

    def _about_file(self, file_id: str) -> Result:
        found = self._google(  # type: ignore[attr-defined]
            "GET", f"{FILES}/{file_id}", params={"fields": _FIELDS, **_SHARED}
        )
        return found if "error" in found else ok(lean_file(found["result"]))

    def _put_in_folder(self, file_id: str, folder: str) -> Result:
        """New files start in My Drive; move one to the folder asked for."""
        return self._google(  # type: ignore[attr-defined]
            "PATCH",
            f"{FILES}/{file_id}",
            params={
                "addParents": self._folder_id(folder),
                "removeParents": "root",
                "fields": "id",
                **_SHARED,
            },
            json={},
        )

    def _copy_file(
        self, file_id: str, name: Optional[str], folder: Optional[str]
    ) -> Result:
        made = self._google(  # type: ignore[attr-defined]
            "POST",
            f"{FILES}/{file_id}/copy",
            params={"fields": _FIELDS, **_SHARED},
            json=clean(
                {
                    "name": name,
                    "parents": [self._folder_id(folder)] if folder else None,
                }
            ),
        )
        return made if "error" in made else ok(lean_file(made["result"]))

    def _rename_file(self, file_id: str, name: str) -> Result:
        done = self._google(  # type: ignore[attr-defined]
            "PATCH",
            f"{FILES}/{file_id}",
            params={"fields": _FIELDS, **_SHARED},
            json={"name": name},
        )
        return done if "error" in done else ok(lean_file(done["result"]))

    def _trash_file(self, file_id: str) -> Result:
        done = self._google(  # type: ignore[attr-defined]
            "PATCH",
            f"{FILES}/{file_id}",
            params={"fields": _FIELDS, **_SHARED},
            json={"trashed": True},
        )
        if "error" in done:
            return done
        return ok({**lean_file(done["result"]), "note": "In the trash for 30 days."})

    def _export_bytes(self, file_id: str, kind: str) -> Result:
        """The file in another format. Google refuses more than 10 MB there, and
        then its download link still works."""
        found = self._google(  # type: ignore[attr-defined]
            "GET",
            f"{FILES}/{file_id}/export",
            params={"mimeType": kind},
            raw=True,
            timeout=_FILE_SECONDS,
        )
        if "error" not in found or "too large" not in found["error"]:
            return found
        links = self._google(  # type: ignore[attr-defined]
            "GET", f"{FILES}/{file_id}", params={"fields": "exportLinks", **_SHARED}
        )
        if "error" in links:
            return found
        link = (links["result"].get("exportLinks") or {}).get(kind)
        if not str(link or "").startswith("https://docs.google.com/"):
            return found
        # The link sends the browser on to a signed address, which needs no token.
        try:
            response = httpx.get(
                link,
                headers=self._auth_header(),  # type: ignore[attr-defined]
                follow_redirects=True,
                timeout=_FILE_SECONDS,
            )
        except httpx.HTTPError as e:
            return fail(f"Could not reach Google: {e}")
        return ok(response.content) if response.status_code < 400 else found

    def _import_bytes(
        self, data: bytes, kind: str, name: str, folder: Optional[str]
    ) -> Result:
        """Upload a file and have Google turn it into its own kind."""
        about = clean(
            {
                "name": name,
                "mimeType": self.FILE_TYPE,
                "parents": [self._folder_id(folder)] if folder else None,
            }
        )
        edge = uuid.uuid4().hex
        body = b"".join(
            [
                f"--{edge}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode(),
                jsonlib.dumps(about).encode("utf-8"),
                f"\r\n--{edge}\r\nContent-Type: {kind}\r\n\r\n".encode(),
                data,
                f"\r\n--{edge}--\r\n".encode(),
            ]
        )
        made = self._google(  # type: ignore[attr-defined]
            "POST",
            UPLOAD,
            params={"uploadType": "multipart", "fields": _FIELDS, **_SHARED},
            content=body,
            headers={"Content-Type": f"multipart/related; boundary={edge}"},
            timeout=_FILE_SECONDS,
        )
        return made if "error" in made else ok(lean_file(made["result"]))

    # ── sharing ──────────────────────────────────────────────────────

    def _permissions(self, file_id: str) -> Result:
        found = self._google(  # type: ignore[attr-defined]
            "GET",
            f"{FILES}/{file_id}/permissions",
            params={
                "fields": "permissions(id,type,role,emailAddress,domain)",
                "pageSize": 100,
                **_SHARED,
            },
        )
        if "error" in found:
            return found
        return ok(found["result"].get("permissions") or [])

    @staticmethod
    def _who_has(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        words = {v: k for k, v in ROLES.items()}
        return [
            {
                "who": r.get("emailAddress")
                or r.get("domain")
                or "anyone with the link",
                "role": words.get(str(r.get("role")), r.get("role")),
            }
            for r in rows
        ]

    def _share_file(
        self,
        file_id: str,
        who: Optional[str],
        role: str,
        notify: bool,
        message: Optional[str],
    ) -> Result:
        """Give, change or take access; without ``who``, only show it."""
        rows = self._permissions(file_id)
        if "error" in rows:
            return rows
        if not who:
            return ok({"access": self._who_has(rows["result"])})
        role = str(role or "").strip().lower()
        if role not in ROLES and role != "none":
            raise ValueError(f"role is one of: {', '.join(ROLES)} or none.")
        target = str(who).strip()
        public = target.lower() == "anyone"
        had = next(
            (
                r
                for r in rows["result"]
                if (public and r.get("type") == "anyone")
                or str(r.get("emailAddress") or "").lower() == target.lower()
            ),
            None,
        )
        base = f"{FILES}/{file_id}/permissions"
        if role == "none":
            if not had:
                raise ValueError(f"{target} has no access of their own to this file.")
            done = self._google(  # type: ignore[attr-defined]
                "DELETE", f"{base}/{had['id']}", params=dict(_SHARED)
            )
        elif had:
            done = self._google(  # type: ignore[attr-defined]
                "PATCH",
                f"{base}/{had['id']}",
                params=dict(_SHARED),
                json={"role": ROLES[role]},
            )
        else:
            if not public and "@" not in target:
                raise ValueError("Give an email address, or anyone.")
            done = self._google(  # type: ignore[attr-defined]
                "POST",
                base,
                params={
                    "sendNotificationEmail": None if public else bool(notify),
                    "emailMessage": message if notify and not public else None,
                    **_SHARED,
                },
                json={"type": "anyone", "role": ROLES[role]}
                if public
                else {"type": "user", "role": ROLES[role], "emailAddress": target},
            )
        if "error" in done:
            return done
        now = self._permissions(file_id)
        if "error" in now:
            return fail(f"Shared, but could not read the list: {now['error']}")
        return ok({"access": self._who_has(now["result"])})
