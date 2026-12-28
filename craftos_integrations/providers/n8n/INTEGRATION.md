# n8n: Integration Reference

Public API at `<server>/api/v1`. Spec: `packages/cli/src/public-api/v1` in
`n8n-io/n8n`, also at `<server>/api/v1/docs`. Every request was checked against
it.

## Essentials

- **Auth.** `X-N8N-API-KEY`. The key comes from Settings, n8n API. It is a signed
  token that holds the user id, an end date and its scopes. n8n Cloud gives keys
  on paid plans only. On a self-hosted server the API can be switched off; it
  then answers 404.
- **Address.** The client takes any page of n8n that was copied, and keeps a
  path before it (`https://acme.com/n8n`). `http` is allowed, since many servers
  run at home.
- **Identity.** The server plus the user id in the key. Keys of old servers have
  none; then the key itself counts. Only owners may read names and emails.
- **Starting a workflow.** The API cannot do it. The client builds the address
  of the Webhook or Chat Trigger node as n8n does and calls it, without the API
  key. A server that has another address for webhooks (`WEBHOOK_URL`) is reached
  at the API's address.
- **On and off.** Since version 2 a workflow is published; older servers activate
  it. The client asks for the first and takes the second after a 404.
- **Changing a workflow** means sending `name`, `nodes`, `connections` and
  `settings`. A server refuses unknown fields, so the client sends only the
  settings that can be written.
- **Ids** are numbers, or 16 letters and digits. Anything else is a name.
- **Lists** have at most 250 rows and a cursor. Old servers compare whole names
  only, so the client looks for words by itself.
- **Executions.** `includeData` gives the output of every node. The client shows
  the counts, the error and the last output.
- **Plans and versions.** Projects, variables and folders need a paid plan or a
  registered server; data tables and AI agents need version 2. The server then
  answers 403 with its reason, or 404. Folders of the user's own project go by
  the name `personal`, which needs no list of projects.
- **Deleting.** The server keeps a workflow that is on. The client turns it off
  first.
- **Tested** with a real self-hosted server, version 2.50.20: 39 of the 52
  actions work there. The other 13 need a paid plan (projects, folders,
  variables) or an AI agent with a model.
- **Credentials.** The API never gives their secrets. The client does not make or
  change any.
- **No listener.** A workflow can call CraftBot's webhook by itself.

## Live smoke checklist

1. Connect: Settings, Integrations, n8n, type the server address and an API key.
2. "Which workflows do I have, and which are on?" → `list_n8n_workflows`
3. "Make a workflow Smoke test with a webhook that answers with the text I
   send" → `create_n8n_workflow`, `set_n8n_workflow_active`
4. "Run it with the text hello" → `run_n8n_workflow`
5. "How did it go?" → `list_n8n_executions`, `get_n8n_execution`
6. "Did any workflow fail this week, and why?" → `list_n8n_executions` with
   `status`
7. "Make a data table guests with name and visits, add two and find Ada" →
   `create_n8n_table`, `add_n8n_rows`, `list_n8n_rows`
8. "Tag it test, then go back to the first version" → `set_n8n_workflow_tags`,
   `list_n8n_versions`, `restore_n8n_version`
9. "Delete Smoke test and the table" → `delete_n8n_workflow`,
   `delete_n8n_table`
