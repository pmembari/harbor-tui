import argparse
import getpass
import json
import os
import shlex
import shutil
import subprocess
from urllib.parse import urlsplit

from textual.app import App, ComposeResult
from textual.widgets import Header, Footer, DataTable, Input, Static
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button
from .client import Harbor, artifact_kind

class PullDialog(ModalScreen):
    def __init__(self, command):
        super().__init__()
        self.command = command

    def compose(self):
        with VerticalScroll():
            yield Static("Run locally? Authenticate the selected client first.\n" + shlex.join(self.command), markup=False)
            yield Button("Pull", id="yes", variant="primary")
            yield Button("Cancel", id="no")

    def on_button_pressed(self, event):
        self.dismiss(event.button.id == "yes")

class Browser(App):
    TITLE = "Harbor TUI"
    BINDINGS = [("escape", "back", "Back"), ("r", "refresh", "Refresh"), ("p", "pull", "Pull"), ("q", "quit", "Quit")]
    CSS = "DataTable { height: 2fr; } #details { height: 1fr; border: solid $primary; }"
    def __init__(self, harbor, engine):
        super().__init__()
        self.harbor = harbor
        self.engine = engine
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
            self.query_one("#metadata", Static).update(str(exc))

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

    def action_pull(self):
        if self.level != 2 or not self.selected:
            return
        item = self.selected
        host = urlsplit(self.harbor.url).netloc
        ref = host + "/" + self.repo
        digest = item["digest"]
        kind = artifact_kind(item)
        if kind == "Helm":
            tags = item.get("tags") or []
            if not tags:
                self.notify("Helm pull requires a version tag", severity="error")
                return
            command = ["helm", "pull", "oci://" + ref, "--version", tags[0]["name"]]
        elif kind == "Image":
            command = [self.engine, "pull", ref + "@" + digest]
        else:
            command = ["oras", "pull", ref + "@" + digest, "--output", "./harbor-downloads/" + digest.replace(":", "-")]
        if not shutil.which(command[0]):
            self.notify("Missing client: " + command[0], severity="error")
            return
        self.push_screen(PullDialog(command), lambda yes: self.run_pull(command) if yes else None)

    def run_pull(self, command):
        with self.suspend():
            result = subprocess.run(command, check=False)
            print("Exit code:", result.returncode)
            input("Press Enter to return...")
    
    async def on_unmount(self):
        await self.harbor.client.aclose()

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--registry", required=True)
    parser.add_argument("--username", required=True)
    parser.add_argument("--engine", choices=["docker", "podman"], default="docker")
    args = parser.parse_args()
    url = args.registry if "://" in args.registry else "https://" + args.registry
    if urlsplit(url).scheme != "https" or not urlsplit(url).hostname:
        parser.error("An HTTPS registry is required")
    secret = os.environ.get("HARBOR_SECRET") or getpass.getpass("Harbor CLI secret: ")
    Browser(Harbor(url, args.username, secret), args.engine).run()
