# Native Microsoft VS Code inside AppView (experimental)

Only the installed **Visual Studio Code** desktop tile is intercepted. Croft,
VS Code TUI, Code-OSS, VSCodium and other installed applications retain their
existing launch paths. No source download, build, code-server or desktop
fallback happens when opening the tile.

## Ubuntu host prerequisites

Install the official stable Microsoft VS Code Linux package (the `code`
command and its Microsoft product metadata must be present) and:

```sh
sudo apt install tigervnc-standalone-server openbox
```

Launch locally with Kitty, not through the Docker host-app snapshot:

```sh
kitty --hold --directory "$PWD" tui-platform
```

Apps > Visual Studio Code opens the native application inside the shared
AppView. Back to Apps or Ctrl+Alt+Escape hides it; revisiting the tile resumes
the same process and editor state. Exit TUI Platform to close the private
editor/display. No other app is launched automatically. A dedicated persistent
profile in `$XDG_DATA_HOME/tui-platform/native-vscode/profile` (or
`~/.local/share/...`) avoids stealing the user's existing desktop windows.
Existing default extension installation directory is retained; settings and
sign-in state in the embedded profile are separate.

## Transport

The actual installed Microsoft Electron application runs in an isolated
Xvnc X11 display with Openbox; no additional visible desktop window.
TCP listeners are disabled (both X11 and RFB), a mode-0600 Unix socket inside a
mode-0700 directory carries only incremental raw RFB updates, with a unique
Xauthority cookie. Native filesystem access is unchanged. Raw RGBA tiles
use Kitty's POSIX shared memory medium and are placed at the measured
AppView cell rectangle. Only damaged tiles upload; unmounted/hidden app
graphics are cleared by their own IDs. There is no frame queue, JPEG/PNG
encode/decode loop, or screenshot polling. Input is sent directly to the
private RFB socket. The server update-rate limit is 100; this is a target,
not a measured display frame rate.

## Tests and limitations

Run `pytest -q -s tests/test_native_vscode_embedding.py` for protocol,
damage-based upload, routing, and Unix-socket/SHM staging benchmark. To
test the real installed Microsoft editor, set `TUI_NATIVE_VSCODE_LIVE=1`
and run the same file. The opt-in fixture creates its own profile, sends
native key events and verifies that the editor writes the test file;
it reports input-to-next-damage timing rather than physical display latency.

Xvnc is a virtual software-rendered display; this is not GPU-native
zero-copy, and the measured synthetic pipeline does not include Kitty
compositing, VS Code or the display refresh. Benchmark the actual user's
GPU/Kitty/input path against standalone VS Code before claiming 100 FPS or
5 ms added latency. Mouse positions presently use terminal cell coordinates;
IME, extended Unicode clipboard, fine pointer movement, native portals,
drag-and-drop and extension-specific dialogs require further validation.
No credentials, screenshots or raw native process output are written to logs.
The renderer is native-host-only; a Docker bridge would be separate work.
