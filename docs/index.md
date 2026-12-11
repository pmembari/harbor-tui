# Harbor TUI

A dual-mode tool for Harbor OCI registries: an interactive terminal browser for human exploration and a scriptable command-line interface for platform engineering operations.

## Start here

- [First session](tutorials/first-session.md): connect, browse and pull.
- [Artifact workflows](tutorials/artifact-workflows.md): image, CWL and Helm examples.
- [Platform engineering workflows](tutorials/platform-workflows.md): create, publish, promote, scan and retire artifacts safely.
- [Installation and usage](operations/local-execution.md): operational setup.
- [CLI reference](reference/cli.md): interactive arguments and shortcuts.
- [Management CLI](reference/management-cli.md): commands, write safeguards and JSON output.
- [Capability matrix](reference/capabilities.md): current features and roadmap.
- [Design decisions](explanation/design-decisions.md): motivation and development history.
- [Dual-mode design](explanation/dual-mode.md): interactive discovery and automation.
- [Architecture](explanation/index.md): algorithms and component boundaries.

The current release is an early development version. Examples use fictional registry names and do not expose private inventory. Browsing and inventory queries are read-only. Management operations require explicit approval and verified permissions; CLI writes require `--yes`.
