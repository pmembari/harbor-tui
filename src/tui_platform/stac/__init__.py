"""STAC feature package.

New code should import from `tui_platform.stac.queries` and
`tui_platform.stac.spatial_search`. Legacy top-level module paths remain
available for existing callers. UI modules move incrementally.
"""

__all__ = ["queries", "spatial_search"]
