# Lightweight STAC Browser

TUI Platform includes a small **read-only STAC browser** for public static catalogs and basic STAC API endpoints. It is inspired by the discovery experience in [Radiant Earth's STAC Browser](https://github.com/radiantearth/stac-browser), but **does not embed, bundle, or install** that Vue application.

No additional dependencies, Node.js, Chromium, raster libraries, or map renderer are required for browsing metadata.

## Open a catalog

1. Launch `tui-platform` and choose **STAC** in the top toolbar.
2. Enter a public STAC URL, for example the [Element 84 Earth Search](https://earth-search.aws.element84.com/v1/) API endpoint:
   `https://earth-search.aws.element84.com/v1`
3. Select **Open**.
4. Choose a Catalog, Collection, Items endpoint, or Item and press Enter to browse.
5. Select an Asset to see its URL and metadata, then choose **Copy URL**.
6. Use **Back** to return without another HTTP request; **Escape** closes the browser.

The STAC dialog does **not** require a Harbor or AWS login. Opening it does not switch or close the main workspace.

## Scope

- Supports HTTP(S) STAC Catalog / Collection / Item JSON, API landing pages with advertised GET links, collection listings, and GeoJSON FeatureCollections with items.
- Resolves relative child, collection, item, data, and next-page links.
- Displays item metadata and HTTP(S), S3 and GCS asset links for copying, without downloading imagery. Only HTTP(S) links can be followed for STAC JSON.
- Uses an existing core dependency (`httpx`), with HTTP timeouts, a 2 MiB response limit and at most 150 visible rows.
- HTTPS is recommended. URL-embedded credentials and non-HTTP(S) STAC documents are not supported.
- The browser is intentionally simple: **no search filters, POST endpoints, authentication management, previews, or automatic import into GeoKit**.

For richer catalog search, map previews and search filters, use the [full STAC Browser](https://github.com/radiantearth/stac-browser) separately in a web browser. STAC asset URLs can be copied into an appropriate downstream application; they are not opened or fetched automatically.
