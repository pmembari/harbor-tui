"""Offline tests for the unified tui-platform dock command."""
import json
from pathlib import Path
from unittest.mock import patch

from tui_platform import cli, dock_cli


def test_dock_status_is_reachable_without_cloud_or_tui(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(dock_cli.shutil, "which", lambda command: None)
    with patch.object(cli, "check_endpoint", side_effect=AssertionError("unexpected network setup")):
        assert cli.main(["dock", "status"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["installed"] is False
    assert data["up_to_date"] is False
    assert data["state"] == "unavailable"


def test_dock_install_copies_packaged_extension_and_reloads(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setattr(dock_cli.shutil, "which", lambda command: "/usr/bin/gnome-extensions")
    calls = []

    def fake_run(*args, check=True):
        calls.append(args)
        from subprocess import CompletedProcess
        if args[1] == "list":
            return CompletedProcess(args, 0, stdout="", stderr="")
        if args[1] == "info":
            return CompletedProcess(args, 0, stdout="State: ENABLED\n", stderr="")
        return CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(dock_cli, "_run", fake_run)
    assert cli.main(["dock", "install"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["installed"] and info["up_to_date"]
    assert info["state"] == "ENABLED"
    for filename in dock_cli.ASSETS:
        assert (dock_cli.extension_path() / filename).read_bytes() == dock_cli.source_bytes(filename)
    assert any(call[1:] == ("enable", dock_cli.EXTENSION_ID) for call in calls)


def test_dock_install_fails_without_gnome_utilities(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(dock_cli.shutil, "which", lambda command: None)
    assert cli.main(["dock", "install"]) == 1
    assert "gnome-extensions not found" in capsys.readouterr().err
    assert not dock_cli.extension_path().exists()


def test_dock_reload_rejects_missing_install(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert cli.main(["dock", "reload"]) == 1
    assert "dock install" in capsys.readouterr().err


def test_dock_uninstall_only_removes_owned_extension_files(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(dock_cli.shutil, "which", lambda command: None)
    path = dock_cli.extension_path()
    path.mkdir(parents=True)
    (path / "keep.txt").write_text("user content")
    for filename in dock_cli.ASSETS:
        (path / filename).write_bytes(dock_cli.source_bytes(filename))
    assert cli.main(["dock", "uninstall"]) == 0
    assert (path / "keep.txt").read_text() == "user content"
    assert all(not (path / name).exists() for name in dock_cli.ASSETS)
    assert json.loads(capsys.readouterr().out)["installed"] is False


def test_bundled_extension_matches_source_checkout():
    project_root = Path(__file__).parents[1]
    for name in dock_cli.ASSETS:
        assert dock_cli.source_bytes(name) == (project_root / "gnome-extension" / name).read_bytes()
