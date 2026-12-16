#!/bin/sh
# daily.sh — delete expired installations and publish the aggregated statistics.
#
# Cron (once a day):  17 3 * * *  /path/to/openbridge-www/telemetry/daily.sh /path/to/openbridgeserver-ops
#
# The second repository must be a clone whose origin this user may push to
# (deploy key with write access, see README.md).

set -eu

OPS_DIR="${1:?usage: daily.sh <openbridgeserver-ops checkout>}"
CONTAINER="${TELEMETRY_CONTAINER:-telemetry}"

# Deletion first and on its own: a failing push must not extend the retention.
STATS=$(docker exec "$CONTAINER" python -m app.daily)
DATE=$(printf '%s\n' "$STATS" | sed -n 's/^  "date": "\([0-9-]*\)",$/\1/p')
[ -n "$DATE" ] || { echo "✗ no date in the statistics" >&2; exit 1; }

cd "$OPS_DIR"
git pull --quiet --rebase origin main
mkdir -p stats
printf '%s\n' "$STATS" > stats/latest.json
cp stats/latest.json "stats/${DATE}.json"
git add stats/latest.json "stats/${DATE}.json"
if git diff --cached --quiet; then
    echo "✓ statistics for ${DATE} already published"
    exit 0
fi
git commit --quiet -m "chore(stats): telemetry statistics ${DATE}"
git push --quiet origin HEAD:main
echo "✓ published statistics for ${DATE}"
