"""Lazy-loaded Code workspace. Execution is explicit and local, not sandboxed."""
import asyncio
import json
import shutil
import sys
import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from textual.containers import Vertical, Horizontal
from textual.widgets import Button, Input, Static, TextArea, RichLog

def snapshot(browser, selected=False):
    features = []
    for row in browser.rows:
        if row.get("kind") != "Item" or (selected and row["href"] not in browser.selected_items):
            continue
        item = row.get("inline") or row.get("details", {})
        if item.get("type") != "Feature":
            continue
        assets = {}
        for key, asset in item.get("assets", {}).items():
            u = urlsplit(asset.get("href", ""))
            if u.scheme in ("https", "s3") and u.hostname and not u.username and not u.password:
                assets[key] = {"href": urlunsplit((u.scheme,u.netloc,u.path,"",""))}
        features.append({"type":"Feature","id":item.get("id"),"collection":item.get("collection"),
                         "geometry":item.get("geometry"),"bbox":item.get("bbox"),
                         "properties":{k:item.get("properties",{}).get(k) for k in ("datetime","eo:cloud_cover")},
                         "assets":assets,"links":[]})
    return {"type":"FeatureCollection","features":features}

class CodeWorkspace(Vertical):
    DEFAULT_CSS = """
    CodeWorkspace { height: 1fr; }
    CodeWorkspace Horizontal { height: 3; }
    CodeWorkspace Button { min-width: 10; width: auto; }
    #code-path { width: 1fr; }
    #code-editor { height: 1fr; }
    #code-output { height: 8; }
    #code-status { height: 2; }
    """
    def __init__(self):
        super().__init__()
        self.process = None
        self.loaded_path = None
        self.saved_text = ""
        self.running = False

    def compose(self):
        yield Static("Code | Local files and STAC context")
        with Horizontal():
            yield Input(placeholder="Local file path", id="code-path")
            yield Button("Open", id="code-load")
            yield Button("Save", id="code-save")
            yield Button("Run", id="code-run")
            yield Button("Stop", id="code-stop")
        with Horizontal():
            yield Button("STAC page", id="code-page")
            yield Button("Selected STAC", id="code-selected")
            yield Button("Export context", id="code-export")
        yield Static("Open a file or enter a new path. Run executes locally with your permissions.", id="code-status", markup=False)
        yield TextArea("", id="code-editor", show_line_numbers=True)
        yield RichLog(id="code-output", markup=False)

    def status(self, value):
        self.query_one("#code-status", Static).update(value)

    def path(self):
        value = self.query_one("#code-path", Input).value.strip()
        if not value:
            raise ValueError("Enter a file path.")
        return Path(value).expanduser().resolve()

    def highlight(self, path):
        editor = self.query_one(TextArea)
        lang = {".py":"python",".js":"javascript",".yaml":"yaml",".yml":"yaml",".cwl":"yaml",".rs":"rust",".cpp":"cpp",".json":"json"}.get(path.suffix)
        try:
            editor.language = lang
        except Exception:
            editor.language = None

    def on_button_pressed(self, event):
        key = event.button.id or ""
        if not key.startswith("code-"):
            return
        event.stop()
        try:
            editor = self.query_one(TextArea)
            if key == "code-load":
                if editor.text != self.saved_text:
                    raise ValueError("Save current edits before opening another file.")
                p = self.path()
                if p.exists() and p.stat().st_size > 2_000_000:
                    raise ValueError("File exceeds editor size limit.")
                editor.load_text(p.read_text() if p.exists() else "")
                self.loaded_path, self.saved_text = p, editor.text
                self.highlight(p)
            elif key == "code-save":
                p = self.path()
                if p.exists() and p != self.loaded_path:
                    raise ValueError("Open existing file before overwriting.")
                p.write_text(editor.text)
                self.loaded_path, self.saved_text = p, editor.text
                self.highlight(p)
                self.status("Saved " + p.name)
            elif key in ("code-page","code-selected"):
                from .stac_browser import StacBrowser
                self.context = snapshot(self.app.query_one(StacBrowser), key=="code-selected")
                self.status(str(len(self.context["features"]))+" STAC items in context.")
            elif key == "code-export":
                p = self.path().parent / "stac-items.json"
                with p.open("x", encoding="utf-8") as f:
                    json.dump(getattr(self,"context",{"type":"FeatureCollection","features":[]}),f,indent=2)
                self.status("Exported stac-items.json (URL query strings removed).")
            elif key == "code-run" and not self.running:
                p = self.path()
                if p != self.loaded_path or editor.text != self.saved_text:
                    raise ValueError("Save the file before running.")
                self.running = True
                self.run_worker(self.execute(p))
            elif key == "code-stop" and self.process and self.process.returncode is None:
                self.process.terminate()
        except (OSError, ValueError) as exc:
            self.status(str(exc))

    async def execute(self, p):
        output = self.query_one("#code-output", RichLog)
        try:
            commands = {".py":[sys.executable,str(p)],".js":["node",str(p)],".cwl":["cwltool","--validate",str(p)],".rs":["rustc","--emit=metadata","-o",os.devnull,str(p)],".cpp":["c++","-fsyntax-only",str(p)],".yaml":[sys.executable,"-c","import yaml,sys; yaml.safe_load(open(sys.argv[1]))",str(p)]}
            args = commands.get(p.suffix)
            if not args or not shutil.which(args[0]):
                self.status("Unsupported file or missing system runtime.")
                return
            self.process = await asyncio.create_subprocess_exec(*args,cwd=p.parent,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.STDOUT)
            while True:
                chunk = await self.process.stdout.read(4096)
                if not chunk:
                    break
                output.write(chunk.decode(errors="replace"))
            self.status("Exit code "+str(await self.process.wait()))
        except OSError as exc:
            self.status(str(exc))
        finally:
            self.running = False
            self.process = None
