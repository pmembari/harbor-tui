"""Single bounded rendering box for the unified TUI workspace.

The surface owns the visibility of embedded application widgets, not their
lifecycle or external processes. Textual, Chromium and Kitty-backed child
widgets all render in the same fixed-size viewport.
"""
from __future__ import annotations

from textual.containers import Vertical
from textual.widget import Widget


class AppView(Vertical):
    """Keep application switching inside one stable Textual layout rectangle.

    register_app accepts existing, directly mounted child widgets. Switching
    visibility never unmounts them, preserving browser navigation, map state,
    running transfers, and any embedded graphical session.

    A companion is only needed for the existing STAC raster-editing split view,
    where the S3/GeoKit widget and STAC widget intentionally share the box.
    """

    DEFAULT_CSS = """
    AppView {
        height: 1fr;
        width: 100%;
        min-height: 0;
        min-width: 0;
        overflow: hidden;
        background: #151d25;
        border: round #334155;
    }
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._apps: dict[str, Widget] = {}
        self.active_app: str | None = None

    @property
    def registered_apps(self) -> tuple[str, ...]:
        """Application identifiers in registration order."""
        return tuple(self._apps)

    def register_app(self, name: str, widget: Widget) -> None:
        """Register a direct child; this does not remount or relayout it."""
        if not name or not isinstance(name, str):
            raise ValueError("An application needs a non-empty identifier")
        if widget.parent is not self:
            raise ValueError("Application widgets must be direct AppView children")
        if name in self._apps and self._apps[name] is not widget:
            raise ValueError("Application identifier is already registered: " + name)
        self._apps[name] = widget

    def show_app(self, name: str, *, companion: str | None = None) -> None:
        """Display an app inside this box, hiding but retaining the others."""
        visible = {name}
        if companion is not None:
            visible.add(companion)
        unknown = visible.difference(self._apps)
        if unknown:
            raise ValueError("Unregistered application: " + ", ".join(sorted(unknown)))
        for key, widget in self._apps.items():
            widget.display = key in visible
        self.active_app = name

    def app_widget(self, name: str) -> Widget:
        """Return the embedded child without changing its state."""
        return self._apps[name]
