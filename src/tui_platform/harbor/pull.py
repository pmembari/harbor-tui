"""Resolve local clients without contacting the registry or exposing secrets."""
import shutil
import subprocess
from pathlib import Path
import re

def probe_clients(names=("docker", "podman", "helm", "oras")):
    """Probe only needed runtimes, concurrently and without registry requests."""
    from concurrent.futures import ThreadPoolExecutor
    def probe(name):
        path = shutil.which(name)
        if not path:
            return name, ("missing", None)
        try:
            cmd = [path, "version"] if name in ("helm", "oras") else [path, "info"]
            check = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
            return name, ("ready" if check.returncode == 0 else "unavailable", path)
        except (OSError, subprocess.TimeoutExpired):
            return name, ("unavailable", path)
    names = tuple(names)
    if not names:
        return {}
    with ThreadPoolExecutor(max_workers=min(4,len(names))) as executor:
        return dict(executor.map(probe, names))

def resolve_pull(kind, ref, item, clients, preferred="auto", destination="harbor-downloads", version=None):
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
        tags = [t.get("name") for t in (item.get("tags") or []) if isinstance(t, dict) and t.get("name")]
        if not version:
            if len(tags) != 1:
                raise ValueError("Select a Helm chart version explicitly (artifact has zero or multiple tags)")
            version = tags[0]
        if tags and version not in tags:
            raise ValueError("The chosen Helm version is not a tag on this artifact")
        args = ["pull", "oci://" + ref, "--version", version, "--destination", str(Path(destination).expanduser().resolve())]
    else:
        name = "oras"
        args = ["pull", ref + "@" + digest, "--output", str(Path(destination).expanduser().resolve() / digest.replace(":", "-"))]
    status, path = clients.get(name, ("missing", None))
    if status != "ready":
        raise ValueError(f"{name} is {status}; install or repair it before pulling this artifact")
    return [path, *args]
