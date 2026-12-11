"""Shared Platform TUI workspace selector and support diagnostics."""
from __future__ import annotations

import json
import os
import tempfile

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
        fd, path = tempfile.mkstemp(prefix="platform-support-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(redact(json.dumps(self.diagnostic_view(), indent=2)))
        self.notify("Report saved: " + path)


class WorkspaceMenu(SafeDiagnostics, App):
    TITLE = "Platform TUI"
    CSS = THEME
    BINDINGS = [("q", "quit", "Quit"), Binding("ctrl+shift+c", "copy_view", "Copy view", priority=True)]

    def __init__(self, registry="", profile="", region="", endpoint=""):
        super().__init__()
        self.registry = registry
        self.profile = profile
        self.region = region
        self.endpoint = endpoint
        self.choice = None

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="home-panel"):
            yield Static("PLATFORM TUI  |  Choose a workspace", id="heading")
            yield Static("One terminal, multiple platforms. Choose Harbor or AWS / S3.", classes="muted")
            with Horizontal(classes="row", id="services"):
                yield Button("Harbor Registry\nProjects / repositories / artifacts", id="harbor", variant="primary")
                yield Button("AWS & S3\nBuckets / objects / identity / EC2", id="aws", variant="primary")
            yield Static("Connection settings (no secrets are stored by this screen)", classes="muted")
            with Vertical(id="settings"):
                yield Static("Harbor registry (HTTPS host or URL)")
                yield CopyableInput(value=self.registry, placeholder="registry.example.org", id="registry")
                yield Static("AWS profile (blank = default credential chain)")
                yield CopyableInput(value=self.profile, placeholder="default", id="profile")
                yield Static("AWS region (optional)")
                yield CopyableInput(value=self.region, placeholder="eu-west-1", id="region")
                yield Static("S3-compatible endpoint (optional, HTTPS)")
                yield CopyableInput(value=self.endpoint, placeholder="https://s3.example.org", id="endpoint")
            yield Static("Harbor uses Docker credentials / CLI secret. AWS uses standard AWS profiles or SSO.", classes="muted")
            with Horizontal(classes="row"):
                yield Button("Copy view", id="diagnostic-copy")
                yield Button("Save report", id="diagnostic-save")
        yield Footer()

    def on_button_pressed(self, event):
        choice = event.button.id
        if choice == "diagnostic-copy":
            self.action_copy_view()
            return
        if choice == "diagnostic-save":
            self.action_save_report()
            return
        if choice not in ("aws", "harbor"):
            return
        registry = self.query_one("#registry", Input).value.strip()
        profile = self.query_one("#profile", Input).value.strip()
        region = self.query_one("#region", Input).value.strip()
        endpoint = self.query_one("#endpoint", Input).value.strip()
        if choice == "harbor" and not registry:
            self.notify("Enter the Harbor registry host before opening Harbor.", severity="warning")
            return
        if choice == "aws":
            try:
                check_endpoint(endpoint)
            except ValueError as exc:
                self.notify(str(exc), severity="error")
                return
        self.registry, self.profile, self.region, self.endpoint = registry, profile, region, endpoint
        self.choice = choice
        self.exit()


