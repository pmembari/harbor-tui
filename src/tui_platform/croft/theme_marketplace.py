"""VS Code theme marketplace for the native Croft editor.

Croft owns rendering and VS Code theme conversion. This module only discovers
theme extensions, asks Croft to import the selected theme, and activates the
resulting native palette. Downloaded extension code is never executed.
"""
from __future__ import annotations

import asyncio
import io
from dataclasses import dataclass
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile
import zipfile
try:
    import tomllib
except ImportError:  # Python 3.10 support without a new runtime dependency
    tomllib = None
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from rich.text import Text
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Input, Select, Static

from ..croft_launcher import croft_environment, croft_executable

MARKETPLACE_API = "https://marketplace.visualstudio.com/_apis/public/gallery/extensionquery"
OPEN_VSX_API = "https://open-vsx.org/api/-/search"
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_RESULTS = 30
MAX_VSIX_BYTES = 25 * 1024 * 1024
THEME_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{1,160}$")
IMPORTED_ID_RE = re.compile(r"\bas theme id ([a-z0-9][a-z0-9-]*)\b")


@dataclass(frozen=True)
class ThemeListing:
    identifier: str
    name: str
    publisher: str
    description: str = ""
    source: str = "microsoft"
    theme_id: str = ""


def _config_root(environ=None) -> Path:
    env = croft_environment(environ)
    return Path(env.get("XDG_CONFIG_HOME") or Path(env.get("HOME") or Path.home()) / ".config") / "croft"


def _request_json(url: str, *, payload: dict | None = None) -> dict:
    """Bound downloads, disallow non-HTTPS redirects and parse only JSON."""
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Accept": "application/json;api-version=3.0-preview.1",
        "User-Agent": "tui-platform-croft-themes/1.0",
    }
    if body is not None:
        headers["Content-Type"] = "application/json"
    with urlopen(Request(url, data=body, headers=headers), timeout=18) as response:
        if not response.geturl().startswith("https://"):
            raise RuntimeError("Theme service redirected outside HTTPS.")
        data = response.read(MAX_JSON_BYTES + 1)
    if len(data) > MAX_JSON_BYTES:
        raise RuntimeError("Theme service response exceeds its size limit.")
    parsed = json.loads(data)
    if not isinstance(parsed, dict):
        raise RuntimeError("Theme service returned invalid JSON.")
    return parsed


def search_themes(query: str, source: str = "microsoft") -> list[ThemeListing]:
    """Search theme packages without installing anything on the host."""
    query = query.strip()[:100]
    if not query:
        return []
    if source == "microsoft":
        payload = {
            "filters": [{
                "criteria": [
                    {"filterType": 8, "value": "Microsoft.VisualStudio.Code"},
                    {"filterType": 10, "value": query},
                ],
                "pageNumber": 1,
                "pageSize": MAX_RESULTS,
                "sortBy": 4,
                "sortOrder": 0,
            }],
            "assetTypes": [],
            "flags": 789,  # Categories + latest version + metadata, not executable files
        }
        document = _request_json(MARKETPLACE_API, payload=payload)
        packages = (document.get("results") or [{}])[0].get("extensions", [])
        found = []
        for extension in packages[:MAX_RESULTS]:
            publisher = extension.get("publisher") or {}
            namespace = publisher.get("publisherName", "")
            extension_name = extension.get("extensionName", "")
            categories = extension.get("categories") or []
            label = extension.get("displayName") or extension_name
            # The Marketplace search returns editors, utilities, and language
            # extensions too. Never advertise those as installable themes.
            if not any("theme" in str(category).casefold() for category in categories) \
                    and "theme" not in label.casefold():
                continue
            identifier = f"{namespace}.{extension_name}"
            if THEME_ID_RE.fullmatch(identifier):
                found.append(ThemeListing(
                    identifier, str(label)[:120], str(namespace)[:100],
                    str(extension.get("shortDescription") or "")[:320], "microsoft",
                ))
        return found
    if source == "openvsx":
        url = OPEN_VSX_API + "?" + urlencode({
            "query": query, "size": MAX_RESULTS, "offset": 0,
        })
        document = _request_json(url)
        found = []
        for extension in (document.get("extensions") or [])[:MAX_RESULTS]:
            namespace = extension.get("namespace", "")
            name = extension.get("name", "")
            label = extension.get("displayName") or name
            categories = extension.get("categories") or []
            if not any("theme" in str(category).casefold() for category in categories) \
                    and "theme" not in str(label).casefold():
                continue
            identifier = f"{namespace}.{name}"
            if THEME_ID_RE.fullmatch(identifier):
                found.append(ThemeListing(
                    identifier, str(label)[:120], str(namespace)[:100],
                    str(extension.get("description") or "")[:320], "openvsx",
                ))
        return found
    raise ValueError("Unknown theme marketplace.")



def _parse_manifest(path: Path) -> dict:
    """Read Croft theme manifests; Python 3.10 uses a small safe subset."""
    source = path.read_text(encoding="utf-8")
    if tomllib is not None:
        return tomllib.loads(source)
    # Croft theme manifests use simple key/value assignments and [[themes]];
    # ignore complex values instead of adding a mandatory runtime dependency.
    result: dict = {"themes": []}
    target = result
    for line in source.splitlines():
        stripped = line.strip()
        if stripped == "[[themes]]":
            target = {}
            result["themes"].append(target)
        elif not stripped.startswith("#") and "=" in stripped:
            key, raw = stripped.split("=", 1)
            key, raw = key.strip(), raw.strip()
            if raw.startswith('"') and raw.endswith('"'):
                try:
                    target[key] = json.loads(raw)
                except ValueError:
                    continue
    return result


def installed_themes(environ=None) -> list[ThemeListing]:
    """Discover installed native Croft theme manifests (no arbitrary code)."""
    directory = _config_root(environ) / "extensions"
    found = []
    for path in sorted(directory.glob("theme-*/extension.toml")):
        try:
            manifest = _parse_manifest(path)
            for entry in manifest.get("themes", []):
                theme_id = entry.get("id", "")
                if not isinstance(theme_id, str) or not re.fullmatch(r"[a-z0-9-]{1,120}", theme_id):
                    continue
                found.append(ThemeListing(
                    theme_id, str(entry.get("label") or theme_id),
                    "Croft native", str(manifest.get("description") or ""),
                    "installed", theme_id,
                ))
        except (OSError, ValueError, TypeError):
            continue
    return found


def active_theme(environ=None) -> str:
    path = _config_root(environ) / "config.json"
    try:
        prefs = json.loads(path.read_text(encoding="utf-8"))
        return str(prefs.get("theme") or "") if isinstance(prefs, dict) else ""
    except (OSError, ValueError):
        return ""


def activate_theme(theme_id: str, environ=None) -> None:
    """Safely update only the theme preference, retaining other user choices."""
    if not re.fullmatch(r"[a-z0-9-]{1,120}", theme_id):
        raise ValueError("Invalid Croft theme identifier.")
    root = _config_root(environ)
    if not (root / "extensions" / ("theme-" + theme_id) / "extension.toml").is_file():
        raise ValueError("This Croft theme has not been installed.")
    config = root / "config.json"
    if config.is_file():
        try:
            prefs = json.loads(config.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RuntimeError("Existing Croft preferences cannot be parsed.") from exc
        if not isinstance(prefs, dict):
            raise RuntimeError("Existing Croft preferences are not a JSON object.")
    else:
        prefs = {}
    prefs["theme"] = theme_id
    config.parent.mkdir(parents=True, exist_ok=True)
    staged = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=config.parent,
            prefix=".croft-theme-prefs-", delete=False,
        ) as output:
            staged = Path(output.name)
            json.dump(prefs, output, ensure_ascii=False, indent=2)
            output.write("\n")
        os.replace(staged, config)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)



def _run_croft_import(executable: str, argument: str, env: dict) -> str:
    completed = subprocess.run(
        [executable, "theme-import", argument], env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        check=False, timeout=120,
    )
    if completed.returncode:
        # Never pass downloaded extension output directly into the UI.
        raise RuntimeError("Croft could not convert this theme.")
    result = IMPORTED_ID_RE.search(completed.stdout)
    if not result:
        raise RuntimeError("Croft did not report an installed theme ID.")
    theme_id = result.group(1)
    if not (_config_root(env) / "extensions" / ("theme-" + theme_id)
            / "extension.toml").is_file():
        raise RuntimeError("Croft did not create its native theme manifest.")
    activate_theme(theme_id, env)
    return theme_id


def _download_openvsx_package(identifier: str) -> bytes:
    namespace, name = identifier.split(".", 1)
    metadata = _request_json(f"https://open-vsx.org/api/{namespace}/{name}/latest")
    url = (metadata.get("files") or {}).get("download")
    if not isinstance(url, str):
        raise RuntimeError("Open VSX did not provide a VSIX download.")
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != "open-vsx.org":
        raise RuntimeError("Open VSX returned an unexpected download host.")
    with urlopen(Request(url, headers={"User-Agent": "tui-platform-croft-themes/1.0"}),
                 timeout=40) as response:
        if not response.geturl().startswith("https://"):
            raise RuntimeError("Open VSX package download redirected outside HTTPS.")
        archive = response.read(MAX_VSIX_BYTES + 1)
    if len(archive) > MAX_VSIX_BYTES:
        raise RuntimeError("Open VSX theme package is too large.")
    return archive


def _import_vsix_bytes(archive: bytes, executable: str, env: dict) -> str:
    """Extract only theme documents from a VSIX, never its extension code."""
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        members = bundle.infolist()
        if len(members) > 4000:
            raise RuntimeError("Open VSX theme archive has too many files.")
        manifest_info = next((info for info in members
                              if info.filename == "extension/package.json"), None)
        if manifest_info is None or manifest_info.file_size > 512 * 1024:
            raise RuntimeError("Open VSX package has no safe extension manifest.")
        package = json.loads(bundle.read(manifest_info))
        themes = (package.get("contributes") or {}).get("themes") or []
        if not themes:
            raise RuntimeError("The chosen Open VSX extension has no color themes.")
        # Import its first dark variant where available. The picker can switch
        # between other native themes independently after installation.
        picked = next((entry for entry in themes if entry.get("uiTheme") == "vs-dark"),
                      themes[0])
        raw_path = str(picked.get("path") or "").lstrip("./")
        theme_path = PurePosixPath("extension") / raw_path
        if not raw_path or ".." in theme_path.parts or theme_path.suffix.lower() != ".json":
            raise RuntimeError("Open VSX provided an unsafe theme path.")
        with tempfile.TemporaryDirectory(prefix="croft-openvsx-") as directory:
            root = Path(directory)
            total = 0
            imported = False
            for member in members:
                relative = PurePosixPath(member.filename)
                if member.is_dir() or not relative.parts or relative.parts[0] != "extension":
                    continue
                if ".." in relative.parts or member.file_size > 2 * 1024 * 1024:
                    continue
                if relative.suffix.lower() not in (".json", ".tmtheme"):
                    continue
                # ZIP symlinks are not regular documents.
                if (member.external_attr >> 16) & 0o170000 == 0o120000:
                    continue
                total += member.file_size
                if total > 8 * 1024 * 1024:
                    raise RuntimeError("Open VSX theme documents exceed the size limit.")
                target = root.joinpath(*relative.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(bundle.read(member))
                if relative == theme_path:
                    imported = True
            if not imported:
                raise RuntimeError("Selected Open VSX theme JSON was missing.")
            return _run_croft_import(executable, str(root.joinpath(*theme_path.parts)), env)

def _import_openvsx_theme(listing: ThemeListing, executable: str, env: dict) -> str:
    archive = _download_openvsx_package(listing.identifier)
    return _import_vsix_bytes(archive, executable, env)


def import_local_theme(filename: str, executable: str, environ=None) -> str:
    """Import a user-selected JSON or VSIX file without running its code."""
    source = Path(filename).expanduser().resolve(strict=True)
    if not source.is_file():
        raise ValueError("Selected theme path is not a regular file.")
    env = croft_environment(environ)
    limit = MAX_VSIX_BYTES if source.suffix.lower() == ".vsix" else 2 * 1024 * 1024
    if source.stat().st_size > limit:
        raise ValueError("Local theme file exceeds the size limit.")
    if source.suffix.lower() == ".json":
        return _run_croft_import(executable, str(source), env)
    if source.suffix.lower() == ".vsix":
        return _import_vsix_bytes(source.read_bytes(), executable, env)
    raise ValueError("Choose a .json VS Code theme or a .vsix theme extension.")


def import_theme(listing: ThemeListing, executable: str, environ=None) -> str:
    """Import using Croft itself and activate the verified native manifest."""
    if listing.source not in ("microsoft", "openvsx"):
        raise ValueError("Select an available marketplace theme.")
    if not THEME_ID_RE.fullmatch(listing.identifier) or "." not in listing.identifier:
        raise ValueError("Invalid Marketplace extension identifier.")
    env = croft_environment(environ)
    if listing.source == "openvsx":
        return _import_openvsx_theme(listing, executable, env)
    return _run_croft_import(executable, listing.identifier, env)


def theme_palette(theme_id: str, environ=None) -> dict[str, str]:
    path = (_config_root(environ) / "extensions"
            / ("theme-" + theme_id) / "extension.toml")
    try:
        manifest = _parse_manifest(path)
        for palette in manifest.get("themes", []):
            if palette.get("id") == theme_id:
                return {key: value for key, value in palette.items()
                        if isinstance(value, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", value)}
    except (OSError, ValueError, TypeError):
        pass
    return {}


class ThemeMarketplaceScreen(ModalScreen[None]):
    """Theme marketplace reachable from Apps and from Croft's terminal."""
    CSS = """
    ThemeMarketplaceScreen { align: center middle; background: #070b13 75%; }
    #theme-dialog { width: 90%; height: 88%; max-width: 115;
                    border: round #405469; background: #0d1117; padding: 1 2; }
    #theme-title { height: 2; text-style: bold; color: #e6edf3; }
    #theme-search-row { height: 3; margin-bottom: 1; }
    #theme-query { width: 2fr; }
    #theme-source { width: 1fr; }
    #theme-results { height: 1fr; border: solid #30363d; }
    #theme-details { height: 4; margin-top: 1; color: #b7c8d8; }
    #theme-preview { height: 3; margin-bottom: 1; }
    #theme-status { height: 2; color: #9ac1de; }
    #theme-actions { height: 3; }
    #theme-actions Button { width: auto; min-width: 14; margin-right: 1; }
    """
    BINDINGS = [("escape", "dismiss", "Close")]

    def __init__(self):
        super().__init__()
        self._listings: dict[str, ThemeListing] = {}
        self._selected_key = ""
        self._search_nonce = 0

    def compose(self) -> ComposeResult:
        with Vertical(id="theme-dialog"):
            yield Static("COLOR THEMES  |  Croft + VS Code Marketplace", id="theme-title")
            with Horizontal(id="theme-search-row"):
                yield Input(placeholder="Search themes, e.g. GitHub Dark", id="theme-query")
                yield Select(
                    [("Microsoft Marketplace", "microsoft"),
                     ("Open VSX", "openvsx")],
                    value="microsoft", allow_blank=False, id="theme-source",
                )
                yield Button("Search", id="theme-search", variant="primary")
            yield DataTable(id="theme-results", cursor_type="row")
            yield Static("Choose an installed theme, or search for a new one.",
                         id="theme-details", markup=False)
            yield Static("", id="theme-preview")
            yield Static("", id="theme-status", markup=False)
            with Horizontal(id="theme-actions"):
                yield Button("Install + apply", id="theme-install", variant="primary")
                yield Button("Apply installed", id="theme-apply")
                yield Button("Import file", id="theme-file")
                yield Button("Refresh", id="theme-refresh")
                yield Button("Close", id="theme-close")

    def on_mount(self) -> None:
        table = self.query_one("#theme-results", DataTable)
        table.add_columns("Theme", "Publisher", "Source", "State")
        self._show_installed()
        self.query_one("#theme-query", Input).focus()

    def _status(self, message: str) -> None:
        self.query_one("#theme-status", Static).update(message)

    def _show_installed(self, remote=()) -> None:
        self._listings.clear()
        table = self.query_one("#theme-results", DataTable)
        table.clear()
        active = active_theme()
        for item in [*installed_themes(), *remote]:
            key = item.source + ":" + item.identifier
            if key in self._listings:
                continue
            self._listings[key] = item
            state = "Active" if item.theme_id and item.theme_id == active \
                else "Installed" if item.theme_id else "Available"
            table.add_row(item.name[:46], item.publisher[:22],
                          item.source, state, key=key)
        if not self._listings:
            self._status("Search Microsoft Marketplace for themes.")
        else:
            self._status(f"{len(self._listings)} themes shown. "
                         "Select a row to inspect or install.")

    def _current(self) -> ThemeListing | None:
        return self._listings.get(self._selected_key)

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted):
        if event.data_table.id != "theme-results":
            return
        self._selected_key = str(event.row_key.value)
        self._show_details()

    def on_data_table_row_selected(self, event: DataTable.RowSelected):
        if event.data_table.id != "theme-results":
            return
        self._selected_key = str(event.row_key.value)
        self._show_details()

    def _show_details(self) -> None:
        item = self._current()
        if item is None:
            return
        self.query_one("#theme-details", Static).update(
            f"{item.name}  ·  {item.publisher}\n"
            f"{item.description[:230]}\n"
            f"Extension: {item.identifier}"
        )
        palette = theme_palette(item.theme_id) if item.theme_id else {}
        swatches = Text("Installed color palette: ")
        if palette:
            for field in ("background", "accent", "selection", "search", "button"):
                color = palette.get(field)
                if color:
                    swatches.append(f" {field} ", style=f"black on {color}")
                    swatches.append(" ")
        else:
            swatches.append("Preview after import (Croft converts VS Code colors).")
        self.query_one("#theme-preview", Static).update(swatches)
        self.query_one("#theme-install", Button).disabled = item.source not in ("microsoft", "openvsx")
        self.query_one("#theme-apply", Button).disabled = not bool(item.theme_id)

    async def _search(self) -> None:
        query = self.query_one("#theme-query", Input).value.strip()
        source = self.query_one("#theme-source", Select).value
        if not query:
            self._show_installed()
            return
        self._search_nonce += 1
        nonce = self._search_nonce
        self._status(f"Searching {source}...")
        try:
            found = await asyncio.to_thread(search_themes, query, str(source))
        except Exception as exc:
            if nonce == self._search_nonce:
                self._status("Marketplace unavailable: " + type(exc).__name__ +
                             ". Installed themes remain available.")
            return
        if nonce == self._search_nonce and self.is_mounted:
            self._show_installed(found)
            if not found:
                self._status("No matching theme extensions found.")

    async def _install(self) -> None:
        item = self._current()
        if item is None or item.source not in ("microsoft", "openvsx"):
            self._status("Select a Marketplace theme to install.")
            return
        executable = croft_executable()
        if not executable:
            self._status("Open Code Space once to install Croft, then retry.")
            return
        self._status(f"Importing {item.name} through Croft...")
        self.query_one("#theme-install", Button).disabled = True
        try:
            theme_id = await asyncio.to_thread(import_theme, item, executable)
        except Exception as exc:
            self._status("Theme installation failed: " + str(exc))
            self.query_one("#theme-install", Button).disabled = False
            return
        self._show_installed()
        self._status(f"Theme {theme_id} activated. Restart Croft to apply.")


    async def _import_file(self) -> None:
        filename = self.query_one("#theme-query", Input).value.strip()
        if not filename:
            self._status("Enter a local .json or .vsix filename in the search field.")
            return
        executable = croft_executable()
        if not executable:
            self._status("Open Code Space once to install Croft, then retry.")
            return
        self._status("Importing local theme file through Croft...")
        try:
            theme_id = await asyncio.to_thread(import_local_theme, filename, executable)
        except (OSError, RuntimeError, ValueError, zipfile.BadZipFile) as exc:
            self._status("Local theme import failed: " + type(exc).__name__)
            return
        self._show_installed()
        self._status(f"Imported {theme_id}. Restart Croft to apply.")

    async def _activate(self) -> None:
        item = self._current()
        if not item or not item.theme_id:
            return
        try:
            await asyncio.to_thread(activate_theme, item.theme_id)
        except Exception as exc:
            self._status("Could not activate theme: " + str(exc))
            return
        self._show_installed()
        self._status(f"Theme {item.name} activated. Restart Croft to apply.")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "theme-query":
            event.stop()
            self.run_worker(self._search(), group="croft-theme-search",
                            exclusive=True, exit_on_error=False)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        name = event.button.id
        if name == "theme-search":
            self.run_worker(self._search(), group="croft-theme-search",
                            exclusive=True, exit_on_error=False)
        elif name == "theme-install":
            self.run_worker(self._install(), group="croft-theme-install",
                            exclusive=True, exit_on_error=False)
        elif name == "theme-file":
            self.run_worker(self._import_file(), group="croft-theme-file",
                            exclusive=True, exit_on_error=False)
        elif name == "theme-apply":
            self.run_worker(self._activate(), group="croft-theme-activate",
                            exclusive=True, exit_on_error=False)
        elif name == "theme-refresh":
            self._show_installed()
        elif name == "theme-close":
            self.dismiss()


class ThemeMarketplaceApp(App):
    TITLE = "Croft Theme Marketplace"

    def on_mount(self):
        self.push_screen(ThemeMarketplaceScreen(), callback=lambda _: self.exit())


def main() -> None:
    """Run inside Croft's integrated terminal: tui-platform-themes."""
    ThemeMarketplaceApp().run()


if __name__ == "__main__":
    main()
