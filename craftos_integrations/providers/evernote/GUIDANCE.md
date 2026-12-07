# Evernote

Notes, notebooks, Spaces, tags, tasks and attachments in the user's
Evernote: write and edit notes, search by keyword or meaning, organize,
manage tasks, and attach or download files.

## Multi-account
- One connected account = one Evernote user. Every Evernote action accepts
  an optional `account` (email, nickname, or a unique fragment). Omit it to
  use the primary account.
- When the user names an account ("my work Evernote"), pass it as `account`.
  Ids belong to that account.
- To add a second account, the user signs out of Evernote in the browser
  first, then connects again: Evernote's sign-in page has no account picker.

## Essentials
- **Ids:** notes, notebooks, Spaces, tags and tasks are addressed by GUID.
  Get them from `search_evernote_notes`, `semantic_search_evernote`,
  `list_evernote_notebooks`, `list_evernote_tags` or
  `search_evernote_tasks` instead of guessing. For a note link the user
  pastes, call `get_evernote_note` with the link; its result carries the
  note's id.
- **Finding notes:** `search_evernote_notes` takes Evernote's search grammar
  (`tag:work`, `notebook:"Travel"`, `intitle:invoice`, `created:day-7`).
  For questions in the user's own words use `semantic_search_evernote`.
- **Reading:** `read_evernote_note_text` returns the note as plain text.
  `get_evernote_note` returns the raw ENML, needed before an exact
  `replace` edit.
- **Writing:** `create_evernote_note` writes the title and body in one step;
  the body is plain text or Markdown. `append_to_evernote_note` adds to the
  end (or start). Those are the usual way to write.
- **Precise edits:** `edit_evernote_note` with mode `replace` swaps one
  exact ENML snippet copied byte for byte from `get_evernote_note`
  (including any `style` attribute). If an edit fails with an ENML error,
  read `get_evernote_formatting_guide` and retry.
- **Deleting** moves a note to the trash; `restore_evernote_note` brings it
  back (find it with `list_evernote_trash`).
- **Tasks:** `create_evernote_task` sets the label, due date, priority and
  flag in one step; without a note it goes to the user's default task
  note. Mark done with `complete_evernote_task`. Personal plans use
  `search_evernote_tasks`; business accounts use
  `search_evernote_assigned_tasks`.
- **Files:** `attach_file_to_evernote_note` uploads a local file and shows
  it in the note. `list_evernote_attachments` gives each file's hash for
  `download_evernote_attachment`.
- **Plan:** Evernote allows this connection on paid plans only. An error
  saying the plan does not allow it is final: tell the user.
- **Unknown options:** a failed call lists the arguments Evernote accepts;
  options not listed in an action go in `extra_fields` by their Evernote
  names.
