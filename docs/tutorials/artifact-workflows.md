# Artifact workflows

These are realistic example scenarios, not records retrieved from a live registry. Replace names and versions with those present in your registry.

## Container image

Example: registry.example.org/processing/worker:2.4.0.

Open processing, then worker, select the row containing 2.4.0 and press p. If Docker is operational it is selected by default; otherwise Podman is considered. The actual command uses the selected digest rather than the tag.

To verify a Docker pull, run:

```bash
docker image ls --digests
```

For Podman use `podman images --digests`. Image export to an archive is not implemented in the TUI.

## CWL application package

Example: registry.example.org/processing/app-packages/flood-analysis:1.2.0.

Authenticate ORAS separately:

```bash
oras login registry.example.org
harbor-tui --registry registry.example.org --download-dir ~/Downloads/harbor
```

Navigate to the repository, select the version, press p and choose a directory using Browse. ORAS downloads into a sha256-<digest> subdirectory. CWL packages with generic OCI media types may appear as OCI; ORAS is still selected. Inspect downloaded files using your normal editor. Do not execute untrusted workflows.

## Helm chart

Example: registry.example.org/platform/charts/worker:0.8.0.

```bash
helm registry login registry.example.org
harbor-tui --registry registry.example.org
```

Select a chart with exactly one version tag and confirm a download directory. The resolver uses Helm's supported version-based OCI pull. If multiple tags refer to the same chart artifact, the TUI refuses to guess; use an explicit version in CLI mode:\n\n```bash\nharbor-tui --registry registry.example.org artifact pull platform charts/worker 0.8.0\n```\n\nThe equivalent Helm command is:

```bash
helm pull oci://registry.example.org/platform/charts/worker --version 0.8.0 --destination ./charts
```

Helm resolves the version tag; this is not equivalent to a verified digest-pinned download. Pulling a chart does not install it in Kubernetes.

## Compare versions

Open the same repository and inspect tags, digest and push time. Different tags on one digest identify the same manifest. Different digests indicate different manifests, not necessarily different application behavior. Automated semantic diffs and version history tracking are planned.
