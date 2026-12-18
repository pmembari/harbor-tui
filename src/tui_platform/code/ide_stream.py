"""Experimental local IDE streaming; never captures the host desktop."""
import asyncio
import os
import shutil
import tempfile
from pathlib import Path
from PIL import Image, ImageGrab
from textual import events
from textual.containers import Vertical
from textual.widgets import Button, Static
from textual.containers import Horizontal
from textual_image.widget import TGPImage

class IDEStream(Vertical):
    CSS = """
    IDEStream { layout: vertical; layer: foreground2; width: 100%; height: 1fr; }
    #stream-bar { height: 3; }
    #stream-status { height: 2; }
    #stream-frame { width: 100%; height: 1fr; }
    """
    BINDINGS = [("ctrl+q", "close_stream", "Close stream")]
    def __init__(self, executable, root):
        super().__init__()
        self.executable, self.root = executable, root
        self.children_processes = []
        self.display_name = None
        self.temp = None
        self.busy = False
        self.ready = False

    def compose(self):
        with Horizontal(id="stream-bar"):
            yield Button("Back to Code", id="stream-close")
            yield Static(self.executable + " | isolated desktop")
        yield Static("Starting...", id="stream-status")
        yield TGPImage(Image.new("RGB", (1280,720)), id="stream-frame")

    def status(self, message):
        self.query_one("#stream-status", Static).update(message)

    def on_mount(self):
        self.run_worker(self.start_stream(), exclusive=True, group="stream-start")
        self.set_interval(0.25, self.capture)

    async def start_stream(self):
        missing = [x for x in ("Xvfb", "xdotool", self.executable) if not shutil.which(x)]
        if missing:
            self.status("Missing: "+", ".join(missing)+" | Ubuntu: sudo apt install xvfb xdotool")
            return
        try:
            self.temp = tempfile.TemporaryDirectory(prefix="tui-ide-")
            read_fd, write_fd = os.pipe()
            try:
                proc = await asyncio.create_subprocess_exec("Xvfb", "-displayfd", str(write_fd), "-screen", "0", "1280x720x24", "-nolisten", "tcp", pass_fds=(write_fd,), stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
                self.children_processes.append(proc)
            finally:
                os.close(write_fd)
            try:
                number = await asyncio.wait_for(asyncio.to_thread(os.read, read_fd, 32), 10)
            finally:
                os.close(read_fd)
            if not number.strip().isdigit():
                raise RuntimeError("Virtual display failed")
            self.display_name = ":"+number.decode().strip()
            env = dict(os.environ, DISPLAY=self.display_name, XDG_SESSION_TYPE="x11")
            env.pop("WAYLAND_DISPLAY", None)
            args = [self.executable, "--new-window", "--ozone-platform=x11", "--user-data-dir="+str(Path(self.temp.name)/"profile"), str(self.root)]
            from ..resource_budget import scoped_command
            args = scoped_command(args, "ide", self.root)
            proc = await asyncio.create_subprocess_exec(*args, env=env, cwd=self.root, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            self.children_processes.append(proc)
            self.ready = True
            self.status("Streaming | Ctrl+Q closes session | experimental 4 FPS")
        except Exception as exc:
            self.status("Stream startup failed: "+str(exc))

    async def capture(self):
        if not self.ready or self.busy:
            return
        self.busy = True
        try:
            frame = await asyncio.to_thread(ImageGrab.grab, xdisplay=self.display_name)
            self.query_one("#stream-frame").image = frame
        except Exception as exc:
            self.ready = False
            self.status("Capture failed: "+str(exc))
        finally:
            self.busy = False

    async def send_input(self, *args):
        if self.ready:
            proc = await asyncio.create_subprocess_exec("xdotool", *args, env=dict(os.environ, DISPLAY=self.display_name), stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            await proc.wait()

    async def on_click(self, event: events.Click):
        frame = self.query_one("#stream-frame")
        if event.widget is not frame or not self.ready:
            return
        region = frame.content_region
        if not region.width or not region.height:
            return
        x = max(0,min(1279,int((event.screen_x-region.x)*1280/region.width)))
        y = max(0,min(719,int((event.screen_y-region.y)*720/region.height)))
        await self.send_input("mousemove", str(x), str(y), "click", str(event.button or 1))
        event.stop()

    async def on_key(self, event: events.Key):
        if not self.ready or event.key == "ctrl+q":
            return
        event.stop()
        event.prevent_default()
        if event.character and event.character.isprintable():
            await self.send_input("type", "--", event.character)
        else:
            aliases = {"enter":"Return","escape":"Escape","backspace":"BackSpace","tab":"Tab","up":"Up","down":"Down","left":"Left","right":"Right","delete":"Delete","home":"Home","end":"End","pageup":"Page_Up","pagedown":"Page_Down","space":"space"}
            parts = event.key.split("+")
            parts[-1] = aliases.get(parts[-1],parts[-1])
            await self.send_input("key", "+".join(parts))

    def on_button_pressed(self, event):
        if event.button.id == "stream-close":
            self.action_close_stream()

    def action_close_stream(self):
        parent = self.parent
        if parent:
            for child in parent.children:
                if child is not self:
                    child.display = True
        self.remove()

    async def on_unmount(self):
        self.ready = False
        for proc in reversed(self.children_processes):
            if proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), 3)
                except asyncio.TimeoutError:
                    proc.kill()
                    await proc.wait()
        if self.temp:
            self.temp.cleanup()
