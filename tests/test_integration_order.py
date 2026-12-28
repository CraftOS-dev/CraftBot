"""Users see the most used integrations first, with related tools together."""

from pathlib import Path

import pytest

from craftos_integrations import list_all

ROOT = Path(__file__).resolve().parent.parent
ORDER = list_all()


def test_every_integration_has_a_place():
    folders = (ROOT / "craftos_integrations/providers").glob("*/provider.py")
    assert sorted(ORDER) == sorted(path.parent.name for path in folders)


@pytest.mark.parametrize(
    "related",
    [
        [name for name in ORDER if name == "gmail" or name.startswith("google_")],
        [name for name in ORDER if name.startswith("whatsapp_")],
        [name for name in ORDER if name.startswith("telegram_")],
        [name for name in ORDER if name.startswith("lark")],
        ["notion", "obsidian", "evernote"],
    ],
)
def test_related_tools_stay_together(related):
    start = ORDER.index(related[0])
    assert len(related) > 1 and ORDER[start : start + len(related)] == related


def test_popular_tools_lead_and_the_catch_all_closes():
    assert ORDER[0] == "gmail" and ORDER[-1] == "composio"
