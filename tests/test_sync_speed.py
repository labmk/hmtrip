"""A walk renders only what moved (app/sync.py, app/moves.py, app/outside.py): the cost of a walk
with no change is the count of what was written, and nothing that can change is left out."""
from __future__ import annotations

import os
import time

import pytest

from app import accounts, db, moves, outside, sync
from tests.test_routing import rt  # noqa: F401  (fixture)
from tests.test_sync import A, _con, _walk
from tests.test_views import _itinerary


@pytest.fixture()
def rendered(monkeypatch):
    """The trips each walk renders."""
    seen, real = [], sync._trip_items
    monkeypatch.setattr(sync, "_trip_items", lambda con, a, tid: seen.append(tid) or real(con, a, tid))
    return seen


def _two_trips(rt):
    _itinerary(rt)
    con = _con(rt)
    try:
        uid = con.execute("SELECT id FROM users WHERE username='anna'").fetchone()[0]
        old = con.execute("SELECT trip_id FROM trip_users WHERE user_id=?", (uid,)).fetchone()[0]
        new = con.execute("INSERT INTO trips(name) VALUES('Elsewhere')").lastrowid
        con.execute("INSERT INTO trip_users(trip_id, user_id) VALUES(?, ?)", (new, uid))
        con.commit()
    finally:
        con.close()
    return old, new


def _settle(rt, rendered):
    """Walk until nothing is rendered: a first rendering writes page counts and read texts."""
    for _ in range(4):
        rendered.clear()
        as_of = _walk(rt[1])[0]
        if not rendered:
            return as_of
    raise AssertionError(f"walks of unchanged trips go on rendering {rendered}")


def _write(rt, sql, *args):
    con = _con(rt)
    try:
        con.execute(sql, args)
        con.commit()
    finally:
        con.close()


def test_every_table_is_counted_or_named_as_not_carried(tmp_path):
    con = db.connect(tmp_path / "t.sqlite")
    tables = {r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\'")}
    assert tables == set(moves._TRIP) | set(moves.UNTRACKED)
    assert not set(moves._TRIP) & set(moves.UNTRACKED)


def test_an_unchanged_walk_renders_nothing_and_one_edit_renders_one_trip(rt, rendered):
    old, new = _two_trips(rt)
    as_of = _settle(rt, rendered)
    _write(rt, "INSERT INTO notes(trip_id, body) VALUES(?, 'the door sticks')", new)
    _, _, changes = _walk(rt[1], since=as_of)
    assert rendered == [new]
    assert {c["uri"].split("/")[3] for c in changes} == {"trip", "note"}
    # The other trip's items are neither gone nor sent again.
    assert not any(c.get("deleted") for c in changes)
    assert len(_walk(rt[1])[2]) > len(changes)


@pytest.mark.parametrize("sql", [
    "UPDATE item_fields SET confidence=0.1 WHERE id=(SELECT max(id) FROM item_fields)",
    "DELETE FROM items WHERE id=(SELECT max(id) FROM items)",
    "INSERT OR IGNORE INTO gap_ignores(trip_id, gap_key) SELECT trip_id, 'k' FROM items LIMIT 1",
    "INSERT OR REPLACE INTO place_info(item_id, query, status, fetched_at) "
    "SELECT id, 'q', 'ok', '2026-01-01' FROM items LIMIT 1",
    "UPDATE users SET display_name='Somebody Else'",
])
def test_every_way_of_writing_is_seen(rt, rendered, sql):
    old, _ = _two_trips(rt)
    _settle(rt, rendered)
    _write(rt, sql)
    _walk(rt[1])
    assert old in rendered


def test_a_write_that_changes_nothing_renders_nothing(rt, rendered):
    _two_trips(rt)
    _settle(rt, rendered)
    _write(rt, "UPDATE item_fields SET value=value")
    _write(rt, "UPDATE users SET deal_filters='{}'")
    _walk(rt[1])
    assert rendered == []


def test_an_item_made_and_deleted_between_walks_leaves_no_row_behind(rt, rendered):
    """`observe` writes its row beside the walk, so no walk has seen that item."""
    old, new = _two_trips(rt)
    as_of = _settle(rt, rendered)
    con = _con(rt)
    try:
        nid = con.execute("INSERT INTO notes(trip_id, body) VALUES(?, 'short')", (new,)).lastrowid
        con.commit()
        anna = accounts.get(con, con.execute("SELECT id FROM users WHERE username='anna'").fetchone()[0])
        assert sync.observe(con, anna, f"hm://{sync.APP}/note/{nid}")[1] is not None
        con.execute("DELETE FROM notes WHERE id=?", (nid,))
        con.commit()
    finally:
        con.close()
    changes = _walk(rt[1], since=as_of)[2]
    assert [c["uri"] for c in changes if c.get("deleted")] == [f"hm://{sync.APP}/note/{nid}"]


def test_a_new_day_and_new_settings_render_again(rt, rendered, monkeypatch):
    from app import settings_store
    _two_trips(rt)
    _settle(rt, rendered)

    class Tomorrow(sync.date):
        @classmethod
        def today(cls):
            return cls(2030, 1, 1)
    monkeypatch.setattr(sync, "date", Tomorrow)
    _walk(rt[1])
    assert len(rendered) == 2
    rendered.clear()
    settings_store.use(dict(settings_store.STATE.settings))
    _walk(rt[1])
    assert len(rendered) == 2


def test_a_file_that_was_read_is_checked_and_a_missing_one_tried_again(tmp_path, monkeypatch):
    f = tmp_path / "tile.png"
    with outside.watch() as r:
        outside.read(f)
    assert r.holds()
    f.write_bytes(b"x")
    assert not r.holds()
    with outside.watch() as r:
        outside.read(f)
        outside.again(60)
        outside.again()
    assert r.holds()
    os.utime(f, ns=(1, 1))
    assert not r.holds()
    with outside.watch() as r:
        outside.again(60)
    later = time.time() + 61
    monkeypatch.setattr(outside.time, "time", lambda: later)
    assert not r.holds()
