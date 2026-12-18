"""Offline regression tests for terrain, pull routing and STAC preloading."""
import asyncio
import io
from pathlib import Path

import numpy as np
from PIL import Image

from tui_platform.aws.terrain import elevation_range, terrarium_rgb
from tui_platform.harbor.pull import resolve_pull
from tui_platform.stac.catalog import (
    REQUEST_PAGE_SIZE, append_listing_rows, catalog_rows, fetch_batch, display_page_size,
)


def test_terrain_elevation_roundtrip_and_missing_values():
    dem = np.array([[-120.5, 0, 1000.25], [2500.125, np.nan, 512]], dtype="float32")
    rgb = terrarium_rgb(dem).astype(float)
    decoded = rgb[..., 0]*256 + rgb[..., 1] + rgb[..., 2]/256 - 32768
    np.testing.assert_allclose(decoded[np.isfinite(dem)], dem[np.isfinite(dem)], atol=1/256)
    lo, hi, coverage = elevation_range(dem)
    assert (lo, hi) == (-120.5, 2500.125)
    assert abs(coverage-5/6) < 1e-10
    try:
        elevation_range(np.full((3,3), np.nan))
    except ValueError:
        pass
    else:
        raise AssertionError("Missing DEM must not produce fake elevation statistics")


def test_actual_dem_tile_uses_georeferenced_elevations():
    import pytest
    rasterio = pytest.importorskip("rasterio")
    from rasterio.transform import from_bounds
    from tui_platform.aws.terrain import TerrainTiles
    extent = TerrainTiles.WORLD
    dem = np.repeat(np.linspace(-100,1500,256,dtype="float32")[:,None],256,axis=1)
    bounds=(-extent,-extent,extent,extent)
    info={"crs":"EPSG:3857","bounds":bounds,
          "transform":tuple(from_bounds(*bounds,256,256))[:6],"window":[0,0,256,256]}
    source = TerrainTiles(dem,info)
    image = np.asarray(Image.open(io.BytesIO(source.png(0,0,0))),dtype=float)
    decoded = image[...,0]*256+image[...,1]+image[...,2]/256-32768
    np.testing.assert_allclose(decoded,dem,atol=.01)


def test_stac_large_initial_page_preserves_local_display_size():
    requests = []
    async def fetch(url, **kwargs):
        requests.append((url,kwargs["client"]))
        i=len(requests)
        return {"type":"FeatureCollection","features":[
            {"id":f"{i}-{j}"} for j in range(REQUEST_PAGE_SIZE)],
            "links":[{"rel":"next","href":f"?page={i+1}"}]}
    result = asyncio.run(fetch_batch("https://example.test/items?limit=200",fetcher=fetch))
    assert len(result["features"]) == 1000
    assert len(requests) == 5
    assert all(client is requests[0][1] for _,client in requests)
    assert display_page_size(result) == 50


def test_stac_append_deduplicates_and_retains_absolute_next_and_self_links():
    source={"collections":[{"id":"a","links":[{"rel":"items","href":"a/items"}]}],
            "links":[{"rel":"next","href":"?page=2"}]}
    rows=catalog_rows(source,"https://example.test/collections?limit=200")
    assert rows[0]["href"] == "https://example.test/collections/a"
    assert rows[0]["inline"] is source["collections"][0]
    existing=rows[0]
    page={"collections":[{"id":"a"},{"id":"b"},{"id":"b"}],
          "links":[{"rel":"next","href":"?page=3"}]}
    next_url,count=append_listing_rows(source,rows,page,"https://example.test/collections?page=2")
    assert count==1 and len(rows)==2 and rows[0] is existing
    assert next_url=="https://example.test/collections?page=3"
    assert source["links"][-1]["href"]==next_url
    assert source["collections"][-1]["links"][-1]["href"]=="https://example.test/collections/b"


def test_pull_routes_artifact_to_local_directory_or_image_store(tmp_path):
    item={"digest":"sha256:"+"a"*64}
    host="registry.example.test/project/asset"
    image=resolve_pull("Image",host,item,{"docker":("ready","/usr/bin/docker")})
    assert image==["/usr/bin/docker","pull",host+"@"+item["digest"]]
    artifact=resolve_pull("CWL",host,item,{"oras":("ready","/usr/bin/oras")},destination=tmp_path)
    assert artifact[:3]==["/usr/bin/oras","pull",host+"@"+item["digest"]]
    assert Path(artifact[-1]).parent==tmp_path
    assert "sudo" not in artifact


def test_stac_publishes_one_complete_batch_and_pages_locally():
    from unittest.mock import patch
    from tui_platform.workspace import PlatformWorkspace
    from tui_platform.stac_browser import StacBrowser
    from textual.widgets import DataTable
    async def scenario():
        requests=[]
        permit=asyncio.Event()
        async def fake_fetch(url,**kwargs):
            requests.append(url)
            i=len(requests)
            if i>1:
                await permit.wait()
            return {"type":"FeatureCollection","features":[
                {"type":"Feature","id":f"{i}-{j}"} for j in range(200)],
                "links":[{"rel":"next","href":f"?page={i+1}"}] if i<5 else []}
        with patch("tui_platform.aws.app.native_backend",return_value="classic"), patch(
                "tui_platform.stac_browser.fetch_stac",side_effect=fake_fetch):
            app=PlatformWorkspace()
            async with app.run_test(size=(140,50)) as pilot:
                app.switch_platform("stac")
                browser=app.query_one(StacBrowser)
                loading=asyncio.create_task(browser._navigate("https://example.test/items"))
                async def waiting_for_continuation():
                    while len(requests)<2:
                        await asyncio.sleep(.01)
                await asyncio.wait_for(waiting_for_continuation(),timeout=3)
                assert not browser.rows and browser.preload_running
                permit.set()
                await asyncio.wait_for(loading,timeout=3)
                assert len(browser.rows)==1000 and not browser.preload_running
                assert len(requests)==5
                assert "limit=200" in requests[0]
                await browser._graphic_page(3)
                assert browser.page_index==2
                assert browser.query_one("#stac-table",DataTable).row_count==50
                await browser._graphic_page(20)
                assert browser.page_index==19
                await browser._graphic_page(21)
                assert browser.page_index==19 and len(requests)==5
    asyncio.run(scenario())


def test_harbor_inline_pull_confirms_before_spawning():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, patch
    from textual.widgets import Button, Static
    from tui_platform.workspace import PlatformWorkspace, HarborPane
    async def scenario():
        app=PlatformWorkspace(initial_platform="harbor")
        async with app.run_test(size=(160,50)):
            pane=app.query_one(HarborPane)
            pane.harbor=SimpleNamespace(url="https://registry.example.test",client=SimpleNamespace(aclose=AsyncMock()))
            pane.level=2
            pane.repo="project/image"
            pane.selected={"type":"IMAGE","digest":"sha256:"+"a"*64}
            pane._sync_pull_button()
            assert not pane.query_one("#harbor-pull",Button).disabled
            process=SimpleNamespace(wait=AsyncMock(return_value=0),returncode=0)
            with patch("tui_platform.workspace.probe_clients",return_value={
                    "docker":("ready","/usr/bin/docker")}), patch(
                    "tui_platform.workspace.asyncio.create_subprocess_exec",new_callable=AsyncMock,return_value=process) as start:
                await pane.action_pull()
                assert pane.query_one("#harbor-pull-panel").display
                start.assert_not_awaited()
                await pane._confirm_local_pull()
                assert start.await_args.args[:3]==("/usr/bin/docker","pull","registry.example.test/project/image@"+pane.selected["digest"])
                assert "Pull completed" in str(pane.query_one("#harbor-pull-feedback",Static).render())
    asyncio.run(scenario())
