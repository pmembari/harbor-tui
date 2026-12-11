"""Lazy registry path explorer; namespaces are virtual, not filesystem paths."""
import json
from textual.screen import ModalScreen
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Tree, Static, Button, Input
from rich.syntax import Syntax
from rich.text import Text
from .diagnostics import report_error, empty_projects
from .client import artifact_kind

class RegistryExplorer(ModalScreen):
    BINDINGS = [("escape", "close", "Close")]
    DEFAULT_CSS = """
    RegistryExplorer { align: center middle; }
    #explorer { width: 96%; height: 94%; background: #171d25; border: round #475569; padding: 1; }
    #explorer-body { height: 1fr; }
    #registry-tree { width: 1fr; border: round #334155; }
    #inspection { width: 1fr; border: round #334155; }
    #explorer-status { height: auto; }
    """
    def __init__(self, harbor):
        super().__init__()
        self.harbor = harbor
        self.loading = set()

    def compose(self):
        with Vertical(id="explorer"):
            yield Static("◇ Registry path explorer", classes="panel-title")
            yield Input(placeholder="Filter loaded paths or metadata (Enter)", id="tree-query")
            yield Static("Expand a node to load its children.", id="explorer-status", markup=False)
            with Horizontal(id="explorer-body"):
                yield Tree(self.harbor.url, data={"kind": "root"}, id="registry-tree")
                with VerticalScroll(id="inspection"):
                    yield Static("Select a resource", id="inspection-data", markup=False)
            yield Button("Close", id="close-explorer")

    def on_mount(self):
        self.query_one(Tree).root.expand()

    def action_close(self):
        self.dismiss()

    def on_button_pressed(self, event):
        if event.button.id == "close-explorer":
            self.action_close()

    def on_tree_node_expanded(self, event):
        node = event.node
        if node.data and node.data.get("kind") in ("root", "project", "repository") and not node.data.get("loaded") and node.id not in self.loading:
            self.loading.add(node.id)
            self.run_worker(self.populate(node), exit_on_error=False)

    async def populate(self, node):
        status = self.query_one("#explorer-status", Static)
        data = node.data
        try:
            status.update("Loading registry resources…")
            kind = data["kind"]
            if kind == "root":
                rows = await self.harbor.projects()
                for row in rows:
                    node.add(Text("▸ " + row["name"]), data={"kind":"project","project":row["name"],"metadata":row})
                if not rows:
                    status.update(empty_projects())
                    return
            elif kind == "project":
                rows = await self.harbor.repositories(data["project"])
                folders = {}
                for row in rows:
                    parts = row["name"].removeprefix(data["project"] + "/").split("/")
                    parent = node
                    for i, part in enumerate(parts[:-1]):
                        key = tuple(parts[:i+1])
                        if key not in folders:
                            folders[key] = parent.add(Text("▸ " + part, style="yellow"), data={"kind":"namespace","path":"/".join(key)})
                        parent = folders[key]
                    parent.add(Text("◇ " + parts[-1]), data={"kind":"repository","project":data["project"],"repository":row["name"],"metadata":row})
            else:
                rows = await self.harbor.artifacts(data["project"], data["repository"])
                for row in rows:
                    digest = row.get("digest","")
                    artifact = node.add(Text(artifact_kind(row) + " " + digest[:23]), data={"kind":"artifact","metadata":row,"path":data["repository"]+"@"+digest})
                    for tag in row.get("tags") or []:
                        artifact.add_leaf(Text("tag: "+tag.get("name",""),style="magenta"),data={"kind":"tag","metadata":tag,"path":data["repository"]+":"+tag.get("name","")})
                    for key in ("annotations","extra_attrs","references","labels","scan_overview","accessories"):
                        if row.get(key) is not None:
                            artifact.add_leaf(key,data={"kind":key,"metadata":row[key]})
            data["loaded"] = True
            status.update(f"Loaded {len(rows)} resources")
        except Exception as exc:
            node.remove_children()
            status.update(report_error(exc) + " Collapse and expand to retry.")
        finally:
            self.loading.discard(node.id)

    def on_tree_node_selected(self, event):
        data = event.node.data or {}
        self.query_one("#inspection-data", Static).update(Syntax(json.dumps(data, indent=2), "json", theme="monokai", word_wrap=True))

    def on_input_submitted(self, event):
        term = event.value.casefold().strip()
        tree = self.query_one(Tree)
        matches = []
        def visit(node):
            if term in (str(node.label) + json.dumps(node.data)).casefold():
                matches.append(node)
            for child in node.children:
                visit(child)
        visit(tree.root)
        if matches:
            node = matches[0]
            parent = node.parent
            while parent:
                parent.expand()
                parent = parent.parent
            tree.select_node(node)
            self.query_one("#inspection-data", Static).update(Syntax(json.dumps([n.data for n in matches],indent=2),"json",theme="monokai",word_wrap=True))
        self.query_one("#explorer-status", Static).update(f"{len(matches)} matches among loaded nodes; expand branches to search more.")
