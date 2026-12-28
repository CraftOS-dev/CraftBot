# Wispr Flow

Read the user's recorded meetings, transcripts, scratchpad notes, calendar
and tasks, and turn audio files into text.

## Multi-account
- Two kinds of account can be connected at the same time. The **sign-in**
  account has meetings, notes, calendar and tasks. The **API key** account
  only turns audio into text. Pass `account` when an action says that it
  needs the other kind.
- Wispr Flow's sign-in page uses the browser's session. To add another person,
  sign out of Wispr Flow in the browser first.

## Essentials
- **Times are in the user's time zone**, both ways.
- **What was decided?** `search_wispr_flow_meetings`, then
  `get_wispr_flow_meeting`. The summary holds the next steps.
- **Exact words** come from `get_wispr_flow_transcript`. Summaries are written
  by AI and may leave things out, so check quotes and numbers there.
- **Who said it, and when?** The search does not look into transcripts. Use
  `find_in_wispr_flow_transcripts` with a period.
- **"What do I still have to do?"** is `list_wispr_flow_action_items` for the
  period, then compare with `search_wispr_flow_tasks`. Add tasks only after
  the user agrees.
- **Prepare a meeting:** `prepare_wispr_flow_meeting` gives the briefing and
  what was said the last times with the same people.
- **Dictations are private.** What the user dictated into other apps cannot be
  read.
- **Older meetings** may show only title and people: free plans keep 30 days.
- **Speech to text** costs credits. For long or many files say so first. Give
  `names` for people and products so they are spelled right.
