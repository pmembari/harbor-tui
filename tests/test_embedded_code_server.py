"""Embedded Apps must render code-server without any GNOME window."""
from pathlib import Path
from unittest.mock import patch

from tui_platform.code_server_view import EmbeddedCodeServer, local_port
from tui_platform.workspace import PlatformWorkspace


def test_local_server_port_is_a_loopback_ephemeral_socket():
    port = local_port()
    assert 0 < port < 65536


def test_embedded_code_server_exposes_real_chromium_input_surface():
    source = (Path(__file__).parents[1] / "src/tui_platform/code_server_view.py").read_text()
    assert 'await self.page.goto(url' in source
    assert 'await self.page.screenshot' in source
    transport = (Path(__file__).parents[1] / "src/tui_platform/code_space_transport.py").read_text()
    assert 'await self.page.keyboard.press' in transport
    assert 'await self.page.keyboard.insert_text' in transport
    assert 'await self.page.mouse.wheel' in transport
    assert 'await self.page.mouse.down' in transport
    assert 'await self.page.mouse.up' in transport
    assert '"--bind-addr", f"127.0.0.1:{self.port}"' in source
    assert '"--auth", "none"' in source
    assert "NativeDock(" not in source


def test_container_installs_code_server_and_uses_unprivileged_user():
    root = Path(__file__).parents[1]
    docker = (root / "Dockerfile.kitty").read_text()
    task = (root / "Taskfile.yml").read_text()
    assert "ARG INSTALL_CODE_SERVER=true" in docker
    assert "https://code-server.dev/install.sh" in docker
    assert "USER tui" in docker
    assert "PLAYWRIGHT_BROWSERS_PATH=/ms-playwright" in docker
    assert "INSTALL_CODE_SERVER={{.INSTALL_CODE_SERVER" in task
    launcher = (root / "scripts/run-docker-with-apps.sh").read_text()
    assert '/workspace' in launcher


def test_apps_chooses_vscode_before_launching_embedded_editor():
    source = (Path(__file__).parents[1] / "src/tui_platform/workspace.py").read_text()
    assert 'id="apps-vscode"' in source
    assert 'if name == "apps-vscode":' in source
    assert 'self.run_worker(self._load_code(), group="code-load", exclusive=True)' in source
    assert 'if target == "code":\n            self.run_worker(self._load_code()' not in source
    assert 'id="code-install"' not in source


def test_vscode_selector_does_not_use_legacy_microsoft_devcontainer_as_gui():
    docker = (Path(__file__).parents[1] / "Dockerfile.kitty").read_text()
    assert "ARG INSTALL_CODE_SERVER=true" in docker
    assert "microsoft/vscode-devcontainers" not in docker


def test_kitty_docker_uses_rocky_linux_instead_of_python_slim():
    root = Path(__file__).parents[1]
    docker = (root / "Dockerfile.kitty").read_text()
    task = (root / "Taskfile.yml").read_text()
    assert "ARG ROCKY_IMAGE=rockylinux/rockylinux:10.2-minimal" in docker
    assert "FROM ${ROCKY_IMAGE}" in docker
    assert "FROM python:3.12-slim" not in docker
    assert "microdnf -y install" in docker
    assert "python3.12 -m venv /opt/venv" in docker
    assert "python -m playwright install --only-shell chromium" in docker
    assert "ROCKY_IMAGE={{.ROCKY_IMAGE" in task


def test_both_images_use_rocky_10_2_and_strict_trivy_gate():
    root = Path(__file__).parents[1]
    task = (root / "Taskfile.yml").read_text()
    for filename in ("Dockerfile", "Dockerfile.kitty"):
        docker = (root / filename).read_text()
        assert "ARG ROCKY_IMAGE=rockylinux/rockylinux:10.2-minimal" in docker
        assert "FROM ${ROCKY_IMAGE}" in docker
        assert "rockylinux:9-minimal" not in docker
    assert "docker:scan:" in task
    assert "container:scan:" in task
    assert "security:scan:" in task
    assert "sh scripts/scan-image.sh" in task
    assert "--severity UNKNOWN,LOW,MEDIUM,HIGH,CRITICAL --exit-code 1" in (root / "scripts/scan-image.sh").read_text()
    assert "--ignore-unfixed" not in task
    assert "rockylinux/rockylinux:10.2-minimal" in task


def test_trivy_scanner_falls_back_to_container_without_host_installation():
    root = Path(__file__).parents[1]
    script = (root / "scripts/scan-image.sh").read_text()
    task = (root / "Taskfile.yml").read_text()
    assert "command -v trivy" in script
    assert "docker save -o" in script
    assert "aquasec/trivy:0.77.0" in script
    assert "image --input /scan/image.tar" in script
    assert "--severity UNKNOWN,LOW,MEDIUM,HIGH,CRITICAL --exit-code 1" in script
    assert "/var/run/docker.sock" not in script
    assert "sh scripts/scan-image.sh" in task
    assert "command -v trivy >/dev/null" not in task


def test_both_images_upgrade_venv_pip_beyond_reported_cves():
    root = Path(__file__).parents[1]
    for filename in ("Dockerfile", "Dockerfile.kitty"):
        docker = (root / filename).read_text()
        assert "pip install --no-cache-dir --upgrade 'pip>=26.2,<27'" in docker
        assert docker.index("pip install --no-cache-dir --upgrade 'pip>=26.2,<27'") < docker.index("ENTRYPOINT")


def test_kitty_patches_reported_code_server_node_dependencies():
    docker = (Path(__file__).parents[1] / "Dockerfile.kitty").read_text()
    assert "AS patched-node" in docker
    assert "'tar@8.1.8'" in docker
    assert "'undici@7.30.5'" in docker
    assert "'ws@8.23.2'" in docker
    assert "'katex@0.18.2'" in docker
    assert "COPY --from=code-server-patched" in docker
    assert "ln -s \"/opt/secure-node/node_modules/$name\"" in docker
    assert "code-server --version" in docker
    assert "--ignore-unfixed" not in docker


def test_headless_image_installs_actual_project_distribution():
    root = Path(__file__).parents[1]
    docker = (root / "Dockerfile").read_text()
    project = (root / "pyproject.toml").read_text()
    assert 'name = "tui-platform"' in project
    assert "--find-links=/wheels tui-platform" in docker
    assert "--find-links=/wheels harbor-tui" not in docker


def test_both_images_upgrade_setuptools_and_kitty_checks_nested_packages():
    root = Path(__file__).parents[1]
    for filename in ("Dockerfile", "Dockerfile.kitty"):
        docker = (root / filename).read_text()
        assert "'setuptools>=84.1.0'" in docker
    kitty = (root / "Dockerfile.kitty").read_text()
    assert 'find "$server_root" -type f -path "*/node_modules/$name/package.json"' in kitty
    assert "Patched code-server dependencies verified" in kitty


def test_code_server_patched_before_copy_to_runtime():
    docker = (Path(__file__).parents[1] / "Dockerfile.kitty").read_text()
    assert "FROM patched-node AS code-server-patched" in docker
    assert "COPY --from=code-server-patched /usr/local/lib/" in docker
    assert "COPY --from=code-server-patched /usr/local/bin/" in docker
    assert "COPY --from=code-server-patched /opt/secure-node/node_modules/" in docker
    runtime = docker.rsplit("FROM ${ROCKY_IMAGE}", 1)[1]
    assert "install-code-server.sh" not in runtime
    assert "ln -s" not in runtime


def test_kitty_python_packages_do_not_leave_vulnerable_system_pip_in_runtime():
    docker = (Path(__file__).parents[1] / "Dockerfile.kitty").read_text()
    assert "AS python-venv" in docker
    assert "COPY --from=python-venv /opt/venv/" in docker
    assert "COPY --from=python-venv /ms-playwright/" in docker
    runtime = docker.rsplit("FROM ${ROCKY_IMAGE}", 1)[1]
    assert "python3-pip" not in runtime
    assert "pip install" not in runtime
    assert "'setuptools>=84.1.0'" in docker


def test_trivy_only_except_verified_vscode_markdown_false_positive():
    root = Path(__file__).parents[1]
    ignore = (root / ".trivyignore.yaml").read_text()
    script = (root / "scripts/scan-image.sh").read_text()
    workflow = (root / ".github/workflows/container-security.yml").read_text()
    assert ignore.count("  - id: ") == 1
    assert "GHSA-wx77-rp39-c6vg" in ignore
    assert "code-server-4.150.0/lib/vscode/extensions/markdown-basics/package.json" in ignore
    assert "expired_at: 2027-03-31" in ignore
    assert 'trivy image --ignorefile "$ignore_file"' in script
    assert "--ignorefile /trivyignore.yaml" in script
    assert "trivyignores: .trivyignore.yaml" in workflow
    assert "ignore-unfixed: false" in workflow


def test_runtime_python_environment_has_no_pip_sbom_vulnerability_source():
    root = Path(__file__).parents[1]
    for filename in ("Dockerfile", "Dockerfile.kitty"):
        docker = (root / filename).read_text()
        assert "pip check" in docker
        assert "pip uninstall --yes pip" in docker
        assert "importlib.util.find_spec('pip') is None" in docker
        assert docker.index("pip check") < docker.index("pip uninstall --yes pip")
        assert "COPY --from=" in docker

def test_kitty_runtime_smoke_check_does_not_invoke_uninstalled_pip():
    docker = (Path(__file__).parents[1] / "Dockerfile.kitty").read_text()
    runtime = docker.rsplit("FROM ${ROCKY_IMAGE}", 1)[1]
    assert "python -m pip check" not in runtime
    assert "tui-platform --help" in runtime
    builder = docker.split("FROM ${ROCKY_IMAGE} AS python-venv", 1)[1].split("FROM ${ROCKY_IMAGE}", 1)[0]
    assert "python -m pip check" in builder
    assert "pip uninstall --yes pip" in builder

def test_docker_uses_same_chromium_toolbar_as_native_kitty():
    root = Path(__file__).parents[1]
    docker = (root / "Dockerfile.kitty").read_text()
    controls = (root / "src/tui_platform/chromium_controls.py").read_text()
    assert "TUI_PLATFORM_CONTAINER=1" not in docker
    assert 'if os.environ.get("TUI_PLATFORM_CONTAINER") == "1":' not in controls
    assert "playwright install --only-shell chromium" in docker
    assert "p.chromium.launch(headless=True)" in docker
    assert "page.screenshot(type='png')" in docker
    assert 'self._toggle_native(True)' in controls  # Fallback on renderer errors.
    assert 'self._toggle_native(False)' in controls  # SVG artwork after first frame.



def test_code_server_input_refreshes_without_waiting_for_idle_frame():
    source = (Path(__file__).parents[1] / "src/tui_platform/code_server_view.py").read_text()
    assert "self.set_interval(0.8, self.capture)" not in source
    assert 'await self.page.add_init_script(script=_WORKBENCH_CHANGE_SCRIPT)' in source
    assert 'await self.page.expose_binding(' in source
    assert "def _editor_visible(self):" in source
    assert "asyncio.create_task(self._capture_after_input())" in source
    assert "self.request_capture()" in source
    assert 'self.page.screenshot(type="jpeg", quality=76' in source
    assert 'event.key == "ctrl+q"' in source  # Escape reaches VS Code.
    assert '"_capture_task", "_stream_task", "_pause_task"' in source
    assert 'CDPFrameStream(self.page, self._queue_frame)' in source
    assert 'self._latest_frame = encoded' in source
    assert 'self._input_dispatcher.send("text", event.character)' in source
    assert "self._frame_stream.stop()" in source


def test_direct_host_browser_access_is_explicit_and_never_opens_window():
    source = (Path(__file__).parents[1] / "src/tui_platform/code_server_view.py").read_text()
    assert 'id="code-server-direct-url"' in source
    assert 'self.app.copy_to_clipboard(f"http://127.0.0.1:{self.port}/")' in source
    assert 'Path("/.dockerenv").exists()' in source
    assert "webbrowser.open" not in source
    assert "subprocess.Popen" not in source
