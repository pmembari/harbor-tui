"""Croft native Marketplace bridge and verified binary installer regression tests."""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import tarfile
from unittest.mock import patch

import pytest

from tui_platform import croft_extension_marketplace as marketplace
from tui_platform import croft_ui_installer as ui


def fixture_extension(name="python", publisher="ms-python"):
    return {
        "publisher": {"publisherName": publisher, "isDomainVerified": True},
        "extensionName": name,
        "displayName": "Python",
        "shortDescription": "Python language features",
        "categories": ["Programming Languages"],
        "versions": [{
            "version": "2026.1.0",
            "files": [{"assetType": "Microsoft.VisualStudio.Services.Icons.Default",
                       "source": "https://example.com/icon.png"}]
        }],
        "statistics": [
            {"statisticName": "install", "value": 234567},
            {"statisticName": "averagerating", "value": 4.7},
        ]
    }


def test_real_metadata_parser_and_native_compatibility():
    obj = marketplace._parse(fixture_extension())
    assert obj["id"] == "ms-python.python"
    assert obj["publisher"] == "ms-python"
    assert obj["name"] == "Python"
    assert obj["version"] == "2026.1.0"
    assert obj["installs"] == 234567
    assert obj["rating"] == 4.7
    assert obj["verified"]
    assert obj["icon"] == "https://example.com/icon.png"
    assert obj["compatibility"] == "native"
    assert obj["croft_target"] == "lsp-python"


def test_invalid_marketplace_identifier_is_discarded():
    bad = fixture_extension(publisher="../../evil")
    assert marketplace._parse(bad) is None


def test_unsupported_vscode_runtime_is_not_advertised_as_installable():
    obj = marketplace._parse(fixture_extension(name="made-up-runtime", publisher="example"))
    assert obj["compatibility"] == "unsupported"
    assert obj["croft_target"] is None


def test_search_updates_atomic_cache_for_native_panel(tmp_path):
    env = {"HOME": str(tmp_path)}
    def fake_fetch(query):
        assert query == "python"
        return [fixture_extension()]
    results = marketplace.search("python", environ=env, fetcher=fake_fetch)
    root = tmp_path / ".config" / "croft"
    search = json.loads((root / "extension_search.json").read_text())
    native = json.loads((root / "extension_metadata.json").read_text())
    assert search["query"] == "python"
    assert search["results"] == results
    assert native["ms-python.python"]["installs"] == 234567
    assert native["lsp-python"]["publisher"] == "ms-python"
    assert not list(root.glob(".croft-extension-*"))


def test_marketplace_error_is_reported_without_false_results(tmp_path):
    def offline(_query):
        raise OSError("offline")
    assert marketplace.search("rust", environ={"HOME": str(tmp_path)}, fetcher=offline) == []
    root = tmp_path / ".config" / "croft"
    assert not (root / "extension_search.json").exists()
    assert json.loads((root / "extension_error.json").read_text())["query"] == "rust"


def test_native_sync_only_accepts_exact_identity(tmp_path):
    env = {"HOME": str(tmp_path)}
    def fetch(term, exact=False):
        assert exact
        if term == "ms-python.python":
            return [fixture_extension()]
        return []
    marketplace.sync_native(environ=env, fetcher=fetch)
    cache = marketplace._read(marketplace.config_root(env) / "extension_metadata.json")
    assert cache["lsp-python"]["name"] == "Python"
    calls = []
    marketplace.sync_native(environ=env, fetcher=lambda term, exact=False: calls.append(term))
    assert not calls  # 24-hour timestamp cache


def test_custom_croft_verified_install_only_in_user_scope(tmp_path, monkeypatch):
    destination = tmp_path / "custom-croft"
    env = {"HOME": str(tmp_path), "TUI_PLATFORM_CROFT_UI_BIN": str(destination)}
    monkeypatch.setattr(ui, "supported_platform", lambda: True)
    archive_path = "croft-x86_64-unknown-linux-musl/croft"
    software = b"binary fixture"
    binary = io.BytesIO()
    with tarfile.open(fileobj=binary, mode="w:gz") as archive:
        info = tarfile.TarInfo(archive_path)
        info.size = len(software)
        archive.addfile(info, io.BytesIO(software))
    contents = binary.getvalue()
    sha = hashlib.sha256(contents).hexdigest()
    urls = []
    class Response(io.BytesIO):
        pass
    def fake_open(url, timeout):
        urls.append(url)
        if url.endswith("/SHA256SUMS"):
            return Response((sha + "  croft-x86_64-unknown-linux-musl.tar.gz\n").encode())
        return Response(contents)
    monkeypatch.setattr(ui, "urlopen", fake_open)
    assert ui.install_ui(environ=env) == str(destination)
    assert destination.read_bytes() == software
    assert ui.ui_executable(env) == str(destination)
    assert ui.install_ui(environ=env) == str(destination)
    assert len(urls) == 2


def test_tampered_custom_release_not_installed(tmp_path, monkeypatch):
    env = {"HOME": str(tmp_path), "TUI_PLATFORM_CROFT_UI_BIN": str(tmp_path / "bin/croft")}
    monkeypatch.setattr(ui, "supported_platform", lambda: True)
    class Response(io.BytesIO):
        pass
    monkeypatch.setattr(ui, "urlopen", lambda url, timeout: Response(
        b"0" * 64 + b"  croft-x86_64-unknown-linux-musl.tar.gz\n"
        if url.endswith("SHA256SUMS") else b"untrusted bytes"))
    with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
        ui.install_ui(environ=env)
    assert not (tmp_path / "bin/croft").exists()


def test_upstream_croft_fallback_when_custom_absent(tmp_path, monkeypatch):
    from tui_platform import croft_launcher
    monkeypatch.setattr(ui, "ui_executable", lambda: None)
    monkeypatch.setattr(croft_launcher, "_install_path", lambda: tmp_path / "missing")
    monkeypatch.setattr(croft_launcher.shutil, "which", lambda name: "/usr/bin/croft")
    assert croft_launcher.croft_executable() == "/usr/bin/croft"
