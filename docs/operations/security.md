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
