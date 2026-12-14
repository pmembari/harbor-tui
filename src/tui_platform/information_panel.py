import json
import os
from pathlib import Path
from textual.containers import Vertical, Horizontal
from textual.widgets import Button, Input, Static, TextArea
from . import runtime_logs

class InformationPanel(Vertical):
    DEFAULT_CSS = """
    InformationPanel { layer: foreground2; dock: right; width: 42%; height: 90%; background: $surface; border: round #549eaa; padding: 1; }
    InformationPanel Horizontal { height: 3; }
    InformationPanel Button { width: 1fr; min-width: 6; }
    InformationPanel TextArea { height: 1fr; }
    """
    def __init__(self, workspace):
        super().__init__()
        self.workspace = workspace
        self.mode = "view"
    def compose(self):
        yield Static("Information | runtime output & diagnostics")
        with Horizontal():
            for key in ("view","history","logs","diagnostics"):
                yield Button(key.title(), id="information-"+key)
        yield Input(placeholder="Filter messages", id="information-search")
        yield TextArea("", read_only=True, id="information-content")
        with Horizontal():
            yield Button("Copy view", id="information-copy")
            yield Button("Copy all", id="information-all")
            yield Button("Refresh", id="information-refresh")
            yield Button("Close", id="information-close")
    def on_mount(self):
        self.refresh_content()
    def report(self):
        app = self.workspace
        root = Path(os.environ.get("XDG_STATE_HOME") or Path.home()/".local/state")/"tui-platform"/"diagnostics"
        events = []
        for path in sorted(root.glob("????-??-??.jsonl")):
            try:
                for line in path.read_text().splitlines():
                    try:
                        event = json.loads(line)
                        if isinstance(event,dict):
                            events.append(event)
                    except ValueError:
                        continue
            except OSError:
                continue
        return {"view":app._diagnostic_snapshot(),"history":events,
                "logs":runtime_logs.snapshot(),
                "diagnostics":{"events":getattr(app,"_diagnostic_events",[]),"history_write_failed":bool(getattr(app,"_diagnostic_write_failed",False))}}
    def refresh_content(self):
        data = self.report()[self.mode]
        term = self.query_one("#information-search",Input).value.casefold()
        if term and isinstance(data,list):
            data = [e for e in data if term in json.dumps(e).casefold()]
        if self.mode == "logs":
            lines = [f"[{e['time']}] {e['source']}: {e['message']}" for e in data]
            content = "\\n".join(lines) if lines else "No runtime stdout/stderr messages captured yet."
        else:
            content = json.dumps(data,indent=2)
        self.query_one("#information-content",TextArea).load_text(content)
    def on_input_changed(self,event):
        if event.input.id=="information-search":
            self.refresh_content()
    def on_button_pressed(self,event):
        key=event.button.id or ""
        if not key.startswith("information-"):
            return
        event.stop()
        key=key.removeprefix("information-")
        if key=="close":
            self.remove()
        elif key=="copy":
            self.workspace.copy_to_clipboard(self.query_one("#information-content",TextArea).text)
        elif key=="all":
            self.workspace.copy_to_clipboard(json.dumps(self.report(),indent=2))
        else:
            if key!="refresh":
                self.mode=key
            self.refresh_content()
