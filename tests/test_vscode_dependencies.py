"""Private renderer installation: consent, isolated package plan and publishing."""
from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from tui_platform.desktop import vscode_dependencies as deps


def test_apt_plan_is_versioned_and_rejects_system_changes():
    assert deps.parse_plan(
        "Inst libobt2v5 (3.6.1-1 Ubuntu:24.04/noble [amd64])\n"
        "Inst openbox (3.6.1-1 Ubuntu:24.04/noble [amd64])\n"
        "Inst tigervnc-standalone-server (1:1.13.1-1 Ubuntu [amd64])"
    ) == ["libobt2v5=3.6.1-1", "openbox=3.6.1-1", "tigervnc-standalone-server=1:1.13.1-1", "dbus-daemon"]
    with pytest.raises(RuntimeError, match="removing a system package"):
        deps.parse_plan("Remv installed-package [1.0]")
    with pytest.raises(RuntimeError, match="core system library"):
        deps.parse_plan("Inst libc6 [2.35] (2.36 Ubuntu [amd64])")


def test_renderer_paths_private_environment_does_not_mutate_electron_environment(tmp_path, monkeypatch):
    root = tmp_path / "root"
    (root / "usr/bin").mkdir(parents=True)
    (root / "usr/lib/x86_64-linux-gnu").mkdir(parents=True)
    for name in ("Xtigervnc", "openbox", "dbus-daemon"):
        item = root / "usr/bin" / name
        item.write_text("#!/bin/sh\n")
        item.chmod(0o700)
    monkeypatch.setattr(deps, "data_directory", lambda: tmp_path)
    renderer = deps.renderer_paths()
    original = {"PATH": "/usr/bin", "LD_LIBRARY_PATH": "/some/other/library"}
    result = renderer.environment(original)
    assert renderer.root == root
    assert str(root / "usr/lib/x86_64-linux-gnu") in result["LD_LIBRARY_PATH"]
    assert original["LD_LIBRARY_PATH"] == "/some/other/library"
    assert result["PATH"].startswith(str(root / "usr/bin"))


def test_install_extracts_only_into_user_directory(tmp_path, monkeypatch):
    base = tmp_path / "renderer"
    monkeypatch.setattr(deps, "data_directory", lambda: base)
    # Isolated fixture for the command runner, even on non-APT CI platforms.
    tool = tmp_path / "tool"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o700)
    for name in ("_APT", "_DPKG", "_LDD"):
        monkeypatch.setattr(deps, name, tool)
    calls, progress = [], []

    async def command(args, *, label, cwd, **options):
        args = list(map(str, args))
        calls.append((args, label))
        if "--simulate" in args:
            return "Inst openbox (3.6.1-1 Ubuntu [amd64])\nInst tigervnc-standalone-server (1:1.13.1-1 Ubuntu [amd64])"
        if "download" in args:
            (cwd / "openbox.deb").touch()
            (cwd / "tigervnc.deb").touch()
            (cwd / "dbus-daemon.deb").touch()
        elif "--extract" in args:
            root = Path(args[-1])
            assert root.is_relative_to(base)
            (root / "usr/bin").mkdir(parents=True, exist_ok=True)
            name = {"openbox.deb": "openbox", "tigervnc.deb": "Xtigervnc",
                    "dbus-daemon.deb": "dbus-daemon"}[Path(args[-2]).name]
            executable = root / "usr/bin" / name
            executable.write_text("#!/bin/sh\n")
            executable.chmod(0o700)
        return ""
    monkeypatch.setattr(deps, "_command", command)
    installed = asyncio.run(deps.install_renderer(lambda text, pct: progress.append(pct), force_local=True))
    assert installed.root == base / "root"
    assert Path(installed.server).is_file()
    assert Path(installed.bus).is_file()
    assert progress[-1] == 100
    assert all("sudo" not in args and ("install" not in args or "--simulate" in args) for args, _ in calls)
    assert not [path for path in base.glob(".install-*") if path.is_dir()]
    assert (base / ".install-lock").is_file()  # persistent lock identity prevents races
    assert asyncio.run(deps.install_renderer(force_local=True)) == installed  # reuse


def test_missing_dependency_install_requires_explicit_button():
    from tui_platform.workspace import PlatformWorkspace
    from tui_platform.desktop.vscode_view import NativeVscodePane, NativeVscodeSurface

    async def scenario():
        app = PlatformWorkspace()
        async with app.run_test(size=(150, 45)) as pilot:
            with patch.object(NativeVscodeSurface, "geometry", return_value=(0, 0, 100, 25, 10, 20)), \
                    patch("tui_platform.desktop.vscode_view.NativeVscodeSession.start",
                          new=AsyncMock(side_effect=deps.RendererDependenciesMissing("missing"))) as session, \
                    patch("tui_platform.desktop.vscode_view.install_renderer", new=AsyncMock()) as installer:
                app.open_microsoft_vscode()
                for _ in range(20):
                    await pilot.pause(.05)
                    if app.query_one("#native-vscode-install").display:
                        break
                button = app.query_one("#native-vscode-install")
                assert button.display
                installer.assert_not_awaited()
                assert session.await_count == 1
                await pilot.click("#native-vscode-install")
                await pilot.pause(.2)
                installer.assert_awaited_once()
                assert session.await_count >= 2
                assert app.query_one(NativeVscodePane).display
    asyncio.run(scenario())


def test_existing_renderer_uses_host_dbus_without_reinstallation(tmp_path, monkeypatch):
    root = tmp_path / "root"
    (root / "usr/bin").mkdir(parents=True)
    for name in ("Xtigervnc", "openbox"):
        item = root / "usr/bin" / name
        item.write_text("#!/bin/sh\n")
        item.chmod(0o700)
    monkeypatch.setattr(deps, "data_directory", lambda: tmp_path)
    monkeypatch.setattr(deps.shutil, "which", lambda name: "/usr/bin/dbus-daemon" if name == "dbus-daemon" else None)
    paths = deps.renderer_paths()
    assert paths.root == root
    assert paths.bus == "/usr/bin/dbus-daemon"
    assert asyncio.run(deps.install_renderer()) == paths
