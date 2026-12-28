# Zapier

Do things in 10,000+ apps through the user's Zapier account, and build and
watch Zaps that run on their own.

## Multi-account
- One connected account = one Zapier user, or one Zapier server when it was
  connected with a token. Every action accepts an optional `account`.
- Zapier's sign-in page uses the browser's session. To add another account,
  the user logs out of zapier.com first.

## Essentials
- **Own integration first.** When CraftBot has its own integration for an app
  and it is connected, use that. Zapier is for the other apps.
- **Run something now**, in this order: `list_zapier_actions` (names),
  `get_zapier_action` (inputs), then `run_zapier_search` to read or
  `run_zapier_action` to change. Copy `app` and `action` exactly.
- **Give exact `params`** when you know them. `instructions` in words only
  fills what is missing, and Zapier may guess wrong.
- **Channels, sheets, boards** come from `get_zapier_action_choices`. Do not
  invent ids.
- **The app is not in the list?** `find_zapier_actions`,
  `enable_zapier_action`, and when the user has never connected it,
  `connect_zapier_app` gives the page to do so.
- **Several accounts of one app:** `list_zapier_connections`, then
  `connection_id`.
- **"Every time X, do Y"** is a Zap. Read the skill `zapier:build-workflows`
  with `get_zapier_skill` and follow it: plan, create, draft, test, publish.
  Show the plan and the tasks per run before you publish.
- **A Zap fails?** `list_zapier_runs`, then `get_zapier_run`.
- **Managed servers** have only the actions picked at mcp.zapier.com. Use
  `list_zapier_tools` and `call_zapier_tool` there.
- **Confirm first** before anything that sends, changes or deletes in another
  app, before a test run of a draft, and before publishing.
