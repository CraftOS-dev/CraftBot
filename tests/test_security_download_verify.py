"""Verify downloads: run-time downloads must match their publisher's checksum."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import urllib.request

import pytest

from app.security import download_verify
from app.security.download_verify import DownloadVerificationError
from app.security.policy import SecurityStore, set_store_for_tests

PAYLOAD = b"the real program"
GOOD = hashlib.sha256(PAYLOAD).hexdigest()
BAD = hashlib.sha256(b"something else").hexdigest()


@pytest.fixture
def store(tmp_path):
    store = SecurityStore(tmp_path / "security.json")
    set_store_for_tests(store)
    yield store
    set_store_for_tests(None)


@pytest.fixture
def metadata(monkeypatch):
    """Stub publisher metadata: url -> bytes. Records every fetch."""
    served = {}
    fetched = []

    def fake(url, *, accept=""):
        fetched.append(url)
        if url not in served:
            raise OSError(f"404 {url}")
        return served[url]

    monkeypatch.setattr(download_verify, "_fetch", fake)
    return served, fetched


def release(name, digest, url="https://github.com/o/r/releases/download/v1/"):
    return json.dumps(
        {
            "tag_name": "v1",
            "assets": [
                {"name": name, "digest": digest, "browser_download_url": url + name}
            ],
        }
    ).encode()


# ── the checks themselves ──


def test_github_asset_digest(metadata):
    served, _ = metadata
    served["https://api.github.com/repos/o/r/releases/latest"] = release("tool", f"sha256:{GOOD}")
    url, digest = download_verify.github_release_asset("o/r", "tool")
    assert url.endswith("/v1/tool") and digest == GOOD


@pytest.mark.parametrize("digest", ["", "md5:abc", "sha256:nothex"])
def test_github_asset_without_a_usable_digest_fails(metadata, digest):
    served, _ = metadata
    served["https://api.github.com/repos/o/r/releases/latest"] = release("tool", digest)
    with pytest.raises(DownloadVerificationError):
        download_verify.github_release_asset("o/r", "tool")


def test_github_asset_missing_fails(metadata):
    served, _ = metadata
    served["https://api.github.com/repos/o/r/releases/latest"] = release("other", f"sha256:{GOOD}")
    with pytest.raises(DownloadVerificationError):
        download_verify.github_release_asset("o/r", "tool")


def test_check_file(tmp_path):
    good = tmp_path / "good"
    good.write_bytes(PAYLOAD)
    download_verify.check_file(str(good), GOOD, "good")
    bad = tmp_path / "bad"
    bad.write_bytes(b"tampered")
    with pytest.raises(DownloadVerificationError):
        download_verify.check_file(str(bad), GOOD, "bad")
    assert not bad.exists()


def test_enabled_follows_the_setting(store):
    assert download_verify.enabled() is False
    store.update({"verify_downloads": True})
    assert download_verify.enabled() is True


# ── cloudflared ──


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


@pytest.fixture
def cloudflared(tmp_path, monkeypatch):
    import sys

    from app.agent_app import sharing

    monkeypatch.setattr(sys, "platform", "linux")
    channel = sharing.TunnelChannel(terminate=lambda _p: None)
    monkeypatch.setattr(sharing.TunnelChannel, "_BIN_DIR", tmp_path / "bin")
    monkeypatch.setattr(channel, "_cloudflared_path", lambda: None)
    downloaded = []

    def fake_urlopen(request, timeout=None, context=None):
        downloaded.append(request.full_url)
        return _Response(PAYLOAD)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return channel, downloaded, tmp_path / "bin" / "cloudflared"


API = "https://api.github.com/repos/cloudflare/cloudflared/releases/latest"


def test_cloudflared_unchecked_when_off(store, metadata, cloudflared):
    _, fetched = metadata
    channel, downloaded, target = cloudflared
    assert asyncio.run(channel._ensure_cloudflared()) == str(target)
    assert fetched == []
    assert downloaded == [channel._CLOUDFLARED_URLS["linux"]]


def test_cloudflared_matching_digest_installs_that_release(store, metadata, cloudflared):
    served, _ = metadata
    channel, downloaded, target = cloudflared
    store.update({"verify_downloads": True})
    served[API] = release("cloudflared-linux-amd64", f"sha256:{GOOD}")
    assert asyncio.run(channel._ensure_cloudflared()) == str(target)
    assert target.read_bytes() == PAYLOAD
    assert downloaded == ["https://github.com/o/r/releases/download/v1/cloudflared-linux-amd64"]


def test_cloudflared_mismatch_is_not_installed(store, metadata, cloudflared):
    served, _ = metadata
    channel, _, target = cloudflared
    store.update({"verify_downloads": True})
    served[API] = release("cloudflared-linux-amd64", f"sha256:{BAD}")
    assert asyncio.run(channel._ensure_cloudflared()) is None
    assert not target.exists()


def test_cloudflared_without_a_digest_is_not_installed(store, metadata, cloudflared):
    channel, downloaded, target = cloudflared
    store.update({"verify_downloads": True})
    assert asyncio.run(channel._ensure_cloudflared()) is None
    assert downloaded == [] and not target.exists()


def test_a_checksum_that_cannot_be_looked_up_names_the_setting(monkeypatch):
    from app.security import download_verify

    def refuse(*a, **k):
        raise OSError("HTTP Error 403: rate limit exceeded")

    monkeypatch.setattr(download_verify, "_json", refuse, raising=False)
    monkeypatch.setattr(download_verify.urllib.request, "urlopen", refuse, raising=False)
    try:
        download_verify.github_release_asset("cloudflare/cloudflared", "cloudflared-linux-amd64")
    except download_verify.DownloadVerificationError as exc:
        assert "Verify programs CraftBot downloads" in str(exc)
        assert "try again later" in str(exc)
    else:
        raise AssertionError("expected a verification error")
