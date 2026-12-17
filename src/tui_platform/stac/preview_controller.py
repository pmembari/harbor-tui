"""STAC preview configuration and secured asset access controller."""
from __future__ import annotations
import asyncio
import httpx
from textual.widgets import Input, Select, Static

class StacPreviewController:
    """Mixin implemented by the unified STAC browser; no separate app or window."""

    def _apply_preview_settings(self):
        """Keep explicit asset credentials in memory only, never in the browser payload."""
        from ..stac_asset_access import SOURCES, AUTH_MODES, validate_origin
        source = self.query_one("#stac-preview-source", Select).value
        mode = self.query_one("#stac-preview-auth", Select).value
        message = self.query_one("#stac-preview-result", Static)
        if source not in SOURCES or mode not in AUTH_MODES:
            message.update("Select a valid preview source and authentication method.")
            return False
        origin = ""
        secrets = {}
        if mode in ("bearer", "basic"):
            try:
                origin = validate_origin(self.query_one("#stac-preview-origin", Input).value)
            except ValueError:
                message.update("Enter the trusted asset HTTPS origin first.")
                return False
            token = self.query_one("#stac-preview-token", Input).value
            username = self.query_one("#stac-preview-user", Input).value
            password = self.query_one("#stac-preview-password", Input).value
            if (mode == "bearer" and not token) or (mode == "basic" and not password):
                message.update("Enter the chosen authentication credentials.")
                return False
            if any("\r" in v or "\n" in v for v in (token, username, password)):
                message.update("Credentials may not contain line breaks.")
                return False
            secrets = {"token": token, "username": username, "password": password}
        profile = self.query_one("#stac-preview-aws-profile", Input).value.strip()
        if "\r" in profile or "\n" in profile:
            message.update("Invalid AWS profile name.")
            return False
        new_settings = {"source": source, "auth": mode, "origin": origin, "profile": profile}
        changed = new_settings != self.preview_settings or secrets != self.preview_secrets
        self.preview_settings = new_settings
        self.preview_secrets.clear()
        self.preview_secrets.update(secrets)
        if changed:
            self.preview_version += 1
            self._reset_layers()
            self._refresh_map_view()
        self._graphic_refresh()
        message.update("Preview settings applied. Open Collections / Items to view thumbnails.")
        return True

    async def preview_asset_item(self, item):
        if self.preview_settings.get("auth") != "aws":
            return item
        from ..stac_asset_access import sign_declared_s3_assets
        return await asyncio.to_thread(
            sign_declared_s3_assets, item, self.preview_settings.get("profile", ""))

    async def preview_asset_headers(self, url):
        """Authorization cannot escape the configured profile or explicit origin."""
        from ..stac_asset_access import explicit_headers
        mode = self.preview_settings.get("auth", "inherit")
        if mode == "inherit" and self.auth is not None:
            return await self.auth.headers(url)
        return explicit_headers(url, self.preview_settings, self.preview_secrets)

    async def _test_preview_asset(self):
        from ..stac_asset_access import selected_candidates
        status = self.query_one("#stac-preview-result", Static)
        index = self.selected_index
        if index is None or index >= len(self.rows) or self.rows[index]["kind"] != "Item":
            status.update("Select a STAC Item before testing asset access.")
            return
        row = self.rows[index]
        try:
            preview_item = await self.preview_asset_item(row.get("details") or {})
        except Exception:
            status.update("AWS credential profile unavailable or signing failed.")
            return
        options = selected_candidates(preview_item, row["href"],
                                       self.preview_settings["source"])
        if not options:
            status.update("No asset matches this preview source.")
            return
        url = options[0]["assets"][0][2]
        try:
            headers = await self.preview_asset_headers(url)
            headers = {"Range": "bytes=0-0", **headers}
            async with httpx.AsyncClient(timeout=8, follow_redirects=False, trust_env=False) as client:
                async with client.stream("GET", url, headers=headers) as response:
                    code = response.status_code
            if code in (200, 206):
                status.update("Asset is reachable. HTTP " + str(code) + ".")
            elif code in (401, 403):
                status.update("Asset access denied. Check the asset origin and credentials.")
            elif code in (301,302,303,307,308):
                status.update("Asset redirects elsewhere; automatic credential forwarding is disabled.")
            else:
                status.update("Asset returned HTTP " + str(code) + ".")
        except Exception:
            status.update("Asset request failed. Check connectivity, permissions, or signed URL expiry.")

