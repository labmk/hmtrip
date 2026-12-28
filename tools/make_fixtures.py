#!/usr/bin/env python3
"""Generate the synthetic test corpus.

The original fixtures were real family documents — a live apartment door PIN,
booking references, per-passenger ticket numbers, an address and the children's
ages. Useful as a specification, unacceptable in a repository intended to be
published, and deleting them later would not help because git history keeps
everything.

So the corpus is synthesised instead, preserving exactly the properties the
tests depend on and nothing else:

  * rail:    schema.org JSON-LD, the format real confirmation emails embed and
             the generic KItinerary extractor reads. No Aztec barcode is forged
             — that would mean signing something, and the barcode is only a
             transport for this same structure anyway. JSON-LD also carries an
             arrivalTime, which the real Renfe barcode does not expose.
  * lodging: a plain-text confirmation with the *shape* of a real one
             (confirmation number, PIN, check-in/out, party) so the LLM path has
             something honest to read.
  * opaque:  a minimal hand-built PDF with a text layer and no structured data,
             standing in for an iOS print-to-PDF. Proves path A finds nothing
             and path B still has usable text.

**Station UIC codes are deliberately real.** They are public infrastructure
identifiers, not personal data, and keeping them is what makes the
code-resolution tests meaningful rather than circular.

Everything else — names, ticket numbers, confirmation codes, PINs, addresses —
is invented. Any resemblance to a real booking is a bug in this file.
"""
from __future__ import annotations

import json
import zlib
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "tests" / "fixtures"

# Real, public station identifiers. Used so reference lookup is exercised
# against the genuine dataset.
CHAMARTIN = ("uic:7117000", "0017000", 40.472198, -3.682219)
SOROLLA = ("uic:7103216", "0003216", 39.460498, -0.382306)
ZAMBRANO = ("uic:7154413", "0054413", 36.711700, -4.431940)
ATOCHA = ("uic:7160000", "0060000", 40.405799, -3.689690)


def rail(train: str, dep: str, arr: str, frm, to, coach: str,
         seats: list[str], base_ticket: int, booking_ref: str) -> str:
    """One JSON-LD document holding one reservation per passenger, exactly as a
    multi-passenger confirmation does."""
    records = []
    for i, seat in enumerate(seats):
        records.append({
            "@context": "http://schema.org",
            "@type": "TrainReservation",
            "reservationNumber": booking_ref,
            "reservedTicket": {
                "@type": "Ticket",
                "ticketNumber": str(base_ticket + i),
                "ticketedSeat": {"@type": "Seat", "seatNumber": seat,
                                 "seatSection": coach},
            },
            "reservationFor": {
                "@type": "TrainTrip",
                "trainNumber": train,
                "departureTime": dep,
                "arrivalTime": arr,
                "departureStation": {
                    "@type": "TrainStation", "name": frm[1], "identifier": frm[0],
                    "geo": {"@type": "GeoCoordinates", "latitude": frm[2],
                            "longitude": frm[3]}},
                "arrivalStation": {
                    "@type": "TrainStation", "name": to[1], "identifier": to[0],
                    "geo": {"@type": "GeoCoordinates", "latitude": to[2],
                            "longitude": to[3]}},
            },
        })
    blocks = "\n".join(
        f'<script type="application/ld+json">{json.dumps(r)}</script>'
        for r in records)
    return (f"<html><head>{blocks}</head><body>"
            f"<p>Synthetic rail confirmation {booking_ref} — train {train}</p>"
            f"</body></html>\n")


def minimal_pdf(lines: list[str]) -> bytes:
    """A one-page PDF with a Helvetica text layer, built by hand.

    Hand-built rather than via a library so the corpus has no build dependency.
    It is deliberately unsophisticated: the point is a document with readable
    text and no structured metadata whatsoever.
    """
    content = "BT /F1 11 Tf 1 0 0 1 40 780 Tm 14 TL\n"
    for line in lines:
        esc = line.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
        content += f"({esc}) Tj T*\n"
    content += "ET"
    stream = zlib.compress(content.encode("latin-1", "replace"))

    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(stream) + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += (b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objs) + 1, xref))
    return bytes(out)


LODGING_TEXT = [
    "SYNTHETIC BOOKING CONFIRMATION",
    "",
    "Property: Apartamentos Sinteticos - Ciudad Ejemplo",
    "Address: Calle Falsa 123, Distrito Centro, 29000 Ciudad Ejemplo, Spain",
    "Phone: +34 600 000 000",
    "GPS Coordinates: N 036 43.000, W 004 25.000",
    "",
    "CONFIRMATION NUMBER: 1234.567.890",
    "PIN CODE: 0000",
    "",
    "CHECK-IN   14 AUGUST 2026  Friday   from 15:00",
    "CHECK-OUT  17 AUGUST 2026  Monday   until 11:00",
    "",
    "YOUR GROUP: 3 adults, 2 children (4 and 6 years old)",
    "PRICE: EUR 1,000.00 including 10% VAT",
    "",
    "This confirmation contains no barcode and no structured metadata,",
    "which is the point: it stands in for a print-to-PDF from a phone.",
]


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)

    (OUT / "synthetic_rail_madrid_valencia.html").write_text(rail(
        "06132", "2026-08-21T13:30:00+02:00", "2026-08-21T15:24:00+02:00",
        CHAMARTIN, SOROLLA, "005",
        ["09C", "10C", "10D", "11C", "11D"], 1000000000001, "SYNVLC"))

    (OUT / "synthetic_rail_malaga_madrid.html").write_text(rail(
        "06021", "2026-08-17T11:34:00+02:00", "2026-08-17T14:22:00+02:00",
        ZAMBRANO, ATOCHA, "004",
        ["05A", "05B", "05C", "06A", "06B"], 2000000000001, "SYNMAD"))

    (OUT / "synthetic_lodging_confirmation.pdf").write_bytes(minimal_pdf(LODGING_TEXT))
    (OUT / "synthetic_lodging_confirmation.txt").write_text("\n".join(LODGING_TEXT) + "\n")

    for p in sorted(OUT.iterdir()):
        print(f"  {p.name}  ({p.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
