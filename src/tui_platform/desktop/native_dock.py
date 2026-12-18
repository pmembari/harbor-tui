import asyncio
import shutil
import uuid
from pathlib import Path
from textual.containers import Vertical, Horizontal
from textual.widgets import Static, Button
from ..chromium_controls import ChromiumControlStrip

class NativeDock(Vertical):
    DEFAULT_CSS = "NativeDock { height: 1fr; min-height: 0; } NativeDock Horizontal { height: 3; } NativeDock .dock-app-icon { width: 5; height: 3; } NativeDock #dock-status { height: 2; color: #9eb0bd; } NativeDock #dock-viewport { height: 1fr; width: 100%; min-height: 0; background: #151d25; }"
    def __init__(self, root, executable="code", picker_only=False):
        super().__init__()
        self.root=root
        self.picker_only=picker_only
        self.executable=executable
        self.token="TUI-IDE-"+uuid.uuid4().hex[:12]
        self.host="TUI-Host-"+uuid.uuid4().hex[:12]
        self.last=None
        self.ready=False
        self.syncing=False
        self.attached=False
        self.sessions={}
    def compose(self):
        with Horizontal():
            yield ChromiumControlStrip(self, group="auto", id="chromium-dock-actions", classes="chromium-auto-row")
            yield Button("Back to Apps",id="dock-close")
            yield Button("Apps ▾",id="dock-apps")
            yield Button("VS Code runtimes",id="dock-runtimes")
            from ..aws.app import TGPImage, SixelImage, native_backend
            from ..desktop_apps import vscode_fallback_icon
            backend = native_backend()
            image_type = TGPImage if backend=="kitty" else SixelImage if backend=="sixel" else None
            if image_type is not None:
                yield image_type(vscode_fallback_icon(), classes="dock-app-icon")
            else:
                yield Static("VS", classes="dock-app-icon")
            yield Static("VS Code · Docked application", id="dock-heading")
        yield Static("Select an application",id="dock-status")
        yield Static("",id="dock-viewport")
    async def call(self,method,*args):
        proc=await asyncio.create_subprocess_exec("gdbus","call","--session","--dest","org.gnome.Shell","--object-path","/org/tuiplatform/Dock","--method","org.tuiplatform.Dock."+method,*map(str,args),stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
        try:
            out,err=await asyncio.wait_for(proc.communicate(),timeout=3)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise OSError("GNOME docking service timed out")
        if proc.returncode:
            message = err.decode(errors="replace").strip()
            from ..runtime_logs import record
            record("stderr:gnome-dock", message)
            raise OSError(message)
        return out.decode(errors="replace").strip()
    def on_mount(self):
        if self.picker_only:
            self.query_one("#dock-viewport").display=False
            from ..desktop_apps import DesktopPicker
            self.mount(DesktopPicker(self))
        else:
            self.run_worker(self.start())
        self.set_interval(0.15,self.sync)
    async def start(self):
        try:
            if not shutil.which(self.executable):
                raise OSError("VS Code executable not found: "+self.executable)
            # Never launch an unmanaged desktop window if the GNOME service is absent.
            await self.call("Status")
            await self.call("Visible","false")
            import os
            pid=os.environ.get("KITTY_PID")
            if not pid or not pid.isdigit():
                parent=os.getppid()
                for _ in range(32):
                    try:
                        if Path(f"/proc/{parent}/comm").read_text().strip()=="kitty":
                            pid=str(parent)
                            break
                        stat=Path(f"/proc/{parent}/stat").read_text()
                        parent=int(stat[stat.rfind(")")+2:].split()[1])
                        if parent<=1:
                            break
                    except (OSError,ValueError,IndexError):
                        break
            if pid and pid.isdigit():
                self.host=pid
            # Kitty accepts OSC 2 title changes.
            import sys
            sys.__stdout__.write("\033]2;"+self.host+"\007")
            sys.__stdout__.flush()
            profile=Path.home()/".local/share/tui-platform/dock"/self.executable
            profile.mkdir(parents=True,exist_ok=True)
            import json
            settings=profile/"User/settings.json"
            settings.parent.mkdir(parents=True,exist_ok=True)
            try:
                data=json.loads(settings.read_text()) if settings.exists() else {}
                if not isinstance(data, dict):
                    data={}
            except (OSError,ValueError):
                data={}
            data["window.title"]=self.token
            data["window.restoreWindows"]="none"
            settings.write_text(json.dumps(data,indent=2))
            # Mark existing windows before starting Electron. The extension
            # may then safely recognize the new VS Code window by WM class
            # when the configurable title is delayed or ignored.
            try:
                await self.call("Prepare", self.token)
            except OSError:
                pass  # Older extension still supports title-based matching.
            from ..resource_budget import scoped_command
            args=scoped_command([self.executable,"--new-window","--user-data-dir",str(profile),str(self.root)],"ide",self.root)
            from ..runtime_settings import runtime_env
            self.process=await asyncio.create_subprocess_exec(*args,env=runtime_env(),stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL)
            self.sessions["default"]=self.token
            self.ready=True
            await self.sync()

        except Exception as exc:
            self.ready=False
            self.attached=False
            self.query_one("#dock-status",Static).update("Dock unavailable: "+str(exc)[:155]+" | Run: tui-platform dock install")
    async def sync(self):
        if not self.ready or self.syncing:
            return
        self.syncing=True
        try:
            from textual.screen import ModalScreen
            visible=getattr(self.app,"active_platform","")=="code" and not isinstance(self.app.screen, ModalScreen)
            if self.query("DesktopPicker") or self.query("RuntimeSettings"):
                visible=False
            viewport=self.query_one("#dock-viewport",Static)
            viewport.display=not bool(self.query("DesktopPicker") or self.query("RuntimeSettings"))
            r=viewport.region
            size=self.app.size
            if not size.width or not size.height:
                return
            width=r.width
            menus=self.app.screen.query("ContextActions, InformationPanel")
            if menus:
                menu=menus.first().region
                if menu.width and menu.x>r.x:
                    width=min(width,menu.x-r.x)
            left=max(0,r.x)
            top=max(0,r.y)
            right=min(size.width,r.x+width)
            bottom=min(size.height,r.y+r.height)
            visible=visible and right>left and bottom>top
            rect=(round(left*1000/size.width),round(top*1000/size.height),round(right*1000/size.width)-round(left*1000/size.width),round(bottom*1000/size.height)-round(top*1000/size.height))
            state=(visible,rect,self.token)
            if state!=self.last:
                if visible:
                    await self.call("Attach",self.host,self.token,*rect)
                else:
                    await self.call("Visible","false")
                self.last=state
            status=await self.call("Status")
            self.attached=("Dock attached v3:" in status or "Dock tracking v2:" in status
                           or "Dock attached:" in status or "Both windows found" in status)
            if visible and not self.attached:
                self.last=None
            self.query_one("#dock-status",Static).update(status)
        except Exception as exc:
            self.last=None
            self.attached=False
            self.query_one("#dock-status",Static).update("Dock sync failed: "+str(exc)[:155])
        finally:
            self.syncing=False
    async def select_app(self, app):
        if getattr(self,"launching",False):
            return
        self.launching=True
        self.query_one("#dock-status",Static).update("Launching "+(app[0] if app else "Visual Studio Code")+"...")
        self.run_worker(self._select_app(app),group="desktop-launch",exclusive=True)

    async def _select_app(self,app):
        try:
            await self._launch_app(app)
        except Exception as exc:
            self.ready=False
            self.query_one("#dock-status",Static).update("Application launch failed: "+type(exc).__name__+" | Check docking service and executable")
        finally:
            self.launching=False

    async def _launch_app(self, app):
        picker=self.query("DesktopPicker")
        if picker:
            await picker.first().remove()
        self.ready=False
        self.query_one("#dock-viewport").display=True
        if self.picker_only:
            self.picker_only=False
            if app is None:
                await self.start()
                return
            import os
            pid=os.environ.get("KITTY_PID")
            parent=os.getppid()
            for _ in range(32):
                if pid and pid.isdigit():
                    break
                try:
                    if Path(f"/proc/{parent}/comm").read_text().strip()=="kitty":
                        pid=str(parent)
                        break
                    parent=int(Path(f"/proc/{parent}/stat").read_text().rsplit(")",1)[1].split()[1])
                    if parent<=1:
                        break
                except (OSError,ValueError,IndexError):
                    break
            self.host=pid or self.host
            import sys
            sys.__stdout__.write("\033]2;"+self.host+"\007")
            sys.__stdout__.flush()
        await self.call("Visible","false")
        key="default" if app is None else app[4]
        if app is None and key not in self.sessions:
            self.token="TUI-IDE-"+uuid.uuid4().hex[:12]
            await self.start()
            return
        if key in self.sessions:
            self.token=self.sessions[key]
        elif app is not None:
            from ..resource_budget import scoped_command
            name,args,wmclass,icon,desktop_id=app
            self.token="app:"+"|".join(filter(None,[desktop_id,wmclass,Path(args[0]).name]))
            try:
                await self.call("Prepare", self.token)
            except OSError:
                pass
            self.process=await asyncio.create_subprocess_exec(*scoped_command(args,"ide",self.root),stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL)
            self.sessions[key]=self.token
        self.last=None
        self.ready=True
        self.query_one("#dock-status",Static).update("Application launched; waiting for its window...")
        await self.sync()

    async def on_button_pressed(self,event):
        if event.button.id=="dock-runtimes":
            event.stop()
            from ..runtime_settings import RuntimeSettings
            existing=self.query(RuntimeSettings)
            if existing:
                await existing.first().remove()
            else:
                await self.mount(RuntimeSettings())
            return
        if event.button.id=="dock-apps":
            event.stop()
            from ..desktop_apps import DesktopPicker
            existing=self.query(DesktopPicker)
            if existing:
                await existing.first().remove()
            else:
                await self.call("Visible","false")
                await self.mount(DesktopPicker(self))
            return
        if event.button.id=="dock-close":
            event.stop()
            self.ready=False
            self.query_one("#dock-viewport").display=False
            try:
                await self.call("Visible","false")
            except OSError:
                pass
            from ..desktop_apps import DesktopPicker
            if not self.query(DesktopPicker):
                await self.mount(DesktopPicker(self))
    async def on_unmount(self):
        if self.ready:
            try:
                await self.call("Detach")
            except OSError:
                pass
