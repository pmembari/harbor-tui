"""Host app discovery and Docker catalog must remain safe and functional."""
import json
from pathlib import Path

from tui_platform.host_apps import discover_applications, snapshot_applications
from tui_platform.host_apps_widget import HostAppsCatalog


def test_desktop_entries_discovered_without_executing_commands(tmp_path):
    apps = tmp_path / "applications"
    apps.mkdir()
    (apps / "org.qgis.qgis.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=QGIS\n"
        "Exec=qgis %F\nCategories=Education;Science;\n"
        "Comment=Geographic information system\n", encoding="utf-8")
    (apps / "calculator.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Calculator\nExec=gnome-calculator\n",
        encoding="utf-8")
    (apps / "hidden.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Hidden\n"
        "Exec=hidden\nNoDisplay=true\n", encoding="utf-8")
    result = discover_applications([apps])
    assert [app["name"] for app in result] == ["Calculator", "QGIS"]
    assert result[1]["category"] == "Education"


def test_docker_snapshot_does_not_expose_launch_commands(tmp_path):
    path = tmp_path / "apps.json"
    path.write_text(json.dumps([
        {"name": "QGIS", "id": "qgis.desktop", "source": "Snap",
         "desktop_file": "/var/lib/snapd/desktop/applications/qgis.desktop",
         "Exec": "qgis", "category": "Science"},
        {"name": "Calculator", "id": "calculator.desktop", "source": "Desktop"}
    ]), encoding="utf-8")
    result = snapshot_applications(path)
    assert [app["name"] for app in result] == ["Calculator", "QGIS"]
    assert all("desktop_file" not in app and "Exec" not in app for app in result)


def test_native_and_docker_apps_panel_share_catalog():
    root = Path(__file__).parents[1]
    workspace = (root / "src/tui_platform/workspace.py").read_text()
    task = (root / "Taskfile.yml").read_text()
    launch = (root / "scripts/run-docker-with-apps.sh").read_text()
    assert "yield HostAppsCatalog()" in workspace
    assert 'id="apps-sidebar"' in workspace
    assert 'id="code-editor-holder"' not in workspace
    assert "launch_croft(root, suspend=self.suspend)" in workspace
    assert "sh scripts/run-docker-with-apps.sh" in task
    assert ":/run/tui-platform/host-apps.json:ro" in launch
    assert "TUI_PLATFORM_HOST_APPS_SNAPSHOT" in launch
    assert "/var/run/docker.sock" not in launch
    assert "HostAppsCatalog" in str(HostAppsCatalog)


def test_snap_and_flatpak_dirs_are_discoverable():
    from tui_platform.host_apps import desktop_directories
    paths = [str(x) for x in desktop_directories(home="/home/tester", env={})]
    assert "/var/lib/snapd/desktop/applications" in paths
    assert "/var/lib/flatpak/exports/share/applications" in paths
    assert "/home/tester/.local/share/applications" in paths


def test_code_server_dark_default_preserves_existing_user_theme():
    root = Path(__file__).parents[1]
    source = (root / "src/tui_platform/code_server_view.py").read_text()
    setup = (root / "src/tui_platform/code_space_setup.py").read_text()
    assert '"Default Dark Modern"' in setup
    assert "values.setdefault(key, value)" in setup
    assert "configure_code_space()" in source


def test_apps_use_searchable_icon_tiles_and_code_space_name():
    root = Path(__file__).parents[1]
    widget = (root / "src/tui_platform/host_apps_widget.py").read_text()
    workspace = (root / "src/tui_platform/workspace.py").read_text()
    assert "class AppIconTile(" in widget
    assert "yield Grid(id=\"apps-grid\")" in widget
    assert "self.owner.icon_for(self.item)" in widget
    assert 'placeholder="Search apps' in widget
    assert '"name": "Croft"' in widget
    assert '"name": "VS Code TUI"' in widget
    assert "Croft and VS Code TUI are separate terminal editors" in workspace
    assert 'classes="catalog-only"' in workspace
    assert "code-space-fullscreen" not in workspace


def test_desktop_icon_data_is_safe_for_read_only_container(tmp_path):
    import base64
    from PIL import Image
    from tui_platform.app_icons import image_for_app, placeholder
    from tui_platform.host_apps import snapshot_applications
    import io

    source = Image.new("RGBA", (32, 32), (33, 99, 200, 255))
    raw = io.BytesIO()
    source.save(raw, "PNG")
    encoded = base64.b64encode(raw.getvalue()).decode("ascii")
    snapshot = tmp_path / "host-apps.json"
    snapshot.write_text(json.dumps([{"id": "test.desktop", "name": "QGIS",
                                     "source": "Snap", "icon_png": encoded,
                                     "Exec": "unsafe"}]))
    apps = snapshot_applications(snapshot)
    assert apps[0]["icon_png"] == encoded
    assert "Exec" not in apps[0]
    assert image_for_app(apps[0]).size == (160, 160)
    assert placeholder("Code Space", code_space=True).size == (160, 160)


def test_apps_grid_uses_borderless_icons_and_dark_geospatial_plate():
    root = Path(__file__).parents[1]
    widget = (root / "src/tui_platform/host_apps_widget.py").read_text()
    plate = (root / "src/tui_platform/geo_apps_plate.py").read_text()
    artwork = (root / "src/tui_platform/app_icons.py").read_text()
    assert 'with GeoAppsScroll(id="apps-scroll"):' in widget
    assert "layers: wallpaper icons" in widget
    assert "layer: icons" in widget
    assert "background: transparent; border: none" in widget
    assert "class GeoAppsScroll(VerticalScroll):" in plate
    assert "ImageOps.fit" in plate
    assert 'Image.new("RGBA", (target, target), (0, 0, 0, 0))' in artwork


def test_code_space_and_missing_icon_backgrounds_are_transparent():
    from tui_platform.app_icons import placeholder
    for code_space in (False, True):
        icon = placeholder("Code Space" if code_space else "QGIS",
                           code_space=code_space)
        assert icon.getpixel((0, 0))[3] == 0
        assert icon.getpixel((icon.width - 1, icon.height - 1))[3] == 0
        assert icon.getbbox() is not None


def test_catalog_async_updates_do_not_override_textual_render():
    import inspect
    from textual.widget import Widget
    from tui_platform.host_apps_widget import HostAppsCatalog
    assert HostAppsCatalog._render is Widget._render
    assert inspect.iscoroutinefunction(HostAppsCatalog._render_catalog_page)
    source = (Path(__file__).parents[1] / "src/tui_platform/host_apps_widget.py").read_text()
    assert 'self.run_worker(self._render_catalog_page()' in source
    assert "async def _render(self)" not in source


def test_catalog_loading_yields_to_stac_and_storage_navigation():
    import inspect
    from tui_platform.host_apps_widget import HostAppsCatalog, PAGE_SIZE
    source = (Path(__file__).parents[1] / "src/tui_platform/host_apps_widget.py").read_text()
    assert inspect.iscoroutinefunction(HostAppsCatalog._load_catalog)
    assert "await asyncio.to_thread(list_applications)" in source
    assert "await asyncio.sleep(0)" in source
    assert PAGE_SIZE <= 24
    assert "self.run_worker(self._load_catalog()" in source
    assert "async def _render(self)" not in source


def test_apps_render_cached_tiles_without_second_chromium_pass():
    root = Path(__file__).parents[1]
    widget = (root / "src/tui_platform/host_apps_widget.py").read_text()
    installer = (root / "src/tui_platform/native_code_space.py").read_text()
    editor = (root / "src/tui_platform/code_server_view.py").read_text()
    assert "def icon_for(self, item):" in widget
    assert "self._icon_cache[icon_id] = (token, icon)" in widget
    assert "render_icons_with_chromium" not in widget
    assert "apps-chromium-icons" not in widget
    assert "for start in range(0, len(subset), 8):" in widget
    assert '["sh", str(script), "--method=standalone"]' in installer
    assert "await asyncio.to_thread(_install_user_code_server)" in installer
    assert "await ensure_code_server()" in editor
    assert "TUI_PLATFORM_HOST_APPS_SNAPSHOT" in installer


def test_icon_normalization_equalizes_visible_bounds_without_opaque_tiles():
    from PIL import Image, ImageDraw
    from tui_platform.app_icons import ICON_SIZE, normalize_icon, placeholder

    small = Image.new("RGBA", (160, 160), (0, 0, 0, 0))
    ImageDraw.Draw(small).rectangle((72, 72, 87, 87), fill=(200, 80, 40, 255))
    large = Image.new("RGBA", (160, 160), (0, 0, 0, 0))
    ImageDraw.Draw(large).rectangle((10, 10, 149, 149), fill=(200, 80, 40, 255))
    for image in (small, large, placeholder("Code Space", code_space=True)):
        result = normalize_icon(image)
        assert result.size == (ICON_SIZE, ICON_SIZE)
        assert result.getpixel((0, 0))[3] == 0
        bounds = result.getchannel("A").getbbox()
        assert bounds is not None
        assert 90 <= max(bounds[2] - bounds[0], bounds[3] - bounds[1]) <= 125


def test_native_installer_falls_back_to_official_github_source():
    from tui_platform.native_code_space import INSTALLER_URLS
    assert INSTALLER_URLS[0] == "https://code-server.dev/install.sh"
    assert INSTALLER_URLS[1] == "https://raw.githubusercontent.com/coder/code-server/main/install.sh"
    task = (Path(__file__).parents[1] / "Taskfile.yml").read_text()
    assert "_install_user_code_server" in task


def test_apps_open_on_single_click_and_report_launcher_failures():
    from unittest.mock import patch
    import subprocess
    from tui_platform.host_apps import launch_host_application

    root = Path(__file__).parents[1]
    widget_source = (root / "src/tui_platform/host_apps_widget.py").read_text()
    assert 'self.owner.launch_selected()' in widget_source
    assert "asyncio.to_thread(launch_host_application, app)" in widget_source
    assert 'severity="error"' in widget_source

    item = {"id": "test-calculator.desktop"}
    installed = dict(item, name="Calculator", desktop_file="/usr/share/applications/test-calculator.desktop")
    with patch("tui_platform.host_apps.discover_applications", return_value=[installed]), \
         patch("tui_platform.host_apps.Path.is_file", return_value=True), \
         patch("tui_platform.host_apps.subprocess.run") as launch:
        launch.return_value = subprocess.CompletedProcess(args=[], returncode=1)
        import pytest
        with pytest.raises(RuntimeError, match="exited with code 1"):
            launch_host_application(item)
        assert launch.call_args.args[0] == [
            "/usr/bin/gio", "launch", "/usr/share/applications/test-calculator.desktop"
        ]


def test_every_app_tile_uses_one_click_activation():
    root = Path(__file__).parents[1]
    source = (root / "src/tui_platform/host_apps_widget.py").read_text()
    assert 'def _activate(self):' in source
    assert 'self._activate()' in source
    assert 'self.owner.select(self.item)' in source
    assert 'if self.item["id"] != "__code_space__":' in source
    assert 'self.owner.launch_selected()' in source
    assert 'classes="app-name app-click-target"' in source
    assert 'classes="app-image app-click-target"' in source
    assert 'event.stop()' in source


def test_icon_normalization_upscales_tiny_artwork_and_preserves_aspect_ratio():
    from PIL import Image, ImageDraw
    from tui_platform.app_icons import ICON_SIZE, normalize_icon

    # These three desktop icons have radically different source sizes and
    # transparent padding, but their visible longest dimension must match.
    examples = [
        ((160, 160), (75, 75, 84, 84)),
        ((128, 128), (2, 2, 125, 125)),
        ((160, 160), (30, 65, 129, 94)),
    ]
    outputs = []
    for size, bounds in examples:
        icon = Image.new("RGBA", size, (0, 0, 0, 0))
        ImageDraw.Draw(icon).rectangle(bounds, fill=(50, 180, 240, 255))
        normalized = normalize_icon(icon)
        assert normalized.size == (ICON_SIZE, ICON_SIZE)
        assert normalized.getpixel((0, 0))[3] == 0
        assert normalized.getpixel((ICON_SIZE - 1, ICON_SIZE - 1))[3] == 0
        bbox = normalized.getchannel("A").getbbox()
        assert bbox is not None
        width, height = bbox[2] - bbox[0], bbox[3] - bbox[1]
        assert abs((bbox[0] + bbox[2]) / 2 - ICON_SIZE / 2) <= 1
        assert abs((bbox[1] + bbox[3]) / 2 - ICON_SIZE / 2) <= 1
        assert 120 <= max(width, height) <= 124
        outputs.append((width, height))

    # Wide icons must stay wide; neither the normalization nor display may
    # force artwork into a square by independently stretching its axes.
    assert outputs[2][0] > outputs[2][1] * 2.5


def test_desktop_icon_image_exports_are_already_normalized(tmp_path):
    import base64
    import io
    from PIL import Image, ImageDraw
    from tui_platform.app_icons import ICON_SIZE, _read_icon, icon_thumbnail

    root = tmp_path / "icons"
    root.mkdir()
    original = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    ImageDraw.Draw(original).rectangle((27, 24, 36, 39), fill="red")
    filepath = root / "tiny.png"
    original.save(filepath)
    image = _read_icon(filepath)
    assert image is not None and image.size == (ICON_SIZE, ICON_SIZE)
    bounds = image.getchannel("A").getbbox()
    assert bounds is not None
    assert max(bounds[2] - bounds[0], bounds[3] - bounds[1]) >= 120
    # PNG snapshot keeps alpha for both native Kitty and Docker.
    encoded = icon_thumbnail(str(filepath))
    with Image.open(io.BytesIO(base64.b64decode(encoded))) as snapshot:
        assert snapshot.getchannel("A").getbbox() == bounds


def test_icon_widget_uses_square_terminal_geometry():
    root = Path(__file__).parents[1]
    content = (root / "src/tui_platform/host_apps_widget.py").read_text()
    assert "align: center top;" in content
    assert "height: 4; width: 8; min-width: 8; max-width: 8;" in content
    assert "height: 5; width: 10;" not in content
    assert "grid-gutter: 1 1;" in content
    assert "max_chars = 17" in content
    assert "name[:split].rstrip()" in content


def test_icon_lookup_prefers_vector_and_high_resolution_assets():
    from tui_platform.app_icons import icon_candidates
    paths = list(icon_candidates("calculator", home="/tmp/icon-test"))
    scalable = next(i for i, path in enumerate(paths)
                    if "/scalable/apps/calculator.svg" in str(path))
    tiny = next(i for i, path in enumerate(paths)
                if "/32x32/apps/calculator.png" in str(path))
    assert scalable < tiny


def test_emerald_launcher_tiles_preserve_app_art_and_transparent_shadows():
    from PIL import Image, ImageDraw
    from tui_platform.app_icons import ICON_SIZE, make_launcher_tile, launcher_image_for_app
    source = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), (0, 0, 0, 0))
    ImageDraw.Draw(source).rectangle((60, 30, 100, 110), fill=(240, 40, 100, 255))
    tile = make_launcher_tile(source)
    assert tile.size == (ICON_SIZE, ICON_SIZE)
    assert tile.getpixel((0, 0))[3] == 0
    assert tile.getpixel((ICON_SIZE-1, ICON_SIZE-1))[3] == 0
    assert tile.getpixel((ICON_SIZE//2, ICON_SIZE//2))[:3] == (240, 40, 100)
    assert tile.getpixel((ICON_SIZE//2, ICON_SIZE//2))[3] == 255
    assert tile.getpixel((ICON_SIZE//2, ICON_SIZE//4))[3] > 0
    fallback = launcher_image_for_app({"id": "__code_space__", "name": "Code Space"})
    assert fallback.size == (ICON_SIZE, ICON_SIZE)
    assert fallback.getchannel("A").getbbox() is not None


def test_approved_planet_hero_does_not_replace_interactive_grid():
    from tui_platform.geo_apps_plate import _bundled_emerald_planet
    from tui_platform.host_apps_widget import PAGE_SIZE
    planet = _bundled_emerald_planet()
    assert (Path(__file__).parents[1] / "src/tui_platform/assets/launcher-planet.webp.b64").is_file()
    assert planet is not None
    assert planet.width > 100 and planet.height > 50
    assert PAGE_SIZE == 24
    root = Path(__file__).parents[1]
    widget = (root / "src/tui_platform/host_apps_widget.py").read_text()
    assert 'yield GeoAppsHero(id="apps-hero")' in widget
    assert 'yield Grid(id="apps-grid")' in widget
    assert widget.index('yield GeoAppsHero(id="apps-hero")') < widget.index('yield Grid(id="apps-grid")')
    assert "launcher_image_for_app(item)" in widget
    chromium = (root / "src/tui_platform/chromium_app_icons.py").read_text()
    assert "launcher_image_for_app(item)" in chromium
    assert "self.owner.launch_selected()" in widget


def test_separate_croft_and_vscode_tui_catalog_entries():
    from tui_platform.host_apps_widget import BUILTIN_EDITORS, HostAppsCatalog
    croft = HostAppsCatalog.code_space()
    vscode = HostAppsCatalog.vscode_tui()
    assert BUILTIN_EDITORS == {croft["id"], vscode["id"]}
    assert croft["name"] == "Croft"
    assert vscode["name"] == "VS Code TUI"
    assert croft["id"] != vscode["id"]
    assert "pmembari/vscode" in HostAppsCatalog.vscode_tui.__doc__


def test_vscode_tui_icon_is_distinct_from_croft_and_is_transparent():
    from tui_platform.app_icons import image_for_app, launcher_image_for_app
    from tui_platform.host_apps_widget import HostAppsCatalog
    croft = image_for_app(HostAppsCatalog.code_space())
    vscode = image_for_app(HostAppsCatalog.vscode_tui())
    assert croft.size == vscode.size == (160, 160)
    assert croft.tobytes() != vscode.tobytes()
    assert vscode.getpixel((0, 0))[3] == 0
    assert launcher_image_for_app(HostAppsCatalog.vscode_tui()).size == (160, 160)


def test_each_builtin_app_routes_to_its_own_launch_path():
    import inspect
    from tui_platform.host_apps_widget import HostAppsCatalog
    source = inspect.getsource(HostAppsCatalog.launch_selected)
    assert 'self.app._load_vscode_code()' in source
    assert 'self.app._load_code("rust")' in source
    assert "TUI_PLATFORM_HOST_APPS_SNAPSHOT" in source
