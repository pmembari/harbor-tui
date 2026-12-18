#!/bin/sh
# Install a pinned prebuilt Croft binary as the current user, without cargo,
# pip, a new runtime dependency, or piping remote code to a shell.
set -eu

version=${CROFT_VERSION:-0.2.258}
case "$version" in
    ""|*[!0-9.]*)
        echo "CROFT_VERSION must be a dotted numeric release version" >&2
        exit 2 ;;
esac
case "$(uname -s)" in
    Linux) target=unknown-linux-musl ;;
    Darwin) target=apple-darwin ;;
    *) echo "Croft prebuilt install requires Linux or macOS" >&2; exit 2 ;;
esac
case "$(uname -m)" in
    x86_64|amd64) arch=x86_64 ;;
    aarch64|arm64) arch=aarch64 ;;
    *) echo "Unsupported Croft CPU architecture" >&2; exit 2 ;;
esac
for cmd in curl tar awk; do
    command -v "$cmd" >/dev/null 2>&1 || {
        echo "Missing required archive utility: $cmd" >&2
        exit 1
    }
done
if command -v sha256sum >/dev/null 2>&1; then
    hashcmd=sha256sum
elif command -v shasum >/dev/null 2>&1; then
    hashcmd="shasum -a 256"
else
    echo "Missing SHA256 verification utility" >&2
    exit 1
fi

filename="croft-$arch-$target.tar.gz"
base="https://github.com/vitali87/croft/releases/download/v$version"
install_dir=${CROFT_INSTALL_DIR:-"$HOME/.local/bin"}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT HUP INT TERM
curl -fsSLo "$work/$filename" "$base/$filename"
curl -fsSLo "$work/SHA256SUMS" "$base/SHA256SUMS"
digest=$(awk -v name="$filename" '$2 == name || $2 == "*"name {print $1; exit}' "$work/SHA256SUMS")
if [ -z "$digest" ]; then
    echo "Croft archive missing from upstream SHA256SUMS; refusing install." >&2
    exit 1
fi
printf '%s  %s\n' "$digest" "$work/$filename" | $hashcmd -c -
tar -xzf "$work/$filename" -C "$work" "croft-$arch-$target/croft"
mkdir -p "$install_dir"
install -m 755 "$work/croft-$arch-$target/croft" "$install_dir/croft"
"$install_dir/croft" --version
echo "Croft installed: $install_dir/croft"
