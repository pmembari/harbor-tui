"""Shared Chromium-inspired tokens for Textual and embedded HTML surfaces.

Textual still renders in terminal cells: compact controls remain three rows high
so borders and glyphs are never clipped. The Chromium inspector uses the same
palette with pixel-accurate radii.
"""
from __future__ import annotations

COLORS = {
    "background": "#151d25",
    "surface": "#202b35",
    "surface_hover": "#30424e",
    "border": "#405360",
    "text": "#e9f1f5",
    "muted": "#9eb0bd",
    "accent": "#66d9c8",
    "accent_surface": "#204b4d",
    "danger": "#ef8181",
}

TEXTUAL_CSS = """
/* Shared compact buttons and menus, scoped to the unified workspace. */
PlatformWorkspace Button {
    height: 3;
    min-height: 3;
    border: round #405360;
    background: #202b35;
    color: #e9f1f5;
    padding: 0 1;
}
PlatformWorkspace Button:hover {
    background: #30424e;
    border: round #66d9c8;
}
PlatformWorkspace Button:focus {
    border: round #66d9c8;
}
PlatformWorkspace Button:disabled {
    color: #758693;
    background: #1c2630;
    border: round #354651;
}
PlatformWorkspace Button.-primary {
    background: #204b4d;
    border: round #66d9c8;
    color: #e9f1f5;
}
PlatformWorkspace Input {
    border: round #405360;
    background: #151f28;
    color: #e9f1f5;
}
PlatformWorkspace Input:focus {
    border: round #66d9c8;
}
PlatformWorkspace Select {
    background: #202b35;
    color: #e9f1f5;
}
PlatformWorkspace #bar-platform {
    height: 3;
    background: #151d25;
    padding: 0 1;
}
PlatformWorkspace #bar-platform Button {
    height: 3;
    min-height: 3;
    min-width: 7;
    width: auto;
    margin-right: 1;
    border: none;
    background: transparent;
    color: #b7c8d2;
}
PlatformWorkspace #bar-platform Button:hover {
    background: #30424e;
    color: #ffffff;
}
PlatformWorkspace #bar-platform Button.active {
    background: #204b4d;
    color: #e9f1f5;
    text-style: bold;
}
PlatformWorkspace #bar-platform #auth-toggle,
PlatformWorkspace #bar-platform #context-actions {
    background: #202b35;
    color: #e9f1f5;
}
PlatformWorkspace #bar-platform #auth-toggle:hover,
PlatformWorkspace #bar-platform #context-actions:hover {
    background: #30424e;
}
PlatformWorkspace #bar-platform #auth-toggle.menu-open,
PlatformWorkspace #bar-platform #context-actions.menu-open {
    background: #204b4d;
    color: #e9f1f5;
}
PlatformWorkspace #auth-panel {
    display: none;
    layer: foreground3;
    dock: right;
    width: 62;
    max-width: 90%;
    height: auto;
    max-height: 75%;
    margin: 0 1 0 0;
    overflow-y: auto;
    background: #202b35;
    border: round #405360;
    padding: 1 2;
}
PlatformWorkspace #auth-title {
    color: #66d9c8;
}
PlatformWorkspace #auth-panel .auth-actions Button {
    width: 1fr;
    min-width: 8;
}
PlatformWorkspace #harbor-toolbar {
    background: #151d25;
}
PlatformWorkspace #harbor-toolbar .command-row Button {
    width: auto;
    min-width: 9;
    margin-right: 1;
}
PlatformWorkspace #stac-toolbar Button {
    width: auto;
    min-width: 6;
    padding: 0 1;
}
PlatformWorkspace #stac-profile-panel {
    background: #202b35;
    border: round #405360;
}
PlatformWorkspace #stac-inspector {
    border: round #405360;
    background: #202b35;
}
PlatformWorkspace #stac-inspector-tabs Button.active {
    background: #204b4d;
}
PlatformWorkspace ContextActions {
    background: #202b35;
    border: round #405360;
}
PlatformWorkspace ContextActions Button {
    border: round #405360;
    background: #202b35;
}
PlatformWorkspace ContextActions Button:hover {
    background: #30424e;
}
"""

CHROMIUM_CSS = """
:root {
    color-scheme: dark;
    --bg: #151d25;
    --panel: #202b35;
    --panel2: #283642;
    --line: #405360;
    --muted: #9eb0bd;
    --accent: #66d9c8;
}
button, select, input {
    font-family: inherit;
    transition: background-color .12s ease, border-color .12s ease;
}
button {
    border: 1px solid var(--line);
    background: #202b35;
    color: #e9f1f5;
    border-radius: 8px;
    padding: 6px 10px;
    min-height: 28px;
    font-weight: 500;
}
button:hover { background: #30424e; border-color: #708895; }
button:active { background: #204b4d; }
button:disabled { opacity: .4; cursor: default; }
button:focus-visible, input:focus-visible, select:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
}
button.primary, .actions button.primary {
    background: #204b4d;
    border-color: #66d9c8;
    color: #e9f1f5;
    font-weight: 650;
}
button.primary:hover, .actions button.primary:hover {
    background: #2c6665;
}
select, input:not([type=checkbox]):not([type=radio]):not([type=range]) {
    background: #151f28;
    border: 1px solid #405360;
    border-radius: 8px;
    color: #e9f1f5;
}
.panel { border-radius: 10px; }
details { border-radius: 8px; }
summary:hover { background: #30424e; }
::-webkit-scrollbar { width: 6px; height: 6px; }
::-webkit-scrollbar-thumb { background: #526977; border-radius: 8px; }
"""
