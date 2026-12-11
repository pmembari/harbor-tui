"""Unified Platform TUI entrypoint. Harbor command stays backward compatible."""
from __future__ import annotations

import argparse
import json
import os
import sys
import shutil
import subprocess

from harbor_tui.__about__ import __version__

from .aws import Cloud, CloudError, check_endpoint, printable


def build_parser():
    p = argparse.ArgumentParser(description="Platform TUI - Harbor and AWS/S3 terminal workspaces")
    p.add_argument("--graphics", action="store_true", help="Prepare a graphics-capable terminal before opening the TUI")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--registry", default=os.environ.get("HARBOR_REGISTRY", ""),
                   help="Harbor HTTPS host (required only for Harbor)")
    p.add_argument("--profile", default=os.environ.get("AWS_PROFILE", ""),
                   help="AWS shared-config profile; blank uses default credential chain")
    p.add_argument("--region", default=os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION", ""),
                   help="AWS region (or AWS_DEFAULT_REGION)")
    p.add_argument("--endpoint-url", default=os.environ.get("S3_ENDPOINT_URL") or os.environ.get("SERVICE_URL", ""),
                   help="Optional HTTPS S3-compatible endpoint, e.g. MinIO or Ceph")
    p.add_argument("--output", choices=("json", "table"), default="json")
    p.add_argument("workspace", nargs="?", choices=("harbor", "aws"),
                   help="Directly open Harbor or AWS workspace; omit to show a selection menu")
    return p


def open_aws(profile, region, endpoint):
    from .app import AwsLogin, AwsBrowser
    while True:
        login = AwsLogin(profile, region, endpoint)
        login.run()
        if login.cloud is None:
            return
        cloud = login.cloud
        profile, region, endpoint = cloud.profile or "", cloud.region or "", cloud.endpoint or ""
        if AwsBrowser(cloud).run() != "reconnect":
            return


def aws_command(cloud, arguments):
    if not arguments:
        from .app import AwsBrowser
        AwsBrowser(cloud).run()
        return 0
    command = arguments[0]
    if command in ("identity", "whoami") and len(arguments) == 1:
        return cloud.identity()
    if command == "s3" and len(arguments) >= 2:
        action = arguments[1]
        if action == "buckets" and len(arguments) == 2:
            return cloud.buckets()
        if action == "ls" and len(arguments) in (3, 4):
            return cloud.objects(arguments[2], arguments[3] if len(arguments) == 4 else "")
        if action == "inspect" and len(arguments) == 4:
            return cloud.object_details(arguments[2], arguments[3])
        if action == "inspect-prefix" and len(arguments) in (3, 4):
            return cloud.inspect_prefix(arguments[2], arguments[3] if len(arguments) == 4 else "")
        if action == "upload" and len(arguments) == 6 and arguments[-1] == "--yes":
            return cloud.upload(arguments[2], arguments[3], arguments[4])
        if action == "download" and len(arguments) == 5:
            return cloud.download(arguments[2], arguments[3], arguments[4])
        if action == "copy" and len(arguments) == 7 and arguments[-1] == "--yes":
            return cloud.copy_object_safe(*arguments[2:6])
        if action == "versions" and len(arguments) == 4:
            return cloud.versions(arguments[2], arguments[3])
    if command == "ec2" and len(arguments) == 2 and arguments[1] == "instances":
        return cloud.instances()
    raise ValueError("Unsupported AWS command. Use: identity | s3 buckets | s3 ls BUCKET [PREFIX] | s3 inspect BUCKET KEY | s3 versions BUCKET KEY | s3 inspect-prefix BUCKET [PREFIX] | s3 upload BUCKET KEY FILE --yes | s3 download BUCKET KEY FILE | s3 copy SRC_BUCKET SRC_KEY DST_BUCKET DST_KEY --yes | ec2 instances")


def prepare_graphics(argv, required=False):
    """Choose the terminal before login; never spawn windows from previews."""
    if os.environ.get("PLATFORM_TUI_TERMINAL_READY") or not sys.stdin.isatty() or not sys.stdout.isatty():
        return None
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return None
    from .app import native_backend, TGPImage
    if native_backend() != "classic":
        return None
    if TGPImage is None:
        if required:
            print('Graphics dependencies missing: pip install -e ".[graphics]"', file=sys.stderr)
        return None
    kitty = shutil.which("kitty")
    if not kitty and required:
        apt, sudo = shutil.which("apt"), shutil.which("sudo")
        if apt and sudo:
            print("Graphics mode requires Kitty. Authorize installation when prompted.")
            if subprocess.run([sudo, apt, "install", "kitty"], check=False).returncode == 0:
                kitty = shutil.which("kitty")
    if not kitty:
        return None
    env = dict(os.environ, PLATFORM_TUI_TERMINAL_READY="1")
    return subprocess.run([kitty, sys.executable, "-m", "platform_tui.cli", *argv], env=env, check=False).returncode


def main(argv=None):
    parser = build_parser()
    args, remainder = parser.parse_known_args(argv)
    if args.workspace is None and remainder:
        parser.error("Choose 'aws' or 'harbor' before command arguments")
    try:
        check_endpoint(args.endpoint_url)
        if not remainder and args.workspace in (None, "aws"):
            status = prepare_graphics(list(sys.argv[1:] if argv is None else argv), args.graphics)
            if status is not None:
                return status
        if args.workspace == "aws":
            if not remainder:
                open_aws(args.profile, args.region, args.endpoint_url)
                return 0
            cloud = Cloud(args.profile, args.region, args.endpoint_url)
            result = aws_command(cloud, remainder)
        elif args.workspace == "harbor":
            if not args.registry:
                parser.error("--registry is required for Harbor workspace")
            from harbor_tui.cli import main as harbor_main
            # Harbor handles its own scriptable flags/arguments and credentials.
            return harbor_main(["--registry", args.registry, *remainder]) or 0
        else:
            from .app import WorkspaceMenu, AwsBrowser
            # Each selected workspace is a full-screen Textual app. Returning from
            # either app opens the menu again without retaining credentials.
            while True:
                menu = WorkspaceMenu(args.registry, args.profile, args.region, args.endpoint_url)
                menu.run()
                if not menu.choice:
                    return 0
                args.registry, args.profile = menu.registry, menu.profile
                args.region, args.endpoint_url = menu.region, menu.endpoint
                if menu.choice == "harbor":
                    from harbor_tui.cli import main as harbor_main
                    harbor_main(["--registry", args.registry])
                else:
                    open_aws(args.profile, args.region, args.endpoint_url)
            # unreachable
        if isinstance(result, int):
            return result
        if args.output == "json":
            print(json.dumps(printable(result), indent=2, default=str))
        else:
            if isinstance(result, list):
                for row in result:
                    print("  ".join(str(v) for v in row.values()) if isinstance(row, dict) else str(row))
            else:
                print(json.dumps(printable(result), indent=2, default=str))
        return 0
    except (CloudError, ValueError, OSError) as exc:
        print("ERROR: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
