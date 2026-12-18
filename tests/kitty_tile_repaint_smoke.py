"""Pixel-level regression in a real Kitty/Xvfb window, with no editor input.

A static, color-coded framebuffer lets us measure every tile after a Textual
overlay and toolbar repaint rather than only testing whether SHM was consumed.
"""
from collections import Counter
import json
import os
from pathlib import Path
import sys
import time

from PIL import ImageGrab
from textual.app import App
from textual.widgets import Button, Static

from tui_platform.desktop.vscode_rfb import Framebuffer, KittyTiles
from tui_platform.desktop.vscode_view import NativeVscodeSurface


class RepaintSmoke(App):
    CSS = """
    Screen { layers: base foreground; }
    #toolbar { height: 3; width: 100%; layer: base; }
    NativeVscodeSurface { layer: base; }
    #cover { layer: foreground; dock: right; width: 45%; height: 80%;
             display: none; background: #273b49; color: white; }
    """

    def compose(self):
        yield Button("Apps", id="toolbar")
        yield NativeVscodeSurface()
        yield Static("An in-place overlay covers part of the editor", id="cover")

    def on_ready(self):
        self.started = time.monotonic()
        self.stage_at = self.started
        self.stage = "initial"
        self.surface = self.query_one(NativeVscodeSurface)
        try:
            self.geometry = self.surface.geometry()
            _, _, cols, rows, cw, ch = self.geometry
            self.frame = Framebuffer(cols * cw, rows * ch)
            self.surface.active = True  # static fixture; no RFB/editor process
            self.surface.tiles = KittyTiles(self.surface.write)
            self.expected = {}
            self.rects = []
            tw, th = KittyTiles.TILE_COLS * cw, KittyTiles.TILE_ROWS * ch
            for y in range(0, self.frame.height, th):
                for x in range(0, self.frame.width, tw):
                    n = len(self.rects)
                    color = (80 + (37*n) % 175, 70 + (73*n) % 180, 60 + (107*n) % 180)
                    w, h = min(tw, self.frame.width-x), min(th, self.frame.height-y)
                    self.frame.patch(x, y, w, h, bytes((*color, 0)) * (w*h))
                    self.expected[color] = w*h
                    self.rects.append((x, y, w, h, color))
            assert self.surface.paint_frame(self.frame, [], self.geometry) is None
            self.initial_uploads = self.surface.tiles.uploads
            self.set_interval(.4, self.check)
        except Exception as exc:
            self.finish(False, str(exc))

    def capture(self):
        image = ImageGrab.grab(xdisplay=os.environ["DISPLAY"]).convert("RGB")
        return Counter(image.getdata())

    def stage_next(self, name):
        self.stage, self.stage_at = name, time.monotonic()

    def check(self):
        try:
            if time.monotonic() - self.started > 25:
                self.finish(False, "Timed out in " + self.stage)
                return
            self.surface.tiles.reap()
            if time.monotonic() - self.stage_at < .7:
                return
            counts = self.capture()
            if self.stage == "initial":
                ratios = [counts[color] / area for color, area in self.expected.items()]
                if min(ratios) < .75:
                    if time.monotonic() - self.stage_at > 6:
                        self.finish(False, f"Initial tile coverage {min(ratios):.3f}")
                    return
                self.baseline = {color: counts[color] for color in self.expected}
                self.initial_coverage = min(ratios)
                self.query_one("#cover").display = True
                self.query_one("#toolbar", Button).label = "Apps · overlay opened"
                self.stage_next("covered")
            elif self.stage == "covered":
                # Prove a Textual repaint actually obscured some image cells.
                if sum(counts[c] for c in self.baseline) > .85 * sum(self.baseline.values()):
                    if time.monotonic() - self.stage_at > 5:
                        self.finish(False, "The overlay did not cover the image")
                    return
                self.query_one("#cover").display = False
                self.query_one("#toolbar", Button).label = "Apps · overlay closed"
                self.stage_next("restored")
            elif self.stage == "restored":
                ratios = [counts[color] / amount for color, amount in self.baseline.items()]
                if min(ratios) < .95:
                    if time.monotonic() - self.stage_at > 5:
                        self.finish(False, f"Missing pixels after repaint: {min(ratios):.3f}")
                    return
                self.restored_coverage = min(ratios)
                assert self.surface.tiles.uploads == self.initial_uploads, "UI repaint re-uploaded video"
                x, y, w, h, old = self.rects[0]
                self.replacement = (255, 17, 203)
                self.frame.patch(x, y, w, h, bytes((*self.replacement, 0)) * (w*h))
                self.changed_area = w*h
                self.changed_old = old
                self.surface.paint_frame(self.frame, [(x, y, w, h)], self.geometry)
                self.stage_next("dirty")
            elif self.stage == "dirty":
                unchanged = [counts[color] / amount for color, amount in self.baseline.items()
                             if color != self.changed_old]
                if counts[self.replacement] < .75 * self.changed_area or min(unchanged, default=1) < .95:
                    if time.monotonic() - self.stage_at > 5:
                        self.finish(False, "Dirty tile or unchanged tiles lost after replacement")
                    return
                assert self.surface.tiles.uploads == self.initial_uploads + 1
                self.finish(True, "All tiles remain visible without cursor motion")
        except Exception as exc:
            self.finish(False, f"{type(exc).__name__}: {exc}")

    def finish(self, ok, reason):
        result = {"ok": ok, "reason": reason, "stage": self.stage,
                  "tiles": len(getattr(self, "rects", [])),
                  "initial_min_coverage": getattr(self, "initial_coverage", None),
                  "restored_min_coverage": getattr(self, "restored_coverage", None),
                  "uploads_before_repaint": getattr(self, "initial_uploads", None),
                  "uploads": self.surface.tiles.uploads if self.surface.tiles else None}
        Path(sys.argv[1]).write_text(json.dumps(result, indent=2))
        if self.surface.tiles:
            self.surface.tiles.close()
            self.surface.tiles = None
        self.exit(return_code=0 if ok else 1)


if __name__ == "__main__":
    RepaintSmoke().run()
