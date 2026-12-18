"""Opt-in, unprivileged APT package extraction for the native VS Code renderer.

No system package installation, maintainer scripts, desktop windows, or
privileged commands. Packages come from the host's configured APT repositories.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import fcntl
import os
from pathlib import Path
import re
import shutil
import signal
import tempfile

from ..shared import runtime_logs


PACKAGES = ("tigervnc-standalone-server", "openbox", "dbus-daemon")
_SOURCE = "vscode-native:installer"
_MAX_PACKAGES = 160
_APT = Path("/usr/bin/apt-get")
_DPKG = Path("/usr/bin/dpkg-deb")
_LDD = Path("/usr/bin/ldd")
_PACKAGE = re.compile(r"^[a-z0-9][a-z0-9+.-]*(?::[a-z0-9-]+)?$")
_VERSION = re.compile(r"^[A-Za-z0-9.+:~\-]+$")
_INST = re.compile(r"^Inst (\S+) (?:\[([^]]+)\] )?\(([^ )]+)")


class RendererDependenciesMissing(RuntimeError):
    pass


class PackageCommandError(RuntimeError):
    pass


def data_directory():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "tui-platform/native-vscode/renderer"


@dataclass(frozen=True)
class RendererPaths:
    server: str
    wm: str
    root: Path | None = None
    bus: str | None = None

    def environment(self, env=None):
        result = dict(os.environ if env is None else env)
        if self.root is None:
            return result
        # The private libraries affect Xvnc/Openbox only, never Electron.
        root = self.root
        libraries = []
        for directory in (root / "usr/lib", root / "lib"):
            if directory.is_dir():
                libraries.extend(str(path) for path in sorted(directory.glob("*-linux-gnu*")) if path.is_dir())
                libraries.append(str(directory))
        if libraries:
            result["LD_LIBRARY_PATH"] = os.pathsep.join(libraries)
        else:
            result.pop("LD_LIBRARY_PATH", None)
        result["PATH"] = os.pathsep.join((str(root / "usr/bin"), result.get("PATH", os.defpath)))
        result["XDG_DATA_DIRS"] = os.pathsep.join((
            str(root / "usr/share"), result.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"))
        xkb = root / "usr/share/X11/xkb"
        if xkb.is_dir():
            result["XKB_CONFIG_ROOT"] = str(xkb)
        return result


def _local_paths(root):
    server = root / "usr/bin/Xtigervnc"
    wm = root / "usr/bin/openbox"
    local_bus = root / "usr/bin/dbus-daemon"
    bus = str(local_bus) if local_bus.is_file() and os.access(local_bus, os.X_OK) else shutil.which("dbus-daemon")
    if bus and all(path.is_file() and os.access(path, os.X_OK) for path in (server, wm)):
        return RendererPaths(str(server), str(wm), root, bus)
    return None


def renderer_paths():
    # Prefer the user-owned pair so an explicit installation remains usable
    # regardless of the interactive shell's PATH.
    local = _local_paths(data_directory() / "root-v2") or _local_paths(data_directory() / "root")
    if local:
        return local
    server = shutil.which("Xtigervnc") or shutil.which("Xvnc")
    wm = shutil.which("openbox")
    bus = shutil.which("dbus-daemon")
    if server and wm and bus:
        return RendererPaths(server, wm, bus=bus)
    raise RendererDependenciesMissing(
        "Private display dependencies are missing. Select Install dependencies to install them for your user."
    )


def parse_plan(output):
    """Use APT's dependency solver, but reject removals and core ABI upgrades."""
    packages = {}
    for line in output.splitlines():
        if line.startswith("Remv "):
            raise RuntimeError("The APT solver requires removing a system package; private installation cannot continue.")
        match = _INST.match(line)
        if not match:
            continue
        name, installed, version = match.groups()
        if not _PACKAGE.fullmatch(name) or not _VERSION.fullmatch(version):
            raise RuntimeError("APT returned an unsupported package identifier.")
        if installed and name.split(":")[0] in {"libc6", "libc-bin", "libgcc-s1", "libstdc++6"}:
            raise RuntimeError("Renderer packages require a core system library upgrade; private installation cannot safely mix ABIs.")
        packages[name] = f"{name}={version}"
    # APT does not emit Inst lines for already-installed primary packages.
    for name in PACKAGES:
        if not any(key.split(":")[0] == name for key in packages):
            packages[name] = name
    if len(packages) > _MAX_PACKAGES:
        raise RuntimeError("The renderer dependency plan is unexpectedly large.")
    return list(packages.values())


def _apt_config(directory, lists):
    """APT reads the system sources/keyrings/status, not its system hooks/cache."""
    config = directory / "apt.conf"
    cache = directory / "cache"
    cache.mkdir(exist_ok=True)
    (cache / "archives/partial").mkdir(parents=True, exist_ok=True)
    # APT config paths can contain spaces. Escape config syntax, never a shell.
    def quote(path):
        return '"' + str(path).replace("\\", "\\\\").replace('"', '\\"') + '"'
    config.write_text(
        'Dir::Etc::parts "-";\nDir::Etc::main "-";\n'
        'Dir::State::status "/var/lib/dpkg/status";\n'
        f'Dir::State::lists {quote(lists)};\nDir::Cache {quote(cache)};\n'
        'Dir::Cache::pkgcache "";\nDir::Cache::srcpkgcache "";\n'
        'APT::Get::AllowUnauthenticated "false";\nAcquire::AllowInsecureRepositories "false";\n'
        'Acquire::AllowDowngradeToInsecureRepositories "false";\n'
        'Acquire::Retries "1";\nAcquire::http::Timeout "25";\nAcquire::https::Timeout "25";\n'
        'Debug::NoLocking "true";\n'
    )
    return dict(os.environ, APT_CONFIG=str(config), LC_ALL="C", LANG="C")


async def _command(args, *, label, cwd, env=None, keep_output=False, timeout=180):
    process = await asyncio.create_subprocess_exec(
        *map(str, args), cwd=str(cwd), env=env, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True)
    # The solver plan is retained only in memory and bounded. All exported
    # output passes through the existing credential-safe line assembler.
    async def read_stdout():
        if not keep_output:
            await runtime_logs.capture_pipe(process.stdout, "stdout:" + _SOURCE)
            return ""
        chunks = bytearray()
        while chunk := await process.stdout.read(4096):
            if len(chunks) + len(chunk) > 2 * 1024 * 1024:
                raise RuntimeError("APT output exceeds the dependency plan limit.")
            chunks.extend(chunk)
        return chunks.decode("utf-8", errors="replace")
    tasks = [asyncio.create_task(read_stdout()),
             asyncio.create_task(runtime_logs.capture_pipe(process.stderr, "stderr:" + _SOURCE))]
    try:
        stdout, _ = await asyncio.wait_for(asyncio.gather(*tasks), timeout)
        code = await asyncio.wait_for(process.wait(), 5)
    except BaseException:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await process.wait()
        raise
    if code:
        raise PackageCommandError(f"{label} exited with code {code}. See Logs for details.")
    return stdout


async def install_renderer(progress=None, *, force_local=False):
    """Resolve, download and extract packages only after explicit UI consent."""
    if os.environ.get("TUI_PLATFORM_HOST_APPS_SNAPSHOT"):
        raise RuntimeError("Private renderer installation is available in native Kitty, not the Docker catalogue.")
    base = data_directory()
    base.mkdir(parents=True, mode=0o700, exist_ok=True)
    lock = (base / ".install-lock").open("a")
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Another renderer installation is in progress.") from None
        existing = _local_paths(base / "root-v2") or _local_paths(base / "root")
        if existing:
            return existing
        if not force_local:
            try:
                return renderer_paths()
            except RendererDependenciesMissing:
                pass
        if not all(path.is_file() and os.access(path, os.X_OK) for path in (_APT, _DPKG, _LDD)):
            raise RuntimeError("User-local renderer installation currently requires a Debian/Ubuntu APT-based host.")
        def notify(message, percent):
            runtime_logs.record(_SOURCE, message)
            if progress:
                progress(message, percent)

        with tempfile.TemporaryDirectory(prefix=".install-", dir=base) as temp:
            stage = Path(temp)
            downloads = stage / "packages"
            downloads.mkdir()
            extracted = stage / "root"
            extracted.mkdir()
            notify("Resolving private display dependencies…", 5)
            async def download(lists):
                env = _apt_config(stage, lists)
                plan = await _command([_APT, "--simulate", "--no-install-recommends", "install", *PACKAGES],
                                      label="APT dependency resolution", cwd=downloads, env=env, keep_output=True)
                packages = parse_plan(plan)
                notify(f"Downloading {len(packages)} signed repository packages…", 25)
                for file in downloads.glob("*.deb"):
                    file.unlink()
                await _command([_APT, "download", *packages], label="APT package download",
                               cwd=downloads, env=env, timeout=300)
            try:
                await download(Path("/var/lib/apt/lists"))
            except PackageCommandError:
                # A stale/missing index is refreshed in the user's staging
                # directory, never in the system APT database.
                notify("Refreshing repository metadata in the user cache…", 12)
                lists = stage / "lists"
                (lists / "partial").mkdir(parents=True)
                env = _apt_config(stage, lists)
                await _command([_APT, "update"], label="Private APT metadata refresh",
                               cwd=downloads, env=env, timeout=300)
                await download(lists)
            packages = sorted(downloads.glob("*.deb"))
            if not packages:
                raise RuntimeError("APT did not download any packages.")
            for index, package in enumerate(packages, 1):
                notify(f"Extracting renderer packages {index}/{len(packages)}…", 45 + int(35 * index / len(packages)))
                await _command([_DPKG, "--extract", package, extracted],
                               label="Private package extraction", cwd=downloads)
            paths = _local_paths(extracted)
            if paths is None:
                raise RuntimeError("Downloaded packages did not contain the required renderer executables.")
            notify("Checking the private renderer libraries…", 90)
            for executable in (paths.server, paths.wm, paths.bus):
                local_env = paths.environment() if Path(executable).is_relative_to(extracted) else None
                output = await _command([_LDD, executable], label="Renderer library check",
                                        cwd=downloads, env=local_env, keep_output=True)
                missing = [line.strip().split()[0] for line in output.splitlines() if "=> not found" in line]
                if missing:
                    raise RuntimeError("Private renderer is missing shared libraries: " + ", ".join(missing))
            # Publish atomically. An incomplete extraction is never used.
            # Keep older installations intact if they lack D-Bus. Upgrade
            # into a separate directory, never overwrite a running renderer.
            destination = base / ("root-v2" if (base / "root").exists() else "root")
            if destination.exists():
                raise RuntimeError("An incomplete private renderer directory already exists; see Logs.")
            extracted.rename(destination)
            notify("Private renderer dependencies installed for your user.", 100)
            return _local_paths(destination)
    finally:
        lock.close()
