# Lightweight STAC Browser

TUI Platform includes a small **read-only STAC browser** for public static catalogs and basic STAC API endpoints. It is inspired by the discovery experience in [Radiant Earth's STAC Browser](https://github.com/radiantearth/stac-browser), but **does not embed, bundle, or install** that Vue application.

Browsing STAC metadata does not require Node.js or Chromium. AOI/WKT operations use the lightweight Python geometry libraries Shapely and PyProj. The optional 2D/3D map uses the existing GeoKit renderer.

## Open a catalog

1. Launch `tui-platform` and choose **STAC** in the top toolbar.
2. Enter a public STAC URL, for example the [Element 84 Earth Search](https://earth-search.aws.element84.com/v1/) API endpoint:
   `https://earth-search.aws.element84.com/v1`
3. Select **Open**.
4. Choose a Catalog, Collection, Items endpoint, or Item and press Enter to browse.
5. Select an Asset to see its URL and metadata, then choose **Copy URL**.
6. Use **Back** to return without another HTTP request; **Close** returns to S3.

The STAC pane does **not** require a Harbor or AWS login. Switching tabs preserves the catalog and other workspace state. Authentication expands inline.

## Scope

- Supports HTTP(S) STAC Catalog / Collection / Item JSON, API landing pages with advertised GET links, collection listings, and GeoJSON FeatureCollections with items.
- Resolves relative child, collection, item, data, and next-page links.
- Displays item metadata and HTTP(S), S3 and GCS asset links for copying, without downloading imagery. Only HTTP(S) links can be followed for STAC JSON.
- Uses an existing core dependency (`httpx`), with HTTP timeouts, a 2 MiB response limit and at most 150 visible rows.
- HTTPS is recommended. URL-embedded credentials and non-HTTP(S) STAC documents are not supported.
- The native browser stays lightweight; POST-based STAC search is not supported. Selecting a compatible GeoTIFF/COG asset allows you to open the shared GeoKit raster editor.

The native interface includes collection/item browsing, GET search filters, footprints and an optional raster editor. For functionality not implemented here, the full [STAC Browser](https://github.com/radiantearth/stac-browser) remains an alternative.

## Authentication profiles

Choose **Auth**, enter a profile name, and fill the fields or choose **Import env** to copy existing environment variables. **Save & use** writes the profile and selects it; **Load** reads a named profile into the form. Select Open to connect. Anonymous clears the active authentication.

Set `STAC_AUTH_PATH=/home/.stac/credentials` if that directory is writable by your account. Otherwise the default is `~/.stac/credentials`. The sibling `config` file holds endpoint settings. Both files use INI sections named after profiles and owner-only mode 0600. Secrets are stored locally in plaintext, not encrypted. Never commit these files.

Config fields: STAC_ENDPOINT_MAIN, STAC_ENDPOINT_RESULTS, IAM_URL, IAM_CLIENT_ID. Credentials fields: IAM_USERNAME, IAM_PASSWORD, IAM_CLIENT_SECRET, STAC_BEARER_TOKEN (optional alternative to IAM). The IAM URL must be the full HTTPS token endpoint. The password grant is supported for existing IAM deployments; prefer a supplied short-lived bearer token where possible. Tokens are cached in memory until near expiry. Authorization is sent only to configured HTTPS origins, including after redirects. Asset URLs remain copy-only; no authenticated asset downloads are implemented.

## Search and map

Expand Search, use the advertised GET search URL (or enter it manually), and enter comma-separated collection IDs, bbox west,south,east,north, datetime or interval, and limit 1–150. Search uses the active authentication profile. Static catalogs without a search endpoint can still be browsed. Select a row to inspect its complete JSON; Document JSON returns to the current document and Copy JSON copies the inspected object.

Select Map to enable the optional GeoKit MapLibre footprint view. Choose 2D or 3D, pan, zoom, rotate or Fit. Kitty or Sixel and the existing optional Chromium runtime are required. The 2D footprint map uses OpenStreetMap; the 3D view uses satellite imagery. Use **GeoKit** on a selected compatible raster asset for raster visualization. The map uses cached frames when available.

## AOI / WKT operations (GEO-WKT workflow)

The **AOI / WKT** tab is inside the right-hand STAC inspector, next to **Collections / Items** and **Information**. It follows the geometry recipes in [GEO-WKT](https://github.com/pmembari/GEO-WKT) without opening a new application.

1. Open a STAC Item, then select **AOI / WKT** and **From STAC** to extract its geometry as WKT. For collections without item geometry, the spatial extent is converted to a rectangular geometry.
2. Alternatively, select **Draw AOI** above the map, click at least three vertices, choose **Finish**, and click **From drawing** in the AOI/WKT tab.
3. Review or paste WKT in the editor. Its **Source EPSG** defaults to **4326** because STAC Item and drawn AOI geographic geometry uses WGS84.
4. Enter a **Target EPSG** (for example **3857** or **32622**) and select **Reproject WKT**. The result is displayed separately so the source geometry is preserved.
5. Select **To GeoJSON** to produce WGS84 (EPSG:4326) GeoJSON, or **Copy result** to copy the converted geometry.
6. Select **On map** to apply a single Polygon without holes as the AOI layer; this redraws locally without loading another map frame.
7. Select **Search bbox** to populate the STAC GET search bounding-box field from your AOI. Click the main **Search** button to run the query; the operation does not automatically transmit the AOI.

These operations run locally and do not send WKT/GeoJSON to any external service. **Search bbox** uses the geometry bounds, not an exact polygon intersection filter. Uploaded/pasted WKT is treated as data, and EPSG transformations use explicit coordinate reference systems. Feature-based STAC Items use their geometry; catalogs with no geometry or extent cannot be converted.

### Example: Sentinel-2 item to UTM WKT

Open a Sentinel-2 Item, click **AOI / WKT → From STAC**, set Source EPSG to `4326` and Target EPSG to the appropriate UTM zone (for example `32622` for UTM zone 22N), then click **Reproject WKT**. **Copy result** copies the projected WKT. Choose **To GeoJSON** instead to obtain a WGS84 GeoJSON geometry.

### Run locally

```bash
git switch develop
git pull origin develop
python -m pip install -e '.[raster]'
kitty --hold tui-platform
```

Unit tests for local geometry operations:

```bash
python -m pytest tests/test_geo_operations.py -v
```

### Fast selection and band layers

Automatic list previews now use only declared JPEG/PNG/WebP imagery (thumbnail,
overview, preview or visual assets). A missing thumbnail does not trigger a
remote COG read. To generate COG previews explicitly, choose the desired COG or
Render Extension source in Layers / Preview. Metadata is preloaded independently
of these images; a checkbox changes only the footprint selection. Use **Fit map**
to recenter explicitly.

For georeferenced imagery, open an item's Assets section, expand a COG asset,
choose its **Band** number (one-based), palette and opacity, then choose
**Add band to map**. Repeat for other bands/assets. The preview is a bounded
local overview; the original product is not downloaded. If a band does not
exist or a source lacks valid CRS/transform, no fabricated overlay is added.

Open **Layers / Preview** (also available from the map Tools menu) to manage up
to six band layers, listed from bottom to top. Raise or Lower changes stacking;
Show / Hide, Remove and Apply band opacity do not read the COG again. Select the
OSM basemap position below bands, above bands or hidden, set its opacity, and
choose Apply basemap. When above, the default is 55% so bands remain visible.
Use the same stack in 2D and 3D; the latter still depends on DEM tile availability.

The 2D camera background and local warped band images are cached in memory.
Footprint edits only repaint the vectors and navigation overlay. The headless
3D renderer reuses an in-memory MapLibre session and never persists screenshots
of private imagery. Changing document or asset credentials clears the band
stack; the explicit Open URL action refreshes catalog data.

### Metadata batches and fast local browsing

Open an item or collection listing to load a batch of 1,000 complete metadata
records (or all available records if fewer). The app follows advertised
pagination with a pooled connection before publishing the result; normally
five 200-record responses. A server page crossing the target is retained
whole rather than losing records. The footer distinguishes displayed page
size from the number of cached records.

All nested STAC properties, geometry, assets, bands and links returned in the
listing stay in memory. Selecting an item, expanding its asset tree, navigating
cached pages, going Back, and checking/deselecting footprints require no
additional STAC metadata request. Page changes keep the current footprint
selection and map camera. Item and asset controls are instantiated lazily; the
renderer retains recently inspected trees, so it avoids creating thousands of
invisible widgets.

To fetch more, choose **Load next 1000**. Existing results remain usable during
the next batch and are not cleared on a failed continuation. The native
fallback offers the same action at the last cached page. A linked catalog
without embedded item metadata still requires a request when opening that
link; the app never crawls every collection's child catalog or downloads every
satellite asset.

For maximum responsiveness, list thumbnails are initially off. Choose
**Previews off** to enable visible-row thumbnail fetching; actual COG previews
and band rendering remain explicit actions. The preview cache is in memory.
Use **Fit map** to reposition the camera. The list filter applies to the
current cached page.
