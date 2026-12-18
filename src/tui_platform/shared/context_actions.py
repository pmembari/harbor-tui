import asyncio
import json
from urllib.parse import urlsplit, urlunsplit
from textual.containers import Vertical
from textual.containers import VerticalScroll, Horizontal
from textual.widgets import Button, Input, Static, Collapsible
from ..chromium_controls import ChromiumControlStrip

def safe_url(value):
    p = urlsplit(str(value))
    return urlunsplit((p.scheme, p.netloc.rsplit("@", 1)[-1], p.path, "", ""))

class ContextActions(Vertical):
    DEFAULT_CSS = "ContextActions { layer: foreground3; dock: right; width: 52; max-width: 90%; height: auto; max-height: 85%; background: #202b35; border: round #405360; padding: 1; } ContextActions > VerticalScroll { height: auto; max-height: 100%; } ContextActions Horizontal { height: 3; } ContextActions Button { border: round #435361; width: 100%; height: 3; } ContextActions Horizontal Button { width: 8; min-width: 8; margin: 0 0 0 1; } ContextActions .credential-card { height: auto; border: round #435361; padding: 0 1; margin: 1 0; } ContextActions Input { width: 1fr; } ContextActions Static { height: auto; } ContextActions #bucket-list { height: auto; } ContextActions .bucket-secret-row { height: 3; } ContextActions .bucket-secret-value { width: 1fr; height: 3; background: #101820; border: round #435361; padding: 0 1; } ContextActions .bucket-secret-row Button { width: 8; min-width: 8; } ContextActions Collapsible { height: auto; border: round #435361; }"
    def __init__(self, workspace):
        super().__init__()
        self.workspace = workspace
        self.secrets = {}
        self.reveal_timer = None
        self.bucket_names = []

    def compose(self):
        app = self.workspace
        pane = app.harbor_pane
        with VerticalScroll():
            platform=app.active_platform
            yield ChromiumControlStrip(self, group="context_" + platform, id="chromium-context-actions")
            yield Static({"aws":"S3 actions","harbor":"Harbor actions","stac":"STAC actions","code":"Apps actions","jira":"Jira actions"}[platform])
            if platform=="aws":
                yield Static("S3 | " + ("Connected" if app.aws_connected else "Disconnected"))
                with Vertical(classes="credential-card"):
                    yield Static("Bucket information")
                    yield Static("Bucket: " + (app.bucket or "Not selected"), markup=False)
                    yield Static("Prefix: " + (app.prefix or "/"), markup=False)
                    yield Static("Region: " + (getattr(app.cloud.session, "region_name", None) or "Not specified"), markup=False)
                    yield Static("URI: " + ("s3://" + app.bucket + "/" + app.prefix if app.bucket else "Not selected"), markup=False)
                    yield Button("Copy bucket information", id="s3-info", disabled=not bool(app.bucket))
                    yield Button("Copy current bucket / prefix URI", id="s3-uri", disabled=not bool(app.bucket))
                yield Button("Load available buckets", id="bucket-load", disabled=not app.aws_connected)
                yield Input(placeholder="Search buckets", id="bucket-search")
                yield Vertical(id="bucket-list")
            elif platform=="harbor":
                yield Static("Harbor | " + ("Connected" if pane and pane.harbor else "Disconnected"))
                yield Button("Copy registry / repository reference", id="harbor-ref", disabled=not bool(pane and pane.harbor))
                yield Button("Manage Harbor credentials", id="harbor-creds", disabled=not bool(pane and pane.credentials))
            elif platform=="stac":
                yield Static("STAC")
                yield Button("Copy selected item metadata (safe fields)", id="stac-items")
                yield Button("Copy selected asset URLs (without query tokens)", id="stac-assets")
            elif platform=="jira":
                yield Static("Use the JiraTUI controls in the Jira workspace to search, edit and manage work items.")
            else:
                yield Button("Copy workspace path", id="apps-path")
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
        if self.workspace.active_platform=="aws" and self.workspace.bucket:
            self.bucket_names = [self.workspace.bucket]
            self.run_worker(self.render_buckets(), group="initial-buckets", exclusive=True)
        for i in range(3):
            self.query_one(f"#secret-card-{i}").display = False
            self.query_one(f"#secret-label-{i}").display = False

    async def on_input_changed(self, event):
        if event.input.id == "bucket-search":
            await self.render_buckets()

    async def render_buckets(self):
        holder = self.query_one("#bucket-list", Vertical)
        await holder.remove_children()
        query = self.query_one("#bucket-search", Input).value.casefold()
        for name in self.bucket_names:
            if query not in name.casefold():
                continue
            await holder.mount(BucketCard(self.workspace, name))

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
        if isinstance(event.button.parent, BucketCard) or event.button.id is None:
            return
        event.stop()
        key = event.button.id
        app = self.workspace
        try:
            if key == "context-close":
                self.mask()
                self.secrets.clear()
                self.remove()
                toggle = app.query_one("#context-actions", Button)
                toggle.remove_class("menu-open")
                toggle.focus()
                return
            if key == "bucket-load":
                client = app.cloud.session.client("s3", endpoint_url=getattr(app.cloud, "endpoint", None) or None)
                def names():
                    result = []
                    try:
                        for page in client.get_paginator("list_buckets").paginate():
                            result.extend(b["Name"] for b in page.get("Buckets", []))
                    finally:
                        client.close()
                    return result
                try:
                    self.bucket_names = sorted(set(await asyncio.to_thread(names)))
                    self.status(f"{len(self.bucket_names)} buckets available.")
                except Exception:
                    self.bucket_names = [app.bucket] if app.bucket else []
                    self.status("Bucket listing unavailable; showing known bucket only.")
                await self.render_buckets()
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
            if key == "apps-path":
                from pathlib import Path
                value = str(Path.cwd())
            elif key == "s3-info":
                value = json.dumps({"bucket": app.bucket, "prefix": app.prefix, "region": getattr(app.cloud.session, "region_name", None), "uri": "s3://" + app.bucket + "/" + app.prefix}, indent=2)
            elif key == "s3-uri":
                value = "s3://" + app.bucket + "/" + app.prefix
            elif key == "harbor-ref":
                pane = app.harbor_pane
                value = safe_url(pane.harbor.url).rstrip("/") + "/" + "/".join(x for x in (pane.project, pane.repo) if x)
            elif key in ("stac-items", "stac-assets"):
                from ..stac_browser import StacBrowser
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


class BucketCard(Collapsible):
    def __init__(self, workspace, name):
        self.workspace = workspace
        self.bucket_name = name
        self.values = {}
        self.timer = None
        super().__init__(Static("s3://" + name + "/", markup=False),
            Static("Permissions: not verified", id="bucket-details", markup=False),
            Button("Inspect permissions / objects", id="inspect"),
            Button("Copy bucket URI", id="uri"),
            Collapsible(Static("AWS credentials | active identity"),
                Button("Load credentials", id="load"),
                *[Vertical(Static(label), Horizontal(Static("••••••••", id=f"value-{i}", markup=False, classes="bucket-secret-value"),
                    Button("Show", id=f"show-{i}", disabled=True), Button("Copy", id=f"clip-{i}", disabled=True), classes="bucket-secret-row"),
                    classes="credential-card") for i,label in enumerate(("Access key ID","Secret access key","Session token"))],
                title="Credentials", collapsed=False),
            title=name, collapsed=False)

    def on_mount(self):
        self.run_worker(self.load_credentials(), group="bucket-credentials", exclusive=True)

    async def load_credentials(self):
        try:
            def read():
                c = self.workspace.cloud.session.get_credentials().get_frozen_credentials()
                return {0:c.access_key,1:c.secret_key,2:c.token}
            self.values = await asyncio.to_thread(read)
            self.mask()
            for i in range(3):
                for prefix in ("show","clip"):
                    self.query_one(f"#{prefix}-{i}", Button).disabled = not bool(self.values.get(i))
        except Exception:
            self.mask()

    def mask(self):
        for i in range(3):
            self.query_one(f"#value-{i}", Static).update("••••••••" if self.values.get(i) else "Unavailable")
            self.query_one(f"#show-{i}", Button).label = "Show"

    def on_unmount(self):
        if self.timer:
            self.timer.stop()
        self.values.clear()

    def on_collapsible_collapsed(self, event):
        self.mask()
        self.values.clear()
        for i in range(3):
            self.query_one(f"#show-{i}", Button).disabled = True
            self.query_one(f"#clip-{i}", Button).disabled = True

    async def on_button_pressed(self, event):
        key = event.button.id or ""
        if key not in ("inspect","uri","load") and not key.startswith(("show-","clip-")):
            return
        event.stop()
        app = self.workspace
        try:
            if key == "uri":
                app.copy_to_clipboard("s3://" + self.bucket_name + "/")
            elif key == "load":
                def credentials():
                    c = app.cloud.session.get_credentials().get_frozen_credentials()
                    return {0:c.access_key,1:c.secret_key,2:c.token}
                self.values = await asyncio.to_thread(credentials)
                self.mask()
                for i in range(3):
                    for prefix in ("show","clip"):
                        self.query_one(f"#{prefix}-{i}", Button).disabled = not bool(self.values.get(i))
            elif key.startswith("show-"):
                i = int(key[-1])
                button = event.button
                if button.label.plain == "Hide":
                    self.mask()
                else:
                    self.mask()
                    self.query_one(f"#value-{i}", Static).update(self.values[i])
                    button.label = "Hide"
                    if self.timer:
                        self.timer.stop()
                    self.timer = self.set_timer(15,self.mask)
            elif key.startswith("clip-"):
                app.copy_to_clipboard(self.values[int(key[-1])])
            elif key == "inspect":
                def inspect():
                    client = app.cloud.session.client("s3", endpoint_url=getattr(app.cloud,"endpoint",None) or None)
                    lines = ["Profile: " + str(getattr(app.cloud.session,"profile_name",None) or "default")]
                    try:
                        for label, method in (("Region","get_bucket_location"),("Versioning","get_bucket_versioning"),("Encryption","get_bucket_encryption"),("Public access block","get_public_access_block"),("List objects","list_objects_v2")):
                            try:
                                args = {"Bucket":self.bucket_name}
                                if method == "list_objects_v2":
                                    args.update(MaxKeys=10,Delimiter="/")
                                data = getattr(client,method)(**args)
                                if method == "list_objects_v2":
                                    lines.append(label + ": Allowed (first 10 entries)")
                                    lines.extend("  " + x["Key"] for x in data.get("Contents",[]))
                                    lines.extend("  " + x["Prefix"] for x in data.get("CommonPrefixes",[]))
                                elif method == "get_bucket_location":
                                    lines.append(label + ": " + str(data.get("LocationConstraint") or "us-east-1"))
                                else:
                                    lines.append(label + ": " + json.dumps({k:v for k,v in data.items() if k != "ResponseMetadata"}))
                            except Exception as exc:
                                code = getattr(exc,"response",{}).get("Error",{}).get("Code","")
                                lines.append(label + ": " + ("Denied" if code in ("AccessDenied","403","Forbidden") else "Not verified"))
                        lines.append("Read / Write / Delete objects: Not verified")
                        return "\n".join(lines)
                    finally:
                        client.close()
                self.query_one("#bucket-details", Static).update(await asyncio.to_thread(inspect))
        except Exception:
            self.query_one("#bucket-details", Static).update("Action unavailable. Check connection.")

