"""Bounded geocoding and spatial/date helpers for the single-window STAC search.

Only an explicit Find place click calls OpenStreetMap Nominatim. No remote
autocomplete, no credential forwarding, and no search terms in diagnostics.
"""
from __future__ import annotations

from datetime import date
import math
import httpx

GEOCODER = "https://nominatim.openstreetmap.org/search"
USER_AGENT = "TUI-Platform-STAC/1.0 (https://github.com/pmembari/tui-platform)"


def validate_bbox(values):
    """Validate WGS84 west,south,east,north; crossing the dateline is allowed."""
    try:
        box = [float(v) for v in (values.split(",") if isinstance(values, str) else values)]
    except (TypeError, ValueError):
        raise ValueError("Provide four WGS84 bbox coordinates") from None
    if (len(box) != 4 or not all(math.isfinite(v) for v in box)
            or not all(-180 <= v <= 180 for v in (box[0], box[2]))
            or not -90 <= box[1] < box[3] <= 90):
        raise ValueError("Use west,south,east,north in valid WGS84 degrees")
    if box[0] == box[2]:
        raise ValueError("Bounding box must have a nonzero longitude span")
    return box


def bbox_string(values):
    return ",".join(format(v, ".7f").rstrip("0").rstrip(".") for v in validate_bbox(values))


def bbox_feature(values):
    west, south, east, north = validate_bbox(values)
    rings = [(west, east)] if west < east else [(west, 180), (-180, east)]
    if not rings or any(a >= b for a, b in rings):
        raise ValueError("Invalid area crossing the antimeridian")
    polygons = [[[[a,south],[b,south],[b,north],[a,north],[a,south]]] for a,b in rings]
    geometry = ({"type": "Polygon", "coordinates": polygons[0]} if len(polygons) == 1
                else {"type": "MultiPolygon", "coordinates": polygons})
    return {"type":"Feature","properties":{"source":"search-area"},"geometry":geometry}


def grid_bbox(grid):
    """Bound the *visible* rendered map grid, excluding invalid polar samples."""
    if not isinstance(grid, list) or not grid:
        raise ValueError("Map extent unavailable; render the 2D map first")
    points = []
    for row_index, row in enumerate(grid):
        if not isinstance(row, list) or not row:
            continue
        if row_index not in (0, len(grid)-1):
            values = [row[0], row[-1]]
        else:
            values = row
        for item in values:
            if (isinstance(item, (list, tuple)) and len(item) >= 2
                    and all(isinstance(v, (int, float)) and math.isfinite(v) for v in item[:2])):
                points.append(item[:2])
    if not points:
        raise ValueError("Map extent unavailable; render the 2D map first")
    west, east = min(p[0] for p in points), max(p[0] for p in points)
    south, north = min(p[1] for p in points), max(p[1] for p in points)
    if west == east or south == north:
        raise ValueError("The visible map area is too small")
    return validate_bbox([west, south, east, north])


def date_filter(mode, days):
    """Return STAC datetime: day, UTC interval or <=31 nonconsecutive days."""
    items = sorted(set(date.fromisoformat(str(d)).isoformat() for d in days))
    if not items:
        raise ValueError("Select at least one acquisition date")
    if mode == "single":
        return items[0]
    if mode == "range":
        if len(items) != 2:
            raise ValueError("Select the beginning and end of the range")
        return items[0] + "T00:00:00Z/" + items[1] + "T23:59:59.999Z"
    if mode == "multiple":
        if len(items) > 31:
            raise ValueError("Select no more than 31 separate dates")
        return ",".join(items)
    raise ValueError("Unknown date selection mode")


def zoom_for_bbox(values, width=800, height=500):
    west, south, east, north = validate_bbox(values)
    lon_span = east - west if east > west else (east + 360 - west)
    lon_span = max(lon_span, .001)
    lat_span = max(north-south, .001)
    return max(0, min(17, math.log2(min(360*width/(512*lon_span),
                                       170*height/(512*lat_span)))))


async def geocode_place(query, *, client=None):
    """Resolve a place once on user action; return first bounded valid result."""
    query = query.strip() if isinstance(query, str) else ""
    if not 2 <= len(query) <= 150 or any(ord(char) < 32 for char in query):
        raise ValueError("Enter a place name between 2 and 150 characters")
    if client is None:
        async with httpx.AsyncClient(timeout=10, follow_redirects=False, trust_env=False) as owned:
            return await geocode_place(query, client=owned)
    response = await client.get(
        GEOCODER,
        params={"q": query, "format": "jsonv2", "limit": 1, "addressdetails": 0},
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    response.raise_for_status()
    results = response.json()
    if not isinstance(results, list):
        raise ValueError("Unexpected geocoding response")
    for item in results[:1]:
        if not isinstance(item, dict):
            continue
        try:
            south, north, west, east = [float(v) for v in item["boundingbox"]]
            box = validate_bbox([west, south, east, north])
        except (KeyError, ValueError, TypeError):
            continue
        label = str(item.get("display_name", query)).strip()[:130]
        return {"bbox": box, "label": label}
    raise ValueError("Place not found; try a different name or enter coordinates")

# Mission launch is only a fallback when a STAC collection does not advertise
# its actual temporal extent. Actual collection intervals take precedence.
MISSION_LAUNCHES = {
    "sentinel-1": "2014-04-03",
    "sentinel-2": "2015-06-23",
    "sentinel-3": "2016-02-16",
    "sentinel-5p": "2017-10-13",
    "sentinel-5": "2017-10-13",
}


def mission_start(collection_id):
    label = str(collection_id or "").strip().lower().replace("_", "-")
    for mission, launched in MISSION_LAUNCHES.items():
        if label == mission or label.startswith(mission + "-"):
            return launched
    return None


def collection_date_bounds(collection, *, today=None):
    """Return (earliest, latest, source) ISO days from a STAC Collection.

    A null interval end means that the catalog has no declared upper limit;
    the UI caps such intervals at today's date. This is coverage *extent*,
    not a guarantee of acquisitions on each intervening day.
    """
    if today is None:
        today = date.today()
    if not isinstance(collection, dict):
        return None
    temporal = (collection.get("extent") or {}).get("temporal") or {}
    intervals = temporal.get("interval") or []
    starts, ends = [], []
    has_open_end = False
    for interval in intervals:
        if not isinstance(interval, (list, tuple)) or len(interval) != 2:
            continue
        begin, finish = interval
        if begin:
            try:
                starts.append(date.fromisoformat(str(begin)[:10]))
            except ValueError:
                pass
        if finish:
            try:
                ends.append(date.fromisoformat(str(finish)[:10]))
            except ValueError:
                pass
        else:
            has_open_end = True
    if starts:
        first = min(starts)
        last = today if has_open_end or not ends else min(today, max(ends))
        if first <= last:
            return first.isoformat(), last.isoformat(), "STAC collection extent"
    launched = mission_start(collection.get("id") or collection.get("collection"))
    if launched and date.fromisoformat(launched) <= today:
        return launched, today.isoformat(), "Mission launch fallback"
    return None


def calendar_date_bounds(collections, *, today=None):
    """Combine selected collection extents; report source of the limits."""
    if today is None:
        today = date.today()
    bounds = [collection_date_bounds(c, today=today) for c in collections]
    bounds = [b for b in bounds if b]
    if bounds:
        first = min(b[0] for b in bounds)
        last = max(b[1] for b in bounds)
        source = ("STAC collection extent" if all(b[2] == "STAC collection extent" for b in bounds)
                  else "STAC extent / mission fallback")
        return {"min": first, "max": last, "source": source}
    # Without a collection there is no evidence for a mission-specific limit.
    return {"min": "1972-07-23", "max": today.isoformat(),
            "source": "No collection extent: broad historical selection"}



def normalize_search_datetime(value):
    """Validate a STAC Item Search date expression before network access."""
    from datetime import datetime
    text = str(value or "").strip()
    if not text:
        return ""
    def part(raw):
        if raw == "..":
            return raw
        try:
            if len(raw) == 10:
                return date.fromisoformat(raw).isoformat()
            if "T" in raw:
                datetime.fromisoformat(raw.replace("Z", "+00:00"))
                return raw
        except ValueError:
            pass
        raise ValueError("Use a valid ISO date or UTC datetime")
    if "," in text:
        days = [part(piece.strip()) for piece in text.split(",")]
        if len(days) > 31 or any(len(d) != 10 for d in days):
            raise ValueError("Choose at most 31 distinct ISO days")
        return ",".join(sorted(set(days)))
    if "/" in text:
        pieces = text.split("/")
        if len(pieces) != 2:
            raise ValueError("Date interval must contain one slash")
        beginning, end = [part(p.strip()) for p in pieces]
        if beginning != ".." and end != ".." and beginning[:10] > end[:10]:
            raise ValueError("Starting acquisition date must precede ending date")
        return beginning + "/" + end
    return part(text)


def search_result_summary(document):
    """Never mistake a STAC Catalog or Collection listing for matching items."""
    if not isinstance(document, dict) or not isinstance(document.get("features"), list):
        raise ValueError("STAC Item Search returned no FeatureCollection")
    features = document["features"]
    if any(not isinstance(item, dict) or item.get("type") != "Feature" for item in features):
        raise ValueError("Search returned invalid item features")
    matched = document.get("numberMatched")
    return {"returned": len(features),
            "matched": matched if type(matched) is int and matched >= 0 else None,
            "empty": len(features) == 0}

def parse_calendar_dates(mode, current):
    """Convert existing STAC datetime forms to editable ISO calendar dates."""
    current = str(current or "").strip()
    if mode == "multiple":
        parts = current.split(",")
    elif mode == "range":
        parts = current.split("/")
    else:
        parts = [current]
    days = []
    for part in parts:
        token = part.strip()[:10]
        try:
            if token:
                days.append(date.fromisoformat(token).isoformat())
        except ValueError:
            continue
    return sorted(set(days))[:31]
