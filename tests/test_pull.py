from platform_tui.harbor.pull import resolve_pull

def test_podman_fallback():
    clients = {"docker": ("unavailable", "/usr/bin/docker"), "podman": ("ready", "/usr/bin/podman")}
    digest = "sha256:" + "a" * 64
    assert resolve_pull("Image", "registry.example.org/project/image", {"digest": digest}, clients) == ["/usr/bin/podman", "pull", "registry.example.org/project/image@" + digest]


def test_helm_pull_uses_version_and_destination(tmp_path):
    clients = {"helm": ("ready", "/usr/bin/helm")}
    digest = "sha256:" + "b" * 64
    cmd = resolve_pull(
        "Helm", "registry.example.org/platform/charts/worker",
        {"digest": digest, "tags": [{"name": "0.8.0"}]}, clients,
        destination=str(tmp_path)
    )
    assert cmd == [
        "/usr/bin/helm", "pull",
        "oci://registry.example.org/platform/charts/worker",
        "--version", "0.8.0", "--destination", str(tmp_path),
    ]


def test_helm_pull_refuses_ambiguous_tags(tmp_path):
    import pytest
    clients = {"helm": ("ready", "/usr/bin/helm")}
    digest = "sha256:" + "c" * 64
    with pytest.raises(ValueError, match="version"):
        resolve_pull("Helm", "registry.example.org/platform/worker", {
            "digest": digest, "tags": [{"name": "0.8.0"}, {"name": "latest"}]
        }, clients, destination=str(tmp_path))
