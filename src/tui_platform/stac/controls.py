"""Reusable STAC inline navigation and results widgets."""
from __future__ import annotations
from rich.text import Text
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Static

class StacMapMenus(Horizontal):
    """Fixed left icon rail with one right-opening, scrollable submenu."""
    GROUPS = (("view", "◈", "Map view"), ("aoi", "⬠", "AOI drawing"),
              ("items", "▤", "STAC items"), ("tools", "⚒", "Tools"))

    def on_mount(self):
        self.open_group = None
        # App-wide Button styling can outrank local CSS. Guarantee enough
        # drawable cells after borders/padding, even under the global theme.
        for button in self.query("#stac-menu-rail Button"):
            button.styles.width = 8
            button.styles.min_width = 8
            button.styles.padding = 0
            button.styles.line_pad = 0
            button.styles.text_overflow = "ellipsis"
        for button in self.query(".stac-flyout Button"):
            button.styles.line_pad = 0
            button.styles.text_overflow = "ellipsis"
        self.close_menu(restore_focus=False)

    def set_group(self, group):
        if group == self.open_group:
            self.close_menu()
            return
        self.open_group = group
        self.styles.width = 34
        for key, _, _ in self.GROUPS:
            self.query_one("#stac-menu-" + key).display = key == group
            self.query_one("#stac-trigger-" + key, Button).set_class(key == group, "active")

    def close_menu(self, *, restore_focus=True):
        previous = getattr(self, "open_group", None)
        self.open_group = None
        self.styles.width = 8
        for key, _, _ in self.GROUPS:
            self.query_one("#stac-menu-" + key).display = False
            self.query_one("#stac-trigger-" + key, Button).remove_class("active")
        if previous and restore_focus:
            self.query_one("#stac-trigger-" + previous, Button).focus()
        return previous is not None

    def contains_pointer(self, x, y):
        # The transparent area beneath a short flyout remains interactive.
        rail = self.query_one("#stac-menu-rail")
        if rail.region.contains(x, y):
            return True
        if self.open_group:
            return self.query_one("#stac-menu-" + self.open_group).region.contains(x, y)
        return False

    def on_button_pressed(self, event):
        control = event.button.id or ""
        if control.startswith("stac-trigger-"):
            event.stop()
            self.set_group(control.removeprefix("stac-trigger-"))
        else:
            self.close_menu()

    def on_key(self, event):
        focused = self.app.focused
        if event.key == "escape" and self.open_group:
            self.close_menu()
        elif event.key == "right":
            if focused and (focused.id or "").startswith("stac-trigger-"):
                group = focused.id.removeprefix("stac-trigger-")
                if group != self.open_group:
                    self.set_group(group)
            if not self.open_group:
                return
            for button in self.query_one("#stac-menu-" + self.open_group).query(Button):
                if not button.disabled:
                    button.focus()
                    break
        elif event.key == "left" and self.open_group:
            self.close_menu()
        elif event.key in ("up", "down"):
            if focused and (focused.id or "").startswith("stac-trigger-"):
                buttons = list(self.query("#stac-menu-rail Button"))
            elif self.open_group:
                buttons = [b for b in self.query_one("#stac-menu-" + self.open_group).query(Button) if not b.disabled]
            else:
                return
            if buttons:
                i = buttons.index(focused) if focused in buttons else 0
                buttons[(i + (1 if event.key == "down" else -1)) % len(buttons)].focus()
        else:
            return
        event.stop()
        event.prevent_default()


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
