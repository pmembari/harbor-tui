"""Reusable STAC inline navigation and results widgets."""
from __future__ import annotations
from rich.text import Text
from textual.containers import Vertical
from textual.widgets import Button, DataTable, Static
from ..chromium_controls import ChromiumControlStrip

class StacHoverMenu(Vertical):
    """Click-open category; close after two seconds outside the entire menu."""
    def __init__(self, label, **kwargs):
        super().__init__(**kwargs)
        self.menu_label = label
        self._close_timer = None

    def compose(self):
        from ..aws.app import TGPImage, SixelImage, native_backend
        from ..toolbar_icons import toolbar_icon
        backend = native_backend()
        image_type = TGPImage if backend == "kitty" else SixelImage if backend == "sixel" else None
        name = {"◈": "view", "⬠": "aoi", "▤": "items", "⚒": "tools"}.get(self.menu_label)
        if image_type is not None and name:
            yield image_type(toolbar_icon(name), classes="stac-menu-art")
        trigger = Button(self.menu_label + " ▾", classes="stac-menu-trigger")
        if image_type is not None and name:
            trigger.display = False
        yield trigger

    def on_mount(self):
        trigger = self.query_one(".stac-menu-trigger")
        self.move_child(trigger, before=0)
        trigger.tooltip = {"◈": "Map view", "⬠": "AOI drawing", "▤": "STAC items", "⚒": "Tools"}.get(self.menu_label, self.menu_label)
        self._set_open(False)

    def _cancel_close(self):
        if self._close_timer is not None:
            self._close_timer.stop()
            self._close_timer = None

    def _set_open(self, opened):
        self._cancel_close()
        if opened and self.parent is not None:
            for sibling in self.parent.children:
                if isinstance(sibling, StacHoverMenu) and sibling is not self:
                    sibling._set_open(False)
        self.set_class(opened, "menu-open")
        if self.parent is not None:
            self.parent.styles.width = 16 if any(isinstance(child, StacHoverMenu) and child.has_class("menu-open") for child in self.parent.children) else 6
        graphic = next((child for child in self.children
                        if isinstance(child, ChromiumControlStrip)
                        and child.has_class("chromium-auto-menu")), None)
        graphical = bool(graphic and graphic.page)
        for child in self.children:
            if not child.has_class("stac-menu-trigger") and not child.has_class("stac-menu-art"):
                child.display = opened and not (
                    graphical and isinstance(child, Button))
        self.query_one(".stac-menu-trigger", Button).label = self.menu_label + (" ▴" if opened else " ▾")

    def on_enter(self, event):
        self._cancel_close()

    def on_leave(self, event):
        if self.has_class("menu-open"):
            self._cancel_close()
            self._close_timer = self.set_timer(2.0, self._close_if_outside)

    def _close_if_outside(self):
        self._close_timer = None
        mouse = self.app.mouse_position
        if not self.region.contains(mouse.x, mouse.y):
            self._set_open(False)

    def on_key(self, event):
        if event.key == "escape" and self.has_class("menu-open"):
            event.stop()
            self._set_open(False)
            self.query_one(".stac-menu-trigger").focus()

    def on_click(self, event):
        if event.widget is not None and event.widget.has_class("stac-menu-art"):
            event.stop()
            self._set_open(not self.has_class("menu-open"))

    def on_button_pressed(self, event):
        if event.button.has_class("stac-menu-trigger"):
            event.stop()
            self._set_open(not self.has_class("menu-open"))
        else:
            self._set_open(False)


class StacEntryTable(DataTable):
    """Use Textual's native row selection dispatch for mouse and keyboard."""
    pass


class StacZoomSlider(Static):
    """Volume-style zoom control; render the map only on release."""
    can_focus = True

    def sync(self, value):
        self.value = value
        self.refresh()

    def render(self):
        value = getattr(self, "value", 50)
        height = max(1, self.content_size.height - 2)
        thumb = round((100-value) * (height-1) / 99)
        result = Text("Zoom\n", style="dim")
        for row in range(height):
            result.append("●" if row == thumb else "┃" if row > thumb else "│",
                          style="bold cyan" if row >= thumb else "dim")
            result.append("\n")
        result.append(f"{value}%")
        return result

    def _select(self, event):
        height = max(1, self.content_size.height - 2)
        row = event.screen_y - self.content_region.y - 1
        self.sync(max(1, min(100, 100 - round(99 * row / max(1,height-1)))))

    def on_mouse_down(self, event):
        if event.button != 1:
            return
        event.stop()
        self.focus()
        self._dragging = True
        self.capture_mouse()
        self._select(event)

    def on_mouse_move(self, event):
        if getattr(self, "_dragging", False):
            event.stop()
            self._select(event)

    def on_mouse_up(self, event):
        if getattr(self, "_dragging", False):
            event.stop()
            self._dragging = False
            self.release_mouse()
            self._select(event)
            self._commit()

    def _commit(self):
        browser = self.parent
        while browser is not None and not isinstance(browser, _browser_type()):
            browser = browser.parent
        if browser is not None and browser.map_percent != self.value:
            browser._remember()
            browser.map_percent = self.value
            browser._refresh_map_view()

    def on_key(self, event):
        if event.key in ("left", "right", "up", "down", "home", "end"):
            event.stop()
            event.prevent_default()
            value = getattr(self, "value", 50)
            self.sync({"left":max(1,value-1),"right":min(100,value+1),"up":min(100,value+1),"down":max(1,value-1),"home":1,"end":100}[event.key])
            self._commit()
        elif event.key == "escape" and getattr(self, "_dragging", False):
            event.stop()
            self._dragging = False
            self.release_mouse()
            browser = self.parent
            while browser is not None and not isinstance(browser, _browser_type()):
                browser = browser.parent
            if browser is not None:
                self.sync(browser.map_percent)


def _browser_type():
    from ..stac_browser import StacBrowser
    return StacBrowser
