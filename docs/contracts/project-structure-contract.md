# Project structure contract

All Python implementation code belongs under `src/tui_platform`. The shared launcher, CLI and version live at the package root; Harbor Registry provider code belongs in `src/tui_platform/harbor/` and AWS/S3 provider code in `src/tui_platform/aws/`. Keep provider-specific imports within their respective packages, with only explicit shared dependencies between them. Tests belong under `tests`, documentation under `docs`, and build configuration at the repository root. CI belongs under `.github/workflows`. Never commit credentials, downloaded artifacts, local logs or virtual environments.

The published distribution is `tui-platform` (renamed from `harbor-tui`); the entry-point commands `harbor-tui`, `tui-platform`, and `ptui` remain supported. Avoid reintroducing a separate top-level `src/harbor_tui` implementation package.
