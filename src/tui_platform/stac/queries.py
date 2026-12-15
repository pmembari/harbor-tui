"""Build optional STAC GET search extension parameters."""
import json
import math


def advanced_parameters(*, ids="", cloud="", platform="", query="", filter="", sort=""):
    params = {}
    if ids:
        params["ids"] = ",".join(v.strip() for v in ids.split(",") if v.strip())
    try:
        properties = json.loads(query) if query else {}
    except ValueError:
        raise ValueError("Custom Query must be valid JSON") from None
    if not isinstance(properties, dict) or any(
        not isinstance(v, dict) or not v for v in properties.values()
    ):
        raise ValueError("Query must map property names to operator objects")
    if cloud:
        try:
            number = float(cloud)
            if not math.isfinite(number) or not 0 <= number <= 100:
                raise ValueError()
        except ValueError:
            raise ValueError("Cloud cover must be between 0 and 100") from None
        properties.setdefault("eo:cloud_cover", {})["lte"] = number
    if platform:
        properties.setdefault("platform", {})["eq"] = platform
    if properties and filter:
        raise ValueError("Use either STAC Query properties or CQL2 filter, not both")
    if properties:
        params["query"] = json.dumps(properties, separators=(",", ":"), allow_nan=False)
    if filter:
        params["filter"] = filter
        params["filter-lang"] = "cql2-text"
    if sort:
        params["sortby"] = sort
    return params
