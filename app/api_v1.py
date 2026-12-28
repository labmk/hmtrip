"""Native upload transport. Authentication and business rules stay in their owners."""
from __future__ import annotations

import shutil
import tempfile
from dataclasses import asdict
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect

from . import accounts, feed, immich, ingest, photos, routing, timeline, trips

def error(message: str, status: int) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


async def http_error(request: Request, exc: HTTPException):
    return JSONResponse({"error": str(exc.detail)}, status_code=exc.status_code,
                        headers=exc.headers)


async def validation_error(request: Request, exc: RequestValidationError):
    return error("invalid request", 422)


async def disconnected(request: Request, exc: ClientDisconnect):
    return error("upload interrupted", 408)


async def server_error(request: Request, exc: Exception):
    return error("internal server error", 500)


class ApiRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def respond(request: Request):
            try:
                response = await handler(request)
            except RequestValidationError as exc:
                response = await validation_error(request, exc)
            except HTTPException as exc:
                response = await http_error(request, exc)
            except ClientDisconnect as exc:
                response = await disconnected(request, exc)
            except Exception as exc:
                response = await server_error(request, exc)
            response.headers["Cache-Control"] = "no-store"
            return response

        return respond


app = APIRouter(prefix="/api/v1", route_class=ApiRoute)


def install(target):
    # Include directly: hmtrip's outer mount already strips its base path.
    # A nested Starlette Mount would accumulate root_path against that stripped
    # path and fail to match the child routes when mounted under HMC.
    target.include_router(app)

    async def framework_error(request: Request, exc: HTTPException):
        path = request.scope["path"]
        if path == "/api/v1" or path.startswith("/api/v1/"):
            response = await http_error(request, exc)
            response.headers["Cache-Control"] = "no-store"
            return response
        return await http_exception_handler(request, exc)

    target.add_exception_handler(HTTPException, framework_error)


def guard_error(response):
    """Translate the HTML guard's response, without making an auth decision."""
    if response is None:
        return None
    if response.status_code in (302, 303, 307, 401):
        return error("sign in required", 401)
    return error("forbidden" if response.status_code == 403 else "no such trip",
                 response.status_code)


@app.get("/trips")
def list_trips(request: Request):
    from . import web

    account, refusal = web._guard(request)
    if refusal:
        return guard_error(refusal)
    con = web._con()
    try:
        result = []
        for row in accounts.trips_for(con, account):
            dates = trips.span(con, row["id"])
            result.append({"id": row["id"], "name": row["name"],
                           "start_date": dates[0].isoformat() if dates else None,
                           "end_date": dates[1].isoformat() if dates else None,
                           "archived": bool(row["archived"])})
        return {"trips": result}
    finally:
        con.close()


@app.get("/trips/{trip_id}/timeline")
def trip_timeline(request: Request, trip_id: int):
    from . import web

    account, con, refusal = web._require_trip(request, trip_id)
    if refusal:
        return guard_error(refusal)
    try:
        return {"entries": jsonable_encoder([asdict(e) for e in timeline.build(con, trip_id)])}
    finally:
        con.close()


@app.post("/trips/{trip_id}/documents")
async def document_upload(request: Request, trip_id: int):
    return await upload(request, trip_id, photo=False)


@app.post("/trips/{trip_id}/photos")
async def photo_upload(request: Request, trip_id: int):
    return await upload(request, trip_id, photo=True)


async def upload(request: Request, trip_id: int, *, photo: bool):
    from . import web

    account, con, refusal = web._require_trip(request, trip_id)
    if refusal:
        return guard_error(refusal)
    try:
        # One file per call, as in the web uploader. Close the parser's spool
        # even on rejection, and never allocate an unbounded bytes object.
        async with request.form(max_files=1, max_fields=0) as form:
            file = form.get("file")
            if not getattr(file, "filename", None) or len(form.multi_items()) != 1:
                return error("send one multipart file named file", 400)
            limit = web.MAX_PHOTO_BYTES if photo else web.MAX_UPLOAD_BYTES
            data = await file.read(limit + 1)
            if len(data) > limit:
                return error(f"file exceeds {limit} bytes", 413)
            if not data:
                return error("file is empty", 400)
            name = Path(file.filename.replace("\\", "/")).name
            if not name or name in (".", ".."):
                return error("invalid filename", 400)
            if photo:
                try:
                    asset_id, duplicate = photos.add_upload(con, trip_id, name, data)
                except immich.ImmichError:
                    return error("photo album unavailable", 400)
                row = con.execute("SELECT * FROM album_assets WHERE trip_id=? AND asset_id=?",
                                  (trip_id, asset_id)).fetchone()
                record = {k: row[k] for k in ("asset_id", "trip_id", "kind", "filename",
                          "taken_at", "lat", "lon", "width", "height")}
                key = "photo"
            else:
                # The same store + read job used by HMC ingest. No extraction
                # policy or file deduplication is reimplemented in HTTP.
                folder = Path(tempfile.mkdtemp(prefix="hmtrip-api-"))
                try:
                    src = folder / name
                    src.write_bytes(data)
                    doc_id, duplicate, stored = ingest.store(
                        con, trip_id, src, web.STORAGE, added_by=account.id,
                        via="ui", person=feed.person(account))
                finally:
                    shutil.rmtree(folder, ignore_errors=True)
                # Global content-addressing can find a document in another
                # trip. Apply the existing record gate before returning it.
                row = routing.find(con, account, "document", doc_id)
                if row is None:
                    return error("no such document", 404)
                if not duplicate:
                    web._queue("read", trip_id, (doc_id, str(stored), name))
                record = {k: row[k] for k in ("id", "trip_id", "sha256", "filename",
                          "media_type", "byte_size", "kind", "created_at")}
                key = "document"
            return JSONResponse({key: record, "duplicate": duplicate},
                                status_code=200 if duplicate else 201)
    finally:
        con.close()
