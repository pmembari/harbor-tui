# Harbor TUI

Dual-mode Harbor OCI registry explorer and platform engineering CLI: mouse-friendly terminal UI plus scriptable project, repository, artifact and tag management.

## Installation

```bash
pip install -e .
```

## Interactive mode (default)

```bash
harbor-tui --registry registry.example.org
harbor-tui --registry registry.example.org tui
```

## Scriptable commands

```bash
harbor-tui --registry registry.example.org --output json project list
harbor-tui --registry registry.example.org repo list platform
harbor-tui --registry registry.example.org artifact list platform services/worker

# Preview an operation (no credentials or registry request):
harbor-tui --registry registry.example.org --dry-run project create platform

# Write to Harbor deliberately:
harbor-tui --registry registry.example.org --yes project create platform
```

Additional commands support project, repository, tag and artifact deletion; artifact inspection, download, upload, copy, scan and tagging; container image push; and Helm chart push. **All remote writes require `--yes`**. The TUI supports permission-aware management with preview and explicit approval; protected operations require verified RBAC grants. Artifact copy is blocked pending source authorization verification.

Docker configuration and credential helpers are reused when available. In the TUI, select **Connection** to switch registry or account, or **Reconnect** to refresh access. Enter a CLI secret or browse to a Docker configuration directory or `config.json`. See [authentication and security](docs/operations/security.md) and [troubleshooting](docs/operations/troubleshooting.md). `HARBOR_USERNAME` and `HARBOR_SECRET` provide noninteractive authentication. External clients require their own login. Never commit secrets.

See the [documentation](https://pmembari.github.io/harbor-tui/), [platform engineering tutorial](docs/tutorials/platform-workflows.md), and [management CLI reference](docs/reference/management-cli.md).

Early development release: integration tests against real Harbor versions and external client combinations are still pending.

See also the [visual UI guide](docs/tutorials/visual-ui.md) for annotated screens.

## Clipboard and diagnostic sharing

Python installation detects native clipboard utilities automatically; pip cannot install OS packages. On Debian/Ubuntu run `sudo apt install wl-clipboard xclip`; on Fedora use `sudo dnf install wl-clipboard xclip`; on Rocky Linux use trusted repositories (EPEL may be required); on Arch use `sudo pacman -S wl-clipboard xclip`. Run `harbor-tui --registry registry.example.org doctor` to check installed providers and display environment. The registry check requires credentials.

Use Copy logs, Copy view, Copy both, or Save report in the inline toolbar. Save report creates a private temporary text file containing both view JSON and logs. Review all exports before sharing; redaction is best effort. OSC 52 fallback is unverified. For an optional Rocky runtime build use `docker build --build-arg INSTALL_CLIPBOARD=true -t harbor-tui .`; package availability depends on enabled repositories. Container clipboard access requires a separately configured desktop connection; do not use privileged containers or unrestricted X11 access. Headless builds omit desktop tools by default.

## Platform TUI development preview (develop branch)

The new **`platform-tui`** (alias **`ptui`**) command opens a two-workspace menu:
**Harbor Registry** and **AWS & S3**. The original `harbor-tui` command and existing
Harbor CLI remain available. This is an independently developed Textual/Boto3
implementation inspired by [S3Duck TUI](https://github.com/nexusriot/s3duck-tui);
its Go code is not incorporated.

```bash
git switch develop
pip install -e .
platform-tui
# or jump into a workspace:
platform-tui --registry cr.terradue.com harbor
platform-tui --profile default --region eu-west-1 aws
```

The main menu offers a registry URL, AWS profile, region, and optional S3 endpoint.
Harbor requests credentials only when selected. The AWS workspace starts with
buckets and offers S3 prefixes/objects, object HEAD metadata, versions, STS
identity, and a bounded read-only EC2 instance list. Press Enter to open a bucket
or prefix and inspect an object; use clickable buttons or `b`, `i`, `e`, `r`,
`Esc`, `q`. Copies and saved reports contain logical JSON, not screenshots;
review exports before sharing.

```bash
aws configure --profile development
# For AWS IAM Identity Center / SSO:
aws sso login --profile development

platform-tui --profile development aws identity
platform-tui --profile development aws s3 buckets
platform-tui --profile development aws s3 ls example-bucket optional/prefix/
platform-tui --profile development aws s3 inspect example-bucket path/file.tif
platform-tui --profile development aws s3 versions example-bucket path/file.tif
platform-tui --profile development --region eu-west-1 aws ec2 instances
# S3-compatible endpoint (MinIO/Ceph); credentials still follow AWS providers:
platform-tui --profile minio --endpoint-url https://s3.example.org aws
```

**Safety and scope:** AWS/S3 integration is **read-only**, requires existing AWS
credentials and IAM permissions, and has not been live-tested against an AWS account.
No writes, deletes, uploads, sync or arbitrary `aws` command execution are provided.
S3 uses Boto3; STS/EC2 use standard AWS endpoints even if an S3-compatible
endpoint is configured. HTTP S3 endpoints are permitted only on localhost.
List views and object versions are bounded/paginated as described in the UI.
The menu currently switches between two full-screen Textual workspaces;
a shared in-place workspace shell is a future refactor.

