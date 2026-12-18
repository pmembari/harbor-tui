"""Offline smoke tests for the unified single-app workspace."""
import asyncio

from textual.widgets import Button, Select
from tui_platform.workspace import PlatformWorkspace, HarborPane


def test_starts_in_explorer_without_onboarding():
    async def scenario():
        app = PlatformWorkspace()
        async with app.run_test() as pilot:
            await pilot.pause()
            assert app.query_one("#aws-platform", Button)
            assert app.query_one("#harbor-platform", Button)
            assert app.query_one("#auth-panel").display is False
            assert app.query_one("#explorer-body").display is True
            assert app.query_one("#bottom-panel").display is False  # Hidden until requested
            assert not app.query("#home-panel")
            assert not app.query("#services")
    asyncio.run(scenario())


def test_switch_platform_keeps_explorer_and_terminal():
    async def scenario():
        app = PlatformWorkspace()
        async with app.run_test(size=(160, 50)) as pilot:
            await pilot.click("#harbor-platform")
            await pilot.pause()
            assert app.active_platform == "harbor"
            assert app.query_one("#harbor-holder").display
            assert not app.query_one("#explorer-body").display
            assert app.query_one("#bottom-panel")  # Preserved, not necessarily expanded
            await pilot.click("#auth-toggle")
            await pilot.pause()
            assert app.query_one("#auth-panel").display
            assert app.query_one("#auth-source", Select).value == "docker"
            await pilot.click("#aws-platform")
            await pilot.pause()
            assert app.active_platform == "aws"
            assert app.query_one("#explorer-body").display
            assert app.query_one("#auth-panel").display is False
    asyncio.run(scenario())


def test_embedded_harbor_browser_reuses_project_navigation():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from textual.widgets import DataTable

    class FakeHarbor:
        url = "https://registry.example.org"
        client = SimpleNamespace(aclose=AsyncMock())

        async def projects(self):
            return [{"name": "example", "repo_count": 1}]

        async def repositories(self, project):
            assert project == "example"
            return [{"name": "example/repository", "artifact_count": 2}]

    async def scenario():
        app = PlatformWorkspace(initial_platform="harbor")
        async with app.run_test() as pilot:
            old = app.harbor_pane
            await old.remove()
            pane = HarborPane(FakeHarbor(), credentials=("tester", "fixture"))
            await app.query_one("#harbor-holder").mount(pane)
            app.harbor_pane = pane
            await pilot.pause()
            assert pane.query_one("#harbor-table", DataTable).row_count == 1
            assert pane.level == 0
            await pane.action_refresh()
            assert pane.query_one("#harbor-table", DataTable).row_count == 1
            assert app.query_one("#bottom-panel")  # Preserved, not necessarily expanded
    asyncio.run(scenario())


def test_native_icons_platform_decode_even_with_corrupt_assets():
    from unittest.mock import patch
    from tui_platform.workspace import icon_platform
    with patch("PIL.Image.open", side_effect=OSError("invalid JPEG")):
        for name in ("harbor", "aws"):
            image = icon_platform(name)
            image.load()
            assert image.size == (96, 96)
            assert image.mode == "RGB"


def test_packaged_or_recovered_icons_are_decodable():
    from tui_platform.workspace import icon_platform
    for name in ("harbor", "aws"):
        image = icon_platform(name)
        image.load()
        assert image.width > 0 and image.height > 0


def test_apps_navigation_preserves_catalog_after_croft_handoff():
    from unittest.mock import patch

    async def scenario():
        app = PlatformWorkspace()
        async with app.run_test() as pilot:
            split = app.query_one("#apps-split")
            app.switch_platform("code")
            assert app.active_platform == "code"
            assert split.has_class("catalog-only")
            with patch("tui_platform.croft_launcher.croft_executable", return_value="/usr/bin/croft"), \
                 patch("tui_platform.croft_launcher.configure_croft_theme", return_value=None), \
                 patch("tui_platform.croft_launcher.launch_croft", return_value=0) as croft:
                await app._load_code("rust")
                assert croft.call_count == 1
            assert split.has_class("catalog-only")
            assert not app.query("#code-editor-holder")
            app.switch_platform("harbor")
            app.switch_platform("code")
            assert split.has_class("catalog-only")
    asyncio.run(scenario())
