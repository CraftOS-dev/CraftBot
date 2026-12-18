"""Higgsfield operations: the agent-facing surface of Higgsfield's hosted API.

Sets: ``higgsfield_generate`` (images, video, audio, 3D, batches, cost and
the editing tools), ``higgsfield_jobs``, ``higgsfield_media``,
``higgsfield_models``, ``higgsfield_characters`` (Soul characters, reference
elements, cloned voices), ``higgsfield_account``, ``higgsfield_analysis``
(video analysis, virality, YouTube clips), ``higgsfield_tiktok`` and
``higgsfield_tools``. The ``higgsfield`` umbrella holds the everyday set.

Ids: generations are jobs (``job_id``); uploaded files are media
(``media_id``). Either kind of id works wherever a generation takes an input
image, video or audio. Local files go in with ``upload_file_to_higgsfield``,
web files with ``import_higgsfield_media_url``.

Composite operations do in one step what Higgsfield's tools split:
generation operations can wait for their jobs and return the result URLs,
``upload_file_to_higgsfield`` runs the presigned upload and confirmation,
``clone_higgsfield_voice`` uploads and clones, and
``download_higgsfield_results`` saves a job's files locally.

Everything else Higgsfield offers (website builder, 3D scene editor, GPU
rental, canvas, editing room, ads studio and its workflows) is reachable
with ``list_higgsfield_tools`` → ``describe_higgsfield_tool`` →
``call_higgsfield_tool``.

Intentionally NOT exposed as their own operations:
- Billing purchases and trial cancellation confirmations: Higgsfield marks
  them widget-only (they charge a saved card on a click in its own UI).
  ``get_higgsfield_plans`` returns the checkout links instead.
- Upload widgets and other UI-only tools: CraftBot uploads files itself.
- Websites, 3D scene building, GPU rental, canvas and editing room: large
  multi-step products of their own, reachable through call_higgsfield_tool.
"""

from __future__ import annotations

from typing import Any, Dict, List

from ...contracts import Operation
from .._shared import client_op

_JOB_ID = {
    "type": "string",
    "required": True,
    "description": "Job id from a generation result or list_higgsfield_generations.",
    "example": "3f6c1d2e-8a4b-4c5d-9e6f-7a8b9c0d1e2f",
}
_MEDIA_ID = {
    "type": "string",
    "required": True,
    "description": "media_id from upload_file_to_higgsfield / import_higgsfield_media_url, or a finished job_id.",
    "example": "b7e2a1c4-5d6f-4a8b-9c0d-1e2f3a4b5c6d",
}
_PROMPT = {
    "type": "string",
    "required": False,
    "description": "What to generate, in detail.",
    "example": "A ceramic coffee cup on a sunlit oak table, soft morning light",
}
_MODEL = {
    "type": "string",
    "required": False,
    "description": (
        "Model id. 'auto' lets Higgsfield pick its default; "
        "explore_higgsfield_models lists the ids and each model's options."
    ),
    "example": "auto",
}
_ASPECT = {
    "type": "string",
    "required": False,
    "description": "Aspect ratio such as 1:1, 16:9, 9:16, 4:3, 3:4.",
    "example": "16:9",
}
_RESOLUTION = {
    "type": "string",
    "required": False,
    "description": "Output resolution the model offers, such as 1k, 2k, 4k, 720p, 1080p.",
    "example": "2k",
}
_REFERENCES = {
    "type": "array",
    "items": {},
    "required": False,
    "description": (
        "Input media: media_ids or job_ids (role image), or objects "
        "{value, role} with a role the model declares (explore_higgsfield_models)."
    ),
    "example": ["b7e2a1c4-5d6f-4a8b-9c0d-1e2f3a4b5c6d"],
}
_OPTIONS = {
    "type": "object",
    "required": False,
    "description": (
        "More model fields by Higgsfield's exact names (quality, seed, "
        "output_format...); explore_higgsfield_models action=get lists them."
    ),
    "example": {},
}
_UNLIM = {
    "type": "boolean",
    "required": False,
    "description": "Use free-trial unlimited generations instead of credits. Only when the user asks.",
    "example": False,
}
_QUOTE = {
    "type": "string",
    "required": False,
    "description": "quote_ref from estimate_higgsfield_cost: generates exactly the quoted request.",
    "example": "",
}


def _wait(default: bool) -> Dict[str, Any]:
    return {
        "type": "boolean",
        "required": False,
        "description": (
            "Wait (up to 4 minutes) for the result and return its URLs. "
            "Otherwise returns the job ids at once."
        ),
        "example": default,
    }


_CURSOR = {
    "type": "string",
    "required": False,
    "description": "next_cursor from the previous page.",
    "example": "",
}
_SIZE = {
    "type": "integer",
    "required": False,
    "description": "Results per page.",
    "example": 20,
}

_G = "higgsfield_generate"
_U = "higgsfield"


def _generate() -> List[Operation]:
    return [
        client_op(
            "generate_higgsfield_image",
            "generate_image",
            description=(
                "Generate an image (count 2-4 for variants of one prompt). With "
                "references it edits or composes from those images. Waits for "
                "the result by default and returns its URLs. Uses credits."
            ),
            parallelizable=False,
            tags=(_G, _U),
            input_schema={
                "prompt": {**_PROMPT, "required": True},
                "model": _MODEL,
                "aspect_ratio": _ASPECT,
                "resolution": _RESOLUTION,
                "count": {
                    "type": "integer",
                    "required": False,
                    "description": "Variants of the same request, 1-4.",
                    "example": 1,
                },
                "references": _REFERENCES,
                "options": _OPTIONS,
                "use_unlimited": _UNLIM,
                "quote_ref": _QUOTE,
                "wait": _wait(True),
            },
            display_param="prompt",
        ),
        client_op(
            "generate_higgsfield_video",
            "generate_video",
            description=(
                "Generate a video from text, or animate a start image (and "
                "optional end image). Takes 1-3 minutes; returns job ids unless "
                "wait is true. Uses credits; price it first with "
                "estimate_higgsfield_cost."
            ),
            parallelizable=False,
            tags=(_G, _U),
            input_schema={
                "prompt": {**_PROMPT, "required": True},
                "model": _MODEL,
                "duration": {
                    "type": "integer",
                    "required": False,
                    "description": "Seconds, within what the model allows.",
                    "example": 5,
                },
                "aspect_ratio": _ASPECT,
                "resolution": {**_RESOLUTION, "example": "1080p"},
                "start_image": {
                    "type": "string",
                    "required": False,
                    "description": "media_id or image job_id for the first frame.",
                    "example": "",
                },
                "end_image": {
                    "type": "string",
                    "required": False,
                    "description": "media_id or image job_id for the last frame.",
                    "example": "",
                },
                "references": _REFERENCES,
                "options": _OPTIONS,
                "use_unlimited": _UNLIM,
                "quote_ref": _QUOTE,
                "wait": _wait(False),
            },
            display_param="prompt",
        ),
        client_op(
            "generate_higgsfield_audio",
            "generate_audio",
            description=(
                "Generate speech from text (default seed_audio with a voice from "
                "list_higgsfield_voices), music or a sound effect (pick the model "
                "with explore_higgsfield_models type=audio and give duration). "
                "Uses credits."
            ),
            parallelizable=False,
            tags=(_G, _U),
            input_schema={
                "prompt": {
                    **_PROMPT,
                    "required": True,
                    "description": "Text to speak, or the music / sound description.",
                    "example": "Welcome to the spring collection.",
                },
                "model": {**_MODEL, "example": "seed_audio"},
                "voice_id": {
                    "type": "string",
                    "required": False,
                    "description": "Voice id from list_higgsfield_voices.",
                    "example": "",
                },
                "voice_type": {
                    "type": "string",
                    "required": False,
                    "description": "preset (built-in) or element (your own voice), as list_higgsfield_voices says.",
                    "example": "preset",
                },
                "variant": {
                    "type": "string",
                    "required": False,
                    "description": "Engine for model text2speech_v2: elevenlabs, minimax, seed_speech, vibe_voice or cozy_voice.",
                    "example": "",
                },
                "duration": {
                    "type": "number",
                    "required": False,
                    "description": "Seconds, for music and sound effects.",
                    "example": 10,
                },
                "references": {
                    **_REFERENCES,
                    "description": "Audio media_ids (role audio) for voice reference or mashups.",
                },
                "options": _OPTIONS,
                "use_unlimited": _UNLIM,
                "quote_ref": _QUOTE,
                "wait": _wait(True),
            },
            display_param="prompt",
        ),
        client_op(
            "generate_higgsfield_3d",
            "generate_3d",
            description=(
                "Turn an image (or 2-4 views of one subject) into a 3D GLB model, "
                "or rig an existing model. Models: image_to_3d, "
                "multi_image_to_3d, sam_3_3d, 3d_rigging. Uses credits."
            ),
            parallelizable=False,
            tags=(_G,),
            input_schema={
                "model": {**_MODEL, "example": "image_to_3d"},
                "references": {**_REFERENCES, "required": True},
                "prompt": _PROMPT,
                "options": {
                    **_OPTIONS,
                    "description": "Model fields such as should_texture, enable_animation, animation_action_id, model_url.",
                },
                "quote_ref": _QUOTE,
                "wait": _wait(False),
            },
            display_param="model",
        ),
        client_op(
            "generate_higgsfield_batch",
            "generate_batch",
            description=(
                "Submit 1-12 different image, video or audio requests at once. "
                "Each request is a params object (model, prompt, aspect_ratio, "
                "medias...). Returns job ids; use wait_for_higgsfield_jobs. Uses credits."
            ),
            parallelizable=False,
            tags=(_G,),
            input_schema={
                "kind": {
                    "type": "string",
                    "required": True,
                    "description": "image, video or audio.",
                    "example": "image",
                },
                "requests": {
                    "type": "array",
                    "items": {"type": "object"},
                    "required": True,
                    "description": "Generation params objects, one per job.",
                    "example": [
                        {
                            "model": "auto",
                            "prompt": "A red bicycle",
                            "aspect_ratio": "1:1",
                        }
                    ],
                },
                "wait": _wait(False),
            },
            display_param="kind",
        ),
        client_op(
            "estimate_higgsfield_cost",
            "estimate_cost",
            description=(
                "Price a request in credits without running it. Returns the cost "
                "and, for image, video and audio, a quote_ref that the generate "
                "operation can run exactly."
            ),
            tags=(_G, _U),
            input_schema={
                "kind": {
                    "type": "string",
                    "required": True,
                    "description": "image, video, audio, 3d, upscale_image, outpaint or reframe.",
                    "example": "video",
                },
                "params": {
                    "type": "object",
                    "required": True,
                    "description": "The request's fields (model, prompt, duration, resolution, medias...).",
                    "example": {
                        "model": "auto",
                        "prompt": "Drone shot over a valley",
                        "duration": 5,
                    },
                },
            },
            display_param="kind",
        ),
        client_op(
            "upscale_higgsfield_image",
            "upscale_image",
            description="Upscale and enhance an image to 2K/4K. Needs its pixel size. Uses credits.",
            parallelizable=False,
            tags=(_G, _U),
            input_schema={
                "image_id": {
                    **_MEDIA_ID,
                    "description": "Source image media_id or image job_id.",
                },
                "width": {
                    "type": "integer",
                    "required": True,
                    "description": "Source width in pixels.",
                    "example": 1024,
                },
                "height": {
                    "type": "integer",
                    "required": True,
                    "description": "Source height in pixels.",
                    "example": 1024,
                },
                "provider": {
                    "type": "string",
                    "required": False,
                    "description": "Upscale backend (bytedance is the default).",
                    "example": "bytedance",
                },
                "options": _OPTIONS,
                "wait": _wait(True),
            },
            display_param="image_id",
        ),
        client_op(
            "upscale_higgsfield_video",
            "upscale_video",
            description=(
                "Upscale, sharpen or restore a video. provider topaz (target "
                "1080p/2160p, no sizes needed) or bytedance (1080p/2K/4K, needs "
                "the source width and height). Uses credits."
            ),
            parallelizable=False,
            tags=(_G,),
            input_schema={
                "video_id": {
                    **_MEDIA_ID,
                    "description": "Source video media_id or video job_id.",
                },
                "provider": {
                    "type": "string",
                    "required": False,
                    "description": "topaz or bytedance.",
                    "example": "topaz",
                },
                "resolution": {
                    "type": "string",
                    "required": False,
                    "description": "Target, such as 1080p, 2160p, 2K or 4K.",
                    "example": "2160p",
                },
                "width": {
                    "type": "integer",
                    "required": False,
                    "description": "Source width (bytedance).",
                    "example": 1280,
                },
                "height": {
                    "type": "integer",
                    "required": False,
                    "description": "Source height (bytedance).",
                    "example": 720,
                },
                "fps": {
                    "type": "integer",
                    "required": False,
                    "description": "24, 30 or 60 (bytedance).",
                    "example": 30,
                },
                "options": _OPTIONS,
                "wait": _wait(False),
            },
            display_param="video_id",
        ),
        client_op(
            "cut_out_higgsfield_background",
            "cut_out_background",
            description="Cut the subject out of an image or video (transparent background). Uses credits.",
            parallelizable=False,
            tags=(_G, _U),
            input_schema={
                "media_id": _MEDIA_ID,
                "media_type": {
                    "type": "string",
                    "required": False,
                    "description": "image or video.",
                    "example": "image",
                },
                "wait": _wait(True),
            },
            display_param="media_id",
        ),
        client_op(
            "outpaint_higgsfield_image",
            "outpaint_image",
            description="Extend an image beyond its frame to a new aspect ratio, keeping the original. Uses credits.",
            parallelizable=False,
            tags=(_G,),
            input_schema={
                "image_id": {
                    **_MEDIA_ID,
                    "description": "Source image media_id or image job_id.",
                },
                "aspect_ratio": {**_ASPECT, "required": True},
                "width": {
                    "type": "integer",
                    "required": False,
                    "description": "Target width (with height).",
                    "example": 1920,
                },
                "height": {
                    "type": "integer",
                    "required": False,
                    "description": "Target height (with width).",
                    "example": 1080,
                },
                "options": _OPTIONS,
                "wait": _wait(True),
            },
            display_param="image_id",
        ),
        client_op(
            "reframe_higgsfield_video",
            "reframe_video",
            description=(
                "Reframe a video to a new aspect ratio (make it vertical, square "
                "or wide), filling new edges. For clips over 15 s give "
                "duration_seconds and resolution. Uses credits."
            ),
            parallelizable=False,
            tags=(_G,),
            input_schema={
                "video_id": {
                    **_MEDIA_ID,
                    "description": "Source video media_id or video job_id.",
                },
                "aspect_ratio": {**_ASPECT, "required": True, "example": "9:16"},
                "resolution": {**_RESOLUTION, "example": "720p"},
                "duration_seconds": {
                    "type": "number",
                    "required": False,
                    "description": "Source length in seconds.",
                    "example": 12,
                },
                "references": {
                    **_REFERENCES,
                    "description": "Images that guide the filled area.",
                },
                "options": _OPTIONS,
                "wait": _wait(False),
            },
            display_param="video_id",
        ),
        client_op(
            "animate_higgsfield_character",
            "animate_character",
            description=(
                "Make a character image move like a reference video (motion and "
                "camera transfer, Kling 3.0 Motion Control). Uses credits."
            ),
            parallelizable=False,
            tags=(_G,),
            input_schema={
                "image_id": {
                    **_MEDIA_ID,
                    "description": "Character still: media_id or image job_id.",
                },
                "motion_video_id": {
                    **_MEDIA_ID,
                    "description": "Driving video: media_id or video job_id.",
                },
                "resolution": {**_RESOLUTION, "example": "720p"},
                "scene_control": {
                    "type": "string",
                    "required": False,
                    "description": "Background from the image or from the video.",
                    "example": "image",
                },
                "wait": _wait(False),
            },
            display_param="image_id",
        ),
        client_op(
            "change_higgsfield_voice",
            "change_voice",
            description="Replace the spoken voice in a video with another voice, keeping timing and picture. Uses credits.",
            parallelizable=False,
            tags=(_G,),
            input_schema={
                "video_id": {
                    **_MEDIA_ID,
                    "description": "Source video media_id or video job_id.",
                },
                "voice_id": {
                    "type": "string",
                    "required": True,
                    "description": "Voice id from list_higgsfield_voices.",
                    "example": "",
                },
                "voice_type": {
                    "type": "string",
                    "required": False,
                    "description": "preset or element, as list_higgsfield_voices says.",
                    "example": "preset",
                },
                "wait": _wait(False),
            },
            display_param="video_id",
        ),
        client_op(
            "dub_higgsfield_video",
            "dub_video",
            description=(
                "Dub a video into another language with lip sync. Languages: eng, "
                "cmn, fra, hin, ita, jpn, kor, por, rus, tur, spa, deu, ara, pol, "
                "ind, fil, swe, fin. Uses credits."
            ),
            parallelizable=False,
            tags=(_G,),
            input_schema={
                "video_id": {
                    **_MEDIA_ID,
                    "description": "Source video media_id or video job_id.",
                },
                "target_language": {
                    "type": "string",
                    "required": True,
                    "description": "ISO 639-3 code from the list above.",
                    "example": "spa",
                },
                "wait": _wait(False),
            },
            display_param="target_language",
        ),
    ]


_J = "higgsfield_jobs"


def _jobs() -> List[Operation]:
    return [
        client_op(
            "get_higgsfield_job",
            "get_job",
            description="A job's status and, once completed, its result URLs.",
            tags=(_J, _U),
            input_schema={"job_id": _JOB_ID},
            display_param="job_id",
        ),
        client_op(
            "wait_for_higgsfield_jobs",
            "wait_for_jobs",
            description=(
                "Wait until jobs finish (or the timeout passes) and return each "
                "one's status and result URLs. Images take ~10-20 s, videos 1-3 min."
            ),
            tags=(_J, _U),
            input_schema={
                "job_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "required": True,
                    "description": "Job ids to wait for.",
                    "example": ["3f6c1d2e-8a4b-4c5d-9e6f-7a8b9c0d1e2f"],
                },
                "timeout_seconds": {
                    "type": "integer",
                    "required": False,
                    "description": "Longest wait in seconds (default 300).",
                    "example": 300,
                },
            },
            display_param="job_ids",
        ),
        client_op(
            "list_higgsfield_generations",
            "list_generations",
            description="Your generation history, newest first, with ids, models, prompts and result URLs.",
            tags=(_J, _U),
            input_schema={
                "type": {
                    "type": "string",
                    "required": False,
                    "description": "image, video, audio or 3d.",
                    "example": "image",
                },
                "cursor": _CURSOR,
                "size": _SIZE,
                "only_completed": {
                    "type": "boolean",
                    "required": False,
                    "description": "False also lists jobs still running or failed.",
                    "example": True,
                },
            },
            display_param="type",
        ),
        client_op(
            "download_higgsfield_results",
            "download_results",
            description="Save a finished job's result files (images, videos, audio, GLB) into a local folder.",
            tags=(_J, _U),
            input_schema={
                "job_id": _JOB_ID,
                "save_dir": {
                    "type": "string",
                    "required": True,
                    "description": "Folder to save into (created if missing).",
                    "example": "C:/Users/me/Pictures/higgsfield",
                },
                "index": {
                    "type": "integer",
                    "required": False,
                    "description": "Save only this result (0-based) of a multi-result job.",
                    "example": 0,
                },
            },
            display_param="job_id",
        ),
    ]


_M = "higgsfield_media"


def _media() -> List[Operation]:
    return [
        client_op(
            "upload_file_to_higgsfield",
            "upload_file",
            description=(
                "Upload a local image, video or audio file to Higgsfield and "
                "return its media_id for use as a generation input."
            ),
            parallelizable=False,
            tags=(_M, _U),
            input_schema={
                "file_path": {
                    "type": "string",
                    "required": True,
                    "description": "Path of the local file.",
                    "example": "C:/Users/me/Pictures/product.png",
                }
            },
            display_param="file_path",
        ),
        client_op(
            "import_higgsfield_media_url",
            "import_url",
            description="Import an HTTPS image, video or audio URL (max 50 MB) and return its media_id.",
            parallelizable=False,
            tags=(_M, _U),
            input_schema={
                "url": {
                    "type": "string",
                    "required": True,
                    "description": "HTTPS URL of the media file.",
                    "example": "https://example.com/photo.jpg",
                },
                "type": {
                    "type": "string",
                    "required": False,
                    "description": "auto, image, video or audio.",
                    "example": "auto",
                },
            },
            display_param="url",
        ),
        client_op(
            "list_higgsfield_media",
            "list_media",
            description="Your uploaded media of one type, with media_ids and URLs.",
            tags=(_M,),
            input_schema={
                "type": {
                    "type": "string",
                    "required": False,
                    "description": "image (default), video or audio.",
                    "example": "image",
                },
                "cursor": {
                    "type": "number",
                    "required": False,
                    "description": "next_cursor from the previous page.",
                    "example": 0,
                },
                "size": {**_SIZE, "example": 24},
            },
            display_param="type",
        ),
    ]


_MO = "higgsfield_models"


def _models() -> List[Operation]:
    return [
        client_op(
            "explore_higgsfield_models",
            "explore_models",
            description=(
                "Find generation models (list or search), or get one model's "
                "aspect ratios, durations, options and media roles (action get)."
            ),
            tags=(_MO, _U),
            input_schema={
                "action": {
                    "type": "string",
                    "required": False,
                    "description": "list, search or get.",
                    "example": "list",
                },
                "type": {
                    "type": "string",
                    "required": False,
                    "description": "image, video, audio or 3d.",
                    "example": "video",
                },
                "query": {
                    "type": "string",
                    "required": False,
                    "description": "Search text for action search.",
                    "example": "kling",
                },
                "model_id": {
                    "type": "string",
                    "required": False,
                    "description": "Model id for action get.",
                    "example": "kling3_0",
                },
                "input": {
                    "type": "string",
                    "required": False,
                    "description": "image (takes reference media) or text (prompt only).",
                    "example": "",
                },
                "limit": {**_SIZE, "description": "Most results."},
                "after": {
                    **_CURSOR,
                    "description": "next_page_token from the previous result.",
                },
            },
            display_param="model_id",
        ),
        client_op(
            "list_higgsfield_voices",
            "list_voices",
            description="Built-in voices and your own voices, each with voice_id, voice_type and a preview.",
            tags=(_MO, _U),
            input_schema={"cursor": _CURSOR, "size": _SIZE},
            display_param="cursor",
        ),
        client_op(
            "list_higgsfield_presets",
            "list_presets",
            description="Higgsfield's image-to-video presets (styles and camera moves) with ids and previews.",
            tags=(_MO,),
            input_schema={},
            display_param=None,
        ),
        client_op(
            "search_higgsfield_animations",
            "search_animations",
            description=(
                "Search the 3D animation library (walks, dances, fights, gestures) "
                "for an animation_action_id to rig a 3D model with."
            ),
            tags=(_MO,),
            input_schema={
                "query": {
                    "type": "string",
                    "required": False,
                    "description": "Name or category, such as walk or backflip.",
                    "example": "walk",
                },
                "group": {
                    "type": "string",
                    "required": False,
                    "description": "WalkAndRun, BodyMovements, DailyActions, Dancing or Fighting.",
                    "example": "",
                },
                "category": {
                    "type": "string",
                    "required": False,
                    "description": "Such as Walking, Running, Idle, Dancing.",
                    "example": "",
                },
                "limit": {**_SIZE, "description": "Most results."},
                "after": {
                    **_CURSOR,
                    "description": "next_page_token from the previous result.",
                },
            },
            display_param="query",
        ),
    ]


_C = "higgsfield_characters"


def _characters() -> List[Operation]:
    return [
        client_op(
            "list_higgsfield_characters",
            "list_characters",
            description=(
                "Your trained Soul characters (reusable faces). A ready one is "
                "used with generate_higgsfield_image model soul_2 and options "
                "{soul_id}."
            ),
            tags=(_C, _U),
            input_schema={
                "status": {
                    "type": "string",
                    "required": False,
                    "description": "ready lists the usable ones.",
                    "example": "ready",
                },
                "cursor": {
                    "type": "number",
                    "required": False,
                    "description": "next_cursor from the previous page.",
                    "example": 0,
                },
                "size": _SIZE,
            },
            display_param="status",
        ),
        client_op(
            "train_higgsfield_character",
            "train_character",
            description=(
                "Train a Soul character from 5-20 photos of ONE person (about 10 "
                "minutes). Only for a reusable face the user asked for. Uses credits."
            ),
            parallelizable=False,
            tags=(_C,),
            input_schema={
                "name": {
                    "type": "string",
                    "required": True,
                    "description": "Character name.",
                    "example": "Maya",
                },
                "image_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "required": True,
                    "description": "5-20 media_ids, image job_ids or https URLs of the person.",
                    "example": ["b7e2a1c4-5d6f-4a8b-9c0d-1e2f3a4b5c6d"],
                },
                "type": {
                    "type": "string",
                    "required": False,
                    "description": "soul_2 (default) or soul_cinematic.",
                    "example": "soul_2",
                },
            },
            display_param="name",
        ),
        client_op(
            "get_higgsfield_character",
            "get_character",
            description="A Soul character's training status.",
            tags=(_C,),
            input_schema={
                "soul_id": {
                    "type": "string",
                    "required": True,
                    "description": "soul_id from list_higgsfield_characters or training.",
                    "example": "",
                }
            },
            display_param="soul_id",
        ),
        client_op(
            "list_higgsfield_elements",
            "list_elements",
            description=(
                "Your reference elements (saved characters, places, props). Put "
                ">> in a prompt to place one: Higgsfield injects it."
            ),
            tags=(_C,),
            input_schema={
                "cursor": {
                    "type": "number",
                    "required": False,
                    "description": "next_cursor from the previous page.",
                    "example": 0,
                },
                "size": _SIZE,
            },
            display_param="cursor",
        ),
        client_op(
            "get_higgsfield_element",
            "get_element",
            description="One reference element by id.",
            tags=(_C,),
            input_schema={
                "element_id": {
                    "type": "string",
                    "required": True,
                    "description": "Element id from list_higgsfield_elements.",
                    "example": "",
                }
            },
            display_param="element_id",
        ),
        client_op(
            "create_higgsfield_element",
            "create_element",
            description=(
                "Save images as a reusable element (character, environment or "
                "prop) for Nano Banana, GPT Image, Seedream, Seedance, Kling and "
                "Cinema Studio generations."
            ),
            parallelizable=False,
            tags=(_C,),
            input_schema={
                "images": {
                    "type": "array",
                    "items": {},
                    "required": True,
                    "description": "media_ids, https image URLs, or {id, url, type} objects.",
                    "example": ["b7e2a1c4-5d6f-4a8b-9c0d-1e2f3a4b5c6d"],
                },
                "name": {
                    "type": "string",
                    "required": False,
                    "description": "Element name (max 32 characters).",
                    "example": "red-sneaker",
                },
                "category": {
                    "type": "string",
                    "required": False,
                    "description": "auto (default), character, environment, prop or other.",
                    "example": "auto",
                },
                "description": {
                    "type": "string",
                    "required": False,
                    "description": "Free-form note.",
                    "example": "",
                },
            },
            display_param="name",
        ),
        client_op(
            "delete_higgsfield_element",
            "delete_element",
            description="Delete a reference element everywhere, permanently.",
            destructive=True,
            parallelizable=False,
            tags=(_C,),
            input_schema={
                "element_id": {
                    "type": "string",
                    "required": True,
                    "description": "Element id from list_higgsfield_elements.",
                    "example": "",
                }
            },
            display_param="element_id",
        ),
        client_op(
            "clone_higgsfield_voice",
            "clone_voice",
            description=(
                "Clone a voice from 10 s to 3 min of clear speech (a local audio "
                "file or an uploaded audio media_id). The voice is ready when "
                "list_higgsfield_voices shows it completed. Uses credits."
            ),
            parallelizable=False,
            tags=(_C,),
            input_schema={
                "name": {
                    "type": "string",
                    "required": True,
                    "description": "Voice name.",
                    "example": "My narrator",
                },
                "file_path": {
                    "type": "string",
                    "required": False,
                    "description": "Local audio file to upload.",
                    "example": "C:/Users/me/voice.m4a",
                },
                "audio_media_id": {
                    "type": "string",
                    "required": False,
                    "description": "Already uploaded audio media_id.",
                    "example": "",
                },
                "description": {
                    "type": "string",
                    "required": False,
                    "description": "Note about the voice.",
                    "example": "",
                },
            },
            display_param="name",
        ),
    ]


_A = "higgsfield_account"


def _account() -> List[Operation]:
    return [
        client_op(
            "get_higgsfield_balance",
            "get_balance",
            description="Credits available and the current plan.",
            tags=(_A, _U),
            input_schema={},
            display_param=None,
        ),
        client_op(
            "list_higgsfield_transactions",
            "list_transactions",
            description="Credit transactions (spend, refund, grant), newest first.",
            tags=(_A,),
            input_schema={
                "cursor": {
                    "type": "integer",
                    "required": False,
                    "description": "next_cursor from the previous page.",
                    "example": 0,
                },
                "size": _SIZE,
            },
            display_param="cursor",
        ),
        client_op(
            "list_higgsfield_workspaces",
            "list_workspaces",
            description="Workspaces you can use (private and team), their credits, and which one is selected.",
            tags=(_A,),
            input_schema={},
            display_param=None,
        ),
        client_op(
            "select_higgsfield_workspace",
            "select_workspace",
            description=(
                "Bill and read from another workspace (a team's), or clear=true "
                "to go back to the private one. Stays selected until changed."
            ),
            parallelizable=False,
            tags=(_A,),
            input_schema={
                "workspace_id": {
                    "type": "string",
                    "required": False,
                    "description": "Workspace id from list_higgsfield_workspaces.",
                    "example": "",
                },
                "clear": {
                    "type": "boolean",
                    "required": False,
                    "description": "Return to the private workspace.",
                    "example": False,
                },
            },
            display_param="workspace_id",
        ),
        client_op(
            "get_higgsfield_plans",
            "get_plans",
            description=(
                "Plans and credit packs with their checkout links, for when the "
                "user wants to upgrade or buy credits. Buys nothing."
            ),
            tags=(_A,),
            input_schema={
                "intent": {
                    "type": "string",
                    "required": False,
                    "description": "upgrade, topup, auto_refill or trial.",
                    "example": "topup",
                }
            },
            display_param="intent",
        ),
    ]


_AN = "higgsfield_analysis"


def _analysis() -> List[Operation]:
    return [
        client_op(
            "analyze_higgsfield_video",
            "analyze_video",
            description=(
                "Start a scene-by-scene analysis of an uploaded video or a "
                "YouTube video (3-5 minutes; shorter clips are more accurate)."
            ),
            parallelizable=False,
            tags=(_AN,),
            input_schema={
                "video_id": {
                    **_MEDIA_ID,
                    "required": False,
                    "description": "Uploaded video media_id.",
                },
                "youtube_url": {
                    "type": "string",
                    "required": False,
                    "description": "A youtube.com or youtu.be link.",
                    "example": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                },
            },
            display_param="youtube_url",
        ),
        client_op(
            "get_higgsfield_video_analysis",
            "get_video_analysis",
            description="A video analysis's status and, once completed, its scenes.",
            tags=(_AN,),
            input_schema={
                "analysis_id": {
                    "type": "string",
                    "required": True,
                    "description": "Id from analyze_higgsfield_video or the analyses list.",
                    "example": "",
                }
            },
            display_param="analysis_id",
        ),
        client_op(
            "list_higgsfield_video_analyses",
            "list_video_analyses",
            description="Your video analyses, newest first.",
            tags=(_AN,),
            input_schema={
                "cursor": {
                    "type": "number",
                    "required": False,
                    "description": "Cursor from the previous page.",
                    "example": 0,
                },
                "size": _SIZE,
            },
            display_param="cursor",
        ),
        client_op(
            "predict_higgsfield_virality",
            "predict_virality",
            description=(
                "Predict a video's viral potential: hook strength, attention, "
                "retention risk and engagement. Uses credits."
            ),
            parallelizable=False,
            tags=(_AN,),
            input_schema={
                "video_id": {
                    **_MEDIA_ID,
                    "description": "Uploaded video media_id or finished video job_id.",
                }
            },
            display_param="video_id",
        ),
        client_op(
            "create_higgsfield_clips",
            "create_clips",
            description=(
                "Turn YouTube videos into short clips with subtitles (can take "
                "30+ minutes). Ask how many clips, which aspect and font first. "
                "Uses credits."
            ),
            parallelizable=False,
            tags=(_AN,),
            input_schema={
                "youtube_urls": {
                    "type": "array",
                    "items": {"type": "string"},
                    "required": True,
                    "description": "YouTube video URLs.",
                    "example": ["https://www.youtube.com/watch?v=dQw4w9WgXcQ"],
                },
                "clips_num": {
                    "type": "integer",
                    "required": False,
                    "description": "How many clips.",
                    "example": 5,
                },
                "clip_aspect": {
                    "type": "string",
                    "required": False,
                    "description": "9:16, 1:1 or 16:9.",
                    "example": "9:16",
                },
                "subtitle_font": {
                    "type": "string",
                    "required": False,
                    "description": "Such as Noto Sans, Noto Serif, IBM Plex Sans.",
                    "example": "Noto Sans",
                },
            },
            display_param="youtube_urls",
        ),
        client_op(
            "get_higgsfield_clips",
            "get_clips",
            description="Progress and results of a clip job.",
            tags=(_AN,),
            input_schema={
                "job_id": {
                    **_JOB_ID,
                    "description": "Clip job id from create_higgsfield_clips or the clip jobs list.",
                }
            },
            display_param="job_id",
        ),
        client_op(
            "list_higgsfield_clip_jobs",
            "list_clip_jobs",
            description="Your recent clip jobs.",
            tags=(_AN,),
            input_schema={
                "cursor": _CURSOR,
                "limit": {**_SIZE, "description": "Most jobs."},
            },
            display_param="cursor",
        ),
    ]


_T = "higgsfield_tiktok"


def _tiktok() -> List[Operation]:
    return [
        client_op(
            "list_higgsfield_tiktok_accounts",
            "list_tiktok_accounts",
            description="TikTok accounts connected to Higgsfield, with connector_id and status.",
            tags=(_T,),
            input_schema={},
            display_param=None,
        ),
        client_op(
            "connect_higgsfield_tiktok",
            "connect_tiktok",
            description="A link for the user to connect a TikTok account to Higgsfield (expires in ~10 minutes).",
            parallelizable=False,
            tags=(_T,),
            input_schema={
                "name": {
                    "type": "string",
                    "required": False,
                    "description": "Label, only for a second account.",
                    "example": "",
                }
            },
            display_param="name",
        ),
        client_op(
            "prepare_higgsfield_tiktok_post",
            "prepare_tiktok_post",
            description=(
                "Step 1 of a TikTok post: checks a Higgsfield-hosted video or "
                "photos and returns the privacy options and declarations the "
                "user must choose. Photos must be JPEG/WebP (not PNG)."
            ),
            parallelizable=False,
            tags=(_T,),
            input_schema={
                "connector_id": {
                    "type": "string",
                    "required": True,
                    "description": "From list_higgsfield_tiktok_accounts.",
                    "example": "",
                },
                "media_type": {
                    "type": "string",
                    "required": True,
                    "description": "VIDEO or PHOTO.",
                    "example": "VIDEO",
                },
                "mode": {
                    "type": "string",
                    "required": False,
                    "description": "UPLOAD_TO_DRAFT (default) or DIRECT_POST.",
                    "example": "UPLOAD_TO_DRAFT",
                },
                "video_url": {
                    "type": "string",
                    "required": False,
                    "description": "Higgsfield result URL (VIDEO).",
                    "example": "",
                },
                "photo_images": {
                    "type": "array",
                    "items": {"type": "string"},
                    "required": False,
                    "description": "Higgsfield-hosted image URLs (PHOTO).",
                    "example": [],
                },
                "title": {
                    "type": "string",
                    "required": False,
                    "description": "Caption.",
                    "example": "",
                },
                "description": {
                    "type": "string",
                    "required": False,
                    "description": "Longer description.",
                    "example": "",
                },
                "privacy_level": {
                    "type": "string",
                    "required": False,
                    "description": "Only if the user said it.",
                    "example": "",
                },
                "is_aigc": {
                    "type": "boolean",
                    "required": False,
                    "description": "AI-generated media.",
                    "example": True,
                },
                "options": {
                    **_OPTIONS,
                    "description": "More fields (allow_comment, allow_duet, allow_stitch...).",
                },
            },
            display_param="media_type",
        ),
        client_op(
            "publish_higgsfield_tiktok_post",
            "publish_tiktok_post",
            description=(
                "Step 2: publish a prepared post (or save it to TikTok drafts) "
                "with the choices the user confirmed."
            ),
            destructive=True,
            parallelizable=False,
            tags=(_T,),
            input_schema={
                "connector_id": {
                    "type": "string",
                    "required": True,
                    "description": "The account used in step 1.",
                    "example": "",
                },
                "publish_session_id": {
                    "type": "string",
                    "required": True,
                    "description": "From prepare_higgsfield_tiktok_post.",
                    "example": "",
                },
                "media_type": {
                    "type": "string",
                    "required": True,
                    "description": "VIDEO or PHOTO.",
                    "example": "VIDEO",
                },
                "mode": {
                    "type": "string",
                    "required": False,
                    "description": "Same mode as step 1.",
                    "example": "UPLOAD_TO_DRAFT",
                },
                "privacy_level": {
                    "type": "string",
                    "required": False,
                    "description": "Required for DIRECT_POST, from step 1's options.",
                    "example": "",
                },
                "title": {
                    "type": "string",
                    "required": False,
                    "description": "Caption.",
                    "example": "",
                },
                "description": {
                    "type": "string",
                    "required": False,
                    "description": "Longer description.",
                    "example": "",
                },
                "is_aigc": {
                    "type": "boolean",
                    "required": False,
                    "description": "AI-generated media.",
                    "example": True,
                },
                "publish_token": {
                    "type": "string",
                    "required": False,
                    "description": "Filled in from step 1 automatically.",
                    "example": "",
                },
                "options": {
                    **_OPTIONS,
                    "description": "The confirmations step 1 required, music and other fields.",
                },
            },
            display_param="publish_session_id",
        ),
        client_op(
            "get_higgsfield_tiktok_post_status",
            "get_tiktok_post_status",
            description="Processing status of a TikTok post.",
            tags=(_T,),
            input_schema={
                "connector_id": {
                    "type": "string",
                    "required": True,
                    "description": "The posting account.",
                    "example": "",
                },
                "publish_id": {
                    "type": "string",
                    "required": True,
                    "description": "From publish_higgsfield_tiktok_post.",
                    "example": "",
                },
            },
            display_param="publish_id",
        ),
    ]


_X = "higgsfield_tools"


def _tools() -> List[Operation]:
    return [
        client_op(
            "list_higgsfield_tools",
            "list_tools",
            description=(
                "Every Higgsfield tool this account offers (websites, 3D scenes, "
                "GPU, canvas, ads studio, workflows...), filtered by words."
            ),
            tags=(_X, _U),
            input_schema={
                "query": {
                    "type": "string",
                    "required": False,
                    "description": "Words the tool name or description must contain.",
                    "example": "website",
                }
            },
            display_param="query",
        ),
        client_op(
            "describe_higgsfield_tool",
            "describe_tool",
            description="One Higgsfield tool's full description and input schema.",
            tags=(_X,),
            input_schema={
                "name": {
                    "type": "string",
                    "required": True,
                    "description": "Tool name from list_higgsfield_tools.",
                    "example": "create_website",
                }
            },
            display_param="name",
        ),
        client_op(
            "call_higgsfield_tool",
            "call_any_tool",
            description=(
                "Run any Higgsfield tool by name with its arguments (read its "
                "schema with describe_higgsfield_tool first). Use for what no "
                "other Higgsfield operation covers."
            ),
            destructive=True,
            parallelizable=False,
            tags=(_X, _U),
            input_schema={
                "name": {
                    "type": "string",
                    "required": True,
                    "description": "Tool name.",
                    "example": "list_websites",
                },
                "arguments": {
                    "type": "object",
                    "required": False,
                    "description": "Arguments by the tool's exact names.",
                    "example": {},
                },
            },
            display_param="name",
        ),
    ]


def build_operations() -> List[Operation]:
    return (
        _generate()
        + _jobs()
        + _media()
        + _models()
        + _characters()
        + _account()
        + _analysis()
        + _tiktok()
        + _tools()
    )
