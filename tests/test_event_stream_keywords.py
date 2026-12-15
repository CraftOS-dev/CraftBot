# -*- coding: utf-8 -*-
"""
Keywords that label a long action output saved to a temp file.

EventStream._extract_keywords used scikit-learn's TfidfVectorizer
(stop_words="english", ngram_range=(1, 2)). Importing it at start-up loaded
scipy, joblib, threadpoolctl and pandas: 154 of the 190 native libraries
`import app.main` pulled in, each one evaluated again by macOS after a reboot.
It is now plain Python. The expected values below are what the scikit-learn
version returned for the same input, so the pointer text the agent sees has not
changed.
"""

import subprocess
import sys
from pathlib import Path

import pytest

from agent_core.core.impl.event_stream._stop_words import ENGLISH_STOP_WORDS
from agent_core.core.impl.event_stream.event_stream import (
    MAX_EVENT_INLINE_CHARS,
    EventStream,
)


PIP_LOG = (
    "Collecting requests\n"
    "  Downloading requests-2.32.3-py3-none-any.whl\n"
    "Collecting urllib3\n"
    "  Downloading urllib3-2.2.2-py3-none-any.whl\n"
    "Installing collected packages: urllib3, requests\n"
    "Successfully installed requests-2.32.3 urllib3-2.2.2"
)
ERRORS = "error: timeout connecting to db; error: timeout connecting to cache"


@pytest.mark.parametrize(
    "message, top_n, expected",
    [
        ("", 5, []),
        (None, 5, []),
        ("   \n\t ", 5, []),
        # Only stop words, or only one-character tokens: nothing to rank.
        ("The and of it is to be or not to be.", 5, []),
        ("a b c I x", 5, []),
        (PIP_LOG, 5, ["requests", "urllib3", "32", "collecting", "downloading"]),
        # Equal counts come out in alphabetical order.
        (
            "gamma beta alpha gamma beta alpha",
            5,
            ["alpha", "beta", "beta alpha", "gamma", "gamma beta"],
        ),
        (
            "Café café CAFÉ naïve résumé",
            5,
            ["café", "café café", "café naïve", "naïve", "naïve résumé"],
        ),
        (
            "東京 タワー 東京 Привет мир привет",
            5,
            ["привет", "東京", "мир", "мир привет", "привет мир"],
        ),
        (
            "user_id user_id order_total v1.2.3 🚀 🚀",
            5,
            [
                "user_id",
                "order_total",
                "order_total v1",
                "user_id order_total",
                "user_id user_id",
            ],
        ),
        (ERRORS, 3, ["connecting", "error", "error timeout"]),
        (
            ERRORS,
            10,
            [
                "connecting",
                "error",
                "error timeout",
                "timeout",
                "timeout connecting",
                "cache",
                "connecting cache",
                "connecting db",
                "db",
                "db error",
            ],
        ),
    ],
)
def test_keywords_match_the_scikit_learn_version(message, top_n, expected):
    assert EventStream._extract_keywords(message, top_n=top_n) == expected


def test_stop_words_are_scikit_learns_list():
    assert isinstance(ENGLISH_STOP_WORDS, frozenset)
    assert len(ENGLISH_STOP_WORDS) == 318
    assert {"the", "and", "yourselves", "amoungst", "bill"} <= ENGLISH_STOP_WORDS
    assert all(w == w.strip().lower() and w for w in ENGLISH_STOP_WORDS)


def test_long_output_pointer_carries_keywords(tmp_path):
    es = EventStream(llm=None, temp_dir=tmp_path / "events")
    message = "Installed kanban board.\n" * 700 + "Warning: board port busy.\n" * 50
    assert len(message) > MAX_EVENT_INLINE_CHARS
    pointer = es._externalize_message(message, action_name="run_shell")
    assert (
        "| keywords: board, installed, installed kanban, kanban, kanban board |"
        in pointer
    )


def test_event_stream_import_does_not_load_scikit_learn():
    """The point of the change: no scikit-learn (or scipy/pandas) at start-up."""
    code = (
        "import sys\n"
        "import agent_core.core.impl.event_stream.event_stream\n"
        "loaded = [m for m in ('sklearn', 'scipy', 'pandas') if m in sys.modules]\n"
        "assert not loaded, loaded\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
