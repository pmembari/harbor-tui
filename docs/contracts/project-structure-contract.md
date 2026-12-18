# Project structure contract

All Python implementation code belongs under `src/tui_platform`. The shared launcher, CLI and version live at the package root; Harbor Registry provider code belongs in `src/tui_platform/harbor/` and AWS/S3 provider code in `src/tui_platform/aws/`. Keep provider-specific imports within their respective packages, with only explicit shared dependencies between them. Tests belong under `tests`, documentation under `docs`, and build configuration at the repository root. CI belongs under `.github/workflows`. Never commit credentials, downloaded artifacts, local logs or virtual environments.

The published distribution is `tui-platform` (renamed from `harbor-tui`); the entry-point commands `harbor-tui`, `tui-platform`, and `ptui` remain supported. Avoid reintroducing a separate top-level `src/harbor_tui` implementation package.

## Naming convention

Use suffix-based identifiers: `<component>_platform` in Python and environment-variable names, and `<component>-platform` for CLI and UI identifiers. The primary Python package is `tui_platform`, the distribution and launcher are `tui-platform`, and `ptui` remains a short alias. Avoid introducing `platform_<component>` or `platform-<component>` identifiers. Keep the legacy `harbor-tui` command only as a Harbor-specific compatibility entry point. Historical Git tags and releases remain immutable records of earlier project naming.
