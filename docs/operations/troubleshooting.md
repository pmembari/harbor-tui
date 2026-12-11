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

## Docker configuration and connection diagnostics

In Connection or Reconnect, select a Docker directory using Browse, or enter its config.json path directly. Reload Docker reads matching credentials without modifying the file. Connect uses a manually entered secret when present, otherwise Docker credentials.

| Symptom | Recovery |
| --- | --- |
| Configuration not found | Select the directory containing config.json or the file itself. Check DOCKER_CONFIG and file access. |
| No matching credentials | Check registry hostname and username, credential helper availability, or run docker login for that registry. |
| HTTP 401 | Check the CLI secret; for OIDC accounts refresh the Harbor browser session, sign out and back in if needed, then reconnect. |
| HTTP 403 | Check the user's project permissions; reconnecting does not grant privileges. |
| Timeout | Check network, DNS and TLS connectivity; retry. Refresh the browser session only if authentication may also have expired. |
| HTTP 200 with empty projects | Check identity and project membership; for OIDC accounts try refreshing the browser session. An empty inventory can also be legitimate. |

Start with `harbor-tui --registry registry.example.org --debug` and monitor `tail -f ~/.local/state/harbor-tui/debug.log` in another terminal. Authentication source, connection failures and accepted project counts are logged; secrets and raw Docker configuration must never be shared. Review logs before sharing. Failed connection attempts retain the previous session. Runtime validation of the new dialog remains pending.

## Share diagnostic reports

Use the inline Copy logs, Copy view or Copy both buttons. View export is structured JSON, not a screenshot. Save report writes a private temporary file. On Ubuntu/Debian install `wl-clipboard` or `xclip` with apt; on Fedora use dnf. Rocky package availability depends on enabled repositories. Native providers are preferred; OSC 52 fallback is unverified. Review reports before sharing: redaction is best effort, and internal metadata may be present. The optional container build argument `INSTALL_CLIPBOARD=true` adds desktop utilities but does not grant host clipboard access. Clipboard and container integration validation remain pending.

### Diagnostic toolbar visual guide

```text
┌ Platform operations / registry view ───────────────┐
│ [Copy logs] [Copy view] [Copy both] [Save report]   │
│ ... current screen ...                            │
└────────────────────────────────────────────────────┘
```

Copy logs exports recent application logs; Copy view exports logical widget content as JSON; Copy both combines them. Save report creates a private temporary file and displays its path. Paste into a text editor to verify clipboard success. Review the content before sharing. These are illustrative controls, not a captured screenshot.
