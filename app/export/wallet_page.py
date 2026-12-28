"""A wallet pass, printed as a pass.

Until now a `.pkpass` in the kit got an apology page: "add it to Apple Wallet".
That is exactly backwards for the document the kit exists for — the phone with
Wallet on it is the thing that has died, and the printed pass is the fallback.
So the pass is rendered: its issuer, its fields in the groups the issuer put
them in, and **the barcode itself**.

**The barcode is the whole feature.** Every pass in the real corpus is
`PKBarcodeFormatAztec` — Ryanair's at 133 characters, iryo's at 542 — and a
printed boarding pass without a scannable code is a piece of paper with a name
on it. `aztec_code_generator` (MIT, pure Python, 868 lines) produces the module
matrix; it is drawn straight into the PDF as filled squares, so the symbol is
vector-crisp at any zoom rather than a rasterised photograph of a barcode.

The message encoding matters and is stated per pass: iryo's is `iso-8859-1`,
Ryanair's is `UTF-8`. Encoding the bytes wrong produces a symbol that scans
cleanly and decodes to the wrong string, which is worse than one that does not
scan at all — the gate reads *something* and rejects it.

Labels come out of the pass's own `.strings` table: the issuers that matter
here put identifiers in `pass.json` and the display text beside it, so without
that table the page prints variable names.

QR and PDF417 passes fall back to the fields and the raw message: those
symbologies are not implemented, and a plausible-looking wrong barcode is not
an acceptable substitute for saying so.
"""
from __future__ import annotations

import json
import re
import zipfile
from functools import lru_cache
from pathlib import Path

# Field groups in the order a pass shows them.
GROUPS = ("headerFields", "primaryFields", "secondaryFields",
          "auxiliaryFields", "backFields")

TRANSIT = {
    "PKTransitTypeAir": "Flight", "PKTransitTypeTrain": "Train",
    "PKTransitTypeBus": "Bus", "PKTransitTypeBoat": "Ferry",
    "PKTransitTypeGeneric": "Journey",
}


# Apple's .strings format quotes the key only when it needs to: Ryanair quotes
# every key, iryo quotes none (`label_seat = "SEAT";`). Accepting only the
# quoted form left every iryo label reading "label seat".
_STRING = re.compile(r'^\s*(?:"((?:[^"\\]|\\.)*)"|([A-Za-z0-9_.\-]+))\s*=\s*'
                     r'"((?:[^"\\]|\\.)*)"\s*;', re.M)


def strings(z: zipfile.ZipFile, lang: str = "en") -> dict[str, str]:
    """The pass's own localisation table, for `<lang>.lproj/pass.strings`.

    **Without this the page prints the issuer's variable names.** Ryanair does
    not put display text in `pass.json` at all — every label, and several
    values, are keys like `departure_time_label` and `smallbag_label` that
    Wallet resolves against this table. Rendering them raw produced a page
    reading "queue name label: queue_other", which is not a boarding pass.

    Falls back to any language present, because an unlocalised word in Spanish
    beats an identifier in no language.
    """
    names = [n for n in z.namelist() if n.endswith(".lproj/pass.strings")]
    if not names:
        return {}
    chosen = next((n for n in names if n.startswith(f"{lang}.")), names[0])
    raw = z.read(chosen)
    # Apple's spec says UTF-16; issuers ship UTF-8 with a BOM just as often.
    text = (raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff")
            else raw.decode("utf-8-sig", "replace"))
    return {(quoted or bare): v.replace('\\"', '"').replace("\\n", " ")
            for quoted, bare, v in _STRING.findall(text)}


def read(path: Path) -> dict | None:
    """pass.json, its localisation table and the logo, or None if not a pass."""
    try:
        with zipfile.ZipFile(path) as z:
            # utf-8-sig: a BOM in front of `{` makes json.loads fail outright,
            # and several issuers ship one.
            data = json.loads(z.read("pass.json").decode("utf-8-sig", "replace"))
            table = strings(z)
            logo = None
            for name in ("logo@2x.png", "logo.png", "icon@2x.png", "icon.png"):
                if name in z.namelist():
                    logo = z.read(name)
                    break
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    return {"pass": data, "logo": logo, "strings": table}


@lru_cache(maxsize=256)
def _aztec(payload: bytes) -> tuple[tuple[int, ...], ...]:
    """Kept, because finding the smallest symbol takes about 130 ms and a pass never changes."""
    from aztec_code_generator import AztecCode
    return tuple(tuple(1 if cell else 0 for cell in row) for row in AztecCode(payload).matrix)


def barcode(data: dict) -> tuple[list[list[int]] | None, str, str]:
    """The Aztec module matrix for this pass, its format and its message.

    Returns (matrix|None, format, message). A None matrix with a non-empty
    message means the symbology is one we do not draw — the message is still
    printed, because an agent can key it in and a wrong symbol cannot be
    un-scanned.
    """
    codes = data.get("barcodes") or ([data["barcode"]] if data.get("barcode") else [])
    if not codes:
        return None, "", ""
    code = codes[0]
    fmt = str(code.get("format", ""))
    message = str(code.get("message", ""))
    if not message or "Aztec" not in fmt:
        return None, fmt, message
    try:
        encoding = str(code.get("messageEncoding") or "iso-8859-1")
        # Encode to the bytes the issuer said, then hand those bytes over: a
        # symbol built from the wrong encoding scans perfectly and decodes to
        # the wrong string, which the gate rejects with no clue why.
        payload = message.encode(encoding, errors="replace")
        return [list(row) for row in _aztec(payload)], fmt, message
    except Exception:
        return None, fmt, message


def _when(value: str, field: dict) -> str:
    """Render an ISO value the way the pass says to show it.

    A pass often carries the same instant twice — once as `departTime` with
    `timeStyle` set and once as `departDate` with `dateStyle` set — because
    Wallet shows one as a time and the other as a date. Printing the raw value
    both times gives two identical lines with different labels, which reads as
    a bug in the ticket rather than in the renderer. `ignoresTimeZone` is why
    nothing here converts: the issuer means the local clock at the airport.
    """
    date, _, clock = value[:16].replace("Z", "").partition("T")
    if not clock:
        return value
    show_date = field.get("dateStyle", "PKDateStyleShort") != "PKDateStyleNone"
    show_time = field.get("timeStyle", "PKDateStyleShort") != "PKDateStyleNone"
    if show_date and show_time:
        return f"{date} {clock}"
    return clock if show_time else date


def fields(data: dict, table: dict[str, str] | None = None) -> list[tuple[str, str, str]]:
    """(group, label, value) for everything the pass carries, in pass order.

    Both halves go through the localisation table: an issuer that keys its
    labels usually keys some values too (`"value": "smallbag_label"`).
    """
    table = table or {}
    body = None
    for style in ("boardingPass", "eventTicket", "coupon", "storeCard", "generic"):
        if isinstance(data.get(style), dict):
            body = data[style]
            break
    if body is None:
        return []
    out: list[tuple[str, str, str]] = []
    for group in GROUPS:
        for f in body.get(group) or []:
            if not isinstance(f, dict) or f.get("value") in (None, ""):
                continue
            key = str(f.get("label") or f.get("key") or "")
            label = table.get(key, key.replace("_", " "))
            value = str(f["value"])
            value = table.get(value, value)
            # Wallet writes times as ISO with a zone it tells you to ignore.
            if len(value) >= 16 and value[4] == "-" and "T" in value:
                value = _when(value, f)
            out.append((group, label.strip(), value))
    return out


# The transit type as one of this app's own icon names, so a pass can be shown
# with the same glyph the timeline uses for the same journey. A pass that is
# not transit at all (an event ticket, a coupon) is a document.
ICON_FOR = {
    "PKTransitTypeAir": "flight", "PKTransitTypeTrain": "train",
    "PKTransitTypeBus": "bus", "PKTransitTypeBoat": "ferry",
    "PKTransitTypeGeneric": "transfer",
}


def icon_name(data: dict) -> str:
    body = data.get("boardingPass")
    if isinstance(body, dict):
        return ICON_FOR.get(str(body.get("transitType", "")), "transfer")
    return "docref"


def operator(data: dict) -> str:
    """Who runs it — the half of the title a glyph cannot say."""
    return str(data.get("organizationName") or "").strip()


def title(data: dict) -> str:
    body = data.get("boardingPass") or {}
    kind = TRANSIT.get(str(body.get("transitType", "")), "Pass")
    org = str(data.get("organizationName") or "").strip()
    return f"{kind} — {org}" if org else kind
