"""Searchable host application catalogue displayed beside the embedded IDE."""
from __future__ import annotations

import os

from textual.app import ComposeResult
from textual.containers import Vertical, Horizontal
from textual.widgets import Button, DataTable, Input, Static

from .host_apps import list_applications, launch_host_application


class HostAppsCatalog(Vertical):
    DEFAULT_CSS = """
    HostAppsCatalog { height: 1fr; min-height: 0; width: 100%; }
    HostAppsCatalog #apps-search { height: 3; }
    HostAppsCatalog #apps-table { height: 1fr; min-height: 4; width: 100%; }
    HostAppsCatalog #apps-actions { height: 3; }
    HostAppsCatalog #apps-actions Button { width: 1fr; min-width: 10; }
    HostAppsCatalog #apps-catalog-status { height: auto; min-height: 1; color: #a4bdc7; }
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.items = []
        self.selected_id = None

    def compose(self) -> ComposeResult:
        yield Input(placeholder="Search Calculator, QGIS, Snap, Firefox...", id="apps-search")
        yield DataTable(id="apps-table", cursor_type="row")
        with Horizontal(id="apps-actions"):
            yield Button("Launch", id="apps-launch", variant="primary")
            yield Button("Refresh", id="apps-refresh")
        yield Static("Discovering installed applications...", id="apps-catalog-status", markup=False)

    def on_mount(self):
        self.query_one("#apps-table", DataTable).add_columns("Application", "Source")
        self.refresh_catalog()

    def refresh_catalog(self):
        self.items = list_applications()
        self.render_catalog()

    def render_catalog(self):
        query = self.query_one("#apps-search", Input).value.strip().casefold()
        table = self.query_one("#apps-table", DataTable)
        table.clear()
        matches = [item for item in self.items
                   if query in (item["name"] + " " + item["category"] + " " +
                                item["source"] + " " + item.get("description", "")).casefold()]
        self.selected_id = None
        for item in matches[:1500]:
            table.add_row(item["name"], item["source"], key=item["id"])
        docker = bool(os.environ.get("TUI_PLATFORM_HOST_APPS_SNAPSHOT"))
        self.query_one("#apps-launch", Button).disabled = docker or not bool(matches)
        label = f"{len(matches)} applications"
        label += " · Host list (launch on Ubuntu from native Kitty)" if docker else " · Double-click or select Launch"
        if not matches:
            label = "No matching desktop applications. Refresh after installing apps."
        self.query_one("#apps-catalog-status", Static).update(label)

    def on_input_changed(self, event: Input.Changed):
        if event.input.id == "apps-search":
            event.stop()
            self.render_catalog()

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted):
        if event.data_table.id == "apps-table":
            event.stop()
            self.selected_id = str(event.row_key.value) if event.row_key.value else None

    def on_data_table_row_selected(self, event: DataTable.RowSelected):
        if event.data_table.id == "apps-table":
            event.stop()
            self.selected_id = str(event.row_key.value) if event.row_key.value else None
            self.launch_selected()

    def on_button_pressed(self, event: Button.Pressed):
        if event.button.id == "apps-refresh":
            event.stop()
            self.refresh_catalog()
        elif event.button.id == "apps-launch":
            event.stop()
            self.launch_selected()

    def launch_selected(self):
        if os.environ.get("TUI_PLATFORM_HOST_APPS_SNAPSHOT"):
            self.app.notify("This is a read-only host application list. Launch host apps from native Kitty.", severity="information")
            return
        app = next((item for item in self.items if item["id"] == self.selected_id), None)
        if app is None:
            self.app.notify("Select an installed application first.", severity="warning")
            return
        try:
            launch_host_application(app)
            self.app.notify(f"Launching {app['name']} on Ubuntu")
        except (OSError, RuntimeError) as exc:
            self.app.notify(str(exc), severity="error")
