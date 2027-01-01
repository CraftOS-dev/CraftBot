"""Databricks operations: schemas over DatabricksClient.

No operation declares an ``account`` input: the host injects it.

Left out on purpose:

- Permissions, grants, users, groups, tokens, secrets, network and account
  settings: administration a person does.
- Creating clusters, warehouses, pipelines and serving endpoints: they cost
  money and are set up once, on screen.
- Delta Sharing, clean rooms, the marketplace, metastores, external locations
  and connections: set up once by an administrator.
- Dashboard design: a layout in JSON that people make on screen.
- DBFS: Databricks replaced it with volumes.
"""

from __future__ import annotations

from typing import List

from ...contracts import Operation
from .._rest import param as _p
from .._shared import client_op

_STATEMENT = _p(
    "string", "One SQL statement.", "SELECT * FROM main.sales.orders LIMIT 10", True
)
_WAREHOUSE = _p("string", "SQL warehouse, when not the usual one.", "Starter Warehouse")
_PLACE = {
    "catalog": _p("string", "Catalog for names without one.", "main"),
    "schema": _p("string", "Schema for names without one.", "sales"),
}
_PARAMS = _p("object", "Values of :names in the statement.", {"day": "2027-01-15"})
_ROWS = _p("integer", "Rows to show (max 1000).", 100)
_SAVE = _p("string", "Folder: saves all rows there as CSV.", "C:/Users/me/Downloads")
_WAIT = _p("integer", "Seconds to wait (max 600).", 300)
_CATALOG = _p("string", "Catalog name.", "main", True)
_SCHEMA = _p("string", "Schema name.", "sales", True)
_TABLE = _p("string", "Full name: catalog.schema.table.", "main.sales.orders", True)
_LIMIT = _p("integer", "Results to return.", 50)
_NEXT = _p("string", "next from the previous page.", "")
_VOLUME = "/Volumes/main/sales/raw"
_JOB = _p("string", "Job id, or its exact name.", "Nightly load", True)
_RUN = _p("string", "Run id.", "455644833", True)
_PIPELINE = _p("string", "Pipeline id.", "a12cd3e4-0ab1-1abc-1a2b-1a2bcd3e4fg5", True)
_CLUSTER = _p("string", "Cluster id.", "1234-567890-abcde123", True)
_QUERY = _p("string", "Saved query id.", "fe25e731-92f2-4838-9fb2-1ca364320a3d", True)
_SPACE = _p("string", "Genie space id.", "01efc3b4a5d61e9c8f7a6b5c4d3e2f10", True)
_DASHBOARD = _p("string", "Dashboard id.", "01ef8d56871e1d50ae30ce7375e42478", True)
_ENDPOINT = _p("string", "Endpoint name.", "churn-model", True)
_NOTEBOOK = "/Workspace/Users/ada@acme.com/report"

SQL = "databricks_sql"
DATA = "databricks_data"
FILES = "databricks_files"
JOBS = "databricks_jobs"
PIPELINES = "databricks_pipelines"
COMPUTE = "databricks_compute"
WORKSPACE = "databricks_workspace"
GENIE = "databricks_genie"
DASHBOARDS = "databricks_dashboards"
MODELS = "databricks_models"
MAIN = "databricks"


def _sql() -> List[Operation]:
    return [
        client_op(
            "query_databricks",
            "query",
            description=(
                "Read data with SQL: SELECT, WITH, SHOW, DESCRIBE or EXPLAIN. Returns "
                "rows, or saves all of them as CSV."
            ),
            tags=(SQL, MAIN),
            local_paths=("save_to",),
            input_schema={
                "statement": _STATEMENT,
                "warehouse": _WAREHOUSE,
                **_PLACE,
                "params": _PARAMS,
                "max_rows": _ROWS,
                "save_to": _SAVE,
                "wait_seconds": _WAIT,
            },
        ),
        client_op(
            "run_databricks_sql",
            "run_sql",
            description=(
                "Run SQL that changes something: CREATE, INSERT, UPDATE, MERGE, DELETE, "
                "ALTER, DROP, GRANT."
            ),
            tags=(SQL, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={
                "statement": _p(
                    "string",
                    "One SQL statement.",
                    "UPDATE main.sales.orders SET status = 'paid' WHERE id = 7",
                    True,
                ),
                "warehouse": _WAREHOUSE,
                **_PLACE,
                "params": _PARAMS,
                "wait_seconds": _WAIT,
            },
        ),
        client_op(
            "get_databricks_statement",
            "get_statement",
            description="Get the state and rows of a statement that was still running.",
            tags=(SQL, MAIN),
            local_paths=("save_to",),
            input_schema={
                "statement_id": _p(
                    "string",
                    "Statement id.",
                    "01eef5da-c56e-1f36-bafa-21906587d6ba",
                    True,
                ),
                "max_rows": _ROWS,
                "save_to": _SAVE,
                "wait_seconds": _WAIT,
            },
        ),
        client_op(
            "cancel_databricks_statement",
            "cancel_statement",
            description="Stop a running statement.",
            tags=(SQL,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "statement_id": _p(
                    "string",
                    "Statement id.",
                    "01eef5da-c56e-1f36-bafa-21906587d6ba",
                    True,
                )
            },
        ),
        client_op(
            "list_databricks_query_history",
            "list_history",
            description="List past queries with who ran them, time, rows and errors.",
            tags=(SQL,),
            input_schema={
                "failed_only": _p("boolean", "Default false.", False),
                "warehouse": _p(
                    "string", "Only this SQL warehouse.", "Starter Warehouse"
                ),
                "limit": _LIMIT,
                "page": _NEXT,
            },
        ),
        client_op(
            "list_databricks_warehouses",
            "list_warehouses",
            description="List the SQL warehouses and whether they run.",
            tags=(SQL, MAIN),
            input_schema={},
        ),
        client_op(
            "set_databricks_warehouse_running",
            "set_warehouse_running",
            description="Start or stop a SQL warehouse. A query starts it by itself.",
            tags=(SQL,),
            parallelizable=False,
            input_schema={
                "warehouse": _p("string", "Name or id.", "Starter Warehouse", True),
                "running": _p("boolean", "false stops it.", True),
            },
        ),
        client_op(
            "list_databricks_saved_queries",
            "list_saved_queries",
            description="List the saved queries of the SQL editor.",
            tags=(SQL, MAIN),
            input_schema={"limit": _LIMIT, "page": _NEXT},
        ),
        client_op(
            "get_databricks_saved_query",
            "get_saved_query",
            description="Get a saved query with its SQL and parameters.",
            tags=(SQL,),
            input_schema={"query_id": _QUERY},
        ),
        client_op(
            "run_databricks_saved_query",
            "run_saved_query",
            description="Run a saved query that only reads, and return its rows.",
            tags=(SQL,),
            local_paths=("save_to",),
            input_schema={
                "query_id": _QUERY,
                "params": _PARAMS,
                "max_rows": _ROWS,
                "save_to": _SAVE,
            },
        ),
        client_op(
            "save_databricks_query",
            "save_query",
            description="Save a query in the SQL editor.",
            tags=(SQL,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Orders per day", True),
                "statement": _STATEMENT,
                "description": _p("string", "What it shows.", "Paid orders by day"),
                "warehouse": _WAREHOUSE,
                **_PLACE,
            },
        ),
        client_op(
            "delete_databricks_saved_query",
            "delete_saved_query",
            description="Move a saved query to the trash.",
            tags=(SQL,),
            parallelizable=False,
            destructive=True,
            input_schema={"query_id": _QUERY},
        ),
    ]


def _data() -> List[Operation]:
    return [
        client_op(
            "list_databricks_catalogs",
            "list_catalogs",
            description="List the catalogs the user can see.",
            tags=(DATA, MAIN),
            input_schema={"limit": _LIMIT, "page": _NEXT},
        ),
        client_op(
            "list_databricks_schemas",
            "list_schemas",
            description="List the schemas of a catalog.",
            tags=(DATA, MAIN),
            input_schema={"catalog": _CATALOG, "limit": _LIMIT, "page": _NEXT},
        ),
        client_op(
            "list_databricks_tables",
            "list_tables",
            description="List the tables and views of a schema with their comments.",
            tags=(DATA, MAIN),
            input_schema={
                "catalog": _CATALOG,
                "schema": _SCHEMA,
                "limit": _p("integer", "Results to return (max 50).", 50),
                "page": _NEXT,
            },
        ),
        client_op(
            "find_databricks_tables",
            "find_tables",
            description="Find tables in a catalog by a part of their name.",
            tags=(DATA, MAIN),
            input_schema={
                "catalog": _CATALOG,
                "words": _p("string", "Part of the table name.", "order", True),
                "schema": _p("string", "Only this schema.", "sales"),
                "limit": _LIMIT,
                "page": _NEXT,
            },
        ),
        client_op(
            "get_databricks_table",
            "get_table",
            description="Get a table's columns, types, comments and owner.",
            tags=(DATA, MAIN),
            input_schema={"table": _TABLE},
        ),
        client_op(
            "create_databricks_schema",
            "create_schema",
            description="Create a schema in a catalog.",
            tags=(DATA,),
            parallelizable=False,
            input_schema={
                "catalog": _CATALOG,
                "name": _p("string", "Name.", "marketing", True),
                "comment": _p("string", "What it holds.", "Campaign data"),
            },
        ),
        client_op(
            "delete_databricks_schema",
            "delete_schema",
            description="Delete a schema. It must be empty unless with_tables is true.",
            tags=(DATA,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "schema": _p("string", "Full name.", "main.marketing", True),
                "with_tables": _p("boolean", "Delete all it holds too.", False),
            },
        ),
        client_op(
            "delete_databricks_table",
            "delete_table",
            description="Delete a table or view.",
            tags=(DATA,),
            parallelizable=False,
            destructive=True,
            input_schema={"table": _TABLE},
        ),
        client_op(
            "list_databricks_volumes",
            "list_volumes",
            description="List the volumes (file storage) of a schema.",
            tags=(DATA, FILES),
            input_schema={
                "catalog": _CATALOG,
                "schema": _SCHEMA,
                "limit": _LIMIT,
                "page": _NEXT,
            },
        ),
        client_op(
            "create_databricks_volume",
            "create_volume",
            description="Create a volume for files in a schema.",
            tags=(DATA, FILES),
            parallelizable=False,
            input_schema={
                "catalog": _CATALOG,
                "schema": _SCHEMA,
                "name": _p("string", "Name.", "raw", True),
                "comment": _p("string", "What it holds.", "Files from the shop"),
            },
        ),
    ]


def _files() -> List[Operation]:
    return [
        client_op(
            "list_databricks_files",
            "list_files",
            description="List the files of a volume folder.",
            tags=(FILES, MAIN),
            input_schema={
                "path": _p("string", "Volume folder.", _VOLUME, True),
                "limit": _LIMIT,
                "page": _NEXT,
            },
        ),
        client_op(
            "upload_file_to_databricks",
            "upload_file",
            description="Upload a local file to a volume.",
            tags=(FILES, MAIN),
            parallelizable=False,
            local_paths=("file",),
            input_schema={
                "file": _p("string", "Path.", "C:/Users/me/orders.csv", True),
                "path": _p(
                    "string",
                    "Where to put it. A / at the end keeps the file's name.",
                    f"{_VOLUME}/",
                    True,
                ),
                "overwrite": _p("boolean", "Replace a file there.", False),
            },
        ),
        client_op(
            "download_databricks_file",
            "download_file",
            description="Save a file of a volume to a local folder.",
            tags=(FILES, MAIN),
            local_paths=("folder",),
            input_schema={
                "path": _p("string", "File.", f"{_VOLUME}/orders.csv", True),
                "folder": _p("string", "Folder.", "C:/Users/me/Downloads", True),
                "name": _p("string", "Name to save under.", "orders.csv"),
            },
        ),
        client_op(
            "delete_databricks_file",
            "delete_file",
            description="Delete a file, or an empty folder, of a volume for good.",
            tags=(FILES,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "path": _p("string", "File or folder.", f"{_VOLUME}/old.csv", True),
                "folder": _p("boolean", "true when it is a folder.", False),
            },
        ),
        client_op(
            "create_databricks_folder",
            "create_folder",
            description="Create a folder in a volume.",
            tags=(FILES,),
            parallelizable=False,
            input_schema={"path": _p("string", "Folder.", f"{_VOLUME}/2027", True)},
        ),
    ]


def _jobs() -> List[Operation]:
    task = {
        "tasks": [
            {"task_key": "load", "notebook_task": {"notebook_path": _NOTEBOOK}},
        ],
        "schedule": {
            "quartz_cron_expression": "0 0 7 * * ?",
            "timezone_id": "Asia/Tokyo",
        },
    }
    return [
        client_op(
            "list_databricks_jobs",
            "list_jobs",
            description="List jobs with their schedule, or find one by its exact name.",
            tags=(JOBS, MAIN),
            input_schema={
                "name": _p("string", "Exact name.", "Nightly load"),
                "limit": _LIMIT,
                "page": _NEXT,
            },
        ),
        client_op(
            "get_databricks_job",
            "get_job",
            description="Get a job with its tasks, schedule and parameters.",
            tags=(JOBS, MAIN),
            input_schema={"job": _JOB},
        ),
        client_op(
            "create_databricks_job",
            "create_job",
            description="Create a job from Databricks Jobs settings.",
            tags=(JOBS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Morning report", True),
                "settings": _p(
                    "object",
                    "Jobs API settings: tasks, schedule, parameters, "
                    "email_notifications. A task without a cluster is serverless.",
                    task,
                    True,
                ),
            },
        ),
        client_op(
            "update_databricks_job",
            "update_job",
            description="Change settings of a job, such as its schedule. The rest stays.",
            tags=(JOBS,),
            parallelizable=False,
            input_schema={
                "job": _JOB,
                "settings": _p(
                    "object",
                    "Jobs API settings to change.",
                    {"schedule": {**task["schedule"], "pause_status": "PAUSED"}},
                    True,
                ),
                "remove": _p("array", "Settings to take out.", ["schedule"]),
            },
        ),
        client_op(
            "delete_databricks_job",
            "delete_job",
            description="Delete a job.",
            tags=(JOBS,),
            parallelizable=False,
            destructive=True,
            input_schema={"job": _JOB},
        ),
        client_op(
            "run_databricks_job",
            "run_job",
            description="Start a job now.",
            tags=(JOBS, MAIN),
            parallelizable=False,
            input_schema={
                "job": _JOB,
                "params": _p("object", "Job parameters.", {"day": "2027-01-15"}),
                "wait_seconds": _p("integer", "Wait for the end (max 600).", 300),
            },
        ),
        client_op(
            "run_databricks_notebook",
            "run_notebook",
            description="Run a notebook once and return what it gives back.",
            tags=(JOBS, WORKSPACE),
            parallelizable=False,
            input_schema={
                "path": _p("string", "Notebook.", _NOTEBOOK, True),
                "params": _p("object", "Widget values.", {"day": "2027-01-15"}),
                "cluster_id": _p(
                    "string",
                    "Cluster; serverless when left out.",
                    "1234-567890-abcde123",
                ),
                "wait_seconds": _WAIT,
            },
        ),
        client_op(
            "list_databricks_runs",
            "list_runs",
            description="List runs with result and duration, newest first.",
            tags=(JOBS, MAIN),
            input_schema={
                "job": _p("string", "Only this job: id or exact name.", "Nightly load"),
                "active_only": _p("boolean", "Only running ones.", False),
                "limit": _p("integer", "Results to return (max 25).", 20),
                "page": _NEXT,
            },
        ),
        client_op(
            "get_databricks_run",
            "get_run",
            description="Get a run: state, output of each task, and errors.",
            tags=(JOBS, MAIN),
            input_schema={
                "run_id": _RUN,
                "wait_seconds": _p("integer", "Wait for the end (max 600).", 300),
            },
        ),
        client_op(
            "cancel_databricks_run",
            "cancel_run",
            description="Stop a run.",
            tags=(JOBS, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={"run_id": _RUN},
        ),
        client_op(
            "repair_databricks_run",
            "repair_run",
            description="Run the failed tasks of a run again, or only the named ones.",
            tags=(JOBS,),
            parallelizable=False,
            input_schema={
                "run_id": _RUN,
                "tasks": _p("array", "Task keys.", ["load"]),
            },
        ),
    ]


def _pipelines() -> List[Operation]:
    return [
        client_op(
            "list_databricks_pipelines",
            "list_pipelines",
            description="List data pipelines with their state and last update.",
            tags=(PIPELINES,),
            input_schema={
                "name": _p("string", "Part of the name.", "sales"),
                "limit": _LIMIT,
                "page": _NEXT,
            },
        ),
        client_op(
            "get_databricks_pipeline",
            "get_pipeline",
            description="Get a pipeline with its last updates and errors.",
            tags=(PIPELINES,),
            input_schema={"pipeline_id": _PIPELINE},
        ),
        client_op(
            "run_databricks_pipeline",
            "run_pipeline",
            description="Start an update of a pipeline, for all or some tables.",
            tags=(PIPELINES,),
            parallelizable=False,
            input_schema={
                "pipeline_id": _PIPELINE,
                "full_refresh": _p(
                    "boolean", "Empty the tables and load them again.", False
                ),
                "tables": _p("array", "Only these tables.", ["orders"]),
            },
        ),
        client_op(
            "stop_databricks_pipeline",
            "stop_pipeline",
            description="Stop the running update of a pipeline.",
            tags=(PIPELINES,),
            parallelizable=False,
            input_schema={"pipeline_id": _PIPELINE},
        ),
    ]


def _compute() -> List[Operation]:
    return [
        client_op(
            "list_databricks_clusters",
            "list_clusters",
            description="List clusters and whether they run.",
            tags=(COMPUTE,),
            input_schema={"limit": _LIMIT, "page": _NEXT},
        ),
        client_op(
            "get_databricks_cluster",
            "get_cluster",
            description="Get a cluster with its size, version and state.",
            tags=(COMPUTE,),
            input_schema={"cluster_id": _CLUSTER},
        ),
        client_op(
            "set_databricks_cluster_running",
            "set_cluster_running",
            description="Start or stop a cluster.",
            tags=(COMPUTE,),
            parallelizable=False,
            input_schema={
                "cluster_id": _CLUSTER,
                "running": _p("boolean", "false stops it.", True),
            },
        ),
        client_op(
            "restart_databricks_cluster",
            "restart_cluster",
            description="Restart a running cluster. Work on it stops.",
            tags=(COMPUTE,),
            parallelizable=False,
            destructive=True,
            input_schema={"cluster_id": _CLUSTER},
        ),
        client_op(
            "run_databricks_code",
            "run_code",
            description="Run Python, SQL, Scala or R code on a running cluster.",
            tags=(COMPUTE,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "cluster_id": _CLUSTER,
                "code": _p("string", "Code.", "print(spark.version)", True),
                "language": _p(
                    "string", "python (default), sql, scala or r.", "python"
                ),
                "wait_seconds": _WAIT,
            },
        ),
    ]


def _workspace() -> List[Operation]:
    return [
        client_op(
            "get_databricks_account",
            "get_account",
            description="Show the signed-in user, their groups and the workspace.",
            tags=(WORKSPACE, MAIN),
            input_schema={},
        ),
        client_op(
            "list_databricks_workspace",
            "list_workspace",
            description="List notebooks, files and folders of a workspace folder.",
            tags=(WORKSPACE, MAIN),
            input_schema={
                "path": _p("string", "Folder.", "/Workspace/Users/ada@acme.com")
            },
        ),
        client_op(
            "read_databricks_notebook",
            "read_notebook",
            description="Read a notebook or file as text, or save it locally.",
            tags=(WORKSPACE, MAIN),
            local_paths=("save_to",),
            input_schema={
                "path": _p("string", "Notebook or file.", _NOTEBOOK, True),
                "save_to": _p("string", "Folder.", "C:/Users/me/Downloads"),
            },
        ),
        client_op(
            "write_databricks_notebook",
            "write_notebook",
            description=(
                "Create or replace a notebook from source text, or import a local file."
            ),
            tags=(WORKSPACE,),
            parallelizable=False,
            local_paths=("file",),
            input_schema={
                "path": _p("string", "Where it goes.", _NOTEBOOK, True),
                "content": _p(
                    "string",
                    "Source. In Python, # COMMAND ---------- starts a new cell.",
                    "# Databricks notebook source\nprint('hello')",
                ),
                "file": _p("string", "Or a local file.", "C:/Users/me/report.ipynb"),
                "language": _p(
                    "string", "PYTHON (default), SQL, SCALA or R.", "PYTHON"
                ),
                "overwrite": _p("boolean", "Replace what is there.", False),
            },
        ),
        client_op(
            "create_databricks_workspace_folder",
            "create_workspace_folder",
            description="Create a workspace folder.",
            tags=(WORKSPACE,),
            parallelizable=False,
            input_schema={
                "path": _p("string", "Folder.", "/Workspace/Shared/Reports", True)
            },
        ),
        client_op(
            "delete_databricks_workspace_object",
            "delete_workspace_object",
            description="Delete a notebook, file or folder of the workspace for good.",
            tags=(WORKSPACE,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "path": _p("string", "Path.", _NOTEBOOK, True),
                "with_content": _p("boolean", "A folder that is not empty.", False),
            },
        ),
        client_op(
            "list_databricks_repos",
            "list_repos",
            description="List Git folders with their branch.",
            tags=(WORKSPACE,),
            input_schema={
                "path": _p(
                    "string", "Only below this.", "/Workspace/Users/ada@acme.com"
                ),
                "page": _NEXT,
            },
        ),
        client_op(
            "pull_databricks_repo",
            "pull_repo",
            description="Switch a Git folder to a branch and get its newest state.",
            tags=(WORKSPACE,),
            parallelizable=False,
            input_schema={
                "repo_id": _p("string", "Id.", "2795204312945", True),
                "branch": _p("string", "Branch.", "main", True),
            },
        ),
    ]


def _genie() -> List[Operation]:
    return [
        client_op(
            "list_databricks_genie_spaces",
            "list_genie_spaces",
            description="List Genie spaces: topics that answer data questions in words.",
            tags=(GENIE, MAIN),
            input_schema={"limit": _LIMIT, "page": _NEXT},
        ),
        client_op(
            "ask_databricks_genie",
            "ask_genie",
            description=(
                "Ask a Genie space a question in plain words. Returns the answer, its "
                "SQL and rows."
            ),
            tags=(GENIE, MAIN),
            parallelizable=False,
            input_schema={
                "space_id": _SPACE,
                "question": _p(
                    "string", "Question.", "Sales per region last month?", True
                ),
                "conversation_id": _p(
                    "string",
                    "Goes on with this conversation.",
                    "6a64adad2e664ee58de08488",
                ),
                "max_rows": _ROWS,
                "wait_seconds": _WAIT,
            },
        ),
        client_op(
            "get_databricks_genie_answer",
            "get_genie_answer",
            description="Get a Genie answer that was not ready yet.",
            tags=(GENIE,),
            input_schema={
                "space_id": _SPACE,
                "conversation_id": _p(
                    "string", "Id.", "6a64adad2e664ee58de08488", True
                ),
                "message_id": _p(
                    "string", "Id.", "e1ef34712a29169db030324fd0e1df5f", True
                ),
                "max_rows": _ROWS,
                "wait_seconds": _WAIT,
            },
        ),
    ]


def _dashboards() -> List[Operation]:
    return [
        client_op(
            "list_databricks_dashboards",
            "list_dashboards",
            description="List dashboards with their links.",
            tags=(DASHBOARDS, MAIN),
            input_schema={"limit": _LIMIT, "page": _NEXT},
        ),
        client_op(
            "get_databricks_dashboard",
            "get_dashboard",
            description="Get a dashboard's pages and the SQL behind it.",
            tags=(DASHBOARDS,),
            input_schema={"dashboard_id": _DASHBOARD},
        ),
        client_op(
            "publish_databricks_dashboard",
            "publish_dashboard",
            description="Publish the newest state of a dashboard to its viewers.",
            tags=(DASHBOARDS,),
            parallelizable=False,
            input_schema={
                "dashboard_id": _DASHBOARD,
                "warehouse": _WAREHOUSE,
                "own_rights": _p(
                    "boolean",
                    "true: viewers see the data with the user's rights. false "
                    "(default): with their own.",
                    False,
                ),
            },
        ),
    ]


def _models() -> List[Operation]:
    return [
        client_op(
            "list_databricks_endpoints",
            "list_endpoints",
            description="List model serving endpoints.",
            tags=(MODELS,),
            input_schema={},
        ),
        client_op(
            "get_databricks_endpoint",
            "get_endpoint",
            description="Get a model serving endpoint with its models and state.",
            tags=(MODELS,),
            input_schema={"name": _ENDPOINT},
        ),
        client_op(
            "ask_databricks_endpoint",
            "ask_endpoint",
            description="Send inputs to a model serving endpoint and get its answer.",
            tags=(MODELS,),
            input_schema={
                "name": _ENDPOINT,
                "inputs": _p(
                    "object",
                    "messages for chat models, dataframe_records for own models.",
                    {"dataframe_records": [{"age": 41, "plan": "pro"}]},
                    True,
                ),
            },
        ),
        client_op(
            "find_databricks_experiments",
            "find_experiments",
            description="List MLflow experiments, or find them by words in the name.",
            tags=(MODELS,),
            input_schema={
                "words": _p("string", "Part of the name.", "churn"),
                "limit": _LIMIT,
                "page": _NEXT,
            },
        ),
        client_op(
            "find_databricks_experiment_runs",
            "find_experiment_runs",
            description="List runs of an MLflow experiment with metrics and parameters.",
            tags=(MODELS,),
            input_schema={
                "experiment_id": _p("string", "Id.", "2795204312945", True),
                "filter": _p("string", "MLflow filter.", "metrics.accuracy > 0.9"),
                "order_by": _p("string", "Order.", "metrics.accuracy DESC"),
                "limit": _LIMIT,
                "page": _NEXT,
            },
        ),
    ]


def build_operations() -> List[Operation]:
    return [
        *_sql(),
        *_data(),
        *_files(),
        *_jobs(),
        *_pipelines(),
        *_compute(),
        *_workspace(),
        *_genie(),
        *_dashboards(),
        *_models(),
    ]
