"""ElevenLabs provider conformance + client and connect tests.

No network: httpx runs against a mock transport, so the requests checked here
are the real encoded ones (JSON, multipart, query). What is real: file
saving, retries, error wording, voice defaults, transcript shaping, the
dubbing and calling flows, and the key check at connect.
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import json
from pathlib import Path
from typing import Any, Callable, Dict, List

import httpx
import pytest

import craftos_integrations.providers.elevenlabs.client as client_mod
from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.elevenlabs import ElevenLabsProvider
from craftos_integrations.providers.elevenlabs.client import (
    ElevenLabsClient,
    ElevenLabsConfig,
    describe_error,
    slug,
    speaker_turns,
    suffix_for,
)

from .conformance import ProviderConformance

CRED = {
    "api_key": "sk_test",
    "user_id": "User_ABC",
    "workspace_id": "WS_1",
    "email": "ada@example.com",
    "name": "Ada",
    "fingerprint": "f00d",
}
MP3 = {"content-type": "audio/mpeg", "request-id": "req-1", "character-cost": "12"}


def run(coro):
    return asyncio.run(coro)


class Seq(list):
    """One answer per call; the last one repeats."""


class Api:
    """Scripted ElevenLabs: ``routes[(method, path)]`` is a body, a Response,
    a Seq of them, or a function of the request."""

    def __init__(self) -> None:
        self.routes: Dict[Any, Any] = {}
        self.calls: List[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        request.read()
        self.calls.append(request)
        answer = self.routes.get((request.method, request.url.path))
        if isinstance(answer, Seq):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if callable(answer):
            answer = answer(request)
        if answer is None:
            return httpx.Response(404, json={"detail": {"message": "no route"}})
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, json=answer)

    def sent(self, n: int = -1) -> Dict[str, Any]:
        return json.loads(self.calls[n].content)


@pytest.fixture
def api(monkeypatch):
    fake = Api()
    real = httpx.Client

    def factory(**kwargs):
        return real(transport=httpx.MockTransport(fake), **kwargs)

    monkeypatch.setattr(client_mod.httpx, "Client", factory)
    monkeypatch.setattr(client_mod.time, "sleep", lambda s: None)
    monkeypatch.setattr(client_mod, "load_config", lambda *a: None)
    return fake


@pytest.fixture
def client() -> ElevenLabsClient:
    return ElevenLabsProvider().build_client(dict(CRED), lambda c: None)


def audio(content: bytes = b"ID3-audio", **headers: str) -> Callable:
    return lambda request: httpx.Response(
        200, content=content, headers={**MP3, **headers}
    )


class TestElevenLabsConformance(ProviderConformance):
    provider = ElevenLabsProvider()
    credential_fixtures = [CRED, {"api_key": "sk", "fingerprint": "ABCD"}, {}]


# ── surface ─────────────────────────────────────────────────────────────


def test_every_operation_input_is_a_client_argument():
    client = ElevenLabsClient()
    for op in ElevenLabsProvider().operations():
        method = inspect.getclosurevars(op.fn).nonlocals["method"]
        params = inspect.signature(getattr(client, method)).parameters
        assert set(op.input_schema) <= set(params), op.name
        needed = {n for n, p in params.items() if p.default is inspect.Parameter.empty}
        required = {k for k, s in op.input_schema.items() if s["required"]}
        assert required == needed, op.name


def test_connect_form():
    meta = provider_metadata(ElevenLabsProvider())
    assert meta["auth_type"] == "token"
    assert [f["key"] for f in meta["fields"]] == ["api_key"]
    assert meta["fields"][0]["password"] is True
    assert len(meta["connect_help"]) == 3
    config = {f["key"] for f in meta["config_fields"]}
    assert config == set(ElevenLabsConfig.__dataclass_fields__)


# ── connect ─────────────────────────────────────────────────────────────


def test_key_check_reads_the_account(api):
    api.routes[("GET", "/v1/user")] = {
        "user_id": "User_ABC",
        "workspace_id": "WS_1",
        "email": "ada@example.com",
        "first_name": "Ada",
        "subscription": {"tier": "creator"},
    }
    provider = ElevenLabsProvider()
    ok, message, credential = provider.verify_token({"api_key": " sk_test "})
    assert ok and message == "ElevenLabs connected: ada@example.com (creator plan)"
    assert api.calls[0].headers["xi-api-key"] == "sk_test"
    assert provider.identity_of(credential) == "user_abc:ws_1"
    assert provider.default_alias(credential) == "ada@example.com"


def test_restricted_key_connects_by_fingerprint(api):
    api.routes[("GET", "/v1/user")] = httpx.Response(
        401,
        json={
            "detail": {
                "status": "missing_permissions",
                "message": "The API key you used is missing the permission user_read",
            }
        },
    )
    provider = ElevenLabsProvider()
    ok, message, credential = provider.verify_token({"api_key": "sk_limited"})
    assert ok and "cannot read the account" in message
    identity = provider.identity_of(credential)
    assert identity.startswith("key:") and "sk_limited" not in identity


def test_bad_or_empty_key_is_refused(api):
    api.routes[("GET", "/v1/user")] = httpx.Response(
        401,
        json={"detail": {"status": "invalid_api_key", "message": "Invalid API key"}},
    )
    provider = ElevenLabsProvider()
    ok, message, credential = provider.verify_token({"api_key": "nope"})
    assert not ok and credential is None and "Invalid API key" in message
    assert provider.verify_token({"api_key": " "})[0] is False


# ── errors and retries ──────────────────────────────────────────────────


def test_error_wording():
    limited = {"detail": {"status": "missing_permissions", "message": "No music_write"}}
    assert "turn it on for the key" in describe_error(401, limited)
    empty = {"detail": {"status": "quota_exceeded", "message": "Quota exceeded"}}
    assert "no credits left" in describe_error(401, empty)
    invalid = {"detail": [{"loc": ["body", "text"], "msg": "Field required"}]}
    assert describe_error(422, invalid) == "text: Field required"
    assert describe_error(500, "oops") == "ElevenLabs returned HTTP 500"


def test_busy_is_retried_for_a_generation(api, client, tmp_path):
    api.routes[("POST", "/v1/sound-generation")] = Seq(
        [httpx.Response(429, json={"detail": {"message": "busy"}}), audio()]
    )
    result = client.generate_sound_effect("rain", str(tmp_path))
    assert result["ok"] and len(api.calls) == 2


def test_server_error_repeats_reads_but_never_a_generation(api, client, tmp_path):
    down = httpx.Response(503, json={"detail": {"message": "down"}})
    api.routes[("POST", "/v1/sound-generation")] = down
    assert client.generate_sound_effect("rain", str(tmp_path))["error"] == "down"
    assert len(api.calls) == 1
    api.routes[("GET", "/v1/models")] = Seq(
        [httpx.Response(503, json={"detail": {"message": "down"}}), []]
    )
    assert client.list_models() == {"ok": True, "result": []}


# ── speech ──────────────────────────────────────────────────────────────


def test_speech_is_saved_and_never_overwrites(api, client, tmp_path):
    api.routes[("POST", "/v1/text-to-speech/v1")] = audio()
    first = client.generate_speech("Hello there, friend!", str(tmp_path), voice_id="v1")
    second = client.generate_speech(
        "Hello there, friend!", str(tmp_path), voice_id="v1"
    )
    files = [Path(r["result"]["file"]).name for r in (first, second)]
    assert files == ["hello-there-friend.mp3", "hello-there-friend (1).mp3"]
    assert (tmp_path / files[0]).read_bytes() == b"ID3-audio"
    assert first["result"]["credits"] == "12"
    assert first["result"]["request_id"] == "req-1"
    assert api.sent() == {"text": "Hello there, friend!"}
    assert api.calls[0].url.params["output_format"] == "mp3_44100_128"
    assert not list(tmp_path.glob("*.part"))


def test_voice_falls_back_to_settings_then_to_the_account(
    api, client, tmp_path, monkeypatch
):
    api.routes[("GET", "/v2/voices")] = {"voices": [{"voice_id": "acc"}]}
    api.routes[("POST", "/v1/text-to-speech/acc")] = audio()
    api.routes[("POST", "/v1/text-to-speech/fav")] = audio()
    assert client.generate_speech("a", str(tmp_path))["result"]["voice_id"] == "acc"
    config = ElevenLabsConfig(default_voice="fav", speech_model="m1")
    monkeypatch.setattr(client_mod, "load_config", lambda *a: config)
    assert client.generate_speech("a", str(tmp_path))["result"]["voice_id"] == "fav"
    assert api.sent()["model_id"] == "m1"


def test_speech_with_timestamps_saves_both_files(api, client, tmp_path):
    api.routes[("POST", "/v1/text-to-speech/v1/with-timestamps")] = {
        "audio_base64": base64.b64encode(b"sound").decode(),
        "alignment": {
            "characters": ["h", "i"],
            "character_end_times_seconds": [0.1, 0.4],
        },
    }
    result = client.generate_speech(
        "hi", str(tmp_path), voice_id="v1", with_timestamps=True
    )["result"]
    assert Path(result["file"]).read_bytes() == b"sound"
    assert json.loads(Path(result["timestamps_file"]).read_text("utf-8"))["characters"]
    assert result["duration_seconds"] == 0.4


def test_an_empty_reply_leaves_no_file(api, client, tmp_path):
    api.routes[("POST", "/v1/sound-generation")] = audio(b"")
    assert "empty" in client.generate_sound_effect("rain", str(tmp_path))["error"]
    assert list(tmp_path.iterdir()) == []


def test_file_names():
    assert slug("Hello, World! It's: a/b test of names", "x") == (
        "hello-world-its-ab-test-of"
    )
    assert slug("¡¿", "speech") == "speech"
    assert suffix_for("wav_44100", "audio/mpeg") == ".wav"
    assert suffix_for("", "audio/flac; q=1") == ".flac"
    assert (
        suffix_for("", "binary/octet-stream", "https://x.test/a/b.vtt?sig=1") == ".vtt"
    )


# ── transcripts ─────────────────────────────────────────────────────────


def test_transcript_shape_files_and_form(api, client, tmp_path):
    source = tmp_path / "call.mp3"
    source.write_bytes(b"audio")
    api.routes[("POST", "/v1/speech-to-text")] = {
        "language_code": "en",
        "text": "Hi. Hello.",
        "transcription_id": "t1",
        "words": [
            {"text": "Hi.", "start": 0.0, "end": 0.5, "speaker_id": "speaker_0"},
            {"text": " ", "start": 0.5, "end": 0.6, "speaker_id": "speaker_0"},
            {"text": "Hello.", "start": 0.6, "end": 1.0, "speaker_id": "speaker_1"},
        ],
        "additional_formats": [
            {"file_extension": "srt", "is_base64_encoded": False, "content": "1\nHi"}
        ],
    }
    result = client.transcribe(
        file_path=str(source),
        speakers=True,
        formats=["srt"],
        keyterms=["CraftBot", "Zep"],
        save_dir=str(tmp_path / "out"),
    )["result"]
    assert result["speaker_turns"] == [
        {"speaker": "speaker_0", "start": 0.0, "end": 0.6, "text": "Hi."},
        {"speaker": "speaker_1", "start": 0.6, "end": 1.0, "text": "Hello."},
    ]
    assert "words" not in result
    names = sorted(Path(f).name for f in result["files"])
    assert names == ["call.json", "call.srt"]
    form = api.calls[0].content.decode("utf-8", "replace")
    assert form.count('name="keyterms"') == 2
    assert '[{"format": "srt"}]' in form
    assert 'filename="call.mp3"' in form


def test_transcribe_url_is_sent_as_form_without_a_file(api, client):
    api.routes[("POST", "/v1/speech-to-text")] = {"text": "x", "words": []}
    assert client.transcribe(url="https://video.test/1")["ok"]
    request = api.calls[0]
    assert request.headers["content-type"].startswith("multipart/form-data")
    assert b'name="source_url"' in request.content
    assert client.transcribe()["error"].startswith("Give either")
    assert "save_dir" in client.transcribe(url="u", formats=["srt"])["error"]


def test_words_without_speakers_make_no_turns():
    assert speaker_turns([]) == []


# ── voices ──────────────────────────────────────────────────────────────


def test_voice_edit_keeps_the_name_it_must_resend(api, client):
    api.routes[("GET", "/v1/voices/v1")] = {"voice_id": "v1", "name": "Old"}
    api.routes[("POST", "/v1/voices/v1/edit")] = {"status": "ok"}
    assert client.update_voice("v1", description="new")["result"]["name"] == "Old"
    assert b"Old" in api.calls[-1].content


def test_voice_settings_change_only_what_is_given(api, client):
    api.routes[("GET", "/v1/voices/v1/settings")] = {"stability": 0.5, "speed": 1.0}
    api.routes[("POST", "/v1/voices/v1/settings/edit")] = {"status": "ok"}
    client.update_voice_settings("v1", speed=1.1)
    assert api.sent() == {"stability": 0.5, "speed": 1.1}
    assert "at least one" in client.update_voice_settings("v1")["error"]


def test_designed_voice_previews_are_saved(api, client, tmp_path):
    preview = {
        "audio_base_64": base64.b64encode(b"p").decode(),
        "generated_voice_id": "g1",
        "media_type": "audio/mpeg",
    }
    api.routes[("POST", "/v1/text-to-voice/design")] = {
        "previews": [preview, {**preview, "generated_voice_id": "g2"}],
        "text": "spoken",
    }
    result = client.design_voice("A calm narrator voice", str(tmp_path))["result"]
    assert [p["generated_voice_id"] for p in result["previews"]] == ["g1", "g2"]
    assert all(Path(p["file"]).suffix == ".mp3" for p in result["previews"])
    assert api.sent()["auto_generate_text"] is True


def test_missing_sample_is_named(client):
    with pytest.raises(ValueError, match="File not found: nope.mp3"):
        client.clone_voice("me", ["nope.mp3"])


# ── dubbing ─────────────────────────────────────────────────────────────


def test_dub_creates_one_target_per_language(api, client):
    api.routes[("POST", "/v1/dubbing/project")] = {
        "project_id": "p1",
        "status": "queued",
    }
    api.routes[("POST", "/v1/dubbing/project/p1/language")] = httpx.Response(
        422, json={"detail": {"message": "xx is not supported"}}
    )
    result = client.create_dub(["es", "xx"], url="https://media.test/a.mp4")["result"]
    assert result["project_id"] == "p1"
    assert result["failed_languages"] == [
        {"language": "xx", "error": "xx is not supported"}
    ]
    assert api.sent() == {"target_language": "xx"}


def test_dub_download_reads_fresh_links_without_the_key(api, client, tmp_path):
    row = {"language_id": "l1", "target_language": "es", "status": "completed"}
    api.routes[("GET", "/v1/dubbing/project/p1/language")] = {"languages": [row]}
    api.routes[("GET", "/v1/dubbing/project/p1/language/l1")] = {
        **row,
        "outputs": {
            "lossless_audio": "https://files.test/a.flac",
            "subtitles": "https://files.test/a.vtt",
        },
    }
    api.routes[("GET", "/a.flac")] = audio(**{"content-type": "audio/flac"})
    api.routes[("GET", "/a.vtt")] = audio(**{"content-type": "text/vtt"})
    files = client.download_dub("p1", "ES", str(tmp_path))["result"]["files"]
    assert Path(files["audio"]).name == "dub-es-audio.flac"
    assert Path(files["subtitles"]).name == "dub-es-subtitles.vtt"
    signed = [c for c in api.calls if c.url.host == "files.test"]
    assert signed and all("xi-api-key" not in c.headers for c in signed)
    assert "It has: es" in client.download_dub("p1", "fr", str(tmp_path))["error"]


def test_dub_status_waits_for_the_end(api, client, monkeypatch):
    clock = iter(range(0, 1000, 5))
    monkeypatch.setattr(client_mod.time, "monotonic", lambda: next(clock))
    api.routes[("GET", "/v1/dubbing/project/p1")] = Seq(
        [{"status": "preparing"}, {"status": "ready"}]
    )
    api.routes[("GET", "/v1/dubbing/project/p1/language")] = {
        "languages": [{"language_id": "l1", "status": "completed"}]
    }
    assert client.get_dub("p1", wait_seconds=60)["result"]["status"] == "ready"


# ── agents ──────────────────────────────────────────────────────────────


def test_agent_fields_merge_into_the_config(api, client):
    api.routes[("POST", "/v1/convai/agents/create")] = {"agent_id": "a1"}
    client.create_agent(
        "Desk",
        "Be kind.",
        first_message="Hi",
        voice_id="v1",
        conversation_config={"tts": {"speed": 1.1}, "agent": {"prompt": {"tools": []}}},
    )
    assert api.sent() == {
        "name": "Desk",
        "conversation_config": {
            "tts": {"speed": 1.1, "voice_id": "v1"},
            "agent": {
                "prompt": {"tools": [], "prompt": "Be kind."},
                "first_message": "Hi",
            },
        },
    }


@pytest.mark.parametrize(
    ("kind", "path"),
    [
        ("twilio", "/v1/convai/twilio/outbound-call"),
        ("sip_trunk", "/v1/convai/sip-trunk/outbound-call"),
    ],
)
def test_call_uses_the_agents_number_and_its_provider(api, client, kind, path):
    api.routes[("GET", "/v1/convai/phone-numbers")] = [
        {"phone_number_id": "n0", "phone_number": "+10", "provider": "twilio"},
        {
            "phone_number_id": "n1",
            "phone_number": "+11",
            "provider": kind,
            "assigned_agent": {"agent_id": "a1"},
        },
    ]
    api.routes[("POST", path)] = {"success": True}
    assert client.start_agent_call("a1", "+15550100", variables={"n": "Ada"})["ok"]
    assert api.sent() == {
        "agent_id": "a1",
        "agent_phone_number_id": "n1",
        "to_number": "+15550100",
        "conversation_initiation_client_data": {"dynamic_variables": {"n": "Ada"}},
    }


def test_call_without_a_clear_number_asks_which(api, client):
    api.routes[("GET", "/v1/convai/phone-numbers")] = [
        {"phone_number_id": "n0", "phone_number": "+10"},
        {"phone_number_id": "n1", "phone_number": "+11"},
    ]
    assert "+10 (n0), +11 (n1)" in client.start_agent_call("a1", "+1")["error"]
    api.routes[("GET", "/v1/convai/phone-numbers")] = []
    assert "no phone number" in client.start_agent_call("a1", "+1")["error"]


def test_knowledge_given_to_an_agent_keeps_its_other_documents(api, client):
    api.routes[("POST", "/v1/convai/knowledge-base/text")] = {"id": "d2", "name": "New"}
    old = {"id": "d1", "name": "Old", "type": "url"}
    api.routes[("GET", "/v1/convai/agents/a1")] = {
        "conversation_config": {"agent": {"prompt": {"knowledge_base": [old]}}}
    }
    api.routes[("PATCH", "/v1/convai/agents/a1")] = {"agent_id": "a1"}
    assert client.add_knowledge(text="x", name="New", agent_id="a1")["ok"]
    prompt = api.sent()["conversation_config"]["agent"]["prompt"]
    assert prompt == {
        "knowledge_base": [old, {"id": "d2", "name": "New", "type": "text"}]
    }
    assert "exactly one" in client.add_knowledge(text="x", url="y")["error"]


# ── through the operation layer ─────────────────────────────────────────


def test_operation_errors_reach_the_agent_as_messages(api, client):
    ops = {op.name: op for op in ElevenLabsProvider().operations()}
    result = run(
        ops["generate_elevenlabs_speech"].fn(client, {"text": "a", "save_dir": ""})
    )
    assert result["status"] == "error" and "save_dir" in result["message"]
    api.routes[("GET", "/v1/convai/agents/a1")] = httpx.Response(
        404, json={"detail": {"message": "Agent not found"}}
    )
    result = run(ops["get_elevenlabs_agent"].fn(client, {"agent_id": "a1"}))
    assert result["status"] == "error" and result["message"] == "Agent not found"
