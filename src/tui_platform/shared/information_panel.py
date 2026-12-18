"""Shared in-place information and logging panel for all four workspaces."""
from __future__ import annotations

import json
import os
from pathlib import Path

from textual.containers import Vertical, Horizontal
from textual.widgets import Button, Checkbox, Input, Select, Static, TextArea

from .. import runtime_logs


class InformationPanel(Vertical):
    DEFAULT_CSS = """
    InformationPanel {
        layer: foreground2; dock: right; width: 48%; height: 90%;
        background: $surface; border: round #549eaa; padding: 1;
    }
    InformationPanel Horizontal { height: 3; }
    InformationPanel Button { width: 1fr; min-width: 6; }
    InformationPanel TextArea { height: 1fr; }
    InformationPanel #information-log-controls Select { width: 1fr; }
    InformationPanel #information-log-controls Checkbox { width: auto; }
    InformationPanel #information-log-status { height: 1; color: #a4bdc7; }
    """

    def __init__(self, workspace, *, mode="view"):
        super().__init__()
        self.workspace = workspace
        self.mode = mode if mode in ("view", "history", "logs", "diagnostics") else "view"
        self._last_content = None

    def compose(self):
        yield Static("Information | runtime output & diagnostics")
        with Horizontal():
            for key in ("view", "history", "logs", "diagnostics"):
                yield Button(key.title(), id="information-" + key)
        with Horizontal(id="information-log-controls"):
            yield Select(
                [(source, source) for source in (
                    "All", "Harbor", "S3", "STAC", "Jira", "Code Space", "Microsoft VS Code", "Stdout", "Stderr", "Runtime")],
                value="All", allow_blank=False, id="information-log-source")
            yield Select(
                [(level, level) for level in (
                    "All", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")],
                value="All", allow_blank=False, id="information-log-level")
            yield Checkbox("Auto-scroll", value=True, id="information-log-autoscroll")
        yield Input(placeholder="Filter messages", id="information-search")
        yield TextArea("", read_only=True, id="information-content")
        yield Static("", id="information-log-status", markup=False)
        with Horizontal():
            yield Button("Copy view", id="information-copy")
            yield Button("Copy all", id="information-all")
            yield Button("Clear logs", id="information-clear")
            yield Button("Refresh", id="information-refresh")
            yield Button("Close", id="information-close")

    def on_mount(self):
        self.refresh_content()
        self.set_interval(1.0, self._refresh_live_logs)

    def set_mode(self, mode):
        if mode not in ("view", "history", "logs", "diagnostics"):
            return
        self.mode = mode
        self._last_content = None
        self.refresh_content()

    def report(self):
        app = self.workspace
        root = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "tui-platform" / "diagnostics"
        events = []
        for path in sorted(root.glob("????-??-??.jsonl")):
            try:
                for line in path.read_text().splitlines():
                    try:
                        event = json.loads(line)
                        if isinstance(event, dict):
                            events.append(event)
                    except ValueError:
                        continue
            except OSError:
                continue
        return {
            "view": app._diagnostic_snapshot(),
            "history": events,
            "logs": runtime_logs.snapshot(),
            "diagnostics": {
                "events": getattr(app, "_diagnostic_events", []),
                "history_write_failed": bool(getattr(app, "_diagnostic_write_failed", False)),
            },
        }

    def _filtered_logs(self):
        source = self.query_one("#information-log-source", Select).value
        level = self.query_one("#information-log-level", Select).value
        term = self.query_one("#information-search", Input).value.casefold()
        events = runtime_logs.snapshot(source=source, level=level)
        if term:
            events = [entry for entry in events
                      if term in runtime_logs.format_logs([entry]).casefold()]
        return events

    def _log_text(self):
        return runtime_logs.format_logs(self._filtered_logs())

    def _refresh_live_logs(self):
        if self.mode == "logs" and self.is_mounted and self.display:
            self.refresh_content()

    def refresh_content(self):
        if not self.is_mounted:
            return
        logging_mode = self.mode == "logs"
        self.query_one("#information-log-controls").display = logging_mode
        self.query_one("#information-clear", Button).display = logging_mode
        self.query_one("#information-copy", Button).label = "Copy logs" if logging_mode else "Copy view"
        self.query_one("#information-all", Button).label = "Copy all logs" if logging_mode else "Copy all"
        if logging_mode:
            entries = self._filtered_logs()
            content = runtime_logs.format_logs(entries)
            self.query_one("#information-log-status", Static).update(
                f"{len(entries)} entries · last 500 runtime messages · credential-safe export")
        else:
            data = self.report()[self.mode]
            term = self.query_one("#information-search", Input).value.casefold()
            if term and isinstance(data, list):
                data = [entry for entry in data if term in json.dumps(entry).casefold()]
            content = json.dumps(data, indent=2)
            self.query_one("#information-log-status", Static).update("")
        content = content or ("No matching runtime logs." if logging_mode else "")
        if self._last_content == (self.mode, content):
            return
        self._last_content = (self.mode, content)
        area = self.query_one("#information-content", TextArea)
        area.load_text(content)
        if logging_mode and self.query_one("#information-log-autoscroll", Checkbox).value:
            area.scroll_end(animate=False)

    def on_input_changed(self, event):
        if event.input.id == "information-search":
            self.refresh_content()

    def on_select_changed(self, event):
        if event.select.id in ("information-log-source", "information-log-level"):
            self.refresh_content()

    def on_checkbox_changed(self, event):
        if event.checkbox.id == "information-log-autoscroll" and event.value:
            self.query_one("#information-content", TextArea).scroll_end(animate=False)

    def on_button_pressed(self, event):
        key = event.button.id or ""
        if not key.startswith("information-"):
            return
        event.stop()
        key = key.removeprefix("information-")
        if key == "close":
            self.remove()
        elif key == "copy":
            from ..clipboard import copy_text
            text = self._log_text() if self.mode == "logs" else self.query_one("#information-content", TextArea).text
            provider = copy_text(self.workspace, text)
            if self.mode == "logs":
                self.query_one("#information-log-status", Static).update(
                    "Clipboard: " + ("terminal fallback (unverified)" if provider == "terminal-unverified" else provider))
        elif key == "all":
            from ..clipboard import copy_text
            text = (runtime_logs.format_logs(runtime_logs.snapshot()) if self.mode == "logs"
                    else json.dumps(self.report(), indent=2))
            copy_text(self.workspace, text)
        elif key == "clear":
            if self.mode == "logs":
                runtime_logs.clear()
                self._last_content = None
                self.refresh_content()
        else:
            if key != "refresh":
                self.set_mode(key)
            else:
                self._last_content = None
                self.refresh_content()

