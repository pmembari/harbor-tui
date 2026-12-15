"""Croft subsystem ownership and migration boundary.

The existing tui_platform.<module> imports remain stable while components
are gradually moved behind this package boundary.
"""

__all__ = [
    "croft_code_intelligence",
    "croft_extension_marketplace",
    "croft_launcher",
    "croft_python_launcher",
    "croft_theme_marketplace",
    "croft_ui_installer",
    "croft_vscode_compat"
]
