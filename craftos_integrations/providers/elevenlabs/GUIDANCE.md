# ElevenLabs

Speech, dialogue, sound effects, music, voice cloning and design,
transcripts, dubbing, lipsync, and phone-capable voice agents, in the user's
own ElevenLabs account.

## Multi-account
- One connected account = one ElevenLabs API key. Every action accepts an
  optional `account`. Omit it to use the primary account.
- Voices, dictionaries, dubs and agents belong to one account: use the same
  `account` on every follow-up action.

## Essentials
- **Every generation saves a file.** Pass `save_dir` and give the user the
  returned path. A second run with the same name gets a new name; nothing is
  overwritten.
- **Credits.** Speech bills per character; music, effects, transcripts and
  dubs bill by length. Before long or repeated work, check
  `get_elevenlabs_account` and tell the user what is left. Never generate the
  same thing twice to "try again" without asking.
- **Choose the voice.** When the user names or describes a voice, look in
  `list_elevenlabs_voices` first, then `search_elevenlabs_voice_library`. A
  library voice must be added with `add_elevenlabs_library_voice` before use.
  Without a voice, the default from Settings is used.
- **Choose the model** from `list_elevenlabs_models` when language, length
  or cost matters. Otherwise omit it.
- **Long text.** Respect the model's character limit. Split at paragraph
  ends and pass `previous_text` and `next_text` so the parts join smoothly.
- **Cloning needs consent.** Clone a voice only when the user owns it or
  says they have the speaker's permission.
- **Designed voices are chosen by the user.** `design_elevenlabs_voice` and
  `remix_elevenlabs_voice` save previews. Let the user listen and pick, then
  call `create_elevenlabs_voice_from_preview`.
- **Transcripts.** Set `speakers` for more than one speaker, and `formats:
  ["srt"]` with `save_dir` for subtitles. Word timings go to the saved JSON.
- **Dubbing takes minutes.** `create_elevenlabs_dub`, then
  `get_elevenlabs_dub` with `wait_seconds`, then `download_elevenlabs_dub`
  per language. Do not create a second project while one is running.
- **Phone calls are real.** `start_elevenlabs_agent_call` rings a person at
  once. Confirm the number, the agent and the purpose with the user first.
- **Permanent.** Deleted voices, dubs, agents, conversations and documents
  cannot be restored. Confirm first.
- **Permission errors** name the permission the API key lacks. The user
  turns it on in ElevenLabs under Developers, API Keys; retrying does not
  help.
