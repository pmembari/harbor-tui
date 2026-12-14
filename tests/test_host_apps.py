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
    assert 'id="code-editor-holder"' in workspace
    assert 'self.query_one("#code-editor-holder")' in workspace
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
    assert '"Default Dark Modern"' in source
    assert '"workbench.colorTheme" not in preferences' in source
    assert 'settings.write_text(json.dumps(preferences' in source
