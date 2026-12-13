"""GEO-WKT-style AOI/STAC recipes for the STAC inspector."""
import json

import pytest

from tui_platform.geo_operations import (
    as_geojson,
    drawn_polygon,
    parse_wkt,
    reproject,
    search_bbox,
    stac_geometry,
    to_wkt,
)


def test_stac_item_geojson_to_wkt():
    item = {
        "type": "Feature",
        "id": "test-item",
        "geometry": {
            "type": "Polygon",
            "coordinates": [[[12, 41], [13, 41], [13, 42], [12, 42], [12, 41]]],
        },
    }
    text = to_wkt(stac_geometry(item))
    assert text.startswith("POLYGON")
    converted = parse_wkt(text)
    assert converted.bounds == (12, 41, 13, 42)


def test_stac_collection_extent_to_geometry():
    collection = {
        "type": "Collection",
        "extent": {"spatial": {"bbox": [[10, 40, 15, 44]]}},
    }
    assert stac_geometry(collection).bounds == (10, 40, 15, 44)


def test_reproject_to_3857_and_back():
    initial = parse_wkt("POINT (12.5 41.9)")
    projected = reproject(initial, 4326, "EPSG:3857")
    assert projected.x > 1_000_000
    assert projected.y > 4_000_000
    restored = reproject(projected, 3857, 4326)
    assert restored.x == pytest.approx(12.5, abs=1e-6)
    assert restored.y == pytest.approx(41.9, abs=1e-6)


def test_drawn_aoi_export_and_search_bbox():
    aoi = drawn_polygon([[0, 0], [1, 0], [1, 1], [0, 1]])
    assert search_bbox(aoi) == "0,0,1,1"
    assert json.loads(as_geojson(aoi))["type"] == "Polygon"
    assert parse_wkt(to_wkt(aoi)).area == pytest.approx(1)


def test_search_bbox_with_projected_wkt():
    geom = reproject(parse_wkt("POINT (12.5 41.9)"), 4326, 3857)
    assert search_bbox(geom, 3857).startswith("12.5,41.9")


def test_invalid_geometries_rejected():
    with pytest.raises(ValueError, match="vertices"):
        drawn_polygon([(0, 0), (1, 1)])
    with pytest.raises(ValueError, match="self-intersecting"):
        drawn_polygon([(0, 0), (1, 1), (0, 1), (1, 0)])
    with pytest.raises(ValueError, match="EPSG"):
        reproject(parse_wkt("POINT (0 0)"), "invalid", "3857")
    with pytest.raises(ValueError, match="no geometry"):
        stac_geometry({"type": "Catalog"})
    with pytest.raises(ValueError, match="Invalid WKT"):
        parse_wkt("this is not WKT")
