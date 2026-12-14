# Obsidian

The user's Obsidian vault: a folder of Markdown notes on this computer.
Read, write and organize notes, tasks, daily notes, properties, tags,
Canvas boards and Bases, with links kept intact.

## Multi-account
- One connected account = one vault. Every Obsidian action accepts an
  optional `account` (the vault's name or nickname). Omit it to use the
  primary vault. When the user names a vault ("my work vault"), pass it as
  `account`.
- To add another vault, the user connects Obsidian again in Settings and
  enters that vault's name or folder. There is no sign-in.

## Essentials
- **Naming notes:** pass a path from the vault root (`Projects/Plan`, `.md`
  optional), a note name, a `[[link]]` or an `obsidian://` URL. If a name
  matches several notes the action lists them; ask or use the full path.
- **Find before acting:** `search_obsidian_notes` uses Obsidian's search
  syntax (`tag:#project`, `path:Projects`, `"exact phrase"`, `-word`,
  `[status:active]`, `task-todo:invoice`). `find_obsidian_notes_by_properties`
  queries properties like a database. `get_obsidian_open_notes` tells you
  which note the user is looking at ("this note").
- **Write Obsidian Markdown:** link notes with `[[Note name]]` (not Markdown
  links), embed with `![[file.png]]`, tag with `#tag`, tasks as `- [ ] task`,
  callouts as `> [!note]`. Properties go in `properties`, not hand-written
  frontmatter.
- **Edit precisely:** `append_to_obsidian_note` (optionally under a heading),
  `edit_obsidian_note` (exact text replace) and
  `replace_obsidian_note_section` change only what they target.
  `update_obsidian_note` rewrites the whole body; read the note first.
- **Move and rename** with `rename_obsidian_note` and `move_obsidian_note`:
  links across the vault are updated. Never recreate a note to rename it.
- **Deleting** moves to the vault's `.trash` folder (`list_obsidian_trash`,
  `restore_obsidian_note`). Use `permanent` only when the user asks.
- **Tasks:** `list_obsidian_tasks` returns each task's `ref` (path:line).
  Pass it, with `match` (part of the task text), to complete, update or
  delete. Dates are YYYY-MM-DD; `add_obsidian_task` without a note goes to
  today's daily note.
- **Daily notes:** `get_obsidian_daily_note` and
  `append_to_obsidian_daily_note` follow the vault's daily note folder, name
  format and template, and create the note when missing.
- **Canvas and Bases:** `create_obsidian_canvas` builds a board of cards and
  arrows in one call. `create_obsidian_base` defines a database view in
  Bases syntax; `query_obsidian_base` returns its rows.
- **Obsidian app features** (`query_obsidian_base`, `run_obsidian_command`,
  note versions, Sync, Publish, `add_obsidian_bookmark`) need the Obsidian
  app's command line interface. If one reports it is off, tell the user how
  to turn it on (the error says how); everything else works without it.
- **Watched folders and tag:** when set in Settings, you get a message for
  each new note in a watched folder (for example a web clipping to file or
  summarize) and for lines where the user adds the watch tag (requests or
  tasks for you), with the note's path to act on.
