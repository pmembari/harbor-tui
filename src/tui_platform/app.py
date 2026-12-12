"""Shared TUI Platform workspace selector and support diagnostics."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from textual import events

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Header, Footer, Static, Input, Button

from .harbor.support import native_copy, redact, save_report, clipboard_status, plain
from .aws import check_endpoint

from .harbor.support import CopyableInput

THEME = """
Screen { background: #10151c; color: #e5e7eb; }
Header, Footer { background: #171d25; color: #5eead4; }
#toolbar, #home-panel { padding: 1 2; background: #171d25; height: auto; }
#heading { color: #5eead4; text-style: bold; height: auto; }
.muted { color: #a0aab8; height: auto; }
Input { background: #10151c; color: #e5e7eb; border: round #475569; }
Input:focus { border: round #5eead4; }
Button { background: #24303c; color: #e5e7eb; border: round #475569; }
Button:hover { background: #334155; color: #ffffff; }
Button:focus { border: round #5eead4; }
Button.-primary { background: #164e63; color: #f0fdfa; border: round #5eead4; }
.row { height: auto; margin: 1 0; }
.row Button { width: 1fr; min-width: 13; }
#services Button { height: 5; }
DataTable { height: 2fr; margin: 1 2 0 2; background: #171d25; border: round #334155; }
DataTable > .datatable--header { background: #24303c; color: #5eead4; text-style: bold; }
DataTable > .datatable--cursor { background: #244b4b; color: #f1f5f9; }
#details { height: 1fr; margin: 1 2; padding: 0 1; background: #171d25; border: round #334155; }
#status, #path { height: auto; color: #a0aab8; }
#settings { height: auto; }
#settings Input { width: 1fr; }
"""


class SafeDiagnostics:
    """Explicit allowlist for connection screens; never serialize credential inputs."""

    def diagnostic_view(self):
        fields = {}
        for name in ("registry", "profile", "region", "endpoint", "bucket"):
            matches = self.query("#" + name)
            if matches:
                fields[name] = matches.first().value
        status = self.query("#auth-status")
        return {"screen": type(self).__name__, "fields": fields,
                "status": plain(status.first().render()) if status else "",
                "credentials": "[EXCLUDED]"}

    def action_copy_view(self):
        value = redact(json.dumps(self.diagnostic_view(), indent=2))
        path = save_report(value)
        provider = native_copy(value)
        if provider:
            self.notify("Copied via " + provider + " | Backup: " + path)
        else:
            self.copy_to_clipboard(value)
            self.notify("Clipboard unverified. Report: " + path, timeout=15)

    def action_save_report(self):
        fd, path = tempfile.mkstemp(prefix="support-platform-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(redact(json.dumps(self.diagnostic_view(), indent=2)))
        self.notify("Report saved: " + path)


class WorkspaceMenu(SafeDiagnostics, App):
    TITLE = "TUI Platform"
    CSS = THEME + """
    #home-panel { height: 1fr; align: center middle; }
    #services { width: 100%; height: auto; align: center middle; }
    .workspace-card { width: 36; height: auto; margin: 0 2; border: round #334155; align: center middle; }
    .workspace-card:hover { border: round #5eead4; }
    .workspace-icon { width: 30; height: 15; }
    #services Button { width: 100%; height: 3; }
    #harbor-connection { width: 70%; height: auto; }
    """
    BINDINGS = [("q", "quit", "Quit"), Binding("ctrl+shift+c", "copy_view", "Copy view", priority=True)]

    def __init__(self, registry="", profile="", region="", endpoint=""):
        super().__init__()
        self.registry = registry
        self.profile = profile
        self.region = region
        self.endpoint = endpoint
        self.choice = None

    def compose(self) -> ComposeResult:
        from .aws.app import native_backend, TGPImage, SixelImage
        backend = native_backend()
        image_type = TGPImage if backend == "kitty" else SixelImage if backend == "sixel" else None
        yield Header()
        with Vertical(id="home-panel"):
            yield Static("Choose a workspace", id="heading")
            with Horizontal(id="services"):
                for choice, label in (("harbor", "Harbor"), ("aws", "S3 Object Storage")):
                    with Vertical(classes="workspace-card"):
                        path = Path(__file__).parent / "assets" / (choice + ".jpg")
                        if image_type is not None and path.is_file():
                            yield image_type(str(path), id=choice + "-icon", classes="workspace-icon")
                        yield Button(label, id=choice, variant="primary")
            with Vertical(id="harbor-connection"):
                yield Static("Harbor registry (HTTPS host or URL)")
                yield CopyableInput(value=self.registry, placeholder="registry.example.org", id="registry")
                with Horizontal(classes="row"):
                    yield Button("Back", id="workspace-back")
                    yield Button("Continue", id="harbor-connect", variant="primary")
        yield Footer()

    def on_mount(self):
        self.query_one("#harbor-connection").display = False

    def on_click(self, event: events.Click):
        widget = event.widget
        if widget is not None and widget.id in ("harbor-icon", "aws-icon"):
            self.choose_workspace(widget.id.removesuffix("-icon"))

    def choose_workspace(self, choice):
        if choice == "harbor":
            self.query_one("#services").display = False
            self.query_one("#harbor-connection").display = True
            self.query_one("#registry").focus()
        elif choice == "aws":
            self.choice = "aws"
            self.exit()

    def on_button_pressed(self, event):
        choice = event.button.id
        if choice in ("harbor", "aws"):
            self.choose_workspace(choice)
        elif choice == "workspace-back":
            self.query_one("#harbor-connection").display = False
            self.query_one("#services").display = True
        elif choice == "harbor-connect":
            registry = self.query_one("#registry", Input).value.strip()
            if not registry:
                self.notify("Enter the Harbor registry host.", severity="warning")
                return
            self.registry = registry
            self.choice = "harbor"
            self.exit()
