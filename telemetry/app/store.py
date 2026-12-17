"""One row per installation: the latest ping, nothing else.

No ping history, no IP address, no user agent. A withdrawn consent or 90 days
without a ping remove the row; ``secure_delete`` overwrites it on disk.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

HOUR = 3600
DAY = 24 * HOUR
RETENTION_DAYS = 90
# One ping per installation and hour; the client sends one a day.
PING_INTERVAL_SECONDS = HOUR
# Without IP addresses there is no limit per sender. This bounds what invented
# installation IDs can add to the database.
MAX_NEW_PER_HOUR = 500

_SCHEMA = """
CREATE TABLE IF NOT EXISTS installations (
    installation_id TEXT PRIMARY KEY,
    first_seen      INTEGER NOT NULL,
    last_seen       INTEGER NOT NULL,
    version         TEXT NOT NULL,
    channel         TEXT NOT NULL,
    platform        TEXT NOT NULL,
    arch            TEXT NOT NULL,
    os_id           TEXT NOT NULL,
    python          TEXT NOT NULL,
    features_json   TEXT
);
CREATE INDEX IF NOT EXISTS idx_installations_first_seen ON installations(first_seen);
CREATE INDEX IF NOT EXISTS idx_installations_last_seen ON installations(last_seen);
"""


class TooManyRequests(Exception):
    pass


class Store:
    def __init__(self, path: str | Path) -> None:
        self._db = sqlite3.connect(path, timeout=5, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA secure_delete = ON")
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        self._db.close()

    def ping(self, payload: dict[str, Any], now: int) -> None:
        """Create or replace the installation's row. Raises ``TooManyRequests``."""
        features = payload.get("features")
        self._db.execute("BEGIN IMMEDIATE")
        try:
            row = self._db.execute(
                "SELECT last_seen, features_json FROM installations WHERE installation_id = ?", (payload["installation_id"],)
            ).fetchone()
            if row is None:
                recent = self._db.execute("SELECT COUNT(*) FROM installations WHERE first_seen > ?", (now - HOUR,)).fetchone()[0]
                if recent >= MAX_NEW_PER_HOUR:
                    raise TooManyRequests
            # Withdrawing the second consent takes effect at once, limit or not.
            elif now - row["last_seen"] < PING_INTERVAL_SECONDS and not (row["features_json"] and features is None):
                raise TooManyRequests
            self._db.execute(
                """INSERT INTO installations
                       (installation_id, first_seen, last_seen, version, channel, platform, arch, os_id, python, features_json)
                   VALUES (:installation_id, :now, :now, :version, :channel, :platform, :arch, :os_id, :python, :features_json)
                   ON CONFLICT(installation_id) DO UPDATE SET
                       last_seen = excluded.last_seen, version = excluded.version, channel = excluded.channel,
                       platform = excluded.platform, arch = excluded.arch, os_id = excluded.os_id,
                       python = excluded.python, features_json = excluded.features_json""",
                {**payload, "now": now, "features_json": None if features is None else json.dumps(features)},
            )
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        self._db.execute("COMMIT")

    def forget(self, installation_id: str) -> None:
        self._db.execute("DELETE FROM installations WHERE installation_id = ?", (installation_id,))

    def purge(self, now: int) -> int:
        return self._db.execute("DELETE FROM installations WHERE last_seen < ?", (now - RETENTION_DAYS * DAY,)).rowcount

    def all(self) -> list[sqlite3.Row]:
        return self._db.execute("SELECT * FROM installations").fetchall()
