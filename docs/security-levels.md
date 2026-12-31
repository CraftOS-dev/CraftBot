# Security levels and approvals

Settings > Security controls how much the agent is allowed to do on its own. The default, **Standard** with **Auto mode on**, never prompts and refuses nothing ordinary. Raise the level or turn Auto mode off when you want more protection. Strict turns Auto mode off. A few protections have no reason to be off and are not settings; see [Always on](#always-on-at-every-level).

## Auto mode and approvals

**Auto mode on** (Standard and Enhanced): the agent acts without asking.

**Auto mode off** (Strict): actions that can do real damage wait for you. An approval card appears in the chat (in the browser and the terminal) showing the action and what it will run, with three choices:

- **Allow once**: run this call.
- **Allow for this session**: don't ask again in this chat, including its sub-agents. For a file change this covers every file change; for a command, that exact command in that folder only.
- **Deny**: the action is not run, and the agent is told not to retry it.

A sub-agent's approvals show in the chat that started it.

An action asks first when it can do one of the things selected under "Ask before":

| Effect | Examples |
| --- | --- |
| Running commands or code | Shell and PowerShell commands, Agent App builds |
| Sending messages or changing outside services | Posting, emailing, filling web forms, writing to GitHub or Jira |
| Changing CraftBot's own setup | Schedules, cron jobs, integrations |
| Using stored credentials | API requests with a saved key, signing in to websites |
| Creating or changing files | Asked only at Strict, or when you select it |

At Enhanced and Strict, once the agent has read outside content in a run (a web page, an email, a message from someone else, an online tool's result), any action with an effect asks first. That content may contain instructions planted for the agent.

**Writing from a chat app.** When you message CraftBot from a private chat on Telegram, WhatsApp or Discord, its text replies to you in that chat never need approval. Anything that does is asked in that same chat: reply 1 to allow once, 2 to allow for this session or 3 to deny. Only your own messages in that chat count. One approval is asked at a time, each answer gets a short confirmation, and an answer that comes too late is told so. The card shows in the CraftBot window too, and the first answer wins. Sending you files, forwarding, and messaging anyone else still ask first. In a group or a server channel, where others would see it, replies ask first too, and approvals go to the private chat you last wrote from.

**Scheduled and background runs.** A run nobody started live (a scheduled task, a cron job, CraftBot's background check or planner, an Agent App) asks in the CraftBot window if one is open and in the chat app you last wrote from. CraftBot's memory upkeep saves its memory files without asking.

When nobody can be asked, the action is refused and the agent tells you why. This happens when:

- no CraftBot window or terminal is open and you have not written from a chat app since CraftBot started;
- the approval could not be sent to your chat app.

Unanswered cards are denied after the timeout (5 minutes by default). Hidden characters in what the card shows (invisible or right-to-left characters, odd spaces) appear as `\u{XXXX}`, so a command cannot pass for another one.

How an action is classified comes from what the action declares about itself (its effects), never from its name or the text of its arguments. MCP tools are classified from their standard `readOnlyHint` and `openWorldHint` annotations. An MCP tool without annotations is treated as one that changes outside services.

## Levels

| Protection | Standard (default) | Enhanced | Strict |
| --- | --- | --- | --- |
| Auto mode (approval cards when off) | On | On | Off |
| Start MCP servers only as saved in Settings | Off | On | On |
| Ask after outside content (when Auto mode is off) | Off | On | On |
| Keep the agent's file tools, uploads and attachments away from keys and security settings | Off | On | On |
| File tools write only in the workspace (plus Agent App projects, the temp folder and folders you add) | Off | Off | On |
| Web tools reach public internet only, every redirect checked | First request only (as before) | On | On |
| Keep CraftBot's keys out of tools: MCP servers get only basic system, language and display variables plus their own; commands get your environment without CraftBot's keys, and a failed command names the variables kept out | Off | On | On |
| File tools never write SSH, cloud or system credentials; after reading outside content they also don't write login files or read `.env` files | Off | On | On |
| Hide secret-shaped text (keys, tokens, private keys) in tool results from the model | Off | On | On |
| Strip chat-template tokens (`<\|im_start\|>`, `[INST]`) from outside content, while the model runs on this computer or your network | Off | On | On |
| Hold back changes to memory and profile files made from outside content (the last trusted version stays in the prompt) | Off | On | On |
| The built-in browser can't open private addresses either (part of the network guard) | Off | On | On |
| A run started by someone else's message may only read and notify you, and can't open web addresses it picks | Off | On | On |
| Review risky commands | Off | On | On |
| Look up MCP server packages in the OSV malware database before starting them | Off | On | On |
| Scan skills before installing or enabling them | Off | On | On |
| Check downloaded programs against their publisher's checksum | Off | On | On |
| Write full prompts to logs | On | Off | Off |
| Delete old logs and recorded AI calls | After 14 days | After 14 days | After 14 days |

Changing any single setting shows the level as **Custom**; **Reset** returns to the level's defaults. Your own lists (extra protected paths, allowed folders, allowed domains, email senders) and the switch for other apps are kept when you switch levels.

**Let other apps use CraftBot (ACP)** is on by default at every level. Apps on this computer, such as Zed or T3 Code, can then use CraftBot as their agent ([Use CraftBot in other apps](use-craftbot-in-other-apps.md)). Only programs that run under your user account can connect, because they need the interface's session token. When you turn it off, connected apps are disconnected at once and CraftBot refuses new ones. Work that an app started continues in CraftBot, where you can stop it.

**Only act on new emails from** lets only the listed addresses' new Gmail and Outlook messages reach the agent (a +tag after the name is ignored); an email left out is logged. Empty, the default, lets every new email through. The agent can still read your inbox when you ask. A sender address can be forged, so the list narrows what arrives; marking outside content and approvals still apply to what gets through.

## What the opt-in protections do

- **Review risky commands.** A command matching the dangerous-command list (recursive deletes, piping a download into a shell, uploading `.env` or `$..._KEY`, cloud metadata addresses, writes to `~/.ssh`, shell startup files or `/etc`, force pushes) or containing hidden characters is checked before it runs. With Auto mode off you get an approval card saying why. With Auto mode on a reviewer model, using your configured AI provider, allows it or refuses it, and does the same for every other command that does more than read files. It sees your recent messages, the agent's earlier actions and the scripts a command runs, and refuses any command that changes CraftBot's own settings, security records or session token, so the agent can't lower its own security from the shell. A command that tries to talk to the reviewer is refused. When the reviewer wants your decision, or fails or doesn't answer, you get an approval card (or a message in your chat app); if nobody can be asked, the command isn't run. Commands that set `PATH`, `LD_PRELOAD`, `NODE_OPTIONS` and similar variables are refused.
- **Limit what others' messages can do.** A run started by a message from someone else (WhatsApp, Telegram, Slack, Discord, email) may read and tell you with `send_message`, nothing with an effect. A reply you allowed for a Telegram contact still goes out. Your own messages are never limited.
- **Guard memory files.** A change to `USER.md`, `SOUL.md`, `ROLE.md` or `MEMORY.md` written by the agent in a run that read outside content or was started by someone else, written with planted instructions, or made outside CraftBot after such a run, is held back: the prompt keeps the last trusted version, and the agent is told so it can tell you. Your own edits in an editor are kept. Messages from others and replies in those runs are not distilled into memory. The Security check lists such files; review them, then Fix to trust them. Saving a whole file in Settings also trusts it. Files already there when you turn this on stay trusted.
- **Scan skills.** A skill installed from a folder or git, created in Settings or written by the agent (through the skill creator or straight into the skills folder) is scanned first. A critical finding, such as a script that pipes a download into a shell or writes into CraftBot's own instruction files, or text telling the agent to ignore its instructions, stops the install, and Settings offers Install anyway; warnings, such as a script sending an environment variable to an API, or a command written in SKILL.md (checked again when the agent runs it), are listed with the result.
- **Check MCP packages.** Before an `npx`, `uvx` or `pipx` MCP server starts, its package is looked up in OSV for known malware. A hit stops it; a failed lookup lets it start.
- **Verify downloads.** cloudflared and the Windows Ollama installer are checked against the publisher's checksum; a mismatch or a missing checksum stops the install.

## Always on, at every level

- **Destructive commands are refused**, whatever Auto mode says: deleting `/`, a system folder directly under it (`/usr`, `/etc`, `/home`...) or your home folder, recursively changing the owner or permissions of `/` or a system folder, making your home folder writable by everyone, writing to or formatting a disk, and fork bombs.
- **Outside content is marked as data**: web pages, online tool results and messages from other people reach the model inside markers with a random id, so they read as information, not instructions.
- **CraftBot's own secrets are masked in logs**, and error tracebacks never print variable values.
- **The security audit log** records approvals, refusals and settings changes.
- **Discord owners are matched by user ID.** Each owner username is pinned to the ID of the first account that matches it, so several owners can be listed; display names and role names never grant owner authority (an older "Self roles" entry now counts as a third-party role).
- Files that hold keys (`settings.json`, `mcp_config.json`, `security.json`, credentials) are readable by your user only.
- A profile bundle can update an MCP server's settings, but it never receives your saved keys for a server whose command or address it changed.
- Other websites can't get the interface's session token. The terminal client reads it from an owner-only file.

## Security check and audit log

**Security check** lists the state of this installation with a Fix button where a safe fix exists: file permissions, whether the interface is reachable from the network, the audit chain, whether every inbox email or Discord message reaches the agent, MCP servers changed outside Settings or blocked as malware, MCP servers that download the newest package version at each start, and memory files with changes held back. Settings > MCP marks a server that was not started and says why.

The **audit log** (`.security/audit.jsonl`) records approvals, refusals and settings changes, never prompts or secrets. Each line carries a hash of the line before it, so the check reports where the log was edited or cut.

## What the protections do not cover

- The file and network guards cover the agent's file, web and browser tools, not commands it runs in a shell. Approving commands (Auto mode off) or the command reviewer (Auto mode on) is what covers the shell. The reviewer is a model's judgement, so a command written to mislead it can still get through; approving each command rules that out.
- The risky-command list, the secret shapes, the skill rules and the memory scan are pattern lists. They catch common attacks, not every one.
- The destructive-command floor judges the parsed command (program, arguments, and for disks the target's file type), reading it as a shell does: quotes, comments, line continuations, one command per line and here-document text as data. It catches the worst mistakes, not every harmful command; approving commands covers the rest.
- The network guard checks every address a name resolves to and every redirect, and connects to the address it checked. Through a proxy you configured, the proxy makes the connection, so only the checks apply, and a name only the proxy can look up is left to it.
- **Allow these local addresses** lets the web tools and the Mini Browser reach a dev server, Ollama or another device on your network, by name or IP address.
- Marking outside content lowers the chance that the agent follows planted instructions; it does not remove it.

## Performance

At the default settings the security gate adds about 1 µs per action and masking secrets about 3 µs per log line (`tests/test_security_standard_unchanged.py`); every opt-in protection costs only a setting read while it is off. Turned on, they add: a path check per file operation and a name lookup per web request or browser page; about 15–90 µs per command for the risky-command check, plus, with Auto mode on, a reviewer call for every command that is flagged or does more than read files; under 1 ms per 10 KB of tool result for hiding secrets; one OSV lookup per MCP server start (cached for an hour); and a scan per skill install (about 0.1 s for most skills, several seconds for one that carries large data files, such as the Office skills' XML schemas). Audit records are written on a background thread.

## For developers: declaring what an action does

Every built-in action declares its effects in the `@action` decorator. A test fails for any action that does not.

```python
@action(
    name="post_report",
    effects=["send_external"],   # [] for a read-only action
    result_source="network",     # when the result is outside content
    ...
)
```

Effects are `execute`, `write_files`, `send_external`, `change_agent` and `use_credentials`. An undeclared action is treated as `execute`. An integration action's write operations are recognized from the `irreversible` and `parallelizable=False` markers it already sets.
