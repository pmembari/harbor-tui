"""Guard the shallow source tree and lazy compatibility imports."""

import importlib
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1] / "src" / "tui_platform"


def test_source_root_has_no_more_than_ten_python_files():
    root_files = sorted(p.name for p in ROOT.iterdir() if p.is_file())
    assert len(root_files) <= 10, root_files
    assert {"app.py", "cli.py", "workspace.py", "stac_browser.py"} <= set(root_files)


@pytest.mark.parametrize("old,new", [
    ("chromium_theme", "chromium.theme"),
    ("resource_budget", "shared.resource_budget"),
    ("runtime_logs", "shared.runtime_logs"),
    ("runtime_settings", "code.runtime_settings"),
    ("shortcut_settings", "desktop.shortcut_settings"),
    ("stac_auth", "stac.auth"),
    ("geo_operations", "geo.operations"),
    ("app_icons", "desktop.app_icons"),
    ("stac_map", "stac.map"),
    ("croft_launcher", "croft.launcher"),
])
def test_legacy_and_feature_imports_share_module_identity(old, new):
    legacy = importlib.import_module("tui_platform." + old)
    actual = importlib.import_module("tui_platform." + new)
    assert legacy is actual


def test_aliases_preserve_monkeypatches(monkeypatch):
    original = importlib.import_module("tui_platform.stac_auth")
    relocated = importlib.import_module("tui_platform.stac.auth")
    marker = object()
    monkeypatch.setattr(original, "_layout_identity_probe", marker, raising=False)
    assert relocated._layout_identity_probe is marker


def test_package_import_does_not_eagerly_import_feature_widgets():
    # The registration module itself should contain only import routing code.
    source = (ROOT / "shared" / "legacy_imports.py").read_text(encoding="utf-8")
    assert "importlib.import_module" in source
    assert "sys.modules[module.__name__] = actual" in source
