"""Ensure extracted STAC widgets preserve compatibility and single-window contracts."""
from tui_platform import stac_browser
from tui_platform.stac import calendar, controls, profiles, tooltips


def test_legacy_widget_imports_retain_identity():
    assert stac_browser.StacProfiles is profiles.StacProfiles
    assert stac_browser.StacDateCalendar is calendar.StacDateCalendar
    assert stac_browser.StacHoverMenu is controls.StacHoverMenu
    assert stac_browser.StacEntryTable is controls.StacEntryTable
    assert stac_browser.StacZoomSlider is controls.StacZoomSlider


def test_help_lookup_preserves_existing_tooltip_registry():
    assert stac_browser.STAC_TOOLTIPS is tooltips.STAC_TOOLTIPS
    assert stac_browser.stac_tooltip is tooltips.stac_tooltip
    assert stac_browser.stac_tooltip("stac-open-url").plain.startswith("Load the STAC document")


def test_calendar_and_credentials_remain_inline_widgets():
    assert "overlay: screen" in calendar.StacDateCalendar.DEFAULT_CSS
    assert "overlay: screen" in profiles.StacProfiles.DEFAULT_CSS
    assert "layer: popovers" in calendar.StacDateCalendar.DEFAULT_CSS
