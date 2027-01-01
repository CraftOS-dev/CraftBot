# Databricks

Ask data questions with SQL or Genie, look through catalogs and tables, move
files in and out of volumes, run jobs, notebooks and pipelines, and call
models.

## Multi-account
- One connected account = one Databricks user in one workspace. Every action
  accepts an optional `account`. Omit it to use the primary account.
- `get_databricks_account` shows the user, their home folder and the workspace.

## Essentials
- **Where data is.** Catalog, then schema, then table: `main.sales.orders`.
  Look with `list_databricks_catalogs`, `_schemas`, `_tables`, or
  `find_databricks_tables`. Read `get_databricks_table` before you write SQL.
- **Reading and changing are apart.** `query_databricks` only reads.
  `run_databricks_sql` is for statements that change something.
- **Values go into `params`.** Write `WHERE day = :day` and give
  `{"day": "2027-01-15"}`. Never build SQL from text the user pasted.
- **Large results.** Only `max_rows` rows come back. `save_to` puts all of them
  into a CSV file. For one number, let SQL count or sum.
- **SQL runs on a warehouse.** The usual one is taken. A stopped one starts by
  itself, which takes some minutes at times and costs money.
- **Still running?** The answer then has a `statement_id`, `run_id` or
  `message_id`. Read it later with `get_databricks_statement`,
  `get_databricks_run` or `get_databricks_genie_answer`. Do not start it again.
- **Questions in words.** When a Genie space covers the topic, use
  `ask_databricks_genie`. Go on in the same conversation with `conversation_id`.
- **Why did a job fail?** `list_databricks_runs`, then `get_databricks_run`: it
  shows the error of each task. `repair_databricks_run` runs only the failed
  tasks again.
- **Files or notebooks.** Data files are in volumes (`/Volumes/...`). Notebooks
  are in the workspace (`/Workspace/Users/...`).
- **Confirm first** before `run_databricks_sql` on data that others use, before
  any delete, before a pipeline's `full_refresh`, and before starting compute
  that was off.
