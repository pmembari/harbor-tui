# Troubleshooting

Use `--debug` for private diagnostics at `~/.local/state/harbor-tui/debug.log`. Raw authorization headers and subprocess output are not intentionally logged. HTTP 401 indicates authentication failure; HTTP 403 indicates denied access. Press c to check local client availability. Client readiness does not establish registry authorization. Never share credentials or unreviewed logs.
