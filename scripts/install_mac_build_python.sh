#!/usr/bin/env bash
# Install the exact prebuilt Python/Tcl/Tk into a new private directory.
set -euo pipefail
cd "$(dirname "$0")/.."
lock=build-runtime-lock.json
get() { python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["macos"][sys.argv[2]])' "$lock" "$1"; }
destination="${1:?provide a new private destination directory}"
test "$(uname -m)" = arm64
test ! -e "$destination"
mkdir -p "$destination"
archive="$destination/$(get archive)"
curl --fail --location --retry 3 --output "$archive" "$(get url)"
printf '%s  %s\n' "$(get sha256)" "$archive" | shasum -a 256 -c -
tar -xzf "$archive" -C "$destination"
test -x "$destination/python/bin/python3.12"
if [[ -n "${GITHUB_PATH:-}" ]]; then
  printf '%s\n' "$destination/python/bin" >> "$GITHUB_PATH"
fi
printf 'Pinned Python: %s/python/bin/python3.12\n' "$destination"
