# ElevenLabs: Integration Reference

REST API at `https://api.elevenlabs.io`. Spec: `/openapi.json` on the same
host. The client was checked request by request against that spec.

## Essentials

- **Auth.** `xi-api-key` header with the user's API key. Keys do not expire.
  A key can be limited to some endpoints, a credit quota or IP ranges.
  ElevenLabs also has an OAuth server (metadata at
  `/.well-known/oauth-authorization-server`): clients are identified by a
  hosted metadata document, there is no open registration, and its scopes
  leave out music, sound effects, dubbing and transcription.
- **Identity.** `GET /v1/user`: `user_id` and `workspace_id`. A key without
  the user permission answers 401 with `status: missing_permissions`; it
  still connects, keyed by a fingerprint of the key.
- **Errors.** `{"detail": {type, code, message, status}}`, or a validation
  list `{"detail": [{loc, msg}]}`. `status` tells `invalid_api_key`,
  `missing_permissions` and `quota_exceeded` apart; all three are 401.
- **Retries.** 429 is retried for every method (the request did not run). 5xx
  is retried for reads only: a lost reply may hide a billed generation.
- **Files.** Audio streams straight to `save_dir` through a `.part` file.
  Response headers `request-id`, `history-item-id`, `character-cost` and
  `song-id` are returned with the path.
- **Models.** Speech, music and voice design use ElevenLabs' own default
  unless a model is given. Transcription requires one: `defaults.json` holds
  it, and Settings can override it.
- **Multipart.** Lists are repeated fields (`keyterms`, `tags`), except
  `additional_formats`, `labels` and `voice_settings`, which are JSON
  strings. This matches the official SDK.
- **Dubbing.** The project API (`/v1/dubbing/project`). The older
  `/v1/dubbing` endpoints are deprecated. A project goes `queued`,
  `preparing`, `ready`; each language target goes `queued`, `processing`,
  `completed`. Output links are signed for about an hour, so they are read
  again right before the download, and the API key is not sent to them.
- **Voice settings** are replaced as a whole by the edit endpoint. The
  client reads the current values first and changes only what was given.
- **Agent calls** go through the provider of the calling number: Twilio, SIP
  trunk or Exotel.
- **Music and sound effects** are not in the history and cannot be
  downloaded again.
- **No listener.** ElevenLabs reports events to public webhooks only.

## Live smoke checklist

1. Connect: Settings, Integrations, ElevenLabs, paste the API key.
2. "How many ElevenLabs credits do I have left?" → `get_elevenlabs_account`
3. "Read this paragraph aloud in a calm British voice and save it to my
   Music folder" → `list_elevenlabs_voices`, `generate_elevenlabs_speech`
4. "Make a 5 second sound of heavy rain" → `generate_elevenlabs_sound_effect`
5. "Compose 30 seconds of warm lo-fi" → `compose_elevenlabs_music`
6. "Transcribe this video with speakers and give me an SRT" →
   `transcribe_elevenlabs_audio`
7. "Dub this clip into Spanish" → `create_elevenlabs_dub`,
   `get_elevenlabs_dub`, `download_elevenlabs_dub`
8. "Design a gravelly pirate voice" → `design_elevenlabs_voice`, then
   `create_elevenlabs_voice_from_preview`, then `delete_elevenlabs_voice`
