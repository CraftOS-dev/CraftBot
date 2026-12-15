# Obsidian: Integration Reference

Obsidian (obsidian.md) keeps a vault as a folder of Markdown files plus a
settings folder; there is no cloud API. Obsidian's own agent connectors
(help.obsidian.md/connectors, github.com/obsidianmd/obsidian-skills) work
on the files and use the official Obsidian CLI for what needs the running
app. This integration does the same.

## Essentials

- **Connect.** One text field. Empty connects the vault opened last in
  Obsidian, read from Obsidian's vault list `obsidian.json`
  (`{"vaults": {<id>: {"path", "ts", "open"}}}`) in `%APPDATA%\obsidian`,
  `~/Library/Application Support/obsidian`, or `$XDG_CONFIG_HOME/obsidian`
  (also the Flatpak `~/.var/app/md.obsidian.Obsidian/config/obsidian` and
  Snap locations). A vault name, a vault id, an `obsidian://` link or a
  folder path also work. A folder Obsidian never opened (no config folder)
  is refused with the fix. Nothing secret is stored: the credential is the
  path, name and id.
- **Identity.** The vault folder path, lowercased. Several vaults = several
  accounts.
- **Files.** Everything whose name starts with a dot is ignored, as
  Obsidian does. Writes are atomic (dot-named temporary file, then replace)
  and keep CRLF line endings and a BOM when the file had them. Paths given
  by the agent are confined to the vault (`..` and absolute paths outside
  it are refused).
- **Settings read from the vault** (fresh on each call): `app.json`
  (`newFileLocation`/`newFileFolderPath`, `attachmentFolderPath` with `/`,
  `./` and `./sub` forms, `useMarkdownLinks`, `newLinkFormat`),
  `daily-notes.json` (folder, Moment.js format, template),
  `templates.json` (folder, date and time formats), `core-plugins.json`
  (list, or object of booleans in newer versions), `community-plugins.json`,
  `types.json` (property types, used to shape values), `bookmarks.json`,
  `workspace.json` (open tabs; `active` leaf id, `lastOpenFiles`), and
  `plugins/periodic-notes/data.json` and `plugins/obsidian-tasks-plugin/data.json`.
  The config folder is `.obsidian` unless overridden; a dot-folder with
  `app.json` is used then.
- **Links.** Resolution follows Obsidian: exact vault path, then relative to
  the linking note, then by file name, case-insensitive, preferring the
  linking note's folder, then the shortest path. Code blocks and inline code
  are not scanned. Renames and moves rewrite wikilinks, embeds, Markdown
  links (URL-encoded, relative or vault-absolute as written), links in
  properties, and Canvas file cards, keeping headings, block refs and
  aliases. Bare-name links stay bare unless the new name is ambiguous.
- **Properties.** YAML 1.2 rules on read (`yes`/`no` and `007` stay text).
  Edits are surgical: only the changed keys' lines are rewritten, in
  Obsidian's style (block lists, quoted `"[[links]]"`, unquoted dates).
- **Tags.** `#tag` after whitespace or at line start, characters as
  Obsidian allows, at least one non-digit; plus the `tags` property (list
  or comma string). Nested tags (`a/b`) match their parent.
- **Tasks.** `- [ ]` items (also `*`, `+`, numbered, and inside quotes and
  callouts). Tasks plugin fields: 📅 due, ⏳ scheduled, 🛫 start, ✅ done,
  ➕ created, ❌ cancelled, 🔺⏫🔼🔽⏬ priority, 🔁 recurrence; Dataview
  `[due:: ]`/`(due:: )` fields are read and kept in that style. The Tasks
  plugin's `globalFilter`, `setDoneDate`, `setCancelledDate`,
  `setCreatedDate` and `recurrenceOnNextLine` are honoured. Repeats of the
  form `every [N] day|week|month|year [when done]` create the next task on
  completion; other rules are reported back.
- **Daily and periodic notes.** Moment.js formats are rendered for the
  English locale (weeks start Sunday; `W`/`GGGG` are ISO). Periodic Notes
  plugin settings win when that plugin has the period enabled. Templates
  get `{{title}}`, `{{date}}`, `{{time}}`, `{{date:FORMAT}}`, and the
  Periodic Notes `{{yesterday}}`, `{{tomorrow}}`, `{{monday:FORMAT}}`.
  Templater (`<% %>`) only runs inside Obsidian; it is left as written and
  reported.
- **Trash.** Deleting moves into `.trash/<original path>` with a log
  (`.trash/.craftbot-trash-log.json`) for restoring. The vault's "Deleted
  files" setting is not followed, so agent deletions are always recoverable.
- **Canvas.** JSON Canvas 1.0, written with tab indentation as Obsidian
  does; 16-hex ids; colors `"1"`..`"6"` or hex.
- **Bases.** `.base` files are YAML (`filters`, `formulas`, `properties`,
  `views`). Reading and writing them works on the file; only
  `query_obsidian_base` needs the app, because Obsidian evaluates the
  filters and formulas.
- **Obsidian CLI** (Obsidian 1.12.7+, Settings > General > Command line
  interface). `obsidian vault=<name> <command> key=value flag`; the working
  directory is the vault as well. It starts the app when it is closed. It
  exits 0 on failure and prints `Error: ...`, which is turned into an error.
  `content=` converts every `\n`/`\t` with no escape, so note text is never
  passed through it. Windows needs `Obsidian.com` (the console redirector),
  never `Obsidian.exe`. Found on PATH or in the default install locations,
  so turning it on needs no CraftBot restart. Not live-tested against the
  app in this build: the command names and output formats follow the
  official CLI page.
- **Opening notes** uses `obsidian://open?path=<absolute path>` (heading as
  `%23Heading`), which needs Obsidian installed but not the CLI.
- **Listener.** Polls every 30 s by modification time (works with any sync
  tool and with Obsidian closed). Watched folders report new notes only;
  the watch tag reports lines where the tag was added (per-note line
  hashes). Notes changed in the last minute wait for the next check. The
  agent's own writes are recorded and skipped. First run starts from now.
