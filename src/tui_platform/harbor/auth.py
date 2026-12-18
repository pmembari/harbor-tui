import base64
import json
import os
from pathlib import Path
import subprocess
import shutil

def docker_config_path(location=None):
    path = Path(location or os.environ.get('DOCKER_CONFIG') or Path.home() / '.docker').expanduser()
    return path if path.name == 'config.json' else path / 'config.json'

def docker_credentials(host, location=None):
    """Return username/password for an exact registry host, or None."""
    path = docker_config_path(location)
    try:
        config = json.loads(path.read_text())
        if not isinstance(config, dict):
            return None
    except (OSError, ValueError, RuntimeError):
        return None
    auths = config.get("auths") or {}
    helpers = config.get("credHelpers") or {}
    keys = (host, "https://" + host, "https://" + host + "/v1/")
    key = next((k for k in keys if k in helpers or k in auths), host)
    helper = helpers.get(key) or config.get("credsStore")
    if helper:
        executable = shutil.which("docker-credential-" + helper)
        if not executable:
            return None
        try:
            result = subprocess.run([executable, "get"], input=key, text=True, capture_output=True, timeout=5, check=True)
            data = json.loads(result.stdout)
            user, secret = data.get("Username"), data.get("Secret")
            if user and user != "<token>" and secret:
                return user, secret
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        return None
    try:
        encoded = (auths.get(key) or {}).get("auth", "")
        user, secret = base64.b64decode(encoded, validate=True).decode().split(":", 1)
        if user and secret:
            return user, secret
    except (ValueError, UnicodeError):
        pass
    return None
