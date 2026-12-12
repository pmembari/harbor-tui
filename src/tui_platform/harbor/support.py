"""Export logical UI content without screenshots or authentication inputs."""
import io
import json
import re
from rich.console import Console
from textual.containers import Horizontal
from textual.widgets import Button, Static, Input, Select, Checkbox, DataTable, Tree

SENSITIVE = re.compile(r'(?i)(password|secret|token|authorization|credential|cookie|api[_-]?key|auth)')

def redact(value, secret=None):
    if secret:
        value = value.replace(secret, "[REDACTED]")
    value = re.sub(r'(?i)(https?://)[^/\s@]+@', r'\1[REDACTED]@', value)
    value = re.sub(r'(?im)(authorization\s*[:=]\s*)(?:basic|bearer)\s+[^\s",]+', r'\1[REDACTED]', value)
    return re.sub(r'(?i)(["\']?(?:password|secret|token|access_token|refresh_token|cli_secret|cookie|auth|api_key)["\']?\s*[:=]\s*)(?:"[^"]*"|\'[^\']*\'|[^\s,}]+)', r'\1"[REDACTED]"', value)

def plain(renderable):
    output = io.StringIO()
    Console(file=output, width=240, color_system=None, markup=False, highlight=False).print(renderable)
    return output.getvalue().strip()

def snapshot(screen):
    result = {"screen": type(screen).__name__, "widgets": []}
    # Connection dialogs may contain secrets even in non-password fields.
    if type(screen).__name__ == "ReconnectDialog":
        return json.dumps(result, indent=2)
    for widget in screen.query("*"):
        if not widget.display or isinstance(widget, SupportBar) or widget.id in ("support-copy-logs", "support-copy-view", "support-copy-both", "support-save"):
            continue
        key = widget.id or ""
        if SENSITIVE.search(key):
            continue
        item = {"type": type(widget).__name__, "id": widget.id}
        if isinstance(widget, Input):
            if widget.password:
                continue
            item["value"] = widget.value
        elif isinstance(widget, (Select, Checkbox)):
            item["value"] = str(widget.value)
        elif isinstance(widget, Button):
            item.update(label=str(widget.label), disabled=widget.disabled)
        elif isinstance(widget, Static):
            item["text"] = plain(widget.render())
        elif isinstance(widget, DataTable):
            item["columns"] = [str(column.label) for column in widget.columns.values()]
            item["rows"] = [[plain(cell) for cell in widget.get_row_at(i)] for i in range(widget.row_count)]
            item["cursor_row"] = widget.cursor_row
        elif isinstance(widget, Tree):
            def node_data(node):
                return {"label": str(node.label), "expanded": node.is_expanded,
                        "children": [node_data(child) for child in node.children]}
            item["tree"] = node_data(widget.root)
        else:
            continue
        result["widgets"].append(item)
    return json.dumps(result, indent=2, ensure_ascii=False)

class SupportBar(Horizontal):
    DEFAULT_CSS = """
    SupportBar { height: 3; }
    SupportBar Button { width: 1fr; min-width: 10; }
    """
    def compose(self):
        yield Button("Copy logs", id="support-copy-logs")
        yield Button("Copy view", id="support-copy-view")
        yield Button("Copy both", id="support-copy-both")
        yield Button("Save report", id="support-save")

    def on_button_pressed(self, event):
        event.stop()
        try:
            if event.button.id == "support-copy-logs":
                value = self.app.support_logs()
            elif event.button.id == "support-copy-view":
                value = self.app.support_snapshot()
            else:
                value = self.app.support_snapshot() + "\n\nLOGS\n" + self.app.support_logs()
            if event.button.id == "support-save":
                secret = self.app.credentials[1] if self.app.credentials else None
                path = save_report(redact(value, secret))
                self.app.notify("Report saved: " + path)
            else:
                self.app.copy_support(value)
        except Exception:
            self.app.notify("Could not export current diagnostics.", severity="warning")


def native_copy(value):
    """Return the successful native provider, or None for terminal fallback."""
    import os
    import shutil
    import subprocess
    candidates = []
    if os.environ.get("WAYLAND_DISPLAY"):
        candidates.append(("wl-copy", []))
    if os.environ.get("DISPLAY"):
        candidates.extend([("xclip", ["-selection", "clipboard"]), ("xsel", ["--clipboard", "--input"])])
    for name, args in candidates:
        executable = shutil.which(name)
        if not executable:
            continue
        try:
            subprocess.run([executable, *args], input=value.encode("utf-8"),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=3, check=True)
            return name
        except (OSError, subprocess.SubprocessError):
            continue
    return None


def clipboard_status():
    import os
    import shutil
    return {"wayland": bool(os.getenv("WAYLAND_DISPLAY")),
            "x11": bool(os.getenv("DISPLAY")),
            "providers": {name: bool(shutil.which(name)) for name in ("wl-copy", "xclip", "xsel")},
            "terminal_fallback": "unverified",
            "install_hint": "Debian/Ubuntu: sudo apt install wl-clipboard xclip; Fedora/Rocky: sudo dnf install wl-clipboard xclip (repository availability varies); Arch: sudo pacman -S wl-clipboard xclip"}

def save_report(value):
    """Explicit local export; unique private file, never overwrite."""
    import os
    import tempfile
    fd, path = tempfile.mkstemp(prefix="harbor-support-", suffix=".txt")
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(value)
    return path


class CopyableInput(Input):
    """Copy selected text (or the entire field) to the system clipboard."""
    from textual.binding import Binding
    BINDINGS = [Binding("ctrl+c", "copy_field", "Copy field", show=False),
                Binding("ctrl+alt+c", "copy_field", "Copy field", show=False)]

    def action_copy_field(self):
        if self.password:
            self.app.notify("Credential fields cannot be copied.", severity="warning")
            return
        selection = self.selection
        start, end = sorted((selection.start, selection.end))
        value = self.value[start:end] if start != end else self.value
        if not value:
            return
        provider = native_copy(value)
        if provider:
            self.app.notify("Field copied to clipboard.")
        else:
            self.app.copy_to_clipboard(value)
            self.app.notify("Field sent to terminal clipboard (unverified).")
