"""Mouse-friendly platform launcher and AWS workspace.

Harbor keeps its existing Textual app; the launcher returns to the workspace
selector when that application closes. S3 operations use explicit confirmation for writes.
"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import shutil
import subprocess
import shlex
import sys
from threading import Event
from .cancellation import invoke, OperationStopped
from .raster_process import load_isolated
from .dem_providers import CATALOG, public_dem
from .terrain_runtime import LatestRenderQueue
from .geokit_menu import action_groups as geokit_actions, panel_groups as geokit_panels, map_cells, viewport_pixels
from textual.widgets import Select, Checkbox

from rich.syntax import Syntax
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll, Container
from textual.screen import ModalScreen
from textual import events
from textual.widgets import Collapsible, Button, DataTable, Footer, Header, Input, Static, RichLog

from ..harbor.support import redact, clipboard_status, plain
from ..shared.clipboard import copy_text
from ..shared.runtime_logs import record, record_exception

from .service import Cloud, check_endpoint, printable, profiles
from . import history
from .preview import preview, raster_preview, RasterCache
from .preview import histogram_text
from .aoi import export_aoi, polygon_overlay, to_wkt, from_wkt
from .raster_render import PALETTE_NAMES, render as render_raster, pixel_image

from ..harbor.support import CopyableInput
from ..chromium_controls import ChromiumControlStrip

try:
    from textual_image.widget import TGPImage
    from textual_image.renderable.tgp import Image as KittyRenderable
except ImportError as exc:
    TGPImage = KittyRenderable = None
    record_exception("S3 graphics", "Kitty widget import", exc)
try:
    from textual_image.widget import SixelImage
    from textual_image.renderable.sixel import Image as SixelRenderable
except ImportError:
    SixelImage = SixelRenderable = None
try:
    from textual_image.renderable import Image as AutoRenderable
except ImportError:
    AutoRenderable = None

class PercentSlider(Static):
    """Terminal-native draggable percentage control; commit on release."""
    DEFAULT_CSS = "PercentSlider { height: 2; width: 1fr; color: #70d9ce; }"
    can_focus = True

    def __init__(self, value, minimum, label, **kwargs):
        super().__init__(**kwargs)
        self.minimum = minimum
        self.label = label
        self._value = value
        self.dragging = False

    @property
    def value(self):
        return str(self._value)

    @value.setter
    def value(self, value):
        if not self.dragging:
            updated = max(self.minimum, min(100, round(float(value))))
            if updated != self._value:
                self._value = updated
                self.refresh()

    def render(self):
        width = max(1, self.content_size.width)
        n = round((width-1)*(self._value-self.minimum)/(100-self.minimum))
        return f"{self.label} {self._value}%\n" + "━"*n + "●" + "─"*(width-1-n)

    def _pick(self, event):
        x = event.screen_x - self.content_region.x
        self._value = max(self.minimum, min(100, round(self.minimum + (100-self.minimum)*x/max(1,self.content_size.width-1))))
        self.refresh()

    def on_mouse_down(self, event):
        if event.button != 1:
            return
        event.stop()
        self.dragging = True
        self.capture_mouse()
        self._pick(event)

    def on_mouse_move(self, event):
        if self.dragging:
            event.stop()
            self._pick(event)

    def on_mouse_up(self, event):
        if self.dragging:
            event.stop()
            self._pick(event)
            self.dragging = False
            self.release_mouse()
            self._apply()

    def on_key(self, event):
        if event.key in ("left", "right", "home", "end"):
            event.stop()
            self.value = self.minimum if event.key == "home" else 100 if event.key == "end" else self._value + (1 if event.key == "right" else -1)
            self._apply()

    def _apply(self):
        action = "raster-zoom-percent" if self.id == "terrain-zoom-percent" else "raster-opacity-slider"
        self.app.run_worker(self.app.raster_action(action), group="raster-controls")


if TGPImage is not None or SixelImage is not None:
    class MapInteraction:
        _drag_start = None
        _dragged = False
        _vertex = None

        def on_mouse_move(self, event):
            # Live 3D drag changes the desired camera, not the current image.
            # Ordinary hover and 2D AOI behavior remain unchanged.
            if self._drag_start is not None and self._vertex is None and self.app.terrain_drag_ready():
                point = (event.screen_x,event.screen_y)
                previous = self._drag_last
                dx,dy = point[0]-previous[0],point[1]-previous[1]
                if dx or dy:
                    self._dragged = True
                    self._drag_last = point
                    self.app.queue_terrain_drag(self, dx, dy)
                event.stop()
                return
            self.app.move_aoi_pointer(self, event.x, event.y)

        def on_leave(self, event):
            self.app.clear_aoi_pointer()

        def on_mouse_down(self, event):
            if self.app.close_geokit_menu():
                event.stop()
                return
            if event.button not in (1, 2):
                return
            self._pan_button = event.button == 2
            self._drag_start = (event.screen_x, event.screen_y)
            self._drag_last = self._drag_start
            self._dragged = False
            self._vertex = None if self._pan_button else self.app.aoi_vertex_at(self, event.x, event.y)
            self.capture_mouse()

        def on_mouse_up(self, event):
            if self._vertex is not None:
                self.app.move_aoi_pointer(self, event.x, event.y, self._vertex)
            if self._drag_start is None:
                return
            x,y = self._drag_start
            self._drag_start = None
            self.release_mouse()
            dx,dy = event.screen_x-x,event.screen_y-y
            vertex, self._vertex = self._vertex, None
            if vertex is None and self.app.terrain_drag_ready():
                px,py = self._drag_last
                dx,dy = event.screen_x-px,event.screen_y-py
                self._dragged = self._dragged or abs(dx)+abs(dy)>1
                if dx or dy:
                    self.app.queue_terrain_drag(self, dx, dy)
                if self._dragged:
                    self.app.flush_terrain_navigation()
            else:
                self._dragged = abs(dx)+abs(dy)>1
                if self._dragged and vertex is None:
                    self.app.run_worker(self.app.map_drag(self, dx, dy), group="map-navigation", exclusive=True)
            event.stop()

        def on_click(self, event):
            if event.button == 3:
                event.stop()
                self.app.open_raster_actions()
                return
            if not self._dragged and event.button == 1:
                self.app.inspect_native_pixel(self, event.x, event.y)
            self._dragged = False
            event.stop()

        def on_double_click(self, event):
            ctx = self.app.raster_context
            if ctx and ctx.get("drawing"):
                self.app.finish_aoi()
                event.stop()

        def on_mouse_scroll_up(self, event):
            if not event.ctrl:
                return
            event.stop()
            self.app.queue_wheel_zoom(self, event.x, event.y, 1)

        def on_mouse_scroll_down(self, event):
            if not event.ctrl:
                return
            event.stop()
            self.app.queue_wheel_zoom(self, event.x, event.y, -1)

    if TGPImage is not None:
        class ClickableKitty(MapInteraction, TGPImage, Renderable=KittyRenderable):
            pass

    if SixelImage is not None:
        class ClickableSixel(MapInteraction, SixelImage, Renderable=SixelRenderable):
            pass


def native_backend():
    if os.environ.get("TUI_PLATFORM_CLASSIC"):
        return "classic"
    if TGPImage is not None and (os.environ.get("KITTY_WINDOW_ID") or os.environ.get("TERM") == "xterm-kitty" or AutoRenderable is KittyRenderable):
        return "kitty"
    if SixelImage is not None and AutoRenderable is SixelRenderable:
        return "sixel"
    return "classic"


class LayerDragHandle(Static):
    """Drag a layer header without intercepting its visibility checkbox."""
    DEFAULT_CSS = "LayerDragHandle { width: 3; height: 1; color: #5eead4; }"
    dragging = False

    def on_mouse_down(self, event):
        if event.button != 1:
            return
        self.dragging = True
        self.capture_mouse()
        self.update("↕")
        event.stop()

    def on_mouse_move(self, event):
        if not self.dragging:
            return
        tree = self.app.query_one("#layer-tree")
        for row in tree.children:
            row.set_class(row.region.y <= event.screen_y < row.region.bottom, "layer-drop-target")
        event.stop()

    def on_mouse_up(self, event):
        if not self.dragging:
            return
        self.dragging = False
        self.release_mouse()
        self.update("≡")
        tree = self.app.query_one("#layer-tree")
        for row in tree.children:
            row.remove_class("layer-drop-target")
        source = self.id.removesuffix("-drag")
        other = self.app.query_one("#base-layer-row" if source == "science" else "#science-layer-row")
        if other.region.y <= event.screen_y < other.region.bottom:
            self.app.schedule_control("layer-tree-reverse")
        event.stop()


from ..app import THEME, SafeDiagnostics

class AwsLogin(SafeDiagnostics, App):
    TITLE = "TUI Platform | AWS authentication"
    CSS = THEME + "\n#home-panel { height: 1fr; }"
    BINDINGS = [("escape", "quit", "Cancel"), Binding("ctrl+shift+c", "copy_view", "Copy view", priority=True)]

    def __init__(self, profile="", region="", endpoint=""):
        super().__init__()
        self.history = history.load()
        last = self.history[0] if self.history else {}
        self.profile = profile or last.get('profile', '')
        self.region = region or last.get('region', '')
        self.endpoint = endpoint or last.get('endpoint', '')
        self.initial_bucket = last.get('bucket', '') if self.endpoint == last.get('endpoint', '') else ''
        self.history_index = 0
        self.cloud = None

    def compose(self):
        yield Header()
        with VerticalScroll(id="home-panel"):
            yield Static("AWS authentication", id="heading")
            with Horizontal(classes="row"):
                yield ChromiumControlStrip(self, group="auto", id="chromium-auto-aws-0", classes="chromium-auto-row")
                yield Button("Previous connection", id="history-next")
                yield Button("Clear history", id="history-clear")
            yield Static("AWS CLI profile (~/.aws/config and ~/.aws/credentials; blank uses default chain)")
            yield CopyableInput(value=self.profile, id="profile")
            yield Static("Region")
            yield CopyableInput(value=self.region, id="region")
            yield Static("S3 endpoint (optional)")
            yield CopyableInput(value=self.endpoint, id="endpoint")
            yield Static("Remembered bucket (optional; used in explorer only)")
            yield CopyableInput(value=self.initial_bucket, id="bucket", placeholder="results-coplac")
            yield Static("Access key ID (optional)")
            yield CopyableInput(id="access-key", password=True)
            yield Static("Secret access key (optional)")
            yield CopyableInput(id="secret-key", password=True)
            yield Static("Session token (optional)")
            yield CopyableInput(id="session-token", password=True)
            yield Static("", id="profiles", markup=False)
            with Horizontal(classes="row"):
                yield ChromiumControlStrip(self, group="auto", id="chromium-auto-aws-1", classes="chromium-auto-row")
                yield Button("Connect", id="connect", variant="primary")
                yield Button("AWS configure", id="configure")
                yield Button("SSO login", id="sso")
                yield Button("Cancel", id="cancel")
            yield Static("Leave keys blank to reuse aws configure credentials. AWS configure opens the native CLI.", id="auth-status", markup=False)
            with Horizontal(classes="row"):
                yield ChromiumControlStrip(self, group="auto", id="chromium-auto-aws-2", classes="chromium-auto-row")
                yield Button("Copy view", id="diagnostic-copy")
                yield Button("Save report", id="diagnostic-save")
        yield Footer()

    async def on_mount(self):
        try:
            names = await asyncio.to_thread(profiles)
            self.query_one("#profiles", Static).update("Available profiles: " + ", ".join(names))
        except Exception:
            self.query_one("#profiles", Static).update("Could not read AWS profiles.")

    async def on_button_pressed(self, event):
        choice = event.button.id
        if choice == "history-next":
            if not self.history:
                self.notify("No saved connections")
                return
            self.history_index = (self.history_index + 1) % len(self.history)
            for key, value in self.history[self.history_index].items():
                self.query_one("#" + key, Input).value = value
            for key in ("access-key", "secret-key", "session-token"):
                self.query_one("#" + key, Input).value = ""
            return
        if choice == "history-clear":
            try:
                history.clear()
                self.history = []
                self.notify("Connection history cleared")
            except OSError:
                self.notify("Could not clear history", severity="warning")
            return
        if choice == "diagnostic-copy":
            self.action_copy_view()
            return
        if choice == "diagnostic-save":
            self.action_save_report()
            return
        if choice == "cancel":
            self.exit()
            return
        if choice == "configure":
            executable = shutil.which("aws")
            status = self.query_one("#auth-status", Static)
            if not executable:
                status.update("AWS CLI is not installed.")
                return
            profile = self.query_one("#profile", Input).value.strip()
            command = [executable, "configure"]
            if profile:
                command.extend(["--profile", profile])
            with self.suspend():
                result = subprocess.run(command, check=False)
            status.update("AWS configuration updated. Leave keys blank and Connect." if result.returncode == 0 else "AWS configure did not complete.")
            await self.on_mount()
            return
        if choice not in ("connect", "sso"):
            return
        profile = self.query_one("#profile", Input).value.strip()
        region = self.query_one("#region", Input).value.strip()
        endpoint = self.query_one("#endpoint", Input).value.strip()
        status = self.query_one("#auth-status", Static)
        access = self.query_one("#access-key", Input).value.strip()
        secret = self.query_one("#secret-key", Input).value
        token = self.query_one("#session-token", Input).value
        if bool(access) != bool(secret) or (token and not access):
            status.update("Enter both access key and secret key.")
            return
        if access and (choice == "sso" or profile):
            status.update("For direct keys, clear the profile and choose Connect.")
            return
        try:
            check_endpoint(endpoint)
            if choice == "sso":
                executable = shutil.which("aws")
                if not executable:
                    status.update("AWS CLI v2 is required for SSO login. Install it and retry.")
                    return
                command = [executable, "sso", "login", "--use-device-code"]
                if profile:
                    command.extend(["--profile", profile])
                # AWS owns the interactive sign-in; never capture its tokens or device code.
                with self.suspend():
                    result = subprocess.run(command, check=False)
                if result.returncode:
                    status.update("SSO login did not complete. Retry or choose another profile.")
                    return
            status.update("Preparing session...")
            if access:
                import boto3
                session = boto3.Session(aws_access_key_id=access, aws_secret_access_key=secret,
                                        aws_session_token=token or None, region_name=region or None)
                cloud = await asyncio.to_thread(Cloud, None, region, endpoint, session=session)
            else:
                cloud = await asyncio.to_thread(Cloud, profile, region, endpoint)
            credentials = await asyncio.to_thread(cloud.session.get_credentials)
            if credentials is None:
                status.update("No AWS credentials found. Run AWS configure or choose a configured profile.")
                return
            cloud.auth_method = credentials.method
            bucket = self.query_one("#bucket", Input).value.strip()
            cloud.initial_bucket = bucket
            if not endpoint:
                await asyncio.to_thread(cloud.identity)
            try:
                history.remember({"profile": profile, "region": region, "endpoint": endpoint, "bucket": bucket})
            except OSError:
                self.notify("Connected; could not save connection history", severity="warning")
            self.cloud = cloud
            for field in ("access-key", "secret-key", "session-token"):
                self.query_one("#" + field, Input).value = ""
            self.exit()
        except Exception as exc:
            status.update(str(exc) if type(exc).__name__ in ("CloudError", "ValueError") else "Authentication failed. Check profile and network.")


class TransferDialog(ModalScreen):
    CSS = "TransferDialog { align: center middle; } TransferDialog > Vertical { width: 80%; height: auto; background: #171d25; padding: 1 2; border: round #5eead4; }"

    def __init__(self, action, source, destination):
        super().__init__()
        self.operation, self.source, self.destination = action, source, destination

    def compose(self):
        with Vertical():
            yield Static(self.operation + " | " + self.source, markup=False)
            yield Static("Destination (upload: S3 key; download: existing directory or new filename; copy: s3://bucket/key)", markup=False)
            if self.operation == "Upload":
                yield CopyableInput(placeholder="Local source file", id="local-source")
            yield CopyableInput(value=self.destination, id="destination")
            yield Static("Existing destinations are not overwritten. Confirm to execute.", markup=False)
            with Horizontal(classes="row"):
                yield ChromiumControlStrip(self, group="auto", id="chromium-auto-aws-3", classes="chromium-auto-row")
                yield Button("Confirm", id="confirm-transfer", variant="primary")
                yield Button("Cancel", id="cancel-transfer")

    def on_button_pressed(self, event):
        if event.button.id == "cancel-transfer":
            self.dismiss(None)
        elif event.button.id == "confirm-transfer":
            destination = self.query_one("#destination", Input).value.strip()
            source = self.query_one("#local-source", Input).value if self.operation == "Upload" else ""
            if destination and (source or self.operation != "Upload"):
                self.dismiss((source, destination))


class PaneDivider(Static):
    """Mouse-captured splitter; resize in terminal cells."""

    def __init__(self, axis, **kwargs):
        super().__init__("│" if axis == "x" else "──── Drag to resize panel ────", **kwargs)
        self.axis = axis
        self.dragging = False

    def on_mouse_down(self, event: events.MouseDown):
        if event.button != 1:
            return
        self.dragging = True
        self.capture_mouse()
        event.stop()

    def on_mouse_move(self, event: events.MouseMove):
        if not self.dragging:
            return
        app = self.app
        if self.axis == "x":
            body = app.query_one("#explorer-body")
            table = app.query_one("#unified-sidebar")
            available = body.content_size.width
            if available >= 36:
                width = max(18, min(available - 18, event.screen_x - body.region.x - 1))
                table.styles.width = width
        else:
            body = app.query_one("#explorer-body")
            log = app.query_one("#bottom-panel")
            available = body.region.height + log.region.height
            if available >= 8:
                height = max(3, min(available - 5, log.region.bottom - event.screen_y - 1))
                log.styles.height = height
                log.remove_class("expanded")
                app.query_one("#panel-expand", Button).label = "Expand 50%"
                app._panel_height = height
        event.stop()

    def on_mouse_up(self, event: events.MouseUp):
        if self.dragging:
            self.dragging = False
            self.release_mouse()
            self.app.call_after_refresh(self.app.refit_visible_map)
            event.stop()


class ExplorerActions(ModalScreen):
    """Compact, searchable action sheet; returns an existing action identifier."""
    CSS = """
    ExplorerActions { align: center top; padding-top: 2; }
    ExplorerActions > Vertical { width: 76; max-width: 95%; height: auto; max-height: 85%; background: #171d25; border: round #475569; padding: 1 2; }
    ExplorerActions VerticalScroll { height: auto; max-height: 24; }
    ExplorerActions Button { width: 1fr; height: 1; min-height: 1; border: none; text-align: left; }
    ExplorerActions .action-heading { color: #5eead4; height: 1; text-style: bold; }
    """
    BINDINGS = [("escape", "cancel", "Close")]

    def __init__(self, title, groups):
        super().__init__()
        self.title_text, self.groups = title, groups

    def compose(self):
        with Vertical():
            yield Static(self.title_text, classes="action-heading")
            yield CopyableInput(placeholder="Search actions…", id="action-search")
            with VerticalScroll():
                for group, actions in self.groups:
                    yield Static(group, classes="action-heading")
                    for control, label, enabled in actions:
                        yield Button(label, id="pick-" + control, disabled=not enabled)
            yield Button("Close", id="close-actions")

    def on_mount(self):
        self.query_one("#action-search", Input).focus()

    def on_input_changed(self, event):
        term = event.value.casefold()
        for button in self.query("VerticalScroll Button"):
            button.display = term in str(button.label).casefold()

    def on_input_submitted(self, event):
        for button in self.query("VerticalScroll Button"):
            if button.display and not button.disabled:
                self.dismiss(button.id[5:])
                return

    def on_button_pressed(self, event):
        event.stop()
        control = event.button.id
        self.dismiss(control[5:] if control.startswith("pick-") else None)

    def action_cancel(self):
        self.dismiss(None)


class RasterCanvas(Static):
    """Clickable Rich half-block raster rendered inside the explorer."""
    def on_mouse_scroll_up(self, event):
        if not event.ctrl:
            return
        event.stop()
        self.app.queue_wheel_zoom(self, event.x, event.y, 1)

    def on_mouse_scroll_down(self, event):
        if not event.ctrl:
            return
        event.stop()
        self.app.queue_wheel_zoom(self, event.x, event.y, -1)

    def on_click(self, event):
        if event.button != 3 and self.app.close_geokit_menu():
            event.stop()
            return
        if event.button == 3:
            event.stop()
            self.app.open_raster_actions()
            return
        if event.button == 1 and hasattr(self.app, "inspect_raster_pixel"):
            self.app.inspect_raster_pixel(event.x, event.y)


class TerminalInput(CopyableInput):
    """Command history with a narrow visual caret in the terminal grid."""
    BINDINGS = [
        Binding("up", "previous_command", "Previous command", show=False),
        Binding("down", "next_command", "Next command", show=False),
    ]
    DEFAULT_CSS = """
    TerminalInput > .input--cursor {
        background: transparent;
        color: #5eead4;
        text-style: underline;
    }
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.commands = []
        self.history_index = 0
        self.draft = ""

    def remember(self, command):
        # Do not retain arbitrary external arguments or potential credentials.
        if command.split(maxsplit=1)[0] in ("pwd", "ls", "stat", "du", "preview", "tools", "help", "clear"):
            self.commands = (self.commands + [command])[-100:]
        self.history_index = len(self.commands)
        self.draft = ""

    def action_previous_command(self):
        if self.history_index == len(self.commands):
            self.draft = self.value
        if self.history_index > 0:
            self.history_index -= 1
            self.value = self.commands[self.history_index]
            self.cursor_position = len(self.value)

    def action_next_command(self):
        if self.history_index < len(self.commands):
            self.history_index += 1
            self.value = self.commands[self.history_index] if self.history_index < len(self.commands) else self.draft
            self.cursor_position = len(self.value)


class ObjectTable(DataTable):
    """Show listing metadata without opening the object or changing selection."""

    def on_click(self, event: events.Click):
        """Open an image on a second click on the same object."""
        index = event.style.meta.get("row")
        app = self.app
        if event.button != 1 or app.mode != "objects" or not isinstance(index, int) or not 0 <= index < len(app.visible_rows):
            self._last_image_click = None
            return
        row = app.visible_rows[index]
        key = row.get("key", "")
        if row.get("kind") != "object" or Path(key).suffix.lower() not in (".tif", ".tiff", ".geotiff", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"):
            self._last_image_click = None
            return
        target = (app.bucket, key)
        now = time.monotonic()
        previous = getattr(self, "_last_image_click", None)
        self._last_image_click = (target, now)
        if previous and previous[0] == target and now - previous[1] <= 0.5:
            self._last_image_click = None
            event.stop()
            app.selected = row
            if app.preview_target != target:
                app.schedule_control("preview-file")

    def on_mouse_move(self, event: events.MouseMove):
        row_index = event.style.meta.get("row")
        rows = self.app.visible_rows
        tip = None
        if self.app.mode == "objects" and isinstance(row_index, int) and 0 <= row_index < len(rows):
            row = rows[row_index]
            key = row.get("key", "")
            if row.get("kind") != "folder" and Path(key).suffix.lower() in (".tif", ".tiff", ".geotiff"):
                from rich.text import Text
                size = row.get("size")
                size_label = f"{size:,} bytes ({size / 1024**2:.2f} MiB)" if isinstance(size, (int, float)) else "Unknown"
                tip = Text("\n".join([
                    Path(key).name,
                    "S3 URI: s3://" + self.app.bucket + "/" + key,
                    "Size: " + size_label,
                    "Modified: " + str(row.get("modified") or "Unknown"),
                    "Storage class: " + str(row.get("storage_class") or "Unknown"),
                    "ETag: " + str(row.get("etag") or "Unknown"),
                    "Open preview for CRS, dimensions and band information.",
                ]))
        if self.tooltip != tip:
            self.tooltip = tip

    def on_leave(self, event: events.Leave):
        self.tooltip = None


class GeoKitMenu(Horizontal):
    """In-place cascading menu. The map stays mounted at the same size."""
    DEFAULT_CSS = """
    GeoKitMenu { position: absolute; layer: geokit-overlay; offset: 0 3;
        width: 54; max-width: 100%; height: 19; max-height: 85%;
        background: #171d25; border: round #405360; display: none; }
    GeoKitMenu VerticalScroll { height: 1fr; padding: 0 1; }
    GeoKitMenu .geokit-categories { width: 2fr; }
    GeoKitMenu .geokit-entries { width: 3fr; border-left: solid #405360; }
    GeoKitMenu Button { width: 100%; min-width: 7; height: 2; min-height: 2;
        margin: 0; background: transparent; color: #e9f1f5; border: none;
        padding: 0 1; text-overflow: ellipsis; text-align: left;
        content-align: left middle; text-style: none; }
    GeoKitMenu Button.active, GeoKitMenu Button:hover, GeoKitMenu Button:focus {
        border: none; background: #164e63; color: #5eead4; text-style: none; }
    GeoKitMenu Button:disabled { border: none; color: #64748b; background: transparent; }
    """
    def compose(self):
        with VerticalScroll(classes="geokit-categories"):
            for i in range(7):
                yield Button("", id=f"geokit-category-{i}")
        with VerticalScroll(classes="geokit-entries"):
            for i in range(10):
                yield Button("", id=f"geokit-entry-{i}")

    def on_mount(self):
        self.display = False
        for button in self.query(Button):
            button.display = False

    def open(self, groups, anchor):
        self.groups, self.anchor = groups, anchor
        self.display = True
        for i, button in enumerate(self.query(".geokit-categories Button")):
            button.display = i < len(groups)
            if button.display:
                button.label = groups[i][0] + "  ›"
        self.select_category(0)
        self.query_one("#geokit-category-0", Button).focus()

    def select_category(self, index):
        self.category = index
        entries = self.groups[index][1]
        for i, button in enumerate(self.query(".geokit-categories Button")):
            button.set_class(i == index, "active")
        for i, button in enumerate(self.query(".geokit-entries Button")):
            button.display = i < len(entries)
            if button.display:
                _, label, enabled = entries[i]
                button.label = label
                button.disabled = not enabled
        self.query_one(".geokit-entries").scroll_home(animate=False)

    def on_button_pressed(self, event: Button.Pressed):
        event.stop()
        control = event.button.id
        if control.startswith("geokit-category-"):
            self.select_category(int(control.rsplit("-", 1)[1]))
        elif control.startswith("geokit-entry-"):
            command, _, enabled = self.groups[self.category][1][int(control.rsplit("-", 1)[1])]
            if enabled:
                self.app.close_geokit_menu()
                self.app.schedule_control(command)

    def on_key(self, event: events.Key):
        if event.key == "escape":
            self.app.close_geokit_menu()
        elif event.key == "right":
            for button in self.query(".geokit-entries Button"):
                if button.display and not button.disabled:
                    button.focus()
                    break
        elif event.key == "left":
            self.query_one(f"#geokit-category-{self.category}", Button).focus()
        elif event.key in ("up", "down"):
            focused = self.app.focused
            column = ".geokit-entries" if (focused and (focused.id or "").startswith("geokit-entry-")) else ".geokit-categories"
            choices = [b for b in self.query(column + " Button") if b.display and not b.disabled]
            if choices:
                i = choices.index(focused) if focused in choices else 0
                choice = choices[(i + (1 if event.key == "down" else -1)) % len(choices)]
                choice.focus()
                if column == ".geokit-categories":
                    self.select_category(int(choice.id.rsplit("-", 1)[1]))
        else:
            return
        event.stop()
        event.prevent_default()


class AwsBrowser(App):
    TITLE = "TUI Platform | AWS & S3"
    CSS = THEME + """
    #toolbar { padding: 0 1; }
    #toolbar .row { margin: 0; height: 3; }
    #toolbar .command-row { height: 3; }
    #toolbar .command-row Button { width: auto; min-width: 8; margin-right: 0; border: none; }
    #toolbar #filter { width: 1fr; }
    #toolbar #path { color: #5eead4; }
    #toolbar #heading { height: 1; }
    #toolbar Button { min-width: 10; }
    #open-bucket-name { width: 1fr; }
    #open-bucket, #retry-bucket { width: 18; }
    #explorer-body { height: 1fr; min-height: 5; layers: base geokit-overlay; }
    #explorer-body.geokit-open > #unified-sidebar {
        position: absolute; layer: geokit-overlay; offset: 0 3;
        width: 44; max-width: 100%; height: 85%; min-width: 0;
        background: #171d25; border: round #405360; padding: 0 1;
    }
    #explorer-body.geokit-open #raster-inspector { padding: 0; }
    #explorer-body.geokit-open #raster-image { padding: 0; }
    #editor-tabs #map-pointer { width: 1fr; height: 3; color: #94a3b8; content-align: left middle; padding: 0 1; text-overflow: ellipsis; }
    #editor-tabs #geokit-actions, #editor-tabs #geokit-panels,
    #editor-tabs #geokit-fit, #editor-tabs #raster-close {
        width: auto; min-width: 8; height: 3; margin: 0 1 0 0; padding: 0 1;
        background: #202a34; border: round #405360;
    }
    #editor-tabs #geokit-actions.active, #editor-tabs #geokit-panels.active {
        background: #164e63; color: #5eead4;
    }
    #split-x { width: 1; height: 1fr; background: #334155; color: #5eead4; content-align: center middle; }
    #split-y { height: 1; background: #334155; color: #5eead4; content-align: center middle; }
    PaneDivider:hover { background: #164e63; }
    #split-y.hidden-pane { display: none; }
    #unified-sidebar { width: 38; min-width: 18; height: 1fr; overflow-y: auto; }
    #s3-explorer-section { height: auto; }
    #table { width: 100%; height: 12; margin: 0; border: none; }
    #details { width: 1fr; height: 1fr; margin: 0; border: none; overflow: hidden hidden; }
    #editor-tabs { height: 3; background: #171d25; }
    #editor-tabs Button { width: 1fr; min-width: 5; border: none; }
    #editor-tabs Button.active { background: #164e63; color: #5eead4; }
    #raster-map-pane, #raster-aoi-pane, #raster-properties-pane { height: auto; }
    #raster-properties-pane, #raster-aoi-pane { display: none; height: auto; }
    #workbench-status { height: 1; background: #164e63; color: #e5e7eb; }
    #file-inspector { display: none; height: auto; padding: 0 1; }
    #file-preview-note, #file-preview-content { height: auto; }
    #raster-inspector { display: none; height: 100%; padding: 0 1; }
    /* GeoKit's sidebar can be dragged down to 18 cells. Keep native button
       labels measurable; a horizontal scrollbar absorbs excess width instead
       of folding text into a zero-cell content area in Textual/Rich. */
    #gis-sidebar .raster-row { height: 4; margin: 0; overflow-x: auto;
                               overflow-y: hidden; scrollbar-size-horizontal: 1; }
    #gis-sidebar .raster-row Button { width: auto; min-width: 8; height: 3; margin: 0; }
    #gis-sidebar .raster-row Input { width: 1fr; min-width: 12; }
    #raster-header { color: #5eead4; text-style: bold; height: auto; }
    #layer-tree, #science-layer-row, #base-layer-row, #layer-tree-legend { height: auto; }
    #layer-tree Checkbox { width: 1fr; }
    .layer-header { height: auto; }
    .layer-drop-target { background: #164e63; }
    #layer-tree-legend { margin-left: 3; }
    #gis-workspace { height: 1fr; }
    #gis-sidebar { width: 100%; height: auto; display: none; }
    #unified-sidebar Collapsible { padding: 0; border: none; }
    #raster-map-pane { width: 1fr; height: 1fr; min-height: 0; overflow: hidden hidden; layers: base inspector controller; align-horizontal: center; }
    #map-controller { display: none; width: 100%; height: 3; background: #202a34; padding: 0; overflow-x: auto; }
    #map-controller Button { min-width: 5; width: 1fr; height: 3; padding: 0; margin: 0; }
    .map-control-row { height: 1; }
    .map-control-row Static { width: 1fr; }
    #pixel-inspector { layer: inspector; position: absolute; offset: 2 6; width: 44; height: 12; background: #202a34; border: round #5eead4; padding: 0 1; display: none; }
    #raster-status { color: #94a3b8; height: auto; }
    #native-kitty, #native-sixel { display: none; width: auto; height: auto; max-width: 100%; max-height: 100%; min-height: 0; }
    #raster-image { height: 1fr; min-height: 0; width: 100%; background: #10151c; padding: 1 0; }
    #raster-legend, #raster-histogram, #raster-stats, #raster-info, #raster-pixel { height: auto; margin: 1 0 0 0; }
    #raster-histogram { color: #5eead4; }
    #raster-pixel { color: #eab308; }
    #raster-close { background: #4b2734; }
    #bottom-panel { height: 16; border: round #334155; }
    #panel-tabs { height: 3; }
    #panel-tabs Button { width: auto; min-width: 9; border: none; }
    #panel-tabs Button.active { background: #164e63; color: #5eead4; }
    #s3-terminal { height: 1fr; display: none; }
    #terminal-prompt { height: 1; color: #5eead4; padding: 0 1; }
    #terminal-command { border: none; background: #10151c; }
    #terminal-output { height: 1fr; }
    #terminal-command { height: 3; }
    #activity-log { height: 1fr; margin: 0 1; }
    #activity-log.expanded { height: 1fr; }
    #explorer-body.hidden-pane { display: none; }
    #activity-log.hidden-pane, #activity-title.hidden-pane { display: none; }
    """
    BINDINGS = [
        ("escape", "back", "Back"),
        ("r", "refresh", "Refresh"),
        ("ctrl+k", "explorer_actions", "Actions"),
        Binding("ctrl+j", "terminal", "Terminal"),
        Binding("ctrl+g", "stop_operations", "Stop", priority=True),
        Binding("ctrl+z", "stop_operations", "Stop raster", priority=True),
        ("ctrl+r", "retry_bucket", "Retry bucket"),
        ("b", "buckets", "Buckets"),
        ("i", "identity", "Identity"),
        ("e", "instances", "EC2"),
        ("q", "quit", "Workspace menu"),
        Binding("ctrl+shift+c", "copy_view", "Copy view", priority=True),
    ]

    def __init__(self, cloud: Cloud):
        super().__init__()
        self.cloud = cloud
        self.mode = "buckets"
        self.bucket = ""
        self.prefix = ""
        self.next_token = None
        self.rows = []
        self.visible_rows = []
        self.selected = None
        self.details_data = {}
        self.generation = 0
        self.capabilities = {}
        self.activity = []
        self.inventories = {}
        self.raster_context = None
        self.raster_result = None
        self.raster_generation = 0
        self.preview_target = None
        self.active_operations = set()
        self.operation_waiters = {}
        self.raster_load_token = None
        self._terrain_queue = LatestRenderQueue()
        self._terrain_nav_timer = None
        self._terrain_quality_timer = None

    def compose(self) -> ComposeResult:
        yield Header()
        yield from self.compose_toolbar()
        yield from self.compose_explorer()
        yield from self.compose_bottom_panel()
        yield Footer()

    def compose_toolbar(self) -> ComposeResult:
        """Compose the S3-specific controls at the caller's current container."""
        with Vertical(id="toolbar"):
            yield Static("AWS / S3 Explorer", id="heading")
            yield Static(self._connection_label(), id="status", markup=False)
            yield Static("Buckets", id="path", markup=False)
            with Horizontal(classes="row"):
                yield ChromiumControlStrip(self, group="auto", id="chromium-auto-aws-4", classes="chromium-auto-row")
                yield CopyableInput(value=getattr(self.cloud, "initial_bucket", ""), placeholder="Bucket or s3://bucket/prefix", id="open-bucket-name")
                yield Button("Open", id="open-bucket", variant="primary")
            with Horizontal(classes="command-row"):
                # One SVG Chromium button surface; the original Textual action
                # widgets remain mounted for reliable event dispatch and fallback.
                yield ChromiumControlStrip(self, group="s3", id="chromium-s3-controls")
                yield Button("Back", id="back")
                yield Button("Refresh", id="refresh")
                yield Button("Preview", id="preview-file", variant="primary")
                yield Button("Full image", id="preview-full")
                yield Button("Commands ^K", id="commands")
                yield Button("Panel ^J", id="terminal-toggle")
                yield Button("■ Stop", id="stop-operations", variant="error", disabled=True)
                yield CopyableInput(placeholder="Filter rows", id="filter")

    def compose_explorer(self) -> ComposeResult:
        """Compose the explorer as one child of the caller's viewport."""
        with Horizontal(id="explorer-body"):
            with VerticalScroll(id="unified-sidebar"):
                with Collapsible(title="S3 Explorer", collapsed=False, id="s3-explorer-section"):
                    yield ObjectTable(id="table", cursor_type="row")
                with Collapsible(title="GeoKit · Raster operations", collapsed=False, id="gis-sidebar"):
                    yield Button("Hide panel", id="geokit-panel-hide")
                    yield Static("Choose Preview to inspect the raster.", id="raster-status", markup=False)
                    with Collapsible(title="Layers · top to bottom", collapsed=False):
                        with Vertical(id="layer-tree"):
                            with Vertical(id="science-layer-row"):
                                with Horizontal(classes="layer-header"):
                                    handle = LayerDragHandle("≡", id="science-drag")
                                    handle.tooltip = "Drag onto another layer to change drawing order."
                                    yield handle
                                    control = Checkbox("Scientific raster", value=True, id="raster-layer-toggle")
                                    control.tooltip = "Show or hide the scientific raster."
                                    yield control
                                with Collapsible(title="Band / legend", collapsed=False):
                                    yield Static("", id="layer-tree-legend", markup=False)
                            with Vertical(id="base-layer-row"):
                                with Horizontal(classes="layer-header"):
                                    handle = LayerDragHandle("≡", id="base-drag")
                                    handle.tooltip = "Drag onto another layer to change drawing order."
                                    yield handle
                                    control = Checkbox("Basemap / OSM", value=False, id="raster-osm-toggle")
                                    control.tooltip = "Show or hide the selected basemap."
                                    yield control
                        control = Button("⇅ Reverse layer order", id="layer-tree-reverse")
                        control.tooltip = "Swap the two layers. The first layer is drawn above the second."
                        yield control
                    with Vertical(id="raster-aoi-pane"):
                        with Collapsible(title="AOI workspace", collapsed=False):
                            yield Static("", id="aoi-status", markup=False)
                            yield CopyableInput(placeholder="Local output GeoTIFF path", id="aoi-output")
                            with Horizontal(classes="raster-row"):
                                yield ChromiumControlStrip(self, group="auto", id="chromium-auto-aws-5", classes="chromium-auto-row")
                                control = Button("Export AOI", id="raster-aoi-export", variant="primary")
                                control.tooltip = "Export the selected area of interest."
                                yield control
                                control = Button("Copy all settings", id="copy-aoi-all")
                                control.tooltip = "Copy all AOI settings to the clipboard."
                                yield control
                            with Collapsible(title="Geometry / advanced export settings", collapsed=True):
                                yield Static("AOI geometry (EPSG:4326)")
                                yield CopyableInput(placeholder="POLYGON WKT (longitude latitude)", id="aoi-wkt")
                                control = Button("Apply WKT", id="raster-aoi-wkt")
                                control.tooltip = "Apply the entered WKT geometry."
                                yield control
                                yield Static("Output CRS (blank = preserve source)")
                                yield CopyableInput(placeholder="Preserve source CRS", id="aoi-crs")
                                yield Static("Resampling (only for reprojection)")
                                yield CopyableInput(value="nearest", placeholder="nearest / bilinear / cubic", id="aoi-resampling")
                    with Vertical(id="raster-properties-pane"):
                        with Collapsible(title="Layers / XYZ basemap", collapsed=True, id="geokit-section-layers"):
                            control = PercentSlider(100, 0, "Opacity", id="raster-opacity-slider")
                            control.tooltip = "Drag to adjust scientific raster opacity; release to apply."
                            yield control
                            with Horizontal(classes="raster-row"):
                                yield ChromiumControlStrip(self, group="auto", id="chromium-auto-aws-6", classes="chromium-auto-row")
                                control = Button("OSM", id="raster-provider-osm")
                                control.tooltip = "Select OpenStreetMap streets and geographic features."
                                yield control
                                control = Button("Blue Marble", id="raster-provider-blue-marble")
                                control.tooltip = "Select NASA Blue Marble global imagery."
                                yield control
                                control = Button("MODIS", id="raster-provider-modis")
                                control.tooltip = "Select NASA MODIS true-color imagery for the chosen date."
                                yield control
                                control = Button("VIIRS", id="raster-provider-viirs")
                                control.tooltip = "Select VIIRS true-color imagery for the chosen date."
                                yield control
                            with Horizontal(classes="raster-row"):
                                yield ChromiumControlStrip(self, group="auto", id="chromium-auto-aws-7", classes="chromium-auto-row")
                                control = Button("Railway network", id="raster-provider-railway")
                                control.tooltip = "Select OpenRailwayMap railway infrastructure overlay."
                                yield control
                                control = Button("Google Satellite", id="raster-provider-google")
                                control.tooltip = "Select Google satellite imagery (requires configured API key)."
                                yield control
                            yield Static("Energy datasets: Global Energy Monitor / Open Infrastructure Map (external sources)", markup=False)
                            control = Input(placeholder="Imagery date YYYY-MM-DD (default: 2 days ago)", id="xyz-date")
                            control.tooltip = "Date for time-dependent satellite imagery, YYYY-MM-DD."
                            yield control
                            yield Static("Basemap off | Raster 100%", id="layer-status", markup=False)
                        with Collapsible(title="Raster filtering", collapsed=True, id="geokit-section-filter"):
                            with Horizontal(classes="raster-row"):
                                yield ChromiumControlStrip(self, group="auto", id="chromium-auto-aws-8", classes="chromium-auto-row")
                                control = Input(placeholder="Show values greater than…", id="raster-threshold-value")
                                control.tooltip = "Enter a numeric threshold; only values strictly above it are displayed."
                                yield control
                                control = Button("Apply", id="raster-threshold-apply")
                                control.tooltip = "Apply the numeric raster visibility threshold."
                                yield control
                                control = Button("Reset", id="raster-threshold-reset")
                                control.tooltip = "Remove the threshold filter."
                                yield control
                                control = Button("Raster: background", id="raster-stack-toggle")
                                control.tooltip = "Switch the raster between foreground and background."
                                yield control
                            yield Static("Threshold disabled", id="threshold-status", markup=False)
                        with Collapsible(title="Terrain / DEM", collapsed=True, id="geokit-section-terrain"):
                            control = Select([(name, name) for name in CATALOG], value="Auto", allow_blank=False, id="terrain-provider")
                            control.tooltip = "Choose an elevation data provider or local DEM."
                            yield control
                            control = Select([(name,name) for name in ("Adaptive","Coarse","Detailed")], value="Adaptive", allow_blank=False, id="terrain-resolution")
                            control.tooltip = "Choose adaptive, coarse or detailed elevation sampling."
                            yield control
                            control = Input(placeholder="Optional local GeoTIFF or configured S3 URI", id="terrain-path")
                            control.tooltip = "Optional local elevation GeoTIFF or configured S3 URI."
                            yield control
                            control = Select([("Earth mode", "earth"), ("Raster mode 3D", "raster")], value="earth", allow_blank=False, id="terrain-reference")
                            control.tooltip = "Earth mode moves from globe to local terrain; Raster mode can zoom further to native raster scale."
                            yield control
                            control = PercentSlider(100, 1, "Zoom", id="terrain-zoom-percent")
                            control.tooltip = "1% = whole Earth; 100% = local terrain detail. Use Fit full image for the raster extent."
                            yield control
                            control = Button("Apply zoom %", id="raster-zoom-percent")
                            control.tooltip = "Open or update the 3D map at the entered zoom percentage."
                            yield control
                            with Horizontal(classes="raster-row"):
                                yield ChromiumControlStrip(self, group="auto", id="chromium-auto-aws-9", classes="chromium-auto-row")
                                control = Button("Load DEM", id="raster-terrain-load")
                                control.tooltip = "Load elevation data for the current view using native on-demand tiles in 3D."
                                yield control
                                control = Button("Surface", id="raster-terrain-surface")
                                control.tooltip = "Cycle terrain visualization surfaces."
                                yield control
                            with Horizontal(classes="raster-row"):
                                yield ChromiumControlStrip(self, group="auto", id="chromium-auto-aws-10", classes="chromium-auto-row")
                                control = Button("Rotate", id="raster-terrain-rotate")
                                control.tooltip = "Change the camera bearing around the terrain."
                                yield control
                                control = Button("Pitch", id="raster-terrain-pitch")
                                control.tooltip = "Change the camera viewing angle."
                                yield control
                                control = Button("Height ×", id="raster-terrain-height")
                                control.tooltip = "Change vertical exaggeration where supported by the terrain renderer."
                                yield control
                                control = Button("Earth home", id="raster-terrain-home")
                                control.tooltip = "Reset the Earth camera to its home view."
                                yield control
                            yield Static("No DEM loaded", id="terrain-status", markup=False)
                        with Collapsible(title="Display settings", collapsed=True, id="geokit-section-display"):
                            with Horizontal(classes="raster-row"):
                                yield ChromiumControlStrip(self, group="auto", id="chromium-auto-aws-11", classes="chromium-auto-row")
                                control = Button("Band −", id="raster-band-prev")
                                control.tooltip = "Display the previous raster band."
                                yield control
                                control = Button("Band +", id="raster-band-next")
                                control.tooltip = "Display the next raster band."
                                yield control
                                control = Button("Palette ◀", id="raster-palette-prev")
                                control.tooltip = "Select the previous raster color palette."
                                yield control
                                control = Button("Palette ▶", id="raster-palette-next")
                                control.tooltip = "Select the next raster color palette."
                                yield control
                            with Horizontal(classes="raster-row"):
                                yield ChromiumControlStrip(self, group="auto", id="chromium-auto-aws-12", classes="chromium-auto-row")
                                control = Button("Contrast −", id="raster-stretch-down")
                                control.tooltip = "Decrease percentile contrast stretch."
                                yield control
                                control = Button("Contrast +", id="raster-stretch-up")
                                control.tooltip = "Increase percentile contrast stretch."
                                yield control
                            with Horizontal(classes="raster-row"):
                                yield ChromiumControlStrip(self, group="auto", id="chromium-auto-aws-13", classes="chromium-auto-row")
                                control = Button("Renderer: Classic", id="raster-renderer")
                                control.tooltip = "Cycle available terminal graphics renderers."
                                yield control
                        with Collapsible(title="Raster information", collapsed=True, id="geokit-section-info"):
                            yield Static("", id="raster-legend", markup=False)
                            yield Static("", id="raster-pixel", markup=False)
                            yield Static("", id="raster-histogram", markup=False)
                            yield Static("", id="raster-stats", markup=False)
                            yield Static("", id="raster-info", markup=False)
            yield PaneDivider("x", id="split-x")
            with VerticalScroll(id="details"):
                yield Static("Details", id="details-title", classes="panel-title")
                yield Static("Select an item; press Enter to open or inspect.", id="metadata")
                with Vertical(id="file-inspector"):
                    yield Button("Close preview", id="preview-close")
                    yield Static("", id="file-preview-note", markup=False)
                    yield Static("", id="file-preview-content", markup=False)
                with Vertical(id="raster-inspector"):
                    with Horizontal(id="editor-tabs"):
                        yield Button("Map tools ▾", id="geokit-actions")
                        yield Button("Settings ▾", id="geokit-panels")
                        yield Button("Fit map", id="geokit-fit")
                        yield Button("Close", id="raster-close")
                        yield Static("", id="map-pointer", markup=False)
                    with Horizontal(id="gis-workspace"):
                        with Vertical(id="raster-map-pane"):
                            with Horizontal(id="map-controller"):
                                for label, key, tip in [
                                    ("−","zoom-out","Zoom out"),("+","zoom-in","Zoom in"),
                                    ("←","pan-left","Pan west"),("→","pan-right","Pan east"),
                                    ("↑","pan-up","Pan north"),("↓","pan-down","Pan south"),
                                    ("Fit","fit","Fit raster extent"),("Draw AOI","aoi-draw","Start or finish drawing"),
                                    ("Undo","aoi-undo","Remove last vertex"),("Clear","aoi-clear","Clear AOI")]:
                                    control = Button(label, id="raster-"+key)
                                    control.tooltip = tip
                            yield RasterCanvas("", id="raster-image", markup=False)
                            if TGPImage is not None:
                                yield ClickableKitty(id="native-kitty")
                            if SixelImage is not None:
                                yield ClickableSixel(id="native-sixel")
                            yield Static("", id="pixel-inspector", markup=False)
            yield GeoKitMenu(id="geokit-menu")

    def compose_bottom_panel(self) -> ComposeResult:
        """Compose the shared terminal and its resize handle."""
        yield PaneDivider("y", id="split-y")
        with Vertical(id="bottom-panel"):
            with Horizontal(id="panel-tabs"):
                yield ChromiumControlStrip(self, group="auto", id="chromium-auto-aws-16", classes="chromium-auto-row")
                yield Button("Terminal", id="panel-terminal")
                yield Button("Logs", id="panel-logs", classes="active")
                yield Button("Expand 50%", id="panel-expand")
                yield Button("Hide", id="panel-hide")
            yield RichLog(id="activity-log", max_lines=1000, wrap=True, markup=False)
            with Vertical(id="s3-terminal"):
                yield RichLog(id="terminal-output", max_lines=1000, wrap=True, markup=False)
                yield Static("❯ S3 command", id="terminal-prompt", markup=False)
                yield TerminalInput(placeholder="Type a command · ↑ history · help", id="terminal-command")

    async def cancellable_call(self, function, *args, **kwargs):
        token = Event()
        self.active_operations.add(token)
        self.query_one("#stop-operations", Button).disabled = False
        try:
            task = asyncio.create_task(asyncio.to_thread(invoke, token, function, args, kwargs))
            self.operation_waiters[token] = task
            try:
                return await asyncio.shield(task)
            except asyncio.CancelledError:
                token.set()
                task.add_done_callback(lambda done: done.exception() if not done.cancelled() else None)
                raise
        except asyncio.CancelledError:
            token.set()
            raise
        finally:
            self.operation_waiters.pop(token, None)
            self.active_operations.discard(token)
            self.query_one("#stop-operations", Button).disabled = not self.active_operations

    def action_stop_operations(self):
        if self.raster_load_token is not None:
            self.raster_load_token.set()
        for token in tuple(self.active_operations):
            token.set()
        if self.active_operations:
            self._status("Stop requested; waiting for active I/O to return.")
            self.log_event("Stop", "warning", message="Cancellation requested")
            if self.raster_context:
                self.raster_generation += 1
                self.query_one("#raster-status", Static).update("Raster stopped; pending I/O will be discarded.")
                self.workers.cancel_group(self, "raster-controls")
                self.workers.cancel_group(self, "map-navigation")

    def select_bottom_tab(self, terminal):
        self.query_one("#bottom-panel").display = True
        self.query_one("#s3-terminal").display = terminal
        self.query_one("#activity-log").display = not terminal
        self.query_one("#panel-terminal").set_class(terminal, "active")
        self.query_one("#panel-logs").set_class(not terminal, "active")
        self.query_one("#split-y").display = True
        if terminal:
            self.query_one("#terminal-command").focus()
        self.call_after_refresh(self.refit_visible_map)

    def expand_bottom_panel(self, expanded):
        panel = self.query_one("#bottom-panel")
        panel.set_class(expanded, "expanded")
        panel.styles.height = "50%" if expanded else getattr(self, "_panel_height", 16)
        self.query_one("#explorer-body").display = True
        self.query_one("#split-y").display = panel.display
        self.query_one("#panel-expand", Button).label = "Restore" if expanded else "Expand 50%"
        self.call_after_refresh(self.refit_visible_map)

    def hide_bottom_panel(self):
        self.expand_bottom_panel(False)
        self.query_one("#bottom-panel").display = False
        self.query_one("#split-y").display = False
        self.query_one("#table").focus()
        self.call_after_refresh(self.refit_visible_map)

    def action_terminal(self):
        if self.query_one("#bottom-panel").display and self.query_one("#s3-terminal").display:
            self.hide_bottom_panel()
        else:
            self.select_bottom_tab(True)

    def on_input_submitted(self, event: Input.Submitted):
        if event.input.id != "terminal-command":
            return
        event.stop()
        command = event.value.strip()
        event.input.value = ""
        if command:
            event.input.remember(command)
            self.run_worker(self.execute_terminal(command), group="s3-terminal")

    async def execute_terminal(self, command):
        output = self.query_one("#terminal-output", RichLog)
        field = self.query_one("#terminal-command", Input)
        if field.disabled:
            return
        field.disabled = True
        from rich.panel import Panel
        from rich.text import Text
        started = time.monotonic()
        lines = []
        outcome = "Completed"
        title = "Command"
        try:
            args = shlex.split(command)
            if not args:
                return
            name, *rest = args
            if name == "clear":
                output.clear()
                return
            title = name
            def emit(value):
                lines.append(redact(json.dumps(value, default=str, indent=2)) if not isinstance(value, str) else redact(value))
            def key(value):
                return value if value.startswith(self.prefix) else self.prefix + value
            if name == "help":
                emit("pwd | ls | stat KEY | du | get KEY FILE | preview KEY | clear | tools | run PROGRAM ARGS | install PACKAGE")
                emit("install uses pip --user in the current Python environment; only install trusted packages. run executes a local program without a shell or injected session credentials.")
            elif name == "pwd":
                emit("s3://" + self.bucket + "/" + self.prefix)
            elif name == "ls":
                emit(await self.cancellable_call(self.cloud.objects, self.bucket, key(rest[0]) if rest else self.prefix))
            elif name == "stat" and len(rest) == 1:
                emit(await self.cancellable_call(self.cloud.object_details, self.bucket, key(rest[0])))
            elif name == "du" and not rest:
                emit(await self.cancellable_call(self.cloud.inspect_prefix, self.bucket, self.prefix))
            elif name == "get" and len(rest) == 2:
                emit(await self.cancellable_call(self.cloud.download, self.bucket, key(rest[0]), rest[1]))
            elif name == "preview" and len(rest) == 1 and self.mode == "objects":
                self.selected = {"kind": "object", "key": key(rest[0])}
                await self.preview_file()
            elif name == "tools":
                emit({tool: shutil.which(tool) for tool in ("aws", "rclone", "s5cmd", "jq", "rio", "pipx")})
            elif name in ("run", "install") and rest:
                if name == "install":
                    if len(rest) != 1 or not __import__("re").fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", rest[0]):
                        raise ValueError("Use install PACKAGE with a trusted package name")
                    argv = [sys.executable, "-m", "pip", "install", "--user", rest[0]]
                else:
                    argv = rest
                # Explicit user command; no shell expansion or session-secret injection.
                with self.suspend():
                    result = subprocess.run(argv, check=False)
                outcome = f"Exit {result.returncode}"
                emit("External command finished in the underlying terminal.")
            else:
                outcome = "Invalid command"
                emit("Unknown command or invalid arguments. Type help.")
        except Exception as exc:
            outcome = "Failed"
            lines.append("Command failed: " + type(exc).__name__)
        finally:
            if title != "Command" or lines:
                output.write(Panel(Text("\n".join(lines) or "No output"), title=Text("❯ " + title), title_align="left", subtitle=Text(f"{outcome} · {time.monotonic()-started:.2f}s"), subtitle_align="right", border_style="cyan" if outcome in ("Completed", "Exit 0") else "yellow"))
            field.disabled = False
            if self.query_one("#s3-terminal").display:
                field.focus()

    def _connection_label(self):
        return ("AWS profile: " + (self.cloud.profile or "default")
                + " | Region: " + (self.cloud.region or self.cloud.session.region_name or "default")
                + (" | S3 endpoint: " + self.cloud.endpoint if self.cloud.endpoint else ""))

    async def on_mount(self):
        self.log_event("session", "opened", authentication_method=getattr(self.cloud, "auth_method", "unknown"))
        if getattr(self.cloud, "initial_bucket", ""):
            self.bucket = self.cloud.initial_bucket
            await self.show_objects()
        else:
            await self.show_buckets()

    def log_event(self, action, outcome, **fields):
        entry = {"timestamp": datetime.now(timezone.utc).isoformat(), "action": action, "outcome": outcome, "view": self.mode, "bucket": self.bucket, "prefix": self.prefix, **fields}
        entry = json.loads(redact(json.dumps(entry, default=str)))
        self.activity.append(entry)
        self.activity = self.activity[-1000:]
        if outcome != "clicked":
            level = "ERROR" if outcome in ("failed", "denied", "error") else "WARNING" if outcome in ("warning", "stopped") else "INFO"
            error_type = fields.get("error_type")
            record("S3", f"{action}: {outcome}" + (f" ({error_type})" if error_type else ""), level=level)
        from rich.text import Text
        colors = {"succeeded": "green", "denied": "red", "failed": "red", "started": "cyan", "warning": "yellow"}
        line = Text(entry["timestamp"][11:19] + "  ", style="dim")
        line.append(outcome.upper().ljust(12), style=colors.get(outcome, "white"))
        line.append(action + " ")
        for field in ("button", "scope", "resource", "message", "error_code", "authentication_method"):
            if entry.get(field):
                line.append(str(entry[field]) + " ")
        if entry.get("http_status"):
            line.append("HTTP " + str(entry["http_status"]) + " ")
        if "duration_ms" in entry:
            line.append(str(entry["duration_ms"]) + "ms", style="dim")
        self.query_one("#activity-log", RichLog).write(line)

    def notify(self, message, *args, **kwargs):
        if self.query("#activity-log"):
            self.log_event("notification", kwargs.get("severity", "information"), message=str(message))
        return super().notify(message, *args, **kwargs)

    def _status(self, message):
        self.query_one("#status", Static).update(message)

    def _details(self, value):
        self.details_data = printable(value)
        self.query_one("#metadata", Static).update(Syntax(
            json.dumps(self.details_data, ensure_ascii=False, indent=2, default=str),
            "json", theme="monokai", word_wrap=True))

    def _columns(self):
        if self.mode == "buckets":
            return ("Bucket", "Region", "Created")
        if self.mode == "objects":
            return ("Name", "Kind", "Size", "Modified")
        if self.mode == "instances":
            return ("Instance", "Name", "State", "Type")
        return ("Service", "Result")

    def render_rows(self):
        table = self.query_one("#table", DataTable)
        table.tooltip = None
        table.clear(columns=True)
        table.add_columns(*self._columns())
        self.visible_rows = []
        term = self.query_one("#filter", Input).value.lower()
        for row in self.rows:
            if term not in json.dumps(row, default=str).lower():
                continue
            idx = len(self.visible_rows)
            self.visible_rows.append(row)
            if self.mode == "buckets":
                cells = (row["name"], row.get("region", ""), str(row.get("created") or ""))
            elif self.mode == "objects":
                name = row["key"][len(self.prefix):].rstrip("/")
                cells = (("▸ " if row["kind"] == "folder" else "") + name,
                         "Folder" if row["kind"] == "folder" else "Object",
                         str(row.get("size", "")), str(row.get("modified") or ""))
            elif self.mode == "instances":
                cells = (row.get("id", ""), row.get("name", ""), row.get("state", ""), row.get("type", ""))
            else:
                cells = (row.get("service", ""), row.get("result", ""))
            table.add_row(*cells, key=str(idx))

    def on_input_changed(self, event):
        if event.input.id == "filter":
            self.render_rows()

    def on_data_table_row_highlighted(self, event):
        key = event.row_key.value
        if key is not None and str(key).isdigit():
            index = int(key)
            if 0 <= index < len(self.visible_rows):
                self.selected = self.visible_rows[index]
                return
        self.selected = None

    async def on_data_table_row_selected(self, event):
        key = event.row_key.value
        if key is None or not str(key).isdigit() or int(key) >= len(self.visible_rows):
            return
        row = self.visible_rows[int(key)]
        if self.preview_target and (self.bucket, row.get("key")) != self.preview_target:
            self.close_raster()
        self.selected = row
        self.log_event("row-selected", "selected", resource=row.get("key", row.get("name", "")))
        if self.mode == "buckets":
            self.bucket, self.prefix = row["name"], ""
            await self.show_objects()
        elif self.mode == "objects":
            if row["kind"] == "folder":
                self.prefix = row["key"]
                await self.show_objects()
            elif self.preview_target != (self.bucket, row.get("key")):
                await self.inspect_object()
        else:
            self._details(row)

    async def show_buckets(self):
        if self.preview_target:
            self.close_raster()
        self.mode, self.bucket, self.prefix, self.next_token = "buckets", "", "", None
        self.rows = []
        self.selected = None
        self.query_one("#path", Static).update("Buckets | Enter a known target to browse")
        await self._load(self.cloud.buckets)

    async def show_objects(self, append=False):
        if self.preview_target:
            self.close_raster()
        if not append:
            self.rows = []
            self.selected = None
            self.next_token = None
        self.mode = "objects"
        self.query_one("#path", Static).update("s3://" + self.bucket + "/" + self.prefix)
        cached = self.inventories.get(self.bucket)
        if cached and not append:
            folders, objects = set(), []
            for item in cached["objects"]:
                key = item["key"]
                if not key.startswith(self.prefix) or key == self.prefix:
                    continue
                relative = key[len(self.prefix):]
                if "/" in relative:
                    folders.add(self.prefix + relative.split("/", 1)[0] + "/")
                else:
                    objects.append({"kind": "object", **item})
            self.rows = [{"kind": "folder", "key": p} for p in sorted(folders)] + objects
            self.render_rows()
            self._details({"source": "cached inventory", "complete": cached["complete"], "items_loaded": len(self.rows), "indexed_objects": len(cached["objects"])})
            self._status("Cached inventory | " + str(len(self.rows)) + " items | Live refresh to update")
            self.log_event("inventory", "cache-hit", scope=self.bucket + "/" + self.prefix)
            return
        token = self.next_token if append else None
        await self._load(lambda: self.cloud.objects(self.bucket, self.prefix, token), append=append)

    async def show_instances(self):
        if self.preview_target:
            self.close_raster()
        self.mode, self.next_token, self.rows = "instances", None, []
        self.selected = None
        self.query_one("#path", Static).update("AWS / EC2 / instances")
        await self._load(self.cloud.instances)

    async def show_identity(self):
        if self.preview_target:
            self.close_raster()
        self.mode, self.rows, self.next_token = "identity", [], None
        self.query_one("#path", Static).update("AWS / STS / identity")
        await self._load(self.cloud.identity)

    async def _load(self, operation, append=False):
        self.generation += 1
        generation = self.generation
        operation_name = {"buckets": "ListBuckets", "objects": "ListObjectsV2", "identity": "GetCallerIdentity", "instances": "DescribeInstances"}[self.mode]
        scope = self.bucket + "/" + self.prefix if self.mode == "objects" else ""
        capability = operation_name + (":" + scope if scope else "")
        started = time.monotonic()
        self.log_event(operation_name, "started", scope=scope)
        self._status(self._connection_label() + " | Loading...")
        try:
            result = await self.cancellable_call(operation)
        except Exception as exc:
            if generation != self.generation:
                return
            denied = getattr(exc, "denied", False)
            self.log_event(operation_name, "denied" if denied else "failed", scope=scope, error_code=getattr(exc, "code", ""), http_status=getattr(exc, "http_status", None), duration_ms=round((time.monotonic()-started)*1000), error_type=type(exc).__name__, message=str(exc) if type(exc).__name__ in ("CloudError", "ValueError") else type(exc).__name__)
            self.capabilities[capability] = "denied" if denied else "unknown"
            self._status("Bucket discovery denied. Enter a known bucket and click Open bucket." if denied and self.mode == "buckets" else "Operation denied for this resource." if denied else "Operation failed; permission not established.")
            self._details({"operation": operation_name, "scope": scope, "permission": self.capabilities[capability], "error_code": getattr(exc, "code", ""), "http_status": getattr(exc, "http_status", None), "error": str(exc) if type(exc).__name__ in ("CloudError", "ValueError") else
                           "AWS request failed (" + type(exc).__name__ + ")"})
            self.render_rows()
            return
        if generation != self.generation:
            return
        self.log_event(operation_name, "succeeded", scope=scope, duration_ms=round((time.monotonic()-started)*1000))
        self.capabilities[capability] = "allowed"
        if self.mode == "objects":
            folders = [{"kind": "folder", "key": p} for p in result["folders"]]
            objects = [{"kind": "object", **obj} for obj in result["objects"]]
            self.rows = self.rows + folders + objects if append else folders + objects
            self.next_token = result["next_token"]
        elif self.mode == "identity":
            self.rows = [{"service": "STS", "result": "Identity verified"}]
            self._details(result)
        else:
            self.rows = result
        self.render_rows()
        if self.mode != "identity":
            self._details({"items_loaded": len(self.rows),
                           "more_available": bool(self.next_token),
                           "hint": "Select a row; Enter opens folders or inspects objects."})
        self._status(self._connection_label() + " | " + str(len(self.rows)) +
                     " items" + (" | More available" if self.next_token else ""))

    async def resource_operation(self, name, scope, call):
        capability = name + ":" + scope
        started = time.monotonic()
        self.log_event(name, "started", scope=scope)
        try:
            value = await self.cancellable_call(call)
            self.log_event(name, "succeeded", scope=scope, duration_ms=round((time.monotonic()-started)*1000))
            self.capabilities[capability] = "allowed"
            self._details(value)
            self._status(name + " succeeded")
        except Exception as exc:
            self.log_event(name, "denied" if getattr(exc, "denied", False) else "failed", scope=scope, api_operation=getattr(exc, "operation", ""), error_code=getattr(exc, "code", ""), http_status=getattr(exc, "http_status", None), duration_ms=round((time.monotonic()-started)*1000), error_type=type(exc).__name__)
            self.capabilities[capability] = "denied" if getattr(exc, "denied", False) else "unknown"
            self._details({"operation": getattr(exc, "operation", "") or name, "scope": scope,
                           "permission": self.capabilities[capability], "error_code": getattr(exc, "code", ""),
                           "error": str(exc) if type(exc).__name__ in ("CloudError", "ValueError") else type(exc).__name__})
            self._status(name + " failed; see details")

    async def index_bucket(self):
        if self.mode != "objects" and not self.use_target():
            return
        bucket = self.bucket
        started = time.monotonic()
        self.log_event("IndexBucket", "started", scope=bucket)
        self._status("Indexing bucket metadata (up to 100,000 objects)...")
        try:
            result = await self.cancellable_call(self.cloud.inventory, bucket)
        except Exception as exc:
            self.log_event("IndexBucket", "failed", scope=bucket, error_code=getattr(exc, "code", ""), http_status=getattr(exc, "http_status", None))
            self._status("Index failed; live browsing remains available")
            return
        self.inventories[bucket] = result
        self.log_event("IndexBucket", "succeeded", scope=bucket, count=len(result["objects"]), complete=result["complete"], duration_ms=round((time.monotonic()-started)*1000))
        if self.bucket == bucket and self.mode == "objects":
            await self.show_objects()

    async def inspect_folder(self):
        if self.mode != "objects" and not self.use_target():
            return
        prefix = self.selected["key"] if self.selected and self.selected.get("kind") == "folder" else self.prefix
        bucket = self.bucket
        cached = self.inventories.get(bucket)
        if cached:
            rows = [item for item in cached["objects"] if item["key"].startswith(prefix)]
            self._details({"source": "cached inventory", "prefix": prefix, "objects": len(rows), "bytes": sum(item["size"] for item in rows), "complete": cached["complete"]})
            self.log_event("InspectPrefix", "cache-hit", scope=bucket + "/" + prefix)
            return
        await self.resource_operation("ListObjectsV2", bucket + "/" + prefix, lambda: self.cloud.inspect_prefix(bucket, prefix))

    def use_target(self):
        value = self.query_one("#open-bucket-name", Input).value.strip().removeprefix("s3://")
        bucket, _, prefix = value.partition("/")
        if not bucket or any(c.isspace() for c in bucket):
            self.notify("Enter a bucket name or s3://bucket/key in the target field.", severity="warning")
            return False
        self.bucket, self.prefix = bucket, prefix
        self.mode = "objects"
        self.rows, self.visible_rows, self.selected, self.next_token = [], [], None, None
        self.query_one("#path", Static).update("s3://" + bucket + "/" + prefix)
        self.render_rows()
        self.log_event("target", "selected", scope=bucket + "/" + prefix)
        return True

    def transfer(self, action):
        direct = self.mode != "objects" or not self.selected
        if self.mode != "objects" and not self.use_target():
            return
        bucket, prefix = self.bucket, self.prefix
        key = self.selected.get("key", "") if self.selected and self.selected.get("kind") == "object" else ""
        if action != "Upload" and not key and direct:
            value = self.query_one("#open-bucket-name", Input).value.strip().removeprefix("s3://")
            target_bucket, _, target_key = value.partition("/")
            if target_bucket == bucket:
                key = target_key
        if action != "Upload" and not key:
            self.notify("Select an object or enter s3://bucket/key in the target field")
            return
        async def confirmed(result):
            self.log_event(action, "confirmed" if result else "cancelled")
            if not result:
                return
            source, destination = result
            if action == "Upload":
                self.inventories.pop(bucket, None)
                await self.resource_operation("PutObject", bucket + "/" + destination, lambda: self.cloud.upload(bucket, destination, source))
            elif action == "Download":
                last_update = [0.0]
                def progress(received, total):
                    now = time.monotonic()
                    if now - last_update[0] >= 1 or received == total:
                        last_update[0] = now
                        message = f"Downloading: {received:,} / {total:,} bytes" if total is not None else f"Downloading: {received:,} bytes"
                        self.call_from_thread(self._status, message)
                await self.resource_operation("GetObject", bucket + "/" + key, lambda: self.cloud.download(bucket, key, destination, progress=progress))
            else:
                dest_bucket, sep, dest_key = destination.removeprefix("s3://").partition("/")
                if not destination.startswith("s3://") or not dest_bucket or not dest_key:
                    self.notify("Enter s3://bucket/key", severity="warning")
                    return
                self.inventories.pop(dest_bucket, None)
                await self.resource_operation("CopyObjectWorkflow", bucket + "/" + key + " -> " + dest_bucket + "/" + dest_key, lambda: self.cloud.copy_object_safe(bucket, key, dest_bucket, dest_key))
        self.push_screen(TransferDialog(action, "s3://" + bucket + "/" + (prefix if action == "Upload" else key), prefix if action == "Upload" else ("./" if action == "Download" else "")), confirmed)

    def close_geokit_menu(self, *, restore_focus=True):
        menu = self.query_one("#geokit-menu", GeoKitMenu)
        if not menu.display:
            return False
        menu.display = False
        for name in ("geokit-actions", "geokit-panels"):
            self.query_one("#" + name, Button).remove_class("active")
        if restore_focus:
            self.query_one("#" + menu.anchor, Button).focus()
        return True

    def set_geokit_panel(self, opened, *, restore_focus=True):
        sidebar = self.query_one("#unified-sidebar")
        if not self.raster_context:
            return False
        was_open = sidebar.display
        sidebar.display = opened
        self.query_one("#geokit-panels", Button).label = "Settings ▴" if opened else "Settings ▾"
        if not opened and was_open and restore_focus:
            self.query_one("#geokit-panels", Button).focus()
        return was_open

    def dismiss_geokit_overlay(self):
        if self.close_geokit_menu():
            return True
        if self.raster_context and self.terrain_visible() and self.query_one("#unified-sidebar").display:
            self.set_geokit_panel(False)
            return True
        return False

    def select_editor(self, tab, *, show_panel=True):
        self.query_one("#raster-map-pane").display = True
        self.query_one("#raster-aoi-pane").display = tab == "aoi"
        self.query_one("#raster-properties-pane").display = tab != "aoi"
        if show_panel:
            self.set_geokit_panel(True)

    def show_geokit_panel(self, name):
        self.close_geokit_menu(restore_focus=False)
        self.select_editor("aoi" if name == "aoi" else "properties")
        if name != "aoi":
            section = self.query_one("#geokit-section-" + name, Collapsible)
            section.collapsed = False
            self.call_after_refresh(section.scroll_visible, animate=False)
        self.query_one("#geokit-panel-hide", Button).focus()

    def _open_geokit_menu(self, groups, anchor):
        menu = self.query_one("#geokit-menu", GeoKitMenu)
        if menu.display and menu.anchor == anchor:
            self.close_geokit_menu()
            return
        self.close_geokit_menu(restore_focus=False)
        self.set_geokit_panel(False, restore_focus=False)
        self.query_one("#" + anchor, Button).add_class("active")
        menu.open(groups, anchor)

    async def load_xyz_layer(self, ctx, result):
        from .xyz import render_osm, PROVIDERS
        provider = ctx.get("xyz_provider", "osm")
        date = ctx.get("xyz_date", "")
        selection = (provider, date)
        self.log_event("XYZ", "started", scope=PROVIDERS[provider][0])
        try:
            image = await asyncio.to_thread(render_osm, result["raster_info"], result["pixels"].shape, provider, date)
        except Exception as exc:
            self.log_event("XYZ", "failed", error_type=type(exc).__name__, error_code=str(exc)[:180])
            if self.raster_context is ctx and self.raster_result is result and ctx.get("osm") and (ctx.get("xyz_provider", "osm"), ctx.get("xyz_date", "")) == selection:
                self.query_one("#layer-status", Static).update("Basemap failed: " + str(exc)[:180])
            return
        if self.raster_context is ctx and self.raster_result is result and ctx.get("osm") and (ctx.get("xyz_provider", "osm"), ctx.get("xyz_date", "")) == selection:
            ctx["_osm_result"], ctx["_osm_image"] = result, image
            self.log_event("XYZ", "succeeded", scope=PROVIDERS[provider][0])
            self.query_one("#layer-status", Static).update(PROVIDERS[provider][3] + (" | " + image.info["attribution"] if image.info.get("attribution") else "") + (" | " + date if date else "") + " | Raster opacity " + str(ctx.get("opacity",100)) + "%")
            self._render_inline_raster(result, pointer_only=True)
            if provider == "google" and ctx.get("dem_path") and ctx.get("terrain_mode") == "3D":
                self.request_terrain(ctx, result)

    def close_raster(self):
        """Return to the normal metadata pane and invalidate pending preview."""
        if self.raster_load_token is not None:
            self.raster_load_token.set()
        self.raster_generation += 1
        self.pause_terrain_rendering()
        self.preview_target = None
        self.query_one("#file-inspector", Vertical).display = False
        self.query_one("#pixel-inspector", Static).display = False
        self.close_geokit_menu(restore_focus=False)
        self.query_one("#explorer-body").remove_class("geokit-open")
        self.query_one("#unified-sidebar").display = True
        self.query_one("#split-x").display = True
        self.query_one("#s3-explorer-section").display = getattr(self, "active_platform", "aws") == "aws"
        self.query_one("#details-title").display = True
        self.query_one("#geokit-panels", Button).label = "Settings ▾"
        self.raster_context = None
        self.raster_result = None
        for widget in self.query("#native-kitty, #native-sixel"):
            widget.image = None
            widget._geokit_source_image = None
            widget.display = False
        self.query_one("#raster-inspector", Vertical).display = False
        self.query_one("#gis-sidebar").display = False
        self.query_one("#details").styles.overflow_y = "auto"
        self.query_one("#metadata", Static).display = True
        self.query_one("#details-title", Static).update("Details")
        self.query_one("#unified-sidebar").styles.width = 38
        self.query_one("#details", VerticalScroll).styles.width = "1fr"
        if getattr(self,"active_platform","aws") == "aws":
            self.query_one("#table").focus()

    def update_layer_order(self):
        ctx = self.raster_context or {}
        tree = self.query_one("#layer-tree", Vertical)
        science = self.query_one("#science-layer-row", Vertical)
        base = self.query_one("#base-layer-row", Vertical)
        first, second = (science, base) if ctx.get("raster_top", False) else (base, science)
        if tree.children[0] is not first:
            tree.move_child(first, before=second)
        self.query_one("#raster-osm-toggle", Checkbox).label = "Basemap / " + ctx.get("xyz_provider", "osm")
        self.query_one("#raster-layer-toggle", Checkbox).label = Path(ctx.get("key", "Scientific raster")).name
        if self.raster_result:
            self.query_one("#layer-tree-legend", Static).update("Band " + str(ctx.get("band", 1)) + " | " + ctx.get("colormap", "viridis") + "\n" + str(self.raster_result.get("legend", "")))

    def refit_visible_map(self):
        ctx = self.raster_context
        result = self.raster_result
        if self.terrain_visible() and ctx and result is not None and self.query_one("#raster-map-pane").display:
            self._refit_cached_raster(ctx, result)

    def on_resize(self, event: events.Resize):
        if getattr(self, "raster_context", None) and getattr(self, "raster_result", None) is not None:
            self.call_after_refresh(self.refit_visible_map)

    def _refit_cached_raster(self, ctx, result):
        if self.raster_context is ctx and self.raster_result is result:
            self._render_inline_raster(result, pointer_only=True)
            if (ctx.get("terrain_mode") == "3D" and ctx.get("dem_path")
                    and ctx.get("_terrain_viewport_requested") != self._geokit_viewport()):
                self.request_terrain(ctx, result)

    def _geokit_map_cells(self):
        pane = self.query_one("#raster-map-pane")
        controller = self.query_one("#map-controller")
        return map_cells(pane.content_size.width, pane.content_size.height,
                         controller.outer_size.height if controller.display else 0)

    def _geokit_cell_pixels(self):
        try:
            import fcntl, termios, struct
            rows, cols, pxw, pxh = struct.unpack("HHHH", fcntl.ioctl(sys.stdout.fileno(), termios.TIOCGWINSZ, b"\x00"*8))
            if rows and cols and pxw and pxh:
                return pxw / cols, pxh / rows
        except (OSError, ValueError, ImportError):
            pass
        return 8, 16

    def _geokit_viewport(self):
        return viewport_pixels(self._geokit_map_cells(), self._geokit_cell_pixels())

    def _set_native_raster_frame(self, widget, image):
        # Fit the image into the map area using physical cell aspect.
        available_w, available_h = self._geokit_map_cells()
        cell_w, cell_h = self._geokit_cell_pixels()
        cell_ratio = cell_w / cell_h
        aspect = image.width / max(1, image.height)
        fit_w = min(available_w, max(1, int(available_h*aspect/cell_ratio)))
        fit_h = min(available_h, max(1, round(fit_w*cell_ratio/aspect)))
        geometry = (fit_w,fit_h,max(0,(available_h-fit_h)//2))
        if getattr(widget,"_geokit_geometry",None) != geometry:
            widget.styles.width = fit_w
            widget.styles.height = fit_h
            widget.styles.margin = (geometry[2],0,0,0)
            widget._geokit_geometry = geometry
        import math
        from ..stac.nav_graphic import compose
        ctx = self.raster_context or {}
        camera = image.info.get("terrain_camera")
        percent = round(camera["percent"]) if camera else round(1 + 99 * math.log2(max(1, min(64, ctx.get("zoom", 1)))) / 6)
        digest = image.info.get("terrain_frame_digest")
        # Artwork is composited only into the presentation copy. Keep the
        # raw frame/camera and existing click/drag/zoom behavior unchanged.
        display_key = (digest if digest is not None else id(image), percent, geometry, bool(image.info.get("map_preview")))
        if widget.image is None or getattr(widget, "_geokit_display_key", None) != display_key:
            from PIL import Image
            display = image
            target = viewport_pixels((fit_w, fit_h), (cell_w, cell_h))
            if image.width < target[0] or image.height < target[1]:
                display = image.resize(target, Image.Resampling.NEAREST)
                display.info = image.info.copy()
            widget.image = compose(display, percent)
            widget._geokit_display_key = display_key
            widget._geokit_source_image = image if digest is None else None

    def _present_terrain_frame(self, ctx, image):
        """Touch only the map widget; no 2D raster blend, table or legend work."""
        mode = ctx.get("renderer","classic")
        if mode == "classic":
            return
        self.query_one("#raster-image", RasterCanvas).display = False
        for widget in self.query("#native-kitty, #native-sixel"):
            active = widget.id == "native-" + mode
            if widget.display != active:
                widget.display = active
            if active:
                self._set_native_raster_frame(widget, image)

    def _render_inline_raster(self, result, pointer_only=False):
        self.raster_result = result
        ctx = self.raster_context
        if not ctx:
            return
        self.update_layer_order()
        self.query_one("#raster-osm-toggle", Checkbox).value = ctx.get("osm", False)
        self.query_one("#raster-layer-toggle", Checkbox).value = ctx.get("layer_visible", True)
        self.query_one("#raster-opacity-slider", PercentSlider).value = ctx.get("opacity",65 if ctx.get("terrain_mode") == "3D" else 100)
        info = result["raster_info"]
        stats = result["raster_stats"]
        mode = ctx.get("renderer", "classic")
        classic = self.query_one("#raster-image", RasterCanvas)
        classic.display = mode == "classic"
        if not pointer_only or mode == "classic":
            classic.update(polygon_overlay(result, ctx.get("aoi", [])))
        for widget in self.query("#native-kitty, #native-sixel"):
            active = widget.id == "native-" + mode
            widget.display = active
            if active:
                if ctx.get("_terrain_result") is result and ctx.get("_terrain_image") is not None:
                    self._set_native_raster_frame(widget, ctx["_terrain_image"])
                    continue
                base_key = (id(result["pixels"]), ctx["colormap"], ctx["stretch"])
                if ctx.get("_pointer_base_key") != base_key:
                    ctx["_pointer_base"] = pixel_image(result["pixels"], ctx["colormap"], ctx["stretch"])
                    ctx["_pointer_base_key"] = base_key
                image = ctx["_pointer_base"].copy()
                from PIL import Image
                import numpy as np
                pixels = np.ma.asarray(result["pixels"])
                values = np.asarray(pixels.data)
                valid = ~np.ma.getmaskarray(pixels) & np.isfinite(values)
                keep = valid.copy()
                threshold = ctx.get("threshold")
                if threshold is not None:
                    keep &= values > threshold
                opacity = ctx.get("opacity", 100) if ctx.get("layer_visible", True) else 0
                alpha = np.where(keep, round(255*opacity/100), 0).astype("uint8")
                background = Image.new("RGB", image.size, "#10151c")
                raster = image.convert("RGB")
                mask = Image.fromarray(alpha)
                if ctx.get("osm") and ctx.get("_osm_result") is result:
                    base = ctx["_osm_image"].convert("RGBA")
                    if ctx.get("raster_top", False):
                        background.paste(base, mask=base.getchannel("A"))
                        image = Image.composite(raster, background, mask)
                    else:
                        image = Image.composite(raster, background, mask)
                        # Opaque imagery is blended; transparent transport tiles retain their alpha.
                        overlay_alpha = base.getchannel("A")
                        if ctx.get("xyz_provider", "osm") != "railway":
                            overlay_alpha = overlay_alpha.point(lambda v: round(v*0.35))
                        image.paste(base, mask=overlay_alpha)
                else:
                    image = Image.composite(raster, background, mask)
                if threshold is not None:
                    count = int(valid.sum())
                    selected = int(keep.sum())
                    self.query_one("#threshold-status", Static).update(
                        f"Sampled viewport: {selected:,}/{count:,} valid pixels above {threshold:g} ({100*selected/max(1,count):.2f}%)")
                from PIL import ImageDraw
                from affine import Affine
                inverse = ~Affine(*info["transform"])
                vertices = [(x*image.width/info["window"][2], y*image.height/info["window"][3])
                            for x,y in (inverse * p for p in ctx.get("aoi", []))]
                draw = ImageDraw.Draw(image, "RGBA")
                if len(vertices) >= 3:
                    draw.polygon(vertices, fill=(0, 217, 255, 48))
                hover = ctx.get("hover")
                if hover is not None and vertices and ctx.get("drawing"):
                    hx, hy = inverse * hover
                    draw.line([vertices[-1], (hx*image.width/info["window"][2], hy*image.height/info["window"][3])], fill="#00d9ff", width=2)
                if len(vertices)>1:
                    line = vertices+[vertices[0]] if len(vertices)>=3 else vertices
                    draw.line(line, fill="#ffffff", width=5)
                    draw.line(line, fill="#00d9ff", width=3)
                for x,y in vertices:
                    draw.ellipse((x-4,y-4,x+4,y+4), fill="#ffffff", outline="#00a0c0", width=2)
                self._set_native_raster_frame(widget, image)
            else:
                widget.image = None
                widget._geokit_source_image = None
        if pointer_only:
            return
        if ctx.get("dem_path") and ctx.get("_terrain_result") is not result and mode != "classic":
            self.request_terrain(ctx, result)
        if ctx.get("osm") and ctx.get("_osm_result") is not result and mode != "classic":
            self.run_worker(self.load_xyz_layer(ctx, result), group="xyz-layer", exclusive=True)
        self.query_one("#raster-renderer", Button).label = "Renderer: " + mode.title()
        self.query_one("#raster-legend", Static).update(result["legend"])
        self.query_one("#map-pointer", Static).update(f"{ctx['key'].rsplit('/', 1)[-1]} · Band {info['band']}/{info['bands']}")
        self.query_one("#raster-status", Static).update(
            f"{ctx['key'].rsplit('/', 1)[-1]} | Band {info['band']}/{info['bands']} "
            f"| {ctx['zoom']:g}× | {ctx['colormap']} | {ctx['stretch']}% stretch"
            f" | {result['bytes_fetched']:,} bytes retrieved")
        self.query_one("#raster-histogram", Static).update(
            "HISTOGRAM (sampled values, 32 bins)\n" + histogram_text(result["histogram"], stats))
        def fmt(value):
            return "n/a" if value is None else f"{value:.5g}"
        self.query_one("#raster-stats", Static).update(
            "SAMPLED PIXEL STATISTICS\n"
            f"Min {fmt(stats['min'])}  Max {fmt(stats['max'])}  "
            f"Mean {fmt(stats['mean'])}  Median {fmt(stats['median'])}\n"
            f"Std dev {fmt(stats['stddev'])} | Valid {stats['valid']:,} "
            f"({stats['coverage']:.1f}%) | Display {fmt(stats['display_min'])}–{fmt(stats['display_max'])}")
        self.query_one("#raster-info", Static).update(
            "BAND / DATASET INFO\n"
            f"{info['width']:,} × {info['height']:,} px | {info['crs']} | {info['dtype']}\n"
            f"Compression {info['compression']} | NoData {info['nodata']}\n"
            f"Block {info['block'][1]} × {info['block'][0]} | Overviews {info['overviews']}\n"
            f"Visible bounds: {', '.join(f'{v:.4g}' for v in info['bounds'])}")
        self.query_one("#raster-pixel", Static).update("Wheel: zoom | Drag: pan | Click: inspect or add AOI vertex")

    def terrain_visible(self):
        platform = getattr(self,"active_platform","aws")
        return platform == "aws" or (platform == "stac" and getattr(self,"stac_raster_open",False))

    def terrain_drag_ready(self):
        ctx = self.raster_context
        return bool(ctx and ctx.get("dem_path") and ctx.get("terrain_mode") == "3D"
                    and ctx.get("_terrain_result") is self.raster_result and ctx.get("_terrain_camera"))

    def queue_terrain_drag(self, widget, dx, dy):
        if not self.terrain_drag_ready():
            return
        from .terrain_camera import pan_from_frame
        ctx = self.raster_context
        w,h = widget.content_size
        if not w or not h:
            return
        camera = ctx["_terrain_camera"]
        center = ctx.get("globe_center") or camera["center"]
        ctx.pop("terrain_fit", None)
        ctx["globe_center"] = tuple(pan_from_frame(center,camera,dx/w,dy/h))
        self._terrain_navigation_changed(ctx)

    def _terrain_navigation_changed(self, ctx):
        # Mark old frames obsolete immediately, even before the throttle fires.
        ctx["_terrain_revision"] = ctx.get("_terrain_revision",0)+1
        ctx["_terrain_navigation_active"] = True
        if self._terrain_quality_timer is not None:
            self._terrain_quality_timer.stop()
            self._terrain_quality_timer = None
        if self._terrain_nav_timer is None:
            self._terrain_nav_timer = self.set_timer(.045,self.flush_terrain_navigation)

    def flush_terrain_navigation(self):
        if self._terrain_nav_timer is None:
            return
        self._terrain_nav_timer.stop()
        self._terrain_nav_timer = None
        ctx = self.raster_context
        if ctx and self.raster_result is not None and ctx.get("dem_path") and ctx.get("terrain_mode") == "3D":
            self.request_terrain(ctx,self.raster_result,navigation=True)

    def pause_terrain_rendering(self):
        """No queued renders or frame publication while another view is active."""
        self._terrain_queue.clear()
        if self._terrain_quality_timer is not None:
            self._terrain_quality_timer.stop()
            self._terrain_quality_timer = None
        if self._terrain_nav_timer is not None:
            self._terrain_nav_timer.stop()
            self._terrain_nav_timer = None
        ctx = self.raster_context
        if ctx and ctx.get("dem_path"):
            ctx["_terrain_revision"] = ctx.get("_terrain_revision",0)+1
            ctx["_terrain_needs_refresh"] = True
            ctx["_terrain_navigation_active"] = False

    def resume_terrain_rendering(self):
        ctx = self.raster_context
        if self.terrain_visible() and ctx and ctx.get("_terrain_needs_refresh") and self.raster_result is not None:
            self.request_terrain(ctx,self.raster_result)

    def request_terrain(self, ctx, result, *, navigation=False):
        if (not self.terrain_visible() or self.raster_context is not ctx
                or self.raster_result is not result or not ctx.get("dem_path")
                or ctx.get("renderer","classic") == "classic"):
            return
        if self._terrain_quality_timer is not None:
            self._terrain_quality_timer.stop()
            self._terrain_quality_timer = None
        if navigation:
            from ..shared.map_frame import SETTLE_SECONDS
            def promote():
                self._terrain_quality_timer = None
                if self.raster_context is ctx and self.raster_result is result:
                    self.request_terrain(ctx, result)
            self._terrain_quality_timer = self.set_timer(SETTLE_SECONDS, promote)
        if not navigation and self._terrain_nav_timer is not None:
            self._terrain_nav_timer.stop()
            self._terrain_nav_timer = None
        revision = ctx.get("_terrain_revision",0)+1
        ctx["_terrain_revision"] = revision
        ctx["_terrain_needs_refresh"] = True
        ctx["_terrain_navigation_active"] = navigation
        if self._terrain_queue.offer((ctx,result,revision,time.perf_counter())):
            self.run_worker(self._terrain_queue.drain(self.refresh_terrain),
                            group="terrain-pump",exit_on_error=False)

    def queue_wheel_zoom(self, widget, x, y, steps):
        ctx = self.raster_context
        if not ctx or not self.raster_result:
            return
        if ctx.get("dem_path") and ctx.get("terrain_mode") == "3D":
            ctx.pop("terrain_fit", None)
            ctx["maplibre_zoom_offset"] = max(-9.9,min(0,ctx.get("maplibre_zoom_offset",0)+steps))
            self.query_one("#terrain-zoom-percent", PercentSlider).value = f"{max(1,100+10*ctx['maplibre_zoom_offset']):g}"
            self._terrain_navigation_changed(ctx)
            return
        info = self.raster_result["raster_info"]
        w, h = widget.content_size
        if not w or not h:
            return
        fx, fy = max(0., min(1., (x+.5)/w)), max(0., min(1., (y+.5)/h))
        old_zoom = ctx["zoom"]
        zoom = max(1., min(64., old_zoom * 2.**steps))
        if zoom == old_zoom:
            return
        # Keep the location under the pointer stationary, subject to extent limits.
        ratio = info["zoom"] / zoom
        col, row, ww, hh = info["window"]
        nw, nh = min(info["width"], ww*ratio), min(info["height"], hh*ratio)
        cx = col + fx*ww + (.5-fx)*nw
        cy = row + fy*hh + (.5-fy)*nh
        ctx["zoom"] = zoom
        ctx["center"] = [max(0., min(1., cx/info["width"])), max(0., min(1., cy/info["height"]))]
        timer = getattr(self, "_wheel_timer", None)
        if timer is not None:
            timer.stop()
        self._wheel_timer = self.set_timer(.20, lambda: self.flush_wheel_zoom(ctx))

    def flush_wheel_zoom(self, ctx):
        if self.raster_context is ctx:
            if ctx.get("terrain_mode") == "3D" and ctx.get("dem_path"):
                self.request_terrain(ctx, self.raster_result)
            else:
                self.run_worker(self._load_inline_raster(), group="map-navigation", exclusive=True)

    async def map_drag(self, widget, dx, dy):
        ctx = self.raster_context
        if not ctx or not self.raster_result:
            return
        info = self.raster_result["raster_info"]
        w,h = widget.content_size
        if not w or not h:
            return
        if ctx.get("dem_path") and ctx.get("terrain_mode") == "3D":
            self.queue_terrain_drag(widget, dx, dy)
            self.flush_terrain_navigation()
            return
        ctx["center"] = [
            max(0., min(1., ctx["center"][0]-dx/w*info["window"][2]/info["width"])),
            max(0., min(1., ctx["center"][1]-dy/h*info["window"][3]/info["height"]))]
        await self._load_inline_raster()

    def aoi_point_at(self, widget, x, y):
        if not self.raster_result or not self.raster_context:
            return None
        if self.raster_context.get("dem_path") and self.raster_context.get("terrain_mode") == "3D":
            return None  # Perspective coordinates require mesh picking.
        w,h = widget.content_size
        if not w or not h or not (0 <= x < w and 0 <= y < h):
            return None
        from affine import Affine
        info = self.raster_result["raster_info"]
        return Affine(*info["transform"]) * ((x+.5)/w*info["window"][2], (y+.5)/h*info["window"][3])

    def aoi_vertex_at(self, widget, x, y):
        ctx = self.raster_context
        if not ctx or ctx.get("drawing") or not self.raster_result:
            return None
        from affine import Affine
        info = self.raster_result["raster_info"]
        inv = ~Affine(*info["transform"])
        w,h = widget.content_size
        for i,p in enumerate(ctx.get("aoi", [])):
            px,py = inv * p
            if abs(px*w/info["window"][2]-x-.5) <= 1 and abs(py*h/info["window"][3]-y-.5) <= 1:
                return i
        return None

    def move_aoi_pointer(self, widget, x, y, vertex=None):
        ctx = self.raster_context
        if not ctx or not self.raster_result:
            return
        point = self.aoi_point_at(widget,x,y)
        if point is None:
            return
        if ctx.get("pointer") == point and vertex is None:
            return
        ctx["pointer"] = point
        info = self.raster_result["raster_info"]
        from affine import Affine
        import numpy as np
        px, py = (~Affine(*info["transform"])) * point
        col, row = int(px + info["window"][0]), int(py + info["window"][1])
        pixels = self.raster_result["pixels"]
        sy = min(pixels.shape[0]-1,max(0,int(py*pixels.shape[0]/info["window"][3])))
        sx = min(pixels.shape[1]-1,max(0,int(px*pixels.shape[1]/info["window"][2])))
        value = pixels[sy,sx]
        label = "Sampled"
        shown = "NoData" if np.ma.is_masked(value) else str(value)
        self.query_one("#map-pointer", Static).update(f"Pixel col {col}, row {row} | {label}: {shown} | {point[0]:.7g}, {point[1]:.7g} ({info['crs']})")
        self.update_pixel_inspector(ctx, info, col, row, point, value, "Sampled")
        scene = ctx["cache"].scene
        if ctx.get("full") and isinstance(scene, tuple) and isinstance(scene[0], str):
            ctx["_pixel_pending"] = (info, col, row, point)
            if not ctx.get("_pixel_running"):
                ctx["_pixel_running"] = True
                self.run_worker(self.read_inspector_pixels(ctx, scene[1]), group="pixel-inspection")
        if vertex is not None:
            ctx["aoi"][vertex] = point
            self.query_one("#aoi-wkt", Input).value = to_wkt(ctx["aoi"], info["crs"])
            self._render_inline_raster(self.raster_result, pointer_only=True)

    def update_pixel_inspector(self, ctx, info, col, row, point, value, label):
        import numpy as np
        result = self.raster_result
        if self.raster_context is not ctx or not result:
            return
        stats, hist = result["raster_stats"], result["histogram"]
        counts, edges = hist["counts"], hist["edges"]
        shown = "NoData" if np.ma.is_masked(value) else str(value)
        detail, graph = "Percentile / Z: n/a", ""
        if not np.ma.is_masked(value) and np.isfinite(value):
            v = float(value)
            mean, std = stats.get("mean"), stats.get("stddev")
            z = (v-mean)/std if mean is not None and std else None
            if len(counts) and sum(counts):
                i = int(np.searchsorted(edges, v, side="right")-1)
                i = max(0, min(len(counts)-1, i))
                pct = 100*sum(counts[:i])/sum(counts)
                detail = f"Percentile bin lower bound: {pct:.1f}%"
                peak = max(counts)
                graph = "".join("▲" if j == i else "▁▂▃▄▅▆▇█"[min(7,int(7*n/peak))] for j,n in enumerate(counts))
            if z is not None:
                detail += f" | Z {z:+.2f}"
        panel = self.query_one("#pixel-inspector", Static)
        panel.update(f"PIXEL INSPECTOR | {label}\nValue: {shown}\nCol {col} | Row {row} | Band {info['band']}\nX {point[0]:.7g} Y {point[1]:.7g}\n{info['crs']} | {info['dtype']}\n{detail}\n{graph}\nMean {stats.get('mean')}\nStd {stats.get('stddev')}\nSampled viewport statistics")
        panel.display = True

    async def read_inspector_pixels(self, ctx, path):
        # One outstanding read per raster; latest mouse position wins.
        import numpy as np
        def read_block(band, col, row):
            import rasterio
            from rasterio.windows import Window
            with rasterio.open(path) as src:
                bh, bw = src.block_shapes[band-1]
                x, y = col//bw*bw, row//bh*bh
                if bh*bw*np.dtype(src.dtypes[band-1]).itemsize > 32*1024**2:
                    return col, row, src.read(band, window=Window(col,row,1,1), masked=True)
                return x, y, src.read(band, window=Window(x,y,min(bw,src.width-x),min(bh,src.height-y)), masked=True)
        try:
            while self.raster_context is ctx and ctx.get("_pixel_pending"):
                info, col, row, point = ctx.pop("_pixel_pending")
                cached = ctx.get("_pixel_block")
                if cached is None or cached[0] != info["band"] or not (cached[1]<=col<cached[1]+cached[3].shape[1] and cached[2]<=row<cached[2]+cached[3].shape[0]):
                    x,y,arr = await asyncio.to_thread(read_block, info["band"], col, row)
                    cached = ctx["_pixel_block"] = (info["band"],x,y,arr)
                if self.raster_context is ctx and ctx.get("pointer") == point and self.raster_result["raster_info"] is info:
                    self.update_pixel_inspector(ctx, info, col, row, point, cached[3][row-cached[2],col-cached[1]], "Original")
        except Exception:
            # Keep the explicitly labelled sampled value on read failure.
            pass
        finally:
            ctx["_pixel_running"] = False

    def clear_aoi_pointer(self):
        if self.raster_context and self.raster_result:
            self.raster_context.pop("hover", None)
            self.raster_context.pop("pointer", None)
            self.query_one("#map-pointer", Static).update("")
            self.query_one("#pixel-inspector", Static).display = False
            self.raster_context.pop("_pixel_pending", None)

    async def recenter_3d_pixel(self, ctx, result, x, y):
        from .maplibre_view import pick_location
        from rasterio.warp import transform
        from affine import Affine
        import asyncio
        revision = ctx.get("_terrain_revision",0)
        try:
            point = await asyncio.to_thread(pick_location, x, y)
            if (point is None or not self.terrain_visible() or self.raster_context is not ctx
                    or self.raster_result is not result or ctx.get("_terrain_revision",0) != revision):
                return
            info = result["raster_info"]
            xs, ys = transform("EPSG:4326", info["crs"], [point[0]], [point[1]])
            px, py = (~Affine(*info["transform"])) * (xs[0], ys[0])
            h, w = result["pixels"].shape
            col = int(px*w/info["window"][2])
            row = int(py*h/info["window"][3])
            if 0 <= px < info["window"][2] and 0 <= py < info["window"][3]:
                self.inspect_raster_pixel(col, row, native=True)
            ctx.pop("terrain_fit", None)
            ctx["globe_center"] = tuple(point)
            self.request_terrain(ctx, result)
        except Exception as exc:
            self.notify(f"3D pixel selection failed: {exc}", severity="warning")

    def inspect_native_pixel(self, widget, x, y):
        if not self.raster_result or not widget.content_size.width or not widget.content_size.height:
            return
        ctx = self.raster_context
        if ctx and ctx.get("terrain_mode") == "3D" and not ctx.get("drawing"):
            self.run_worker(self.recenter_3d_pixel(ctx, self.raster_result,
                (x+.5)/widget.content_size.width, (y+.5)/widget.content_size.height),
                group="map-navigation", exclusive=True)
            return
        if ctx and ctx.get("drawing") and len(ctx.get("aoi", [])) >= 3:
            from affine import Affine
            info = self.raster_result["raster_info"]
            px,py = (~Affine(*info["transform"])) * ctx["aoi"][0]
            if abs(px*widget.content_size.width/info["window"][2]-x-.5)<=1 and abs(py*widget.content_size.height/info["window"][3]-y-.5)<=1:
                self.finish_aoi()
                return
        h,w = self.raster_result["pixels"].shape
        col = int((x+.5)*w/widget.content_size.width)
        row = int((y+.5)*h/widget.content_size.height)
        self.inspect_raster_pixel(col, row, native=True)

    def inspect_raster_pixel(self, x, y, native=False):
        """GeoKit-style sampled value/coordinate inspection, no remote request."""
        result = self.raster_result
        if not result:
            return
        pixels = result["pixels"]
        row, col = (int(y) if native else (int(y)-1)*2), int(x)
        if not (0 <= row < pixels.shape[0] and 0 <= col < pixels.shape[1]):
            return
        ctx = self.raster_context
        if ctx and ctx.get("drawing"):
            from affine import Affine
            info = result["raster_info"]
            transform = Affine(*info["transform"])
            point = transform * ((col+.5)*info["window"][2]/pixels.shape[1], (row+.5)*info["window"][3]/pixels.shape[0])
            ctx.setdefault("aoi", []).append(point)
            if len(ctx["aoi"]) >= 3:
                self.query_one("#aoi-wkt", Input).value = to_wkt(ctx["aoi"], info["crs"])
            self.query_one("#aoi-status", Static).update(f"{len(ctx['aoi'])} vertices | {point[0]:.6g}, {point[1]:.6g}")
            self._render_inline_raster(result)
            return
        value = pixels[row, col]
        bounds = result["raster_info"]["bounds"]
        geo_x = bounds[0] + (col+.5) / pixels.shape[1] * (bounds[2]-bounds[0])
        geo_y = bounds[3] - (row+.5) / pixels.shape[0] * (bounds[3]-bounds[1])
        import numpy as np
        sampled = "NoData" if np.ma.is_masked(value) else f"{float(value):.7g}"
        self.query_one("#raster-pixel", Static).update(
            f"Pixel ({col}, {row}): {sampled} | {geo_x:.6g}, {geo_y:.6g} ({result['raster_info']['crs']})")

    async def _load_inline_raster(self):
        ctx = self.raster_context
        if not ctx:
            return
        self.raster_generation += 1
        generation = self.raster_generation
        self.query_one("#map-pointer", Static).update("Loading raster…")
        self.query_one("#raster-status", Static).update("Downloading full original to temporary disk…" if ctx.get("full") else "Reading requested raster blocks from S3…")
        self.log_event("RasterPreview", "started", scope=ctx["bucket"] + "/" + ctx["key"],
                       band=ctx["band"], zoom=ctx["zoom"])
        try:
            fetched = 0
            if ctx["cache"].scene is None:
                if self.raster_load_token is not None:
                    self.raster_load_token.set()
                token = Event()
                self.raster_load_token = token
                self.active_operations.add(token)
                self.query_one("#stop-operations", Button).disabled = False
                try:
                    if ctx.get("full"):
                        import tempfile
                        ctx["cache"].local_directory = tempfile.TemporaryDirectory(prefix="ptui-full-")
                        local_path = str(Path(ctx["cache"].local_directory.name) / "original.tif")
                        scene, fetched = await load_isolated(ctx.get("source_cloud", self.cloud), ctx["bucket"], ctx["key"], token, local_path)
                    else:
                        try:
                            scene, fetched = await load_isolated(ctx.get("source_cloud", self.cloud), ctx["bucket"], ctx["key"], token)
                        except OperationStopped:
                            raise
                        except Exception as exc:
                            record_exception("S3", "Preparing local raster cache; trying bounded range preview", exc)
                            scene, fetched = None, 0
                    if token.is_set() or ctx is not self.raster_context or generation != self.raster_generation:
                        return
                    ctx["cache"].scene = scene
                finally:
                    if self.raster_load_token is token:
                        self.raster_load_token = None
                    self.active_operations.discard(token)
                    self.query_one("#stop-operations", Button).disabled = not self.active_operations
            result = await self.cancellable_call(
                raster_preview, ctx.get("source_cloud", self.cloud), ctx["bucket"], ctx["key"],
                max(8, self.query_one("#raster-map-pane").content_size.width),
                max(8, self.query_one("#raster-map-pane").content_size.height * 2),
                band=ctx["band"], zoom=ctx["zoom"], center=tuple(ctx["center"]),
                colormap=ctx["colormap"], stretch=ctx["stretch"],
                native=ctx.get("renderer", "classic") != "classic", cache=ctx["cache"])
            if fetched:
                result["bytes_fetched"] = fetched
                result["cache_hit"] = False
        except OperationStopped:
            if generation == self.raster_generation:
                self.query_one("#map-pointer", Static).update("Raster operation stopped")
                self.query_one("#raster-status", Static).update("Raster operation stopped.")
                self.log_event("RasterPreview", "stopped")
            return
        except Exception as exc:
            message = record_exception("S3", "Loading raster preview", exc)
            if generation == self.raster_generation:
                self.query_one("#raster-status", Static).update(message)
                self.query_one("#map-pointer", Static).update(f"Raster failed: {type(exc).__name__} · {message[:110]}")
                self.log_event("RasterPreview", "failed", error_type=type(exc).__name__,
                               error_code=getattr(exc, "code", ""))
            return
        if generation != self.raster_generation or ctx is not self.raster_context:
            return
        try:
            self._render_inline_raster(result)
        except Exception as exc:
            message = record_exception("S3", "Presenting raster image", exc)
            self.query_one("#map-pointer", Static).update(f"Raster display failed: {type(exc).__name__} · {message[:100]}")
            return
        self.call_after_refresh(self._refit_cached_raster, ctx, result)
        self.log_event("RasterPreview", "succeeded", scope=ctx["bucket"] + "/" + ctx["key"],
                       band=ctx["band"], zoom=ctx["zoom"], bytes_fetched=result["bytes_fetched"])

    def finish_aoi(self):
        ctx = self.raster_context
        if len(set(ctx.get("aoi", []))) < 3:
            self.notify("Select at least three distinct vertices.", severity="warning")
            return False
        ctx["drawing"] = False
        ctx.pop("hover", None)
        for button in self.query("#raster-aoi-draw").results(Button):
            button.label = "Draw AOI"
        self.query_one("#aoi-wkt", Input).value = to_wkt(ctx["aoi"], self.raster_result["raster_info"]["crs"])
        self.query_one("#aoi-status", Static).update(f"{len(ctx['aoi'])} vertices | Closed polygon; drag vertices to edit.")
        self._render_inline_raster(self.raster_result)
        return True

    async def refresh_terrain(self, ctx, result, revision, submitted_at):
        if (not self.terrain_visible() or self.raster_context is not ctx or self.raster_result is not result
                or ctx.get("_terrain_revision") != revision or not ctx.get("dem_path")):
            return
        from .terrain import load_dem, terrain_metrics, elevation_range
        from .terrain_camera import zoom_offset
        import numpy as np
        path = ctx["dem_path"]
        provider = ctx.get("dem_provider", "Auto" if path.startswith("public:") else "Local GeoTIFF")
        resolution = ctx.get("dem_resolution","Adaptive")
        mode, surface, pitch, azimuth, height = tuple(ctx.get(k,d) for k,d in (
            ("terrain_mode","2D"),("terrain_surface","Elevation"),("terrain_pitch",45),
            ("terrain_azimuth",30),("terrain_height",2)))
        reference = ctx.get("terrain_reference", "earth")
        public = provider in ("Auto","Terrarium")
        fit = ctx.get("terrain_fit", False)
        offset, center = ctx.get("maplibre_zoom_offset",0), ctx.get("globe_center")
        opacity = ctx.get("opacity",65)/100 if ctx.get("layer_visible",True) else 0
        palette, stretch = ctx["colormap"], ctx["stretch"]
        vectors = dict(ctx.get("vector_layers", {}))
        preview = mode == "3D" and bool(ctx.get("_terrain_navigation_active"))
        viewport = self._geokit_viewport()
        ctx["_terrain_viewport_requested"] = viewport

        def build():
            info = result["raster_info"]
            shape = result["pixels"].shape
            # A DEM grid is needed only for a computed colour layer or 2D
            # analysis. It is never used for 3D displacement: MapLibre loads
            # geographically visible native DEM tiles at its actual camera zoom.
            dem = None
            source = "Terrarium (mixed-resolution, cached)" if public else provider
            if mode != "3D" or surface != "Raster":
                if mode == "3D":
                    width, h = viewport
                    scale = min(1., 768/max(width,h,1))
                    shape = (max(2,round(h*scale)), max(2,round(width*scale)))
                cache_key = (id(result), provider, path, resolution, shape)
                cached = ctx.get("_dem_cache")
                if cached is not None and cached[0] == cache_key:
                    dem, source = cached[1:]
                else:
                    if public:
                        dem, source = public_dem(info, shape, resolution)
                    else:
                        dem = load_dem(path, info, shape)
                    ctx["_dem_cache"] = (cache_key, dem, source)
            if mode == "3D":
                from .maplibre_view import render
                texture_key = (id(result), id(result["pixels"]), surface, palette, stretch,
                               None if surface == "Raster" else (provider,path,resolution,shape))
                cached_texture = ctx.get("_terrain_texture")
                if cached_texture is not None and cached_texture[0] == texture_key:
                    pixels, colors = cached_texture[1:]
                else:
                    if surface == "Raster":
                        pixels = result["pixels"]
                        colors = pixel_image(pixels, palette, stretch)
                    else:
                        slope, aspect, shade, _, _ = terrain_metrics(dem, info)
                        pixels = np.ma.masked_invalid({"Elevation":dem,"Slope":slope,"Aspect":aspect,"Hillshade":shade}[surface])
                        colors = pixel_image(pixels, "viridis", 0)
                    ctx["_terrain_texture"] = (texture_key,pixels,colors)
                image = render(info, pixels, colors, reference, pitch, azimuth, opacity,
                               offset, center, viewport, vectors, exaggeration=height,
                               dem_path=None if public else path, resolution=resolution, fit=fit, preview=preview)
                return image, None, None, "Terrarium (mixed-resolution, cached)" if public else provider
            lo, hi, coverage = elevation_range(dem)
            slope, aspect, shade, _, _ = terrain_metrics(dem, info)
            if surface == "Raster":
                image = pixel_image(result["pixels"], palette, stretch).convert("RGB")
            else:
                data = {"Elevation":dem,"Slope":slope,"Aspect":aspect,"Hillshade":shade}[surface]
                image = pixel_image(np.ma.masked_invalid(data), "viridis", 0).convert("RGB")
            source += f" | working grid {shape[1]}×{shape[0]} | DEM coverage {coverage:.0%}"
            return image, lo, hi, source

        try:
            image, lo, hi, source = await asyncio.to_thread(build)
        except Exception as exc:
            if self.terrain_visible() and self.raster_context is ctx and ctx.get("_terrain_revision") == revision and ctx.get("dem_path") == path:
                self.query_one("#terrain-status", Static).update("Terrain failed: " + record_exception("S3", "Rendering terrain", exc))
                self.query_one("#map-pointer", Static).update("Terrain failed · Panels › Terrain / DEM")
            return
        first_frame_ms = (time.perf_counter()-submitted_at)*1000
        def current():
            return (self.terrain_visible() and self.raster_context is ctx and self.raster_result is result
                    and ctx.get("_terrain_revision") == revision and ctx.get("dem_path") == path
                    and ctx.get("renderer","classic") != "classic"
                    and ctx.get("maplibre_zoom_offset",0) == offset and ctx.get("globe_center") == center)

        def present(image, preview=False):
            if mode == "3D":
                camera = image.info["terrain_camera"]
                ctx["_terrain_camera"] = camera
                ctx["_terrain_presented_revision"] = revision
                if preview:
                    ctx["_terrain_result"],ctx["_terrain_image"] = result,image
                    self._present_terrain_frame(ctx, image)
                    return
                self.query_one("#terrain-zoom-percent", PercentSlider).value = f"{camera['percent']:.2f}"
                if not camera["terrain"]:
                    relief = "Globe overview — zoom in for relief"
                elif camera["dem_error"]:
                    relief = "Some DEM tiles failed — relief may be incomplete"
                elif not camera["ready"]:
                    relief = "DEM loading — relief may be incomplete"
                else:
                    relief = "Native DEM terrain"
                    # A custom DEM can contain nodata encoded as flat zero:
                    # don't report those values as measured elevation.
                    if public and camera["elevation"] is not None:
                        relief += f" | camera target ~{camera['elevation']:.0f} m"
                status = (f"MapLibre | {reference} | {camera['projection']} | {camera['percent']:.1f}% zoom "
                          f"(z{camera['zoom']:.1f}) | {source} | {surface} | {relief} "
                          f"| pitch {camera['pitch']:.0f}° | height {height}×")
                if not public:
                    status += " | outside DEM coverage flat"
                if surface != "Raster":
                    status += " | colour layer: overview grid"
                status += f" | {'preview' if image.info.get('map_preview') else 'full frame'} ready {first_frame_ms:.0f} ms"
            else:
                ctx.pop("_terrain_camera",None)
                status = f"{source} | 2D | {surface} | DEM {lo:.1f}–{hi:.1f} m"
            ctx["_terrain_result"],ctx["_terrain_image"] = result,image
            if ctx.get("_terrain_status_text") != status:
                self.query_one("#terrain-status", Static).update(status)
                self.query_one("#map-pointer", Static).update(f"Terrain · {'preview' if image.info.get('map_preview') else 'full'} · {first_frame_ms:.0f} ms · {camera['percent']:.1f}% · {relief}" if mode == "3D" else "Terrain · 2D")
                ctx["_terrain_status_text"] = status
            self._present_terrain_frame(ctx, image)
        if not current():
            if (mode == "3D" and self.terrain_visible() and self.raster_context is ctx
                    and self.raster_result is result and ctx.get("dem_path") == path
                    and (ctx.get("_terrain_navigation_active") or (preview
                         and ctx.get("maplibre_zoom_offset",0) == offset and ctx.get("globe_center") == center))
                    and ctx.get("terrain_mode") == "3D"
                    and ctx.get("renderer","classic") != "classic"
                    and ctx.get("terrain_surface","Elevation") == surface
                    and ctx.get("colormap") == palette and ctx.get("stretch") == stretch
                    and ctx.get("terrain_reference","earth") == reference
                    and ctx.get("dem_resolution","Adaptive") == resolution
                    and ctx.get("terrain_pitch",45) == pitch and ctx.get("terrain_azimuth",30) == azimuth
                    and ctx.get("terrain_height",2) == height
                    and (ctx.get("opacity",65)/100 if ctx.get("layer_visible",True) else 0) == opacity
                    and revision > ctx.get("_terrain_presented_revision",0)):
                present(image, preview=True)
            return
        if mode == "3D":
            camera = image.info["terrain_camera"]
            if fit:
                ctx.pop("terrain_fit", None)
                ctx["maplibre_zoom_offset"] = offset = zoom_offset(camera["percent"])
            ctx["globe_center"] = center = tuple(camera["center"])
        present(image)
        ctx["_terrain_needs_refresh"] = preview
        if preview:
            # The idle timer promotes this exact camera; don't refine tiles
            # or mark a moving preview as the final frame.
            return
        ctx["_terrain_navigation_active"] = False
        # Refine in a separate worker; sleeping here would stall the latest-
        # request pump and force input to wait for network tiles.
        async def refine(camera):
            from .maplibre_view import refresh_capture
            for delay in (.25, .6, 1.3, 2.5, 4., 6.):
                if camera["settled"] or not current():
                    break
                await asyncio.sleep(delay)
                if not current():
                    break
                try:
                    newer = await asyncio.to_thread(refresh_capture, camera["frame_id"])
                except Exception:
                    break
                if newer is None or not current():
                    break
                camera = newer.info["terrain_camera"]
                present(newer)
        if mode == "3D" and not camera["settled"]:
            self.run_worker(refine(camera),group="terrain-refine",exclusive=True,exit_on_error=False)



    async def raster_action(self, control):
        ctx = self.raster_context
        if control == "raster-close":
            self.close_raster()
            return
        if not ctx or not self.raster_result:
            return
        if control == "raster-opacity-slider":
            ctx["opacity"] = int(self.query_one("#raster-opacity-slider", PercentSlider).value)
            self._render_inline_raster(self.raster_result)
            if ctx.get("terrain_mode") == "3D" and ctx.get("dem_path"):
                self.request_terrain(ctx, self.raster_result)
            return
        if control == "raster-zoom-percent":
            if ctx.get("renderer", "classic") == "classic":
                self.notify("3D requires native graphics.", severity="warning")
                return
            try:
                percent = float(self.query_one("#terrain-zoom-percent", PercentSlider).value.strip().rstrip("%"))
                if not 1 <= percent <= 100:
                    raise ValueError()
            except ValueError:
                self.notify("Enter a zoom percentage from 1 to 100.", severity="warning")
                return
            ctx["terrain_reference"] = str(self.query_one("#terrain-reference", Select).value)
            if not ctx.get("dem_path"):
                ctx["dem_path"] = "public:Auto"
                ctx["dem_provider"] = "Auto"
            ctx["terrain_mode"] = "3D"
            ctx["terrain_surface"] = "Raster"
            ctx["dem_resolution"] = str(self.query_one("#terrain-resolution", Select).value)
            ctx.pop("terrain_fit", None)
            ctx["maplibre_zoom_offset"] = (percent-100)/10
            self.request_terrain(ctx, self.raster_result, navigation=True)
            return
        if ctx.get("terrain_mode") == "3D" and control in ("raster-zoom-in","raster-zoom-out","raster-fit"):
            offset = ctx.get("maplibre_zoom_offset",0)
            if control == "raster-fit":
                ctx["terrain_fit"] = True
                ctx.pop("globe_center",None)
            else:
                ctx.pop("terrain_fit", None)
                ctx["maplibre_zoom_offset"] = max(-9.9,min(0,offset+(1 if control == "raster-zoom-in" else -1)))
            self.request_terrain(ctx, self.raster_result, navigation=control != "raster-fit")
            return
        if control.startswith("raster-pan-"):
            direction = control.removeprefix("raster-pan-")
            offsets = {"left": (0.8, 0), "right": (-0.8, 0),
                       "up": (0, 0.8), "down": (0, -0.8)}
            if direction not in offsets:
                return
            widget = next((w for w in self.query("#native-kitty, #native-sixel, #raster-image") if w.display), None)
            if widget is not None:
                width, height = widget.content_size
                dx, dy = offsets[direction]
                await self.map_drag(widget, dx*width, dy*height)
            return
        if control.startswith("raster-terrain-"):
            if ctx.get("renderer", "classic") == "classic":
                self.notify("Terrain requires native graphics.")
                return
            action = control.removeprefix("raster-terrain-")
            if action in ("load", "mode", "reference"):
                ctx["terrain_reference"] = str(self.query_one("#terrain-reference", Select).value)
            if action == "reference":
                if not ctx.get("dem_path"):
                    ctx["dem_path"] = "public:Auto"
                    ctx["dem_provider"] = "Auto"
                ctx["terrain_fit"] = True
                ctx.pop("globe_center",None)
                ctx["terrain_mode"] = "3D"
                ctx["terrain_surface"] = "Raster"
                ctx["terrain_pitch"] = 70
            if action == "load" or (action == "mode" and not ctx.get("dem_path")):
                provider = str(self.query_one("#terrain-provider", Select).value)
                raw = self.query_one("#terrain-path", Input).value.strip()
                if provider in ("Auto","Terrarium"):
                    path = "public:" + provider
                elif provider == "Custom S3 DEM":
                    if not raw.startswith("s3://"):
                        self.notify("Enter an S3 URI; GDAL AWS credentials must be configured.", severity="warning")
                        return
                    path = raw
                else:
                    local = Path(raw).expanduser()
                    if not local.is_file():
                        self.notify(CATALOG[provider], severity="warning")
                        return
                    path = str(local)
                ctx["dem_path"] = path
                ctx["dem_provider"] = provider
                ctx["dem_resolution"] = str(self.query_one("#terrain-resolution", Select).value)
                if action == "mode":
                    ctx["terrain_mode"] = "3D"
                    ctx["terrain_surface"] = "Raster"
                    ctx["terrain_fit"] = True
            elif not ctx.get("dem_path"):
                self.notify("Load a DEM first.")
                return
            elif action == "mode":
                ctx["terrain_mode"] = "3D" if ctx.get("terrain_mode","2D") == "2D" else "2D"
                if ctx["terrain_mode"] == "3D":
                    ctx["terrain_fit"] = True
            elif action == "surface":
                surfaces = ["Elevation","Slope","Aspect","Hillshade","Raster","Off"]
                ctx["terrain_surface"] = surfaces[(surfaces.index(ctx.get("terrain_surface","Elevation"))+1)%len(surfaces)]
            elif action == "rotate":
                ctx["terrain_azimuth"] = (ctx.get("terrain_azimuth",30)+30)%360
            elif action == "pitch":
                ctx["terrain_pitch"] = {45:60,60:75,75:30,30:45}.get(ctx.get("terrain_pitch",45),45)
            elif action == "home":
                ctx.pop("terrain_fit", None)
                ctx["maplibre_zoom_offset"] = -9.9
                ctx.pop("globe_center",None)
                ctx["terrain_azimuth"] = 30
                ctx["terrain_pitch"] = 45
            elif action == "height":
                ctx["terrain_height"] = {1:2,2:4,4:8,8:1}.get(ctx.get("terrain_height",2),1)
            if ctx.get("terrain_surface") == "Off":
                self.pause_terrain_rendering()
                ctx.pop("_terrain_result",None)
                ctx.pop("_terrain_camera",None)
                ctx.pop("dem_path",None)
                ctx.pop("terrain_surface",None)
                ctx.pop("terrain_mode",None)
                self.query_one("#terrain-status", Static).update("Terrain off")
                self._render_inline_raster(self.raster_result,pointer_only=True)
                return
            self.query_one("#terrain-status", Static).update("Rendering terrain…")
            self.request_terrain(ctx, self.raster_result, navigation=action in ("rotate","pitch","height","home") and ctx.get("terrain_mode") == "3D")
            return
        if control in ("raster-threshold-apply", "raster-threshold-reset", "raster-stack-toggle"):
            import math
            if ctx.get("renderer", "classic") == "classic":
                self.notify("Filtering and stacking require native graphics.")
                return
            if control == "raster-threshold-apply":
                try:
                    value = float(self.query_one("#raster-threshold-value", Input).value)
                    if not math.isfinite(value):
                        raise ValueError()
                except ValueError:
                    self.notify("Enter a finite numerical threshold.", severity="warning")
                    return
                ctx["threshold"] = value
            elif control == "raster-threshold-reset":
                ctx.pop("threshold", None)
                self.query_one("#threshold-status", Static).update("Threshold disabled")
                self.query_one("#raster-threshold-value", Input).value = ""
            else:
                ctx["raster_top"] = not ctx.get("raster_top", False)
                self.query_one("#raster-stack-toggle", Button).label = "Raster: foreground" if ctx["raster_top"] else "Raster: background"
            self._render_inline_raster(self.raster_result, pointer_only=True)
            return
        if control.startswith("raster-provider-"):
            from .xyz import PROVIDERS
            from datetime import date, timedelta, timezone, datetime
            provider = control.removeprefix("raster-provider-")
            if provider not in PROVIDERS:
                return
            if ctx.get("renderer", "classic") == "classic":
                self.notify("Basemaps require native Kitty or Sixel graphics.")
                return
            imagery_date = ""
            if provider in ("modis", "viirs"):
                raw = self.query_one("#xyz-date", Input).value.strip()
                try:
                    imagery_date = date.fromisoformat(raw).isoformat() if raw else (datetime.now(timezone.utc).date()-timedelta(days=2)).isoformat()
                except ValueError:
                    self.notify("Use YYYY-MM-DD for imagery date.", severity="warning")
                    return
            ctx["xyz_provider"], ctx["xyz_date"] = provider, imagery_date
            ctx["osm"] = True
            ctx.pop("_osm_result", None)
            ctx.setdefault("opacity", 65)
            self.query_one("#raster-osm-toggle", Checkbox).value = True
            self.query_one("#layer-status", Static).update("Loading " + PROVIDERS[provider][0] + "…")
            self._render_inline_raster(self.raster_result)
            return
        if control in ("raster-osm-toggle", "raster-layer-toggle", "raster-opacity-down", "raster-opacity-up"):
            from .xyz import PROVIDERS
            if ctx.get("renderer", "classic") == "classic":
                self.notify("XYZ layers require native Kitty or Sixel graphics.")
                return
            if control == "raster-osm-toggle":
                ctx["osm"] = self.query_one("#raster-osm-toggle", Checkbox).value
                if ctx["osm"] and "opacity" not in ctx:
                    ctx["opacity"] = 65
            elif control == "raster-layer-toggle":
                ctx["layer_visible"] = self.query_one("#raster-layer-toggle", Checkbox).value
            else:
                ctx["opacity"] = max(0,min(100,ctx.get("opacity",65 if ctx.get("terrain_mode") == "3D" else 100)+(10 if control.endswith("up") else -10)))
            self.query_one("#layer-status", Static).update((PROVIDERS[ctx.get("xyz_provider","osm")][3] if ctx.get("_osm_result") is self.raster_result and ctx.get("osm") else "Loading basemap…" if ctx.get("osm") else "Basemap off") + " | Raster " + str(ctx.get("opacity",100)) + "%")
            self._render_inline_raster(self.raster_result)
            if ctx.get("dem_path") and ctx.get("terrain_mode") == "3D":
                self.request_terrain(ctx, self.raster_result)
            return
        if control == "raster-download-original":
            bucket, key = ctx["bucket"], ctx["key"]
            async def confirmed(result):
                if result:
                    _, destination = result
                    await self.resource_operation("GetObject", bucket + "/" + key,
                        lambda: self.cloud.download(bucket, key, destination))
            self.push_screen(TransferDialog("Download", "s3://" + bucket + "/" + key, "./"), confirmed)
            return
        if control == "raster-show-properties":
            self.select_editor("properties")
            return
        if control == "raster-aoi-draw":
            if ctx.get("drawing"):
                self.finish_aoi()
                return
            ctx["aoi"] = []
            self.query_one("#aoi-wkt", Input).value = ""
            ctx["drawing"] = True
            for button in self.query("#raster-aoi-draw").results(Button):
                button.label = "Finish AOI" if ctx["drawing"] else "Draw AOI"
            self._render_inline_raster(self.raster_result)
            self.query_one("#aoi-status", Static).update("Click vertices; wheel to zoom, drag to pan; click first vertex or Finish AOI to close." if ctx["drawing"] else f"{len(ctx.get('aoi', []))} vertices selected")
            return
        if control in ("raster-aoi-undo", "raster-aoi-clear"):
            points = ctx.setdefault("aoi", [])
            if control.endswith("clear"):
                points.clear()
            elif points:
                points.pop()
            self._render_inline_raster(self.raster_result)
            self.query_one("#aoi-wkt", Input).value = to_wkt(points, self.raster_result["raster_info"]["crs"])
            self.query_one("#aoi-status", Static).update(f"{len(points)} vertices selected")
            return
        if control == "raster-aoi-wkt":
            try:
                ctx["aoi"] = from_wkt(self.query_one("#aoi-wkt", Input).value, self.raster_result["raster_info"]["crs"])
                self._render_inline_raster(self.raster_result)
                self.query_one("#aoi-status", Static).update(f"{len(ctx['aoi'])} vertices imported")
            except Exception as exc:
                self.notify("Invalid WKT or coordinate transformation", severity="warning")
            return
        if control == "raster-aoi-export":
            target = self.query_one("#aoi-output", Input).value.strip()
            if not self.finish_aoi():
                return
            if not target:
                target = str(Path.home() / (Path(ctx["key"]).stem + "_aoi.tif"))
                self.query_one("#aoi-output", Input).value = target
            path = Path(target).expanduser()
            if path.exists() and path.suffix.lower() in (".tif", ".tiff"):
                index = 1
                candidate = path
                while candidate.exists():
                    candidate = path.with_name(f"{path.stem}_{index}{path.suffix}")
                    index += 1
                target = str(candidate)
                self.query_one("#aoi-output", Input).value = target
            self.log_event("AOIExport", "started", bands="all", destination=target)
            try:
                result = await self.cancellable_call(export_aoi, ctx.get("source_cloud", self.cloud), ctx["bucket"], ctx["key"], None, list(ctx["aoi"]), target, self.query_one("#aoi-crs", Input).value.strip() or None, self.query_one("#aoi-resampling", Input).value.strip(), local_source=ctx["cache"].scene[1] if ctx.get("stac_local") else None)
                self.query_one("#aoi-status", Static).update(f"Exported {result['width']} × {result['height']} pixels | {result['bands']} bands | {target}")
                self.log_event("AOIExport", "succeeded", **result)
            except Exception as exc:
                self.notify(str(exc) if isinstance(exc, (ValueError, OSError)) else "AOI export failed", severity="warning")
                self.log_event("AOIExport", "failed", error_type=type(exc).__name__)
            return
        if control == "raster-renderer":
            if ctx.get("drawing"):
                self.notify("Finish AOI drawing before switching renderer.")
                return
            supported = native_backend()
            if supported == "classic":
                self.notify("Native graphics unavailable in this terminal. Start tui-platform --graphics before connecting.", severity="warning")
                return
            ctx["renderer"] = supported if ctx.get("renderer", "classic") == "classic" else "classic"
            if ctx["renderer"] == "classic":
                self.pause_terrain_rendering()
            await self._load_inline_raster()
            return
        if ctx.get("drawing") and control.startswith("raster-band"):
            return
        info = self.raster_result["raster_info"]
        if control == "raster-zoom-in":
            ctx["zoom"] = min(64.0, ctx["zoom"]*2)
        elif control == "raster-zoom-out":
            ctx["zoom"] = max(1.0, ctx["zoom"]/2)
        elif control == "raster-fit":
            ctx["zoom"], ctx["center"] = 1.0, [0.5, 0.5]
        elif control.startswith("raster-pan-"):
            amount_x = .25 * info["window"][2] / info["width"]
            amount_y = .25 * info["window"][3] / info["height"]
            dx, dy = {"raster-pan-left": (-amount_x,0),
                      "raster-pan-right": (amount_x,0),
                      "raster-pan-up": (0,-amount_y),
                      "raster-pan-down": (0,amount_y)}[control]
            ctx["center"] = [max(0.,min(1.,ctx["center"][0]+dx)),
                             max(0.,min(1.,ctx["center"][1]+dy))]
        elif control == "raster-band-prev":
            ctx["band"] = max(1, ctx["band"]-1)
        elif control == "raster-band-next":
            ctx["band"] = min(info["bands"], ctx["band"]+1)
        elif control in ("raster-palette-prev", "raster-palette-next"):
            idx = PALETTE_NAMES.index(ctx["colormap"])
            direction = 1 if control == "raster-palette-next" else -1
            ctx["colormap"] = PALETTE_NAMES[(idx+direction) % len(PALETTE_NAMES)]
        elif control in ("raster-stretch-down", "raster-stretch-up"):
            change = 1 if control == "raster-stretch-up" else -1
            ctx["stretch"] = max(0, min(10, ctx["stretch"]+change))
        else:
            return
        if "palette" in control or "stretch" in control:
            # Recolor cached sampled pixels locally, without another S3 request.
            result = self.raster_result
            palette, stretch = ctx["colormap"], ctx["stretch"]
            rendered, legend, stats = await asyncio.to_thread(render_raster,
                result["pixels"], palette, stretch,
                native=ctx.get("renderer", "classic") != "classic")
            if self.raster_context is not ctx or self.raster_result is not result or (ctx["colormap"],ctx["stretch"]) != (palette,stretch):
                return
            self.raster_result.update(raster=rendered, legend=legend)
            stats.update({key:self.raster_result["raster_stats"][key]
                          for key in ("mean","median","stddev")})
            self.raster_result["raster_stats"] = stats
            self._render_inline_raster(self.raster_result)
            if ctx.get("terrain_mode") == "3D" and ctx.get("dem_path"):
                self.request_terrain(ctx, self.raster_result)
        else:
            await self._load_inline_raster()

    async def add_vector_overlay(self, bucket, key):
        import tempfile
        from .vector_data import read_vector
        ctx, result = self.raster_context, self.raster_result
        size = self.selected.get("size")
        if not isinstance(size, int) or size > 64*1024*1024:
            self.notify("Vector preview requires a known file size of at most 64 MiB.", severity="warning")
            return
        if ctx.get("renderer") == "classic":
            self.notify("Vector map layers require native graphics.", severity="warning")
            return
        def load():
            with tempfile.TemporaryDirectory() as directory:
                destination = str(Path(directory) / Path(key).name)
                self.cloud.download(bucket, key, destination)
                return read_vector(destination)
        try:
            data = await self.cancellable_call(load)
            if self.raster_context is not ctx or self.raster_result is not result:
                return
            ctx.setdefault("vector_layers", {})[bucket+"/"+key] = data
            if not ctx.get("dem_path"):
                ctx["dem_path"] = "public:Auto"
                ctx["dem_provider"] = "Auto"
            if ctx.get("terrain_mode") != "3D":
                ctx["terrain_fit"] = True
            ctx["terrain_mode"] = "3D"
            ctx["terrain_surface"] = "Raster"
            self.notify(f"Added {Path(key).name}: {len(data['features']):,} features")
            self.request_terrain(ctx, result)
        except Exception as exc:
            self.notify(f"Vector layer: {exc}", severity="warning")

    async def open_geokit_raster(self, bucket, key, *, full=False, source=None, directory=None, cloud=None):
        """Shared raster editor entry point for S3 and STAC assets."""
        self.query_one("#aoi-wkt", Input).value = ""
        self.query_one("#aoi-crs", Input).value = ""
        self.query_one("#aoi-output", Input).value = str(Path.home() / (Path(key).stem + "_aoi.tif"))
        for button in self.query("#raster-aoi-draw").results(Button):
            button.label = "Draw AOI"
        self.raster_context = dict(
            bucket=bucket, key=key, band=1, zoom=1.0,
            center=[0.5,0.5], colormap="viridis", stretch=2, renderer=native_backend(), cache=RasterCache(), full=full)
        if source is not None:
            self.raster_context["stac_local"] = True
            self.raster_context["cache"].scene = ("local", source)
            self.raster_context["cache"].local_directory = directory
        if cloud is not None:
            self.raster_context["source_cloud"] = cloud
        self.query_one("#raster-inspector", Vertical).display = True
        self.query_one("#gis-sidebar").display = True
        self.query_one("#details").styles.overflow_y = "hidden"
        self.query_one("#explorer-body").add_class("geokit-open")
        self.query_one("#split-x").display = False
        self.query_one("#s3-explorer-section").display = False
        self.query_one("#map-controller").display = False
        self.query_one("#details-title").display = False
        self.select_editor("raster", show_panel=False)
        self.set_geokit_panel(False, restore_focus=False)
        self.query_one("#metadata", Static).display = False
        self.query_one("#unified-sidebar").styles.width = 44
        self.query_one("#details", VerticalScroll).styles.width = "1fr"
        self.raster_result = None
        await self._load_inline_raster()

    async def preview_file(self, full=False):
        if self.mode != "objects" or not self.selected or self.selected.get("kind") != "object":
            self.notify("Select an S3 object.", severity="warning")
            return
        bucket, key = self.bucket, self.selected["key"]
        if Path(key).suffix.lower() in (".csv", ".parquet", ".geoparquet", ".geojson") and self.raster_context and self.raster_result:
            await self.add_vector_overlay(bucket, key)
            return
        self.close_raster()
        self.preview_target = (bucket, key)
        if Path(key).suffix.lower() in (".tif", ".tiff", ".geotiff"):
            await self.open_geokit_raster(bucket, key, full=full)
            return
        self.query_one("#file-inspector", Vertical).display = True
        self.query_one("#metadata", Static).display = False
        self.query_one("#details-title", Static).update("File preview")
        self.query_one("#unified-sidebar").styles.width = 38
        self.query_one("#details", VerticalScroll).styles.width = "1fr"
        note = self.query_one("#file-preview-note", Static)
        content = self.query_one("#file-preview-content", Static)
        note.update(key + "\nLoading preview…")
        content.update("")
        generation = self.raster_generation
        self.log_event("Preview", "started", scope=bucket + "/" + key)
        try:
            result = await self.cancellable_call(preview, self.cloud, bucket, key, self.selected.get("size"),
                max(16, int(self.size.width*.90)-4), max(16, int(self.size.height*.75)*2-8))
        except Exception as exc:
            self.log_event("Preview", "failed", error_type=type(exc).__name__,
                           error_code=getattr(exc, "code", ""))
            if generation == self.raster_generation:
                note.update(key + "\n" + (str(exc) if isinstance(exc, ValueError) else "Preview failed; see activity log"))
                content.update(self.query_one("#metadata", Static).render())
            return
        if generation != self.raster_generation:
            return
        self.log_event("Preview", "succeeded", scope=bucket + "/" + key)
        note.update(key + "\n" + result["note"])
        content.update(Syntax(result["text"], result["lexer"], theme="monokai", word_wrap=True))


    async def inspect_object(self):
        if self.mode != "objects" or not self.selected or self.selected.get("kind") != "object":
            self.notify("Select an S3 object.", severity="warning")
            return
        bucket, key = self.bucket, self.selected["key"]
        await self.resource_operation("HeadObject", bucket + "/" + key, lambda: self.cloud.object_details(bucket, key))

    async def show_versions(self):
        if self.mode != "objects" or not self.selected or self.selected.get("kind") != "object":
            self.notify("Select an S3 object.", severity="warning")
            return
        bucket, key = self.bucket, self.selected["key"]
        await self.resource_operation("ListObjectVersions", bucket + "/" + key, lambda: {"object": key, "versions": self.cloud.versions(bucket, key), "limit": 100})

    async def action_back(self):
        if self.dismiss_geokit_overlay():
            return
        if self.raster_context and self.terrain_visible():
            self.close_raster()
            return
        if self.mode == "objects":
            if not self.prefix:
                await self.show_buckets()
            else:
                self.prefix = self.prefix.rstrip("/").rpartition("/")[0]
                self.prefix = self.prefix + "/" if self.prefix else ""
                await self.show_objects()
        else:
            await self.show_buckets()

    async def action_retry_bucket(self):
        await self.retry_bucket()

    async def retry_bucket(self):
        if self.mode != "objects" or not self.bucket:
            if not self.use_target():
                return
        self.inventories.pop(self.bucket, None)
        self.log_event("retry-bucket", "requested", scope=self.bucket + "/" + self.prefix)
        await self.show_objects()

    async def action_refresh(self):
        if self.mode == "objects":
            await self.show_objects()
        elif self.mode == "instances":
            await self.show_instances()
        elif self.mode == "identity":
            await self.show_identity()
        else:
            await self.show_buckets()

    async def action_buckets(self):
        await self.show_buckets()

    async def action_identity(self):
        await self.show_identity()

    async def action_instances(self):
        await self.show_instances()

    def _export(self):
        return json.dumps(printable({
            "workspace": "AWS/S3", "profile": self.cloud.profile or "default",
            "region": self.cloud.region or self.cloud.session.region_name,
            "endpoint": self.cloud.endpoint, "authentication_method": getattr(self.cloud, "auth_method", "unknown"), "view": self.mode,
            "bucket": self.bucket, "prefix": self.prefix,
            "rows": self.visible_rows, "details": self.details_data, "observed_capabilities": self.capabilities, "activity_log": self.activity
        }), indent=2, ensure_ascii=False, default=str)

    def _copy(self, text):
        safe = redact(text)
        copy_text(self, safe)
        self.notify("Clipboard request sent to Kitty.")

    def action_copy_view(self):
        self._copy(self._export())

    def action_copy_uri(self):
        if self.mode != "objects" or not self.selected:
            self.notify("Select an S3 folder or object.", severity="warning")
            return
        self._copy("s3://" + self.bucket + "/" + self.selected["key"])

    def action_save_report(self):
        fd, path = tempfile.mkstemp(prefix="support-platform-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(redact(self._export()))
        self.notify("Report saved: " + path)

    def action_groups(self):
        objects = self.mode == "objects"
        selected = objects and bool(self.selected and self.selected.get("kind") == "object")
        log = self.query_one("#activity-log")
        return [
            ("Browse", [
                ("buckets", "Discover buckets", True),
                ("retry-bucket", "Retry known bucket", True),
                ("inspect", "Inspect object metadata", selected),
                ("preview-file", "Preview file", selected),
                ("inspect-prefix", "Inspect folder", True),
                ("versions", "Object versions", selected),
                ("more", "Next page", bool(objects and self.next_token)),
                ("index-bucket", "Index bucket", True),
                ("live-refresh", "Live refresh (invalidate cache)", True),
                ("copy-uri", "Copy S3 URI", selected),
            ]),
            ("Transfer", [
                ("upload", "Upload file", True),
                ("download", "Download file", True),
                ("copy-object", "Copy object", True),
            ]),
            ("View", [
                ("toggle-logs", "Restore panel height" if self.query_one("#bottom-panel").has_class("expanded") else "Expand logs to 50%", True),
                ("hide-logs", "Show logs" if not self.query_one("#bottom-panel").display else "Hide logs", True),
                ("reset-layout", "Reset panel layout", True),
                ("copy-view", "Copy view JSON", True),
                ("copy-logs", "Copy activity logs", True),
                ("save-report", "Save diagnostic report", True),
            ]),
            ("Session", [
                ("identity", "AWS identity", not bool(self.cloud.endpoint)),
                ("instances", "EC2 instances", not bool(self.cloud.endpoint)),
                ("reconnect", "Reconnect", True),
                ("menu", "Switch workspace", True),
            ]),
        ]

    def open_raster_actions(self):
        ctx = self.raster_context
        if not ctx or not self.terrain_visible() or not self.raster_result:
            return
        self._open_geokit_menu(geokit_actions(ctx, self.raster_result["raster_info"]["bands"]), "geokit-actions")

    def open_actions(self, category=None):
        groups = self.action_groups()
        if category:
            groups = [group for group in groups if group[0].lower() == category]
        self.push_screen(ExplorerActions(category.title() + " actions" if category else "All explorer actions", groups), self._action_chosen)

    def action_explorer_actions(self):
        if self.raster_context and self.terrain_visible():
            self.open_raster_actions()
        else:
            self.open_actions()

    async def _action_chosen(self, control):
        if control:
            self.schedule_control(control)

    def schedule_control(self, control):
        # Deduplicate at the shared dispatch boundary, including alternate click paths.
        if control and control != "stop-operations":
            now = time.monotonic()
            presses = getattr(self, "_control_press_times", {})
            if now - presses.get(control, -100.0) < .35:
                return
            presses[control] = now
            self._control_press_times = presses
        if control == "stop-operations":
            self.action_stop_operations()
        elif control == "preview-file" or (control and control.startswith("raster-")):
            self.run_worker(self.dispatch_control(control), group="raster-controls")
        else:
            self.run_worker(self.dispatch_control(control), group="explorer-controls")

    def on_checkbox_changed(self, event: Checkbox.Changed):
        control = event.checkbox.id
        if control not in ("raster-osm-toggle", "raster-layer-toggle"):
            return
        event.stop()
        ctx = self.raster_context
        if not ctx or not self.raster_result:
            return
        key = "osm" if control == "raster-osm-toggle" else "layer_visible"
        if event.value == ctx.get(key, key == "layer_visible"):
            return
        if ctx.get("renderer", "classic") == "classic":
            event.checkbox.value = ctx.get(key, key == "layer_visible")
            self.notify("Layer controls require native graphics.")
            return
        self.run_worker(self.raster_action(control), group="raster-controls")

    async def on_button_pressed(self, event):
        event.stop()
        control = event.button.id
        if control and control.startswith("actions-"):
            self.open_actions(control[8:])
            return
        self.schedule_control(control)

    async def dispatch_control(self, control):
        self.log_event("button", "clicked", button=control)
        if control and control.startswith("geokit-"):
            if not self.raster_context or not self.terrain_visible():
                return
            if control == "geokit-actions":
                self.open_raster_actions()
            elif control == "geokit-panels":
                self._open_geokit_menu(geokit_panels(), "geokit-panels")
            elif control == "geokit-fit":
                self.close_geokit_menu()
                await self.raster_action("raster-fit")
            elif control == "geokit-panel-hide":
                self.set_geokit_panel(False)
            elif control.startswith("geokit-panel-"):
                self.show_geokit_panel(control.removeprefix("geokit-panel-"))
            return
        if control == "layer-tree-reverse":
            await self.raster_action("raster-stack-toggle")
            return
        if control == "stop-operations":
            self.action_stop_operations()
            return
        if control in ("panel-terminal", "panel-logs"):
            self.select_bottom_tab(control == "panel-terminal")
            return
        if control == "panel-expand":
            self.expand_bottom_panel(not self.query_one("#bottom-panel").has_class("expanded"))
            return
        if control == "panel-hide":
            self.hide_bottom_panel()
            return
        if control == "terminal-toggle":
            self.action_terminal()
            return
        if control == "commands":
            self.action_explorer_actions()
            return
        if control in ("editor-raster", "editor-aoi", "editor-properties"):
            self.select_editor(control.removeprefix("editor-"))
            return
        if control and control.startswith("copy-aoi-"):
            ctx = self.raster_context
            if not ctx or not self.raster_result:
                self.notify("Open a raster first.", severity="warning")
                return
            source_crs = self.raster_result["raster_info"]["crs"]
            values = {name: self.query_one("#aoi-" + name, Input).value
                      for name in ("wkt", "crs", "resampling", "output")}
            values["crs"] = values["crs"].strip() or str(source_crs)
            values["source"] = "s3://" + ctx["bucket"] + "/" + ctx["key"]
            if control == "copy-aoi-all":
                self._copy(json.dumps({"s3_uri": values["source"], "endpoint": self.cloud.endpoint,
                    "region": self.cloud.region, "profile": self.cloud.profile,
                    "aoi_wkt": values["wkt"], "aoi_crs": "EPSG:4326",
                    "source_crs": str(source_crs), "output_crs": values["crs"],
                    "resampling": values["resampling"], "output_path": values["output"],
                    "bands": "all"}, indent=2))
            else:
                self._copy(values[control.removeprefix("copy-aoi-")])
            return
        if control == "preview-full":
            await self.preview_file(full=True)
            return
        if control == "preview-close":
            self.close_raster()
            return
        if control and control.startswith("raster-"):
            await self.raster_action(control)
            return
        if control == "open-bucket":
            if self.use_target():
                await self.show_objects()
        elif control == "retry-bucket":
            await self.retry_bucket()
        elif control == "reconnect":
            self.exit("reconnect")
        elif control == "menu":
            self.exit()
        elif control == "buckets":
            await self.show_buckets()
        elif control == "identity":
            await self.show_identity()
        elif control == "instances":
            await self.show_instances()
        elif control == "refresh":
            await self.action_refresh()
        elif control == "back":
            await self.action_back()
        elif control == "index-bucket":
            await self.index_bucket()
        elif control == "live-refresh":
            self.inventories.pop(self.bucket, None)
            await self.retry_bucket()
        elif control == "preview-file":
            await self.preview_file()
        elif control == "inspect-prefix":
            await self.inspect_folder()
        elif control in ("upload", "download", "copy-object"):
            self.transfer({"upload": "Upload", "download": "Download", "copy-object": "Copy"}[control])
        elif control == "inspect":
            await self.inspect_object()
        elif control == "versions":
            await self.show_versions()
        elif control == "more":
            if self.mode == "objects" and self.next_token:
                await self.show_objects(append=True)
            else:
                self.notify("No additional S3 page.", severity="information")
        elif control == "copy-uri":
            self.action_copy_uri()
        elif control == "toggle-logs":
            self.select_bottom_tab(False)
            self.expand_bottom_panel(not self.query_one("#bottom-panel").has_class("expanded"))
        elif control == "hide-logs":
            if self.query_one("#bottom-panel").display and self.query_one("#activity-log").display:
                self.hide_bottom_panel()
            else:
                self.select_bottom_tab(False)
        elif control == "reset-layout":
            self.query_one("#unified-sidebar").styles.width = 38
            self._panel_height = 16
            self.select_bottom_tab(False)
            self.expand_bottom_panel(False)
        elif control == "copy-logs":
            self._copy(json.dumps(self.activity, indent=2, ensure_ascii=False))
        elif control == "copy-view":
            self.action_copy_view()
        elif control == "save-report":
            self.action_save_report()
