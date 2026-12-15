"""STAC location, AOI, date and query execution controllers."""
from __future__ import annotations
import asyncio
import json
from urllib.parse import parse_qsl, urlsplit, urlunsplit, urlencode
import httpx
from textual.widgets import Button, Input, Select, Static, TextArea
from .catalog import resolve_href
from .spatial_search import (bbox_string, validate_bbox, zoom_for_bbox, grid_bbox,
                             geocode_place, normalize_search_datetime)
from .controls import StacZoomSlider

class StacSearchController:
    """Mixin implemented by the unified STAC browser; no separate app or window."""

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
            from ..geo_operations import drawn_multipolygon, parse_wkt, reproject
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
        from ..stac_queries import advanced_parameters
        for key in ("ids", "query", "filter", "filter-lang", "sortby"):
            params.pop(key, None)
        params.update(advanced_parameters(**{key: value(key) for key in ("ids", "cloud", "platform", "query", "filter", "sort")}))
        p = urlsplit(url)
        return urlunsplit((p.scheme,p.netloc,p.path,urlencode(params), ""))

