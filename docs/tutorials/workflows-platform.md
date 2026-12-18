# Platform engineering workflows

These examples use a fictional registry and require permissions for the relevant Harbor projects. Nothing is executed against the registry by reading this page. The TUI supports browsing and permission-aware management; CLI writes require explicit approval.

See the [visual UI guide](visual-ui.md) for annotated terminal screens, management controls and approval workflows.

## 1. Explore interactively

```bash
harbor-tui --registry registry.example.org
# Equivalent explicit form:
harbor-tui --registry registry.example.org tui
```

Open a project, inspect repository metadata and select an artifact. Press `p` to pull and `c` to check installed clients. Press `m` for Platform operations and `t` for Registry tree. Protected actions require permission checks and explicit approval.

## 2. Inventory for scripting and pipelines

```bash
harbor-tui --registry registry.example.org --output json project list | jq -r '.[].name'
harbor-tui --registry registry.example.org --output json repo list platform
harbor-tui --registry registry.example.org --output json artifact list platform services/worker
harbor-tui --registry registry.example.org --output json artifact inspect platform services/worker 2.4.0
harbor-tui --registry registry.example.org --output json tag list platform services/worker 2.4.0
harbor-tui --registry registry.example.org doctor
```

Global options such as `--registry`, `--output`, `--yes` and `--dry-run` currently precede the command group.

## 3. Create a private Harbor project

Preview first. Public projects require an additional `--public` switch.

```bash
harbor-tui --registry registry.example.org --dry-run project create platform
harbor-tui --registry registry.example.org --yes project create platform
```

This calls Harbor's project-create API. Project creation requires sufficient account privileges. Running the command again is not guaranteed to be idempotent.

## 4. Publish a container image

Build locally using your own Dockerfile. The CLI tags the local image and pushes it using a working Docker or Podman installation.

```bash
docker build -t worker:2.4.0 .
docker login registry.example.org

harbor-tui --registry registry.example.org --dry-run image push platform services/worker 2.4.0 --from worker:2.4.0
harbor-tui --registry registry.example.org --yes image push platform services/worker 2.4.0 --from worker:2.4.0
```

For Podman add `--engine podman` before `image`. The external engine must be authenticated separately. Creating the target local tag changes your local image store.

After publishing, retrieve the registry-confirmed digest for your deployment manifest or release record:

```bash
harbor-tui --registry registry.example.org --output json artifact inspect platform services/worker 2.4.0 | jq -r '.digest'
```

## 5. Publish an OCI application artifact

Use ORAS to publish a local file with an explicitly declared artifact type and layer media type.

```bash
oras login registry.example.org

harbor-tui --registry registry.example.org --dry-run artifact push processing app-packages/flood-analysis 1.2.0 ./workflow.cwl \
  --artifact-type application/vnd.example.cwl.v1 \
  --media-type application/cwl+yaml

harbor-tui --registry registry.example.org --yes artifact push processing app-packages/flood-analysis 1.2.0 ./workflow.cwl \
  --artifact-type application/vnd.example.cwl.v1 \
  --media-type application/cwl+yaml
```

The example artifact type is application-specific, not an official universal CWL media type. Choose media types supported by your consuming platform. Publishing a single CWL file does not automatically package its linked files, tool dependencies or container images.

## 6. Publish a Helm chart

```bash
helm package charts/worker
helm registry login registry.example.org

harbor-tui --registry registry.example.org --dry-run chart push platform worker-0.8.0.tgz --namespace charts
harbor-tui --registry registry.example.org --yes chart push platform worker-0.8.0.tgz --namespace charts
```

Helm derives the chart's name and version from its package metadata. The target is `oci://registry.example.org/platform/charts`, without the chart name or tag. No Kubernetes deployment is performed.

## 7. Promote an artifact between projects without downloading

Harbor supports server-side copy, but TUI Platform currently blocks execution pending source authorization verification. The following commands illustrate the planned workflow; use dry-run only.

```bash
harbor-tui --registry registry.example.org --dry-run artifact copy production services/worker --from staging/services/worker:2.4.0
 # Execution intentionally blocked in this version.
```

Use a digest-based `--from staging/services/worker@sha256:...` reference for stronger reproducibility. The target may be subject to Harbor policies, permissions and immutable-tag restrictions.

## 8. Tag, scan and retire

```bash
harbor-tui --registry registry.example.org --dry-run tag create production services/worker 2.4.0 stable
harbor-tui --registry registry.example.org --yes tag create production services/worker 2.4.0 stable

harbor-tui --registry registry.example.org --yes artifact scan production services/worker 2.4.0

harbor-tui --registry registry.example.org --dry-run tag delete production services/worker 2.4.0 stable
harbor-tui --registry registry.example.org --yes tag delete production services/worker 2.4.0 stable
```

Deleting a **tag** is distinct from deleting an **artifact**. `artifact delete`, `repo delete` and `project delete` are destructive, potentially irreversible operations. Verify the target carefully and account for Harbor retention and immutability policies.

## CI/CD guidelines

Use per-project robot accounts with the narrowest necessary permissions. Inject `HARBOR_USERNAME` and `HARBOR_SECRET` from your CI secret manager; never commit them or pass the secret on a command line. The application returns exit code 0 on success and non-zero on failure. Prefer digest references, immutable tags, and controlled promotion workflows. Evaluate policy and scanner findings before production releases.

See [CLI reference](../reference/management-cli.md) and [design rationale](../explanation/dual-mode.md).

## Advanced registry inspector

Press **m** to open Platform operations, select **Advanced inspector — inventory queries**, then click **Open inspector**. The registry tree (**t**) also provides an Advanced query button. Choose projects, repositories, artifacts or tags; enter project and repository glob patterns (for example platform and services/*); optionally filter artifact type and reported scan severity for artifact or tag queries. Choose Paths, Tree (nested JSON) or JSON and run the query. Results are limited to 100 matches and 100 logical page requests by default; truncation is reported. Requests use GET only and reuse the active registry credentials. Harbor permissions remain authoritative. Scan summaries are requested explicitly; Unknown includes missing severity and does not mean safe. This is metadata inspection, not a new scan or content dependency analysis. Runtime validation is pending.

