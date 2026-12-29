"""Databricks client: SQL, Unity Catalog, files, jobs, pipelines, Genie and more.

One account = one Databricks user in one workspace. SQL runs on a warehouse:
the one an action names, else the one chosen when connecting, else one that
runs already. Long work (statements, runs, Genie answers) is waited for up to
a limit and can be picked up again by its id.
"""

from __future__ import annotations

import base64
import contextlib
import csv
import io
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlparse

import httpx

from ... import IntegrationSpec, register_client
from ...helpers import Result
from .._rest import (
    FILE_TIMEOUT,
    RestClient,
    RestCredential,
    SignIn,
    clean,
    compact,
    ok,
    pick,
    read_file,
    save_file,
    seg,
    text,
    within,
)

UC = "/api/2.1/unity-catalog"
JOBS = "/api/2.2/jobs"
GENIE = "/api/2.0/genie/spaces"
MOST_ROWS = 1000
MOST_WAIT = 600
MOST_BYTES = 500 * 1024 * 1024  # of a result that is saved to a file
# Statements that only read. WITH may also start one that writes.
_READS = re.compile(
    r"[\s(]*(select|with|show|describe|desc|explain|values|list|table)\b", re.I
)
_WRITES = re.compile(r"\b(insert|update|delete|merge)\b", re.I)
LANGUAGES = {".py": "PYTHON", ".sql": "SQL", ".scala": "SCALA", ".r": "R"}


@dataclass
class DatabricksCredential(RestCredential):
    host: str = ""
    warehouse_id: str = ""


DATABRICKS = IntegrationSpec(
    name="databricks",
    platform_id="databricks",
    cred_class=DatabricksCredential,
    cred_file="databricks.json",
)


def sign_in_for(host: str) -> SignIn:
    """Every workspace has its own sign-in page. ``databricks-cli`` is the
    public app that Databricks documents for tools on a user's computer; it
    answers to this one address only."""
    return SignIn(
        authorize_url=f"{host}/oidc/v1/authorize",
        token_url=f"{host}/oidc/v1/token",
        scopes=("all-apis", "offline_access"),
        app_id="databricks-cli",
        port=8020,
    )


# ── values ──────────────────────────────────────────────────────────────


def host_of(value: str) -> str:
    """``https://workspace`` from whatever address was copied."""
    given = str(value or "").strip()
    if not given:
        raise ValueError("Type the address of your Databricks workspace.")
    parts = urlparse(given if "://" in given else f"https://{given}")
    name = (parts.hostname or "").lower()
    if "." not in name or parts.scheme != "https":
        raise ValueError(
            "This is no workspace address. It looks like "
            "https://dbc-a1b2345c-d6e7.cloud.databricks.com."
        )
    if name.startswith("accounts."):
        raise ValueError(
            "This is the account console. Open your workspace there and copy its "
            "address."
        )
    return f"https://{name}"


def when(ms: Any) -> Optional[str]:
    try:
        if not int(ms):
            return None
        return (
            datetime.fromtimestamp(int(ms) / 1000, timezone.utc)
            .astimezone()
            .isoformat(timespec="seconds")
        )
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def reads_only(statement: str) -> bool:
    """Whether a statement cannot change anything. Texts and comments are left
    out of the search for words such as DELETE."""
    bare = re.sub(r"'(?:[^'\\]|\\.|'')*'|\"[^\"]*\"|`[^`]*`", "''", statement)
    bare = re.sub(r"--[^\n]*|/\*.*?\*/", " ", bare, flags=re.S).strip().rstrip(";")
    found = _READS.match(bare)
    if not found or ";" in bare:
        return False
    return found.group(1).lower() != "with" or not _WRITES.search(bare)


def parameter(name: str, value: Any) -> Dict[str, Any]:
    """The value of ``:name`` in a statement."""
    kinds = {int: "BIGINT", float: "DOUBLE"}
    if isinstance(value, (dict, list)):
        value = json.dumps(value)
    elif isinstance(value, bool):
        return {"name": name, "value": str(value).lower(), "type": "BOOLEAN"}
    given = None if value is None else str(value)
    return {"name": name, "value": given, "type": kinds.get(type(value), "STRING")}


def path_of(path: str) -> str:
    """A Unity Catalog volume path for the files API."""
    clean_path = "/" + str(path or "").strip().strip("/")
    if clean_path.lower().startswith("/dbfs/volumes/"):
        clean_path = clean_path[5:]
    if not clean_path.startswith("/Volumes/"):
        raise ValueError(
            "Give a volume path: /Volumes/<catalog>/<schema>/<volume>/folder/file."
        )
    return quote(clean_path, safe="/")


def state_of(run: Dict[str, Any]) -> Dict[str, Any]:
    """A run's state in the new or the old shape."""
    status = run.get("status") or {}
    old = run.get("state") or {}
    end = status.get("termination_details") or {}
    return compact(
        {
            "state": status.get("state") or old.get("life_cycle_state"),
            "result": end.get("code") or old.get("result_state"),
            "message": end.get("message") or old.get("state_message"),
        }
    )


@register_client
class DatabricksClient(RestClient):
    spec = DATABRICKS
    PLATFORM_ID = DATABRICKS.platform_id
    SERVICE = "Databricks"
    CREDENTIAL = DatabricksCredential
    HINTS = {404: "Check the name or id."}

    def _base(self) -> str:
        return self._load().host

    @property
    def SIGN_IN(self) -> Optional[SignIn]:  # type: ignore[override]
        return sign_in_for(self._load().host) if self._cred else None

    def _problem(self, response: httpx.Response, body: Any) -> str:
        """A dead token may come as 403."""
        said = self._message(body)
        if response.status_code == 403 and re.search(
            r"invalid (access )?token", said, re.I
        ):
            return (
                "Databricks does not accept this sign-in any more. Reconnect "
                "Databricks in Settings."
            )
        return super()._problem(response, body)

    def _pages(
        self,
        path: str,
        key: str,
        limit: int,
        page: Optional[str],
        size: str,
        **params: Any,
    ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """Rows of a list. Databricks may send empty pages before the end."""
        rows: List[Dict[str, Any]] = []
        for _n in range(20):
            query = {**params, size: limit, "page_token": page}
            body = self._call("GET", path, params=query)
            rows += body.get(key) or []
            page = body.get("next_page_token") or None
            if rows or not page:
                break
        return rows, page

    # ── SQL ──────────────────────────────────────────────────────────

    def _warehouses(self) -> List[Dict[str, Any]]:
        return self._call("GET", "/api/2.0/sql/warehouses").get("warehouses") or []

    def _warehouse(self, wanted: Optional[str] = None) -> str:
        """By name or id; else the usual one; else one that runs."""
        cred = self._load()
        given = str(wanted or "").strip()
        if not given and cred.warehouse_id:
            return cred.warehouse_id
        rows = self._warehouses()
        if given:
            for row in rows:
                if given.lower() in (row["id"].lower(), str(row.get("name")).lower()):
                    return row["id"]
            seen = ", ".join(str(r.get("name")) for r in rows) or "none"
            raise ValueError(f"There is no SQL warehouse '{given}'. There are: {seen}.")
        if not rows:
            raise ValueError("The user can use no SQL warehouse in this workspace.")
        order = {"RUNNING": 0, "STARTING": 1}
        rows.sort(key=lambda r: order.get(str(r.get("state")), 2))
        return rows[0]["id"]

    def list_warehouses(self) -> Result:
        rows = [
            pick(
                w,
                "id",
                "name",
                "state",
                "cluster_size",
                "warehouse_type",
                "auto_stop_mins",
            )
            for w in self._warehouses()
        ]
        return ok({"warehouses": rows, "usual": self._load().warehouse_id or None})

    def set_warehouse_running(self, warehouse: str, running: bool = True) -> Result:
        found = self._warehouse(warehouse)
        step = "start" if running else "stop"
        self._call("POST", f"/api/2.0/sql/warehouses/{found}/{step}")
        return ok({"warehouse_id": found, "running": running})

    @staticmethod
    def _table(body: Dict[str, Any], rows: List[Any], most: int) -> Dict[str, Any]:
        manifest = body.get("manifest") or {}
        columns = [
            c.get("name") for c in (manifest.get("schema") or {}).get("columns") or []
        ]
        total = manifest.get("total_row_count")
        out = {"columns": columns, "rows": rows[:most], "row_count": total}
        if total is not None and total > len(out["rows"]):
            out["note"] = "Not all rows are shown. Use save_to for all of them."
        return out

    def _finish(self, body: Dict[str, Any], wait: int) -> Dict[str, Any]:
        """Wait for a statement, at most ``wait`` seconds."""
        until, pause = time.monotonic() + wait, 1.0
        while (body.get("status") or {}).get("state") in ("PENDING", "RUNNING"):
            if time.monotonic() + pause > until:
                break
            time.sleep(pause)
            pause = min(pause * 1.5, 10.0)
            path = f"/api/2.0/sql/statements/{seg(body['statement_id'])}"
            body = self._call("GET", path)
        return body

    def _rows(self, body: Dict[str, Any], most: Optional[int]) -> List[Any]:
        """The rows of a finished statement, chunk by chunk. A chunk holds its
        rows, or links to them that work without a sign-in."""
        size = (body.get("manifest") or {}).get("total_byte_count") or 0
        if most is None and size > MOST_BYTES:
            raise ValueError(
                f"The result has {size // 1024**2} MB, more than a file may have here "
                f"({MOST_BYTES // 1024**2} MB). Select fewer rows or columns."
            )
        path = f"/api/2.0/sql/statements/{seg(body['statement_id'])}/result/chunks/"
        rows: List[Any] = []
        chunk = body.get("result") or {}
        while True:
            links = chunk.get("external_links") or []
            for link in links:
                rows += self._call(
                    "GET",
                    link["external_link"],
                    headers=link.get("http_headers"),
                    auth=False,
                    timeout=FILE_TIMEOUT,
                )
            rows += chunk.get("data_array") or []
            after = (links[-1] if links else chunk).get("next_chunk_index")
            if after is None or (most is not None and len(rows) >= most):
                return rows
            chunk = self._call("GET", f"{path}{int(after)}")

    def _answer(
        self, body: Dict[str, Any], most: int, save_to: Optional[str], name: str
    ) -> Result:
        status = body.get("status") or {}
        state = status.get("state")
        out: Dict[str, Any] = {"statement_id": body.get("statement_id"), "state": state}
        if state in ("PENDING", "RUNNING"):
            out["note"] = "It still runs. Read it later with get_databricks_statement."
            return ok(out)
        if state != "SUCCEEDED":
            said = (status.get("error") or {}).get("message") or "no reason given"
            raise ValueError(f"The statement ended as {state}: {said}")
        rows = self._rows(body, None if save_to else most)
        out.update(self._table(body, rows, 20 if save_to else most))
        if save_to:
            sheet = io.StringIO(newline="")
            writer = csv.writer(sheet)
            writer.writerow(out["columns"])
            writer.writerows(rows)
            data = sheet.getvalue().encode("utf-8-sig")
            out["file"] = save_file(save_to, f"{name}.csv", data)
            out["saved_rows"] = len(rows)
            out.pop("note", None)
        return ok(compact(out))

    def _run_statement(
        self,
        statement: str,
        warehouse: Optional[str],
        catalog: Optional[str],
        schema: Optional[str],
        params: Optional[Dict[str, Any]],
        wait: int,
        large: bool = False,
    ) -> Dict[str, Any]:
        given = [parameter(k, v) for k, v in (params or {}).items()]
        body = self._call(
            "POST",
            "/api/2.0/sql/statements",
            json=clean(
                {
                    "statement": statement,
                    "warehouse_id": self._warehouse(warehouse),
                    "catalog": catalog,
                    "schema": schema,
                    "parameters": given or None,
                    "wait_timeout": "30s",
                    "on_wait_timeout": "CONTINUE",
                    "format": "JSON_ARRAY",
                    # Without links a result may have 25 MB at most.
                    "disposition": "EXTERNAL_LINKS" if large else "INLINE",
                }
            ),
            timeout=90.0,
        )
        return self._finish(body, wait)

    def query(
        self,
        statement: str,
        warehouse: Optional[str] = None,
        catalog: Optional[str] = None,
        schema: Optional[str] = None,
        params: Optional[Dict[str, Any]] = None,
        max_rows: int = 100,
        save_to: Optional[str] = None,
        wait_seconds: int = 300,
    ) -> Result:
        if not reads_only(statement):
            raise ValueError(
                "This action only reads: one SELECT, WITH, SHOW, DESCRIBE or EXPLAIN. "
                "Use run_databricks_sql for statements that change something."
            )
        wait = within(wait_seconds, MOST_WAIT)
        body = self._run_statement(
            statement, warehouse, catalog, schema, params, wait, bool(save_to)
        )
        return self._answer(body, within(max_rows, MOST_ROWS), save_to, "query")

    def run_sql(
        self,
        statement: str,
        warehouse: Optional[str] = None,
        catalog: Optional[str] = None,
        schema: Optional[str] = None,
        params: Optional[Dict[str, Any]] = None,
        wait_seconds: int = 300,
    ) -> Result:
        wait = within(wait_seconds, MOST_WAIT)
        body = self._run_statement(statement, warehouse, catalog, schema, params, wait)
        return self._answer(body, 100, None, "result")

    def get_statement(
        self,
        statement_id: str,
        max_rows: int = 100,
        save_to: Optional[str] = None,
        wait_seconds: int = 60,
    ) -> Result:
        body = self._call("GET", f"/api/2.0/sql/statements/{seg(statement_id)}")
        body = self._finish(body, within(wait_seconds, MOST_WAIT))
        return self._answer(body, within(max_rows, MOST_ROWS), save_to, "query")

    def cancel_statement(self, statement_id: str) -> Result:
        self._call("POST", f"/api/2.0/sql/statements/{seg(statement_id)}/cancel")
        return ok({"canceled": statement_id})

    def list_history(
        self,
        failed_only: bool = False,
        warehouse: Optional[str] = None,
        limit: int = 25,
        page: Optional[str] = None,
    ) -> Result:
        # The filter is an object, which travels as dotted query names.
        filters: Dict[str, Any] = {}
        if failed_only:
            filters["filter_by.statuses"] = "FAILED"
        if warehouse:
            filters["filter_by.warehouse_ids"] = self._warehouse(warehouse)
        body = self._call(
            "GET",
            "/api/2.0/sql/history/queries",
            params={
                **filters,
                "max_results": within(limit),
                "page_token": page,
                "include_metrics": True,
            },
        )
        rows = [
            compact(
                {
                    "statement_id": q.get("query_id"),
                    "statement": str(q.get("query_text") or "")[:500],
                    "status": q.get("status"),
                    "by": q.get("user_name"),
                    "started": when(q.get("query_start_time_ms")),
                    "seconds": round((q.get("duration") or 0) / 1000, 1),
                    "rows": q.get("rows_produced"),
                    "read_bytes": (q.get("metrics") or {}).get("read_bytes"),
                    "error": q.get("error_message"),
                }
            )
            for q in body.get("res") or []
        ]
        return ok(clean({"queries": rows, "next": body.get("next_page_token")}))

    def list_saved_queries(self, limit: int = 50, page: Optional[str] = None) -> Result:
        rows, more = self._pages(
            "/api/2.0/sql/queries", "results", within(limit), page, "page_size"
        )
        keep = ("id", "display_name", "description", "owner_user_name", "update_time")
        return ok(clean({"queries": [pick(q, *keep) for q in rows], "next": more}))

    def get_saved_query(self, query_id: str) -> Result:
        return ok(compact(self._call("GET", f"/api/2.0/sql/queries/{seg(query_id)}")))

    def run_saved_query(
        self,
        query_id: str,
        params: Optional[Dict[str, Any]] = None,
        max_rows: int = 100,
        save_to: Optional[str] = None,
    ) -> Result:
        found = self._call("GET", f"/api/2.0/sql/queries/{seg(query_id)}")
        return self.query(
            found.get("query_text") or "",
            found.get("warehouse_id"),
            found.get("catalog"),
            found.get("schema"),
            params,
            max_rows,
            save_to,
        )

    def save_query(
        self,
        name: str,
        statement: str,
        description: Optional[str] = None,
        warehouse: Optional[str] = None,
        catalog: Optional[str] = None,
        schema: Optional[str] = None,
    ) -> Result:
        query = clean(
            {
                "display_name": name,
                "query_text": statement,
                "description": description,
                "warehouse_id": self._warehouse(warehouse),
                "catalog": catalog,
                "schema": schema,
            }
        )
        made = self._call("POST", "/api/2.0/sql/queries", json={"query": query})
        return ok(pick(made, "id", "display_name"))

    def delete_saved_query(self, query_id: str) -> Result:
        self._call("DELETE", f"/api/2.0/sql/queries/{seg(query_id)}")
        return ok({"deleted": query_id})

    # ── catalogs, schemas, tables, volumes ───────────────────────────

    def list_catalogs(self, limit: int = 100, page: Optional[str] = None) -> Result:
        rows, more = self._pages(
            f"{UC}/catalogs", "catalogs", within(limit, 1000), page, "max_results"
        )
        keep = ("name", "comment", "owner", "catalog_type")
        return ok(clean({"catalogs": [pick(c, *keep) for c in rows], "next": more}))

    def list_schemas(
        self, catalog: str, limit: int = 100, page: Optional[str] = None
    ) -> Result:
        rows, more = self._pages(
            f"{UC}/schemas",
            "schemas",
            within(limit, 1000),
            page,
            "max_results",
            catalog_name=catalog,
        )
        keep = ("full_name", "comment", "owner")
        return ok(clean({"schemas": [pick(s, *keep) for s in rows], "next": more}))

    def list_tables(
        self, catalog: str, schema: str, limit: int = 50, page: Optional[str] = None
    ) -> Result:
        rows, more = self._pages(
            f"{UC}/tables",
            "tables",
            within(limit, 50),
            page,
            "max_results",
            catalog_name=catalog,
            schema_name=schema,
            omit_columns=True,
            omit_properties=True,
        )
        keep = ("full_name", "table_type", "comment", "owner")
        return ok(clean({"tables": [pick(t, *keep) for t in rows], "next": more}))

    def find_tables(
        self,
        catalog: str,
        words: str,
        schema: Optional[str] = None,
        limit: int = 50,
        page: Optional[str] = None,
    ) -> Result:
        rows, more = self._pages(
            f"{UC}/table-summaries",
            "tables",
            within(limit, 1000),
            page,
            "max_results",
            catalog_name=catalog,
            schema_name_pattern=schema,
            table_name_pattern=f"%{words.strip()}%",
        )
        found = [pick(t, "full_name", "table_type") for t in rows]
        return ok(clean({"tables": found, "next": more}))

    def get_table(self, table: str) -> Result:
        found = self._call("GET", f"{UC}/tables/{seg(table)}")
        keep = ("full_name", "table_type", "data_source_format", "comment", "owner")
        return ok(
            {
                **pick(found, *keep, "view_definition"),
                "updated": when(found.get("updated_at")),
                "columns": [
                    compact(
                        {
                            "name": c.get("name"),
                            "type": c.get("type_text"),
                            "comment": c.get("comment"),
                            "nullable": None if c.get("nullable") else False,
                            "partition": c.get("partition_index") is not None or None,
                        }
                    )
                    for c in found.get("columns") or []
                ],
            }
        )

    def create_schema(
        self, catalog: str, name: str, comment: Optional[str] = None
    ) -> Result:
        body = clean({"catalog_name": catalog, "name": name, "comment": comment})
        made = self._call("POST", f"{UC}/schemas", json=body)
        return ok(pick(made, "full_name", "comment"))

    def delete_schema(self, schema: str, with_tables: bool = False) -> Result:
        params = {"force": True} if with_tables else None
        self._call("DELETE", f"{UC}/schemas/{seg(schema)}", params=params)
        return ok({"deleted": schema})

    def delete_table(self, table: str) -> Result:
        self._call("DELETE", f"{UC}/tables/{seg(table)}")
        note = "Managed tables can be brought back for 7 days with UNDROP TABLE."
        return ok({"deleted": table, "note": note})

    def list_volumes(
        self, catalog: str, schema: str, limit: int = 100, page: Optional[str] = None
    ) -> Result:
        rows, more = self._pages(
            f"{UC}/volumes",
            "volumes",
            within(limit, 1000),
            page,
            "max_results",
            catalog_name=catalog,
            schema_name=schema,
        )
        found = [
            {
                **pick(v, "full_name", "volume_type", "comment"),
                "path": f"/Volumes/{catalog}/{schema}/{v.get('name')}",
            }
            for v in rows
        ]
        return ok(clean({"volumes": found, "next": more}))

    def create_volume(
        self, catalog: str, schema: str, name: str, comment: Optional[str] = None
    ) -> Result:
        body = {
            "catalog_name": catalog,
            "schema_name": schema,
            "name": name,
            "volume_type": "MANAGED",
            "comment": comment,
        }
        self._call("POST", f"{UC}/volumes", json=clean(body))
        return ok({"path": f"/Volumes/{catalog}/{schema}/{name}"})

    # ── files in volumes ─────────────────────────────────────────────

    def list_files(
        self, path: str, limit: int = 100, page: Optional[str] = None
    ) -> Result:
        body = self._call(
            "GET",
            f"/api/2.0/fs/directories{path_of(path)}",
            params={"page_size": within(limit, 1000), "page_token": page},
        )
        rows = [
            compact(
                {
                    "path": f.get("path"),
                    "folder": f.get("is_directory") or None,
                    "bytes": None if f.get("is_directory") else f.get("file_size"),
                    "changed": when(f.get("last_modified")),
                }
            )
            for f in body.get("contents") or []
        ]
        return ok(clean({"files": rows, "next": body.get("next_page_token")}))

    def upload_file(self, file: str, path: str, overwrite: bool = False) -> Result:
        """``path`` ending in / means: into this folder."""
        name, data, _kind = read_file(file, most_mb=5000)
        target = path_of(path) + (
            f"/{quote(name)}" if path.rstrip().endswith("/") else ""
        )
        self._call(
            "PUT",
            f"/api/2.0/fs/files{target}",
            params={"overwrite": overwrite},
            content=data,
            headers={"Content-Type": "application/octet-stream"},
            timeout=3 * FILE_TIMEOUT,
        )
        return ok({"path": httpx.URL(f"https://x{target}").path, "bytes": len(data)})

    def download_file(
        self, path: str, folder: str, name: Optional[str] = None
    ) -> Result:
        response = self._call(
            "GET",
            f"/api/2.0/fs/files{path_of(path)}",
            raw=True,
            timeout=3 * FILE_TIMEOUT,
        )
        called = name or path.rstrip("/").rsplit("/", 1)[-1]
        return ok({"file": save_file(folder, called, response.content)})

    def delete_file(self, path: str, folder: bool = False) -> Result:
        """A folder must be empty."""
        kind = "directories" if folder else "files"
        self._call("DELETE", f"/api/2.0/fs/{kind}{path_of(path)}")
        return ok({"deleted": path})

    def create_folder(self, path: str) -> Result:
        self._call("PUT", f"/api/2.0/fs/directories{path_of(path)}")
        return ok({"path": path})

    # ── jobs ─────────────────────────────────────────────────────────

    def list_jobs(
        self, name: Optional[str] = None, limit: int = 50, page: Optional[str] = None
    ) -> Result:
        """``name`` is the whole name, without regard to case."""
        rows, more = self._pages(
            f"{JOBS}/list", "jobs", within(limit), page, "limit", name=name
        )
        found = []
        for job in rows:
            settings = job.get("settings") or {}
            found.append(
                compact(
                    {
                        "job_id": job.get("job_id"),
                        "name": settings.get("name"),
                        "by": job.get("creator_user_name"),
                        "schedule": (settings.get("schedule") or {}).get(
                            "quartz_cron_expression"
                        ),
                        "paused": (settings.get("schedule") or {}).get("pause_status")
                        == "PAUSED"
                        or None,
                    }
                )
            )
        return ok(clean({"jobs": found, "next": more}))

    def _job(self, job: Any) -> int:
        given = str(job).strip()
        if given.isdigit():
            return int(given)
        rows, _more = self._pages(f"{JOBS}/list", "jobs", 20, None, "limit", name=given)
        if len(rows) == 1:
            return int(rows[0]["job_id"])
        if rows:
            seen = ", ".join(str(r["job_id"]) for r in rows)
            raise ValueError(f"Several jobs are named '{given}': {seen}. Give the id.")
        raise ValueError(f"There is no job named '{given}'. Give its exact name or id.")

    def get_job(self, job: str) -> Result:
        found = self._call("GET", f"{JOBS}/get", params={"job_id": self._job(job)})
        return ok(compact(found))

    def create_job(self, name: str, settings: Dict[str, Any]) -> Result:
        """``settings`` as Databricks names them: tasks, schedule..."""
        if not settings.get("tasks"):
            raise ValueError("settings needs tasks.")
        made = self._call("POST", f"{JOBS}/create", json={**settings, "name": name})
        return ok({"job_id": made.get("job_id"), "name": name})

    def update_job(
        self,
        job: str,
        settings: Dict[str, Any],
        remove: Optional[List[str]] = None,
    ) -> Result:
        """Only the given settings change. A list such as tasks merges by its
        keys."""
        if not settings and not remove:
            raise ValueError("Give at least one thing to change.")
        found = self._job(job)
        body = {
            "job_id": found,
            "new_settings": settings or None,
            "fields_to_remove": remove or None,
        }
        self._call("POST", f"{JOBS}/update", json=clean(body))
        return ok({"job_id": found, "changed": True})

    def delete_job(self, job: str) -> Result:
        found = self._job(job)
        self._call("POST", f"{JOBS}/delete", json={"job_id": found})
        return ok({"deleted": found})

    def run_job(
        self,
        job: str,
        params: Optional[Dict[str, Any]] = None,
        wait_seconds: int = 0,
    ) -> Result:
        body = {
            "job_id": self._job(job),
            "job_parameters": {k: str(v) for k, v in (params or {}).items()} or None,
        }
        made = self._call("POST", f"{JOBS}/run-now", json=clean(body))
        return self._after(made["run_id"], wait_seconds)

    def run_notebook(
        self,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        cluster_id: Optional[str] = None,
        wait_seconds: int = 300,
    ) -> Result:
        """Once, on serverless compute unless a cluster is given."""
        task = {
            "task_key": "run",
            "notebook_task": clean(
                {
                    "notebook_path": path,
                    "base_parameters": {k: str(v) for k, v in (params or {}).items()}
                    or None,
                }
            ),
            "existing_cluster_id": cluster_id,
        }
        name = f"CraftBot: {path.rsplit('/', 1)[-1]}"
        body = {"run_name": name, "tasks": [clean(task)]}
        made = self._call("POST", f"{JOBS}/runs/submit", json=body)
        return self._after(made["run_id"], wait_seconds)

    def _after(self, run_id: Any, wait_seconds: int) -> Result:
        if wait_seconds:
            return self.get_run(str(run_id), wait_seconds)
        return ok(
            {"run_id": run_id, "note": "See how it goes with get_databricks_run."}
        )

    def list_runs(
        self,
        job: Optional[str] = None,
        active_only: bool = False,
        limit: int = 20,
        page: Optional[str] = None,
    ) -> Result:
        rows, more = self._pages(
            f"{JOBS}/runs/list",
            "runs",
            within(limit, 25),
            page,
            "limit",
            job_id=self._job(job) if job else None,
            active_only=active_only or None,
        )
        return ok(clean({"runs": [self._lean_run(r) for r in rows], "next": more}))

    @staticmethod
    def _lean_run(run: Dict[str, Any]) -> Dict[str, Any]:
        return compact(
            {
                "run_id": run.get("run_id"),
                "job_id": run.get("job_id"),
                "name": run.get("run_name"),
                **state_of(run),
                "started": when(run.get("start_time")),
                "ended": when(run.get("end_time")),
                "seconds": round((run.get("run_duration") or 0) / 1000) or None,
                "url": run.get("run_page_url"),
            }
        )

    def get_run(self, run_id: str, wait_seconds: int = 0) -> Result:
        """The run with its tasks, and what they put out or why they failed."""
        until = time.monotonic() + min(max(int(wait_seconds or 0), 0), MOST_WAIT)
        while True:
            run = self._call("GET", f"{JOBS}/runs/get", params={"run_id": run_id})
            state = state_of(run).get("state")
            if state in ("TERMINATED", "SKIPPED", "INTERNAL_ERROR"):
                break
            if time.monotonic() + 5 > until:
                break
            time.sleep(5)
        tasks = []
        for task in (run.get("tasks") or [])[:20]:
            row = {"task": task.get("task_key"), **state_of(task)}
            if state_of(task).get("state") in ("TERMINATED", "INTERNAL_ERROR"):
                got = self._output(task.get("run_id"))
                row.update(got)
            tasks.append(compact(row))
        return ok({**self._lean_run(run), "tasks": tasks})

    def _output(self, run_id: Any) -> Dict[str, Any]:
        try:
            got = self._call(
                "GET", f"{JOBS}/runs/get-output", params={"run_id": run_id}
            )
        except ValueError:
            return {}  # not every kind of task has an output
        notebook = got.get("notebook_output") or {}
        return compact(
            {
                "output": notebook.get("result") or str(got.get("logs") or "")[-4000:],
                "error": got.get("error"),
                "trace": str(got.get("error_trace") or "")[-3000:],
            }
        )

    def cancel_run(self, run_id: str) -> Result:
        self._call("POST", f"{JOBS}/runs/cancel", json={"run_id": int(run_id)})
        return ok({"canceled": run_id})

    def repair_run(self, run_id: str, tasks: Optional[List[str]] = None) -> Result:
        """Run the failed tasks (or the given ones) of a run again."""
        run = self._call(
            "GET",
            f"{JOBS}/runs/get",
            params={"run_id": run_id, "include_history": True},
        )
        history = run.get("repair_history") or []
        latest = next((h["id"] for h in reversed(history) if h.get("id")), None)
        body = {
            "run_id": int(run_id),
            "latest_repair_id": latest,
            "rerun_tasks": tasks or None,
            "rerun_all_failed_tasks": True if not tasks else None,
        }
        done = self._call("POST", f"{JOBS}/runs/repair", json=clean(body))
        return ok({"run_id": run_id, "repair_id": done.get("repair_id")})

    # ── pipelines ────────────────────────────────────────────────────

    def list_pipelines(
        self, name: Optional[str] = None, limit: int = 50, page: Optional[str] = None
    ) -> Result:
        pattern = str(name or "").replace("'", "")
        rows, more = self._pages(
            "/api/2.0/pipelines",
            "statuses",
            within(limit),
            page,
            "max_results",
            filter=f"name LIKE '%{pattern}%'" if name else None,
        )
        keep = ("pipeline_id", "name", "state", "health", "creator_user_name")
        found = [
            {
                **pick(p, *keep),
                "last_update": ((p.get("latest_updates") or [{}])[0]).get("state"),
            }
            for p in rows
        ]
        return ok(clean({"pipelines": found, "next": more}))

    def get_pipeline(self, pipeline_id: str) -> Result:
        """The pipeline with its last updates and errors."""
        path = f"/api/2.0/pipelines/{seg(pipeline_id)}"
        found = self._call("GET", path)
        errors = self._call(
            "GET",
            f"{path}/events",
            params={"filter": "level='ERROR'", "max_results": 10},
        )
        events = [
            {"at": e.get("timestamp"), "message": e.get("message")}
            for e in errors.get("events") or []
        ]
        keep = ("pipeline_id", "name", "state", "health", "cause", "run_as_user_name")
        return ok(
            {
                **pick(found, *keep),
                "updates": [
                    pick(u, "update_id", "state", "creation_time")
                    for u in found.get("latest_updates") or []
                ],
                "errors": events,
            }
        )

    def run_pipeline(
        self,
        pipeline_id: str,
        full_refresh: bool = False,
        tables: Optional[List[str]] = None,
    ) -> Result:
        body: Dict[str, Any] = {}
        if tables:
            key = "full_refresh_selection" if full_refresh else "refresh_selection"
            body[key] = tables
        elif full_refresh:
            body["full_refresh"] = True
        path = f"/api/2.0/pipelines/{seg(pipeline_id)}/updates"
        return ok(pick(self._call("POST", path, json=body), "update_id"))

    def stop_pipeline(self, pipeline_id: str) -> Result:
        self._call("POST", f"/api/2.0/pipelines/{seg(pipeline_id)}/stop")
        return ok({"stopping": pipeline_id})

    # ── compute ──────────────────────────────────────────────────────

    def list_clusters(self, limit: int = 50, page: Optional[str] = None) -> Result:
        rows, more = self._pages(
            "/api/2.1/clusters/list", "clusters", within(limit), page, "page_size"
        )
        keep = ("cluster_id", "cluster_name", "state", "spark_version", "node_type_id")
        return ok(clean({"clusters": [pick(c, *keep) for c in rows], "next": more}))

    def get_cluster(self, cluster_id: str) -> Result:
        found = self._call(
            "GET", "/api/2.1/clusters/get", params={"cluster_id": cluster_id}
        )
        return ok(compact(found))

    def set_cluster_running(self, cluster_id: str, running: bool = True) -> Result:
        """``delete`` only stops a cluster; it can be started again."""
        step = "start" if running else "delete"
        self._call("POST", f"/api/2.1/clusters/{step}", json={"cluster_id": cluster_id})
        return ok({"cluster_id": cluster_id, "running": running})

    def restart_cluster(self, cluster_id: str) -> Result:
        self._call("POST", "/api/2.1/clusters/restart", json={"cluster_id": cluster_id})
        return ok({"restarting": cluster_id})

    def run_code(
        self,
        cluster_id: str,
        code: str,
        language: str = "python",
        wait_seconds: int = 300,
    ) -> Result:
        """Code on a running cluster, in a session of its own."""
        api = "/api/1.2"
        context = self._call(
            "POST",
            f"{api}/contexts/create",
            json={"clusterId": cluster_id, "language": language},
        )["id"]
        place = {"clusterId": cluster_id, "contextId": context}
        until = time.monotonic() + within(wait_seconds, MOST_WAIT)
        try:
            while True:
                state = self._call("GET", f"{api}/contexts/status", params=place)
                if state.get("status") != "Pending" or time.monotonic() > until:
                    break
                time.sleep(2)
            run = self._call(
                "POST",
                f"{api}/commands/execute",
                json={**place, "language": language, "command": code},
            )["id"]
            while True:
                state = self._call(
                    "GET", f"{api}/commands/status", params={**place, "commandId": run}
                )
                if state.get("status") in ("Finished", "Error", "Cancelled"):
                    break
                if time.monotonic() > until:
                    self._call(
                        "POST",
                        f"{api}/commands/cancel",
                        json={**place, "commandId": run},
                    )
                    raise ValueError("The code took too long and was stopped.")
                time.sleep(2)
        finally:
            with contextlib.suppress(ValueError):
                self._call("POST", f"{api}/contexts/destroy", json=place)
        result = state.get("results") or {}
        if result.get("resultType") == "error":
            raise ValueError(
                f"The code failed: {result.get('summary') or result.get('cause')}"
            )
        return ok({"output": result.get("data")})

    # ── notebooks, folders, repositories ─────────────────────────────

    def get_account(self) -> Result:
        me = self._call("GET", "/api/2.0/preview/scim/v2/Me")
        return ok(
            {
                "user": me.get("userName"),
                "name": me.get("displayName"),
                "workspace": self._load().host,
                "home": f"/Workspace/Users/{me.get('userName')}",
                "groups": [g.get("display") for g in me.get("groups") or []],
            }
        )

    def list_workspace(self, path: str = "/") -> Result:
        body = self._call("GET", "/api/2.0/workspace/list", params={"path": path})
        rows = [
            pick(o, "path", "object_type", "language")
            for o in body.get("objects") or []
        ]
        return ok({"objects": rows})

    def read_notebook(self, path: str, save_to: Optional[str] = None) -> Result:
        body = self._call(
            "GET", "/api/2.0/workspace/export", params={"path": path, "format": "AUTO"}
        )
        data = base64.b64decode(body.get("content") or "")
        if save_to:
            name = path.rsplit("/", 1)[-1]
            kind = body.get("file_type")
            name += f".{kind}" if kind and "." not in name else ""
            return ok({"file": save_file(save_to, name, data)})
        try:
            return ok({"path": path, "content": data.decode("utf-8")})
        except UnicodeDecodeError:
            raise ValueError("This file is no text. Use save_to.") from None

    def write_notebook(
        self,
        path: str,
        content: Optional[str] = None,
        file: Optional[str] = None,
        language: Optional[str] = None,
        overwrite: bool = False,
    ) -> Result:
        """A notebook from source text, or a local file as it is."""
        if bool(content) == bool(file):
            raise ValueError("Give content or file.")
        body: Dict[str, Any] = {"path": path, "overwrite": overwrite}
        if file:
            name, data, _kind = read_file(file, most_mb=10)
            body["format"] = "AUTO"
            kind = LANGUAGES.get(Path(name).suffix.lower())
        else:
            data = (content or "").encode("utf-8")
            kind = LANGUAGES.get(Path(path).suffix.lower())
            body["format"] = "SOURCE"
            body["language"] = (language or kind or "PYTHON").upper()
        body["content"] = base64.b64encode(data).decode("ascii")
        self._call("POST", "/api/2.0/workspace/import", json=body)
        return ok({"path": path, "bytes": len(data)})

    def create_workspace_folder(self, path: str) -> Result:
        self._call("POST", "/api/2.0/workspace/mkdirs", json={"path": path})
        return ok({"path": path})

    def delete_workspace_object(self, path: str, with_content: bool = False) -> Result:
        self._call(
            "POST",
            "/api/2.0/workspace/delete",
            json={"path": path, "recursive": with_content},
        )
        return ok({"deleted": path})

    def list_repos(
        self, path: Optional[str] = None, page: Optional[str] = None
    ) -> Result:
        body = self._call(
            "GET",
            "/api/2.0/repos",
            params={"path_prefix": path, "next_page_token": page},
        )
        keep = ("id", "path", "url", "branch", "head_commit_id")
        rows = [pick(r, *keep) for r in body.get("repos") or []]
        return ok(clean({"repos": rows, "next": body.get("next_page_token")}))

    def pull_repo(self, repo_id: str, branch: str) -> Result:
        """The newest state of a branch into the workspace."""
        body = self._call(
            "PATCH", f"/api/2.0/repos/{seg(repo_id)}", json={"branch": branch}
        )
        return ok(pick(body, "id", "path", "branch", "head_commit_id"))

    # ── Genie ────────────────────────────────────────────────────────

    def list_genie_spaces(self, limit: int = 50, page: Optional[str] = None) -> Result:
        rows, more = self._pages(GENIE, "spaces", within(limit), page, "page_size")
        keep = ("space_id", "title", "description")
        return ok(clean({"spaces": [pick(s, *keep) for s in rows], "next": more}))

    def ask_genie(
        self,
        space_id: str,
        question: str,
        conversation_id: Optional[str] = None,
        max_rows: int = 100,
        wait_seconds: int = 300,
    ) -> Result:
        """Ask in words; Genie writes the SQL, runs it and answers."""
        space = f"{GENIE}/{seg(space_id)}"
        if conversation_id:
            path = f"{space}/conversations/{seg(conversation_id)}/messages"
            message = self._call("POST", path, json={"content": question})
            talk = conversation_id
        else:
            made = self._call(
                "POST", f"{space}/start-conversation", json={"content": question}
            )
            message = made.get("message") or made
            talk = made.get("conversation_id") or message.get("conversation_id")
        number = message.get("message_id") or message.get("id")
        return self._genie_answer(space, talk, number, max_rows, wait_seconds)

    def get_genie_answer(
        self,
        space_id: str,
        conversation_id: str,
        message_id: str,
        max_rows: int = 100,
        wait_seconds: int = 60,
    ) -> Result:
        space = f"{GENIE}/{seg(space_id)}"
        return self._genie_answer(
            space, conversation_id, message_id, max_rows, wait_seconds
        )

    def _genie_answer(
        self, space: str, talk: Any, number: Any, max_rows: int, wait_seconds: int
    ) -> Result:
        path = f"{space}/conversations/{seg(talk)}/messages/{seg(number)}"
        until = time.monotonic() + within(wait_seconds, MOST_WAIT)
        while True:
            message = self._call("GET", path)
            state = message.get("status")
            if state in ("COMPLETED", "FAILED", "CANCELLED", "QUERY_RESULT_EXPIRED"):
                break
            if time.monotonic() + 3 > until:
                break
            time.sleep(3)
        out: Dict[str, Any] = {
            "conversation_id": talk,
            "message_id": number,
            "state": state,
        }
        if state == "FAILED":
            said = (message.get("error") or {}).get("error") or "no reason given"
            raise ValueError(f"Genie could not answer: {said}")
        if state != "COMPLETED":
            out["note"] = (
                "Genie still works on it. Read it with get_databricks_genie_answer."
            )
            return ok(out)
        for part in message.get("attachments") or []:
            if (part.get("text") or {}).get("content"):
                out["answer"] = part["text"]["content"]
            query = part.get("query") or {}
            if query.get("query"):
                out["sql"] = query["query"]
                out.setdefault("answer", query.get("description"))
                number_ = part.get("attachment_id") or part.get("id")
                got = self._call(
                    "GET", f"{path}/attachments/{seg(number_)}/query-result"
                )
                body = got.get("statement_response") or {}
                rows = (body.get("result") or {}).get("data_array") or []
                out.update(self._table(body, rows, within(max_rows, MOST_ROWS)))
                out.pop("note", None)
            questions = (part.get("suggested_questions") or {}).get("questions")
            if questions:
                out["ask_next"] = questions
        return ok(compact(out))

    # ── dashboards ───────────────────────────────────────────────────

    def list_dashboards(self, limit: int = 50, page: Optional[str] = None) -> Result:
        rows, more = self._pages(
            "/api/2.0/lakeview/dashboards",
            "dashboards",
            within(limit),
            page,
            "page_size",
        )
        found = [
            {
                **pick(d, "dashboard_id", "display_name", "update_time"),
                "url": f"{self._load().host}/sql/dashboardsv3/{d.get('dashboard_id')}",
            }
            for d in rows
        ]
        return ok(clean({"dashboards": found, "next": more}))

    def get_dashboard(self, dashboard_id: str) -> Result:
        """The dashboard with the SQL behind it."""
        path = f"/api/2.0/lakeview/dashboards/{seg(dashboard_id)}"
        found = self._call("GET", path)
        keep = ("dashboard_id", "display_name", "path", "warehouse_id", "update_time")
        out = {**pick(found, *keep), "datasets": []}
        try:
            design = json.loads(found.get("serialized_dashboard") or "{}")
        except ValueError:
            design = {}
        for one in design.get("datasets") or []:
            sql = one.get("query") or "".join(one.get("queryLines") or [])
            out["datasets"].append(
                compact({"name": one.get("displayName"), "sql": sql})
            )
        out["pages"] = [p.get("displayName") for p in design.get("pages") or []]
        return ok(compact(out))

    def publish_dashboard(
        self,
        dashboard_id: str,
        warehouse: Optional[str] = None,
        own_rights: bool = False,
    ) -> Result:
        """``own_rights``: viewers see the data with the user's permissions."""
        body = {
            "embed_credentials": own_rights,
            "warehouse_id": self._warehouse(warehouse) if warehouse else None,
        }
        path = f"/api/2.0/lakeview/dashboards/{seg(dashboard_id)}/published"
        self._call("POST", path, json=clean(body))
        url = f"{self._load().host}/dashboardsv3/{seg(dashboard_id)}/published"
        return ok({"published": dashboard_id, "url": url})

    # ── models: serving and experiments ──────────────────────────────

    def list_endpoints(self) -> Result:
        body = self._call("GET", "/api/2.0/serving-endpoints")
        rows = [
            compact(
                {
                    "name": e.get("name"),
                    "ready": (e.get("state") or {}).get("ready"),
                    "task": e.get("task"),
                    "by": e.get("creator"),
                }
            )
            for e in body.get("endpoints") or []
        ]
        return ok({"endpoints": rows})

    def get_endpoint(self, name: str) -> Result:
        found = self._call("GET", f"/api/2.0/serving-endpoints/{seg(name)}")
        return ok(compact(found))

    def ask_endpoint(self, name: str, inputs: Dict[str, Any]) -> Result:
        """``{"messages": [...]}`` for chat models, ``{"dataframe_records":
        [...]}`` for own models."""
        if not inputs:
            raise ValueError("inputs is empty.")
        path = f"/serving-endpoints/{seg(name)}/invocations"
        return ok(self._call("POST", path, json=inputs, timeout=FILE_TIMEOUT))

    def find_experiments(
        self, words: Optional[str] = None, limit: int = 25, page: Optional[str] = None
    ) -> Result:
        pattern = str(words or "").replace("'", "")
        body = self._call(
            "POST",
            "/api/2.0/mlflow/experiments/search",
            json=clean(
                {
                    "filter": f"name ILIKE '%{pattern}%'" if words else None,
                    "max_results": within(limit),
                    "page_token": page,
                }
            ),
            safe=True,
        )
        rows = [
            {
                **pick(e, "experiment_id", "name"),
                "updated": when(e.get("last_update_time")),
            }
            for e in body.get("experiments") or []
        ]
        return ok(clean({"experiments": rows, "next": body.get("next_page_token")}))

    def find_experiment_runs(
        self,
        experiment_id: str,
        filter: Optional[str] = None,
        order_by: Optional[str] = None,
        limit: int = 20,
        page: Optional[str] = None,
    ) -> Result:
        body = self._call(
            "POST",
            "/api/2.0/mlflow/runs/search",
            json=clean(
                {
                    "experiment_ids": [str(experiment_id)],
                    "filter": filter,
                    "order_by": [order_by] if order_by else None,
                    "max_results": within(limit),
                    "page_token": page,
                }
            ),
            safe=True,
        )
        rows = []
        for run in body.get("runs") or []:
            info, data = run.get("info") or {}, run.get("data") or {}
            rows.append(
                compact(
                    {
                        "run_id": info.get("run_id"),
                        "name": info.get("run_name"),
                        "status": info.get("status"),
                        "started": when(info.get("start_time")),
                        "metrics": {
                            m["key"]: m.get("value") for m in data.get("metrics") or []
                        },
                        "params": {
                            p["key"]: p.get("value") for p in data.get("params") or []
                        },
                    }
                )
            )
        return ok(clean({"runs": rows, "next": body.get("next_page_token")}))


def who_is(client: DatabricksClient, credential: Dict[str, Any]) -> None:
    """Fill in who signed in, and the id of the warehouse the user typed."""
    me = client._call("GET", "/api/2.0/preview/scim/v2/Me")
    credential.update(
        user_id=text(me.get("id")),
        name=text(me.get("displayName")),
        email=text(me.get("userName")),
    )
    wanted = credential.get("warehouse_id")
    if wanted:
        credential["warehouse_id"] = client._warehouse(wanted)
