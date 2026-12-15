import asyncio
import json
import os
import re
import shutil
import sys
from pathlib import Path
from textual.containers import VerticalScroll, Horizontal
from textual.widgets import Button, Input, Select, Static
from ..code_workspace import LANGUAGES, PACKAGES, runtime, runtime_root, discover_versions

CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home()/".config")/"tui-platform"/"vscode-runtimes.json"

def selections():
    try:
        data=json.loads(CONFIG.read_text())
        return {k:v for k,v in data.items() if k in LANGUAGES and isinstance(v,str) and re.fullmatch(r"system|latest|[0-9]+(?:\.[0-9]+){0,4}",v)}
    except (OSError,ValueError,AttributeError):
        return {}

def runtime_env():
    env=os.environ.copy()
    paths=[]
    for lang,version in selections().items():
        executable=runtime(lang,version)
        if executable and version!="system":
            paths.append(str(Path(executable).parent))
    env["PATH"]=os.pathsep.join(paths+[env.get("PATH","")])
    return env

class RuntimeSettings(VerticalScroll):
    DEFAULT_CSS="RuntimeSettings { height: 1fr; border: round #549eaa; padding: 1; } RuntimeSettings Horizontal { height: 3; }"
    def compose(self):
        yield Static("Visual Studio Code | Runtime environments")
        yield Select([(label,lang) for lang,label in LANGUAGES.items()],value=".py",allow_blank=False,id="rt-lang")
        yield Input(placeholder="Search versions",id="rt-search")
        yield Select([("System","system"),("Latest","latest")],value="system",allow_blank=False,id="rt-version")
        yield Static("",id="rt-status",markup=False)
        with Horizontal():
            for key in ("refresh","apply","install","cancel","close"):
                yield Button(key.title(),id="rt-"+key)
    def on_mount(self):
        self.releases=[]
        self.busy=False
        self.refresh_versions()
    def refresh_versions(self):
        self.run_worker(self.fetch(),group="rt-discovery",exclusive=True)
    async def fetch(self):
        lang=self.query_one("#rt-lang",Select).value
        try:
            versions,_=await asyncio.to_thread(discover_versions,lang)
            if lang==self.query_one("#rt-lang",Select).value:
                self.releases=versions
                self.filter()
        except Exception:
            self.query_one("#rt-status",Static).update("Release lookup unavailable")
    def filter(self):
        lang=self.query_one("#rt-lang",Select).value
        term=self.query_one("#rt-search",Input).value
        values=["system","latest"]+[v for v in self.releases if term in v]
        selected=selections().get(lang,"system")
        if selected not in values:
            values.append(selected)
        widget=self.query_one("#rt-version",Select)
        widget.set_options([(v+(" (installed)" if runtime(lang,v) else ""),v) for v in dict.fromkeys(values)])
        widget.value=selected
    def on_select_changed(self,event):
        if event.select.id=="rt-lang" and hasattr(self,"releases"):
            self.releases=[]
            self.refresh_versions()
    def on_input_changed(self,event):
        if event.input.id=="rt-search" and hasattr(self,"releases"):
            self.filter()
    def status(self,message):
        self.query_one("#rt-status",Static).update(message)
    def on_button_pressed(self,event):
        key=event.button.id or ""
        if not key.startswith("rt-"):
            return
        event.stop()
        if key=="rt-cancel":
            if self.busy:
                self.worker.cancel()
            return
        if self.busy:
            return
        if key=="rt-close":
            self.remove()
        elif key=="rt-refresh":
            self.refresh_versions()
        else:
            lang=self.query_one("#rt-lang",Select).value
            version=self.query_one("#rt-version",Select).value
            if not isinstance(version,str) or not re.fullmatch(r"system|latest|[0-9]+(?:\.[0-9]+){0,4}",version):
                return
            if key=="rt-apply":
                if not runtime(lang,version):
                    self.status("Install this version first")
                    return
                data=selections()
                data[lang]=version
                CONFIG.parent.mkdir(parents=True,exist_ok=True)
                CONFIG.write_text(json.dumps(data))
                self.status("Saved. Applies to next VS Code launch.")
            elif key=="rt-install":
                self.busy=True
                self.worker=self.run_worker(self.install(lang,version),group="rt-install",exclusive=True)
    async def install(self,lang,version):
        proc=None
        try:
            if runtime(lang,version):
                self.status("Already installed")
                return
            if version=="system":
                self.status("Choose latest or a specific version")
                return
            root=runtime_root(lang,version)
            root.parent.mkdir(parents=True,exist_ok=True)
            async def run(args):
                nonlocal proc
                proc=await asyncio.create_subprocess_exec(*args,stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL)
                if await proc.wait():
                    raise RuntimeError("installation failed")
            self.status("Installing runtime...")
            if lang in (".yaml",".cwl"):
                await run([sys.executable,"-m","venv",str(root)])
                await run([str(root/"bin/python"),"-m","pip","install",("PyYAML" if lang==".yaml" else "cwltool")+("" if version=="latest" else "=="+version)])
            else:
                manager=shutil.which("micromamba") or shutil.which("mamba") or shutil.which("conda")
                if not manager:
                    self.status("Conda or Micromamba required")
                    return
                await run([manager,"create","-y","-p",str(root),"-c","conda-forge","--override-channels",PACKAGES[lang]+("" if version=="latest" else "="+version)])
            self.status("Installation finished. Select Apply to use it.")
        except asyncio.CancelledError:
            if proc and proc.returncode is None:
                proc.terminate()
                await proc.wait()
            raise
        except Exception:
            self.status("Installation failed")
        finally:
            self.busy=False
