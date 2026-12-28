"""Timeline assembly and gap detection.

The timeline is the product. Everything else — ingest, two extraction paths,
reference data — exists to make this view correct.

Gap detection is not a nicety bolted on afterwards. The corpus that specified
this tool contains four unaccounted nights and an arrive-at-Atocha /
depart-from-Chamartín mismatch, and no existing tool mentioned either. A
timeline that renders what you gave it and stays quiet about what is missing is
decoration: the whole value is noticing that a night has no bed.

Every gap carries a `remedy` naming the two ways out — import the missing
document, or add/alter the record by hand — because a warning with no next
action is just anxiety.
"""
from __future__ import annotations

import sqlite3
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .extract import reconcile
from .model import ACTIVITY, LODGING, TRANSPORT, no_time_of_day

Severity = Literal["info", "warn", "error"]


@dataclass
class Entry:
    item_id: int
    kind: str
    ref: str
    start: datetime | None
    end: datetime | None
    title: str
    fields: dict[str, Any]

    @property
    def duration(self) -> timedelta | None:
        """How long it takes — across ZONES, not across clocks.

        A ticket states two wall clocks, one in each city, and subtracting them
        is only right while both are in the same zone. Live, and the report
        that found it: HH-492 leaves Frankfurt 14:50 and lands in Tashkent
        00:10 the next morning, which the card printed as **9h 20m** for a
        6h 20m flight — the three hours are the aircraft crossing +02 into
        +05. The return leg is the same error with the sign reversed and is the
        more dangerous of the two: TAS 09:40 → FRA 13:35 read **3h 55m** for
        nearly seven hours in the air, and a wrong duration that looks
        plausible is one nobody checks.

        Only the arithmetic changes here. Every time this app SHOWS is still
        the local wall clock the document states, because that is what is
        written on the ticket and on the departure board — the zone is how long
        it takes, never what the reader is told the time is.

        Both zones or neither: with one side missing there is nothing to
        convert against, and guessing that the unstated side matches the stated
        one would invent exactly the offset this is here to remove.
        """
        if not (self.start and self.end):
            return None
        out, back = _zone(self.fields, "start_tz"), _zone(self.fields, "end_tz")
        if out and back:
            # BOTH SIDES ARE CONVERTED TO UTC, and that is not belt and braces.
            # Python subtracts two aware datetimes that share a `tzinfo` object
            # by ignoring it — the documented "intra-zone" rule — so a night
            # train leaving Berlin at 01:00 CET and arriving at 05:00 CEST came
            # out as four hours on the rails instead of three. Two zones would
            # have worked; one zone is the case that silently would not.
            return (self.end.replace(tzinfo=back).astimezone(timezone.utc)
                    - self.start.replace(tzinfo=out).astimezone(timezone.utc))
        return self.end - self.start

    @property
    def sort_at(self) -> datetime | None:
        """When this entry takes its place in the day.

        For everything except a stay, that is simply when it starts.

        A STAY SORTS AT THE END OF ITS FIRST DAY. A check-in time is a policy —
        "from 14:00" — and never a statement of when anybody arrived, so
        ordering a stay by it puts the hotel before the journey that brings you
        to it. Live: `train3` arrived in Stuttgart at 11:42, the Paris
        apartment said 14:00, `train4` left Stuttgart at 14:43 — so the chain
        read Stuttgart → Paris → Stuttgart and reported TWO location
        discontinuities, on a trip where nothing was wrong. You sleep where the
        stay is on the night it starts, whatever the document says about the
        earliest you may collect the keys.

        The stated time is not discarded, only demoted: `start` still holds it
        and the card still shows it. This is ordering, not a fact.
        """
        if self.start and self.kind == LODGING:
            return datetime.combine(self.start.date(), time.max)
        return self.start

    @property
    def place_out(self) -> str | None:
        """Where this entry leaves you."""
        if self.kind == TRANSPORT:
            return self.fields.get("to_name", {}).get("value")
        return self.fields.get("place_name", {}).get("value")

    @property
    def place_in(self) -> str | None:
        """Where this entry expects to find you."""
        if self.kind == TRANSPORT:
            return self.fields.get("from_name", {}).get("value")
        return self.fields.get("place_name", {}).get("value")

    @property
    def time_in(self) -> datetime | None:
        """When you arrive at this entry: departure, or check-in."""
        return self.start

    @property
    def time_out(self) -> datetime | None:
        """When you LEAVE this entry: arrival for a journey, CHECK-OUT for a stay.

        The distinction is the whole fix for a real bug. Using a stay's start
        here meant a transfer built between a flight and a train three days later
        spanned the entire stay — the timeline showed a 68-hour taxi.
        """
        return self.end or self.start


# Modes whose end time is not a fact. A connector is built to fill the hole
# between two legs, so its "arrival" is just when the next thing starts — the
# same reason its duration is not shown. Printing 14:22 – 16:52 for a taxi
# asserts a two-and-a-half-hour cab ride that nobody booked.
CONNECTOR_MODES = {"taxi", "transfer", "walk", "car", "bike", "shuttle",
                   "metro", "tram"}


def _zone(fields: dict[str, Any], name: str) -> ZoneInfo | None:
    """The IANA zone stored beside a wall clock, if it is one we can resolve.

    Every path can supply it: the extractors read it off the ticket and
    `reference.codes.enrich` fills it in from the airport or station code, so a
    flight normally carries both sides. A name the system does not know (a
    typo, a zone dropped from tzdata) is treated as absent rather than as an
    error — a duration computed one way or the other is worth more than a
    stack trace on the timeline.
    """
    value = str((fields.get(name) or {}).get("value") or "").strip()
    if not value:
        return None
    try:
        return ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def nights(e: "Entry") -> int | None:
    """Nights for a stay, None for anything else.

    A stay is measured in nights and a journey in hours: "(68h 00m)" on an
    apartment is unreadable and looks exactly like the transfer bug that once
    put a 68-hour taxi on this timeline. Counted in DATES, never from
    `duration` — checking in at 15:00 and out at 11:00 three days later is
    three nights, and the arithmetic in hours says two and a bit.
    """
    if e.kind != LODGING or not (e.start and e.end):
        return None
    n = (e.end.date() - e.start.date()).days
    return n if n > 0 else None


def duration_text(e: "Entry") -> str:
    """`3h 05m` for a journey worth timing, `""` for everything else.

    ONE DEFINITION, because there are four renderers — the card, the digest,
    the bot's picture and the printed kit — and this rule has now been fixed
    twice in one of them at a time. The connector rule reached the digest in
    August and the other three went on claiming `taxi5 (4h 30m)`; the timezone
    fix would have gone the same way, since each renderer had its own copy of
    the same six lines. The callers differ only in whether they want a leading
    space or a pair of brackets, and that is all they are allowed to differ in.
    """
    if e.kind != TRANSPORT or not e.duration:
        return ""
    mode = str(e.fields.get("mode", {}).get("value", "") or "").lower()
    if mode in CONNECTOR_MODES:
        return ""
    m = int(e.duration.total_seconds() // 60)
    return f"{m // 60}h {m % 60:02d}m"


def arrival(e: "Entry") -> tuple[datetime, int] | None:
    """When a journey lands, and how many days later — or None.

    A ticket states three things and a timeline that shows two of them makes
    the reader do arithmetic: 11:45 and "3h 05m" is an arrival time computed in
    somebody's head at an airport. Only for journeys, and only where the
    arrival was actually stated — never for a connector, whose end belongs to
    the next record.
    """
    if e.kind != TRANSPORT or not e.start or not e.end:
        return None
    mode = str(e.fields.get("mode", {}).get("value", "") or "").lower()
    if mode in CONNECTOR_MODES:
        return None
    if e.end <= e.start:
        return None
    return e.end, (e.end.date() - e.start.date()).days


def _finish(e: "Entry") -> tuple[datetime, int] | None:
    """When an activity is over, where the record says a time (hmtrip#232). Not a stay's: its
    check-out is days away and has a line of its own."""
    said = e.fields.get("end_local", {}).get("value")
    if e.kind != ACTIVITY or not e.start or not e.end or e.end <= e.start or no_time_of_day(said):
        return None
    return e.end, (e.end.date() - e.start.date()).days


def clock_span(e: "Entry", *, dash: str = "–") -> str:
    """`11:45` or `11:45 – 14:50`, with `+1` when it lands the next day."""
    if not e.start:
        return "—"
    out = e.start.strftime("%H:%M")
    landed = arrival(e) or _finish(e)
    if not landed:
        return out
    when, days = landed
    return f"{out} {dash} {when:%H:%M}" + (f"+{days}" if days else "")


def describe_exit(e: "Entry") -> str:
    """How this entry leaves you somewhere, in the language of its own type.

    A journey ARRIVES at a place; a stay simply IS at one. Phrasing both as
    "leaves you at" produced sentences like "Apartamentos El Marqués leaves you
    at Apartamentos El Marqués", which reads as a bug even when the logic is
    right.
    """
    where = e.place_out or "?"
    return f"arrives at {where}" if e.kind == TRANSPORT else f"is at {where}"


def describe_entry(e: "Entry") -> str:
    """How this entry expects to find you."""
    where = e.place_in or "?"
    return f"departs from {where}" if e.kind == TRANSPORT else f"is at {where}"


@dataclass
class Gap:
    code: str
    severity: Severity
    message: str
    remedy: str
    starts: date | None = None
    ends: date | None = None
    item_ids: list[int] = field(default_factory=list)

    @property
    def key(self) -> str:
        """What "this warning" means, for something that has to remember it.

        Gaps are computed from the timeline every time it is drawn — there is
        no gap table and there must not be one, or a corrected trip would go on
        complaining. So ignoring one has to be keyed to the FACT rather than to
        a row: the kind of gap, the dates it spans and the records it is
        between.

        **The message is deliberately not in it.** It says the same things in a
        sentence, and keying on it would mean a reworded warning came back from
        the dead for everybody. The dates ARE in it, and that is the property
        worth having: if the hole moves, this is a different hole and it should
        be raised again — "I know about those four nights" is not "I know about
        whatever is missing from now on".
        """
        ids = ",".join(str(i) for i in sorted(self.item_ids))
        return f"{self.code}|{self.starts or ''}|{self.ends or ''}|{ids}"


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    text = str(value).strip().replace(" ", "T")
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:len(fmt) + 2].rstrip("T"), fmt)
        except ValueError:
            continue
    return None


def _title(kind: str, f: dict[str, Any]) -> str:
    def v(name: str) -> str:
        return str(f.get(name, {}).get("value", "") or "")
    if kind == TRANSPORT:
        route = " → ".join(x for x in (v("from_name"), v("to_name")) if x)
        num = v("number")
        # Without a mode the route says enough; the kind's own word is no name (hmobile#511).
        mode = v("mode") or ("" if num or route else "transport")
        # Joined rather than interpolated: a taxi has no service number, and
        # "taxi  Malaga → Madrid" with its double space is how you can tell.
        return " ".join(part for part in (mode, num, route) if part)
    return v("place_name") or v("title") or kind


def build(con: sqlite3.Connection, trip_id: int) -> list[Entry]:
    rows = con.execute("SELECT id, kind, ref FROM items WHERE trip_id=?",
                       (trip_id,)).fetchall()
    entries: list[Entry] = []
    for r in rows:
        f = reconcile.resolve(con, r["id"])
        start = _parse_dt(f.get("start_local", {}).get("value"))
        end = _parse_dt(f.get("end_local", {}).get("value"))
        entries.append(Entry(r["id"], r["kind"], r["ref"] or "", start, end,
                             _title(r["kind"], f), f))
    # Undated items (wishes, document references) sort last rather than being
    # dropped: "we should see the Sorolla museum" belongs on the trip even
    # though it has no time.
    entries.sort(key=lambda e: (e.start is None, e.sort_at or datetime.max))
    return entries


def _nights_covered(entries: list[Entry]) -> set[date]:
    """Nights with a bed. A stay from the 14th to the 17th covers the nights of
    the 14th, 15th and 16th — you do not sleep there on checkout night."""
    covered: set[date] = set()
    for e in entries:
        if e.kind != LODGING or not e.start:
            continue
        last = (e.end or e.start).date()
        night = e.start.date()
        while night < last:
            covered.add(night)
            night += timedelta(days=1)
        if e.end is None:
            # An open-ended stay covers its first night only; claiming more
            # would hide exactly the gap we are looking for.
            covered.add(e.start.date())
    return covered


def _overnight_transport(entries: list[Entry]) -> set[date]:
    """A night spent on a train or plane is a night accounted for."""
    out: set[date] = set()
    for e in entries:
        if e.kind == TRANSPORT and e.start and e.end and e.end.date() > e.start.date():
            out.add(e.start.date())
    return out


def gaps(entries: list[Entry]) -> list[Gap]:
    dated = [e for e in entries if e.start]
    found: list[Gap] = []
    if not dated:
        return found

    # --- unaccounted nights ---------------------------------------------
    covered = _nights_covered(entries) | _overnight_transport(entries)
    first, last = dated[0].start.date(), max((e.end or e.start) for e in dated).date()
    missing: list[date] = []
    night = first
    while night < last:
        if night not in covered:
            missing.append(night)
        night += timedelta(days=1)
    for run_start, run_end in _runs(missing):
        n = (run_end - run_start).days + 1
        found.append(Gap(
            "unaccounted_nights", "warn",
            f"{n} night{'s' if n > 1 else ''} with no accommodation "
            f"({run_start.isoformat()} to {run_end.isoformat()})",
            "Import the booking confirmation, or add the stay by hand if you are "
            "staying with someone.",
            run_start, run_end))

    # --- location discontinuity + impossible connections -----------------
    # THE CHAIN INCLUDES STAYS. A trip is one sequence — flight, taxi,
    # apartment, taxi, train, bus, hotel, taxi, flight — not a transport track
    # running alongside a lodging track. Checking transport against transport
    # only, as a first version did, skipped straight over a three-night stay and
    # proposed connecting the flight to the train that followed it, which built
    # a 68-hour taxi.
    #
    # Activities are deliberately NOT in the chain. A restaurant booking is
    # something you do *from* a base, not a step between two places, and
    # including them made every dinner look like a break in the journey.
    legs = [e for e in dated if e.kind in (TRANSPORT, LODGING)]
    for prev, nxt in zip(legs, legs[1:]):
        out_place, in_place = prev.place_out, nxt.place_in
        if out_place and in_place and _differs(out_place, in_place):
            found.append(Gap(
                "location_discontinuity", "warn",
                f"{prev.title} {describe_exit(prev)}, "
                f"{nxt.title} {describe_entry(nxt)} — "
                f"nothing connects them",
                "Import the connecting ticket, or say what it was — taxi, tram, "
                "metro, a walk.",
                prev.start.date(), nxt.start.date(), [prev.item_id, nxt.item_id]))

        prev_end = prev.time_out
        # A stay legitimately overlaps a day trip taken from it, so an overlap is
        # only impossible when neither side is a stay.
        if (prev.kind == TRANSPORT and nxt.kind == TRANSPORT
                and prev_end and nxt.start and nxt.start < prev_end):
            found.append(Gap(
                "impossible_connection", "error",
                f"{nxt.title} departs {nxt.start:%d %b %H:%M}, before "
                f"{prev.title} arrives {prev_end:%d %b %H:%M}",
                "Check the times on both documents and correct the wrong one — "
                "one of these was probably read from an ambiguous date format.",
                nxt.start.date(), nxt.start.date(), [prev.item_id, nxt.item_id]))

    # --- missing durations ------------------------------------------------
    for e in dated:
        if e.kind == TRANSPORT and e.end is None:
            found.append(Gap(
                "no_arrival_time", "info",
                f"{e.title} has no arrival time, so its duration is unknown",
                "Import a document that states the arrival, or type it in — some "
                "operators (Renfe among them) omit it from the machine-readable "
                "part of the ticket even though it is printed on the face.",
                e.start.date(), e.start.date(), [e.item_id]))

    found.sort(key=lambda g: (g.starts or date.max, g.code))
    return found


def _runs(days: list[date]) -> list[tuple[date, date]]:
    """Collapse consecutive dates so four missing nights read as one gap."""
    out: list[tuple[date, date]] = []
    for d in days:
        if out and d == out[-1][1] + timedelta(days=1):
            out[-1] = (out[-1][0], d)
        else:
            out.append((d, d))
    return out


def _differs(a: str, b: str) -> bool:
    """Loose comparison — two names for the same place should not raise a flag.

    'Madrid Atocha' vs 'Madrid-Chamartín-Clara Campoamor' must differ (they are
    genuinely different stations across a city), while 'Madrid Atocha' vs
    'Madrid-Puerta de Atocha' must not. Comparing the distinctive words rather
    than the whole string gets both right without a station-adjacency graph.
    """
    def words(s: str) -> set[str]:
        # Accent-folded, because the two sides come from different sources: the
        # reference table says "Málaga-Costa del Sol Airport" and the transfer a
        # person typed says "Malaga". Comparing them literally made one city two
        # places and raised a discontinuity between a flight and the taxi that
        # meets it — a false alarm on records that were both correct.
        folded = unicodedata.normalize("NFKD", s)
        folded = "".join(c for c in folded if not unicodedata.combining(c))
        cleaned = "".join(c.lower() if c.isalnum() else " " for c in folded)
        # City names are the common part and carry no signal about which
        # station you are actually standing in.
        stop = {"station", "estacion", "estación", "bahnhof", "gare", "de", "la",
                "el", "madrid", "airport", "aeropuerto", "terminal"}
        return {w for w in cleaned.split() if len(w) > 2 and w not in stop}
    wa, wb = words(a), words(b)
    if not wa or not wb:
        return a.strip().lower() != b.strip().lower()
    return not (wa & wb)


def ignored_keys(con: sqlite3.Connection, trip_id: int) -> set[str]:
    return {r[0] for r in con.execute(
        "SELECT gap_key FROM gap_ignores WHERE trip_id=?", (trip_id,))}


def split_gaps(con: sqlite3.Connection, trip_id: int,
               entries: list[Entry] | None = None) -> tuple[list[Gap], list[Gap]]:
    """(what still needs attention, what has been ignored).

    Both halves are computed, never stored: an ignored warning that no longer
    applies simply stops being produced, and its row sits harmlessly unmatched.
    """
    if entries is None:
        entries = build(con, trip_id)
    hidden = ignored_keys(con, trip_id)
    found = gaps(entries)
    return ([g for g in found if g.key not in hidden],
            [g for g in found if g.key in hidden])


def gaps_for(con: sqlite3.Connection, trip_id: int,
             entries: list[Entry] | None = None) -> list[Gap]:
    """The gaps a reader should be shown, ignores applied.

    EVERY renderer calls this — the trip page, the Telegram digest, the bot's
    picture and the printed kit. `gaps()` computes; this one decides what is
    shown, and it exists because this codebase has twice paid for a display
    rule that lived in one of four renderers: the connector duration, and then
    the timezone conversion. An ignored warning that still shouts from the
    printed kit is the same bug with a friendlier face.
    """
    return split_gaps(con, trip_id, entries)[0]


def ignore(con: sqlite3.Connection, trip_id: int, key: str) -> None:
    con.execute("INSERT OR IGNORE INTO gap_ignores(trip_id, gap_key) VALUES(?,?)",
                (trip_id, key))
    con.commit()


def restore(con: sqlite3.Connection, trip_id: int, key: str) -> None:
    con.execute("DELETE FROM gap_ignores WHERE trip_id=? AND gap_key=?", (trip_id, key))
    con.commit()
