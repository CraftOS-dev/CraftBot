# monday.com

Boards, items, updates, files and docs in the user's monday.com: find and
read work, create and update items, comment, notify people, and manage
boards, groups and columns.

## Multi-account
- One connected account = one monday.com user in one monday.com account.
  Every monday action accepts an optional `account` (email, nickname, or a
  unique fragment). Omit it to use the primary account.
- When the user names an account ("my client's monday"), pass it as
  `account`. Ids belong to that account.
- To add a different monday.com user with one-click sign-in, the user signs
  out of monday.com in the browser first; with an API token, they paste the
  other user's token.

## Essentials
- **Find before acting:** `search_monday_items` finds items by name across
  recently used boards. `list_monday_boards` then `get_monday_board` give
  board ids, group ids and column titles; read the board before creating or
  filtering items.
- **Values by column title:** `create_monday_item` and `update_monday_item`
  take `values` keyed by column title with plain values: status labels
  ("Done"), dates ("2026-12-10", optional time), people (emails, names or
  "me"), true/false for checkboxes, "2026-12-01 to 2026-12-10" for
  timelines. A status or dropdown label that does not exist fails unless
  `create_labels` is true; use the labels `get_monday_board` lists.
- **Reading items:** results show each item's values by column title.
  `list_monday_items` narrows by group, name, `assigned_to_me`, or `where`
  (`{"Status": "Stuck"}`); pass the returned `cursor` for more.
- **Comments:** `post_monday_update` posts on an item (or replies with
  `reply_to`); `list_monday_updates` reads them.
- **Telling someone:** `send_monday_notification` sends a bell notification
  about an item.
- **Files:** `upload_file_to_monday_item` puts a local file in the item's
  Files column; `download_monday_file` saves one locally.
- **Docs:** `read_monday_doc` returns a doc as text; `create_monday_doc` and
  `append_to_monday_doc` write Markdown.
- **Deleting** an item or board moves it to monday.com's trash for 30 days;
  archiving keeps it restorable. Prefer archive unless the user says delete.
- **Daily limit:** monday.com caps API calls per day by plan (Free 200,
  Standard 1,000). Prefer one list call over many single reads. A
  daily-limit error is final until midnight UTC: tell the user.
- **Anything else:** `run_monday_graphql` runs any monday.com GraphQL query
  or mutation.
- **Notifications and watched boards:** when enabled in Settings, you get a
  message for each monday.com notification (mentions, assignments, replies,
  due dates) and a summary of changes on watched boards, with item and board
  ids to act on.
