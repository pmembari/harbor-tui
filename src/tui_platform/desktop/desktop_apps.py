import asyncio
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
                apps[path.name] = (d["Name"], args, d.get("StartupWMClass",""), d.get("Icon",""), path.stem)
            except (OSError,ValueError,KeyError,configparser.Error):
                continue
    return sorted(apps.values(),key=lambda a:a[0].casefold())

from functools import lru_cache
from textual.containers import Grid, Vertical
from textual import events
from PIL import Image, ImageDraw

def vscode_fallback_icon():
    """Locally drawn recognisable VS Code ribbon when the theme icon is absent."""
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    # Original vector-style paths at 64px; no downloaded brand assets.
    draw.polygon([(43, 6), (57, 12), (57, 52), (43, 58), (43, 6)],
                 fill="#0876c9")
    draw.polygon([(43, 6), (57, 12), (57, 52), (43, 58), (31, 48),
                  (9, 60), (3, 53), (25, 32), (3, 11), (9, 4), (31, 16)],
                 fill="#23a5f2")
    draw.polygon([(43, 6), (31, 16), (43, 26), (43, 38), (31, 48),
                  (43, 58), (57, 52), (57, 12)], fill="#087bcb")
    draw.polygon([(9, 4), (31, 16), (25, 22), (3, 11)], fill="#42b9ff")
    draw.polygon([(9, 60), (31, 48), (25, 42), (3, 53)], fill="#42b9ff")
    draw.polygon([(43, 6), (57, 12), (57, 52), (43, 58)],
                 fill="#0b83d7")
    return image


def is_vscode_icon(name):
    value = str(name or "").casefold().replace("_", "-")
    return value in {
        "visual-studio-code", "code", "code-oss",
        "com.visualstudio.code", "com.visualstudio.code-insiders",
        "vscode", "vscodium"
    }


@lru_cache(maxsize=256)
def app_icon(name):
    import subprocess
    import io
    path = Path(name or "")
    if not path.is_file() and is_vscode_icon(name):
        # Prefer the official locally installed program artwork. These paths
        # also work if the current GTK icon theme cannot resolve "code".
        candidates = [
            Path("/usr/share/code/resources/app/resources/linux/code.png"),
            Path("/usr/share/pixmaps/com.visualstudio.code.png"),
            Path("/usr/share/pixmaps/code.png"),
            Path("/usr/share/code-oss/resources/app/resources/linux/code.png"),
            Path("/var/lib/snapd/desktop/icons/code.png"),
            Path.home()/".local/share/icons/code.png",
        ]
        path = next((candidate for candidate in candidates if candidate.is_file()), path)
    if not path.is_file():
        try:
            # Use the system Python's GTK icon theme, even in a virtualenv.
            script = "import gi; gi.require_version('Gtk','3.0'); from gi.repository import Gtk; t=Gtk.IconTheme.get_default(); i=t.lookup_icon(__import__('sys').argv[1],64,0) if t else None; print(i.get_filename() if i else '')"
            result = subprocess.run(["/usr/bin/python3","-c",script,name],capture_output=True,text=True,timeout=2)
            path = Path(result.stdout.strip())
        except (OSError, subprocess.SubprocessError):
            pass
    if not path.is_file():
        roots = [Path.home()/".local/share/icons",Path("/usr/share/icons"),Path("/usr/share/pixmaps"),Path("/var/lib/snapd/desktop/icons"),Path("/usr/share/code/resources/app/resources/linux"),Path("/usr/local/share/icons")]
        for root in roots:
            if not name or "/" in name:
                break
            matches = [p for ext in (".png",".svg",".xpm") for p in root.rglob(name+ext)]
            if matches:
                path=matches[0]
                break
    try:
        if path.suffix.lower()==".svg":
            result=subprocess.run(["rsvg-convert","-w","64","-h","64",str(path)],capture_output=True,timeout=3,check=True)
            image=Image.open(io.BytesIO(result.stdout)).convert("RGBA")
        else:
            image=Image.open(path).convert("RGBA")
        image.thumbnail((64,64))
        return image
    except Exception:
        if is_vscode_icon(name):
            return vscode_fallback_icon()
        image=Image.new("RGBA",(64,64))
        d=ImageDraw.Draw(image)
        d.rounded_rectangle((5,5,59,59),radius=10,fill="#334155",outline="#94a3b8",width=2)
        d.rectangle((15,18,49,43),outline="#a5f3fc",width=3)
        return image

class AppTile(Vertical, can_focus=True):
    def __init__(self,label,icon,index,default=False):
        super().__init__(classes="app-tile default-app" if default else "app-tile")
        self.label,self.icon,self.index=label,icon,index
        self.tooltip=label
    def compose(self):
        from ..aws.app import TGPImage,SixelImage,native_backend
        backend=native_backend()
        kind=TGPImage if backend=="kitty" else SixelImage if backend=="sixel" else None
        if kind:
            yield kind(Image.new("RGBA",(64,64)),classes="app-icon")
        yield Static(self.label,markup=False,classes="app-label")
    def on_mount(self):
        self.run_worker(self.load_icon(), group="app-icon")
    async def load_icon(self):
        frames=self.query(".app-icon")
        if not frames:
            return
        async with self.parent.parent.icon_slots:
            icon=self.icon
            image=await asyncio.to_thread(app_icon,icon)
        if self.is_mounted and self.icon==icon and self.query(".app-icon"):
            self.query(".app-icon").first().image=image
    async def on_click(self,event):
        event.stop()
        await self.parent.parent.choose(self.index)
    async def on_key(self,event):
        if event.key in ("enter","space"):
            event.stop()
            await self.parent.parent.choose(self.index)

class DesktopPicker(VerticalScroll):
    DEFAULT_CSS = """
    DesktopPicker { height: 1fr; background: $surface; padding: 1 2; }
    DesktopPicker Grid { grid-size: 6; grid-gutter: 1 2; grid-rows: 7; height: auto; }
    DesktopPicker .app-tile { height: 7; align: center middle; border: round transparent; }
    DesktopPicker .app-tile:hover, DesktopPicker .app-tile:focus { background: $boost; border: round #549eaa; }
    DesktopPicker .default-app { background: #30434a; border: round #647982; }
    DesktopPicker .app-icon { width: 8; height: 4; }
    DesktopPicker .app-label { width: 100%; height: 1; text-align: center; text-overflow: ellipsis; }
    """
    def __init__(self,dock):
        super().__init__()
        self.dock=dock
        self.apps=[]
        self.icon_slots=asyncio.Semaphore(4)
    def compose(self):
        yield Static("Applications")
        yield Input(placeholder="Search installed applications",id="desktop-search")
        yield Static("",id="desktop-count")
        with Grid(id="desktop-grid"):
            yield AppTile("Visual Studio Code","visual-studio-code",-1,True)

        from ..chromium_controls import ChromiumControlStrip
        yield ChromiumControlStrip(self, group="auto", id="chromium-desktop-actions", classes="chromium-auto-row")
        yield Button("Back",id="desktop-cancel")
    def on_mount(self):
        self.query_one("#desktop-search",Input).focus()
        self.query_one("#desktop-count",Static).update("Discovering applications…")
        self.run_worker(self.load_apps(),group="desktop-discovery",exclusive=True)
    def on_unmount(self):
        self.workers.cancel_group(self, "desktop-discovery")

    def refresh_filter(self):
        search = self.query("#desktop-search").first() if self.query("#desktop-search") else None
        if search is not None:
            self.filter(search.value)

    async def load_apps(self):
        apps=await asyncio.to_thread(discover_apps)
        if not self.is_mounted:
            return
        self.apps=apps
        grids=self.query("#desktop-grid")
        if not grids:
            return
        grid=grids.first()
        # Resolve the pinned tile from the installed desktop entry, just as GNOME does.
        vscode=next((a for a in apps if a[4].casefold() in
                     {"code","code_code","visual-studio-code","com.visualstudio.code"}
                     or a[0].casefold()=="visual studio code"),None)
        if vscode:
            pinned=next((tile for tile in grid.query(AppTile) if tile.index==-1),None)
            if pinned is not None:
                pinned.icon=vscode[3]
                pinned.run_worker(pinned.load_icon(),group="app-icon",exclusive=True)
        for start in range(0,len(apps),12):
            if not self.is_mounted or not self.query("#desktop-grid"):
                return
            await grid.mount(*(AppTile(app[0],app[3],i) for i,app in enumerate(apps[start:start+12],start)))
            self.refresh_filter()
            await asyncio.sleep(0)
        self.refresh_filter()
    def on_resize(self,event):
        grids=self.query("#desktop-grid")
        if grids:
            grids.first().styles.grid_size_columns=max(2,min(9,event.size.width//18))
    def filter(self,value):
        terms=value.casefold().split()
        count=0
        for tile in self.query(AppTile):
            app=self.apps[tile.index] if tile.index>=0 else ("Visual Studio Code",["code","vscode"],"","default")
            tile.display=all(t in " ".join([app[0],*app[1],app[2],app[3]]).casefold() for t in terms)
            count+=int(tile.display)
        counts=self.query("#desktop-count")
        if counts:
            counts.first().update(f"{count} applications")
    def on_input_changed(self,event):
        if event.input.id=="desktop-search":
            self.filter(event.value)
    async def choose(self,index):
        await self.dock.select_app(None if index<0 else self.apps[index])
    async def on_button_pressed(self,event):
        if event.button.id=="desktop-cancel":
            event.stop()
            await self.remove()
