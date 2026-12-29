"""The colors the user gives the CraftBot mascot: kept in CraftBot, sent to
every window, and put into the page so its first paint already has them."""

import json

import pytest

from agent_core.core.impl.onboarding.state import OnboardingState
from app import instance
from app.ui_layer.settings import general_settings

LILAC = {"body": "#D9C7FF", "accent": "#8E57FF"}


@pytest.fixture
def state(monkeypatch):
    import app.onboarding as onboarding

    saved = []
    state = OnboardingState(agent_name="Pixel")
    manager = type(
        "Manager",
        (),
        {"state": state, "save": lambda self: saved.append(state.to_dict())},
    )()
    monkeypatch.setattr(onboarding, "onboarding_manager", manager)
    state.saves = saved
    return state


def test_colors_are_saved_and_read_back(state):
    assert general_settings.get_general_settings()["mascot_colors"] is None
    result = general_settings.update_general_settings({"mascot_colors": LILAC})
    assert result == {"success": True}
    assert general_settings.get_general_settings()["mascot_colors"] == LILAC
    assert OnboardingState.from_dict(state.saves[-1]).mascot_colors == LILAC
    # Back to the original ones. The name is left alone.
    general_settings.update_general_settings({"mascot_colors": None})
    assert (state.mascot_colors, state.agent_name) == (None, "Pixel")


@pytest.mark.parametrize(
    "colors",
    [
        "red",
        {"body": "#D9C7FF"},
        {"body": "#D9C7FF", "accent": "red"},
        {"body": "#D9C7FF</script>", "accent": "#8E57FF"},
        {"body": 7, "accent": "#8E57FF"},
    ],
)
def test_anything_but_two_colors_is_refused(state, colors):
    result = general_settings.update_general_settings({"mascot_colors": colors})
    assert not result["success"] and "#RRGGBB" in result["error"]
    assert state.mascot_colors is None and state.saves == []


def _page(tmp_path, monkeypatch, saved):
    file = tmp_path / "onboarding_config.json"
    file.write_text(saved, encoding="utf-8")
    monkeypatch.setattr(instance, "ONBOARDING_FILE", file)
    html = instance.inject_runtime_config(b"<head></head>", 7926).decode()
    script = html.removeprefix("<head><script>window.__CRAFTBOT__=")
    return json.loads(script.removesuffix("</script></head>"))


def test_the_page_has_the_colors_before_it_asks(tmp_path, monkeypatch):
    saved = json.dumps(OnboardingState(mascot_colors=LILAC).to_dict())
    assert _page(tmp_path, monkeypatch, saved) == {
        "backendPort": 7926,
        "mascotColors": LILAC,
    }


@pytest.mark.parametrize(
    "saved",
    [
        "{}",
        "not json",
        '{"mascot_colors": {"body": "#D9C7FF"}}',
        '{"mascot_colors": {"body": "</script><script>", "accent": "#8E57FF"}}',
    ],
)
def test_a_damaged_file_gives_the_original_colors(tmp_path, monkeypatch, saved):
    assert _page(tmp_path, monkeypatch, saved)["mascotColors"] is None


def test_the_page_reads_the_file_the_backend_writes():
    from agent_core.core.impl.onboarding.config import (
        DEFAULT_ONBOARDING_CONFIG_FILENAME,
    )
    from app import paths

    kept = paths.STATE_ROOT / DEFAULT_ONBOARDING_CONFIG_FILENAME
    assert instance.ONBOARDING_FILE == kept
