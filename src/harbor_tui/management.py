"""Interactive front end for the shared CLI operation runner."""
from rich.syntax import Syntax
from rich.console import Group
from rich.text import Text
from textual.containers import Vertical
import logging
import asyncio
import json
import shlex
import httpx
from textual.screen import ModalScreen
from textual.containers import VerticalScroll, Horizontal
from textual.widgets import Static, Input, Button, Select, Checkbox
from . import cli
from .__about__ import __version__

# field name, label, optional CLI flag
OPERATIONS = {
    "project list": (False, []),
    "project create": (True, [("name", "Project name", "")]),
    "project delete": (True, [("name", "Project name", "")]),
    "repo list": (False, [("project", "Project", "")]),
    "repo delete": (True, [("project", "Project", ""), ("repository", "Repository", "")]),
}
base = [("project", "Project", ""), ("repository", "Repository", "")]
ref = base + [("reference", "Tag or digest", "")]
for action in ("list", "inspect", "pull", "delete", "scan"):
    OPERATIONS["artifact " + action] = (action in ("delete", "scan"), base if action == "list" else ref)
OPERATIONS.update({
    "artifact copy": (True, base + [("source", "Source project/repo:tag or @digest", "--from")]),
    "artifact push": (True, base + [("tag", "Tag", ""), ("file", "Local file path", ""), ("artifact_type", "Artifact type", "--artifact-type"), ("media_type", "Layer media type", "--media-type")]),
    "tag list": (False, ref),
    "tag create": (True, ref + [("name", "New tag", "")]),
    "tag delete": (True, ref + [("name", "Tag to delete", "")]),
    "image push": (True, base + [("tag", "Destination tag", ""), ("local", "Local image", "--from")]),
    "chart push": (True, [("project", "Project", ""), ("archive", "Local chart .tgz", ""), ("namespace", "Optional namespace", "--namespace")]),
    "doctor": (False, []),
})

def arguments(operation, values, registry, engine, destination, public=False, preview=False, approved=False):
    write, fields = OPERATIONS[operation]
    argv = ["--registry", registry, "--engine", engine, "--download-dir", destination, "--output", "json"]
    if preview:
        argv.append("--dry-run")
    if approved:
        argv.append("--yes")
    argv.extend(operation.split())
    for name, label, flag in fields:
        value = values.get(name, "").strip()
        if not value and name in ("namespace", "media_type"):
            continue
        if not value:
            raise ValueError("Required: " + label)
        if value.startswith("-"):
            raise ValueError("Invalid value for " + label)
        if flag:
            argv.append(flag)
        argv.append(value)
    if operation == "project create" and public:
        argv.append("--public")
    return argv

class Management(ModalScreen):
    BINDINGS = [("escape", "cancel", "Close")]
    DEFAULT_CSS = """
    Management { align: center middle; }
    #management-panel { width: 95%; height: 95%; padding: 1 2; background: #171d25; border: round #5eead4; }
    #management-fields { height: auto; }
    #management-result { height: auto; min-height: 3; padding: 1; border: round #334155; background: #10151c; }
    #approve { background: #78350f; color: #fde68a; }
    #approve:disabled { opacity: 40%; }
    """
    def __init__(self, registry, credentials, engine, destination, defaults):
        super().__init__()
        self.registry, self.credentials = registry, credentials
        self.engine, self.destination = engine, str(destination)
        self.defaults = defaults
        self.plan = None
        self.busy = False
        self.changed = False

    def compose(self):
        with VerticalScroll(id="management-panel"):
            yield Static("⚙ Platform operations | Harbor TUI " + __version__, classes="panel-title")
            yield Select([(("− " if name.endswith("delete") else "+ " if OPERATIONS[name][0] else "› ") + name, name) for name in OPERATIONS], value="project list", allow_blank=False, id="operation")
            with Vertical(id="management-fields"):
                pass
            yield Checkbox("Public project (private by default)", id="public-project")
            yield Static("Writes require preview and explicit approval. External clients need their own login.")
            with Horizontal(classes="dialog-actions"):
                yield Button("▷ Preview / Run read", id="preview", variant="primary")
                yield Button("! Approve write", id="approve", disabled=True)
                yield Button("× Close", id="close")
            yield Static("", id="management-result", markup=False)

    async def on_mount(self):
        await self.build_fields()

    async def build_fields(self):
        self.invalidate()
        panel = self.query_one("#management-fields")
        await panel.remove_children()
        operation = self.query_one("#operation", Select).value
        if operation not in OPERATIONS:
            return
        for name, label, flag in OPERATIONS[operation][1]:
            value = self.defaults.get(name, "")
            if name == "name":
                value = self.defaults.get("project", "") if operation == "project delete" else ""
            await panel.mount(Static(label), Input(value=value, id="field-" + name))
        self.query_one("#public-project").display = operation == "project create"

    async def on_select_changed(self, event):
        if event.select.id == "operation":
            await self.build_fields()

    def invalidate(self):
        self.plan = None
        self.query_one("#approve", Button).disabled = True

    def on_input_changed(self, event):
        self.invalidate()

    def on_checkbox_changed(self, event):
        self.invalidate()

    def action_cancel(self):
        if not self.busy:
            self.dismiss(self.changed)

    async def on_button_pressed(self, event):
        if self.busy:
            return
        action = event.button.id
        if action == "close":
            self.action_cancel()
            return
        operation = self.query_one("#operation", Select).value
        write, fields = OPERATIONS[operation]
        values = {name: self.query_one("#field-" + name, Input).value for name, _, _ in fields}
        result = self.query_one("#management-result", Static)
        try:
            argv = arguments(operation, values, self.registry, self.engine, self.destination, self.query_one("#public-project", Checkbox).value, preview=write)
            if action == "approve":
                if self.plan != argv:
                    raise ValueError("Preview the current operation first")
                argv = [x for x in argv if x != "--dry-run"]
                argv.insert(0, "--yes")
                self.invalidate()
            else:
                self.invalidate()
            _, args = cli.parse(argv)
            self.busy = True
            for widget in self.query("Input, Select, Checkbox, Button"):
                widget.disabled = True
            result.update(Text("… Working", style="bold cyan"))
            logging.getLogger("harbor_tui").info("Management operation=%s preview=%s", operation, args.dry_run)
            data = await asyncio.to_thread(cli.run, args, self.registry, self.credentials)
            result.update(Group(Text("! Dry-run — no registry changes" if args.dry_run else "✓ Request completed", style="bold yellow" if args.dry_run else "bold green"), Syntax(json.dumps(data, indent=2), "json", theme="monokai", background_color="default", word_wrap=True), Text("CLI: " + shlex.join(["harbor-tui", *argv]), style="dim")))
            logging.getLogger("harbor_tui").info("Management request completed")
            if write and action == "preview":
                self.plan = argv
            if write and action == "approve":
                self.changed = True
        except httpx.HTTPStatusError as exc:
            result.update(Text("✗ Harbor API HTTP " + str(exc.response.status_code), style="bold red"))
            logging.getLogger("harbor_tui").warning("Management HTTP %s", exc.response.status_code)
        except (ValueError, RuntimeError, OSError, httpx.RequestError) as exc:
            result.update(Text("✗ Operation failed: " + (str(exc) if isinstance(exc, ValueError) else type(exc).__name__), style="bold red"))
            logging.getLogger("harbor_tui").warning("Management failure class=%s", type(exc).__name__)
        finally:
            self.busy = False
            for widget in self.query("Input, Select, Checkbox, Button"):
                widget.disabled = False
            self.query_one("#approve", Button).disabled = self.plan is None
