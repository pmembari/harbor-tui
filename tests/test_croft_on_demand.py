"""Croft installs only after Code Space is clicked, without sudo or build-time assets."""
from __future__ import annotations

import asyncio
import hashlib
import io
import os
from pathlib import Path
import tarfile
from unittest.mock import patch

import pytest

from tui_platform import croft_launcher
from tui_platform.workspace import PlatformWorkspace


TARGET = "x86_64-unknown-linux-musl"
ARCHIVE = f"croft-{TARGET}.tar.gz"


class Response(io.BytesIO):
    def __init__(self, data, *, report_length=True):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))} if report_length else {}


def release(software=b"test croft executable", *, symlink=False):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as archive:
        member = tarfile.TarInfo(f"croft-{TARGET}/croft")
        if symlink:
            member.type = tarfile.SYMTYPE
            member.linkname = "/etc/passwd"
            archive.addfile(member)
        else:
            member.size = len(software)
            archive.addfile(member, io.BytesIO(software))
    compressed = data.getvalue()
    manifest = f"{hashlib.sha256(compressed).hexdigest()}  {ARCHIVE}\n".encode()
    return compressed, manifest


def setup_installer(monkeypatch, tmp_path):
    destination = tmp_path / "persistent-volume" / "bin" / "croft"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TUI_PLATFORM_CROFT_BIN", str(destination))
    monkeypatch.setattr(croft_launcher.platform, "system", lambda: "Linux")
    monkeypatch.setattr(croft_launcher.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(croft_launcher.shutil, "which", lambda _: None)
    return destination


def test_on_click_installs_verifies_and_reuses_persistent_binary(monkeypatch, tmp_path):
    destination = setup_installer(monkeypatch, tmp_path)
    binary = b"standalone pinned Croft binary"
    compressed, manifest = release(binary)
    urls = []
    statuses = []

    def opener(url, timeout):
        urls.append(url)
        return Response(manifest if url.endswith("/SHA256SUMS") else compressed)

    monkeypatch.setattr(croft_launcher, "urlopen", opener)
    assert croft_launcher.install_croft(lambda message, percent: statuses.append((message, percent))) == str(destination)
    assert destination.read_bytes() == binary
    assert os.access(destination, os.X_OK)
    assert statuses[0][1] == 5 and statuses[-1][1] == 100
    assert len(urls) == 2
    # Second click must not download or install again.
    assert croft_launcher.install_croft() == str(destination)
    assert len(urls) == 2


def test_corrupt_archive_fails_closed_then_retry_succeeds(monkeypatch, tmp_path):
    destination = setup_installer(monkeypatch, tmp_path)
    compressed, manifest = release()
    invalid_manifest = f"{'0' * 64}  {ARCHIVE}\n".encode()
    active = [invalid_manifest]

    def opener(url, timeout):
        return Response(active[0] if url.endswith("/SHA256SUMS") else compressed)

    monkeypatch.setattr(croft_launcher, "urlopen", opener)
    with pytest.raises(RuntimeError, match="SHA256 checksum mismatch"):
        croft_launcher.install_croft()
    assert not destination.exists()
    assert not list(destination.parent.glob(".croft-*"))
    active[0] = manifest
    assert croft_launcher.install_croft() == str(destination)
    assert destination.is_file()


def test_refuses_symlink_in_archive(monkeypatch, tmp_path):
    destination = setup_installer(monkeypatch, tmp_path)
    compressed, manifest = release(symlink=True)
    monkeypatch.setattr(croft_launcher, "urlopen",
                        lambda url, timeout: Response(manifest if url.endswith("SHA256SUMS") else compressed))
    with pytest.raises(RuntimeError, match="invalid executable"):
        croft_launcher.install_croft()
    assert not destination.exists()


def test_refuses_oversized_download_before_writing_binary(monkeypatch, tmp_path):
    destination = setup_installer(monkeypatch, tmp_path)
    compressed, manifest = release()

    def opener(url, timeout):
        if url.endswith("SHA256SUMS"):
            return Response(manifest)
        result = Response(compressed)
        result.headers["Content-Length"] = str(croft_launcher.MAX_ARCHIVE_BYTES + 1)
        return result

    monkeypatch.setattr(croft_launcher, "urlopen", opener)
    with pytest.raises(RuntimeError, match="size limit"):
        croft_launcher.install_croft()
    assert not destination.exists()


def test_no_automatic_croft_install_at_build_or_app_mount():
    root = Path(__file__).parents[1]
    task = (root / "Taskfile.yml").read_text()
    docker = (root / "Dockerfile.kitty").read_text()
    workspace = (root / "src/tui_platform/workspace.py").read_text()
    catalog = (root / "src/tui_platform/host_apps_widget.py").read_text()
    assert "task: croft:install" not in task
    assert "COPY --from=croft-release" not in docker
    assert "RUN croft --version" not in docker
    assert "await asyncio.to_thread(install_croft, self._croft_download_progress)" in workspace
    assert 'id="apps-croft-retry"' in catalog
    assert 'id="apps-croft-progress"' in catalog
    assert "exclusive=False" in catalog


def test_click_failure_shows_retry_and_success_hides_installer(monkeypatch):
    # This test covers the legacy Rust fallback path, now explicitly opt-in.
    monkeypatch.setenv("TUI_PLATFORM_CODE_SPACE_ENGINE", "rust")
    async def scenario():
        app = PlatformWorkspace()
        async with app.run_test() as pilot:
            app.switch_platform("code")
            with patch("tui_platform.croft_launcher.croft_executable", return_value=None), \
                 patch("tui_platform.croft_launcher.install_croft",
                       side_effect=RuntimeError("fake offline connection")):
                await app._load_code()
                assert app.query_one("#apps-croft-retry").display
                assert not app.query_one("#apps-croft-progress").display
                assert "offline connection" in str(app.query_one("#apps-croft-install-status").render())
            with patch("tui_platform.croft_launcher.croft_executable", return_value=None), \
                 patch("tui_platform.croft_launcher.install_croft", return_value="/tmp/croft"), \
                 patch("tui_platform.croft_launcher.launch_croft", return_value=0):
                await app._load_code()
                assert not app.query_one("#apps-croft-retry").display
                assert not app.query_one("#apps-croft-install-status").display

    asyncio.run(scenario())
