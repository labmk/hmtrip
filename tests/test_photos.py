"""The photo gallery: an Immich album seen through hmtrip.

Immich itself is never contacted in these tests — the client is replaced with a
fake. What is being tested is the part that is ours and dangerous: which bytes
hmtrip is willing to hand out, and to whom.
"""
from __future__ import annotations

import pathlib
import shutil
import sqlite3
from datetime import datetime, timezone

import pytest

from app import db, immich, photos

# The JPEG fixtures are built with cjpeg, which lives in the image alongside
# jpegtran (both arrived for the PDF kit) and is not installed on the host. The
# same convention as the kitinerary tests: skipped here, run in the container.
needs_jpeg_tools = pytest.mark.skipif(
    shutil.which("cjpeg") is None or shutil.which("djpeg") is None,
    reason="cjpeg/djpeg live in the image, not on the host")


class FakeImmich:
    """Enough of the API to exercise the model, with call recording."""

    def __init__(self, key: str, base: str = ""):
        self.key = key
        self.base = base
        self.uploaded: list[tuple[str, bytes]] = []
        self.added: list[tuple[str, list[str]]] = []

    store: dict[str, list[immich.Asset]] = {}

    def whoami(self) -> str:
        if self.key == "bad":
            raise immich.ImmichError("Immich refused the key (401).")
        return "mattias@example.invalid"

    def albums(self):
        return [{"id": "alb1", "name": "Spain 2026", "count": 2}]

    def create_album(self, name):
        FakeImmich.store.setdefault("alb-new", [])
        return {"id": "alb-new", "name": name, "count": 0}

    def album(self, album_id):
        return "Spain 2026", FakeImmich.store.get(album_id, [])

    def add_to_album(self, album_id, ids):
        FakeImmich.store.setdefault(album_id, [])
        for i in ids:
            FakeImmich.store[album_id].append(
                immich.Asset(i, "IMAGE", f"{i}.jpg",
                             datetime(2026, 8, 17, 12, 0, tzinfo=timezone.utc),
                             None, None, 4032, 3024))
        self.added.append((album_id, list(ids)))
        return len(ids)

    def upload(self, filename, data, taken_at=None):
        self.uploaded.append((filename, data))
        return f"asset-{len(self.uploaded)}", False

    def media(self, asset_id, size="thumbnail", byte_range=None):
        return b"JPEGBYTES", "image/jpeg", {"_status": "200"}


@pytest.fixture
def con(tmp_path, monkeypatch):
    monkeypatch.setenv("HMTRIP_SECRET", "test-secret")
    monkeypatch.setattr(immich, "Immich", FakeImmich)
    FakeImmich.store = {"alb1": [
        immich.Asset("a1", "IMAGE", "beach.jpg",
                     datetime(2026, 8, 17, 9, 0, tzinfo=timezone.utc),
                     36.72, -4.42, 4032, 3024),
        immich.Asset("a2", "VIDEO", "walk.mov",
                     datetime(2026, 8, 18, 19, 30, tzinfo=timezone.utc),
                     None, None, 1920, 1080),
        immich.Asset("a3", "IMAGE", "scan.jpg", None, None, None, None, None),
    ]}
    c = db.connect(tmp_path / "t.sqlite")
    db.migrate(c)
    c.execute("INSERT INTO users(id, username, role) VALUES(1,'mattias','admin')")
    c.execute("INSERT INTO users(id, username, role) VALUES(2,'ilona','user')")
    c.execute("INSERT INTO trips(id, name) VALUES(1,'Spain 2026')")
    c.execute("INSERT INTO trips(id, name) VALUES(2,'Berlin 2027')")
    c.commit()
    return c


def link(c) -> None:
    photos.set_key(c, 1, "good-key")
    photos.link(c, 1, 1, "alb1", "Spain 2026")
    photos.sync(c, 1)


# --- the key --------------------------------------------------------------

def test_a_key_is_validated_before_it_is_stored(con):
    """A wrong key must fail while somebody is looking at the settings page,
    not when they open a gallery on a train."""
    with pytest.raises(immich.ImmichError):
        photos.set_key(con, 1, "bad")
    assert con.execute("SELECT immich_key FROM users WHERE id=1").fetchone()[0] is None


def test_the_stored_key_is_not_readable_from_the_database(con):
    """A copy of the database — a restic snapshot, a stray file — must not be a
    copy of the family's photo library."""
    photos.set_key(con, 1, "good-key")
    stored = con.execute("SELECT immich_key FROM users WHERE id=1").fetchone()[0]
    assert "good-key" not in stored
    assert immich.unseal(stored, "test-secret") == "good-key"
    assert immich.unseal(stored, "another-secret") is None, "wrong secret yields nothing"


def test_a_tampered_key_is_refused_rather_than_decrypted(con):
    sealed = immich.seal("good-key", "test-secret")
    broken = sealed[:40] + ("0" if sealed[40] != "0" else "1") + sealed[41:]
    assert immich.unseal(broken, "test-secret") is None


# --- authorisation --------------------------------------------------------

def test_only_assets_in_this_trips_album_may_be_served(con):
    """The rule the proxy rests on. Anything looser turns one leaked trip id
    into a read proxy over the entire photo library by asset-id enumeration."""
    link(con)
    assert photos.may_serve(con, 1, "a1") is True
    assert photos.may_serve(con, 1, "not-in-the-album") is False
    # Another trip, same server, same key — still no.
    assert photos.may_serve(con, 2, "a1") is False


def test_a_photo_removed_from_the_album_stops_being_reachable(con):
    """Membership *is* the authorisation, so revoking in Immich revokes here —
    on the next sync, which is the honest guarantee to document."""
    link(con)
    assert photos.may_serve(con, 1, "a2")
    FakeImmich.store["alb1"] = [a for a in FakeImmich.store["alb1"] if a.id != "a2"]
    photos.sync(con, 1)
    assert not photos.may_serve(con, 1, "a2")
    assert photos.count(con, 1) == 2


# --- the gallery ----------------------------------------------------------

def test_photos_are_grouped_by_the_day_they_were_taken(con):
    """Which is what makes it a travel gallery rather than a folder."""
    link(con)
    groups = photos.by_day(con, 1)
    days = [d for d, _ in groups]
    assert days[0].isoformat() == "2026-08-17"
    assert days[1].isoformat() == "2026-08-18"
    assert days[-1] is None, "undated assets go last, and are not guessed at"
    assert [r["asset_id"] for r in groups[-1][1]] == ["a3"]


def test_an_upload_goes_to_immich_under_the_album_owners_key(con):
    """An asset owned by somebody else cannot be added to the album, so the
    uploader's own key is the wrong one to use even when they have one."""
    link(con)
    photos.set_key(con, 2, "ilona-key")
    photos.add_upload(con, 1, "sunset.jpg", b"\xff\xd8data")
    assert photos.count(con, 1) == 4
    assert photos.may_serve(con, 1, "asset-1")


def test_unlinking_keeps_the_album_and_forgets_the_assets(con):
    """hmtrip has no delete permission and must never be the thing that loses a
    photo. Unlink is a local forget."""
    link(con)
    photos.unlink(con, 1)
    assert photos.album_of(con, 1) is None
    assert photos.count(con, 1) == 0
    assert len(FakeImmich.store["alb1"]) == 3, "Immich is untouched"


def test_a_trip_with_no_key_cannot_be_synced(con):
    photos.link(con, 1, 1, "alb1", "Spain 2026")
    with pytest.raises(immich.ImmichError):
        photos.sync(con, 1)


# --- the local store ------------------------------------------------------
#
# The default. hmtrip has to work with no other service running, so these
# tests do not stub anything — the files are real and so are the thumbnails.

def jpeg_with_exif(taken: str = "2026:08:17 09:30:00",
                   gps: bool = True, size: tuple[int, int] = (64, 48),
                   orientation: int = 1) -> bytes:
    """A tiny real JPEG carrying a real Exif block.

    Built rather than checked in, and built with the tools the image already
    has: a fixture that only exercised our own parser would prove nothing about
    what a camera writes.
    """
    import struct
    import subprocess
    w, h = size
    ppm = f"P6\n{w} {h}\n255\n".encode() + bytes([90, 140, 200] * w * h)
    body = subprocess.run(["cjpeg", "-quality", "80"], input=ppm,
                          capture_output=True, check=True).stdout

    date = taken.encode() + b"\x00"
    lat = struct.pack("<IIIIII", 36, 1, 43, 1, 12, 1)      # 36°43'12" N
    lon = struct.pack("<IIIIII", 4, 1, 25, 1, 12, 1)       #  4°25'12" W

    # Offsets are computed, not guessed: every IFD is sized from its own entry
    # count, and the data area starts after the last of them.
    ifd0_at = 8
    ifd0_size = 2 + 12 * 3 + 4
    exif_at = ifd0_at + ifd0_size
    exif_size = 2 + 12 * 1 + 4
    gps_at = exif_at + exif_size
    gps_size = 2 + 12 * 4 + 4
    date_at = gps_at + gps_size
    lat_at = date_at + len(date)
    lon_at = lat_at + len(lat)

    def entry(tag, typ, count, payload):
        return struct.pack("<HHI", tag, typ, count) + payload

    def ifd(entries):
        return (struct.pack("<H", len(entries)) + b"".join(entries)
                + struct.pack("<I", 0))

    ifd0 = ifd([entry(0x0112, 3, 1, struct.pack("<HH", orientation, 0)),
                entry(0x8769, 4, 1, struct.pack("<I", exif_at)),
                entry(0x8825, 4, 1, struct.pack("<I", gps_at))])
    exif_ifd = ifd([entry(0x9003, 2, len(date), struct.pack("<I", date_at))])
    gps_ifd = ifd([entry(0x0001, 2, 2, b"N\x00\x00\x00"),
                   entry(0x0002, 5, 3, struct.pack("<I", lat_at)),
                   entry(0x0003, 2, 2, b"W\x00\x00\x00"),
                   entry(0x0004, 5, 3, struct.pack("<I", lon_at))])
    tiff = (b"II*\x00" + struct.pack("<I", ifd0_at) + ifd0 + exif_ifd + gps_ifd
            + date + lat + lon)
    if not gps:
        tiff = (b"II*\x00" + struct.pack("<I", ifd0_at)
                + ifd([entry(0x0112, 3, 1, struct.pack("<HH", orientation, 0)),
                       entry(0x8769, 4, 1, struct.pack("<I", exif_at))])
                + b"\x00" * 12 + exif_ifd + b"\x00" * gps_size + date)
    app1 = b"Exif\x00\x00" + tiff
    return (body[:2] + b"\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1
            + body[2:])


def local(c, tmp, monkeypatch):
    from app import photos as p
    monkeypatch.setattr(p, "PHOTOS_DIR", tmp / "photos")
    return p.start_local(c, 1, 1, "Spain 2026")


@needs_jpeg_tools
def test_a_local_gallery_needs_nothing_connected(con, tmp_path, monkeypatch):
    """The default, and the reason it is the default: no key, no server, no
    network — a household without Immich still gets a gallery."""
    album = local(con, tmp_path, monkeypatch)
    assert album.is_local
    photos.add_upload(con, 1, "beach.jpg", jpeg_with_exif())
    assert photos.count(con, 1) == 1
    assert photos.may_serve(con, 1, photos.assets(con, 1)[0]["asset_id"])


@needs_jpeg_tools
def test_the_day_and_place_come_out_of_the_file(con, tmp_path, monkeypatch):
    """There is no server to ask for a local photo, and upload time is not when
    the photo was taken — the answer is in the file's own Exif."""
    local(con, tmp_path, monkeypatch)
    photos.add_upload(con, 1, "beach.jpg", jpeg_with_exif())
    row = photos.assets(con, 1)[0]
    assert row["taken_at"].startswith("2026-08-17T09:30")
    assert row["lat"] == pytest.approx(36.72, abs=0.01)
    assert row["lon"] == pytest.approx(-4.42, abs=0.01)
    assert (row["width"], row["height"]) == (64, 48)


@needs_jpeg_tools
def test_the_same_photo_twice_is_one_photo(con, tmp_path, monkeypatch):
    """Sent from the phone and again from the laptop. Content-addressed, like
    the document store, so the family sees one copy."""
    local(con, tmp_path, monkeypatch)
    data = jpeg_with_exif()
    _, first = photos.add_upload(con, 1, "beach.jpg", data)
    _, second = photos.add_upload(con, 1, "beach-copy.jpg", data)
    assert (first, second) == (False, True)
    assert photos.count(con, 1) == 1


@needs_jpeg_tools
def test_a_thumbnail_is_made_and_cached(con, tmp_path, monkeypatch):
    """A gallery that serves originals is not a gallery: twelve 4 MB photos
    over a hotel wifi is a minute of blank squares."""
    local(con, tmp_path, monkeypatch)
    photos.add_upload(con, 1, "beach.jpg", jpeg_with_exif(size=(1200, 900)))
    asset = photos.assets(con, 1)[0]["asset_id"]
    path, ctype = photos.local_file(con, 1, asset, "thumbnail")
    assert ctype == "image/jpeg" and path.exists()
    assert path.stat().st_size < len(jpeg_with_exif(size=(1200, 900)))
    assert ".cache" in str(path), "cached beside the original, safe to wipe"
    again, _ = photos.local_file(con, 1, asset, "thumbnail")
    assert again == path


@needs_jpeg_tools
def test_an_original_is_served_untouched(con, tmp_path, monkeypatch):
    local(con, tmp_path, monkeypatch)
    data = jpeg_with_exif()
    photos.add_upload(con, 1, "beach.jpg", data)
    asset = photos.assets(con, 1)[0]["asset_id"]
    path, _ = photos.local_file(con, 1, asset, "original")
    assert path.read_bytes() == data


@needs_jpeg_tools
def test_a_local_photo_can_be_deleted_and_an_immich_one_cannot(con, tmp_path,
                                                               monkeypatch):
    local(con, tmp_path, monkeypatch)
    photos.add_upload(con, 1, "beach.jpg", jpeg_with_exif())
    asset = photos.assets(con, 1)[0]["asset_id"]
    stored = pathlib.Path(photos.assets(con, 1)[0]["stored_path"])
    assert photos.delete_local(con, 1, asset) is True
    assert not stored.exists() and photos.count(con, 1) == 0

    photos.set_key(con, 1, "good-key")
    photos.link(con, 1, 1, "alb1", "Spain 2026")
    photos.sync(con, 1)
    assert photos.delete_local(con, 1, "a1") is False, "not ours to delete"


@needs_jpeg_tools
def test_unlinking_a_local_gallery_is_refused(con, tmp_path, monkeypatch):
    """It would orphan the files — deletion with extra steps."""
    local(con, tmp_path, monkeypatch)
    photos.add_upload(con, 1, "beach.jpg", jpeg_with_exif())
    with pytest.raises(immich.ImmichError):
        photos.unlink(con, 1)
    assert photos.count(con, 1) == 1


def test_a_file_we_cannot_shrink_is_still_served(con, tmp_path, monkeypatch):
    """HEIC needs libheif and a video frame needs ffmpeg; neither is going into
    an internet-facing image for a thumbnail. The file itself still works."""
    local(con, tmp_path, monkeypatch)
    photos.add_upload(con, 1, "clip.mov", b"\x00\x00\x00\x14ftypqt  fake")
    asset = photos.assets(con, 1)[0]["asset_id"]
    assert photos.assets(con, 1)[0]["kind"] == "VIDEO"
    path, ctype = photos.local_file(con, 1, asset, "thumbnail")
    assert path.exists() and "video" in ctype


def test_the_immich_address_is_per_account(con):
    """"The Immich instance" is not a property of hmtrip: the ConfigMap holds a
    default, not a law."""
    assert photos.base_for(con, 1) == immich.BASE
    photos.set_base(con, 1, "http://10.0.0.9:2283/")
    assert photos.base_for(con, 1) == "http://10.0.0.9:2283"
    photos.set_key(con, 1, "good-key")
    assert photos.client_for(con, 1).base == "http://10.0.0.9:2283"


@needs_jpeg_tools
def test_a_sideways_photo_is_stored_upright(con, tmp_path, monkeypatch):
    """Orientation is the common case, not an edge case: in this household's
    own library 32,873 photographs are orientation 6 against 30,719 upright.

    A thumbnail carries no Exif of its own — the browser honours the tag on an
    original and has nothing to honour on a re-encoded copy — so the rotation
    has to be baked into the pixels.
    """
    from app import exif, thumbs
    local(con, tmp_path, monkeypatch)
    tall = jpeg_with_exif(size=(100, 40), orientation=6)      # 100x40, rotate 90
    assert exif.read(tall)["orientation"] == 6
    photos.add_upload(con, 1, "sideways.jpg", tall)
    asset = photos.assets(con, 1)[0]["asset_id"]
    path, _ = photos.local_file(con, 1, asset, "thumbnail")
    turned = exif.read(path.read_bytes())
    assert turned["height"] > turned["width"], \
        "the thumbnail is portrait because the pixels were turned"
    # `jpegtran -trim` drops the partial MCU at the edge, so a dimension that is
    # not a multiple of 16 loses up to 16 pixels. On a 4000-pixel photograph
    # that is invisible; on this 40-pixel fixture it is a fifth, which is why
    # the assertion is a bound and not an equality.
    assert 24 <= turned["width"] <= 40 and turned["height"] == 100
    assert turned["orientation"] == 1, "and it needs no tag to be read right"


@needs_jpeg_tools
def test_an_upright_photo_is_not_turned(con, tmp_path, monkeypatch):
    from app import exif
    local(con, tmp_path, monkeypatch)
    photos.add_upload(con, 1, "flat.jpg", jpeg_with_exif(size=(100, 40)))
    asset = photos.assets(con, 1)[0]["asset_id"]
    path, _ = photos.local_file(con, 1, asset, "thumbnail")
    meta = exif.read(path.read_bytes())
    assert meta["width"] > meta["height"]


@needs_jpeg_tools
def test_a_copy_made_by_an_older_pipeline_is_not_served(con, tmp_path, monkeypatch):
    """The bug this prevents: rotation was added while thumbnails made before
    it were already cached, and a cached copy is never regenerated — so one
    photograph showed sideways in the grid and upright in the viewer, which
    looks exactly like a broken rotation.
    """
    from app import thumbs
    local(con, tmp_path, monkeypatch)
    photos.add_upload(con, 1, "beach.jpg", jpeg_with_exif(size=(120, 60)))
    asset = photos.assets(con, 1)[0]["asset_id"]
    path, _ = photos.local_file(con, 1, asset, "thumbnail")
    assert path.name.endswith(f"-v{thumbs.VERSION}.jpg"), "the copy is versioned"

    stale = path.parent / f"{asset}-thumbnail-v{thumbs.VERSION - 1}.jpg"
    stale.write_bytes(b"whatever an older pipeline produced")
    again, _ = photos.local_file(con, 1, asset, "thumbnail")
    assert again == path, "the older copy is ignored, not served"


@needs_jpeg_tools
def test_the_nightly_job_warms_active_trips_and_sweeps_the_rest(con, tmp_path,
                                                                monkeypatch):
    """It is housekeeping, not correctness: copies are made on demand anyway.
    What it buys is that the first person into a gallery after a pipeline
    change does not pay for every thumbnail at once, on a phone."""
    from app import maintenance, thumbs
    local(con, tmp_path, monkeypatch)
    photos.add_upload(con, 1, "beach.jpg", jpeg_with_exif(size=(200, 150)))
    asset = photos.assets(con, 1)[0]["asset_id"]
    cache = (tmp_path / "photos" / "1" / ".cache")

    # Litter: a copy from an older pipeline, and one for an asset that is gone.
    cache.mkdir(parents=True, exist_ok=True)
    (cache / f"{asset}-thumbnail-v{thumbs.VERSION - 1}.jpg").write_bytes(b"old")
    (cache / f"deadbeef-thumbnail-v{thumbs.VERSION}.jpg").write_bytes(b"orphan")

    report = maintenance.run_once(con, log=lambda *a: None)
    assert report["trips"] == 1
    assert report["generated"] == 1, "the thumbnail was made ahead of time"
    assert report["swept"] == 2, "the stale version and the orphan are gone"
    assert (cache / f"{asset}-thumbnail-v{thumbs.VERSION}.jpg").exists()
    assert not (cache / f"deadbeef-thumbnail-v{thumbs.VERSION}.jpg").exists()


def test_the_nightly_job_leaves_archived_trips_alone(con, tmp_path, monkeypatch):
    """An archived trip is finished. Regenerating its thumbnails every night is
    work nobody asked for, and they are still made if anyone opens it."""
    from app import maintenance
    local(con, tmp_path, monkeypatch)
    con.execute("UPDATE trips SET archived=1 WHERE id=1")
    con.commit()
    assert maintenance.run_once(con, log=lambda *a: None)["trips"] == 0


def test_a_row_whose_file_vanished_is_reported_not_deleted(con, tmp_path,
                                                           monkeypatch):
    """Deleting data because a mount was not ready is a worse failure than a
    broken tile."""
    from app import maintenance
    local(con, tmp_path, monkeypatch)
    photos.add_upload(con, 1, "beach.jpg", b"not an image")
    pathlib.Path(photos.assets(con, 1)[0]["stored_path"]).unlink()
    report = maintenance.run_once(con, log=lambda *a: None)
    assert report["missing_files"] == 1
    assert photos.count(con, 1) == 1, "the row stays"


def test_no_deployment_address_is_a_code_default():
    """hmkit blocks/oss.md: a stranger's install must not reach for one house's
    Immich. The stack file sets the address; the built-in value is empty."""
    src = pathlib.Path(immich.__file__).read_text()
    assert 'os.environ.get("HMTRIP_IMMICH_URL", "")' in src
    assert 'os.environ.get("HMTRIP_IMMICH_WEB", "")' in src


def test_calendar_uid_uses_the_deployment_host(monkeypatch):
    from app.export import calendar
    monkeypatch.delenv("HMTRIP_PASSKEY_RP", raising=False)
    assert calendar._uid_host() == "hmtrip.invalid"
    monkeypatch.setenv("HMTRIP_PASSKEY_RP", "trip.example.org")
    assert calendar._uid_host() == "trip.example.org"
