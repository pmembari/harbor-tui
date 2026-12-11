import argparse
import getpass
import logging
from pathlib import Path
import json
import os
import shlex
import asyncio
import subprocess
from urllib.parse import urlsplit

from textual.app import App, ComposeResult
from textual.binding import Binding
from collections import deque
from rich.console import Console
import io
from textual.widgets import Header, Footer, DataTable, Input, Static
from textual.containers import VerticalScroll, Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button
from .client import Harbor, artifact_kind
from .pull import probe_clients, resolve_pull
from .auth import docker_credentials, docker_config_path
from .management import Management
from .explorer import RegistryExplorer
from .diagnostics import report_error, empty_projects, SESSION_HINT
from rich.text import Text
from rich.syntax import Syntax
import httpx

log = logging.getLogger('harbor_tui')

class DirectoryPicker(ModalScreen):
    BINDINGS = [("escape", "cancel", "Cancel")]
    def __init__(self, initial):
        super().__init__()
        self.current = Path(initial or ".").expanduser().absolute()
        while not self.current.is_dir() and self.current != self.current.parent:
            self.current = self.current.parent
        self.entries = []

    def compose(self):
        with Vertical(id="directory-panel"):
            yield Static("Select download directory", classes="panel-title")
            yield Input(value=str(self.current), id="local-path")
            with Horizontal(classes="dialog-actions"):
                yield Button("Home", id="home")
                yield Button("Up", id="up")
                yield Button("Go", id="go")
            yield DataTable(id="folders", cursor_type="row")
            yield Input(placeholder="New folder name", id="new-folder")
            with Horizontal(classes="dialog-actions"):
                yield Button("Create folder", id="mkdir")
                yield Button("Cancel", id="cancel")
                yield Button("Use folder", id="choose", variant="primary")

    def on_mount(self):
        self.refresh_folders()

    def refresh_folders(self):
        try:
            entries = sorted((p for p in self.current.iterdir() if p.is_dir()), key=lambda p: p.name.casefold())
        except OSError:
            self.notify("Cannot read directory", severity="error")
            return
        self.entries = entries
        self.query_one("#local-path", Input).value = str(self.current)
        table = self.query_one("#folders", DataTable)
        table.clear(columns=True)
        table.add_column("Directories")
        for i, path in enumerate(entries):
            table.add_row("▸ " + path.name, key=str(i))

    def navigate(self, path):
        try:
            path = Path(path).expanduser().resolve()
            if not path.is_dir():
                raise ValueError()
            previous = self.current
            self.current = path
            try:
                list(path.iterdir())
            except OSError:
                self.current = previous
                raise
            self.refresh_folders()
        except (OSError, ValueError, RuntimeError):
            self.notify("Directory is unavailable", severity="error")

    def on_data_table_row_selected(self, event):
        index = int(event.row_key.value) if event.row_key.value is not None else -1
        if 0 <= index < len(self.entries):
            self.navigate(self.entries[index])

    def on_input_submitted(self, event):
        if event.input.id == "local-path":
            self.navigate(event.value)

    def action_cancel(self):
        self.dismiss(None)

    def on_button_pressed(self, event):
        action = event.button.id
        if action == "cancel":
            self.dismiss(None)
        elif action == "home":
            self.navigate(Path.home())
        elif action == "up":
            self.navigate(self.current.parent)
        elif action == "go":
            self.navigate(self.query_one("#local-path", Input).value)
        elif action == "choose":
            self.dismiss(str(self.current))
        elif action == "mkdir":
            name = self.query_one("#new-folder", Input).value.strip()
            if not name or name in (".", "..") or Path(name).name != name:
                self.notify("Enter a single folder name", severity="error")
                return
            try:
                path = self.current / name
                path.mkdir()
                self.navigate(path)
                self.query_one("#new-folder", Input).value = ""
            except OSError:
                self.notify("Could not create folder", severity="error")

class PullDialog(ModalScreen):
    def __init__(self, command, destination=None, artifact='', kind='OCI'):
        super().__init__()
        self.command = command
        self.destination = destination
        self.artifact = artifact
        self.kind = kind

    def compose(self):
        with VerticalScroll(id="pull-panel"):
            yield Static("↓  Pull artifact", classes="panel-title")
            yield Static("Review the artifact and destination before downloading.", classes="muted")
            for label, value in (("Artifact", self.artifact), ("Type", self.kind), ("Client", Path(self.command[0]).name.upper()), ("Protocol", "OCI / Registry V2")):
                with Horizontal(classes="field"):
                    yield Static(label, classes="field-label")
                    yield Static(value, classes="field-value", markup=False)
            if self.destination is not None:
                yield Static("Download directory", classes="muted")
                with Horizontal(id="destination-row"):
                    yield Input(value=str(self.destination), id="destination")
                    yield Button("Browse…", id="browse")
                yield Static("Directories are created after confirmation.", classes="muted")
            else:
                yield Static("Destination: local container image store", classes="muted")
            yield Static("The selected client must already be authenticated.", classes="muted")
            with Horizontal(classes="dialog-actions"):
                yield Button("Cancel", id="no")
                yield Button("Pull artifact", id="yes", variant="primary")

    def on_button_pressed(self, event):
        if event.button.id == "browse":
            field = self.query_one("#destination", Input)
            self.app.push_screen(DirectoryPicker(field.value), lambda path: setattr(field, "value", path) if path is not None else None)
            return
        if event.button.id != "yes":
            self.dismiss(None)
        elif self.destination is None:
            self.dismiss(True)
        else:
            value = self.query_one("#destination", Input).value.strip()
            if not value:
                self.notify("Enter a download directory", severity="error")
                return
            self.dismiss(value)

class ReconnectDialog(ModalScreen):
    def __init__(self, username, registry=None):
        super().__init__()
        self.username = username
        self.registry = registry

    def compose(self):
        with VerticalScroll(id="pull-panel"):
            yield Static("＋ Registry connection" if self.registry is not None else "↻ Refresh registry access", classes="panel-title")
            if self.registry is not None:
                yield Static("Registry URL (HTTPS)")
                yield Input(value=self.registry, id="registry-url")
            yield Static("Username")
            yield Input(value=self.username, placeholder="Harbor username", id="reconnect-user")
            yield Static("OCI token / Harbor CLI secret (optional)")
            yield Input(password=True, placeholder="Leave blank to reuse Docker credentials", id="reconnect-secret")
            yield Static("Docker configuration (directory or config.json)")
            with Horizontal(id="docker-path-row"):
                yield Input(value=str(docker_config_path()), id="docker-path")
                yield Button("Browse", id="browse-docker")
            yield Static("Reload Docker uses this configuration; Connect uses the secret if entered.", classes="muted")
            if self.registry is None:
                yield Static(SESSION_HINT, classes="muted")
            with Horizontal(classes="dialog-actions"):
                yield Button("Reload Docker", id="saved")
                yield Button("Cancel", id="cancel")
                yield Button("Connect", id="connect", variant="primary")

    async def on_button_pressed(self, event):
        if event.button.id == "cancel":
            self.dismiss(None)
            return
        if event.button.id == "browse-docker":
            field = self.query_one("#docker-path", Input)
            self.app.push_screen(DirectoryPicker(str(docker_config_path(field.value).parent)), lambda path: setattr(field, "value", path) if path is not None else None)
            return
        url = self.app.harbor.url
        if self.registry is not None:
            raw = self.query_one("#registry-url", Input).value.strip()
            try:
                parsed = urlsplit(raw if "://" in raw else "https://" + raw)
                if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None or parsed.password is not None or parsed.path not in ("", "/") or parsed.query or parsed.fragment or any(c.isspace() for c in raw):
                    raise ValueError()
                _ = parsed.port
                url = "https://" + parsed.netloc
            except ValueError:
                self.notify("Enter a valid HTTPS registry origin", severity="error")
                return
        user = self.query_one("#reconnect-user", Input).value.strip()
        secret = self.query_one("#reconnect-secret", Input).value
        if event.button.id == "saved" or not secret:
            try:
                location = self.query_one("#docker-path", Input).value.strip()
                path = docker_config_path(location)
                if not path.is_file():
                    self.notify("Docker config.json not found. Select its directory or file.", severity="error")
                    log.warning("Docker authentication: configuration not found")
                    return
                saved = await asyncio.to_thread(docker_credentials, urlsplit(url).netloc, location)
            except Exception as exc:
                log.warning("Docker credential lookup failed: %s", type(exc).__name__)
                self.notify("Unable to read Docker configuration or credential helper.", severity="error")
                return
            if not saved or (user and saved[0] != user):
                log.warning("Docker authentication: no matching registry credentials")
                self.notify("No matching Docker credentials. Run docker login or enter a CLI secret.", severity="error")
                return
            self.query_one("#reconnect-secret", Input).value = ""
            log.info("Authentication source: Docker configuration; validating registry access")
            self.dismiss((url, saved) if self.registry is not None else saved)
        elif user and secret:
            self.query_one("#reconnect-secret", Input).value = ""
            log.info("Authentication source: manually entered CLI secret; validating registry access")
            self.dismiss((url, (user, secret)) if self.registry is not None else (user, secret))
        else:
            self.notify("Username and secret required", severity="error")



class SupportLogs(ModalScreen):
    BINDINGS = [("escape", "close", "Close")]
    DEFAULT_CSS = """
    SupportLogs { align: center middle; }
    #support-panel { width: 94%; height: 90%; background: $surface; border: round $primary; padding: 1; }
    #support-entries { height: 1fr; }
    """
    def __init__(self, entries, snapshot):
        super().__init__()
        self.entries = entries
        self.snapshot = snapshot

    def compose(self):
        with Vertical(id="support-panel"):
            yield Static("◇ Diagnostic logs — click an entry to copy", classes="panel-title")
            yield Static("Review internal metadata before sharing. Authentication fields are excluded.")
            yield DataTable(id="support-entries", cursor_type="row")
            with Horizontal(classes="dialog-actions"):
                yield Button("Copy logs", id="copy-logs")
                yield Button("Copy view", id="copy-view")
                yield Button("Close", id="close-support")

    def on_mount(self):
        table = self.query_one(DataTable)
        table.add_columns("Level", "Message")
        for i, (level, message) in enumerate(self.entries):
            table.add_row(Text(level, style={"ERROR":"red","WARNING":"yellow","INFO":"cyan"}.get(level,"white")), Text(message), key=str(i))

    def on_data_table_row_selected(self, event):
        level, message = self.entries[int(event.row_key.value)]
        self.app.copy_support(f"[{level}] {message}")

    def on_button_pressed(self, event):
        if event.button.id == "copy-logs":
            self.app.copy_support("\n".join(f"[{level}] {message}" for level, message in self.entries))
        elif event.button.id == "copy-view":
            self.app.copy_support(self.snapshot)
        elif event.button.id == "close-support":
            self.dismiss()

    def action_close(self):
        self.dismiss()


class SupportHandler(logging.Handler):
    def __init__(self, entries):
        super().__init__(logging.INFO)
        self.entries = entries

    def emit(self, record):
        # Keep only event templates, not arbitrary arguments or exception bodies.
        self.entries.append((record.levelname, str(record.msg) if isinstance(record.msg, str) and record.args else record.funcName))


class Browser(App):
    TITLE = "Harbor TUI"
    BINDINGS = [("escape", "back", "Back"), ("r", "refresh", "Refresh"), ("p", "pull", "Pull"), ("c", "clients", "Clients"), ("m", "manage", "Manage"), ("t", "tree", "Tree"), ("a", "reauth", "Reconnect"), ("q", "quit", "Quit"), Binding("ctrl+l", "support_logs", "Logs", priority=True), Binding("ctrl+shift+c", "copy_view", "Copy view", priority=True)]
    CSS = """
    Screen { background: #10151c; color: #e5e7eb; }
    Header { background: #171d25; color: #5eead4; }
    Footer { background: #171d25; color: #aab4c2; }
    #toolbar { height: auto; padding: 1 2; background: #171d25; }
    #connection { height: auto; padding: 0 1; }
    #breadcrumb { height: auto; color: #5eead4; text-style: bold; padding: 0 0 1 0; }
    Input { background: #10151c; color: #e5e7eb; border: round #475569; }
    Input:focus { border: round #5eead4; }
    DataTable { height: 2fr; margin: 1 2 0 2; background: #171d25; border: round #334155; }
    DataTable > .datatable--header { background: #24303c; color: #5eead4; text-style: bold; }
    DataTable > .datatable--cursor { background: #244b4b; color: #f1f5f9; }
    #details { height: 1fr; margin: 1 2; padding: 0 1; background: #171d25; border: round #334155; }
    .panel-title { color: #5eead4; text-style: bold; height: auto; padding: 0 0 1 0; }
    .muted { color: #a0aab8; height: auto; margin: 0 0 1 0; }
    #docker-path-row { height: auto; }
    #docker-path-row Input { width: 1fr; }
    #docker-path-row Button { width: 14; }
    #destination-row { height: auto; }
    #destination-row Input { width: 1fr; }
    #destination-row Button { width: 14; }
    DirectoryPicker { align: center middle; background: #10151c 75%; }
    #directory-panel { width: 90%; max-width: 90; height: 90%; padding: 1 2; background: #171d25; border: round #475569; }
    #folders { height: 1fr; margin: 1 0; }
    ReconnectDialog { align: center middle; background: #10151c 75%; }
    PullDialog { align: center middle; background: #10151c 75%; }
    #pull-panel { width: 90%; max-width: 90; height: auto; max-height: 90%; padding: 1 2; background: #171d25; border: round #475569; }
    .field { height: auto; min-height: 2; }
    .field-label { width: 18; color: #a0aab8; }
    .field-value { width: 1fr; height: auto; text-align: right; color: #e5e7eb; }
    .dialog-actions { height: auto; margin: 1 0 0 0; }
    .dialog-actions Button { width: 1fr; margin: 0 1; }
    Button { background: #24303c; color: #e5e7eb; border: round #475569; }
    Button.-primary { background: #5eead4; color: #10151c; border: round #5eead4; }
    """
    def __init__(self, harbor, engine, destination, credentials=None):
        super().__init__()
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
        log.addHandler(self.support_handler)
        log.setLevel(logging.INFO if log.getEffectiveLevel() > logging.INFO else log.getEffectiveLevel())

    def support_snapshot(self):
        screen = self.screen
        report = {"view": type(screen).__name__, "registry": self.harbor.url,
                  "user": self.credentials[0] if self.credentials else None}
        # Never inspect authentication forms or arbitrary input fields.
        if screen is self.screen_stack[0]:
            report.update(project=self.project, repository=self.repo,
                          filter=self.query_one("#filter", Input).value,
                          rows=[{k: row[k] for k in ("name", "repo_count", "artifact_count", "digest", "push_time") if k in row}
                                for row in self.rows if self.query_one("#filter", Input).value.lower() in json.dumps(row).lower()])
        for selector in ("#connection", "#permission-status", "#explorer-status"):
            for widget in screen.query(selector):
                console = Console(file=io.StringIO(), width=120, color_system=None)
                console.print(widget.render())
                report[selector[1:]] = console.file.getvalue().strip()
        for selector in ("#operation", "#scope", "#kind", "#severity", "#query-view"):
            for widget in screen.query(selector):
                report[selector[1:]] = str(widget.value)
        return json.dumps(report, indent=2)

    def copy_support(self, value):
        try:
            secret = self.credentials[1] if self.credentials else None
            if secret:
                value = value.replace(secret, "[REDACTED]")
            self.copy_to_clipboard(value)
            self.notify("Clipboard copy requested; paste to verify.", severity="information")
        except Exception:
            self.notify("Clipboard unavailable in this terminal.", severity="warning")

    def action_copy_view(self):
        self.copy_support(self.support_snapshot())

    def action_support_logs(self):
        self.push_screen(SupportLogs(list(self.support_entries), self.support_snapshot()))

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="toolbar"):
            yield Static("Projects", id="breadcrumb", markup=False)
            yield Input(placeholder="Search or filter current view", id="filter")
            yield Static("○ Connecting", id="connection")
            with Horizontal(classes="dialog-actions"):
                yield Button("⚙ Platform operations (m)", id="manage")
                yield Button("◇ Registry tree (t)", id="tree")
                yield Button("↻ Reconnect (a)", id="reconnect")
                yield Button("＋ Connection", id="new-connection")
        yield DataTable(cursor_type="row")
        with VerticalScroll(id="details"):
            yield Static("◇ Artifact details", classes="panel-title")
            yield Static("", id="metadata", markup=False)
        yield Footer()

    async def on_mount(self):
        await self.load()

    async def load(self):
        self.generation += 1
        generation = self.generation
        self.selected = None
        self.query_one("#connection", Static).update(Text("↻ Connecting / retrying if needed", style="yellow"))
        self.query_one("#metadata", Static).update("Loading...")
        try:
            if self.level == 0:
                rows = await self.harbor.projects()
            elif self.level == 1:
                rows = await self.harbor.repositories(self.project)
            else:
                rows = await self.harbor.artifacts(self.project, self.repo)
            if generation != self.generation:
                return
            self.query_one("#connection", Static).update(Text("● Connected | " + self.harbor.url + " | " + (self.credentials[0] if self.credentials else "unknown user"), style="green"))
            self.rows = rows
            self.render_rows()
            if self.level == 0 and not rows:
                self.query_one("#connection", Static).update(Text("⚠ Online / authentication unverified", style="yellow"))
                self.query_one("#metadata", Static).update(Text(empty_projects(), style="yellow"))
            else:
                self.query_one("#metadata", Static).update("Select a row to inspect metadata.")
        except Exception as exc:
            if generation != self.generation:
                return
            self.rows = []
            self.render_rows()
            status = getattr(getattr(exc, "response", None), "status_code", None)
            self.query_one("#connection", Static).update(Text("✗ Authentication required — press a" if status == 401 else "✗ Access denied" if status == 403 else "✗ Registry unavailable — press r", style="red"))
            self.query_one("#metadata", Static).update(Text(report_error(exc), style="red"))

    def render_rows(self):
        table = self.query_one(DataTable)
        table.clear(columns=True)
        self.selected = None
        self.sub_title = ["Projects", self.project, self.repo][self.level]
        self.query_one("#breadcrumb", Static).update(" / ".join(["Projects"] + ([self.project] if self.level >= 1 else []) + ([self.repo.removeprefix(self.project + "/")] if self.level >= 2 else [])))
        columns = [("Project", "Repositories"), ("Repository", "Artifacts"), ("Tags / versions", "Type", "Digest", "Pushed")][self.level]
        table.add_columns(*columns)
        term = self.query_one(Input).value.lower()
        for i, row in enumerate(self.rows):
            if term not in json.dumps(row).lower():
                continue
            if self.level == 0:
                cells = (row["name"], str(row.get("repo_count", "")))
            elif self.level == 1:
                cells = (row["name"], str(row.get("artifact_count", "")))
            else:
                cells = (", ".join(t["name"] for t in row.get("tags") or []) or "(untagged)", Text(artifact_kind(row), style={"Image":"cyan","Helm":"magenta","CWL":"green","OCI":"yellow"}.get(artifact_kind(row), "white")), row.get("digest", ""), row.get("push_time", ""))
            table.add_row(*cells, key=str(i))

    def on_input_changed(self, event):
        self.render_rows()

    def on_data_table_row_highlighted(self, event):
        if event.row_key.value is not None and int(event.row_key.value) < len(self.rows):
            self.selected = self.rows[int(event.row_key.value)]
            self.query_one("#metadata", Static).update(Syntax(json.dumps(self.selected, indent=2), "json", theme="monokai", word_wrap=True))

    async def on_data_table_row_selected(self, event):
        index = int(event.row_key.value) if event.row_key.value is not None else -1
        if not 0 <= index < len(self.rows):
            return
        row = self.rows[index]
        if self.level == 0:
            self.project = row["name"]
        elif self.level == 1:
            self.repo = row["name"]
        else:
            return
        self.level += 1
        self.rows = []
        self.query_one(Input).value = ""
        await self.load()

    async def action_back(self):
        if self.level:
            self.level -= 1
            self.rows = []
            self.query_one(Input).value = ""
            await self.load()

    async def action_refresh(self):
        await self.load()

    def on_button_pressed(self, event):
        if event.button.id == "manage":
            self.action_manage()
        elif event.button.id == "tree":
            self.action_tree()
        elif event.button.id == "new-connection":
            self.action_new_connection()
        elif event.button.id == "reconnect":
            self.action_reauth()

    def action_reauth(self):
        if self.credentials is None:
            return
        def confirmed(credentials):
            if credentials is not None:
                self.run_worker(self.reconnect(credentials), group="reconnect", exclusive=True, exit_on_error=False)
        self.push_screen(ReconnectDialog(self.credentials[0]), confirmed)

    def action_new_connection(self):
        def confirmed(choice):
            if choice is not None:
                url, credentials = choice
                self.run_worker(self.reconnect(credentials, url), group="reconnect", exclusive=True, exit_on_error=False)
        self.push_screen(ReconnectDialog("", self.harbor.url), confirmed)

    async def reconnect(self, credentials, url=None):
        candidate = Harbor(url or self.harbor.url, *credentials)
        try:
            if url is not None:
                response = await candidate.client.get("users/current")
                response.raise_for_status()
                if response.json().get("username") != credentials[0]:
                    raise ValueError("Registry identity could not be verified")
            projects = await candidate.projects()
            if not projects and url is None:
                await candidate.client.aclose()
                self.notify(empty_projects() + " Existing session retained.", severity="warning", timeout=15)
                return
        except Exception as exc:
            await candidate.client.aclose()
            message = report_error(exc)
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status == 401:
                message = "Authentication rejected (HTTP 401). " + SESSION_HINT
            elif status == 403:
                message = "Access forbidden (HTTP 403). Check Harbor permissions."
            elif isinstance(exc, httpx.TimeoutException):
                message = "Registry request timed out. Check network connectivity and retry. If your Harbor login expired, " + SESSION_HINT
            log.warning("Registry connection failed: %s", message)
            self.notify(message + " Existing session retained.", severity="error", timeout=15)
            return
        old = self.harbor
        self.harbor, self.credentials = candidate, credentials
        self.generation += 1
        if url is not None:
            self.level = 0
            self.project = self.repo = ""
            self.rows = []
            self.selected = None
            self.query_one("#filter", Input).value = ""
            self.render_rows()
        await old.client.aclose()
        log.info("Registry connection accepted; accessible projects: %d", len(projects))
        self.notify("Registry connection verified" if url is not None else "Registry session refreshed", severity="information")
        await self.load()

    def action_tree(self):
        self.push_screen(RegistryExplorer(self.harbor))

    def action_manage(self):
        if self.credentials is None:
            self.notify("Management requires an authenticated session", severity="error")
            return
        selected = self.selected or {}
        defaults = {
            "project": selected.get("name", "") if self.level == 0 else self.project,
            "repository": selected.get("name", "") if self.level == 1 else self.repo,
            "reference": selected.get("digest", "") if self.level == 2 else "",
        }
        def closed(changed):
            if changed:
                self.run_worker(self.load(), exit_on_error=False)
        self.push_screen(Management(self.harbor.url, self.credentials, self.engine, self.destination, defaults), closed)

    async def action_clients(self):
        clients = await asyncio.to_thread(probe_clients)
        self.query_one("#metadata", Static).update("Local clients (registry authentication not checked):\n" + "\n".join(f"{name}: {status} {path or ''}" for name, (status, path) in clients.items()))

    async def action_pull(self):
        if self.level != 2 or not self.selected:
            return
        item = self.selected
        host = urlsplit(self.harbor.url).netloc
        ref = host + "/" + self.repo
        clients = await asyncio.to_thread(probe_clients)
        try:
            kind = artifact_kind(item)
            command = resolve_pull(kind, ref, item, clients, self.engine, self.destination)
        except ValueError as exc:
            self.notify(str(exc), severity="error")
            return
        def confirmed(choice):
            if choice is None:
                return
            try:
                if kind != "Image":
                    destination = Path(choice).expanduser().resolve()
                    destination.mkdir(parents=True, exist_ok=True)
                    resolved = resolve_pull(kind, ref, item, clients, self.engine, destination)
                    self.run_pull(resolved)
                else:
                    self.run_pull(command)
            except Exception as exc:
                self.notify(report_error(exc), severity="error", timeout=15)
        self.push_screen(PullDialog(command, self.destination if kind != "Image" else None, ref + "@" + item["digest"], kind), confirmed)

    def run_pull(self, command):
        with self.suspend():
            result = subprocess.run(command, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            log.info("Pull client=%s exit=%s", Path(command[0]).name, result.returncode)
            print("Exit code:", result.returncode)
            input("Press Enter to return...")
    
    async def on_unmount(self):
        log.removeHandler(self.support_handler)
        await self.harbor.client.aclose()

def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--registry", required=True)
    parser.add_argument("--username")
    parser.add_argument("--download-dir", default=os.getenv("HARBOR_DOWNLOAD_DIR") or "harbor-downloads", help="Default local artifact download directory")
    parser.add_argument("--debug", action="store_true", help="Enable private diagnostic log")
    parser.add_argument("--engine", choices=["auto", "docker", "podman"], default="auto")
    args = parser.parse_args(argv)
    url = args.registry if "://" in args.registry else "https://" + args.registry
    if urlsplit(url).scheme != "https" or not urlsplit(url).hostname or urlsplit(url).username or urlsplit(url).password:
        parser.error("An HTTPS registry is required")
    log.propagate = False
    log.addHandler(logging.NullHandler())
    if args.debug:
        directory = Path.home() / ".local" / "state" / "harbor-tui"
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(directory / "debug.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        os.fchmod(fd, 0o600)
        handler = logging.StreamHandler(os.fdopen(fd, "a"))
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(handler)
        log.setLevel(logging.DEBUG)
    username = args.username or os.getenv("HARBOR_USERNAME")
    secret = os.getenv("HARBOR_SECRET")
    source = "environment"
    if not secret:
        saved = docker_credentials(urlsplit(url).netloc)
        if saved and (not username or username == saved[0]):
            username, secret = saved
            source = "Docker configuration"
    if not username:
        username = input("Harbor username: ")
    if not secret:
        secret = getpass.getpass("Harbor CLI secret: ")
        source = "prompt"
    log.info("Authentication source: %s", source)
    Browser(Harbor(url, username, secret), args.engine, args.download_dir, (username, secret)).run()
