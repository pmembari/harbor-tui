"""Geo subsystem ownership and migration boundary.

The existing tui_platform.<module> imports remain stable while components
are gradually moved behind this package boundary.
"""

__all__ = [
    "geo_operations",
    "geo_apps_plate"
]
