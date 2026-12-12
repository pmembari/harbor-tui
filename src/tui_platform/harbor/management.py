"""Interactive front end for the shared CLI operation runner."""
import asyncio
import json
from .support import SupportBar
import logging
import shlex
import httpx
from rich.text import Text
from rich.syntax import Syntax
from rich.console import Group
from textual.screen import ModalScreen
from textual.containers import VerticalScroll, Horizontal
from textual.widgets import Static, Input, Button, Select, Checkbox
from . import cli
from .permissions import check, RULES
from .diagnostics import report_error, empty_projects
from .__about__ import __version__

log = logging.getLogger('harbor_tui')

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
    #management-panel { width: 95%; height: 95%; padding: 1 2; background: $surface; border: round $primary; }
    #management-fields { height: auto; }
    #management-result { height: auto; min-height: 3; }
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
            yield Static("⚙ Platform operations | TUI Platform " + __version__, classes="panel-title")
            yield SupportBar()
            yield Select([("Advanced inspector — inventory queries", "advanced inspector")] + [(name, name) for name in OPERATIONS], value="project list", allow_blank=False, id="operation")
            with VerticalScroll(id="management-fields"):
                pass
            yield Checkbox("Public project (private by default)", id="public-project")
            yield Static(Text("Configured user: " + self.credentials[0] + " | Authorization: not checked"), id="permission-status", markup=False)
            yield Static("Writes require preview and explicit approval. External clients need their own login.")
            with Horizontal(classes="dialog-actions"):
                yield Button("▷ Preview / Run read", id="preview", variant="primary")
                yield Button("✓ Approve write", id="approve", disabled=True)
                yield Button("Close", id="close")
            yield Static("", id="management-result", markup=False)

    async def on_mount(self):
        await self.build_fields()

    async def build_fields(self):
        self.invalidate()
        panel = self.query_one("#management-fields")
        await panel.remove_children()
        operation = self.query_one("#operation", Select).value
        advanced = operation == "advanced inspector"
        self.query_one("#preview", Button).label = "Open inspector" if advanced else "▷ Preview / Run read"
        self.query_one("#approve", Button).display = not advanced
        self.query_one("#public-project").display = False
        self.query_one("#management-result", Static).update("")
        if advanced:
            await panel.mount(Static("Read-only cross-project queries: paths, artifact types, tags and reported scan severity."))
            return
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
        self.query_one("#permission-status", Static).update(Text("Configured user: " + self.credentials[0] + " | Authorization: not checked", style="yellow"))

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
        if operation == "advanced inspector":
            if action == "preview":
                from .explorer import QueryScreen
                self.app.push_screen(QueryScreen(self.app.harbor))
            return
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
            result.update(Text("↻ Working / retrying reads if needed", style="yellow"))
            project = values.get("name") if operation == "project delete" else values.get("project")
            scope = project or "registry"
            audit = f"User: {self.credentials[0]} | Scope: {scope} | Operation: {operation}"
            permission_status = self.query_one("#permission-status", Static)
            permission_status.update(Text(audit + " | Checking…", style="yellow"))
            if operation in RULES:
                def verify():
                    api = cli.HarborAPI(self.registry, *self.credentials)
                    try:
                        check(api, operation, values.get("name") if operation == "project delete" else values.get("project"))
                    finally:
                        api.close()
                await asyncio.to_thread(verify)
                required = "/".join(RULES[operation])
                if operation.endswith(" push"):
                    required += ", repository/pull"
                message = audit + " | ✓ RBAC grant verified: " + required
                permission_status.update(Text(message, style="green"))
                log.info("%s", message)
            data = await asyncio.to_thread(cli.run, args, self.registry, self.credentials)
            result.update(Group(Text("◇ Offline preview" if write and action == "preview" else "✓ Operation completed", style="yellow" if write and action == "preview" else "green"), Syntax(json.dumps(data, indent=2), "json", theme="monokai", word_wrap=True), Text("CLI: " + shlex.join(["harbor-tui", *argv]))))
            if operation not in RULES:
                if operation == "doctor":
                    message = audit + " | Diagnostics completed; no RBAC grant asserted"
                elif operation == "project list" and data == []:
                    message = audit + " | Empty inventory; identity/access unverified"
                else:
                    message = audit + " | Read succeeded; configured identity not independently verified"
                permission_status.update(Text(message, style="yellow" if operation == "project list" and data == [] else "green"))
                log.info("%s", message)
            if operation == "project list" and data == []:
                result.update(Text(empty_projects(), style="yellow"))
            if write and action == "preview":
                self.plan = argv
            if write and action == "approve":
                self.changed = True
        except SystemExit:
            self.plan = None
            result.update(Text("Invalid command arguments. Review the fields.", style="red"))
        except Exception as exc:
            self.plan = None
            status = getattr(getattr(exc, "response", None), "status_code", None)
            reason = str(exc) if isinstance(exc, ValueError) and str(exc).startswith("Operation disabled:") else ("HTTP " + str(status) if status else type(exc).__name__)
            message = f"User: {self.credentials[0]} | Operation: {operation} | Scope: {values.get('project') or (values.get('name') if operation == 'project delete' else None) or 'registry'} | Not completed: {reason}"
            self.query_one("#permission-status", Static).update(Text(message, style="red"))
            log.warning("%s", message)
            result.update(Text((str(exc) if isinstance(exc, ValueError) and str(exc).startswith("Operation disabled:") else report_error(exc)) + (" Check the target before repeating a write." if write and action == "approve" else ""), style="red"))
        finally:
            self.busy = False
            for widget in self.query("Input, Select, Checkbox, Button"):
                widget.disabled = False
            self.query_one("#approve", Button).disabled = self.plan is None
