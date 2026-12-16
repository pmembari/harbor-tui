import json
import os
import re
from pathlib import Path
from textual.screen import ModalScreen
from textual.containers import VerticalScroll, Horizontal
from textual.widgets import Input, Static, Button

PATH = Path(os.environ.get("XDG_CONFIG_HOME",str(Path.home()/".config")))/"tui-platform"/"shortcuts.json"
DEFAULTS = {"harbor_platform":"ctrl+1","aws_platform":"ctrl+2","stac_platform":"ctrl+3","code_platform":"ctrl+4","jira_platform":"ctrl+5","find_text":"ctrl+f","find_global":"ctrl+shift+f","find_actions":"ctrl+shift+p","toggle_auth":"ctrl+a","close_browser":"ctrl+alt+b"}
def load():
    try:
        data=json.loads(PATH.read_text())
        return {k:data.get(k,v) for k,v in DEFAULTS.items()}
    except (OSError,ValueError,AttributeError):
        return DEFAULTS.copy()

class ShortcutSettings(ModalScreen):
    CSS = "ShortcutSettings { align: center middle; } ShortcutSettings > VerticalScroll { width: 76; height: 85%; background: $surface; border: solid $accent; padding: 1 2; } ShortcutSettings Horizontal { height: 3; } ShortcutSettings Horizontal Static { width: 1fr; } ShortcutSettings Input { width: 28; }"
    def compose(self):
        with VerticalScroll():
            yield Static("Keyboard shortcuts | Changes apply after restart")
            for action,key in load().items():
                with Horizontal():
                    yield Static(action.replace("_"," ").title())
                    yield Input(key,id="shortcut-"+action)
            yield Static("Use ctrl+alt+letter or similar. Ctrl+Q is reserved.",id="shortcut-status")
            yield Button("Save",id="shortcut-save")
            yield Button("Reset defaults",id="shortcut-reset")
            yield Button("Cancel",id="shortcut-cancel")
    def on_button_pressed(self,event):
        key=event.button.id
        if key=="shortcut-cancel":
            self.dismiss()
        elif key=="shortcut-reset":
            for action,value in DEFAULTS.items():
                self.query_one("#shortcut-"+action,Input).value=value
        elif key=="shortcut-save":
            try:
                data={a:self.query_one("#shortcut-"+a,Input).value.strip().lower() for a in DEFAULTS}
                if any(not re.fullmatch(r"(?:ctrl\\+|alt\\+|shift\\+)+[a-z0-9]",v) for v in data.values()):
                    raise ValueError("Use a modifier plus a letter or digit.")
                if len(set(data.values()))!=len(data) or "ctrl+q" in data.values():
                    raise ValueError("Duplicate or reserved shortcut.")
                PATH.parent.mkdir(parents=True,exist_ok=True)
                tmp=PATH.with_suffix(".tmp")
                tmp.write_text(json.dumps(data,indent=2))
                tmp.replace(PATH)
                self.dismiss()
            except (OSError,ValueError) as exc:
                self.query_one("#shortcut-status",Static).update(str(exc))

