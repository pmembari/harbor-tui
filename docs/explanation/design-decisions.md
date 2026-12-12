# Why TUI Platform exists

## Motivation

The project began with a practical problem: a Harbor registry can contain container images, CWL application packages and Helm charts across many projects. Discovering a repository, understanding its versions and choosing the right retrieval client requires switching between tools and remembering paths.

The initial development investigated the official Harbor CLI and encountered an authentication validation issue with CLI-secret login. Listing projects worked after skipping the initial CLI validation. This motivated a separate terminal explorer using the Harbor API directly, rather than wrapping the CLI. This is a development observation, not a claim that every Harbor CLI version has the issue.

## Decisions

| Decision | Rationale | Trade-off |
| --- | --- | --- |
| Terminal-native Textual interface | Mouse and keyboard navigation without a browser or server | Terminal layout depends on size and capabilities |
| Python and HTTPX | Async API access and maintainable packaging | Python runtime required |
| Direct Harbor REST API | Structured inventory without parsing CLI output | API compatibility and auth must be maintained |
| External pull clients | Reuse established OCI and engine implementations | Clients must be installed and authenticated |
| Digest-based image and ORAS pulls | Avoid accidentally following a changed tag | Helm requires a specific chart version |
| Local credential reuse | Avoid repeated login and storing another secret | Token-only helpers are not supported |
| Read-only TUI plus guarded CLI writes | Keep discovery safe while supporting platform automation | CLI writes require explicit --yes |
| Local directory picker | Make artifact retrieval convenient | Operates only on filesystem visible to process |
| Hatch and src layout | Separate packaging from working directory | Development tooling required |
| Two-stage Rocky Linux | Separate build dependencies from runtime | Container lacks external pull clients by design |

## Development sequence

1. Establish registry connectivity and understand Harbor's hierarchy.
2. Implement project, repository and artifact browsing.
3. Add media-type classification and client discovery.
4. Reuse Docker credentials and add private diagnostic logging.
5. Add configurable download destinations and local folder navigation.
6. Refine the dark terminal theme and confirmation dialogs.
7. Introduce packaging, documentation, CI and a minimal container.
8. Add scriptable inventory, artifact publishing, promotion, tagging, scanning and guarded deletion for platform engineering.

## Non-goals

TUI Platform is not a registry server, container runtime, Kubernetes deployment tool or workflow execution engine. It does not currently infer runtime usage or provide a dependency graph. These boundaries keep the first implementation small and make future additions easier to reason about.
