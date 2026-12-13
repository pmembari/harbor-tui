"""Small, read-only browser for static STAC catalogs and STAC API endpoints.

This intentionally does not embed the Vue STAC Browser. It uses only httpx
(already a core dependency) and Textual widgets. No raster or browser runtime.
"""
from __future__ import annotations

import json
import os
from .stac_auth import StacAuth, KEYS, SECRET_KEYS, load_profile, save_profile
from urllib.parse import quote, urljoin, urlsplit

import httpx
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Input, Static

DEFAULT_CATALOG = "https://earth-search.aws.element84.com/v1"
MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 150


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


async def fetch_stac(url: str, *, max_bytes: int = MAX_BYTES, auth=None) -> dict:
    """Fetch bounded JSON with explicit redirect limits; never fetch assets."""
    current = resolve_href(url, url)
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=False) as client:
        for _ in range(4):
            headers = {"Accept": "application/geo+json, application/json"}
            if auth is not None:
                headers.update(await auth.headers(current))
            async with client.stream(
                "GET", current, headers=headers
            ) as response:
                if response.status_code in (301, 302, 303, 307, 308):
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
                        raise ValueError("STAC document exceeds the 2 MiB preview limit")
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


def catalog_rows(document: dict, url: str) -> list[dict]:
    """Build bounded, navigable rows for common STAC catalogs and API responses."""
    rows: list[dict] = []
    collections = document.get("collections")
    if isinstance(collections, list):
        for collection in collections[:MAX_ROWS]:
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
        for feature in features[: max(0, MAX_ROWS - len(rows) - 1)]:
            if not isinstance(feature, dict):
                continue
            name = str(feature.get("id") or "Item")
            fallback = url.rstrip("/") + "/" + quote(name, safe="")
            rows.append({
                "kind": "Item", "title": name,
                "href": _self_url(feature, url, fallback),
                "details": feature, "navigate": True, "inline": feature,
            })
    # The catalog's advertised links are authoritative; never invent a POST search.
    rels = {"child": "Catalog", "item": "Item", "collection": "Collection",
            "data": "Collections", "items": "Items", "next": "Next page"}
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
        rows.append({
            "kind": kind, "title": str(link.get("title") or link.get("rel") or "Link"),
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


class StacProfiles(Vertical):
    CSS = """
    StacProfiles { height: auto; max-height: 55%; display: none; }
    #stac-profile-panel { width: 100%; height: auto; max-height: 100%; background: $surface; padding: 1 2; }
    #stac-profile-actions { height: 3; }
    """
    def compose(self):
        with VerticalScroll(id="stac-profile-panel"):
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
                self.parent._profile_selected((None, ""))
                self.display = False
            elif action == "stac-profile-cancel":
                self.display = False
        except Exception:
            self.query_one("#stac-profile-status", Static).update("Cannot load/save profile. Check fields, HTTPS endpoints and file permissions.")


class StacBrowser(Vertical):
    """Minimal STAC explorer with explicit HTTP loading and no extra dependencies."""

    BINDINGS = [
        
        Binding("alt+left", "back", "Back", show=True),
    ]
    CSS = """
    StacBrowser { height: 1fr; display: none; }
    #stac-dialog { width: 100%; height: 1fr;
                   background: #17212b; border: round #5eead4; padding: 1 2; }
    #stac-title { height: 1; text-style: bold; color: #5eead4; }
    #stac-toolbar { height: 3; margin-top: 1; }
    #stac-toolbar Input { width: 1fr; }
    #stac-toolbar Button { width: auto; min-width: 8; margin-left: 1; }
    #stac-current { height: 2; color: #94a3b8; }
    #stac-body { height: 1fr; min-height: 5; }
    #stac-table { width: 2fr; height: 1fr; }
    #stac-inspector { width: 1fr; height: 1fr; border-left: solid #334155; padding: 0 1; }
    #stac-details { height: auto; }
    #stac-copy { width: 100%; }
    #stac-status { height: 2; color: #fbbf24; }
    """

    def __init__(self, initial_url: str = DEFAULT_CATALOG):
        super().__init__()
        self.initial_url = initial_url
        self.current_url = ""
        self.document: dict = {}
        self.rows: list[dict] = []
        self.back_stack: list[tuple[str, dict]] = []
        self.selected_href = ""
        self.loading = False
        self.auth = None

    def compose(self) -> ComposeResult:
        with Vertical(id="stac-dialog"):
            yield Static("STAC Browser  |  Read-only catalog explorer", id="stac-title")
            with Horizontal(id="stac-toolbar"):
                yield Input(value=self.initial_url, placeholder="HTTPS STAC API or catalog.json URL", id="stac-url")
                yield Button("Open", id="stac-open-url", variant="primary")
                yield Button("Auth ▾", id="stac-auth")
                yield Button("Back", id="stac-back")
                yield Button("Close", id="stac-close")
            yield StacProfiles()
            yield Static("Choose Open to load a STAC catalog. No data downloads.", id="stac-current", markup=False)
            with Horizontal(id="stac-body"):
                yield DataTable(id="stac-table", cursor_type="row")
                with VerticalScroll(id="stac-inspector"):
                    yield Static("Item and asset metadata", id="stac-details", markup=False)
                    yield Button("Copy URL", id="stac-copy")
            yield Static("Collections · Items · Assets  |  Enter opens a row", id="stac-status", markup=False)

    def on_mount(self) -> None:
        self.query_one("#stac-table", DataTable).add_columns("Type", "Name")


    def action_close(self) -> None:
        self.app.switch_platform("aws")

    def action_back(self) -> None:
        if not self.back_stack or self.loading:
            return
        url, document = self.back_stack.pop()
        self._show(url, document)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "stac-url":
            event.stop()
            self._open_entered()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        control = event.button.id
        if control == "stac-open-url":
            self._open_entered()
        elif control == "stac-auth":
            if not self.loading:
                panel = self.query_one(StacProfiles)
                panel.display = not panel.display
        elif control == "stac-back":
            self.action_back()
        elif control == "stac-close":
            self.action_close()
        elif control == "stac-copy":
            if self.selected_href:
                self.app.copy_to_clipboard(self.selected_href)
                self.query_one("#stac-status", Static).update("Copied selected URL.")

    def _profile_selected(self, result):
        if result is not None:
            self.auth, endpoint = result
            self.back_stack.clear()
            self.current_url = ""
            self.document = {}
            self.rows = []
            self.selected_href = ""
            self.query_one("#stac-table", DataTable).clear()
            self.query_one("#stac-details", Static).update("Open a catalog with the selected authentication.")
            if endpoint:
                self.query_one("#stac-url", Input).value = endpoint
            self.query_one("#stac-status", Static).update("Authentication selected. Click Open.")

    def _open_entered(self) -> None:
        url = self.query_one("#stac-url", Input).value.strip()
        self.run_worker(self._navigate(url), group="stac-navigation", exclusive=True)

    async def _navigate(self, url: str) -> None:
        self.loading = True
        status = self.query_one("#stac-status", Static)
        status.update("Reading STAC JSON (up to 2 MiB)…")
        try:
            target = resolve_href(url, url)
            document = await fetch_stac(target, auth=self.auth)
        except (ValueError, httpx.HTTPError) as exc:
            if isinstance(exc, httpx.HTTPStatusError):
                reason = "HTTP " + str(exc.response.status_code)
            elif isinstance(exc, ValueError):
                reason = str(exc)
            else:
                reason = type(exc).__name__
            status.update("Cannot open catalog: " + reason[:120])
            return
        except Exception as exc:
            status.update("Cannot open catalog: " + type(exc).__name__)
            return
        finally:
            self.loading = False
        if self.current_url:
            self.back_stack.append((self.current_url, self.document))
        self._show(target, document)

    def _show(self, url: str, document: dict) -> None:
        self.current_url = url
        self.document = document
        self.rows = catalog_rows(document, url)
        self.selected_href = url
        self.query_one("#stac-url", Input).value = url
        self.query_one("#stac-current", Static).update(
            str(document.get("title") or document.get("id") or "STAC catalog")[:90]
            + "  |  " + url[:120]
        )
        table = self.query_one("#stac-table", DataTable)
        table.clear()
        for index, row in enumerate(self.rows):
            table.add_row(row["kind"], row["title"][:90], key=str(index))
        self.query_one("#stac-details", Static).update(summary(document))
        self.query_one("#stac-status", Static).update(
            str(len(self.rows)) + " entries. Select a row to inspect; Enter to open."
            if self.rows else "No browsable links or assets in this document."
        )

    def _selected(self, event) -> dict | None:
        if event.data_table.id != "stac-table":
            return None
        index = event.row_key.value
        if index is None or not str(index).isdigit():
            return None
        position = int(index)
        return self.rows[position] if position < len(self.rows) else None

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        row = self._selected(event)
        if row is not None:
            self.selected_href = row["href"]
            self.query_one("#stac-details", Static).update(
                row["kind"] + ": " + row["title"] + "\n"
                + summary(row["details"]) + "\n\nURL: " + row["href"][:500]
            )

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        row = self._selected(event)
        if row is not None and row.get("inline") is not None:
            self.back_stack.append((self.current_url, self.document))
            self._show(row["href"], row["inline"])
        elif row is not None and row["navigate"]:
            self.run_worker(self._navigate(row["href"]), group="stac-navigation", exclusive=True)
        elif row is not None:
            self.query_one("#stac-status", Static).update("Asset URL selected. Use Copy URL to reuse it.")
