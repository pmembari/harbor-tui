"""Responsive, searchable application icon launcher for Kitty and Docker.

One page of icon tiles is mounted at a time to bound terminal graphics memory.
The Docker catalogue is read-only and never executes host applications.
"""
from __future__ import annotations

import asyncio
import math
import os

from textual import events
from textual.app import ComposeResult
from textual.containers import Grid, Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Input, Static, ProgressBar

from ..app_icons import launcher_image_for_app
from ..geo_apps_plate import GeoAppsHero, GeoAppsScroll
from ..host_apps import list_applications, launch_host_application
from .vscode_session import is_microsoft_vscode

PAGE_SIZE = 24
BUILTIN_EDITORS = frozenset({"__code_space__", "__vscode_tui__"})


class AppIconTile(Vertical, can_focus=True):
    DEFAULT_CSS = """
    AppIconTile { height: 8; min-width: 12; padding: 0 1;
                  background: transparent; border: none;
                  align: center top; }
    AppIconTile:hover, AppIconTile:focus {
        background: transparent;
        border: none;
        color: #a6f4f3;
    }
    AppIconTile:hover .app-name, AppIconTile:focus .app-name {
        color: #a6f4f3; text-style: bold;
    }
    /* An 8x4 cell image is approximately square in Kitty pixel geometry.
       Keep the actual art smaller than the tappable tile. */
    AppIconTile .app-image {
        height: 4; width: 8; min-width: 8; max-width: 8;
        content-align: center middle;
    }
    AppIconTile .app-name { height: 2; width: 100%; text-align: center;
                            content-align: center top; color: #dbefea; }
    """

    def __init__(self, owner, item, **kwargs):
        super().__init__(**kwargs)
        self.owner = owner
        self.item = item

    def compose(self):
        from ..aws.app import TGPImage, SixelImage, native_backend
        backend = native_backend()
        kind = TGPImage if backend == "kitty" else SixelImage if backend == "sixel" else None
        if kind is not None:
            yield kind(self.owner.icon_for(self.item), classes="app-image app-click-target")
        else:
            yield Static("▣", classes="app-image app-click-target")
        name = self.item["name"]
        # Keep every tile label within a fixed two-line area.
        max_chars = 17
        if len(name) > max_chars * 2:
            name = name[:max_chars * 2 - 1].rstrip() + "…"
        if len(name) > max_chars:
            split = name.rfind(" ", 0, max_chars + 1)
            if split < max_chars // 2:
                split = max_chars
            name = name[:split].rstrip() + "\n" + name[split:].lstrip()
        yield Static(name, classes="app-name app-click-target", markup=False)

    def _activate(self):
        # The complete tile is one action: icon, label, and empty tile space.
        # Select first and launch exactly once for native and built-in apps.
        self.owner.select(self.item)
        if self.item["id"] not in BUILTIN_EDITORS and not is_microsoft_vscode(self.item):
            self.owner.launch_selected()

    def on_click(self, event: events.Click):
        event.stop()
        self._activate()

    def on_key(self, event: events.Key):
        if event.key in ("enter", "space"):
            event.stop()
            self._activate()


class HostAppsCatalog(Vertical):
    DEFAULT_CSS = """
    HostAppsCatalog { height: 1fr; min-height: 0; width: 100%;
                      background: #051514; }
    HostAppsCatalog #apps-search { height: 3; margin-bottom: 1;
                                   background: #112725; border: round #286d61;
                                   color: #e4f6fa; }
    HostAppsCatalog #apps-scroll { height: 1fr; min-height: 8;
                                   overflow-y: auto; overflow-x: hidden;
                                   background: #051514;
                                   layers: wallpaper icons; }
    HostAppsCatalog #apps-grid { height: auto; min-height: 8;
                                 grid-size: 8; grid-gutter: 1 1;
                                 background: transparent; layer: icons; }
    HostAppsCatalog #apps-actions { height: 3; }
    HostAppsCatalog #apps-actions Button { width: auto; min-width: 10; margin-right: 1; }
    HostAppsCatalog #apps-catalog-status { height: auto; min-height: 1;
                                           color: #a4bdc7; }
    HostAppsCatalog #apps-croft-install-status { height: auto; color: #a5e8d5; }
    HostAppsCatalog #apps-croft-progress { height: 1; margin: 0 1; }
    HostAppsCatalog #apps-croft-retry { width: auto; margin: 0 1; }
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.items = []
        self.selected_id = None
        self.page = 0
        self._query = ""
        self._columns = 6
        # Reuse prepared PIL tiles across searches, pages and tab changes.
        # Avoid launching a new headless browser just to re-render a PNG.
        self._icon_cache = {}

    def icon_for(self, item):
        icon_id = item["id"]
        encoded = item.get("icon_png", "")
        # Refresh the cached tile when the installed app icon changes.
        token = encoded if isinstance(encoded, str) else ""
        cached = self._icon_cache.get(icon_id)
        if cached is not None and cached[0] == token:
            return cached[1]
        icon = launcher_image_for_app(item)
        self._icon_cache[icon_id] = (token, icon)
        return icon

    def compose(self) -> ComposeResult:
        yield Input(placeholder="Search apps · Calculator, QGIS, Firefox, Snap...", id="apps-search")
        with GeoAppsScroll(id="apps-scroll"):
            yield GeoAppsHero(id="apps-hero")
            yield Grid(id="apps-grid")
        with Horizontal(id="apps-actions"):
            yield Button("Open selected", id="apps-launch", variant="primary")
            yield Button("Previous", id="apps-page-prev")
            yield Button("Next", id="apps-page-next")
            yield Button("Refresh", id="apps-refresh")
            yield Button("Croft Themes", id="apps-themes")
        yield Static("Discovering installed applications...", id="apps-catalog-status", markup=False)
        yield Static("", id="apps-croft-install-status", markup=False)
        yield ProgressBar(total=100, show_eta=False, show_percentage=True, id="apps-croft-progress")
        yield Button("Retry editor installation", id="apps-croft-retry", variant="primary")

    def on_mount(self):
        self.query_one("#apps-croft-install-status").display = False
        self.query_one("#apps-croft-progress").display = False
        self.query_one("#apps-croft-retry").display = False
        # Never scan ~100 desktop files and rasterize SVG icons on Textual's UI
        # thread: otherwise the first Apps visit blocks all other tab clicks.
        self.refresh_catalog()

    def set_croft_status(self, message: str, percent: int | None = None,
                         *, state: str = "installing"):
        """Inline installation status, with a retry action after a failure."""
        if not self.is_mounted:
            return
        status = self.query_one("#apps-croft-install-status", Static)
        bar = self.query_one("#apps-croft-progress", ProgressBar)
        retry = self.query_one("#apps-croft-retry", Button)
        status.display = state != "idle"
        status.update(message)
        bar.display = state == "installing"
        retry.display = state == "error"
        if state == "error":
            self._retry_editor = self.selected_id if self.selected_id in BUILTIN_EDITORS else "__vscode_tui__"
            retry.label = ("Retry VS Code TUI installation" if self._retry_editor == "__vscode_tui__"
                           else "Retry Croft installation")
        if percent is not None and state == "installing":
            bar.update(progress=min(100, max(0, percent)))

    def refresh_catalog(self):
        self.items = [self.code_space(), self.vscode_tui()]
        self.page = 0
        self._schedule_render()
        self.run_worker(self._load_catalog(), group="apps-discovery", exclusive=True)

    async def _load_catalog(self):
        try:
            applications = await asyncio.to_thread(list_applications)
        except Exception as exc:
            self.query_one("#apps-catalog-status", Static).update(
                "Application scan unavailable: " + type(exc).__name__)
            return
        if not self.is_mounted:
            return
        self.items = [self.code_space(), self.vscode_tui(), *[app for app in applications
                      if app.get("name", "").casefold() not in {"code space", "croft", "vs code tui"}]]
        self.page = 0
        self._schedule_render()

    @staticmethod
    def code_space():
        """Croft is its own native editor, never an alias for VS Code TUI."""
        return {"id": "__code_space__", "name": "Croft",
                "description": "Croft Code Space terminal editor (Ctrl+Q to return)", "category": "Development",
                "source": "Built in"}

    @staticmethod
    def vscode_tui():
        """Dedicated on-demand release from pmembari/vscode (not code-server)."""
        return {"id": "__vscode_tui__", "name": "VS Code TUI",
                "description": "VS Code fork: prebuilt terminal editor, same Kitty window",
                "category": "Development", "source": "Built in"}

    def _matches(self):
        query = self._query
        return [app for app in self.items
                if query in (app["name"] + " " + app.get("category", "") + " " +
                             app.get("source", "") + " " +
                             app.get("description", "")).casefold()]

    def _schedule_render(self):
        if self.is_mounted:
            self.run_worker(self._render_catalog_page(), group="apps-icon-grid", exclusive=True)

    async def _render_catalog_page(self):
        matches = self._matches()
        pages = max(1, math.ceil(len(matches) / PAGE_SIZE))
        self.page = min(self.page, pages - 1)
        subset = matches[self.page * PAGE_SIZE:(self.page + 1) * PAGE_SIZE]
        grid = self.query_one("#apps-grid", Grid)
        columns = max(2, min(10, max(1, self.size.width) // 14))
        if self._columns != columns:
            self._columns = columns
        grid.styles.grid_size_columns = columns
        await grid.remove_children()
        # Keep the original application icons and emerald-glass style.
        # Avoid a costly Chromium re-render and a second repaint of every tile.
        # Small batches keep navigation responsive while the first page loads.
        for start in range(0, len(subset), 8):
            if not self.is_mounted:
                return
            await grid.mount_all([AppIconTile(self, item) for item in subset[start:start + 8]])
            await asyncio.sleep(0)
        # The Apps workspace can disappear while an icon page is mounting
        # (e.g. launching Code Space). A cancelled worker must never query
        # controls whose parent has already been torn down.
        if not self.is_mounted:
            return
        from textual.css.query import NoMatches
        try:
            launch = self.query_one("#apps-launch", Button)
            previous = self.query_one("#apps-page-prev", Button)
            following = self.query_one("#apps-page-next", Button)
            catalog_status = self.query_one("#apps-catalog-status", Static)
        except NoMatches:
            return
        in_docker = bool(os.environ.get("TUI_PLATFORM_HOST_APPS_SNAPSHOT"))
        can_open = self.selected_id in BUILTIN_EDITORS or not in_docker
        launch.disabled = not can_open or not subset
        previous.disabled = self.page == 0
        following.disabled = self.page >= pages - 1
        status = f"{len(matches)} apps · Page {self.page + 1}/{pages}"
        if in_docker:
            status += " · Host apps are view-only inside Docker"
        catalog_status.update(status)

    def on_resize(self, event: events.Resize):
        columns = max(2, min(10, max(1, self.size.width) // 14))
        if columns != self._columns:
            self._schedule_render()

    def on_input_changed(self, event: Input.Changed):
        if event.input.id == "apps-search":
            event.stop()
            self._query = event.value.strip().casefold()
            self.selected_id = None
            self.page = 0
            self._schedule_render()

    def select(self, item):
        self.selected_id = item["id"]
        if is_microsoft_vscode(item):
            # The clicked tile is already sufficient to choose the embedded
            # route, even if a background catalogue refresh changes its ID.
            self.app.open_microsoft_vscode()
            return
        if item["id"] in BUILTIN_EDITORS:
            self.launch_selected()
            return
        in_docker = bool(os.environ.get("TUI_PLATFORM_HOST_APPS_SNAPSHOT"))
        self.query_one("#apps-launch", Button).disabled = in_docker
        self.query_one("#apps-catalog-status", Static).update(
            item["name"] + (" · Available on Ubuntu host" if in_docker
                            else " · Select Open or press Enter to launch"))

    def on_button_pressed(self, event: Button.Pressed):
        if event.button.id == "apps-croft-retry":
            event.stop()
            self.selected_id = getattr(self, "_retry_editor", "__vscode_tui__")
            self.launch_selected()
        elif event.button.id == "apps-themes":
            event.stop()
            from ..croft_theme_marketplace import ThemeMarketplaceScreen
            self.app.push_screen(ThemeMarketplaceScreen())
        elif event.button.id == "apps-refresh":
            event.stop()
            self.refresh_catalog()
        elif event.button.id == "apps-launch":
            event.stop()
            self.launch_selected()
        elif event.button.id in ("apps-page-next", "apps-page-prev"):
            event.stop()
            self.page += 1 if event.button.id == "apps-page-next" else -1
            self._schedule_render()

    def launch_selected(self):
        if self.selected_id in BUILTIN_EDITORS:
            if getattr(self.app, "_croft_busy", False):
                return
            # Each built-in editor has an explicit independent runtime:
            # Croft never downloads VS Code and VS Code TUI never launches Croft.
            self.app._croft_busy = True
            if self.selected_id == "__vscode_tui__":
                editor = self.app._load_vscode_code()
            else:
                editor = self.app._load_code("rust")
            self.app.run_worker(editor, group="code-load", exclusive=False)
            return
        app = next((item for item in self.items if item["id"] == self.selected_id), None)
        if app is None:
            self.app.notify("Select an app icon first.", severity="warning")
            return
        if is_microsoft_vscode(app):
            self.app.open_microsoft_vscode()
            return
        if os.environ.get("TUI_PLATFORM_HOST_APPS_SNAPSHOT"):
            self.app.notify("Host apps are view-only inside Docker. Open native Kitty to launch them.",
                            severity="warning", timeout=8)
            return
        self.run_worker(self._launch_host_app(app), group="apps-launch", exit_on_error=False)

    async def _launch_host_app(self, app):
        # A stale task or alternate caller must never detach Microsoft VS Code.
        if is_microsoft_vscode(app):
            self.app.open_microsoft_vscode()
            return
        # Desktop entry validation and gio startup can touch the filesystem;
        # never block the Textual event loop or freeze STAC/S3 navigation.
        self.query_one("#apps-catalog-status", Static).update(f"Opening {app['name']}…")
        try:
            await asyncio.to_thread(launch_host_application, app)
        except (OSError, RuntimeError, TimeoutError) as exc:
            self.query_one("#apps-catalog-status", Static).update(
                f"Cannot open {app['name']}: {exc}")
            self.app.notify(f"Cannot open {app['name']}: {exc}",
                            severity="error", timeout=12)
        else:
            self.app.notify(f"Opened {app['name']} on Ubuntu", timeout=5)
