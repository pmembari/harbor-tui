# Deploy the VS Code fork in TUI Platform without dev-mode startup

The **Code Space** button now prefers a **prebuilt terminal presentation
adaptation** from [pmembari/vscode](https://github.com/pmembari/vscode).

The runtime is the already-bundled `vscode-tui.mjs`, interpreted by Node.js
22+, not a `code-server`, Electron workbench, browser tab, or development
workspace. There is no source build or dependency resolution per launch.

## Local development: compile once

Keep the repositories side by side:

```bash
cd ~/Desktop/p/P/vscode/tui
npm install --workspaces=false
npm run build       # one-time build of terminal adapter and upstream piece tree
npm test

cd ~/Desktop/p/P/tui-platform
git switch develop
hatch run tui-platform
```

With a sibling `vscode` checkout, TUI Platform detects the built artifact
automatically. Clicking Apps > Code Space suspends TUI Platform and executes
`node ../vscode/tui/dist/vscode-tui.mjs <workspace>` **inside the same Kitty
terminal**. Ctrl+Q returns to Apps.

You can explicitly select a built source directory or artifact:

```bash
TUI_PLATFORM_VSCODE_ROOT=~/Desktop/p/P/vscode hatch run tui-platform
# or:
TUI_PLATFORM_VSCODE_TUI_BIN=~/Desktop/p/P/vscode/tui/dist/vscode-tui.mjs hatch run tui-platform
```

The launcher will **not** call npm/pnpm/esbuild or watch for changes during
startup. When the source checkout changes, run `npm run build` again only
when you want a refreshed terminal bundle.

## Rocky Linux production

`Dockerfile.kitty` includes the lightweight Node.js runtime but **not**
the 1.2 GiB VS Code source tree, Electron, or code-server. To deploy a
versioned TUI runtime release once, package it from the fork:

```bash
cd ~/Desktop/p/P/vscode/tui
npm run package:release
```

The release contains `vscode-tui-node22.tar.gz` and `SHA256SUMS`. Publish
them to the manual-only `vscode-tui-v0.1.0` release in pmembari/vscode.
The first Code Space click downloads the package, checks SHA-256 and caches
the bundle in the persistent TUI Platform user data directory. Later clicks
launch the existing artifact offline without contacting GitHub.

Environment controls:

| Variable | Meaning |
| --- | --- |
| `TUI_PLATFORM_CODE_SPACE_ENGINE=vscode` | Default prebuilt VS Code TUI adapter |
| `TUI_PLATFORM_VSCODE_ROOT` | Local source fork; uses its prebuilt `tui/dist/` |
| `TUI_PLATFORM_VSCODE_TUI_BIN` | Explicit prebuilt module |
| `TUI_PLATFORM_VSCODE_TUI_RELEASE_TAG` | Release tag for on-demand first install |
| `TUI_PLATFORM_VSCODE_TUI_HOME` | Persistent installation directory |
| `TUI_PLATFORM_NODE_BIN` | Node.js runtime binary |
| `TUI_PLATFORM_CODE_SPACE_ENGINE=python` | Previous Textual Croft implementation |
| `TUI_PLATFORM_CODE_SPACE_ENGINE=rust` | Previous native Rust Croft fallback |

## Functional limits

This deployment improves startup/update efficiency and connects the
VS Code fork's **existing terminal prototype** to the host application.
It is **not the full VS Code UI**: native activity bar, tabs, extensions,
language services, debugging and terminal subsystems still need workbench
adapters. Installing the compiled full Electron app cannot solve that
presentation mismatch. For unchanged full graphical VS Code, a GUI/browser
renderer is mandatory.

## Tests

```bash
hatch run test:test -q tests/test_vscode_tui_launcher.py
```

No automatic VS Code builds have been enabled. Releases from the fork are
generated using an explicitly manually triggered workflow.

## Separate built-in editors

- **Croft** has built-in Apps ID `__code_space__` and uses the independent
  Croft installer; it does not install or launch VS Code TUI.
- **VS Code TUI** has built-in Apps ID `__vscode_tui__`, invokes the
  `pmembari/vscode` precompiled terminal runtime, and checks its
  `--runtime-info` identity before borrowing the same Kitty PTY.
- **Visual Studio Code** continues to use the host's graphical desktop entry.
  It is not replaced by the terminal adaptation.

The terminal runtime must report `launcher.appId="__vscode_tui__"`
with protocol 1. The installer uses a verified release when available;
if GitHub has not published `vscode-tui-v0.1.1`, build the fork's TUI
locally once and set `TUI_PLATFORM_VSCODE_ROOT` to the checkout.
No code-server backend is required or installed by VS Code TUI.

## Native Explorer and Search milestone

The VS Code fork's next TUI milestone includes a real nested file Explorer
and bounded workspace text search. In the terminal editor:

- Ctrl+O: Explorer. Enter navigates folders or opens files; Backspace goes up.
- Ctrl+F: find text across workspace files; Enter opens a result at its line.
- Ctrl+G: Git status, Ctrl+S: save, Ctrl+Q: return to TUI Platform.

The original VS Code piece-tree text model is reused for editing. This is
not the complete original VS Code workbench. Its extension host, debugging,
IntelliSense and full browser-dependent UI are still unported. Use the
local `npm run build` path to exercise this milestone until an updated
versioned release is published.

## Command palette milestone

F1 or Ctrl+P opens the native command palette using upstream VS Code command registry and fuzzy matching primitives. Only terminal-registered actions are available; language servers and extension activation remain unimplemented. Rebuild the local fork once to use these features.
