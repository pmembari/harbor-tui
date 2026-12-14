"""Lazy registry path explorer; namespaces are virtual, not filesystem paths."""
import json
from .support import SupportBar
import asyncio
from textual.screen import ModalScreen
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Tree, Static, Button, Input, Select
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
            yield SupportBar()
            yield Input(placeholder="Filter loaded paths or metadata (Enter)", id="tree-query")
            yield Static("Expand a node to load its children." if self.harbor is not None else "Harbor is not connected. Open Authentication to connect before browsing.", id="explorer-status", markup=False)
            with Horizontal(id="explorer-body"):
                yield Tree(self.harbor.url if self.harbor is not None else "Harbor / Not connected", data={"kind": "root"}, id="registry-tree")
                with VerticalScroll(id="inspection"):
                    yield Static("Select a resource", id="inspection-data", markup=False)
            with Horizontal(classes="dialog-actions"):
                yield Button("Advanced query", id="advanced-query", disabled=self.harbor is None)
                yield Button("Connect Harbor", id="explorer-connect", disabled=self.harbor is not None)
                yield Button("Close", id="close-explorer")

    def on_mount(self):
        if self.harbor is not None:
            self.query_one(Tree).root.expand()

    def action_close(self):
        self.dismiss()

    def on_button_pressed(self, event):
        if event.button.id == "close-explorer":
            self.action_close()
        elif event.button.id == "advanced-query":
            if self.harbor is None:
                self.query_one("#explorer-status", Static).update("Connect to Harbor before running a query.")
                return
            self.app.push_screen(QueryScreen(self.harbor))
        elif event.button.id == "explorer-connect":
            self.dismiss()
            if hasattr(self.app, "action_toggle_auth"):
                self.app.action_toggle_auth()
            else:
                self.app.notify("Open Authentication and connect to a Harbor registry.", severity="warning")

    def on_tree_node_expanded(self, event):
        node = event.node
        if node.data and node.data.get("kind") in ("root", "project", "repository") and not node.data.get("loaded") and node.id not in self.loading:
            self.loading.add(node.id)
            self.run_worker(self.populate(node), exit_on_error=False)

    async def populate(self, node):
        status = self.query_one("#explorer-status", Static)
        data = node.data
        if self.harbor is None:
            status.update("Harbor is not connected. Open Authentication to connect.")
            return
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

class QueryScreen(ModalScreen):
    BINDINGS = [("escape","close","Close")]
    DEFAULT_CSS = """
    QueryScreen { align: center middle; }
    #query-panel { width: 94%; height: 94%; background: #171d25; border: round #475569; padding: 1; }
    #query-results { height: 1fr; }
    """
    def __init__(self, harbor):
        super().__init__()
        self.harbor = harbor
    def compose(self):
        with Vertical(id="query-panel"):
            yield Static("⌕ Advanced registry query", classes="panel-title")
            yield SupportBar()
            yield Static("Resource scope")
            yield Select([(x,x) for x in ("projects","repositories","artifacts","tags")], value="artifacts", allow_blank=False,id="scope")
            yield Static("Project pattern (glob)")
            yield Input(value="*",placeholder="Project glob",id="project-pattern")
            yield Static("Repository path pattern (glob)")
            yield Input(value="*",placeholder="Repository path glob",id="path-pattern")
            yield Static("Artifact type")
            yield Select([(x,x) for x in ("Any","Image","CWL","Helm","OCI")],value="Any",allow_blank=False,id="kind")
            yield Static("Reported scan severity")
            yield Select([(x,x) for x in ("Any","Critical","High","Medium","Low","None","Unknown")],value="Any",allow_blank=False,id="severity")
            yield Select([(x,x) for x in ("JSON","Paths","Tree")],value="Paths",allow_blank=False,id="query-view")
            with Horizontal(classes="dialog-actions"):
                yield Button("Run query",id="run-query",variant="primary")
                yield Button("Close",id="close-query")
            with VerticalScroll(id="query-results"):
                yield Static("Read-only query; maximum 100 pages and 100 matches.",id="query-output",markup=False)
    def action_close(self):
        self.dismiss()
    def on_button_pressed(self,event):
        if event.button.id=="close-query":
            self.dismiss()
        elif event.button.id=="run-query":
            values=[self.query_one("#"+k,Select).value for k in ("scope","kind","severity","query-view")]
            patterns=[self.query_one("#"+k,Input).value for k in ("project-pattern","path-pattern")]
            self.run_worker(self.execute(values,patterns),exclusive=True,exit_on_error=False)
    async def execute(self,values,patterns):
        if self.harbor is None:
            self.query_one("#query-output", Static).update("Harbor is not connected. Open Authentication to connect.")
            return
        from .cli import HarborAPI
        from .query import query, path_tree
        output=self.query_one("#query-output",Static)
        output.update("Running bounded query…")
        def work():
            credentials=self.app.credentials
            api=HarborAPI(self.harbor.url,*credentials)
            try:
                return query(api,values[0],*patterns,values[1],values[2])
            finally:
                api.close()
        try:
            result=await asyncio.to_thread(work)
            if values[3] == "Paths":
                output.update(Text(f"{len(result['items'])} matches | {result['requests']} requests | truncated: {result['truncated']}\n" + "\n".join(row["path"] for row in result["items"])))
            else:
                output.update(Syntax(json.dumps(path_tree(result) if values[3] == "Tree" else result,indent=2),"json",theme="monokai",word_wrap=True))
        except Exception as exc:
            output.update(report_error(exc))
