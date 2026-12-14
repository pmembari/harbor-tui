"""Single-window VS Code launcher, dock identity and icon regressions."""
import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

from tui_platform.desktop_apps import is_vscode_icon, vscode_fallback_icon
from tui_platform.native_dock import NativeDock
from tui_platform.workspace import PlatformWorkspace


def test_vscode_icon_is_a_real_nonempty_graphical_ribbon():
    image = vscode_fallback_icon()
    assert image.mode == "RGBA"
    assert image.size == (64, 64)
    assert image.getbbox() is not None
    assert len(set(image.getdata())) > 3
    assert is_vscode_icon("visual-studio-code")
    assert is_vscode_icon("com.visualstudio.code")
    assert not is_vscode_icon("firefox")


def test_gnome_extension_uses_new_window_identity_and_exact_viewport():
    code = (Path(__file__).parents[1]/"gnome-extension/extension.js").read_text()
    assert 'Prepare(token)' in code
    assert "this.spawnBaseline.has(w.get_stable_sequence())" in code
    assert 'const target=[left,top,availableWidth,availableHeight]' in code
    assert 'Dock attached v3:' in code
    assert 'ide.get_maximized()' not in code
    assert 'ide.get_maximized_horizontally' in code
    assert 'ide.get_maximized_vertically' in code
    assert "if(!host) { this.status='Kitty host not found'; return; }" in code
    assert 'this.preferredSizes' not in code


def test_switching_back_to_apps_preserves_embedded_code_server():
    from tui_platform.code_server_view import EmbeddedCodeServer
    from tui_platform.desktop_apps import DesktopPicker
    async def scenario():
        with patch("tui_platform.aws.app.native_backend", return_value="classic"):
            with patch.object(EmbeddedCodeServer, "start", new_callable=AsyncMock):
                app = PlatformWorkspace()
                async with app.run_test() as pilot:
                    app.switch_platform("code")
                    await pilot.pause()
                    # Apps is now a searchable launcher. VS Code starts only
                    # after the user explicitly selects the embedded editor.
                    assert not app.query(EmbeddedCodeServer)
                    await app._load_code()
                    await pilot.pause()
                    view = app.query_one(EmbeddedCodeServer)
                    assert app.query_one("#apps-split").has_class("code-space-fullscreen")
                    assert not app.query_one("#apps-sidebar").display
                    from tui_platform.host_apps_widget import HostAppsCatalog
                    catalog = app.query_one(HostAppsCatalog)
                    assert not app.query(NativeDock)
                    assert not app.query(DesktopPicker)
                    app.switch_platform("stac")
                    app.switch_platform("code")
                    await pilot.pause()
                    assert app.query_one(EmbeddedCodeServer) is view
                    assert app.query_one(HostAppsCatalog) is catalog
                    app.close_code_space()
                    await pilot.pause()
                    assert app.query_one("#apps-split").has_class("catalog-only")
                    assert not app.query_one("#code-editor-holder").display
                    assert app.query_one(EmbeddedCodeServer) is view
                    await app._load_code()
                    await pilot.pause()
                    assert app.query_one("#apps-split").has_class("code-space-fullscreen")
                    assert app.query_one(EmbeddedCodeServer) is view
    asyncio.run(scenario())
