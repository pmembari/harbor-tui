# Architecture

## Components

```mermaid
flowchart TD
    U[User] --> T[Textual browser]
    U --> CLI[Scriptable CLI]
    CLI --> A
    CLI --> R
    T --> A[Harbor API client]
    C[Local credential resolver] --> A
    A --> H[Harbor REST API]
    T --> K[Artifact classifier]
    K --> R[Pull resolver]
    P[Local client probes] --> R
    F[Directory picker] --> R
    R --> X[Confirmed external client]
    X --> O[OCI registry]
    X --> L[Local image store or files]
```

| Module | Responsibility |
| --- | --- |
| app.py | TUI arguments, screens, filtering, navigation, confirmation, logging |
| cli.py | Noninteractive command parser, Harbor write safeguards, API and external client orchestration |
| auth.py | Exact-host Docker config and helper lookup |
| client.py | HTTPX client, pagination, artifact classification |
| pull.py | Client probes, digest validation, command construction |

## Inventory logic

The TUI API client uses HTTPS Basic authentication against /api/v2.0/. It lists projects, then repositories for the selected project, then artifacts for the selected repository. Each request asks for 100 records; pagination ends when a shorter page arrives. Nested repository names are double URL-encoded for Harbor routing. The application loads one hierarchy level at a time; it does not crawl the entire registry.

Filtering searches serialized metadata of the current list locally. Highlighting a row displays its JSON. Refresh fetches the current level again.

## Artifact classification

The classifier examines artifact_type, media_type, manifest_media_type and type. Helm/chart markers win first, CWL next, then container-image markers or type IMAGE; otherwise the result is OCI. This is a heuristic, not manifest validation. In particular a generic OCI package may be labeled OCI and a misleading media type may produce the wrong classification.

## Pull logic

```mermaid
flowchart TD
    S[Selected artifact] --> D[Validate SHA256 digest]
    D --> K{Artifact kind}
    K -->|Image| I[Probe Docker and Podman]
    K -->|Helm| H[Probe Helm]
    K -->|CWL or OCI| O[Probe ORAS]
    I --> R{Compatible client ready?}
    H --> R
    O --> R
    R -->|No| E[Show error]
    R -->|Yes| C[Review and confirm]
    C -->|Cancel| N[No download]
    C -->|Pull| P[Run client and report exit code]
```

The current implementation probes clients before resolving the command. Docker and Podman use info; Helm and ORAS use version. Each probe has a five-second timeout. The resolver validates the digest, selects an available client and constructs an argument list without a shell. File destinations are resolved locally and created after confirmation. The directory picker also supports explicit folder creation before pulling.

External client output is suppressed; the terminal is suspended while a pull runs. Helm downloads use an explicit chart version, not an OCI digest. If the selected Helm artifact has multiple tags the user must specify one explicitly in CLI mode. The scriptable CLI uses a synchronous HTTPX API client for predictable command completion. All registry writes require --yes and can be previewed offline using --dry-run. There is no live progress view or automatic external-client login yet. See [dual-mode design](dual-mode.md).
