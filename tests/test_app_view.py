"""The unified application viewport must not resize when the active app changes."""
import asyncio

import pytest
from textual.app import App, ComposeResult
from textual.widgets import Static

from tui_platform.desktop.app_view import AppView
from tui_platform.workspace import PlatformWorkspace


class _SurfaceFixture(App):
    def compose(self) -> ComposeResult:
        with AppView(id="app-view"):
            yield Static("First app controls", id="first-toolbar")
            yield Static("First app", id="first-app")
            yield Static("Second app", id="second-app")

    def on_mount(self):
        surface = self.query_one(AppView)
        surface.register_app("first", self.query_one("#first-app"),
                             toolbar=self.query_one("#first-toolbar"))
        surface.register_app("second", self.query_one("#second-app"))
        surface.show_app("first")


def test_app_view_preserves_box_and_widget_state_between_switches():
    async def scenario():
        app = _SurfaceFixture()
        async with app.run_test(size=(90, 30)) as pilot:
            surface = app.query_one(AppView)
            first = app.query_one("#first-app")
            second = app.query_one("#second-app")
            toolbar = app.query_one("#first-toolbar")
            before = surface.region
            assert toolbar.parent is surface and toolbar.display
            assert surface.registered_apps == ("first", "second")
            assert surface.active_app == "first"
            assert first.display and not second.display
            first.update("Retained rendering state")

            surface.show_app("second")
            await pilot.pause()
            assert surface.region == before
            assert not first.display and second.display and not toolbar.display
            assert first.parent is surface and second.parent is surface

            surface.show_app("second", companion="first")
            await pilot.pause()
            assert first.display and second.display and not toolbar.display
            surface.show_app("first", companion="second")
            await pilot.pause()
            assert first.display and second.display and toolbar.display
            rendered = first.render()
            assert getattr(rendered, "plain", str(rendered)) == "Retained rendering state"
            assert surface.region == before

            with pytest.raises(ValueError):
                surface.show_app("missing")
            with pytest.raises(ValueError):
                surface.register_app("other", surface)
            with pytest.raises(ValueError):
                surface.register_app("other", second, toolbar=surface)
    asyncio.run(scenario())


def test_workspace_places_all_renderers_in_one_app_view():
    async def scenario():
        app = PlatformWorkspace()
        async with app.run_test(size=(150, 48)) as pilot:
            await pilot.pause()
            surface = app.query_one("#app-view", AppView)
            before = surface.region
            assert surface.parent.id == "workspace-main"
            toolbar = app.query_one("#toolbar")
            assert toolbar.parent is surface and toolbar.display
            assert app.query_one("#bottom-panel").parent is surface.parent
            assert app.query_one("#split-y").parent is surface.parent
            assert surface.registered_apps == ("aws", "harbor", "stac", "code", "jira")
            assert surface.active_app == "aws"
            assert app.query_one("#explorer-body").parent is surface
            assert app.query_one("#harbor-holder").parent is surface
            assert app.query_one("#code-holder").parent is surface
            from tui_platform.stac_browser import StacBrowser
            assert app.query_one(StacBrowser).parent is surface
            for name in ("harbor", "stac", "code", "jira", "aws"):
                app.switch_platform(name)
                await pilot.pause()
                assert surface.active_app == name
                assert surface.region == before
                assert surface.app_widget(name).display
                assert toolbar.display == (name == "aws")
                for other in surface.registered_apps:
                    if other != name:
                        assert not surface.app_widget(other).display
    asyncio.run(scenario())


def test_geokit_controls_render_in_narrow_resizable_sidebar():
    """Native fallback buttons must never give Rich a zero-width label."""
    from unittest.mock import patch
    from textual.widgets import Button, Collapsible

    async def scenario():
        # Native fallback is also used while the Kitty Chromium strip starts.
        with patch("tui_platform.aws.app.native_backend", return_value="classic"):
            app = PlatformWorkspace()
            async with app.run_test(size=(100, 40)) as pilot:
                surface = app.query_one(AppView)
                await pilot.pause()
                before = surface.region
                sidebar = app.query_one("#unified-sidebar")
                geokit = app.query_one("#gis-sidebar")
                geokit.display = True
                app.select_editor("properties")
                for section in geokit.query(Collapsible):
                    section.collapsed = False

                home = app.query_one("#raster-terrain-home", Button)
                for width in (38, 24, 18, 38):
                    sidebar.styles.width = width
                    await pilot.pause()
                    assert surface.region == before
                    assert home.display
                    assert home.content_size.width >= 3
                    assert home.parent.max_scroll_x > 0
                    for button in app.query("#gis-sidebar .raster-row Button"):
                        if button.display and button.size.width:
                            assert button.content_size.width >= 3, button.id
                    # Check actual render, not just CSS declarations.
                    home.render_line(0)

                app.select_editor("aoi")
                sidebar.styles.width = 18
                await pilot.pause()
                assert surface.region == before
                export = app.query_one("#raster-aoi-export", Button)
                assert export.content_size.width >= 3
                export.render_line(0)

    asyncio.run(scenario())

