# Python package architecture

The project is a **single-window Textual application**. Organize by feature responsibility, not by widget type. Existing public imports and CLI entry points stay stable while the internals are migrated incrementally.

| Package | Responsibility | Current legacy modules |
| --- | --- | --- |
| `aws/` | S3 explorer, raster workflows, cloud services and terrain | Already grouped; split `aws/app.py` by UI section in a separate tested change |
| `harbor/` | Harbor registry API, authentication and explorer | Already grouped |
| `stac/` | STAC search, spatial queries, previews, overlays, catalog browser | `stac_*.py` |
| `code/` | Code Space, embedded Chromium transport, native IDE and VS Code bridge | `code_*.py`, `ide_stream.py`, `native_code_space.py`, `native_vscode.py`, `vscode_tui_launcher.py` |
| `croft/` | Croft runtime, extensions, marketplace and VS Code compatibility | `croft_*.py` |
| `chromium/` | Reusable compact Chromium-inspired widgets and theme | `chromium_*.py` |
| `desktop/` | Apps launcher, icon assets, host app integration and docking | `app_icons.py`, `desktop_apps.py`, `dock_cli.py`, `host_apps*.py`, `native_dock.py` |
| `geo/` | Geometry transformations and geospatial app UI | `geo_*.py` |
| `shared/` | Runtime logs, preferences, shortcuts, clipboard, action palette and UI utilities | Cross-feature modules |

## Stability rules

1. Preserve `tui_platform.cli:main`, `tui_platform.harbor.cli:main`, `tui_platform.croft_*:main`, and the imports explicitly exercised in `tests/test_package_structure.py`.
2. Avoid heavy imports in the new package `__init__.py` modules. Importing a package must not open browser windows or initialize external services.
3. Move **one feature at a time**. Update internal relative imports; keep the old module as a compatibility re-export only when import identity and monkeypatching behavior are proven safe.
4. Keep credentials session-only and redacted. Keep the existing single-window overlay policy defined in `AGENTS.md`.
5. Do not mix runtime processes, browser transport, data services and Textual widgets in the same new module.
6. Verify each migration with `python -m compileall -q src/tui_platform`, `pytest -q`, and packaging / CLI smoke tests.

## Recommended next migrations

- **STAC first:** move pure `stac_queries`, `stac_spatial_search` and asset access helpers into `stac/`, then preview widgets, then split `stac_browser.py` by search, result table, calendar and map controllers.
- **Code Space second:** separate runtime setup / transport from IDE widget composition. Avoid changing frame buffering or mouse/keyboard dispatch while relocating.
- **AWS third:** split `aws/app.py` into login, explorer, preview and operation controllers, with explicit state ownership. This is a riskier change because the integrated workspace subclasses its UI.
- **Workspace last:** reduce `workspace.py` to lifecycle, navigation and state coordination, delegating Harbor pane, STAC pane and Code Space pane to feature controllers.

## Current migration state

The feature package boundaries are now declared with lightweight `__init__.py` files. **Implementation files have deliberately not yet been moved.** This is a non-breaking first phase; the next phase is mechanical migration with import and behavior tests. Avoid interpreting the declared feature packages as completed module relocation.

## Phase 2 — STAC helper relocation

The pure query and spatial/date helper implementations now live in `stac/queries.py` and `stac/spatial_search.py`. The top-level modules `stac_queries.py` and `stac_spatial_search.py` are backwards-compatible import wrappers. Do not remove them while project imports or downstream clients still depend on the old paths. Remaining stateful STAC UI modules stay in their existing locations until tested migration.

## Phase 3 — catalog service extraction

`stac/catalog.py` now owns bounded STAC HTTP access, safe URL resolution, GET pagination, catalog row formatting and summary strings. `stac_browser.py` still exposes the same functions, constants, and Textual widget classes; legacy users can continue importing from that module. Keep STAC network/authentication protections intact, including redirect and byte limits. Regression tests in `tests/test_stac_catalog.py` check API identity, pagination, unsafe link rejection and POST redirect behavior. The remaining STAC browser UI classes and graphics widgets are not yet extracted.

## Phase 4 — inline STAC component extraction

`stac/calendar.py` now owns the acquisition calendar popover; `stac/profiles.py` owns the authentication profile form; `stac/controls.py` owns menu, table and zoom widgets; and `stac/tooltips.py` owns the contextual help registry. The original widget classes and tooltips are imported in `stac_browser.py` to preserve the established public module API. Widgets look up the browser class lazily where necessary to avoid circular dependencies. These are still inline Textual widgets, not independent windows or screens. The main stateful `StacBrowser` class remains in the legacy module for an independent, more thoroughly tested extraction.

## Phase 5 — STAC controller mixins

The existing `StacBrowser` remains the only Textual STAC browser widget. Its search, map interaction/rendering, preview authorization, and result selection/pagination methods are now grouped in `stac/search_controller.py`, `stac/map_controller.py`, `stac/preview_controller.py`, and `stac/results_controller.py`. These are ordinary Python mixins with no new app instances or windows; they share the original browser state and preserve the original method names. Local imports in relocated methods must use `..` for top-level `tui_platform` modules. The inline STAC menu import paths in `stac/controls.py` were corrected. A syntax error in the VS Code test suite that prevented all pytest collection was also repaired. CI regression tests enforce class identity and module paths.

## Root layout (phase 6)

The direct `src/tui_platform/` directory now contains seven Python files: `__init__.py`, `__about__.py`, `app.py`, `cli.py`, `workspace.py`, `stac_browser.py`, and `chromium_controls.py`. Feature implementations are under `code/`, `croft/`, `desktop/`, `chromium/`, `shared/`, `geo/`, and `stac/`; existing `aws/` and `harbor/` packages and bundled assets remain in place. The compatibility importer in `shared/legacy_imports.py` lazily redirects historical `tui_platform.<module>` imports to the feature package while preserving module identity and test monkeypatches. No heavy UI imports happen at package initialization, and package entrypoints remain at the root.

During migration, do not add new root-level implementation modules. New code belongs in its feature package. Avoid package-relative paths for checked-in resources: use the top-level `tui_platform` assets directory or importlib.resources. Do not remove legacy import names without updating consumers, scripts, and tests. Run `python -m compileall -q src` and `hatch run test:test` after changes.
