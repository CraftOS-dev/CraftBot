# Google Slides

Create, read and change the user's presentations.

## Multi-account
- One connected account = one Google user. Every action accepts an optional
  `account` (email, nickname or a unique fragment). Omit it to use the
  primary account.
- `presentation` takes a link, an id or the exact name.

## Essentials
- **A new deck in one call.** `create_google_presentation` takes all slides
  at once: title, body or columns, picture, table, chart, notes. The layout
  follows from the content.
- **The user's own look.** When they have a template or an older deck, pass
  it as `template`. The copy keeps colors, fonts and logo.
- **One idea per slide.** A short title that says the point, three to five
  short bullets, the details in the notes. Vary the layouts, and use a
  picture, table or chart where it says more than text.
- **Look at the result.** `save_google_slide_images` gives pictures of the
  slides. Check them after bigger changes: text that runs over, things on
  top of each other, poor contrast. Then fix it.
- **Finding things.** `get_google_presentation` shows the whole deck,
  `get_google_slide` one slide with ids and places. `title`, `subtitle` and
  `body` work as names together with the slide number.
- **Places** are percent of the slide: `left` 50 and `width` 50 is the right
  half. Keep 4 percent free at the edges.
- **Slide numbers change** when slides are added, moved or deleted. Read the
  deck again before the next step.
- **Template with gaps.** For texts such as `{{client}}` use
  `fill_google_slides_template`, with `copy_as` to leave the original alone.
- **Colors of the theme** (`accent1`...) follow the theme when it changes.
  Use them instead of fixed colors.
- **Charts** come from a Google spreadsheet, so make the chart there first.
- **Confirm first** before deleting slides or sharing with anyone. Give the
  link when you are done.
