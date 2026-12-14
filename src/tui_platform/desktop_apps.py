import configparser
import os
import shlex
from pathlib import Path
from textual.containers import VerticalScroll
from textual.widgets import Input, Button, Static

def discover_apps():
    home = Path.home()
    roots = [home/".local/share/applications", home/".local/share/flatpak/exports/share/applications",
             Path("/var/lib/snapd/desktop/applications"), Path("/var/lib/flatpak/exports/share/applications")]
    roots += [Path(p)/"applications" for p in os.environ.get("XDG_DATA_DIRS","/usr/local/share:/usr/share").split(":")]
    apps = {}
    for root in roots:
        for path in root.glob("*.desktop"):
            if path.name in apps:
                continue
            try:
                parser = configparser.ConfigParser(interpolation=None, strict=False)
                parser.read(path, encoding="utf-8")
                d = parser["Desktop Entry"]
                if d.get("Type") != "Application" or d.getboolean("Hidden",False) or d.getboolean("NoDisplay",False) or d.getboolean("Terminal",False):
                    continue
                args = [a.replace("%%","%") for a in shlex.split(d["Exec"]) if "%" not in a.replace("%%","")]
                if not args:
                    continue
                apps[path.name] = (d["Name"], args, d.get("StartupWMClass",""), d.get("Icon",""))
            except (OSError,ValueError,KeyError,configparser.Error):
                continue
    return sorted(apps.values(),key=lambda a:a[0].casefold())

class DesktopPicker(VerticalScroll):
    DEFAULT_CSS = "DesktopPicker { height: 1fr; border: round #549eaa; padding: 1; } DesktopPicker Button { width: 100%; }"
    def __init__(self, dock):
        super().__init__()
        self.dock = dock
        self.apps = discover_apps()
    def compose(self):
        yield Static("Installed applications | Select to dock")
        yield Input(placeholder="Search name, executable or application ID",id="desktop-search")
        yield Static(f"{len(self.apps)} installed applications", id="desktop-count")
        yield Button("Visual Studio Code (default)",id="desktop-default")
        for i, app in enumerate(self.apps):
            yield Button(app[0],id=f"desktop-app-{i}")
        yield Button("Cancel",id="desktop-cancel")
    def on_mount(self):
        self.query_one("#desktop-search",Input).focus()
    def on_input_changed(self,event):
        if event.input.id == "desktop-search":
            terms=event.value.casefold().split()
            count=0
            for i,app in enumerate(self.apps):
                haystack=" ".join([app[0],*app[1],app[2],app[3]]).casefold()
                match=all(term in haystack for term in terms)
                self.query_one(f"#desktop-app-{i}").display=match
                count+=int(match)
            self.query_one("#desktop-count",Static).update(f"{count} matching applications")
            self.query_one("#desktop-default").display=all(t in "visual studio code vscode default" for t in terms)
    async def on_button_pressed(self,event):
        key=event.button.id or ""
        if not key.startswith("desktop-"):
            return
        event.stop()
        if key=="desktop-cancel":
            await self.remove()
            return
        if key=="desktop-default":
            await self.dock.select_app(None)
        elif key.startswith("desktop-app-"):
            await self.dock.select_app(self.apps[int(key.rsplit("-",1)[1])])
