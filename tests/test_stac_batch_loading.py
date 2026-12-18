"""Offline batch regression tests: metadata requests only, no browser or assets."""
import asyncio
import unittest

from tui_platform.stac.catalog import stage_listing_batch, display_page_size, graphic_metadata


URL = "https://example.com/collections/test/items"


def fixture(page, count=200, last=12, kind="features"):
    entries = []
    for i in range(count):
        name = f"item-{page}-{i}"
        entries.append({
            "type": "Feature" if kind == "features" else "Collection",
            "id": name, "collection": "test",
            "properties": {"datetime": "2026-01-01", "nested": {"value": [1,2,3]}},
            "assets": {"red": {"href": f"https://assets.example.com/{name}.tif",
                                "raster:bands": [{"statistics": {"minimum": 1, "maximum": 20}}]}},
            "links": [{"rel": "self", "href": f"{URL}/{name}"}],
        })
    return {kind: entries, "links": [{"rel":"next","href":f"?page={page+1}"}] if page < last else []}


class TestBatchLoading(unittest.TestCase):
    def test_initial_batch_and_explicit_continuation(self):
        async def run():
            calls = []
            async def read(url):
                calls.append(url)
                page = int(url.split("=")[-1])
                return fixture(page)
            initial = fixture(1)
            progress = []
            source, rows, cursor, error = await stage_listing_batch(
                initial, URL, read, on_progress=lambda n,target: progress.append((n,target)))
            assert len(rows) == 1000
            assert len(source["features"]) == 1000
            assert len(calls) == 4  # first 200 came from the initial API call
            assert cursor.endswith("page=6") and error is None
            assert len(initial["features"]) == 200  # no partial publication
            # Every tree, including assets of the last row, was loaded with the batch.
            for row in rows:
                assert row["details"]["assets"]["red"]["raster:bands"][0]["statistics"]["maximum"] == 20
                assert row["details"]["properties"]["nested"]["value"] == [1,2,3]
                assert row["inline"] is row["details"]
            for page in range(20):
                visible = rows[page*display_page_size(source):(page+1)*display_page_size(source)]
                assert len(visible) == 50
                for selected in visible:
                    assert selected["details"]["assets"]
            assert len(calls)==4
            assert progress[-1]==(1000,1000)
            more, appended, cursor, error = await stage_listing_batch(
                source, URL, read, rows=rows, continuation=cursor)
            assert len(rows)==1000 and len(source["features"])==1000
            assert len(appended)==2000 and len(more["features"])==2000
            assert len(calls)==9 and cursor.endswith("page=11") and error is None
            assert appended[0] is rows[0]
            assert all("/assets/" not in call and not call.endswith(".tif") for call in calls)
        asyncio.run(run())

    def test_browser_tree_never_contains_presigned_asset_query(self):
        item=fixture(1,1)["features"][0]
        item["assets"]["red"]["href"]="https://assets.example.com/data.tif?X-Amz-Signature=private"
        item["properties"]["access_token"]="private"
        clean=graphic_metadata(item)
        assert clean["assets"]["red"]["href"]=="https://assets.example.com/data.tif"
        assert "access_token" not in clean["properties"]
        assert "X-Amz-Signature" in item["assets"]["red"]["href"]

    def test_short_collection_catalog_finishes_without_extra_reads(self):
        async def run():
            calls=[]
            async def read(url):
                calls.append(url)
                return fixture(2, 5, 2, "collections")
            doc, rows, cursor, error = await stage_listing_batch(
                fixture(1,10,2,"collections"), URL, read)
            assert len(rows)==15 and len(calls)==1 and cursor is None and error is None
            assert all(row["details"]["assets"] for row in rows)
        asyncio.run(run())

    def test_cancelled_batch_never_mutates_published_results(self):
        async def run():
            started=asyncio.Event()
            async def read(url):
                started.set()
                await asyncio.Event().wait()
            initial=fixture(1)
            task=asyncio.create_task(stage_listing_batch(initial, URL, read))
            await started.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            assert len(initial["features"])==200
        asyncio.run(run())

    def test_failed_continuation_keeps_retry_cursor(self):
        async def run():
            async def read(url):
                if url.endswith("2"):
                    return fixture(2)
                raise OSError("offline")
            doc, rows, cursor, error = await stage_listing_batch(fixture(1), URL, read)
            assert len(rows)==400 and cursor.endswith("page=3") and error=="OSError"
            assert doc["links"][-1]["href"]==cursor
        asyncio.run(run())

    def test_server_page_crossing_batch_boundary_is_not_dropped(self):
        async def run():
            async def read(url):
                return fixture(int(url.split("=")[-1]), 300)
            doc, rows, cursor, error = await stage_listing_batch(fixture(1,300), URL, read)
            assert len(rows)==1200 and len(doc["features"])==1200
            assert cursor.endswith("page=5")
            assert rows[-1]["details"]["id"]=="item-4-299"
        asyncio.run(run())


if __name__=="__main__":
    unittest.main()
