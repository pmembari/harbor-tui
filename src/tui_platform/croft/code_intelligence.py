"""Croft Code Space IntelliSense readiness and conservative settings defaults.

Croft v0.2.258 itself implements LSP, completion UI, and managed ty/ruff
installation. This module checks the runtime, protects user preferences,
and makes Code Space's missing language support actionable.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

from ..croft_launcher import croft_environment

_LANGUAGE_TOOLS = {
    "python": ("ty", "ruff", "basedpyright-langserver"),
    "typescript": ("vtsls", "node"),
    "rust": ("rust-analyzer",),
    "go": ("gopls",),
    "yaml": ("yaml-language-server", "node"),
    "json": ("vscode-json-language-server", "node"),
    "bash": ("bash-language-server", "node"),
}
_LANGUAGE_EXTENSIONS = {
    "python": "lsp-python", "typescript": "lsp-typescript",
    "rust": "lsp-rust", "go": "lsp-go",
    "yaml": "lsp-yaml", "json": "lsp-json", "bash": "lsp-bash",
}


def _prefs_path(env: dict) -> Path:
    return Path(env.get("XDG_CONFIG_HOME") or Path(env.get("HOME") or Path.home()) / ".config") / "croft" / "config.json"


def _read_prefs(path: Path) -> dict | None:
    if not path.is_file():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        # Croft also accepts JSONC. Never rewrite a document we cannot parse;
        # don't destroy comments or user-specific settings.
        return None
    return value if isinstance(value, dict) else None


def prepare_completion_preferences(environ=None) -> bool:
    """Enable VS Code-like suggestions only for settings not explicitly chosen.

    Return False if the user's existing JSONC settings cannot be edited safely.
    In particular, never turn a disabled LSP extension back on automatically.
    """
    env = croft_environment(environ)
    path = _prefs_path(env)
    prefs = _read_prefs(path)
    if prefs is None:
        return False
    desired = {
        "disable_quick_suggestions": False,
        "word_based_suggestions": "matchingDocuments",
    }
    changed = False
    for name, value in desired.items():
        if name not in prefs:
            prefs[name] = value
            changed = True
    if not changed:
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    stage = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent,
            prefix=".croft-lsp-settings-", delete=False,
        ) as output:
            stage = Path(output.name)
            json.dump(prefs, output, ensure_ascii=False, indent=2)
            output.write("\n")
        os.replace(stage, path)
    finally:
        if stage is not None:
            stage.unlink(missing_ok=True)
    return True


def inspect_language_support(language="python", environ=None) -> dict:
    """Report observable readiness, never pretend a server is connected."""
    if language not in _LANGUAGE_TOOLS:
        raise ValueError(f"Unknown language: {language}")
    env = croft_environment(environ)
    prefs = _read_prefs(_prefs_path(env))
    disabled = set(prefs.get("disabled_extensions", [])) if isinstance(prefs, dict) \
        and isinstance(prefs.get("disabled_extensions"), list) else set()
    home = Path(env.get("HOME") or Path.home())
    servers = home / ".croft" / "servers"
    tools = {}
    for binary in _LANGUAGE_TOOLS[language]:
        on_path = shutil.which(binary, path=env.get("PATH"))
        croft_managed = servers / "uv" / "bin" / binary
        available = on_path or (str(croft_managed) if croft_managed.is_file() else None)
        tools[binary] = {"available": bool(available), "location": available}
    if language == "python":
        servers_usable = bool(tools["ty"]["available"] or
                              tools["basedpyright-langserver"]["available"])
    else:
        servers_usable = any(value["available"] for name, value in tools.items()
                             if name != "node")
    package = _LANGUAGE_EXTENSIONS[language]
    return {
        "language": language,
        "extension": package,
        "extension_enabled": package not in disabled,
        "language_server_detected": servers_usable,
        "tools": tools,
        "python_interpreter": sys.executable if language == "python" else None,
        "conda_prefix": env.get("CONDA_PREFIX") if language == "python" else None,
        "quick_suggestions_enabled": (
            prefs.get("disable_quick_suggestions") is not True
            if isinstance(prefs, dict) else None
        ),
        "manual_trigger": "Ctrl+Space",
        "note": (
            "This is a preflight check, not a connected-LSP test. Croft starts "
            "language servers lazily when a matching file is opened. Inspect "
            "Croft OUTPUT / LSP logs if completions remain absent."
        ),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Diagnose Croft IntelliSense")
    parser.add_argument("--language", default="python", choices=sorted(_LANGUAGE_TOOLS))
    parser.add_argument("--prepare", action="store_true",
                        help="Set non-invasive completion defaults while preserving user choices")
    args = parser.parse_args(argv)
    if args.prepare:
        changed = prepare_completion_preferences()
        if not changed:
            print("Existing Croft JSONC preferences were left unchanged.")
    report = inspect_language_support(args.language)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
