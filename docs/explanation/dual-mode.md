# Why TUI Platform has two modes

Platform engineers do two distinct kinds of registry work: **exploration** and **automation**. A human browsing a large Harbor installation benefits from a searchable hierarchy and pull dialog; a CI pipeline needs stable command arguments, JSON output and predictable exit codes. One entry point can serve both workflows without forcing every user through a terminal UI or every script to parse an interactive table.

## Design

```mermaid
flowchart TB
    A[harbor-tui entrypoint] --> B{Command supplied?}
    B -->|No or tui| C[Textual interface]
    B -->|Yes| D[argparse CLI]
    C --> E[Harbor API and external clients]
    D --> F{Read or write?}
    F -->|Read| E
    F -->|Write| G[Dry-run plan and explicit --yes]
    G --> E
    E --> H[Harbor REST API]
    E --> I[Docker / Podman / Helm / ORAS]
```

The TUI is currently read-only with respect to the registry and supports local downloads. The containerized CLI can perform API-based management operations without bundling Docker, Podman, Helm or ORAS. Write commands are implemented in the CLI with safeguards. No write operation is triggered by selecting a row in the TUI.

## Why not wrap the official Harbor CLI?

The official [goharbor/harbor-cli](https://github.com/goharbor/harbor-cli) already provides broad Harbor administration. TUI Platform focuses on OCI artifact discovery, user-friendly local downloads and a smaller engineering-platform scripting surface. Direct Harbor API requests return structured data and avoid parsing another CLI's terminal tables. External OCI clients continue to handle uploads/downloads because the registry protocols and packaging semantics differ across images, Helm charts and general artifacts.

## Safeguards and current limitations

A write command is unambiguous and requires `--yes`. `--dry-run` requires no credentials or network and prints the API method, resource and intended payload, or local publishing plan. This is a client-side safety check, not a substitute for Harbor RBAC, approval workflows, immutable-tag rules or backup policies. The CLI does not offer a rollback. Robot accounts should be scoped to projects, and production copy/push operations should be gated by CI approvals.

This initial implementation has offline API route tests. Real Harbor integration testing, pagination edge cases, OCI manifest verification, confidential-data log auditing, artifact policy evaluation and multi-version client compatibility are still outstanding.
