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
6. Use **Back** to return without another HTTP request; **Close** returns to S3.

The STAC pane does **not** require a Harbor or AWS login. Switching tabs preserves the catalog and other workspace state. Authentication expands inline.

## Scope

- Supports HTTP(S) STAC Catalog / Collection / Item JSON, API landing pages with advertised GET links, collection listings, and GeoJSON FeatureCollections with items.
- Resolves relative child, collection, item, data, and next-page links.
- Displays item metadata and HTTP(S), S3 and GCS asset links for copying, without downloading imagery. Only HTTP(S) links can be followed for STAC JSON.
- Uses an existing core dependency (`httpx`), with HTTP timeouts, a 2 MiB response limit and at most 150 visible rows.
- HTTPS is recommended. URL-embedded credentials and non-HTTP(S) STAC documents are not supported.
- The browser is intentionally simple: **no POST search or automatic asset import into GeoKit**.

For richer catalog search, map previews and search filters, use the [full STAC Browser](https://github.com/radiantearth/stac-browser) separately in a web browser. STAC asset URLs can be copied into an appropriate downstream application; they are not opened or fetched automatically.

## Authentication profiles

Choose **Auth**, enter a profile name, and fill the fields or choose **Import env** to copy existing environment variables. **Save & use** writes the profile and selects it; **Load** reads a named profile into the form. Select Open to connect. Anonymous clears the active authentication.

Set `STAC_AUTH_PATH=/home/.stac/credentials` if that directory is writable by your account. Otherwise the default is `~/.stac/credentials`. The sibling `config` file holds endpoint settings. Both files use INI sections named after profiles and owner-only mode 0600. Secrets are stored locally in plaintext, not encrypted. Never commit these files.

Config fields: STAC_ENDPOINT_MAIN, STAC_ENDPOINT_RESULTS, IAM_URL, IAM_CLIENT_ID. Credentials fields: IAM_USERNAME, IAM_PASSWORD, IAM_CLIENT_SECRET, STAC_BEARER_TOKEN (optional alternative to IAM). The IAM URL must be the full HTTPS token endpoint. The password grant is supported for existing IAM deployments; prefer a supplied short-lived bearer token where possible. Tokens are cached in memory until near expiry. Authorization is sent only to configured HTTPS origins, including after redirects. Asset URLs remain copy-only; no authenticated asset downloads are implemented.

## Search and map

Expand Search, use the advertised GET search URL (or enter it manually), and enter comma-separated collection IDs, bbox west,south,east,north, datetime or interval, and limit 1–150. Search uses the active authentication profile. Static catalogs without a search endpoint can still be browsed. Select a row to inspect its complete JSON; Document JSON returns to the current document and Copy JSON copies the inspected object.

Select Map to enable the optional GeoKit MapLibre footprint view. Choose 2D or 3D, pan, zoom, rotate or Fit. Kitty or Sixel and the existing optional Chromium runtime are required. The map uses EOX satellite tiles and displays footprints, not asset imagery. Rendering currently starts a separate browser page per update; terrain and direct raster asset previews are not included.
