"""Contract 1.33: staged files (spec §16, app/stage.py) and the trip's two
`file`-input actions, "Add documents" and "Tell the AI" (views ADD_DOCS,
TELL_AI; hmtrip#137, refs #127). Invented bytes only."""
from __future__ import annotations

import hashlib
import uuid

from app import db
from tests.test_routing import _bearer, hc, rt  # noqa: F401  (fixture)
from tests.test_views import _itinerary, _views

A, B = _bearer("anna"), _bearer("ben")
PDF1 = b"%PDF-1.4\n% an invented booking, one\n%%EOF\n"
PDF2 = b"%PDF-1.4\n% an invented booking, two\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"an invented picture"


def _put(c, uid, data, who=A, name="booking.pdf", ctype="application/pdf", sha=None):
    return c.put(f"/api/hm/stage/{uid}", headers=who, files={"file": (name, data, ctype)},
                 data={"sha256": sha or hashlib.sha256(data).hexdigest()})


def _stage(c, data, **kw) -> str:
    uid = str(uuid.uuid4())
    r = _put(c, uid, data, **kw)
    assert r.status_code == 201, r.text
    return uid


def _q(rt, sql, *args):
    con = db.connect(rt[2] / "r.sqlite")
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def _docs(rt):
    return _q(rt, "SELECT COUNT(*) FROM documents")[0][0]


def _notes(rt):
    return _q(rt, "SELECT COUNT(*) FROM notes")[0][0]


def test_the_trip_declares_both_file_actions_and_the_document_the_stage(rt):
    _, c, _ = rt
    doc = c.get("/.well-known/hm-app.json").json()
    views = _views(c)
    assert doc["sync"]["stage"] == "api/hm/stage"
    assert hc.views_errors(views, doc) == [] and hc.sync_doc_errors(doc, views) == []
    acts = {a["id"]: a for a in next(e for e in views["entities"] if e["kind"] == "trip")["actions"]}
    files = acts["documents"]["form"][0]
    assert files["type"] == "file" and files["many"] is True and "application/pdf" in files["accepts"]
    ai = {i["key"]: i for i in acts["ai"]["form"]}
    assert ai["text"]["type"] == "string" and ai["file"]["type"] == "file" and "many" not in ai["file"]


def test_a_stage_is_stored_once_and_other_bytes_under_its_uuid_are_refused(rt):
    _, c, _ = rt
    uid = str(uuid.uuid4())
    r = _put(c, uid, PDF1)
    assert r.status_code == 201 and hc.stage_errors(r.json()) == []
    first = r.json()
    assert first["id"] == uid and first["bytes"] == len(PDF1) and first["mime"] == "application/pdf"
    assert first["attached"] is None and first["name"] == "booking.pdf"
    again = _put(c, uid, PDF1)                       # the resume after a lost reply
    assert again.status_code == 200 and again.json()["sha256"] == first["sha256"]
    other = _put(c, uid, PDF2)
    assert other.status_code == 409 and other.json()["stage"]["sha256"] == first["sha256"]
    assert _put(c, str(uuid.uuid4()), PDF1, sha="0" * 64).status_code == 400
    assert _put(c, "not-a-uuid", PDF1).status_code == 400
    raw = c.put(f"/api/hm/stage/{uuid.uuid4()}", content=PDF1,
                headers={**A, "Content-Type": "application/pdf"})
    assert raw.status_code == 415
    assert c.put(f"/api/hm/stage/{uuid.uuid4()}", files={"file": ("x.pdf", PDF1)}).status_code == 401
    # A stage is its maker's: another person neither sees nor removes it.
    assert c.get(f"/api/hm/stage/{uid}", headers=A).json()["sha256"] == first["sha256"]
    assert c.get(f"/api/hm/stage/{uid}", headers=B).status_code == 404
    assert c.delete(f"/api/hm/stage/{uid}", headers=B).status_code == 204
    assert c.get(f"/api/hm/stage/{uid}", headers=A).status_code == 200
    assert c.delete(f"/api/hm/stage/{uid}", headers=A).status_code == 204
    assert c.get(f"/api/hm/stage/{uid}", headers=A).status_code == 404
    assert c.delete(f"/api/hm/stage/{uid}", headers=A).status_code == 204


def test_add_documents_attaches_every_stage_once_and_a_repeat_is_the_same_answer(rt):
    trip, _ = _itinerary(rt)
    web, c, _ = rt
    before = _docs(rt)
    s1, s2 = _stage(c, PDF1), _stage(c, PDF2, name="second.pdf")
    op = str(uuid.uuid4())
    path = f"/api/hm/trips/{trip}/documents"
    r = c.post(path, json={"files": [s1, s2]}, headers={**A, "Idempotency-Key": op})
    assert r.status_code == 200, r.text
    assert _docs(rt) == before + 2
    new = [d for (d,) in _q(rt, "SELECT id FROM documents ORDER BY id")][-2:]
    assert r.headers["Location"] == f"hm://hmtrip/document/{new[0]}" and r.headers["ETag"]
    assert {f"hm://hmtrip/document/{d}" for d in new} <= set(r.json()["documents"])
    st = c.get(f"/api/hm/stage/{s1}", headers=A).json()
    assert st["attached"] == f"hm://hmtrip/document/{new[0]}"
    # The lost reply: the same key answers the stored answer, nothing new.
    again = c.post(path, json={"files": [s1, s2]}, headers={**A, "Idempotency-Key": op})
    assert again.status_code == 200 and again.content == r.content and _docs(rt) == before + 2
    # Another operation naming an attached stage: 409, and the stage is the item's now.
    other = c.post(path, json={"files": [s1]}, headers={**A, "Idempotency-Key": str(uuid.uuid4())})
    assert other.status_code == 409 and other.json()["stage"] == s1
    assert c.delete(f"/api/hm/stage/{s1}", headers=A).status_code == 409
    web._jobs.join()


def test_one_bad_stage_refuses_the_action_and_leaves_every_stage_unattached(rt):
    trip, _ = _itinerary(rt)
    _, c, _ = rt
    before = _docs(rt)
    good, old = _stage(c, PDF1), _stage(c, PDF2)
    con = db.connect(rt[2] / "r.sqlite")
    try:
        con.execute("UPDATE stages SET expires=1 WHERE id=?", (old,))
        con.commit()
    finally:
        con.close()
    path = f"/api/hm/trips/{trip}/documents"
    r = c.post(path, json={"files": [good, old]}, headers=A)
    assert r.status_code == 410 and r.json()["stage"] == old
    assert c.get(f"/api/hm/stage/{old}", headers=A).status_code == 410
    unknown = str(uuid.uuid4())
    r = c.post(path, json={"files": [good, unknown]}, headers=A)
    assert r.status_code == 400 and r.json()["stage"] == unknown
    # Ben's stage is not Anna's to name.
    bens = _stage(c, PNG, who=B, name="b.png", ctype="image/png")
    assert c.post(path, json={"files": [bens]}, headers=A).status_code == 400
    # A type outside `accepts`.
    txt = _stage(c, b"an invented note", name="n.txt", ctype="text/plain")
    r = c.post(path, json={"files": [txt]}, headers=A)
    assert r.status_code == 400 and r.json()["stage"] == txt
    for bad in ({"files": []}, {"files": [good, good]}, {"files": good}, {"other": 1}):
        assert c.post(path, json=bad, headers=A).status_code == 400
    assert c.post(path, json={"files": [good]}, headers=B).status_code == 404
    assert _docs(rt) == before
    assert c.get(f"/api/hm/stage/{good}", headers=A).json()["attached"] is None


def test_tell_the_ai_files_the_text_as_a_note_and_the_file_as_a_document(rt):
    trip, _ = _itinerary(rt)
    web, c, _ = rt
    path = f"/api/hm/trips/{trip}/ai"
    docs, notes = _docs(rt), _notes(rt)
    # Text only: a note at once, `Location` the note.
    r = c.post(path, json={"text": "  we stay  at an invented flat 3-7 Oct "}, headers=A)
    assert r.status_code == 200, r.text
    nid = _q(rt, "SELECT id, body FROM notes ORDER BY id DESC LIMIT 1")[0]
    assert nid[1] == "we stay at an invented flat 3-7 Oct"
    assert r.headers["Location"] == f"hm://hmtrip/note/{nid[0]}"
    assert f"hm://hmtrip/note/{nid[0]}" in r.json()["notes"]
    assert (_docs(rt), _notes(rt)) == (docs, notes + 1)
    # File only: a document, `Location` the document.
    s = _stage(c, PNG, name="address.png", ctype="image/png")
    r = c.post(path, json={"file": s}, headers=A)
    assert r.status_code == 200, r.text
    did = _q(rt, "SELECT MAX(id) FROM documents")[0][0]
    assert r.headers["Location"] == f"hm://hmtrip/document/{did}"
    assert (_docs(rt), _notes(rt)) == (docs + 1, notes + 1)
    # Both, in one write; null text is no text.
    s = _stage(c, PDF2)
    r = c.post(path, json={"text": "and this", "file": s}, headers=A)
    assert r.status_code == 200 and (_docs(rt), _notes(rt)) == (docs + 2, notes + 2)
    assert c.post(path, json={"text": None, "file": None}, headers=A).status_code == 400
    assert c.post(path, json={"text": "  "}, headers=A).status_code == 400
    assert c.post(path, json={"text": "x", "trip": 1}, headers=A).status_code == 400
    assert c.post(path, json={"text": "x"}, headers=B).status_code == 404
    # A refused file writes the text neither.
    r = c.post(path, json={"text": "lost?", "file": str(uuid.uuid4())}, headers=A)
    assert r.status_code == 400 and (_docs(rt), _notes(rt)) == (docs + 2, notes + 2)
    web._jobs.join()
