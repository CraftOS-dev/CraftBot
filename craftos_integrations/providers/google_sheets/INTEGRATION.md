# Google Sheets: Integration Reference

Two APIs: Sheets (`sheets.googleapis.com/v4`) for what is inside a
spreadsheet, and Drive (`www.googleapis.com/drive/v3`) for the files. The
client was checked request by request against Google's discovery documents.

## Before it works for users

The Google Cloud project behind CraftBot's Google sign-in needs the **Google
Sheets API** turned on (the Google Drive API is on already). There is no new
scope: the Sheets API accepts the Drive permission that CraftBot's Google
Drive and Docs ask for.

Without it, every call answers with a message that names the API and the
link to turn it on.

## Essentials

- **Finding files.** Links and ids are used as they are. A name must match
  exactly; several files with one name are reported with their links.
- **Two ways to name cells.** The values API takes A1 notation, everything
  else needs a sheet id and zero-based, half-open edges. `_cells.py`
  translates both ways. A sheet called `Q1` also reads as a cell; the sheet
  wins, except when reading or writing values: write `Q1!A1:C10` there.
- **Records** read the whole sheet once and match rows here, because the API
  has no search by content. Row numbers in `_row` count from 1.
- **Typing.** Values go in as USER_ENTERED. Phone numbers, leading zeros and
  numbers over 15 digits get an apostrophe, or they would change. Text from
  a CSV file never runs as a formula.
- **Changes are all or nothing.** One `batchUpdate` applies completely or
  not at all. Rows are deleted from the bottom up, so numbers stay right.
- **Charts.** Only basic charts can be told about a heading
  (`headerCount`). Pie charts, histograms and totals start below it.
- **Export** over 10 MB is refused by the API. The client then uses the
  file's own download link.
- **Comments** come from the Sheets API, which ties them to a cell. Comments
  made through the Drive API are not tied to one.
- **Quota.** 300 reads and 300 writes per minute for the project, 60 of each
  per user. A 429 is retried with a pause.
- **Shared code.** `providers/_google_api.py` sends requests and words the
  errors, `providers/_google_files.py` handles the files for Sheets and
  Slides.

## Live smoke checklist

1. Connect: Settings, Integrations, Google Sheets, Sign in.
2. "Which spreadsheets did I change lately?" → `list_google_spreadsheets`
3. "Make a spreadsheet Smoke test with name, amount and status, and three
   rows" → `create_google_spreadsheet`
4. "Add Zoe with 50, open" → `append_google_sheet_rows`
5. "How much is open?" → `summarize_google_sheet_records`
6. "Set Zoe to won" → `update_google_sheet_records`
7. "Make status a dropdown and show the amounts in a chart" →
   `set_google_sheet_validation`, `add_google_sheet_chart`
8. "Save it as Excel" → `export_google_spreadsheet`
9. "Comment on B2: right?" → `add_google_sheet_comment`
10. "Delete the file" → `trash_google_spreadsheet`
