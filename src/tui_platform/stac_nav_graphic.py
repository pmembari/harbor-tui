"""Transparent, pixel-rendered, Chromium-style map controls.

The widget shares the existing STAC navigation state. It creates no browser,
desktop window, network request, or independent map camera.
"""
from __future__ import annotations

from PIL import Image, ImageDraw, ImageFont
from textual.containers import Vertical
from textual.widgets import Static

WIDTH, HEIGHT = 216, 388
BUTTONS = {
    "up": (108, 65, 20),
    "left": (62, 110, 20),
    "fit": (108, 110, 20),
    "right": (154, 110, 20),
    "down": (108, 155, 20),
    "minus": (79, 212, 24),
    "plus": (137, 212, 24),
}


def _font(size):
    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                 "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    return ImageFont.load_default()


def artwork(percent: int, step: float) -> Image.Image:
    """Return a transparent RGBA control image, without a panel background."""
    picture = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(picture)
    draw.text((108, 9), "N", fill="#54e9df", font=_font(23), anchor="mt",
              stroke_width=1, stroke_fill="#183741")
    for action, (cx, cy, radius) in BUTTONS.items():
        draw.rounded_rectangle((cx-radius-2, cy-radius-2, cx+radius+2, cy+radius+2),
                               radius=12, fill=(225, 238, 244, 45))
        draw.rounded_rectangle((cx-radius, cy-radius, cx+radius, cy+radius),
                               radius=11, fill=(19, 32, 43, 244),
                               outline=(173, 206, 219, 225), width=2)
        if action in ("up", "down", "left", "right"):
            if action == "up":
                pts = [(cx-9,cy+4),(cx,cy-5),(cx+9,cy+4)]
            elif action == "down":
                pts = [(cx-9,cy-4),(cx,cy+5),(cx+9,cy-4)]
            elif action == "left":
                pts = [(cx+4,cy-9),(cx-5,cy),(cx+4,cy+9)]
            else:
                pts = [(cx-4,cy-9),(cx+5,cy),(cx-4,cy+9)]
            draw.line(pts, fill="#ecf8fa", width=5, joint="curve")
        elif action == "fit":
            draw.rectangle((cx-9,cy-9,cx+9,cy+9),outline="#dff6f7",width=2)
            draw.ellipse((cx-3,cy-3,cx+3,cy+3),fill="#5eead4")
        else:
            draw.line((cx-10,cy,cx+10,cy),fill="#f0f9fc",width=5)
            if action == "plus":
                draw.line((cx,cy-10,cx,cy+10),fill="#f0f9fc",width=5)
    draw.text((108, 253), "Step° " + f"{step:g}", anchor="mm",
              font=_font(17), fill="#f3f8fc", stroke_width=1, stroke_fill="#254250")
    draw.line((108,285,108,350),fill="#effaff",width=4)
    draw.line((108,285,108,350),fill="#263845",width=1)
    y = round(350 - max(0,min(100,percent))*65/100)
    draw.ellipse((99,y-9,117,y+9),fill="#132b34",outline="#dcecf4",width=2)
    draw.ellipse((102,y-6,114,y+6),fill="#40ece0")
    draw.text((108, 372), f"{percent}%", anchor="mm", font=_font(17),
              fill="#f3f8fc", stroke_width=1, stroke_fill="#254250")
    return picture


class StacNavGraphic(Vertical, can_focus=True):
    """Single illustrated overlay: no opaque Textual buttons or input borders."""

    DEFAULT_CSS = """
    StacNavGraphic { layer: navigation; dock: left; width: 16; height: 15;
        margin: 1 0 0 1; background: transparent; border: none; padding: 0; }
    StacNavGraphic #stac-nav-image { width: 100%; height: 100%; background: transparent; }
    """

    def __init__(self, owner, **kwargs):
        super().__init__(**kwargs)
        self.owner = owner
        self._pressed = None
        self._last = None

    def compose(self):
        from .aws.app import TGPImage, SixelImage, native_backend
        backend = native_backend()
        kind = TGPImage if backend == "kitty" else SixelImage if backend == "sixel" else None
        if kind is None:
            yield Static("Map arrows: keyboard arrows, +/- to zoom", id="stac-nav-image")
        else:
            yield kind(artwork(self.owner.map_percent, self._step()), id="stac-nav-image")

    def _step(self):
        try:
            from textual.widgets import Input
            return float(self.owner.query_one("#stac-pan-step", Input).value)
        except (ValueError, LookupError):
            return 5.0

    def on_mount(self):
        self.set_interval(0.25, self.sync)

    def sync(self):
        state = (self.owner.map_percent, self._step())
        if state == self._last:
            return
        self._last = state
        frame = self.query_one("#stac-nav-image")
        if hasattr(frame, "image"):
            frame.image = artwork(*state)

    def _point(self, event):
        r = self.query_one("#stac-nav-image").content_region
        if not r.width or not r.height:
            return None
        x = (event.screen_x-r.x)*WIDTH/r.width
        y = (event.screen_y-r.y)*HEIGHT/r.height
        return x, y

    def _target(self, point):
        if point is None:
            return None
        x,y = point
        if 277 <= y <= 359 and 92 <= x <= 124:
            return "slider"
        if 239 <= y <= 270 and 55 <= x <= 160:
            return "step"
        for action,(cx,cy,radius) in BUTTONS.items():
            if abs(x-cx)<=radius+2 and abs(y-cy)<=radius+2:
                return action
        return None

    def _set_slider(self, point):
        if point is not None:
            y=max(285,min(350,point[1]))
            self.owner.map_percent = max(1,min(100,round((350-y)*100/65)))
            self.sync()

    def on_mouse_down(self, event):
        if event.button != 1:
            return
        point = self._point(event)
        target = self._target(point)
        if target is None:
            return
        event.stop()
        self.focus()
        self._pressed = target
        if target == "slider":
            self._initial = self.owner.map_percent
            self.owner._remember()
            self.capture_mouse()
            self._set_slider(point)

    def on_mouse_move(self, event):
        if self._pressed == "slider":
            event.stop()
            self._set_slider(self._point(event))

    def on_mouse_up(self, event):
        target = self._pressed
        if not target:
            return
        event.stop()
        self._pressed = None
        if target == "slider":
            self.release_mouse()
            self._set_slider(self._point(event))
            if self.owner.map_percent != self._initial:
                self.owner._refresh_map_view()
        elif self._target(self._point(event)) == target:
            if target == "step":
                from textual.widgets import Input
                field = self.owner.query_one("#stac-pan-step", Input)
                field.value = str(int(self._step()) % 5 + 1)
                self.sync()
            else:
                self.owner._remember()
                self.owner._map_action(target)

    def on_key(self, event):
        actions = {"up":"up","down":"down","left":"left","right":"right",
                   "+":"plus","-":"minus","f":"fit"}
        action = actions.get(event.key)
        if action:
            event.stop()
            event.prevent_default()
            self.owner._remember()
            self.owner._map_action(action)
