"""Small, read-only browser for static STAC catalogs and STAC API endpoints.

This intentionally does not embed the Vue STAC Browser. It uses only httpx
(already a core dependency) and Textual widgets. No raster or browser runtime.
"""
from __future__ import annotations
from textual.coordinate import Coordinate

import json
import math
import calendar
from datetime import date
from copy import deepcopy
import asyncio
import sys
from urllib.parse import urlencode, urlunsplit, parse_qsl
from rich.text import Text
import os
from .stac_auth import StacAuth, KEYS, SECRET_KEYS, load_profile, save_profile
from urllib.parse import quote, urljoin, urlsplit

import httpx
from textual.app import ComposeResult
from textual.screen import ModalScreen
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Input, Static, TextArea, Tree, Select
from .stac_graphic import StacGraphicInspector
from .stac_spatial_search import (bbox_feature, bbox_string, date_filter,
                                  geocode_place, grid_bbox, validate_bbox, zoom_for_bbox)
from .chromium_controls import ChromiumControlStrip
from .stac_calendar_graphic import ChromiumCalendarSurface
from .stac_spatial_search import (calendar_date_bounds, parse_calendar_dates,
                                  normalize_search_datetime, search_result_summary)

DEFAULT_CATALOG = "https://earth-search.aws.element84.com/v1"
MAX_BYTES = 32 * 1024 * 1024
MAX_ROWS = 1020
BATCH_SIZE = 1000
PAGE_SIZE = 50
COLUMN_ROWS = PAGE_SIZE // 2
COLLECTION_PAGE_SIZE = 10


def display_page_size(document):
    return COLLECTION_PAGE_SIZE if isinstance(document.get("collections"), list) else PAGE_SIZE


def resolve_href(base: str, href: str) -> str:
    """Resolve relative STAC links and reject unsafe/non-HTTP URL schemes."""
    if not isinstance(href, str) or not href.strip():
        raise ValueError("Missing STAC URL")
    url = urljoin(base, href.strip())
    parsed = urlsplit(url)
    if parsed.scheme not in ("https", "http") or not parsed.hostname:
        raise ValueError("Only HTTP(S) STAC URLs are supported")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Credentials in STAC URLs are not supported")
    return url


async def fetch_stac(url: str, *, max_bytes: int = MAX_BYTES, auth=None, client=None,
                     method="GET", json_body=None) -> dict:
    """Fetch bounded JSON with explicit redirect limits; never fetch assets."""
    current = resolve_href(url, url)
    if client is None:
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=False) as owned:
            return await fetch_stac(url, max_bytes=max_bytes, auth=auth, client=owned,
                                    method=method, json_body=json_body)
    if client is not None:
        for _ in range(4):
            headers = {"Accept": "application/geo+json, application/json"}
            if auth is not None:
                headers.update(await auth.headers(current))
            if method not in ("GET", "POST"):
                raise ValueError("Unsupported STAC request method")
            options = {"headers": headers}
            if method == "POST":
                if not isinstance(json_body, dict):
                    raise ValueError("POST STAC search requires a JSON object")
                options["json"] = json_body
            async with client.stream(method, current, **options) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    if method == "POST":
                        raise ValueError("POST STAC redirects are not followed")
                    location = response.headers.get("location")
                    if not location:
                        raise ValueError("STAC redirect has no destination")
                    current = resolve_href(current, location)
                    continue
                response.raise_for_status()
                raw = bytearray()
                async for chunk in response.aiter_bytes():
                    raw.extend(chunk)
                    if len(raw) > max_bytes:
                        raise ValueError("STAC document exceeds the 32 MiB preview limit")
                try:
                    document = json.loads(raw)
                except (ValueError, UnicodeDecodeError) as exc:
                    raise ValueError("Response is not valid STAC JSON") from exc
                if not isinstance(document, dict):
                    raise ValueError("Expected a JSON object")
                if not any(key in document for key in ("stac_version", "type", "collections", "features", "links")):
                    raise ValueError("Response does not look like a STAC document")
                return document
    raise ValueError("Too many STAC redirects")


async def fetch_batch(url, auth=None, limit=BATCH_SIZE, on_progress=None):
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=False) as client:
        return await _fetch_batch(url, auth, limit, on_progress, client)


async def _fetch_batch(url, auth, limit, on_progress, client):
    """Follow advertised GET pagination, retaining up to one batch."""
    document = await fetch_stac(url, auth=auth, client=client)
    key = next((k for k in ("features", "collections") if isinstance(document.get(k), list)), None)
    if key is None:
        return document
    entries = list(document[key])
    page = document
    current = url
    seen = {url}
    def snapshot():
        result = dict(document)
        result[key] = list(entries)
        result["links"] = [l for l in document.get("links", []) if l.get("rel") != "next"]
        for link in page.get("links", []):
            if link.get("rel") == "next":
                result["links"].append(dict(link, href=resolve_href(current, link["href"])))
        return result
    if on_progress:
        on_progress(snapshot())
    while len(entries) < limit:
        link = next((l for l in page.get("links", []) if l.get("rel") == "next" and l.get("method", "GET").upper() == "GET"), None)
        if not link:
            break
        target = resolve_href(current, link["href"])
        if target in seen:
            break
        seen.add(target)
        try:
            following = await fetch_stac(target, auth=auth, client=client)
        except (ValueError, httpx.HTTPError):
            break
        extra = following.get(key, [])
        if not extra:
            break
        # Do not discard entries from a server page that crosses the batch boundary.
        if len(entries) + len(extra) > limit:
            break
        entries.extend(extra)
        page, current = following, target
        if on_progress:
            on_progress(snapshot())
    result = dict(document)
    result[key] = entries
    result["links"] = [l for l in document.get("links", []) if l.get("rel") != "next"]
    for link in page.get("links", []):
        if link.get("rel") == "next":
            result["links"].append(dict(link, href=resolve_href(current, link["href"])))
    return result


def _self_url(entry: dict, base: str, fallback: str) -> str:
    for link in entry.get("links", []) or []:
        if isinstance(link, dict) and link.get("rel") == "self" and isinstance(link.get("href"), str):
            try:
                return resolve_href(base, link["href"])
            except ValueError:
                continue
    return fallback


def asset_href(base: str, href: str) -> str:
    """Return a display-only asset URI, including s3:// and gs:// links."""
    if not isinstance(href, str) or not href.strip():
        raise ValueError("Missing STAC asset URL")
    url = urljoin(base, href.strip())
    parsed = urlsplit(url)
    if parsed.scheme not in ("https", "http", "s3", "gs") or not parsed.netloc:
        raise ValueError("Unsupported STAC asset URL")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Credentials in asset URL")
    return url


def next_batch_url(document: dict, base: str) -> str | None:
    """Return a server-provided GET pagination URL, if available."""
    for link in document.get("links", []) or []:
        if not isinstance(link, dict) or link.get("rel") != "next":
            continue
        if str(link.get("method", "GET")).upper() != "GET":
            continue
        try:
            return resolve_href(base, link.get("href", ""))
        except ValueError:
            continue
    return None


def catalog_rows(document: dict, url: str) -> list[dict]:
    """Build bounded, navigable rows for common STAC catalogs and API responses."""
    rows: list[dict] = []
    collections = document.get("collections")
    if isinstance(collections, list):
        for collection in collections[:BATCH_SIZE]:
            if not isinstance(collection, dict):
                continue
            name = str(collection.get("id") or collection.get("title") or "Collection")
            fallback = url.rstrip("/") + "/" + quote(name, safe="")
            rows.append({
                "kind": "Collection", "title": str(collection.get("title") or name),
                "href": _self_url(collection, url, fallback),
                "details": collection, "navigate": True,
            })
    features = document.get("features")
    if isinstance(features, list):
        for feature in features[:BATCH_SIZE]:
            if not isinstance(feature, dict):
                continue
            name = str(feature.get("id") or "Item")
            fallback = url.rstrip("/") + "/" + quote(name, safe="")
            rows.append({
                "kind": "Item", "title": name,
                "href": _self_url(feature, url, fallback),
                "details": feature, "navigate": True, "inline": feature,
            })
    # Listings handle their continuation link with the Next button rather
    # than showing a fake extra entry on a 21st results page.
    has_entries = isinstance(collections, list) or isinstance(features, list)
    rels = {"child": "Catalog", "item": "Item", "collection": "Collection",
            "data": "Collections", "items": "Items"}
    if has_entries:
        return rows
    rels["next"] = "Next page"
    used = {(r["href"], r["kind"]) for r in rows}
    for link in document.get("links", []) or []:
        if len(rows) >= MAX_ROWS:
            break
        if not isinstance(link, dict) or link.get("rel") not in rels:
            continue
        if str(link.get("method", "GET")).upper() != "GET":
            continue
        try:
            href = resolve_href(url, link.get("href", ""))
        except ValueError:
            continue
        kind = rels[link["rel"]]
        if (href, kind) in used:
            continue
        used.add((href, kind))
        label = str(link.get("title") or "").strip()
        if not label or label.casefold() in ("child", "collection", "item", "data", "items", "next", "link"):
            label = urlsplit(href).path.rstrip("/").split("/")[-1] or kind
        rows.append({
            "kind": kind, "title": label,
            "href": href, "details": link, "navigate": True,
        })
    # Assets are listed but not downloaded (nor treated as STAC JSON).
    assets = document.get("assets")
    if isinstance(assets, dict):
        for name, asset in assets.items():
            if len(rows) >= MAX_ROWS:
                break
            if not isinstance(asset, dict):
                continue
            try:
                href = asset_href(url, asset.get("href", ""))
            except ValueError:
                continue
            rows.append({
                "kind": "Asset", "title": str(asset.get("title") or name),
                "href": href, "details": asset, "navigate": False,
            })
    return rows


def summary(document: dict) -> str:
    fields = ("type", "id", "title", "description", "stac_version", "datetime", "bbox")
    lines = []
    for field in fields:
        value = document.get(field)
        if value is not None:
            lines.append(field.replace("_", " ").title() + ": " + str(value)[:500])
    props = document.get("properties")
    if isinstance(props, dict):
        for name in ("datetime", "start_datetime", "end_datetime", "eo:cloud_cover"):
            if props.get(name) is not None:
                lines.append(name + ": " + str(props[name])[:120])
    if not lines:
        lines = [json.dumps(document, indent=2, ensure_ascii=False)[:1800]]
    return "\n".join(lines)[:3600]


STAC_TOOLTIPS = {
    "stac-sort-nearby": "Sort loaded items by distance from the current map center.",
    "stac-clear-selection": "Clear selected items and remove their footprints from the map.",
    "stac-zoom-footprint": "Fit the selected item or collection footprint without opening its document. Ctrl+Z restores the previous map.",
    "stac-pan-step": "2D arrow movement in geographic degrees, greater than 0 and at most 5. Left/down subtract; right/up add. Zoom is unchanged.",
    "stac-pan-label": "Geographic distance per arrow press in 2D.",
    "stac-list-back": "Return to the previous catalog, collection or item, restoring its list page.",
    "stac-info-back": "Return from metadata or asset inspection to the current list.",
    "stac-undo": "Undo the last recorded map, AOI, search or inspector change (Ctrl+Z).",
    "stac-cancel": "Cancel drawing, pending navigation or an open panel (Esc).",
    "stac-focus-map": "Toggle map focus: hide the inspector and search panels to maximize the map.",
    "stac-sort": "Sort fields, e.g. -datetime,+eo:cloud_cover.",
    "stac-filter": "Custom CQL2 text filter, e.g. eo:cloud_cover < 10 AND platform = 'sentinel-2a'.",
    "stac-query": "JSON STAC Query object, e.g. {\"sar:instrument_mode\":{\"eq\":\"IW\"}}. Operators include eq, neq, lt, lte, gt, gte, in.",
    "stac-platform": "Exact platform property, e.g. sentinel-2a.",
    "stac-cloud": "Maximum cloud cover percentage (eo:cloud_cover), 0–100.",
    "stac-ids": "Comma-separated exact STAC Item IDs.",
    "stac-advanced-toggle": "Show optional item property filters and custom queries.",
    "stac-title": "STAC (SpatioTemporal Asset Catalog) organizes satellite imagery and other geospatial datasets into catalogs, collections, items and assets.",
    "stac-url": "Enter the HTTP(S) URL of a STAC API, catalog, collection or item JSON. Open loads its metadata.",
    "stac-open-url": "Load the STAC document at the URL using the active authentication profile.",
    "stac-auth": "Show or hide authentication profiles for public or protected STAC services.",
    "stac-search-toggle": "Show or hide filters for searching STAC items by location, time and collection.",
    "stac-geokit": "Open the selected GeoTIFF or COG asset in GeoKit, or close the current raster preview.",
    "stac-map-toggle": "Show or hide the geographic footprint map.",
    "stac-back": "Return to the previous STAC document without fetching it again.",
    "stac-close": "Leave STAC and return to the AWS/S3 workspace.",
    "stac-search-url": "GET search endpoint advertised by the STAC API. Example: https://earth-search.aws.element84.com/v1/search",
    "stac-collections": "Restrict results to collection IDs, separated by commas. Example: sentinel-2-l2a.",
    "stac-bbox": "Geographic search rectangle in WGS84: west,south,east,north. Example: 12,41,13,42. Use AOI / WKT to fill it from a polygon.",
    "stac-datetime": "Filter acquisition time using an ISO date or interval. Example: 2026-01-01/2026-01-31.",
    "stac-limit": "STAC server request size (1–1000), independent of browser display pagination ; additional results are requested only on demand.",
    "stac-search-run": "Send the current filters to the STAC GET search endpoint and display matching items.",
    "stac-current": "The currently opened STAC document and its URL.",
    "stac-map-2d": "Switch to a flat geographic map.",
    "stac-map-3d": "Switch to the interactive globe-style 3D map view.",
    "stac-map-rotate": "Rotate the map bearing by 30 degrees.",
    "stac-map-pitch": "Cycle the viewing tilt for the 3D map.",
    "stac-map-height": "Cycle terrain exaggeration between 1x, 2x and 4x.",
    "stac-map-draw": "Start drawing an area of interest (AOI). Click at least three map vertices, then Finish. Repeat Draw AOI to add another polygon. Use From drawing to export all polygons.",
    "stac-map-undo": "Remove the last draft vertex, or the last completed polygon when not drawing.",
    "stac-map-clear": "Remove all completed polygons and draft vertices. Ctrl+Z restores them.",
    "stac-zoom-label": "Drag upward to zoom in or downward to zoom out (1–100%). Release to apply. Arrow keys adjust by 1%; Ctrl+Z undoes the change.",
    "stac-map-image": "View STAC footprints. Drag to pan, Wheel to zoom in 2D (Ctrl + wheel in 3D), or click vertices while drawing an AOI.",
    "stac-map-up": "Pan the map north.",
    "stac-map-down": "Pan the map south.",
    "stac-map-left": "Pan the map west.",
    "stac-map-right": "Pan the map east.",
    "stac-map-fit": "Fit the map to the current STAC document's extent when available.",
    "stac-map-minus": "Zoom out by 10 percentage points.",
    "stac-map-plus": "Zoom in by 10 percentage points.",
    "stac-list-tab": "Browse collections (datasets), items (individual scenes) and assets (files).",
    "stac-info-tab": "Inspect metadata and JSON for the current selection.",
    "stac-aoi-tab": "Convert, reproject, copy and reuse geographic geometry for map AOIs and STAC searches.",
    "stac-list-title": "Collections group related items; items describe individual observations; assets link to data files.",
    "stac-table": "Single click: item zooms to footprint, collection opens, raster asset opens GeoKit, other assets show metadata. Open selected opens item contents.",
    "stac-table-right": "Single click: item zooms to footprint, collection opens, raster asset opens GeoKit, other assets show metadata. Open selected opens item contents.",
    "stac-page-prev": "Show the previous page of loaded entries.",
    "stac-page-next": "Show the next cached page (10 collections or 50 items), or explicitly fetch the next 1000-record batch when needed.",
    "stac-page-label": "Current page and total pages of loaded entries.",
    "stac-open-selected": "Open the highlighted collection or item, or inspect the selected asset.",
    "stac-copy": "Copy the selected document or asset URL to the clipboard.",
    "stac-copy-json": "Copy the inspected object's complete JSON.",
    "stac-document-json": "Show the full JSON of the currently opened STAC document.",
    "stac-details": "Metadata for the inspected object, including properties, geometry, links and assets when present.",
    "stac-aoi-description": "Geometry tools inspired by GEO-WKT. Conversions run locally without downloading imagery.",
    "stac-aoi-from-stac": "Extract the inspected STAC geometry as WKT in EPSG:4326. If unavailable, try the current document or its spatial extent.",
    "stac-aoi-from-drawing": "Convert the map-drawn AOI to WKT. Draw at least three non-collinear vertices first.",
    "stac-aoi-input": "WKT (Well-Known Text) describes geometry as text. Paste or edit a geometry, e.g. POINT (12.5 41.9), or import a polygon.",
    "stac-aoi-source-epsg": "Coordinate reference system of the input WKT. 4326 means WGS84 longitude/latitude in degrees.",
    "stac-aoi-target-epsg": "Desired output coordinate reference system for Reproject WKT. Example: 3857 (Web Mercator) or 32633 (UTM zone 33N).",
    "stac-aoi-reproject": "Transform input WKT coordinates from Source EPSG to Target EPSG. The original input stays unchanged.",
    "stac-aoi-to-geojson": "Convert input WKT into GeoJSON with WGS84 longitude/latitude coordinates (EPSG:4326).",
    "stac-aoi-on-map": "Transform input WKT to WGS84 and display it as the AOI. Supports polygons and multipolygons without holes; does not reload the basemap.",
    "stac-aoi-search-bbox": "Calculate the input geometry's WGS84 bounding rectangle and fill the search filter. Click Search separately to query; this is not exact polygon intersection.",
    "stac-aoi-copy-result": "Copy the conversion result, or the input WKT if no result exists.",
    "stac-aoi-result": "Output of the last WKT reprojection or GeoJSON conversion. Reprojected WKT uses Target EPSG; GeoJSON uses EPSG:4326.",
    "stac-aoi-message": "Feedback from the latest geometry operation, including validation errors.",
    "stac-status": "Status of catalog loading, search, map rendering and other STAC actions.",
    "stac-profile-name": "Name of the local authentication profile to load or save.",
    "stac-profile-load": "Read the named saved profile into the authentication fields.",
    "stac-profile-env": "Populate fields from matching environment variables.",
    "stac-profile-save": "Save the profile locally and select it for subsequent STAC requests. Credentials are stored in owner-only plaintext files.",
    "stac-profile-anonymous": "Clear active authentication and browse public catalogs without credentials.",
    "stac-profile-cancel": "Close authentication settings without saving changes.",
    "stac-profile-status": "Authentication profile loading or saving feedback.",
    "field-stac-endpoint-main": "Primary STAC API or catalog URL for this profile.",
    "field-stac-endpoint-results": "Alternative STAC results endpoint for this profile.",
    "field-iam-url": "Full HTTPS token endpoint of the identity provider.",
    "field-iam-client-id": "OAuth client identifier registered with the identity provider.",
    "field-iam-client-secret": "OAuth client secret, if required. Keep this value private.",
    "field-iam-username": "Account username for IAM password-grant authentication.",
    "field-iam-password": "Account password for IAM authentication. Keep this value private.",
    "field-stac-bearer-token": "Existing bearer access token, if available, instead of requesting an IAM token. Keep it private.",
}

STAC_PREREQUISITES = {
    "stac-zoom-footprint": "Select an item or collection with loaded geometry or bounds.",
    "stac-pan-step": "Select 2D and open a map.",
    "stac-pan-label": "Select 2D.",
    "stac-list-back": "Open a child document or search results first.",
    "stac-info-back": "Open Information or inspect an asset first.",
    "stac-undo": "Make a reversible workspace change first.",
    "stac-cancel": "Start an operation or open a panel first.",
    "stac-focus-map": "Open a STAC document and show the map first.",
    "stac-sort": "Optional; requires STAC Sort extension.",
    "stac-filter": "Optional; requires server support for Filter extension and CQL2 text GET.",
    "stac-query": "Optional; requires STAC Query extension.",
    "stac-platform": "Optional; requires STAC Query extension.",
    "stac-cloud": "Optional; requires server support for STAC Query extension.",
    "stac-ids": "Optional; open Advanced search.",
    "stac-advanced-toggle": "Open Search first.",
    "stac-title": "None.",
    "stac-url": "None.",
    "stac-open-url": "Enter a STAC URL; configure Auth first only for protected services.",
    "stac-auth": "None.",
    "stac-search-toggle": "None.",
    "stac-geokit": "Open a STAC Item, then select a compatible raster asset. No selection needed to close an open preview.",
    "stac-map-toggle": "Open a STAC document first.",
    "stac-back": "Navigate to another document first.",
    "stac-close": "None.",
    "stac-search-url": "Open Search. Filters are optional except a usable search endpoint.",
    "stac-collections": "Open Search. Filters are optional except a usable search endpoint.",
    "stac-bbox": "Open Search. Filters are optional except a usable search endpoint.",
    "stac-datetime": "Open Search. Filters are optional except a usable search endpoint.",
    "stac-limit": "Open Search. Filters are optional except a usable search endpoint.",
    "stac-search-run": "Open a searchable STAC API or enter its GET search endpoint; fill any desired filters.",
    "stac-current": "Open a STAC document first.",
    "stac-map-2d": "Open a STAC document and show the map.",
    "stac-map-3d": "Open a STAC document and show the map.",
    "stac-map-rotate": "Open the map and select 3D for the intended globe/terrain effect.",
    "stac-map-pitch": "Open the map and select 3D for the intended globe/terrain effect.",
    "stac-map-height": "Open the map and select 3D for the intended globe/terrain effect.",
    "stac-map-draw": "Open a STAC document, show the 2D map and wait for its coordinate grid. Click vertices, then Finish.",
    "stac-map-undo": "Draw at least one AOI vertex first.",
    "stac-map-clear": "Draw at least one AOI vertex first.",
    "stac-zoom-label": "Open a STAC document and show the map.",
    "stac-map-image": "Open a STAC document and show the map.",
    "stac-map-up": "Open a STAC document and show the map.",
    "stac-map-down": "Open a STAC document and show the map.",
    "stac-map-left": "Open a STAC document and show the map.",
    "stac-map-right": "Open a STAC document and show the map.",
    "stac-map-fit": "Open a STAC document and show the map.",
    "stac-map-minus": "Open a STAC document and show the map.",
    "stac-map-plus": "Open a STAC document and show the map.",
    "stac-list-tab": "Open a STAC document first.",
    "stac-info-tab": "Open a STAC document or select an entry to inspect.",
    "stac-aoi-tab": "None.",
    "stac-list-title": "Open a STAC document first.",
    "stac-table": "Open a STAC document first.",
    "stac-table-right": "Open a STAC document first.",
    "stac-page-prev": "Navigate beyond page 1 first.",
    "stac-page-next": "Load enough entries for another page.",
    "stac-page-label": "Open a STAC document first.",
    "stac-open-selected": "Select a collection, item or asset first.",
    "stac-copy": "Select a collection, item or asset first.",
    "stac-copy-json": "Open a STAC document or select an entry to inspect.",
    "stac-document-json": "Open a STAC document first.",
    "stac-details": "Open a STAC document or select an entry to inspect.",
    "stac-aoi-description": "None.",
    "stac-aoi-from-stac": "Open a STAC Item or Collection with geometry or spatial extent, then open AOI / WKT.",
    "stac-aoi-from-drawing": "Show 2D map > Draw AOI > click at least three valid vertices > Finish.",
    "stac-aoi-input": "None; paste WKT directly or use From STAC / From drawing.",
    "stac-aoi-source-epsg": "Know the CRS of your input WKT; imported STAC and drawn AOI use 4326.",
    "stac-aoi-target-epsg": "Choose the desired output CRS before Reproject WKT.",
    "stac-aoi-reproject": "Import or paste valid WKT > set Source EPSG > set Target EPSG.",
    "stac-aoi-to-geojson": "Import or paste valid WKT and set Source EPSG. Reproject WKT is not required.",
    "stac-aoi-on-map": "Load a 2D map; import or paste a valid polygon or multipolygon without holes and set Source EPSG.",
    "stac-aoi-search-bbox": "Import or paste valid WKT and set Source EPSG. Reproject WKT is not required.",
    "stac-aoi-copy-result": "Import/paste WKT or generate a conversion result first.",
    "stac-aoi-result": "Run Reproject WKT or To GeoJSON to populate this field.",
    "stac-aoi-message": "None.",
    "stac-status": "None.",
    "stac-profile-name": "Open Auth. Use values supplied by your STAC service; not all fields are required.",
    "stac-profile-load": "Open Auth and enter an existing profile name.",
    "stac-profile-env": "Open Auth; set the relevant environment variables before launching the app.",
    "stac-profile-save": "Open Auth > enter profile name > fill required service credentials and endpoints.",
    "stac-profile-anonymous": "Open Auth.",
    "stac-profile-cancel": "Open Auth.",
    "stac-profile-status": "None.",
    "field-stac-endpoint-main": "Open Auth. Use values supplied by your STAC service; not all fields are required.",
    "field-stac-endpoint-results": "Open Auth. Use values supplied by your STAC service; not all fields are required.",
    "field-iam-url": "Open Auth. Use values supplied by your STAC service; not all fields are required.",
    "field-iam-client-id": "Open Auth. Use values supplied by your STAC service; not all fields are required.",
    "field-iam-client-secret": "Open Auth. Use values supplied by your STAC service; not all fields are required.",
    "field-iam-username": "Open Auth. Use values supplied by your STAC service; not all fields are required.",
    "field-iam-password": "Open Auth. Use values supplied by your STAC service; not all fields are required.",
    "field-stac-bearer-token": "Open Auth. Use values supplied by your STAC service; not all fields are required.",
    "stac-sort-nearby": "Open a collection or search results containing items with geographic footprints.",
    "stac-clear-selection": "Select one or more STAC items first.",
}

STAC_NEXT_STEPS = {
    "stac-aoi-from-stac": "Set target EPSG and reproject, or convert to GeoJSON, show on map or populate search bbox.",
    "stac-aoi-from-drawing": "Choose Reproject WKT, To GeoJSON or Search bbox.",
    "stac-aoi-reproject": "Copy result. To reuse projected WKT as input, paste it into the input and update Source EPSG.",
    "stac-aoi-search-bbox": "Review the bbox and click Search.",
    "stac-map-draw": "Finish, then AOI / WKT > From drawing.",
    "stac-aoi-to-geojson": "Copy result.",
    "stac-profile-save": "Open the protected STAC URL.",
    "stac-open-url": "Select a collection or item, then Open selected.",
}


def stac_tooltip(widget_id: str) -> Text:
    tip = Text(STAC_TOOLTIPS[widget_id])
    tip.append("\nBefore: ", style="bold")
    tip.append(STAC_PREREQUISITES.get(widget_id, "No additional prerequisites documented."))
    if widget_id in STAC_NEXT_STEPS:
        tip.append("\nNext: ", style="bold")
        tip.append(STAC_NEXT_STEPS[widget_id])
    return tip


class StacProfiles(Vertical):
    DEFAULT_CSS = """
    StacProfiles { display: none; position: absolute; overlay: screen; layer: popovers;
                   width: 58; max-width: 90%;
                   height: auto; max-height: 72%; margin: 0;
                   background: #192630; border: round #405360; }
    #stac-profile-panel { width: 100%; height: auto; max-height: 100%; background: $surface; padding: 1 2; }
    #stac-profile-actions { height: 3; }
    """
    def compose(self):
        with VerticalScroll(id="stac-profile-panel"):
            yield ChromiumControlStrip(self, group="stac_profiles", id="chromium-stac-profile-actions")
            yield Static("STAC authentication — named profiles")
            yield Input(value="default", id="stac-profile-name")
            with Horizontal(id="stac-profile-actions"):
                yield Button("Load", id="stac-profile-load")
                yield Button("Import env", id="stac-profile-env")
                yield Button("Save & use", id="stac-profile-save")
            for key in KEYS:
                yield Static(key)
                yield Input(id="field-" + key.lower().replace("_", "-"), password=key in SECRET_KEYS)
            yield Button("Anonymous", id="stac-profile-anonymous")
            yield Button("Cancel", id="stac-profile-cancel")
            yield Static("", id="stac-profile-status", markup=False)

    def on_button_pressed(self, event):
        event.stop()
        action = event.button.id
        name = self.query_one("#stac-profile-name", Input).value.strip()
        def field(key):
            return self.query_one("#field-" + key.lower().replace("_", "-"), Input)
        try:
            if action in ("stac-profile-load", "stac-profile-env"):
                values = load_profile(name) if action.endswith("load") else {k: os.environ.get(k, "") for k in KEYS}
                for key in KEYS:
                    field(key).value = values.get(key, "")
            elif action == "stac-profile-save":
                values = {k: field(k).value for k in KEYS}
                auth = StacAuth(values)
                save_profile(name, values)
                self.app.query_one(StacBrowser)._profile_selected((auth, values.get("STAC_ENDPOINT_MAIN") or values.get("STAC_ENDPOINT_RESULTS")))
                self.display = False
            elif action == "stac-profile-anonymous":
                self.app.query_one(StacBrowser)._profile_selected((None, ""))
                self.display = False
            elif action == "stac-profile-cancel":
                self.display = False
        except Exception:
            self.query_one("#stac-profile-status", Static).update("Cannot load/save profile. Check fields, HTTPS endpoints and file permissions.")


class StacDateCalendar(Vertical):
    """Fixed-size, non-modal acquisition calendar anchored over the STAC pane.

    The browser screenshot occupies the same overlay rectangle as the classic
    fallback; neither child changes the map or search-panel geometry.
    """

    DEFAULT_CSS = """
    StacDateCalendar {
        display: none; position: absolute; layer: popovers; overlay: screen;
        width: 58; max-width: 92%; height: 34; max-height: 90%;
        offset: 0 0; margin: 0; padding: 0;
        overflow: hidden; background: #19242e;
        border: round #405360;
    }
    #date-dialog {
        height: 100%; width: 100%; padding: 1;
        overflow-y: auto; background: #19242e;
    }
    #date-dialog #date-apply, #date-dialog #date-cancel { min-width: 10; }
    #date-dialog Horizontal { height: 3; min-height: 3; width: 100%; }
    #date-dialog Button { width: 1fr; min-width: 4; margin: 0; padding: 0; }
    #date-dialog #date-prev, #date-dialog #date-next { width: 6; min-width: 6; }
    #date-month-select { width: 1fr; }
    #date-year-select { width: 14; min-width: 10; }
    #date-mode-label { height: 1; color: #66d9c8; text-style: bold; }
    #date-coverage { height: 1; color: #9eb0bd; }
    #date-count { height: 1; color: #66d9c8; }
    #date-weekdays { height: 1; color: #9eb0bd; }
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.selected = set()
        self.mode = "range"
        self.bounds = calendar_date_bounds([])
        self.label = "Select a STAC collection"
        today = date.today()
        self.year, self.month = today.year, today.month
        self.days = [0] * 42

    def compose(self):
        yield ChromiumCalendarSurface(self, id="chromium-calendar")
        with Vertical(id="date-dialog"):
            yield Static("Acquisition dates", id="date-mode-label")
            yield Static("Collection temporal coverage", id="date-coverage")
            with Horizontal():
                yield Button("‹", id="date-prev")
                yield Select(
                    [(calendar.month_name[i], str(i)) for i in range(1,13)],
                    value=str(self.month), allow_blank=False, id="date-month-select")
                yield Select(
                    [(str(y), str(y)) for y in range(date.today().year, 1971, -1)],
                    value=str(self.year), allow_blank=False, id="date-year-select")
                yield Button("›", id="date-next")
            yield Static(" Mo   Tu   We   Th   Fr   Sa   Su", id="date-weekdays")
            for week in range(6):
                with Horizontal():
                    for day in range(7):
                        yield Button(" ", id=f"date-cell-{week*7+day}")
            yield Static("", id="date-count")
            with Horizontal():
                yield Button("7 days", id="date-quick-7")
                yield Button("30 days", id="date-quick-30")
                yield Button("Entire extent", id="date-quick-all")
            with Horizontal():
                yield Button("Clear", id="date-clear")
                yield Button("Cancel", id="date-cancel")
                yield Button("Apply", id="date-apply", variant="primary")

    def on_mount(self):
        self.refresh_days()

    def open(self, mode, current=""):
        self.mode = mode if mode in ("single", "range", "multiple") else "range"
        self.selected = set(parse_calendar_dates(self.mode, current))
        focus = date.fromisoformat(sorted(self.selected)[0]) if self.selected else date.today()
        focus = max(date.fromisoformat(self.bounds["min"]),
                    min(date.fromisoformat(self.bounds["max"]), focus))
        self.year, self.month = focus.year, focus.month
        self.display = True
        self.refresh_days()
        self._sync_graphic(view_date=focus.isoformat())
        self.query_one(ChromiumCalendarSurface).ensure_started()

    def set_bounds(self, start, end, label, source):
        low, high = date.fromisoformat(start), date.fromisoformat(end)
        if low > high:
            raise ValueError("Collection temporal start exceeds end")
        self.bounds = {"min": low.isoformat(), "max": high.isoformat(), "source": source}
        self.label = str(label)[:100]
        self.selected = {day for day in self.selected if start <= day <= end}
        month_index = self.year*12+self.month-1
        lo, hi = low.year*12+low.month-1, high.year*12+high.month-1
        month_index = max(lo, min(hi, month_index))
        self.year, zero_month = divmod(month_index, 12)
        self.month = zero_month+1
        if self.is_mounted:
            self.refresh_days()
            surface = self.query_one(ChromiumCalendarSurface)
            if self.display and surface.display:
                # Preserve unsaved Chromium selection while late metadata arrives.
                surface.set_state(min=self.bounds["min"], max=self.bounds["max"],
                                  label=self.label, source=self.bounds["source"])
            else:
                self._sync_graphic(view_date=date(self.year,self.month,1).isoformat())

    def _sync_graphic(self, *, view_date=None):
        state = {"mode": self.mode, "selected": sorted(self.selected),
                 "min": self.bounds["min"], "max": self.bounds["max"],
                 "label": self.label, "source": self.bounds["source"]}
        if view_date:
            state["viewDate"] = view_date
        self.query_one(ChromiumCalendarSurface).set_state(**state)

    def refresh_days(self):
        if not self.is_mounted:
            return
        self.query_one("#date-mode-label", Static).update(
            {"single":"Single date", "range":"Start and end dates",
             "multiple":"Multiple acquisition dates"}[self.mode])
        self.query_one("#date-coverage", Static).update(
            self.bounds["min"]+" — "+self.bounds["max"])
        with self.prevent(Select.Changed):
            self.query_one("#date-month-select", Select).value = str(self.month)
            self.query_one("#date-year-select", Select).value = str(self.year)
        days = [d for week in calendar.Calendar().monthdayscalendar(
            self.year, self.month) for d in week]
        self.days = days + [0]*(42-len(days))
        for index, day in enumerate(self.days):
            button = self.query_one(f"#date-cell-{index}", Button)
            value = date(self.year,self.month,day).isoformat() if day else ""
            button.label = str(day) if day else " "
            button.disabled = not day or not (
                self.bounds["min"] <= value <= self.bounds["max"])
            button.variant = "primary" if value in self.selected else "default"
        self.query_one("#date-count", Static).update(
            f"{len(self.selected)} dates · {self.bounds['source']}")

    def on_select_changed(self, event):
        if event.select.id not in ("date-month-select", "date-year-select"):
            return
        event.stop()
        try:
            if event.select.id == "date-month-select":
                self.month = int(event.value)
            else:
                self.year = int(event.value)
            low = date.fromisoformat(self.bounds["min"])
            high = date.fromisoformat(self.bounds["max"])
            index = max(low.year*12+low.month-1,
                        min(high.year*12+high.month-1,
                            self.year*12+self.month-1))
            self.year, m = divmod(index,12)
            self.month = m+1
        except (ValueError,TypeError):
            return
        self.refresh_days()

    def _apply(self):
        owner = self.parent
        while owner is not None and not isinstance(owner, StacBrowser):
            owner = owner.parent
        if owner is None:
            return
        try:
            days = sorted(self.selected)
            if not days or self.mode == "range" and len(days) != 2:
                raise ValueError("Choose "+("start and end dates" if self.mode == "range" else "at least one date"))
            if any(not self.bounds["min"] <= day <= self.bounds["max"] for day in days):
                raise ValueError("Dates must be within the collection temporal extent")
            owner._apply_calendar_dates(self.mode, days)
        except ValueError as exc:
            self.query_one("#date-count", Static).update(str(exc)[:65])
            return
        self.display = False

    def chromium_event(self, message):
        if message.get("type") == "close":
            self.display = False
        elif message.get("type") == "apply":
            mode = message.get("mode")
            self.mode = mode if mode in ("single","range","multiple") else self.mode
            self.selected = set(message.get("days") or [])
            self._apply()

    def on_button_pressed(self, event):
        event.stop()
        key = event.button.id
        if key == "date-cancel":
            self.display = False
            return
        if key == "date-apply":
            self._apply()
            return
        if key == "date-clear":
            self.selected.clear()
        elif key in ("date-prev","date-next"):
            n = self.year*12+self.month-1+(-1 if key=="date-prev" else 1)
            lo = date.fromisoformat(self.bounds["min"])
            hi = date.fromisoformat(self.bounds["max"])
            n = max(lo.year*12+lo.month-1, min(hi.year*12+hi.month-1, n))
            self.year, m = divmod(n,12)
            self.month = m+1
        elif key.startswith("date-quick-"):
            from datetime import timedelta
            upper = date.fromisoformat(self.bounds["max"])
            lower = date.fromisoformat(self.bounds["min"])
            value = key.rsplit("-",1)[1]
            first = lower if value == "all" else max(lower, upper-timedelta(days=int(value)-1))
            self.mode = "range"
            self.selected = {first.isoformat(), upper.isoformat()}
        elif key.startswith("date-cell-"):
            d = self.days[int(key.rsplit("-",1)[1])]
            if d:
                selected = date(self.year,self.month,d).isoformat()
                if not self.bounds["min"] <= selected <= self.bounds["max"]:
                    return
                if self.mode == "single":
                    self.selected = {selected}
                elif self.mode == "range":
                    self.selected = ({selected} if len(self.selected) != 1
                                     else {selected, *self.selected})
                elif selected in self.selected:
                    self.selected.remove(selected)
                elif len(self.selected) < 31:
                    self.selected.add(selected)
        self.refresh_days()
        self._sync_graphic(view_date=date(self.year,self.month,1).isoformat())

    def on_key(self, event):
        if event.key == "escape":
            event.stop()
            self.display = False


class StacHoverMenu(Vertical):
    """Click-open category; close after two seconds outside the entire menu."""
    def __init__(self, label, **kwargs):
        super().__init__(**kwargs)
        self.menu_label = label
        self._close_timer = None

    def compose(self):
        from .aws.app import TGPImage, SixelImage, native_backend
        from .toolbar_icons import toolbar_icon
        backend = native_backend()
        image_type = TGPImage if backend == "kitty" else SixelImage if backend == "sixel" else None
        name = {"◈": "view", "⬠": "aoi", "▤": "items", "⚒": "tools"}.get(self.menu_label)
        if image_type is not None and name:
            yield image_type(toolbar_icon(name), classes="stac-menu-art")
        trigger = Button(self.menu_label + " ▾", classes="stac-menu-trigger")
        if image_type is not None and name:
            trigger.display = False
        yield trigger

    def on_mount(self):
        trigger = self.query_one(".stac-menu-trigger")
        self.move_child(trigger, before=0)
        trigger.tooltip = {"◈": "Map view", "⬠": "AOI drawing", "▤": "STAC items", "⚒": "Tools"}.get(self.menu_label, self.menu_label)
        self._set_open(False)

    def _cancel_close(self):
        if self._close_timer is not None:
            self._close_timer.stop()
            self._close_timer = None

    def _set_open(self, opened):
        self._cancel_close()
        if opened and self.parent is not None:
            for sibling in self.parent.children:
                if isinstance(sibling, StacHoverMenu) and sibling is not self:
                    sibling._set_open(False)
        self.set_class(opened, "menu-open")
        if self.parent is not None:
            self.parent.styles.width = 16 if any(isinstance(child, StacHoverMenu) and child.has_class("menu-open") for child in self.parent.children) else 6
        graphic = next((child for child in self.children
                        if isinstance(child, ChromiumControlStrip)
                        and child.has_class("chromium-auto-menu")), None)
        graphical = bool(graphic and graphic.page)
        for child in self.children:
            if not child.has_class("stac-menu-trigger") and not child.has_class("stac-menu-art"):
                child.display = opened and not (
                    graphical and isinstance(child, Button))
        self.query_one(".stac-menu-trigger", Button).label = self.menu_label + (" ▴" if opened else " ▾")

    def on_enter(self, event):
        self._cancel_close()

    def on_leave(self, event):
        if self.has_class("menu-open"):
            self._cancel_close()
            self._close_timer = self.set_timer(2.0, self._close_if_outside)

    def _close_if_outside(self):
        self._close_timer = None
        mouse = self.app.mouse_position
        if not self.region.contains(mouse.x, mouse.y):
            self._set_open(False)

    def on_key(self, event):
        if event.key == "escape" and self.has_class("menu-open"):
            event.stop()
            self._set_open(False)
            self.query_one(".stac-menu-trigger").focus()

    def on_click(self, event):
        if event.widget is not None and event.widget.has_class("stac-menu-art"):
            event.stop()
            self._set_open(not self.has_class("menu-open"))

    def on_button_pressed(self, event):
        if event.button.has_class("stac-menu-trigger"):
            event.stop()
            self._set_open(not self.has_class("menu-open"))
        else:
            self._set_open(False)


class StacEntryTable(DataTable):
    """Use Textual's native row selection dispatch for mouse and keyboard."""
    pass


class StacZoomSlider(Static):
    """Volume-style zoom control; render the map only on release."""
    can_focus = True

    def sync(self, value):
        self.value = value
        self.refresh()

    def render(self):
        value = getattr(self, "value", 50)
        height = max(1, self.content_size.height - 2)
        thumb = round((100-value) * (height-1) / 99)
        result = Text("Zoom\n", style="dim")
        for row in range(height):
            result.append("●" if row == thumb else "┃" if row > thumb else "│",
                          style="bold cyan" if row >= thumb else "dim")
            result.append("\n")
        result.append(f"{value}%")
        return result

    def _select(self, event):
        height = max(1, self.content_size.height - 2)
        row = event.screen_y - self.content_region.y - 1
        self.sync(max(1, min(100, 100 - round(99 * row / max(1,height-1)))))

    def on_mouse_down(self, event):
        if event.button != 1:
            return
        event.stop()
        self.focus()
        self._dragging = True
        self.capture_mouse()
        self._select(event)

    def on_mouse_move(self, event):
        if getattr(self, "_dragging", False):
            event.stop()
            self._select(event)

    def on_mouse_up(self, event):
        if getattr(self, "_dragging", False):
            event.stop()
            self._dragging = False
            self.release_mouse()
            self._select(event)
            self._commit()

    def _commit(self):
        browser = self.parent
        while browser is not None and not isinstance(browser, StacBrowser):
            browser = browser.parent
        if browser is not None and browser.map_percent != self.value:
            browser._remember()
            browser.map_percent = self.value
            browser._refresh_map_view()

    def on_key(self, event):
        if event.key in ("left", "right", "up", "down", "home", "end"):
            event.stop()
            event.prevent_default()
            value = getattr(self, "value", 50)
            self.sync({"left":max(1,value-1),"right":min(100,value+1),"up":min(100,value+1),"down":max(1,value-1),"home":1,"end":100}[event.key])
            self._commit()
        elif event.key == "escape" and getattr(self, "_dragging", False):
            event.stop()
            self._dragging = False
            self.release_mouse()
            browser = self.parent
            while browser is not None and not isinstance(browser, StacBrowser):
                browser = browser.parent
            if browser is not None:
                self.sync(browser.map_percent)


class StacBrowser(Vertical):
    """Minimal STAC explorer with explicit HTTP loading and no extra dependencies."""

    BINDINGS = [
        
        Binding("alt+left", "back", "Back", show=True),
    ]
    DEFAULT_CSS = """
    StacBrowser { height: 1fr; display: none; }
    #stac-dialog { width: 100%; height: 1fr;
                   background: #17212b; border: round #5eead4; padding: 0 1; }
    #stac-title { display: none; height: 1; text-style: bold; color: #5eead4; }
    #stac-toolbar { height: 3; margin-top: 0; }
    #stac-toolbar Input { width: 1fr; }
    #stac-toolbar Button { width: auto; min-width: 8; margin-left: 1; }
    #stac-current { height: 1; color: #94a3b8; }
    #stac-body { height: 1fr; min-height: 5; layers: base foreground2; }
    #stac-search { height: auto; display: none; }
    #stac-search Horizontal, #stac-map-controls { height: 3; }
    #stac-search Input { width: 1fr; min-width: 0; }
    #stac-search Button { width: auto; min-width: 8; padding: 0 1; }
    #stac-limit { width: 7; }
    #stac-search-progress { height: 1; color: #5eead4; }
    #stac-search-cancel { width: 18; height: 3; }
    #stac-search-url { width: 2fr; }
    #stac-advanced { height: auto; display: none; }
    #stac-map { display: none; }
    
    #stac-map-controls Button { min-width: 4; width: 1fr; }
    #stac-left { layer: base; width: 100%; height: 1fr; }
    #stac-tables { height: 1fr; min-height: 4; }
    #stac-table, #stac-item-tree { width: 1fr; height: 100%; }
    #stac-list-navigation { height: 3; }
    #stac-list-navigation Button { width: 1fr; min-width: 0; }
    #stac-pages { height: 3; }
    #stac-pages Button { width: 1fr; min-width: 0; }
    #stac-selection-actions { height: 3; }
    #stac-selection-actions Button { width: 1fr; min-width: 0; padding: 0; }
    #stac-list-navigation Button { padding: 0; }
    #stac-page-label { width: 1fr; content-align: center middle; }
    #stac-map { width: 100%; height: 1fr; border: round #526777; overflow: hidden hidden; }
    #stac-navigation-legacy { display: none; }
    #stac-pan-label { height: 1; width: 6; text-align: center; background: transparent; }
    #stac-pan-step { height: 3; width: 5; padding: 0; }
    #stac-navigation Horizontal { height: 3; background: transparent; }
    #stac-navigation .nav-spacer { width: 1fr; background: transparent; }
    #stac-navigation .compass-north { height: 1; content-align: center middle; color: #5eead4; }
    #stac-navigation Input { height: 3; min-height: 3; border: round #526575; background: #263238; padding: 0; }
    #stac-navigation Button { height: 3; min-height: 3; min-width: 0; width: 1fr; padding: 0; border: round #526575; background: #263238; color: #e2e8f0; }
    #stac-navigation Button:hover { background: #40515a; color: #5eead4; }
    #stac-map-frame { layers: base navigation menus; height: 1fr; width: 100%; align: center middle; overflow: hidden hidden; }
    #stac-list-title { height: 1; color: #5eead4; }
    #stac-map-image { width: auto; height: auto; max-width: 100%; max-height: 100%; }
    #stac-inspector { width: 48%; }
    #stac-actions { height: 3; }
    #stac-actions Button { width: 1fr; min-width: 8; }
    #stac-toolbar Input { min-width: 12; }
    #stac-toolbar Button { min-width: 6; margin-left: 0; }
    #stac-map-controls { layer: menus; dock: right; width: 6; height: auto; background: transparent; padding: 0; overflow: hidden hidden; }
    StacHoverMenu { width: 6; height: auto; align: center top; background: #263238; border: round #46565e; }
    StacHoverMenu .stac-menu-art { width: 4; height: 2; }
    StacHoverMenu Button { width: 100%; height: 3; border: none; background: #263238; }
    StacHoverMenu Button:hover { background: #40515a; }
    StacHoverMenu.menu-open { width: 16; background: #263238; }
    #stac-map-controls Button { min-width: 5; width: 1fr; height: 3; margin: 0; padding: 0; }
    #stac-zoom-label { background: transparent; width: 100%; height: 5; content-align: center middle; text-align: center; }
    #stac-profile-panel { height: 1fr; }
    StacProfiles { height: auto; max-height: 72%; }
    #stac-inspector { layer: foreground2; dock: right; width: 48%; min-width: 32; height: 100%; margin: 0 1 0 0; border: round #526575; background: #202a34; padding: 0 1; }
    #stac-inspector-tabs { height: 3; }
    #stac-inspector-tabs Button { width: 1fr; min-width: 0; padding: 0; }
    #stac-inspector-tabs #stac-inspector-close { width: 5; min-width: 3; }
    #stac-foreground-title { height: 1; color: #94a3b8; text-style: bold; }
    #stac-inspector-close { width: 5; min-width: 3; }
    #stac-list-panel, #stac-info-panel, #stac-info-scroll { height: 1fr; }
    #stac-list-panel.stac-graphic-active #stac-list-title,
    #stac-list-panel.stac-graphic-active #stac-tables,
    #stac-list-panel.stac-graphic-active #stac-pages,
    #stac-list-panel.stac-graphic-active #stac-list-navigation,
    #stac-list-panel.stac-graphic-active #stac-selection-actions { display: none; }
    #stac-graphic { height: 1fr; width: 100%; }
    #stac-info-panel { display: none; }
    #stac-aoi-panel { display: none; height: 1fr; }
    #stac-preview-panel { display: none; height: 1fr; }
    #stac-preview-panel Select, #stac-preview-panel Input { width: 100%; }
    #stac-preview-panel Button { min-width: 9; width: 1fr; }
    #stac-preview-panel .preview-label { color: #5eead4; height: 1; }
    #stac-preview-result { height: auto; color: #fbbf24; }
    #stac-preview-panel .preview-secret { height: 3; }
    #stac-aoi-scroll { height: 1fr; }
    #stac-aoi-input, #stac-aoi-result { height: 7; min-height: 5; }
    #stac-aoi-import, #stac-aoi-transform, #stac-aoi-export, #stac-aoi-crs { height: 3; }
    #stac-aoi-import Button, #stac-aoi-transform Button, #stac-aoi-export Button { width: 1fr; min-width: 0; }
    #stac-aoi-crs Input { width: 1fr; }
    #stac-aoi-description { height: auto; color: #94a3b8; }
    #stac-aoi-message { height: auto; color: #5eead4; }
    #stac-open-selected { width: 1fr; }
    #stac-details { height: auto; }
    #stac-copy { width: 100%; }
    #stac-status { height: 1; color: #fbbf24; }
    /* Full-width address row and separate graphical action toolbar. */
    #stac-dialog { layers: base calendars popovers; }
    #stac-address { height: 3; min-height: 3; width: 100%; }
    #stac-address Input { width: 1fr; min-width: 10; }
    #stac-toolbar { height: 3; min-height: 3; width: 100%; min-width: 0; }
    #stac-toolbar ChromiumControlStrip { width: 100%; min-width: 0; }
    /* The search panel is collapsible and scrolls independently of the map. */
    /* Search criteria floats over the canvas: it never takes layout height. */
    #stac-search { display: none; overlay: screen; layer: calendars;
                   dock: top; width: 100%; height: auto; max-height: 58%;
                   margin: 0; offset: 0 0; overflow-y: auto;
                   background: #192630; border: round #405360;
                   padding: 0 1; }
    #stac-search Horizontal { height: 3; min-height: 3; width: 100%; }
    #stac-search Input { min-width: 0; width: 1fr; }
    #stac-search Button { width: auto; min-width: 8; padding: 0 1; }
    #stac-search-header { align: left middle; }
    #stac-search-caption { width: 1fr; content-align: left middle;
                           color: #66d9c8; text-style: bold; }
    #stac-search-close { width: 6; min-width: 6; }
    #stac-search-url { width: 2fr; }
    #stac-collections { width: 1fr; }
    #stac-location { width: 2fr; }
    #stac-bbox { width: 2fr; }
    #stac-datetime { width: 2fr; }
    #stac-date-mode { width: 18; min-width: 14; }
    #stac-limit { width: 8; min-width: 7; }
    #stac-area-status { height: auto; min-height: 1; max-height: 2;
                        color: #9eb0bd; }
    #stac-advanced { height: auto; display: none; }
    """

    def __init__(self, initial_url: str = DEFAULT_CATALOG):
        super().__init__()
        self.initial_url = initial_url
        self.current_url = ""
        self.document: dict = {}
        self.rows: list[dict] = []
        self.selected_items = set()
        self.selection_anchor = None
        self.page_index = 0
        self.next_batch_url = None
        self.selected_index = None
        self.back_stack: list[tuple[str, dict]] = []
        self.selected_href = ""
        self.preload_running = False
        self.auth = None
        self.search_url = ''
        self.search_post_url = ""
        self._search_polygon = None
        self._search_area_bbox = None
        self._place_cache = {}
        self._place_last_at = 0.0
        self._calendar_collection_cache = {}
        self._calendar_generation = 0
        self._search_overlay_open = False
        self._search_generation = 0
        self._search_state = "idle"
        self._last_resolved_location = None
        self._active_search_url = None
        self.map_doc = {}
        self.map_mode = '2D'
        self.map_zoom = 1
        self.map_percent = 50
        self.map_fit = True
        self.aoi_points = []
        self.aoi_polygons = []
        self.aoi_drawing = False
        self.map_bearing = 0
        self.map_pitch = 55
        self.map_height = 2
        self.map_center = [0, 0]
        self.inspected = {}
        self._undo_history = []
        self._graphic_seen_urls = set()
        self._preview_layer = None
        self._preview_layer_loading = False
        self.preview_settings = {'source': 'auto', 'auth': 'inherit', 'origin': '', 'profile': ''}
        self.preview_secrets = {}
        self.preview_version = 0

    def compose(self) -> ComposeResult:
        with Vertical(id="stac-dialog"):
            yield Static("STAC Browser  |  Read-only catalog explorer", id="stac-title")
            with Horizontal(id="stac-address"):
                yield Input(value=self.initial_url, placeholder="Paste a complete HTTPS STAC API or catalog URL, then press Enter", id="stac-url")
            with Horizontal(id="stac-toolbar"):
                yield ChromiumControlStrip(self, group="stac", id="chromium-stac-controls")
                yield Button("Open", id="stac-open-url", variant="primary")
                yield Button("Auth ▾", id="stac-auth")
                yield Button("Search ▾", id="stac-search-toggle")
                yield Button("GeoKit", id="stac-geokit")
                yield Button("Map", id="stac-map-toggle")
                yield Button("Focus", id="stac-focus-map")
                yield Button("Back", id="stac-back")
                yield Button("Undo", id="stac-undo")
                yield Button("Close", id="stac-close")
            yield StacProfiles()
            with VerticalScroll(id="stac-search"):
                with Horizontal(id="stac-search-header"):
                    yield Static("Search STAC by location, AOI, map extent and acquisition date",
                                 id="stac-search-caption")
                    yield Button("×", id="stac-search-close")
                with Horizontal(id="stac-search-actions"):
                    yield ChromiumControlStrip(self, group="stac_search", id="chromium-stac-search-controls")
                with Horizontal():
                    yield Input(placeholder="Advertised STAC GET search endpoint", id="stac-search-url")
                    yield Input(placeholder="Collection IDs, comma separated", id="stac-collections")
                with Horizontal():
                    yield Input(placeholder="Place name: city, region, country or address", id="stac-location")
                    yield Button("Find place", id="stac-find-place", variant="primary")
                    yield Button("Draw AOI", id="stac-search-draw-aoi")
                    yield Button("Use AOI", id="stac-search-use-aoi")
                with Horizontal():
                    yield Button("Map extent", id="stac-search-use-extent")
                    yield Button("Clear area", id="stac-search-clear-area")
                    yield Input(placeholder="WGS84 bbox: west,south,east,north", id="stac-bbox")
                yield Static("Place search uses OpenStreetMap Nominatim. Drawn AOIs use the map.",
                             id="stac-area-status", markup=False)
                yield Static("Ready to search available satellite items.",
                             id="stac-search-progress", markup=False)
                yield Button("Cancel search", id="stac-search-cancel", disabled=True)
                with Horizontal():
                    yield Input(placeholder="Date, interval or comma-separated ISO dates", id="stac-datetime")
                    yield Select([("Single date", "single"), ("Date range", "range"),
                                  ("Multiple dates", "multiple")], value="range",
                                 allow_blank=False, id="stac-date-mode")
                    yield Button("Calendar", id="stac-calendar")
                    yield Input(value="50", id="stac-limit")
                    yield Button("Find available items", id="stac-search-run", variant="primary")
                    yield Button("Advanced", id="stac-advanced-toggle")
                with Vertical(id="stac-advanced"):
                    with Horizontal():
                        yield Input(placeholder="Item IDs, comma separated", id="stac-ids")
                        yield Input(placeholder="Max cloud %", id="stac-cloud")
                        yield Input(placeholder="Platform (e.g. sentinel-2a)", id="stac-platform")
                    with Horizontal():
                        yield Input(placeholder="Custom STAC Query JSON", id="stac-query")
                        yield Input(placeholder="Sort: -datetime", id="stac-sort")
                    yield Input(placeholder="CQL2 text filter (optional)", id="stac-filter")
            # Float the calendar above the search and authorization overlays.
            yield StacDateCalendar(id="stac-calendar-panel")
            yield Static("Choose Open to load a STAC catalog. No data downloads.", id="stac-current", markup=False)
            with Horizontal(id="stac-body"):
                with Vertical(id="stac-left"):
                    with Vertical(id="stac-map"):
                        with Vertical(id="stac-map-frame"):
                            from .aws.app import TGPImage, SixelImage, native_backend
                            image_type = TGPImage if native_backend()=="kitty" else SixelImage if native_backend()=="sixel" else None
                            if image_type is not None:
                                yield image_type(id="stac-map-image")
                            else:
                                yield Static("Map requires Kitty or Sixel.", id="stac-map-image")
                            with Vertical(id="stac-map-controls"):
                                with StacHoverMenu("◈", id="stac-menu-view"):
                                    yield ChromiumControlStrip(self, group="auto", id="stac-map-view-icons", classes="chromium-auto-menu")
                                    for label, key in [("2D map","2d"),("3D globe","3d"),("Rotate","rotate"),("Pitch","pitch"),("Height","height")]:
                                        yield Button(label, id="stac-map-"+key)
                                with StacHoverMenu("⬠", id="stac-menu-aoi"):
                                    yield ChromiumControlStrip(self, group="auto", id="stac-map-aoi-icons", classes="chromium-auto-menu")
                                    for label,key in [("Draw AOI","draw"),("Undo drawing","undo"),("Clear drawing","clear")]:
                                        yield Button(label,id="stac-map-"+key)
                                    yield Button("AOI / WKT", id="stac-menu-aoi-panel")
                                with StacHoverMenu("▤", id="stac-menu-items"):
                                    yield ChromiumControlStrip(self, group="auto", id="stac-map-items-icons", classes="chromium-auto-menu")
                                    yield Button("Browse items", id="stac-menu-browse")
                                    yield Button("Item details", id="stac-menu-details")
                                    yield Button("Fit selected", id="stac-menu-fit")
                                    yield Button("Clear selection", id="stac-menu-clear")
                                with StacHoverMenu("⚒", id="stac-menu-tools"):
                                    yield ChromiumControlStrip(self, group="auto", id="stac-map-tools-icons", classes="chromium-auto-menu")
                                    yield Button("GeoKit", id="stac-menu-geokit")
                                    yield Button("History", id="stac-menu-history")
                                    yield Button("Copy diagnostics", id="stac-menu-copy")
                            # Navigation is drawn directly onto map pixels, rather
                            # than using clipped image widgets over the map.
                            with Vertical(id="stac-navigation-legacy"):
                                yield Input(value="5", id="stac-pan-step", type="number")
                                yield StacZoomSlider(id="stac-zoom-label")

                with Vertical(id="stac-inspector"):
                    yield Static("Foreground 2 · STAC browser", id="stac-foreground-title")
                    with Horizontal(id="stac-inspector-tabs"):
                        yield ChromiumControlStrip(self, group="auto", id="stac-inspector-tabs-icons", classes="chromium-auto-row")
                        yield Button("Collections / Items", id="stac-list-tab", variant="primary")
                        yield Button("Information", id="stac-info-tab")
                        yield Button("AOI / WKT", id="stac-aoi-tab")
                        yield Button("Preview", id="stac-preview-tab")
                        yield Button("×", id="stac-inspector-close")
                    with Vertical(id="stac-list-panel"):
                        yield Static("Collections / STAC items / Assets", id="stac-list-title")
                        with Horizontal(id="stac-tables"):
                            yield StacEntryTable(id="stac-table", cursor_type="row")
                            yield Tree("Item details", id="stac-item-tree")
                        with Horizontal(id="stac-pages"):
                            yield ChromiumControlStrip(self, group="auto", id="stac-pages-icons", classes="chromium-auto-row")
                            yield Button("‹ Previous", id="stac-page-prev")
                            yield Static("Page 1", id="stac-page-label")
                            yield Button("Next", id="stac-page-next")
                        with Horizontal(id="stac-list-navigation"):
                            yield ChromiumControlStrip(self, group="auto", id="stac-navigation-icons", classes="chromium-auto-row")
                            yield Button("Back", id="stac-list-back")
                            yield Button("Open item", id="stac-open-selected")
                        with Horizontal(id="stac-selection-actions"):
                            yield ChromiumControlStrip(self, group="auto", id="stac-selection-icons", classes="chromium-auto-row")
                            yield Button("Select page", id="stac-select-page")
                            yield Button("Deselect all", id="stac-deselect-all")
                            yield Button("Fit map", id="stac-zoom-footprint")
                            yield Button("Sort nearby", id="stac-sort-nearby")
                            yield Button("Clear", id="stac-clear-selection")
                        yield StacGraphicInspector(self, id="stac-graphic")
                    with Vertical(id="stac-info-panel"):
                        with Horizontal(id="stac-actions"):
                            yield ChromiumControlStrip(self, group="auto", id="stac-info-icons", classes="chromium-auto-row")
                            yield Button("Back", id="stac-info-back")
                            yield Button("Copy URL", id="stac-copy")
                            yield Button("Copy JSON", id="stac-copy-json")
                            yield Button("Raw JSON", id="stac-document-json")
                        with VerticalScroll(id="stac-info-scroll"):
                            yield Static("Item and asset metadata", id="stac-details", markup=False)
                    with VerticalScroll(id="stac-preview-panel"):
                        yield Static("STAC asset preview", classes="preview-label")
                        yield Static("Choose how imagery thumbnails are read. Only declared STAC assets are used.")
                        yield Select([
                            ("Automatic (thumbnail, renders, COG)", "auto"),
                            ("Thumbnail asset", "thumbnail"),
                            ("Overview asset", "overview"),
                            ("STAC Render Extension", "renders"),
                            ("RGB COG composite", "rgb"),
                            ("Single COG overview", "cog"),
                        ], value="auto", id="stac-preview-source", allow_blank=False)
                        yield Static("Asset authentication", classes="preview-label")
                        yield Select([
                            ("Inherit STAC profile (same origin only)", "inherit"),
                            ("Anonymous / public", "public"),
                            ("Explicit Bearer token", "bearer"),
                            ("Explicit HTTP Basic", "basic"),
                            ("Signed STAC asset URL (existing)", "signed"),
                            ("AWS S3 profile (sign s3:// assets)", "aws"),
                        ], value="inherit", id="stac-preview-auth", allow_blank=False)
                        yield Static("Explicit credentials are sent ONLY to this HTTPS origin:")
                        yield Input(placeholder="https://assets.example.org", id="stac-preview-origin")
                        yield Input(placeholder="Bearer token (session only)", password=True,
                                    id="stac-preview-token", classes="preview-secret")
                        yield Input(placeholder="AWS profile (blank = default chain)", id="stac-preview-aws-profile")
                        yield Input(placeholder="Basic username", id="stac-preview-user")
                        yield Input(placeholder="Basic password (session only)", password=True,
                                    id="stac-preview-password", classes="preview-secret")
                        with Horizontal(classes="chromium-auto-row"):
                            yield ChromiumControlStrip(self, group="auto", id="stac-preview-actions-icons")
                            yield Button("Apply", id="stac-preview-apply", variant="primary")
                            yield Button("Test access", id="stac-preview-test")
                            yield Button("Map layer", id="stac-preview-map")
                        yield Static("No credentials are saved. Signed URLs are read from item metadata.", id="stac-preview-result", markup=False)
                    with Vertical(id="stac-aoi-panel"):
                        with VerticalScroll(id="stac-aoi-scroll"):
                            yield Static("GEO-WKT: extract, convert and reproject geometries locally.", id="stac-aoi-description")
                            with Horizontal(id="stac-aoi-import"):
                                yield ChromiumControlStrip(self, group="auto", id="stac-aoi-import-icons", classes="chromium-auto-row")
                                yield Button("From STAC", id="stac-aoi-from-stac")
                                yield Button("From drawing", id="stac-aoi-from-drawing")
                            yield Static("WKT geometry (source coordinates)")
                            yield TextArea(id="stac-aoi-input")
                            with Horizontal(id="stac-aoi-crs"):
                                yield Input(value="4326", placeholder="Source EPSG", id="stac-aoi-source-epsg")
                                yield Input(value="3857", placeholder="Target EPSG", id="stac-aoi-target-epsg")
                            with Horizontal(id="stac-aoi-transform"):
                                yield ChromiumControlStrip(self, group="auto", id="stac-aoi-transform-icons", classes="chromium-auto-row")
                                yield Button("Reproject WKT", id="stac-aoi-reproject")
                                yield Button("To GeoJSON", id="stac-aoi-to-geojson")
                            with Horizontal(id="stac-aoi-export"):
                                yield ChromiumControlStrip(self, group="auto", id="stac-aoi-export-icons", classes="chromium-auto-row")
                                yield Button("On map", id="stac-aoi-on-map")
                                yield Button("Search bbox", id="stac-aoi-search-bbox")
                                yield Button("Copy result", id="stac-aoi-copy-result")
                            yield Static("Conversion result")
                            yield TextArea(id="stac-aoi-result")
                            yield Static("Ready. Draw an AOI or open a STAC Item.", id="stac-aoi-message", markup=False)
            yield Static("Preload: idle", id="stac-preload-status", markup=False)
            yield Static("Collections · Items · Assets  |  Enter opens a row", id="stac-status", markup=False)

    def on_mount(self) -> None:
        for widget in self.query("*"):
            if widget.id in STAC_TOOLTIPS:
                if widget.id not in ("stac-page-prev", "stac-page-next", "stac-list-back", "stac-open-selected", "stac-zoom-footprint", "stac-sort-nearby", "stac-clear-selection", "stac-table", "stac-table-right"):
                    widget.tooltip = stac_tooltip(widget.id)
        for name in ("stac-table",):
            self.query_one("#"+name, DataTable).add_column("Collection / STAC Item / Asset")
        self.query_one(StacProfiles).display = False
        self.query_one("#stac-search").display = False
        self._search_overlay_open = False
        self.query_one("#stac-map").display = True
        self.query_one("#stac-inspector").display = False
        self.query_one("#stac-focus-map", Button).label = "Restore"


    def _inspector_tab(self, info: bool, aoi: bool = False, preview: bool = False) -> None:
        self.query_one("#stac-list-panel").display = not (info or aoi or preview)
        self.query_one("#stac-info-panel").display = info
        self.query_one("#stac-aoi-panel").display = aoi
        self.query_one("#stac-preview-panel").display = preview
        for button, active in (
            ("stac-list-tab", not (info or aoi or preview)),
            ("stac-info-tab", info),
            ("stac-aoi-tab", aoi),
            ("stac-preview-tab", preview),
        ):
            self.query_one("#" + button, Button).variant = "primary" if active else "default"
        if not (info or aoi or preview):
            self._graphic_refresh()

    def action_close(self) -> None:
        self.workers.cancel_group(self, "stac-preload")
        self.preload_running = False
        self.query_one("#stac-preload-status", Static).update("Preload: idle")
        self.app.switch_platform("aws")

    def action_back(self) -> None:
        if not self.back_stack:
            return
        if self.preload_running:
            self.workers.cancel_group(self, "stac-preload")
            self.preload_running = False
            self.query_one("#stac-preload-status", Static).update("Preload: cancelled")
        url, document, page, selected = self.back_stack.pop()
        self._show(url, document)
        self.page_index = page
        self._show_page()
        if selected is not None and 0 <= selected < len(self.rows):
            page_size = display_page_size(self.document)
            column_rows = page_size
            offset = selected % page_size
            table = self.query_one("#stac-table", DataTable)
            table.move_cursor(row=offset % column_rows)
            self.selected_index = selected
            self.selected_href = self.rows[selected]["href"]
            self._inspect(self.rows[selected]["details"])

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "stac-url":
            event.stop()
            self._open_entered()
        elif event.input.id == "stac-location":
            event.stop()
            self.run_worker(self._geocode_location(), group="stac-geocode", exclusive=True)

    _undo_fields = ("_search_polygon", "_search_area_bbox",
                    "map_mode", "map_zoom", "map_percent", "map_fit",
                    "map_bearing", "map_pitch", "map_height", "map_center",
                    "aoi_points", "aoi_polygons", "aoi_drawing", "map_doc", "selected_items", "selection_anchor")
    _undo_panels = ("stac-search", "stac-advanced", "stac-map", "stac-inspector",
                    "stac-list-panel", "stac-info-panel", "stac-aoi-panel")
    _undo_inputs = ("stac-search-url", "stac-collections", "stac-location", "stac-bbox",
                    "stac-datetime", "stac-limit", "stac-ids", "stac-cloud",
                    "stac-platform", "stac-query", "stac-filter", "stac-sort",
                    "stac-aoi-source-epsg", "stac-aoi-target-epsg")
    _undo_editors = ("stac-aoi-input", "stac-aoi-result")

    def _remember(self):
        state = (
            {k: deepcopy(getattr(self, k)) for k in self._undo_fields},
            {k: self.query_one("#"+k).display for k in self._undo_panels},
            {k: self.query_one("#"+k, Input).value for k in self._undo_inputs},
            {k: self.query_one("#"+k, TextArea).text for k in self._undo_editors},
            self.page_index,
        )
        if not self._undo_history or state != self._undo_history[-1]:
            self._undo_history.append(state)
            del self._undo_history[:-50]

    def action_undo_workspace(self):
        if not self._undo_history:
            self.query_one("#stac-status", Static).update("Nothing to undo. Use Back for document navigation.")
            return
        fields, panels, inputs, editors, page = self._undo_history.pop()
        camera_changed = any(getattr(self, k) != v for k,v in fields.items() if k.startswith("map_"))
        for k,v in fields.items():
            setattr(self,k,v)
        for k,v in panels.items():
            self.query_one("#"+k).display = v
        for k,v in inputs.items():
            self.query_one("#"+k, Input).value = v
        for k,v in editors.items():
            self.query_one("#"+k, TextArea).text = v
        self._inspector_tab(panels["stac-info-panel"], panels["stac-aoi-panel"])
        self.query_one("#stac-focus-map", Button).label = "Focus" if panels["stac-inspector"] else "Restore"
        self.query_one("#stac-map-draw", Button).label = "Finish" if self.aoi_drawing else "Draw AOI"
        self.query_one("#stac-zoom-label", StacZoomSlider).sync(self.map_percent)
        if page != self.page_index or "selected_items" in fields:
            self.page_index = page
            self._show_page()
        self._paint_aoi()
        if camera_changed:
            self.call_after_refresh(self._refresh_map_view)
        self.query_one("#stac-status", Static).update("Previous workspace state restored.")

    def action_cancel_workspace(self):
        calendar_popup = self.query_one(StacDateCalendar)
        if calendar_popup.display:
            calendar_popup.display = False
            return
        if getattr(self, "_map_drag", None) is not None:
            self._map_drag = None
            self.release_mouse()
        elif self.preload_running:
            self.workers.cancel_group(self, "stac-preload")
            self.preload_running = False
            self.query_one("#stac-preload-status", Static).update("Preload: cancelled")
        elif self.aoi_drawing:
            self.aoi_points = []
            self.aoi_drawing = False
            self.query_one("#stac-map-draw", Button).label = "Draw AOI"
            self._paint_aoi()
        elif self.query_one(StacProfiles).display:
            self.query_one(StacProfiles).display = False
        elif self.query_one("#stac-search").display:
            self._set_search_overlay(False)
        elif not self.query_one("#stac-inspector").display:
            self.query_one("#stac-inspector").display = True
            self.query_one("#stac-focus-map", Button).label = "Focus"
        else:
            self._inspector_tab(False)
        self.query_one("#stac-status", Static).update("Operation cancelled.")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        control = event.button.id
        if control == "stac-inspector-close":
            self.query_one("#stac-inspector").display = False
            self.query_one("#stac-focus-map", Button).label = "Restore"
            self.call_after_refresh(self._refresh_map_view)
            return
        if control in ("stac-menu-browse", "stac-menu-details", "stac-menu-aoi-panel"):
            self.query_one("#stac-inspector").display = True
            self.query_one("#stac-focus-map", Button).label = "Focus"
            self._inspector_tab(control == "stac-menu-details", aoi=control == "stac-menu-aoi-panel")
            self.call_after_refresh(self._refresh_map_view)
            return
        if control in ("stac-menu-history", "stac-menu-copy"):
            method = getattr(self.app, "_open_diagnostic_history" if control.endswith("history") else "_copy_diagnostics", None)
            if method:
                method()
            return
        control = {"stac-menu-fit":"stac-zoom-footprint", "stac-menu-clear":"stac-clear-selection", "stac-menu-geokit":"stac-geokit"}.get(control, control)
        if control == "stac-undo":
            self.action_undo_workspace()
            return
        if control == "stac-cancel":
            self.action_cancel_workspace()
            return
        if control not in ("stac-open-url", "stac-back", "stac-close", "stac-geokit", "stac-copy", "stac-copy-json", "stac-aoi-copy-result", "stac-open-selected", "stac-auth"):
            self._remember()
        if control == "stac-open-url":
            self._open_entered()
        elif control == "stac-list-tab":
            self._inspector_tab(False)
        elif control == "stac-info-tab":
            self._inspector_tab(True)
        elif control == "stac-aoi-tab":
            self._inspector_tab(False, aoi=True)
        elif control == "stac-preview-tab":
            self._inspector_tab(False, preview=True)
        elif control == "stac-preview-apply":
            self._apply_preview_settings()
        elif control == "stac-preview-test":
            if self._apply_preview_settings():
                self.run_worker(self._test_preview_asset(), group="stac-preview-test", exclusive=True)
        elif control == "stac-preview-map":
            if self._apply_preview_settings():
                # Preview panel means replace/re-render; the list button still toggles.
                self._preview_layer = None
                self.run_worker(self.graphic_action({"type":"layer","index":self.selected_index}), group="stac-preview-map", exclusive=True)
        elif control and control.startswith("stac-aoi-"):
            self._aoi_operation(control)
        elif control == "stac-sort-nearby":
            self._sort_nearby()
            self.page_index = 0
            self._show_page()
        elif control == "stac-select-page":
            self._select_page_items()
            self._update_selection_marks()
            self._zoom_selection()
        elif control in ("stac-clear-selection", "stac-deselect-all"):
            self.selected_items.clear()
            self.preview_href = None
            self.selection_anchor = None
            self._update_selection_marks()
            self._zoom_selection(clear=True)
        elif control == "stac-zoom-footprint":
            if self.selected_items and self._zoom_selection():
                return
            index = self.selected_index
            row = self.rows[index] if index is not None and 0 <= index < len(self.rows) else None
            self._zoom_row(row)
        elif control == "stac-open-selected":
            if self.selected_index is not None and 0 <= self.selected_index < len(self.rows):
                self._open_row(self.rows[self.selected_index])
        elif control in ("stac-page-prev", "stac-page-next"):
            if control.endswith("prev"):
                self.page_index = max(0, self.page_index-1)
            elif (self.page_index+1)*display_page_size(self.document) < len(self.rows):
                self.page_index += 1
            elif self.next_batch_url and not self.preload_running:
                # Fetch the next batch only when the user explicitly requests it.
                self.run_worker(self._navigate(self.next_batch_url),
                                group="stac-preload", exclusive=True)
                return
            self._show_page()
        elif control == "stac-auth":
            if not self.preload_running:
                panel = self.query_one(StacProfiles)
                panel.display = not panel.display
                if panel.display:
                    self._set_search_overlay(False)
                    self.query_one(StacDateCalendar).display = False
                    anchor = self.query_one("#stac-auth", Button).region
                    viewport = self.query_one("#stac-dialog").content_region
                    x, y = self._calendar_popover_position(anchor, viewport,
                                                           popup_width=58, popup_height=20)
                    panel.styles.offset = (x - viewport.x, y - viewport.y)
                self.query_one("#chromium-stac-controls", ChromiumControlStrip).update_state(stacAuth=bool(panel.display))
        elif control == "stac-focus-map":
            inspector = self.query_one("#stac-inspector")
            if inspector.display:
                self._focus_search_visible = self.query_one("#stac-search").display
                self._set_search_overlay(False)
                self.query_one(StacProfiles).display = False
                self.query_one("#stac-map").display = True
                inspector.display = False
                event.button.label = "Restore"
            else:
                inspector.display = True
                self._set_search_overlay(getattr(self, "_focus_search_visible", False))
                event.button.label = "Focus"
            self.call_after_refresh(self._refresh_map_view)
        elif control == "stac-search-toggle":
            self._set_search_overlay(not self.query_one("#stac-search").display)
        elif control == "stac-search-close":
            self._set_search_overlay(False)
        elif control == "stac-find-place":
            self.run_worker(self._geocode_location(), group="stac-geocode", exclusive=True)
        elif control == "stac-search-draw-aoi":
            self.query_one("#stac-map").display = True
            self._map_action("draw")
            self.query_one("#stac-area-status", Static).update(
                "Click map vertices, then Finish AOI. Choose Use AOI to search.")
        elif control == "stac-search-use-aoi":
            self._search_drawn_aoi()
        elif control == "stac-search-use-extent":
            self._search_map_extent()
        elif control == "stac-search-clear-area":
            self._search_polygon = None
            self._search_area_bbox = None
            self._last_resolved_location = None
            self.query_one("#stac-location", Input).value = ""
            self.query_one("#stac-bbox", Input).value = ""
            self.query_one("#stac-area-status", Static).update("Search area cleared.")
            self._refresh_map_view()
        elif control == "stac-advanced-toggle":
            panel = self.query_one("#stac-advanced")
            panel.display = not panel.display
        elif control == "stac-calendar":
            widget = self.query_one(StacDateCalendar)
            if widget.display:
                widget.display = False
            else:
                self._open_acquisition_calendar()
        elif control == "stac-search-run":
            self._launch_item_search()
        elif control == "stac-search-cancel":
            self._cancel_item_search()
        elif control == "stac-geokit":
            if getattr(self.app, "stac_raster_open", False):
                self.app.close_raster()
            else:
                index = self.selected_index
                row = self.rows[index] if index is not None and 0 <= index < len(self.rows) else None
                if row and row.get("kind") == "Asset":
                    self.run_worker(self._open_geokit(row), group="stac-geokit", exclusive=True)
                else:
                    self.query_one("#stac-status", Static).update("Select a GeoTIFF asset first.")
        elif control == "stac-copy-json":
            self.app.copy_to_clipboard(json.dumps(self.inspected, indent=2, ensure_ascii=False))
        elif control == "stac-document-json":
            self.query_one("#stac-details", Static).update(Text(json.dumps(self.document, indent=2, ensure_ascii=False)))
            self.inspected = self.document
        elif control.startswith("stac-map-"):
            self._map_action(control.removeprefix("stac-map-"))
        elif control == "stac-info-back":
            self._inspector_tab(False)
        elif control in ("stac-back", "stac-list-back"):
            self.action_back()
        elif control == "stac-close":
            self.action_close()
        elif control == "stac-copy":
            if self.selected_href:
                self.app.copy_to_clipboard(self.selected_href)
                self.query_one("#stac-status", Static).update("Copied selected URL.")

    def _aoi_operation(self, control: str) -> None:
        """Run GEO-WKT-style operations without fetching or rendering map tiles."""
        from . import geo_operations as geo
        source = self.query_one("#stac-aoi-source-epsg", Input)
        target = self.query_one("#stac-aoi-target-epsg", Input)
        editor = self.query_one("#stac-aoi-input", TextArea)
        result = self.query_one("#stac-aoi-result", TextArea)
        message = self.query_one("#stac-aoi-message", Static)
        try:
            if control == "stac-aoi-from-stac":
                document = self.inspected if isinstance(self.inspected, dict) else {}
                try:
                    geom = geo.stac_geometry(document)
                except ValueError:
                    geom = geo.stac_geometry(self.document)
                editor.text = geo.to_wkt(geom)
                source.value = "4326"
                message.update("Loaded STAC geometry in EPSG:4326.")
            elif control == "stac-aoi-from-drawing":
                geom = geo.drawn_multipolygon(self.aoi_polygons + ([self.aoi_points] if self.aoi_points else []))
                editor.text = geo.to_wkt(geom)
                source.value = "4326"
                message.update("Loaded drawn AOI in EPSG:4326.")
            elif control == "stac-aoi-copy-result":
                content = result.text.strip() or editor.text.strip()
                if not content:
                    raise ValueError("No converted geometry to copy")
                self.app.copy_to_clipboard(content)
                message.update("Geometry copied to clipboard.")
            else:
                geom = geo.parse_wkt(editor.text)
                if control == "stac-aoi-reproject":
                    converted = geo.reproject(geom, source.value, target.value)
                    result.text = geo.to_wkt(converted)
                    message.update(f"Reprojected EPSG:{geo.epsg_crs(source.value).to_epsg()} to EPSG:{geo.epsg_crs(target.value).to_epsg()}.")
                elif control == "stac-aoi-to-geojson":
                    geographical = geo.reproject(geom, source.value, 4326)
                    result.text = geo.as_geojson(geographical)
                    message.update("Converted WKT to GeoJSON in EPSG:4326.")
                elif control == "stac-aoi-search-bbox":
                    bbox = geo.search_bbox(geom, source.value)
                    self.query_one("#stac-bbox", Input).value = bbox
                    self._set_search_overlay(True)
                    message.update("Search bbox populated in EPSG:4326. Select Search to query STAC.")
                elif control == "stac-aoi-on-map":
                    projected = geo.reproject(geom, source.value, 4326)
                    polygons = [projected] if projected.geom_type == "Polygon" else list(projected.geoms) if projected.geom_type == "MultiPolygon" else []
                    if not polygons or any(p.interiors for p in polygons):
                        raise ValueError("Map AOI supports Polygon or MultiPolygon without holes")
                    self.aoi_polygons = [[list(pair[:2]) for pair in list(p.exterior.coords)[:-1]] for p in polygons]
                    self.aoi_points = []
                    self.aoi_drawing = False
                    self.query_one("#stac-map-draw", Button).label = "Draw AOI"
                    self._paint_aoi()
                    message.update("WKT AOI applied to the map without re-rendering the basemap.")
        except (ValueError, TypeError) as exc:
            message.update(str(exc)[:180])
        except Exception as exc:
            message.update("Geometry operation failed: " + type(exc).__name__)

    async def _open_geokit(self, row):
        href = row["href"]
        media = str(row.get("details", {}).get("type", "")).lower()
        if not (urlsplit(href).path.lower().endswith((".tif", ".tiff", ".geotiff")) or "geotiff" in media or "image/tiff" in media):
            self.query_one("#stac-status", Static).update("Select a GeoTIFF or COG asset.")
            return
        self.query_one("#stac-status", Static).update("Opening raster in shared GeoKit…")
        try:
            await self.app.open_stac_raster(href, self.auth)
        except Exception as exc:
            self.query_one("#stac-status", Static).update("GeoKit asset open failed: " + type(exc).__name__)

    def _populate_item_tree(self, document):
        tree = self.query_one("#stac-item-tree", Tree)
        def expanded(node, path=()):
            result = set()
            for child in node.children:
                key = path + (str(child.data),)
                if child.is_expanded:
                    result.add(key)
                result.update(expanded(child, key))
            return result
        state = expanded(tree.root)
        tree.clear()
        tree.root.set_label(Text(str(document.get("id") or document.get("title") or "Metadata")))
        def add(parent, key, value, path=()):
            current = path + (str(key),)
            if isinstance(value, (dict, list)):
                node = parent.add(Text(f"{key} ({len(value)})"), data=str(key), expand=current in state or (not path and key == "Overview"))
                entries = value.items() if isinstance(value, dict) else enumerate(value)
                for k, v in entries:
                    add(node, k, v, current)
            else:
                parent.add_leaf(Text(f"{key}: {json.dumps(value, ensure_ascii=False)}"), data=str(key))
        overview = {k: document[k] for k in ("id", "collection", "type", "stac_version") if k in document}
        props = document.get("properties") or {}
        if isinstance(props, dict):
            overview.update({k: props[k] for k in ("datetime", "platform", "instruments", "eo:cloud_cover", "gsd") if k in props})
        add(tree.root, "Overview", overview)
        for key in ("properties", "geometry", "bbox", "assets", "links", "stac_extensions"):
            if key in document:
                add(tree.root, key, document[key])
        for key, value in document.items():
            if key not in ("properties", "geometry", "bbox", "assets", "links", "stac_extensions"):
                add(tree.root, key, value)
        tree.root.expand()

    def _inspect(self, document):
        self.inspected = document
        self._populate_item_tree(document)
        view = Text()
        view.append(str(document.get("title") or document.get("id") or "Metadata")+"\n", style="bold cyan")
        order = ("description", "collection", "providers", "license", "extent", "properties", "summaries", "assets", "links")
        keys = list(dict.fromkeys([k for k in order if k in document] + list(document)))
        for key in keys:
            value = document[key]
            if key == "properties" and isinstance(value, dict):
                groups = {}
                for prop, val in value.items():
                    prefix, _, _ = prop.partition(":")
                    groups.setdefault(prefix.upper() if ":" in prop else "General", {})[prop] = val
                for group, fields in groups.items():
                    view.append("\n"+group+"\n", style="bold cyan")
                    for prop, val in fields.items():
                        view.append(prop+"  ", style="bold")
                        view.append(json.dumps(val, ensure_ascii=False)+"\n")
            elif key != "title":
                view.append("\n"+key.replace("_"," ").title()+"\n", style="bold cyan")
                view.append(json.dumps(value, indent=2, ensure_ascii=False)+"\n")
        self.query_one("#stac-details", Static).update(view)

    def _calendar_selected_collections(self):
        """Use collection metadata already loaded rather than guessing dates."""
        values = self.query_one("#stac-collections", Input).value
        identifiers = list(dict.fromkeys(v.strip() for v in values.split(",") if v.strip()))[:4]
        docs = []
        current = self.document
        if isinstance(current, dict):
            if current.get("type") == "Collection":
                if not identifiers or str(current.get("id")) in identifiers:
                    docs.append(current)
            for record in current.get("collections", []) or []:
                if isinstance(record, dict) and (not identifiers or str(record.get("id")) in identifiers):
                    docs.append(record)
            if not identifiers and current.get("collection"):
                identifiers = [str(current["collection"])]
        known = {str(d.get("id")) for d in docs}
        for collection_id in identifiers:
            if collection_id not in known:
                docs.append({"id": collection_id})
        return identifiers, docs

    def _set_search_overlay(self, shown: bool) -> None:
        """Show filters without modifying canvas or inspector layout geometry."""
        panel = self.query_one("#stac-search")
        panel.display = bool(shown)
        self._search_overlay_open = bool(shown)
        if shown:
            self.query_one(StacProfiles).display = False
        if not shown:
            self.query_one(StacDateCalendar).display = False
        # Changes are confined to the overlay: no map zoom or redraw.
        self.query_one("#chromium-stac-controls", ChromiumControlStrip).update_state(
            search=bool(shown))

    @staticmethod
    def _calendar_popover_position(anchor, viewport, popup_width=58, popup_height=34):
        """Position in screen cells; clamp inside viewport without reflow."""
        pop_width = min(popup_width, max(1, viewport.width))
        pop_height = min(popup_height, max(1, viewport.height))
        x = max(viewport.x, min(anchor.x, viewport.x + viewport.width - pop_width))
        below = anchor.y + anchor.height
        above = anchor.y - pop_height
        if below + pop_height <= viewport.y + viewport.height:
            y = below
        elif above >= viewport.y:
            y = above
        else:
            available_below = max(0, viewport.y + viewport.height - below)
            available_above = max(0, anchor.y - viewport.y)
            preferred = below if available_below >= available_above else above
            y = max(viewport.y, min(preferred, viewport.y + viewport.height - pop_height))
        return x, y

    def _position_acquisition_calendar(self):
        """Anchor to the rendered Calendar control rather than the date input."""
        popup = self.query_one(StacDateCalendar)
        viewport = self.query_one("#stac-dialog").content_region
        anchor = self.query_one("#stac-calendar", Button).region
        x, y = self._calendar_popover_position(anchor, viewport)
        popup.styles.offset = (x - viewport.x, y - viewport.y)
        graphical = self.query_one("#chromium-stac-search-controls", ChromiumControlStrip)
        if graphical.page is not None and graphical.display:
            self.run_worker(self._position_calendar_from_graphic(graphical),
                            group="stac-calendar-anchor", exclusive=True)

    async def _position_calendar_from_graphic(self, strip):
        try:
            bounds = await strip.page.evaluate(
                "() => { const el=document.querySelector('[data-control=stac-calendar]'); if(!el)return null; const r=el.getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height}; }"
            )
            if not bounds or not self.is_mounted:
                return
            popup = self.query_one(StacDateCalendar)
            if not popup.display:
                return
            frame = strip.query_one("#chromium-control-frame").content_region
            viewport = self.query_one("#stac-dialog").content_region
            if not frame.width or not frame.height:
                return
            from textual.geometry import Region
            sx = frame.x + round(bounds["x"] * frame.width / strip.viewport[0])
            sy = frame.y + round(bounds["y"] * frame.height / strip.viewport[1])
            sw = max(1, round(bounds["width"] * frame.width / strip.viewport[0]))
            sh = max(1, round(bounds["height"] * frame.height / strip.viewport[1]))
            anchor = Region(sx, sy, sw, sh)
            x, y = self._calendar_popover_position(anchor, viewport)
            popup.styles.offset = (x - viewport.x, y - viewport.y)
        except Exception:
            pass  # The Textual anchor remains the fallback.

    def _open_acquisition_calendar(self):
        widget = self.query_one(StacDateCalendar)
        identifiers, collections = self._calendar_selected_collections()
        limits = calendar_date_bounds(collections)
        title = (", ".join(identifiers) if identifiers else
                 ", ".join(str(c.get("title") or c.get("id") or "Collection") for c in collections[:3]))
        widget.set_bounds(limits["min"], limits["max"],
                          title or "Select a collection to constrain dates", limits["source"])
        widget.open(str(self.query_one("#stac-date-mode", Select).value),
                    self.query_one("#stac-datetime", Input).value)
        self._position_acquisition_calendar()
        # Metadata is fetched lazily on calendar open. Never enumerate every
        # collection or issue unbounded STAC requests.
        self._calendar_generation += 1
        self.run_worker(self._load_calendar_collection_extents(
            self._calendar_generation, identifiers, collections),
            group="stac-calendar-coverage", exclusive=True)

    async def _load_calendar_collection_extents(self, generation, identifiers, initial):
        if not identifiers:
            return
        from urllib.parse import quote
        discovered = list(initial)
        base = self.search_url or self.search_post_url or self.current_url
        if not base:
            base = self.query_one("#stac-url", Input).value.strip()
        try:
            origin = resolve_href("", base)
        except ValueError:
            return
        parsed = urlsplit(origin)
        base_path = parsed.path.rstrip("/")
        if base_path.endswith("/search"):
            base_path = base_path[:-7]
        elif "/collections/" in base_path:
            base_path = base_path.split("/collections/", 1)[0]
        elif base_path.endswith("/collections"):
            base_path = base_path[:-12]
        root = urlunsplit((parsed.scheme, parsed.netloc, base_path, "", ""))
        present = {str(doc.get("id")): doc for doc in discovered if isinstance(doc, dict)}
        for identifier in identifiers[:4]:
            existing = present.get(identifier)
            if existing and (existing.get("extent") or {}).get("temporal"):
                continue
            url = root.rstrip("/") + "/collections/" + quote(identifier, safe="")
            if urlsplit(url).hostname != parsed.hostname:
                continue
            try:
                doc = self._calendar_collection_cache.get(url)
                if doc is None:
                    doc = await fetch_stac(url, auth=self.auth, max_bytes=1024*1024)
                    if len(self._calendar_collection_cache) >= 30:
                        self._calendar_collection_cache.pop(next(iter(self._calendar_collection_cache)))
                    if doc.get("type") == "Collection":
                        self._calendar_collection_cache[url] = doc
                if isinstance(doc, dict) and doc.get("type") == "Collection":
                    present[identifier] = doc
            except (ValueError, httpx.HTTPError):
                continue
            if generation != self._calendar_generation or not self.is_mounted:
                return
        if generation != self._calendar_generation or not self.is_mounted:
            return
        widget = self.query_one(StacDateCalendar)
        if not widget.display:
            return
        limits = calendar_date_bounds(list(present.values()))
        widget.set_bounds(limits["min"], limits["max"],
                          ", ".join(identifiers)[:100], limits["source"])

    def _apply_calendar_dates(self, mode, days):
        self._remember()
        self.query_one("#stac-datetime", Input).value = date_filter(mode, days)
        self.query_one("#stac-date-mode", Select).value = mode
        self.query_one("#stac-area-status", Static).update(
            "Acquisition time set: " + self.query_one("#stac-datetime", Input).value[:90])

    def _use_search_bbox(self, box, label, *, focus=True):
        self._search_area_bbox = validate_bbox(box)
        self._search_polygon = None
        self.query_one("#stac-bbox", Input).value = bbox_string(self._search_area_bbox)
        self.query_one("#stac-area-status", Static).update(label[:130])
        if focus:
            west, south, east, north = self._search_area_bbox
            midpoint = (west+east)/2 if west < east else ((west+east+360)/2+180)%360-180
            self.map_center = [midpoint, (south+north)/2]
            self.map_zoom = zoom_for_bbox(self._search_area_bbox)
            self.map_fit = False
            self.map_percent = 100
            self.query_one("#stac-zoom-label", StacZoomSlider).sync(100)
            self.query_one("#stac-map").display = True
        self._refresh_map_view()

    async def _geocode_location(self):
        field = self.query_one("#stac-location", Input)
        status = self.query_one("#stac-area-status", Static)
        query = field.value.strip()
        status.update("Finding place…")
        try:
            key = query.casefold()
            result = self._place_cache.get(key)
            if result is None:
                # Respect the geocoder’s public-service limit of one request
                # per second, including when a user quickly changes places.
                clock = asyncio.get_running_loop()
                delay = 1.1 - (clock.time() - self._place_last_at)
                if delay > 0:
                    await asyncio.sleep(delay)
                self._place_last_at = clock.time()
                result = await geocode_place(query)
                if len(self._place_cache) >= 30:
                    self._place_cache.pop(next(iter(self._place_cache)))
                self._place_cache[key] = result
            if not self.is_mounted or field.value.strip() != query:
                return
            self._remember()
            self._use_search_bbox(result["bbox"], "Location: " + result["label"])
            self._last_resolved_location = key
        except (ValueError, httpx.HTTPError):
            status.update("Place not found or geocoder unavailable; try a different name or enter a bbox.")

    def _search_drawn_aoi(self):
        status = self.query_one("#stac-area-status", Static)
        try:
            if self.aoi_drawing:
                raise ValueError("Finish the current AOI polygon before searching")
            from .geo_operations import drawn_multipolygon, parse_wkt, reproject
            from shapely.geometry import mapping
            if self.aoi_polygons:
                geometry = drawn_multipolygon(self.aoi_polygons)
            else:
                # The existing AOI inspector also accepts a pasted WKT polygon.
                source = self.query_one("#stac-aoi-input", TextArea).text.strip()
                if not source:
                    raise ValueError("Draw and finish an AOI, or paste a polygon into AOI / WKT")
                geometry = parse_wkt(source)
                epsg = self.query_one("#stac-aoi-source-epsg", Input).value.strip() or "4326"
                if epsg.upper().removeprefix("EPSG:") != "4326":
                    geometry = reproject(geometry, epsg, "4326")
                if geometry.geom_type not in ("Polygon", "MultiPolygon"):
                    raise ValueError("STAC AOI search requires a polygon or multipolygon")
            self._remember()
            self._use_search_bbox(geometry.bounds, "AOI selected · exact polygon when POST search is supported")
            self._search_polygon = mapping(geometry)
        except ValueError as exc:
            status.update(str(exc)[:150])

    def _search_map_extent(self):
        status = self.query_one("#stac-area-status", Static)
        try:
            self._remember()
            box = grid_bbox(getattr(self, "aoi_grid", None))
            self._use_search_bbox(box, "Current visible map extent selected", focus=False)
        except ValueError as exc:
            status.update(str(exc)[:150])

    def _search_progress(self, text, *, active=False, error=False):
        self._search_state = "running" if active else "error" if error else "ready"
        self.query_one("#stac-search-progress", Static).update(text[:190])
        self.query_one("#stac-area-status", Static).update(text[:190])
        self.query_one("#stac-preload-status", Static).update(text[:190])
        self.query_one("#stac-search-cancel", Button).disabled = not active
        self.query_one("#stac-search-run", Button).disabled = active
        self.query_one("#stac-status", Static).update(text[:190])

    def _cancel_item_search(self):
        self._search_generation += 1
        self.workers.cancel_group(self, "stac-item-search")
        self.preload_running = False
        self._search_progress("Search cancelled. Existing results preserved.")

    def _launch_item_search(self):
        if self._search_state == "running":
            return
        self._search_generation += 1
        generation = self._search_generation
        self._search_progress("Preparing location, AOI, dates and collection filters...", active=True)
        self.run_worker(self._execute_item_search(generation),
                        group="stac-item-search", exclusive=True)

    async def _resolve_item_search_location(self):
        field = self.query_one("#stac-location", Input)
        query = field.value.strip()
        if not query:
            return
        key = query.casefold()
        current = self._last_resolved_location
        if current == key and self._search_area_bbox is not None and (
                self.query_one("#stac-bbox", Input).value.strip() == bbox_string(self._search_area_bbox)):
            return
        if current is None and self.query_one("#stac-bbox", Input).value.strip():
            # An explicitly entered bbox is already a usable geographic area.
            return
        # A manually supplied bbox takes precedence. An edited city name
        # invalidates the previously resolved bbox, which must not be reused.
        self._search_progress("Resolving location...", active=True)
        cached = self._place_cache.get(key)
        if cached is None:
            clock = asyncio.get_running_loop()
            delay = 1.1 - (clock.time() - self._place_last_at)
            if delay > 0:
                await asyncio.sleep(delay)
            self._place_last_at = clock.time()
            cached = await geocode_place(query)
            if len(self._place_cache) >= 30:
                self._place_cache.pop(next(iter(self._place_cache)))
            self._place_cache[key] = cached
        if field.value.strip() != query:
            raise ValueError("Location changed while searching. Run search again.")
        self._use_search_bbox(cached["bbox"], "Location: " + cached["label"])
        self._last_resolved_location = key

    async def _execute_item_search(self, generation):
        self.preload_running = True
        try:
            if self.aoi_drawing:
                raise ValueError("Finish the AOI polygon before searching")
            await self._resolve_item_search_location()
            if generation != self._search_generation:
                return
            self._search_progress("Validating STAC search filters...", active=True)
            target, body = self._search_request()
            self._search_progress("Finding matching satellite items...", active=True)
            await self._navigate(target, search_body=body, item_search=True,
                                 generation=generation)
        except asyncio.CancelledError:
            raise
        except (ValueError, httpx.HTTPError, json.JSONDecodeError) as exc:
            if generation == self._search_generation and self.is_mounted:
                self._search_progress("Search failed: " + str(exc), error=True)
        finally:
            if generation == self._search_generation:
                self.preload_running = False
                self.query_one("#stac-search-cancel", Button).disabled = True
                self.query_one("#stac-search-run", Button).disabled = False

    def _search_request(self):
        """Prefer exact polygon POST where advertised; otherwise use bbox GET."""
        target = self._search_target()
        parts = urlsplit(target)
        params = dict(parse_qsl(parts.query))
        polygon = self._search_polygon
        if polygon is not None and self._search_area_bbox is not None:
            current_bbox = params.get("bbox", "")
            if not current_bbox or bbox_string(current_bbox) != bbox_string(self._search_area_bbox):
                polygon = None  # The user has edited the bbox since choosing the AOI.
        use_post = bool(self.search_post_url and (polygon is not None or not self.search_url))
        if not use_post:
            if polygon is not None:
                self.query_one("#stac-area-status", Static).update(
                    "This catalog only advertises GET search: using the AOI bounding box.")
            return target, None
        post_url = resolve_href(target, self.search_post_url)
        if urlsplit(post_url).hostname != parts.hostname:
            raise ValueError("Search POST endpoint must use the current STAC host")
        body = {"limit": int(params.get("limit", 50))}
        for key in ("collections", "ids"):
            if params.get(key):
                body[key] = [part.strip() for part in params[key].split(",") if part.strip()]
        for key in ("datetime", "filter", "filter-lang"):
            if params.get(key):
                body[key] = params[key]
        if params.get("query"):
            body["query"] = json.loads(params["query"])
        if params.get("sortby"):
            fields = []
            for item in params["sortby"].split(","):
                name = item.strip()
                if name:
                    fields.append({"field": name.lstrip("+-"),
                                   "direction": "desc" if name.startswith("-") else "asc"})
            if fields:
                body["sortby"] = fields
        if polygon is not None:
            body["intersects"] = polygon
        elif params.get("bbox"):
            body["bbox"] = validate_bbox(params["bbox"])
        return post_url, body

    def _search_target(self):
        def value(key):
            return self.query_one("#stac-"+key, Input).value.strip()
        url = resolve_href("", value("search-url"))
        params = dict(parse_qsl(urlsplit(url).query))
        for key in ("collections", "bbox", "datetime"):
            if value(key):
                params[key] = value(key)
                if key == "datetime":
                    params[key] = normalize_search_datetime(value(key))
                    if len(params[key]) == 10:
                        day = params[key]
                        params[key] = day+"T00:00:00Z/"+day+"T23:59:59.999Z"
        try:
            limit = int(value("limit"))
            if not 1 <= limit <= 1000:
                raise ValueError()
            if value("bbox"):
                validate_bbox(value("bbox"))
        except ValueError:
            raise ValueError("Use limit 1–1000 and valid west,south,east,north bbox") from None
        params["limit"] = str(limit)
        from .stac_queries import advanced_parameters
        for key in ("ids", "query", "filter", "filter-lang", "sortby"):
            params.pop(key, None)
        params.update(advanced_parameters(**{key: value(key) for key in ("ids", "cloud", "platform", "query", "filter", "sort")}))
        p = urlsplit(url)
        return urlunsplit((p.scheme,p.netloc,p.path,urlencode(params), ""))

    def _map_action(self, action):
        panel = self.query_one("#stac-map")
        if action == "toggle":
            panel.display = not panel.display
            if not panel.display:
                return
            self.call_after_refresh(self._map_action, "fit")
            return
        elif action == "draw":
            if self.aoi_drawing:
                from .geo_operations import drawn_multipolygon
                try:
                    drawn_multipolygon(self.aoi_polygons + [self.aoi_points])
                except ValueError as exc:
                    self.query_one("#stac-status", Static).update(str(exc))
                    return
                self.aoi_polygons.append(self.aoi_points)
                self.aoi_points = []
            else:
                self.aoi_points = []
            self.aoi_drawing = not self.aoi_drawing
            self.query_one("#stac-map-draw", Button).label = "Finish" if self.aoi_drawing else "Draw AOI"
        elif action == "undo":
            if self.aoi_points:
                self.aoi_points.pop()
            elif self.aoi_polygons and not self.aoi_drawing:
                self.aoi_polygons.pop()
        elif action == "clear":
            self.aoi_points.clear()
            self.aoi_polygons.clear()
        elif action in ("2d","3d"):
            self.map_mode = action.upper()
        elif action == "plus":
            self.map_percent = min(100,self.map_percent+10)
        elif action == "minus":
            self.map_percent = max(1,self.map_percent-10)
        elif action == "pitch":
            self.map_pitch = {30:45,45:55,55:70,70:30}.get(self.map_pitch,55)
        elif action == "height":
            self.map_height = {1:2,2:4,4:1}.get(self.map_height,2)
        elif action == "rotate":
            self.map_bearing = (self.map_bearing+30)%360
        elif action == "fit":
            self.map_center = [0,0]
            self.map_zoom = 1
            self.map_fit = True
            self.map_percent = 100
            box = self.map_doc.get("bbox")
            if not box:
                boxes = self.map_doc.get("extent",{}).get("spatial",{}).get("bbox",[])
                box = boxes[0] if boxes else None
            if box and len(box)==4:
                import math
                a,b,c,d = box
                self.map_center = [(a+c)/2,(b+d)/2]
                self.map_zoom = max(0,min(18,math.log2(180/max(abs(c-a),abs(d-b),0.001))))
        elif action in ("left","right","up","down"):
            step = 60/(2**self.map_zoom)
            if self.map_mode == "2D":
                try:
                    step = float(self.query_one("#stac-pan-step", Input).value)
                    if not 0 < step <= 5:
                        raise ValueError()
                except ValueError:
                    self.query_one("#stac-status", Static).update("Pan step must be greater than 0 and at most 5 degrees.")
                    return
            self.map_center[0] = (self.map_center[0]+step*({"left":-1,"right":1}.get(action,0))+180)%360-180
            self.map_center[1] = max(-85.05112878,min(85.05112878,self.map_center[1]+step*({"down":-1,"up":1}.get(action,0))))
        if action in ("draw", "undo", "clear"):
            self._paint_aoi()
            return
        if action not in ("fit", "plus", "minus", "2d", "3d", "rotate", "pitch", "height", "draw", "undo", "clear"):
            self.map_fit = False
        self.query_one("#stac-zoom-label", StacZoomSlider).sync(self.map_percent)
        if panel.display:
            self.run_worker(self._render_map(), group="stac-map", exclusive=True)

    def on_mouse_scroll_up(self, event):
        self._wheel_zoom(event, 1)

    def on_mouse_scroll_down(self, event):
        self._wheel_zoom(event, -1)

    def _map_controls_contain(self, event):
        # Never route overlay clicks, scrolls or AOI vertices to the map beneath.
        controls = (
            self.query_one("#stac-inspector"),
            self.query_one("#stac-map-controls"),
            self.query_one("#stac-search"),
            self.query_one(StacProfiles),
            self.query_one(StacDateCalendar),
        )
        return any(
            control.display and control.visible
            and control.region.contains(event.screen_x, event.screen_y)
            for control in controls
        )

    def _wheel_zoom(self, event, steps):
        if (self.map_mode != "2D" and not event.ctrl) or not self.query_one("#stac-map").display:
            return
        widget = self.query_one("#stac-map-image")
        if self._map_controls_contain(event) or self._nav_hit(event):
            return
        if not widget.region.contains(event.screen_x, event.screen_y):
            return
        event.stop()
        self._remember()
        self.map_percent = max(1, min(100, self.map_percent + 10 * steps))
        self.query_one("#stac-zoom-label", StacZoomSlider).sync(self.map_percent)
        timer = getattr(self, "_wheel_timer", None)
        if timer is not None:
            timer.stop()
        self._wheel_timer = self.set_timer(.20, self._refresh_map_view)

    def on_mouse_down(self, event):
        if event.button != 1:
            return
        popup = self.query_one(StacDateCalendar)
        if popup.display:
            if not popup.region.contains(event.screen_x, event.screen_y):
                popup.display = False
            event.stop()
            return
        if self._map_controls_contain(event):
            return
        hit = self._nav_hit(event)
        if hit:
            event.stop()
            self._nav_pressed = hit[0]
            if hit[0] == "slider":
                from .stac_nav_graphic import slider_percent
                self._remember()
                self._nav_dragging = True
                self.capture_mouse()
                self.map_percent = slider_percent(hit[1])
                self._paint_aoi()
            return
        if self.aoi_drawing:
            return
        widget = self.query_one("#stac-map-image")
        if self._map_controls_contain(event):
            return
        if not widget.region.contains(event.screen_x, event.screen_y):
            return
        self._map_drag = (event.screen_x, event.screen_y)
        self.capture_mouse()
        event.stop()

    def on_mouse_up(self, event):
        selected = getattr(self, "_nav_pressed", None)
        if selected and event.button == 1:
            self._nav_pressed = None
            event.stop()
            if selected == "slider":
                self._nav_dragging = False
                self.release_mouse()
                from .stac_nav_graphic import slider_percent
                y = self._nav_hit_slider_y(event)
                if y is not None:
                    self.map_percent = slider_percent(y)
                self.query_one("#stac-zoom-label", StacZoomSlider).sync(self.map_percent)
                self._refresh_map_view()
            elif self._nav_hit(event) and self._nav_hit(event)[0] == selected:
                self._remember()
                self._map_action(selected)
            return
        start = getattr(self, "_map_drag", None)
        if start is None or event.button != 1:
            return
        self._map_drag = None
        self.release_mouse()
        widget = self.query_one("#stac-map-image")
        dx, dy = event.screen_x-start[0], event.screen_y-start[1]
        if not (dx or dy):
            return
        self._remember()
        grid = getattr(self, "aoi_grid", None)
        if grid:
            x = max(0,min(100,round(50-100*dx/max(1,widget.region.width))))
            y = max(0,min(100,round(50-100*dy/max(1,widget.region.height))))
            point = grid[y][x]
            if point:
                self.map_center = list(point)
        else:
            step = 360 / (2**self.map_zoom)
            self.map_center = [(self.map_center[0]-dx*step/max(1,widget.region.width)+180)%360-180,
                               max(-85,min(85,self.map_center[1]+dy*step/max(1,widget.region.height)))]
        self.map_fit = False
        self._refresh_map_view()
        event.stop()

    def _paint_aoi(self):
        base = getattr(self, "_map_base_image", None)
        grid = getattr(self, "aoi_grid", None)
        if base is None:
            return
        from PIL import ImageDraw
        image = base.copy()
        for ring in (self.aoi_polygons + [self.aoi_points]) if grid else []:
            pixels = []
            for lon, lat in ring:
                def distance(entry):
                    x,y,p = entry
                    return ((p[0]-lon+180)%360-180)**2 + (p[1]-lat)**2
                candidates = ((x,y,p) for y,row in enumerate(grid) for x,p in enumerate(row) if p is not None)
                nearest = min(candidates, key=distance, default=None)
                if nearest:
                    x,y,_ = nearest
                    pixels.append((x*(image.width-1)/100,y*(image.height-1)/100))
            draw = ImageDraw.Draw(image, "RGBA")
            if len(pixels)>=3:
                draw.polygon(pixels, fill=(255,179,71,45), outline=(255,179,71,255), width=3)
            elif len(pixels)==2:
                draw.line(pixels, fill=(255,179,71,255), width=3)
            for x,y in pixels:
                draw.ellipse((x-4,y-4,x+4,y+4), fill=(255,179,71,255))
        from .stac_nav_graphic import compose as compose_navigation
        self.query_one("#stac-map-image").image = compose_navigation(
            image, self.map_percent)

    def _nav_hit(self, event):
        """Hit-test the exact compass pixels drawn over the map image."""
        widget = self.query_one("#stac-map-image")
        region = widget.region
        image = getattr(self, "_map_base_image", None)
        if (image is None or region.width <= 0 or region.height <= 0 or
                not region.contains(event.screen_x, event.screen_y)):
            return None
        from .stac_nav_graphic import hit_test
        x = (event.screen_x - region.x + .5)*image.width/region.width
        y = (event.screen_y - region.y + .5)*image.height/region.height
        action = hit_test(x,y)
        return (action, y) if action else None

    def on_mouse_move(self, event):
        if getattr(self,"_nav_dragging",False):
            hit_y = self._nav_hit_slider_y(event)
            if hit_y is not None:
                from .stac_nav_graphic import slider_percent
                self.map_percent = slider_percent(hit_y)
                self._paint_aoi()
            event.stop()

    def _nav_hit_slider_y(self, event):
        widget = self.query_one("#stac-map-image")
        image = getattr(self, "_map_base_image", None)
        if image is None or widget.region.height <= 0:
            return None
        return (event.screen_y - widget.region.y + .5)*image.height/widget.region.height

    def on_click(self, event):
        popup = self.query_one(StacDateCalendar)
        if popup.display:
            return
        if not self.aoi_drawing:
            return
        widget = self.query_one("#stac-map-image")
        region = widget.region
        if self._map_controls_contain(event) or self._nav_hit(event):
            return
        if not region.contains(event.screen_x, event.screen_y):
            return
        grid = getattr(self, "aoi_grid", None)
        if not grid:
            self.query_one("#stac-status", Static).update("AOI requires a live 2D satellite map.")
            return
        x = min(100, max(0, round(100*(event.screen_x-region.x+0.5)/region.width)))
        y = min(100, max(0, round(100*(event.screen_y-region.y+0.5)/region.height)))
        point = grid[y][x]
        if point is not None:
            self._remember()
            self.aoi_points.append(point)
            event.stop()
            self._paint_aoi()

    def on_key(self, event):
        if event.key == "escape":
            event.stop()
            self.action_cancel_workspace()
            return
        if event.key == "ctrl+z" and not isinstance(self.app.focused, (Input, TextArea)):
            event.stop()
            self.action_undo_workspace()
            return
        if not self.query_one("#stac-map").display or isinstance(self.app.focused, (Input, TextArea, DataTable)):
            return
        action = {"left":"left","right":"right","up":"up","down":"down",
                  "plus":"plus","minus":"minus","ctrl+home":"fit"}.get(event.key)
        if action:
            event.stop()
            self._remember()
            self._map_action(action)

    def on_resize(self, event):
        if self.is_mounted and self.display and self.query_one("#stac-map").display:
            timer = getattr(self, "_resize_map_timer", None)
            if timer is not None:
                timer.stop()
            self._resize_map_timer = self.set_timer(.25, self._refresh_map_view)

    def _refresh_map_view(self):
        if self.display and self.query_one("#stac-map").display:
            self.run_worker(self._render_map(), group="stac-map", exclusive=True)

    async def _render_map(self):
        widget = self.query_one("#stac-map-image")
        if not hasattr(widget,"image"):
            return
        status = self.query_one("#stac-status", Static)
        status.update("Loading map · local cache first…")
        try:
            from .stac_map import footprints, render
            frame = self.query_one("#stac-map-frame")
            w, h = frame.content_size.width, frame.content_size.height
            if w < 4 or h < 3:
                return
            ratio = 0.5
            try:
                import fcntl, termios, struct
                rows, cols, pxw, pxh = struct.unpack("HHHH", fcntl.ioctl(sys.stdout.fileno(), termios.TIOCGWINSZ, b"\x00"*8))
                if rows and cols and pxw and pxh:
                    ratio = (pxw/cols)/(pxh/rows)
            except (OSError, ValueError, ImportError):
                pass
            scale = min(16, 1200/max(1,w*ratio), 900/h)
            size = (max(1,round(w*ratio*scale)), max(1,round(h*scale)))
            source = self.map_doc
            geometry = footprints(source)
            if self._search_area_bbox is not None:
                # The selected spatial filter is geographic, not a satellite asset.
                geometry = {**geometry, "features": [*geometry["features"],
                            bbox_feature(self._search_area_bbox)]}
            layer = self._preview_layer
            texture = None
            if self.map_mode == "3D" and layer is not None:
                from .stac_preview_layer import terrain_texture
                texture = await asyncio.to_thread(terrain_texture, layer)
                texture["opacity"] = layer.get("opacity", 0.8)
            image = await asyncio.to_thread(render, geometry, self.map_mode, self.map_zoom, self.map_bearing, list(self.map_center), size, self.map_fit, self.map_percent / 100, self.map_pitch, self.map_height, [], texture)
            if self.map_doc is not source or self._preview_layer is not layer:
                return
            layer = self._preview_layer
            if (self.map_mode == "2D" and layer is not None and
                    image.info.get("camera_center") is not None):
                from .stac_preview_layer import composite_2d
                image = await asyncio.to_thread(
                    composite_2d, image, layer, image.info["camera_center"],
                    image.info["camera_zoom"], self.map_bearing, self.map_percent / 100,
                    layer.get("opacity", 0.8))
                if self.map_doc is not source or self._preview_layer is not layer:
                    return
            aspect = image.width / max(1,image.height)
            fit_w = min(w,max(1,int(h*aspect/ratio)))
            fit_h = min(h,max(1,round(fit_w*ratio/aspect)))
            # The map image always occupies the same viewport.  Re-fitting
            # geographic bounds changes the camera, never the pane geometry.
            widget.styles.width = w
            widget.styles.height = h
            if image.info.get("camera_center") is not None:
                self.map_center = image.info["camera_center"]
                self.map_zoom = image.info["camera_zoom"]
                self.map_fit = False
            self._map_base_image = image
            self.aoi_grid = image.info.get("aoi_grid")
            self._paint_aoi()
            status.update("Footprint fallback: " + image.info["render_error"] if image.info.get("render_error") else f"STAC footprints: {len(geometry['features'])} · {self.map_mode} · {self.map_percent}%")
        except Exception as exc:
            status.update("Map unavailable: " + type(exc).__name__ + ": " + str(exc)[:160])

    def _profile_selected(self, result):
        if result is not None:
            self.workers.cancel_group(self, "stac-preload")
            self.preload_running = False
            self.query_one("#stac-preload-status", Static).update("Preload: idle")
            self.auth, endpoint = result
            self.search_url = ""
            self.search_post_url = ""
            self._search_polygon = None
            self._search_area_bbox = None
            self.query_one("#stac-search-url", Input).value = ""
            self.map_doc = {}
            self.inspected = {}
            image = self.query_one("#stac-map-image")
            if hasattr(image, "image"):
                image.image = None
            self.back_stack.clear()
            self.current_url = ""
            self.document = {}
            self.rows = []
            self.next_batch_url = None
            self.selected_items.clear()
            self.selection_anchor = None
            self.selected_href = ""
            self.page_index = 0
            self._show_page()
            self.query_one("#stac-details", Static).update("Open a catalog with the selected authentication.")
            if endpoint:
                self.query_one("#stac-url", Input).value = endpoint
            self.query_one("#stac-status", Static).update("Authentication selected. Click Open.")

    def _open_entered(self) -> None:
        url = self.query_one("#stac-url", Input).value.strip()
        self.run_worker(self._navigate(url), group="stac-preload", exclusive=True)

    async def _navigate(self, url: str, *, search_body=None, item_search=False, generation=None) -> None:
        self.preload_running = True
        status = self.query_one("#stac-preload-status", Static)
        status.update("Finding satellite items..." if item_search else "Requesting results…")
        try:
            target = resolve_href(url, url)
            parts = urlsplit(target)
            params = dict(parse_qsl(parts.query))
            if search_body is None and parts.path.rstrip("/").endswith(("/items", "/search")) and "limit" not in params:
                params["limit"] = str(PAGE_SIZE)
                target = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params), ""))
            elif search_body is None and parts.path.rstrip("/").endswith("/collections") and "limit" not in params:
                params["limit"] = str(COLLECTION_PAGE_SIZE)
                target = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params), ""))
            values = search_body.get("datetime", "") if search_body else params.get("datetime", "")
            dates = values.split(",") if isinstance(values, str) else []
            if len(dates) > 1:
                if len(dates) > 31:
                    raise ValueError("Select at most 31 dates per search")
                merged = {}
                document = None
                async with httpx.AsyncClient(timeout=12.0, follow_redirects=False) as client:
                    for day in dates:
                        selected_day = date.fromisoformat(day).isoformat()
                        interval = selected_day+"T00:00:00Z/"+selected_day+"T23:59:59.999Z"
                        if search_body is not None:
                            body = {**search_body, "datetime": interval}
                            result = await fetch_stac(target, auth=self.auth, client=client,
                                                      method="POST", json_body=body)
                        else:
                            params["datetime"] = interval
                            query = urlunsplit((parts.scheme,parts.netloc,parts.path,urlencode(params),""))
                            result = await fetch_stac(query, auth=self.auth, client=client)
                        if item_search:
                            search_result_summary(result)
                        if document is None:
                            document = dict(result)
                        for item in result.get("features", []):
                            merged[(item.get("collection"),item.get("id"))] = item
                document["features"] = list(merged.values())
                document["links"] = [link for link in document.get("links", [])
                                     if isinstance(link, dict) and link.get("rel") != "next"]
            else:
                document = await fetch_stac(target, auth=self.auth, method="POST" if search_body else "GET",
                                            json_body=search_body)
            if item_search:
                summary = search_result_summary(document)
                if generation != self._search_generation:
                    return
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if item_search and generation == self._search_generation:
                self._search_progress("Search failed: " + str(exc)[:155], error=True)
            else:
                status.update("Cannot open catalog: " + type(exc).__name__)
            return
        finally:
            if not item_search or generation == self._search_generation:
                self.preload_running = False
        if item_search and generation != self._search_generation:
            return
        if self.current_url:
            self.back_stack.append((self.current_url, self.document, self.page_index, self.selected_index))
        self._show(target, document, item_search=item_search)
        if item_search:
            label = (str(summary["matched"]) + " matched" if summary["matched"] is not None
                     else str(summary["returned"]) + " returned")
            text = ("No matching satellite items. Adjust the AOI, dates, collection or filters."
                    if summary["empty"] else
                    f"{label} · {summary['returned']} loaded · footprints shown on map.")
            self._search_progress(text)
            if not summary["empty"]:
                self._set_search_overlay(False)
        else:
            status.update("Results ready")

    def _show(self, url: str, document: dict, *, item_search=False) -> None:
        self._graphic_seen_urls = {url}
        self._preview_layer = None
        if getattr(self.app, "stac_raster_open", False):
            self.app.close_raster()
        self._undo_history.clear()
        self.current_url = url
        self.document = document
        # Show a bounded set of acquired-item footprints immediately on the
        # map, without forcing a large collection download or tile refresh.
        features = document.get("features")
        self.map_doc = ({"type":"FeatureCollection","features":features[:150]}
                        if isinstance(features, list) else document)
        # Preserve a search endpoint across result pages, but not across hosts.
        if self.search_url and urlsplit(self.search_url).hostname != urlsplit(url).hostname:
            self.search_url = ""
            self.search_post_url = ""
        for link in document.get("links", []) or []:
            if not isinstance(link, dict) or link.get("rel") != "search":
                continue
            try:
                search_link = resolve_href(url, link.get("href", ""))
            except ValueError:
                continue
            method = link.get("method", "GET").upper()
            if method == "POST":
                self.search_post_url = search_link
            elif method == "GET":
                self.search_url = search_link
        advertised = self.search_url or self.search_post_url
        if advertised:
            self.query_one("#stac-search-url", Input).value = advertised
        self.rows = catalog_rows(document, url)
        self.next_batch_url = next_batch_url(document, url) if (
            isinstance(document.get("features"), list)
            or isinstance(document.get("collections"), list)
        ) else None
        self.selected_items.clear()
        self.preview_href = None
        self.selection_anchor = None
        self._sort_nearby()
        self.selected_href = url
        self.query_one("#stac-url", Input).value = url
        self.query_one("#stac-current", Static).update(
            str(document.get("title") or document.get("id") or "STAC catalog")[:90]
            + "  |  " + url[:120]
        )
        self.page_index = 0
        self._show_page(fit_footprints=not item_search)
        self._inspect(document)
        self._inspector_tab(False)
        self.query_one("#stac-inspector").display = True
        self.query_one("#stac-focus-map", Button).label = "Focus"
        self.query_one("#stac-map").display = True
        if not item_search:
            self.call_after_refresh(self._map_action, "fit")
        else:
            # Keep camera/zoom and map dimensions; only update footprints.
            self._refresh_map_view()
        self.query_one("#stac-status", Static).update(
            f"{len(self.rows)} entries loaded · {display_page_size(self.document)} per page. "
            + ("Use Next results after the last page." if self.next_batch_url
               else "No further results advertised.")
            if self.rows else "No browsable links or assets in this document."
        )

    def _apply_preview_settings(self):
        """Keep explicit asset credentials in memory only, never in the browser payload."""
        from .stac_asset_access import SOURCES, AUTH_MODES, validate_origin
        source = self.query_one("#stac-preview-source", Select).value
        mode = self.query_one("#stac-preview-auth", Select).value
        message = self.query_one("#stac-preview-result", Static)
        if source not in SOURCES or mode not in AUTH_MODES:
            message.update("Select a valid preview source and authentication method.")
            return False
        origin = ""
        secrets = {}
        if mode in ("bearer", "basic"):
            try:
                origin = validate_origin(self.query_one("#stac-preview-origin", Input).value)
            except ValueError:
                message.update("Enter the trusted asset HTTPS origin first.")
                return False
            token = self.query_one("#stac-preview-token", Input).value
            username = self.query_one("#stac-preview-user", Input).value
            password = self.query_one("#stac-preview-password", Input).value
            if (mode == "bearer" and not token) or (mode == "basic" and not password):
                message.update("Enter the chosen authentication credentials.")
                return False
            if any("\r" in v or "\n" in v for v in (token, username, password)):
                message.update("Credentials may not contain line breaks.")
                return False
            secrets = {"token": token, "username": username, "password": password}
        profile = self.query_one("#stac-preview-aws-profile", Input).value.strip()
        if "\r" in profile or "\n" in profile:
            message.update("Invalid AWS profile name.")
            return False
        self.preview_settings = {"source": source, "auth": mode, "origin": origin, "profile": profile}
        self.preview_secrets.clear()
        self.preview_secrets.update(secrets)
        self.preview_version += 1
        self._graphic_refresh()
        message.update("Preview settings applied. Open Collections / Items to view thumbnails.")
        return True

    async def preview_asset_item(self, item):
        if self.preview_settings.get("auth") != "aws":
            return item
        from .stac_asset_access import sign_declared_s3_assets
        return await asyncio.to_thread(
            sign_declared_s3_assets, item, self.preview_settings.get("profile", ""))

    async def preview_asset_headers(self, url):
        """Authorization cannot escape the configured profile or explicit origin."""
        from .stac_asset_access import explicit_headers
        mode = self.preview_settings.get("auth", "inherit")
        if mode == "inherit" and self.auth is not None:
            return await self.auth.headers(url)
        return explicit_headers(url, self.preview_settings, self.preview_secrets)

    async def _test_preview_asset(self):
        from .stac_asset_access import selected_candidates
        status = self.query_one("#stac-preview-result", Static)
        index = self.selected_index
        if index is None or index >= len(self.rows) or self.rows[index]["kind"] != "Item":
            status.update("Select a STAC Item before testing asset access.")
            return
        row = self.rows[index]
        try:
            preview_item = await self.preview_asset_item(row.get("details") or {})
        except Exception:
            status.update("AWS credential profile unavailable or signing failed.")
            return
        options = selected_candidates(preview_item, row["href"],
                                       self.preview_settings["source"])
        if not options:
            status.update("No asset matches this preview source.")
            return
        url = options[0]["assets"][0][2]
        try:
            headers = await self.preview_asset_headers(url)
            headers = {"Range": "bytes=0-0", **headers}
            async with httpx.AsyncClient(timeout=8, follow_redirects=False, trust_env=False) as client:
                async with client.stream("GET", url, headers=headers) as response:
                    code = response.status_code
            if code in (200, 206):
                status.update("Asset is reachable. HTTP " + str(code) + ".")
            elif code in (401, 403):
                status.update("Asset access denied. Check the asset origin and credentials.")
            elif code in (301,302,303,307,308):
                status.update("Asset redirects elsewhere; automatic credential forwarding is disabled.")
            else:
                status.update("Asset returned HTTP " + str(code) + ".")
        except Exception:
            status.update("Asset request failed. Check connectivity, permissions, or signed URL expiry.")

    def graphic_payload(self):
        """One-page, JSON-safe snapshot for the local Chromium surface."""
        size = display_page_size(self.document)
        start = self.page_index * size
        selected = self.selected_index
        if selected is None or selected < start or selected >= start + size:
            selected = start if start < len(self.rows) else -1
        items = []
        for i in range(start, min(start + size, len(self.rows))):
            row = self.rows[i]
            details = row.get("details") or {}
            preview_url = None
            if row["kind"] == "Item":
                for name, asset in (details.get("assets") or {}).items():
                    if not isinstance(asset, dict):
                        continue
                    roles = asset.get("roles") or []
                    if ("thumbnail" not in roles and "overview" not in roles
                            and name not in ("thumbnail", "preview")):
                        continue
                    try:
                        preview_url = resolve_href(row["href"], asset.get("href", ""))
                        break
                    except ValueError:
                        continue
            # Only transfer the full STAC JSON for the focused row. Sending
            # 50 complete geometries and asset dictionaries on every click is
            # expensive and unnecessary for the thumbnail list.
            if i == selected:
                view_details = details
            else:
                props = details.get("properties") or {}
                view_details = {
                    "collection": details.get("collection"),
                    "properties": {k: props[k] for k in (
                        "datetime", "start_datetime", "platform", "eo:cloud_cover")
                        if k in props},
                }
            items.append({
                "index": i, "id": str(details.get("id") or row["title"]),
                "href": row["href"], "kind": row["kind"],
                "details": view_details, "thumbnail": preview_url,
            })
        total = max(1, (len(self.rows) + size - 1) // size)
        return {
            "items": items, "page": self.page_index + 1,
            "pages": total, "more": bool(self.next_batch_url),
            "selected": selected, "checked": list(self.selected_items),
            "title": str(self.document.get("title") or self.document.get("id") or
                         self.document.get("collection") or "STAC Explorer")[:90],
            "subtitle": str(self.current_url.split("?")[0])[:100],
            "notice": "Loading results..." if self.preload_running else "",
            "layerActive": bool(self._preview_layer),
            "layerLoading": self._preview_layer_loading,
            "previewVersion": self.preview_version,
        }

    def _graphic_refresh(self):
        view = next(iter(self.query(StacGraphicInspector)), None)
        if view is None or not view.is_mounted:
            return
        if view.page is None:
            if self.rows and self.query_one("#stac-list-panel").display:
                view.ensure_started()
        else:
            # One pending snapshot, consumed by the capture loop. Avoid spawning
            # competing Playwright page.evaluate workers on every highlighted row.
            view.queue_payload(self.graphic_payload())

    async def _graphic_page(self, number):
        """Follow real STAC next links; cache visited pages in the current list."""
        size = display_page_size(self.document)
        page = max(1, int(number))
        # Avoid an unbounded chain of remote HTTP requests after an accidental jump.
        if page > max(1, (len(self.rows) + size - 1) // size) + 20:
            self.query_one("#stac-status", Static).update(
                "Page jump limited to 20 new pages at a time; repeat to continue.")
            return
        if self.preload_running:
            return
        self.preload_running = True
        source_document = self.document
        self._graphic_refresh()
        try:
            while page * size > len(self.rows) and self.next_batch_url:
                if not self.is_mounted or self.document is not source_document:
                    return
                url = self.next_batch_url
                if url in self._graphic_seen_urls:
                    self.next_batch_url = None
                    break
                document = await fetch_stac(url, auth=self.auth)
                if not self.is_mounted or self.document is not source_document:
                    return
                self._graphic_seen_urls.add(url)
                fresh = catalog_rows(document, url)
                if not fresh:
                    self.next_batch_url = None
                    break
                self.rows.extend(fresh)
                self.next_batch_url = next_batch_url(document, url)
                self.query_one("#stac-status", Static).update(
                    f"{len(self.rows)} items loaded; loading requested page {page}...")
        except (ValueError, httpx.HTTPError) as exc:
            self.query_one("#stac-status", Static).update(
                "STAC pagination failed: " + type(exc).__name__)
        finally:
            self.preload_running = False
        if not self.is_mounted or self.document is not source_document:
            return
        self.page_index = min(page-1, max(0, (len(self.rows)-1)//size))
        self._show_page()
        i = self.page_index * size
        if i < len(self.rows):
            self.selected_index = i
            self.selected_href = self.rows[i]["href"]
            self._inspect(self.rows[i]["details"])
        self._graphic_refresh()

    async def _specific_asset_layer(self, row, asset_name, palette, opacity):
        """Read only one declared item asset; credentials never reach Chromium."""
        from .stac_preview_layer import prepare_layer
        from .stac_thumbnails import _asset, _is_cog

        document = await self.preview_asset_item(row.get("details") or {})
        entry = _asset(document, asset_name, row["href"])
        if entry is None or not _is_cog(entry[1], entry[2]):
            return None
        headers = await self.preview_asset_headers(entry[2])
        scoped = {entry[2]: headers} if headers else {}
        return await asyncio.to_thread(
            prepare_layer, document, row["href"], 384, "cog", scoped,
            asset_name, palette, opacity)

    async def _graphic_asset_action(self, payload):
        """Preview or map-render the exact selected GeoTIFF asset."""
        import base64

        kind = payload.get("type")
        index = payload.get("index")
        asset = payload.get("asset")
        palette = payload.get("palette", "gray")
        opacity = payload.get("opacity", .8)
        if (type(index) is not int or index < 0 or index >= len(self.rows)
                or self.rows[index]["kind"] != "Item"
                or not isinstance(asset, str)
                or asset not in (self.rows[index].get("details") or {}).get("assets", {})
                or palette not in ("gray", "red", "viridis", "terrain")
                or type(opacity) not in (int, float)
                or not 0 <= opacity <= 1):
            return
        if self._preview_layer_loading:
            return

        row = self.rows[index]
        source = self.document
        self._preview_layer_loading = True
        self._graphic_refresh()
        layer = None
        try:
            layer = await self._specific_asset_layer(row, asset, palette, opacity)
            if source is not self.document or not self.is_mounted:
                return
            if layer is None:
                self.query_one("#stac-status", Static).update(
                    "Selected asset is not an accessible, georeferenced GeoTIFF overview.")
            elif kind == "asset-layer":
                self._preview_layer = layer
                self.selected_index = index
                self._zoom_selection(include_preview=True, preview_row=row)
                self.query_one("#stac-status", Static).update(
                    "Map layer: " + asset + " · " + palette + " · " +
                    str(round(opacity * 100)) + "% opacity")
            else:
                view = next(iter(self.query(StacGraphicInspector)), None)
                if view and view.page is not None:
                    preview = ("data:image/png;base64," +
                               base64.b64encode(layer["png"]).decode("ascii"))
                    await view.page.evaluate(
                        "([name,png])=>window.stacShowAssetPreview(name,png,null)",
                        [asset, preview])
        except Exception:
            self.query_one("#stac-status", Static).update(
                "Asset preview failed. Verify the selected COG and asset authentication.")
        finally:
            self._preview_layer_loading = False
            self._graphic_refresh()

    async def graphic_action(self, payload):
        """Dispatch graphical mouse actions to the original STAC state machine."""
        kind = payload.get("type")
        if kind in ("asset-preview", "asset-layer"):
            await self._graphic_asset_action(payload)
            return
        if kind == "page":
            try:
                page = int(payload.get("page"))
            except (TypeError, ValueError):
                return
            if page < 1:
                return
            await self._graphic_page(page)
            return
        if kind == "back":
            self.action_back()
            self._graphic_refresh()
            return
        if kind == "fit":
            self._zoom_selection(include_preview=True,
                                 preview_row=self.rows[self.selected_index]
                                 if self.selected_index is not None and
                                 self.selected_index < len(self.rows) else None)
            return
        if kind == "select-all":
            self._remember()
            self._select_page_items()
            self._update_selection_marks()
            self._zoom_selection()
            return
        if kind in ("clear", "deselect-all"):
            self._remember()
            self.selected_items.clear()
            self.selection_anchor = None
            self._update_selection_marks()
            self._zoom_selection(clear=True)
            self._graphic_refresh()
            return
        if kind == "sort":
            self._sort_nearby()
            self.page_index = 0
            self._show_page()
            return
        if kind == "layer" and self._preview_layer is not None:
            self._preview_layer = None
            self._graphic_refresh()
            self._refresh_map_view()
            return
        index = payload.get("index", self.selected_index)
        if kind == "open" and index is None:
            index = self.page_index * display_page_size(self.document)
        if index is None or not isinstance(index, int) or not (0 <= index < len(self.rows)):
            return
        row = self.rows[index]
        if kind == "layer" and row["kind"] == "Item":
            if self._preview_layer_loading:
                return
            self._preview_layer_loading = True
            self._graphic_refresh()
            current_document = self.document
            try:
                from .stac_preview_layer import prepare_layer
                from .stac_asset_access import selected_candidates
                details = await self.preview_asset_item(row.get("details") or {})
                source = self.preview_settings["source"]
                options = selected_candidates(details, row["href"], source)
                authorized = {}
                for option in options[:12]:
                    for _, _, url in option["assets"]:
                        if url not in authorized:
                            secret_headers = await self.preview_asset_headers(url)
                            if secret_headers:
                                authorized[url] = secret_headers
                layer = await asyncio.to_thread(
                    prepare_layer, details, row["href"], 384, source, authorized)
                if current_document is not self.document or not self.is_mounted:
                    return
                if layer is None:
                    self.query_one("#stac-status", Static).update(
                        "No georeferenced COG matched this source or access method; check Preview settings.")
                else:
                    self._preview_layer = layer
                    self._zoom_selection(include_preview=True, preview_row=row)
                    self.query_one("#stac-status", Static).update(
                        "Georeferenced imagery layer enabled: " + layer["source_name"])
            finally:
                self._preview_layer_loading = False
                self._graphic_refresh()
            return
        if kind == "open":
            self._open_row(row)
        elif kind == "navigate":
            if row.get("navigate"):
                self._open_row(row)
        elif kind == "highlight":
            self.selected_index = index
            self.selected_href = row["href"]
            self._inspect(row["details"])
            if row["kind"] == "Item":
                self._zoom_selection(include_preview=True, preview_row=row)
            elif row.get("navigate"):
                # Catalogs/collections are navigational; do not treat them
                # as selectable satellite imagery footprints.
                self._open_row(row)
        elif kind == "toggle" and row["kind"] == "Item":
            self.selected_index = index
            self._activate_row(row)
        self._graphic_refresh()

    def _show_page(self, *, fit_footprints=True):
        self._table_generation = getattr(self, "_table_generation", 0) + 1
        self.selected_index = None
        self.selected_href = self.current_url
        page_size = display_page_size(self.document)
        column_rows = page_size
        start = self.page_index * page_size
        for offset, name in ((0, "stac-table"),):
            table = self.query_one("#"+name, DataTable)
            with table.prevent(DataTable.RowHighlighted):
                table.clear()
            for index in range(start+offset, min(start+offset+column_rows, len(self.rows))):
                row = self.rows[index]
                details = row["details"]
                label = details.get("id") or row["title"]
                if row["kind"] in ("Catalog", "Collection", "Item") and label in ("child", "collection", "item"):
                    label = urlsplit(row["href"]).path.rstrip("/").split("/")[-1]
                prefix = "✓ " if row["href"] in self.selected_items else "  "
                with table.prevent(DataTable.RowHighlighted):
                    table.add_row(prefix + str(label), key=str(index))
        pages = max(1, (len(self.rows)+page_size-1)//page_size)
        self.query_one("#stac-page-label", Static).update(
            f"Page {self.page_index+1}/{pages} · {len(self.rows)} loaded"
        )
        self.query_one("#stac-list-back", Button).disabled = not self.back_stack
        self.query_one("#stac-page-prev", Button).disabled = self.page_index == 0
        next_button = self.query_one("#stac-page-next", Button)
        next_button.disabled = self.page_index+1 >= pages and not self.next_batch_url
        next_button.label = "Next results" if self.page_index+1 >= pages and self.next_batch_url else "Next"
        # A new results page starts with its Item footprints selected.  The
        # map document and fit are updated once per page, not per row.
        self._select_page_items()
        self._update_selection_marks()
        if self.selected_items:
            if fit_footprints:
                self._zoom_selection()
            else:
                # Search results retain the user\'s chosen AOI camera while
                # showing only the selected page, with original item metadata.
                self.map_doc = {"type": "FeatureCollection", "features": [
                    row.get("inline") or row["details"]
                    for row in self.rows[start:start + page_size]
                    if row["kind"] == "Item"
                ]}
                self._refresh_map_view()
        self._graphic_refresh()

    def _select_page_items(self):
        """Select only Item rows visible on the current result page."""
        size = display_page_size(self.document)
        start = self.page_index * size
        self.selected_items = {
            row["href"] for row in self.rows[start:start + size]
            if row["kind"] == "Item"
        }
        self.selection_anchor = None

    def _update_selection_marks(self):
        # Updating cells in place preserves the cursor and avoids synthetic
        # highlight events caused by clearing and recreating the tables.
        page_size = display_page_size(self.document)
        start = self.page_index * page_size
        for offset, name in ((0, "stac-table"),):
            table = self.query_one("#" + name, DataTable)
            for local in range(table.row_count):
                index = start + offset + local
                if index >= len(self.rows):
                    break
                row = self.rows[index]
                label = row["details"].get("id") or row["title"]
                prefix = "✓ " if row["href"] in self.selected_items else "  "
                table.update_cell_at(Coordinate(local, 0), prefix + str(label))
        self._graphic_refresh()

    def _selected(self, event) -> dict | None:
        if event.data_table.id not in ("stac-table", "stac-table-right"):
            return None
        index = event.row_key.value
        if index is None or not str(index).isdigit():
            return None
        position = int(index)
        if position < len(self.rows):
            self.selected_index = position
            return self.rows[position]
        return None

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        row = self._selected(event)
        if row is not None:
            self.selected_href = row["href"]
            self._inspect(row["details"])
            self._graphic_refresh()
            # Focusing a row updates only its inspector.  Scrolling through
            # rows must never repeatedly refit or repaint the map.

    def _sort_nearby(self):
        from .stac_map import footprints, coordinates
        lon, lat = self.map_center
        def distance(row):
            if row["kind"] != "Item":
                return (1, 0)
            pts = coordinates(footprints(row.get("inline") or row["details"]))
            if not pts:
                return (0, float("inf"))
            # Minimum great-circle distance to footprint vertices.
            def angular(p):
                x,y = map(math.radians,p[:2])
                a,b = math.radians(lon),math.radians(lat)
                return math.sin((y-b)/2)**2 + math.cos(b)*math.cos(y)*math.sin((x-a)/2)**2
            return (0, min(angular(p) for p in pts))
        self.rows.sort(key=distance)
        self.selection_anchor = None

    def _zoom_selection(self, include_preview=False, preview_row=None, clear=False):
        from .stac_map import footprints, coordinates
        rows = [row for row in self.rows
                if row["kind"] == "Item" and row["href"] in self.selected_items]
        if include_preview and preview_row is not None:
            if not any(row["href"] == preview_row["href"] for row in rows):
                rows.append(preview_row)
        features = []
        for row in rows:
            features.extend(footprints(row.get("inline") or row["details"])["features"])
        target = {"type": "FeatureCollection", "features": features}
        if not coordinates(footprints(target)):
            if clear:
                self.map_doc = target
                self._map_action("refresh")
            else:
                self.query_one("#stac-status", Static).update("No geometry for highlighted item; previous map retained.")
            return False
        self.map_doc = target
        self.query_one("#stac-map").display = True
        self._map_action("fit")
        return True

    def _zoom_row(self, row, quiet=False):
        from .stac_map import footprints, coordinates
        target = (row.get("inline") or row["details"]) if row else self.document
        if not coordinates(footprints(target)):
            if not quiet:
                self.query_one("#stac-status", Static).update("No loaded footprint. Open the selected item or collection first.")
            return False
        self.map_doc = target
        self.query_one("#stac-map").display = True
        self._map_action("fit")
        return True

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        row = self._selected(event)
        if row is not None:
            self._activate_row(row, getattr(event, "stac_ctrl", False), getattr(event, "stac_shift", False))

    def _activate_row(self, row, ctrl=False, shift=False):
        if self.preload_running and not self.rows:
            return
        self.selected_href = row["href"]
        self._inspect(row["details"])
        if row["kind"] == "Item":
            self._remember()
            index = self.selected_index
            if shift and self.selection_anchor is not None and index is not None:
                lo, hi = sorted((self.selection_anchor, index))
                self.selected_items.update(r["href"] for r in self.rows[lo:hi+1] if r["kind"] == "Item")
            else:
                if row["href"] in self.selected_items:
                    self.selected_items.remove(row["href"])
                else:
                    self.selected_items.add(row["href"])
                self.selection_anchor = index
            self.preview_href = None
            self._update_selection_marks()
            self.selected_index = index
            self.selected_href = row["href"]
            self._zoom_selection(clear=not self.selected_items)
        elif row["kind"] == "Asset" and self._is_raster_asset(row):
            self.run_worker(self._open_geokit(row), group="stac-geokit", exclusive=True)
        else:
            self._open_row(row)

    @staticmethod
    def _is_raster_asset(row):
        media = str(row.get("details", {}).get("type", "")).lower()
        return (urlsplit(row["href"]).path.lower().endswith((".tif", ".tiff", ".geotiff"))
                or "geotiff" in media or "image/tiff" in media)

    def _open_row(self, row):
        if row.get("inline") is not None:
            if self.preload_running:
                self.workers.cancel_group(self, "stac-preload")
                self.preload_running = False
            self.back_stack.append((self.current_url, self.document, self.page_index, self.selected_index))
            self._show(row["href"], row["inline"])
        elif row is not None and row["navigate"]:
            self.run_worker(self._navigate(row["href"]), group="stac-preload", exclusive=True)
        elif row is not None:
            self._inspect(row["details"])
            self._inspector_tab(True)
            self.query_one("#stac-status", Static).update("Asset URL selected. Use Copy URL to reuse it.")
