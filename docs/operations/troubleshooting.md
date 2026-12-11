# Troubleshooting

Use `--debug` for private diagnostics at `~/.local/state/harbor-tui/debug.log`. Raw authorization headers and subprocess output are not intentionally logged. HTTP 401 indicates authentication failure; HTTP 403 indicates denied access. Press c to check local client availability. Client readiness does not establish registry authorization. Never share credentials or unreviewed logs.

## Registry connectivity and reconnect

Both modes retry GET requests up to twice after the initial attempt for transient network failures and HTTP 408, 429, 500, 502, 503 or 504. Backoff is one then two seconds by default; numeric Retry-After is capped at 30 seconds. Writes and external client operations are never automatically replayed. A failed write may have reached Harbor: inspect the target before repeating it.

HTTP 401 requires renewed credentials; HTTP 403 requires permission review. In the TUI press a or click Reconnect to enter a masked CLI secret or reload matching Docker credentials. A new session replaces the old one only after a successful project listing. Press r to refresh inventory. This does not renew OIDC tokens or log external clients in automatically.

Connection states, artifact kinds and operation results use color and text labels. JSON metadata is syntax highlighted. CLI errors use terminal color only on interactive stderr unless NO_COLOR is set; JSON stdout and private debug files remain plain.

### Expired OIDC browser session

If private projects disappear (HTTP 200 with an empty list), or HTTP 401 occurs, refresh the Harbor browser session by signing in again if needed. Then press `a` to reconnect; leave the secret blank to reload Docker credentials. A network timeout is not proof of OIDC expiry: check connectivity first. The TUI reports recoverable operation errors without intentionally exiting, and failed reconnects retain the previous session. Never blindly repeat a failed write.

### Permission-aware operations

The management console checks server-reported scoped permissions before approving a write or running a pull. CLI writes also check permissions before execution; CLI dry runs remain offline. Unknown permissions block approval. Copy is conservatively blocked until source permissions can be verified. Harbor remains authoritative: immutability, quotas, external client identity and other policies may still reject an operation. Permission checks do not modify roles or grant access.
