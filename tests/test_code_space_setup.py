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


def test_code_space_navigation_returns_to_apps_without_terminating_editor():
    root = Path(__file__).parents[1]
    workspace = (root / "src/tui_platform/workspace.py").read_text()
    editor = (root / "src/tui_platform/code_server_view.py").read_text()
    assert "#apps-split.code-space-fullscreen #apps-sidebar { display: none; }" in workspace
    assert 'add_class("code-space-fullscreen")' in workspace
    assert 'remove_class("code-space-fullscreen")' in workspace
    assert 'split.add_class("catalog-only")' in workspace
    assert 'yield Button("Close Code Space", id="code-server-close"' not in editor
    assert 'self.close_code_space()' in workspace
    assert 'if split and split.first().has_class("code-space-fullscreen"):' in workspace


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


def test_eoap_vsix_identifiers_match_upstream_extension_manifests():
    from tui_platform.code_space_setup import EOAP_EXTENSION_IDS
    assert EOAP_EXTENSION_IDS == {
        "eoap-validator-vscode": "terradue.eoap-validator-vscode",
        "cwl-metadata-editor": "terradue.cwl-metadata-editor",
        "cwl-uml-viewer": "terradue.cwl-uml",
    }


def test_extension_installer_repairs_old_marker_and_checks_actual_inventory(tmp_path):
    from unittest.mock import patch
    from io import BytesIO
    from tui_platform.code_space_setup import install_extensions, EXTENSIONS, EOAP_EXTENSION_IDS

    root = tmp_path / "code-server"
    root.mkdir()
    (root / "eoap-extensions-v1.done").write_text("installed\n")
    # Simulate the old marker with all marketplace extensions present but
    # every EOAP VSIX missing. The new installer must repair those installs.
    with patch("tui_platform.code_space_setup.configure_code_space"), \
         patch("tui_platform.code_space_setup.user_data_dir", return_value=root), \
         patch("tui_platform.code_space_setup.extensions_dir", return_value=root / "extensions"), \
         patch("tui_platform.code_space_setup._installed_extensions", return_value=set(EXTENSIONS)), \
         patch("tui_platform.code_space_setup._latest_vsix", return_value="https://example.invalid/release.vsix"), \
         patch("tui_platform.code_space_setup.urlopen", side_effect=lambda *a, **k: BytesIO(b"PK" + b"0" * 25)), \
         patch("tui_platform.code_space_setup._run_extension_command") as install:
        assert install_extensions("/usr/bin/code-server") == []
    assert install.call_count == len(EOAP_EXTENSION_IDS)
    assert (root / "eoap-extensions-v2.done").is_file()


def test_code_space_tools_are_available_inside_editor_terminal(tmp_path):
    from tui_platform.code_space_setup import code_space_tools_bin
    assert code_space_tools_bin(tmp_path) == (
        tmp_path / ".local/share/tui-platform/code-space-tools/bin"
    )
    source = (Path(__file__).parents[1] / "src/tui_platform/code_server_view.py").read_text()
    assert 'env["PATH"] = str(code_space_tools_bin())' in source
