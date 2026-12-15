"""Lazy compatibility for the historical tui_platform.<module> imports.

Moved implementations live in feature packages.  Redirect only the known
legacy names, without importing every Textual widget during package startup.
The alias and its new path share one module object (including monkeypatches).
"""

import importlib
import importlib.abc
import importlib.util
import sys

_MOVED = {
    "app_icons": "desktop.app_icons",
    "browser_view": "desktop.browser_view",
    "chromium_app_icons": "chromium.app_icons",
    "chromium_theme": "chromium.theme",
    "clipboard": "shared.clipboard",
    "code_server_view": "code.server_view",
    "code_space_setup": "code.space_setup",
    "code_space_transport": "code.space_transport",
    "code_workspace": "code.workspace",
    "context_actions": "shared.context_actions",
    "croft_code_intelligence": "croft.code_intelligence",
    "croft_extension_marketplace": "croft.extension_marketplace",
    "croft_launcher": "croft.launcher",
    "croft_python_launcher": "croft.python_launcher",
    "croft_theme_marketplace": "croft.theme_marketplace",
    "croft_ui_installer": "croft.ui_installer",
    "croft_vscode_compat": "croft.vscode_compat",
    "desktop_apps": "desktop.desktop_apps",
    "dock_cli": "desktop.dock_cli",
    "find_palette": "shared.find_palette",
    "geo_apps_plate": "geo.apps_plate",
    "geo_operations": "geo.operations",
    "host_apps": "desktop.host_apps",
    "host_apps_widget": "desktop.host_apps_widget",
    "ide_stream": "code.ide_stream",
    "information_panel": "shared.information_panel",
    "native_code_space": "code.native_code_space",
    "native_dock": "desktop.native_dock",
    "native_vscode": "code.native_vscode",
    "resource_budget": "shared.resource_budget",
    "runtime_logs": "shared.runtime_logs",
    "runtime_settings": "code.runtime_settings",
    "shortcut_settings": "desktop.shortcut_settings",
    "stac_asset_access": "stac.asset_access",
    "stac_auth": "stac.auth",
    "stac_calendar_graphic": "stac.calendar_graphic",
    "stac_graphic": "stac.graphic",
    "stac_map": "stac.map",
    "stac_nav_graphic": "stac.nav_graphic",
    "stac_preview_layer": "stac.preview_layer",
    "stac_queries": "stac.queries",
    "stac_spatial_search": "stac.spatial_search",
    "stac_thumbnails": "stac.thumbnails",
    "stac_tiles": "stac.tiles",
    "toolbar_icons": "shared.toolbar_icons",
    "vscode_tui_launcher": "code.vscode_launcher"
}

class _AliasLoader(importlib.abc.Loader):
    def __init__(self, destination):
        self.destination = destination

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        actual = importlib.import_module("tui_platform." + self.destination)
        sys.modules[module.__name__] = actual

    def get_code(self, fullname):
        # Preserve invocation with: python -m tui_platform.<legacy_cli>
        source = ("import runpy\nrunpy.run_module(" +
                  repr("tui_platform." + self.destination) +
                  ", run_name='__main__', alter_sys=True)\n")
        return compile(source, fullname, "exec")

class _AliasFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if not fullname.startswith("tui_platform."):
            return None
        short_name = fullname[len("tui_platform."):]
        if "." in short_name or short_name not in _MOVED:
            return None
        return importlib.util.spec_from_loader(fullname, _AliasLoader(_MOVED[short_name]))

def install():
    if not any(isinstance(finder, _AliasFinder) for finder in sys.meta_path):
        sys.meta_path.insert(0, _AliasFinder())
