# TUI Platform

TUI Platform combines **Harbor registry browsing**, **AWS/S3 storage**, and **GeoKit 2D/3D Earth mapping** in one terminal workspace, with separate CLI support for automation.

## Installation with Task

Install [Task](https://taskfile.dev/installation/) once using your system package manager, then run these commands from the repository root:

```bash
task install          # Local TUI Platform + STAC graphics + Chromium + code-server
task dock:install     # Optional host GNOME IDE docking
task run              # Launch locally in the current terminal
```

The Kitty Docker image uses **Rocky Linux 10.2 minimal**, Python 3.12 and RPM-native Chromium dependencies. Override the base image with `task docker:install ROCKY_IMAGE=rockylinux/rockylinux:10.2-minimal` when needed. The image does not use Debian or Python slim.

Security checks: `task docker:install` now builds the Kitty image and **requires a passing Trivy vulnerability scan**. Trivy runs automatically: if it is installed on the host, Task uses it; otherwise Task runs the official Trivy container against a temporary exported image archive (without mounting the Docker socket). To check both built images, run `task container` followed by `task security:scan`. Scans include UNKNOWN, LOW, MEDIUM, HIGH, and CRITICAL vulnerabilities, including unfixed findings. Trivy exits nonzero when issues exist; this is a strict acceptance gate, not a guarantee of perpetual zero CVEs. The CI `Rocky container vulnerability gate` independently builds and scans both Dockerfiles. The pinned Rocky 10.2 tag can accumulate findings as new CVEs are published; update affected packages or select a newer base deliberately rather than suppressing scanner results.

To remediate the December 2026 code-server Node advisories, the Kitty image now uses an isolated Rocky Linux Node build stage for patched `katex`, `tar`, `undici` and `ws` packages; only their runtime dependency tree enters the finished image. Re-run `task docker:rebuild` and `task docker:scan` to verify the resulting image. Replacing `tar` 7.x with 8.x is a major-version upgrade; validate extension installation, downloads and the embedded editor after rebuilding. Trivy can also incorrectly classify VS Code's built-in `markdown` extension (version `30.0.0`) as the unrelated npm `markdown` package (which has no fixed release). Do not alter the VS Code extension identifier merely to silence a scanner warning; investigate the package path and reachability before documenting it as a false positive. The Trivy strict gate remains enabled.\n\nThe Kitty image now builds its Python environment in a separate `python-venv` stage; this prevents the Rocky `python3-pip` RPM's old `setuptools` metadata from entering the runtime image. A single time-limited, **path-specific false-positive exception** is documented in `.trivyignore.yaml` for VS Code's built-in `markdown` extension (`30.0.0`), which Trivy mistakes for the unrelated vulnerable npm `markdown-js` parser. This does **not** disable vulnerability scanning for any other package or path. The default `task docker:scan` and GitHub CI use the audited exception and still fail on all genuine findings. For an independent, unfiltered audit, run Trivy without `--ignorefile`; the extension false-positive will appear. Review the exception before its 2027-03-31 expiration and whenever code-server changes version.

**Build-only pip removal:** Trivy can read `pip/_vendor/bom.cdx.json`, a third-party SBOM that declares old `setuptools` versions even when the virtual environment has newer packages. Both Dockerfiles now run `pip check` before uninstalling pip in the build stage; the runtime environment retains installed application libraries but not pip or its embedded SBOM. This is a package-removal fix rather than a CVE ignore rule. The existing scoped, expiring exception for VS Code's built-in Markdown extension is unchanged.

**Docker graphical UI parity:** The Kitty Docker image runs the same Chromium-generated SVG action widgets as the native `kitty --hold tui-platform` session. Do not set `TUI_PLATFORM_CONTAINER=1` to disable those graphics: the earlier Docker-only fallback was removed. The build performs a real headless Chromium launch and PNG capture smoke check; if runtime rendering fails, Textual controls remain the accessible fallback. To reduce final-image size, only Playwright's headless Chromium shell is installed (`--only-shell`), while browser-based controls, STAC map rendering and the embedded code-server use that shell. Python `.pyc` and `__pycache__` artifacts and build-only pip caches are removed in the builder. Multi-stage builds keep npm, OS compiler/install tools, full Chromium and unpatched code-server layers out of the runtime image.

For the Docker image rendered through your host Kitty terminal:

```bash
task docker:install                        # TUI + Chromium + embedded code-server (default)
task docker:install INSTALL_CODE_SERVER=false # Disable embedded editor server if not needed\ntask docker:install INSTALL_VSCODE=true     # Also install external desktop VS Code (not used by Apps)
task docker:run                            # Runs the image with an interactive TTY
```

The optional `INSTALL_VSCODE=true` build argument uses Microsoft's signed Stable APT repository, so it installs the newest package available when the Docker layer is rebuilt. The full VS Code desktop application is **not officially supported in Linux containers**; the host GNOME/VS Code editor remains the recommended choice for docking. This option only adds the package to the container; it does not display or dock the GUI automatically. To refresh VS Code from the repository, run `task docker:rebuild INSTALL_VSCODE=true`.

**Apps now opens a real embedded code-server editor** rendered into the Kitty viewport by headless Chromium. It does not launch a standalone VS Code window or use GNOME docking. The implementation forwards keyboard input, scrolling, clicks and drag interactions, and reuses the same editor session when switching between app tabs. The code-server web service binds only to an ephemeral `127.0.0.1` port inside the current process/container (no published Docker port). The browser view is a screenshot-backed terminal surface, so it may not offer full native browser behaviors such as system clipboard synchronization, accessibility, or seamless pointer drag on every terminal. Keep it on a trusted local machine.

`task docker:run` mounts the current directory at `/workspace`, so code-server can edit the project files. Use this only with a trusted repository, as code-server has file editing and terminal execution privileges. The browser does not need external GNOME integration.

Both `task run` and `task docker:run` **always use a Kitty window**. From GNOME Terminal or another graphical terminal, Task automatically opens a new Kitty terminal for the TUI; from an existing Kitty session, Task uses that window. The host must have `kitty` installed. Docker continues to run inside the Kitty PTY with native image and mouse input support. Do not use the ordinary terminal for TUI rendering.

Use `task docker:rebuild` for a clean Docker image rebuild, and `task --list` to see all available operations. Docker rendering needs a real interactive Kitty host terminal; GNOME docking remains host-side.

## Manual Python installation (alternative)

```bash
python -m pip install -e '.[stac-gui]'
python -m playwright install chromium
```

**Smoother icons and native Code Space setup:** Installed desktop icons are now rasterized at 160 pixels instead of 64. After the first responsive gallery frame, a single offline Playwright Chromium page renders the 12 visible icons at double device pixel ratio and updates their Kitty frames. If Playwright's browser is unavailable, the original high-resolution icons remain usable; `python -m playwright install chromium` enables the optional Chromium refinement. Opening **Code Space** in native `kitty --hold tui-platform` now automatically installs the official user-scoped standalone `code-server` release if none is found. Installation runs outside the UI event loop, requires a network connection on first use, and never modifies system packages. Docker does not download the editor at runtime; it uses the prebuilt image. You can also preinstall natively with `task code-server:install` or `task install`.

**Code Space full-screen editor:** Select the Code Space icon in Apps to open the editor across the entire Apps content area (the app navigation remains accessible). **Close Code Space** returns to the searchable icon gallery without quitting Kitty or discarding the editor session. Other navigation tabs (STAC, Harbor, S3) remain available.

**Code Space extensions and shortcuts:** `task code-server:install` installs the standalone code-server editor plus Python, YAML, Benten CWL and Jupyter extensions; it also installs the latest VSIX releases of `eoap/eoap-validator-vscode`, `eoap/cwl-metadata-editor` and `eoap/cwl-uml-viewer`. The user settings default to Dark Modern and add Ctrl+C to copy selected terminal text and Ctrl+V to paste into the terminal. Existing user settings and keybindings are preserved. Only `cwltool`, `rasterio` and `transpiler-mate` are explicitly installed in a separate native Python environment (`~/.local/share/tui-platform/code-space-tools`). Other Python packages may be resolved transitively by pip. No APEx sample repository, OpenEO environment, AWS bucket or example dataset is bootstrapped. Opening Code Space in native Kitty triggers the same optional setup asynchronously if it has not been configured yet. In Docker, the Python tools are installed in the build stage; code-server extension state is retained in the named volume `tui-platform-code-space` by `task docker:run`, without adding editor extension packages to the scanned base image layers.

## Apps: embedded editor and installed Ubuntu applications

The Apps icon gallery now uses **transparent, borderless icon artwork on a dark geospatial plate** with subtle contour isolines and map-graticule dots. Icon labels remain high-contrast and hover/focus states are expressed through text, not colored rectangles. The cartographic texture is a local, noninteractive terminal surface beneath the icon layer, so no remote imagery, overlay clicks or additional graphical browser is required.\n\nThe Apps screen uses a searchable **icon grid** modelled on the Ubuntu application launcher, not a row-oriented table. Each installed app is represented by its desktop icon and name; SVG desktop icons are rasterized via CairoSVG to 64-pixel PNG previews. The **Code Space** tile opens the dark-themed embedded VS Code editor in a panel alongside the icon grid. The full-width grid becomes a side catalog only after Code Space opens. The Next/Previous controls limit how many icon images are held in the terminal at one time. Docker receives only bounded icon PNGs through the existing read-only JSON snapshot; the host does not share icon directories or execution privileges.


The **Apps** tab provides a searchable application catalogue alongside the embedded VS Code editor. Native `kitty --hold tui-platform` discovers graphical `.desktop` entries from standard XDG application directories, Snap exports (`/var/lib/snapd/desktop/applications`) and Flatpak exports. Select an app and choose **Launch** to open it on Ubuntu using the native `gio launch` desktop launcher; the application runs on the host.

For `task docker:run`, the repository's Kitty launcher exports names and categories from the host into a temporary JSON snapshot. Only the metadata snapshot is bind-mounted **read-only**. Docker lists and searches the host apps but cannot execute them; use the native Kitty app for host launching. No X11/Wayland socket, host command mount or Docker socket is exposed. Host-app discovery requires using `task docker:run`; a raw `docker run tui-platform:kitty` has no host catalogue snapshot. The embedded code-server editor is still fully functional in both modes and now defaults to a dark theme unless a custom theme is already configured.

## Launch the platform workspace

```bash
tui-platform
# or launch the S3 workspace with a configured AWS profile:
tui-platform --profile development aws
```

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

## VS Code docking in Apps (GNOME Wayland)

VS Code remains a **native window** tracked and constrained to the measured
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
