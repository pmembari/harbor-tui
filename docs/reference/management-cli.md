# Platform engineering CLI reference

`harbor-tui` has **two execution modes**. Without a command group it starts the TUI; with a group it runs a noninteractive or scriptable operation. This feature is on the development branch and has not been validated against every Harbor server version.

## Global arguments

Pass global options before the command group:

| Option | Meaning |
| --- | --- |
| `--registry HOST` | Required HTTPS Harbor registry |
| `--username USER` | Override the username |
| `--output table\|json` | Human-readable or machine-readable output |
| `--engine auto\|docker\|podman` | Image pull/push engine preference |
| `--download-dir PATH` | Destination for file artifacts |
| `--dry-run` | Plan a write without credentials or network access |
| `--yes` | Explicitly authorize write actions |
| `--debug` | Private redacted operational log |
| `--version` | Print version without contacting Harbor |

## Available commands

| Command | Operation | Registry write? |
| --- | --- | --- |
| `tui` (or no group) | Interactive browser | No |
| `doctor` | API connectivity and local client readiness | No |
| `project list` | List Harbor projects | No |
| `project create NAME [--public]` | Create project (private by default) | Yes |
| `project delete NAME` | Delete project | Yes, destructive |
| `repo list PROJECT` | List repositories | No |
| `repo delete PROJECT REPOSITORY` | Delete repository | Yes, destructive |
| `artifact list PROJECT REPOSITORY` | List artifacts | No |
| `artifact inspect PROJECT REPOSITORY REFERENCE` | Show artifact metadata | No |
| `artifact pull PROJECT REPOSITORY REFERENCE` | Download artifact locally | No registry write |
| `artifact push PROJECT REPOSITORY TAG FILE --artifact-type TYPE [--media-type TYPE]` | Publish an OCI artifact using ORAS | Yes |
| `artifact copy PROJECT REPOSITORY --from SOURCE` | Server-side copy from another Harbor repository | Yes |
| `artifact scan PROJECT REPOSITORY REFERENCE` | Request Harbor vulnerability scan | Yes |
| `artifact delete PROJECT REPOSITORY REFERENCE` | Delete artifact | Yes, destructive |
| `tag list PROJECT REPOSITORY REFERENCE` | List tags | No |
| `tag create PROJECT REPOSITORY REFERENCE NAME` | Add tag | Yes |
| `tag delete PROJECT REPOSITORY REFERENCE NAME` | Remove tag | Yes, destructive |
| `image push PROJECT REPOSITORY TAG --from LOCAL_IMAGE` | Tag and push local image | Yes |
| `chart push PROJECT ARCHIVE [--namespace PATH]` | Push packaged Helm chart | Yes |

All registry writes require `--yes`. `--dry-run` takes precedence: it prints a plan and exits without contacting Harbor. Artifacts are addressed by Harbor project, repository and a tag or digest reference. The `REPOSITORY` argument accepts `nested/repo` or `project/nested/repo`.

## Output and error behavior

Use `--output json` for JSON values and lists. The table output uses tab-separated fields for inventory rows rather than a stable schema. Invalid arguments exit with code 2; supported runtime errors exit with code 1. API errors report HTTP status without dumping response bodies or authorization headers. External tool output is suppressed; the CLI returns the client name and success/failure status.

## Authentication

Priority: `HARBOR_USERNAME` / `HARBOR_SECRET`, matching Docker credential entry or helper, then an interactive hidden prompt. In noninteractive environments, missing credentials cause a failure rather than a prompt. Client-side registry authentication remains a separate requirement for Docker, Podman, Helm and ORAS.

## Deliberate scope limits

The command set covers core artifact operations rather than all official Harbor CLI features. Robot account management, webhooks, replication, quotas, vulnerability summaries, labels, policy management, signing, SBOMs and GC are not implemented. Full feature parity with goharbor/harbor-cli is not claimed. For advanced administration use the [official Harbor CLI](https://github.com/goharbor/harbor-cli).

## GNOME IDE docking through `tui-platform`

Use the unified `tui-platform` executable to manage the GNOME Shell dock. Running
the installer shell script directly is not required. These commands do not
connect to Harbor or AWS and do not require administrator privileges.

| Command | Action |
| --- | --- |
| `tui-platform dock install` | Install the packaged extension in the current user's GNOME extension directory and enable it |
| `tui-platform dock status` | Show installation, version synchronization, and GNOME registration state as JSON |
| `tui-platform dock reload` | Disable and re-enable the installed extension after a change |
| `tui-platform dock uninstall` | Disable the dock and remove its owned files, preserving unrelated files |

Launch the workspace with `tui-platform` after setup. Run the install command
from a GNOME desktop session with `gnome-extensions` available. On a freshly
installed GNOME extension, GNOME may require logging out and back in once before
the extension can be enabled; in that case run `tui-platform dock reload`
after logging back in.

The extension's source JavaScript and metadata ship inside the Python package,
so the command works with both editable installs and regular wheels.
