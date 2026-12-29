# Wispr Flow: Integration Reference

Two services:

| Service | Address | Way in |
|---|---|---|
| The user's own data | `https://api.wisprflow.ai/connect/mcp` | sign-in |
| Dictation API | `https://platform-api.wisprflow.ai/api/v1/dash/api` | API key |

## Essentials

- **Sign-in.** `mcp-auth.wisprflow.com`: every install registers itself
  (`/oauth2/register`), PKCE, no secret, with `resource` set to the server.
- **Identity.** `get_account_info` gives the name; the user id is the `sub` of
  the access token. A key account is named after a fingerprint of the key.
- **Checking a key** costs nothing: a request without sound is refused with
  400 after the key was checked, and with 401 for a wrong key.
- **Tools.** The server has about 16 tools, plus tools of the services the
  user connected inside Wispr Flow. Inputs of the reading tools are known;
  those of the four task tools are not published, so the client reads them
  from the tool list.
- **Long texts** come in parts. The end of a part names the `start_char` of
  the next one; the client puts them together.
- **Times** come in UTC and are shown in this computer's time zone.
- **What can be missing.** Notetaker and MCP access must be on. Organizations
  can turn them off, and accounts under a HIPAA agreement have neither. Free
  plans show 30 days of history.
- **Dictation input.** WAV, 16 kHz, one channel, 16 bit, 6 minutes at most.
  `_audio.py` converts WAV files, uses ffmpeg for other formats when it is
  installed, and cuts long recordings at quiet moments. The end of each part's
  text goes along with the next part.
- **No listener.** Neither service reports events.

## Live smoke checklist

1. Connect: Settings, Integrations, Wispr Flow, Use OAuth Instead.
2. "What did we decide in my last meeting?" → `search_wispr_flow_meetings`,
   `get_wispr_flow_meeting`
3. "Find where somebody mentioned the price this month" →
   `find_in_wispr_flow_transcripts`
4. "What do I have to do from this week's meetings?" →
   `list_wispr_flow_action_items`
5. "Prepare me for my next meeting" → `prepare_wispr_flow_meeting`
6. "Add a task: send the quote on Friday", then "it is done" →
   `add_wispr_flow_tasks`, `update_wispr_flow_task`
7. "Save that meeting to my Documents" → `save_wispr_flow_meeting`
8. Connect again with an API key. "Turn this recording into text" →
   `transcribe_audio_with_wispr_flow`
