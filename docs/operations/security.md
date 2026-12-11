# Authentication and security

An explicit --username overrides HARBOR_USERNAME. HARBOR_SECRET takes precedence over Docker config. Otherwise matching registry entries in DOCKER_CONFIG/config.json (default ~/.docker/config.json) are checked, including credHelpers and credsStore. A mismatched username is not reused. Token-only helper entries are not supported; the application falls back to a prompt.

```bash
export HARBOR_USERNAME=my-user
read -rs -p 'Harbor secret: ' HARBOR_SECRET
export HARBOR_SECRET
harbor-tui --registry registry.example.org --debug
unset HARBOR_SECRET
```

Use a least-privilege account with project read/pull permissions for browsing. For CLI writes, use narrowly scoped project-specific robot accounts with only the required push or management permissions, CI approvals and Harbor immutability policies. Never pass secrets as command-line arguments, commit them or print Docker config. Docker auth fields are base64 encoded, not encrypted. Prefer a credential helper.

Debug logs are opt-in, at ~/.local/state/harbor-tui/debug.log, with file permissions 0600. The application records limited operational events, credential source (TUI only), exception class, HTTP status and pull exit code rather than raw headers or subprocess output. This is not a comprehensive secret-leak guarantee; review logs before sharing. External clients inherit the process environment and manage their own credentials. Automatic login, environment isolation, redaction tests and log rotation remain future work.

TLS verification is enabled. For internal certificate authorities configure the trusted CA appropriately rather than disabling verification. A successful API request does not prove registry pull authorization.

## Interactive registry connections

Select **Connection** to enter a new HTTPS registry origin and username. Enter an existing Harbor CLI secret (masked), or leave it blank to use Docker credentials. **Reload Docker** explicitly selects Docker authentication. The Docker configuration field defaults to the discovered configuration and accepts either a directory or a config.json file. Use **Browse** to navigate local directories and select the folder.

Examples: `~/.docker`, `/home/example/.docker/config.json`, or a custom directory such as `/opt/registry-auth`. Discovery honors DOCKER_CONFIG before the home-directory default. A blank username allows the saved Docker username to be used; an explicit username must match. Credentials are looked up for the target registry host, not another registry. The selected path is used for TUI credential lookup, not propagated to external clients or saved as a persistent profile.

New connections check users/current and the accessible project list before switching. Failed validation retains the previous connection. Some Harbor authentication configurations may reject users/current even when other endpoints work; new connection validation is deliberately conservative. Reconnect (a) uses the existing registry and checks the project inventory. Neither action renews the browser OIDC session automatically or generates a CLI secret.

## Authorization

Management displays the configured user, operation, scope and permission decision. Protected operations use server-reported scoped RBAC grants before approval; unknown grants block execution. CLI writes also require permission preflight and --yes. Offline dry runs do not contact Harbor. A successful read alone does not independently verify identity. Restricted options may still be visible; copy is blocked pending source authorization checks. Harbor remains authoritative for policies and permissions.
