# Architecture and relationship graphs

These diagrams explain the resource model and UI workflows. They are conceptual documentation, not live registry dependency graphs.

## Registry resource model

```mermaid
classDiagram
 Registry "1" --> "*" Project : contains
 Project "1" --> "*" Repository : contains
 Repository "1" --> "*" Artifact : stores
 Artifact "1" <-- "*" Tag : points to
 Artifact --> Manifest
 Manifest --> Blob
 Artifact --> ScanSummary : optional
 Artifact --> Annotation : optional
```

Tags are mutable references unless protected by policy. Digests identify content. Scan summaries may be missing.

## UI navigation

```mermaid
flowchart TD
 A[Connection] --> B[Projects]
 B --> C[Repositories]
 C --> D[Artifacts]
 D --> E[Metadata and tags]
 D --> F[Pull dialog]
 B --> G[Platform operations]
 B --> H[Registry tree]
 G --> I[Advanced inspector]
 H --> I
 B --> J[Reconnect]
 J --> B
 G --> K[Diagnostic export]
 H --> K
 I --> K
```

Use m for management, t for tree, a for reconnect, and Esc to return. See the [visual UI guide](../tutorials/visual-ui.md).

## Permission-aware operations

```mermaid
flowchart TD
 A[Choose operation and target] --> B[Preview or run read]
 B --> C{Protected operation?}
 C -->|No| D[Read result]
 C -->|Yes| E{Verified permissions?}
 E -->|No or unknown| F[Block execution]
 E -->|Yes| G[Review preview]
 G --> H{Explicit approval?}
 H -->|No| I[Do not execute]
 H -->|Yes| J[Execute once]
 J --> K[Result or error]
```

This is a conceptual write workflow. Pulls also require authorization; CLI dry runs are offline. Harbor policies and external client identity remain authoritative. Copy execution is blocked pending source authorization verification.

## Application and client boundaries

```mermaid
flowchart LR
 U[Operator] --> T[Textual TUI]
 U --> C[CLI]
 T --> A[Harbor API client]
 C --> A
 A --> H[Harbor HTTPS API]
 T --> X[External clients]
 C --> X
 X --> D[Docker or Podman]
 X --> O[ORAS]
 X --> L[Helm]
 D --> R[OCI registry]
 O --> R
 L --> R
 T --> S[Redacted diagnostic export]
```

External clients require their own authentication. Diagnostic redaction is best effort.

## Planned dependency relationships

```mermaid
flowchart LR
 W[CWL workflow] -. DockerRequirement .-> I[Container image]
 W -. tool reference .-> T[CWL tool]
 H[Helm chart] -. chart dependency .-> C[Other chart]
 H -. declared image reference .-> I
```

Dashed arrows represent possible declared relationships, not discovered dependencies. Content parsing and cross-project dependency graphs are planned; repository names alone cannot establish these edges. See the [capability matrix](../reference/capabilities.md).
