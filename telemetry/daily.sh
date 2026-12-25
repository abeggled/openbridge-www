#!/bin/sh
# Compatibility entry point for existing cron jobs. The Ops publisher owns validation and Git.

set -eu

OPS_DIR="${1:?usage: daily.sh <openbridgeserver-ops checkout>}"
PUBLISHER="$OPS_DIR/scripts/publish_stats.py"

if [ ! -f "$PUBLISHER" ]; then
    printf '%s\n' "Missing $PUBLISHER. Update the openbridgeserver-ops checkout first." >&2
    exit 1
fi

exec python3 "$PUBLISHER"
