"""Resolve local clients without contacting the registry or exposing secrets."""
import shutil
import subprocess
from pathlib import Path
import re

def probe_clients():
    result = {}
    for name in ("docker", "podman", "helm", "oras"):
        path = shutil.which(name)
        if not path:
            result[name] = ("missing", None)
            continue
        try:
            cmd = [path, "version"] if name in ("helm", "oras") else [path, "info"]
            check = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
            result[name] = ("ready" if check.returncode == 0 else "unavailable", path)
        except (OSError, subprocess.TimeoutExpired):
            result[name] = ("unavailable", path)
    return result

def resolve_pull(kind, ref, item, clients, preferred="auto", destination="harbor-downloads"):
    digest = item.get("digest", "")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("Missing or unsupported artifact digest")
    if kind == "Image":
        order = ["docker", "podman"] if preferred == "auto" else [preferred, "podman" if preferred == "docker" else "docker"]
        for name in order:
            status, path = clients.get(name, ("missing", None))
            if status == "ready":
                return [path, "pull", ref + "@" + digest]
        raise ValueError("No operational Docker or Podman engine. ORAS is not an image runtime.")
    if kind == "Helm":
        name = "helm"
        args = ["pull", "oci://" + ref + "@" + digest, "--destination", str(Path(destination).expanduser().resolve())]
    else:
        name = "oras"
        args = ["pull", ref + "@" + digest, "--output", str(Path(destination).expanduser().resolve() / digest.replace(":", "-"))]
    status, path = clients.get(name, ("missing", None))
    if status != "ready":
        raise ValueError(f"{name} is {status}; install or repair it before pulling this artifact")
    return [path, *args]
