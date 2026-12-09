#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

PRIVATE_REPO="${PRIVATE_REPO:-$HOME/MyDicts}"
DEVICE_ID="${DEVICE_ID:-macbook}"
EXTRA_ARGS=()

if [ -d "$PRIVATE_REPO" ]; then
  EXTRA_ARGS+=(--private-repo "$PRIVATE_REPO" --configure-sync --device-id "$DEVICE_ID")
fi

/usr/bin/arch -arm64 python3 "$REPO_ROOT/scripts/assemble.py" \
  --deploy \
  --link-overlay \
  "${EXTRA_ARGS[@]}" \
  "$@"

for app in "/Library/Input Methods/Squirrel.app" "$HOME/Library/Input Methods/Squirrel.app"; do
  if [ -x "$app/Contents/MacOS/Squirrel" ]; then
    echo "[reload] Triggering Squirrel reload..."
    /usr/bin/arch -arm64 "$app/Contents/MacOS/Squirrel" --reload
    exit 0
  fi
done

echo "[warn] Squirrel.app not found. Please click 'Deploy' from the Squirrel menu manually." >&2
