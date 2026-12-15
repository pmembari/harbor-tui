"""Desktop subsystem ownership and migration boundary.

The existing tui_platform.<module> imports remain stable while components
are gradually moved behind this package boundary.
"""

__all__ = [
    "app_icons",
    "desktop_apps",
    "dock_cli",
    "host_apps",
    "host_apps_widget",
    "native_dock"
]
