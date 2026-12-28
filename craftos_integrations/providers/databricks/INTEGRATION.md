# Databricks: Integration Reference

REST API at the workspace's own address. Reference:
docs.databricks.com/api/workspace. Every request was checked against the calls
of the official Python SDK (`databricks/databricks-sdk-py`).

## Essentials

- **Auth.** The browser sign-in is `{host}/oidc/v1/authorize` and `/token` with
  the public app `databricks-cli`, PKCE, no secret, scopes `all-apis` and
  `offline_access`. That app answers to `http://localhost:8020` only, so this
  port must be free. A personal access token works too.
- **Why the form has no "Use OAuth" button.** The sign-in page belongs to the
  workspace. The form asks for the address, and Connect opens the page when no
  token is given.
- **Identity.** The host plus the user id from `/api/2.0/preview/scim/v2/Me`.
- **A dead token** answers 401, or 403 with "Invalid access token".
- **SQL.** `/api/2.0/sql/statements`: waits 30 seconds, then the client asks
  again until the limit. A normal result may have 25 MB. With `save_to` the
  client asks for links to the rows. These go to cloud storage, need no sign-in,
  and must be read without the token.
- **Warehouse.** The one named in the action, else the one from the connect
  form, else one that runs, else the first.
- **`query_databricks` only reads.** The client refuses other statements, more
  than one statement, and `WITH ... INSERT`.
- **Lists** may answer with an empty page and a token for the next one. The
  client goes on until it has rows.
- **Runs.** `jobs/runs/get` has no output. The client reads
  `runs/get-output` for each finished task.
- **Code on a cluster** uses the old `/api/1.2` API, the only one there is.
- **`clusters/delete`** only stops a cluster. `permanent-delete` is not used.
- **Tables** that Unity Catalog manages can come back for 7 days with
  `UNDROP TABLE`. Workspace objects and volume files cannot.
- **Limits** answer 429 with `Retry-After`; the client waits up to 30 seconds.
- **No listener.** Databricks sends events to public webhooks only.

## Live smoke checklist

1. Connect: Settings, Integrations, Databricks, paste the workspace address,
   sign in on the page that opens.
2. "Which catalogs and tables do I have?" → `list_databricks_catalogs`,
   `list_databricks_schemas`, `list_databricks_tables`
3. "Show 5 rows of samples.nyctaxi.trips, and the average fare per day" →
   `query_databricks`
4. "Save all trips of that week as CSV" → `query_databricks` with `save_to`
5. "Create a schema smoke_test with a volume, upload this CSV and make a table
   from it" → `create_databricks_schema`, `create_databricks_volume`,
   `upload_file_to_databricks`, `run_databricks_sql`
6. "Write a notebook that prints the date and run it" →
   `write_databricks_notebook`, `run_databricks_notebook`
7. "Did any job fail today?" → `list_databricks_runs`, `get_databricks_run`
8. "Ask Genie which region sold most" → `list_databricks_genie_spaces`,
   `ask_databricks_genie`
9. "Delete the smoke_test schema with all in it" → `delete_databricks_schema`
