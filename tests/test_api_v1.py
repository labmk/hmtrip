"""The /api/v1 routes behind the same HMC token and trip gates as HTML."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys

import pytest

from app import accounts, photos
from tests import hmc


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("HMTRIP_DB", str(tmp_path / "g.sqlite"))
    monkeypatch.setenv("HMTRIP_STORAGE", str(tmp_path / "store"))
    monkeypatch.setenv("HMTRIP_LLM", "")
    monkeypatch.setenv("HMTRIP_MAINTENANCE", "0")
    import importlib
    from fastapi.testclient import TestClient
    from app import web
    importlib.reload(web)
    client = TestClient(web.app, base_url="https://testserver")
    headers = {"Authorization": f"Bearer {hmc.token('alice', 'user')}"}
    con = web._con()
    alice = accounts.for_person(con, "alice", "user")
    con.execute("INSERT INTO trips(id,name) VALUES(1,'Example'),(2,'Hidden')")
    con.execute("INSERT INTO trip_users(trip_id,user_id) VALUES(1,?)", (alice.id,))
    photos.start_local(con, 1, alice.id, "Example")
    con.commit()
    con.close()
    monkeypatch.setattr(photos, "PHOTOS_DIR", tmp_path / "photos")
    jobs = []
    monkeypatch.setattr(web, "_queue", lambda *args: jobs.append(args))
    return web, client, headers, alice, jobs


def call(client, route, headers=None, *, trip=1):
    if route == "trips":
        return client.get("/api/v1/trips", headers=headers, follow_redirects=False)
    path = f"/api/v1/trips/{trip}/{route}"
    if route == "timeline":
        return client.get(path, headers=headers, follow_redirects=False)
    return client.post(path, headers=headers,
                       files={"file": ("sample.txt", b"synthetic upload")},
                       follow_redirects=False)


@pytest.mark.parametrize("route", ["trips", "timeline", "documents", "photos"])
def test_mapped_hmc_bearer_per_route(api, route):
    web, client, headers, alice, jobs = api
    response = call(client, route, headers)
    assert response.status_code == (201 if route in ("documents", "photos") else 200)
    body = response.json()
    assert "stored_path" not in response.text
    if route == "trips":
        assert body == {"trips": [{"id": 1, "name": "Example", "start_date": None,
                                  "end_date": None, "archived": False}]}
    elif route == "timeline":
        assert body == {"entries": []}
    else:
        key = "document" if route == "documents" else "photo"
        assert body["duplicate"] is False
        assert body[key]["trip_id"] == 1


@pytest.mark.parametrize("route", ["trips", "timeline", "documents", "photos"])
@pytest.mark.parametrize("credential", [None, "Bearer invalid-token"])
def test_stranger_gets_401_json_per_route(api, route, credential):
    web, client, headers, alice, jobs = api
    response = call(client, route, {"Authorization": credential} if credential else None)
    assert response.status_code == 401
    assert response.json() == {"error": "sign in required"}
    assert "location" not in response.headers
    assert jobs == []


@pytest.mark.parametrize("route", ["trips", "timeline", "documents", "photos"])
def test_a_token_without_an_hmtrip_entry_has_no_grant(api, route):
    web, client, headers, alice, jobs = api
    response = call(client, route, {"Authorization": f"Bearer {hmc.token('alice', None)}"})
    assert response.status_code == 403
    assert response.json() == {"error": "forbidden"}


@pytest.mark.parametrize("route", ["timeline", "documents", "photos"])
@pytest.mark.parametrize("trip", [2, 999])
def test_nonmember_and_missing_trip_have_same_refusal(api, route, trip):
    web, client, headers, alice, jobs = api
    response = call(client, route, headers, trip=trip)
    assert response.status_code == 404
    assert response.json() == {"error": "no such trip"}
    assert jobs == []


@pytest.mark.parametrize("route", ["trips", "timeline", "documents", "photos"])
def test_the_hmc_cookie_uses_the_same_routes(api, route):
    web, client, headers, alice, jobs = api
    hmc.sign_in(client, "alice", "user")
    response = call(client, route)
    assert response.status_code == (201 if route in ("documents", "photos") else 200)


@pytest.mark.parametrize("route", ["documents", "photos"])
def test_digest_duplicate_returns_original_record(api, route):
    web, client, headers, alice, jobs = api
    first = call(client, route, headers)
    second = call(client, route, headers)
    key = "document" if route == "documents" else "photo"
    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json() == {key: first.json()[key], "duplicate": True}
    assert len(jobs) == (1 if route == "documents" else 0)
    if route == "documents":
        assert first.json()[key]["sha256"] == hashlib.sha256(b"synthetic upload").hexdigest()
        con = web._con()
        assert con.execute("SELECT added_by FROM documents").fetchone()[0] == alice.id
        con.close()


def test_duplicate_in_hidden_trip_does_not_leak_record(api):
    web, client, headers, alice, jobs = api
    first = call(client, "documents", headers)
    con = web._con()
    con.execute("UPDATE documents SET trip_id=2")
    con.commit()
    con.close()
    second = call(client, "documents", headers)
    assert second.status_code == 404
    assert second.json() == {"error": "no such document"}
    assert len(jobs) == 1
    con = web._con()
    assert con.execute("SELECT count(*) FROM documents").fetchone()[0] == 1
    con.close()


@pytest.mark.parametrize("route,constant", [("documents", "MAX_UPLOAD_BYTES"),
                                          ("photos", "MAX_PHOTO_BYTES")])
def test_upload_limit_before_persistence(api, monkeypatch, route, constant):
    web, client, headers, alice, jobs = api
    monkeypatch.setattr(web, constant, 5)
    response = call(client, route, headers)
    assert response.status_code == 413
    assert response.json() == {"error": "file exceeds 5 bytes"}
    con = web._con()
    assert con.execute("SELECT count(*) FROM documents").fetchone()[0] == 0
    assert con.execute("SELECT count(*) FROM album_assets").fetchone()[0] == 0
    con.close()
    assert jobs == []


@pytest.mark.parametrize("files", [{}, {"wrong": ("sample", b"x")},
                                  {"file": ("empty", b"")}])
def test_bad_uploads_are_json(api, files):
    web, client, headers, alice, jobs = api
    response = client.post("/api/v1/trips/1/documents", files=files, headers=headers)
    assert response.status_code == 400
    assert set(response.json()) == {"error"}
    assert jobs == []


@pytest.mark.parametrize("method,path,status", [
    ("get", "/api/v1/trips/no/timeline", 422),
    ("get", "/api/v1/absent", 404),
    ("get", "/api/v1", 404),
    ("post", "/api/v1/trips", 405),
])
def test_framework_errors_follow_contract(api, method, path, status):
    web, client, headers, alice, jobs = api
    response = client.request(method, path, headers=headers)
    assert response.status_code == status
    assert set(response.json()) == {"error"}


def test_timeline_and_dates_serialize_existing_model(api):
    web, client, headers, alice, jobs = api
    con = web._con()
    con.execute("INSERT INTO items(id,trip_id,kind,ref) VALUES(1,1,'transport','train1')")
    con.executemany("INSERT INTO item_fields(item_id,field,value,path) VALUES(1,?,?, 'human')",
                    [("start_local", json.dumps("2026-11-01T09:00:00")),
                     ("end_local", json.dumps("2026-11-01T10:00:00"))])
    con.commit()
    con.close()
    response = call(client, "timeline", headers)
    entry = response.json()["entries"][0]
    assert entry["item_id"] == 1
    assert entry["start"] == "2026-11-01T09:00:00"
    trip = call(client, "trips", headers).json()["trips"][0]
    assert trip["start_date"] == trip["end_date"] == "2026-11-01"


@pytest.mark.parametrize("route,constant", [("documents", "MAX_UPLOAD_BYTES"),
                                          ("photos", "MAX_PHOTO_BYTES")])
def test_exact_upload_limit_is_accepted(api, monkeypatch, route, constant):
    web, client, headers, alice, jobs = api
    monkeypatch.setattr(web, constant, len(b"synthetic upload"))
    response = call(client, route, headers)
    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"


def test_too_many_files_and_malformed_multipart_are_json(api):
    web, client, headers, alice, jobs = api
    response = client.post("/api/v1/trips/1/documents", headers=headers,
                           files=[("file", ("a", b"a")), ("file", ("b", b"b"))])
    assert response.status_code == 400
    assert set(response.json()) == {"error"}
    response = client.post("/api/v1/trips/1/documents", headers={
        **headers, "Content-Type": "multipart/form-data"}, content=b"broken")
    assert response.status_code == 400
    assert set(response.json()) == {"error"}
    assert jobs == []


def test_unexpected_failure_is_json_without_internal_details(api, monkeypatch):
    web, client, headers, alice, jobs = api

    def fail(*args):
        raise RuntimeError("private internal detail")

    monkeypatch.setattr(web.timeline, "build", fail)
    response = call(client, "timeline", headers)
    assert response.status_code == 500
    assert response.json() == {"error": "internal server error"}


def test_api_can_be_imported_before_web(tmp_path):
    """An import-first API module must not expose a half-initialized installer."""
    env = {**os.environ, "HMTRIP_DB": str(tmp_path / "import.sqlite"),
           "HMTRIP_STORAGE": str(tmp_path / "store"), "HMTRIP_MAINTENANCE": "0"}
    result = subprocess.run([sys.executable, "-c",
        "from app import settings_store; settings_store.use({}); import app.api_v1; import app.web; "
        "from fastapi.testclient import TestClient; from app.mount import url; "
        "assert '/api/v1/trips' in app.web.fastapi_app.openapi()['paths']; "
        "r = TestClient(app.web.app, base_url='https://testserver').get("
        "url('/api/v1/trips'), follow_redirects=False); "
        "assert r.status_code == 401, (r.status_code, r.text); "
        "assert r.json() == {'error': 'sign in required'}"],
        env=env, capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
