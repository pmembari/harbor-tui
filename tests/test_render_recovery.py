"""Exercise the failure paths without network, a TTY, or live S3 credentials."""
import ast
import asyncio
from pathlib import Path
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock
from urllib.parse import urlsplit

SOURCE = Path(__file__).resolve().parents[1] / "src" / "tui_platform"


def extract(path, name, namespace):
    tree = ast.parse((SOURCE / path).read_text())
    node = next(n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), path, "exec"), namespace)
    return namespace[name]


class OperationStopped(Exception):
    pass


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    def test_asset_detector_is_static_and_recognizes_geotiff(self):
        descriptor = extract("stac/results_controller.py", "_is_raster_asset", {"urlsplit": urlsplit})
        owner = type("Browser", (), {"is_raster": descriptor})()
        self.assertTrue(owner.is_raster({"href":"https://example.test/asset", "details":{"type":"image/tiff"}}))
        self.assertFalse(owner.is_raster({"href":"https://example.test/a.jpg", "details":{}}))

    async def test_chromium_falls_back_to_installed_browser(self):
        browser = object()
        launch = AsyncMock(side_effect=[RuntimeError("bundled browser missing"), browser])
        driver = SimpleNamespace(chromium=SimpleNamespace(launch=launch))
        f = extract("chromium_controls.py", "launch_controls_browser",
                    {"shutil":SimpleNamespace(which=lambda n: "/usr/bin/chromium" if n=="chromium" else None), "record":Mock()})
        self.assertIs(await f(driver), browser)
        self.assertEqual(launch.await_args.kwargs["executable_path"], "/usr/bin/chromium")

    async def test_raster_cache_failure_uses_bounded_preview(self):
        failure = AsyncMock(side_effect=RuntimeError("COG conversion failed"))
        logs = Mock(return_value="COG conversion failed")
        preview = object()
        load = extract("aws/app.py", "_load_inline_raster", {
            "Event":Event, "OperationStopped":OperationStopped, "record_exception":logs,
            "load_isolated":failure, "raster_preview":preview, "Static":object, "Button":object,
        })
        result = {"bytes_fetched":123}
        cache = SimpleNamespace(scene=None)
        widget = SimpleNamespace(update=Mock(), disabled=False, content_size=SimpleNamespace(width=100,height=40))
        owner = SimpleNamespace(
            raster_context=dict(cache=cache, bucket="b",key="a.tif",band=1,zoom=1,center=(.5,.5),colormap="viridis",stretch=2),
            raster_generation=0, raster_load_token=None, active_operations=set(), cloud=object(),
            query_one=Mock(return_value=widget), log_event=Mock(),
            cancellable_call=AsyncMock(return_value=result), _render_inline_raster=Mock(),
            call_after_refresh=Mock(), _refit_cached_raster=Mock())
        await load(owner)
        self.assertIs(owner.cancellable_call.await_args.args[0],preview)
        self.assertIsNone(cache.scene)
        owner._render_inline_raster.assert_called_once_with(result)
        self.assertTrue(logs.called)
        self.assertFalse(owner.active_operations)

    def test_menu_starts_hidden(self):
        text = (SOURCE / "aws/app.py").read_text()
        menu = text[text.index("class GeoKitMenu"):text.index("class GeoKitMenu")+3000]
        self.assertIn("self.display = False",menu)
        self.assertIn("button.display = False",menu)


if __name__ == "__main__":
    unittest.main()
