# Native Python Code Space inside TUI Platform

**Default:** clicking **Apps → Code Space** suspends TUI Platform's Textual app
and runs the Python/Textual Croft IDE directly on the **same Kitty PTY**. Its
editor occupies the original terminal's full alternate screen. Ctrl+Q exits
Croft and restores the Apps screen; no new window or browser is opened.

The Python code is in [pmembari/croft](https://github.com/pmembari/croft),
while the Apps launcher, initial install and suspend/resume logic live here.
This uses Python Croft's Textual editor, file explorer, Git, PTY terminal,
LSP client and Python-native extension host; **it does not yet execute the
entire TypeScript VS Code editor/workbench or standard .vsix extensions**.

## Local development (recommended)

Keep the two repositories next to each other:

```bash
cd ~/Desktop/p/P
git clone https://github.com/pmembari/croft.git  # if needed
cd tui-platform
uv run --project ../croft croft-python --help
hatch run tui-platform
```

With a sibling Croft source checkout and uv on PATH, Code Space launches
`uv run --project ../croft croft-python <workspace>`. uv prepares its
Hatchling environment lazily. It never uses the Rust `croft` executable
by mistake.

Alternatively, set an explicit local source:

```bash
TUI_PLATFORM_CROFT_PYTHON_SOURCE=~/Desktop/p/P/croft hatch run tui-platform
```

Or point to an existing Python Croft executable:

```bash
TUI_PLATFORM_CROFT_PYTHON_BIN=~/.local/bin/croft-python hatch run tui-platform
```

If no source or Python executable is found, the **first Code Space click**
uses `uv tool install --python 3.12 --from
git+https://github.com/pmembari/croft.git croft-python` and caches the
result in uv's user-scoped tool directory. uv must be on PATH; no runtime
pip, sudo, Rust build, HTTP server or Chromium window is required.

## Optional compatibility fallback

```bash
TUI_PLATFORM_CODE_SPACE_ENGINE=rust hatch run tui-platform
```

This retains the previous verified Rust Croft download and theme installer.
It is **not the default**.

## What is and is not VS Code

The Python Croft editor can consume VS Code fork language contribution
manifests and has a local LSP client. This is native TUI functionality.
The full VS Code source fork uses TypeScript, Node.js services, RPC/IPC,
extension-host APIs and a graphical rendering workbench. Running all of
that logic with a terminal-cell UI requires a proper UI/backend adaptation,
not just replacing the window. Installing the VS Code fork or reading its
`package.json` files alone does not provide complete extension API support.

## Testing

```bash
pytest -q tests/test_python_code_space.py tests/test_croft_launcher.py
```

The Python launch tests verify the original stdin/stdout/stderr remain
attached, the parent terminal is restored even on errors, and no Python
Croft installer runs during the application's initial mount.

**The build workflows are not required to test the native handoff locally.**
