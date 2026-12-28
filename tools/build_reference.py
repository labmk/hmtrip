#!/usr/bin/env python3
"""Compile the code→place reference database.

Run at image build time (and whenever the upstream data is refreshed):

    python3 tools/build_reference.py            # fetch + compile
    python3 tools/build_reference.py --offline  # compile from ./cache

The result, `data/reference.sqlite`, is committed, so an image build fetches nothing.

Sources:
  trainline-eu/stations  (ODbL 1.0)      — European rail, UIC codes; the `stations` table
                                          stays under the ODbL (THIRD-PARTY.md)
  OurAirports            (public domain) — worldwide airports, IATA/ICAO
"""
from __future__ import annotations

import argparse
import csv
import io
import sqlite3
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "cache"
OUT = ROOT / "data" / "reference.sqlite"

STATIONS_URL = "https://raw.githubusercontent.com/trainline-eu/stations/master/stations.csv"
AIRPORTS_URL = "https://davidmegginson.github.io/ourairports-data/airports.csv"

SCHEMA = """
DROP TABLE IF EXISTS stations;
CREATE TABLE stations (
    uic TEXT, uic_national TEXT, name TEXT NOT NULL,
    lat REAL, lng REAL, timezone TEXT, country TEXT
);
CREATE INDEX idx_stations_uic ON stations(uic);
CREATE INDEX idx_stations_nat ON stations(uic_national);

DROP TABLE IF EXISTS airports;
CREATE TABLE airports (
    iata TEXT, icao TEXT, name TEXT NOT NULL,
    lat REAL, lng REAL, timezone TEXT, country TEXT,
    -- The city, which is what a person calls the place. "Málaga-Costa del Sol
    -- Airport" is the airport's name; "Málaga" is where you are going.
    municipality TEXT,
    -- ISO 3166-2 of the airport (DE-BY), and 1 for a large or medium airport
    -- with scheduled service: the Deals page's home airports and the state
    -- for school holidays are derived from the household's home with these
    -- (app/deals.py, hmtrip#128).
    region TEXT, scheduled INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_airports_iata ON airports(iata);
"""


def fetch(url: str, dest: Path, offline: bool) -> str:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if offline or dest.exists():
        if not dest.exists():
            sys.exit(f"--offline but {dest} is missing")
        return dest.read_text("utf-8", "replace")
    print(f"fetching {url}")
    with urllib.request.urlopen(url, timeout=180) as r:
        body = r.read().decode("utf-8", "replace")
    dest.write_text(body)
    return body


def num(v: str | None) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except ValueError:
        return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true")
    args = ap.parse_args()

    OUT.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(OUT)
    con.executescript(SCHEMA)

    body = fetch(STATIONS_URL, CACHE / "stations.csv", args.offline)
    rows = 0
    for r in csv.DictReader(io.StringIO(body), delimiter=";"):
        uic = (r.get("uic") or "").strip()
        name = (r.get("name") or "").strip()
        if not name or not uic:
            continue
        # Operators often print the national code without the two-digit country
        # prefix (Renfe shows 0017000 for UIC 7117000), so index both forms.
        con.execute(
            "INSERT INTO stations VALUES(?,?,?,?,?,?,?)",
            (uic, uic[2:].lstrip("0") if len(uic) > 2 else uic, name,
             num(r.get("latitude")), num(r.get("longitude")),
             (r.get("time_zone") or "").strip() or None,
             (r.get("country") or "").strip() or None))
        rows += 1
    print(f"  stations: {rows}")

    body = fetch(AIRPORTS_URL, CACHE / "airports.csv", args.offline)
    rows = 0
    for r in csv.DictReader(io.StringIO(body)):
        iata = (r.get("iata_code") or "").strip()
        if not iata:
            continue
        con.execute(
            "INSERT INTO airports VALUES(?,?,?,?,?,?,?,?,?,?)",
            (iata, (r.get("ident") or "").strip(), (r.get("name") or "").strip(),
             num(r.get("latitude_deg")), num(r.get("longitude_deg")), None,
             (r.get("iso_country") or "").strip() or None,
             (r.get("municipality") or "").strip() or None,
             (r.get("iso_region") or "").strip() or None,
             int(r.get("scheduled_service") == "yes"
                 and r.get("type") in ("large_airport", "medium_airport"))))
        rows += 1
    print(f"  airports: {rows}")

    con.commit()
    con.execute("VACUUM")
    con.close()
    print(f"wrote {OUT} ({OUT.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
