"""Every integration shows its brand's logo, never a generic icon."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LOGOS = ROOT / "app/ui_layer/browser/frontend/src/components/integrations"
FILES = {path.stem: path for path in (LOGOS / "icons").glob("*.svg")}
PROVIDERS = sorted(
    re.search(r'^    id = "(\w+)"', path.read_text(encoding="utf-8"), re.M)[1]
    for path in (ROOT / "craftos_integrations/providers").glob("*/provider.py")
)


@pytest.mark.parametrize("integration", PROVIDERS)
def test_has_a_logo(integration):
    component = (LOGOS / "IntegrationIcon.tsx").read_text(encoding="utf-8")
    named = set(re.findall(r"\b(\w+): (?:[A-Z\[]|'lark')", component))
    assert integration in FILES or integration in named


def test_logo_files_can_share_a_page():
    seen = set()
    for name, path in FILES.items():
        svg = path.read_text(encoding="utf-8")
        ids = re.findall(r'\bid="([^"]+)"', svg)
        assert not seen & set(ids), name
        assert set(re.findall(r"url\(#([^)]+)\)", svg)) <= set(ids), name
        assert "<script" not in svg and "http" not in svg.replace(
            "http://www.w3.org/", ""
        )
        seen |= set(ids)


def test_setup_providers_have_a_logo():
    from app.onboarding.interfaces.steps import ProviderStep

    icons = LOGOS.parent / "providers/icons"
    for provider, *_ in ProviderStep.PROVIDERS:
        assert (icons / f"{provider}.svg").is_file(), provider
