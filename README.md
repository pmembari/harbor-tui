# Harbor TUI

Terminal-native explorer for Harbor OCI registries. Browse projects, repositories, tags and metadata; pull artifacts using compatible local clients.

## Quick start

```sh
pip install -e .
harbor-tui --registry registry.example.org
```

Docker credentials are reused when available. Alternatively set HARBOR_USERNAME and HARBOR_SECRET securely in the environment. Never commit secrets.

See the [documentation](https://pmembari.github.io/harbor-tui/) or run `hatch run docs:serve`.

This is an early development release. External pull clients must be installed and authenticated separately.
