#!/usr/bin/env bash
set -euo pipefail

PRIVATE_REPO="${PRIVATE_REPO:-$HOME/MyDicts}"
AUTO_PUSH=false

for arg in "$@"; do
  case "$arg" in
    --push) AUTO_PUSH=true ;;
    *) echo "Usage: $0 [--push]" >&2; exit 2 ;;
  esac
done

if [ ! -d "$PRIVATE_REPO/.git" ]; then
  echo "[error] Private repo not found: $PRIVATE_REPO" >&2
  exit 1
fi

if git -C "$PRIVATE_REPO" rev-parse --abbrev-ref --symbolic-full-name '@{u}' >/dev/null 2>&1; then
  echo "[git] Pulling $PRIVATE_REPO ..."
  git -C "$PRIVATE_REPO" pull --ff-only
fi

SQUIRREL=""
for app in "/Library/Input Methods/Squirrel.app" "$HOME/Library/Input Methods/Squirrel.app"; do
  if [ -x "$app/Contents/MacOS/Squirrel" ]; then
    SQUIRREL="$app/Contents/MacOS/Squirrel"
    break
  fi
done

if [ -z "$SQUIRREL" ]; then
  echo "[error] Squirrel.app not found." >&2
  exit 1
fi

echo "[sync] Running Squirrel --sync ..."
/usr/bin/arch -arm64 "$SQUIRREL" --sync
sleep 2

echo "[git] Status of $PRIVATE_REPO:"
git -C "$PRIVATE_REPO" status --short

if [ "$AUTO_PUSH" = true ]; then
  git -C "$PRIVATE_REPO" add dicts/ sync/
  if git -C "$PRIVATE_REPO" diff --cached --quiet; then
    echo "[git] No dict/sync changes to commit."
  else
    git -C "$PRIVATE_REPO" commit -m "sync(macbook): update user dicts"
    git -C "$PRIVATE_REPO" push
  fi
fi
