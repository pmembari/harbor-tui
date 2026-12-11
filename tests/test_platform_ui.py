"""Headless Textual smoke tests for the unified menu and AWS workspace."""
import asyncio
from types import SimpleNamespace

from textual.widgets import Button, DataTable

from platform_tui.app import WorkspaceMenu
from platform_tui.aws.app import AwsBrowser


def test_workspace_menu_renders_two_choices():
    async def check():
        app = WorkspaceMenu(registry="registry.example.org")
        async with app.run_test():
            assert app.query_one("#harbor", Button)
            assert app.query_one("#aws", Button)
            assert app.query_one("#registry").value == "registry.example.org"
    asyncio.run(check())


def test_aws_browser_lists_buckets_without_live_credentials():
    class FakeCloud:
        profile = "testing"
        region = "eu-west-1"
        endpoint = None
        session = SimpleNamespace(region_name="eu-west-1")

        def buckets(self):
            return [{"name": "example-bucket", "created": "", "region": "eu-west-1"}]

    async def check():
        app = AwsBrowser(FakeCloud())
        async with app.run_test() as pilot:
            await pilot.pause()
            assert app.mode == "buckets"
            assert app.query_one("#table", DataTable).row_count == 1
            assert app.query_one("#actions-session", Button)
            app.open_actions("session")
            await pilot.pause()
            assert app.screen.query_one("#pick-identity", Button)
            assert app.screen.query_one("#pick-instances", Button)
            await pilot.press("escape")
    asyncio.run(check())
