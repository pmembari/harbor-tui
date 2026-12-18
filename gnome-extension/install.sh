#!/bin/sh
# Compatibility wrapper: keep installation logic in the supported Python CLI.
set -eu
exec tui-platform dock install "$@"
