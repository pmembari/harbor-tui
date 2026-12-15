"""VS Code fork TUI release deployment without Code-OSS development processes."""
import hashlib
from io import BytesIO
from pathlib import Path
import subprocess
import tarfile
from contextlib import contextmanager
from unittest.mock import patch

import pytest

from tui_platform import vscode_tui_launcher as launcher


def test_local_prebuilt_fork_is_used_without_rebuild(tmp_path, monkeypatch):
    checkout = tmp_path / "vscode"
    (checkout / "src/vs/editor").mkdir(parents=True)
    (checkout / "tui/dist").mkdir(parents=True)
    (checkout / "tui/package.json").write_text("{}")
    built = checkout / "tui/dist/vscode-tui.mjs"
    built.write_text("console.log('built');")
    monkeypatch.setenv("TUI_PLATFORM_VSCODE_ROOT", str(checkout))
    with patch.object(launcher, "_node_executable", return_value="/usr/bin/node"):
        assert launcher.vscode_tui_command() == ["/usr/bin/node", str(built)]
    # No npm install, esbuild or dev server is called at runtime.


def test_unbuilt_source_does_not_trigger_compilation(tmp_path, monkeypatch):
    checkout = tmp_path / "vscode"
    (checkout / "src/vs/editor").mkdir(parents=True)
    (checkout / "tui").mkdir(parents=True)
    (checkout / "tui/package.json").write_text("{}")
    monkeypatch.setenv("TUI_PLATFORM_VSCODE_ROOT", str(checkout))
    monkeypatch.setenv("TUI_PLATFORM_VSCODE_TUI_HOME", str(tmp_path / "cache"))
    assert launcher.vscode_tui_command() is None


def test_same_kitty_terminal_is_inherited_and_restored(tmp_path):
    steps = []

    @contextmanager
    def suspend():
        steps.append("suspended")
        try:
            yield
        finally:
            steps.append("resumed")

    def fake_run(argv, **kwargs):
        assert steps == ["suspended"]
        assert argv == ["/usr/bin/node", "/opt/vscode-tui.mjs", str(tmp_path)]
        assert kwargs["cwd"] == str(tmp_path)
        assert not any(name in kwargs for name in (
            "stdin", "stdout", "stderr", "shell", "start_new_session"
        ))
        return subprocess.CompletedProcess(argv, 0)

    with patch.object(launcher.subprocess, "run", side_effect=fake_run):
        assert launcher.launch_vscode_tui(
            tmp_path, suspend, ["/usr/bin/node", "/opt/vscode-tui.mjs"]
        ) == 0
    assert steps == ["suspended", "resumed"]


def test_terminal_restored_when_node_exits_with_error(tmp_path):
    steps = []

    @contextmanager
    def suspend():
        steps.append("suspended")
        try:
            yield
        finally:
            steps.append("resumed")

    with patch.object(launcher.subprocess, "run", side_effect=OSError("node failed")):
        with pytest.raises(OSError):
            launcher.launch_vscode_tui(
                tmp_path, suspend, ["/usr/bin/node", "/opt/vscode-tui.mjs"]
            )
    assert steps == ["suspended", "resumed"]


def make_archive(payload=b"console.log('native TUI');"):
    output = BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as tar:
        info = tarfile.TarInfo(name="vscode-tui.mjs")
        info.size = len(payload)
        tar.addfile(info, BytesIO(payload))
    return output.getvalue()


def test_verified_release_install_is_cached(tmp_path, monkeypatch):
    monkeypatch.setenv("TUI_PLATFORM_VSCODE_TUI_HOME", str(tmp_path / "installed"))
    monkeypatch.delenv("TUI_PLATFORM_VSCODE_ROOT", raising=False)
    archive = make_archive()
    digest = hashlib.sha256(archive).hexdigest()
    calls = []

    def downloaded(url, limit):
        calls.append(url)
        return ((digest + "  vscode-tui-node22.tar.gz\n").encode()
                if url.endswith("/SHA256SUMS") else archive)

    with patch.object(launcher, "_checkout", return_value=None), \
         patch.object(launcher, "_node_executable", return_value="/usr/bin/node"), \
         patch.object(launcher, "_download", side_effect=downloaded):
        command = launcher.install_vscode_tui()
        assert command[0] == "/usr/bin/node"
        assert Path(command[1]).read_bytes() == b"console.log('native TUI');"
        again = launcher.install_vscode_tui()
    assert command == again
    assert len(calls) == 2  # no second download


def test_checksum_mismatch_rejected_before_install(tmp_path, monkeypatch):
    monkeypatch.setenv("TUI_PLATFORM_VSCODE_TUI_HOME", str(tmp_path / "installed"))
    with patch.object(launcher, "_checkout", return_value=None), \
         patch.object(launcher, "_node_executable", return_value="/usr/bin/node"), \
         patch.object(launcher, "_download", side_effect=[
             (b"0" * 64) + b"  vscode-tui-node22.tar.gz\n", make_archive()
         ]):
        with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
            launcher.install_vscode_tui()
    assert not (tmp_path / "installed/current/vscode-tui.mjs").exists()


def test_archive_rejects_multiple_members():
    output = BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as tar:
        for name in ("vscode-tui.mjs", "../evil"):
            info = tarfile.TarInfo(name=name)
            info.size = 1
            tar.addfile(info, BytesIO(b"x"))
    with pytest.raises(RuntimeError, match="Unexpected"):
        launcher._extract_bundle(output.getvalue())


def test_workspace_routes_to_vscode_prebuilt_by_default():
    from tui_platform.workspace import PlatformWorkspace
    import inspect

    source = inspect.getsource(PlatformWorkspace._load_code)
    assert '"TUI_PLATFORM_CODE_SPACE_ENGINE", "vscode"' in source
    assert "return await self._load_vscode_code()" in source
    assert 'engine == "python"' in source
    assert 'engine != "rust"' in source
    assert "code-server" not in inspect.getsource(PlatformWorkspace._load_vscode_code)


def test_runtime_info_accepts_fork_handshake():
    import json
    info = {
        "runtime": "vscode-tui", "protocol": 1, "rendering": "terminal",
        "workspaceArgument": True,
        "launcher": {"appId": "__vscode_tui__", "displayName": "VS Code TUI"},
        "capabilities": {"editor": True, "electron": False, "codeServer": False},
    }
    proc = subprocess.CompletedProcess([], 0, stdout=json.dumps(info), stderr="")
    with patch.object(launcher.subprocess, "run", return_value=proc) as run:
        assert launcher.runtime_info(["/usr/bin/node", "/opt/vscode-tui.mjs"]) == info
    assert run.call_args.args[0][-1] == "--runtime-info"
    assert run.call_args.kwargs["timeout"] <= 6


def test_runtime_info_rejects_legacy_and_browser_runtime():
    import json
    good = {
        "runtime": "vscode-tui", "protocol": 1, "rendering": "terminal",
        "workspaceArgument": True,
        "launcher": {"appId": "__vscode_tui__", "displayName": "VS Code TUI"},
        "capabilities": {"editor": True, "electron": False, "codeServer": False},
    }
    for payload in ("not json", json.dumps({**good, "protocol": 2}),
                    json.dumps({**good, "launcher": {"appId": "__code_space__"}}),
                    json.dumps({**good, "capabilities": {**good["capabilities"], "codeServer": True}})):
        proc = subprocess.CompletedProcess([], 0, stdout=payload, stderr="")
        with patch.object(launcher.subprocess, "run", return_value=proc):
            with pytest.raises(RuntimeError):
                launcher.runtime_info(["node", "vscode-tui.mjs"])


def test_vscode_workspace_checks_runtime_before_terminal_handoff():
    from tui_platform.workspace import PlatformWorkspace
    import inspect
    source = inspect.getsource(PlatformWorkspace._load_vscode_code)
    assert "await asyncio.to_thread(runtime_info, command)" in source
    assert source.index("await asyncio.to_thread(runtime_info, command)") < source.index("exit_code = launch_vscode_tui(")


def test_force_install_bypasses_cached_runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("TUI_PLATFORM_VSCODE_TUI_HOME", str(tmp_path / "installed"))
    archive = make_archive(b"console.log('replacement');")
    digest = hashlib.sha256(archive).hexdigest()
    downloads = []

    def download(url, limit):
        downloads.append(url)
        return (f"{digest}  vscode-tui-node22.tar.gz\n".encode()
                if url.endswith("/SHA256SUMS") else archive)

    with patch.object(launcher, "_checkout", return_value=None), \\
         patch.object(launcher, "_node_executable", return_value="/usr/bin/node"), \\
         patch.object(launcher, "_download", side_effect=download):
        command = launcher.install_vscode_tui()
        assert launcher.install_vscode_tui(force=True) == command
    assert len(downloads) == 4
    assert Path(command[1]).read_bytes() == b"console.log('replacement');"


def test_capability_summary_excludes_unimplemented_workbench_services():
    info = {"capabilities": {
        "editor": True, "fileExplorer": True, "recursiveExplorer": True,
        "workspaceSearch": True, "gitStatus": True,
        "extensionHost": False, "debugger": False, "electron": False,
    }}
    names = launcher.supported_features(info)
    assert "Nested Explorer" in names
    assert "Workspace Search" in names
    assert "Git status" in names
    assert "extensionHost" not in launcher.feature_summary(info)
    assert "debugger" not in launcher.feature_summary(info)
