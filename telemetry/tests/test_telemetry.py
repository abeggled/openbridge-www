"""Telemetry endpoint, retention and aggregation."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import daily, labels, store
from app.main import app
from app.store import DAY, HOUR, RETENTION_DAYS, Store, TooManyRequests

NOW = 1_800_000_000
FEATURES = {"adapters": ["knx", "mqtt"], "datapoints_bucket": "<1k", "history_backend": "sqlite", "logic_graphs_bucket": "0"}


def ping(**changes):
    return {
        "schema": 1,
        "installation_id": str(uuid.uuid4()),
        "version": "2026.12.0",
        "channel": "stable",
        "platform": "docker",
        "arch": "x86_64",
        "os_id": "debian",
        "python": "3.14",
        **changes,
    }


@pytest.fixture
def db(tmp_path):
    result = Store(tmp_path / "telemetry.db")
    yield result
    result.close()


def stored(client):
    """What the API wrote, read through a connection of this thread."""
    reader = Store(client.db_path)
    try:
        return [row["installation_id"] for row in reader.all()]
    finally:
        reader.close()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEMETRY_DB", str(tmp_path / "api.db"))
    with TestClient(app) as result:
        result.db_path = tmp_path / "api.db"
        yield result


def test_ping_and_delete(client):
    payload = ping(features=FEATURES)
    assert client.post("/v1/ping", json=payload).status_code == 204
    assert stored(client) == [payload["installation_id"]]
    limited = client.post("/v1/ping", json=payload)
    assert (limited.status_code, limited.headers["retry-after"]) == (429, "3600")
    for _ in range(2):  # unknown the second time
        assert client.delete(f"/v1/installations/{payload['installation_id']}").status_code == 204
    assert stored(client) == []
    assert client.get("/healthz").json() == {"status": "ok"}


@pytest.mark.parametrize(
    "changes",
    [
        {"schema": 2},
        {"hostname": "my-home"},
        {"installation_id": "aa:bb:cc:dd:ee:ff"},
        {"version": "x" * 65},
        {"platform": "toaster"},
        {"features": {**FEATURES, "names": ["kitchen"]}},
        {"features": {**FEATURES, "adapters": ["My Adapter"]}},
    ],
)
def test_anything_outside_the_schema_is_refused(client, changes):
    response = client.post("/v1/ping", json=ping(**changes))
    assert response.status_code == 422
    assert stored(client) == []


@pytest.mark.parametrize(("body", "status"), [(b"no json", 422), (b"[" * 4000, 422), (b"\xff", 422), (b" " * 5000, 413)])
def test_broken_bodies(client, body, status):
    assert client.post("/v1/ping", content=body).status_code == status


def test_only_the_latest_state_is_kept(db):
    payload = ping(features=FEATURES)
    db.ping(payload, NOW)
    with pytest.raises(TooManyRequests):
        db.ping(payload, NOW + HOUR - 1)
    db.ping({**payload, "version": "2027.1.0"}, NOW + HOUR)
    (row,) = db.all()
    assert (row["first_seen"], row["last_seen"], row["version"]) == (NOW, NOW + HOUR, "2027.1.0")
    assert set(row.keys()) == {
        "installation_id", "first_seen", "last_seen", "version", "channel", "platform", "arch", "os_id", "python", "features_json",
    }  # fmt: skip


def test_withdrawn_feature_consent_is_not_rate_limited(db):
    payload = ping()
    db.ping({**payload, "features": FEATURES}, NOW)
    db.ping(payload, NOW + 1)
    assert db.all()[0]["features_json"] is None
    with pytest.raises(TooManyRequests):
        db.ping(payload, NOW + 2)


def test_new_installations_are_capped_per_hour(db, monkeypatch):
    monkeypatch.setattr(store, "MAX_NEW_PER_HOUR", 2)
    known = ping()
    db.ping(known, NOW)
    db.ping(ping(), NOW)
    with pytest.raises(TooManyRequests):
        db.ping(ping(), NOW + 1)
    db.ping(known, NOW + HOUR)
    db.ping(ping(), NOW + HOUR)


def test_retention(db):
    old, fresh = ping(), ping()
    db.ping(old, NOW - RETENTION_DAYS * DAY - 1)
    db.ping(fresh, NOW - RETENTION_DAYS * DAY)
    assert db.purge(NOW) == 1
    assert [row["installation_id"] for row in db.all()] == [fresh["installation_id"]]


def test_small_groups_disappear_into_other(db):
    for number in range(12):
        features = {**FEATURES, "adapters": ["knx"] + (["snmp"] if number < 4 else [])}
        payload = ping(os_id="debian" if number < 5 else ("ubuntu" if number < 10 else "gentoo"), features=features)
        db.ping(payload, NOW - number * 5 * DAY)
    db.ping(ping(arch="riscv64"), NOW)

    stats = daily.aggregate(db.all(), NOW)
    assert (stats["total"], stats["active_7d"], stats["active_30d"]) == (13, 3, 8)
    assert stats["os_id"] == {"debian": 6, "ubuntu": 5, "other": 2}
    assert stats["arch"] == {"x86_64": 12, "other": 1}
    assert stats["features"]["total"] == 12
    assert stats["features"]["adapters"] == {"knx": 12, "other": 4}
    assert "gentoo" not in json.dumps(stats) and "riscv64" not in json.dumps(stats)
    assert all(row["installation_id"] not in json.dumps(stats) for row in db.all())


@pytest.mark.parametrize(
    ("field", "text"),
    [
        ("version", "visit.scam-example.invalid"),
        ("version", "cea343f5-bff9-4b84-b9d5-497d5c1140da"),  # the Ops publisher refuses an export with a UUID
        ("arch", "visit.scam-example.invalid"),
        ("os_id", "visit.scam-example.invalid"),
    ],
)
def test_forged_pings_cannot_publish_chosen_text(client, field, text):
    for _ in range(daily.MIN_GROUP):
        assert client.post("/v1/ping", json=ping(**{field: text})).status_code == 204
    reader = Store(client.db_path)
    try:
        stats = daily.aggregate(reader.all(), NOW)
    finally:
        reader.close()
    assert stats[field] == {"other": daily.MIN_GROUP}
    assert text not in json.dumps(stats)


def test_forged_adapter_names_are_not_published(db):
    for _ in range(daily.MIN_GROUP):
        db.ping(ping(features={**FEATURES, "adapters": ["knx", "visit_scam_example"]}), NOW)
    assert daily.aggregate(db.all(), NOW)["features"]["adapters"] == {"knx": 5, "other": 5}


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026.12.0", "2026.12.0"),
        ("2026.12.0-rc1", "2026.12.0-RC1"),
        ("nightly-20261225", "nightly-20261225"),
        ("nightly-20261225-0badbee", "nightly-20261225"),
        ("dev-version", "dev-version"),
        ("nightly-20261340", "other"),
        ("2026.13.0", "other"),
        ("2026.12.0-beta", "other"),
        ("2026.12.0-RC1-text", "other"),
    ],
)
def test_version_labels(value, expected):
    assert labels.label("version", value) == expected


def test_empty_database(db):
    stats = daily.aggregate(db.all(), NOW)
    assert stats["total"] == 0
    assert stats["version"] == {}


def test_daily_collects_statistics_after_purging_expired_installations(tmp_path):
    database = tmp_path / "telemetry.db"
    seeded = Store(database)
    seeded.ping(ping(), 1)  # 1970: expired
    seeded.close()

    result = subprocess.run(
        [sys.executable, "-m", "app.daily"],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "TELEMETRY_DB": str(database)},
        check=True,
        capture_output=True,
        text=True,
    )

    assert json.loads(result.stdout)["total"] == 0
    assert "deleted 1 expired installations" in result.stderr


def test_daily_wrapper_delegates_to_the_ops_publisher(tmp_path):
    wrapper = Path(__file__).resolve().parents[1] / "daily.sh"
    ops = tmp_path / "ops checkout"
    ops.mkdir()

    missing = subprocess.run([str(wrapper), str(ops)], capture_output=True, text=True)
    assert missing.returncode == 1
    assert "Update the openbridgeserver-ops checkout" in missing.stderr

    publisher = ops / "scripts" / "publish_stats.py"
    publisher.parent.mkdir()
    publisher.write_text(
        "import os\nprint(os.environ['TELEMETRY_CONTAINER'])\nraise SystemExit(7)\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        [str(wrapper), str(ops)],
        env={**os.environ, "TELEMETRY_CONTAINER": "obs-telemetry-test"},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 7
    assert result.stdout.strip() == "obs-telemetry-test"
