"""Lazy-loaded Code workspace. Execution is explicit and local, not sandboxed."""
import asyncio
import re
import keyword
import builtins
from textual import events
import json
import shutil
import subprocess
import sys
import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from textual.containers import Vertical, Horizontal
from textual.widgets import Button, Input, Static, TextArea, RichLog, DirectoryTree, Select, OptionList
from textual.widgets.option_list import Option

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

LANGUAGES = {".py":"Python", ".js":"JavaScript", ".yaml":"YAML", ".cwl":"CWL", ".rs":"Rust", ".cpp":"C++"}
PACKAGES = {".py":"python", ".js":"nodejs", ".rs":"rust", ".cpp":"gxx_linux-64"}
def runtime_root(lang, version="system"):
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home()/".local/share") / "tui-platform" / "runtimes" / lang.lstrip(".") / version

def runtime(lang, version="system"):
    name = {".py":"python", ".js":"node", ".yaml":"python", ".cwl":"cwltool", ".rs":"rustc", ".cpp":"c++"}[lang]
    root = runtime_root(lang, version)
    for candidate in (root/"bin"/name, root/"bin"/"x86_64-conda-linux-gnu-c++" if lang==".cpp" else root/"bin"/name):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    if version != "system":
        return None
    if lang == ".yaml":
        import importlib.util
        return sys.executable if importlib.util.find_spec("yaml") else None
    if lang == ".py":
        return sys.executable
    return shutil.which(name)

def discover_versions(lang, force=False):
    import time
    import platform
    from urllib.request import urlopen, Request
    from packaging.version import Version, InvalidVersion
    from packaging.specifiers import SpecifierSet
    cache = runtime_root(lang).parent / "versions.json"
    old = {}
    try:
        old = json.loads(cache.read_text())
    except (OSError, ValueError):
        pass
    if not force and time.time()-old.get("time",0)<86400:
        return old["versions"], "Cached"
    try:
        pip = lang in (".yaml",".cwl")
        package = {".yaml":"PyYAML",".cwl":"cwltool"}.get(lang) if pip else PACKAGES[lang]
        url = ("https://pypi.org/pypi/"+package+"/json") if pip else ("https://api.anaconda.org/package/conda-forge/"+package)
        with urlopen(Request(url, headers={"User-Agent":"tui-platform/runtime-manager"}), timeout=20) as response:
            data = json.load(response)
        candidates = set()
        if pip:
            for version, files in data["releases"].items():
                if any(not f.get("yanked") and SpecifierSet(f.get("requires_python") or "").contains(platform.python_version()) for f in files):
                    candidates.add(version)
        else:
            arch = {"x86_64":"64","aarch64":"aarch64","arm64":"arm64"}.get(platform.machine())
            subdir = {"Linux":"linux","Darwin":"osx"}.get(platform.system(),"unsupported")+"-"+str(arch)
            for f in data["files"]:
                if f.get("attrs",{}).get("subdir") in (subdir,"noarch") or f.get("basename","").split("/")[0] in (subdir,"noarch"):
                    candidates.add(f["version"])
        valid = []
        for v in candidates:
            try:
                parsed = Version(v)
                if not parsed.is_prerelease and not parsed.is_devrelease and re.fullmatch(r"[0-9]+(?:\.[0-9]+){0,4}",v):
                    valid.append(v)
            except InvalidVersion:
                pass
        versions = sorted(valid,key=Version,reverse=True)
        if not versions:
            raise ValueError("No compatible releases returned")
        cache.parent.mkdir(parents=True,exist_ok=True)
        cache.write_text(json.dumps({"time":time.time(),"versions":versions}))
        return versions, "Repository"
    except Exception:
        if old.get("versions"):
            return old["versions"], "Offline cache"
        raise

class CodeEditor(TextArea):
    """Local prefix completion without language-server dependencies."""
    def on_key(self, event: events.Key):
        owner = self.parent.parent.parent
        if not isinstance(owner, CodeWorkspace):
            return
        if event.key in ("tab", "enter", "up", "down", "escape") and owner.suggestions:
            event.prevent_default()
            event.stop()
            if event.key == "escape":
                owner.clear_completion()
            elif event.key in ("up", "down"):
                owner.choice = (owner.choice + (1 if event.key == "down" else -1)) % len(owner.suggestions)
                owner.show_completion()
            else:
                row, col = self.cursor_location
                prefix = owner.prefix()
                if prefix:
                    self.replace(owner.suggestions[owner.choice], (row, col-len(prefix)), (row,col))
                owner.clear_completion()

class CodeWorkspace(Vertical):
    DEFAULT_CSS = """
    CodeWorkspace { height: 1fr; }
    CodeWorkspace Horizontal { height: 3; }
    CodeWorkspace Button { min-width: 10; width: auto; }
    #code-path { width: 1fr; }
    #code-body { height: 1fr; }
    #code-sidebar { width: 30; height: 1fr; border-right: solid #334155; }
    #code-tree { height: 1fr; }
    #code-root { width: 1fr; }
    #code-main { width: 1fr; height: 1fr; }
    #code-editor { height: 1fr; }
    #code-sidebar-title { height: 1; color: #5eead4; }
    #code-breadcrumb { height: 1; color: #94a3b8; }
    #code-output { height: 8; }
    #code-completion { height: auto; max-height: 7; background: #263746; color: #a5f3fc; display: none; }
    #code-status { height: 2; }
    #code-runtime-menu { height: auto; }
    #code-runtime-options { height: auto; max-height: 24; overflow-y: auto; display: none; width: 60; max-width: 100%; background: #202e37; border: round #526575; }
    #code-version { height: 10; }
    #code-version-search { height: 3; }
    #code-runtime-options Static { height: auto; }
    #code-runtime { width: 1fr; }
    """
    def __init__(self):
        super().__init__()
        self.process = None
        self.loaded_path = None
        self.saved_text = ""
        self.running = False
        self.suggestions = []
        self.choice = 0
        self.selected_language = ".py"
        self.installing = False
        self.versions = {}
        self.menu_timer = None
        self.release_versions = []
        self.release_page = 0
        self.pending_version = "system"
        self.release_source = ""

    def compose(self):
        yield Static("Code | Local files and STAC context")
        with Horizontal():
            yield Button("Web browser", id="code-browser")
            yield Button("Resources", id="code-resources")
            yield Button("Native Dock", id="code-dock")
            yield Button("Stream IDE", id="code-stream")
            yield Select([("VS Code","code"),("Antigravity","antigravity"),("VSCodium","codium")], value="code", allow_blank=False, id="code-stream-ide")
            yield Button("Neovim", id="code-neovim")
            yield Button("Code Desktop", id="code-desktop")
            yield Button("Install code-server", id="code-server-install")
            yield Button("Open VS Code IDE", id="code-server-open")
            yield Button("OpenCode", id="code-agent")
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
        with Horizontal(id="code-body"):
            with Vertical(id="code-sidebar"):
                yield Static("EXPLORER", id="code-sidebar-title")
                yield Input(value=str(Path.cwd()), placeholder="Project folder", id="code-root")
                with Horizontal():
                    yield Button("Folder", id="code-folder")
                    yield Button("Refresh", id="code-refresh")
                yield DirectoryTree(Path.cwd(), id="code-tree")
            with Vertical(id="code-main"):
                yield Static("No file open", id="code-breadcrumb", markup=False)
                yield CodeEditor("", id="code-editor", show_line_numbers=True)
                yield Static("", id="code-completion", markup=False)
                yield RichLog(id="code-output", markup=False)
                with Vertical(id="code-runtime-menu"):
                    with Horizontal():
                        yield Button("Runtime ▾", id="code-runtime-toggle")
                        yield Static("", id="code-runtime", markup=False)
                    with Vertical(id="code-runtime-options"):
                        yield Select([(label, ext) for ext,label in LANGUAGES.items()], value=".py", allow_blank=False, id="code-language")
                        yield Input(placeholder="Search versions (e.g. 3.12)", id="code-version-search")
                        yield OptionList(id="code-version")
                        yield Button("Refresh versions", id="code-version-refresh")
                        yield Static("", id="code-version-status", markup=False)
                        yield Static("system = existing runtime; latest or numeric version = isolated install", markup=False)
                        with Horizontal():
                            yield Button("Apply version", id="code-version-apply")
                            yield Button("Install backend", id="code-runtime-install")
                            yield Button("Cancel install", id="code-runtime-cancel", disabled=True)

    def on_mount(self):
        self.refresh_runtime()
        self.set_interval(0.25, self.check_runtime_menu)
        if os.environ.get("XDG_SESSION_TYPE") == "wayland" and shutil.which("code"):
            self.call_after_refresh(self.open_native_dock)
        else:
            self.run_worker(self.ensure_code_server(), group="code-server-setup", exclusive=True)

    def check_runtime_menu(self):
        import time
        panel = self.query_one("#code-runtime-options")
        if not panel.display:
            self.menu_timer = None
            return
        listing = self.query_one("#code-version", OptionList)
        if listing.max_scroll_y > 0 and listing.scroll_y >= listing.max_scroll_y - 1:
            self.extend_versions()
        mouse = self.app.mouse_position
        menu = self.query_one("#code-runtime-menu")
        if menu.region.contains(mouse.x, mouse.y) or menu.has_focus or any(w.has_focus for w in menu.query("*")):
            self.menu_timer = None
        elif self.menu_timer is None:
            self.menu_timer = time.monotonic()
        elif time.monotonic() - self.menu_timer >= 2:
            panel.display = False
            self.menu_timer = None

    def on_select_changed(self, event):
        if event.select.id != "code-language" or event.value not in LANGUAGES:
            return
        self.selected_language = event.value
        self.load_versions()
        self.highlight(Path("file"+event.value))
        self.clear_completion()
        self.refresh_runtime()

    def load_versions(self, force=False):
        lang = self.selected_language
        self.release_versions = []
        self.release_page = 0
        self.pending_version = self.versions.get(lang,"system")
        self.query_one("#code-version-search", Input).value = ""
        self.render_version_page()
        self.query_one("#code-version-status",Static).update("Fetching releases...")
        self.run_worker(self.fetch_versions(lang,force),group="version-discovery",exclusive=True)

    async def fetch_versions(self, lang, force):
        try:
            versions, source = await asyncio.to_thread(discover_versions,lang,force)
            if lang != self.selected_language:
                return
            self.release_versions = versions
            self.release_page = 0
            self.release_source = source
            self.render_version_page()
        except Exception as exc:
            self.query_one("#code-version-status",Static).update("Lookup failed: "+type(exc).__name__+". Refresh to retry.")
            self.query_one("#code-output",RichLog).write("Version lookup failed: "+type(exc).__name__)

    def matching_versions(self):
        query = self.query_one("#code-version-search", Input).value.strip().lower()
        root = runtime_root(self.selected_language).parent
        installed = [p.name for p in root.iterdir() if p.is_dir() and re.fullmatch(r"[0-9]+(?:\.[0-9]+){0,4}", p.name) and runtime(self.selected_language,p.name)] if root.exists() else []
        from packaging.version import Version
        releases = sorted(set(self.release_versions + installed), key=Version, reverse=True)
        return [v for v in releases if query in v.lower()]

    def render_version_page(self):
        listing = self.query_one("#code-version", OptionList)
        matches = self.matching_versions()
        query = self.query_one("#code-version-search", Input).value.strip()
        values = ([] if query else ["system","latest"]) + matches[:10*(self.release_page+1)]
        listing.clear_options()
        listing.add_options([Option(v+(" (installed)" if runtime(self.selected_language,v) else ""),id=v) for v in values])
        if self.pending_version in values:
            listing.highlighted = values.index(self.pending_version)
        self.query_one("#code-version-status",Static).update(f"{self.release_source}: {min(len(matches),10*(self.release_page+1))} of {len(matches)} releases | Selected: {self.pending_version}")

    def on_input_changed(self, event):
        if event.input.id == "code-version-search":
            self.release_page = 0
            self.render_version_page()

    def on_option_list_option_selected(self, event):
        if event.option_list.id == "code-version":
            self.pending_version = event.option.id
            self.query_one("#code-version-status",Static).update("Selected: "+self.pending_version)

    def extend_versions(self):
        listing = self.query_one("#code-version", OptionList)
        matches = self.matching_versions()
        start = 10*(self.release_page+1)
        if start >= len(matches):
            return
        self.release_page += 1
        listing.add_options([Option(v+(" (installed)" if runtime(self.selected_language,v) else ""),id=v) for v in matches[start:start+10]])
        self.query_one("#code-version-status",Static).update(f"{self.release_source}: {min(start+10,len(matches))} of {len(matches)} releases | Selected: {self.pending_version}")

    def refresh_runtime(self):
        version = self.versions.get(self.selected_language, "system")
        found = runtime(self.selected_language, version)
        self.query_one("#code-runtime", Static).update(LANGUAGES[self.selected_language]+" "+version+" | "+("Ready" if found else "Backend missing"))
        self.query_one("#code-runtime-install", Button).disabled = self.installing

    async def install_runtime(self, lang, version):
        output = self.query_one("#code-output", RichLog)
        root = runtime_root(lang, version)
        self.installing = True
        self.query_one("#code-runtime-cancel", Button).disabled = False
        self.refresh_runtime()
        proc = None
        try:
            root.parent.mkdir(parents=True, exist_ok=True)
            if lang in (".yaml", ".cwl"):
                proc = await asyncio.create_subprocess_exec(sys.executable,"-m","venv",str(root),stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.STDOUT)
                await proc.communicate()
                if proc.returncode:
                    raise ValueError("Could not create runtime environment")
                args = [str(root/"bin/python"),"-m","pip","install",("PyYAML" if lang==".yaml" else "cwltool") + ("" if version in ("latest","system") else "=="+version)]
            else:
                manager = shutil.which("micromamba") or shutil.which("mamba") or shutil.which("conda")
                if not manager:
                    raise ValueError("Install Conda or Micromamba first to provision this backend without administrator privileges.")
                args = [manager,"create","-y","-p",str(root),"-c","conda-forge","--override-channels",PACKAGES[lang]+("" if version in ("latest","system") else "="+version)]
            output.write("Installing "+LANGUAGES[lang]+" into "+str(root))
            proc = await asyncio.create_subprocess_exec(*args,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.STDOUT)
            while True:
                chunk = await proc.stdout.read(4096)
                if not chunk:
                    break
                output.write(chunk.decode(errors="replace"))
            if await proc.wait() != 0:
                raise ValueError("Installation failed; see output.")
            self.status("Installation finished. Check runtime status.")
        except asyncio.CancelledError:
            if proc and proc.returncode is None:
                proc.terminate()
                await proc.wait()
            self.status("Installation cancelled.")
            raise
        except (OSError, ValueError) as exc:
            self.status(str(exc))
        finally:
            self.installing = False
            self.query_one("#code-runtime-cancel", Button).disabled = True
            self.refresh_runtime()

    def prefix(self):
        editor = self.query_one(TextArea)
        row, col = editor.cursor_location
        lines = editor.text.split("\n")
        match = re.search(r"[A-Za-z_][A-Za-z_0-9]*$", lines[row][:col])
        return match.group() if match else ""

    def clear_completion(self):
        self.suggestions = []
        self.query_one("#code-completion").display = False

    def show_completion(self):
        panel = self.query_one("#code-completion", Static)
        panel.update("\n".join(("> " if i == self.choice else "  ") + word for i, word in enumerate(self.suggestions)))
        panel.display = bool(self.suggestions)

    def on_text_area_changed(self, event):
        editor = self.query_one(TextArea)
        if not editor.has_focus:
            self.clear_completion()
            return
        prefix = self.prefix()
        if len(prefix) < 2:
            self.clear_completion()
            return
        words = set(re.findall(r"[A-Za-z_][A-Za-z_0-9]*", editor.text[:200000]))
        suffix = self.selected_language
        vocab = {
            ".js": "const let var function return async await import export class new console",
            ".rs": "fn let mut pub impl struct enum match use crate return println",
            ".cpp": "include namespace using int void class struct return const auto std",
            ".yaml": "true false null",
            ".yml": "true false null",
            ".cwl": "cwlVersion class inputs outputs steps requirements baseCommand arguments type",
        }
        words.update(vocab.get(suffix, "").split())
        if suffix == ".py":
            words.update(keyword.kwlist)
            words.update(dir(builtins))
        self.suggestions = sorted(w for w in words if w.startswith(prefix) and w != prefix)[:6]
        self.choice = 0
        self.show_completion()

    def on_directory_tree_file_selected(self, event):
        event.stop()
        try:
            self.open_file(event.path)
        except (OSError, ValueError) as exc:
            self.status(str(exc))

    def open_file(self, p):
        editor = self.query_one(TextArea)
        if editor.text != self.saved_text:
            raise ValueError("Save current edits before opening another file.")
        p = Path(p).resolve()
        if p.exists() and p.stat().st_size > 2_000_000:
            raise ValueError("File exceeds editor size limit.")
        content = p.read_text(encoding="utf-8") if p.exists() else ""
        if "\x00" in content:
            raise ValueError("Binary files cannot be opened in the text editor.")
        editor.load_text(content)
        self.loaded_path, self.saved_text = p, editor.text
        self.query_one("#code-path", Input).value = str(p)
        self.query_one("#code-breadcrumb", Static).update(str(p))
        ext = {".yml":".yaml",".cc":".cpp",".cxx":".cpp"}.get(p.suffix,p.suffix)
        if ext in LANGUAGES:
            self.query_one("#code-language", Select).value = ext
        self.highlight(p)
        editor.focus()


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

    def code_server_binary(self):
        local = Path.home()/".local/bin/code-server"
        return shutil.which("code-server") or (str(local) if local.is_file() else None)

    async def ensure_code_server(self):
        if getattr(self, "server_installing", False):
            return
        self.server_installing = True
        try:
            if self.code_server_binary():
                self.launch_code_server()
                return
            import tempfile
            from urllib.request import urlretrieve
            self.status("Installing code-server locally...")
            with tempfile.TemporaryDirectory() as tmp:
                script = str(Path(tmp)/"install.sh")
                await asyncio.to_thread(urlretrieve, "https://code-server.dev/install.sh", script)
                proc = await asyncio.create_subprocess_exec("sh", script, "--method=standalone", "--prefix="+str(Path.home()/".local"), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
                while True:
                    chunk = await proc.stdout.read(4096)
                    if not chunk:
                        break
                    self.query_one("#code-output", RichLog).write(chunk.decode(errors="replace"))
                if await proc.wait() or not self.code_server_binary():
                    self.status("code-server installation failed; see Code output.")
                    return
            self.launch_code_server()
        except (OSError, ValueError) as exc:
            self.status("code-server setup failed: "+str(exc))
        finally:
            self.server_installing = False

    def launch_code_server(self):
        from .browser_view import BrowserView
        import socket
        import secrets
        root = Path(self.query_one("#code-root", Input).value).expanduser().resolve()
        if not root.is_dir():
            raise ValueError("Choose an existing project directory.")
        executable = self.code_server_binary()
        if not executable:
            self.status("Install code-server first using the installation button.")
            return
        if getattr(self, "server_process", None) and self.server_process.poll() is None:
            self.open_foreground(BrowserView(self.server_url, self.server_password))
            return
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = os.environ.copy()
        env["PASSWORD"] = secrets.token_urlsafe(24)
        self.server_password = env["PASSWORD"]
        self.server_url = f"http://127.0.0.1:{port}/"
        self.server_process = subprocess.Popen([executable, "--bind-addr", f"127.0.0.1:{port}", "--auth", "password", str(root)], env=env, cwd=root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.open_foreground(BrowserView(self.server_url, self.server_password))
        self.status("Local code-server started.")

    def on_unmount(self):
        proc = getattr(self, "server_process", None)
        if proc and proc.poll() is None:
            proc.terminate()

    def launch_ide(self, backend):
        root = Path(self.query_one("#code-root", Input).value).expanduser().resolve()
        if not root.is_dir():
            raise ValueError("Choose an existing project directory.")
        if self.query_one(TextArea).text != self.saved_text:
            raise ValueError("Save current edits before opening another editor.")
        candidates = {"neovim": ("nvim",), "desktop": ("code", "code-oss", "codium"), "agent": ("opencode",)}[backend]
        executable = next((p for name in candidates if (p := shutil.which(name))), None)
        if not executable:
            instructions = {"neovim": "Install Neovim from https://neovim.io/", "desktop": "Install Code - OSS or VSCodium from https://vscodium.com/", "agent": "Install OpenCode from https://opencode.ai/docs/"}
            self.status(instructions[backend])
            self.query_one("#code-output", RichLog).write(instructions[backend])
            return
        env = os.environ.copy()
        paths = []
        for lang in LANGUAGES:
            selected = runtime(lang, self.versions.get(lang, "system"))
            if selected and lang != ".yaml":
                folder = str(Path(selected).parent)
                if folder not in paths:
                    paths.append(folder)
        env["PATH"] = os.pathsep.join(paths + [env.get("PATH", "")])
        python = runtime(".py", self.versions.get(".py", "system"))
        if python:
            env["TUI_PLATFORM_PYTHON"] = python
        if backend == "desktop":
            args = [executable, "--new-window", str(root)]
        else:
            kitty = shutil.which("kitty")
            if not kitty:
                raise ValueError("Kitty is required to launch this terminal backend.")
            args = [kitty, "--directory", str(root), executable]
            if backend == "neovim":
                args.append(str(self.loaded_path or root))
        subprocess.Popen(args, cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        self.status("Launched "+backend+" in a separate window. Refresh files after external edits.")

    def open_native_dock(self):
        from .native_dock import NativeDock
        root = Path(self.query_one("#code-root", Input).value).expanduser().resolve()
        self.open_foreground(NativeDock(root, str(self.query_one("#code-stream-ide", Select).value)))

    def open_foreground(self, view):
        from .browser_view import BrowserView
        from .ide_stream import IDEStream
        from .native_dock import NativeDock
        for child in list(self.children):
            if isinstance(child, (BrowserView, IDEStream, NativeDock)):
                child.remove()
            else:
                child.display = False
        self.mount(view)

    def on_button_pressed(self, event):
        key = event.button.id or ""
        if not key.startswith("code-"):
            return
        event.stop()
        try:
            editor = self.query_one(TextArea)
            if key == "code-dock":
                self.open_native_dock()
            elif key == "code-browser":
                from .browser_view import BrowserView
                self.open_foreground(BrowserView())
            elif key == "code-resources":
                from .resource_budget import ResourceBudget
                self.app.push_screen(ResourceBudget())
            elif key == "code-stream":
                from .ide_stream import IDEStream
                root = Path(self.query_one("#code-root", Input).value).expanduser().resolve()
                if not root.is_dir():
                    raise ValueError("Choose an existing project directory.")
                if editor.text != self.saved_text:
                    raise ValueError("Save current edits before streaming an IDE.")
                self.open_foreground(IDEStream(str(self.query_one("#code-stream-ide", Select).value), root))
            elif key in ("code-server-install", "code-server-open"):
                self.run_worker(self.ensure_code_server(), group="code-server-setup", exclusive=False)
            elif key in ("code-neovim", "code-desktop", "code-agent"):
                self.launch_ide(key.removeprefix("code-"))
            elif key == "code-runtime-toggle":
                panel = self.query_one("#code-runtime-options")
                panel.display = not panel.display
                if panel.display:
                    self.load_versions()
            elif key == "code-version-refresh":
                self.load_versions(True)
            elif key in ("code-version-apply", "code-runtime-install") and not self.installing:
                version = self.pending_version
                if not re.fullmatch(r"system|latest|[0-9]+(?:\.[0-9]+){0,4}", version):
                    raise ValueError("Enter system, latest, or a numeric version.")
                if key == "code-runtime-install" and version == "system":
                    version = "latest"
                    self.pending_version = version
                self.versions[self.selected_language] = version
                self.refresh_runtime()
                if key == "code-runtime-install" and not runtime(self.selected_language, version):
                    self.install_worker = self.run_worker(self.install_runtime(self.selected_language, version), group="runtime-install", exclusive=True)
            elif key == "code-runtime-cancel" and self.installing:
                self.install_worker.cancel()
            elif key == "code-folder":
                root = Path(self.query_one("#code-root", Input).value).expanduser().resolve()
                if not root.is_dir():
                    raise ValueError("Choose an existing directory.")
                self.query_one(DirectoryTree).path = root
            elif key == "code-refresh":
                self.query_one(DirectoryTree).reload()
            elif key == "code-load":
                self.open_file(self.path())
            elif key == "code-save":
                p = self.path()
                if p.exists() and p != self.loaded_path:
                    raise ValueError("Open existing file before overwriting.")
                p.write_text(editor.text)
                self.loaded_path, self.saved_text = p, editor.text
                self.highlight(p)
                self.query_one("#code-breadcrumb", Static).update(str(p))
                self.query_one(DirectoryTree).reload()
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
            lang = self.selected_language
            args = commands.get(lang)
            executable = runtime(lang, self.versions.get(lang, "system"))
            if args and executable:
                args[0] = executable
            else:
                args = None
            if not args or not shutil.which(args[0]):
                self.status("Unsupported file or missing system runtime.")
                return
            from .resource_budget import scoped_command
            args = scoped_command(args, "processing", p.parent)
            self.process = await asyncio.create_subprocess_exec(*args,cwd=p.parent,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.STDOUT)
            while True:
                chunk = await self.process.stdout.read(4096)
                if not chunk:
                    break
                output.write(chunk.decode(errors="replace"))
            self.status("Exit code "+str(await self.process.wait()))
        except (OSError, ValueError) as exc:
            self.status(str(exc))
        finally:
            self.running = False
            self.process = None
