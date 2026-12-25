# Google Slides: Integration Reference

Two APIs: Slides (`slides.googleapis.com/v1`) for what is inside a
presentation, and Drive (`www.googleapis.com/drive/v3`) for the files. The
client was checked request by request against Google's discovery documents.

## Before it works for users

The Google Cloud project behind CraftBot's Google sign-in needs the **Google
Slides API** turned on (the Google Drive API is on already). There is no new
scope: the Slides API accepts the Drive permission that CraftBot's Google
Drive and Docs ask for.

Without it, every call answers with a message that names the API and the
link to turn it on.

## Essentials

- **Layouts.** A slide is made from a layout of the presentation's own theme,
  and its places (title, body) get known ids to write into. Places that stay
  empty are deleted. A theme without the usual layouts gets the tightest one
  that has room for the content.
- **Places** are percent here, EMU in the API. An element's own size never
  changes: Google scales it with a transform. Moving keeps the scale and the
  turn; resizing removes the turn.
- **Text positions** count UTF-16 units, so an emoji is two. Bullets are
  added last, because Google then removes the tabs that mark the level.
- **Emptying an empty text fails**, so old texts are looked up first.
- **Pictures.** Google fetches them from a web address. A local file is put
  into the user's Drive, opened to anyone with its link, inserted, and
  deleted for good right after, also when something fails. Companies that
  forbid public links get a message that says so.
- **Speaker notes** have an id only after the slide exists, so new slides
  take a second step.
- **Theme colors** can be changed on the master only, all twelve together.
- **Changes are all or nothing.** One `batchUpdate` applies completely or
  not at all.
- **Charts** are linked to their spreadsheet and refreshed on request.
- **Export** over 10 MB is refused by the API. The client then uses the
  file's own download link.
- **Quota.** 600 writes and 3,000 reads per minute for the project, 60
  writes and 600 reads per user, and 60 slide pictures per user. A 429 is
  retried with a pause.
- **Shared code.** `providers/_google_api.py` sends requests and words the
  errors, `providers/_google_files.py` handles the files for Sheets and
  Slides.

## Live smoke checklist

1. Connect: Settings, Integrations, Google Slides, Sign in.
2. "Which presentations did I change lately?" → `list_google_presentations`
3. "Make a deck Smoke test: a cover, a slide with three bullets, one with a
   small table" → `create_google_presentation`
4. "Show me how it looks" → `save_google_slide_images`
5. "Make the word Smoke red" → `format_google_slide_text`
6. "Put this local picture on slide 2" → `add_google_slide_image`; the
   lent file must be gone from Drive afterwards
7. "Write notes for slide 1" → `set_google_slides_notes`
8. "Move the last slide to the front" → `move_google_slides`
9. "Save it as PowerPoint" → `export_google_presentation`
10. "Delete the file" → `trash_google_presentation`
