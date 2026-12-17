# TUI Platform

TUI Platform combines **Harbor registry browsing**, **AWS/S3 storage**, and **GeoKit 2D/3D Earth mapping** in one terminal workspace, with separate CLI support for automation.

## Install and launch

TUI Platform integrates Harbor, S3, STAC and **Croft Code Space** in one Kitty
terminal. Croft is a Rust terminal-native IDE (Explorer, editor, Git, terminal
and language-server support). Its default Code Space path contains **no browser
screenshots, JPEG encoding, pipewire capture, Python frame loops or GPU requirement**.

Install the TUI on Ubuntu (Croft itself is not installed yet):

```bash
task install
kitty --hold tui-platform
```

`task install` installs STAC's Chromium graphical dependencies, but **does
not install Croft**. The first click on **Apps → Code Space** downloads
the pinned Croft v0.2.258 archive into a user-writable directory, checks
the upstream SHA256SUMS checksum, installs it atomically, and opens Croft.
The Apps screen shows a download progress bar and **Retry installation**
button if the network or verification fails. Subsequent clicks reuse
the installed binary. No `sudo`, Rust, Node.js or VS Code is required.
An optional `task croft:install` command remains for manual recovery.
Croft is MIT-licensed; see
<https://codeberg.org/vitali87/croft> and <https://github.com/vitali87/croft>.

For Docker mode:

```bash
task docker:build
task docker:launcher:install
kitty --hold tui-platform
```

Alternatively use `task docker:install` to build, run the strict Trivy
security gate and install the Docker launcher. `task docker:run` launches
from the repository. The Rocky Linux 10.2 image **does not contain Croft**.
The first Code Space click downloads the pinned `croft-<arch>-unknown-linux-musl.tar.gz`
and verifies SHA256SUMS using Python's standard library, then installs Croft
into the existing persistent Docker editor volume. The executable survives
container removal and image rebuilds; no extra Docker build is required to
add Croft. No code-server, VS Code, Rust, Node.js or npm is included for editing.
Chromium remains for STAC rendering.

### Code Space: same Kitty window

Choose **Apps → Code Space**. When missing, Croft is installed asynchronously
with visible download progress and retry controls in Apps. After it is ready,
Textual releases the terminal and executes
`croft /workspace` in Docker or `croft <current-directory>` on the host.
Croft owns **the same terminal window**, so keyboard input, pointer actions,
selection and Kitty graphics reach the editor directly without translation.
The TUI navigation bar is temporarily hidden while Croft runs. Press
**Ctrl+Q** inside Croft to quit (Croft asks what to do with unsaved edits).
The previous Apps screen returns automatically and the STAC/S3/Harbor state
remains in memory. Croft manages its own editor sessions and hot-exit recovery.

Docker mounts the launch directory at `/workspace` with the host UID/GID and
stores Croft's binary, configuration and cache under the existing persistent
Docker volume. Croft's
terminal runs inside the container and sees installed CWL, rasterio and
Transpiler-Mate tools. In host mode it runs the host's own environment.
Only open trusted projects because editor tasks and integrated terminals can
execute code.

**Security:** The on-demand installer is bound to the pinned v0.2.258 release,
limits download and executable sizes, verifies the archive SHA256 before
extracting the sole Croft executable (without arbitrary archive paths), and
uses an atomic rename. Interrupted downloads leave no executable to run.

**Performance:** Croft paints terminal cells directly; FPS metrics from the
old image-streaming backend do not apply. This integration avoids the
15 FPS screenshot bottleneck, but no sustained 100 FPS measurement is claimed.
A monitor above 100 Hz is needed to show that many distinct frames. Verify
typing and scrolling latency on your actual Kitty installation.

**Compatibility:** Croft does not load ordinary VS Code VSIX extensions.
Its own built-in LSP, extension system, tasks and terminal replace those
features; any EOAP/VS Code-specific extensions need separate compatibility
testing. The old code-server Python modules and optional
`task code-server:install` remain in the repository but are not used by Apps
and are not shipped in the Docker image.

## Security and dependencies

The Rocky container gate runs a strict Trivy scan for all vulnerability
severities. The obsolete code-server Markdown false-positive exception was
removed together with code-server from the container. Python pip is used to
build the STAC/CWL/rasterio environment and removed from the runtime image
after dependency checks. No Trivy findings are suppressed by the empty
`.trivyignore.yaml`. Host-installed Croft binary checks upstream release
SHA256SUMS, while the release's optional Sigstore attestation can be checked
separately using the instructions in Croft's upstream INSTALL guide.

## Apps: emerald launcher, Ubuntu applications and Code Space

The **Apps** screen implements the approved dark-emerald, planet-themed
launcher. Its artwork is bundled inside the Python package and does not
require downloading a wallpaper at runtime. Installed applications retain
their *actual desktop icons*, centered within smaller, consistently sized
rounded emerald-glass tiles with soft shadows and high-contrast names.
Each page shows up to 24 app tiles; background catalog discovery and
Chromium's optional high-DPI icon rendering do not block navigation.
The planetary banner has a fixed height so it never displaces the
interactive icon grid.

A single click on an application icon or label opens the installed desktop
app in native `kitty --hold tui-platform`. The catalog discovers standard
XDG, Snap and Flatpak `.desktop` entries and launches them through
Ubuntu's `gio launch`. Select **Code Space** to run Croft directly in the
current Kitty terminal against the project directory. Press **Ctrl+Q** in
Croft to return to the Apps gallery. STAC, Harbor and S3 remain accessible.

Running `task docker:run` shows the styled app catalog from a read-only
snapshot of host names and icons. General host GUI apps remain view-only
inside Docker, while Croft runs directly in the same terminal.


## Jira workspace

Select **Jira** in the top navigation (or `Ctrl+5`). This embeds the real [JiraTUI](https://github.com/whyisdifficult/jiratui) application (MIT) from Awesome TUI in the existing AppView. The workspace uses the shared Chromium-styled toolbars; the Jira screen itself is a lightweight character-cell terminal. No separate browser window, remote desktop, editor pixel streaming, GPU, or recommendation service is involved. Click **Install JiraTUI** to explicitly install the pinned release into a private, user-local virtual environment using uv or Python 3.12–3.14; no sudo. Use the top **Authentication** button (or **Configure Jira**) to enter the HTTPS Jira Server/Data Center URL, username and password. **Test connection** checks the read-only Jira identity API; **Connect** keeps the credentials in memory and opens the native **Board** view. The Board works without installing JiraTUI; install the optional client and select **Issues (JiraTUI)** for advanced issue management. Passwords are masked and passed only to the local child environment, not written to YAML or logs. **Disconnect** stops Jira and clears the session credentials. Existing saved JiraTUI profiles are left intact; the new authentication flow does not write or overwrite them. A VPN must already be connected when needed. The child retains its Jira session while you switch workspaces; **Stop Jira** closes it. JiraTUI performs its regular Jira API searches and issue management, without downloading or indexing the full ticket history. Keyboard and mouse events are passed to the embedded terminal; terminal graphics and external browser links are not supported.

### Native Kanban board\n\nAfter connecting, select an available board or paste its Jira board URL (the `rapidView` identifier), then choose **Load board**. The board uses Jira Agile API column/status mappings and server issue ordering. It requests up to 200 issues per page with summaries, descriptions and card metadata; Jira's actual pagination limits are respected and oversized responses retry with a smaller page. **Load more** retrieves additional pages. The scope selector uses Jira JQL to show all, assigned-to-me or recently updated issues, while the text/project/assignee/priority/epic filters operate on loaded cards. Click an issue to see its locally loaded summary and description immediately. Comments and history load asynchronously without blocking selection of other cards. The most recent 128 issue details are cached in memory for up to two minutes, invalidated on refresh, changes and disconnect; connections are reused within the session. Workflow transitions are included in the detail request when supported, otherwise use **Load transitions** or drag the issue to a destination column. Only the authenticated session can access cached data. Drag a card into another column and confirm an authorized transition with **Move**. Issue creation and standard updates use the REST API; server-specific required fields may need the optional JiraTUI client. No issue history is persisted or indexed by the board.\n\n## Launch the platform workspace

```bash
tui-platform
# or launch the S3 workspace with a configured AWS profile:
tui-platform --profile development aws
```

### Harbor: pull an artifact locally

Open **Harbor**, authenticate, open a project and repository, then highlight
the required artifact/version. Click **Pull** (or press `p`), review the
destination and confirm. Container images are pulled by digest into the
local Docker or Podman image store. Helm charts and CWL/OCI artifacts go to
the selected local directory (OCI via ORAS, with a digest-specific folder).
Helm requires the selected chart version. The local client must be installed
and authenticated with the registry. The transfer runs inside the existing
workspace and reports success, failure or cancellation without launching a
terminal or logging credentials.

### Responsive STAC browsing

The browser requests 200 metadata records per page by default, respecting
the server's advertised pagination and retrying a smaller page if required.
The first response is usable immediately; up to 1000 item/collection metadata
records are preloaded in the background. Visible pages stay at 50 items or
10 collections. No satellite product is downloaded to populate the list.
The browser reuses connections and short-lived catalog metadata, and item
highlighting does not refit the map; use Fit to navigate to selected geometry.

The legacy `harbor-tui` command remains available for Harbor-specific CLI operations.

## Legacy Harbor CLI and scriptable commands

```bash
harbor-tui --registry registry.example.org --output json project list
harbor-tui --registry registry.example.org repo list platform
harbor-tui --registry registry.example.org artifact list platform services/worker

# Preview an operation (no credentials or registry request):
harbor-tui --registry registry.example.org --dry-run project create platform

# Write to Harbor deliberately:
harbor-tui --registry registry.example.org --yes project create platform
```

Additional commands support project, repository, tag and artifact deletion; artifact inspection, download, upload, copy, scan and tagging; container image push; and Helm chart push. **All remote writes require `--yes`**. The TUI supports permission-aware management with preview and explicit approval; protected operations require verified RBAC grants. Artifact copy is blocked pending source authorization verification.

Docker configuration and credential helpers are reused when available. In the TUI, select **Connection** to switch registry or account, or **Reconnect** to refresh access. Enter a CLI secret or browse to a Docker configuration directory or `config.json`. See [authentication and security](docs/operations/security.md) and [troubleshooting](docs/operations/troubleshooting.md). `HARBOR_USERNAME` and `HARBOR_SECRET` provide noninteractive authentication. External clients require their own login. Never commit secrets.

See the [documentation](https://pmembari.github.io/tui-platform/), [platform engineering tutorial](docs/tutorials/workflows-platform.md), and [management CLI reference](docs/reference/management-cli.md).

Early development release: integration tests against real Harbor versions and external client combinations are still pending.

See also the [visual UI guide](docs/tutorials/visual-ui.md) for annotated screens.

## Clipboard and diagnostic sharing

Python installation detects native clipboard utilities automatically; pip cannot install OS packages. On Debian/Ubuntu run `sudo apt install wl-clipboard xclip`; on Fedora use `sudo dnf install wl-clipboard xclip`; on Rocky Linux use trusted repositories (EPEL may be required); on Arch use `sudo pacman -S wl-clipboard xclip`. Run `harbor-tui --registry registry.example.org doctor` to check installed providers and display environment. The registry check requires credentials.

Use Copy logs, Copy view, Copy both, or Save report in the inline toolbar. Save report creates a private temporary text file containing both view JSON and logs. Review all exports before sharing; redaction is best effort. OSC 52 fallback is unverified. For an optional Rocky runtime build use `docker build --build-arg INSTALL_CLIPBOARD=true -t harbor-tui .`; package availability depends on enabled repositories. Container clipboard access requires a separately configured desktop connection; do not use privileged containers or unrestricted X11 access. Headless builds omit desktop tools by default.

## TUI Platform v0.2.0 (release candidate)

The **`tui-platform`** command (alias **`ptui`**) opens one permanent
explorer instead of a workspace-selection or full-screen authentication page.
Use the small Harbor and S3 icons in the top toolbar to switch in place;
the **Authentication** dropdown lets you select credential sources, profiles,
regions, custom endpoints, and known buckets. The Terminal/Logs panel is shared.
The original `harbor-tui` command and existing Harbor CLI remain available. This is an independently developed Textual/Boto3
implementation inspired by [S3Duck TUI](https://github.com/nexusriot/s3duck-tui);
its Go code is not incorporated.

```bash
git switch develop
pip install -e .
tui-platform
# or jump into a workspace:
tui-platform --registry cr.terradue.com harbor
tui-platform --profile default --region eu-west-1 aws
```

Startup is offline and does not automatically request cloud credentials.
For Harbor, choose Docker credentials, environment variables, or username and
CLI secret. For S3, choose the AWS default chain, named profile, environment,
existing SSO profile, or direct session-only access keys. Known S3 buckets can be
opened directly even if listing all buckets is denied. Press Enter to browse
objects, and preview rasters with the inline AOI workspace. Shortcuts include
`Ctrl+1` Harbor, `Ctrl+2` S3, `Ctrl+A` Authentication, `Ctrl+J` Terminal,
`Ctrl+G` Stop and `Ctrl+K` Commands. Copies and reports contain redacted
structured data, not screenshots; review exports before sharing.

```bash
aws configure --profile development
# For AWS IAM Identity Center / SSO:
aws sso login --profile development

tui-platform --profile development aws identity
tui-platform --profile development aws s3 buckets
tui-platform --profile development aws s3 ls example-bucket optional/prefix/
tui-platform --profile development aws s3 inspect example-bucket path/file.tif
tui-platform --profile development aws s3 versions example-bucket path/file.tif
tui-platform --profile development --region eu-west-1 aws ec2 instances
# S3-compatible endpoint (MinIO/Ceph); credentials still follow AWS providers:
tui-platform --profile minio --endpoint-url https://s3.example.org aws
```

**Safety and scope:** Cloud operations use the selected credential source and
are constrained by actual IAM or Harbor permissions. S3 supports listing,
metadata inspection, version inspection, downloads, explicitly confirmed uploads
and non-overwriting copies; recursive sync and deletion are not implemented.
Inline GeoTIFF preview and AOI export require the optional raster dependencies.
The terminal accepts explicit, local commands without a shell or injected cloud
secrets, so install and run only tools you trust. S3 uses Boto3, while STS and EC2
operations are unavailable for custom S3 endpoints to avoid credential leakage.
HTTP S3 endpoints are permitted only on localhost. Live cloud access and
terminal-specific graphics still require validation in your environment.


## STAC catalog browsing

Click **STAC** in the top toolbar to browse static STAC catalogs and public STAC APIs. View collections, items and asset links without downloading imagery or installing an additional frontend. See the [lightweight STAC guide](docs/tutorials/stac-browser.md).

## Graphical STAC inspector in Kitty

When Playwright/Chromium is available, **Foreground 2 → Collections / Items** uses a
pixel-rendered, dark-themed STAC item explorer inside the existing Kitty TUI
(no browser tab or desktop window). Visible rows request independently rendered
96px previews from the Python backend: bounded public HTTP(S) thumbnail or
overview downloads are tried first, then STAC Render Extension choices, visual
COGs, RGB assets, and classification/single-band fallbacks. Raster previews
read reduced overviews via HTTP ranges; they do not download full scene files.
Histogram/statistics metadata is used for stretching, and only arithmetic-only
render expressions are interpreted. A cached placeholder (not a broken-image
icon) is shown if no public preview is available. The list includes expandable
metadata, search, cloud filter, and numbered/cursor-aware pagination.
All item selections still use the original STAC map and selection state.
The existing Textual controls remain available if the graphical runtime is
missing or cannot initialize.

For a new installation, install the optional browser runtime:

```bash
python -m pip install -e '.[stac-gui]'
python -m playwright install chromium
```

STAC APIs commonly expose opaque continuation tokens rather than random-access
page offsets. The page field follows the advertised `next` links to fetch any
intermediate pages, capped at 20 new pages per jump to prevent unexpected large
requests. The **Map layer** control explicitly samples a public georeferenced GeoTIFF
and places its reduced preview in the existing **2D** map using its own CRS and
affine transform. It is not a full-resolution scientific raster renderer.
A thumbnail or plain JPEG is never assumed to be spatially accurate.
The layer can be hidden without clearing selected STAC footprints.
Private assets, requester-pays S3 URLs, and COGs without usable overviews
are deliberately skipped. This is a separate, original implementation and does
not include code from the external render-me project.

## GeoKit mapping

Install `python -m pip install -e '.[raster]'` and double-click a GeoTIFF in S3 Storage. See the [GeoKit guide](docs/tutorials/geokit.md) for 2D/3D navigation, layer ordering, opacity, COG caching and geographic vectors. See [release history](CHANGELOG.md).


## STAC spatial and temporal search (Kitty)

The STAC endpoint has its own full-width address bar; paste an HTTPS catalog
or API URL and press **Enter** or **Open**. Use **Search** to expand the
separate filter panel:

- Enter a city, country, region, or address and choose **Find place** to
  geocode it using OpenStreetMap Nominatim (only on explicit request; no
  authentication headers are sent to the geocoder).
- Use **Draw AOI** on the geographic map, finish the polygon, then **Use AOI**.
  When the STAC catalog advertises POST Item Search, the application sends an
  exact GeoJSON `intersects` filter. Otherwise the GET search uses the AOI
  bounding box and the panel warns that the result is approximate.
- **Map extent** uses the visible geographic map bounds as a WGS84 bbox.
- Choose a **single date**, **date range**, or up to **31 selected dates**
  in the inline calendar. The calendar never opens a new application window.
- Add a collection, cloud cover, or other supported STAC query parameters and
  choose **Search STAC**. Search and map rendering remain asynchronous.
  Multi-date searches merge the first response for each day, deduplicating
  items by collection and ID; additional pagination is requested on demand.

Search availability and supported query extensions depend on the selected
STAC API; a static catalog without a search endpoint cannot perform Item Search.

## Optional legacy VS Code docking (GNOME Wayland)

This section describes the separately installed **Visual Studio Code** desktop
tile, not the default **Apps → Code Space** entry. Code Space now runs Croft
inside the same Kitty terminal and does not use any GNOME docking extension.

The optional VS Code desktop window is tracked and constrained to the measured
Kitty Apps viewport by the local GNOME Shell extension; it is not embedded as
an HTML iframe or a new unmanaged browser. To enable or update the dock:

```bash
sh gnome-extension/install.sh
gnome-extensions list --enabled | grep tui-dock
kitty --hold tui-platform
```

Open **Apps** and explicitly select the **Visual Studio Code** tile. The
launcher resolves a locally installed VS Code program icon and uses a crisp
offline ribbon icon when the system theme lacks it. Returning from another
workspace restores the existing dock instead of replacing it with the Apps
launcher. If the GNOME extension is unavailable, the program refuses to start
an unmanaged VS Code window. If the VS Code minimum dimensions exceed the
Kitty viewport, the extension hides the window and shows a docking error;
enlarge Kitty and try again. On systems where GNOME has not discovered the
extension, log out and back in once after installation.


### Croft color theme marketplace

Open **Apps → Croft Themes** to search and install native Croft color themes from the Microsoft VS Code Marketplace or Open VSX. Croft is still installed only when Code Space is first opened. Importing uses Croft's native `theme-import` converter, stores only native theme declarations, and never executes VS Code extension code. Preview swatches become available after conversion. To import a local JSON or VSIX theme, enter its path in the theme search field and choose **Import file**. The chosen theme persists in the normal Croft user profile (including the persistent Docker profile). Reopen Croft after activating a new theme.

Inside Croft's integrated terminal, run `tui-platform-themes` for the same searchable interface (the TUI Platform package must be installed in that terminal environment). Croft's own settings gear still lists and applies installed color themes. Note that VS Code color themes do not replace Croft's Rust widgets, extension-card layout, or terminal-font metrics; those require a separate native renderer change.


### Native Croft Extensions panel (develop)

The native Croft Extensions renderer is customized from pinned upstream v0.2.258 via `scripts/patch-croft-extensions.py` in the `Build Custom Croft Extensions UI` GitHub workflow. It uses three-line cards, compact settings actions instead of large toggles, Croft native-compatible Install actions, and Marketplace search results. The bridge `tui-platform-extensions --search python` reads **Microsoft VS Code Marketplace metadata only** (publisher, version, downloads, rating, icon URL) and writes an atomic cache under the Croft config directory. It does not execute or falsely activate VS Code extensions: unsupported items say so. This source patch requires the separately built custom Croft binary to affect the embedded Croft interface; stock upstream binaries will keep their old Extensions list. See the workflow status and custom release before switching the Code Space installer.

### VS Code API compatibility, snippet import and IntelliSense diagnosis

Code Space uses **Croft's own Rust workbench, LSP/DAP clients and completion
popup**. The VS Code API reference guides compatibility but is not an
executable extension host. The `tui-platform-vsix /path/to/extension.vsix`
command **only inspects** a local VSIX package and reports which declarative
contributions are compatible. With `--install-snippets`, compatible snippet
documents are merged into Croft's native `snippets.json`, with existing user
snippets taking precedence. VSIX JavaScript/TypeScript code is never executed
or installed, and unsupported contribution types are explicitly reported.

`tui-platform-code-health --language python` checks whether Croft's Python
language extension is enabled and whether its language-server executables
(`ty`, `basedpyright-langserver`, `ruff`) are available. This is a
**readiness diagnostic**, not proof of an LSP connection. Croft provisions its
managed servers lazily when opening an appropriate file. Run
`tui-platform-code-health --prepare` to initialize default quick suggestions
and document-word completions, without changing preferences the user already
selected. Code Space applies these missing defaults automatically on click.
Open a `.py` file, type a prefix or press **Ctrl+Space**. Check Croft's
OUTPUT/LSP logs if completion still fails. In particular, a Marketplace
extension being listed or enabled does not imply its LSP process started.

**Compatibility limits:** the VS Code `vscode.window`, `vscode.languages`,
`vscode.workspace` and `vscode.commands` namespaces are reference APIs;
Croft does not implement a full Microsoft extension host or arbitrary VS Code
webviews. The native Croft codebase remains the rendering authority.


### Croft native Chromium-style Code Space controls

The Code Space editor uses the source-controlled fork
[pmembari/croft (develop)](https://github.com/pmembari/croft/tree/develop).
The build is pinned to a reviewed fork commit, not a moving upstream branch.
The native Rust workbench now supports consistent color-backed icon tiles
in Extensions, compact rounded icon-first buttons in Remote Explorer,
and a bundled **TUI Platform Chromium** theme aligned with the STAC/S3
palette. The controls retain mouse hit targets and keyboard accessibility.

This is Chromium-*inspired* native terminal chrome, not an embedded Chromium
browser or video stream. Croft already supports vector Codicons and graphical
Kitty overlays for appropriate image content. Using a browser to draw every
editor widget would add heavyweight dependencies and latency without
improving keyboard editing.

The [GitHub Actions build](https://github.com/pmembari/tui-platform/actions/workflows/croft-native-extensions.yml)
runs the fork's Rust UI tests and publishes a checksum-verified Linux x86_64
release. On clicking **Apps -> Code Space**, TUI Platform installs it only
if missing, keeps it in the persistent user volume, and falls back to the
previous working Croft binary if a release is not yet available.

For a new Croft profile, the matching theme is selected automatically.
Existing user-selected themes are kept; switch via Croft Settings ->
Color Theme -> TUI Platform Chromium to opt in manually.

Native Kitty update and run:

    cd ~/Desktop/p/P/harbor-tui
    git switch develop
    git pull origin develop
    python -m pip install -e .
    kitty --hold tui-platform

The native icon list does not yet include downloaded Marketplace pixel logos.
Arbitrary VS Code JavaScript extensions remain unsupported until Croft has
a compatible extension host.



