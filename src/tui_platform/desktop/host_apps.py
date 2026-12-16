"""Discover installed desktop applications without executing desktop-file commands.

The same metadata is used natively and by a read-only Docker snapshot.
Host-side launching is deliberately unavailable inside a container.
"""
from __future__ import annotations

import configparser
import json
import os
from pathlib import Path
import subprocess

from ..app_icons import icon_thumbnail
from .vscode_session import is_microsoft_vscode


SNAPSHOT = Path("/run/tui-platform/host-apps.json")


def desktop_directories(home=None, env=None):
    environ = os.environ if env is None else env
    root = Path.home() if home is None else Path(home)
    xdg_home = Path(environ.get("XDG_DATA_HOME") or root / ".local/share")
    system = environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    bases = [xdg_home, *(Path(p) for p in system.split(":") if p)]
    bases += [Path("/var/lib/snapd/desktop"), Path("/var/lib/flatpak/exports/share"),
              root / ".local/share/flatpak/exports/share"]
    seen = set()
    for base in bases:
        directory = base / "applications"
        if str(directory) not in seen:
            seen.add(str(directory))
            yield directory


def _desktop_entry(path):
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str
    try:
        with path.open(encoding="utf-8-sig", errors="replace") as stream:
            parser.read_file(stream)
        if not parser.has_section("Desktop Entry"):
            return None
        entry = parser["Desktop Entry"]
        if entry.get("Type", "Application") != "Application":
            return None
        if entry.get("Hidden", "false").lower() == "true":
            return None
        if entry.get("NoDisplay", "false").lower() == "true":
            return None
        name = entry.get("Name", "").strip()
        if not name or not entry.get("Exec", "").strip():
            return None
        icon = entry.get("Icon", "").strip()
        return {"id": path.name, "name": name,
                "icon_png": icon_thumbnail(icon) if icon else "",
                "description": entry.get("Comment", "").strip()[:180],
                "category": entry.get("Categories", "").split(";")[0] or "Application",
                "source": "Snap" if str(path).startswith("/var/lib/snapd/")
                          else "Flatpak" if "flatpak" in str(path) else "Desktop",
                "desktop_file": str(path)}
    except (OSError, configparser.Error, ValueError):
        return None


def discover_applications(directories=None):
    """Deduplicate by desktop ID, preserving user XDG override precedence."""
    directories = desktop_directories() if directories is None else directories
    found = {}
    for folder in directories:
        try:
            files = sorted(folder.glob("*.desktop"))
        except OSError:
            continue
        for path in files:
            if path.name in found:
                continue
            item = _desktop_entry(path)
            if item:
                found[path.name] = item
    return sorted(found.values(), key=lambda a: (a["name"].casefold(), a["id"]))


def snapshot_applications(path=SNAPSHOT):
    """Read host-supplied names; never trust a mounted JSON file for execution."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    if not isinstance(raw, list):
        return []
    result = []
    for item in raw[:3000]:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        result.append({"id": str(item.get("id", ""))[:180],
                       "name": name[:150],
                       "category": str(item.get("category", "Application"))[:80],
                       "source": str(item.get("source", "Host"))[:30],
                       "description": str(item.get("description", ""))[:180],
                       "icon_png": str(item.get("icon_png", ""))[:100_000]})
    return sorted(result, key=lambda a: (a["name"].casefold(), a["id"]))


def list_applications():
    if os.environ.get("TUI_PLATFORM_HOST_APPS_SNAPSHOT"):
        return snapshot_applications(os.environ["TUI_PLATFORM_HOST_APPS_SNAPSHOT"])
    return discover_applications()


def launch_host_application(item):
    """Open only a desktop entry re-discovered on the native host.

    No shell, caller-controlled command, or Docker host command execution.
    """
    if is_microsoft_vscode(item):
        raise RuntimeError("Microsoft Visual Studio Code must open inside AppView; detached launch is disabled.")
    if os.environ.get("TUI_PLATFORM_HOST_APPS_SNAPSHOT"):
        raise RuntimeError("Host apps are catalog-only inside Docker; use native Kitty to launch.")
    installed = {a["id"]: a for a in discover_applications()}
    current = installed.get(item.get("id"))
    if current is None:
        raise RuntimeError("Application is no longer installed.")
    # Re-check trusted discovery metadata even if the cached tile was stale.
    if is_microsoft_vscode(current):
        raise RuntimeError("Microsoft Visual Studio Code must open inside AppView; detached launch is disabled.")
    gio = "/usr/bin/gio"
    if not Path(gio).is_file():
        raise RuntimeError("gio is not installed; install GLib desktop utilities.")
    try:
        # Gio reports missing desktop support, invalid Exec commands, and
        # unavailable Snap applications through its exit code. Using Popen
        # alone used to report false success even when nothing launched.
        completed = subprocess.run(
            [gio, "launch", current["desktop_file"]],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=15, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Desktop launcher timed out. Check your Ubuntu desktop session.") from exc
    if completed.returncode:
        # Do not echo arbitrary .desktop-file output or environment secrets.
        raise RuntimeError(
            f"Ubuntu desktop launcher exited with code {completed.returncode}. "
            "Try opening the app from Ubuntu's app menu or check the desktop entry."
        )
