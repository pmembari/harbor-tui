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


def test_switching_back_to_apps_does_not_replace_running_ide_with_picker():
    async def scenario():
        with patch("tui_platform.aws.app.native_backend", return_value="classic"):
            app = PlatformWorkspace()
            async with app.run_test() as pilot:
                app.switch_platform("code")
                await pilot.pause()
                dock = app.query_one(NativeDock)
                from tui_platform.desktop_apps import DesktopPicker
                picker = dock.query_one(DesktopPicker)
                await picker.remove()
                dock.ready = True
                with patch.object(dock, "sync", new_callable=AsyncMock) as sync:
                    await app._load_code()
                    await pilot.pause()
                    assert app.query_one(NativeDock) is dock
                    assert not dock.query(DesktopPicker)
                    assert dock.ready
                    assert sync.await_count >= 1
                dock.ready = False

    asyncio.run(scenario())
