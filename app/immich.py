"""Immich as the photo store — hmtrip only ever holds the reference.

**hmtrip does not become a photo application.** Immich already stores, dedupes,
transcodes, geocodes and faces-recognises 86k assets on this box; copying trip
photos into hmtrip's own storage would give us a worse gallery and a second
place for the same bytes to rot. So a trip points at an **album**, and the
photos stay where they are.

Three facts about this deployment shape everything below.

1. **Immich is LAN-only and must stay that way.** Nothing but hmaut is
   published. The phone reading a trip in Málaga is on the tunnel, so an
   `<img src="http://192.0.2.10:2283/...">` renders a broken image on exactly
   the trip the gallery exists for. **Every byte is proxied by hmtrip**, which
   is the only party that can reach both sides.
2. **hmtrip is internet-facing and Immich is not**, so an API key stored here is
   a route from the internet into the family's photo library. Three things bound
   that: the key is **per account** (blast radius is one user), it is expected to
   be a **scoped** Immich key (`asset.upload`, `asset.view`, `asset.download`,
   `album.read`, `album.create`, `album.update` — nothing else, and no delete),
   and it is **sealed at rest** with a secret that lives in the pod Secret rather
   than in the database.
3. **The proxy authorises by album membership, never by "the key can fetch it".**
   An asset is served only if `album_assets` has a row binding it to a trip the
   caller may see. Without that, one leaked trip id turns hmtrip into an open
   read proxy over the whole library by asset-id enumeration — the kind of hole
   that is invisible until someone goes looking.

The API surface is v3 (verified against the running 3.0.3):
    GET  /api/users/me                      validate a key, name the account
    GET  /api/albums                        list, for picking one to link
    POST /api/albums                        create one named after the trip
    GET  /api/albums/{id}                   album + assets + exifInfo
    PUT  /api/albums/{id}/assets            add uploaded assets
    POST /api/assets                        multipart upload
    GET  /api/assets/{id}/thumbnail?size=   thumbnail | preview | fullsize
    GET  /api/assets/{id}/original          the file as uploaded
    GET  /api/assets/{id}/video/playback    supports byte ranges
"""
from __future__ import annotations

import hashlib
import hmac
import json
import mimetypes
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone

# The Immich API address. Empty by default: a server's address belongs to one
# house, so the deployment's stack file sets it (hmkit blocks/oss.md), and each
# account may override it. Prefer a LAN address to a name that resolves through
# the reverse proxy, which would put a second proxy and a certificate in the
# path of every thumbnail.
BASE = os.environ.get("HMTRIP_IMMICH_URL", "").rstrip("/")

# The web UI address, for the one link that leaves hmtrip. LAN-only by design,
# so it is labelled as such wherever it appears. Empty means "same as BASE".
WEB = os.environ.get("HMTRIP_IMMICH_WEB", "").rstrip("/")

TIMEOUT = 20.0
UPLOAD_TIMEOUT = 120.0

# What a key needs and nothing more. Shown to the user when they create one.
# `user.read` is in the list because the key is validated against /users/me —
# it was missing, and a correctly-scoped key was refused at the one moment the
# person had just finished creating it.
PERMISSIONS = ("user.read", "asset.upload", "asset.view", "asset.download",
               "album.read", "album.create", "album.update")


class ImmichError(RuntimeError):
    """A failure worth showing a person, with Immich's own words where useful."""


@dataclass(frozen=True)
class Asset:
    id: str
    kind: str                 # IMAGE | VIDEO
    filename: str
    taken_at: datetime | None
    lat: float | None
    lon: float | None
    width: int | None
    height: int | None


# --- sealing the key ------------------------------------------------------
#
# A stdlib construction, described honestly: HMAC-SHA256 in counter mode as a
# keystream, encrypt-then-MAC with a separate subkey. There is no AES in the
# standard library and this image deliberately carries no crypto package.
#
# **What it protects against is a copy of the database** — a restic snapshot, a
# stray `hmtrip.sqlite` on a laptop — because the sealing secret is
# `HMTRIP_SECRET`, which lives in the pod Secret (SOPS+age in the repo), not in
# the file. It does **not** protect against a compromised running app: that
# process necessarily holds both halves.

def _subkeys(secret: str) -> tuple[bytes, bytes]:
    root = hashlib.sha256(f"hmtrip-immich-v1:{secret}".encode()).digest()
    return (hmac.new(root, b"enc", hashlib.sha256).digest(),
            hmac.new(root, b"mac", hashlib.sha256).digest())


def _keystream(key: bytes, nonce: bytes, n: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < n:
        out += hmac.new(key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        counter += 1
    return bytes(out[:n])


def seal(plain: str, secret: str) -> str:
    enc, mac = _subkeys(secret)
    nonce = os.urandom(16)
    body = bytes(plain.encode())
    cipher = bytes(a ^ b for a, b in zip(body, _keystream(enc, nonce, len(body))))
    tag = hmac.new(mac, nonce + cipher, hashlib.sha256).digest()[:16]
    return (nonce + cipher + tag).hex()


def unseal(stored: str, secret: str) -> str | None:
    try:
        raw = bytes.fromhex(stored)
    except ValueError:
        return None
    if len(raw) < 32:
        return None
    nonce, cipher, tag = raw[:16], raw[16:-16], raw[-16:]
    enc, mac = _subkeys(secret)
    if not hmac.compare_digest(hmac.new(mac, nonce + cipher, hashlib.sha256).digest()[:16], tag):
        # A wrong secret and a tampered row are the same event here: refuse.
        return None
    return bytes(a ^ b for a, b in zip(cipher,
                                       _keystream(enc, nonce, len(cipher)))).decode(errors="replace")


# --- the client -----------------------------------------------------------

class Immich:
    """One user's view of Immich. Cheap to construct; holds no connection."""

    def __init__(self, key: str, base: str = BASE):
        self.key = key
        self.base = base.rstrip("/")

    # -- plumbing --
    def _request(self, method: str, path: str, *, body: bytes | None = None,
                 headers: dict | None = None, timeout: float = TIMEOUT):
        url = f"{self.base}/api{path}"
        req = urllib.request.Request(url, data=body, method=method)
        req.add_header("x-api-key", self.key)
        req.add_header("Accept", "application/json")
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = json.loads(e.read().decode()).get("message", "")
            except Exception:                                  # noqa: BLE001
                pass
            if e.code in (401, 403):
                raise ImmichError("Immich refused the key "
                                  f"({e.code}). {detail}".strip()) from e
            raise ImmichError(f"Immich returned {e.code}. {detail}".strip()) from e
        except (urllib.error.URLError, OSError) as e:
            # The common one by far: Immich is down, or hmtrip is being run
            # somewhere with no route to the LAN.
            raise ImmichError(f"Immich is not reachable at {self.base} ({e}).") from e

    def _json(self, method: str, path: str, payload: dict | None = None):
        body = json.dumps(payload).encode() if payload is not None else None
        headers = {"Content-Type": "application/json"} if body else {}
        with self._request(method, path, body=body, headers=headers) as r:
            raw = r.read()
        return json.loads(raw) if raw else None

    # -- identity --
    def whoami(self) -> str:
        """The Immich account this key belongs to. Also the key's validity test."""
        me = self._json("GET", "/users/me") or {}
        return str(me.get("email") or me.get("name") or me.get("id") or "?")

    # -- albums --
    def albums(self) -> list[dict]:
        rows = self._json("GET", "/albums") or []
        return [{"id": a["id"], "name": a.get("albumName") or "(unnamed)",
                 "count": a.get("assetCount", 0)} for a in rows]

    def create_album(self, name: str) -> dict:
        a = self._json("POST", "/albums", {"albumName": name}) or {}
        return {"id": a["id"], "name": a.get("albumName") or name, "count": 0}

    def album(self, album_id: str) -> tuple[str, list[Asset]]:
        """The album's name and its assets, with the EXIF the timeline needs.

        `dateTimeOriginal` is why the gallery can put a photo on the day it was
        taken rather than the day it was uploaded — which for a trip is the
        difference between a diary and a dump.
        """
        a = self._json("GET", f"/albums/{urllib.parse.quote(album_id)}") or {}
        out: list[Asset] = []
        for row in a.get("assets") or []:
            exif = row.get("exifInfo") or {}
            out.append(Asset(
                id=row["id"],
                kind=str(row.get("type") or "IMAGE").upper(),
                filename=str(row.get("originalFileName") or ""),
                taken_at=_parse_time(row.get("fileCreatedAt")
                                     or exif.get("dateTimeOriginal")
                                     or row.get("localDateTime")),
                lat=_as_float(exif.get("latitude")),
                lon=_as_float(exif.get("longitude")),
                width=_as_int(exif.get("exifImageWidth")),
                height=_as_int(exif.get("exifImageHeight")),
            ))
        return str(a.get("albumName") or ""), out

    def add_to_album(self, album_id: str, asset_ids: list[str]) -> int:
        if not asset_ids:
            return 0
        res = self._json("PUT", f"/albums/{urllib.parse.quote(album_id)}/assets",
                         {"ids": asset_ids}) or []
        return sum(1 for r in res if r.get("success"))

    # -- assets --
    def upload(self, filename: str, data: bytes,
               taken_at: datetime | None = None) -> tuple[str, bool]:
        """Upload one asset. Returns (asset id, was_duplicate).

        **A duplicate is a success, not an error.** Immich hashes the file and
        answers `duplicate` with the id of the asset it already had, which is
        exactly what should happen when the same photo is sent from the phone
        and again from the laptop — and it means the album still gets the right
        asset added.
        """
        when = (taken_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
        stamp = when.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        boundary = "----hmtrip-immich"
        mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        body = bytearray()

        def field(name: str, value: str) -> None:
            body.extend(f"--{boundary}\r\nContent-Disposition: form-data; "
                        f'name="{name}"\r\n\r\n{value}\r\n'.encode())

        field("deviceAssetId", f"hmtrip-{hashlib.sha1(data).hexdigest()[:16]}")
        field("deviceId", "hmtrip")
        field("fileCreatedAt", stamp)
        field("fileModifiedAt", stamp)
        field("filename", filename)
        body.extend(f"--{boundary}\r\nContent-Disposition: form-data; "
                    f'name="assetData"; filename="{filename}"\r\n'
                    f"Content-Type: {mime}\r\n\r\n".encode())
        body.extend(data)
        body.extend(f"\r\n--{boundary}--\r\n".encode())
        with self._request("POST", "/assets", body=bytes(body),
                           headers={"Content-Type":
                                    f"multipart/form-data; boundary={boundary}"},
                           timeout=UPLOAD_TIMEOUT) as r:
            res = json.loads(r.read() or b"{}")
        if not res.get("id"):
            raise ImmichError(f"Immich accepted the upload but named no asset: {res}")
        return str(res["id"]), str(res.get("status", "")).lower() == "duplicate"

    def bulk_check(self, checksums: list[str]) -> dict[str, str]:
        """Which of these SHA-1 checksums does Immich already hold?

        Returns {checksum: existing asset id} for the ones it has. This is the
        endpoint Immich's own clients use before uploading, and it answers for
        the **whole account**, not for one album — which is the useful half and
        the dangerous half at once: an asset the account already has must not
        simply be skipped, or it never joins this trip's album. The caller adds
        the returned id to the album instead of sending the bytes again.
        """
        if not checksums:
            return {}
        payload = {"assets": [{"id": c, "checksum": c} for c in checksums]}
        res = self._json("POST", "/assets/bulk-upload-check", payload) or {}
        out: dict[str, str] = {}
        for row in res.get("results") or []:
            if row.get("reason") == "duplicate" and row.get("assetId"):
                out[str(row.get("id"))] = str(row["assetId"])
        return out

    def media(self, asset_id: str, size: str = "thumbnail",
              byte_range: str | None = None) -> tuple[bytes, str, dict]:
        """Fetch rendered media. Returns (bytes, content type, extra headers).

        `byte_range` is forwarded verbatim so a video seeks: without it Safari
        asks for `bytes=0-1` first, gets the whole file, and plays nothing.
        """
        asset = urllib.parse.quote(asset_id)
        if size == "original":
            path = f"/assets/{asset}/original"
        elif size == "video":
            path = f"/assets/{asset}/video/playback"
        else:
            path = f"/assets/{asset}/thumbnail?size={urllib.parse.quote(size)}"
        headers = {"Range": byte_range} if byte_range else {}
        with self._request("GET", path, headers=headers,
                           timeout=UPLOAD_TIMEOUT) as r:
            data = r.read()
            ctype = r.headers.get("Content-Type", "application/octet-stream")
            extra = {k: v for k, v in (
                ("Content-Range", r.headers.get("Content-Range")),
                ("Accept-Ranges", r.headers.get("Accept-Ranges"))) if v}
            status = r.status
        extra["_status"] = str(status)
        return data, ctype, extra


def _parse_time(value) -> datetime | None:
    if not value:
        return None
    text = str(value).replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _as_float(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _as_int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None
