"""Optional browser surface for Kitty; web pages are rendered by Chromium."""
import asyncio
import hashlib
import io
import time
from PIL import Image
from textual import events
from textual.containers import Vertical
from textual.containers import Horizontal
from textual.widgets import Button, Input, Static
from textual_image.widget import TGPImage

class BrowserView(Vertical):
    CSS = """
    BrowserView { layout: vertical; layer: foreground2; width: 100%; height: 1fr; }
    #browser-bar { height: 3; }
    #browser-url { width: 1fr; }
    #browser-status { height: 1; }
    #browser-frame { width: 100%; height: 1fr; }
    """
    from ..shortcut_settings import load as _load_shortcuts
    BINDINGS = [(_load_shortcuts()["close_browser"],"close_browser","Close browser")]
    def __init__(self, url="https://example.com", password=None):
        super().__init__()
        self.url, self.password = url, password
        self.driver = self.browser = self.page = None
        self.busy = False
        self.last_frame = None
        self.last_activity = 0
        self.last_capture = 0
        self.viewport = (1280,720)

    def compose(self):
        with Horizontal(id="browser-bar"):
            yield Button("Back to app",id="browser-close")
            yield Button("←",id="browser-back")
            yield Button("→",id="browser-forward")
            yield Button("Reload",id="browser-reload")
            yield Input(self.url,id="browser-url")
            yield Button("Go",id="browser-go")
        yield Static("Starting Chromium...",id="browser-status",markup=False)
        yield TGPImage(Image.new("RGB",self.viewport),id="browser-frame")

    def status(self, value):
        self.query_one("#browser-status",Static).update(value)

    def on_mount(self):
        self.run_worker(self.start(),group="browser-start",exclusive=True)
        self.set_interval(0.1,self.capture)

    async def start(self):
        try:
            from playwright.async_api import async_playwright
            self.driver = await async_playwright().start()
            self.browser = await self.driver.chromium.launch(headless=True)
            self.page = await self.browser.new_page(viewport={"width":1280,"height":720})
            for attempt in range(20):
                try:
                    await self.page.goto(self.url,wait_until="domcontentloaded",timeout=5000)
                    break
                except Exception:
                    if attempt == 19:
                        raise
                    await asyncio.sleep(0.5)
            if self.password:
                field = self.page.locator('input[type="password"]')
                if await field.count():
                    await field.first.fill(self.password)
                    await field.first.press("Enter")
                self.password = None
            self.status("Chromium ready | HTTP page loaded | Back to app closes browser")
        except Exception as exc:
            self.status("Browser unavailable: "+type(exc).__name__+": "+str(exc).splitlines()[0]+" | pip install playwright; python -m playwright install chromium")

    async def capture(self):
        if not self.page or self.busy or not self.display:
            return
        now = time.monotonic()
        if now-self.last_capture < (0.1 if now-self.last_activity < 3 else 1):
            return
        self.busy = True
        self.last_capture = now
        try:
            region = self.query_one("#browser-frame").content_region
            size = (max(320, region.width * 9), max(200, region.height * 18))
            if size != self.viewport:
                await self.page.set_viewport_size({"width":size[0],"height":size[1]})
                self.viewport = size
            data = await self.page.screenshot(type="jpeg",quality=85,timeout=3000)
            digest = hashlib.blake2b(data,digest_size=16).digest()
            if digest != self.last_frame:
                self.query_one("#browser-frame").image = Image.open(io.BytesIO(data)).copy()
                self.last_frame = digest
        except Exception as exc:
            self.status("Capture failed: "+type(exc).__name__+": "+str(exc).splitlines()[0])
        finally:
            self.busy = False

    def point(self,event):
        region = self.query_one("#browser-frame").content_region
        if not region.width or not region.height or not region.contains(event.screen_x,event.screen_y):
            return None
        return ((event.screen_x-region.x)*self.viewport[0]/region.width,(event.screen_y-region.y)*self.viewport[1]/region.height)

    async def on_mouse_down(self,event):
        point = self.point(event)
        if self.page and point:
            self.screen.set_focus(None)
            self.last_activity = time.monotonic()
            await self.page.mouse.move(*point)
            await self.page.mouse.down(button={1:"left",2:"middle",3:"right"}.get(event.button,"left"))
            event.stop()

    async def on_mouse_up(self,event):
        point = self.point(event)
        if self.page and point:
            await self.page.mouse.move(*point)
            await self.page.mouse.up(button={1:"left",2:"middle",3:"right"}.get(event.button,"left"))
            event.stop()

    async def on_mouse_move(self,event):
        point = self.point(event)
        if self.page and point:
            await self.page.mouse.move(*point)

    async def on_mouse_scroll_down(self,event):
        if self.page and self.point(event):
            self.last_activity = time.monotonic()
            await self.page.mouse.wheel(0,120)
            event.stop()

    async def on_mouse_scroll_up(self,event):
        if self.page and self.point(event):
            self.last_activity = time.monotonic()
            await self.page.mouse.wheel(0,-120)
            event.stop()

    async def on_key(self,event):
        from ..shortcut_settings import load
        if event.key == load()["close_browser"]:
            event.stop()
            event.prevent_default()
            self.action_close_browser()
            return
        if not self.page or event.key in ("left_control","right_control","left_shift","right_shift","left_alt","right_alt","ctrl+q") or isinstance(self.screen.focused,Input):
            return
        event.stop()
        event.prevent_default()
        self.last_activity = time.monotonic()
        if event.character and event.character.isprintable():
            await self.page.keyboard.type(event.character)
        else:
            aliases = {"ctrl":"Control","alt":"Alt","shift":"Shift","enter":"Enter","escape":"Escape","backspace":"Backspace","tab":"Tab","up":"ArrowUp","down":"ArrowDown","left":"ArrowLeft","right":"ArrowRight","delete":"Delete","home":"Home","end":"End","pageup":"PageUp","pagedown":"PageDown","space":"Space"}
            try:
                await self.page.keyboard.press("+".join(aliases.get(k,k) for k in event.key.split("+")))
            except Exception:
                pass

    async def navigate(self):
        if self.page:
            url = self.query_one("#browser-url",Input).value.strip()
            if not url.startswith(("http://","https://","about:blank")):
                self.status("Enter an HTTP or HTTPS URL.")
                return
            try:
                self.status("Loading page...")
                response = await self.page.goto(url,wait_until="domcontentloaded")
                self.status("Page loaded | HTTP "+str(response.status) if response else "Page loaded")
                self.last_activity = time.monotonic()
            except Exception as exc:
                self.status(str(exc).splitlines()[0])

    async def on_input_submitted(self,event):
        await self.navigate()

    async def on_button_pressed(self,event):
        key = event.button.id
        if key == "browser-close":
            self.action_close_browser()
        elif self.page:
            if key == "browser-go":
                await self.navigate()
            elif key == "browser-back":
                await self.page.go_back()
            elif key == "browser-forward":
                await self.page.go_forward()
            elif key == "browser-reload":
                await self.page.reload()

    def action_close_browser(self):
        parent = self.parent
        if parent:
            for child in parent.children:
                if child is not self:
                    child.display = True
        self.remove()

    async def on_unmount(self):
        if self.browser:
            await self.browser.close()
        if self.driver:
            await self.driver.stop()
