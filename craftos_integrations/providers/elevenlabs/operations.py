"""ElevenLabs operations: schemas over ElevenLabsClient.

Every generation bills the user's credits and saves its audio in the folder
the agent names. No operation declares an ``account`` input: the host
injects it.

Left out on purpose:

- Streaming and realtime endpoints: the agent works with finished files.
- Studio projects, Audio Native and Speech Engine: authored in the
  ElevenLabs editor, nothing for a chat agent to finish.
- Workspace administration (members, groups, service accounts, webhooks,
  audit logs, auth connections, secrets): account settings a person changes.
- Agent testing, branches, drafts, procedures, campaigns, batch calls and
  the support desk: build tools for teams that run agents in production.
- Dubbing transcript edits: Enterprise plans only.
"""

from __future__ import annotations

from typing import Any, Dict, List

from ...contracts import Operation
from .._shared import client_op


def _p(kind: str, description: str, example: Any, required: bool = False) -> Dict:
    schema: Dict[str, Any] = {
        "type": kind,
        "required": required,
        "description": description,
        "example": example,
    }
    if kind == "array":
        item = example[0] if example else ""
        schema["items"] = {"type": "object" if isinstance(item, dict) else "string"}
    return schema


_SAVE_DIR = _p(
    "string", "Folder to save the file in (absolute path).", "C:/Users/me/Music", True
)
_FILE_NAME = _p("string", "File name without extension.", "welcome-message")
_VOICE = _p(
    "string",
    "Voice id. Omit to use the default voice.",
    "JBFqnCBsd6RMkjVDRZzb",
)
_VOICE_ID = _p("string", "Voice id.", "JBFqnCBsd6RMkjVDRZzb", True)
_FORMAT = _p(
    "string",
    "codec_samplerate_bitrate: mp3_44100_128 (default), mp3_44100_192, "
    "wav_44100, pcm_16000, opus_48000_128, ulaw_8000.",
    "mp3_44100_128",
)
_LANGUAGE = _p("string", "Language code (ISO 639-1).", "en")
_CURSOR = _p("string", "next_cursor from the previous page.", "")
_PAGE_SIZE = _p("integer", "Results per page (default 30, max 100).", 30)
_AUDIO_FILE = _p("string", "Local audio or video file.", "C:/Users/me/take1.mp3", True)
_DICTIONARIES = _p(
    "array", "Pronunciation dictionary ids to apply (max 3).", ["5xM3yVvZQKV0EfqQpLrJ"]
)
_VOICE_SETTINGS = _p(
    "object",
    "Overrides for this request: stability, similarity_boost and style (0-1), "
    "speed (0.7-1.2), use_speaker_boost.",
    {"stability": 0.5, "speed": 1.0},
)
_LABELS = _p("object", "Labels: language, accent, gender, age.", {"accent": "british"})
_PROJECT = _p("string", "Dubbing project id.", "dub_7k2mvx9q", True)
_AGENT_ID = _p("string", "Voice agent id.", "agent_01jz5m8k", True)
_CONVERSATION = _p("string", "Conversation id.", "conv_01jz9x4t", True)
_RULES = _p(
    "array",
    "Rules: {word, say_as} or {word, phoneme, alphabet (ipa or cmu-arpabet)}.",
    [{"word": "SQL", "say_as": "sequel"}],
    True,
)
_AGENT_FIELDS = {
    "first_message": _p("string", "What the agent says first.", "Hi! How can I help?"),
    "language": _LANGUAGE,
    "voice_id": _p("string", "Voice the agent speaks with.", "JBFqnCBsd6RMkjVDRZzb"),
    "llm": _p("string", "Language model behind the agent.", ""),
    "conversation_config": _p(
        "object",
        "Any other conversation_config fields (turn, asr, tts, agent.prompt.tools).",
        {"turn": {"turn_timeout": 7}},
    ),
    "tags": _p("array", "Tags on the agent.", ["support"]),
}

SPEECH = "elevenlabs_speech"
MUSIC = "elevenlabs_music"
TRANSCRIPTS = "elevenlabs_transcripts"
VOICES = "elevenlabs_voices"
DUBBING = "elevenlabs_dubbing"
HISTORY = "elevenlabs_history"
DICTIONARIES = "elevenlabs_dictionaries"
AGENTS = "elevenlabs_agents"
CONVERSATIONS = "elevenlabs_conversations"
KNOWLEDGE = "elevenlabs_knowledge"
ACCOUNT = "elevenlabs_account"
MAIN = "elevenlabs"


def _speech() -> List[Operation]:
    return [
        client_op(
            "generate_elevenlabs_speech",
            "generate_speech",
            description=(
                "Turn text into speech and save the audio file. Returns the file "
                "path. Bills credits per character."
            ),
            tags=(SPEECH, MAIN),
            parallelizable=False,
            local_paths=("save_dir",),
            input_schema={
                "text": _p("string", "Text to speak.", "Welcome to the show.", True),
                "save_dir": _SAVE_DIR,
                "voice_id": _VOICE,
                "model_id": _p(
                    "string",
                    "Speech model id from list_elevenlabs_models. Omit for the default.",
                    "",
                ),
                "output_format": _FORMAT,
                "language_code": _LANGUAGE,
                "voice_settings": _VOICE_SETTINGS,
                "dictionary_ids": _DICTIONARIES,
                "previous_text": _p(
                    "string", "Text before this part, for smooth joins.", ""
                ),
                "next_text": _p(
                    "string", "Text after this part, for smooth joins.", ""
                ),
                "seed": _p("integer", "Same seed and text give similar audio.", 42),
                "with_timestamps": _p(
                    "boolean", "Also save per-character timings as JSON.", False
                ),
                "file_name": _FILE_NAME,
            },
        ),
        client_op(
            "generate_elevenlabs_dialogue",
            "generate_dialogue",
            description=(
                "Turn a conversation between several voices into one audio file. "
                "Returns the file path."
            ),
            tags=(SPEECH, MAIN),
            parallelizable=False,
            local_paths=("save_dir",),
            input_schema={
                "lines": _p(
                    "array",
                    "Lines in order, each {text, voice_id}. Up to 10 voices.",
                    [
                        {
                            "text": "Did you hear that?",
                            "voice_id": "JBFqnCBsd6RMkjVDRZzb",
                        }
                    ],
                    True,
                ),
                "save_dir": _SAVE_DIR,
                "model_id": _p(
                    "string", "Model with dialogue support. Omit for the default.", ""
                ),
                "output_format": _FORMAT,
                "language_code": _LANGUAGE,
                "stability": _p("number", "0 (expressive) to 1 (steady).", 0.5),
                "dictionary_ids": _DICTIONARIES,
                "seed": _p("integer", "Same seed and lines give similar audio.", 42),
                "file_name": _FILE_NAME,
            },
        ),
        client_op(
            "generate_elevenlabs_sound_effect",
            "generate_sound_effect",
            description="Generate a sound effect from a description and save it.",
            tags=(SPEECH, MAIN),
            parallelizable=False,
            local_paths=("save_dir",),
            input_schema={
                "description": _p(
                    "string", "The sound to make.", "Heavy rain on a tin roof", True
                ),
                "save_dir": _SAVE_DIR,
                "duration_seconds": _p(
                    "number", "0.5 to 30. Omit to let ElevenLabs choose.", 5
                ),
                "loop": _p("boolean", "Make it loop without a seam.", False),
                "prompt_influence": _p(
                    "number", "0 (varied) to 1 (follows the description).", 0.3
                ),
                "output_format": _FORMAT,
                "file_name": _FILE_NAME,
            },
        ),
        client_op(
            "change_elevenlabs_voice",
            "change_voice",
            description=(
                "Re-speak a recording in another voice, keeping its timing and "
                "emotion. Saves the new audio file."
            ),
            tags=(SPEECH, MAIN),
            parallelizable=False,
            local_paths=("file_path", "save_dir"),
            input_schema={
                "file_path": _AUDIO_FILE,
                "save_dir": _SAVE_DIR,
                "voice_id": _VOICE,
                "model_id": _p(
                    "string", "Voice changer model id. Omit for the default.", ""
                ),
                "remove_background_noise": _p(
                    "boolean", "Clean the recording first.", False
                ),
                "voice_settings": _VOICE_SETTINGS,
                "output_format": _FORMAT,
                "file_name": _FILE_NAME,
            },
        ),
        client_op(
            "isolate_elevenlabs_audio",
            "isolate_audio",
            description=(
                "Remove background noise and music from a recording, leaving the "
                "speech. Saves a clean audio file."
            ),
            tags=(SPEECH, MAIN),
            parallelizable=False,
            local_paths=("file_path", "save_dir"),
            input_schema={
                "file_path": _AUDIO_FILE,
                "save_dir": _SAVE_DIR,
                "file_name": _FILE_NAME,
            },
        ),
    ]


def _music() -> List[Operation]:
    model = _p("string", "Music model id. Omit for the default.", "")
    return [
        client_op(
            "compose_elevenlabs_music",
            "compose_music",
            description=(
                "Compose a song or instrumental from a description, or from a "
                "composition plan, and save the audio file."
            ),
            tags=(MUSIC, MAIN),
            parallelizable=False,
            local_paths=("save_dir",),
            input_schema={
                "save_dir": _SAVE_DIR,
                "prompt": _p(
                    "string",
                    "Style, mood, instruments and use. Give this or composition_plan.",
                    "Upbeat lo-fi hip hop with warm piano for a study video",
                ),
                "composition_plan": _p(
                    "object", "Plan from plan_elevenlabs_music, edited or not.", {}
                ),
                "length_seconds": _p(
                    "number", "3 to 600. Used with prompt; omit to let it choose.", 60
                ),
                "instrumental": _p("boolean", "No vocals. Used with prompt.", True),
                "lyrics": _p("string", "Lyrics to sing.", ""),
                "model_id": model,
                "output_format": _FORMAT,
                "file_name": _FILE_NAME,
            },
        ),
        client_op(
            "plan_elevenlabs_music",
            "plan_music",
            description=(
                "Draft a composition plan (sections, styles, lyrics) without "
                "composing. Edit it, then pass it to compose_elevenlabs_music."
            ),
            tags=(MUSIC,),
            input_schema={
                "prompt": _p(
                    "string", "The music wanted.", "A calm piano lullaby", True
                ),
                "length_seconds": _p("number", "3 to 600.", 60),
                "source_plan": _p("object", "An existing plan to revise.", {}),
                "model_id": model,
            },
        ),
        client_op(
            "score_elevenlabs_video",
            "score_video",
            description="Compose background music that fits one or more videos.",
            tags=(MUSIC,),
            parallelizable=False,
            local_paths=("video_paths", "save_dir"),
            input_schema={
                "video_paths": _p(
                    "array",
                    "Local video files, joined in this order.",
                    ["C:/Users/me/cut.mp4"],
                    True,
                ),
                "save_dir": _SAVE_DIR,
                "description": _p("string", "The music wanted.", "Tense, building"),
                "tags": _p("array", "Style tags (max 10).", ["cinematic"]),
                "output_format": _p(
                    "string", "codec_samplerate_bitrate.", "mp3_44100_128"
                ),
                "file_name": _FILE_NAME,
            },
        ),
    ]


def _transcripts() -> List[Operation]:
    return [
        client_op(
            "transcribe_elevenlabs_audio",
            "transcribe",
            description=(
                "Transcribe an audio or video file, or a YouTube, TikTok or media "
                "URL. Returns the text and speaker turns; word timings and "
                "subtitle files are saved when save_dir is given."
            ),
            tags=(TRANSCRIPTS, MAIN),
            parallelizable=False,
            local_paths=("file_path", "save_dir"),
            input_schema={
                "file_path": _p(
                    "string",
                    "Local audio or video file. Give this or url.",
                    "C:/Users/me/interview.mp4",
                ),
                "url": _p(
                    "string",
                    "Video page or public media URL. Give this or file_path.",
                    "https://www.youtube.com/watch?v=aqz-KE-bpKQ",
                ),
                "language_code": _p(
                    "string", "Spoken language. Omit to detect it.", "en"
                ),
                "speakers": _p("boolean", "Label who speaks.", True),
                "num_speakers": _p("integer", "Most speakers expected (max 32).", 2),
                "speaker_names": _p(
                    "boolean", "Name the speakers from what they say.", False
                ),
                "keyterms": _p(
                    "array", "Names and terms to spell correctly.", ["CraftBot"]
                ),
                "clean_text": _p(
                    "boolean", "Leave out filler words and false starts.", False
                ),
                "formats": _p(
                    "array",
                    "Extra files to save: srt, txt, docx, pdf, html, segmented_json.",
                    ["srt"],
                ),
                "save_dir": _p(
                    "string",
                    "Folder for the transcript files.",
                    "C:/Users/me/Documents",
                ),
                "model_id": _p(
                    "string", "Transcription model id. Omit for the default.", ""
                ),
            },
        ),
        client_op(
            "get_elevenlabs_transcript",
            "get_transcript",
            description="Read an earlier transcript by its transcription id.",
            tags=(TRANSCRIPTS,),
            local_paths=("save_dir",),
            input_schema={
                "transcription_id": _p(
                    "string", "Transcription id.", "WuU1Fq8ZJcYs2LrLm8Xq", True
                ),
                "save_dir": _p("string", "Folder to save word timings in.", ""),
            },
        ),
        client_op(
            "align_elevenlabs_text",
            "align_text",
            description=(
                "Time a known script against its recording. Saves word and "
                "character timings as JSON."
            ),
            tags=(TRANSCRIPTS,),
            parallelizable=False,
            local_paths=("file_path", "save_dir"),
            input_schema={
                "file_path": _AUDIO_FILE,
                "text": _p("string", "The exact words spoken.", "Welcome back.", True),
                "save_dir": _SAVE_DIR,
            },
        ),
        client_op(
            "delete_elevenlabs_transcript",
            "delete_transcript",
            description="Delete a stored transcript permanently.",
            tags=(TRANSCRIPTS,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "transcription_id": _p(
                    "string", "Transcription id.", "WuU1Fq8ZJcYs2LrLm8Xq", True
                ),
            },
        ),
    ]


def _voices() -> List[Operation]:
    return [
        client_op(
            "list_elevenlabs_voices",
            "list_voices",
            description=(
                "List or search the voices in the user's account, with labels and "
                "preview links."
            ),
            tags=(VOICES, MAIN),
            input_schema={
                "search": _p("string", "Name, description or label.", "narration"),
                "category": _p(
                    "string", "premade, cloned, generated or professional.", "cloned"
                ),
                "voice_type": _p(
                    "string",
                    "personal, community, default, workspace or saved.",
                    "personal",
                ),
                "language": _LANGUAGE,
                "gender": _p("string", "male, female or neutral.", "female"),
                "page_size": _PAGE_SIZE,
                "page_token": _p(
                    "string", "next_page_token from the previous page.", ""
                ),
            },
        ),
        client_op(
            "get_elevenlabs_voice",
            "get_voice",
            description="Get one voice: labels, samples, settings and languages.",
            tags=(VOICES, MAIN),
            input_schema={"voice_id": _VOICE_ID},
        ),
        client_op(
            "search_elevenlabs_voice_library",
            "search_voice_library",
            description=(
                "Search the public ElevenLabs voice library. Add a result to the "
                "account with add_elevenlabs_library_voice before using it."
            ),
            tags=(VOICES, MAIN),
            input_schema={
                "search": _p("string", "Words to look for.", "calm documentary"),
                "language": _LANGUAGE,
                "gender": _p("string", "male, female or neutral.", "male"),
                "age": _p("string", "young, middle_aged or old.", "middle_aged"),
                "accent": _p("string", "Accent.", "british"),
                "use_case": _p(
                    "string",
                    "narrative_story, conversational, social_media, advertisement...",
                    "narrative_story",
                ),
                "category": _p(
                    "string", "professional, famous or high_quality.", "professional"
                ),
                "sort": _p(
                    "string",
                    "trending, created_date, usage_character_count_1y or "
                    "cloned_by_count.",
                    "trending",
                ),
                "page_size": _p("integer", "Results per page (max 100).", 20),
                "page": _p("integer", "Page number, from 0.", 0),
            },
        ),
        client_op(
            "add_elevenlabs_library_voice",
            "add_library_voice",
            description="Add a voice from the public library to the user's account.",
            tags=(VOICES, MAIN),
            parallelizable=False,
            input_schema={
                "public_owner_id": _p(
                    "string",
                    "public_owner_id from the library search.",
                    "63e06b7e7cafdc46be4d2e0b3f045940231ae058",
                    True,
                ),
                "voice_id": _VOICE_ID,
                "name": _p("string", "Name in the user's account.", "Narrator", True),
            },
        ),
        client_op(
            "clone_elevenlabs_voice",
            "clone_voice",
            description=(
                "Clone a voice from recordings. Only with the consent of the "
                "person speaking. Returns the new voice id."
            ),
            tags=(VOICES, MAIN),
            parallelizable=False,
            local_paths=("file_paths",),
            input_schema={
                "name": _p("string", "Name of the new voice.", "My voice", True),
                "file_paths": _p(
                    "array",
                    "Clean recordings of one speaker, 1 to 3 minutes in total.",
                    ["C:/Users/me/sample.mp3"],
                    True,
                ),
                "description": _p("string", "What it sounds like.", "Warm, low"),
                "labels": _LABELS,
                "remove_background_noise": _p(
                    "boolean", "Clean noisy recordings first.", False
                ),
            },
        ),
        client_op(
            "design_elevenlabs_voice",
            "design_voice",
            description=(
                "Design a new voice from a description. Saves several previews "
                "for the user to choose from."
            ),
            tags=(VOICES, MAIN),
            parallelizable=False,
            local_paths=("save_dir",),
            input_schema={
                "description": _p(
                    "string",
                    "Age, gender, accent, tone and pace.",
                    "An old sea captain with a gravelly Scottish accent",
                    True,
                ),
                "save_dir": _SAVE_DIR,
                "preview_text": _p(
                    "string", "Text the previews say (100 to 1000 characters).", ""
                ),
                "model_id": _p(
                    "string", "Voice design model id. Omit for the default.", ""
                ),
                "seed": _p("integer", "Same seed and description give same voice.", 7),
            },
        ),
        client_op(
            "remix_elevenlabs_voice",
            "remix_voice",
            description=(
                "Change an existing voice with an instruction. Saves previews for "
                "the user to choose from; the original voice stays as it is."
            ),
            tags=(VOICES,),
            parallelizable=False,
            local_paths=("save_dir",),
            input_schema={
                "voice_id": _VOICE_ID,
                "change": _p("string", "What to change.", "Make it sound older", True),
                "save_dir": _SAVE_DIR,
                "strength": _p("number", "0 (subtle) to 1 (full edit).", 0.5),
                "preview_text": _p(
                    "string", "Text the previews say (100 to 1000 characters).", ""
                ),
            },
        ),
        client_op(
            "create_elevenlabs_voice_from_preview",
            "create_voice_from_preview",
            description="Save a designed or remixed voice preview to the account.",
            tags=(VOICES,),
            parallelizable=False,
            input_schema={
                "generated_voice_id": _p(
                    "string", "Id of the chosen preview.", "37HceQefKmEi3bGovXjL", True
                ),
                "name": _p("string", "Name of the voice.", "Captain", True),
                "description": _p(
                    "string", "What it sounds like.", "Gravelly Scottish captain", True
                ),
                "labels": _LABELS,
            },
        ),
        client_op(
            "find_similar_elevenlabs_voices",
            "find_similar_voices",
            description="Find library voices that sound like a recording.",
            tags=(VOICES,),
            local_paths=("file_path",),
            input_schema={
                "file_path": _AUDIO_FILE,
                "limit": _p("integer", "Voices to return (max 100).", 10),
                "language": _LANGUAGE,
            },
        ),
        client_op(
            "update_elevenlabs_voice",
            "update_voice",
            description="Rename a voice, change its description or labels, or add samples.",
            tags=(VOICES,),
            parallelizable=False,
            local_paths=("add_file_paths",),
            input_schema={
                "voice_id": _VOICE_ID,
                "name": _p("string", "New name.", "Narrator 2"),
                "description": _p("string", "New description.", ""),
                "labels": _LABELS,
                "add_file_paths": _p(
                    "array", "Recordings to add as samples.", ["C:/Users/me/more.mp3"]
                ),
            },
        ),
        client_op(
            "get_elevenlabs_voice_settings",
            "get_voice_settings",
            description="Get a voice's stored stability, similarity, style and speed.",
            tags=(VOICES,),
            input_schema={"voice_id": _VOICE_ID},
        ),
        client_op(
            "update_elevenlabs_voice_settings",
            "update_voice_settings",
            description="Change a voice's stored settings. Others stay as they are.",
            tags=(VOICES,),
            parallelizable=False,
            input_schema={
                "voice_id": _VOICE_ID,
                "stability": _p("number", "0 (expressive) to 1 (steady).", 0.5),
                "similarity_boost": _p("number", "0 to 1.", 0.75),
                "style": _p("number", "Style exaggeration, 0 to 1.", 0),
                "speed": _p("number", "0.7 to 1.2.", 1.0),
                "use_speaker_boost": _p("boolean", "Closer to the speaker.", True),
            },
        ),
        client_op(
            "delete_elevenlabs_voice",
            "delete_voice",
            description="Delete a voice from the account permanently.",
            tags=(VOICES, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={"voice_id": _VOICE_ID},
        ),
    ]


def _dubbing() -> List[Operation]:
    wait = _p("integer", "Wait up to this many seconds for the result (max 600).", 120)
    language = _p("string", "Language code or language id of the dub.", "es", True)
    return [
        client_op(
            "create_elevenlabs_dub",
            "create_dub",
            description=(
                "Dub an audio or video file, or a media URL, into other languages "
                "in the speakers' own voices. Returns a project id to follow with "
                "get_elevenlabs_dub. Bills credits per minute and language."
            ),
            tags=(DUBBING, MAIN),
            parallelizable=False,
            local_paths=("file_path",),
            input_schema={
                "target_languages": _p(
                    "array", "Language codes to dub into.", ["es", "ja"], True
                ),
                "file_path": _p(
                    "string",
                    "Local audio or video file. Give this or url.",
                    "C:/Users/me/launch.mp4",
                ),
                "url": _p(
                    "string",
                    "Public media URL. Give this or file_path.",
                    "https://cdn.acme.dev/launch.mp4",
                ),
                "source_language": _p(
                    "string", "Language spoken. Omit to detect it.", "en"
                ),
                "lipsync": _p(
                    "boolean", "Match lips in the video. Billed per minute.", False
                ),
                "keyterms": _p("array", "Names to keep correct.", ["CraftBot"]),
                "disable_voice_cloning": _p(
                    "boolean", "Use library voices in place of clones.", False
                ),
                "name": _p("string", "Name of the project.", "Launch video"),
            },
        ),
        client_op(
            "get_elevenlabs_dub",
            "get_dub",
            description="Get a dubbing project and the status of each language.",
            tags=(DUBBING, MAIN),
            input_schema={"project_id": _PROJECT, "wait_seconds": wait},
        ),
        client_op(
            "download_elevenlabs_dub",
            "download_dub",
            description=(
                "Save a finished dub: the audio track, subtitles, and the "
                "lipsynced video when there is one."
            ),
            tags=(DUBBING, MAIN),
            parallelizable=False,
            local_paths=("save_dir",),
            input_schema={
                "project_id": _PROJECT,
                "language": language,
                "save_dir": _SAVE_DIR,
            },
        ),
        client_op(
            "list_elevenlabs_dubs",
            "list_dubs",
            description="List dubbing projects, newest first.",
            tags=(DUBBING,),
            input_schema={
                "status": _p("string", "queued, preparing, ready or failed.", "ready"),
                "page_size": _PAGE_SIZE,
                "cursor": _CURSOR,
            },
        ),
        client_op(
            "add_elevenlabs_dub_language",
            "add_dub_language",
            description="Dub an existing project into one more language.",
            tags=(DUBBING,),
            parallelizable=False,
            input_schema={
                "project_id": _PROJECT,
                "target_language": _p("string", "Language code.", "fr", True),
                "lipsync": _p("boolean", "Match lips in the video.", False),
            },
        ),
        client_op(
            "get_elevenlabs_dub_transcript",
            "get_dub_transcript",
            description=(
                "Read a dub's timed lines: the source, or a language with its "
                "translations."
            ),
            tags=(DUBBING,),
            input_schema={
                "project_id": _PROJECT,
                "language": _p("string", "Language code. Omit for the source.", "es"),
            },
        ),
        client_op(
            "delete_elevenlabs_dub",
            "delete_dub",
            description="Delete a dubbing project, or one language of it, permanently.",
            tags=(DUBBING, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={
                "project_id": _PROJECT,
                "language": _p(
                    "string", "Language to delete. Omit for the whole project.", ""
                ),
            },
        ),
        client_op(
            "create_elevenlabs_lipsync",
            "create_lipsync",
            description=(
                "Re-render lips in a video to match its own audio or a new audio "
                "track. Returns a lipsync id for get_elevenlabs_lipsync."
            ),
            tags=(DUBBING,),
            parallelizable=False,
            local_paths=("video_path", "audio_path"),
            input_schema={
                "video_path": _p(
                    "string",
                    "Local video. Give this or video_url.",
                    "C:/Users/me/a.mp4",
                ),
                "video_url": _p(
                    "string", "Public video URL.", "https://cdn.acme.dev/a.mp4"
                ),
                "audio_path": _p(
                    "string", "Local audio to match.", "C:/Users/me/a.mp3"
                ),
                "audio_url": _p(
                    "string", "Public audio URL.", "https://cdn.acme.dev/a.mp3"
                ),
                "name": _p("string", "Name of the job.", "Spanish launch"),
            },
        ),
        client_op(
            "get_elevenlabs_lipsync",
            "get_lipsync",
            description="Get a lipsync job, and save the video once it is done.",
            tags=(DUBBING,),
            local_paths=("save_dir",),
            input_schema={
                "lipsync_id": _p("string", "Lipsync id.", "lipsync_4hq8", True),
                "save_dir": _p(
                    "string", "Folder to save the video in.", "C:/Users/me/Videos"
                ),
                "wait_seconds": wait,
            },
        ),
        client_op(
            "delete_elevenlabs_lipsync",
            "delete_lipsync",
            description="Delete a lipsync job and its video permanently.",
            tags=(DUBBING,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "lipsync_id": _p("string", "Lipsync id.", "lipsync_4hq8", True)
            },
        ),
    ]


def _history() -> List[Operation]:
    item = _p("string", "History item id.", "VW7YKqPnjY4h39yTbx2L", True)
    return [
        client_op(
            "list_elevenlabs_history",
            "list_history",
            description=(
                "List or search generated speech, newest first. Music and sound "
                "effects are not kept in the history."
            ),
            tags=(HISTORY, MAIN),
            input_schema={
                "search": _p("string", "Words in the text.", "welcome"),
                "voice_id": _p("string", "Only this voice.", "JBFqnCBsd6RMkjVDRZzb"),
                "source": _p("string", "TTS or STS (voice changer).", "TTS"),
                "page_size": _p("integer", "Results per page (max 1000).", 30),
                "after_id": _p(
                    "string", "last_history_item_id from the previous page.", ""
                ),
            },
        ),
        client_op(
            "get_elevenlabs_history_item",
            "get_history_item",
            description="Get one generated item: text, voice, model and settings.",
            tags=(HISTORY,),
            input_schema={"history_item_id": item},
        ),
        client_op(
            "download_elevenlabs_history",
            "download_history",
            description="Save generated audio again. Several items arrive as a zip.",
            tags=(HISTORY,),
            parallelizable=False,
            local_paths=("save_dir",),
            input_schema={
                "history_item_ids": _p(
                    "array", "History item ids.", ["VW7YKqPnjY4h39yTbx2L"], True
                ),
                "save_dir": _SAVE_DIR,
            },
        ),
        client_op(
            "delete_elevenlabs_history_item",
            "delete_history_item",
            description="Delete a generated item from the history permanently.",
            tags=(HISTORY,),
            parallelizable=False,
            destructive=True,
            input_schema={"history_item_id": item},
        ),
    ]


def _dictionaries() -> List[Operation]:
    dictionary = _p("string", "Dictionary id.", "5xM3yVvZQKV0EfqQpLrJ", True)
    return [
        client_op(
            "list_elevenlabs_dictionaries",
            "list_dictionaries",
            description="List pronunciation dictionaries.",
            tags=(DICTIONARIES,),
            input_schema={"page_size": _PAGE_SIZE, "cursor": _CURSOR},
        ),
        client_op(
            "get_elevenlabs_dictionary",
            "get_dictionary",
            description="Get a pronunciation dictionary with its rules.",
            tags=(DICTIONARIES,),
            input_schema={"dictionary_id": dictionary},
        ),
        client_op(
            "create_elevenlabs_dictionary",
            "create_dictionary",
            description=(
                "Create a pronunciation dictionary. Pass its id as dictionary_ids "
                "when generating speech."
            ),
            tags=(DICTIONARIES,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Product names", True),
                "rules": _RULES,
                "description": _p("string", "What it is for.", ""),
            },
        ),
        client_op(
            "add_elevenlabs_dictionary_rules",
            "add_dictionary_rules",
            description="Add rules. A rule for the same word replaces the old one.",
            tags=(DICTIONARIES,),
            parallelizable=False,
            input_schema={"dictionary_id": dictionary, "rules": _RULES},
        ),
        client_op(
            "remove_elevenlabs_dictionary_rules",
            "remove_dictionary_rules",
            description="Remove the rules for the given words.",
            tags=(DICTIONARIES,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "dictionary_id": dictionary,
                "words": _p("array", "Words whose rules to remove.", ["SQL"], True),
            },
        ),
        client_op(
            "update_elevenlabs_dictionary",
            "update_dictionary",
            description="Rename or archive a pronunciation dictionary.",
            tags=(DICTIONARIES,),
            parallelizable=False,
            input_schema={
                "dictionary_id": dictionary,
                "name": _p("string", "New name.", "Brand names"),
                "archived": _p("boolean", "true archives it, false restores it.", True),
            },
        ),
    ]


def _agents() -> List[Operation]:
    return [
        client_op(
            "list_elevenlabs_agents",
            "list_agents",
            description="List the user's voice agents.",
            tags=(AGENTS, MAIN),
            input_schema={
                "search": _p("string", "Part of the name.", "support"),
                "page_size": _PAGE_SIZE,
                "cursor": _CURSOR,
            },
        ),
        client_op(
            "get_elevenlabs_agent",
            "get_agent",
            description="Get a voice agent's full configuration.",
            tags=(AGENTS,),
            input_schema={"agent_id": _AGENT_ID},
        ),
        client_op(
            "create_elevenlabs_agent",
            "create_agent",
            description="Create a voice agent that can talk to people.",
            tags=(AGENTS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Agent name.", "Front desk", True),
                "system_prompt": _p(
                    "string",
                    "Who it is, what it does and its limits.",
                    "You are the front desk of a dental clinic. Book appointments.",
                    True,
                ),
                **_AGENT_FIELDS,
            },
        ),
        client_op(
            "update_elevenlabs_agent",
            "update_agent",
            description="Change a voice agent. Only the given fields change.",
            tags=(AGENTS,),
            parallelizable=False,
            input_schema={
                "agent_id": _AGENT_ID,
                "name": _p("string", "New name.", "Front desk"),
                "system_prompt": _p("string", "New system prompt.", ""),
                **_AGENT_FIELDS,
            },
        ),
        client_op(
            "duplicate_elevenlabs_agent",
            "duplicate_agent",
            description="Copy a voice agent.",
            tags=(AGENTS,),
            parallelizable=False,
            input_schema={
                "agent_id": _AGENT_ID,
                "name": _p("string", "Name of the copy.", "Front desk (test)"),
            },
        ),
        client_op(
            "delete_elevenlabs_agent",
            "delete_agent",
            description="Delete a voice agent permanently.",
            tags=(AGENTS,),
            parallelizable=False,
            destructive=True,
            input_schema={"agent_id": _AGENT_ID},
        ),
        client_op(
            "list_elevenlabs_phone_numbers",
            "list_phone_numbers",
            description="List the phone numbers voice agents can use.",
            tags=(AGENTS,),
            input_schema={},
        ),
        client_op(
            "start_elevenlabs_agent_call",
            "start_agent_call",
            description=(
                "Phone someone now and let a voice agent talk to them. Confirm the "
                "number and purpose with the user first."
            ),
            tags=(AGENTS,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "agent_id": _AGENT_ID,
                "to_number": _p(
                    "string", "Number to call, in E.164 form.", "+14155550123", True
                ),
                "phone_number_id": _p(
                    "string",
                    "Number to call from. Omit to use the agent's own number.",
                    "phnum_01jz5m",
                ),
                "variables": _p(
                    "object",
                    "Values for the {{variables}} in the agent's prompt.",
                    {"customer_name": "Ada"},
                ),
                "first_message": _p("string", "Opening line for this call.", ""),
            },
        ),
    ]


def _conversations() -> List[Operation]:
    return [
        client_op(
            "list_elevenlabs_conversations",
            "list_conversations",
            description=(
                "List voice agent conversations with summary, outcome and duration, "
                "newest first."
            ),
            tags=(CONVERSATIONS, MAIN),
            input_schema={
                "agent_id": _p("string", "Only this agent.", "agent_01jz5m8k"),
                "search": _p("string", "Words said in the conversation.", "refund"),
                "call_successful": _p(
                    "string", "success, failure or unknown.", "failure"
                ),
                "after_unix": _p(
                    "integer", "Started after (Unix seconds).", 1764547200
                ),
                "before_unix": _p(
                    "integer", "Started before (Unix seconds).", 1767225600
                ),
                "page_size": _PAGE_SIZE,
                "cursor": _CURSOR,
            },
        ),
        client_op(
            "get_elevenlabs_conversation",
            "get_conversation",
            description="Read a conversation: transcript, summary, outcome and cost.",
            tags=(CONVERSATIONS,),
            input_schema={"conversation_id": _CONVERSATION},
        ),
        client_op(
            "search_elevenlabs_conversations",
            "search_conversations",
            description="Find the exact messages that mention something.",
            tags=(CONVERSATIONS,),
            input_schema={
                "query": _p("string", "Words to find.", "cancel my order", True),
                "agent_id": _p("string", "Only this agent.", "agent_01jz5m8k"),
                "page_size": _p("integer", "Results per page (max 50).", 20),
                "cursor": _CURSOR,
            },
        ),
        client_op(
            "download_elevenlabs_conversation_audio",
            "download_conversation_audio",
            description="Save the recording of a conversation.",
            tags=(CONVERSATIONS,),
            parallelizable=False,
            local_paths=("save_dir",),
            input_schema={"conversation_id": _CONVERSATION, "save_dir": _SAVE_DIR},
        ),
        client_op(
            "delete_elevenlabs_conversation",
            "delete_conversation",
            description="Delete a conversation and its recording permanently.",
            tags=(CONVERSATIONS,),
            parallelizable=False,
            destructive=True,
            input_schema={"conversation_id": _CONVERSATION},
        ),
    ]


def _knowledge() -> List[Operation]:
    document = _p("string", "Knowledge document id.", "9kQ2mZxT4uVbYcWd", True)
    return [
        client_op(
            "list_elevenlabs_knowledge",
            "list_knowledge",
            description="List the documents voice agents can use.",
            tags=(KNOWLEDGE,),
            input_schema={
                "search": _p("string", "Start of the document name.", "Price"),
                "page_size": _PAGE_SIZE,
                "cursor": _CURSOR,
            },
        ),
        client_op(
            "add_elevenlabs_knowledge",
            "add_knowledge",
            description=(
                "Add a knowledge document from text, a web page or a file, and "
                "give it to an agent when agent_id is set."
            ),
            tags=(KNOWLEDGE,),
            parallelizable=False,
            local_paths=("file_path",),
            input_schema={
                "name": _p("string", "Document name.", "Price list"),
                "text": _p("string", "Text content.", ""),
                "url": _p("string", "Web page to read.", "https://acme.dev/pricing"),
                "file_path": _p(
                    "string", "Local file: pdf, docx, txt, html, epub, md.", ""
                ),
                "agent_id": _p("string", "Agent to give it to.", "agent_01jz5m8k"),
            },
        ),
        client_op(
            "get_elevenlabs_knowledge",
            "get_knowledge",
            description="Read a knowledge document and its content.",
            tags=(KNOWLEDGE,),
            input_schema={"document_id": document},
        ),
        client_op(
            "delete_elevenlabs_knowledge",
            "delete_knowledge",
            description=(
                "Delete a knowledge document permanently. ElevenLabs refuses while "
                "an agent uses it, unless force is true."
            ),
            tags=(KNOWLEDGE,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "document_id": document,
                "force": _p("boolean", "Also remove it from agents.", False),
            },
        ),
    ]


def _account() -> List[Operation]:
    return [
        client_op(
            "get_elevenlabs_account",
            "get_account",
            description="Get the plan, credits left, reset date and voice slots.",
            tags=(ACCOUNT, MAIN),
            input_schema={},
        ),
        client_op(
            "list_elevenlabs_models",
            "list_models",
            description=(
                "List speech models with their languages, character limit and "
                "credit cost."
            ),
            tags=(ACCOUNT, MAIN),
            input_schema={},
        ),
        client_op(
            "get_elevenlabs_usage",
            "get_usage",
            description="Get credits used per day.",
            tags=(ACCOUNT,),
            input_schema={
                "days": _p("integer", "Days back from now (max 365).", 30),
                "group_by": _p(
                    "string",
                    "product_type (default), model, voice_id, user_id or "
                    "request_source.",
                    "product_type",
                ),
            },
        ),
    ]


def build_operations() -> List[Operation]:
    return [
        *_speech(),
        *_music(),
        *_transcripts(),
        *_voices(),
        *_dubbing(),
        *_history(),
        *_dictionaries(),
        *_agents(),
        *_conversations(),
        *_knowledge(),
        *_account(),
    ]
