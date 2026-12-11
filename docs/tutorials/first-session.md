# Your first Harbor TUI session

## Goal

Explore a private registry, identify a version of an artifact and download it without memorizing registry paths.

## Prerequisites

Python 3.10+, access to a Harbor registry, and at least one compatible pull client for the artifact you want. The examples use registry.example.org and fictional repositories; substitute your own authorized registry and names.

## Install

```bash
git clone https://github.com/pmembari/harbor-tui.git
cd harbor-tui
git checkout feature/registry-resilience
python -m venv .venv
source .venv/bin/activate
pip install -e .
```

Once the development branch is merged, the checkout step is unnecessary.

## Connect

```bash
docker login registry.example.org
harbor-tui --registry registry.example.org
```

If Docker credentials are unavailable, enter your Harbor username and CLI secret when prompted. A successful project list verifies API access, not necessarily permission to pull every artifact.

## Switch registry or refresh credentials

1. Click **Connection** and enter your HTTPS registry URL.
2. Enter your username, or leave it blank to discover the Docker username.
3. Enter a Harbor CLI secret, or leave it blank and select the Docker configuration directory using **Browse**.
4. Click **Reload Docker** to explicitly use the saved credentials, or **Connect** to use the entered secret (if present).
5. After successful validation, explore the new registry inventory. If validation fails, the previous connection is retained.

For an expired OIDC session, refresh your Harbor browser login first, then press **a** and reconnect. See [troubleshooting](../operations/troubleshooting.md).

## Explore

1. Select a project with the arrow keys or mouse, then press Enter.
2. Filter repositories using the search field.
3. Open a repository. Each row represents an artifact digest, with associated tags.
4. Highlight a row to inspect its JSON metadata.
5. Press c to inspect local clients; press r to reload the current view.
6. Press Esc to return to the parent view.

## Download

Select an artifact and press p. Review the client and digest. For a file artifact, click Browse, navigate to a local folder and select Use folder. Confirm Pull artifact. Exit code 0 indicates the external client reported success.

For an image, the destination is the selected engine's image store, not a folder.

## What you learned

A Harbor project contains repositories, repositories contain artifacts, and tags are human-readable references to digests. The same digest may have multiple tags. Harbor TUI separates browsing from downloading.
