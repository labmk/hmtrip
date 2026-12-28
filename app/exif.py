"""When and where a photograph was taken, read out of the file itself.

A gallery grouped by upload time is a folder with dates on it. The day a photo
was *taken* is what puts it next to the record from the same afternoon, and for
a locally-stored photo there is no server to ask — the answer is in the file.

Deliberately hand-rolled and small: this reads the two things the gallery uses
(`DateTimeOriginal` and the GPS pair) plus the pixel size, and ignores the rest
of TIFF. Pulling in an imaging library to learn a timestamp would add a decoder
for every format anyone has ever embedded, in an internet-facing container.

**Orientation is not a curiosity, it is the common case.** In this household's
own library 32,873 photographs are orientation 6 (rotate 90° clockwise) against
30,719 that are upright: a phone held sideways writes the sensor's pixels and a
tag saying which way is up. A thumbnail generated without applying that tag is
sideways, which is how this was found.

**A missing or unparseable value is None, never a guess.** An undated photo is
shown in its own group; inventing a date would file it under a day the family
was somewhere else.
"""
from __future__ import annotations

import struct
from datetime import datetime

# The tags we care about, per IFD.
DATE_TAGS = {0x9003: "original", 0x9004: "digitised", 0x0132: "modified"}
ORIENTATION = 0x0112
GPS_LAT, GPS_LAT_REF = 0x0002, 0x0001
GPS_LON, GPS_LON_REF = 0x0004, 0x0003
EXIF_IFD, GPS_IFD = 0x8769, 0x8825

# Bytes per TIFF type code, indexed by the code itself. 0 = one we skip.
TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8}


def _entries(data: bytes, offset: int, endian: str) -> list[tuple]:
    """(tag, type, count, inline_value, value_offset) for one IFD.

    Both halves are returned because TIFF overloads the same four bytes: for a
    value that fits they ARE the value, and for one that does not they are the
    offset to it. Conflating the two is the classic way to read a date as a
    file position.
    """
    if offset + 2 > len(data):
        return []
    (count,) = struct.unpack_from(endian + "H", data, offset)
    out = []
    for i in range(count):
        at = offset + 2 + i * 12
        if at + 12 > len(data):
            break
        tag, typ, n = struct.unpack_from(endian + "HHI", data, at)
        (inline,) = struct.unpack_from(endian + "I", data, at + 8)
        fits = TYPE_SIZE.get(typ, 0) * n <= 4
        out.append((tag, typ, n, inline, at + 8 if fits else inline))
    return out


def _string(data: bytes, at: int, n: int) -> str:
    return data[at:at + n].split(b"\x00")[0].decode("ascii", "replace").strip()


def _rationals(data: bytes, at: int, n: int, endian: str) -> list[float]:
    out = []
    for i in range(n):
        try:
            num, den = struct.unpack_from(endian + "II", data, at + i * 8)
        except struct.error:
            break
        out.append(num / den if den else 0.0)
    return out


def _degrees(parts: list[float], ref: str) -> float | None:
    """DMS triple plus a hemisphere letter -> signed degrees."""
    if len(parts) < 3:
        return None
    value = parts[0] + parts[1] / 60 + parts[2] / 3600
    if ref.upper() in ("S", "W"):
        value = -value
    return round(value, 6)


def read(data: bytes) -> dict:
    """{'taken_at': datetime|None, 'lat': float|None, 'lon': float|None,
        'width': int|None, 'height': int|None} — never raises."""
    out: dict = {"taken_at": None, "lat": None, "lon": None,
                 "width": None, "height": None, "orientation": 1}
    try:
        out.update(_size(data))
        app1 = _app1(data)
        if app1 is None:
            return out
        tiff = app1[6:]                       # past "Exif\0\0"
        if tiff[:2] not in (b"II", b"MM"):
            return out
        endian = "<" if tiff[:2] == b"II" else ">"
        (first,) = struct.unpack_from(endian + "I", tiff, 4)

        dates: dict[str, str] = {}
        gps: dict[int, tuple] = {}
        stack = [first]
        seen = set()
        while stack:
            at = stack.pop()
            if at in seen or at <= 0 or at >= len(tiff):
                continue
            seen.add(at)
            for tag, typ, n, inline, value_at in _entries(tiff, at, endian):
                if tag == EXIF_IFD and typ == 4:
                    stack.append(inline)         # a pointer's value is inline
                elif tag == GPS_IFD and typ == 4:
                    for g in _entries(tiff, inline, endian):
                        gps[g[0]] = (g[1], g[2], g[4])
                elif tag == ORIENTATION and typ == 3:
                    (value,) = struct.unpack_from(endian + "H", tiff, value_at)
                    if 1 <= value <= 8:
                        out["orientation"] = value
                elif tag in DATE_TAGS and typ == 2:
                    dates[DATE_TAGS[tag]] = _string(tiff, value_at, n)

        for key in ("original", "digitised", "modified"):
            stamp = dates.get(key)
            if stamp:
                try:
                    out["taken_at"] = datetime.strptime(stamp[:19], "%Y:%m:%d %H:%M:%S")
                    break
                except ValueError:
                    continue

        if GPS_LAT in gps and GPS_LON in gps:
            _, n, at = gps[GPS_LAT]
            lat = _degrees(_rationals(tiff, at, n, endian),
                           _string(tiff, gps.get(GPS_LAT_REF, (0, 0, 0))[2], 2))
            _, n, at = gps[GPS_LON]
            lon = _degrees(_rationals(tiff, at, n, endian),
                           _string(tiff, gps.get(GPS_LON_REF, (0, 0, 0))[2], 2))
            # 0,0 is in the Atlantic and is what a camera writes when it has no
            # fix; a pin there is worse than no pin.
            if lat is not None and lon is not None and (lat or lon):
                out["lat"], out["lon"] = lat, lon
    except Exception:                                          # noqa: BLE001
        return out
    return out


def _app1(data: bytes) -> bytes | None:
    """The Exif APP1 segment of a JPEG, if there is one."""
    if data[:2] != b"\xff\xd8":
        return None
    i = 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        (length,) = struct.unpack_from(">H", data, i + 2)
        body = data[i + 4:i + 2 + length]
        if marker == 0xE1 and body[:6] == b"Exif\x00\x00":
            return body
        if marker == 0xDA:            # start of scan: metadata is behind us
            return None
        i += 2 + length
    return None


def _size(data: bytes) -> dict:
    """Pixel dimensions from the JPEG or PNG header."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = struct.unpack_from(">II", data, 16)
        return {"width": w, "height": h}
    if data[:2] != b"\xff\xd8":
        return {}
    i = 2
    while i + 9 <= len(data):
        if data[i] != 0xFF:
            return {}
        marker = data[i + 1]
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        (length,) = struct.unpack_from(">H", data, i + 2)
        # Every SOFn carries the size except the ones that are not frames.
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            h, w = struct.unpack_from(">HH", data, i + 5)
            return {"width": w, "height": h}
        i += 2 + length
    return {}
