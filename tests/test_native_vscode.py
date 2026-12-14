"""Native VS Code replaces the screenshot-backed Code Space action."""
from __future__ import annotations

import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from unittest.mock import patch

import pytest

from tui_platform import native_vscode


ROOT = Path(__file__).parents[1]
HOST_HELPER = ROOT / "scripts" / "native-vscode-host.py"


def test_native_vscode_opens_original_workspace_without_shell(tmp_path):
    project = tmp_path / "EO space project"
    project.mkdir()
    with patch("tui_platform.native_vscode.shutil.which",
               side_effect=lambda name: "/usr/bin/code" if name == "code" else None), \
         patch("tui_platform.native_vscode.subprocess.Popen") as popen:
        assert native_vscode.launch_native_vscode(project) == "Native VS Code launch requested."
    args, kwargs = popen.call_args
    assert args[0] == ["/usr/bin/code", "--new-window", str(project.resolve())]
    assert kwargs["cwd"] == str(project.resolve())
    assert kwargs["start_new_session"] is True
    assert kwargs["stdin"] == subprocess.DEVNULL


def test_native_vscode_reports_missing_host_editor(tmp_path):
    with patch("tui_platform.native_vscode.shutil.which", return_value=None):
        with pytest.raises(RuntimeError, match="not installed"):
            native_vscode.launch_native_vscode(tmp_path)


def test_docker_without_restricted_bridge_does_not_run_container_editor(monkeypatch, tmp_path):
    monkeypatch.setenv(native_vscode.SNAPSHOT_ENV, "/run/tui-platform/host-apps.json")
    monkeypatch.delenv(native_vscode.BRIDGE_ENV, raising=False)
    with patch("tui_platform.native_vscode.subprocess.Popen") as popen:
        with pytest.raises(RuntimeError, match="without the native VS Code host bridge"):
            native_vscode.open_code_space(tmp_path)
        popen.assert_not_called()


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="Unix domain sockets required")
def test_host_bridge_launches_only_fixed_native_editor_for_original_host_dir(tmp_path):
    project = tmp_path / "host project"
    project.mkdir()
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    executable = fake_bin / "code"
    args_log = tmp_path / "launched-args.txt"
    executable.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$NATIVE_VSCODE_TEST_ARGS"\n')
    executable.chmod(0o755)
    bridge_dir = tmp_path / "private"
    bridge_dir.mkdir(mode=0o700)
    bridge_socket = bridge_dir / "vscode.sock"
    env = dict(os.environ, PATH=str(fake_bin) + os.pathsep + os.environ.get("PATH", ""),
               NATIVE_VSCODE_TEST_ARGS=str(args_log))
    server = subprocess.Popen(
        [sys.executable, str(HOST_HELPER), str(bridge_socket), str(project)],
        env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            if bridge_socket.is_socket():
                break
            if server.poll() is not None:
                pytest.fail("Native VS Code host helper exited before listening")
            time.sleep(.02)
        assert bridge_socket.is_socket()
        assert bridge_socket.stat().st_mode & 0o777 == 0o600

        # A caller cannot inject a different host executable or workspace.
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.connect(str(bridge_socket))
            client.sendall(b"OPEN /etc\n")
            assert client.recv(32) == b"DENIED\n"
        assert not args_log.exists()

        assert native_vscode.request_host_vscode(str(bridge_socket)).endswith("on the host.")
        for _ in range(100):
            if args_log.exists():
                break
            time.sleep(.02)
        assert args_log.read_text().splitlines() == ["--new-window", str(project.resolve())]
    finally:
        server.terminate()
        try:
            server.wait(timeout=3)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=3)


def test_live_code_space_embeds_editor_with_native_fallback():
    workspace = (ROOT / "src/tui_platform/workspace.py").read_text()
    widgets = (ROOT / "src/tui_platform/host_apps_widget.py").read_text()
    editor = (ROOT / "src/tui_platform/code_server_view.py").read_text()
    assert "await holder.mount(EmbeddedCodeServer(" in workspace
    assert '"code-editor-holder"' in workspace
    assert 'self.app.run_worker(self.app._load_code(), group="code-load", exclusive=True)' in widgets
    assert 'id="code-server-native"' in editor
    assert "asyncio.to_thread(open_code_space, self.root)" in editor
