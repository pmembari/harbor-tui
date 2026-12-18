"""Code Space uses Croft's native terminal pipeline, not Chromium frames."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
from unittest.mock import patch

import pytest

from tui_platform import croft_launcher


def test_croft_resolution_is_optional_and_prefers_path(tmp_path):
    with patch("tui_platform.croft_launcher.shutil.which", return_value="/usr/local/bin/croft"):
        assert croft_launcher.croft_executable() == "/usr/local/bin/croft"


def test_croft_refuses_missing_binary_without_suspending(tmp_path):
    def forbidden_suspend():
        raise AssertionError("Terminal must not be suspended if Croft is missing")
    with patch("tui_platform.croft_launcher.croft_executable", return_value=None):
        with pytest.raises(RuntimeError, match="Retry from Code Space"):
            croft_launcher.launch_croft(tmp_path, forbidden_suspend)


def test_croft_refuses_invalid_workspace(tmp_path):
    with pytest.raises(RuntimeError, match="unavailable"):
        croft_launcher.launch_croft(tmp_path / "absent", lambda: None)


def test_croft_receives_same_tty_and_restores_after_exit(tmp_path):
    workspace = tmp_path / "My EO Project"
    workspace.mkdir()
    transitions = []

    @contextmanager
    def suspend():
        transitions.append("suspended")
        try:
            yield
        finally:
            transitions.append("resumed")

    def fake_run(args, **kwargs):
        assert transitions == ["suspended"]
        assert args == ["/usr/bin/croft", str(workspace.resolve())]
        assert kwargs["cwd"] == str(workspace.resolve())
        assert kwargs["check"] is False
        assert "stdin" not in kwargs and "stdout" not in kwargs
        assert "stderr" not in kwargs and "shell" not in kwargs
        return subprocess.CompletedProcess(args, 0)

    with patch("tui_platform.croft_launcher.croft_executable", return_value="/usr/bin/croft"), \
         patch("tui_platform.croft_launcher.subprocess.run", side_effect=fake_run):
        assert croft_launcher.launch_croft(workspace, suspend=suspend) == 0
    assert transitions == ["suspended", "resumed"]


def test_croft_terminal_restored_even_on_process_exception(tmp_path):
    transitions = []

    @contextmanager
    def suspend():
        transitions.append("enter")
        try:
            yield
        finally:
            transitions.append("exit")

    with patch("tui_platform.croft_launcher.croft_executable", return_value="/usr/bin/croft"), \
         patch("tui_platform.croft_launcher.subprocess.run", side_effect=OSError("test")):
        with pytest.raises(OSError):
            croft_launcher.launch_croft(tmp_path, suspend=suspend)
    assert transitions == ["enter", "exit"]


def test_docker_croft_home_persists_in_writable_volume(tmp_path):
    home = tmp_path / "editor-volume" / "croft-home"
    env = croft_launcher.croft_environment({
        "TUI_PLATFORM_HOST_APPS_SNAPSHOT": "/run/tui-platform/host-apps.json",
        "TUI_PLATFORM_CROFT_HOME": str(home),
        "TERM": "xterm-kitty",
    })
    assert env["HOME"] == str(home)
    assert env["XDG_CONFIG_HOME"] == str(home / ".config")
    assert env["XDG_CACHE_HOME"] == str(home / ".cache")
    assert env["TERM"] == "xterm-kitty"
    assert home.is_dir()


def test_host_croft_uses_existing_env_without_mutation():
    original = {"TERM": "xterm-kitty", "HOME": "/home/person"}
    env = croft_launcher.croft_environment(original)
    assert env == original and env is not original


def test_install_script_verifies_archive_and_never_uses_curl_pipe_shell():
    script = (Path(__file__).parents[1] / "scripts/install-croft.sh").read_text()
    assert "SHA256SUMS" in script
    assert "$hashcmd -c -" in script
    assert "install -m 755" in script
    assert "cargo install" not in script
    assert "curl -fsSL " not in script
    assert "| sh" not in script


def test_croft_legacy_launcher_remains_native_terminal_takeover():
    root = Path(__file__).parents[1]
    source = (root / "src/tui_platform/workspace.py").read_text()
    app = (root / "src/tui_platform/host_apps_widget.py").read_text()
    assert "launch_croft(root, suspend=self.suspend)" in source
    assert 'from .code_server_view import EmbeddedCodeServer' not in source
    assert "120 FPS delivery target" not in app
    assert 'self.app.run_worker(self.app._load_code(), group="code-load", exclusive=False)' in app
