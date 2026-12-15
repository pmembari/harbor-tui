"""Read-only VS Code Marketplace index bridge for Croft's native Extensions panel.

Croft's own native installer remains the only source of executable extensions.
Microsoft Marketplace VSIX files and JavaScript extension hosts are not
downloaded or executed. The bridge publishes bounded, atomic JSON metadata.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
import argparse
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.request import Request, urlopen

GALLERY = "https://marketplace.visualstudio.com/_apis/public/gallery/extensionquery"
MAX_RESPONSE = 3 * 1024 * 1024
ID = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")
NATIVE_EQUIVALENTS = {
    # These are native equivalents; nothing here executes Marketplace code.
    "ms-python.python": ("lsp-python", "native"),
    "ms-python.debugpy": ("dap-python", "native"),
    "rust-lang.rust-analyzer": ("lsp-rust", "native"),
    "golang.go": ("lsp-go", "native"),
    "redhat.vscode-yaml": ("lsp-yaml", "native"),
    "ms-vscode.cpptools": ("lsp-cpp", "native"),
    "vscodevim.vim": ("vim", "native"),
    "esbenp.prettier-vscode": ("lsp-typescript", "native"),
    "ms-vscode.vscode-typescript-next": ("lsp-typescript", "native"),
    "tamasfe.even-better-toml": ("lsp-toml", "native"),
    "ms-toolsai.jupyter": ("notebook", "native"),
    "dbaeumer.vscode-eslint": ("", "unsupported"),
    "hashicorp.terraform": ("", "unsupported"),
    "ms-kubernetes-tools.vscode-kubernetes-tools": ("", "unsupported"),
    "ms-azuretools.vscode-docker": ("", "unsupported"),
    "freecodecamp.freecodecamp-dark-vscode-theme": ("", "theme"),
    "github.github-vscode-theme": ("", "theme"),
}
CROFT_IDS = {
    "lsp-python": "ms-python.python",
    "dap-python": "ms-python.debugpy",
    "lsp-rust": "rust-lang.rust-analyzer",
    "lsp-go": "golang.go",
    "lsp-yaml": "redhat.vscode-yaml",
    "lsp-cpp": "ms-vscode.cpptools",
    "vim": "vscodevim.vim",
    "lsp-typescript": "ms-vscode.vscode-typescript-next",
    "lsp-toml": "tamasfe.even-better-toml",
}
RESULT_LIMIT = 25
CACHE_TTL = timedelta(hours=24)


def config_root(environ=None):
    env = dict(os.environ if environ is None else environ)
    return Path(env.get("XDG_CONFIG_HOME") or Path(env.get("HOME") or Path.home()) / ".config") / "croft"


def _safe(value, limit=240):
    if not isinstance(value, str):
        return ""
    return "".join(ch if ch >= " " else " " for ch in value).strip()[:limit]


def _fetch(query, *, exact=False):
    """Use the public gallery index for metadata only; never fetch VSIX."""
    criteria = [
        {"filterType": 8, "value": "Microsoft.VisualStudio.Code"},
        {"filterType": 7 if exact else 10, "value": query},
    ]
    payload = {
        "filters": [{"criteria": criteria, "pageNumber": 1,
                     "pageSize": RESULT_LIMIT, "sortBy": 4, "sortOrder": 0}],
        "assetTypes": [], "flags": 914,
    }
    request = Request(GALLERY, data=json.dumps(payload).encode(),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json;api-version=3.0-preview.1",
            "User-Agent": "TUI-Platform-Croft-Extensions/1.0",
        })
    with urlopen(request, timeout=14) as response:
        if not response.geturl().startswith("https://"):
            raise RuntimeError("Gallery redirected outside HTTPS")
        raw = response.read(MAX_RESPONSE + 1)
    if len(raw) > MAX_RESPONSE:
        raise RuntimeError("Gallery metadata response is too large")
    doc = json.loads(raw)
    results = doc.get("results") or []
    return (results[0].get("extensions") or []) if results else []


def _parse(extension):
    publisher = extension.get("publisher") or {}
    namespace = _safe(publisher.get("publisherName"), 90)
    shortname = _safe(extension.get("extensionName"), 90)
    identifier = f"{namespace}.{shortname}"
    if not ID.fullmatch(identifier):
        return None
    versions = extension.get("versions") or []
    version = versions[0] if versions else {}
    assets = version.get("files") or []
    icon = next((
        _safe(file.get("source"), 750) for file in assets
        if file.get("assetType") == "Microsoft.VisualStudio.Services.Icons.Default"
    ), "")
    if icon and not icon.startswith("https://"):
        icon = ""
    stats = extension.get("statistics") or []
    def stat(key):
        for value in stats:
            if str(value.get("statisticName", "")).casefold() == key:
                try:
                    return max(0, float(value.get("value", 0)))
                except (TypeError, ValueError):
                    return 0
        return 0
    target, compat = NATIVE_EQUIVALENTS.get(identifier.casefold(), ("", "unsupported"))
    categories = extension.get("categories") or []
    if any("theme" in str(category).casefold() for category in categories):
        compat, target = "theme", ""
    verified = bool(publisher.get("isDomainVerified", False))
    return {
        "id": identifier,
        "name": _safe(extension.get("displayName") or shortname, 120),
        "publisher": namespace,
        "description": _safe(extension.get("shortDescription"), 320),
        "version": _safe(version.get("version"), 60),
        "icon": icon,
        "installs": int(stat("install")),
        "rating": round(stat("averagerating"), 2),
        "verified": verified,
        "compatibility": compat,
        "croft_target": target or None,
    }


def _write(path, document):
    path.parent.mkdir(parents=True, exist_ok=True)
    stage = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent,
            prefix=".croft-extension-", delete=False
        ) as stream:
            stage = Path(stream.name)
            json.dump(document, stream, ensure_ascii=False, separators=(",", ":"))
            stream.write("\n")
        os.replace(stage, path)
    finally:
        if stage is not None:
            stage.unlink(missing_ok=True)


def _read(path):
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def _merge_metadata(root, results):
    path = root / "extension_metadata.json"
    old = _read(path)
    for result in results:
        if isinstance(result, dict) and ID.fullmatch(str(result.get("id", ""))):
            old[result["id"]] = {
                k: result[k] for k in ("publisher", "name", "description",
                                      "installs", "rating", "icon", "verified", "version")
            }
    # Keep a bounded, well-defined native map so Rust can show the correct
    # publisher beside each built-in entry, even without network later.
    for croft_id, vscode_id in CROFT_IDS.items():
        remote = old.get(vscode_id)
        if isinstance(remote, dict):
            old[croft_id] = remote
    if len(old) > 400:
        old = {k: v for k, v in list(old.items())[-400:]}
    _write(path, old)


def search(query, *, environ=None, fetcher=_fetch):
    query = _safe(query, 100)
    if len(query) < 3:
        return []
    root = config_root(environ)
    try:
        source = fetcher(query)
        results = [record for ext in source if (record := _parse(ext)) is not None]
        results = results[:RESULT_LIMIT]
    except (OSError, TimeoutError, ValueError, RuntimeError) as exc:
        # Keep previous successful queries cached; don't claim success when
        # the provider is offline or returns malformed data.
        _write(root / "extension_error.json",
               {"query": query, "error": type(exc).__name__})
        return []
    _merge_metadata(root, results)
    _write(root / "extension_search.json", {
        "query": query, "results": results,
        "updated": datetime.now(timezone.utc).isoformat(),
    })
    return results


def sync_native(*, environ=None, fetcher=_fetch):
    root = config_root(environ)
    stamp = root / "extension_metadata_stamp.json"
    previous = _read(stamp)
    try:
        updated = datetime.fromisoformat(previous["updated"])
    except (ValueError, KeyError, TypeError):
        updated = datetime.min.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) - updated < CACHE_TTL:
        return
    results = []
    # Fetch only one carefully matched item per native extension. Parallel
    # lookups are bounded to avoid overwhelming provider endpoints.
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {pool.submit(fetcher, vscode_id, exact=True): vscode_id
                   for vscode_id in CROFT_IDS.values()}
        for future in as_completed(futures):
            expected = futures[future]
            try:
                for extension in future.result():
                    row = _parse(extension)
                    if row and row["id"].casefold() == expected.casefold():
                        results.append(row)
                        break
            except (OSError, TimeoutError, ValueError, RuntimeError):
                continue
    if results:
        _merge_metadata(root, results)
        _write(stamp, {"updated": datetime.now(timezone.utc).isoformat()})


def main(argv=None):
    parser = argparse.ArgumentParser(description="Croft Marketplace metadata bridge")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--search", metavar="QUERY")
    action.add_argument("--sync-native", action="store_true")
    args = parser.parse_args(argv)
    if args.sync_native:
        sync_native()
    else:
        results = search(args.search)
        for result in results:
            print(f"{result['id']}: {result['compatibility']}")


if __name__ == "__main__":
    main()
