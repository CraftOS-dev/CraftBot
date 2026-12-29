"""ElevenLabs client: speech, voices, music, transcripts, dubbing, agents.

One account = one ElevenLabs API key (``xi-api-key``). Every method returns
the package envelope: ``{ok, result}`` or ``{error, details}``.

Generated audio never travels through the agent: each generation streams to
a file in the folder the caller names and the result carries its path, size
and the request, history and cost headers ElevenLabs sent with it.

A 429 (concurrency or rate limit) means ElevenLabs did not run the request,
so it is retried for every method. A 5xx is retried for reads only: a lost
response to a write may hide a finished, billed generation.
"""

from __future__ import annotations

import base64
import binascii
import json as jsonlib
import mimetypes
import os
import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote, unquote, urlparse

import httpx

from ... import BasePlatformClient, IntegrationSpec, load_config, register_client
from ...helpers import Result
from ...logger import get_logger

logger = get_logger(__name__)

API = "https://api.elevenlabs.io"
CONFIG_FILE = "elevenlabs_config.json"

READ_TIMEOUT = 60.0
GENERATE_TIMEOUT = 600.0  # long texts and songs stream for minutes
MAX_WAIT = 600  # ceiling for the wait_seconds inputs
_ATTEMPTS = 4

_DEFAULTS = jsonlib.loads(
    (Path(__file__).parent / "defaults.json").read_text(encoding="utf-8")
)

_AUDIO_SUFFIX = {
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/wave": ".wav",
    "audio/opus": ".opus",
    "audio/ogg": ".ogg",
    "audio/flac": ".flac",
    "audio/x-flac": ".flac",
    "audio/basic": ".ulaw",
    "audio/pcm": ".pcm",
    "video/mp4": ".mp4",
    "text/vtt": ".vtt",
    "application/zip": ".zip",
}
_UNSAFE_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')

# Outbound calls go through the telephony provider of the agent's number.
_CALL_PATHS = {
    "twilio": "/v1/convai/twilio/outbound-call",
    "sip_trunk": "/v1/convai/sip-trunk/outbound-call",
    "exotel": "/v1/convai/exotel/outbound-call",
}


@dataclass
class ElevenLabsCredential:
    api_key: str = ""
    user_id: str = ""
    workspace_id: str = ""
    email: str = ""
    name: str = ""
    # sha256 prefix of the key: the identity when the key may not read the user.
    fingerprint: str = ""


@dataclass
class ElevenLabsConfig:
    """Post-connect settings."""

    default_voice: str = ""
    speech_model: str = ""
    transcription_model: str = ""


ELEVENLABS = IntegrationSpec(
    name="elevenlabs",
    platform_id="elevenlabs",
    cred_class=ElevenLabsCredential,
    cred_file="elevenlabs.json",
)


# ── helpers ─────────────────────────────────────────────────────────────


def ok(result: Any) -> Result:
    return {"ok": True, "result": result}


def fail(message: str, details: Any = None) -> Result:
    return {"error": message, "details": details}


def clean(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Drop what the caller did not set, so ElevenLabs' defaults apply."""
    return {k: v for k, v in payload.items() if v is not None and v != ""}


def compact(value: Any) -> Any:
    """Response without null and empty members: they carry no information and
    cost the agent tokens."""
    if isinstance(value, dict):
        out = {k: compact(v) for k, v in value.items()}
        return {k: v for k, v in out.items() if v is not None and v != {} and v != []}
    if isinstance(value, list):
        return [compact(v) for v in value]
    return value


def seg(value: Any) -> str:
    """One URL path segment."""
    return quote(str(value).strip(), safe="")


def safe_filename(name: str, fallback: str) -> str:
    cleaned = _UNSAFE_NAME.sub("_", Path(str(name)).name).strip(" .")
    return cleaned or fallback


def claim_path(path: Path) -> Path:
    """Create ``path`` empty, or ``name (1)`` and so on when it is taken, so
    two saves running at once never write the same file."""
    for n in range(10000):
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}") if n else path
        try:
            with open(candidate, "xb"):
                return candidate
        except FileExistsError:
            continue
    raise OSError(f"Too many files named {path.name}")


def slug(text: str, fallback: str) -> str:
    """A short file stem from the first words of a text."""
    words = re.sub(r"[^\w\s-]", "", str(text or ""), flags=re.UNICODE).split()
    return "-".join(words[:6])[:48].strip("-_").lower() or fallback


def suffix_for(output_format: str, content_type: str, url: str = "") -> str:
    """File extension of a generated file: the requested codec, then the
    content type, then the link's own name."""
    codec = (output_format or "").split("_")[0].lower()
    if codec in ("mp3", "wav", "opus", "pcm", "ulaw", "alaw"):
        return f".{codec}"
    ctype = (content_type or "").split(";")[0].strip().lower()
    if ctype in _AUDIO_SUFFIX:
        return _AUDIO_SUFFIX[ctype]
    named = Path(unquote(urlparse(url).path)).suffix if url else ""
    return named or ".mp3"


def describe_error(status: int, body: Any) -> str:
    """ElevenLabs' own message, with the step that fixes the common causes.

    Errors arrive as ``{"detail": {type, code, message, status}}``, as a
    validation list ``{"detail": [{loc, msg}]}``, or as plain text."""
    detail = body.get("detail") if isinstance(body, dict) else None
    code = ""
    if isinstance(detail, dict):
        code = str(detail.get("status") or detail.get("code") or "")
        message = str(detail.get("message") or code or "").strip()
    elif isinstance(detail, list):
        parts = []
        for item in detail:
            if isinstance(item, dict):
                where = ".".join(
                    str(p) for p in (item.get("loc") or []) if p not in ("body",)
                )
                parts.append(
                    f"{where}: {item.get('msg')}" if where else item.get("msg")
                )
        message = "; ".join(str(p) for p in parts if p)
    else:
        message = str(detail or "").strip()
    message = message or f"ElevenLabs returned HTTP {status}"
    if code == "missing_permissions":
        return (
            f"{message.rstrip('.')}. This API key does not have that permission: "
            "turn it on for the key in ElevenLabs under Developers, API Keys."
        )
    if code == "quota_exceeded":
        return f"{message.rstrip('.')}. The account has no credits left for this."
    if status == 401:
        return (
            f"{message.rstrip('.')}. Reconnect ElevenLabs in Settings with a "
            "valid API key."
        )
    return message


def speaker_turns(words: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Word timings → one entry per speaker turn with its start and end."""
    turns: List[Dict[str, Any]] = []
    for word in words or []:
        speaker = word.get("speaker_id") or ""
        if not turns or turns[-1]["speaker"] != speaker:
            turns.append(
                {
                    "speaker": speaker,
                    "start": word.get("start"),
                    "end": word.get("end"),
                    "text": "",
                }
            )
        turns[-1]["text"] += str(word.get("text") or "")
        if word.get("end") is not None:
            turns[-1]["end"] = word["end"]
    for turn in turns:
        turn["text"] = turn["text"].strip()
    return [t for t in turns if t["text"]]


def lean_voice(voice: Dict[str, Any]) -> Dict[str, Any]:
    keep = (
        "voice_id",
        "public_owner_id",
        "name",
        "category",
        "description",
        "labels",
        "language",
        "locale",
        "accent",
        "gender",
        "age",
        "use_case",
        "descriptive",
        "preview_url",
        "rate",
        "free_users_allowed",
        "is_added_by_user",
    )
    return compact({k: voice.get(k) for k in keep})


@register_client
class ElevenLabsClient(BasePlatformClient):
    spec = ELEVENLABS
    PLATFORM_ID = ELEVENLABS.platform_id

    def __init__(self) -> None:
        super().__init__()
        self._cred: Optional[ElevenLabsCredential] = None

    # ── credential plumbing ──────────────────────────────────────────

    def bind_credential(
        self, credential: Dict[str, Any], persist: Callable[[Dict[str, Any]], None]
    ) -> None:
        known = ElevenLabsCredential.__dataclass_fields__
        self._cred = ElevenLabsCredential(
            **{k: v for k, v in credential.items() if k in known}
        )
        self._persist = persist

    def has_credentials(self) -> bool:
        return self._cred is not None and bool(self._cred.api_key)

    def _load(self) -> ElevenLabsCredential:
        if self._cred is None:
            raise RuntimeError("client used before bind_credential()")
        return self._cred

    def _config(self) -> ElevenLabsConfig:
        return load_config(CONFIG_FILE, ElevenLabsConfig) or ElevenLabsConfig()

    async def connect(self) -> None:
        self._load()
        self._connected = True

    async def send_message(self, recipient: str, text: str, **kwargs) -> Result:
        return fail("ElevenLabs has no messages. Use generate_elevenlabs_speech.")

    # ── transport ────────────────────────────────────────────────────

    def _open(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        """One streamed request; the caller closes the response."""
        client = httpx.Client(timeout=kwargs.pop("timeout"), follow_redirects=True)
        try:
            response = client.send(
                client.build_request(method, url, **kwargs), stream=True
            )
        except Exception:
            client.close()
            raise
        response.extensions["craftbot_client"] = client
        return response

    @staticmethod
    def _close(response: httpx.Response) -> None:
        response.close()
        client = response.extensions.get("craftbot_client")
        if client is not None:
            client.close()

    @staticmethod
    def _pause(response: httpx.Response, attempt: int) -> float:
        try:
            wanted = float(response.headers.get("retry-after") or 0)
        except ValueError:
            wanted = 0.0
        return min(max(wanted, 1.5 * (2**attempt)), 30.0)

    def _call(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json: Any = None,
        data: Optional[Dict[str, Any]] = None,
        files: Optional[List[Tuple[str, Path]]] = None,
        save: Optional[Tuple[str, str, str]] = None,
        timeout: float = READ_TIMEOUT,
    ) -> Result:
        """One API call. ``save=(folder, stem, output_format)`` streams the
        body to a file and returns ``{file, size_bytes, ...}`` instead."""
        retry_5xx = method == "GET"
        for attempt in range(_ATTEMPTS):
            handles: List[Any] = []
            try:
                kwargs: Dict[str, Any] = {
                    "headers": {"xi-api-key": self._load().api_key},
                    "params": clean(params or {}),
                    "timeout": timeout,
                }
                if json is not None:
                    kwargs["json"] = json
                if files:
                    parts = []
                    for field, file_path in files:
                        handle = open(file_path, "rb")
                        handles.append(handle)
                        ctype = (
                            mimetypes.guess_type(file_path.name)[0]
                            or "application/octet-stream"
                        )
                        parts.append((field, (file_path.name, handle, ctype)))
                    kwargs["files"] = parts
                    kwargs["data"] = clean(data or {})
                elif data is not None:
                    # multipart without a file: each field as its own part.
                    kwargs["files"] = [
                        (k, (None, self._field(item)))
                        for k, v in clean(data).items()
                        for item in (v if isinstance(v, list) else [v])
                    ]
                response = self._open(method, f"{API}{path}", **kwargs)
            except httpx.TimeoutException:
                return fail(
                    "ElevenLabs did not answer in time."
                    if method == "GET"
                    else "ElevenLabs did not answer in time. The request may still "
                    "have run: check list_elevenlabs_history before repeating it."
                )
            except Exception as e:
                return fail(f"Could not reach ElevenLabs: {e}")
            finally:
                for handle in handles:
                    handle.close()
            try:
                status = response.status_code
                again = status == 429 or (retry_5xx and status >= 500)
                if again and attempt < _ATTEMPTS - 1:
                    pause = self._pause(response, attempt)
                    logger.info(f"[ELEVENLABS] {status}, retrying in {pause:.0f}s")
                    time.sleep(pause)
                    continue
                if status >= 400:
                    response.read()
                    try:
                        body: Any = response.json()
                    except ValueError:
                        body = response.text[:500]
                    return fail(describe_error(status, body), body)
                if save is not None:
                    return self._save_stream(response, *save)
                response.read()
                if not response.content:
                    return ok({})
                try:
                    return ok(response.json())
                except ValueError:
                    return ok(response.text)
            except httpx.TimeoutException:
                return fail(
                    "The ElevenLabs download stopped before it was complete. "
                    "Check list_elevenlabs_history before generating again."
                )
            except OSError as e:
                return fail(f"Could not save the file: {e}")
            finally:
                self._close(response)
        return fail("ElevenLabs is busy. Try again in a minute.")

    @staticmethod
    def _field(value: Any) -> str:
        if isinstance(value, bool):
            return "true" if value else "false"
        return str(value)

    @staticmethod
    def _save_stream(
        response: httpx.Response, folder: str, stem: str, output_format: str
    ) -> Result:
        target = Path(folder).expanduser()
        target.mkdir(parents=True, exist_ok=True)
        headers = response.headers
        suffix = suffix_for(
            output_format, headers.get("content-type", ""), str(response.url)
        )
        name = safe_filename(stem, "elevenlabs")
        if not name.lower().endswith(suffix):
            name += suffix
        partial = target / f"{name}.{uuid.uuid4().hex[:8]}.part"
        written = 0
        try:
            with open(partial, "wb") as f:
                for chunk in response.iter_bytes():
                    f.write(chunk)
                    written += len(chunk)
            if not written:
                return fail("ElevenLabs returned an empty file.")
            dest = claim_path(target / name)
            os.replace(partial, dest)
        finally:
            partial.unlink(missing_ok=True)
        meta = {
            "request_id": headers.get("request-id"),
            "history_item_id": headers.get("history-item-id"),
            "credits": headers.get("character-cost"),
            "song_id": headers.get("song-id"),
        }
        return ok({"file": str(dest), "size_bytes": written, **clean(meta)})

    def _fetch_signed(self, url: str, folder: str, stem: str) -> Result:
        """Download a signed result link (no API key is sent to it)."""
        try:
            response = self._open("GET", url, timeout=GENERATE_TIMEOUT)
        except Exception as e:
            return fail(f"Could not download the file: {e}")
        try:
            if response.status_code >= 400:
                return fail(f"The download link failed ({response.status_code}).")
            return self._save_stream(response, folder, stem, "")
        except (OSError, httpx.HTTPError) as e:
            return fail(f"Could not save the file: {e}")
        finally:
            self._close(response)

    # ── shared inputs ────────────────────────────────────────────────

    @staticmethod
    def _local_file(path: str) -> Path:
        file_path = Path(str(path or "")).expanduser()
        if not file_path.is_file():
            raise ValueError(f"File not found: {path}")
        return file_path

    @staticmethod
    def _folder(save_dir: str) -> str:
        if not str(save_dir or "").strip():
            raise ValueError("save_dir is required: the folder to save the file in.")
        return str(save_dir)

    def _voice(self, voice_id: Optional[str]) -> str:
        """The given voice, the default from Settings, or the account's first
        voice."""
        chosen = (voice_id or self._config().default_voice or "").strip()
        if chosen:
            return chosen
        found = self._call("GET", "/v2/voices", params={"page_size": 1})
        if "error" in found:
            raise ValueError(
                f"No voice was given and the voices could not be read: {found['error']}"
            )
        voices = found["result"].get("voices") or []
        if not voices:
            raise ValueError(
                "This account has no voices. Add one from the voice library with "
                "add_elevenlabs_library_voice."
            )
        return voices[0]["voice_id"]

    def _speech_model(self, model_id: Optional[str]) -> Optional[str]:
        return (model_id or self._config().speech_model or "").strip() or None

    @staticmethod
    def _dictionaries(dictionary_ids: Optional[List[str]]) -> Optional[List[Any]]:
        if not dictionary_ids:
            return None
        return [{"pronunciation_dictionary_id": d} for d in dictionary_ids]

    # ── speech ───────────────────────────────────────────────────────

    def generate_speech(
        self,
        text: str,
        save_dir: str,
        voice_id: Optional[str] = None,
        model_id: Optional[str] = None,
        output_format: str = "mp3_44100_128",
        language_code: Optional[str] = None,
        voice_settings: Optional[Dict[str, Any]] = None,
        dictionary_ids: Optional[List[str]] = None,
        previous_text: Optional[str] = None,
        next_text: Optional[str] = None,
        seed: Optional[int] = None,
        with_timestamps: bool = False,
        file_name: Optional[str] = None,
    ) -> Result:
        folder = self._folder(save_dir)
        voice = self._voice(voice_id)
        stem = file_name or slug(text, "speech")
        body = clean(
            {
                "text": text,
                "model_id": self._speech_model(model_id),
                "language_code": language_code,
                "voice_settings": voice_settings,
                "pronunciation_dictionary_locators": self._dictionaries(dictionary_ids),
                "previous_text": previous_text,
                "next_text": next_text,
                "seed": seed,
            }
        )
        path = f"/v1/text-to-speech/{seg(voice)}"
        params = {"output_format": output_format}
        if not with_timestamps:
            result = self._call(
                "POST",
                path,
                params=params,
                json=body,
                save=(folder, stem, output_format),
                timeout=GENERATE_TIMEOUT,
            )
            if "error" not in result:
                result["result"]["voice_id"] = voice
            return result
        result = self._call(
            "POST",
            f"{path}/with-timestamps",
            params=params,
            json=body,
            timeout=GENERATE_TIMEOUT,
        )
        if "error" in result:
            return result
        saved = self._save_base64(
            result["result"].get("audio_base64"), folder, stem, output_format
        )
        alignment = result["result"].get("alignment") or {}
        timing = Path(saved).with_suffix(".timestamps.json")
        timing.write_text(
            jsonlib.dumps(alignment, ensure_ascii=False), encoding="utf-8"
        )
        ends = alignment.get("character_end_times_seconds") or [0]
        return ok(
            {
                "file": saved,
                "timestamps_file": str(timing),
                "duration_seconds": ends[-1],
                "voice_id": voice,
            }
        )

    @staticmethod
    def _save_base64(audio: Any, folder: str, stem: str, output_format: str) -> str:
        try:
            raw = base64.b64decode(audio or "", validate=False)
        except (binascii.Error, ValueError, TypeError):
            raw = b""
        if not raw:
            raise ValueError("ElevenLabs returned no audio.")
        target = Path(folder).expanduser()
        target.mkdir(parents=True, exist_ok=True)
        name = safe_filename(stem, "elevenlabs")
        dest = claim_path(target / f"{name}{suffix_for(output_format, 'audio/mpeg')}")
        dest.write_bytes(raw)
        return str(dest)

    def generate_dialogue(
        self,
        lines: List[Dict[str, Any]],
        save_dir: str,
        model_id: Optional[str] = None,
        output_format: str = "mp3_44100_128",
        language_code: Optional[str] = None,
        stability: Optional[float] = None,
        dictionary_ids: Optional[List[str]] = None,
        seed: Optional[int] = None,
        file_name: Optional[str] = None,
    ) -> Result:
        folder = self._folder(save_dir)
        inputs = []
        for n, line in enumerate(lines or [], 1):
            if not line.get("text") or not line.get("voice_id"):
                return fail(f"Line {n} needs both text and voice_id.")
            inputs.append({"text": line["text"], "voice_id": line["voice_id"]})
        if not inputs:
            return fail("lines is required: [{text, voice_id}, ...].")
        return self._call(
            "POST",
            "/v1/text-to-dialogue",
            params={"output_format": output_format},
            json=clean(
                {
                    "inputs": inputs,
                    "model_id": model_id,
                    "language_code": language_code,
                    "settings": None if stability is None else {"stability": stability},
                    "pronunciation_dictionary_locators": self._dictionaries(
                        dictionary_ids
                    ),
                    "seed": seed,
                }
            ),
            save=(
                folder,
                file_name or slug(inputs[0]["text"], "dialogue"),
                output_format,
            ),
            timeout=GENERATE_TIMEOUT,
        )

    def generate_sound_effect(
        self,
        description: str,
        save_dir: str,
        duration_seconds: Optional[float] = None,
        loop: Optional[bool] = None,
        prompt_influence: Optional[float] = None,
        output_format: str = "mp3_44100_128",
        file_name: Optional[str] = None,
    ) -> Result:
        return self._call(
            "POST",
            "/v1/sound-generation",
            params={"output_format": output_format},
            json=clean(
                {
                    "text": description,
                    "duration_seconds": duration_seconds,
                    "loop": loop,
                    "prompt_influence": prompt_influence,
                }
            ),
            save=(
                self._folder(save_dir),
                file_name or slug(description, "sound-effect"),
                output_format,
            ),
            timeout=GENERATE_TIMEOUT,
        )

    def change_voice(
        self,
        file_path: str,
        save_dir: str,
        voice_id: Optional[str] = None,
        model_id: Optional[str] = None,
        remove_background_noise: Optional[bool] = None,
        voice_settings: Optional[Dict[str, Any]] = None,
        output_format: str = "mp3_44100_128",
        file_name: Optional[str] = None,
    ) -> Result:
        source = self._local_file(file_path)
        folder = self._folder(save_dir)
        voice = self._voice(voice_id)
        result = self._call(
            "POST",
            f"/v1/voice-changer/{seg(voice)}",
            params={"output_format": output_format},
            data={
                "model_id": model_id,
                "remove_background_noise": remove_background_noise,
                "voice_settings": jsonlib.dumps(voice_settings)
                if voice_settings
                else None,
            },
            files=[("audio", source)],
            save=(folder, file_name or f"{source.stem}-new-voice", output_format),
            timeout=GENERATE_TIMEOUT,
        )
        if "error" not in result:
            result["result"]["voice_id"] = voice
        return result

    def isolate_audio(
        self, file_path: str, save_dir: str, file_name: Optional[str] = None
    ) -> Result:
        source = self._local_file(file_path)
        return self._call(
            "POST",
            "/v1/audio-isolation",
            files=[("audio", source)],
            save=(
                self._folder(save_dir),
                file_name or f"{source.stem}-clean",
                "mp3",
            ),
            timeout=GENERATE_TIMEOUT,
        )

    # ── music ────────────────────────────────────────────────────────

    def compose_music(
        self,
        save_dir: str,
        prompt: Optional[str] = None,
        composition_plan: Optional[Dict[str, Any]] = None,
        length_seconds: Optional[float] = None,
        instrumental: Optional[bool] = None,
        lyrics: Optional[str] = None,
        model_id: Optional[str] = None,
        output_format: str = "mp3_44100_128",
        file_name: Optional[str] = None,
    ) -> Result:
        if bool(prompt) == bool(composition_plan):
            return fail("Give either prompt or composition_plan.")
        length_ms = None
        if prompt and length_seconds:
            length_ms = int(float(length_seconds) * 1000)
        return self._call(
            "POST",
            "/v1/music",
            params={"output_format": output_format},
            json=clean(
                {
                    "prompt": prompt,
                    "composition_plan": composition_plan,
                    "music_length_ms": length_ms,
                    # Both apply to a prompt only.
                    "force_instrumental": instrumental if prompt else None,
                    "lyrics_text": lyrics,
                    "model_id": model_id,
                }
            ),
            save=(
                self._folder(save_dir),
                file_name or slug(prompt or "", "music"),
                output_format,
            ),
            timeout=GENERATE_TIMEOUT,
        )

    def plan_music(
        self,
        prompt: str,
        length_seconds: Optional[float] = None,
        source_plan: Optional[Dict[str, Any]] = None,
        model_id: Optional[str] = None,
    ) -> Result:
        return self._call(
            "POST",
            "/v1/music/plan",
            json=clean(
                {
                    "prompt": prompt,
                    "music_length_ms": int(float(length_seconds) * 1000)
                    if length_seconds
                    else None,
                    "source_composition_plan": source_plan,
                    "model_id": model_id,
                }
            ),
            timeout=GENERATE_TIMEOUT,
        )

    def score_video(
        self,
        video_paths: List[str],
        save_dir: str,
        description: Optional[str] = None,
        tags: Optional[List[str]] = None,
        output_format: str = "mp3_44100_128",
        file_name: Optional[str] = None,
    ) -> Result:
        videos = [self._local_file(p) for p in video_paths or []]
        if not videos:
            return fail("video_paths is required.")
        return self._call(
            "POST",
            "/v1/music/video-to-music",
            params={"output_format": output_format},
            data={"description": description, "tags": tags or None},
            files=[("videos", v) for v in videos],
            save=(
                self._folder(save_dir),
                file_name or f"{videos[0].stem}-music",
                output_format,
            ),
            timeout=GENERATE_TIMEOUT,
        )

    # ── transcripts ──────────────────────────────────────────────────

    def transcribe(
        self,
        file_path: Optional[str] = None,
        url: Optional[str] = None,
        language_code: Optional[str] = None,
        speakers: Optional[bool] = None,
        num_speakers: Optional[int] = None,
        speaker_names: Optional[bool] = None,
        keyterms: Optional[List[str]] = None,
        clean_text: Optional[bool] = None,
        formats: Optional[List[str]] = None,
        save_dir: Optional[str] = None,
        model_id: Optional[str] = None,
    ) -> Result:
        if bool(file_path) == bool(url):
            return fail("Give either file_path or url.")
        source = self._local_file(file_path) if file_path else None
        if formats and not save_dir:
            return fail("save_dir is required to export the transcript as files.")
        diarize = bool(speakers or num_speakers or speaker_names) or None
        model = (
            model_id
            or self._config().transcription_model
            or _DEFAULTS["transcription_model"]
        )
        result = self._call(
            "POST",
            "/v1/speech-to-text",
            data={
                "model_id": model,
                "source_url": url,
                "language_code": language_code,
                "diarize": diarize,
                "num_speakers": num_speakers,
                "infer_speaker_names": speaker_names,
                "keyterms": keyterms or None,
                "no_verbatim": clean_text,
                "additional_formats": jsonlib.dumps([{"format": f} for f in formats])
                if formats
                else None,
            },
            files=[("file", source)] if source else None,
            timeout=GENERATE_TIMEOUT,
        )
        if "error" in result:
            return result
        stem = source.stem if source else "transcript"
        return self._shape_transcript(result["result"], save_dir, stem)

    def _shape_transcript(
        self, body: Dict[str, Any], save_dir: Optional[str], stem: str
    ) -> Result:
        """Text and speaker turns for the agent; word timings and the export
        formats go to files, since they are too long to read inline."""
        channels = body.get("transcripts") or [body]
        turns: List[Dict[str, Any]] = []
        for channel in channels:
            words = channel.get("words") or []
            if any(w.get("speaker_id") for w in words):
                turns.extend(speaker_turns(words))
        out = {
            "transcription_id": body.get("transcription_id"),
            "language": channels[0].get("language_code"),
            "duration_seconds": body.get("audio_duration_secs"),
            "text": "\n\n".join(str(c.get("text") or "") for c in channels),
            "speaker_turns": turns,
            "entities": body.get("entities"),
        }
        if save_dir:
            folder = Path(self._folder(save_dir)).expanduser()
            folder.mkdir(parents=True, exist_ok=True)
            files = []
            full = claim_path(folder / f"{safe_filename(stem, 'transcript')}.json")
            slim = {k: v for k, v in body.items() if k != "additional_formats"}
            full.write_text(jsonlib.dumps(slim, ensure_ascii=False), encoding="utf-8")
            files.append(str(full))
            for channel in channels:
                for export in channel.get("additional_formats") or []:
                    if not export or export.get("content") is None:
                        continue
                    ext = str(export.get("file_extension") or "txt").lstrip(".")
                    content = export["content"]
                    raw = (
                        base64.b64decode(content)
                        if export.get("is_base64_encoded")
                        else str(content).encode("utf-8")
                    )
                    dest = claim_path(
                        folder / f"{safe_filename(stem, 'transcript')}.{ext}"
                    )
                    dest.write_bytes(raw)
                    files.append(str(dest))
            out["files"] = files
        return ok(compact(out))

    def get_transcript(
        self, transcription_id: str, save_dir: Optional[str] = None
    ) -> Result:
        result = self._call(
            "GET", f"/v1/speech-to-text/transcripts/{seg(transcription_id)}"
        )
        if "error" in result:
            return result
        return self._shape_transcript(result["result"], save_dir, "transcript")

    def delete_transcript(self, transcription_id: str) -> Result:
        result = self._call(
            "DELETE", f"/v1/speech-to-text/transcripts/{seg(transcription_id)}"
        )
        return result if "error" in result else ok({"deleted": transcription_id})

    def align_text(self, file_path: str, text: str, save_dir: str) -> Result:
        source = self._local_file(file_path)
        folder = Path(self._folder(save_dir)).expanduser()
        result = self._call(
            "POST",
            "/v1/forced-alignment",
            data={"text": text},
            files=[("file", source)],
            timeout=GENERATE_TIMEOUT,
        )
        if "error" in result:
            return result
        folder.mkdir(parents=True, exist_ok=True)
        dest = claim_path(folder / f"{source.stem}.alignment.json")
        dest.write_text(
            jsonlib.dumps(result["result"], ensure_ascii=False), encoding="utf-8"
        )
        words = result["result"].get("words") or []
        return ok(
            {
                "file": str(dest),
                "words": len(words),
                "loss": result["result"].get("loss"),
                "first_words": words[:10],
            }
        )

    # ── voices ───────────────────────────────────────────────────────

    def list_voices(
        self,
        search: Optional[str] = None,
        category: Optional[str] = None,
        voice_type: Optional[str] = None,
        language: Optional[str] = None,
        gender: Optional[str] = None,
        page_size: int = 30,
        page_token: Optional[str] = None,
    ) -> Result:
        result = self._call(
            "GET",
            "/v2/voices",
            params={
                "search": search,
                "category": category,
                "voice_type": voice_type,
                "language": language,
                "gender": gender,
                "page_size": min(max(int(page_size), 1), 100),
                "next_page_token": page_token,
            },
        )
        if "error" in result:
            return result
        body = result["result"]
        return ok(
            clean(
                {
                    "voices": [lean_voice(v) for v in body.get("voices") or []],
                    "total_count": body.get("total_count"),
                    "next_page_token": body.get("next_page_token"),
                }
            )
        )

    def get_voice(self, voice_id: str) -> Result:
        result = self._call("GET", f"/v1/voices/{seg(voice_id)}")
        return result if "error" in result else ok(compact(result["result"]))

    def search_voice_library(
        self,
        search: Optional[str] = None,
        language: Optional[str] = None,
        gender: Optional[str] = None,
        age: Optional[str] = None,
        accent: Optional[str] = None,
        use_case: Optional[str] = None,
        category: Optional[str] = None,
        sort: Optional[str] = None,
        page_size: int = 20,
        page: Optional[int] = None,
    ) -> Result:
        result = self._call(
            "GET",
            "/v1/shared-voices",
            params={
                "search": search,
                "language": language,
                "gender": gender,
                "age": age,
                "accent": accent,
                "use_cases": use_case,
                "category": category,
                "sort": sort,
                "page_size": min(max(int(page_size), 1), 100),
                "page": page,
            },
        )
        if "error" in result:
            return result
        body = result["result"]
        return ok(
            {
                "voices": [lean_voice(v) for v in body.get("voices") or []],
                "has_more": bool(body.get("has_more")),
            }
        )

    def add_library_voice(
        self, public_owner_id: str, voice_id: str, name: str
    ) -> Result:
        return self._call(
            "POST",
            f"/v1/voices/add/{seg(public_owner_id)}/{seg(voice_id)}",
            json={"new_name": name},
        )

    def clone_voice(
        self,
        name: str,
        file_paths: List[str],
        description: Optional[str] = None,
        labels: Optional[Dict[str, str]] = None,
        remove_background_noise: Optional[bool] = None,
    ) -> Result:
        samples = [self._local_file(p) for p in file_paths or []]
        if not samples:
            return fail("file_paths is required: one or more recordings of the voice.")
        return self._call(
            "POST",
            "/v1/voices/add",
            data={
                "name": name,
                "description": description,
                "labels": jsonlib.dumps(labels) if labels else None,
                "remove_background_noise": remove_background_noise,
            },
            files=[("files", s) for s in samples],
            timeout=GENERATE_TIMEOUT,
        )

    def _shape_previews(self, result: Result, save_dir: str, stem: str) -> Result:
        """Previews arrive as base64: save each one so the user can listen."""
        if "error" in result:
            return result
        body = result["result"]
        previews = []
        for n, preview in enumerate(body.get("previews") or [], 1):
            ctype = preview.get("media_type") or "audio/mpeg"
            file_path = self._save_base64(
                preview.get("audio_base_64"),
                save_dir,
                f"{stem}-{n}",
                suffix_for("", ctype).lstrip("."),
            )
            previews.append(
                clean(
                    {
                        "generated_voice_id": preview.get("generated_voice_id"),
                        "file": file_path,
                        "duration_seconds": preview.get("duration_secs"),
                    }
                )
            )
        return ok(
            {
                "previews": previews,
                "spoken_text": body.get("text"),
                "next_step": "Let the user listen and choose, then save the choice "
                "with create_elevenlabs_voice_from_preview.",
            }
        )

    def design_voice(
        self,
        description: str,
        save_dir: str,
        preview_text: Optional[str] = None,
        model_id: Optional[str] = None,
        seed: Optional[int] = None,
    ) -> Result:
        folder = self._folder(save_dir)
        result = self._call(
            "POST",
            "/v1/text-to-voice/design",
            json=clean(
                {
                    "voice_description": description,
                    "text": preview_text,
                    "auto_generate_text": None if preview_text else True,
                    "model_id": model_id,
                    "seed": seed,
                }
            ),
            timeout=GENERATE_TIMEOUT,
        )
        return self._shape_previews(result, folder, "voice-preview")

    def remix_voice(
        self,
        voice_id: str,
        change: str,
        save_dir: str,
        strength: Optional[float] = None,
        preview_text: Optional[str] = None,
    ) -> Result:
        folder = self._folder(save_dir)
        result = self._call(
            "POST",
            f"/v1/text-to-voice/{seg(voice_id)}/remix",
            json=clean(
                {
                    "voice_description": change,
                    "text": preview_text,
                    "auto_generate_text": None if preview_text else True,
                    "prompt_strength": strength,
                }
            ),
            timeout=GENERATE_TIMEOUT,
        )
        return self._shape_previews(result, folder, "voice-remix")

    def create_voice_from_preview(
        self,
        generated_voice_id: str,
        name: str,
        description: str,
        labels: Optional[Dict[str, str]] = None,
    ) -> Result:
        result = self._call(
            "POST",
            "/v1/text-to-voice",
            json=clean(
                {
                    "voice_name": name,
                    "voice_description": description,
                    "generated_voice_id": generated_voice_id,
                    "labels": labels,
                }
            ),
        )
        return result if "error" in result else ok(lean_voice(result["result"]))

    def update_voice(
        self,
        voice_id: str,
        name: Optional[str] = None,
        description: Optional[str] = None,
        labels: Optional[Dict[str, str]] = None,
        add_file_paths: Optional[List[str]] = None,
    ) -> Result:
        """ElevenLabs requires the name on every edit, so an edit without one
        keeps the current name."""
        samples = [self._local_file(p) for p in add_file_paths or []]
        if not name:
            current = self._call("GET", f"/v1/voices/{seg(voice_id)}")
            if "error" in current:
                return current
            name = current["result"].get("name")
        result = self._call(
            "POST",
            f"/v1/voices/{seg(voice_id)}/edit",
            data={
                "name": name,
                "description": description,
                "labels": jsonlib.dumps(labels) if labels else None,
            },
            files=[("files", s) for s in samples] or None,
            timeout=GENERATE_TIMEOUT,
        )
        return result if "error" in result else ok({"updated": voice_id, "name": name})

    def get_voice_settings(self, voice_id: str) -> Result:
        return self._call("GET", f"/v1/voices/{seg(voice_id)}/settings")

    def update_voice_settings(
        self,
        voice_id: str,
        stability: Optional[float] = None,
        similarity_boost: Optional[float] = None,
        style: Optional[float] = None,
        speed: Optional[float] = None,
        use_speaker_boost: Optional[bool] = None,
    ) -> Result:
        """Changes only what is given: the edit replaces the whole settings
        object, so the current values are read first."""
        changes = clean(
            {
                "stability": stability,
                "similarity_boost": similarity_boost,
                "style": style,
                "speed": speed,
                "use_speaker_boost": use_speaker_boost,
            }
        )
        if not changes:
            return fail("Give at least one setting to change.")
        current = self.get_voice_settings(voice_id)
        if "error" in current:
            return current
        settings = {**clean(current["result"]), **changes}
        result = self._call(
            "POST", f"/v1/voices/{seg(voice_id)}/settings/edit", json=settings
        )
        return result if "error" in result else ok(settings)

    def delete_voice(self, voice_id: str) -> Result:
        result = self._call("DELETE", f"/v1/voices/{seg(voice_id)}")
        return result if "error" in result else ok({"deleted": voice_id})

    def find_similar_voices(
        self, file_path: str, limit: int = 10, language: Optional[str] = None
    ) -> Result:
        result = self._call(
            "POST",
            "/v1/similar-voices",
            data={"top_k": min(max(int(limit), 1), 100)},
            files=[("audio_file", self._local_file(file_path))],
            timeout=GENERATE_TIMEOUT,
        )
        if "error" in result:
            return result
        voices = [lean_voice(v) for v in result["result"].get("voices") or []]
        if language:
            voices = [v for v in voices if v.get("language") in (None, language)]
        return ok({"voices": voices})

    # ── dubbing and lipsync ──────────────────────────────────────────

    def create_dub(
        self,
        target_languages: List[str],
        file_path: Optional[str] = None,
        url: Optional[str] = None,
        source_language: Optional[str] = None,
        lipsync: Optional[bool] = None,
        keyterms: Optional[List[str]] = None,
        disable_voice_cloning: Optional[bool] = None,
        name: Optional[str] = None,
    ) -> Result:
        """A dubbing project with one language target per language."""
        if bool(file_path) == bool(url):
            return fail("Give either file_path or url.")
        languages = [str(lang).strip() for lang in target_languages or [] if lang]
        if not languages:
            return fail("target_languages is required, e.g. ['es', 'ja'].")
        source = self._local_file(file_path) if file_path else None
        created = self._call(
            "POST",
            "/v1/dubbing/project",
            data={
                "source_url": url,
                "reference": name or (source.name if source else None),
                "source_language": source_language,
                "keyterms": keyterms or None,
                "target_language": languages[0],
                "lipsync": lipsync,
                "disable_voice_cloning": disable_voice_cloning,
            },
            files=[("file", source)] if source else None,
            timeout=GENERATE_TIMEOUT,
        )
        if "error" in created:
            return created
        project = compact(created["result"])
        failed = []
        for language in languages[1:]:
            added = self.add_dub_language(project["project_id"], language)
            if "error" in added:
                failed.append({"language": language, "error": added["error"]})
        return ok(
            compact(
                {
                    "project_id": project["project_id"],
                    "status": project.get("status"),
                    "languages": languages,
                    "failed_languages": failed,
                    "next_step": "Dubbing takes minutes. Follow it with "
                    "get_elevenlabs_dub, then download_elevenlabs_dub.",
                }
            )
        )

    def list_dubs(
        self,
        status: Optional[str] = None,
        page_size: int = 30,
        cursor: Optional[str] = None,
    ) -> Result:
        result = self._call(
            "GET",
            "/v1/dubbing/project",
            params={
                "status": status,
                "page_size": min(max(int(page_size), 1), 100),
                "cursor": cursor,
            },
        )
        return result if "error" in result else ok(compact(result["result"]))

    def _dub_languages(self, project_id: str) -> Result:
        result = self._call("GET", f"/v1/dubbing/project/{seg(project_id)}/language")
        if "error" in result:
            return result
        body = result["result"]
        rows = body.get("languages") if isinstance(body, dict) else body
        return ok(rows or [])

    def get_dub(self, project_id: str, wait_seconds: int = 0) -> Result:
        """The project and each language's status; waits for a final state
        when ``wait_seconds`` is given."""
        deadline = time.monotonic() + min(max(int(wait_seconds or 0), 0), MAX_WAIT)
        while True:
            project = self._call("GET", f"/v1/dubbing/project/{seg(project_id)}")
            if "error" in project:
                return project
            languages = self._dub_languages(project_id)
            if "error" in languages:
                return languages
            rows = languages["result"]
            running = project["result"].get("status") in (
                "queued",
                "preparing",
                "processing",
            ) or any(r.get("status") in ("queued", "processing") for r in rows)
            if not running or time.monotonic() + 10 > deadline:
                break
            time.sleep(10)
        out = compact(project["result"])
        out["languages"] = [
            compact(
                {
                    "language_id": r.get("language_id"),
                    "language": r.get("target_language"),
                    "status": r.get("status"),
                    "lipsync": (r.get("lipsync") or {}).get("status")
                    if isinstance(r.get("lipsync"), dict)
                    else None,
                    "error": r.get("error"),
                    "warnings": r.get("warnings"),
                }
            )
            for r in rows
        ]
        out.pop("language_ids", None)
        return ok(out)

    def add_dub_language(
        self, project_id: str, target_language: str, lipsync: Optional[bool] = None
    ) -> Result:
        result = self._call(
            "POST",
            f"/v1/dubbing/project/{seg(project_id)}/language",
            json=clean({"target_language": target_language, "lipsync": lipsync}),
        )
        return result if "error" in result else ok(compact(result["result"]))

    def _dub_target(self, project_id: str, language: str) -> Result:
        """A language target by its id or by its language code."""
        rows = self._dub_languages(project_id)
        if "error" in rows:
            return rows
        wanted = str(language or "").strip().lower()
        for row in rows["result"]:
            names = (row.get("language_id"), row.get("target_language"))
            if wanted in [str(n).lower() for n in names if n]:
                return ok(row)
        available = ", ".join(str(r.get("target_language")) for r in rows["result"])
        return fail(
            f"This dub has no language '{language}'. It has: {available or 'none'}."
        )

    def download_dub(self, project_id: str, language: str, save_dir: str) -> Result:
        folder = self._folder(save_dir)
        target = self._dub_target(project_id, language)
        if "error" in target:
            return target
        # Read the target again: its links are signed when it is fetched.
        fresh = self._call(
            "GET",
            f"/v1/dubbing/project/{seg(project_id)}/language/"
            f"{seg(target['result']['language_id'])}",
        )
        if "error" in fresh:
            return fresh
        row = fresh["result"]
        outputs = row.get("outputs") or {}
        lipsync = row.get("lipsync") if isinstance(row.get("lipsync"), dict) else {}
        links = clean(
            {
                "audio": outputs.get("lossless_audio"),
                "subtitles": outputs.get("subtitles"),
                "video": (lipsync or {}).get("synced_video"),
            }
        )
        if not links:
            return fail(
                f"The {row.get('target_language')} dub has no files yet "
                f"(status: {row.get('status')}).",
                compact(row.get("error")),
            )
        files: Dict[str, str] = {}
        for kind, link in links.items():
            saved = self._fetch_signed(
                link, folder, f"dub-{row.get('target_language')}-{kind}"
            )
            if "error" in saved:
                return fail(saved["error"], {"saved": files})
            files[kind] = saved["result"]["file"]
        return ok({"language": row.get("target_language"), "files": files})

    def get_dub_transcript(
        self, project_id: str, language: Optional[str] = None
    ) -> Result:
        base = f"/v1/dubbing/project/{seg(project_id)}"
        if language:
            target = self._dub_target(project_id, language)
            if "error" in target:
                return target
            base += f"/language/{seg(target['result']['language_id'])}"
        result = self._call("GET", f"{base}/transcript")
        return result if "error" in result else ok(compact(result["result"]))

    def delete_dub(self, project_id: str, language: Optional[str] = None) -> Result:
        path = f"/v1/dubbing/project/{seg(project_id)}"
        if language:
            target = self._dub_target(project_id, language)
            if "error" in target:
                return target
            path += f"/language/{seg(target['result']['language_id'])}"
        result = self._call("DELETE", path)
        return result if "error" in result else ok({"deleted": language or project_id})

    def create_lipsync(
        self,
        video_path: Optional[str] = None,
        video_url: Optional[str] = None,
        audio_path: Optional[str] = None,
        audio_url: Optional[str] = None,
        name: Optional[str] = None,
    ) -> Result:
        if bool(video_path) == bool(video_url):
            return fail("Give either video_path or video_url.")
        if audio_path and audio_url:
            return fail("Give either audio_path or audio_url.")
        files = []
        if video_path:
            files.append(("video_file", self._local_file(video_path)))
        if audio_path:
            files.append(("audio_file", self._local_file(audio_path)))
        result = self._call(
            "POST",
            "/v1/lipsync",
            data={"video_url": video_url, "audio_url": audio_url, "reference": name},
            files=files or None,
            timeout=GENERATE_TIMEOUT,
        )
        return result if "error" in result else ok(compact(result["result"]))

    def get_lipsync(
        self, lipsync_id: str, save_dir: Optional[str] = None, wait_seconds: int = 0
    ) -> Result:
        deadline = time.monotonic() + min(max(int(wait_seconds or 0), 0), MAX_WAIT)
        while True:
            result = self._call("GET", f"/v1/lipsync/{seg(lipsync_id)}")
            if "error" in result:
                return result
            body = result["result"]
            running = body.get("status") in ("preparing", "queued", "processing")
            if not running or time.monotonic() + 10 > deadline:
                break
            time.sleep(10)
        out = compact(body)
        link = (body.get("outputs") or {}).get("synced_video")
        if link and save_dir:
            saved = self._fetch_signed(link, save_dir, f"lipsync-{lipsync_id}")
            if "error" in saved:
                return saved
            out.pop("outputs", None)
            out["file"] = saved["result"]["file"]
        return ok(out)

    def delete_lipsync(self, lipsync_id: str) -> Result:
        result = self._call("DELETE", f"/v1/lipsync/{seg(lipsync_id)}")
        return result if "error" in result else ok({"deleted": lipsync_id})

    # ── history ──────────────────────────────────────────────────────

    def list_history(
        self,
        search: Optional[str] = None,
        voice_id: Optional[str] = None,
        source: Optional[str] = None,
        page_size: int = 30,
        after_id: Optional[str] = None,
    ) -> Result:
        result = self._call(
            "GET",
            "/v1/history",
            params={
                "search": search,
                "voice_id": voice_id,
                "source": source,
                "page_size": min(max(int(page_size), 1), 1000),
                "start_after_history_item_id": after_id,
            },
        )
        if "error" in result:
            return result
        body = result["result"]
        keep = (
            "history_item_id",
            "voice_id",
            "voice_name",
            "model_id",
            "text",
            "date_unix",
            "source",
            "content_type",
            "state",
        )
        items = [
            clean({k: item.get(k) for k in keep}) for item in body.get("history") or []
        ]
        return ok(
            clean(
                {
                    "items": items,
                    "has_more": bool(body.get("has_more")),
                    "last_history_item_id": body.get("last_history_item_id"),
                }
            )
        )

    def get_history_item(self, history_item_id: str) -> Result:
        result = self._call("GET", f"/v1/history/{seg(history_item_id)}")
        if "error" in result:
            return result
        body = compact(result["result"])
        body.pop("alignments", None)  # per-character timings: thousands of rows
        return ok(body)

    def download_history(self, history_item_ids: List[str], save_dir: str) -> Result:
        """One item is an audio file; several arrive together as a zip."""
        ids = [str(i) for i in history_item_ids or [] if i]
        if not ids:
            return fail("history_item_ids is required.")
        folder = self._folder(save_dir)
        if len(ids) == 1:
            return self._call(
                "GET",
                f"/v1/history/{seg(ids[0])}/audio",
                save=(folder, f"history-{ids[0]}", ""),
                timeout=GENERATE_TIMEOUT,
            )
        return self._call(
            "POST",
            "/v1/history/download",
            json={"history_item_ids": ids},
            save=(folder, "elevenlabs-history", ""),
            timeout=GENERATE_TIMEOUT,
        )

    def delete_history_item(self, history_item_id: str) -> Result:
        result = self._call("DELETE", f"/v1/history/{seg(history_item_id)}")
        return result if "error" in result else ok({"deleted": history_item_id})

    # ── pronunciation dictionaries ───────────────────────────────────

    @staticmethod
    def _rules(rules: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """``{word, say_as}`` or ``{word, phoneme, alphabet}`` → API rules."""
        out = []
        for n, rule in enumerate(rules or [], 1):
            word = rule.get("word") or rule.get("string_to_replace")
            say_as = rule.get("say_as") or rule.get("alias")
            phoneme = rule.get("phoneme")
            if not word or not (say_as or phoneme):
                raise ValueError(
                    f"Rule {n} needs word and say_as (or phoneme and alphabet)."
                )
            entry: Dict[str, Any] = {"string_to_replace": word}
            if phoneme:
                entry.update(
                    type="phoneme",
                    phoneme=phoneme,
                    alphabet=rule.get("alphabet") or "ipa",
                )
            else:
                entry.update(type="alias", alias=say_as)
            out.append(entry)
        if not out:
            raise ValueError("rules is required.")
        return out

    def list_dictionaries(
        self, page_size: int = 30, cursor: Optional[str] = None
    ) -> Result:
        result = self._call(
            "GET",
            "/v1/pronunciation-dictionaries",
            params={"page_size": min(max(int(page_size), 1), 100), "cursor": cursor},
        )
        return result if "error" in result else ok(compact(result["result"]))

    def get_dictionary(self, dictionary_id: str) -> Result:
        result = self._call(
            "GET", f"/v1/pronunciation-dictionaries/{seg(dictionary_id)}"
        )
        return result if "error" in result else ok(compact(result["result"]))

    def create_dictionary(
        self, name: str, rules: List[Dict[str, Any]], description: Optional[str] = None
    ) -> Result:
        return self._call(
            "POST",
            "/v1/pronunciation-dictionaries/add-from-rules",
            json=clean(
                {"name": name, "rules": self._rules(rules), "description": description}
            ),
        )

    def add_dictionary_rules(
        self, dictionary_id: str, rules: List[Dict[str, Any]]
    ) -> Result:
        return self._call(
            "POST",
            f"/v1/pronunciation-dictionaries/{seg(dictionary_id)}/add-rules",
            json={"rules": self._rules(rules)},
        )

    def remove_dictionary_rules(self, dictionary_id: str, words: List[str]) -> Result:
        return self._call(
            "POST",
            f"/v1/pronunciation-dictionaries/{seg(dictionary_id)}/remove-rules",
            json={"rule_strings": list(words or [])},
        )

    def update_dictionary(
        self,
        dictionary_id: str,
        name: Optional[str] = None,
        archived: Optional[bool] = None,
    ) -> Result:
        changes = clean({"name": name, "archived": archived})
        if not changes:
            return fail("Give name or archived.")
        result = self._call(
            "PATCH",
            f"/v1/pronunciation-dictionaries/{seg(dictionary_id)}",
            json=changes,
        )
        return result if "error" in result else ok(compact(result["result"]))

    # ── voice agents ─────────────────────────────────────────────────

    def list_agents(
        self,
        search: Optional[str] = None,
        page_size: int = 30,
        cursor: Optional[str] = None,
    ) -> Result:
        result = self._call(
            "GET",
            "/v1/convai/agents",
            params={
                "search": search,
                "page_size": min(max(int(page_size), 1), 100),
                "cursor": cursor,
            },
        )
        return result if "error" in result else ok(compact(result["result"]))

    def get_agent(self, agent_id: str) -> Result:
        result = self._call("GET", f"/v1/convai/agents/{seg(agent_id)}")
        return result if "error" in result else ok(compact(result["result"]))

    @staticmethod
    def _agent_config(
        system_prompt: Optional[str],
        first_message: Optional[str],
        language: Optional[str],
        voice_id: Optional[str],
        llm: Optional[str],
        conversation_config: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """The named inputs laid over an optional full conversation_config."""
        config = jsonlib.loads(jsonlib.dumps(conversation_config or {}))
        agent = config.setdefault("agent", {})
        agent.update(clean({"first_message": first_message, "language": language}))
        prompt = clean({"prompt": system_prompt, "llm": llm})
        if prompt:
            agent["prompt"] = {**(agent.get("prompt") or {}), **prompt}
        if voice_id:
            config["tts"] = {**(config.get("tts") or {}), "voice_id": voice_id}
        if not agent:
            config.pop("agent")
        return config

    def create_agent(
        self,
        name: str,
        system_prompt: str,
        first_message: Optional[str] = None,
        language: Optional[str] = None,
        voice_id: Optional[str] = None,
        llm: Optional[str] = None,
        conversation_config: Optional[Dict[str, Any]] = None,
        tags: Optional[List[str]] = None,
    ) -> Result:
        config = self._agent_config(
            system_prompt, first_message, language, voice_id, llm, conversation_config
        )
        return self._call(
            "POST",
            "/v1/convai/agents/create",
            json=clean({"name": name, "conversation_config": config, "tags": tags}),
        )

    def update_agent(
        self,
        agent_id: str,
        name: Optional[str] = None,
        system_prompt: Optional[str] = None,
        first_message: Optional[str] = None,
        language: Optional[str] = None,
        voice_id: Optional[str] = None,
        llm: Optional[str] = None,
        conversation_config: Optional[Dict[str, Any]] = None,
        tags: Optional[List[str]] = None,
    ) -> Result:
        config = self._agent_config(
            system_prompt, first_message, language, voice_id, llm, conversation_config
        )
        body = clean(
            {"name": name, "conversation_config": config or None, "tags": tags}
        )
        if not body:
            return fail("Give at least one field to change.")
        result = self._call("PATCH", f"/v1/convai/agents/{seg(agent_id)}", json=body)
        if "error" in result:
            return result
        return ok({"updated": agent_id, "name": result["result"].get("name")})

    def duplicate_agent(self, agent_id: str, name: Optional[str] = None) -> Result:
        return self._call(
            "POST",
            f"/v1/convai/agents/{seg(agent_id)}/duplicate",
            json=clean({"name": name}),
        )

    def delete_agent(self, agent_id: str) -> Result:
        result = self._call("DELETE", f"/v1/convai/agents/{seg(agent_id)}")
        return result if "error" in result else ok({"deleted": agent_id})

    def list_phone_numbers(self) -> Result:
        result = self._call("GET", "/v1/convai/phone-numbers")
        return result if "error" in result else ok(compact(result["result"]))

    def _calling_number(self, agent_id: str, phone_number_id: Optional[str]) -> Result:
        """The number to call from: the given one, the one assigned to the
        agent, or the only one that can call out."""
        listed = self._call("GET", "/v1/convai/phone-numbers")
        if "error" in listed:
            return listed
        numbers = [
            n for n in listed["result"] or [] if n.get("supports_outbound") is not False
        ]
        if phone_number_id:
            matches = [
                n
                for n in numbers
                if phone_number_id in (n.get("phone_number_id"), n.get("phone_number"))
            ]
        else:
            matches = [
                n
                for n in numbers
                if (n.get("assigned_agent") or {}).get("agent_id") == agent_id
            ]
            if not matches and len(numbers) == 1:
                matches = numbers
        if matches:
            return ok(matches[0])
        if not numbers:
            return fail(
                "This account has no phone number that can call out. The user adds "
                "one in ElevenLabs under Agents, Phone Numbers."
            )
        available = ", ".join(
            f"{n.get('phone_number')} ({n.get('phone_number_id')})" for n in numbers
        )
        return fail(f"Choose the number to call from with phone_number_id: {available}")

    def start_agent_call(
        self,
        agent_id: str,
        to_number: str,
        phone_number_id: Optional[str] = None,
        variables: Optional[Dict[str, Any]] = None,
        first_message: Optional[str] = None,
    ) -> Result:
        number = self._calling_number(agent_id, phone_number_id)
        if "error" in number:
            return number
        provider = number["result"].get("provider") or "twilio"
        path = _CALL_PATHS.get(provider)
        if path is None:
            return fail(f"Calls from a {provider} number are not supported.")
        start = clean(
            {
                "dynamic_variables": variables or None,
                "conversation_config_override": {
                    "agent": {"first_message": first_message}
                }
                if first_message
                else None,
            }
        )
        return self._call(
            "POST",
            path,
            json=clean(
                {
                    "agent_id": agent_id,
                    "agent_phone_number_id": number["result"]["phone_number_id"],
                    "to_number": to_number,
                    "conversation_initiation_client_data": start or None,
                }
            ),
        )

    # ── conversations ────────────────────────────────────────────────

    def list_conversations(
        self,
        agent_id: Optional[str] = None,
        search: Optional[str] = None,
        call_successful: Optional[str] = None,
        after_unix: Optional[int] = None,
        before_unix: Optional[int] = None,
        page_size: int = 30,
        cursor: Optional[str] = None,
    ) -> Result:
        result = self._call(
            "GET",
            "/v1/convai/conversations",
            params={
                "agent_id": agent_id,
                "search": search,
                "call_successful": call_successful,
                "call_start_after_unix": after_unix,
                "call_start_before_unix": before_unix,
                "page_size": min(max(int(page_size), 1), 100),
                "summary_mode": "include",
                "cursor": cursor,
            },
        )
        return result if "error" in result else ok(compact(result["result"]))

    def get_conversation(self, conversation_id: str) -> Result:
        """The transcript as readable turns, with the summary and outcome."""
        result = self._call("GET", f"/v1/convai/conversations/{seg(conversation_id)}")
        if "error" in result:
            return result
        body = result["result"]
        turns = [
            compact(
                {
                    "role": t.get("role"),
                    "at_seconds": t.get("time_in_call_secs"),
                    "message": t.get("message"),
                    "tools": [
                        c.get("tool_name") for c in t.get("tool_calls") or [] if c
                    ],
                }
            )
            for t in body.get("transcript") or []
        ]
        meta = body.get("metadata") or {}
        return ok(
            compact(
                {
                    "conversation_id": conversation_id,
                    "agent_id": body.get("agent_id"),
                    "agent_name": body.get("agent_name"),
                    "status": body.get("status"),
                    "started_unix": meta.get("start_time_unix_secs"),
                    "duration_seconds": meta.get("call_duration_secs"),
                    "cost": meta.get("cost"),
                    "ended_because": meta.get("termination_reason"),
                    "phone_call": meta.get("phone_call"),
                    "analysis": body.get("analysis"),
                    "has_audio": body.get("has_audio"),
                    "transcript": turns,
                }
            )
        )

    def search_conversations(
        self,
        query: str,
        agent_id: Optional[str] = None,
        page_size: int = 20,
        cursor: Optional[str] = None,
    ) -> Result:
        result = self._call(
            "GET",
            "/v1/convai/conversations/messages/text-search",
            params={
                "text_query": query,
                "agent_id": agent_id,
                "page_size": min(max(int(page_size), 1), 50),
                "cursor": cursor,
            },
        )
        return result if "error" in result else ok(compact(result["result"]))

    def download_conversation_audio(
        self, conversation_id: str, save_dir: str
    ) -> Result:
        return self._call(
            "GET",
            f"/v1/convai/conversations/{seg(conversation_id)}/audio",
            save=(self._folder(save_dir), f"conversation-{conversation_id}", ""),
            timeout=GENERATE_TIMEOUT,
        )

    def delete_conversation(self, conversation_id: str) -> Result:
        result = self._call(
            "DELETE", f"/v1/convai/conversations/{seg(conversation_id)}"
        )
        return result if "error" in result else ok({"deleted": conversation_id})

    # ── knowledge base ───────────────────────────────────────────────

    def list_knowledge(
        self,
        search: Optional[str] = None,
        page_size: int = 30,
        cursor: Optional[str] = None,
    ) -> Result:
        result = self._call(
            "GET",
            "/v1/convai/knowledge-base",
            params={
                "search": search,
                "page_size": min(max(int(page_size), 1), 100),
                "cursor": cursor,
            },
        )
        return result if "error" in result else ok(compact(result["result"]))

    def add_knowledge(
        self,
        name: Optional[str] = None,
        text: Optional[str] = None,
        url: Optional[str] = None,
        file_path: Optional[str] = None,
        agent_id: Optional[str] = None,
    ) -> Result:
        """A document from text, a web page or a file, given to an agent when
        ``agent_id`` is set."""
        given = [k for k in (text, url, file_path) if k]
        if len(given) != 1:
            return fail("Give exactly one of text, url or file_path.")
        base = "/v1/convai/knowledge-base"
        if file_path:
            kind = "file"
            created = self._call(
                "POST",
                f"{base}/file",
                data={"name": name},
                files=[("file", self._local_file(file_path))],
                timeout=GENERATE_TIMEOUT,
            )
        elif url:
            kind = "url"
            created = self._call(
                "POST", f"{base}/url", json=clean({"url": url, "name": name})
            )
        else:
            kind = "text"
            created = self._call(
                "POST", f"{base}/text", json=clean({"text": text, "name": name})
            )
        if "error" in created:
            return created
        document = {
            "id": created["result"].get("id"),
            "name": created["result"].get("name"),
            "type": kind,
        }
        if not agent_id:
            return ok(document)
        attached = self._attach(agent_id, document)
        if "error" in attached:
            return fail(
                f"The document was added but not given to the agent: "
                f"{attached['error']}",
                document,
            )
        return ok({**document, "agent_id": agent_id})

    def _attach(self, agent_id: str, document: Dict[str, Any]) -> Result:
        agent = self._call("GET", f"/v1/convai/agents/{seg(agent_id)}")
        if "error" in agent:
            return agent
        config = agent["result"].get("conversation_config") or {}
        prompt = (config.get("agent") or {}).get("prompt") or {}
        current = [
            d
            for d in prompt.get("knowledge_base") or []
            if d.get("id") != document["id"]
        ]
        return self._call(
            "PATCH",
            f"/v1/convai/agents/{seg(agent_id)}",
            json={
                "conversation_config": {
                    "agent": {"prompt": {"knowledge_base": [*current, document]}}
                }
            },
        )

    def get_knowledge(self, document_id: str) -> Result:
        meta = self._call("GET", f"/v1/convai/knowledge-base/{seg(document_id)}")
        if "error" in meta:
            return meta
        body = compact(meta["result"])
        body.pop("extracted_inner_html", None)
        content = self._call(
            "GET", f"/v1/convai/knowledge-base/{seg(document_id)}/content"
        )
        if "error" not in content:
            body["content"] = content["result"]
        return ok(body)

    def delete_knowledge(
        self, document_id: str, force: Optional[bool] = None
    ) -> Result:
        result = self._call(
            "DELETE",
            f"/v1/convai/knowledge-base/{seg(document_id)}",
            params={"force": force},
        )
        return result if "error" in result else ok({"deleted": document_id})

    # ── account ──────────────────────────────────────────────────────

    def get_account(self) -> Result:
        result = self._call("GET", "/v1/user")
        if "error" in result:
            return result
        body = result["result"]
        plan = body.get("subscription") or {}
        used, limit = plan.get("character_count"), plan.get("character_limit")
        left = (
            limit - used if isinstance(used, int) and isinstance(limit, int) else None
        )
        return ok(
            compact(
                {
                    "name": body.get("first_name"),
                    "email": body.get("email"),
                    "plan": plan.get("tier"),
                    "status": plan.get("status"),
                    "credits_used": used,
                    "credits_limit": limit,
                    "credits_left": left,
                    "credits_reset_unix": plan.get("next_character_count_reset_unix"),
                    "voice_slots_used": plan.get("voice_slots_used"),
                    "voice_slots_limit": plan.get("voice_limit"),
                    "can_clone_voices": plan.get("can_use_instant_voice_cloning"),
                }
            )
        )

    def list_models(self) -> Result:
        result = self._call("GET", "/v1/models")
        if "error" in result:
            return result
        return ok(
            [
                compact(
                    {
                        "model_id": m.get("model_id"),
                        "name": m.get("name"),
                        "description": m.get("description"),
                        "text_to_speech": m.get("can_do_text_to_speech"),
                        "voice_changer": m.get("can_do_voice_conversion"),
                        "max_characters": m.get("maximum_text_length_per_request"),
                        "cost_multiplier": (m.get("model_rates") or {}).get(
                            "character_cost_multiplier"
                        ),
                        "languages": [
                            lang.get("language_id") for lang in m.get("languages") or []
                        ],
                    }
                )
                for m in result["result"] or []
            ]
        )

    def get_usage(self, days: int = 30, group_by: Optional[str] = None) -> Result:
        """Credits per day, by product unless another grouping is asked."""
        end = int(time.time() * 1000)
        span = min(max(int(days), 1), 365) * 86400
        return self._call(
            "POST",
            "/v1/workspace/analytics/query/usage-by-product-over-time",
            json={
                "start_time": end - span * 1000,
                "end_time": end,
                "interval_seconds": 86400,
                "group_by": [group_by or "product_type"],
            },
        )
