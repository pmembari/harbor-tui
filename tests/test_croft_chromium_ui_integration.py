"""Versioned Croft fork integration and bundled Chromium-style palette."""
from __future__ import annotations

import json
from pathlib import Path

from tui_platform import croft_launcher
from tui_platform import croft_ui_installer as icon_installer


def _env(tmp_path):
    return {"HOME": str(tmp_path), "XDG_CONFIG_HOME": str(tmp_path / ".config")}


def test_new_fork_activates_bundled_tui_palette_without_network(tmp_path, monkeypatch):
    env = _env(tmp_path)
    custom = tmp_path / ".local/share/tui-platform/croft-ui" / icon_installer.UI_TAG / "croft"
    monkeypatch.setattr(croft_launcher, "urlopen", lambda *args, **kwargs:
                        (_ for _ in ()).throw(AssertionError("Must not download a theme")))
    croft_launcher.configure_croft_theme(str(custom), env)
    config = json.loads((tmp_path / ".config/croft/config.json").read_text())
    assert config["theme"] == "tui-platform-chromium"


def test_existing_croft_theme_is_never_overwritten(tmp_path, monkeypatch):
    env = _env(tmp_path)
    target = tmp_path / ".config/croft/config.json"
    target.parent.mkdir(parents=True)
    target.write_text('{"theme":"freecodecamp-dark","vim_mode":true}')
    custom = tmp_path / "croft-chromium-ui-v0.2.264-r2" / "croft"
    monkeypatch.setattr(croft_launcher, "urlopen", lambda *args, **kwargs:
                        (_ for _ in ()).throw(AssertionError("Must not download a theme")))
    croft_launcher.configure_croft_theme(str(custom), env)
    assert json.loads(target.read_text()) == {
        "theme": "freecodecamp-dark", "vim_mode": True,
    }


def test_on_demand_binary_prefers_new_tag_and_keeps_old_release(tmp_path):
    env = _env(tmp_path)
    root = tmp_path / ".local/share/tui-platform/croft-ui"
    previous = root / "croft-ui-v0.2.258-r2" / "croft"
    previous.parent.mkdir(parents=True)
    previous.write_bytes(b"old Croft")
    previous.chmod(0o755)
    assert icon_installer.ui_executable(env) == str(previous)
    new = root / icon_installer.UI_TAG / "croft"
    new.parent.mkdir(parents=True)
    new.write_bytes(b"new Croft fork")
    new.chmod(0o755)
    assert icon_installer.ui_up_to_date(env)
    assert icon_installer.ui_executable(env) == str(new)


def test_build_workflow_pins_user_owned_croft_fork():
    workflow = (Path(__file__).parents[1]
                / ".github/workflows/croft-native-extensions.yml").read_text()
    assert "repository: pmembari/croft" in workflow
    assert "ref: 79583f094eef163b1663e6203b378df615ac7a10" in workflow
    assert "cargo test --locked --bin croft chromium_ui::tests" in workflow
    assert icon_installer.UI_TAG in workflow
