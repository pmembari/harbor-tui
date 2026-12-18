"""STAC credential profile popover, hosted inline in the active workspace."""
from __future__ import annotations
import os
from textual.containers import Vertical, VerticalScroll, Horizontal
from textual.widgets import Button, Input, Static
from ..chromium_controls import ChromiumControlStrip
from ..stac_auth import StacAuth, KEYS, SECRET_KEYS, load_profile, save_profile

class StacProfiles(Vertical):
    DEFAULT_CSS = """
    StacProfiles { display: none; position: absolute; overlay: screen; layer: popovers;
                   width: 58; max-width: 90%;
                   height: auto; max-height: 72%; margin: 0;
                   background: #192630; border: round #405360; }
    #stac-profile-panel { width: 100%; height: auto; max-height: 100%; background: $surface; padding: 1 2; }
    #stac-profile-actions { height: 3; }
    """
    def compose(self):
        with VerticalScroll(id="stac-profile-panel"):
            yield ChromiumControlStrip(self, group="stac_profiles", id="chromium-stac-profile-actions")
            yield Static("STAC authentication — named profiles")
            yield Input(value="default", id="stac-profile-name")
            with Horizontal(id="stac-profile-actions"):
                yield Button("Load", id="stac-profile-load")
                yield Button("Import env", id="stac-profile-env")
                yield Button("Save & use", id="stac-profile-save")
            for key in KEYS:
                yield Static(key)
                yield Input(id="field-" + key.lower().replace("_", "-"), password=key in SECRET_KEYS)
            yield Button("Anonymous", id="stac-profile-anonymous")
            yield Button("Cancel", id="stac-profile-cancel")
            yield Static("", id="stac-profile-status", markup=False)

    def on_button_pressed(self, event):
        event.stop()
        action = event.button.id
        name = self.query_one("#stac-profile-name", Input).value.strip()
        def field(key):
            return self.query_one("#field-" + key.lower().replace("_", "-"), Input)
        try:
            if action in ("stac-profile-load", "stac-profile-env"):
                values = load_profile(name) if action.endswith("load") else {k: os.environ.get(k, "") for k in KEYS}
                for key in KEYS:
                    field(key).value = values.get(key, "")
            elif action == "stac-profile-save":
                values = {k: field(k).value for k in KEYS}
                auth = StacAuth(values)
                save_profile(name, values)
                self.app.query_one(_browser_type())._profile_selected((auth, values.get("STAC_ENDPOINT_MAIN") or values.get("STAC_ENDPOINT_RESULTS")))
                self.display = False
            elif action == "stac-profile-anonymous":
                self.app.query_one(_browser_type())._profile_selected((None, ""))
                self.display = False
            elif action == "stac-profile-cancel":
                self.display = False
        except Exception:
            self.query_one("#stac-profile-status", Static).update("Cannot load/save profile. Check fields, HTTPS endpoints and file permissions.")


def _browser_type():
    from ..stac_browser import StacBrowser
    return StacBrowser
