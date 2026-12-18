"""VS Code declarative contribution compatibility for Croft Code Space.

This module deliberately does not implement a JavaScript VS Code extension
host. It accepts a *local* VSIX for manifest inspection and importing
compatible declarative snippet contributions into Croft's native snippets.json.
No extension entrypoint, install script or native code is extracted/executed.
"""
from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
import zipfile

MAX_VSIX_BYTES = 25 * 1024 * 1024
MAX_MANIFEST_BYTES = 512 * 1024
MAX_SNIPPET_BYTES = 512 * 1024
MAX_ITEMS = 750
SAFE_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{1,149}$")
SUPPORTED_CONTRIBUTIONS = ("snippets", "themes")
INERT_CONTRIBUTIONS = ("commands", "configuration", "keybindings", "languages")
RUNTIME_CONTRIBUTIONS = (
    "views", "viewsContainers", "debuggers", "notebooks", "taskDefinitions",
    "terminal", "authentication", "customEditors", "menus", "walkthroughs",
    "grammars", "iconThemes",
)


def config_root(environ=None) -> Path:
    env = os.environ if environ is None else environ
    root = env.get("XDG_CONFIG_HOME")
    home = env.get("HOME") or str(Path.home())
    return Path(root if root else Path(home) / ".config") / "croft"


def _read_json(raw: bytes, limit: int, what: str) -> dict:
    if len(raw) > limit:
        raise ValueError(f"{what} is too large")
    doc = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(doc, dict):
        raise ValueError(f"{what} must contain a JSON object")
    return doc


def _safe_doc_path(source: str) -> str:
    """VSIX paths must stay under extension/; don't follow archive symlinks."""
    if not isinstance(source, str):
        raise ValueError("Invalid extension contribution path")
    value = source.replace("\\", "/").removeprefix("./")
    path = PurePosixPath(value)
    if not value or path.is_absolute() or ".." in path.parts:
        raise ValueError("Unsafe extension contribution path")
    if len(path.parts) > 18 or len(value) > 350:
        raise ValueError("Extension contribution path too long")
    return str(PurePosixPath("extension") / path)


def inspect_vsix(filename: str | Path) -> dict:
    file = Path(filename).expanduser().resolve(strict=True)
    if not file.is_file() or file.suffix.lower() != ".vsix":
        raise ValueError("Choose a local .vsix file")
    if file.stat().st_size > MAX_VSIX_BYTES:
        raise ValueError("VSIX file exceeds the download size limit")
    with zipfile.ZipFile(file) as package:
        members = package.infolist()
        if len(members) > 3000:
            raise ValueError("VSIX has too many archive entries")
        for entry in members:
            # File mode 0120000 signifies a UNIX symlink.
            if ((entry.external_attr >> 16) & 0o170000) == 0o120000:
                raise ValueError("VSIX contains a symbolic link")
        manifest = package.getinfo("extension/package.json")
        if manifest.file_size > MAX_MANIFEST_BYTES:
            raise ValueError("VS Code extension manifest too large")
        doc = _read_json(package.read(manifest), MAX_MANIFEST_BYTES, "extension manifest")
        publisher = doc.get("publisher")
        name = doc.get("name")
        if not isinstance(publisher, str) or not isinstance(name, str) or \
                not SAFE_IDENTIFIER.fullmatch(publisher + "." + name):
            raise ValueError("VSIX extension identifier is invalid")
        contributes = doc.get("contributes") or {}
        if not isinstance(contributes, dict):
            raise ValueError("Invalid contributes definition")
        snippets = contributes.get("snippets") or []
        if not isinstance(snippets, list) or len(snippets) > 100:
            raise ValueError("Invalid snippets contribution")
        converted = {}
        for record in snippets:
            if not isinstance(record, dict):
                raise ValueError("Malformed snippet declaration")
            rel = _safe_doc_path(record.get("path"))
            language = record.get("language")
            if language is not None and (not isinstance(language, str) or
                                         len(language) > 80):
                raise ValueError("Invalid snippet language identifier")
            try:
                entry = package.getinfo(rel)
            except KeyError as exc:
                raise ValueError(f"Declared snippets document is missing: {rel}") from exc
            if entry.file_size > MAX_SNIPPET_BYTES or entry.is_dir():
                raise ValueError("Invalid snippet document")
            data = _read_json(package.read(entry), MAX_SNIPPET_BYTES, "snippets")
            for title, snippet in data.items():
                if not isinstance(title, str) or not isinstance(snippet, dict):
                    continue
                prefix = snippet.get("prefix")
                body = snippet.get("body")
                if not isinstance(prefix, (str, list)) or not isinstance(body, (str, list)):
                    continue
                if isinstance(prefix, list) and not all(isinstance(p, str) for p in prefix):
                    continue
                if isinstance(body, list) and not all(isinstance(line, str) for line in body):
                    continue
                # Preserve VS Code tab stops and multiline body exactly.
                scope = snippet.get("scope")
                if not isinstance(scope, str):
                    scope = language or ""
                result = {"prefix": prefix, "body": body}
                if scope:
                    result["scope"] = scope
                if isinstance(snippet.get("description"), str):
                    result["description"] = snippet["description"]
                key = f"{publisher}.{name}: {title}"
                if key in converted:
                    key = f"{key} ({scope or 'global'})"
                if len(converted) >= MAX_ITEMS:
                    raise ValueError("Too many snippet definitions")
                converted[key] = result
        contributed = sorted(contributes)
        unsupported = sorted({
            key for key in contributed
            if key not in SUPPORTED_CONTRIBUTIONS
        })
        return {
            "id": publisher + "." + name,
            "display_name": doc.get("displayName") or name,
            "version": doc.get("version") or "",
            "snippets": converted,
            "themes": [
                {"label": entry.get("label"), "path": entry.get("path")}
                for entry in (contributes.get("themes") or [])
                if isinstance(entry, dict)
            ],
            "unsupported": unsupported,
            "runtime_required": bool(doc.get("main") or doc.get("browser")),
            "native_host_required": any(k in contributes for k in RUNTIME_CONTRIBUTIONS),
            "executable_extension": bool(doc.get("main") or doc.get("browser")),
        }


def import_snippets(filename: str | Path, environ=None) -> dict:
    info = inspect_vsix(filename)
    root = config_root(environ)
    path = root / "snippets.json"
    if path.exists():
        doc = _read_json(path.read_bytes(), 4 * 1024 * 1024, "Croft snippets")
    else:
        doc = {}
    changed = 0
    existing = 0
    for name, value in info["snippets"].items():
        if name in doc:
            # User's existing snippets always take precedence.
            existing += 1
        else:
            doc[name] = value
            changed += 1
    if changed:
        root.mkdir(parents=True, exist_ok=True)
        staged = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=root, mode="w", encoding="utf-8",
                prefix=".croft-snippets-", delete=False,
            ) as output:
                staged = Path(output.name)
                json.dump(doc, output, ensure_ascii=False, indent=2)
                output.write("\n")
            os.replace(staged, path)
        finally:
            if staged:
                staged.unlink(missing_ok=True)
    return {
        "extension": info["id"],
        "imported": changed,
        "already_present": existing,
        "unsupported": info["unsupported"],
        "runtime_required": info["runtime_required"],
        "theme_count": len(info["themes"]),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Inspect local VSIX and import native Croft snippets")
    parser.add_argument("vsix", help="Path to local VSIX")
    parser.add_argument("--install-snippets", action="store_true",
                        help="Safely import compatible snippets into Croft")
    args = parser.parse_args(argv)
    result = import_snippets(args.vsix) if args.install_snippets else inspect_vsix(args.vsix)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
