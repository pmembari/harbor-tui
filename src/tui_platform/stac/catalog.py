"""Bounded STAC document access, pagination and catalog-row formatting.

This module deliberately has no Textual widget dependencies. The legacy
stac_browser import path re-exports its API for downstream compatibility.
"""
from __future__ import annotations

import json
from urllib.parse import quote, urljoin, urlsplit
import httpx

DEFAULT_CATALOG = "https://earth-search.aws.element84.com/v1"
MAX_BYTES = 32 * 1024 * 1024
MAX_ROWS = 1020
BATCH_SIZE = 1000
PAGE_SIZE = 50
COLUMN_ROWS = PAGE_SIZE // 2
COLLECTION_PAGE_SIZE = 10
REQUEST_PAGE_SIZE = 200


def display_page_size(document):
    return COLLECTION_PAGE_SIZE if isinstance(document.get("collections"), list) else PAGE_SIZE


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


async def fetch_stac(url: str, *, max_bytes: int = MAX_BYTES, auth=None, client=None,
                     method="GET", json_body=None) -> dict:
    """Fetch bounded JSON with explicit redirect limits; never fetch assets."""
    current = resolve_href(url, url)
    if client is None:
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=False) as owned:
            return await fetch_stac(url, max_bytes=max_bytes, auth=auth, client=owned,
                                    method=method, json_body=json_body)
    if client is not None:
        for _ in range(4):
            headers = {"Accept": "application/geo+json, application/json"}
            if auth is not None:
                headers.update(await auth.headers(current))
            if method not in ("GET", "POST"):
                raise ValueError("Unsupported STAC request method")
            options = {"headers": headers}
            if method == "POST":
                if not isinstance(json_body, dict):
                    raise ValueError("POST STAC search requires a JSON object")
                options["json"] = json_body
            async with client.stream(method, current, **options) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    if method == "POST":
                        raise ValueError("POST STAC redirects are not followed")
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
                        raise ValueError("STAC document exceeds the 32 MiB preview limit")
                try:
                    if len(raw) >= 512 * 1024:
                        import asyncio
                        document = await asyncio.to_thread(json.loads, raw)
                    else:
                        document = json.loads(raw)
                except (ValueError, UnicodeDecodeError) as exc:
                    raise ValueError("Response is not valid STAC JSON") from exc
                if not isinstance(document, dict):
                    raise ValueError("Expected a JSON object")
                if not any(key in document for key in ("stac_version", "type", "collections", "features", "links")):
                    raise ValueError("Response does not look like a STAC document")
                return document
    raise ValueError("Too many STAC redirects")


async def fetch_batch(url, auth=None, limit=BATCH_SIZE, on_progress=None, *, fetcher=None):
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=False) as client:
        return await _fetch_batch(url, auth, limit, on_progress, client, fetcher=fetcher)


async def _fetch_batch(url, auth, limit, on_progress, client, *, fetcher=None):
    """Follow advertised GET pagination, retaining up to one batch."""
    fetcher = fetcher or fetch_stac
    document = await fetcher(url, auth=auth, client=client)
    key = next((k for k in ("features", "collections") if isinstance(document.get(k), list)), None)
    if key is None:
        return document
    entries = list(document[key])
    page = document
    current = url
    seen = {url}
    def snapshot():
        result = dict(document)
        result[key] = list(entries)
        result["links"] = [l for l in document.get("links", []) if l.get("rel") != "next"]
        for link in page.get("links", []):
            if link.get("rel") == "next":
                result["links"].append(dict(link, href=resolve_href(current, link["href"])))
        return result
    if on_progress:
        on_progress(snapshot())
    while len(entries) < limit:
        link = next((l for l in page.get("links", []) if l.get("rel") == "next" and l.get("method", "GET").upper() == "GET"), None)
        if not link:
            break
        target = resolve_href(current, link["href"])
        if target in seen:
            break
        seen.add(target)
        try:
            following = await fetcher(target, auth=auth, client=client)
        except (ValueError, httpx.HTTPError):
            break
        extra = following.get(key, [])
        if not extra:
            break
        # Do not discard entries from a server page that crosses the batch boundary.
        if len(entries) + len(extra) > limit:
            break
        entries.extend(extra)
        page, current = following, target
        if on_progress:
            on_progress(snapshot())
    result = dict(document)
    result[key] = entries
    result["links"] = [l for l in document.get("links", []) if l.get("rel") != "next"]
    for link in page.get("links", []):
        if link.get("rel") == "next":
            result["links"].append(dict(link, href=resolve_href(current, link["href"])))
    return result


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


def next_batch_url(document: dict, base: str) -> str | None:
    """Return a server-provided GET pagination URL, if available."""
    for link in document.get("links", []) or []:
        if not isinstance(link, dict) or link.get("rel") != "next":
            continue
        if str(link.get("method", "GET")).upper() != "GET":
            continue
        try:
            return resolve_href(base, link.get("href", ""))
        except ValueError:
            continue
    return None


def catalog_rows(document: dict, url: str, *, limit=BATCH_SIZE) -> list[dict]:
    """Build bounded, navigable rows for common STAC catalogs and API responses."""
    rows: list[dict] = []
    collections = document.get("collections")
    if isinstance(collections, list):
        for collection in collections[:limit]:
            if not isinstance(collection, dict):
                continue
            name = str(collection.get("id") or collection.get("title") or "Collection")
            fallback = urlsplit(url)._replace(query="", fragment="").geturl().rstrip("/") + "/" + quote(name, safe="")
            rows.append({
                "kind": "Collection", "title": str(collection.get("title") or name),
                "href": _self_url(collection, url, fallback),
                "details": collection, "navigate": True,
                "inline": collection if any(isinstance(link,dict) and link.get("rel") in ("items","child","item","data") for link in collection.get("links",[])) else None,
            })
    features = document.get("features")
    if isinstance(features, list):
        for feature in features[:limit]:
            if not isinstance(feature, dict):
                continue
            name = str(feature.get("id") or "Item")
            fallback = urlsplit(url)._replace(query="", fragment="").geturl().rstrip("/") + "/" + quote(name, safe="")
            rows.append({
                "kind": "Item", "title": name,
                "href": _self_url(feature, url, fallback),
                "details": feature, "navigate": True, "inline": feature,
            })
    # Listings handle their continuation link with the Next button rather
    # than showing a fake extra entry on a 21st results page.
    has_entries = isinstance(collections, list) or isinstance(features, list)
    rels = {"child": "Catalog", "item": "Item", "collection": "Collection",
            "data": "Collections", "items": "Items"}
    if has_entries:
        return rows
    rels["next"] = "Next page"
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
        label = str(link.get("title") or "").strip()
        if not label or label.casefold() in ("child", "collection", "item", "data", "items", "next", "link"):
            label = urlsplit(href).path.rstrip("/").split("/")[-1] or kind
        rows.append({
            "kind": kind, "title": label,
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



def append_listing_rows(source, rows, page, url):
    """Append unique server rows and retain absolute continuation/self links.

    The current document object stays stable, allowing a background prefetch
    to add pages without invalidating the inspector or current selection.
    """
    next_url = next_batch_url(page,url)
    seen = {row["href"] for row in rows}
    fresh = []
    for row in catalog_rows(page,url,limit=max([BATCH_SIZE]+[len(page[k]) for k in ("features","collections") if isinstance(page.get(k),list)])):
        if row["href"] not in seen:
            fresh.append(row)
            seen.add(row["href"])
    rows.extend(fresh)
    for key in ("features","collections"):
        if isinstance(source.get(key),list) and isinstance(page.get(key),list):
            for row in fresh:
                item = dict(row["details"])
                item["links"] = [link for link in item.get("links",[]) if isinstance(link,dict) and link.get("rel")!="self"]
                item["links"].append({"rel":"self","href":row["href"]})
                source[key].append(item)
            source["links"] = [link for link in source.get("links",[]) if isinstance(link,dict) and link.get("rel")!="next"]
            if next_url:
                source["links"].append({"rel":"next","href":next_url})
            break
    return next_url, len(fresh)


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




async def stage_listing_batch(document, url, read_page, *, rows=None, continuation=None,
                              limit=BATCH_SIZE, on_progress=None):
    """Build one metadata batch off-screen and publish it atomically.

    All nested item/collection metadata, assets and links are retained. The
    original document and rows remain untouched during pagination, including
    on cancellation. No detail/asset request is made for listed features.
    Retain whole server pages when a page crosses the target, rather than
    silently dropping items. The next URL can be used only on explicit demand.
    """
    import asyncio
    source = {**document, **{k: list(document[k]) for k in ("features","collections","links")
                             if isinstance(document.get(k), list)}}
    listing = any(isinstance(source.get(k), list) for k in ("features","collections"))
    if rows is None:
        count = max([limit] + [len(source[k]) for k in ("features","collections")
                               if isinstance(source.get(k), list)])
        staged = await asyncio.to_thread(catalog_rows, source, url, limit=count)
        next_url = next_batch_url(source, url) if listing else None
        target = limit
    else:
        staged = list(rows)
        next_url = continuation if listing else None
        target = len(staged) + limit
    seen = {url}
    error = None
    if on_progress and listing:
        on_progress(len(staged), target)
    expected_key = next((k for k in ("features","collections") if isinstance(source.get(k), list)), None)
    for _ in range(100):
        if not next_url or len(staged) >= target:
            break
        if next_url in seen:
            next_url = None
            error = "Repeated continuation link"
            break
        page_url = next_url
        try:
            page = await read_page(page_url)
            if not isinstance(page.get(expected_key), list):
                raise ValueError("Continuation is not a matching listing")
            next_url, _ = await asyncio.to_thread(append_listing_rows, source, staged, page, page_url)
        except (ValueError, httpx.HTTPError, OSError) as exc:
            # Preserve the last successful batch and its retry cursor.
            next_url = page_url
            error = type(exc).__name__
            break
        seen.add(page_url)
        if on_progress:
            on_progress(len(staged), target)
        await asyncio.sleep(0)
    if listing:
        # Keep a canonical continuation on the aggregate document for Back.
        source["links"] = [l for l in source.get("links", []) if isinstance(l,dict) and l.get("rel") != "next"]
        if next_url:
            source["links"].append({"rel":"next","href":next_url})
    return source, staged, next_url, error


def graphic_href(value):
    """Keep transient authorization query strings out of browser metadata."""
    from urllib.parse import parse_qsl
    if not isinstance(value, str) or not value.lower().startswith(("http://", "https://", "s3://", "gs://")):
        return value
    try:
        parts = urlsplit(value)
        if parts.username is not None or parts.password is not None:
            return "[credential-bearing URL withheld]"
        keys = {k.lower() for k, _ in parse_qsl(parts.query, keep_blank_values=True)}
        if any(k.startswith(("x-amz-", "x-goog-")) or
               k in {"sig", "signature", "token", "access_token", "auth", "authorization", "awsaccesskeyid"}
               for k in keys):
            return parts._replace(query="", fragment="").geturl()
    except ValueError:
        return "[invalid URL withheld]"
    return value


def graphic_metadata(value):
    """Browser-safe local detail tree; original documents remain in Python."""
    if isinstance(value, dict):
        return {k: graphic_metadata(v) for k,v in value.items()
                if str(k).lower() not in ("authorization", "password", "access_token", "secret_access_key", "session_token")}
    if isinstance(value, list):
        return [graphic_metadata(v) for v in value]
    return graphic_href(value)
