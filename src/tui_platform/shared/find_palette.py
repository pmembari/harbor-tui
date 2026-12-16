"""Local Foreground 3 search; never indexes authentication inputs or raw logs."""
import re
import difflib
import sqlite3
import os
from pathlib import Path
from rich.text import Text
from textual.screen import ModalScreen
from textual.containers import Vertical, Horizontal
from textual.widgets import Input, Button, Static, DataTable
from textual.binding import Binding

COMMANDS = (
    ("code-platform", "Open Code", "all", "editor programming python javascript rust c++ yaml cwl"),
    ("harbor-platform", "Open Harbor", "all", "registry docker"),
    ("aws-platform", "Open S3", "all", "aws bucket storage"),
    ("stac-open", "Open STAC", "all", "satellite catalog"),
    ("jira-platform", "Open Jira", "all", "jira issues projects tickets work items"),
    ("auth-toggle", "Authentication", "all", "connect login"),
    ("diagnostic-history", "Show activity history", "all", "diagnostics logs"),
    ("copy-diagnostics", "Copy diagnostics", "all", "clipboard"),
    ("panel-terminal", "Show terminal", "all", "shell command"),
    ("panel-logs", "Show logs", "all", "activity"),
    ("stac-menu-browse", "Browse STAC items", "stac", "collections"),
    ("stac-menu-details", "Item details", "stac", "metadata"),
    ("stac-menu-fit", "Fit selected footprints", "stac", "zoom map extent polygon"),
    ("stac-menu-clear", "Clear selection", "stac", "uncheck footprints"),
    ("stac-menu-geokit", "Open GeoKit", "stac", "raster satellite image"),
    ("stac-menu-aoi-panel", "AOI / WKT", "stac", "polygon geometry area"),
    ("stac-search-toggle", "STAC search filters", "stac", "date catalog"),
    ("harbor-refresh", "Refresh Harbor", "harbor", "reload registry"),
    ("harbor-back", "Harbor back", "harbor", "navigate"),
)

def similarity(query, label, aliases):
    q = query.casefold()
    name = label.casefold()
    hay = name + " " + aliases.casefold()
    if not q:
        return 0.5
    if q == name:
        return 1.0
    if name.startswith(q):
        return .95
    if q in hay:
        return .85
    it = iter(name)
    if all(any(c == x for x in it) for c in q):
        return .7
    try:
        from rapidfuzz.fuzz import WRatio
        return WRatio(q, hay) / 100
    except ImportError:
        return max(difflib.SequenceMatcher(None, q, word).ratio() for word in hay.split())

def usage(action=None):
    try:
        root = Path(os.environ.get("XDG_STATE_HOME") or Path.home()/".local/state") / "tui-platform"
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = root / "action-usage.sqlite"
        fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        os.fchmod(fd, 0o600)
        os.close(fd)
        db = sqlite3.connect(path, timeout=.05)
        try:
            with db:
                db.execute("CREATE TABLE IF NOT EXISTS usage (id TEXT PRIMARY KEY, n INTEGER, last INTEGER)")
                if action:
                    db.execute("INSERT INTO usage VALUES (?,1,strftime('%s','now')) ON CONFLICT(id) DO UPDATE SET n=n+1,last=excluded.last", (action,))
                return {k:(n,t) for k,n,t in db.execute("SELECT id,n,last FROM usage")}
        finally:
            db.close()
    except (OSError, sqlite3.Error):
        return {}

class FindPalette(ModalScreen):
    CSS = """
    FindPalette { align: right top; background: transparent; }
    #find-box { width: 76; max-width: 100%; height: auto; max-height: 85%; margin: 4 1 0 0; background: #202a34; border: round #526575; padding: 0 1; }
    #find-box Horizontal { height: 3; }
    #find-box Button { min-width: 5; width: auto; }
    #find-query { width: 1fr; }
    #find-results { height: 12; }
    #find-status { height: 2; }
    """
    BINDINGS = [Binding("escape", "close", "Close", priority=True),
                Binding("down", "next", "Next", priority=True),
                Binding("up", "previous", "Previous", priority=True),
                Binding("enter", "choose", "Choose", priority=True)]
    def __init__(self, owner, mode):
        super().__init__()
        self.owner = owner
        self.mode = mode
        self.regex = False
        self.matches = []
        self.stats = usage()
        self.source_screen = owner.screen

    def compose(self):
        with Vertical(id="find-box"):
            yield Static("Foreground 3 | Find & Actions")
            with Horizontal():
                yield Button("Text", id="find-text")
                yield Button("All", id="find-global")
                yield Button("Actions", id="find-actions")
                yield Button(".*", id="find-regex")
                yield Button("Copy", id="find-copy")
                yield Button("×", id="find-close")
            yield Input(placeholder="Search text or actions", id="find-query")
            yield DataTable(id="find-results", cursor_type="row")
            yield Static("", id="find-status")

    def on_mount(self):
        self.query_one(DataTable).add_columns("Match", "Source")
        self.query_one(Input).focus()
        self.refresh_results()

    def on_input_changed(self, event):
        self.refresh_results()

    def refresh_results(self):
        import time
        q = self.query_one(Input).value[:256]
        table = self.query_one(DataTable)
        table.clear()
        self.matches = []
        status = self.query_one("#find-status", Static)
        pattern = None
        if self.regex and q:
            # Restrict regex to simple patterns to avoid nested repetition stalls.
            if any(c in q for c in ("(", ")", "{", "}", "|")):
                status.update("Regex groups, alternation and counted repeats are disabled.")
                return
            try:
                pattern = re.compile(q, re.I)
            except re.error:
                status.update("Invalid regular expression")
                return
        platform = self.owner.active_platform
        if self.mode == "actions":
            ranked = []
            for key,label,scope,aliases in COMMANDS:
                if scope not in ("all", platform):
                    continue
                widgets = self.source_screen.query("#"+key)
                if not widgets or widgets.first().disabled:
                    continue
                sim = (1 if pattern.search(label+" "+aliases) else 0) if pattern else similarity(q,label,aliases)
                if q and sim < .45:
                    continue
                n,last = self.stats.get(key,(0,0))
                score = .5*sim + .25*(scope==platform) + .15*min(n/10,1) + .1*max(0,1-(time.time()-last)/604800)
                ranked.append((score,key,label,scope))
            for _,key,label,scope in sorted(ranked, reverse=True):
                self.matches.append((key,label,None))
                table.add_row(label,scope)
        elif q:
            ids = {"stac": ("stac-table","stac-table-right"), "aws": ("table",), "harbor": ("harbor-table",)}
            targets = sum(ids.values(), ()) if self.mode=="global" else ids.get(platform,())
            for key in targets:
                for source in self.source_screen.query("#"+key):
                    for row in range(min(source.row_count, 1000)):
                        for cell in source.get_row_at(row):
                            value = cell.plain if isinstance(cell,Text) else str(cell)
                            value = value[:2048]
                            match = pattern.search(value) if pattern else re.search(re.escape(q),value,re.I)
                            if match:
                                shown = Text(value)
                                shown.stylize("black on yellow", *match.span())
                                self.matches.append((key,value,row))
                                table.add_row(shown,key)
                                if len(self.matches)>=500:
                                    break
                        if len(self.matches)>=500:
                            break
                    if len(self.matches)>=500:
                        break
                if len(self.matches)>=500:
                    break
        status.update(f"{self.mode.title()} | {len(self.matches)} results | Enter: open / copy")

    def action_next(self):
        self.query_one(DataTable).action_cursor_down()

    def action_previous(self):
        self.query_one(DataTable).action_cursor_up()

    def action_close(self):
        self.dismiss()

    def action_choose(self):
        self.choose(False)

    def choose(self, copy):
        i = self.query_one(DataTable).cursor_row
        if not 0 <= i < len(self.matches):
            return
        key,value,row = self.matches[i]
        if self.mode == "actions" and not copy:
            widgets = self.source_screen.query("#"+key)
            if widgets and not widgets.first().disabled:
                button = widgets.first()
                usage(key)
                self.dismiss()
                self.owner.call_after_refresh(button.press)
        else:
            self.owner.copy_to_clipboard(value)
            if row is not None and not copy:
                widgets = self.source_screen.query("#"+key)
                if widgets:
                    widget = widgets.first()
                    self.dismiss()
                    def reveal():
                        if widget.display:
                            widget.focus()
                            widget.move_cursor(row=row)
                    self.owner.call_after_refresh(reveal)
            else:
                self.query_one("#find-status", Static).update("Copied to clipboard")

    def on_button_pressed(self, event):
        key = event.button.id
        if key == "find-close":
            self.dismiss()
        elif key == "find-copy":
            self.choose(True)
        elif key == "find-regex":
            self.regex = not self.regex
            event.button.variant = "primary" if self.regex else "default"
            self.refresh_results()
        else:
            self.mode = key.removeprefix("find-")
            self.refresh_results()
        event.stop()

