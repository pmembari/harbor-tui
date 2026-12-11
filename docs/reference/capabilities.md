# Capability matrix

| Capability | Implementation status |
| --- | --- |
| Project, repository and artifact browsing | Implemented |
| Current-view filtering and JSON metadata | Implemented |
| Tags, digests and push timestamps | Implemented |
| Docker credential config and helper reuse | Implemented |
| Custom Docker configuration path and directory browser | Implemented; runtime validation pending |
| Registry/account switching and masked secret entry | Implemented; runtime validation pending |
| Authentication diagnostics and reconnect | Implemented; runtime validation pending |
| Scoped RBAC preflight and operation audit messages | Implemented; live validation pending |
| Advanced queries and registry tree | Implemented; runtime validation pending |
| Persistent connection profiles | Planned |
| Docker/Podman fallback | Implemented |
| Helm and ORAS command routing | Implemented; compatibility testing pending |
| Local folder picker and creation | Implemented |
| Private debug logging | Implemented |
| UI diagnostic copy and private report export | Implemented; terminal clipboard compatibility testing pending |
| CLI project and artifact inventory (JSON output) | Implemented; live validation pending |
| CLI project, repo, tag and artifact deletion | Implemented with dry-run / --yes; live validation pending |
| CLI project and tag creation | Implemented with dry-run / --yes; live validation pending |
| CLI scan | Implemented; live validation pending |
| Artifact copy | Blocked pending source authorization verification |
| CLI Docker/Podman image push, ORAS push and Helm chart push | Implemented with client prerequisites; live validation pending |
| Full OCI manifest classification | Planned |
| CWL input/output and DockerRequirement parsing | Planned |
| Helm dependency inspection | Planned |
| Cross-project dependency graphs | Planned |
| Historical version tracking and diffs | Planned |
| Automatic external client authentication | Planned |
| Image archive export and live pull progress | Planned |

Implemented means source code exists, not that every combination has been integration-tested. No production readiness claim is made. TUI management writes require preview and approval; CLI writes require --yes. Protected operations use RBAC preflight. Copy is currently blocked pending source authorization checks. See [management CLI](management-cli.md).

## Registry relationships

A project is a namespace containing repositories. A repository holds manifests identified by digests. Tags point to manifests and can move. A CWL DockerRequirement may declare a container dependency; a Helm chart may declare chart dependencies or image references. These relationships are not necessarily represented as OCI referrers and cannot be inferred reliably from repository names. Future graph support should inspect actual content and distinguish declared dependencies from observed runtime usage.
