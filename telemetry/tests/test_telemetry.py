"""Telemetry endpoint, retention and aggregation."""

from __future__ import annotations

import json
import os
import subprocess
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import daily, store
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


def test_empty_database(db):
    stats = daily.aggregate(db.all(), NOW)
    assert stats["total"] == 0
    assert stats["version"] == {}


def test_daily_publishes_into_the_ops_repository(tmp_path):
    """daily.sh against a local bare repository; `docker exec` is replaced by the plain command."""
    root = Path(__file__).resolve().parents[1]
    database = tmp_path / "telemetry.db"
    seeded = Store(database)
    seeded.ping(ping(), 1)  # 1970: expired
    seeded.close()

    stub = tmp_path / "bin"
    stub.mkdir()
    (stub / "docker").write_text(f'#!/bin/sh\nshift 2\ncd "{root}" && exec "$@"\n')
    (stub / "docker").chmod(0o755)
    env = {
        "PATH": f"{stub}:{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "TELEMETRY_DB": str(database),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        **{f"GIT_{role}_{key}": value for role in ("AUTHOR", "COMMITTER") for key, value in (("NAME", "t"), ("EMAIL", "t@example.org"))},
    }

    def run(*command, cwd=tmp_path):
        return subprocess.run(command, cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout

    run("git", "init", "-q", "--bare", "-b", "main", "origin.git")
    run("git", "clone", "-q", "origin.git", "ops")
    run("git", "checkout", "-q", "-B", "main", cwd=tmp_path / "ops")
    run("git", "commit", "-q", "--allow-empty", "-m", "init", cwd=tmp_path / "ops")
    run("git", "push", "-q", "origin", "main", cwd=tmp_path / "ops")

    assert "published" in run(str(root / "daily.sh"), str(tmp_path / "ops"))
    assert "already published" in run(str(root / "daily.sh"), str(tmp_path / "ops"))

    files = run("git", "ls-tree", "-r", "--name-only", "main", cwd=tmp_path / "origin.git").split()
    latest = json.loads(run("git", "show", "main:stats/latest.json", cwd=tmp_path / "origin.git"))
    assert files == [f"stats/{latest['date']}.json", "stats/latest.json"]
    assert latest["total"] == 0
