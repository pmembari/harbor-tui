# TUI Platform

A unified terminal workspace for Harbor OCI registries, AWS/S3 storage and GeoKit mapping, with a scriptable platform engineering CLI.

## Start here

- [Unified workspace](tutorials/unified-workspace.md): authentication and platform switching.
- [GeoKit mapping](tutorials/geokit.md): raster, vector and 3D Earth workflows.

- [First session](tutorials/first-session.md): connect, browse and pull.
- [Artifact workflows](tutorials/artifact-workflows.md): image, CWL and Helm examples.
- [Platform engineering workflows](tutorials/workflows-platform.md): create, publish, promote, scan and retire artifacts safely.
- [Installation and usage](operations/local-execution.md): operational setup.
- [CLI reference](reference/cli.md): interactive arguments and shortcuts.
- [Management CLI](reference/management-cli.md): commands, write safeguards and JSON output.
- [Capability matrix](reference/capabilities.md): current features and roadmap.
- [Design decisions](explanation/design-decisions.md): motivation and development history.
- [Dual-mode design](explanation/dual-mode.md): interactive discovery and automation.
- [Architecture](explanation/index.md): algorithms and component boundaries.

The current release is an early development version. Examples use fictional registry names and do not expose private inventory. Browsing and inventory queries are read-only. Management operations require explicit approval and verified permissions; CLI writes require `--yes`.
