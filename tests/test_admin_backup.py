"""admin.backup (hmkit contract/spec.md §8, contract 2.0; HMC#145 step 2).

HMC's own token (`sub: "hmc"`) may take a snapshot, and nobody else (HMC#557): an admin's own
token is refused. The snapshot is the index-only export, written
aside and renamed before the 201, and named so that a same-second second one
is listed, pruned and fetchable (hmkit blocks/backup.md).
"""
from __future__ import annotations

import importlib
import io
import json
import os
import tarfile
import time

import pytest
from fastapi.testclient import TestClient

from app import accounts, db, snapshots
from tests import hmc

URL = "/api/admin/hmc/backup"
JSON = {"Content-Type": "application/json"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    """The app on its own database, with two people on it (`hmadmin`, `alice`)."""
    monkeypatch.setenv("HMTRIP_DB", str(tmp_path / "g.sqlite"))
    monkeypatch.setenv("HMTRIP_STORAGE", str(tmp_path / "store"))
    monkeypatch.setenv("HMTRIP_LLM", "")
    monkeypatch.setenv("HMTRIP_MAINTENANCE", "0")
    from app import web
    importlib.reload(web)
    con = db.connect(tmp_path / "g.sqlite")
    try:
        accounts.for_person(con, "hmadmin", "admin")
        accounts.for_person(con, "alice", "admin")
    finally:
        con.close()
    return web, TestClient(web.app, base_url="https://testserver"), tmp_path


def _gov(monkeypatch=None) -> dict:
    return {"Authorization": "Bearer " + hmc.token("hmc", None)}


def _auth(monkeypatch=None) -> dict:
    return {"Authorization": "Bearer " + hmc.token("alice", "admin")}


def _manifest(blob: bytes) -> dict:
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
        return json.load(tar.extractfile("manifest.json"))


def test_the_document_declares_backup_and_storage(client):  # noqa: F811
    _web, c, _tmp = client
    doc = c.get("/.well-known/hm-app.json").json()
    assert doc["admin"]["backup"] == "api/admin/hmc/backup"
    assert doc["storage"] == {"data": "/data", "snapshots": "/data/backups"}


def test_anonymous_is_refused(client):  # noqa: F811
    _web, c, _tmp = client
    assert c.get(URL).status_code == 401
    assert c.post(URL, json={}).status_code == 401


def test_the_governor_snapshots(client, monkeypatch):
    _web, c, tmp = client
    gov = _gov(monkeypatch)
    r = c.get(URL, headers=gov)
    assert r.status_code == 200 and r.json() == {"keep": 3, "snapshots": []}
    assert c.post(URL, headers={**gov, "Content-Type": "text/plain"}, content=b"{}").status_code == 415
    r = c.post(URL, headers=gov, json={})
    assert r.status_code == 201
    snap = r.json()
    assert snap["trigger"] == "hmc" and snap["bytes"] > 0
    assert snapshots.NAME_RE.match(snap["id"])
    # Beside the database, and nothing half-written left behind.
    assert sorted(os.listdir(tmp / "backups")) == [snap["id"]]
    assert c.get(URL, headers=gov).json()["snapshots"] == [snap]
    r = c.get(f"{URL}/{snap['id']}", headers=gov)
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/octet-stream"
    assert "attachment" in r.headers["content-disposition"]
    man = _manifest(r.content)
    assert man["app"] == "hmtrip" and man["trigger"] == "hmc" and man["media"] is False
    assert man["counts"]["users"] >= 2


def test_an_admin_is_refused(client, monkeypatch):  # noqa: F811
    _web, c, _tmp = client
    assert c.post(URL, headers=_auth(monkeypatch), json={}).status_code == 403
    assert c.get(URL, headers=_auth(monkeypatch)).status_code == 403


def test_a_second_snapshot_while_one_runs_is_409(client, monkeypatch):  # noqa: F811
    _web, c, _tmp = client
    assert snapshots._running.acquire(blocking=False)
    try:
        assert c.post(URL, headers=_gov(monkeypatch), json={}).status_code == 409
    finally:
        snapshots._running.release()


def test_an_unknown_or_hostile_id_is_404(client, monkeypatch):  # noqa: F811
    _web, c, _tmp = client
    h = _gov(monkeypatch)
    assert c.get(f"{URL}/hmtrip-20260101-000000.tar.gz", headers=h).status_code == 404
    assert c.get(f"{URL}/..%2F..%2Fg.sqlite", headers=h).status_code == 404


def test_same_second_names_are_listed_and_a_freed_suffix_is_not_reused(client, monkeypatch):  # noqa: F811
    _web, _c, tmp = client
    monkeypatch.setenv("HMTRIP_BACKUP_KEEP", "2")
    monkeypatch.setattr(snapshots.time, "strftime", lambda *_a: "20261009-120000")
    ids = []
    for _ in range(3):
        ids.append(snapshots.create("cli", "9.9.9")["id"])
        time.sleep(0.01)                     # distinct mtimes
    assert ids == ["hmtrip-20261009-120000.tar.gz", "hmtrip-20261009-120000-2.tar.gz",
                   "hmtrip-20261009-120000-3.tar.gz"]
    # keep 2: the first went, the newest two are listed newest first.
    assert [s["id"] for s in snapshots.listing()] == ids[:0:-1]
    nxt = snapshots.create("cli", "9.9.9")["id"]
    assert nxt == "hmtrip-20261009-120000-4.tar.gz"
    assert [s["id"] for s in snapshots.listing()] == [nxt, ids[2]]


def test_a_migration_snapshot_is_outside_the_count(client, monkeypatch):  # noqa: F811
    _web, _c, tmp = client
    monkeypatch.setenv("HMTRIP_BACKUP_KEEP", "1")
    # A pending migration: the code knows one more schema than the database.
    monkeypatch.setattr(db, "SCHEMA_VERSION", db.SCHEMA_VERSION + 1)
    db.connect(tmp / "g.sqlite").close()
    got = snapshots.listing()
    assert [s["trigger"] for s in got] == ["migration"]
    for _ in range(2):
        time.sleep(0.01)
        snapshots.create("cli", "9.9.9")
    assert sorted(s["trigger"] for s in snapshots.listing()) == ["cli", "migration"]


def test_a_fresh_database_takes_no_migration_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv("HMTRIP_DB", str(tmp_path / "new.sqlite"))
    db.connect(tmp_path / "new.sqlite").close()
    assert snapshots.listing() == []


def test_the_cli(client, monkeypatch, capsys):  # noqa: F811
    _web, _c, _tmp = client
    assert snapshots.main(["snapshot"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["trigger"] == "cli" and snapshots.path_of(out["id"])
    assert snapshots.main([]) == 2
    monkeypatch.setenv("HMTRIP_DB", "/nonexistent/hmtrip.sqlite")
    assert snapshots.main(["snapshot"]) == 1


def test_a_snapshot_goes_back_through_the_import(client, tmp_path, monkeypatch):  # noqa: F811
    """The restore by hand: `portability.restore` takes the snapshot into a
    deployment that has nothing."""
    from app import portability
    _web, _c, tmp = client
    snap = snapshots.create("cli", "9.9.9")
    src = snapshots.path_of(snap["id"])
    before = portability.counts(str(tmp / "g.sqlite"))
    monkeypatch.setenv("HMTRIP_DB", str(tmp_path / "fresh" / "hmtrip.sqlite"))
    portability.restore(src, "9.9.9", existing_rows=0)
    after = portability.counts(str(tmp_path / "fresh" / "hmtrip.sqlite"))
    # `meta` gains the sync log's lift (contract §16): every other table arrives as it left.
    assert {k: v for k, v in after.items() if k != "meta"} == {k: v for k, v in before.items() if k != "meta"}
