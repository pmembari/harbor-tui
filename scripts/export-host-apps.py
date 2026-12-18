#!/usr/bin/env python3
"""Emit a metadata-only inventory for the Docker Apps tab.

Runs on Ubuntu BEFORE the container starts. Never includes launch commands,
credentials, environment variables, or local desktop file paths.
"""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from tui_platform.host_apps import discover_applications

SAFE_KEYS = ("id", "name", "category", "source", "description", "icon_png")
print(json.dumps([{key: app[key] for key in SAFE_KEYS}
                  for app in discover_applications()], ensure_ascii=False))
