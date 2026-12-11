# Installation and usage

Install Python 3.10 or later and Hatch, then run:

```sh
hatch shell
harbor-tui --registry registry.example.org --download-dir ~/Downloads/harbor
```

Credentials: HARBOR_USERNAME and HARBOR_SECRET take precedence over matching Docker configuration entries or credential helpers; otherwise a hidden prompt is used. DOCKER_CONFIG selects the configuration directory.

Use Enter to open, Esc to return, p to pull, c to inspect clients, r to refresh. Browse in the pull dialog selects a local folder. Images go into the selected engine store; other artifacts go into the selected directory.

For scripting, run `harbor-tui --registry registry.example.org --output json project list` and see the [management CLI reference](../reference/management-cli.md). Mutating CLI operations require an explicit `--yes`, and `--dry-run` previews them without contacting Harbor.

External clients need their own working authentication. The container image is a browser-only baseline unless compatible clients are supplied; prefer native installation for pulls and local filesystem access.

Use Platform operations (`m`) for permission-aware management, Registry tree (`t`) for hierarchical navigation, and Reconnect (`a`) for session recovery.
