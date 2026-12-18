# Canva

Design work in the user's own Canva account: find and read designs, create
new ones from a brief, generate images, edit text and images in place,
export files, organize folders, comment, and use Brand Kits, brand
templates and autofill.

## Multi-account
- One connected account = one Canva user. Every Canva action accepts an
  optional `account` (name, nickname, or a unique fragment). Omit it to use
  the primary account. `get_canva_account` shows which account and team a
  connection works in.
- To add a second account, the user signs out of canva.com in the browser
  first, then connects again: Canva's sign-in uses the browser's Canva
  session.

## Essentials
- **Always hand the design back.** Every action that finds, creates or
  changes a design returns an `edit_url`. Give it to the user as the first
  thing in your reply ("Open in Canva to edit"), for each design in a list
  too. An export or a thumbnail is a copy, so still give the edit link.
- **Design or image.** A layout (presentation, doc, poster, flyer, social
  post, resume, infographic) is `create_canva_design`. An explicit image,
  picture, photo, illustration, icon or sticker is `generate_canva_image`,
  even when it contains text. When the user asks for Canva, use Canva.
- **Briefs.** Pass everything the user said to `create_canva_design`:
  purpose, audience, exact wording, tone, colours, brand. It waits for the
  design (up to a few minutes) and returns it; if it is still running, use
  `check_canva_job`. On an account with Canva's older generator it returns
  candidates instead: show them and let the user choose, never pick for
  them, then `create_canva_design_from_candidate`.
- **Editing is a transaction.** `start_canva_edit` → `edit_canva_design`
  (or `replace_canva_text`) with element ids from that start →
  `preview_canva_edit` to show the user → `save_canva_edit` only after they
  approve, else `discard_canva_edit`. Never say an edit is saved before
  `save_canva_edit` succeeds. If the user edits the design in Canva at the
  same time, discard, start again and re-apply.
- **Images in designs.** Never put a raw URL in an edit. Upload first
  (`upload_file_to_canva` for a local file, `upload_canva_media_from_url`
  for a public https link) and use the returned id.
- **Exports.** Check `get_canva_export_formats`, then
  `export_canva_design` with a `save_dir`: Canva's download links expire
  within minutes, so the files are saved at once.
- **Plans and allowance.** Creating designs, generating images and layer
  separation use the user's Canva AI allowance. Resizing, Brand Kits, brand
  templates and autofill need Canva Pro or above; exports of premium
  elements on Canva Free fail with `license_required`. When Canva returns a
  plan or quota error, tell the user plainly, with any upgrade link Canva
  gave; never hide it or retry around it.
- **Only on request.** Read the user's designs, folders, Brand Kits and
  templates only for what they asked now. Brand Kit details are for making
  Canva designs: do not copy them into other tools or files.
- **Before permanent changes.** `merge_canva_designs` can delete pages,
  `autofill_canva_design` with `update_in_place` overwrites a design, and
  `publish_canva_brand_template` publishes to the whole team: confirm the
  exact change with the user first.
- **Questions about Canva itself** ("how do I..."): `ask_canva_help`, and
  show its answer as written.
- **Everything else**: `list_canva_tools` with a word, read the tool with
  `describe_canva_tool`, then `call_canva_tool`.
