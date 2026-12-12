"""Offline smoke tests for the unified single-app workspace."""
import asyncio

from textual.widgets import Button, Select
from platform_tui.workspace import PlatformWorkspace, HarborPane


def test_starts_in_explorer_without_onboarding():
    async def scenario():
        app = PlatformWorkspace()
        async with app.run_test() as pilot:
            await pilot.pause()
            assert app.query_one("#platform-aws", Button)
            assert app.query_one("#platform-harbor", Button)
            assert app.query_one("#auth-panel").display is False
            assert app.query_one("#explorer-body").display is True
            assert app.query_one("#bottom-panel").display is True
            assert not app.query("#home-panel")
            assert not app.query("#services")
    asyncio.run(scenario())


def test_platform_switch_keeps_explorer_and_terminal():
    async def scenario():
        app = PlatformWorkspace()
        async with app.run_test() as pilot:
            await pilot.click("#platform-harbor")
            await pilot.pause()
            assert app.active_platform == "harbor"
            assert app.query_one("#harbor-holder").display
            assert not app.query_one("#explorer-body").display
            assert app.query_one("#bottom-panel").display
            await pilot.click("#auth-toggle")
            await pilot.pause()
            assert app.query_one("#auth-panel").display
            assert app.query_one("#auth-source", Select).value == "docker"
            await pilot.click("#platform-aws")
            await pilot.pause()
            assert app.active_platform == "aws"
            assert app.query_one("#explorer-body").display
            assert app.query_one("#auth-panel").display is False
    asyncio.run(scenario())
