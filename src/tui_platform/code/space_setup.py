"""Small, repeatable Code Space setup: editor preferences, extensions and EO tools.

No APEx bootstrap, cloud credentials, sample repos, Jupyter environments,
or unrelated scientific packages are installed by this module.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import subprocess
import tempfile
from urllib.request import Request, urlopen

EXTENSIONS = (
    "ms-python.python",
    "redhat.vscode-yaml",
    "sbg-rabix.benten-cwl",
    "ms-toolsai.jupyter",
)
EOAP_REPOS = (
    "eoap-validator-vscode",
    "cwl-metadata-editor",
    "cwl-uml-viewer",
)
# These are the extension IDs from the upstream eoap/* package.json files.
# The GitHub repository names are not accepted as VS Code extension IDs.
EOAP_EXTENSION_IDS = {
    "eoap-validator-vscode": "terradue.eoap-validator-vscode",
    "cwl-metadata-editor": "terradue.cwl-metadata-editor",
    "cwl-uml-viewer": "terradue.cwl-uml",
}
TOOLS = ("cwltool", "rasterio", "transpiler-mate")
# Keep directories visible in Explorer, but avoid expensive recursive
# file-system watchers on generated dependency trees. VS Code remains the
# authority for file reads, saves and live directory updates.
PREFERENCES = {
    "workbench.colorTheme": "Default Dark Modern",
    "files.watcherExclude": {
        "**/.git/objects/**": True,
        "**/.git/subtree-cache/**": True,
        "**/.venv/**": True,
        "**/venv/**": True,
        "**/node_modules/**": True,
        "**/__pycache__/**": True,
        "**/.mypy_cache/**": True,
        "**/.pytest_cache/**": True,
    },
    "search.followSymlinks": False,
}
KEYBINDINGS = (
    {"key": "ctrl+c", "command": "workbench.action.terminal.copySelection",
     "when": "terminalFocus && terminalTextSelected"},
    {"key": "ctrl+v", "command": "workbench.action.terminal.paste",
     "when": "terminalFocus"},
)


def user_data_dir(home=None):
    return (Path.home() if home is None else Path(home)) / ".local/share/tui-platform/code-server"


def extensions_dir(home=None):
    return user_data_dir(home) / "extensions"


def _read_json(path, default):
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(result, type(default)):
            return result
    except (OSError, ValueError):
        pass
    return default


def configure_code_space(home=None):
    """Merge defaults; do not erase existing themes, settings or keybindings."""
    root = user_data_dir(home)
    folder = root / "User"
    folder.mkdir(parents=True, exist_ok=True)
    settings = folder / "settings.json"
    values = _read_json(settings, {})
    for key, value in PREFERENCES.items():
        values.setdefault(key, value)
    settings.write_text(json.dumps(values, indent=2) + "\n", encoding="utf-8")

    keyfile = folder / "keybindings.json"
    bindings = _read_json(keyfile, [])
    for new_binding in KEYBINDINGS:
        if not any(existing.get("key") == new_binding["key"]
                   and existing.get("when") == new_binding["when"]
                   for existing in bindings if isinstance(existing, dict)):
            bindings.append(dict(new_binding))
    keyfile.write_text(json.dumps(bindings, indent=2) + "\n", encoding="utf-8")
    return root


def _run_extension_command(executable, *args):
    command = [str(executable), "--user-data-dir", str(user_data_dir()),
               "--extensions-dir", str(extensions_dir()), *args]
    result = subprocess.run(
        command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, timeout=100, check=False,
    )
    if result.returncode:
        # Never pass downloaded response bodies or tokens to user-facing text.
        raise RuntimeError(f"Extension CLI failed with exit code {result.returncode}")


def _installed_extensions(executable):
    """Ask the actual code-server profile which extensions are installed.

    The old .done marker could permanently suppress missing or failed VSIX
    installations; a fresh profile must never inherit that false success.
    """
    command = [str(executable), "--user-data-dir", str(user_data_dir()),
               "--extensions-dir", str(extensions_dir()), "--list-extensions"]
    result = subprocess.run(
        command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, timeout=30, check=False,
    )
    if result.returncode:
        raise RuntimeError("Cannot list installed Code Space extensions")
    return {line.strip().split("@", 1)[0].casefold()
            for line in result.stdout.splitlines() if "." in line}


def code_space_tools_bin(home=None):
    """The isolated venv used by CWL, rasterio, and Transpiler-Mate."""
    return ((Path.home() if home is None else Path(home)) /
            ".local/share/tui-platform/code-space-tools/bin")


def _latest_vsix(repo):
    url = f"https://api.github.com/repos/eoap/{repo}/releases/latest"
    req = Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "tui-platform-code-space",
    })
    with urlopen(req, timeout=20) as response:
        release = json.load(response)
    assets = [asset for asset in release.get("assets", ())
              if str(asset.get("name", "")).lower().endswith(".vsix")]
    if len(assets) != 1:
        raise RuntimeError(f"{repo}: expected exactly one release VSIX")
    return assets[0]["browser_download_url"]


def install_extensions(executable, *, include_eoap=True):
    """Ensure the requested Marketplace and exact EOAP GitHub VSIX extensions.

    Repair a missing extension even when a previous run wrote a .done marker.
    Install only missing entries to avoid constant heavy reinstallations.
    """
    configure_code_space()
    extensions_dir().mkdir(parents=True, exist_ok=True)
    marker = user_data_dir() / "eoap-extensions-v2.done"
    errors = []
    try:
        installed = _installed_extensions(executable)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        # Without a trustworthy inventory, don't claim the setup is complete.
        return [f"Code Space extension inventory: {type(exc).__name__}"]
    for extension in EXTENSIONS:
        if extension.casefold() in installed:
            continue
        try:
            _run_extension_command(executable, "--install-extension", extension)
            installed.add(extension.casefold())
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            errors.append(f"{extension}: {type(exc).__name__}")
    if include_eoap:
        with tempfile.TemporaryDirectory(prefix="tui-code-vsix-") as directory:
            for repo, extension_id in EOAP_EXTENSION_IDS.items():
                if extension_id.casefold() in installed:
                    continue
                try:
                    url = _latest_vsix(repo)
                    req = Request(url, headers={"User-Agent": "tui-platform-code-space"})
                    with urlopen(req, timeout=45) as response:
                        data = response.read(50_000_001)
                    if len(data) > 50_000_000 or not data.startswith(b"PK"):
                        raise RuntimeError("Invalid or oversize VSIX archive")
                    destination = Path(directory) / (repo + ".vsix")
                    destination.write_bytes(data)
                    _run_extension_command(executable, "--install-extension",
                                           str(destination))
                    installed.add(extension_id.casefold())
                except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
                    errors.append(f"{repo}: {type(exc).__name__}")
    expected = {name.casefold() for name in EXTENSIONS}
    if include_eoap:
        expected.update(name.casefold() for name in EOAP_EXTENSION_IDS.values())
    if not errors and expected.issubset(installed):
        marker.write_text("installed\n", encoding="utf-8")
    elif marker.exists():
        marker.unlink()
    return errors

def install_python_tools(*, home=None):
    """Only three direct EO tools, in their own venv; not in the TUI's interpreter."""
    if os.environ.get("TUI_PLATFORM_HOST_APPS_SNAPSHOT") or Path("/.dockerenv").is_file():
        # Tools are installed in the Docker build, not a pip-less runtime.
        return []
    import venv
    base = code_space_tools_bin(home).parent
    python = base / "bin/python"
    if (base / ".eo-tools-ready").is_file():
        return []
    if not python.is_file():
        venv.EnvBuilder(with_pip=True).create(base)
    cmd = [str(python), "-m", "pip", "install", "--disable-pip-version-check",
           "--no-input", "--no-cache-dir", *TOOLS]
    completed = subprocess.run(cmd, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True,
                               timeout=480, check=False)
    if completed.returncode:
        return ["CWL/rasterio/Transpiler-Mate tools could not be installed"]
    (base / ".eo-tools-ready").write_text("installed\n", encoding="utf-8")
    return []


async def setup_code_space(executable, *, install_tools=True):
    """Keep downloads and extension installations off Textual's event loop."""
    configure_code_space()
    errors = await asyncio.to_thread(install_extensions, executable)
    if install_tools:
        errors.extend(await asyncio.to_thread(install_python_tools))
    return errors
