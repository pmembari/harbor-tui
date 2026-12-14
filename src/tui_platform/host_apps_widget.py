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
from textual.widgets import Button, Input, Static

from .app_icons import launcher_image_for_app
from .chromium_app_icons import render_icons_with_chromium
from .geo_apps_plate import GeoAppsHero, GeoAppsScroll
from .host_apps import list_applications, launch_host_application

PAGE_SIZE = 24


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
        from .aws.app import TGPImage, SixelImage, native_backend
        backend = native_backend()
        kind = TGPImage if backend == "kitty" else SixelImage if backend == "sixel" else None
        if kind is not None:
            yield kind(self.owner._chromium_icons.get(self.item["id"]) or launcher_image_for_app(self.item), classes="app-image app-click-target")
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
        if self.item["id"] != "__code_space__":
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
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.items = []
        self.selected_id = None
        self.page = 0
        self._query = ""
        self._columns = 6
        self._chromium_icons = {}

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
        yield Static("Discovering installed applications...", id="apps-catalog-status", markup=False)

    def on_mount(self):
        # Never scan ~100 desktop files and rasterize SVG icons on Textual's UI
        # thread: otherwise the first Apps visit blocks all other tab clicks.
        self.refresh_catalog()

    def refresh_catalog(self):
        self.items = [self.code_space()]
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
        self.items = [self.code_space(), *[app for app in applications
                      if app.get("name", "").casefold() != "code space"]]
        self.page = 0
        self._schedule_render()

    @staticmethod
    def code_space():
        return {"id": "__code_space__", "name": "Code Space",
                "description": "Embedded VS Code editor", "category": "Development",
                "source": "Built in"}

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
        # Bound Kitty graphics allocations so the STAC/S3 tabs stay responsive.
        # Let the event loop process navigation between small batches.
        for start in range(0, len(subset), 3):
            if not self.is_mounted:
                return
            await grid.mount_all([AppIconTile(self, item) for item in subset[start:start + 3]])
            await asyncio.sleep(0)
        # Chromium enhances visible artwork after the native, clickable icons
        # are mounted. This is asynchronous and never blocks STAC/S3 switches.
        if subset and self.is_mounted:
            self.run_worker(
                self._enhance_icon_page(subset), group="apps-chromium-icons",
                exclusive=True)
        in_docker = bool(os.environ.get("TUI_PLATFORM_HOST_APPS_SNAPSHOT"))
        can_open = self.selected_id == "__code_space__" or not in_docker
        self.query_one("#apps-launch", Button).disabled = not can_open or not subset
        self.query_one("#apps-page-prev", Button).disabled = self.page == 0
        self.query_one("#apps-page-next", Button).disabled = self.page >= pages - 1
        status = f"{len(matches)} apps · Page {self.page + 1}/{pages}"
        if in_docker:
            status += " · Host apps are view-only inside Docker"
        self.query_one("#apps-catalog-status", Static).update(status)

    async def _enhance_icon_page(self, subset):
        remaining = [item for item in subset if item["id"] not in self._chromium_icons]
        if not remaining:
            return
        try:
            rendered = await render_icons_with_chromium(remaining)
        except Exception:
            # Missing Playwright browser is not fatal: original PNGs remain.
            return
        if not self.is_mounted:
            return
        self._chromium_icons.update(rendered)
        grid = self.query_one("#apps-grid", Grid)
        for tile in grid.query(AppIconTile):
            enhanced = self._chromium_icons.get(tile.item["id"])
            if enhanced is not None:
                image_widgets = tile.query(".app-image")
                if image_widgets:
                    image_widgets.first().image = enhanced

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
        if item["id"] == "__code_space__":
            self.launch_selected()
            return
        in_docker = bool(os.environ.get("TUI_PLATFORM_HOST_APPS_SNAPSHOT"))
        self.query_one("#apps-launch", Button).disabled = in_docker
        self.query_one("#apps-catalog-status", Static).update(
            item["name"] + (" · Available on Ubuntu host" if in_docker
                            else " · Select Open or press Enter to launch"))

    def on_button_pressed(self, event: Button.Pressed):
        if event.button.id == "apps-refresh":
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
        if self.selected_id == "__code_space__":
            self.app.run_worker(self.app._load_code(), group="code-load", exclusive=True)
            return
        if os.environ.get("TUI_PLATFORM_HOST_APPS_SNAPSHOT"):
            self.app.notify("Host apps are view-only inside Docker. Open native Kitty to launch them.",
                            severity="warning", timeout=8)
            return
        app = next((item for item in self.items if item["id"] == self.selected_id), None)
        if app is None:
            self.app.notify("Select an app icon first.", severity="warning")
            return
        self.run_worker(self._launch_host_app(app), group="apps-launch", exit_on_error=False)

    async def _launch_host_app(self, app):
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
