import asyncio
import json
from urllib.parse import urlsplit, urlunsplit
from textual.containers import Vertical
from textual.containers import VerticalScroll, Horizontal
from textual.widgets import Button, Input, Static

def safe_url(value):
    p = urlsplit(str(value))
    return urlunsplit((p.scheme, p.netloc.rsplit("@", 1)[-1], p.path, "", ""))

class ContextActions(Vertical):
    DEFAULT_CSS = "ContextActions { layer: foreground3; dock: right; width: 58; max-width: 90%; height: auto; max-height: 85%; background: $surface; border: round #549eaa; padding: 1; } ContextActions > VerticalScroll { height: auto; max-height: 100%; } ContextActions Horizontal { height: 3; } ContextActions Button { border: round #435361; width: 100%; height: 3; } ContextActions Horizontal Button { width: 8; min-width: 8; margin: 0 0 0 1; } ContextActions .credential-card { height: auto; border: round #435361; padding: 0 1; margin: 1 0; } ContextActions Input { width: 1fr; } ContextActions Static { height: auto; }"
    def __init__(self, workspace):
        super().__init__()
        self.workspace = workspace
        self.secrets = {}
        self.reveal_timer = None

    def compose(self):
        app = self.workspace
        pane = app.harbor_pane
        with VerticalScroll():
            yield Static("Cross-platform actions")
            yield Static("S3 | " + ("Connected" if app.aws_connected else "Disconnected"))
            with Vertical(classes="credential-card"):
                yield Static("Bucket information")
                yield Static("Bucket: " + (app.bucket or "Not selected"), markup=False)
                yield Static("Prefix: " + (app.prefix or "/"), markup=False)
                yield Static("Region: " + (getattr(app.cloud.session, "region_name", None) or "Not specified"), markup=False)
                yield Static("URI: " + ("s3://" + app.bucket + "/" + app.prefix if app.bucket else "Not selected"), markup=False)
                yield Button("Copy bucket information", id="s3-info", disabled=not bool(app.bucket))
                yield Button("Copy current bucket / prefix URI", id="s3-uri", disabled=not bool(app.bucket))
            yield Button("Manage AWS credentials", id="aws-creds", disabled=not app.aws_connected)
            yield Static("Harbor | " + ("Connected" if pane and pane.harbor else "Disconnected"))
            yield Button("Copy registry / repository reference", id="harbor-ref", disabled=not bool(pane and pane.harbor))
            yield Button("Manage Harbor credentials", id="harbor-creds", disabled=not bool(pane and pane.credentials))
            yield Static("STAC")
            yield Button("Copy selected item metadata (safe fields)", id="stac-items")
            yield Button("Copy selected asset URLs (without query tokens)", id="stac-assets")
            yield Static("Protected credentials — explicit reveal or copy", id="secret-heading")
            for i in range(3):
                with Vertical(classes="credential-card", id=f"secret-card-{i}"):
                    yield Static("", id=f"secret-label-{i}")
                    with Horizontal(id=f"secret-row-{i}"):
                        yield Input("", password=True, disabled=True, id=f"secret-{i}")
                        eye = Button("Show", id=f"eye-{i}", disabled=True)
                        eye.tooltip = "Reveal actual credential for 15 seconds"
                        yield eye
                        copy = Button("Copy", id=f"copy-{i}", disabled=True)
                        copy.tooltip = "Copy actual credential to system clipboard"
                        yield copy
            yield Static("", id="context-status", markup=False)
            yield Button("Close", id="context-close")

    def on_mount(self):
        self.query_one("#secret-heading").display = False
        for i in range(3):
            self.query_one(f"#secret-card-{i}").display = False
            self.query_one(f"#secret-label-{i}").display = False

    def status(self, value):
        self.query_one("#context-status", Static).update(value)

    def mask(self):
        for i in range(3):
            field = self.query_one(f"#secret-{i}", Input)
            field.password = True
            field.value = "********" if self.secrets.get(i, ("", ""))[1] else ""
            self.query_one(f"#eye-{i}", Button).label = "Show"

    def load_secrets(self, pairs):
        self.mask()
        self.secrets = dict(enumerate(pairs))
        for i in range(3):
            label, value = self.secrets.get(i, ("", ""))
            self.query_one("#secret-heading").display = True
            self.query_one(f"#secret-card-{i}").display = bool(label)
            self.query_one(f"#secret-label-{i}").display = bool(label)
            self.query_one(f"#secret-label-{i}", Static).update(label)
            self.query_one(f"#secret-{i}", Input).value = "********" if value else ""
            for kind in ("eye", "copy"):
                self.query_one(f"#{kind}-{i}", Button).disabled = not bool(value)

    def on_unmount(self):
        if self.reveal_timer:
            self.reveal_timer.stop()
        self.secrets.clear()

    async def on_button_pressed(self, event):
        event.stop()
        key = event.button.id
        app = self.workspace
        try:
            if key == "context-close":
                self.mask()
                self.secrets.clear()
                self.remove()
                app.query_one("#context-actions").focus()
                return
            if key == "aws-creds":
                creds = await asyncio.to_thread(app.cloud.session.get_credentials)
                if creds is None:
                    self.status("No active credentials.")
                    return
                c = await asyncio.to_thread(creds.get_frozen_credentials)
                self.load_secrets([("Access key ID", c.access_key), ("Secret access key", c.secret_key), ("Session token", c.token)])
                return
            if key == "harbor-creds":
                user, secret = app.harbor_pane.credentials
                self.load_secrets([("Username", user), ("Password / token", secret)])
                return
            if key.startswith("eye-"):
                i = int(key.split("-")[1])
                field = self.query_one(f"#secret-{i}", Input)
                was_masked = field.password
                if was_masked:
                    field.password = False
                    field.value = self.secrets[i][1]
                    self.query_one(f"#eye-{i}", Button).label = "Hide"
                    if self.reveal_timer:
                        self.reveal_timer.stop()
                    self.reveal_timer = self.set_timer(15, self.mask)
                else:
                    field.password = True
                    field.value = "********"
                    self.query_one(f"#eye-{i}", Button).label = "Show"
                return
            if key.startswith("copy-"):
                app.copy_to_clipboard(self.secrets[int(key.split("-")[1])][1])
                self.status("Copied explicitly. Clipboard may retain sensitive data.")
                return
            if key == "s3-info":
                value = json.dumps({"bucket": app.bucket, "prefix": app.prefix, "region": getattr(app.cloud.session, "region_name", None), "uri": "s3://" + app.bucket + "/" + app.prefix}, indent=2)
            elif key == "s3-uri":
                value = "s3://" + app.bucket + "/" + app.prefix
            elif key == "harbor-ref":
                pane = app.harbor_pane
                value = safe_url(pane.harbor.url).rstrip("/") + "/" + "/".join(x for x in (pane.project, pane.repo) if x)
            elif key in ("stac-items", "stac-assets"):
                from .stac_browser import StacBrowser
                items = app.query_one(StacBrowser).selected_items
                items = items.values() if isinstance(items, dict) else items
                output = []
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    assets = {k: safe_url(v["href"]) for k,v in item.get("assets", {}).items() if isinstance(v, dict) and v.get("href")}
                    output.append(assets if key == "stac-assets" else {"id": item.get("id"), "collection": item.get("collection"), "bbox": item.get("bbox"), "geometry": item.get("geometry"), "assets": assets})
                value = json.dumps(output, indent=2)
            else:
                return
            app.copy_to_clipboard(value)
            self.status("Context copied.")
        except Exception:
            self.status("Action unavailable. Check the active connection or selection.")
