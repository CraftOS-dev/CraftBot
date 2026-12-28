# n8n

Run, repair and build n8n workflows, look into executions, and work with data
tables, projects and n8n AI agents.

## Multi-account
- One connected account = one user on one n8n server. Every action accepts an
  optional `account`. Omit it to use the primary account.
- `get_n8n_account` shows the server and what the API key may do.

## Essentials
- **Names work.** Workflows, tags, projects, folders and tables are given by
  name. A wrong name answers with the names there are.
- **Running a workflow.** `run_n8n_workflow` goes through a Webhook or a public
  Chat Trigger node. n8n has no other way in: a workflow with only a schedule or
  a manual start cannot be run from here. Offer to add a Webhook node, or give
  the link. The workflow must be on.
- **Why did it fail?** `list_n8n_executions` with `status: error`, then
  `get_n8n_execution`: it shows the node, the error and the last output. After
  the repair, `retry_n8n_execution` goes on from the failed node.
- **Changing a workflow.** `get_n8n_workflow` with `whole`, change the
  definition, send all of it with `update_n8n_workflow`. A workflow that is on
  runs the new version at once. Keep node names: `connections` uses them.
- **Building a workflow.** Every node needs `name`, `type`, `typeVersion`,
  `position` and `parameters`. Copy nodes from an existing workflow when you can.
  A new workflow is off until `set_n8n_workflow_active`.
- **Credentials.** Nodes name them by id and name from `list_n8n_credentials`.
  For a new one give the user the address in `add_one`. Never ask for keys or
  passwords.
- **Older servers** do not know data tables, folders or AI agents. The answer
  then says that the action is not known.
- **Confirm first** before running a workflow that sends or changes something,
  before turning one on or off, and before any delete. Archive instead of
  deleting when the user is not sure.
