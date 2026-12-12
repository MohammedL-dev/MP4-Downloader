import hashlib
import pytest
import requests

import installer_gui


class _Response:
    status_code = 200
    url = "https://release-assets.githubusercontent.com/example"
    headers = {"Content-Length": "4"}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def raise_for_status(self):
        return None

    def iter_content(self, _chunk_size):
        yield b"data"


class _RetrySession:
    def __init__(self):
        self.calls = 0
        self.timeouts = []

    def get(self, _url, **kwargs):
        self.calls += 1
        self.timeouts.append(kwargs["timeout"])
        if self.calls == 1:
            raise requests.exceptions.ConnectTimeout("private signed URL should not be shown")
        return _Response()


def _asset():
    return {
        "name": installer_gui.PACKAGE_ASSET,
        "browser_download_url": (
            f"https://github.com/{installer_gui.REPOSITORY}/releases/download/v2.2.0/"
            f"{installer_gui.PACKAGE_ASSET}"
        ),
        "size": 4,
    }


def test_download_retries_temporary_connect_timeout(tmp_path, monkeypatch):
    session = _RetrySession()
    monkeypatch.setattr(installer_gui.time, "sleep", lambda _delay: None)
    destination = tmp_path / "asset.zip"

    installer_gui._download_asset(_asset(), destination, session=session)

    assert session.calls == 2
    assert session.timeouts[0] == installer_gui.DOWNLOAD_TIMEOUT
    assert destination.read_bytes() == b"data"
    assert not destination.with_suffix(".zip.part").exists()


def test_download_exhaustion_uses_short_message_and_cleans_partial_file(tmp_path, monkeypatch):
    class _AlwaysTimeout:
        calls = 0

        def get(self, *_args, **_kwargs):
            self.calls += 1
            raise requests.exceptions.ConnectTimeout("https://release-assets.githubusercontent.com/private?sig=secret")

    session = _AlwaysTimeout()
    monkeypatch.setattr(installer_gui.time, "sleep", lambda _delay: None)
    destination = tmp_path / "asset.zip"

    with pytest.raises(RuntimeError) as caught:
        installer_gui._download_asset(_asset(), destination, session=session, label="Downloading checksum")

    assert session.calls == installer_gui.DOWNLOAD_MAX_ATTEMPTS
    assert "release-assets.githubusercontent.com" not in str(caught.value)
    assert "secret" not in str(caught.value)
    assert not destination.exists()
    assert not destination.with_suffix(".zip.part").exists()


def test_download_uses_github_api_digest_without_downloading_sidecar(tmp_path, monkeypatch):
    payload = b"verified release package"
    digest = hashlib.sha256(payload).hexdigest()
    release = {
        "version": "2.2.0",
        "package": {"digest": "sha256:" + digest},
        "checksum": {"browser_download_url": "should-not-be-used"},
    }
    calls = []

    def fake_download(asset, destination, **_kwargs):
        calls.append(asset)
        destination.write_bytes(payload)

    monkeypatch.setattr(installer_gui, "_download_asset", fake_download)
    monkeypatch.setattr(installer_gui, "validate_release_archive", lambda *_args: ({"version": "2.2.0"}, []))

    bundle, manifest, verified = installer_gui.download_and_verify_release(release, tmp_path)

    assert bundle.read_bytes() == payload
    assert manifest == {"version": "2.2.0"}
    assert verified == []
    assert calls == [release["package"]]


def test_api_digest_mismatch_fails_closed(tmp_path, monkeypatch):
    bundle = tmp_path / "package.zip"
    bundle.write_bytes(b"actual bytes")
    release = {
        "version": "2.2.0",
        "package": {"digest": "sha256:" + ("0" * 64)},
    }
    monkeypatch.setattr(installer_gui, "validate_release_archive", lambda *_args: ({}, []))

    with pytest.raises(ValueError, match="failed its published SHA-256 checksum"):
        installer_gui.verify_downloaded_package(bundle, None, release)


def test_sidecar_remains_fallback_when_api_digest_is_unavailable(tmp_path, monkeypatch):
    payload = b"actual bytes"
    expected = hashlib.sha256(payload).hexdigest()
    bundle = tmp_path / "package.zip"
    checksum = tmp_path / "package.zip.sha256"
    bundle.write_bytes(payload)
    checksum.write_text(expected + "  " + installer_gui.PACKAGE_ASSET, encoding="ascii")
    release = {"version": "2.2.0", "package": {}}
    monkeypatch.setattr(installer_gui, "validate_release_archive", lambda *_args: ({"version": "2.2.0"}, []))

    manifest, verified = installer_gui.verify_downloaded_package(bundle, checksum, release)

    assert manifest == {"version": "2.2.0"}
    assert verified == []


def test_connection_timeout_message_is_short_and_does_not_expose_signed_url():
    error = requests.exceptions.ConnectTimeout(
        "HTTPSConnectionPool(host='release-assets.githubusercontent.com'): private?sig=secret-token"
    )

    message = installer_gui.format_setup_failure(error)

    assert len(message) < 250
    assert "GitHub's download server" in message
    assert "release-assets.githubusercontent.com" not in message
    assert "secret-token" not in message
