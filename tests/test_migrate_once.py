"""Two threads opening a fresh database must not both run the migrations."""
import threading

from app import db


def test_concurrent_first_connects_migrate_once(tmp_path, monkeypatch):
    path = tmp_path / "t.sqlite"
    real, errors, gate = db.migrate, [], threading.Barrier(4)
    running = []

    def slow(con):
        running.append(1)
        assert len(running) == 1, "two threads inside migrate at once"
        try:
            return real(con)
        finally:
            running.pop()

    monkeypatch.setattr(db, "migrate", slow)

    def go():
        try:
            gate.wait(5)
            db.connect(path).close()
        except Exception as e:   # noqa: BLE001 - the test reports any of them
            errors.append(repr(e))

    threads = [threading.Thread(target=go) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert errors == []
    con = db.connect(path)
    assert db._version(con) == db.SCHEMA_VERSION
    con.close()
