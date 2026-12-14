"""Code Space provisioning remains minimal, repeatable and non-destructive."""
import json
from pathlib import Path

from tui_platform.code_space_setup import (
    EXTENSIONS, EOAP_REPOS, TOOLS, KEYBINDINGS, configure_code_space,
    user_data_dir,
)


def test_requested_extensions_and_only_three_direct_python_tools():
    assert EXTENSIONS == (
        "ms-python.python", "redhat.vscode-yaml",
        "sbg-rabix.benten-cwl", "ms-toolsai.jupyter",
    )
    assert EOAP_REPOS == (
        "eoap-validator-vscode", "cwl-metadata-editor", "cwl-uml-viewer",
    )
    assert TOOLS == ("cwltool", "rasterio", "transpiler-mate")


def test_preferences_and_shortcuts_merge_without_overwriting(tmp_path):
    settings_root = user_data_dir(tmp_path) / "User"
    settings_root.mkdir(parents=True)
    (settings_root / "settings.json").write_text(json.dumps({
        "workbench.colorTheme": "Custom Theme",
        "editor.fontSize": 17,
    }))
    (settings_root / "keybindings.json").write_text(json.dumps([
        {"key": "alt+x", "command": "custom.command"},
    ]))
    configure_code_space(tmp_path)
    configure_code_space(tmp_path)
    settings = json.loads((settings_root / "settings.json").read_text())
    bindings = json.loads((settings_root / "keybindings.json").read_text())
    assert settings["workbench.colorTheme"] == "Custom Theme"
    assert settings["editor.fontSize"] == 17
    assert sum(item["key"] == "ctrl+c" for item in bindings) == 1
    assert sum(item["key"] == "ctrl+v" for item in bindings) == 1
    assert any(item["key"] == "alt+x" for item in bindings)
    assert all(item in bindings for item in KEYBINDINGS)


def test_code_space_fullscreen_has_explicit_close():
    root = Path(__file__).parents[1]
    workspace = (root / "src/tui_platform/workspace.py").read_text()
    editor = (root / "src/tui_platform/code_server_view.py").read_text()
    assert "#apps-split.code-space-fullscreen #apps-sidebar { display: none; }" in workspace
    assert 'add_class("code-space-fullscreen")' in workspace
    assert 'remove_class("code-space-fullscreen")' in workspace
    assert 'split.add_class("catalog-only")' in workspace
    assert 'yield Button("Close Code Space", id="code-server-close"' in editor
    assert 'self.app.close_code_space()' in editor


def test_code_space_setup_does_not_bootstrap_unrelated_environments():
    root = Path(__file__).parents[1]
    setup = (root / "src/tui_platform/code_space_setup.py").read_text()
    for forbidden in (
        "git clone", "aws s3 mb", "openeo==", "eoap-cwlwrap",
        "ipykernel install", "chmod -R a+rwX",
    ):
        assert forbidden not in setup
    docker = (root / "Dockerfile.kitty").read_text()
    assert "'transpiler-mate'" in docker
    assert "/opt/venv/bin/python -m pip check" in docker
