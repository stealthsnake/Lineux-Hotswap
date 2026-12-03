#!/usr/bin/env bash
# Lineux Hotswap - install the BTC Klipper module.
#
# Links Klipper/extras/btc.py and btc_tool.py into klippy/extras/ so Klipper
# loads them. Because they are symlinks into this repo, updating the repo
# (git pull, or Moonraker's update manager) updates the module.
#
# Usage:
#   bash install.sh                 install (default Klipper path: ~/klipper)
#   bash install.sh -k /path/klipper
#   bash install.sh -r              also restart the Klipper service
#   bash install.sh -u              uninstall (remove the links)
#
# Run it as the same user that owns the Klipper directory.

set -eu

KLIPPER_DIR="${KLIPPER_DIR:-$HOME/klipper}"
RESTART=0
UNINSTALL=0
FILES="btc.py btc_tool.py"

while getopts "k:ru" opt; do
    case "$opt" in
        k) KLIPPER_DIR="$OPTARG" ;;
        r) RESTART=1 ;;
        u) UNINSTALL=1 ;;
        *) echo "Usage: bash install.sh [-k klipper_dir] [-r] [-u]" >&2; exit 1 ;;
    esac
done

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_DIR="$REPO_DIR/Klipper/extras"
EXTRAS_DIR="$KLIPPER_DIR/klippy/extras"
EXCLUDE_FILE="$KLIPPER_DIR/.git/info/exclude"

if [ ! -d "$EXTRAS_DIR" ]; then
    echo "Klipper extras directory not found: $EXTRAS_DIR" >&2
    echo "Pass the Klipper location with -k /path/to/klipper" >&2
    exit 1
fi

if [ "$UNINSTALL" -eq 1 ]; then
    for f in $FILES; do
        if [ -L "$EXTRAS_DIR/$f" ]; then
            rm "$EXTRAS_DIR/$f"
            echo "Removed $EXTRAS_DIR/$f"
        elif [ -e "$EXTRAS_DIR/$f" ]; then
            echo "Skipped $EXTRAS_DIR/$f (not a symlink, not created by this script)" >&2
        fi
        if [ -f "$EXCLUDE_FILE" ]; then
            grep -vxF "klippy/extras/$f" "$EXCLUDE_FILE" > "$EXCLUDE_FILE.tmp" || true
            mv "$EXCLUDE_FILE.tmp" "$EXCLUDE_FILE"
        fi
    done
else
    for f in $FILES; do
        if [ ! -f "$SRC_DIR/$f" ]; then
            echo "Missing $SRC_DIR/$f" >&2
            exit 1
        fi
        if [ -e "$EXTRAS_DIR/$f" ] && [ ! -L "$EXTRAS_DIR/$f" ]; then
            echo "$EXTRAS_DIR/$f exists and is not a symlink; not overwriting it." >&2
            echo "Move it away first if you want to use the version from this repo." >&2
            exit 1
        fi
    done
    for f in $FILES; do
        ln -sfn "$SRC_DIR/$f" "$EXTRAS_DIR/$f"
        echo "Linked $EXTRAS_DIR/$f -> $SRC_DIR/$f"
        # Keep "git status" in the Klipper repo clean so Klipper does not
        # report a dirty tree.
        if [ -d "$KLIPPER_DIR/.git" ]; then
            mkdir -p "$(dirname "$EXCLUDE_FILE")"
            touch "$EXCLUDE_FILE"
            grep -qxF "klippy/extras/$f" "$EXCLUDE_FILE" \
                || echo "klippy/extras/$f" >> "$EXCLUDE_FILE"
        fi
    done
fi

if [ "$RESTART" -eq 1 ]; then
    sudo systemctl restart klipper
    echo "Klipper restarted."
else
    echo "Restart Klipper (FIRMWARE_RESTART or: sudo systemctl restart klipper) to load the changes."
fi
