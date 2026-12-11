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
from textual.widgets import Header, Footer, DataTable, Input, Static
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button
from .client import Harbor, artifact_kind
from .pull import probe_clients, resolve_pull
from .auth import docker_credentials

log = logging.getLogger('harbor_tui')

class PullDialog(ModalScreen):
    def __init__(self, command, destination=None):
        super().__init__()
        self.command = command
        self.destination = destination

    def compose(self):
        with VerticalScroll():
            yield Static("Run locally? Authenticate the selected client first.\n" + shlex.join(self.command), markup=False)
            if self.destination is not None:
                yield Static("Download directory", markup=False)
                yield Input(value=str(self.destination), id="destination")
            yield Button("Pull", id="yes", variant="primary")
            yield Button("Cancel", id="no")

    def on_button_pressed(self, event):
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

class Browser(App):
    TITLE = "Harbor TUI"
    BINDINGS = [("escape", "back", "Back"), ("r", "refresh", "Refresh"), ("p", "pull", "Pull"), ("c", "clients", "Clients"), ("q", "quit", "Quit")]
    CSS = "DataTable { height: 2fr; } #details { height: 1fr; border: solid $primary; }"
    def __init__(self, harbor, engine, destination):
        super().__init__()
        self.harbor = harbor
        self.engine = engine
        self.destination = destination
        self.level = 0
        self.project = ""
        self.repo = ""
        self.rows = []
        self.selected = None
        self.generation = 0

    def compose(self) -> ComposeResult:
        yield Header()
        yield Input(placeholder="Filter current view")
        yield DataTable(cursor_type="row")
        with VerticalScroll(id="details"):
            yield Static("", id="metadata", markup=False)
        yield Footer()

    async def on_mount(self):
        await self.load()

    async def load(self):
        self.generation += 1
        generation = self.generation
        self.selected = None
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
            self.rows = rows
            self.render_rows()
            self.query_one("#metadata", Static).update("Select a row to inspect metadata.")
        except Exception as exc:
            self.rows = []
            self.render_rows()
            status = getattr(getattr(exc, "response", None), "status_code", None)
            log.warning("Registry operation failed: %s HTTP %s", type(exc).__name__, status)
            self.query_one("#metadata", Static).update(f"Registry request failed: HTTP {status}" if status else "Registry request failed: " + type(exc).__name__)

    def render_rows(self):
        table = self.query_one(DataTable)
        table.clear(columns=True)
        self.selected = None
        self.sub_title = ["Projects", self.project, self.repo][self.level]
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
                cells = (", ".join(t["name"] for t in row.get("tags") or []) or "(untagged)", artifact_kind(row), row.get("digest", ""), row.get("push_time", ""))
            table.add_row(*cells, key=str(i))

    def on_input_changed(self, event):
        self.render_rows()

    def on_data_table_row_highlighted(self, event):
        if event.row_key.value is not None and int(event.row_key.value) < len(self.rows):
            self.selected = self.rows[int(event.row_key.value)]
            self.query_one("#metadata", Static).update(json.dumps(self.selected, indent=2))

    async def on_data_table_row_selected(self, event):
        row = self.rows[int(event.row_key.value)]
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
            except (OSError, ValueError) as exc:
                log.warning("Pull preparation failed: %s", type(exc).__name__)
                self.notify("Could not prepare download destination or client", severity="error")
        self.push_screen(PullDialog(command, self.destination if kind != "Image" else None), confirmed)

    def run_pull(self, command):
        with self.suspend():
            result = subprocess.run(command, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            log.info("Pull client=%s exit=%s", Path(command[0]).name, result.returncode)
            print("Exit code:", result.returncode)
            input("Press Enter to return...")
    
    async def on_unmount(self):
        await self.harbor.client.aclose()

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--registry", required=True)
    parser.add_argument("--username")
    parser.add_argument("--download-dir", default=os.getenv("HARBOR_DOWNLOAD_DIR") or "harbor-downloads", help="Default local artifact download directory")
    parser.add_argument("--debug", action="store_true", help="Enable private diagnostic log")
    parser.add_argument("--engine", choices=["auto", "docker", "podman"], default="auto")
    args = parser.parse_args()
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
    Browser(Harbor(url, username, secret), args.engine, args.download_dir).run()
