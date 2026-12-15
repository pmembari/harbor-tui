"""Shared subsystem ownership and migration boundary.

The existing tui_platform.<module> imports remain stable while components
are gradually moved behind this package boundary.
"""

__all__ = [
    "clipboard",
    "context_actions",
    "find_palette",
    "information_panel",
    "resource_budget",
    "runtime_logs",
    "runtime_settings",
    "shortcut_settings",
    "toolbar_icons"
]
