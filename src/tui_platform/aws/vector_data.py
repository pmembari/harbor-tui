"""Convert supported geographic files to WGS84 GeoJSON for map display."""
import csv
import json
import math
from pathlib import Path

LIMIT = 50000

def read_vector(path):
    suffix = Path(path).suffix.lower()
    if suffix in (".parquet", ".geoparquet"):
        try:
            import geopandas as gpd
            import pyarrow.parquet as pq
        except ImportError as exc:
            raise ValueError("GeoParquet requires geopandas and pyarrow in the application environment") from exc
        if pq.ParquetFile(path).metadata.num_rows > LIMIT:
            raise ValueError("Vector preview exceeds 50,000 features")
        frame = gpd.read_parquet(path)
        if frame.crs is None:
            raise ValueError("GeoParquet has no coordinate reference system")
        return json.loads(frame.to_crs("EPSG:4326").to_json(drop_id=True))
    if suffix in (".geojson", ".json"):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if data.get("type") != "FeatureCollection" or len(data.get("features", [])) > LIMIT:
            raise ValueError("Expected a GeoJSON FeatureCollection with at most 50,000 features")
        return data
    features = []
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        names = {name.strip().lower():name for name in reader.fieldnames or []}
        lon = next((names[k] for k in ("longitude","lon","lng") if k in names), None)
        lat = next((names[k] for k in ("latitude","lat") if k in names), None)
        if not lon or not lat:
            raise ValueError("CSV requires WGS84 latitude and longitude columns")
        for i, row in enumerate(reader):
            if i >= LIMIT:
                raise ValueError("Vector preview exceeds 50,000 rows")
            try:
                x,y = float(row[lon]),float(row[lat])
            except (ValueError, TypeError):
                continue
            if math.isfinite(x) and math.isfinite(y) and -180 <= x <= 180 and -90 <= y <= 90:
                features.append({"type":"Feature","geometry":{"type":"Point","coordinates":[x,y]},"properties":{k:v for k,v in row.items() if k not in (lon,lat) and k is not None}})
    if not features:
        raise ValueError("No valid geographic coordinates found")
    return {"type":"FeatureCollection","features":features}
