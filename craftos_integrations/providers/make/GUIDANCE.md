# Make

Run and manage Make scenarios, find out why one failed, and work with data
stores, webhooks, connections, templates and Make AI agents.

## Multi-account
- One connected account = one Make user in one zone. Every action accepts an
  optional `account`. Omit it to use the primary account.
- Things belong to a team. The usual team is taken; pass `team` (its name) for
  another one. `get_make_account` lists the teams.

## Essentials
- **Names work.** Scenarios, folders, labels, data stores and webhooks are given
  by name. A wrong name answers with the names there are.
- **Running a scenario.** Look with `get_make_scenario` which `inputs` it asks
  for, then use `run_make_scenario`. It waits and returns the outputs. The
  scenario must be on. Each run costs credits.
- **Why did it fail?** `find_make_runs` with `status: error` over all scenarios,
  or `list_make_runs` for one. `get_make_run` shows the error and the module.
- **Incomplete runs** stopped at an error and still hold their data. Repair the
  cause first, then use `retry_make_incomplete_runs`.
- **Changing a scenario.** Read `get_make_blueprint`, change it, test it with
  `check_make_blueprint`, then send all of it with `update_make_scenario`.
- **New scenarios.** Look for a template first: `find_make_templates`. For your
  own, take the module names from the blueprint of a scenario that uses the same
  app. A new scenario is off until `set_make_scenario_active`.
- **Connecting an app.** `request_make_connection` gives a link. The user opens
  it and signs in there. Then put the id from `list_make_connections` into the
  modules of the blueprint. Never ask for passwords or keys.
- **Schedules** are objects: `{"type": "indefinitely", "interval": 900}` is every
  15 minutes; `{"type": "daily", "time": "08:00"}`; `{"type": "on-demand"}`.
- **Confirm first** before turning a scenario on or off, before running one that
  sends or changes something, and before any delete. `even_if_used` only after
  the user has agreed.
