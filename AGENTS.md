# Agent instructions

## Mandatory single-window UI

- Never open a new desktop window, browser window, Textual Screen or ModalScreen for application actions, menus, dialogs, settings, logs, diagnostics, or credential management.
- Implement these features as inline controls or foreground overlay widgets mounted within the existing workspace and existing screen. Preserve the active workspace and its state.
- Close overlays in place and restore focus. Do not launch external applications or windows unless the user explicitly requests an exception. The existing native docked IDE is a legacy exception; do not create additional IDE windows without explicit approval.
- Keep credentials masked by default, reveal only on explicit user action, automatically remask, and never write secrets to logs or diagnostics.
- Verify new UI changes against these rules before committing.

## Apps launcher
- Apps opens the installed application icon grid first. Highlight VS Code as the default tile, but never automatically launch or install VS Code, code-server, or any desktop application. Launch only after explicit user selection.

## Global information and IDE configuration
- Keep sanitized view information, logs, persistent action history and diagnostics copyable from every workspace. Never export credentials or raw subprocess output.
- Keep runtime configuration under VS Code, not the legacy editor. Install only on explicit request. Use inline panels, never new windows for controls.

## Universal application docking
- All desktop applications use the same measured viewport and window tracking controller. VS Code differs only in runtime configuration.
- Preserve window identity across app switches. Never intentionally leave an oversized docked window overlapping the workspace; hide it and explain the constraint if native resizing fails.
- Do not silently launch an independent fallback window. Embedded rendering fallback requires explicit implementation and testing.

## STAC previews and source independence
- The externally shared render-me archive is only a conceptual reference. Never copy, port, vendor, or import any of its implementation.
- Implement STAC thumbnails and map overlays independently from published STAC metadata conventions and existing project code.
- Prefer bounded preview HTTP streams, lazily rendered visible rows, small HTTP-range COG reads and reusable local thumbnails. Never download complete satellite products to populate a list.
- Do not place non-georeferenced JPEG thumbnails directly on the geographic map. Overlay only data with an authoritative source CRS and transform.
- Preserve the original footprint selection state and the single-window Kitty interface.

## STAC asset previews and map navigation
- Let users choose thumbnail, overview, STAC Render Extension, RGB composite or bounded COG overview. Do not invent imagery for an asset lacking valid georeferencing.
- Inherited STAC credentials are allowed only for origins trusted by the STAC profile. Explicit Bearer/Basic credentials require an exact user-specified HTTPS asset origin; do not forward them to redirects or other providers.
- Never send asset credentials or temporary AWS presigned URLs into Chromium page state, diagnostics, raw logs or persistent private thumbnail caches. Destroy temporary GDAL header files after every read. Do not perform full-product downloads to render a preview.
- Keep the map navigation surface small, transparent outside individually drawn controls and interactive through the existing map state; do not use clipped single-row Textual buttons for the navigation pad.
