"""Daily job: delete what is past its retention, print the aggregated statistics as JSON.

    python -m app.daily

Only counts leave the database. A value reported by fewer than ``MIN_GROUP``
installations is added to ``other``, so no small group can be singled out.
The same goes for a value OBS does not report (see ``app.labels``).
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

from app.labels import OTHER, label
from app.store import DAY, Store

MIN_GROUP = 5
BASIC_FIELDS = ("version", "channel", "platform", "arch", "os_id", "python")
FEATURE_FIELDS = ("datapoints_bucket", "history_backend", "logic_graphs_bucket")


def _counts(field: str, values: Iterable[str]) -> dict[str, int]:
    result: Counter[str] = Counter()
    for value, count in Counter(label(field, value) for value in values).items():
        result[value if count >= MIN_GROUP else OTHER] += count
    return dict(sorted(result.items(), key=lambda item: (item[0] == OTHER, -item[1], item[0])))


def aggregate(rows: list[Mapping[str, Any]], now: int) -> dict[str, Any]:
    features = [json.loads(row["features_json"]) for row in rows if row["features_json"]]
    return {
        "date": datetime.fromtimestamp(now, UTC).date().isoformat(),
        "total": len(rows),
        "active_7d": sum(row["last_seen"] >= now - 7 * DAY for row in rows),
        "active_30d": sum(row["last_seen"] >= now - 30 * DAY for row in rows),
        **{field: _counts(field, (row[field] for row in rows)) for field in BASIC_FIELDS},
        "features": {
            "total": len(features),
            "adapters": _counts("adapters", (adapter for entry in features for adapter in entry["adapters"])),
            **{field: _counts(field, (entry[field] for entry in features)) for field in FEATURE_FIELDS},
        },
    }


def main() -> None:
    now = int(time.time())
    store = Store(os.environ.get("TELEMETRY_DB", "/data/telemetry.db"))
    try:
        print(f"deleted {store.purge(now)} expired installations", file=sys.stderr)
        print(json.dumps(aggregate(store.all(), now), indent=2))
    finally:
        store.close()


if __name__ == "__main__":
    main()
