"""Single-screen Harbor and S3 workspace with inline authentication.

The existing AWS explorer remains the owner of the raster, AOI, transfer,
terminal, logging and cancellation tools. Harbor is embedded as a child widget,
rather than launching a second Textual application.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shlex
import shutil
import subprocess
import sys
import time
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from rich.panel import Panel
from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Header, Input, RichLog, Select, Static, TextArea, Tree

from .aws import history
from .aws.app import AwsBrowser, TGPImage, SixelImage, native_backend
from .aws.service import Cloud, check_endpoint, profiles
from .harbor.app import Browser as HarborBrowser, SupportHandler, log as harbor_log
from .harbor.auth import docker_credentials
from .harbor.client import Harbor, artifact_kind
from .harbor.pull import probe_clients, resolve_pull
from .harbor.support import CopyableInput, SupportBar, redact
from .stac_browser import StacBrowser
from .find_palette import FindPalette
from .chromium_theme import TEXTUAL_CSS
from .chromium_controls import ChromiumControlStrip
from .host_apps_widget import HostAppsCatalog
from .desktop.app_view import AppView
from .desktop.vscode_view import NativeVscodePane, NativeVscodeSurface
from .desktop.jira_view import JiraPane, JiraTerminal
from .desktop.jira_auth_panel import JiraAuthPanel
from .shared.clipboard import copy_text, paste_text
from .harbor.support import plain


def icon_platform(name):
    """Decode packaged artwork, or draw a native raster icon if it is damaged."""
    from PIL import Image, ImageDraw
    path = Path(__file__).parent / "assets" / (name + ".jpg")
    try:
        with Image.open(path) as source:
            source.load()
            return source.convert("RGB")
    except (OSError, ValueError):
        image = Image.new("RGB", (96, 96), "#171d25")
        draw = ImageDraw.Draw(image)
        cyan = "#5eead4"
        if name == "harbor":
            draw.polygon([(34, 79), (40, 35), (56, 35), (62, 79)], fill="#e2e8f0")
            draw.rectangle((35, 48, 61, 58), fill="#ef4444")
            draw.rectangle((34, 23, 62, 35), fill=cyan)
            draw.polygon([(30, 23), (48, 10), (66, 23)], fill="#ef4444")
            draw.line([(10, 82), (86, 82)], fill=cyan, width=5)
            draw.line([(12, 31), (28, 29)], fill="#fbbf24", width=4)
            draw.line([(68, 29), (84, 31)], fill="#fbbf24", width=4)
        else:
            draw.polygon([(17, 29), (26, 76), (70, 76), (79, 29)], fill="#164e63", outline=cyan, width=4)
            draw.ellipse((17, 17, 79, 40), fill="#0e7490", outline=cyan, width=4)
            draw.arc((26, 61, 70, 82), 0, 180, fill=cyan, width=4)
            draw.rectangle((36, 45, 60, 59), fill=cyan)
        return image


class HarborPane(Vertical):
    """Reuse Harbor's existing navigation, management, pull and reconnection actions.

    Browser methods operate on the descendant widget tree; copying these
    methods onto a widget avoids nesting a second Textual App.
    """
    CSS = """
    #harbor-panel { height: 1fr; }
    #harbor-toolbar { height: auto; padding: 0 1; background: #171d25; }
    #harbor-toolbar .command-row { height: 3; }
    #harbor-toolbar .command-row Button { width: auto; min-width: 10; margin-right: 1; }
    #harbor-filter { width: 1fr; }
    #harbor-body { height: 1fr; }
    #harbor-table { height: 1fr; width: 1fr; margin: 0; border: none; }
    #harbor-details { width: 2fr; height: 1fr; background: #171d25; border: round #334155; padding: 0 1; }
    #harbor-pull-panel { height: auto; max-height: 16; padding: 1; border: round #405360; background: #202b35; display: none; }
    #harbor-pull-panel Horizontal { height: 3; }
    #harbor-pull-panel Input, #harbor-pull-panel Select { width: 1fr; }
    #harbor-pull-feedback, #harbor-pull-summary { height: auto; }
    #harbor-connection { height: 1; color: #a0aab8; }
    #harbor-breadcrumb { height: 1; color: #5eead4; text-style: bold; }
    """
    BINDINGS = []

    def __init__(self, harbor=None, engine="auto", destination="harbor-downloads", credentials=None):
        super().__init__(id="harbor-panel")
        self.harbor = harbor
        self.credentials = credentials
        self.engine = engine
        self.destination = destination
        self.level = 0
        self.project = ""
        self.repo = ""
        self.rows = []
        self.selected = None
        self.generation = 0
        self.support_entries = deque(maxlen=200)
        self.support_handler = SupportHandler(self.support_entries)
        self.pending = set()
        self._pull_request = None
        self._pull_task = None
        self._pull_process = None
        harbor_log.addHandler(self.support_handler)

    def compose(self) -> ComposeResult:
        with Vertical(id="harbor-toolbar"):
            yield Static("Harbor / Projects", id="breadcrumb", markup=False)
            yield Static("Not connected — open Authentication above.", id="connection", markup=False)
            with Horizontal(classes="command-row"):
                yield ChromiumControlStrip(self, group="harbor", id="chromium-harbor-controls")
                yield Button("Back", id="harbor-back")
                yield Button("Refresh", id="harbor-refresh")
                yield Button("Pull", id="harbor-pull", variant="primary", disabled=True)
                yield Button("Platform operations", id="manage")
                yield Button("Registry tree", id="tree")
                yield Button("Reconnect", id="reconnect")
                yield Button("Connection", id="new-connection")
                yield CopyableInput(placeholder="Filter projects, repositories, artifacts", id="harbor-filter")
            yield SupportBar()
        with Vertical(id="harbor-pull-panel"):
            yield Static("Pull artifact locally", classes="panel-title")
            yield Static("", id="harbor-pull-summary", markup=False)
            yield CopyableInput(value=str(self.destination), id="harbor-pull-destination")
            yield Select([], prompt="Helm chart version", id="harbor-pull-version")
            yield Static("", id="harbor-pull-feedback", markup=False)
            with Horizontal():
                yield Button("Confirm pull", id="harbor-pull-confirm", variant="primary")
                yield Button("Cancel", id="harbor-pull-cancel")
        with Horizontal(id="harbor-body"):
            yield DataTable(id="harbor-table", cursor_type="row")
            with VerticalScroll(id="harbor-details"):
                yield Static("Artifact details", classes="panel-title")
                yield Static("Select a project to browse repositories.", id="metadata", markup=False)

    async def on_mount(self):
        if self.harbor is None:
            self.render_rows()
        else:
            await self.load()

    async def load(self):
        task = asyncio.current_task()
        if task is not None:
            self.pending.add(task)
        if self.app.query("#stop-operations"):
            self.app.query_one("#stop-operations", Button).disabled = False
        self._sync_pull_button()
        try:
            await HarborBrowser.load(self)
            self._sync_pull_button()
        finally:
            if task is not None:
                self.pending.discard(task)
            if self.app.query("#stop-operations"):
                self.app.query_one("#stop-operations", Button).disabled = (
                    not self.pending and not self.app.active_operations
                )

    def stop_loading(self):
        self.generation += 1
        if self._pull_task is not None:
            self._pull_task.cancel()
        for task in tuple(self.pending):
            task.cancel()

    def push_screen(self, *args, **kwargs):
        return self.app.push_screen(*args, **kwargs)

    def copy_to_clipboard(self, value):
        return self.app.copy_to_clipboard(value)

    def suspend(self):
        return self.app.suspend()

    def on_input_changed(self, event):
        event.stop()
        if event.input.id == "harbor-filter":
            HarborBrowser.on_input_changed(self, event)
            self._sync_pull_button()

    def on_data_table_row_highlighted(self, event):
        event.stop()
        HarborBrowser.on_data_table_row_highlighted(self, event)
        self._sync_pull_button()

    async def on_data_table_row_selected(self, event):
        event.stop()
        await HarborBrowser.on_data_table_row_selected(self, event)

    def on_button_pressed(self, event):
        event.stop()
        choice = event.button.id
        if choice == "harbor-pull":
            self.run_worker(self.action_pull(), group="harbor-pull-setup", exclusive=True)
        elif choice == "harbor-pull-confirm":
            self.run_worker(self._confirm_local_pull(), group="harbor-pull-transfer", exclusive=False)
        elif choice == "harbor-pull-cancel":
            if self._pull_task is not None:
                self._pull_task.cancel()
            else:
                self._close_pull_panel()
        elif choice == "harbor-back":
            self.run_worker(self.action_back(), group="harbor-navigation")
        elif choice == "harbor-refresh":
            self.run_worker(self.action_refresh(), group="harbor-navigation")
        elif choice in ("reconnect", "new-connection"):
            self.app.query_one("#auth-panel").display = True
            self.app._render_platform()
        else:
            HarborBrowser.on_button_pressed(self, event)

    def _sync_pull_button(self):
        self.query_one("#harbor-pull", Button).disabled = not (
            self.harbor is not None and self.level == 2 and self.selected and self._pull_task is None)

    def _close_pull_panel(self):
        self._pull_request = None
        self.query_one("#harbor-pull-panel").display = False
        self.query_one("#harbor-table", DataTable).focus()
        self._sync_pull_button()

    async def action_pull(self):
        """Review and confirm a local pull in the existing Harbor workspace."""
        if self.harbor is None or self.level != 2 or not self.selected or self._pull_task is not None:
            self.notify("Open a repository and highlight an artifact first.", severity="warning")
            return
        item = self.selected
        kind = artifact_kind(item)
        ref = urlsplit(self.harbor.url).netloc + "/" + self.repo
        panel = self.query_one("#harbor-pull-panel")
        panel.display = True
        self._pull_request = None
        self.query_one("#harbor-pull-summary", Static).update(
            f"{ref}@{item.get('digest','')} · {kind}")
        destination = self.query_one("#harbor-pull-destination", Input)
        destination.display = kind != "Image"
        destination.value = str(self.destination)
        version = self.query_one("#harbor-pull-version", Select)
        tags = [t["name"] for t in (item.get("tags") or []) if isinstance(t,dict) and t.get("name")]
        version.set_options([(t,t) for t in tags] if kind == "Helm" else [])
        version.display = kind == "Helm"
        if kind == "Helm" and len(tags) == 1:
            version.value = tags[0]
        confirm = self.query_one("#harbor-pull-confirm", Button)
        confirm.disabled = True
        feedback = self.query_one("#harbor-pull-feedback", Static)
        feedback.update("Checking local clients…")
        names = ("docker","podman") if kind == "Image" else ("helm",) if kind == "Helm" else ("oras",)
        generation = self.generation
        clients = await asyncio.to_thread(probe_clients, names)
        if not panel.display or generation != self.generation or self.selected is not item:
            if panel.display:
                self._close_pull_panel()
            return
        self._pull_request = (kind,ref,item,clients)
        confirm.disabled = False
        feedback.update(("Destination: Docker/Podman local image store." if kind == "Image" else
                         "Destination: local directory.") +
                        " Use an authenticated local client. " +
                        " · ".join(f"{name}: {state}" for name,(state,_) in clients.items()))

    async def _confirm_local_pull(self):
        if self._pull_request is None or self._pull_task is not None:
            return
        kind,ref,item,clients = self._pull_request
        feedback = self.query_one("#harbor-pull-feedback", Static)
        confirm = self.query_one("#harbor-pull-confirm", Button)
        try:
            destination = self.query_one("#harbor-pull-destination", Input).value.strip()
            if kind != "Image" and not destination:
                raise ValueError("Enter a local download directory.")
            version = self.query_one("#harbor-pull-version", Select).value
            version = version if isinstance(version,str) else None
            command = resolve_pull(kind,ref,item,clients,self.engine,destination,version)
            if kind != "Image":
                Path(destination).expanduser().resolve().mkdir(parents=True,exist_ok=True)
        except (ValueError,OSError) as exc:
            feedback.update(str(exc))
            return
        self._pull_task = asyncio.current_task()
        confirm.disabled = True
        self._sync_pull_button()
        feedback.update(f"Pulling using {Path(command[0]).name}… You can continue browsing or cancel here.")
        try:
            self._pull_process = await asyncio.create_subprocess_exec(
                *command, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            code = await self._pull_process.wait()
            harbor_log.info("Pull client=%s exit=%s", Path(command[0]).name,code)
            if code == 0:
                target = "local image store" if kind == "Image" else str(Path(destination).expanduser().resolve())
                feedback.update(f"Pull completed · {target}")
            else:
                feedback.update(f"Pull failed (exit {code}). Check client login, registry access and free disk space.")
        except asyncio.CancelledError:
            if self._pull_process is not None and self._pull_process.returncode is None:
                self._pull_process.terminate()
                try:
                    await asyncio.wait_for(self._pull_process.wait(), timeout=3)
                except asyncio.TimeoutError:
                    self._pull_process.kill()
                    await self._pull_process.wait()
            feedback.update("Pull cancelled.")
            raise
        except OSError:
            feedback.update("Could not start the selected local client.")
        finally:
            self._pull_process = self._pull_task = None
            if self.is_attached:
                confirm.disabled = False
                self._sync_pull_button()

    async def on_unmount(self):
        if self._pull_task is not None:
            self._pull_task.cancel()
        harbor_log.removeHandler(self.support_handler)
        if self.harbor is not None:
            await self.harbor.client.aclose()


# Harbor's original browser actions are kept unchanged and run on the embedded
# HarborPane. Event handlers needing isolation are overridden above.
for _name, _method in vars(HarborBrowser).items():
    if _name in ("__init__", "compose", "on_mount", "on_unmount", "load", "on_input_changed",
                 "on_data_table_row_highlighted", "on_data_table_row_selected", "on_button_pressed"):
        continue
    if callable(_method) and not _name.startswith("__") and _name not in HarborPane.__dict__:
        setattr(HarborPane, _name, _method)


from .shortcut_settings import load as load_shortcuts, ShortcutSettings

class PlatformWorkspace(AwsBrowser):
    """A permanent explorer with two in-place backends and one auth dropdown."""

    TITLE = "TUI Platform | Data Workspace"
    CSS = AwsBrowser.CSS + """
    #bar-platform { height: 4; background: #171d25; padding: 0 1; }
    #bar-platform Button { min-width: 12; margin-right: 1; height: 3; border: round #334155; }
    #icon-harbor-platform, #icon-aws-platform, #icon-stac-platform, #icon-code-platform { width: 20; height: 3; margin-right: 1; }
    #bar-platform Button.active { background: #164e63; border: round #5eead4; color: #e5ffff; }
    #title-platform { display: none; width: 0; }
    #auth-toggle { min-width: 7; }
    #connection-badge { display: none; width: 0; }
    #workspace-main { height: 1fr; min-height: 0; background: #151d25; }
    #app-view { height: 1fr; min-height: 0; width: 100%; }
    #auth-panel { display: none; height: auto; max-height: 65%; overflow-y: auto;
                  background: #202b36; border: round #5eead4; padding: 0 2 1 2; }
    #auth-title { color: #5eead4; height: 1; text-style: bold; }
    #auth-panel .auth-row { height: 3; margin: 0; }
    #auth-panel .auth-label { width: 20; height: 3; content-align: left middle; }
    #auth-panel .auth-row Input { width: 1fr; }
    #auth-panel .auth-row Select { width: 1fr; }
    #auth-panel .auth-actions { height: 3; margin: 0; }
    #auth-panel .auth-actions Button { width: 1fr; min-width: 9; }
    #auth-feedback { height: auto; min-height: 1; color: #fbbf24; }
    #auth-key-row, #auth-secret-row, #auth-token-row { display: none; }
    #code-holder { height: 1fr; display: none; }
    #apps-split { height: 1fr; min-height: 0; width: 100%; }
    #apps-sidebar { width: 100%; height: 1fr; min-width: 0;
                    padding: 1; background: #19232d; }
    #apps-split.catalog-only #apps-sidebar { width: 100%; }
    #apps-heading { height: 1; color: #5eead4; text-style: bold; }
    #apps-description { height: auto; margin-bottom: 1; color: #a4bdc7; }
    #harbor-holder { height: 1fr; display: none; }
    Screen { layers: base foreground foreground2 foreground3; background: #151d25; }
    #toolbar { height: auto; }
    #bottom-panel { min-height: 4; dock: bottom; }
    #explorer-body { min-height: 0; }
    """ + TEXTUAL_CSS
    BINDINGS = [
        *AwsBrowser.BINDINGS,
        Binding("ctrl+c", "copy_selection", "Copy", show=False, priority=True),
        Binding("ctrl+v", "paste_selection", "Paste", show=False, priority=True),
        Binding(load_shortcuts()["find_text"], "find_text", "Find", priority=True),
        Binding(load_shortcuts()["find_global"], "find_global", "Find all", priority=True),
        Binding(load_shortcuts()["find_actions"], "find_actions", "Actions", priority=True),
        Binding(load_shortcuts()["harbor_platform"], "harbor_platform", "Harbor"),
        Binding(load_shortcuts()["aws_platform"], "aws_platform", "S3"),
        Binding(load_shortcuts()["code_platform"], "code_platform", "Code"),
        Binding(load_shortcuts()["stac_platform"], "stac_platform", "STAC"),
        Binding(load_shortcuts()["jira_platform"], "jira_platform", "Jira"),
        Binding("ctrl+alt+l", "show_logs", "Logs"),
        Binding("ctrl+alt+shift+l", "copy_logs", "Copy logs"),
        Binding(load_shortcuts()["toggle_auth"], "toggle_auth", "Authentication"),
        Binding("m", "harbor_manage", "Harbor operations"),
        Binding("t", "harbor_tree", "Harbor tree"),
        Binding("p", "harbor_pull", "Harbor pull"),
        Binding("a", "harbor_reconnect", "Harbor reconnect"),
    ]

    def __init__(self, registry="", profile="", region="", endpoint="", initial_platform="aws"):
        self._offline_cloud = SimpleNamespace(
            profile=profile, region=region, endpoint=endpoint,
            session=SimpleNamespace(region_name=region),
            initial_bucket="", auth_method="disconnected",
        )
        super().__init__(self._offline_cloud)
        self._clipboard_paste_lock = asyncio.Lock()
        self.active_platform = initial_platform if initial_platform in ("aws", "harbor", "stac", "code", "jira") else "aws"
        self.aws_connected = False
        self.registry = registry
        self.harbor_pane = None
        self.history = history.load()
        previous = self.history[0] if self.history else {}
        self.connection_settings = {
            "profile": profile or previous.get("profile", ""),
            "region": region or previous.get("region", ""),
            "endpoint": endpoint or previous.get("endpoint", ""),
            "bucket": previous.get("bucket", ""),
        }
        self.history_index = 0

    def on_print(self, event):
        """Capture real Python stdout/stderr while Textual owns the terminal."""
        from . import runtime_logs
        runtime_logs.capture_print("stderr" if event.stderr else "stdout", event.text)
        event.stop()

    def _diagnostic_snapshot(self):
        # Never serialize widget text, URLs, credentials, resource names or raw logs.
        platform = getattr(self, "active_platform", "aws")
        browser = self.query(StacBrowser)
        stac = browser.first() if browser else None
        state = {"workspace": platform if platform in ("aws", "harbor", "stac", "code", "jira") else "other",
                 "raster_open": bool(getattr(self, "stac_raster_open", False))}
        if platform == "stac" and stac is not None:
            state.update(page=stac.page_index + 1, rows=len(stac.rows),
                         selected=len(stac.selected_items), preloading=bool(stac.preload_running),
                         map_mode="3D" if stac.map_mode == "3D" else "2D")
        elif platform == "jira":
            terminal = self.query(JiraTerminal)
            state.update(running=bool(terminal and terminal.first().running))
        elif platform == "harbor":
            pane = self.harbor_pane
            state.update(rows=len(pane.rows) if pane else 0)
        else:
            state.update(connected=bool(getattr(self, "aws_connected", False)),
                         view=self.mode if self.mode in ("buckets", "objects", "instances") else "other")
        return state

    def _diagnostic_tick(self, action="state"):
        from datetime import datetime
        state = self._diagnostic_snapshot()
        if action == "state" and state == getattr(self, "_last_diagnostic_state", None):
            return
        self._last_diagnostic_state = state
        now = datetime.now().astimezone()
        entry = {"timestamp": now.isoformat(), "action": action, "ui": state}
        try:
            root = Path(os.environ.get("XDG_STATE_HOME") or Path.home()/".local/state") / "tui-platform" / "diagnostics"
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            root.chmod(0o700)
            path = root / (now.date().isoformat() + ".jsonl")
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(json.dumps(entry) + "\n")
        except OSError:
            self._diagnostic_write_failed = True
        events = getattr(self, "_diagnostic_events", [])
        self._diagnostic_events = (events + [entry])[-1000:]

    def _open_diagnostic_history(self):
        from datetime import datetime
        from textual.screen import ModalScreen
        from textual.widgets import TextArea
        root = Path(os.environ.get("XDG_STATE_HOME") or Path.home()/".local/state") / "tui-platform" / "diagnostics"
        class HistoryScreen(ModalScreen):
            CSS = "HistoryScreen { align: center middle; } HistoryScreen > Vertical { width: 90%; height: 85%; background: $surface; padding: 1; }"
            def compose(self):
                days = sorted((p.stem for p in root.glob("*.jsonl") if len(p.stem)==10 and p.stem.replace("-", "").isdigit()), reverse=True)
                today = datetime.now().date().isoformat()
                days = sorted(set(days + [today]), reverse=True)
                with Vertical():
                    yield Static("Daily sanitized activity history")
                    yield Select([(day, day) for day in days], value=days[0], allow_blank=False, id="history-day")
                    yield TextArea("", read_only=True, id="history-content")
                    yield Button("Close", id="history-close")
            def on_mount(self):
                self.load_day(self.query_one("#history-day", Select).value)
            def on_select_changed(self, event):
                if event.select.id == "history-day":
                    self.load_day(event.value)
            def load_day(self, day):
                if not isinstance(day, str) or len(day)!=10 or not day.replace("-", "").isdigit():
                    return
                lines = []
                try:
                    fd = os.open(root / (day + ".jsonl"), os.O_RDONLY | os.O_NOFOLLOW)
                    with os.fdopen(fd, encoding="utf-8") as stream:
                        for line in stream:
                            try:
                                entry = json.loads(line)
                                ui = entry.get("ui", {})
                                safe = {k:v for k,v in ui.items() if k in ("page","rows","selected","preloading","raster_open","connected") and type(v) in (int,bool)}
                                for k, allowed in (("workspace",("aws","harbor","stac","other")),("map_mode",("2D","3D")),("view",("buckets","objects","instances","other"))):
                                    if ui.get(k) in allowed:
                                        safe[k] = ui[k]
                                stamp = datetime.fromisoformat(entry["timestamp"]).isoformat()
                                action = entry.get("action")
                                lines.append(json.dumps({"timestamp":stamp,"action":action if action in ("state","button","session","copy") else "other","ui":safe}))
                            except (ValueError, TypeError, KeyError, AttributeError):
                                continue
                except OSError:
                    pass
                self.query_one("#history-content", TextArea).load_text("\n".join(lines[-2000:]) or "No recorded activity.")
            def on_button_pressed(self, event):
                if event.button.id == "history-close":
                    self.dismiss()
        self.push_screen(HistoryScreen())

    def _copy_diagnostics(self):
        self._diagnostic_tick("copy")
        self.copy_to_clipboard(json.dumps({"ui": self._diagnostic_snapshot(),
            "events": getattr(self, "_diagnostic_events", []),
            "history_write_failed": bool(getattr(self, "_diagnostic_write_failed", False)),
            "privacy": "Only structured non-content state and event categories included."}, indent=2))

    def compose(self) -> ComposeResult:
        from .aws.app import TGPImage, SixelImage, native_backend
        yield Header()
        with Horizontal(id="bar-platform"):
            # Always expose the same compact, focusable controls in Kitty and
            # non-graphical terminals; platform artwork no longer changes
            # the dimensions or click targets of the navigation bar.
            for name, title in (("harbor", "Harbor"), ("aws", "S3"), ("stac", "STAC"), ("code", "Apps"), ("jira", "Jira")):
                yield Button(title, id="stac-open" if name == "stac" else name + "-platform")
            yield Static("Data Workspace", id="title-platform")
            yield Static("● Not connected", id="connection-badge", markup=False)
            yield Button("Find", id="global-find")
            yield Button("Actions ▾", id="context-actions")
            yield Button("Logs", id="workspace-logs")
            yield Button("Info", id="workspace-info")
            yield Button("Auth ▾", id="auth-toggle")
        yield ChromiumControlStrip(self, group="top", id="chromium-toolbar")
        with VerticalScroll(id="auth-panel"):
            yield Static("Connection settings | credentials stay in memory only", id="auth-title")
            with Horizontal(classes="auth-row"):
                yield Static("Credential source", classes="auth-label")
                yield Select([("AWS default chain", "default"), ("AWS named profile", "profile"),
                              ("Environment variables", "environment"), ("AWS SSO profile", "sso"),
                              ("Access keys (session)", "manual")],
                             value="default", allow_blank=False, id="auth-source")
            with Horizontal(classes="auth-row", id="auth-registry-row"):
                yield Static("Registry", classes="auth-label")
                yield CopyableInput(value=self.registry, placeholder="cr.example.org (HTTPS)", id="auth-registry")
            with Horizontal(classes="auth-row", id="auth-username-row"):
                yield Static("Username", classes="auth-label")
                yield CopyableInput(placeholder="Harbor username", id="auth-username")
            with Horizontal(classes="auth-row", id="auth-profile-row"):
                yield Static("AWS profile", classes="auth-label")
                yield CopyableInput(value=self.connection_settings["profile"], id="auth-profile")
            with Horizontal(classes="auth-row", id="auth-region-row"):
                yield Static("Region", classes="auth-label")
                yield CopyableInput(value=self.connection_settings["region"], id="auth-region")
            with Horizontal(classes="auth-row", id="auth-endpoint-row"):
                yield Static("S3 endpoint", classes="auth-label")
                yield CopyableInput(value=self.connection_settings["endpoint"], placeholder="https://...", id="auth-endpoint")
            with Horizontal(classes="auth-row", id="auth-bucket-row"):
                yield Static("Remembered bucket", classes="auth-label")
                yield CopyableInput(value=self.connection_settings["bucket"], placeholder="Optional bucket", id="auth-bucket")
            with Horizontal(classes="auth-row", id="auth-key-row"):
                yield Static("Access key ID", classes="auth-label")
                yield CopyableInput(id="auth-key", password=True)
            with Horizontal(classes="auth-row", id="auth-secret-row"):
                yield Static("Secret / Harbor token", classes="auth-label")
                yield CopyableInput(id="auth-secret", password=True)
            with Horizontal(classes="auth-row", id="auth-token-row"):
                yield Static("Session token", classes="auth-label")
                yield CopyableInput(id="auth-token", password=True)
            with Horizontal(classes="auth-actions"):
                yield ChromiumControlStrip(self, group="auth", id="chromium-auth-actions")
                yield Button("Connect", id="auth-connect", variant="primary")
                yield Button("Previous", id="auth-previous")
                yield Button("Clear history", id="auth-clear-history")
                yield Button("AWS configure", id="auth-configure")
                yield Button("SSO login", id="auth-sso")
                yield Button("Close", id="auth-close")
            yield Static("", id="auth-feedback", markup=False)
        yield JiraAuthPanel(self)
        with Vertical(id="workspace-main"):
            # Compose each section inside its intended parent. Textual's
            # context-managed containers are not yielded by super().compose().
            with AppView(id="app-view"):
                yield from self.compose_toolbar()
                yield from self.compose_explorer()
                with Vertical(id="harbor-holder"):
                    yield HarborPane()
                yield StacBrowser()
                with Vertical(id="code-holder"):
                    with Horizontal(id="apps-split", classes="catalog-only"):
                        with Vertical(id="apps-sidebar"):
                            yield Static("Apps | Applications", id="apps-heading")
                            yield Static("Croft and VS Code TUI are separate terminal editors. Ctrl+Q returns to Apps.", id="apps-description")
                            yield HostAppsCatalog()
                    yield NativeVscodePane(id="native-vscode-pane")
                yield JiraPane()
            yield from self.compose_bottom_panel()
        yield Static("Ready  ·  Information / Commands", id="compact-status")

    async def on_mount(self):
        # Textual replaces sys.stdout/stderr during App.run(); its Print
        # event captures application output without mirroring screen escapes.
        self.begin_capture_print(self, stdout=True, stderr=True)
        from .aws.app import native_backend
        from .shared.runtime_logs import record
        record("Runtime", "Workspace graphics backend: " + native_backend())
        self.harbor_pane = self.query_one(HarborPane)
        surface = self.query_one("#app-view", AppView)
        surface.register_app("aws", self.query_one("#explorer-body"),
                             toolbar=self.query_one("#toolbar"))
        surface.register_app("harbor", self.query_one("#harbor-holder"))
        surface.register_app("stac", self.query_one(StacBrowser))
        surface.register_app("code", self.query_one("#code-holder"))
        surface.register_app("jira", self.query_one(JiraPane))
        self._render_platform()
        self.query_one("#bottom-panel").display = False
        self.query_one("#split-y").display = False
        self.set_interval(1, self._install_action_tooltips)
        self._install_action_tooltips()
        self.set_interval(1, self._diagnostic_tick)
        self._diagnostic_tick("session")
        self.log_event("session", "opened", authentication_method="not_connected")
        self.query_one("#path", Static).update("S3 / Choose Authentication to connect")
        self.query_one("#metadata", Static).update("Connect through Authentication above. Or switch to Harbor.")
        self.query_one("#table", DataTable).add_columns("Name", "Kind", "Size", "Modified")

    async def open_stac_raster(self, href, auth=None):
        """Open an explicitly selected STAC raster in the existing GeoKit editor."""
        from urllib.parse import urlsplit, unquote
        from pathlib import Path
        import tempfile
        import httpx
        from .stac_browser import resolve_href
        uri = urlsplit(href)
        key = unquote(uri.path.lstrip("/"))
        if not key:
            raise ValueError("Missing raster asset path")
        directory = None
        cloud = None
        source = None
        if uri.scheme == "s3":
            # Use the configured AWS identity, never the STAC bearer token.
            if not self.aws_connected:
                raise ValueError("Connect an AWS profile before opening S3 assets")
            cloud = self.cloud
        elif uri.scheme == "https":
            directory = tempfile.TemporaryDirectory(prefix="stac-geokit-")
            source = str(Path(directory.name) / "asset.tif")
            try:
                current = href
                async with httpx.AsyncClient(timeout=60, follow_redirects=False) as client:
                    for _ in range(4):
                        headers = await auth.headers(current) if auth else {}
                        async with client.stream("GET", current, headers=headers) as response:
                            if response.is_redirect:
                                current = resolve_href(current, response.headers["location"])
                                if urlsplit(current).scheme != "https":
                                    raise ValueError("Asset redirects must use HTTPS")
                                continue
                            response.raise_for_status()
                            total = 0
                            with open(source, "wb") as stream:
                                async for chunk in response.aiter_bytes():
                                    total += len(chunk)
                                    if total > 1024**3:
                                        raise ValueError("Asset exceeds 1 GiB preview limit")
                                    stream.write(chunk)
                            break
                    else:
                        raise ValueError("Too many asset redirects")
            except BaseException:
                directory.cleanup()
                raise
        else:
            raise ValueError("GeoKit supports HTTPS and configured S3 raster assets")
        self.close_raster()
        self.stac_raster_open = True
        self._render_platform()
        await self.open_geokit_raster(uri.hostname or "STAC", key, source=source,
                                      directory=directory, cloud=cloud)

    def close_raster(self):
        super().close_raster()
        if getattr(self, "stac_raster_open", False):
            self.stac_raster_open = False
            self._render_platform()

    def _render_platform(self):
        harbor = self.active_platform == "harbor"
        stac = self.active_platform == "stac"
        code = self.active_platform == "code"
        jira = self.active_platform == "jira"
        self.query_one("#auth-toggle", Button).disabled = code
        self.query_one("#jira-platform", Button).set_class(jira, "active")
        self.query_one("#context-actions", Button).tooltip = "Actions for " + {"code":"Apps","aws":"S3","stac":"STAC","harbor":"Harbor","jira":"Jira"}[self.active_platform]
        self.query_one("#code-platform", Button).set_class(code, "active")
        editing = stac and getattr(self, "stac_raster_open", False)
        native = self.query_one(NativeVscodePane)
        if not code:
            native.set_active(False)
        self.query_one("#app-view", AppView).show_app(
            self.active_platform, companion="aws" if editing else None)
        if code and native.display:
            native.set_active(True)
        self.query_one(JiraPane).set_active(jira)
        browser = self.query_one(StacBrowser)
        browser.styles.height = 9 if editing else "1fr"
        browser.query_one("#stac-body").display = not editing
        if stac and not editing:
            if getattr(browser,"_map_paused",False):
                self.call_after_refresh(browser.resume_map_rendering)
        elif not getattr(browser,"_map_paused",False):
            browser.pause_map_rendering()
        browser.query_one("#stac-search").display = False if editing else browser.query_one("#stac-search").display
        self.query_one("#s3-explorer-section").display = not stac and not code and not jira and not self.raster_context
        if stac:
            self.query_one("#bottom-panel").styles.height = 8
            self.query_one("#activity-log").display = False
            self.query_one("#s3-terminal").display = True
            self.query_one("#terminal-prompt", Static).update("❯ TUI Platform command")
        self.query_one("#harbor-platform", Button).set_class(harbor, "active")
        self.query_one("#aws-platform", Button).set_class(self.active_platform == "aws", "active")
        self.query_one("#stac-open", Button).set_class(stac, "active")
        self.query_one("#title-platform", Static).update("Jira / Work items" if jira else "Apps / Code Space" if code else "STAC / Catalog Explorer" if stac else "Harbor / Registry Explorer" if harbor else "AWS / S3 Explorer")
        self.query_one("#connection-badge", Static).update(
            "● Online" if (self.harbor_pane and self.harbor_pane.harbor is not None if harbor else self.aws_connected)
            else "○ Offline"
        )
        from .stac_browser import StacProfiles
        profiles = self.query(StacProfiles)
        auth_open = (bool(profiles and profiles.first().display) if stac else
                     self.query_one(JiraAuthPanel).display if jira else
                     bool(self.query_one("#auth-panel").display))
        self.query_one("#auth-toggle", Button).label = "Auth ▴" if auth_open else "Auth ▾"
        self.query_one("#auth-toggle", Button).set_class(auth_open, "menu-open")
        from .context_actions import ContextActions
        self.query_one("#chromium-toolbar", ChromiumControlStrip).update_state(
            active=self.active_platform, auth=auth_open,
            actions=bool(self.query(ContextActions)),
            connected=(bool(self.query_one(JiraPane).credentials) if jira else
                       bool(self.harbor_pane and self.harbor_pane.harbor) if harbor else self.aws_connected),
            disabled=["auth-toggle"] if code else [])

        self.query_one("#split-y").display = bool(self.query_one("#bottom-panel").display and
            not self.query_one("#bottom-panel").has_class("expanded"))
        if jira:
            self.query_one("#connection-badge", Static).update("Jira · Authenticated" if self.query_one(JiraPane).credentials else "Jira · Not connected")
        elif code:
            self.query_one("#connection-badge", Static).update("Local Apps")
        elif stac:
            self.query_one("#connection-badge", Static).update("STAC")
        else:
            self._auth_fields()

    def _auth_fields(self):
        harbor = self.active_platform == "harbor"
        options = ([("Docker credential store", "docker"), ("Environment variables", "environment"),
                    ("Username and CLI secret", "manual")] if harbor
                   else [("AWS default chain", "default"), ("AWS named profile", "profile"),
                         ("Environment variables", "environment"), ("AWS SSO profile", "sso"),
                         ("Access keys (session)", "manual")])
        selector = self.query_one("#auth-source", Select)
        valid = {value for _, value in options}
        current = selector.value
        selector.set_options(options)
        if current not in valid:
            selector.value = "docker" if harbor else "default"
        source = selector.value
        for name in ("registry", "username"):
            self.query_one("#auth-" + name + "-row").display = harbor
        for name in ("profile", "region", "endpoint", "bucket"):
            self.query_one("#auth-" + name + "-row").display = not harbor and (name != "profile" or source in ("profile", "sso"))
        for name in ("key", "secret", "token"):
            self.query_one("#auth-" + name + "-row").display = (
                source == "manual" and (not harbor or name == "secret")
            )
        self.query_one("#auth-configure").display = not harbor
        self.query_one("#auth-sso").display = not harbor

    def on_select_changed(self, event: Select.Changed):
        if event.select.id == "auth-source":
            self._auth_fields()

    def on_click(self, event: events.Click):
        widget = event.widget
        if widget is not None and widget.id in ("icon-harbor-platform", "icon-aws-platform", "icon-stac-platform", "icon-code-platform", "icon-jira-platform"):
            self.switch_platform(widget.id.removeprefix("icon-").removesuffix("-platform"))

    def check_action(self, action, parameters):
        # Do not let shell-wide priority bindings steal Ctrl+F/Ctrl+S/etc.
        # when the actual desktop editor owns keyboard focus.
        if isinstance(self.focused, JiraTerminal) and self.focused.active and self.focused.running:
            return action in ("copy_selection", "paste_selection")
        if isinstance(self.focused, NativeVscodeSurface) and self.focused.active:
            return action in ("copy_selection", "paste_selection")
        return super().check_action(action, parameters)

    @staticmethod
    def _clipboard_sensitive(widget):
        # Masked inputs must never expose their value, even through a screen
        # selection. The IDs cover credentials temporarily revealed in place.
        import re
        return isinstance(widget, Input) and (
            widget.password or bool(re.search(
                r"(?i)(password|secret|token|credential|api[-_]?key|auth-key)",
                widget.id or "",
            ))
        )

    def action_copy_selection(self):
        target = self.focused
        if isinstance(target, JiraTerminal) and target.active and target.running:
            target.copy_shortcut()
            return
        if isinstance(target, NativeVscodeSurface) and target.active:
            target.copy_shortcut()
            return
        if self._clipboard_sensitive(target):
            self.notify("Credential fields cannot be copied.", severity="warning")
            return
        value = None
        if isinstance(target, (Input, TextArea)):
            value = target.selected_text
            if not value and isinstance(target, Input):
                value = target.value
            elif not value and isinstance(target, TextArea) and target.read_only:
                value = target.text
        else:
            # Textual supports selection across rendered widgets on recent
            # releases. Guard every selected widget before exporting it.
            selections = getattr(self.screen, "selections", {})
            if any(self._clipboard_sensitive(widget) for widget in selections):
                return
            get_selection = getattr(self.screen, "get_selected_text", None)
            if get_selection:
                value = get_selection()
            if not value and isinstance(target, DataTable) and target.row_count:
                try:
                    if target.cursor_type == "row":
                        value = "\t".join(plain(cell) for cell in target.get_row_at(target.cursor_row))
                    else:
                        value = plain(target.get_cell_at(target.cursor_coordinate))
                except Exception:
                    pass
            elif not value and isinstance(target, Tree) and target.cursor_node:
                value = plain(target.cursor_node.label)
        if value:
            copy_text(self, value)

    def action_paste_selection(self):
        target = self.focused
        if not isinstance(target, (Input, TextArea, NativeVscodeSurface, JiraTerminal)):
            return
        if isinstance(target, TextArea) and target.read_only:
            return
        # Do not await a desktop selection owner on Textual's message pump.
        self.run_worker(self._paste_selection(target), group="clipboard-paste",
                        exit_on_error=False)

    async def _paste_selection(self, target):
        async with self._clipboard_paste_lock:
            if target is not self.focused:
                return
            value = await paste_text(self)
            if target is not self.focused or not target.is_attached:
                return
            if isinstance(target, (NativeVscodeSurface, JiraTerminal)):
                # If both host and session clipboards are unavailable, preserve
                # native Ctrl+V (the private editor may own a selection).
                target.paste_shortcut(value)
            elif value:
                target.post_message(events.Paste(value))

    def open_microsoft_vscode(self):
        """Explicit native Microsoft desktop tile action; never auto-launch."""
        self.switch_platform("code")
        self.query_one(NativeVscodePane).open()

    def switch_platform(self, target):
        if target not in ("harbor", "aws", "stac", "code", "jira"):
            return
        # Croft owns the terminal only while TUI Platform is suspended.
        # Switching workspaces never detaches a running graphical stream.
        if target != self.active_platform and getattr(self, "stac_raster_open", False):
            self.close_raster()
        changed = target != self.active_platform
        if changed:
            self.close_geokit_menu(restore_focus=False)
            self.set_geokit_panel(False, restore_focus=False)
            self.pause_terrain_rendering()
            from .context_actions import ContextActions
            for panel in self.query(ContextActions):
                panel.display = False
                panel.remove()
        self.active_platform = target
        self.query_one(JiraAuthPanel).hide()
        self.query_one("#auth-panel").display = False
        from .stac_browser import StacProfiles
        profiles = self.query(StacProfiles)
        if profiles:
            profiles.first().display = False
        self._render_platform()
        if changed and target == "aws":
            self.call_after_refresh(self.resume_terrain_rendering)
        self.log_event("platform", "selected", resource=target)

    def _croft_install_status(self, message: str, percent: int | None = None,
                              *, state: str = "installing"):
        """Update the Apps installer in place without moving the map or layout."""
        for catalog in self.query(HostAppsCatalog):
            catalog.set_croft_status(message, percent, state=state)

    def _croft_download_progress(self, message: str, percent: int):
        """Safe update from the installer thread; never block Textual's event loop."""
        self.call_from_thread(self._croft_install_status, message, percent)

    async def _load_python_code(self):
        """Run the Python/Textual IDE directly in the same Kitty PTY.

        The parent TUI stays mounted but is suspended until Code Space exits.
        The Python IDE is installed on demand, not during startup or CI.
        """
        from .croft_python_launcher import (
            install_python_croft, launch_python_croft, python_croft_command,
        )
        root = Path(os.environ.get("TUI_PLATFORM_WORKSPACE") or Path.cwd()).resolve()
        self._croft_busy = True
        if self.active_platform != "code":
            self.switch_platform("code")
        try:
            command = python_croft_command()
            if command is None:
                self._croft_install_status("Installing Python Code Space with uv…", 5)
                command = await asyncio.to_thread(
                    install_python_croft, self._croft_download_progress
                )
            self._croft_install_status("", state="idle")
            exit_code = launch_python_croft(
                root, suspend=self.suspend, command=command
            )
        except Exception as exc:
            message = str(exc) or type(exc).__name__
            self._croft_install_status(f"Python Code Space failed: {message}", state="error")
            self.log_event("croft-python", "failed")
            return
        finally:
            self._croft_busy = False
        if exit_code == 0:
            self.notify("Returned from Python Code Space to Apps.", timeout=4)
            self.log_event("croft-python", "closed")
        else:
            self.notify(
                f"Python Code Space exited with status {exit_code}.",
                severity="warning", timeout=9,
            )
            self.log_event("croft-python", "failed")

    async def _load_vscode_code(self):
        """Open a prebuilt VS Code source-fork TUI without startup compilation."""
        from .vscode_tui_launcher import (
            vscode_tui_command, install_vscode_tui, launch_vscode_tui,
        )
        root = Path(os.environ.get("TUI_PLATFORM_WORKSPACE") or Path.cwd()).resolve()
        self._croft_busy = True
        if self.active_platform != "code":
            self.switch_platform("code")
        try:
            command = vscode_tui_command()
            if command is None:
                self._croft_install_status("Installing prebuilt VS Code TUI…", 5)
                command = await asyncio.to_thread(
                    install_vscode_tui, self._croft_download_progress
                )
            # Reject legacy/incompatible bundles before suspending Kitty.
            from .vscode_tui_launcher import runtime_info
            try:
                await asyncio.to_thread(runtime_info, command)
            except RuntimeError:
                # A cached pre-contract bundle must be replaced with a
                # verified release, never rebuilt or silently launched.
                self._croft_install_status("Updating incompatible VS Code TUI runtime…", 5)
                command = await asyncio.to_thread(
                    install_vscode_tui, self._croft_download_progress, force=True
                )
                await asyncio.to_thread(runtime_info, command)
            self._croft_install_status("", state="idle")
            exit_code = launch_vscode_tui(root, suspend=self.suspend, command=command)
        except Exception as exc:
            self._croft_install_status(
                f"VS Code TUI setup failed: {str(exc) or type(exc).__name__}",
                state="error",
            )
            self.log_event("vscode-tui", "failed")
            return
        finally:
            self._croft_busy = False
        if exit_code == 0:
            self.notify("Returned from VS Code TUI to Apps.", timeout=4)
            self.log_event("vscode-tui", "closed")
        else:
            self.notify(
                f"VS Code TUI exited with status {exit_code}.",
                severity="warning", timeout=9,
            )
            self.log_event("vscode-tui", "failed")

    async def _load_code(self, engine=None):
        """Legacy launch dispatcher; Apps supplies an explicit editor choice."""
        engine = (engine or os.environ.get(
            "TUI_PLATFORM_CODE_SPACE_ENGINE", "vscode"
        )).strip().lower()
        if engine in ("vscode", "vscode-tui"):
            return await self._load_vscode_code()
        if engine == "python":
            return await self._load_python_code()
        if engine != "rust":
            raise RuntimeError(
                "Invalid TUI_PLATFORM_CODE_SPACE_ENGINE (vscode, python or rust)."
            )
        # Explicit TUI_PLATFORM_CODE_SPACE_ENGINE=rust keeps the existing
        # on-demand verified binary and original terminal handoff available.
        from .croft_launcher import croft_executable, install_croft, launch_croft, configure_croft_theme
        from .croft_ui_installer import install_ui, ui_up_to_date, supported_platform
        root = Path(os.environ.get("TUI_PLATFORM_WORKSPACE") or Path.cwd()).resolve()
        self._croft_busy = True
        if self.active_platform != "code":
            self.switch_platform("code")
        try:
            # The customized Rust renderer is built in CI, never locally. It
            # lives beside rather than overwriting the user\u0027s upstream Croft.
            if supported_platform() and not ui_up_to_date():
                try:
                    self._croft_install_status("Installing VS Code-style Croft Extensions…", 0)
                    await asyncio.to_thread(install_ui, self._croft_download_progress)
                except (OSError, RuntimeError, TimeoutError):
                    # No published build yet or temporarily offline: keep Code
                    # Space usable with the verified upstream Croft fallback.
                    self.notify("Customized Croft release unavailable. Using the stock Extensions view until the build is published.", severity="warning", timeout=9)
            if croft_executable() is None:
                self._croft_install_status("Preparing Croft installation…", 0)
                # Network, hashing and disk writes run off the UI thread.
                await asyncio.to_thread(install_croft, self._croft_download_progress)
                self._croft_install_status("Croft ready. Opening editor…", 100)
            # Theme import may download a VS Code JSON file: never block the UI.
            executable = croft_executable()
            if executable is not None:
                try:
                    await asyncio.to_thread(configure_croft_theme, executable)
                except (OSError, RuntimeError, TimeoutError):
                    # Theme servers must never prevent offline editing.
                    self.notify("Croft theme setup unavailable; opening the editor with its existing theme.", severity="warning", timeout=7)
            # Default suggestion settings only; do not override existing
            # language-extension toggles, user settings or external binaries.
            from .croft_code_intelligence import prepare_completion_preferences
            try:
                await asyncio.to_thread(prepare_completion_preferences)
            except (OSError, RuntimeError, ValueError):
                self.notify("Code completion preferences could not be initialized.", severity="warning", timeout=7)
            self._croft_install_status("", state="idle")
            # Textual releases the alternate screen/input modes while Croft
            # receives the original tty, not a second GUI or screenshot stream.
            exit_code = launch_croft(root, suspend=self.suspend)
        except Exception as exc:
            message = str(exc) or type(exc).__name__
            self._croft_install_status(f"Croft setup failed: {message}", state="error")
            self.log_event("croft", "failed")
            return
        finally:
            self._croft_busy = False
        if exit_code == 0:
            self.notify("Returned from Croft to Apps.", timeout=4)
            self.log_event("croft", "closed")
        else:
            self.notify(f"Croft exited with status {exit_code}.", severity="warning", timeout=9)
            self.log_event("croft", "failed")

    def action_code_platform(self):
        self.switch_platform("code")

    def action_harbor_platform(self):
        self.switch_platform("harbor")

    def action_aws_platform(self):
        self.switch_platform("aws")

    def action_stac_platform(self):
        self.switch_platform("stac")

    def action_jira_platform(self):
        self.switch_platform("jira")

    def open_jira_auth(self):
        if self.active_platform != "jira":
            return
        from .context_actions import ContextActions
        for panel in self.query(ContextActions):
            panel.remove()
        self.query_one("#auth-panel").display = False
        self.query_one(JiraAuthPanel).show()
        self._render_platform()

    def close_jira_auth(self, *, cancel=True):
        self.query_one(JiraAuthPanel).hide(cancel=cancel)
        self._render_platform()
        if self.active_platform == "jira":
            terminal = self.query_one(JiraTerminal)
            if terminal.running and terminal.active:
                terminal.focus()
            else:
                button = self.query_one("#auth-toggle", Button)
                (button if button.parent.display else self.query_one("#chromium-toolbar")).focus()

    def action_toggle_auth(self):
        if self.active_platform == "code":
            return
        if self.active_platform == "jira":
            if self.query_one(JiraAuthPanel).display:
                self.close_jira_auth()
            else:
                self.open_jira_auth()
            return
        from .context_actions import ContextActions
        for panel in self.query(ContextActions):
            panel.remove()
        if self.active_platform == "stac":
            from .stac_browser import StacProfiles
            panel = self.query_one(StacProfiles)
            panel.display = not panel.display
            self._render_platform()
            return
        self.query_one("#auth-panel").display = not self.query_one("#auth-panel").display
        self._render_platform()

    def _auth_status(self, message):
        self.query_one("#auth-feedback", Static).update(message)

    def action_find_text(self):
        if not isinstance(self.screen, FindPalette):
            self.push_screen(FindPalette(self, "text"))

    def action_find_global(self):
        if not isinstance(self.screen, FindPalette):
            self.push_screen(FindPalette(self, "global"))

    def _install_action_tooltips(self):
        descriptions = {
            "workspace-info": "Open activity logs, diagnostics, history and keyboard shortcuts.",
            "global-find": "Search text in the current workspace.",
            "auth-toggle": "Configure authentication for the active platform.",
            "panel-terminal": "Open the interactive command terminal.",
            "panel-expand": "Expand the terminal to half the window or restore its height.",
            "panel-hide": "Hide the bottom panel and reclaim workspace.",
            "stac-open": "Open the STAC catalog and map workspace.",
            "code-platform": "Open the Code workspace.",
            "jira-platform": "Open the Jira workspace.",
            "aws-platform": "Open S3 storage.",
            "harbor-platform": "Open the Harbor registry.",
        }
        for widget in self.query(Button):
            if not widget.tooltip:
                widget.tooltip = descriptions.get(widget.id, str(widget.label))

    def _open_context_actions(self):
        if self.raster_context and self.terrain_visible():
            self.open_raster_actions()
            return
        from .context_actions import ContextActions
        self.query_one(JiraAuthPanel).hide()
        self.query_one("#auth-panel").display = False
        from .stac_browser import StacProfiles
        profiles = self.query(StacProfiles)
        if profiles:
            profiles.first().display = False
        existing = self.query(ContextActions)
        if existing:
            existing.first().remove()
            self.query_one("#context-actions", Button).remove_class("menu-open")
            self._render_platform()
            return
        self.screen.mount(ContextActions(self))
        self.query_one("#context-actions", Button).add_class("menu-open")
        self._render_platform()

    def _open_information(self, mode="view"):
        from .information_panel import InformationPanel
        existing = self.screen.query(InformationPanel)
        if existing:
            panel = existing.first()
            if panel.mode == mode:
                panel.remove()
            else:
                panel.set_mode(mode)
        else:
            self.screen.mount(InformationPanel(self, mode=mode))

    def action_show_logs(self):
        self._open_information(mode="logs")

    def action_copy_logs(self):
        """Same sanitized clipboard export from Harbor, S3, STAC and Apps."""
        from . import runtime_logs
        from .clipboard import copy_text
        text = runtime_logs.format_logs(runtime_logs.snapshot())
        provider = copy_text(self, text)
        self.notify("Logs copied via " + provider if provider != "terminal-unverified"
                    else "Log clipboard request sent to Kitty (unverified).",
                    severity="information")

    def action_find_actions(self):
        if not isinstance(self.screen, FindPalette):
            self.push_screen(FindPalette(self, "actions"))

    async def on_button_pressed(self, event):
        name = event.button.id
        if name in ("desktop-manager", "code-platform"):
            event.stop()
            self.switch_platform("code")
            return
        if name == "jira-platform":
            event.stop()
            self.switch_platform("jira")
            return
        if name == "context-actions":
            self._open_context_actions()
            return
        if name == "workspace-info":
            event.stop()
            self._open_information()
            return
        if name == "workspace-logs":
            event.stop()
            self.action_show_logs()
            return
        if name == "shortcut-settings":
            self.push_screen(ShortcutSettings())
            return
        if name == "global-find":
            self.action_find_text()
            return
        if name == "diagnostic-history":
            self._open_diagnostic_history()
            return
        if name == "copy-diagnostics":
            self._copy_diagnostics()
            return
        self._diagnostic_tick("button")
        if name == "stac-open":
            self.switch_platform("stac")
            return
        if name == "harbor-platform":
            self.switch_platform("harbor")
        elif name == "aws-platform":
            self.switch_platform("aws")
        elif name in ("auth-toggle", "auth-close"):
            self.action_toggle_auth()
        elif name == "auth-connect":
            self.run_worker(self._connect_current(), group="auth-platform", exclusive=True)
        elif name == "auth-previous":
            if self.active_platform == "aws" and self.history:
                self.history_index = (self.history_index + 1) % len(self.history)
                for key, value in self.history[self.history_index].items():
                    field = self.query("#auth-" + key)
                    if field:
                        field.first().value = value
                self._auth_status("Restored non-secret connection settings.")
            else:
                self._auth_status("No saved AWS connection.")
        elif name == "auth-clear-history":
            try:
                history.clear()
                self.history = []
                self._auth_status("Saved AWS connection history cleared.")
            except OSError:
                self._auth_status("Could not clear AWS connection history.")
        elif name in ("auth-configure", "auth-sso"):
            self.run_worker(self._external_auth(name), group="auth-platform", exclusive=True)
        else:
            await super().on_button_pressed(event)

    async def _external_auth(self, name):
        executable = shutil.which("aws")
        if not executable:
            self._auth_status("AWS CLI is not installed.")
            return
        profile = self.query_one("#auth-profile", Input).value.strip()
        args = [executable, "configure"] if name == "auth-configure" else [executable, "sso", "login", "--use-device-code"]
        if profile:
            args.extend(["--profile", profile])
        with self.suspend():
            result = subprocess.run(args, check=False)
        self._auth_status("AWS CLI completed; choose Connect." if result.returncode == 0 else "AWS CLI did not complete.")

    async def _connect_current(self):
        self._auth_status("Connecting...")
        try:
            if self.active_platform == "aws":
                await self._connect_aws()
            else:
                await self._connect_harbor()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if self.active_platform == "harbor":
                from .harbor.diagnostics import report_error
                message = report_error(exc)
                self._auth_status(message)
                self.notify(message, severity="error", timeout=12)
            else:
                self._auth_status("Connection failed: " + type(exc).__name__ +
                                  (": " + str(exc) if isinstance(exc, ValueError) else ". Verify credentials and network."))
            self.log_event("authentication", "failed", error_code=type(exc).__name__)

    async def _connect_aws(self):
        source = self.query_one("#auth-source", Select).value
        profile = self.query_one("#auth-profile", Input).value.strip() if source in ("profile", "sso") else ""
        region = self.query_one("#auth-region", Input).value.strip()
        endpoint = self.query_one("#auth-endpoint", Input).value.strip()
        bucket = self.query_one("#auth-bucket", Input).value.strip()
        check_endpoint(endpoint)
        if source in ("profile", "sso") and not profile:
            raise ValueError("Select an AWS named profile.")
        if source == "manual":
            access = self.query_one("#auth-key", Input).value.strip()
            secret = self.query_one("#auth-secret", Input).value
            token = self.query_one("#auth-token", Input).value
            if not access or not secret:
                raise ValueError("Both access key and secret are required.")
            import boto3
            session = boto3.Session(aws_access_key_id=access, aws_secret_access_key=secret,
                                    aws_session_token=token or None, region_name=region or None)
            cloud = await asyncio.to_thread(Cloud, None, region, endpoint, session=session)
        else:
            cloud = await asyncio.to_thread(Cloud, profile, region, endpoint)
        credentials = await asyncio.to_thread(cloud.session.get_credentials)
        if credentials is None:
            raise ValueError("No AWS credentials found. Choose a configured profile or AWS configure.")
        if source == "environment" and credentials.method != "env":
            raise ValueError("Environment credentials are unavailable; choose Default chain instead.")
        cloud.auth_method = credentials.method
        cloud.initial_bucket = bucket
        if not endpoint:
            await asyncio.to_thread(cloud.identity)
        self.cloud = cloud
        self.aws_connected = True
        self.mode = "buckets"
        self.inventories.clear()
        for field in ("key", "secret", "token"):
            self.query_one("#auth-" + field, Input).value = ""
        try:
            history.remember({"profile": profile, "region": region, "endpoint": endpoint, "bucket": bucket})
            self.history = history.load()
        except OSError:
            self.notify("Connected; connection history could not be saved.", severity="warning")
        self.query_one("#status", Static).update(self._connection_label())
        self.query_one("#auth-panel").display = False
        self._render_platform()
        self._auth_status("Connected with " + credentials.method)
        self.log_event("authentication", "succeeded", authentication_method=credentials.method)
        self.bucket, self.prefix = "", ""
        self.query_one("#open-bucket-name", Input).value = bucket
        if bucket:
            if self.use_target():
                await self.show_objects()
        else:
            self.query_one("#path", Static).update("S3 / Buckets")
            await self.show_buckets()

    async def _connect_harbor(self):
        source = self.query_one("#auth-source", Select).value
        registry = self.query_one("#auth-registry", Input).value.strip()
        url = registry if "://" in registry else "https://" + registry
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.path not in ("", "/") or parsed.query or parsed.fragment:
            raise ValueError("Enter a valid HTTPS registry hostname or URL.")
        username = self.query_one("#auth-username", Input).value.strip()
        secret = ""
        if source == "docker":
            found = docker_credentials(parsed.netloc)
            if found:
                username, secret = found
        elif source == "environment":
            username = os.environ.get("HARBOR_USERNAME", "")
            secret = os.environ.get("HARBOR_SECRET", "")
        elif source == "manual":
            secret = self.query_one("#auth-secret", Input).value
        if not username or not secret:
            raise ValueError("No Harbor credentials found in selected source. Choose manual credentials.")
        candidate = Harbor(url, username, secret)
        try:
            await candidate.projects()
        except Exception:
            await candidate.client.aclose()
            raise
        holder = self.query_one("#harbor-holder")
        old = self.harbor_pane
        if old is not None:
            await old.remove()
        pane = HarborPane(candidate, credentials=(username, secret))
        await holder.mount(pane)
        self.harbor_pane = pane
        self.registry = registry
        self.query_one("#auth-secret", Input).value = ""
        self.query_one("#auth-panel").display = False
        self._render_platform()
        self._auth_status("Harbor connected with " + source)
        self.log_event("authentication", "succeeded", resource="harbor", authentication_method=source)

    async def show_buckets(self):
        # AwsBrowser's inherited mount handler also runs in Textual; never
        # perform discovery until the user actually connects.
        if not self.aws_connected:
            self.mode, self.bucket, self.prefix = "buckets", "", ""
            self.rows = []
            self.render_rows()
            self.query_one("#status", Static).update("Not connected | Choose Authentication above")
            self.query_one("#path", Static).update("S3 / Not connected")
            return
        await super().show_buckets()

    async def action_back(self):
        if self.active_platform == "harbor":
            if self.harbor_pane and self.harbor_pane.harbor:
                await self.harbor_pane.action_back()
            return
        await super().action_back()

    async def action_refresh(self):
        if self.active_platform == "harbor":
            if self.harbor_pane and self.harbor_pane.harbor:
                await self.harbor_pane.action_refresh()
            return
        if self.aws_connected:
            await super().action_refresh()

    def action_explorer_actions(self):
        if self.active_platform == "harbor":
            if self.harbor_pane and self.harbor_pane.harbor:
                self.harbor_pane.action_manage()
            else:
                self.action_toggle_auth()
            return
        super().action_explorer_actions()

    def action_harbor_manage(self):
        if self.active_platform == "harbor" and self.harbor_pane and self.harbor_pane.harbor:
            self.harbor_pane.action_manage()

    def action_harbor_tree(self):
        if self.active_platform == "harbor" and self.harbor_pane and self.harbor_pane.harbor:
            self.harbor_pane.action_tree()

    def action_harbor_pull(self):
        if self.active_platform == "harbor" and self.harbor_pane and self.harbor_pane.harbor:
            self.harbor_pane.run_worker(self.harbor_pane.action_pull(), group="harbor-pull-setup", exclusive=True)

    def action_harbor_reconnect(self):
        if self.active_platform == "harbor":
            self.query_one("#auth-panel").display = True
            self._render_platform()

    def action_stop_operations(self):
        if self.active_platform == "harbor" and self.harbor_pane:
            self.harbor_pane.stop_loading()
        super().action_stop_operations()

    def _export(self):
        if self.active_platform == "harbor":
            pane = self.harbor_pane
            data = {
                "workspace": "Harbor",
                "registry": pane.harbor.url if pane and pane.harbor else self.registry,
                "connected": bool(pane and pane.harbor),
                "level": pane.level if pane else 0,
                "project": pane.project if pane else "",
                "repository": pane.repo if pane else "",
                "rows": pane.rows if pane else [],
                "selected": pane.selected if pane else None,
                "activity_log": self.activity,
                "harbor_logs": list(pane.support_entries) if pane else [],
                "credentials": "[EXCLUDED]",
            }
            text = json.dumps(data, ensure_ascii=False, indent=2, default=str)
            return redact(text, pane.credentials[1] if pane and pane.credentials else None)
        return super()._export()

    async def dispatch_control(self, control):
        if control == "reconnect":
            self.query_one("#auth-panel").display = True
            self._render_platform()
            return
        if control == "menu":
            self.switch_platform("harbor" if self.active_platform == "aws" else "aws")
            return
        if self.active_platform == "harbor" and control in ("back", "refresh"):
            await (self.action_back() if control == "back" else self.action_refresh())
            return
        if not self.aws_connected and control in (
            "open-bucket", "retry-bucket", "buckets", "identity", "instances",
            "preview-file", "inspect-prefix", "upload", "download", "copy-object",
        ):
            self._auth_status("Connect to S3 using the Authentication dropdown.")
            self.query_one("#auth-panel").display = True
            self._render_platform()
            return
        await super().dispatch_control(control)

    async def execute_terminal(self, command):
        if self.active_platform != "harbor":
            if not self.aws_connected and not command.startswith(("help", "tools", "run ", "install ", "clear")):
                self.query_one("#terminal-output", RichLog).write("Connect to S3 first.")
                return
            await super().execute_terminal(command)
            return
        output = self.query_one("#terminal-output", RichLog)
        args = shlex.split(command)
        if not args:
            return
        name, *rest = args
        if name in ("run", "install", "tools"):
            await super().execute_terminal(command)
            return
        if name == "clear":
            output.clear()
            return
        pane = self.harbor_pane
        try:
            if name == "help":
                value = "pwd | ls | clear | tools | run PROGRAM ARGS | install PACKAGE | Harbor management: click Platform operations"
            elif pane is None or pane.harbor is None:
                value = "Connect to Harbor first using Authentication."
            elif name == "pwd":
                value = pane.harbor.url + "/" + pane.project + ("/" + pane.repo if pane.repo else "")
            elif name == "ls":
                if pane.level == 0:
                    value = await pane.harbor.projects()
                elif pane.level == 1:
                    value = await pane.harbor.repositories(pane.project)
                else:
                    value = await pane.harbor.artifacts(pane.project, pane.repo)
            else:
                value = "Unknown Harbor command. Type help."
            output.write(Panel(redact(json.dumps(value, indent=2, default=str) if not isinstance(value, str) else value),
                               title="❯ " + name, border_style="cyan"))
        except Exception as exc:
            output.write(Panel("Request failed: " + type(exc).__name__, title="❯ " + name, border_style="yellow"))



