"""Map-first GeoKit menu definitions and viewport calculations."""
from __future__ import annotations


def action_groups(ctx, bands):
    """Use existing action IDs rather than duplicating raster operations."""
    polygon = len(set(map(tuple, ctx.get("aoi", [])))) >= 3
    native = ctx.get("renderer", "classic") != "classic"
    terrain = bool(ctx.get("dem_path")) and native
    is_3d = ctx.get("terrain_mode") == "3D"
    return [
        ("Navigation", [
            ("raster-fit", "Fit raster extent", True),
            ("raster-zoom-in", "Zoom in", ctx.get("maplibre_zoom_offset", 0) < 0 if is_3d else ctx.get("zoom", 1) < 64),
            ("raster-zoom-out", "Zoom out", ctx.get("maplibre_zoom_offset", 0) > -9.9 if is_3d else ctx.get("zoom", 1) > 1),
            *[("raster-pan-" + d, "Pan " + d, True) for d in ("left", "right", "up", "down")],
        ]),
        ("Terrain / DEM", [
            ("geokit-panel-terrain", "Terrain settings…", True),
            ("raster-terrain-mode", "Switch to 2D" if is_3d else "Enable 3D terrain", native),
            ("raster-terrain-load", "Load DEM", native),
            ("raster-terrain-surface", "Cycle surface", terrain),
            ("raster-terrain-rotate", "Rotate", terrain),
            ("raster-terrain-pitch", "Pitch", terrain),
            ("raster-terrain-height", "Vertical exaggeration", terrain),
            ("raster-terrain-home", "Earth home", terrain),
        ]),
        ("Layers", [
            ("geokit-panel-layers", "Layer settings…", True),
            ("raster-layer-toggle", "Hide raster" if ctx.get("layer_visible", True) else "Show raster", native),
            ("raster-osm-toggle", "Hide basemap" if ctx.get("osm") else "Show basemap", native),
            ("layer-tree-reverse", "Reverse layer order", native),
            ("raster-opacity-up", "Increase opacity", native),
            ("raster-opacity-down", "Decrease opacity", native),
        ]),
        ("Raster", [
            ("geokit-panel-display", "Display settings…", True),
            ("raster-band-prev", "Previous band", ctx.get("band", 1) > 1),
            ("raster-band-next", "Next band", ctx.get("band", 1) < bands),
            ("raster-palette-prev", "Previous palette", True),
            ("raster-palette-next", "Next palette", True),
            ("raster-stretch-up", "Increase stretch", ctx.get("stretch", 2) < 10),
            ("raster-stretch-down", "Decrease stretch", ctx.get("stretch", 2) > 0),
            ("geokit-panel-filter", "Raster filtering…", True),
            ("raster-threshold-reset", "Reset threshold", native),
            ("raster-renderer", "Cycle graphics renderer", True),
        ]),
        ("AOI / Polygon", [
            ("raster-aoi-draw", "Finish polygon" if ctx.get("drawing") else "Draw polygon", True),
            ("raster-aoi-undo", "Undo vertex", bool(ctx.get("aoi"))),
            ("raster-aoi-clear", "Clear polygon", bool(ctx.get("aoi"))),
            ("geokit-panel-aoi", "AOI settings…", True),
            ("raster-aoi-export", "Export AOI", polygon),
        ]),
        ("Download", [
            ("geokit-panel-aoi", "AOI export settings…", True),
            ("raster-aoi-export", "Download selected AOI", polygon),
            ("raster-download-original", "Download full GeoTIFF", True),
        ]),
        ("Information", [
            ("geokit-panel-info", "Raster information…", True),
            ("geokit-panel-hide", "Hide settings panel", True),
            ("raster-close", "Close raster", True),
        ]),
    ]


def panel_groups():
    return [
        ("Visualization", [
            ("geokit-panel-layers", "Layers / basemap", True),
            ("geokit-panel-terrain", "Terrain / DEM", True),
            ("geokit-panel-display", "Display settings", True),
        ]),
        ("Analysis", [
            ("geokit-panel-aoi", "AOI workspace", True),
            ("geokit-panel-filter", "Raster filtering", True),
            ("geokit-panel-info", "Raster information", True),
        ]),
        ("Panel", [("geokit-panel-hide", "Hide settings panel", True)]),
    ]


def map_cells(width, height, occupied=0):
    return max(1, width), max(1, height - occupied)


def viewport_pixels(cells, cell_pixels):
    """Cap preview cost uniformly instead of stretching wide viewports."""
    w, h = (max(1, n * px) for n, px in zip(cells, cell_pixels))
    scale = min(1., 1920 / w, 1200 / h)
    return max(64, round(w * scale)), max(64, round(h * scale))
