# Zapier: Integration Reference

Hosted server at `https://mcp.zapier.com/api/v1/connect` (Streamable HTTP).
Zapier has no public API to run a user's actions or manage their Zaps in any
other way; AI Actions and Natural Language Actions are gone.

## Essentials

- **Sign-in.** Every install registers itself at
  `mcp.zapier.com/api/v1/oauth/register`: PKCE, no secret, scopes `openid`,
  `profile`, `email`. Zapier uses the account's default server and makes one if
  there is none.
- **Connection token.** Goes as `Bearer` to the same address and opens one
  server. A new token ends the old one.
- **Identity.** `sub` from `/api/v1/oauth/userinfo`; a token is named after its
  fingerprint.
- **Two modes.** Agentic servers have fixed tools (`inspect_zapier_actions`,
  `execute_zapier_write_action`...). Managed servers have one tool per picked
  action and none of the fixed ones; the actions say so.
- **Inputs.** Those of the action, connection and skill tools are documented.
  Those of the tools that build Zaps are not, so `fit` in `client.py` matches
  `zap`, `draft`, `run`... with the names in the live tool list.
- **Two run ids.** `get_zapier_run` takes the run id and looks up the output
  with the durable run id by itself. Running a Zap returns a trigger id, which
  is neither.
- **Cost.** Tool calls are free for now, except for actions with a price of
  their own. Runs of a Zap cost one task per action.
- **Building Zaps** may be off on Enterprise plans until an owner turns on Next
  Gen Zaps.
- **No listener.** Zaps send events where they are told to.

## Live smoke checklist

1. Connect: Settings, Integrations, Zapier, Use OAuth Instead.
2. "Which apps can you use through Zapier?" → `get_zapier_account`,
   `list_zapier_actions`
3. "Find my last email about invoices with Zapier" → `run_zapier_search`
4. "Post 'smoke test' to my test channel with Zapier" →
   `get_zapier_action_choices`, `run_zapier_action`
5. "Add Airtable" → `find_zapier_actions`, `enable_zapier_action`,
   `connect_zapier_app`
6. "What Zaps do I have, and did the last runs work?" → `list_zapier_zaps`,
   `list_zapier_runs`, `get_zapier_run`
7. "Build a Zap: every Monday at 9 post 'Good week' to my test channel" →
   `get_zapier_skill`, `create_zapier_zap`, `create_zapier_draft`,
   `save_zapier_draft`, `test_zapier_draft`, `publish_zapier_draft`
8. "Delete that Zap" → `delete_zapier_zap`
