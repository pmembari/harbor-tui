# Changelog

## 0.2.0 (unreleased)

### Platform and S3
- Unified Harbor and AWS/S3 workspace, authentication, object browsing, terminal and logs, cancellation and resizable panels.
- Image double-click preview, metadata tooltips and collapsible Explorer/GeoKit sidebar.

### GeoKit
- Raster preview, band inspection, colormaps, stretch, thresholds, AOI polygon tools and sampled pixel statistics.
- Isolated raster loading and persistent local COG caching: first load downloads and converts the source to `<source-stem>_rendered.tif`; unchanged objects reuse the cached file after HEAD validation.
- XYZ imagery, railway and optional Google satellite providers; terrain and DEM controls.
- MapLibre Earth and raster resolution modes, zoom percentage, opacity, terrain relief and geographic vector input (GeoParquet and CSV).
- Ordered layer tree with visibility, legend and two-layer drag/drop.
- Map corner navigation, Ctrl-wheel zoom and viewport fitting on open and resize.

### Packaging and validation
- Platform TUI entry points and package migration; retain harbor-tui command.
- Expanded CI, raster tests and workspace documentation, including GeoKit installation, MapLibre runtime setup, cache configuration, layer controls and vector input.
- Release gates: tests, strict docs build, container build, dependency/image review and Kitty/MapLibre smoke testing. Runtime verification remains pending.

## 0.1.0 (unreleased)

- Interactive registry browser, client detection, credential reuse, private diagnostics and directory picker.
- Hatch packaging, documentation and Rocky Linux container build.
