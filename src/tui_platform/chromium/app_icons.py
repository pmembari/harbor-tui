"""Chromium high-DPI raster pass for application icons.

A whole page of visible icon artwork is composited in ONE headless browser
screenshot, not one browser per app. Original transparent PNGs are kept as the
fallback if Chromium is unavailable. The page has no external resources.
"""
from __future__ import annotations

import asyncio
import base64
import io

from PIL import Image

from ..app_icons import launcher_image_for_app

CSS_ICON_SIZE = 96
DEVICE_SCALE = 2


async def render_icons_with_chromium(items):
    if not items:
        return {}
    from playwright.async_api import async_playwright

    sources = []
    for item in items:
        source = launcher_image_for_app(item)
        stream = io.BytesIO()
        source.save(stream, format="PNG", optimize=True)
        sources.append(base64.b64encode(stream.getvalue()).decode("ascii"))

    html = (
        "<!doctype html><meta charset='utf-8'>"
        "<style>*,*::before,*::after{box-sizing:border-box}"
        "html,body{margin:0;padding:0;background:transparent}"
        "main{display:flex;gap:0;align-items:flex-start}"
        "img{display:block;width:96px;height:96px;object-fit:contain;"
        "image-rendering:auto;user-select:none}</style><main>" +
        "".join('<img src="data:image/png;base64,' + src + '">' for src in sources) +
        "</main>"
    )
    async with async_playwright() as driver:
        browser = await driver.chromium.launch(headless=True)
        try:
            page = await browser.new_page(
                viewport={"width": CSS_ICON_SIZE * len(items), "height": CSS_ICON_SIZE},
                device_scale_factor=DEVICE_SCALE,
                reduced_motion="reduce",
            )
            await page.set_content(html, wait_until="load", timeout=10_000)
            shot = await page.screenshot(type="png", omit_background=True, timeout=10_000)
            await page.close()
        finally:
            await browser.close()

    with Image.open(io.BytesIO(shot)) as rendered:
        composite = rendered.convert("RGBA")
    size = CSS_ICON_SIZE * DEVICE_SCALE
    return {
        item["id"]: composite.crop((i * size, 0, (i + 1) * size, size))
        for i, item in enumerate(items)
    }
