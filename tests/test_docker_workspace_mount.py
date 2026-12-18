"""The single-command launcher mounts the invoking host directory directly."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts" / "run-docker-with-apps.sh"


def _write_executable(path, body):
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


def test_docker_launcher_bind_mounts_invoking_directory_with_host_permissions(tmp_path):
    project = tmp_path / "my EO project"
    project.mkdir()
    (project / "workflow.cwl").write_text("class: Workflow\n")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    calls = tmp_path / "docker-calls.txt"
    _write_executable(fake_bin / "docker", (
        "#!/bin/sh\n"
        'printf "CALL\\n" >> "$DOCKER_CALLS"\n'
        'printf "%s\\n" "$@" >> "$DOCKER_CALLS"\n'
        'printf "END\\n" >> "$DOCKER_CALLS"\n'
    ))
    _write_executable(fake_bin / "python3", "#!/bin/sh\nprintf '[]\\n'\n")
    env = dict(os.environ, PATH=str(fake_bin) + os.pathsep + os.environ["PATH"],
               DOCKER_CALLS=str(calls))
    completed = subprocess.run(
        ["sh", str(SCRIPT), "tui-platform:kitty"], cwd=project, env=env,
        text=True, capture_output=True, timeout=15, check=False,
    )
    assert completed.returncode == 0, completed.stderr
    commands = [part.splitlines() for part in calls.read_text().split("CALL\n") if part.strip()]
    run = next(cmd for cmd in commands if "--workdir" in cmd)
    assert "--mount" in run
    assert f"type=bind,source={project.resolve()},target=/workspace" in run
    assert run[run.index("--workdir") + 1] == "/workspace"
    assert run[run.index("--user") + 1] == f"{os.getuid()}:{os.getgid()}"
    assert "TUI_PLATFORM_WORKSPACE=/workspace" in run
    assert "TUI_PLATFORM_CROFT_BIN=/home/tui/.local/share/tui-platform/bin/croft" in run
    assert "TUI_PLATFORM_CROFT_HOME=/home/tui/.local/share/tui-platform/croft-home" in run
    assert any("target=/run/tui-platform/native-vscode" in arg for arg in run)
    assert "TUI_PLATFORM_NATIVE_VSCODE_BRIDGE=/run/tui-platform/native-vscode/vscode.sock" in run
    assert "native-vscode-host.py" in SCRIPT.read_text()
    assert "tui-platform:kitty" in run
    assert "source=" + str(ROOT) + ",target=/workspace" not in "\n".join(run)
    assert "/var/run/docker.sock" not in "\n".join(run)


def test_docker_launcher_installer_preserves_preexisting_native_entrypoint(tmp_path):
    home = tmp_path / "home"
    bin_dir = home / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    native = bin_dir / "tui-platform"
    native.write_text("#!/bin/sh\nprintf 'native'\n")
    env = dict(os.environ, HOME=str(home))
    installer = ROOT / "scripts" / "install-docker-launcher.sh"
    for _ in range(2):
        result = subprocess.run(["sh", str(installer)], env=env,
                                text=True, capture_output=True, timeout=15)
        assert result.returncode == 0, result.stderr
    assert native.is_symlink()
    assert native.resolve() == ROOT / "scripts" / "docker-tui-platform.sh"
    assert (bin_dir / "tui-platform.native").read_text().endswith("printf 'native'\n")


def test_code_server_receives_direct_local_or_mounted_workspace_without_copy():
    workspace = (ROOT / "src/tui_platform/workspace.py").read_text()
    code = (ROOT / "src/tui_platform/code_server_view.py").read_text()
    launcher = (ROOT / "scripts/docker-tui-platform.sh").read_text()
    assert 'Path(os.environ.get("TUI_PLATFORM_WORKSPACE") or Path.cwd()).resolve()' in workspace
    assert "str(self.root)" in code
    assert "self.root.is_dir()" in code
    assert "_warm_workspace" not in code
    assert "workspace_path_index" not in code
    assert 'exec kitty --hold --directory "$workspace_dir"' in launcher
