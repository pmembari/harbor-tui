# Changelog

## 0.2.0 (unreleased)

- Renamed the repository-facing package and distribution from `platform_tui` / `platform-tui` and `harbor-tui` to `tui_platform` / `tui-platform`. Kept the `harbor-tui` command as a compatibility alias for Harbor-specific CLI users.
- GitHub release v0.1.1 is a historical Harbor-era release from 2026-12-11; do not overwrite its tag. The forthcoming v0.2.0 release will be named **TUI Platform v0.2.0**.


### Platform and S3
- Unified Harbor and AWS/S3 workspace, authentication, object browsing, terminal and logs, cancellation and resizable panels.
- Image double-click preview, metadata tooltips and collapsible Explorer/GeoKit sidebar.

### STAC
- Added a GEO-WKT-inspired AOI/WKT tab: STAC Item and drawn AOI extraction, WKT/GeoJSON conversion, EPSG reprojection, local map AOI editing and bounding-box search input.
- Added GET item search by collections, bbox, datetime and limit, full JSON inspection and optional 2D/3D footprint map controls.
- Embedded STAC and its authentication dropdown in the persistent workspace; switching tools retains catalog state.
- Named STAC authentication profiles, environment import, IAM password-grant and bearer tokens, private local INI files and HTTPS origin-scoped authorization.
- Added a lightweight, read-only native Textual STAC browser for static catalogs, STAC API collections, items and asset links. No Node/Vue or extra GIS dependencies.

### GeoKit
- Raster preview, band inspection, colormaps, stretch, thresholds, AOI polygon tools and sampled pixel statistics.
- Isolated raster loading and persistent local COG caching: first load downloads and converts the source to `<source-stem>_rendered.tif`; unchanged objects reuse the cached file after HEAD validation.
- XYZ imagery, railway and optional Google satellite providers; terrain and DEM controls.
- MapLibre Earth and raster resolution modes, zoom percentage, opacity, terrain relief and geographic vector input (GeoParquet and CSV).
- Ordered layer tree with visibility, legend and two-layer drag/drop.
- Map corner navigation, Ctrl-wheel zoom and viewport fitting on open and resize.

### Packaging and validation
- TUI Platform entry points and package migration; retain harbor-tui command.
- Expanded CI, raster tests and workspace documentation, including GeoKit installation, MapLibre runtime setup, cache configuration, layer controls and vector input.
- Release gates: tests, strict docs build, container build, dependency/image review and Kitty/MapLibre smoke testing. Runtime verification remains pending.

## 0.1.0 (unreleased)

- Interactive registry browser, client detection, credential reuse, private diagnostics and directory picker.
- Hatch packaging, documentation and Rocky Linux container build.
