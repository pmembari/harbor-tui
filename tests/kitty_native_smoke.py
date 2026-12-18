"""Actual Kitty + Textual + Microsoft VS Code transport smoke (CI Xvfb only)."""
import json
from pathlib import Path
import sys
import time

from tui_platform.workspace import PlatformWorkspace
from tui_platform.desktop.vscode_view import NativeVscodeSurface
from tui_platform.shared import runtime_logs


class KittySmoke(PlatformWorkspace):
    def on_ready(self):
        self.started = time.monotonic()
        print("kitty smoke stdout")
        print("kitty smoke stderr", file=sys.stderr)
        self.open_microsoft_vscode()
        self.set_interval(.4, self.check_renderer)

    def check_renderer(self):
        surface = self.query_one(NativeVscodeSurface)
        logs = runtime_logs.snapshot()
        errors = [entry for entry in logs if entry["source"] == "vscode-native" and entry["level"] == "ERROR"]
        if surface.session and surface.tiles and surface.tiles.uploads:
            pending = surface.tiles.pending
            # A real Kitty must consume the POSIX SHM names, not simply queue writes.
            consumed = surface.tiles.uploads - len(pending)
            stdout_ok = any(e["source"] == "stdout" and e["message"] == "kitty smoke stdout" for e in logs)
            stderr_ok = any(e["source"] == "stderr" and e["message"] == "kitty smoke stderr" for e in logs)
            if consumed > 0 and surface.session.client.frames and stdout_ok and stderr_ok:
                self.finish({"ok": True, "uploads": surface.tiles.uploads,
                             "kitty_consumed": consumed, "frames": surface.session.client.frames,
                             "stdout": stdout_ok, "stderr": stderr_ok})
                return
        if errors or time.monotonic() - self.started > 35:
            self.finish({"ok": False, "errors": errors,
                         "logs": runtime_logs.format_logs(logs)})

    def finish(self, result):
        Path(sys.argv[1]).write_text(json.dumps(result, indent=2))
        self.exit(return_code=0 if result["ok"] else 1)


if __name__ == "__main__":
    runtime_logs.install(mirror_streams=False)
    KittySmoke().run()
