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
        yield Input(placeholder="Search applications",id="desktop-search")
        yield Button("Visual Studio Code (default)",id="desktop-default")
        for i, app in enumerate(self.apps):
            yield Button(app[0],id=f"desktop-app-{i}")
        yield Button("Cancel",id="desktop-cancel")
    def on_input_changed(self,event):
        if event.input.id == "desktop-search":
            for i,app in enumerate(self.apps):
                self.query_one(f"#desktop-app-{i}").display = event.value.casefold() in app[0].casefold()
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
