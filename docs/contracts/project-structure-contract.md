# Project structure contract

All Python implementation code belongs under `src/platform_tui`. The shared launcher, CLI and version live at the package root; Harbor Registry provider code belongs in `src/platform_tui/harbor/` and AWS/S3 provider code in `src/platform_tui/aws/`. Keep provider-specific imports within their respective packages, with only explicit shared dependencies between them. Tests belong under `tests`, documentation under `docs`, and build configuration at the repository root. CI belongs under `.github/workflows`. Never commit credentials, downloaded artifacts, local logs or virtual environments.

The published distribution remains `harbor-tui`; the entry-point commands `harbor-tui`, `platform-tui`, and `ptui` remain supported. Avoid reintroducing a separate top-level `src/harbor_tui` implementation package.
