"""VS Code declarative compatibility and IntelliSense preflight regressions."""
from __future__ import annotations

import json
from pathlib import Path
import zipfile

import pytest

from tui_platform import croft_vscode_compat as compat
from tui_platform import croft_code_intelligence as intelligence


def _vsix(tmp_path: Path, manifest: dict, documents=None):
    target = tmp_path / "test-extension.vsix"
    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr("extension/package.json", json.dumps(manifest))
        for path, doc in (documents or {}).items():
            archive.writestr("extension/" + path, json.dumps(doc))
    return target


def _package(**extra):
    return {"publisher": "example", "name": "my-extension", "version": "1.0",
            **extra}


def _env(tmp_path):
    return {"HOME": str(tmp_path), "XDG_CONFIG_HOME": str(tmp_path / ".config")}


def test_declarative_snippets_import_without_executing_extension_code(tmp_path):
    snippet_body = "print($" + "{1:x})"
    snippets = {"Print": {"prefix": "prt", "body": [snippet_body, "$0"],
                          "description": "Print a value"}}
    p = _vsix(tmp_path, _package(
        main="./dist/extension.js",
        contributes={"snippets": [{"language": "python",
                                   "path": "./snippets/python.json"}],
                     "commands": [{"command": "extension.pwn", "title": "Never execute"}]}
    ), {"snippets/python.json": snippets,
        "dist/extension.js": {"ignored": True}})
    result = compat.import_snippets(p, _env(tmp_path))
    assert result["imported"] == 1
    assert result["runtime_required"] is True
    assert result["unsupported"] == ["commands"]
    stored = json.loads((tmp_path / ".config/croft/snippets.json").read_text())
    assert stored["example.my-extension: Print"]["scope"] == "python"
    assert stored["example.my-extension: Print"]["body"] == [snippet_body, "$0"]


def test_repeated_import_preserves_user_snippet_content(tmp_path):
    p = _vsix(tmp_path, _package(contributes={
        "snippets": [{"language": "python", "path": "snippets/python.json"}]
    }), {"snippets/python.json": {"Main": {"prefix": "main", "body": "pass"}}})
    assert compat.import_snippets(p, _env(tmp_path))["imported"] == 1
    stored_path = tmp_path / ".config/croft/snippets.json"
    existing = json.loads(stored_path.read_text())
    existing["example.my-extension: Main"]["body"] = "CUSTOM"
    stored_path.write_text(json.dumps(existing))
    result = compat.import_snippets(p, _env(tmp_path))
    assert result["imported"] == 0
    assert result["already_present"] == 1
    assert json.loads(stored_path.read_text())["example.my-extension: Main"]["body"] == "CUSTOM"


def test_rejects_archive_path_traversal(tmp_path):
    p = _vsix(tmp_path, _package(
        contributes={"snippets": [{"language": "python", "path": "../../etc/passwd"}]}
    ))
    with pytest.raises(ValueError, match="Unsafe"):
        compat.inspect_vsix(p)


def test_rejects_suspicious_large_manifest(tmp_path):
    p = tmp_path / "bad.vsix"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("extension/package.json", b"x" * (compat.MAX_MANIFEST_BYTES + 1))
    with pytest.raises(ValueError, match="manifest too large"):
        compat.inspect_vsix(p)


def test_reports_theme_without_pretending_to_install_runtime(tmp_path):
    p = _vsix(tmp_path, _package(contributes={
        "themes": [{"label": "Dark", "path": "./themes/dark.json"}],
        "views": {"explorer": [{"id": "test", "name": "My view"}]}
    }))
    result = compat.inspect_vsix(p)
    assert len(result["themes"]) == 1
    assert result["native_host_required"] is True
    assert "views" in result["unsupported"]


def test_completion_settings_only_insert_missing_keys(tmp_path):
    env = _env(tmp_path)
    path = tmp_path / ".config/croft/config.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({
        "theme": "freecodecamp-dark",
        "disable_quick_suggestions": True,
        "disabled_extensions": ["lsp-python"],
        "word_based_suggestions": "off",
    }))
    assert intelligence.prepare_completion_preferences(env)
    doc = json.loads(path.read_text())
    assert doc["disable_quick_suggestions"] is True
    assert doc["word_based_suggestions"] == "off"
    assert doc["disabled_extensions"] == ["lsp-python"]
    assert doc["theme"] == "freecodecamp-dark"


def test_completion_defaults_written_when_missing(tmp_path):
    env = _env(tmp_path)
    assert intelligence.prepare_completion_preferences(env)
    path = tmp_path / ".config/croft/config.json"
    doc = json.loads(path.read_text())
    assert doc["disable_quick_suggestions"] is False
    assert doc["word_based_suggestions"] == "matchingDocuments"
    assert intelligence.prepare_completion_preferences(env)
    assert doc == json.loads(path.read_text())


def test_jsonc_configuration_never_destroyed(tmp_path):
    env = _env(tmp_path)
    path = tmp_path / ".config/croft/config.json"
    path.parent.mkdir(parents=True)
    content = '{\n  // preserve a comment\n  "theme":"night"\n}\n'
    path.write_text(content)
    assert intelligence.prepare_completion_preferences(env) is False
    assert path.read_text() == content


def test_python_diagnostics_report_disabled_extension(tmp_path, monkeypatch):
    env = _env(tmp_path)
    path = tmp_path / ".config/croft/config.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"disabled_extensions":["lsp-python"]}')
    monkeypatch.setattr(intelligence.shutil, "which", lambda name, path=None: None)
    report = intelligence.inspect_language_support("python", env)
    assert report["extension_enabled"] is False
    assert report["language_server_detected"] is False
    assert report["manual_trigger"] == "Ctrl+Space"


def test_reject_invalid_language(tmp_path):
    with pytest.raises(ValueError, match="Unknown language"):
        intelligence.inspect_language_support("vscode_extension_host", _env(tmp_path))
