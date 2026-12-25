# Google Sheets

Read, write, analyse and format the user's spreadsheets.

## Multi-account
- One connected account = one Google user. Every action accepts an optional
  `account` (email, nickname or a unique fragment). Omit it to use the
  primary account.
- `spreadsheet` takes a link, an id or the exact name. `sheet` is one tab.

## Essentials
- **Look before you change.** `get_google_spreadsheet` shows the sheets,
  headings and tables. Never guess sheet names or columns.
- **Work by headings.** For lists of things use the record actions: read with
  `where`, append, update, upsert. They find the columns and rows
  themselves. Use cell ranges for everything else.
- **Do not add up by yourself.** `summarize_google_sheet_records` gives exact
  sums, counts and averages. If the user will look at the result again, write
  a formula or a pivot table instead.
- **Formulas stay alive.** When a number depends on other cells, write the
  formula, not its result.
- **Writing overwrites.** `write_google_sheet_values` replaces what is there.
  Read the range first when it may hold something. To add rows use
  `append_google_sheet_rows`.
- **Values are typed in**, as if by hand: `2027-01-05` becomes a date and
  `=A1*2` a formula. Phone numbers, leading zeros and long ids stay text.
- **Dates** in `where` compare well as YYYY-MM-DD only.
- **Large files.** Load a local CSV with `import_csv_to_google_sheet`, and a
  whole workbook with `import_google_spreadsheet`.
- **A tidy sheet** has a bold, frozen heading, number formats and fitting
  columns. Do that for sheets you create; leave the user's own look alone.
- **Confirm first** before deleting sheets, tables or many rows, and before
  sharing with anyone. Give the link when you are done.
