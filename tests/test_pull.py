from harbor_tui.pull import resolve_pull

def test_podman_fallback():
    clients = {"docker": ("unavailable", "/usr/bin/docker"), "podman": ("ready", "/usr/bin/podman")}
    digest = "sha256:" + "a" * 64
    assert resolve_pull("Image", "registry.example.org/project/image", {"digest": digest}, clients) == ["/usr/bin/podman", "pull", "registry.example.org/project/image@" + digest]
