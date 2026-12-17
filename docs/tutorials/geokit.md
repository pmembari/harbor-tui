# GeoKit: raster and 3D Earth viewer

## Install and open

```bash
python -m pip install -e '.[raster]'
kitty --hold tui-platform
```

Select S3 Storage, configure Authentication, open a bucket and double-click a GeoTIFF. Preview is also available in the toolbar. Expand GeoKit in the Explorer sidebar. The 2D map fits the raster into the available rendering area; use Fit to restore its extent.

## Map controls

| Control | Purpose |
| --- | --- |
| Corner arrows | Pan the map |
| Fit | Restore the raster extent |
| Ctrl + mouse wheel | Change zoom |
| Layer checkbox | Toggle visibility |
| Drag layer handle | Reorder the two raster/basemap layers |
| Opacity slider | Change scientific raster transparency |
| Draw AOI | Select a polygon on the map |
| Undo | Remove the last AOI vertex |

The layer list reads from top to bottom. Expand Band / legend for the current colormap and stretch. Raster filtering changes the displayed selection, not the source file.

## 3D Earth and raster modes

Expand Terrain / DEM, select Earth or Raster mode, set the zoom percentage and apply it. The default is 100%. Earth mode fits the raster extent at 100%; Raster mode can zoom further based on source pixel spacing. At 1% the camera shows the globe overview. Intermediate percentages scale the camera zoom relative to the selected extent. Terrain is enabled at map zoom 5 and above. Click a location to recenter without intentionally changing zoom. Rotate, Pitch and Height adjust the camera and terrain exaggeration.

The first 3D request attempts to install Playwright and Chromium if missing. To prepare them manually in the same Python environment:

```bash
python -m pip install playwright
python -m playwright install chromium
```

Network access and Chromium system dependencies are required. The offscreen browser is reused and its frames are displayed inside the terminal. Tile loading and screenshot capture can still introduce latency.

The 3D renderer uses Sentinel-2 cloudless imagery by EOX and the **selected DEM** (Auto/Terrarium or the provided GeoTIFF/S3 DEM). It reprojects measured elevations into local, bounded Terrarium tiles and drapes scientific pixels independently, with configurable opacity and hillshade. The status shows the measured elevation range in metres and the fraction of DEM coverage. Areas outside the sampled DEM are flat; they are not included in the measured elevation statistics. Height changes visual exaggeration only. A coarse scientific raster never determines terrain elevation. Google Satellite is an optional separate XYZ provider requiring GOOGLE_MAPS_API_KEY and the Google Map Tiles API. It is not the default MapLibre imagery. Provider terms and attribution apply.

## Local raster cache

The first load downloads the source and converts it to a losslessly compressed COG with nearest-neighbor overviews. The default directory is ~/.cache/tui-platform/rasters (or under XDG_CACHE_HOME). Set TUI_PLATFORM_RASTER_CACHE before launching to override it. Each object identity has its own subdirectory containing <source-stem>_rendered.tif. Subsequent loads validate remote metadata with HEAD and reuse the COG when unchanged. Credentials and connectivity are still required. The current COG path does not enforce a disk quota; remove unused cache directories while the application is closed. Source rasters are not modified.

## Geographic vectors

GeoParquet requires optional dependencies:

```bash
python -m pip install geopandas pyarrow
```

GeoParquet must declare a CRS and is converted to WGS84. CSV requires latitude/lat and longitude/lon/lng columns in WGS84. GeoJSON FeatureCollections are also accepted by the vector reader. Preview is limited to 50,000 rows or features. Invalid CSV coordinates are skipped. Vector styling and full multi-layer 3D ordering are not yet comprehensive.

## Validation and limitations

Kitty graphics, live S3 access, browser installation, terrain tiles and interactive controls require environment-specific smoke testing. Displayed raster statistics may be sampled; do not treat rendered colors as original numeric values. AOI polygon tools are not a complete GIS editing suite.
