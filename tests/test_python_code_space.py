"""Python Code Space is a native same-PTY handoff inside Apps (no browser)."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import subprocess
from unittest.mock import patch

import pytest

from tui_platform import croft_python_launcher as launcher


def test_local_source_preferred_with_uv(tmp_path, monkeypatch):
    repo = tmp_path / "croft"
    (repo / "src/croft_python").mkdir(parents=True)
    (repo / "pyproject.toml").write_text("[project]\nname='croft-python'\n")
    (repo / "src/croft_python/__main__.py").write_text("")
    monkeypatch.setenv("TUI_PLATFORM_CROFT_PYTHON_SOURCE", str(repo))
    monkeypatch.setenv("TUI_PLATFORM_UV_BIN", "/usr/bin/uv")
    with patch.object(launcher, "_executable", return_value="/usr/bin/uv"):
        assert launcher.python_croft_command() == [
            "/usr/bin/uv", "run", "--project", str(repo), "croft-python"
        ]


def test_explicit_missing_bin_fails_without_falling_back(monkeypatch):
    monkeypatch.setenv("TUI_PLATFORM_CROFT_PYTHON_BIN", "/missing/croft-python")
    with patch.object(launcher, "_executable", return_value=None):
        with pytest.raises(RuntimeError, match="executable not found"):
            launcher.python_croft_command()


def test_native_python_croft_same_pty_and_parent_restored(tmp_path):
    root = tmp_path / "Project With Spaces"
    root.mkdir()
    transitions = []

    @contextmanager
    def suspend():
        transitions.append("suspended")
        try:
            yield
        finally:
            transitions.append("resumed")

    def fake_run(argv, **kwargs):
        assert transitions == ["suspended"]
        assert argv == ["/usr/bin/croft-python", str(root.resolve())]
        assert kwargs["cwd"] == str(root.resolve())
        assert kwargs["check"] is False
        assert "stdin" not in kwargs
        assert "stdout" not in kwargs
        assert "stderr" not in kwargs
        assert "shell" not in kwargs
        assert "start_new_session" not in kwargs
        return subprocess.CompletedProcess(argv, 0)

    with patch.object(launcher.subprocess, "run", side_effect=fake_run):
        assert launcher.launch_python_croft(
            root, suspend, command=["/usr/bin/croft-python"]
        ) == 0
    assert transitions == ["suspended", "resumed"]


def test_native_python_croft_restores_parent_on_error(tmp_path):
    transitions = []

    @contextmanager
    def suspend():
        transitions.append("enter")
        try:
            yield
        finally:
            transitions.append("exit")

    with patch.object(launcher.subprocess, "run", side_effect=OSError("test")):
        with pytest.raises(OSError):
            launcher.launch_python_croft(
                tmp_path, suspend, command=["/usr/bin/croft-python"]
            )
    assert transitions == ["enter", "exit"]


def test_no_automatic_install_during_import_or_app_mount():
    from tui_platform import workspace
    import inspect

    source = inspect.getsource(workspace.PlatformWorkspace._load_python_code)
    assert "install_python_croft" in source
    assert "asyncio.to_thread" in source
    assert "launch_python_croft" in source
    source = inspect.getsource(workspace.PlatformWorkspace._load_code)
    assert '"python"' in source and '"rust"' in source
    assert "http://" not in source
    assert "code-server" not in source


def test_uv_install_requires_uv_and_does_not_invoke_shell(monkeypatch):
    monkeypatch.delenv("TUI_PLATFORM_CROFT_PYTHON_SOURCE", raising=False)
    with patch.object(launcher, "python_croft_command", return_value=None):
        with patch.object(launcher, "_uv_executable", return_value=None):
            with pytest.raises(RuntimeError, match="needs uv"):
                launcher.install_python_croft()
