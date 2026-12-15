"""STAC feature controllers preserve the single-browser API and internal boundaries."""
import ast
import inspect
from pathlib import Path

from tui_platform.stac_browser import StacBrowser
from tui_platform.stac.search_controller import StacSearchController
from tui_platform.stac.map_controller import StacMapController
from tui_platform.stac.preview_controller import StacPreviewController
from tui_platform.stac.results_controller import StacResultsController


def test_controller_methods_are_inherited_by_the_same_browser():
    assert issubclass(StacBrowser, StacSearchController)
    assert issubclass(StacBrowser, StacMapController)
    assert issubclass(StacBrowser, StacPreviewController)
    assert issubclass(StacBrowser, StacResultsController)
    for controller, names in (
        (StacSearchController, ("_search_request", "_search_target", "_execute_item_search")),
        (StacMapController, ("_map_action", "_render_map", "_wheel_zoom")),
        (StacPreviewController, ("_apply_preview_settings", "preview_asset_headers")),
        (StacResultsController, ("_show_page", "_selected", "_activate_row")),
    ):
        for name in names:
            assert getattr(StacBrowser, name) is getattr(controller, name)


def test_controller_classes_do_not_spawn_separate_windows():
    for controller in (StacSearchController, StacMapController, StacPreviewController, StacResultsController):
        source = inspect.getsource(controller)
        assert "push_screen(" not in source
        assert "subprocess.Popen(" not in source


def test_stac_package_relative_imports_resolve_to_existing_top_level_modules():
    root = Path(__file__).resolve().parents[1] / "src" / "tui_platform"
    for name in ("search_controller", "map_controller", "preview_controller", "results_controller", "controls"):
        path = root / "stac" / (name + ".py")
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for item in ast.walk(tree):
            if isinstance(item, ast.ImportFrom) and item.level and item.module:
                if item.level == 2:
                    assert (root / (item.module.replace(".", "/") + ".py")).exists() or (root / item.module.replace(".", "/")).is_dir()
