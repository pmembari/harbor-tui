"""Marketplace conversion and native Croft preference regression tests."""
from __future__ import annotations

import io
import json
from pathlib import Path
import subprocess
from unittest.mock import patch
import zipfile

import pytest

from tui_platform import croft_theme_marketplace as themes


def env_at(tmp_path):
    return {"HOME": str(tmp_path), "XDG_CONFIG_HOME": str(tmp_path / ".config")}


def manifest_path(tmp_path, theme_id):
    return (tmp_path / ".config" / "croft" / "extensions"
            / ("theme-" + theme_id) / "extension.toml")


def test_search_microsoft_filters_non_theme_extensions(monkeypatch):
    def fake_json(url, *, payload=None):
        assert url == themes.MARKETPLACE_API
        assert payload["flags"] & 4  # Categories must be requested.
        assert payload["filters"][0]["criteria"][1]["value"] == "dark"
        return {"results": [{"extensions": [
            {"publisher": {"publisherName": "GitHub"},
             "extensionName": "github-vscode-theme", "displayName": "GitHub Theme",
             "categories": ["Themes"], "shortDescription": "Theme"},
            {"publisher": {"publisherName": "vendor"},
             "extensionName": "tool", "displayName": "Build Tool",
             "categories": ["Other"]},
            {"publisher": {"publisherName": "vendor"},
             "extensionName": "../../bad", "displayName": "Bad Theme",
             "categories": ["Themes"]},
        ]}]}
    monkeypatch.setattr(themes, "_request_json", fake_json)
    found = themes.search_themes("dark", "microsoft")
    assert len(found) == 1
    assert found[0].identifier == "GitHub.github-vscode-theme"


def test_openvsx_search_filters_results(monkeypatch):
    monkeypatch.setattr(themes, "_request_json", lambda *args, **kwargs: {
        "extensions": [{"namespace": "foo", "name": "night-theme",
                        "displayName": "Night Theme", "categories": ["Themes"]}]
    })
    found = themes.search_themes("night", "openvsx")
    assert len(found) == 1
    assert found[0].source == "openvsx"


def test_installed_theme_discovery_and_palette(monkeypatch, tmp_path):
    env = env_at(tmp_path)
    target = manifest_path(tmp_path, "night")
    target.parent.mkdir(parents=True)
    target.write_text(
        'id = "night"\nname = "Night"\n'
        '[[themes]]\nid = "night"\nlabel = "Night"\n'
        'background = "#101820"\naccent = "#aabbcc"\n',
        encoding="utf-8",
    )
    installed = themes.installed_themes(env)
    assert installed[0].identifier == "night"
    assert installed[0].theme_id == "night"
    assert themes.theme_palette("night", env)["accent"] == "#aabbcc"


def test_activate_preserves_existing_croft_settings(tmp_path):
    env = env_at(tmp_path)
    target = manifest_path(tmp_path, "night")
    target.parent.mkdir(parents=True)
    target.write_text('[[themes]]\nid = "night"\n', encoding="utf-8")
    config = target.parents[2] / "config.json"
    config.write_text('{"theme":"croft-black","vim_mode":true,"other":{"x":1}}')
    themes.activate_theme("night", env)
    values = json.loads(config.read_text())
    assert values["theme"] == "night"
    assert values["vim_mode"] is True
    assert values["other"] == {"x": 1}


def test_activate_rejects_missing_or_invalid_themes(tmp_path):
    env = env_at(tmp_path)
    with pytest.raises(ValueError):
        themes.activate_theme("../secret", env)
    with pytest.raises(ValueError):
        themes.activate_theme("missing", env)


def test_native_import_does_not_invoke_shell(monkeypatch, tmp_path):
    env = env_at(tmp_path)
    target = manifest_path(tmp_path, "github-dark")
    target.parent.mkdir(parents=True)
    target.write_text('[[themes]]\nid = "github-dark"\n')
    commands = []
    def fake_run(args, **kwargs):
        commands.append((args, kwargs))
        return subprocess.CompletedProcess(args, 0,
            'Imported "GitHub Dark" as theme id github-dark\n', "")
    monkeypatch.setattr(themes.subprocess, "run", fake_run)
    listing = themes.ThemeListing("GitHub.github-vscode-theme", "GitHub Dark",
                                   "GitHub", source="microsoft")
    assert themes.import_theme(listing, "/local/bin/croft", env) == "github-dark"
    assert commands[0][0] == [
        "/local/bin/croft", "theme-import", "GitHub.github-vscode-theme"]
    assert commands[0][1]["check"] is False
    assert "shell" not in commands[0][1]
    assert themes.active_theme(env) == "github-dark"


def test_openvsx_vsix_import_only_writes_theme_json(monkeypatch, tmp_path):
    env = env_at(tmp_path)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("extension/package.json", json.dumps({
            "contributes": {"themes": [{
                "label": "Some Night", "uiTheme": "vs-dark", "path": "./themes/night.json"
            }]}
        }))
        bundle.writestr("extension/themes/night.json",
                        '{"name":"Night","type":"dark","colors":{"editor.background":"#0a0a23"}}')
        bundle.writestr("extension/scripts/do-not-run.js", "throw Error('bad')")
    monkeypatch.setattr(themes, "_download_openvsx_package",
                        lambda identifier: archive.getvalue())
    recorded = []
    def fake_import(executable, path, passed_env):
        recorded.append(Path(path).read_text())
        assert Path(path).suffix == ".json"
        assert not (Path(path).parents[1] / "scripts" / "do-not-run.js").exists()
        return "night"
    monkeypatch.setattr(themes, "_run_croft_import", fake_import)
    listing = themes.ThemeListing("vendor.night-theme", "Night",
                                   "vendor", source="openvsx")
    assert themes.import_theme(listing, "/local/bin/croft", env) == "night"
    assert recorded and "#0a0a23" in recorded[0]


def test_local_theme_parser_python310_fallback(monkeypatch, tmp_path):
    target = tmp_path / "extension.toml"
    target.write_text('id = "theme-night"\n[[themes]]\n'
                      'id = "night"\nlabel = "Night"\n'
                      'background = "#121212"\n')
    monkeypatch.setattr(themes, "tomllib", None)
    manifest = themes._parse_manifest(target)
    assert manifest["themes"][0]["background"] == "#121212"


def test_theme_app_can_open_without_network():
    from tui_platform.croft_theme_marketplace import ThemeMarketplaceApp
    import asyncio
    async def scenario():
        app = ThemeMarketplaceApp()
        async with app.run_test() as pilot:
            # push_screen is scheduled from App.on_mount; wait for its mount.
            await pilot.pause()
            assert app.screen.query_one("#theme-query")
            assert app.screen.query_one("#theme-results")
            await pilot.click("#theme-close")
    asyncio.run(scenario())


def test_import_local_json_uses_croft_converter(monkeypatch, tmp_path):
    env = env_at(tmp_path)
    source = tmp_path / "night.json"
    source.write_text('{"name":"Night","type":"dark","colors":{}}')
    calls = []
    def fake_import(executable, path, passed_env):
        calls.append((executable, path))
        return "night"
    monkeypatch.setattr(themes, "_run_croft_import", fake_import)
    assert themes.import_local_theme(str(source), "/bin/croft", env) == "night"
    assert calls == [("/bin/croft", str(source))]


def test_import_local_rejects_non_theme_script(tmp_path):
    script = tmp_path / "evil.js"
    script.write_text("process.exit(1)")
    with pytest.raises(ValueError, match="Choose a .json"):
        themes.import_local_theme(str(script), "/bin/croft", env_at(tmp_path))
