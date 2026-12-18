"""Regression checks for the compact single-window visual system."""
from tui_platform.chromium_theme import CHROMIUM_CSS, COLORS, TEXTUAL_CSS
from tui_platform.stac_graphic import PAGE_HTML
from tui_platform.workspace import PlatformWorkspace


def test_shared_palette_present_in_both_renderers():
    assert COLORS["accent"] in CHROMIUM_CSS
    assert COLORS["accent"] in TEXTUAL_CSS
    assert "border-radius: 8px" in CHROMIUM_CSS
    assert "min-height: 3" in TEXTUAL_CSS


def test_stac_inspector_uses_shared_chromium_theme():
    assert "--accent: #66d9c8" in PAGE_HTML
    assert "button.primary" in PAGE_HTML
    assert "window.stacAction" in PAGE_HTML
    assert "asset-layer" in PAGE_HTML


def test_workspace_uses_compact_single_window_controls():
    css = PlatformWorkspace.CSS
    assert "PlatformWorkspace #bar-platform" in css
    assert "PlatformWorkspace #auth-panel" in css
    assert "layer: foreground3" in css
    assert "menu-open" in css
