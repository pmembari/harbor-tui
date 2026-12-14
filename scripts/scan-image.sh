#!/bin/sh
# Scan a local Docker image with Trivy without requiring a host installation.
# Never give the scanner access to the Docker daemon socket.
set -eu

if [ "$#" -ne 1 ] || [ -z "$1" ]; then
    echo "Usage: scan-image.sh IMAGE" >&2
    exit 2
fi
image="$1"
# One path-limited, documented false-positive (built-in VS Code markdown).
# Real findings at every severity remain failures. Trivy supports this exact
# package-path exception through its YAML ignorefile.
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ignore_file="$script_dir/../.trivyignore.yaml"
test -f "$ignore_file" || { echo "Missing audited Trivy false-positive configuration" >&2; exit 1; }

if command -v trivy >/dev/null 2>&1; then
    exec trivy image --ignorefile "$ignore_file" --scanners vuln --severity UNKNOWN,LOW,MEDIUM,HIGH,CRITICAL --exit-code 1 "$image"
fi

if ! command -v docker >/dev/null 2>&1; then
    echo "Neither Trivy nor Docker is installed; cannot perform the required vulnerability scan." >&2
    exit 1
fi

echo "Host Trivy not found: using the official Trivy scanner container."
workdir=$(mktemp -d)
trap 'rm -rf "$workdir"' EXIT HUP INT TERM
cache="${XDG_CACHE_HOME:-$HOME/.cache}/tui-platform/trivy"
mkdir -p "$cache"

# A Docker image archive avoids mounting the Docker daemon socket, which
# would otherwise grant the scanner substantial host-level access.
docker image inspect "$image" >/dev/null
docker save -o "$workdir/image.tar" "$image"
docker run --rm \
    -v "$workdir:/scan:ro" \
    -v "$cache:/root/.cache" \
    -v "$ignore_file:/trivyignore.yaml:ro" \
    aquasec/trivy:0.77.0 \
    image --input /scan/image.tar --ignorefile /trivyignore.yaml --scanners vuln \
    --severity UNKNOWN,LOW,MEDIUM,HIGH,CRITICAL --exit-code 1
