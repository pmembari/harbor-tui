# Unified TUI Platform workspace

Running `tui-platform`, `ptui`, or `tui-platform aws` now opens the explorer
directly. The toolbar's **Harbor** and **S3 Storage** controls switch views
without restarting Textual or discarding the other platform's explorer state.

Select **Authentication** to expand a connection panel within the explorer.
For S3, choose the default AWS chain, a named profile, environment credentials,
an existing SSO profile, or direct session-only access keys. A custom HTTPS
S3 endpoint and known bucket can be entered without listing all buckets.
For Harbor, use the Docker credential store, environment variables, or a
username and CLI secret. Secrets are never written to connection history.

The bottom Terminal/Logs pane stays mounted while switching platforms.
S3 retains its existing raster preview, AOI editor and cooperative Stop
operation. The Harbor pane reuses the established project/repository/artifact
navigation, management, pull, registry tree and reconnect actions.

Keyboard: **Ctrl+1** Harbor, **Ctrl+2** S3, **Ctrl+A** authentication,
**Ctrl+J** Terminal, **Ctrl+G** Stop, **Ctrl+K** contextual operations.
Explicit Harbor CLI commands and the legacy `harbor-tui` command retain
their existing command-line behavior.

The old `WorkspaceMenu` and `AwsLogin` classes remain importable for
compatibility with downstream integrations, but are no longer part of the
default user journey.

## STAC

Select **STAC** in the top toolbar to browse public catalogs and STAC API collections/items in a lightweight, read-only workspace pane. The Harbor and S3 sessions remain unchanged. See [STAC Browser](stac-browser.md).

## GeoKit

Double-click a raster to open the map. Expand Explorer and GeoKit sections to manage layers and map controls. See the [GeoKit guide](geokit.md) for local COG caching, 3D setup and vector support.
