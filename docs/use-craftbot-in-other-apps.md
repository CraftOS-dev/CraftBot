# Use CraftBot in other apps

Editors and agent managers can use CraftBot as their agent, in the same way as
they use other coding agents. The app and CraftBot talk over the
[Agent Client Protocol](https://agentclientprotocol.com) (ACP). Apps without
ACP can run CraftBot in a terminal.

- CraftBot works in the project folder that is open in the app.
- Replies, actions, file changes, plans, questions and approvals show in the
  app.
- Each chat is also in CraftBot, with the same memory, skills and
  integrations. The work goes on in CraftBot when the app is closed.
- The app can list and open your chats that have a project folder, also the ones
  you started in CraftBot. It gets the messages of the chats it opens. Your
  other chats stay private.

## The command

```bash
npx -y craftbot acp
```

The app starts this command itself. Do not run it in a terminal. It needs
Node.js 18.17 or later. With `npm install -g craftbot`, the command is
`craftbot acp`. From a source checkout, it is `python craftbot.py acp`.

If CraftBot is not running, a new chat in the app starts it. The first start can
take a few minutes. If CraftBot is not installed or not set up, the app shows
"Set up CraftBot".

## Set up each app

### Zed

1. Open the settings file with the command `zed: open settings file`.
2. Add CraftBot:

   ```json
   {
     "agent_servers": {
       "CraftBot": { "type": "custom", "command": "npx", "args": ["-y", "craftbot", "acp"] }
     }
   }
   ```

3. Open the agent panel, and start a new thread with CraftBot.

### Paseo

1. Open `~/.paseo/config.json`.
2. Add CraftBot:

   ```json
   {
     "agents": {
       "providers": {
         "craftbot": { "extends": "acp", "label": "CraftBot", "command": ["npx", "-y", "craftbot", "acp"] }
       }
     }
   }
   ```

3. Restart Paseo, and select CraftBot for a new agent.

### T3 Code

1. Open **Settings > Providers > Add provider > Run a local command**.
2. Enter the command `npx -y craftbot acp`.
3. Select CraftBot in a new thread.

### AionUi

1. Open **Settings > Agents**, and add a custom agent.
2. Enter the command `npx`, and the arguments `-y craftbot acp`.
3. Test the connection, and save.

### Happy

1. Open a terminal in the project folder.
2. Run `happy acp -- npx -y craftbot acp`.
3. Continue in the Happy app.

### Apps that run agents in a terminal (Herdr, cmux and others)

1. Open a terminal in the project folder.
2. Run `npx craftbot tui --folder .`
3. Write your message.

New chats in this terminal work in that folder.

## Project folder

CraftBot reads and changes the files of the project folder, and runs commands
in it. Its own notes stay in its workspace, so they do not enter the project.

- If the folder has an `AGENTS.md`, CraftBot follows it. Without one, it reads
  `CLAUDE.md`.
- The project folder of a chat does not change. To work in another folder,
  start a new chat.
- If you delete the chat, the project folder is not changed.

You can also start such a chat in CraftBot itself: in the input of a new chat,
click **+**, then **Project folder**, and select a folder.

## Approvals

CraftBot's own security settings decide when it asks. The app shows the request
with three answers: **Allow once**, **Allow for this chat** and **Do not allow**. You can also answer in CraftBot. The first answer
counts.

## Turn it off

Other apps can use CraftBot by default. To stop this, open **Settings > Security**
in CraftBot, and turn off **Let other apps use CraftBot (ACP)**. Connected apps
are disconnected at once. Work that is running continues in CraftBot.

## Tool servers of the app

An app can give CraftBot its own tool servers (MCP). They work only in that
chat, and they stop when the app disconnects. At the security levels Enhanced
and Strict, CraftBot starts only servers that are saved in **Settings > MCP**.

## Differences from other agents

| Item | In CraftBot |
|---|---|
| Model | One model for all chats. Change it in CraftBot, in **Settings > Model**. The app shows the model but cannot change it. |
| Reasoning level | One for each chat. The app can change it. |
| Commands | `/clear`, `/fold`, `/tokens`, `/help` and all skills. |
| Delete a chat | In CraftBot. |
| Unsaved text in an editor | CraftBot reads the saved file. |

## Troubleshooting

| Message | What to do |
|---|---|
| CraftBot is not installed | Use "Set up CraftBot" in the app, or run `npx craftbot`. |
| CraftBot is not set up yet | Use "Set up CraftBot" in the app, or run `npx craftbot acp --setup` in a terminal. |
| CraftBot did not start | Read the log with `npx craftbot logs`. |
| CraftBot does not accept other apps now | Turn on **Let other apps use CraftBot (ACP)** in **Settings > Security**. |
| Restart CraftBot to finish its update | Run `npx craftbot restart`. |
| The project folder does not exist | Put the folder back, or start a new chat in another folder. |
| This chat works in <folder> | Open the chat in that folder, or start a new chat. |
