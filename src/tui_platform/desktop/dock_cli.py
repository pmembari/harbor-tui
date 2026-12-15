"""GNOME Shell docking lifecycle managed exclusively by the tui-platform CLI.

The extension is bundled as package data, so editable and wheel installs share
the same supported entrypoint. No shell scripts or privileged commands needed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from importlib.resources import files
from pathlib import Path
import shutil
import subprocess
import sys


EXTENSION_ID = "tui-dock@tui-platform"
ASSETS = ("extension.js", "metadata.json")


def extension_path() -> Path:
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "gnome-shell" / "extensions" / EXTENSION_ID


def source_bytes(name: str) -> bytes:
    if name not in ASSETS:
        raise ValueError("Unsupported dock resource")
    return files("tui_platform").joinpath("gnome_extension", name).read_bytes()


def _run(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(args, text=True, capture_output=True, check=check, timeout=15)


def _require_gnome_extensions() -> str:
    executable = shutil.which("gnome-extensions")
    if not executable:
        raise OSError("gnome-extensions not found. Docking requires a GNOME Shell desktop.")
    if not (os.environ.get("DBUS_SESSION_BUS_ADDRESS") or os.environ.get("XDG_SESSION_TYPE")):
        raise OSError("No desktop session detected. Run this command from your GNOME desktop terminal.")
    return executable


def _installed_version() -> bool:
    target = extension_path()
    try:
        return all((target / name).read_bytes() == source_bytes(name) for name in ASSETS)
    except OSError:
        return False


def status() -> dict:
    target = extension_path()
    result = {"extension": EXTENSION_ID, "path": str(target),
              "installed": all((target / name).is_file() for name in ASSETS),
              "up_to_date": _installed_version(), "state": "unavailable"}
    exe = shutil.which("gnome-extensions")
    if exe:
        try:
            completed = _run(exe, "info", EXTENSION_ID, check=False)
            if completed.returncode == 0:
                for line in completed.stdout.splitlines():
                    if line.lstrip().lower().startswith("state:"):
                        result["state"] = line.split(":", 1)[1].strip()
                        break
                else:
                    result["state"] = "registered"
            else:
                result["state"] = "not registered"
        except (OSError, subprocess.SubprocessError):
            result["state"] = "unavailable"
    return result


def _reload() -> None:
    exe = _require_gnome_extensions()
    # Avoid an unconditional disable, as it can disrupt a running IDE.
    enabled = _run(exe, "list", "--enabled", check=False)
    if EXTENSION_ID in enabled.stdout.splitlines():
        _run(exe, "disable", EXTENSION_ID)
    enabled = _run(exe, "enable", EXTENSION_ID, check=False)
    if enabled.returncode != 0:
        details = (enabled.stderr or enabled.stdout).strip()
        raise OSError("Could not activate GNOME dock. Log out and back in once, then run "
                      "'tui-platform dock reload'. " + details[:180])


def install() -> dict:
    _require_gnome_extensions()
    target = extension_path()
    target.mkdir(parents=True, exist_ok=True)
    for name in ASSETS:
        content = source_bytes(name)
        destination = target / name
        # Reject symlink destinations to avoid writing outside the user extension directory.
        if destination.is_symlink():
            raise OSError("Refusing to overwrite symlink: " + str(destination))
        temporary = destination.with_name(destination.name + ".tmp")
        if temporary.exists() and temporary.is_symlink():
            raise OSError("Refusing to overwrite symlink: " + str(temporary))
        try:
            temporary.write_bytes(content)
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)
    _reload()
    return status()


def reload() -> dict:
    if not all((extension_path() / name).is_file() for name in ASSETS):
        raise OSError("Dock is not installed. Run 'tui-platform dock install' first.")
    _reload()
    return status()


def uninstall() -> dict:
    target = extension_path()
    exe = shutil.which("gnome-extensions")
    if exe:
        _run(exe, "disable", EXTENSION_ID, check=False)
    for name in ASSETS:
        (target / name).unlink(missing_ok=True)
    try:
        target.rmdir()
    except OSError:
        pass  # Keep unexpected user files.
    return status()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="tui-platform dock",
                                     description="Manage the GNOME Shell IDE docking integration.")
    parser.add_argument("action", choices=("install", "status", "reload", "uninstall"))
    args = parser.parse_args(argv)
    try:
        result = {"install": install, "status": status, "reload": reload,
                  "uninstall": uninstall}[args.action]()
    except (OSError, subprocess.SubprocessError) as exc:
        print("Dock: " + str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0
