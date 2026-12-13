"""Local AOI/STAC geometry recipes adapted from the GEO-WKT workflow.

All drawn AOIs and STAC Item geometries are WGS84 (EPSG:4326).
The conversion functions are pure and never fetch remote URLs or raster data.
"""
from __future__ import annotations

import json
import math
from collections.abc import Mapping

from pyproj import CRS, Transformer
from shapely import wkt
from shapely.geometry import MultiPolygon, Polygon, box, mapping, shape
from shapely.ops import transform


def epsg_crs(value: int | str) -> CRS:
    """Accept an EPSG number or EPSG:####, not arbitrary PROJ definitions."""
    text = str(value).strip().upper().removeprefix("EPSG:")
    if not text.isdecimal() or not (1 <= int(text) <= 999999):
        raise ValueError("Provide a valid EPSG code, such as 4326 or 3857")
    try:
        return CRS.from_epsg(int(text))
    except Exception:
        raise ValueError("EPSG code is unknown or unsupported") from None


def stac_geometry(document: Mapping):
    """Extract the geometry of a STAC Item, GeoJSON geometry or Collection."""
    if not isinstance(document, Mapping):
        raise ValueError("Expected a STAC or GeoJSON object")
    value = document.get("geometry")
    if value is None and document.get("type") in (
        "Polygon", "MultiPolygon", "Point", "MultiPoint", "LineString",
        "MultiLineString", "GeometryCollection"
    ):
        value = document
    if value is not None:
        geom = shape(value)
    else:
        bbox = document.get("bbox")
        if bbox is None:
            boxes = document.get("extent", {}).get("spatial", {}).get("bbox", [])
            bbox = boxes[0] if boxes else None
        if not bbox or len(bbox) not in (4, 6):
            raise ValueError("Selected STAC document has no geometry or spatial extent")
        if len(bbox) == 6:
            bbox = [bbox[0], bbox[1], bbox[3], bbox[4]]
        geom = box(*[float(v) for v in bbox])
    if geom.is_empty or not geom.is_valid:
        raise ValueError("STAC geometry is empty or invalid")
    return geom


def drawn_polygon(points):
    """Turn map vertices (longitude, latitude) into a valid WGS84 polygon."""
    if len(points) < 3:
        raise ValueError("Draw at least three AOI vertices")
    coordinates = []
    for point in points:
        if len(point) < 2:
            raise ValueError("Invalid AOI coordinate")
        lon, lat = float(point[0]), float(point[1])
        if not (math.isfinite(lon) and math.isfinite(lat)
                and -180 <= lon <= 180 and -90 <= lat <= 90):
            raise ValueError("AOI coordinates must be valid EPSG:4326 lon/lat")
        coordinates.append((lon, lat))
    geom = Polygon(coordinates)
    if geom.is_empty or not geom.is_valid or geom.area == 0:
        raise ValueError("AOI is empty or self-intersecting")
    return geom


def to_wkt(geometry) -> str:
    return wkt.dumps(geometry, rounding_precision=9, trim=True)


def parse_wkt(text: str):
    if not text or len(text) > 250_000:
        raise ValueError("Paste a WKT geometry (maximum 250 KB)")
    try:
        geometry = wkt.loads(text)
    except Exception:
        raise ValueError("Invalid WKT geometry") from None
    if geometry.is_empty or not geometry.is_valid:
        raise ValueError("WKT geometry is empty or invalid")
    return geometry


def reproject(geometry, source_epsg: int | str, target_epsg: int | str):
    source, target = epsg_crs(source_epsg), epsg_crs(target_epsg)
    if source == target:
        return geometry
    transformer = Transformer.from_crs(source, target, always_xy=True)
    converted = transform(transformer.transform, geometry)
    if converted.is_empty or not converted.is_valid:
        raise ValueError("Reprojected geometry is invalid")
    if not all(math.isfinite(v) for v in converted.bounds):
        raise ValueError("Transformation produced non-finite coordinates")
    return converted


def as_geojson(geometry) -> str:
    return json.dumps(mapping(geometry), ensure_ascii=False, indent=2)


def search_bbox(geometry, source_epsg: int | str = 4326) -> str:
    geographical = reproject(geometry, source_epsg, 4326)
    west, south, east, north = geographical.bounds
    if not (-180 <= west <= east <= 180 and -90 <= south <= north <= 90):
        raise ValueError("AOI exceeds the WGS84 geographic bounding range")
    def format_coordinate(value):
        text = f"{value:.8f}".rstrip("0").rstrip(".")
        return "0" if text in ("", "-0") else text
    return ",".join(format_coordinate(value) for value in (west, south, east, north))


def drawn_multipolygon(rings):
    """Validate independent AOI rings and return Polygon or MultiPolygon."""
    if not rings:
        raise ValueError("Draw at least one AOI polygon")
    polygons = [drawn_polygon(ring) for ring in rings]
    if len(polygons) == 1:
        return polygons[0]
    geometry = MultiPolygon(polygons)
    if not geometry.is_valid:
        raise ValueError("AOI polygons must not overlap or share an edge")
    return geometry
