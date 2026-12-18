"""Offline tests for the lightweight STAC document browser."""
import asyncio

import pytest

from tui_platform.stac_browser import (
    StacBrowser, asset_href, catalog_rows, resolve_href, summary,
)


def test_relative_catalog_links_and_api_collection_listing():
    root = "https://example.org/stac/catalog.json"
    assert resolve_href(root, "./items/a.json") == "https://example.org/stac/items/a.json"
    doc = {"type": "Catalog", "links": [
        {"rel": "child", "href": "child.json", "title": "My collection"},
        {"rel": "search", "href": "https://example.org/search", "method": "POST"},
        {"rel": "parent", "href": "../catalog.json"},
    ]}
    rows = catalog_rows(doc, root)
    assert len(rows) == 1
    assert rows[0]["kind"] == "Catalog"
    assert rows[0]["href"] == "https://example.org/stac/child.json"

    listing = {"collections": [{"id": "test", "title": "Test collection"}]}
    rows = catalog_rows(listing, "https://example.org/stac/collections")
    assert rows[0]["href"] == "https://example.org/stac/collections/test"


def test_feature_collection_and_read_only_assets():
    url = "https://example.org/collections/demo/items"
    listing = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "id": "scene-1", "links": [
            {"rel": "self", "href": "https://example.org/items/scene-1"}]}
    ], "links": [{"rel": "next", "href": "?page=2"}]}
    rows = catalog_rows(listing, url)
    assert [row["kind"] for row in rows] == ["Item"]
    from tui_platform.stac_browser import next_batch_url
    assert next_batch_url(listing, url) == "https://example.org/collections/demo/items?page=2"

    item = {"type": "Feature", "id": "scene-1", "properties": {"datetime": "2025-01-02T00:00:00Z"},
            "assets": {"thumbnail": {"href": "./thumbnail.png", "title": "Preview image"}}}
    rows = catalog_rows(item, "https://example.org/items/scene-1")
    assert len(rows) == 1
    assert rows[0]["kind"] == "Asset"
    assert rows[0]["navigate"] is False
    assert rows[0]["href"] == "https://example.org/items/thumbnail.png"
    assert "2025-01-02" in summary(item)
    assert asset_href(url, "s3://example-bucket/path.tif") == "s3://example-bucket/path.tif"
    assert asset_href(url, "gs://bucket/item.tif") == "gs://bucket/item.tif"


@pytest.mark.parametrize("href", [
    "file:///etc/passwd", "javascript:alert(1)", "https://user:secret@example.com/data",
    "", "/relative/without/base",
])
def test_reject_unsupported_fetch_urls(href):
    if href == "/relative/without/base":
        with pytest.raises(ValueError):
            resolve_href("", href)
    else:
        with pytest.raises(ValueError):
            resolve_href("https://example.org/catalog.json", href)


def test_stac_pane_renders_without_network():
    from textual.widgets import DataTable, Input
    from tui_platform.workspace import PlatformWorkspace

    async def scenario():
        app = PlatformWorkspace()
        async with app.run_test() as pilot:
            await pilot.click("#stac-open")
            await pilot.pause()
            assert app.query_one(StacBrowser).display
            assert app.query_one(StacBrowser).query_one("#stac-table", DataTable).row_count == 0
            assert app.query_one(StacBrowser).query_one("#stac-url", Input).value.startswith("https://")
            # Chromium buttons dispatch through the original handler, even when
            # the classic fallback is wider than the CI terminal viewport.
            browser = app.query_one(StacBrowser)
            browser.action_close()
            await pilot.pause()
            assert not app.query_one(StacBrowser).display
    asyncio.run(scenario())


def test_catalog_feature_can_open_inline_without_http():
    from types import SimpleNamespace
    from textual.widgets import DataTable
    from tui_platform.workspace import PlatformWorkspace

    async def scenario():
        app = PlatformWorkspace()
        async with app.run_test() as pilot:
            await pilot.click("#stac-open")
            await pilot.pause()
            screen = app.query_one(StacBrowser)
            doc = {"type": "FeatureCollection", "features": [
                {"type": "Feature", "id": "test-item",
                 "assets": {"data": {"href": "https://example.org/data.tif"}}}
            ]}
            screen._show("https://example.org/collections/example/items", doc)
            assert screen.map_doc["features"][0]["id"] == "test-item"
            table = screen.query_one("#stac-table", DataTable)
            screen.on_data_table_row_selected(SimpleNamespace(
                data_table=table, row_key=SimpleNamespace(value="0")))
            # Selecting an Item highlights it; explicit Open navigates inline.
            assert screen.selected_href.endswith("test-item")
            screen._open_row(screen.rows[0])
            assert screen.document["id"] == "test-item"
            assert screen.rows[0]["kind"] == "Asset"
            screen.action_back()
            assert screen.document["type"] == "FeatureCollection"
    asyncio.run(scenario())


def test_stac_display_pages_are_independent_of_preloaded_batch():
    from tui_platform.stac_browser import PAGE_SIZE, COLUMN_ROWS, BATCH_SIZE, next_batch_url
    assert PAGE_SIZE == 50
    assert COLUMN_ROWS == 25
    assert BATCH_SIZE == 1000
    url = "https://example.org/collections/demo/items"
    listing = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "id": f"scene-{i:04d}"} for i in range(1000)
    ], "links": [{"rel": "next", "href": "?page=21", "method": "GET"}]}
    assert len(catalog_rows(listing, url)) == 1000
    assert next_batch_url(listing, url) == url + "?page=21"


def test_fetch_batch_follows_server_pagination(monkeypatch):
    from tui_platform import stac_browser
    seen = []

    async def fake_fetch(url, **kwargs):
        seen.append(url)
        page = len(seen)
        return {
            "type": "FeatureCollection",
            "features": [{"id": f"item-{page}-{i}"} for i in range(50)],
            "links": [{"rel": "next", "href": f"?page={page+1}"}],
        }

    monkeypatch.setattr(stac_browser, "fetch_stac", fake_fetch)
    result = asyncio.run(stac_browser.fetch_batch("https://example.org/items?page=1"))
    assert len(result["features"]) == 1000
    assert len(seen) == 20
    assert stac_browser.next_batch_url(result, "https://example.org/items?page=1") == (
        "https://example.org/items?page=21"
    )


def test_collection_and_item_display_page_sizes():
    from tui_platform.stac_browser import display_page_size, BATCH_SIZE
    assert display_page_size({"collections": []}) == 10
    assert display_page_size({"features": []}) == 50
    assert BATCH_SIZE == 1000
    assert BATCH_SIZE // display_page_size({"collections": []}) == 100
    assert BATCH_SIZE // display_page_size({"features": []}) == 20


def test_progressive_preload_reuses_client(monkeypatch):
    from tui_platform import stac_browser
    clients = []
    progress = []

    async def fake_fetch(url, **kwargs):
        clients.append(kwargs["client"])
        page = len(clients)
        return {"features": [{"id": f"{page}-{i}"} for i in range(250)],
                "links": [{"rel": "next", "href": f"?page={page+1}"}]}

    monkeypatch.setattr(stac_browser, "fetch_stac", fake_fetch)
    result = asyncio.run(stac_browser.fetch_batch(
        "https://example.org/items?page=1",
        on_progress=lambda doc: progress.append(len(doc["features"]))))
    assert progress == [250, 500, 750, 1000]
    assert len(result["features"]) == 1000
    assert len(clients) == 4
    assert all(client is clients[0] for client in clients)
