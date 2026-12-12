"""Local non-secret connection history."""
import json
import os
from pathlib import Path
import tempfile

FIELDS = ("profile", "region", "endpoint", "bucket")


def path():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "platform-tui" / "aws-history.json"


def clean(entry):
    return {key: entry.get(key, "") for key in FIELDS
            if isinstance(entry.get(key, ""), str)}


def load():
    try:
        data = json.loads(path().read_text(encoding="utf-8"))
        return [clean(x) for x in data[:10] if isinstance(x, dict)] if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def remember(entry):
    entry = clean(entry)
    target = path()
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    records = [entry] + [x for x in load() if x != entry]
    fd, name = tempfile.mkstemp(dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(records[:10], stream, indent=2)
        os.replace(name, target)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def clear():
    path().unlink(missing_ok=True)
