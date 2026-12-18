"""STAC result table, row selection and footprint navigation controller."""
from __future__ import annotations
import math
from urllib.parse import urlsplit
from textual.coordinate import Coordinate
from textual.widgets import Button, DataTable, Static
from .catalog import display_page_size

class StacResultsController:
    """Mixin implemented by the unified STAC browser; no separate app or window."""

    def _show_page(self, *, fit_footprints=True, preserve_selection=False):
        self._table_generation = getattr(self, "_table_generation", 0) + 1
        self.selected_index = None
        self.selected_href = self.current_url
        page_size = display_page_size(self.document)
        table = self.query_one("#stac-table", DataTable)
        if not self._graphic_list_active():
            with table.prevent(DataTable.RowHighlighted):
                table.clear()
        if not preserve_selection:
            self._select_page_items()
        self._append_visible_rows()
        self._update_pagination_controls()
        start = self.page_index * page_size
        # A new results page starts with its Item footprints selected.  The
        # map document and fit are updated once per page, not per row.
        if self.selected_items and not preserve_selection:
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
        if start < len(self.rows):
            self.selected_index = start
            self.selected_href = self.rows[start]["href"]
            self._inspect(self.rows[start]["details"])
        self._graphic_refresh()

    def _row_label(self, row):
        label = row["details"].get("id") or row["title"]
        if row["kind"] in ("Catalog","Collection","Item") and label in ("child","collection","item"):
            label = urlsplit(row["href"]).path.rstrip("/").split("/")[-1]
        return ("✓ " if row["href"] in self.selected_items else "  ") + str(label)

    def _graphic_list_active(self):
        return self.query_one("#stac-list-panel").has_class("stac-graphic-active")

    def _append_visible_rows(self):
        if self._graphic_list_active():
            return
        table = self.query_one("#stac-table", DataTable)
        size = display_page_size(self.document)
        start = self.page_index*size
        with table.prevent(DataTable.RowHighlighted):
            for index in range(start+table.row_count, min(start+size,len(self.rows))):
                table.add_row(self._row_label(self.rows[index]), key=str(index))

    def _update_pagination_controls(self):
        size = display_page_size(self.document)
        pages = max(1,(len(self.rows)+size-1)//size)
        self.query_one("#stac-page-label",Static).update(f"Page {self.page_index+1}/{pages} · {len(self.rows)} loaded")
        self.query_one("#stac-list-back",Button).disabled = not self.back_stack
        self.query_one("#stac-page-prev",Button).disabled = self.page_index==0
        button = self.query_one("#stac-page-next",Button)
        button.disabled = self.page_index+1>=pages and (not self.next_batch_url or self._batch_loading)
        button.label = "Load next 1000" if self.page_index+1>=pages and self.next_batch_url else "Next"

    def _select_page_items(self):
        """Select only Item rows visible on the current result page."""
        size = display_page_size(self.document)
        start = self.page_index * size
        self.selected_items = {
            row["href"] for row in self.rows[start:start + size]
            if row["kind"] == "Item"
        }
        self.selection_anchor = None

    def _update_selection_marks(self, selection_only=False):
        # Updating cells in place preserves the cursor and avoids synthetic
        # highlight events caused by clearing and recreating the tables.
        if self._graphic_list_active():
            self._graphic_refresh(selection_only=selection_only)
            return
        page_size = display_page_size(self.document)
        start = self.page_index * page_size
        for offset, name in ((0, "stac-table"),):
            table = self.query_one("#" + name, DataTable)
            for local in range(table.row_count):
                index = start + offset + local
                if index >= len(self.rows):
                    break
                row = self.rows[index]
                coordinate = Coordinate(local, 0)
                label = self._row_label(row)
                if table.get_cell_at(coordinate) != label:
                    table.update_cell_at(coordinate, label)
        self._graphic_refresh(selection_only=selection_only)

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
        from ..stac_map import footprints, coordinates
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
        self._batch_revision += 1
        self.selection_anchor = None

    def _zoom_selection(self, include_preview=False, preview_row=None, clear=False, fit=True):
        from ..stac_map import footprints, coordinates
        rows = [row for row in self.rows
                if row["kind"] == "Item" and row["href"] in self.selected_items]
        if include_preview and preview_row is not None:
            if not any(row["href"] == preview_row["href"] for row in rows):
                rows.append(preview_row)
        features = []
        for row in rows:
            if "_footprints" not in row:
                row["_footprints"] = footprints(row.get("inline") or row["details"])["features"]
            features.extend(row["_footprints"])
        target = {"type": "FeatureCollection", "features": features}
        if not features:
            if clear:
                self.map_doc = target
                self._paint_selection_only()
            else:
                self.query_one("#stac-status", Static).update("No geometry for highlighted item; previous map retained.")
            return False
        self.map_doc = target
        self.query_one("#stac-map").display = True
        if fit:
            self._map_action("fit")
        else:
            self.map_fit = False
            self._paint_selection_only()
        return True

    def _zoom_row(self, row, quiet=False):
        from ..stac_map import footprints, coordinates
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
            self._toggle_footprint(row, self.selected_index, shift=shift)
        elif row["kind"] == "Asset" and self._is_raster_asset(row):
            self.run_worker(self._open_geokit(row), group="stac-geokit", exclusive=True)
        else:
            self._open_row(row)

    def _toggle_footprint(self, row, index, shift=False):
        self._remember(selection_only=True)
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
        self._update_selection_marks(selection_only=True)
        self._zoom_selection(clear=not self.selected_items, fit=False)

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

