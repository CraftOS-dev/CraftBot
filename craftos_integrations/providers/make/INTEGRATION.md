# Make: Integration Reference

REST API v2 at `https://<zone>/api/v2`. Reference: developers.make.com, where
every page holds its part of the OpenAPI file. Every request was checked against
it.

## Essentials

- **Auth.** `Authorization: Token <API token>`. The token comes from Profile,
  API, works in one zone, and needs all scopes for all actions. It does not
  expire.
- **Why no one-click sign-in.** Make registers OAuth apps by hand, and an app
  without a secret gets no refresh token. The sign-in of Make's MCP server is
  documented for that server only.
- **Zone.** The client asks `/users/me` in every zone; the one that knows the
  token is kept. A private Make server is typed in the form.
- **Identity.** The zone plus the user id. Organizations and teams come from
  `/organizations` and `/teams`; those of other zones are left out.
- **Limits.** 60 to 1,000 requests a minute, by plan. The client waits until
  `x-ratelimit-reset`. A 429 with the code `IM310` means that the credits of the
  plan are used up: no wait helps, so it is reported at once.
- **Blueprint and schedule** are sent as JSON text, not as objects.
- **Runs.** The client starts a run without waiting and asks
  `/executions/{id}` until it ends. Make's own waiting stops at 40 seconds and
  then loses the run id.
- **Logs** also hold edits and on/off switches. The client leaves them out.
- **Confirmations.** Make answers 406 `IM004` when a thing is still in use.
  `even_if_used` sends `confirmed=true`.
- **Trash.** Scenarios stay there for 30 days. All other deletes are final.
- **Credits** come as hundredths (`centicredits`).
- **Plans.** Custom variables and scenario inputs are not in every plan. Make
  then answers 403 or 404.
- **No listener.** Make sends events to public webhooks only.

## Live smoke checklist

1. Connect: Settings, Integrations, Make, paste an API token with all scopes.
2. "Which Make teams and scenarios do I have?" → `get_make_account`,
   `list_make_scenarios`
3. "Find a template that saves webhooks to Google Sheets and make a scenario
   from it" → `find_make_templates`, `create_make_scenario_from_template`
4. "Create a scenario Smoke test that calls example.com, turn it on and run
   it" → `check_make_blueprint`, `create_make_scenario`,
   `set_make_scenario_active`, `run_make_scenario`
5. "Did any scenario fail this week, and why?" → `find_make_runs`,
   `get_make_run`
6. "Make a data store Guests with name and email, add two and list them" →
   `create_make_data_store`, `add_make_record`, `list_make_records`
7. "Connect my Slack to Make" → `request_make_connection`,
   `list_make_connections`
8. "How many credits did I use this month?" → `get_make_usage`
9. "Delete Smoke test and Guests" → `delete_make_scenario`,
   `delete_make_data_store`
