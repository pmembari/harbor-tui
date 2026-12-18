"""Headless-Chromium raster controls embedded inside the single Kitty screen.

The existing Textual Buttons remain the authoritative action targets. This
widget only draws and hit-tests SVG icon buttons; no credentials, URLs, or
resource metadata enter the Chromium page. If graphics or Chromium is missing,
the original accessible Textual buttons remain visible and functional.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import time
import shutil
from .shared.runtime_logs import record, record_exception

from PIL import Image
from textual import events
from textual.containers import Horizontal
from textual.widgets import Button, Static

from .chromium_theme import CHROMIUM_CSS


# Original local vector glyphs, using a consistent 24x24/round-stroke style.
# No remote icon font, browser window, CDN or network request is required.
ICON_PATHS = {
    "container": '<path d="M4 5h16v14H4z"/><path d="M4 10h16M8 5v5M12 5v5M16 5v5"/><path d="M8 15h3"/>',
    "database": '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
    "satellite": '<path d="m6 11 7 7M8 6l10 10M5 8l3-3 11 11-3 3z"/><path d="M3 3l4 4M17 17l4 4M3 10l4-4M14 20l4-4"/>',
    "grid": '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
    "search": '<circle cx="10.8" cy="10.8" r="6.8"/><path d="m16 16 5 5"/>',
    "zap": '<path d="m13 2-9 12h7l-1 8 10-12h-7z"/>',
    "shield": '<path d="M12 2 4.5 5v6.2C4.5 16 7.6 19.7 12 22c4.4-2.3 7.5-6 7.5-10.8V5z"/><path d="m9 12 2 2 4-4"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7h.01"/>',
    "folder": '<path d="M3 7V5a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v3"/><path d="M3 11h18l-3 9H6z"/>',
    "map": '<path d="m3 6 6-3 6 3 6-3v15l-6 3-6-3-6 3zM9 3v15M15 6v15"/>',
    "layers": '<path d="m12 2 9 5-9 5-9-5zM3 12l9 5 9-5M3 17l9 5 9-5"/>',
    "calendar": '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4M17 3v4M3 10h18M8 14h2M14 14h2"/>',
    "arrow-left": '<path d="M19 12H5M12 19l-7-7 7-7"/>',
    "arrow-right": '<path d="M5 12h14M12 5l7 7-7 7"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "minus": '<path d="M5 12h14"/>',
    "globe": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a15 15 0 0 1 0 18M12 3a15 15 0 0 0 0 18"/>',
    "undo": '<path d="M9 14 4 9l5-5M4 9h10a6 6 0 1 1-6 9"/>',
    "close": '<path d="M5 5 19 19M19 5 5 19"/>',
    "maximize": '<path d="M8 3H3v5M16 3h5v5M3 16v5h5M21 16v5h-5"/>',
    "eye": '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    "download": '<path d="M12 3v12m-5-5 5 5 5-5M4 17v4h16v-4"/>',
    "copy": '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h3"/>',
    "filter": '<path d="M3 5h18l-7 8v6l-4 2v-8z"/>',
    "refresh": '<path d="M20 6v6h-6M4 18v-6h6"/><path d="M5 10a8 8 0 0 1 14-4l1 6M4 12l1 6a8 8 0 0 0 14-4"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M12 2v3m0 14v3M2 12h3m14 0h3M4.9 4.9 7 7m10 10 2.1 2.1m0-14.2L17 7M7 17l-2.1 2.1"/>',
    "chevron": '<path d="m6 9 6 6 6-6"/>',
    "cloud": '<path d="M6 19a4 4 0 0 1-1-7.9A7 7 0 0 1 18 9a5 5 0 0 1 1 10z"/>',
    "key": '<circle cx="8" cy="15" r="4"/><path d="m11 12 9-9 2 2-2 2 1 1-2 2-2-2-4 4"/>',
    "check": '<path d="m4 12 5 5L20 6"/>',
    "trash": '<path d="M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14M10 11v6M14 11v6"/>',
}

# Match every native action to a meaningful offline SVG, rather than a
# duplicated font glyph. The mapping is shared by automatic button rows.
ACTION_ICON_KEYWORDS = (
    ("osm", "map"), ("railway", "map"), ("geographic", "map"),
    ("calendar", "calendar"), ("date", "calendar"), ("preview", "eye"),
    ("fit", "maximize"), ("zoom", "maximize"), ("fullscreen", "maximize"),
    ("map", "map"), ("aoi", "map"), ("draw", "map"), ("polygon", "map"),
    ("layers", "layers"), ("layer", "layers"), ("band", "layers"),
    ("copy", "copy"), ("clipboard", "copy"), ("export", "download"),
    ("download", "download"), ("save", "download"), ("report", "download"),
    ("open", "folder"), ("browse", "folder"), ("import", "folder"),
    ("load", "folder"), ("file", "folder"), ("refresh", "refresh"),
    ("reconnect", "refresh"), ("reset", "refresh"), ("sort", "filter"),
    ("filter", "filter"), ("search", "search"), ("find", "search"),
    ("clear", "trash"), ("delete", "trash"), ("remove", "trash"),
    ("cancel", "close"), ("close", "close"), ("stop", "close"),
    ("undo", "undo"), ("back", "arrow-left"), ("previous", "arrow-left"),
    ("prev", "arrow-left"), ("next", "arrow-right"), ("forward", "arrow-right"),
    ("go", "arrow-right"), ("apply", "check"), ("confirm", "check"),
    ("connect", "check"), ("select", "check"), ("auth", "shield"),
    ("login", "key"), ("profile", "shield"), ("credential", "key"),
    ("network", "cloud"), ("bucket", "database"), ("s3", "database"),
    ("terminal", "container"), ("history", "undo"),
    ("info", "info"), ("details", "info"), ("document", "info"),
    ("metadata", "info"), ("json", "info"), ("settings", "settings"),
    ("configure", "settings"), ("operation", "settings"),
    ("tool", "settings"), ("geokit", "layers"), ("collection", "grid"),
    ("item", "grid"), ("preview", "eye"),
)


def icon_for_action(control_id: str, label: str = "") -> str:
    name = str(control_id or "").casefold() + " " + str(label or "").casefold()
    # Semantic exceptions avoid generic "information" icons on specific actions.
    overrides = {
        "stac-preview-test": "shield", "stac-aoi-reproject": "refresh",
        "stac-aoi-to-geojson": "layers", "stac-aoi-from-drawing": "map",
        "stac-aoi-search-bbox": "search", "stac-menu-geokit": "layers",
        "stac-info-tab": "info", "stac-list-tab": "grid",
        "stac-aoi-tab": "map", "stac-preview-tab": "eye",
        "stac-page-prev": "arrow-left", "stac-page-next": "arrow-right",
        "stac-inspector-close": "close", "stac-menu-copy": "copy",
        "dock-close": "arrow-left", "dock-apps": "grid",
        "dock-runtimes": "container", "desktop-cancel": "arrow-left",
        "stac-map-2d": "map", "stac-map-3d": "globe",
        "stac-map-plus": "plus", "stac-map-minus": "minus",
    }
    if control_id in overrides:
        return overrides[control_id]
    for needle, icon in ACTION_ICON_KEYWORDS:
        if needle in name:
            return icon
    return "zap"


BUTTON_SETS = {
    "top": (
        ("harbor-platform", "Harbor", "container", "nav"),
        ("aws-platform", "S3", "database", "nav"),
        ("stac-open", "STAC", "satellite", "nav"),
        ("code-platform", "Apps", "grid", "nav"),
        ("jira-platform", "Jira", "check", "nav"),
        ("global-find", "Find", "search", "utility"),
        ("context-actions", "Actions", "zap", "utility"),
        ("workspace-info", "Information", "info", "utility"),
        ("auth-toggle", "Authentication", "shield", "utility"),
    ),
    "stac_search": (
        ("stac-find-place", "Find place", "search", "primary"),
        ("stac-search-draw-aoi", "Draw AOI", "map", "utility"),
        ("stac-search-use-aoi", "Use AOI", "layers", "utility"),
        ("stac-search-use-extent", "Map extent", "maximize", "utility"),
        ("stac-search-clear-area", "Clear area", "trash", "utility"),
        ("stac-calendar", "Calendar", "calendar", "utility"),
        ("stac-search-run", "Search STAC", "search", "primary"),
        ("stac-advanced-toggle", "Filters", "filter", "utility"),
        ("stac-search-close", "Close", "close", "utility"),
    ),
    "stac": (
        ("stac-open-url", "Open", "folder", "primary"),
        ("stac-auth", "Auth", "shield", "utility"),
        ("stac-search-toggle", "Search", "search", "utility"),
        ("stac-geokit", "GeoKit", "layers", "utility"),
        ("stac-map-toggle", "Map", "map", "utility"),
        ("stac-focus-map", "Focus", "maximize", "utility"),
        ("stac-back", "Back", "arrow-left", "utility"),
        ("stac-undo", "Undo", "undo", "utility"),
        ("stac-close", "Close", "close", "utility"),
    ),
    "s3": (
        ("back", "Back", "arrow-left", "utility"),
        ("refresh", "Refresh", "refresh", "utility"),
        ("preview-file", "Preview", "eye", "primary"),
        ("preview-full", "Full image", "maximize", "utility"),
        ("commands", "Commands", "zap", "utility"),
        ("terminal-toggle", "Terminal", "container", "utility"),
        ("stop-operations", "Stop", "close", "utility"),
    ),
    "harbor": (
        ("harbor-back", "Back", "arrow-left", "utility"),
        ("harbor-refresh", "Refresh", "refresh", "utility"),
        ("harbor-pull", "Pull", "download", "primary"),
        ("manage", "Operations", "settings", "utility"),
        ("tree", "Registry tree", "layers", "utility"),
        ("reconnect", "Reconnect", "refresh", "utility"),
        ("new-connection", "Connection", "shield", "utility"),
    ),
    "stac_profiles": (
        ("stac-profile-load", "Load", "folder", "utility"),
        ("stac-profile-env", "Import env", "cloud", "utility"),
        ("stac-profile-save", "Save & use", "check", "primary"),
        ("stac-profile-anonymous", "Anonymous", "shield", "utility"),
        ("stac-profile-cancel", "Cancel", "close", "utility"),
    ),
    "context_aws": (
        ("s3-info", "Bucket info", "info", "utility"),
        ("s3-uri", "Copy S3 URI", "copy", "utility"),
        ("bucket-load", "List buckets", "refresh", "utility"),
        ("context-close", "Close", "close", "utility"),
    ),
    "context_harbor": (
        ("harbor-ref", "Copy registry", "copy", "utility"),
        ("harbor-creds", "Credentials", "key", "utility"),
        ("context-close", "Close", "close", "utility"),
    ),
    "context_stac": (
        ("stac-items", "Copy items", "copy", "utility"),
        ("stac-assets", "Copy assets", "layers", "utility"),
        ("context-close", "Close", "close", "utility"),
    ),
    "jira": (
        ("jira-board-tab", "Board", "grid", "primary"),
        ("jira-install", "Install JiraTUI", "download", "utility"),
        ("jira-configure", "Configure Jira", "settings", "utility"),
        ("jira-open", "Issues (JiraTUI)", "folder", "utility"),
        ("jira-stop", "Stop Jira", "close", "utility"),
    ),
    "jira_board": (
        ("jira-board-list", "Boards", "grid", "utility"),
        ("jira-board-load", "Load board", "folder", "primary"),
        ("jira-board-refresh", "Refresh", "refresh", "utility"),
        ("jira-board-more", "Load more", "arrow-right", "utility"),
        ("jira-board-create", "Create issue", "plus", "utility"),
    ),
    "jira_detail": (
        ("jira-detail-save", "Save", "check", "primary"),
        ("jira-detail-close", "Close", "close", "utility"),
    ),
    "jira_auth": (
        ("jira-auth-test", "Test connection", "shield", "utility"),
        ("jira-auth-connect", "Connect", "check", "primary"),
        ("jira-auth-disconnect", "Disconnect", "close", "utility"),
        ("jira-auth-close", "Close", "close", "utility"),
    ),
    "context_jira": (
        ("context-close", "Close", "close", "utility"),
    ),
    "context_code": (
        ("apps-path", "Copy path", "copy", "utility"),
        ("context-close", "Close", "close", "utility"),
    ),
    "auth": (
        ("auth-connect", "Connect", "check", "primary"),
        ("auth-previous", "Previous", "undo", "utility"),
        ("auth-clear-history", "Clear history", "trash", "utility"),
        ("auth-configure", "AWS configure", "settings", "utility"),
        ("auth-sso", "SSO login", "key", "utility"),
        ("auth-close", "Close", "close", "utility"),
    ),
}


def display_label(control_id: str, label: str) -> str:
    """Strip legacy arrow glyphs when the SVG already communicates the action."""
    value = str(label or "").strip()
    if value in ("×", "✕", "✖", "X"):
        return "Close"
    if value in ("‹", "←"):
        return "Previous"
    if value in ("›", "→"):
        return "Next"
    for prefix in ("← ", "→ ", "‹ ", "› ", "▣ ", "◈ ", "▢ ", "⚲ "):
        if value.startswith(prefix):
            value = value[len(prefix):].strip()
    return value or control_id.replace("-", " ").title()



def svg_icon(name: str) -> str:
    """Return a locally bundled, non-interactive SVG for Chromium markup."""
    paths = ICON_PATHS.get(name, ICON_PATHS["info"])
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" '
            'viewBox="0 0 24 24" fill="none" stroke="currentColor" '
            'stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" '
            'aria-hidden="true">' + paths + '</svg>')


def markup_for_icons() -> str:
    """Iconise every Chromium-rendered inspector action, including lazy ones.

    Preserve the existing DOM and action routing; SVG is decorative only.
    Buttons added after pagination, selection or asset inspection are decorated
    by a MutationObserver with no remote fonts or icon downloads.
    """
    import json
    specific = {
        "back": "arrow-left", "fit": "maximize", "layer": "layers",
        "open": "folder", "clear": "trash", "sort": "map",
        "go": "arrow-right", "filterButton": "filter",
        "asset-preview": "eye", "asset-layer": "layers",
        "Preview": "eye", "Render on map": "layers",
        "page": "arrow-right", "previous": "arrow-left",
        "next": "arrow-right", "jump": "arrow-right",
    }
    synonyms = list(ACTION_ICON_KEYWORDS)
    return (
        "<style>button.has-svg-icon{display:inline-flex;align-items:center;"
        "justify-content:center;gap:6px;white-space:nowrap}"
        "button.has-svg-icon>svg{flex:none;width:15px;height:15px}</style><script>"
        "const __icons=" + json.dumps({key: svg_icon(key) for key in ICON_PATHS}) + ";"
        "const __iconOverride=" + json.dumps(specific) + ";"
        "const __iconKeywords=" + json.dumps(synonyms) + ";"
        "function decorateButtons(){for(const b of document.querySelectorAll('button')){"
        "if(b.classList.contains('has-svg-icon'))continue;"
        "const key=b.dataset.stacAction||b.id||b.textContent.trim();"
        "const name=(String(key)+' '+b.textContent).toLowerCase();"
        "let icon=__iconOverride[key];"
        "if(!icon){for(const [term,value] of __iconKeywords){"
        "if(name.includes(term)){icon=value;break}}}"
        "icon=icon||'zap';"
        "b.classList.add('has-svg-icon');"
        "b.insertAdjacentHTML('afterbegin',__icons[icon]||__icons.zap);"
        "}}"
        "new MutationObserver(decorateButtons).observe(document.body,"
        "{subtree:true,childList:true});decorateButtons();"
        "</script>"
    )


HTML_TEMPLATE = r"""<!doctype html><html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<style>
*{box-sizing:border-box}html,body{margin:0;width:100%;height:100%;overflow:hidden}
body{background:#151d25;color:#e9f1f5;font:12px system-ui,"DejaVu Sans",sans-serif}
.bar{width:100%;height:100%;display:flex;align-items:center;gap:5px;padding:4px 8px}
.bar.vertical{flex-direction:column;align-items:stretch;padding:3px;gap:0;overflow:hidden}
.bar.vertical button{width:100%;flex:1;min-height:0;height:auto;justify-content:flex-start;padding:0 6px;font-size:11px}
.bar.vertical .caption{display:inline !important}
button{height:30px;min-height:30px;display:inline-flex;gap:6px;align-items:center;
  justify-content:center;padding:0 10px;white-space:nowrap;font-size:12px;border-radius:8px;
  flex:none;cursor:pointer;user-select:none}
button svg{width:16px;height:16px;flex:none}
button.nav{background:transparent;border-color:transparent;color:#bfd0d9}
button.active,button.open{background:#204b4d;color:#e9f1f5;border-color:#487e7d}
button.primary{background:#204b4d;border-color:#66d9c8}
button:hover{background:#30424e;border-color:#536f7e}
button:active{background:#386b70}
button:disabled{opacity:.42;cursor:default}
.grow{flex:1;min-width:0}
.separator{width:1px;height:18px;background:#405360;flex:none;margin:0 2px}
.status{color:#9eb0bd;font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.status .dot{color:#66d9c8}
@media(max-width:930px){button.utility .caption{display:none}button.utility{padding:0 9px}}
@media(max-width:570px){button.nav .caption{display:none}button.nav{padding:0 8px}.status{display:none}}
__THEME__
</style></head><body><div class="bar __LAYOUT__" id="controls" role="toolbar" aria-label="Workspace commands"></div>
<script>
"use strict";
const ICONS=__ICONS__;
const BUTTONS=__BUTTONS__;
const group=__GROUP__;
const host=document.getElementById("controls");
let state={active:"aws",auth:false,actions:false,connected:false,stacAuth:false};
window.toolbarDirty=true;
const separators=new Set(["global-find"]);
for(const [id,label,icon,role] of BUTTONS){
 if(group==="top" && separators.has(id)){
  const line=document.createElement("span");line.className="separator";host.appendChild(line);
  const grow=document.createElement("span");grow.className="grow";host.appendChild(grow);
 }
 const b=document.createElement("button");b.type="button";b.dataset.control=id;
 b.className=role;b.title=label;b.setAttribute("aria-label",label);
 const glyph=document.createElement("span");glyph.innerHTML=ICONS[icon];b.appendChild(glyph.firstElementChild);
 const caption=document.createElement("span");caption.className="caption";caption.textContent=label;b.appendChild(caption);
 b.onmouseenter=()=>window.toolbarDirty=true;
 b.onmouseleave=()=>window.toolbarDirty=true;
 b.onfocus=()=>window.toolbarDirty=true;
 b.onblur=()=>window.toolbarDirty=true;
 host.appendChild(b);
}
if(group==="top"){
 const label=document.createElement("span");label.className="status";label.id="status";
 label.setAttribute("aria-live","off");host.insertBefore(label,host.querySelector('[data-control="global-find"]'));
}
window.toolbarSet=next=>{
 state=Object.assign({},state,next||{});
 for(const b of host.querySelectorAll("button")){
  const id=b.dataset.control;
  const target={"harbor-platform":"harbor","aws-platform":"aws","stac-open":"stac","code-platform":"code","jira-platform":"jira","jira-board-tab":"board","jira-open":"issues"}[id];
  b.classList.toggle("active",target===state.active);
  b.classList.toggle("open",id==="auth-toggle"?!!state.auth:id==="context-actions"?!!state.actions:id==="stac-auth"?!!state.stacAuth:false);
  b.style.display=(state.hidden&&state.hidden.includes(id))?"none":"";
  b.disabled=!!(state.disabled&&state.disabled.includes(id));
  if(state.labels&&state.labels[id]){
   b.querySelector(".caption").textContent=state.labels[id];
   b.title=state.labels[id];
  }
 }
 const status=document.getElementById("status");
 if(status){
  const label={aws:"S3",harbor:"Harbor",stac:"STAC",code:"Apps",jira:"Jira"}[state.active]||"Workspace";
  status.textContent=label+(state.active==="code"?" · Local":state.active==="stac"?" · Catalog":state.connected?" · Connected":" · Offline");
 }
 window.toolbarDirty=true;
};
window.toolbarHit=point=>{
 const el=document.elementFromPoint(point[0],point[1])?.closest("button[data-control]");
 return el&&!el.disabled?el.dataset.control:null;
};
window.toolbarFocus=()=>{
 const el=document.activeElement?.closest("button[data-control]");
 return el&&!el.disabled?el.dataset.control:null;
};
window.toolbarSet(state);
</script></body></html>"""


def render_html(group: str, buttons=None, *, vertical=False) -> str:
    if group not in BUTTON_SETS and group != "auto":
        raise ValueError("Unknown graphical control group")
    if buttons is None:
        buttons = BUTTON_SETS.get(group, ())
    return (HTML_TEMPLATE.replace("__THEME__", CHROMIUM_CSS)
            .replace("__LAYOUT__", "vertical" if vertical else "")
            .replace("__ICONS__", json.dumps({key: svg_icon(key) for key in ICON_PATHS}))
            .replace("__BUTTONS__", json.dumps(buttons))
            .replace("__GROUP__", json.dumps(group)))


# Kitty's Unicode-placeholder transport encodes image row/column coordinates
# with a finite diacritic table. Bounding the actual Textual image cells is
# essential: bounding screenshot pixels alone does not bound Rich's cell size.
KITTY_CONTROL_CELL_LIMIT = 256


def kitty_control_cell_limit():
    """Stay within the installed textual-image placeholder encoding limit."""
    try:
        from textual_image.renderable.tgp import _NUMBER_TO_DIACRITIC
        return min(KITTY_CONTROL_CELL_LIMIT, len(_NUMBER_TO_DIACRITIC))
    except (ImportError, TypeError):
        # Conservative fallback for library versions which hide this table.
        return 240


async def launch_controls_browser(driver):
    """Prefer Playwright Chromium; fall back to installed Chromium/Chrome."""
    try:
        return await driver.chromium.launch(headless=True)
    except Exception as bundled_error:
        tried = set()
        for name in ("chromium", "chromium-browser", "google-chrome-stable", "google-chrome", "google-chrome-beta"):
            executable = shutil.which(name)
            if not executable or executable in tried:
                continue
            tried.add(executable)
            try:
                browser = await driver.chromium.launch(headless=True, executable_path=executable)
            except Exception:
                continue
            record("Chromium controls", "Using installed Chromium-compatible browser")
            return browser
        raise bundled_error


class ChromiumControlStrip(Horizontal, can_focus=True):
    """Screenshot-backed SVG buttons; post original Textual Button.Pressed messages."""

    DEFAULT_CSS = """
    ChromiumControlStrip { display: none; height: 3; min-height: 3; width: 100%; }
    ChromiumControlStrip > #chromium-control-frame { height: 3; min-height: 3; width: 100%; }
    #stac-toolbar ChromiumControlStrip { width: 1fr; min-width: 32; }
    #stac-search-actions ChromiumControlStrip { width: 100%; min-width: 0; }
    #auth-panel ChromiumControlStrip { width: 100%; }
    ChromiumControlStrip.chromium-auto-row { width: 1fr; min-width: 6; height: 3; }
    ChromiumControlStrip.chromium-auto-menu { width: 100%; min-width: 0; height: auto; }
    #toolbar .command-row ChromiumControlStrip { width: 1fr; min-width: 26; }
    #harbor-toolbar .command-row ChromiumControlStrip { width: 1fr; min-width: 26; }
    """

    def __init__(self, owner, group="top", **kwargs):
        super().__init__(**kwargs)
        if group not in BUTTON_SETS and group != "auto":
            raise ValueError("Unknown Chromium button group")
        self.owner = owner
        self.group = group
        self.driver = self.browser = self.page = None
        self.viewport = (840, 44)
        self.started = False
        self.busy = False
        self.last_digest = None
        self.last_capture = 0.0
        self._pressed = None
        self._hover_point = None
        self._pending_state = None
        self._last_native_state = None
        self._runtime = None
        self._automatic_buttons = ()
        self._frame_ready = False
        self._capture_failures = 0
        self._kitty_cell_limit = None
        self._retry_after = 0.0

    def compose(self):
        from .aws.app import TGPImage, SixelImage, native_backend
        backend = native_backend()
        kind = TGPImage if backend == "kitty" else SixelImage if backend == "sixel" else None
        if kind is not None:
            frame = kind(Image.new("RGB", self.viewport, "#151d25"), id="chromium-control-frame")
            if backend == "kitty":
                # Apply before the first layout/render pass and retain on resize.
                # The containing strip can still span the whole screen; its
                # screenshot and pointer mapping use this bounded child region.
                self._kitty_cell_limit = kitty_control_cell_limit()
                frame.styles.max_width = self._kitty_cell_limit
                frame.styles.max_height = self._kitty_cell_limit
            yield frame
        else:
            yield Static("Graphical controls unavailable.", id="chromium-control-frame")

    def on_mount(self):
        self.set_interval(.35, self._start_if_visible)
        self.set_interval(.24, self.capture)
        self._start_if_visible()

    def _ancestors_visible(self):
        node = self.parent
        while node is not None and node is not self.app:
            if not getattr(node, "display", True) or not getattr(node, "visible", True):
                return False
            node = node.parent
        return True

    def _start_if_visible(self):
        from .aws.app import native_backend
        # Run the same graphical controls on native Kitty and in Docker.
        # If Chromium rendering fails, start()/capture() restore the native
        # Textual actions without removing navigation or keyboard access.
        if self.started or time.monotonic() < self._retry_after or native_backend() not in ("kitty", "sixel"):
            return
        if self.group == "auto" and not any(self._native_buttons()):
            return
        if self.has_class("chromium-auto-menu") and not self.display:
            return
        if not (self.is_mounted and self.parent and self._ancestors_visible()):
            return
        self.started = True
        self.run_worker(self.start(), group="chromium-controls-start", exclusive=True)

    def update_state(self, **state):
        """Pass only non-sensitive UI state; no endpoint or credentials."""
        self._pending_state = {**(self._pending_state or {}), **state}

    def _native_buttons(self):
        if self.group == "auto":
            # Direct siblings only: inputs, nested panels and other toolbars
            # retain their own independent semantics and focus order.
            if self.parent is None:
                return
            for child in self.parent.children:
                if isinstance(child, Button) and child.id:
                    yield child
            return
        for control, _, _, _ in BUTTON_SETS[self.group]:
            button = self.owner.query_one("#" + control, Button)
            yield button

    def _toggle_native(self, shown: bool):
        if self.group == "top":
            self.owner.query_one("#bar-platform").display = shown
        else:
            for button in self._native_buttons():
                button.display = (shown and self.parent.has_class("menu-open")
                                  if self.has_class("chromium-auto-menu") and self.parent
                                  else shown)

    async def start(self):
        try:
            # All control strips share one browser and independent DOM pages.
            runtime = getattr(self.app, "_chromium_controls_runtime", None)
            if runtime is None:
                runtime = {"lock": asyncio.Lock(), "driver": None,
                           "browser": None, "pages": 0, "retry_after": 0.0}
                self.app._chromium_controls_runtime = runtime
            self._runtime = runtime
            async with runtime["lock"]:
                if time.monotonic() < runtime.get("retry_after", 0):
                    self._retry_after = runtime["retry_after"]
                    self.started = False
                    return
                if runtime["browser"] is None:
                    from playwright.async_api import async_playwright
                    driver = None
                    try:
                        driver = await async_playwright().start()
                        browser = await launch_controls_browser(driver)
                    except Exception:
                        if driver is not None:
                            await driver.stop()
                        runtime["retry_after"] = time.monotonic() + 30
                        raise
                    runtime["driver"] = driver
                    runtime["browser"] = browser
                self.browser = runtime["browser"]
                self.page = await self.browser.new_page(viewport={"width":840, "height":44}, device_scale_factor=1)
                runtime["pages"] += 1
            if self.group == "auto":
                self._automatic_buttons = tuple(
                    (button.id, display_label(button.id, button.label.plain),
                     icon_for_action(button.id, button.label.plain),
                     "primary" if button.variant == "primary" else "utility")
                    for button in self._native_buttons())
                if not self._automatic_buttons:
                    raise RuntimeError("No sibling buttons to render")
                if self.has_class("chromium-auto-menu"):
                    rows = len(self._automatic_buttons)*3
                    if self._kitty_cell_limit is not None and rows > self._kitty_cell_limit:
                        raise RuntimeError("Graphical menu is too tall for the Kitty image renderer")
                    self.styles.height = rows
            await self.page.set_content(
                render_html(self.group, buttons=self._automatic_buttons if self.group=="auto" else None,
                            vertical=self.has_class("chromium-auto-menu")),
                wait_until="domcontentloaded")
            if not self.is_mounted:
                return
            # Keep the functional Textual buttons until Chromium has produced
            # its first image. A failed screenshot must not blank the toolbar.
            self.display = True
            self._frame_ready = False
            self.call_after_refresh(self.capture)
        except Exception as exc:
            # Keep keyboard-accessible native actions until graphics recover.
            record_exception("Chromium controls", "Starting " + self.group + " toolbar", exc)
            self.display = False
            self._retry_after = time.monotonic() + 30
            self.started = False
            if self.is_mounted:
                self._toggle_native(True)
            await self._close_browser()

    async def capture(self):
        if self.busy or not self.page or not self.display:
            return
        if not self.parent or not self._ancestors_visible():
            return
        now = time.monotonic()
        if now - self.last_capture < .24:
            return
        self.busy = True
        try:
            widget = self.query_one("#chromium-control-frame")
            region = widget.content_region
            if region.width < 5 or region.height < 2:
                return
            if self._kitty_cell_limit is not None and max(region.width, region.height) > self._kitty_cell_limit:
                # Defensive layout guard. Never submit an out-of-range frame.
                self._frame_ready = False
                self.display = False
                self._toggle_native(True)
                await self._close_browser()
                return
            vertical = self.has_class("chromium-auto-menu")
            size = (max(145 if vertical else 220, min(1600, region.width * 7)),
                    max(34, min(720 if vertical else 72, region.height * 14)))
            resized = size != self.viewport
            if resized:
                await self.page.set_viewport_size({"width":size[0], "height":size[1]})
                self.viewport = size
            native_state = {
                "disabled": [button.id for button in self._native_buttons() if button.disabled],
                "labels": ({} if self.group == "top" else
                           {button.id: (display_label(button.id, button.label.plain)
                                        if self.group == "auto" else button.label.plain)
                            for button in self._native_buttons()}),
                "hidden": (["auth-configure", "auth-sso"] if
                           self.group == "auth" and getattr(self.owner, "active_platform", "") == "harbor"
                           else []),
            }
            if native_state != self._last_native_state:
                self._pending_state = {**(self._pending_state or {}), **native_state}
                self._last_native_state = native_state
            if self._pending_state is not None:
                await self.page.evaluate("(s)=>window.toolbarSet(s)", self._pending_state)
                self._pending_state = None
            dirty = await self.page.evaluate("window.toolbarDirty")
            if not dirty and not resized:
                return
            await self.page.evaluate("window.toolbarDirty=false")
            raw = await self.page.screenshot(type="png", timeout=4000)
            digest = hashlib.blake2b(raw, digest_size=16).digest()
            if digest != self.last_digest:
                widget.image = Image.open(io.BytesIO(raw)).convert("RGB")
                self.last_digest = digest
            self.last_capture = now
            self._capture_failures = 0
            if not self._frame_ready:
                self._frame_ready = True
                self._toggle_native(False)
                if self.group == "top":
                    self.owner._render_platform()
        except Exception as exc:
            self._capture_failures += 1
            if self._capture_failures >= 3:
                # Restore clickable native controls if the graphics backend
                # cannot keep producing images (common in container PTYs).
                self._frame_ready = False
                self.display = False
                if self.is_mounted:
                    self._toggle_native(True)
                record_exception("Chromium controls", "Capturing " + self.group + " toolbar", exc)
                self._retry_after = time.monotonic() + 30
                self.started = False
                await self._close_browser()
        finally:
            self.busy = False

    def point(self, event):
        frame = self.query_one("#chromium-control-frame")
        region = frame.content_region
        if not region.width or not region.height or not region.contains(event.screen_x, event.screen_y):
            return None
        return ((event.screen_x - region.x + .5) * self.viewport[0] / region.width,
                (event.screen_y - region.y + .5) * self.viewport[1] / region.height)

    def on_mouse_down(self, event: events.MouseDown):
        pos = self.point(event)
        if pos and self.page and event.button == 1:
            event.stop()
            self.focus()
            self._pressed = pos

    async def on_mouse_up(self, event: events.MouseUp):
        pos, previous = self.point(event), self._pressed
        self._pressed = None
        if not (pos and previous and self.page and event.button == 1):
            return
        event.stop()
        if abs(pos[0] - previous[0]) + abs(pos[1] - previous[1]) > 50:
            return
        try:
            control = await self.page.evaluate("(p)=>window.toolbarHit(p)", list(pos))
            if control:
                self._press_native(control)
                await self.page.evaluate("window.toolbarDirty=true")
        except Exception:
            pass

    def _press_native(self, control):
        items = self._automatic_buttons if self.group=="auto" else BUTTON_SETS[self.group]
        if control not in {row[0] for row in items}:
            return
        button = self.owner.query_one("#" + control, Button)
        if not button.disabled:
            button.post_message(Button.Pressed(button))

    def on_mouse_move(self, event: events.MouseMove):
        pos = self.point(event)
        if pos is None or not self.page:
            return
        position = (round(pos[0] / 7), round(pos[1] / 7))
        if position == self._hover_point:
            return
        self._hover_point = position
        self.run_worker(self._hover(*pos), group="chromium-hover", exclusive=True)

    async def _hover(self, x, y):
        try:
            await self.page.mouse.move(x, y)
            await self.page.evaluate("window.toolbarDirty=true")
        except Exception:
            pass

    async def on_key(self, event: events.Key):
        if not self.page or event.key in ("escape", "ctrl+q"):
            return
        if event.key in ("enter", "space"):
            control = await self.page.evaluate("window.toolbarFocus()")
            if control:
                event.stop()
                self._press_native(control)
                return
        if event.key not in ("tab", "shift+tab", "left", "right"):
            return
        event.stop()
        alias = {"tab": "Tab", "shift+tab": "Shift+Tab",
                 "left": "ArrowLeft", "right": "ArrowRight"}[event.key]
        await self.page.keyboard.press(alias)
        await self.page.evaluate("window.toolbarDirty=true")

    async def _close_browser(self):
        runtime = self._runtime
        if self.page is not None:
            try:
                await self.page.close()
            except Exception:
                pass
            self.page = None
            if runtime is not None:
                async with runtime["lock"]:
                    runtime["pages"] = max(0, runtime["pages"] - 1)
                    if runtime["pages"] == 0:
                        browser, driver = runtime["browser"], runtime["driver"]
                        runtime["browser"] = runtime["driver"] = None
                        if browser is not None:
                            try:
                                await browser.close()
                            except Exception:
                                pass
                        if driver is not None:
                            try:
                                await driver.stop()
                            except Exception:
                                pass
        self.browser = self.driver = None

    async def on_unmount(self):
        await self._close_browser()



