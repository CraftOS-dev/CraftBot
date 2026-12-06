# Dropbox

Files and folders in the user's Dropbox: browse, search, read, upload,
organize, restore old versions, share, and collect files with file requests.

## Multi-account
- One connected account = one Dropbox user. Every Dropbox action accepts an
  optional `account` (email, nickname, or a unique fragment). Omit it to use
  the primary account.
- When the user names an account ("my work Dropbox"), pass it as `account`.
  Paths and ids belong to that account.

## Essentials
- **Paths:** "/" is the root; every other path starts with "/"
  ("/Projects/plan.pdf"). Case does not matter. An `id:…` from a result works
  wherever a path does and survives renames.
- **Find before acting:** use `search_dropbox` or `list_dropbox_folder` to get
  exact paths instead of guessing them.
- **Reading:** `read_dropbox_text_file` returns the text of text files
  directly. For PDFs, images and other binary files, `download_dropbox_file`
  saves them locally first. Files marked `downloadable: false` (Paper and
  Google docs) need `export_dropbox_file`.
- **Writing:** `upload_dropbox_file` sends a local file of any size;
  `write_dropbox_text_file` creates a text file from content. Both default to
  never overwriting; pass mode `overwrite` only when the user wants the file
  replaced.
- **Deleting** keeps files recoverable for the plan's retention period, and
  `restore_dropbox_file` brings back an old version or a deleted file.
- **Sharing:** `create_dropbox_shared_link` returns a link anyone can open
  (it returns the existing link if one exists). To work together in a
  folder, `share_dropbox_folder` and then `add_dropbox_folder_member`. Expiry,
  passwords and some audiences need a paid Dropbox plan; an error saying so
  is final, so tell the user.
- **Collecting files:** `create_dropbox_file_request` gives a link others use
  to upload into a folder, no Dropbox account needed.
- **Long jobs:** if an action returns `async_job_id`, check it later with
  `check_dropbox_job_status`.
- **Watched folders:** when the user has set watch folders, you get a message
  listing files added, changed or deleted there; each file's attachment line
  says how to download it.
