"""Scriptable Harbor commands; TUI remains the default entry point."""
import argparse
import getpass
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import quote, urlsplit

import httpx

from .__about__ import __version__
from .auth import docker_credentials
from .client import artifact_kind
from .retry import request as retry_request
from .pull import probe_clients, resolve_pull

logger = logging.getLogger('harbor_tui')


def configure_logging(enabled):
    logger.propagate = False
    if not logger.handlers:
        logger.addHandler(logging.NullHandler())
    if not enabled:
        return
    directory = Path.home() / '.local' / 'state' / 'harbor-tui'
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory.chmod(0o700)
    fd = os.open(directory / 'debug.log', os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    os.fchmod(fd, 0o600)
    handler = logging.StreamHandler(os.fdopen(fd, 'a'))
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)


def segment(value):
    """Quote one API path segment; reject path traversal and control characters."""
    if not value or value in {".", ".."} or any(ord(c) < 32 for c in value):
        raise ValueError("Invalid resource name")
    return quote(value, safe="")


def repository_path(project, repository):
    """Harbor requires a doubly escaped repository path within its API route."""
    name = repository.removeprefix(project + "/")
    return f"projects/{segment(project)}/repositories/{quote(segment(name), safe='')}"


def resource_path(project, repository, reference=None):
    path = repository_path(project, repository)
    return path if reference is None else path + "/artifacts/" + segment(reference)


class HarborAPI:
    def __init__(self, registry, username, secret):
        self.client = httpx.Client(
            base_url=registry.rstrip("/") + "/api/v2.0/",
            auth=(username, secret),
            timeout=30,
            follow_redirects=False,
        )

    def close(self):
        self.client.close()

    def request(self, method, path, **kwargs):
        response = retry_request(self.client, method, path, **kwargs)
        response.raise_for_status()
        if response.status_code == 204 or not response.content:
            return {"ok": True, "status": response.status_code}
        if response.headers.get("content-type", "").startswith("application/json"):
            return response.json()
        return {"ok": True, "status": response.status_code}

    def list(self, path):
        items = []
        page = 1
        while True:
            batch = self.request("GET", path, params={"page": page, "page_size": 100})
            if not isinstance(batch, list):
                raise ValueError("Unexpected Harbor API response")
            items.extend(batch)
            if len(batch) < 100:
                return items
            page += 1


def resolve_auth(registry, username=None):
    user = username or os.getenv("HARBOR_USERNAME")
    secret = os.getenv("HARBOR_SECRET")
    if secret and user:
        return user, secret
    if not secret:
        saved = docker_credentials(urlsplit(registry).netloc)
        if saved and (not user or user == saved[0]):
            return saved
    if not sys.stdin.isatty():
        raise ValueError("Credentials missing: set HARBOR_USERNAME/HARBOR_SECRET or configure Docker credentials")
    if not user:
        user = input("Harbor username: ")
    return user, secret or getpass.getpass("Harbor CLI secret: ")


def display(data, fmt):
    if fmt == "json":
        print(json.dumps(data, indent=2, sort_keys=True))
    elif isinstance(data, list):
        if not data:
            print("(empty)")
        else:
            for row in data:
                if isinstance(row, dict):
                    print("\t".join(str(row.get(k, "")) for k in ("name", "digest", "artifact_count", "repo_count") if k in row) or json.dumps(row))
                else:
                    print(str(row))
    else:
        print(json.dumps(data, indent=2, sort_keys=True))


def parse(argv=None):
    parser = argparse.ArgumentParser(description="TUI Platform and platform engineering CLI")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--registry", required=True, help="HTTPS Harbor host or URL")
    parser.add_argument("--username", help="Harbor username (otherwise env, Docker config or prompt)")
    parser.add_argument("--output", choices=["table", "json"], default="table")
    parser.add_argument("--engine", choices=["auto", "docker", "podman"], default="auto")
    parser.add_argument("--download-dir", default=os.getenv("HARBOR_DOWNLOAD_DIR", "harbor-downloads"))
    parser.add_argument("--yes", action="store_true", help="Approve write operations")
    parser.add_argument("--dry-run", action="store_true", help="Describe a planned write without contacting Harbor")
    parser.add_argument("--debug", action="store_true", help="Enable redacted local diagnostic logging")
    commands = parser.add_subparsers(dest="group")
    commands.add_parser("tui", help="Launch the interactive browser")
    commands.add_parser("doctor", help="Check registry and local pull clients")
    for command in ("query", "tree"):
        q = commands.add_parser(command)
        if command == "query":
            q.add_argument("scope", choices=["projects","repositories","artifacts","tags"])
        else:
            q.set_defaults(scope="artifacts")
        q.add_argument("--project", default="*")
        q.add_argument("--path", default="*")
        q.add_argument("--type", dest="kind", choices=["Any","Image","CWL","Helm","OCI"], default="Any")
        q.add_argument("--severity", choices=["Any","Critical","High","Medium","Low","None","Unknown"], default="Any")
        q.add_argument("--limit", type=int, default=100)
        q.add_argument("--budget", type=int, default=100)
    project = commands.add_parser("project")
    p = project.add_subparsers(dest="action", required=True)
    p.add_parser("list")
    c = p.add_parser("create"); c.add_argument("name"); c.add_argument("--public", action="store_true")
    c = p.add_parser("delete"); c.add_argument("name")
    repo = commands.add_parser("repo")
    r = repo.add_subparsers(dest="action", required=True)
    c = r.add_parser("list"); c.add_argument("project")
    c = r.add_parser("delete"); c.add_argument("project"); c.add_argument("repository")
    artifact = commands.add_parser("artifact")
    a = artifact.add_subparsers(dest="action", required=True)
    c = a.add_parser("list"); c.add_argument("project"); c.add_argument("repository")
    c = a.add_parser("inspect"); c.add_argument("project"); c.add_argument("repository"); c.add_argument("reference")
    c = a.add_parser("delete"); c.add_argument("project"); c.add_argument("repository"); c.add_argument("reference")
    c = a.add_parser("copy"); c.add_argument("project"); c.add_argument("repository"); c.add_argument("--from", dest="source", required=True)
    c = a.add_parser("scan"); c.add_argument("project"); c.add_argument("repository"); c.add_argument("reference")
    c = a.add_parser("pull"); c.add_argument("project"); c.add_argument("repository"); c.add_argument("reference")
    c = a.add_parser("push"); c.add_argument("project"); c.add_argument("repository"); c.add_argument("tag")
    c.add_argument("file", type=Path); c.add_argument("--artifact-type", required=True)
    c.add_argument("--media-type", default="application/octet-stream")
    tag = commands.add_parser("tag")
    t = tag.add_subparsers(dest="action", required=True)
    c = t.add_parser("list"); c.add_argument("project"); c.add_argument("repository"); c.add_argument("reference")
    c = t.add_parser("create"); c.add_argument("project"); c.add_argument("repository"); c.add_argument("reference"); c.add_argument("name")
    c = t.add_parser("delete"); c.add_argument("project"); c.add_argument("repository"); c.add_argument("reference"); c.add_argument("name")
    chart = commands.add_parser("chart")
    h = chart.add_subparsers(dest="action", required=True)
    c = h.add_parser("push"); c.add_argument("project"); c.add_argument("archive", type=Path)
    c.add_argument("--namespace", default="", help="Optional repository namespace below project")
    image = commands.add_parser("image")
    im = image.add_subparsers(dest="action", required=True)
    c = im.add_parser("push"); c.add_argument("project"); c.add_argument("repository"); c.add_argument("tag"); c.add_argument("--from", dest="local", required=True)
    return parser, parser.parse_args(argv)


def execute_client(command):
    """External tools inherit configured auth; never print their output or secrets."""
    result = subprocess.run(command, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.returncode:
        raise RuntimeError(f"Local client failed with exit code {result.returncode}")
    return {"ok": True, "client": Path(command[0]).name}


def require_client(kind, preferred="auto"):
    clients = probe_clients()
    if kind in ("oras", "helm"):
        status, executable = clients.get(kind, ("missing", None))
        if status != "ready":
            raise ValueError(f"{kind} is missing or unavailable; authenticate it separately")
        return executable
    order = ["docker", "podman"] if preferred == "auto" else [preferred, "podman" if preferred == "docker" else "docker"]
    for engine in order:
        status, executable = clients.get(engine, ("missing", None))
        if status == "ready":
            return executable
    raise ValueError("No usable Docker or Podman engine")


def run(args, registry, credentials=None):
    group, action = args.group, getattr(args, "action", None)
    if group == "doctor":
        clients = {k: {"status": status, "path": path} for k, (status, path) in probe_clients().items()}
        user, secret = credentials if credentials is not None else resolve_auth(registry, args.username)
        api = HarborAPI(registry, user, secret)
        try:
            api.request("GET", "projects", params={"page": 1, "page_size": 1})
        finally:
            api.close()
        from .support import clipboard_status
        return {"api": "reachable", "clients": clients, "clipboard": clipboard_status()}
    project = getattr(args, "project", None)
    repository = getattr(args, "repository", None)
    reference = getattr(args, "reference", None)
    target = repository_path(project, repository) if repository is not None else ""
    if group == "project" and action == "create":
        method, path, payload = "POST", "projects", {"project_name": args.name, "metadata": {"public": str(args.public).lower()}}
    elif group == "project" and action == "delete":
        method, path, payload = "DELETE", "projects/" + segment(args.name), None
    elif group == "repo" and action == "delete":
        method, path, payload = "DELETE", repository_path(project, repository), None
    elif group == "artifact" and action == "copy":
        method, path, payload = "POST", target + "/artifacts", None
    elif group == "artifact" and action == "scan":
        method, path, payload = "POST", resource_path(project, repository, reference) + "/scan", None
    elif group == "artifact" and action == "delete":
        method, path, payload = "DELETE", resource_path(project, repository, reference), None
    elif group == "tag" and action == "create":
        method, path, payload = "POST", resource_path(project, repository, reference) + "/tags", {"name": args.name}
    elif group == "tag" and action == "delete":
        method, path, payload = "DELETE", resource_path(project, repository, reference) + "/tags/" + segment(args.name), None
    else:
        method = None

    mutates = method is not None or (group == "artifact" and action == "push") or (group == "image" and action == "push") or (group == "chart" and action == "push")
    if mutates:
        if group == "artifact" and action == "push":
            filename = args.file.expanduser().resolve()
            if not filename.is_file():
                raise ValueError("Upload file does not exist")
            destination = urlsplit(registry).netloc + "/" + project + "/" + repository.removeprefix(project + "/") + ":" + args.tag
            plan = {"operation": "oras push", "target": destination, "file": str(filename), "artifact_type": args.artifact_type, "media_type": args.media_type}
        elif group == "chart" and action == "push":
            filename = args.archive.expanduser().resolve()
            if not filename.is_file() or filename.suffix != ".tgz":
                raise ValueError("Helm push requires an existing chart .tgz archive")
            if args.namespace and (args.namespace.startswith("/") or args.namespace.endswith("/") or ".." in args.namespace.split("/")):
                raise ValueError("Invalid chart namespace")
            destination = "oci://" + urlsplit(registry).netloc + "/" + project + ("/" + args.namespace if args.namespace else "")
            plan = {"operation": "helm push", "repository": destination, "archive": str(filename)}
        elif group == "image" and action == "push":
            destination = urlsplit(registry).netloc + "/" + project + "/" + repository.removeprefix(project + "/") + ":" + args.tag
            plan = {"operation": "image push", "target": destination, "local_image": args.local}
        else:
            plan = {"method": method, "path": path, "payload": payload}
            if group == "artifact" and action == "copy":
                plan["params"] = {"from": args.source}
        if args.dry_run:
            return {"dry_run": True, "plan": plan}
        if not args.yes:
            raise ValueError("This writes to the registry; inspect --dry-run, then supply --yes")
        from .permissions import check
        auth = credentials if credentials is not None else resolve_auth(registry, args.username)
        permission_api = HarborAPI(registry, *auth)
        try:
            check(permission_api, group + " " + action, args.name if group == "project" and action == "delete" else project)
        finally:
            permission_api.close()
        credentials = auth
        if group == "artifact" and action == "push":
            executable = require_client("oras")
            return execute_client([executable, "push", destination, str(filename) + ":" + args.media_type, "--artifact-type", args.artifact_type])
        if group == "chart" and action == "push":
            executable = require_client("helm")
            return execute_client([executable, "push", str(filename), destination])
        if group == "image" and action == "push":
            executable = require_client("image", args.engine)
            execute_client([executable, "tag", args.local, destination])
            return execute_client([executable, "push", destination])
    user, secret = credentials if credentials is not None else resolve_auth(registry, args.username)
    api = HarborAPI(registry, user, secret)
    try:
        if group in ("query", "tree"):
            from .query import query, path_tree
            result = query(api, args.scope, args.project, args.path, args.kind, args.severity, args.limit, args.budget)
            return path_tree(result) if group == "tree" else result
        if method:
            if group == "artifact" and action == "copy":
                return api.request(method, path, params={"from": args.source})
            return api.request(method, path, json=payload) if payload is not None else api.request(method, path)
        if group == "project" and action == "list":
            return api.list("projects")
        if group == "repo" and action == "list":
            return api.list("projects/" + segment(project) + "/repositories")
        if group == "artifact" and action == "list":
            return api.list(target + "/artifacts")
        if group == "artifact" and action == "inspect":
            return api.request("GET", resource_path(project, repository, reference))
        if group == "tag" and action == "list":
            return api.list(resource_path(project, repository, reference) + "/tags")
        if group == "artifact" and action == "pull":
            data = api.request("GET", resource_path(project, repository, reference))
            digest = data.get("digest")
            if not digest:
                raise ValueError("Artifact has no digest")
            kind = artifact_kind(data)
            full_ref = urlsplit(registry).netloc + "/" + project + "/" + repository.removeprefix(project + "/")
            command = resolve_pull(kind, full_ref, data, probe_clients(), args.engine, args.download_dir, version=reference if kind == "Helm" and not reference.startswith("sha256:") else None)
            if kind != "Image":
                Path(args.download_dir).expanduser().resolve().mkdir(parents=True, exist_ok=True)
            result = execute_client(command)
            return {**result, "kind": kind, "digest": digest}
        raise ValueError("Unsupported operation")
    finally:
        api.close()


def error(message):
    colored = sys.stderr.isatty() and "NO_COLOR" not in os.environ
    print(("\\033[31m✗ ERROR\\033[0m " if colored else "ERROR: ") + message, file=sys.stderr)


def main(argv=None):
    parser, args = parse(argv)
    registry = args.registry if "://" in args.registry else "https://" + args.registry
    parts = urlsplit(registry)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.path not in ("", "/") or parts.query or parts.fragment:
        parser.error("--registry must be a plain HTTPS registry host")
    if args.group in (None, "tui"):
        from .app import main as tui_main
        forwarded = ["--registry", registry, "--engine", args.engine, "--download-dir", args.download_dir]
        if args.username:
            forwarded.extend(["--username", args.username])
        if args.debug:
            forwarded.append("--debug")
        return tui_main(forwarded)
    try:
        configure_logging(args.debug)
        logger.info("Command group=%s action=%s dry_run=%s", args.group, getattr(args, "action", ""), args.dry_run)
        result = run(args, registry)
        logger.info("Command succeeded group=%s action=%s", args.group, getattr(args, "action", ""))
        display(result, args.output)
        return 0
    except httpx.HTTPStatusError as exc:
        logger.warning("Harbor API HTTP %d", exc.response.status_code)
        error(f"Harbor API returned HTTP {exc.response.status_code}")
    except (httpx.RequestError, ValueError, RuntimeError, OSError) as exc:
        logger.warning("Command failure class=%s", type(exc).__name__)
        # Never echo HTTPX exceptions containing userinfo or auth headers.
        if isinstance(exc, httpx.RequestError):
            error("Harbor API connection failed")
        else:
            error(str(exc))
    return 1


if __name__ == "__main__":
    sys.exit(main())
