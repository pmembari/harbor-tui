"""Safe per-asset STAC preview selection and HTTP access policy.

Secrets are session-only. Authentication is limited to one explicit HTTPS
origin; inherited STAC credentials retain the stricter StacAuth origin rule.
"""
from __future__ import annotations

import base64
from urllib.parse import urlsplit

from ..stac_thumbnails import candidates, public_url


SOURCES = frozenset({"auto", "thumbnail", "overview", "renders", "rgb", "cog"})
AUTH_MODES = frozenset({"inherit", "public", "bearer", "basic", "signed", "aws"})


def selected_candidates(item: dict, item_url: str, source: str = "auto") -> list[dict]:
    """Filter independent STAC candidate generators without URL inference."""
    if source not in SOURCES and source != "list-image":
        raise ValueError("Unsupported preview source")
    options = candidates(item, item_url)
    if source == "auto":
        return options
    if source == "list-image":
        return [c for c in options if c["kind"] == "image"][:2]
    if source in ("thumbnail", "overview"):
        expected = source
        return [c for c in options if c["kind"] == "image" and any(
            expected in (str(k).lower(), str(a.get("rel", "")).lower(),
                         *(str(role).lower() for role in a.get("roles") or []))
            for k, a, _ in c["assets"])]
    if source == "renders":
        return [c for c in options if c["kind"] == "raster" and c.get("render", {}).get("name")]
    if source == "rgb":
        return [c for c in options if c["kind"] == "raster" and len(c["assets"]) == 3]
    return [c for c in options if c["kind"] == "raster" and len(c["assets"]) == 1]


def validate_origin(raw: str) -> str:
    parsed = urlsplit(raw.strip())
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or
            parsed.password or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
        raise ValueError("Enter a trusted HTTPS asset origin without path or credentials")
    if not public_url(raw, raw):
        raise ValueError("Asset origin must use a public HTTPS hostname")
    return "https://" + parsed.netloc.lower()


def matching_origin(url: str, configured: str) -> bool:
    if not configured:
        return False
    parsed = urlsplit(url)
    return (parsed.scheme == "https" and
            "https://" + parsed.netloc.lower() == configured)


def explicit_headers(url: str, config: dict, secrets: dict) -> dict:
    mode = config.get("auth", "inherit")
    if mode not in ("bearer", "basic") or not matching_origin(url, config.get("origin", "")):
        return {}
    if mode == "bearer" and secrets.get("token"):
        return {"Authorization": "Bearer " + secrets["token"]}
    if mode == "basic" and secrets.get("username") is not None and secrets.get("password"):
        pair = (secrets["username"] + ":" + secrets["password"]).encode("utf-8")
        return {"Authorization": "Basic " + base64.b64encode(pair).decode("ascii")}
    return {}


def sign_declared_s3_assets(item: dict, profile: str = "") -> dict:
    """Sign *only* S3 assets declared in a STAC Item, without changing source."""
    from copy import deepcopy
    from urllib.parse import unquote
    import boto3

    result = deepcopy(item)
    client = None
    for asset in (result.get("assets") or {}).values():
        if not isinstance(asset, dict):
            continue
        href = asset.get("href")
        if not isinstance(href, str) or not href.startswith("s3://"):
            continue
        address = urlsplit(href)
        bucket, key = address.netloc, unquote(address.path.lstrip("/"))
        if (not bucket or not key or address.username or address.password
                or address.query or address.fragment):
            continue
        if client is None:
            session = boto3.Session(profile_name=profile or None)
            client = session.client("s3")
        signed = client.generate_presigned_url(
            "get_object", Params={"Bucket": bucket, "Key": key}, ExpiresIn=600)
        if public_url(signed, signed):
            asset["href"] = signed
    return result
