# Unified application rendering viewport

The application shell keeps a single rectangular rendering surface under
`src/tui_platform/desktop/app_view.py`.

## Layout

```text
PlatformWorkspace
├── Header
├── Platform toolbar / context actions
├── Authentication overlay
├── workspace-main
│   ├── AppView (fixed allocation, clipped children)
│   │   ├── toolbar           [S3-specific controls]
│   │   ├── explorer-body     [AWS, S3, GeoKit]
│   │   ├── harbor-holder     [Harbor]
│   │   ├── StacBrowser       [STAC, inline map, calendar]
│   │   └── code-holder       [Apps, Code Space launcher]
│   ├── terminal split handle
│   └── terminal / logs
└── Compact status
```

All four existing applications remain mounted once, directly under the same
`AppView`. The S3 toolbar is a separate direct child registered with the AWS
application, so hiding its controls cannot resize the shared rendering box.
The AWS composition helpers explicitly mount the toolbar, explorer, and terminal
in their intended parents; no context-managed containers are extracted from a
generator after composition. The workspace calls `register_app` for their already-mounted widgets
and `show_app` for navigation. Switching only changes visibility, so the
viewport maintains its width and height while each application retains its
navigation, selection, and graphical state. No nested Textual App is created.

STAC raster editing may call `show_app("stac", companion="aws")` to share
the viewport with its existing GeoKit editor; it does not create another
window. The app shell, authentication controls, terminal and logs remain outside
the rendering box and keep their pre-existing behavior.

## Rendering

AppView is agnostic to its child renderer: existing Textual widgets, embedded
Chromium graphical controls, and Kitty/Sixel image widgets continue to render
through their existing implementations. AppView provides bounds, clipping,
registration, and display selection; it does not launch external processes or
promise pixel streaming / an embedded Croft host.

An application should never change the AppView allocation to open a calendar,
menu, or preview. Prefer in-pane layers and popovers. Keep all renderer state
inside the mounted child widget.

## Validation

`tests/test_app_view.py` checks the viewport rectangle and widget identity
across app switches, and verifies that the standard workspace exposes all
four applications as direct children of the shared surface.
