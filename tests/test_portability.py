"""Back up, export, redeploy, import, carry on (hmtrip#74).

Restic answers "the disk died". This answers "I want this somewhere else", "I
want to try an upgrade" and "I want to leave" — and the third is what makes the
other two trustworthy.

The test that matters is the round trip, not the pieces: export from a
deployment with something in it, import into an empty one, and count the rows
on both sides. **A restore that has never been exercised is a claim.**
"""
import json
import io
import os
import sqlite3
import tarfile

import pytest

from app import portability
from tests import hmc


def _make_db(path, trips=2):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE trips (id INTEGER PRIMARY KEY, name TEXT)")
    for i in range(trips):
        con.execute("INSERT INTO trips (name) VALUES (?)", (f"trip {i}",))
    con.commit()
    con.close()


@pytest.fixture
def deployment(tmp_path, monkeypatch):
    """A deployment of our own, so the test never touches a real one."""
    data = tmp_path / "data"
    store = tmp_path / "storage"
    data.mkdir()
    store.mkdir()
    db = data / "hmtrip.sqlite"
    _make_db(str(db))
    (store / "a.pdf").write_bytes(b"%PDF-1.4 one")
    (store / "sub").mkdir()
    (store / "sub" / "b.pkpass").write_bytes(b"PK pass")
    monkeypatch.setenv("HMTRIP_DB", str(db))
    monkeypatch.setenv("HMTRIP_STORAGE", str(store))
    return {"db": db, "store": store, "tmp": tmp_path}


# ------------------------------------------------------------- the refusals

def test_a_newer_export_is_refused_and_names_both_versions():
    """A file from a later build can carry shapes this one has never heard of,
    and the failure is SILENT: rows import, fields vanish."""
    with pytest.raises(portability.Refused) as e:
        portability.check({"app": "hmtrip", "version": "9.9.9"}, "1.2.3", 0)
    assert "9.9.9" in str(e.value) and "1.2.3" in str(e.value)


def test_an_older_export_is_accepted():
    """Accepting one is the entire point."""
    portability.check({"app": "hmtrip", "version": "0.9.0"}, "1.2.3", 0)


def test_an_export_from_another_app_is_refused():
    with pytest.raises(portability.Refused) as e:
        portability.check({"app": "hmedia", "version": "1.0.0"}, "1.2.3", 0)
    assert "hmedia" in str(e.value)


def test_a_deployment_holding_trips_is_refused_unless_replacing_is_confirmed():
    """An import replaces, so the only question is whether the person asking
    knows that. Unconfirmed it is refused with the count in the message;
    confirmed it goes ahead. The default is the refusal, because a request
    that forgot the field must not empty a deployment."""
    with pytest.raises(portability.Refused) as e:
        portability.check({"app": "hmtrip", "version": "1.0.0"}, "1.2.3", 3)
    assert "3 trip" in str(e.value)
    portability.check({"app": "hmtrip", "version": "1.0.0"}, "1.2.3", 3,
                      confirmed=True)


def test_confirming_does_not_excuse_a_newer_export_or_another_app():
    """The typed REPLACE answers "may this be destroyed", not "is this file
    the right kind" - so it must not become a way past the other two gates."""
    for man in ({"app": "hmtrip", "version": "9.9.9"},
                {"app": "hmedia", "version": "1.0.0"}):
        with pytest.raises(portability.Refused):
            portability.check(man, "1.2.3", 3, confirmed=True)


# ----------------------------------------------------------------- the file

def test_the_export_carries_a_manifest_a_database_and_the_documents(deployment):
    dest = str(deployment["tmp"] / "e.tar.gz")
    man = portability.build(dest, media=True, version="1.2.3")
    assert man["app"] == "hmtrip" and man["media"] is True
    assert man["counts"]["trips"] == 2
    with tarfile.open(dest) as tar:
        names = tar.getnames()
    assert portability.MANIFEST_NAME in names and portability.DB_NAME in names
    carried = [n for n in names if n.startswith(portability.MEDIA_PREFIX)]
    assert len(carried) == 2, "the store is walked, not listed — a subdirectory was missed"


def test_media_can_be_left_out_and_the_manifest_says_so(deployment):
    dest = str(deployment["tmp"] / "small.tar.gz")
    man = portability.build(dest, media=False, version="1.2.3")
    assert man["media"] is False
    assert "the document files themselves" in man["excludes"]
    with tarfile.open(dest) as tar:
        assert not [n for n in tar.getnames() if n.startswith(portability.MEDIA_PREFIX)]


def test_media_is_the_default(deployment):
    """An export without the documents is a copy of the INDEX to an archive
    that no longer exists, and whoever needs it will not find out until the day
    they need it."""
    import inspect
    assert inspect.signature(portability.build).parameters["media"].default is True


def test_the_database_copy_holds_the_newest_write(deployment):
    """`VACUUM INTO`, not `cp`. A copy omitting the `-wal` is missing its most
    recent writes and OPENS PERFECTLY HAPPILY."""
    con = sqlite3.connect(str(deployment["db"]))
    con.execute("INSERT INTO trips (name) VALUES ('newest')")
    con.commit()
    con.close()
    out = str(deployment["tmp"] / "db.sqlite")
    portability.snapshot_db(out)
    con = sqlite3.connect(out)
    names = [r[0] for r in con.execute("SELECT name FROM trips")]
    con.close()
    assert "newest" in names


# ------------------------------------------------------------ the round trip

def test_export_then_import_restores_rows_and_documents(deployment, tmp_path, monkeypatch):
    """The whole feature, end to end."""
    dest = str(deployment["tmp"] / "round.tar.gz")
    man = portability.build(dest, media=True, version="1.2.3")
    before = man["counts"]["trips"]

    fresh_data = tmp_path / "fresh-data"
    fresh_store = tmp_path / "fresh-store"
    fresh_data.mkdir()
    fresh_store.mkdir()
    monkeypatch.setenv("HMTRIP_DB", str(fresh_data / "hmtrip.sqlite"))
    monkeypatch.setenv("HMTRIP_STORAGE", str(fresh_store))

    result = portability.restore(dest, "1.2.3", existing_rows=0)
    assert result["media_files"] == 2, "the documents did not come across"

    con = sqlite3.connect(str(fresh_data / "hmtrip.sqlite"))
    after = con.execute("SELECT count(*) FROM trips").fetchone()[0]
    con.close()
    assert after == before, f"{before} rows exported, {after} arrived"
    assert (fresh_store / "sub" / "b.pkpass").exists(), "the subdirectory was flattened"


def test_a_restore_lifts_the_sync_log_past_the_replaced_one(deployment, tmp_path, monkeypatch):
    """Contract §16: a device's cursor from the database being replaced, the
    one at its counter included, is 410 in the restored one."""
    from app import sync
    dest = str(deployment["tmp"] / "lift.tar.gz")
    portability.build(dest, media=False, version="1.2.3")
    live = tmp_path / "live" / "hmtrip.sqlite"
    live.parent.mkdir()
    con = sqlite3.connect(live)
    con.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    con.execute("INSERT INTO meta VALUES ('sync_rev', '41')")
    con.commit()
    con.close()
    monkeypatch.setenv("HMTRIP_DB", str(live))
    monkeypatch.setenv("HMTRIP_STORAGE", str(tmp_path / "store"))
    portability.restore(dest, "1.2.3", existing_rows=0)
    con = sqlite3.connect(live)
    try:
        assert sync.floor(con) > 41 and sync.counter(con) >= sync.floor(con)
    finally:
        con.close()


def test_a_member_naming_a_path_outside_the_store_is_refused(tmp_path, monkeypatch):
    """This route takes a file FROM A PERSON, so the traversal check is the
    difference between an import and an arbitrary file write."""
    data = tmp_path / "d"
    store = tmp_path / "s"
    data.mkdir()
    store.mkdir()
    src_db = tmp_path / "src.sqlite"
    _make_db(str(src_db), trips=1)

    evil = str(tmp_path / "evil.tar.gz")
    with tarfile.open(evil, "w:gz") as tar:
        blob = json.dumps({"app": "hmtrip", "version": "1.0.0", "media": True}).encode()
        info = tarfile.TarInfo(portability.MANIFEST_NAME)
        info.size = len(blob)
        tar.addfile(info, io.BytesIO(blob))
        tar.add(str(src_db), arcname=portability.DB_NAME)
        payload = b"owned"
        bad = tarfile.TarInfo(portability.MEDIA_PREFIX + "../../escaped.txt")
        bad.size = len(payload)
        tar.addfile(bad, io.BytesIO(payload))

    monkeypatch.setenv("HMTRIP_DB", str(data / "hmtrip.sqlite"))
    monkeypatch.setenv("HMTRIP_STORAGE", str(store))
    result = portability.restore(evil, "1.2.3", existing_rows=0)
    assert result["media_files"] == 0
    assert not (tmp_path / "escaped.txt").exists(), "a file escaped the store"


def test_the_stale_wal_is_removed_before_the_new_database_lands(deployment, tmp_path, monkeypatch):
    """The old `-wal` describes a file about to be replaced. Left behind,
    SQLite reads it against the new one."""
    dest = str(deployment["tmp"] / "wal.tar.gz")
    portability.build(dest, media=False, version="1.2.3")

    fresh = tmp_path / "wal-target"
    fresh.mkdir()
    target = fresh / "hmtrip.sqlite"
    _make_db(str(target), trips=9)
    (fresh / "hmtrip.sqlite-wal").write_bytes(b"stale")
    monkeypatch.setenv("HMTRIP_DB", str(target))
    monkeypatch.setenv("HMTRIP_STORAGE", str(fresh / "store"))

    portability.restore(dest, "1.2.3", existing_rows=0)
    assert not (fresh / "hmtrip.sqlite-wal").exists(), "the stale -wal survived the import"


# ------------------------------------------------------- no route in the app

def test_the_app_serves_no_export_snapshot_or_import_route(tmp_path, monkeypatch):
    """Backups and the migrate path are HMC's;
    an Admin that offered them again would hold a second copy of what HMC owns.
    The routes HMC does call live under /api/admin/hmc/backup (test_admin_backup)."""
    from fastapi.testclient import TestClient

    monkeypatch.setenv("HMTRIP_DB", str(tmp_path / "w.sqlite"))
    monkeypatch.setenv("HMTRIP_STORAGE", str(tmp_path / "store"))
    monkeypatch.setenv("HMTRIP_SECRET", "test-secret")
    monkeypatch.setenv("HMTRIP_LLM", "")
    import importlib
    from app import web
    importlib.reload(web)
    c = TestClient(web.app, base_url="https://testserver")
    hmc.sign_in(c)
    for method, path in (("get", "/admin/export"), ("get", "/admin/export/preview"),
                         ("post", "/admin/snapshot"), ("post", "/admin/import")):
        assert getattr(c, method)(path).status_code in (404, 405), path
    page = c.get("/admin").text
    assert "/admin/export" not in page and "/admin/import" not in page
    assert "/admin/snapshot" not in page
