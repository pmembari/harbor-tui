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
from collections import OrderedDict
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
from .chromium_controls import ChromiumControlStrip
from .stac_graphic import StacGraphicInspector
from .stac_spatial_search import (bbox_feature, bbox_string, date_filter,
                                  geocode_place, grid_bbox, validate_bbox, zoom_for_bbox,
                                  calendar_date_bounds, parse_calendar_dates,
                                  normalize_search_datetime, search_result_summary)
from .stac.catalog import (DEFAULT_CATALOG, MAX_BYTES, MAX_ROWS, BATCH_SIZE, PAGE_SIZE,
                           COLUMN_ROWS, COLLECTION_PAGE_SIZE, REQUEST_PAGE_SIZE, display_page_size,
                           resolve_href, fetch_stac, fetch_batch, _fetch_batch,
                           _self_url, asset_href, next_batch_url, catalog_rows, summary)

from .stac.tooltips import STAC_TOOLTIPS, STAC_PREREQUISITES, STAC_NEXT_STEPS, stac_tooltip
from .stac.profiles import StacProfiles
from .stac.calendar import StacDateCalendar
from .stac.controls import StacMapMenus, StacEntryTable, StacZoomSlider
from .stac.search_controller import StacSearchController
from .stac.map_controller import StacMapController
from .stac.preview_controller import StacPreviewController
from .stac.results_controller import StacResultsController

from .stac import catalog as _catalog_module

async def fetch_batch(url, auth=None, limit=BATCH_SIZE, on_progress=None):
    """Preserve patchable legacy fetch_stac during progressive pagination."""
    return await _catalog_module.fetch_batch(
        url, auth=auth, limit=limit, on_progress=on_progress, fetcher=fetch_stac)


class StacMapFrame(Vertical):
    """Report split-pane changes even when the outer browser stays the same size."""
    def __init__(self, browser, **kwargs):
        super().__init__(**kwargs)
        self.browser = browser

    def on_resize(self, event):
        if self.browser.is_mounted:
            self.browser.on_resize(event)


class StacBrowser(StacSearchController, StacMapController, StacPreviewController, StacResultsController, Vertical):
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
    #stac-body { height: 1fr; min-height: 5; layers: base; }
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
    #stac-left { layer: base; width: 1fr; height: 1fr; }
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
    #stac-map-controls { layer: menus; position: absolute; offset: 0 0;
        width: 8; max-width: 100%; height: auto; max-height: 100%; align: left top;
        background: transparent; padding: 0; }
    #stac-menu-rail { width: 8; height: auto; background: transparent; }
    #stac-menu-rail Button { width: 8; min-width: 8; height: 3; min-height: 3;
        margin: 0; padding: 0; text-overflow: ellipsis; border: round #405360; background: #202a34; color: #5eead4; }
    #stac-menu-rail Button.active, #stac-menu-rail Button:hover { background: #164e63; }
    #stac-map-controls .stac-flyout { width: 1fr; min-width: 7; height: auto;
        max-height: 18; background: #171d25; border: round #405360; display: none; }
    #stac-map-controls .stac-flyout Button { width: 100%; height: 3; min-height: 3;
        min-width: 9; border: none; background: #202a34; color: #e9f1f5; padding: 0 1; text-overflow: ellipsis; }
    #stac-map-controls .stac-flyout Button:hover, #stac-map-controls .stac-flyout Button:focus {
        background: #164e63; color: #5eead4; }
    #stac-zoom-label { background: transparent; width: 100%; height: 5; content-align: center middle; text-align: center; }
    #stac-profile-panel { height: 1fr; }
    StacProfiles { height: auto; max-height: 72%; }
    #stac-inspector { layer: base; width: 48%; min-width: 32; height: 100%; margin: 0 1 0 0; border: round #526575; background: #202a34; padding: 0 1; }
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
    #stac-preview-panel Button { min-width: 9; width: 1fr; height: 3; min-height: 3; }
    #stac-layer-buttons-a, #stac-layer-buttons-b { height: 3; min-height: 3; }
    #stac-layer-status { height: auto; }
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
        self._page_lock = asyncio.Lock()
        self._catalog_client = None
        self._document_cache = OrderedDict()
        self._inspection_rendered = None
        self._page_prefetching = False
        self._batch_loading = False
        self._batch_revision = 0
        self._batch_notice = ""
        self._list_previews = False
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
        self._preview_layers = []
        self._layer_cache = OrderedDict()
        self._layer_serial = 0
        self._basemap_position = "below"
        self._basemap_opacity = 1.0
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
                    yield Input(value=str(REQUEST_PAGE_SIZE), id="stac-limit")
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
                with Vertical(id="stac-inspector"):
                    yield Static("STAC browser", id="stac-foreground-title")
                    with Horizontal(id="stac-inspector-tabs"):
                        yield ChromiumControlStrip(self, group="auto", id="stac-inspector-tabs-icons", classes="chromium-auto-row")
                        yield Button("Collections / Items", id="stac-list-tab", variant="primary")
                        yield Button("Information", id="stac-info-tab")
                        yield Button("AOI / WKT", id="stac-aoi-tab")
                        yield Button("Layers / Preview", id="stac-preview-tab")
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
                        yield Static("Map layers · bottom to top", classes="preview-label")
                        yield Select([("No band layers", "none")], value="none", id="stac-layer-choice", allow_blank=False)
                        with Horizontal(id="stac-layer-buttons-a", classes="chromium-auto-row"):
                            yield Button("Raise", id="stac-layer-raise")
                            yield Button("Lower", id="stac-layer-lower")
                        with Horizontal(id="stac-layer-buttons-b", classes="chromium-auto-row"):
                            yield Button("Show / Hide", id="stac-layer-toggle")
                            yield Button("Remove", id="stac-layer-remove")
                        yield Input(value="80", placeholder="Band opacity (%)", id="stac-layer-opacity")
                        yield Button("Apply band opacity", id="stac-layer-apply")
                        yield Static("OSM basemap position", classes="preview-label")
                        yield Select([("Below bands", "below"), ("Above bands", "above"), ("Hidden", "hidden")],
                                     value="below", id="stac-basemap-position", allow_blank=False)
                        yield Input(value="100", placeholder="Basemap opacity (%)", id="stac-basemap-opacity")
                        yield Button("Apply basemap", id="stac-layer-basemap")
                        yield Static("Open a COG asset in the item inspector and choose Add band to map. Maximum six layers.", id="stac-layer-status")
                        yield Static("STAC asset preview", classes="preview-label")
                        yield Static("Choose how imagery thumbnails are read. Only declared STAC assets are used.")
                        yield Select([
                            ("Automatic (fast declared images; COG on demand)", "auto"),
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

                with Vertical(id="stac-left"):
                    with Vertical(id="stac-map"):
                        with StacMapFrame(self, id="stac-map-frame"):
                            from .aws.app import TGPImage, SixelImage, native_backend
                            backend = native_backend()
                            image_type = TGPImage if backend == "kitty" else SixelImage if backend == "sixel" else None
                            if image_type is not None:
                                yield image_type(id="stac-map-image")
                            else:
                                yield Static("Map requires Kitty or Sixel.", id="stac-map-image")
                            with StacMapMenus(id="stac-map-controls"):
                                with Vertical(id="stac-menu-rail"):
                                    for key, icon, label in StacMapMenus.GROUPS:
                                        trigger = Button(icon + " ›", id="stac-trigger-" + key)
                                        trigger.tooltip = label
                                        yield trigger
                                with VerticalScroll(id="stac-menu-view", classes="stac-flyout"):
                                    for label, key in [("2D map","2d"),("3D globe","3d"),("Rotate","rotate"),("Pitch","pitch"),("Height","height")]:
                                        yield Button(label, id="stac-map-"+key)
                                with VerticalScroll(id="stac-menu-aoi", classes="stac-flyout"):
                                    for label,key in [("Draw AOI","draw"),("Undo drawing","undo"),("Clear drawing","clear")]:
                                        yield Button(label,id="stac-map-"+key)
                                    yield Button("AOI / WKT", id="stac-menu-aoi-panel")
                                with VerticalScroll(id="stac-menu-items", classes="stac-flyout"):
                                    yield Button("Browse items", id="stac-menu-browse")
                                    yield Button("Item details", id="stac-menu-details")
                                    yield Button("Fit selected", id="stac-menu-fit")
                                    yield Button("Clear selection", id="stac-menu-clear")
                                with VerticalScroll(id="stac-menu-tools", classes="stac-flyout"):
                                    yield Button("Layers / Preview", id="stac-menu-layers")
                                    yield Button("GeoKit", id="stac-menu-geokit")
                                    yield Button("History", id="stac-menu-history")
                                    yield Button("Copy diagnostics", id="stac-menu-copy")
                            # Navigation is drawn directly onto map pixels, rather
                            # than using clipped image widgets over the map.
                            with Vertical(id="stac-navigation-legacy"):
                                yield Input(value="5", id="stac-pan-step", type="number")
                                yield StacZoomSlider(id="stac-zoom-label")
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
        if info:
            self._render_inspection(self.inspected)
        if not (info or aoi or preview):
            self._graphic_refresh()

    def action_close(self) -> None:
        self.workers.cancel_group(self, "stac-page-navigation")
        self.workers.cancel_group(self, "stac-page-preload")
        self.workers.cancel_group(self, "stac-preload")
        self.preload_running = False
        self.query_one("#stac-preload-status", Static).update("Preload: idle")
        self.app.switch_platform("aws")

    def action_back(self) -> None:
        if not self.back_stack:
            return
        self.workers.cancel_group(self, "stac-page-navigation")
        self.workers.cancel_group(self, "stac-page-preload")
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
            if not self._graphic_list_active():
                table.move_cursor(row=offset % column_rows)
            self.selected_index = selected
            self.selected_href = self.rows[selected]["href"]
            self._inspect(self.rows[selected]["details"])
            self._graphic_refresh()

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

    def _remember(self, selection_only=False):
        if selection_only:
            state = ({"selected_items": set(self.selected_items),
                      "selection_anchor": self.selection_anchor}, {}, {}, {}, self.page_index)
            self._undo_history.append(state)
            del self._undo_history[:-50]
            return
        state = (
            {k: getattr(self,k) if k == "map_doc" else deepcopy(getattr(self, k)) for k in self._undo_fields},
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
        if not panels:
            if page != self.page_index:
                self.page_index = page
                self._show_page(fit_footprints=False)
            for k, v in fields.items():
                setattr(self, k, v)
            self._update_selection_marks(selection_only=True)
            self._zoom_selection(clear=True, fit=False)
            return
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
        elif self.preload_running or self._batch_loading:
            self.workers.cancel_group(self, "stac-page-navigation")
            self.workers.cancel_group(self, "stac-page-preload")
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
        if control and control.startswith("stac-layer-"):
            self._layer_control(control)
            return
        if control == "stac-menu-layers":
            self.query_one("#stac-inspector").display = True
            self._inspector_tab(False, preview=True)
            return
        if control == "stac-inspector-close":
            self.query_one("#stac-inspector").display = False
            self.query_one("#stac-focus-map", Button).label = "Restore"
            return
        if control in ("stac-menu-browse", "stac-menu-details", "stac-menu-aoi-panel"):
            self.query_one("#stac-inspector").display = True
            self.query_one("#stac-focus-map", Button).label = "Focus"
            self._inspector_tab(control == "stac-menu-details", aoi=control == "stac-menu-aoi-panel")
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
                self.run_worker(self.graphic_action({"type":"layer","index":self.selected_index,"add":True}), group="stac-preview-map", exclusive=True)
        elif control and control.startswith("stac-aoi-"):
            self._aoi_operation(control)
        elif control == "stac-sort-nearby":
            self._sort_nearby()
            self.page_index = 0
            self._show_page()
        elif control == "stac-select-page":
            self._select_page_items()
            self._update_selection_marks(selection_only=True)
            self._zoom_selection(fit=False)
        elif control in ("stac-clear-selection", "stac-deselect-all"):
            self.selected_items.clear()
            self.preview_href = None
            self.selection_anchor = None
            self._update_selection_marks(selection_only=True)
            self._zoom_selection(clear=True, fit=False)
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
                self.run_worker(self._load_next_batch(),
                                group="stac-page-navigation", exclusive=False)
                return
            self._show_page(fit_footprints=False, preserve_selection=True)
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
            from .shared.runtime_logs import record_exception
            message = record_exception("STAC", "Opening raster asset in GeoKit", exc)
            self.query_one("#stac-status", Static).update("GeoKit asset open failed: " + message[:160])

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
        budget = 1200
        def add(parent, key, value, path=()):
            nonlocal budget
            if budget <= 0:
                return
            budget -= 1
            current = path + (str(key),)
            if isinstance(value, (dict, list)):
                node = parent.add(Text(f"{key} ({len(value)})"), data=str(key), expand=current in state or (not path and key == "Overview"))
                entries = value.items() if isinstance(value, dict) else enumerate(value)
                for k, v in entries:
                    if budget <= 0:
                        node.add_leaf(Text("More metadata in Copy JSON"))
                        break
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
        if self.query_one("#stac-info-panel").display:
            self._render_inspection(document)

    def _render_inspection(self, document):
        if self._inspection_rendered is document:
            return
        self._inspection_rendered = document
        # Never construct a Tree widget for thousands of complete STAC items.
        # Full JSON is still available through Copy JSON; select a row for detail.
        display = dict(document)
        for key in ("features","collections"):
            if isinstance(display.get(key),list):
                display[key] = f"{len(display[key])} loaded · select a row for metadata"
        document = display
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

    def _profile_selected(self, result):
        if result is not None:
            self.workers.cancel_group(self, "stac-page-preload")
            self.workers.cancel_group(self, "stac-page-navigation")
            self._document_cache.clear()
            self._batch_revision += 1
            self._batch_loading = False
            self._batch_notice = ""
            self._reset_layers()
            self.preview_version += 1
            old_client, self._catalog_client = self._catalog_client, None
            if old_client is not None:
                self.run_worker(old_client.aclose(),group="stac-client-close",exit_on_error=False)
            self._inspection_rendered = None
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
        self._document_cache.clear()
        self.run_worker(self._navigate(url, fresh=True), group="stac-preload", exclusive=True)

    def _client(self):
        if self._catalog_client is None:
            self._catalog_client = httpx.AsyncClient(timeout=12.0, follow_redirects=False)
        return self._catalog_client

    async def _read_document(self, url, *, body=None, fresh=False):
        import time
        auth = self.auth
        if body is None and not fresh:
            cached = self._document_cache.get(url)
            if cached is not None and time.monotonic()-cached[0] < 120:
                self._document_cache.move_to_end(url)
                return {**cached[1], **{k: list(cached[1][k]) for k in ("features","collections","links") if isinstance(cached[1].get(k), list)}}
        document = await fetch_stac(url, auth=auth, client=self._client(),
                                    method="POST" if body is not None else "GET", json_body=body)
        if auth is self.auth and body is None and all(len(document[k]) <= BATCH_SIZE for k in ("features", "collections") if isinstance(document.get(k), list)):
            self._document_cache[url] = (time.monotonic(), {**document, **{k: list(document[k]) for k in ("features","collections","links") if isinstance(document.get(k), list)}})
            self._document_cache.move_to_end(url)
            while len(self._document_cache) > 8:
                self._document_cache.popitem(last=False)
        return document

    async def on_unmount(self):
        self.workers.cancel_group(self, "stac-page-preload")
        self.workers.cancel_group(self, "stac-page-navigation")
        self.workers.cancel_group(self, "stac-preload")
        self._document_cache.clear()
        from .stac_map import release
        try:
            await asyncio.to_thread(release)
        except (RuntimeError, TimeoutError):
            pass
        if self._catalog_client is not None:
            await self._catalog_client.aclose()

    async def _navigate(self, url: str, *, search_body=None, item_search=False, generation=None, fresh=False) -> None:
        self.workers.cancel_group(self, "stac-page-preload")
        self.workers.cancel_group(self, "stac-page-navigation")
        self.preload_running = True
        status = self.query_one("#stac-preload-status", Static)
        status.update("Finding satellite items..." if item_search else "Requesting results…")
        try:
            target = resolve_href(url, url)
            parts = urlsplit(target)
            params = dict(parse_qsl(parts.query))
            if search_body is None and parts.path.rstrip("/").endswith(("/items", "/search")) and "limit" not in params:
                params["limit"] = str(REQUEST_PAGE_SIZE)
                target = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params), ""))
            elif search_body is None and parts.path.rstrip("/").endswith("/collections") and "limit" not in params:
                params["limit"] = str(REQUEST_PAGE_SIZE)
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
                try:
                    document = await self._read_document(target, body=search_body, fresh=fresh or item_search)
                except httpx.HTTPStatusError as exc:
                    # Older servers may reject large requested page sizes rather than cap them.
                    if exc.response.status_code not in (400,422) or (
                            search_body is None and params.get("limit") != str(REQUEST_PAGE_SIZE)) or (
                            search_body is not None and search_body.get("limit") != REQUEST_PAGE_SIZE):
                        raise
                    if search_body is not None:
                        search_body = {**search_body,"limit":PAGE_SIZE}
                    else:
                        params["limit"] = str(COLLECTION_PAGE_SIZE if parts.path.rstrip("/").endswith("/collections") else PAGE_SIZE)
                        target = urlunsplit((parts.scheme,parts.netloc,parts.path,urlencode(params),""))
                    document = await self._read_document(target, body=search_body, fresh=True)
            def progress(count, expected):
                status.update(f"Loading metadata and asset trees · {count}/{expected}")
            document, prepared_rows, continuation, batch_error = await _catalog_module.stage_listing_batch(
                document, target, self._read_document, on_progress=progress)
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
        self._show(target, document, item_search=item_search, prepared_rows=prepared_rows)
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
            status.update(f"{len(self.rows)} records and trees cached")
        if batch_error:
            status.update(f"{len(self.rows)} cached · continuation paused ({batch_error}); use Load next batch")

    def _show(self, url: str, document: dict, *, item_search=False, prepared_rows=None) -> None:
        self.workers.cancel_group(self, "stac-page-preload")
        self._page_prefetching = False
        self._batch_loading = False
        self._batch_revision += 1
        self._batch_notice = ""
        self._graphic_seen_urls = {url}
        self._reset_layers()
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
        listing_size = max([BATCH_SIZE]+[len(document[k]) for k in ("features","collections") if isinstance(document.get(k),list)])
        self.rows = prepared_rows if prepared_rows is not None else catalog_rows(document, url, limit=listing_size)
        self.next_batch_url = next_batch_url(document, url) if (
            isinstance(document.get("features"), list)
            or isinstance(document.get("collections"), list)
        ) else None
        self.selected_items.clear()
        self.preview_href = None
        self.selection_anchor = None
        self.selected_href = url
        self.query_one("#stac-url", Input).value = url
        self.query_one("#stac-current", Static).update(
            str(document.get("title") or document.get("id") or "STAC catalog")[:90]
            + "  |  " + url[:120]
        )
        self.page_index = 0
        self.query_one("#stac-info-panel").display = False
        self._show_page(fit_footprints=not item_search)
        if not self.rows:
            self._inspect(document)
        self._inspector_tab(False)
        self.query_one("#stac-inspector").display = True
        self.query_one("#stac-focus-map", Button).label = "Focus"
        self.query_one("#stac-map").display = True
        if not self.selected_items:
            if item_search:
                self._refresh_map_view()
            else:
                self.call_after_refresh(self._map_action, "fit")
        self.query_one("#stac-status", Static).update(
            f"{len(self.rows)} entries loaded · {display_page_size(self.document)} per page. "
            + ("Use Next results after the last page." if self.next_batch_url
               else "No further results advertised.")
            if self.rows else "No browsable links or assets in this document."
        )
        # No background pagination after publication. Only Load next batch reads the continuation.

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
                if "_graphic_details" not in row:
                    row["_graphic_details"] = _catalog_module.graphic_metadata(details)
                view_details = row["_graphic_details"]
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
                "href": _catalog_module.graphic_href(row["href"]), "kind": row["kind"],
                "details": view_details, "thumbnail": _catalog_module.graphic_href(preview_url),
            })
        total = max(1, (len(self.rows) + size - 1) // size)
        return {
            "items": items, "page": self.page_index + 1,
            "pages": total, "more": bool(self.next_batch_url),
            "loaded": len(self.rows), "batchRevision": self._batch_revision,
            "batchLoading": self._batch_loading, "previews": self._list_previews,
            "selected": selected, "checked": [_catalog_module.graphic_href(h) for h in self.selected_items],
            "title": str(self.document.get("title") or self.document.get("id") or
                         self.document.get("collection") or "STAC Explorer")[:90],
            "subtitle": str(self.current_url.split("?")[0])[:100],
            "notice": self._batch_notice or ("Loading results..." if self.preload_running else ""),
            "layerActive": bool(self._preview_layer),
            "layerLoading": self._preview_layer_loading,
            "previewVersion": self.preview_version,
        }

    def _graphic_refresh(self, selection_only=False, focus_only=False):
        view = next(iter(self.query(StacGraphicInspector)), None)
        if view is None or not view.is_mounted:
            return
        if view.page is None:
            if self.rows and self.query_one("#stac-list-panel").display:
                view.ensure_started()
        else:
            # One pending snapshot, consumed by the capture loop. Avoid spawning
            # competing Playwright page.evaluate workers on every highlighted row.
            if selection_only:
                view.queue_selection([_catalog_module.graphic_href(h) for h in self.selected_items])
            elif focus_only and self.selected_index is not None and 0 <= self.selected_index < len(self.rows):
                row = self.rows[self.selected_index]
                if "_graphic_details" not in row:
                    row["_graphic_details"] = _catalog_module.graphic_metadata(row["details"])
                view.queue_focus({"index": self.selected_index, "details": row["_graphic_details"],
                                  "revision": self._batch_revision})
            else:
                view.queue_payload(self.graphic_payload())

    async def _load_next_batch(self):
        """One explicit, atomic continuation; existing pages remain interactive."""
        if self._batch_loading or self.preload_running or not self.next_batch_url:
            return
        self._batch_loading = True
        source = self.document
        previous_count = len(self.rows)
        status = self.query_one("#stac-preload-status", Static)
        self._batch_notice = "Loading next metadata batch…"
        self._graphic_refresh()
        def progress(count, target):
            status.update(f"Loading next batch · {count-previous_count}/{target-previous_count}")
        try:
            document, staged, next_url, error = await _catalog_module.stage_listing_batch(
                source, self.current_url, self._read_document, rows=self.rows,
                continuation=self.next_batch_url, on_progress=progress)
            if not self.is_mounted or self.document is not source:
                return
            # Keep current identity stable (map camera, selection and cached trees).
            source.update(document)
            self.rows = staged
            self.next_batch_url = next_url
            self._batch_notice = ("Continuation paused; retry Load next batch" if error else "")
            self._append_visible_rows()
            self._update_pagination_controls()
            status.update(f"{len(self.rows)} records and trees cached" +
                          (f" · {error}" if error else ""))
        except asyncio.CancelledError:
            if self.document is source:
                self._batch_notice = "Batch cancelled"
            raise
        except (ValueError, httpx.HTTPError, OSError) as exc:
            if self.document is source:
                self._batch_notice = "Batch load failed; retry"
                status.update("STAC batch load failed: " + type(exc).__name__)
        finally:
            if self.document is source:
                self._batch_loading = False
                self._update_pagination_controls()
                self._graphic_refresh()

    async def _graphic_page(self, number):
        """Page navigation is always local; never follow a continuation here."""
        if self.preload_running:
            return
        size = display_page_size(self.document)
        available = max(1, (len(self.rows)+size-1)//size)
        page = max(1, int(number))
        if page > available:
            self.query_one("#stac-status",Static).update(
                "Page is not cached. Use Load next batch to fetch more.")
            return
        if self.page_index == page-1:
            return
        self.page_index = page-1
        self._show_page(fit_footprints=False, preserve_selection=True)

    def _reset_layers(self):
        self._preview_layers.clear()
        self._layer_cache.clear()
        self._preview_layer = None
        self._map_render_generation = getattr(self, "_map_render_generation", 0) + 1
        self._map_scene = self._tile_base = None
        self._warped_layers = {}
        self._sync_layers()

    def _sync_layers(self, selected=None):
        if not self.is_mounted:
            return
        choice = self.query_one("#stac-layer-choice", Select)
        old = selected or choice.value
        options = [(f"{i+1}. {layer['source_name']} · band {layer.get('band',1)}"
                    + ("" if layer.get("visible", True) else " (hidden)"), layer["id"])
                   for i, layer in enumerate(self._preview_layers)]
        choice.set_options(options or [("No band layers", "none")])
        ids = [v for _, v in options]
        choice.value = old if old in ids else (ids[-1] if ids else "none")
        self._preview_layer = self._preview_layers[-1] if self._preview_layers else None

    def on_select_changed(self, event: Select.Changed):
        if event.select.id == "stac-layer-choice":
            layer = next((v for v in self._preview_layers if v["id"] == event.value), None)
            if layer:
                self.query_one("#stac-layer-opacity", Input).value = str(round(layer["opacity"]*100))
        elif event.select.id == "stac-basemap-position":
            # A useful default when the opaque basemap is placed OVER bands.
            self.query_one("#stac-basemap-opacity", Input).value = "55" if event.value == "above" else "100"

    def _add_map_layer(self, layer):
        # Keep distinct bands and palettes; re-adding a matching cached band
        # moves it to the top without another network read.
        if "id" not in layer:
            self._layer_serial += 1
            layer["id"] = f"stac-band-{self._layer_serial}"
        if len(self._preview_layers) >= 6 and not any(l["id"] == layer["id"] for l in self._preview_layers):
            self.query_one("#stac-layer-status", Static).update("Six layers already loaded. Remove one before adding another.")
            return False
        self._preview_layers = [l for l in self._preview_layers if l["id"] != layer["id"]]
        self._preview_layers.append({**layer, "visible": True})
        self._sync_layers(layer["id"])
        self._refresh_map_view()
        return True

    def _layer_control(self, control):
        status = self.query_one("#stac-layer-status", Static)
        if control == "stac-layer-basemap":
            try:
                opacity = int(self.query_one("#stac-basemap-opacity", Input).value)
                position = self.query_one("#stac-basemap-position", Select).value
                if not 0 <= opacity <= 100 or position not in ("below", "above", "hidden"):
                    raise ValueError
            except ValueError:
                status.update("Basemap opacity must be 0–100.")
                return
            self._basemap_position, self._basemap_opacity = position, opacity / 100
        else:
            lid = self.query_one("#stac-layer-choice", Select).value
            index = next((i for i,l in enumerate(self._preview_layers) if l["id"] == lid), None)
            if index is None:
                status.update("Add a band first.")
                return
            layer = self._preview_layers[index]
            if control == "stac-layer-remove":
                self._preview_layers.pop(index)
            elif control == "stac-layer-toggle":
                layer["visible"] = not layer.get("visible", True)
            elif control == "stac-layer-raise" and index+1 < len(self._preview_layers):
                self._preview_layers[index:index+2] = [self._preview_layers[index+1], layer]
            elif control == "stac-layer-lower" and index > 0:
                self._preview_layers[index-1:index+1] = [layer, self._preview_layers[index-1]]
            elif control == "stac-layer-apply":
                try:
                    value = int(self.query_one("#stac-layer-opacity", Input).value)
                    if not 0 <= value <= 100:
                        raise ValueError
                except ValueError:
                    status.update("Band opacity must be 0–100.")
                    return
                layer["opacity"] = value / 100
            self._sync_layers(lid)
        status.update("Layer composition updated.")
        self._graphic_refresh()
        self._refresh_map_view()

    async def _specific_asset_layer(self, row, asset_name, palette, opacity, band=1):
        """Read only one declared item asset; credentials never reach Chromium."""
        from .stac_preview_layer import prepare_layer
        from .stac_thumbnails import _asset, _is_cog

        key = (self.preview_version, row["href"], asset_name, palette, band)
        if key in self._layer_cache:
            self._layer_cache.move_to_end(key)
            return {**self._layer_cache[key], "opacity": opacity}
        original = row.get("details") or {}
        document = await self.preview_asset_item({**original, "assets": {asset_name: original["assets"][asset_name]}})
        entry = _asset(document, asset_name, row["href"])
        if entry is None or not _is_cog(entry[1], entry[2]):
            return None
        headers = await self.preview_asset_headers(entry[2])
        scoped = {entry[2]: headers} if headers else {}
        layer = await asyncio.to_thread(
            prepare_layer, document, row["href"], 384, "cog", scoped,
            asset_name, palette, opacity, band)
        if layer is not None and key[0] == self.preview_version:
            self._layer_serial += 1
            layer["id"] = f"stac-band-{self._layer_serial}"
            self._layer_cache[key] = layer
            while len(self._layer_cache) > 12:
                self._layer_cache.popitem(last=False)
        return layer

    async def _graphic_asset_action(self, payload):
        """Preview or map-render the exact selected GeoTIFF asset."""
        import base64

        kind = payload.get("type")
        index = payload.get("index")
        asset = payload.get("asset")
        palette = payload.get("palette", "gray")
        opacity = payload.get("opacity", .8)
        band = payload.get("band", 1)
        if (type(index) is not int or index < 0 or index >= len(self.rows)
                or self.rows[index]["kind"] != "Item"
                or not isinstance(asset, str)
                or asset not in (self.rows[index].get("details") or {}).get("assets", {})
                or palette not in ("gray", "red", "viridis", "terrain")
                or type(opacity) not in (int, float)
                or not 0 <= opacity <= 1 or type(band) is not int or band < 1):
            return
        if self._preview_layer_loading:
            return

        row = self.rows[index]
        source = self.document
        version = self.preview_version
        self._preview_layer_loading = True
        self._graphic_refresh()
        layer = None
        try:
            layer = await self._specific_asset_layer(row, asset, palette, opacity, band)
            if source is not self.document or version != self.preview_version or not self.is_mounted:
                return
            if layer is None:
                self.query_one("#stac-status", Static).update(
                    "Selected asset is not an accessible, georeferenced GeoTIFF overview.")
            elif kind == "asset-layer":
                if self._add_map_layer(layer):
                    self.selected_index = index
                    self.query_one("#stac-map").display = True
                    self._zoom_selection(include_preview=True, preview_row=row, fit=getattr(self, "_map_scene", None) is None and self.map_fit)
                    self.query_one("#stac-status", Static).update(
                        f"Added {asset} · band {band} · {round(opacity*100)}% opacity. Manage in Layers / Preview.")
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
        if payload.get("revision", self._batch_revision) != self._batch_revision:
            return
        if kind == "load-more":
            if not self._batch_loading:
                self.run_worker(self._load_next_batch(), group="stac-page-navigation", exclusive=False)
            return
        if kind == "previews":
            self._list_previews = not self._list_previews
            self._graphic_refresh()
            return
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
            self._remember(selection_only=True)
            self._select_page_items()
            self._update_selection_marks(selection_only=True)
            self._zoom_selection(fit=False)
            return
        if kind in ("clear", "deselect-all"):
            self._remember(selection_only=True)
            self.selected_items.clear()
            self.selection_anchor = None
            self._update_selection_marks(selection_only=True)
            self._zoom_selection(clear=True, fit=False)
            return
        if kind == "sort":
            self._sort_nearby()
            self.page_index = 0
            self._show_page()
            return
        if kind == "layer" and self._preview_layers and not payload.get("add"):
            self._inspector_tab(False, preview=True)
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
            version = self.preview_version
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
                if current_document is not self.document or version != self.preview_version or not self.is_mounted:
                    return
                if layer is None:
                    self.query_one("#stac-status", Static).update(
                        "No georeferenced COG matched this source or access method; check Preview settings.")
                elif self._add_map_layer(layer):
                    self._zoom_selection(include_preview=True, preview_row=row, fit=getattr(self, "_map_scene", None) is None and self.map_fit)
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
            if self.selected_index == index:
                return
            self.selected_index = index
            self.selected_href = row["href"]
            self._inspect(row["details"])
            if row["kind"] == "Item":
                # Full item metadata is already resident; send only the focused tree.
                self._graphic_refresh(focus_only=True)
                return
            elif row.get("navigate"):
                # Catalogs/collections are navigational; do not treat them
                # as selectable satellite imagery footprints.
                self._open_row(row)
        elif kind == "toggle" and row["kind"] == "Item":
            self._toggle_footprint(row, index)
            return
        self._graphic_refresh()
