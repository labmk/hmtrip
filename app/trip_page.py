"""The open trip: its three sections (Timeline, Map, Documents) and its search results.

`web.index` decides which trip and who may see it; this draws it. The controls around it are
`bars.py`; a single record, a note and a photo strip are `ui.py`.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from html import escape

from . import (accounts, bars, gplaces, home, i18n, live as live_mod, notes as notes_mod, passcards, people,
               photos, places, timeline, trips, ui, weather as wx)
from .model import ACTIVITY, DOCREF, LODGING, TRANSPORT, WISH
from .mount import url

KINDS = (("", "allBookings", None), ("journeys", "kindJourneys", (TRANSPORT,)),
         ("stays", "kindStays", (LODGING,)), ("activities", "kindActivities", (ACTIVITY, WISH, DOCREF)))
ORDERS = (("", "orderDay"), ("new", "orderNew"), ("name", "orderName"))


def spans_of(con, rows) -> dict:
    return {r["id"]: trips.span(con, r["id"]) for r in rows}


def kinds_of(kind: str):
    return next((k for name, _key, k in KINDS if name == kind), None)


def filtered(entries, kind: str = "", day: str = "") -> list:
    """The bookings the view options leave in: of one kind, of one day, or all."""
    wanted = kinds_of(kind)
    return [e for e in entries
            if (wanted is None or e.kind in wanted)
            and (not day or (e.start and e.start.date().isoformat() == day))]


def short_day(t, d: date) -> str:
    return f'{t(f"day{d.weekday()}")[:3 if t.code == "en" else 2]} {d.day} {t(f"month{d.month}")}'


def next_departure(entries, now: datetime):
    """The journey to have ready: the one under way or the first still to leave."""
    for e in entries:
        if e.kind == TRANSPORT and e.start and (e.start >= now or (e.end and e.end >= now)):
            return e
    return None


def _gap_day(g, entries) -> date:
    """The day a warning stands in: its record's, or the first day it is about."""
    at = next((e.start for e in entries if g.item_ids and e.item_id == g.item_ids[-1]), None)
    return at.date() if at else g.starts


def _gaps_by_place(gaps, entries) -> tuple[dict, dict]:
    """Where each warning stands: before the record it is about, or at the end of the day it is about."""
    ids = {e.item_id for e in entries}
    before: dict[int, list] = {}
    after: dict[date, list] = {}
    for n, g in enumerate(gaps, start=1):
        item = g.item_ids[-1] if g.item_ids else None
        if item in ids:
            before.setdefault(item, []).append((n, g))
        else:
            after.setdefault(g.starts, []).append((n, g))
    return before, after


def _options(con, row, t, *, section: str, kind: str, day: str, order: str, entries, ignored: int) -> str:
    tid = row["id"]

    def at(**k) -> str:
        have = {"kind": kind, "day": day, "order": order, **k}
        return bars.section_url(tid, section, "".join(f"&{n}={v}" for n, v in have.items() if v))
    items = ""
    if section == "docs":
        items += "".join(bars.link(t(key), at(order=name), on=order == name) for name, key in ORDERS)
    else:
        if section == "map":
            items += bars.link(t("allDays"), at(day=""), on=not day)
            for d in sorted({e.start.date() for e in entries if e.start}):
                items += bars.link(short_day(t, d), at(day=d.isoformat()), on=day == d.isoformat())
            items += bars.RULE
        items += "".join(bars.link(t(key), at(kind=name), on=kind == name) for name, key, _k in KINDS)
    items += bars.RULE
    if ignored:
        items += bars.link(f'{t("ignoredGaps")}, {ignored}', url(f"/ignored?trip={tid}"))
    items += bars.link(t("archivedTrips"), url("/archived"))
    return bars.menu("opts", "options", t("viewOptions"), items, dot=bool(kind or day or order))


def upload_form(trip_id: int, t) -> str:
    # A real file input behind a <label for>: it works with no script, and gives iOS its Photos / Files /
    # Scan sheet. pointer-events:none, or this 1px input catches a tap meant for what lies under it.
    words = (("busy", "uploadingPhoto"), ("queued", "upQueued"), ("checking", "upChecking"),
             ("waiting", "upWaiting"), ("done", "upDone"), ("already", "upAlready"),
             ("failed-short", "upFailed"), ("interrupted", "upInterrupted"), ("of", "upOf"))
    data = " ".join(f'data-{k}="{escape(t(v))}"' for k, v in words)
    return (f'<form method="post" action="{url(f"/upload?trip={trip_id}")}" enctype="multipart/form-data" '
            f'id="upform" data-trip="{trip_id}" data-known="{url("/documents/known")}" {data}>'
            '<input type="file" name="files" id="up" multiple tabindex="-1" '
            f'aria-label="{escape(t("addDocument"))}" '
            'style="position:absolute;width:1px;height:1px;opacity:0;pointer-events:none">'
            f'<button class="ghost" id="up-submit">{t("uploadSelected")}</button></form>'
            '<div class="up-panel" id="up-panel" hidden><div class="up-head" id="up-head"></div>'
            '<div id="up-list"></div></div>')


def _empty(t) -> str:
    return (f'<div class="nothing"><h2>{escape(t("nothingBooked"))}</h2><p>{escape(t("nothingYet"))}</p>'
            f'<label class="btn" for="up">{escape(t("addDocument"))}</label>'
            f'<button type="button" class="ghost" data-open="ai">{escape(t("tellTheAi"))}</button></div>')


def _timeline(con, con_factory, row, t, entries, shown, gaps, *, kind: str, today: date, now: datetime,
              span) -> str:
    trip_id = row["id"]
    refs = {r["id"]: r["ref"] for r in con.execute("SELECT id, ref FROM items WHERE trip_id=?", (trip_id,))}
    docs: dict[int, list[tuple[int, str]]] = {}
    for d in con.execute("SELECT d.id, d.filename, i.item_id FROM documents d "
                         "JOIN item_documents i ON i.document_id=d.id WHERE d.trip_id=?", (trip_id,)):
        docs.setdefault(d["item_id"], []).append((d["id"], d["filename"]))
    notes_by_item = notes_mod.by_item(con, trip_id)
    # Whatever of the weather is cached is drawn now; a refresh happens behind the page.
    weather_source, weather_reason = wx.configuration()
    forecast = wx.for_trip(con, trip_id, entries, today=today)
    lo, hi = wx.span(forecast)
    by_day: dict[date | None, list] = {}
    for e in shown:
        by_day.setdefault(e.start.date() if e.start else None, []).append(e)
    routes = {d: places.day_route(rows, entries) for d, rows in by_day.items() if d}
    live_now = live_mod.for_entries(con_factory, entries)
    place_info = gplaces.cached(con, [e.item_id for e in entries])

    going = bool(span and span[0] <= today <= span[1])
    ready = next_departure(entries, now) if going else None
    gaps = [] if kind else gaps
    before, after = _gaps_by_place(gaps, shown)
    days = set(d for d in by_day if d) | set(d for d in after if d)
    if going and not kind:
        days.add(today)
    out = []
    if gaps:
        where = short_day(t, _gap_day(gaps[0], entries))
        out.append(f'<a class="chk" id="to-check" href="#g1">{ui.icon("warning")}'
                   f'<span>{escape(t("toCheck", n=len(gaps)))}</span><em>{escape(where)}{ui.icon("chev")}</em></a>')

    def block(rows, tail) -> str:
        cards = []
        for e in rows:
            cards += [ui.gap_block(g, trip_id, t, n=n, entries=entries) for n, g in before.get(e.item_id, [])]
            pass_doc = next((i for i, n in docs.get(e.item_id, []) if n.lower().endswith(".pkpass")), None)
            cards.append(ui.item(e, refs.get(e.item_id, ""), people.for_item(con, e.item_id),
                                 docs.get(e.item_id, []), t, forecast, (lo, hi), notes_by_item.get(e.item_id, []),
                                 trip_id, live=live_now.get(e.item_id), place=place_info.get(e.item_id),
                                 opened=ready is not None and e.item_id == ready.item_id, pass_doc=pass_doc))
        cards += [ui.gap_block(g, trip_id, t, n=n, entries=entries) for n, g in tail]
        return f'<div class="flow">{"".join(cards)}</div>' if cards else ""

    for d in sorted(days):
        a, b = routes.get(d, ("", ""))
        if not (a or b):
            # A day with nothing on it still has a place to sleep.
            stay = next((e for e in entries if e.kind == LODGING and e.start
                         and e.start.date() <= d <= (e.end or e.start).date()), None)
            a = str(stay.title) if stay else ""
        where = f"{a} → {b}" if a and b and a != b else (a or b)
        now_tag = f'<b class="now">{escape(t("today"))}</b>' if d == today else ""
        out.append(f'<div class="day"{" id=\"today\"" if d == today else ""} data-day="{escape(short_day(t, d))}">'
                   f'<h2>{now_tag}{escape(short_day(t, d))}{"" if d.year == today.year else f" {d.year}"}</h2>'
                   f'<span class="route">{escape(where)}</span>{ui.weather_bar(d, forecast, lo, hi, t)}</div>')
        rows = by_day.get(d, [])
        out.append(block(rows, after.get(d, []))
                   or f'<div class="flow"><p class="sub">{escape(t("nothingThatDay"))}</p></div>')
    loose_end = by_day.get(None, []), after.get(None, [])
    if any(loose_end):
        out.append(f'<div class="day"><h2>{escape(t("wishesNoDay"))}</h2></div>' + block(*loose_end))
    if not entries:
        out.append(_empty(t))
    elif not shown:
        out.append(f'<p class="sub">{escape(t("noneOfThis"))}</p>')
    if entries or photos.count(con, trip_id):
        out.append(ui.gallery_strip(photos.assets(con, trip_id)[:12], trip_id, photos.count(con, trip_id), t))
    if weather_reason:
        out.append(f'<p class="sub">{escape(t(weather_reason))}</p>')
    elif weather_source:
        out.append(f'<p class="sub"><a href="https://open-meteo.com/">{wx.ATTRIBUTION}</a> '
                   f'(<a href="{wx.LICENSE_URL}">CC BY 4.0</a>). '
                   f'{escape(t("weatherDataSummary"))}</p>')
    return "".join(out)


def _documents(con, row, t, entries, *, order: str) -> str:
    trip_id = row["id"]
    rows = con.execute(
        "SELECT d.id, d.filename, min(i.item_id) AS item_id FROM documents d "
        "LEFT JOIN item_documents i ON i.document_id=d.id WHERE d.trip_id=? GROUP BY d.id ORDER BY d.id",
        (trip_id,)).fetchall()
    by_id = {e.item_id: (n, e) for n, e in enumerate(entries)}
    cards = passcards.cards(con, trip_id, entries)
    out = ['<div class="rows">']
    if cards:
        now = datetime.now()
        upcoming = next((e for _n, e in sorted(by_id.values(), key=lambda x: x[0])
                         if e.start and e.start >= now
                         and any(c["ref"] and c["ref"] == e.ref for c in cards)), None)
        sub = (t("nextPass", when=f"{short_day(t, upcoming.start.date())}, {upcoming.start:%H:%M}") if upcoming else "")
        out.append(ui.file_row(url(f"/passes?trip={trip_id}"), "wallet", t("passes"), sub, end=str(len(cards))))
    if entries:
        out.append(ui.file_row(url(f"/kit?trip={trip_id}"), "pdf", t("pdfKit"), t("kitHint")))
        out.append(ui.file_row(url(f"/calendar?trip={trip_id}"), "calendar", t("calendarFile"), t("calendarHint")))
    out.append("</div>")

    def file(d, sub: str) -> str:
        return ui.file_row(ui.doc_href(d["id"], d["filename"]), ui._file_icon(d["filename"]), d["filename"], sub)
    read = [d for d in rows if d["item_id"] in by_id]
    loose = [d for d in rows if d["item_id"] not in by_id]

    def of(d):
        return by_id[d["item_id"]][1]
    if order:
        read.sort(key=(lambda d: -d["id"]) if order == "new" else (lambda d: d["filename"].lower()))
        if read:
            out.append(f'<h2>{escape(t("files"))}</h2><div class="rows">'
                       + "".join(file(d, ui.title_of(of(d))) for d in read) + "</div>")
    else:
        read.sort(key=lambda d: (by_id[d["item_id"]][0], d["id"]))
        groups: dict = {}
        for d in read:
            groups.setdefault(of(d).start.date() if of(d).start else None, []).append(d)
        for day, some in groups.items():
            out.append(f'<h2>{escape(short_day(t, day) if day else t("wishesNoDay"))}</h2><div class="rows">'
                       + "".join(file(d, ui.title_of(of(d))) for d in some) + "</div>")
    if loose:
        # Files that made no record: read again, or thrown away. A list you cannot act on is a list of reproaches.
        out.append(f'<h2>{escape(t("unrecognisedFiles"))}</h2><p class="sub">{t("unrecognisedHint")}</p><div class="rows">')
        for d in loose:
            hidden = f'<input type="hidden" name="trip" value="{trip_id}">'
            out.append('<div class="loose">' + file(d, "") + '<div class="loose-actions">'
                       f'<form method="post" action="{url(f"/files/{d["id"]}/reprocess")}">{hidden}'
                       f'<button class="link">{t("reprocess")}</button></form>'
                       f'<form method="post" action="{url(f"/files/{d["id"]}/delete")}" '
                       f'data-confirm="{escape(t("deleteFileConfirm"))}">{hidden}'
                       f'<button class="link danger">{t("delete")}</button></form></div></div>')
        out.append("</div>")
    if not rows:
        out.append(f'<div class="nothing"><h2>{escape(t("noFiles"))}</h2><p>{escape(t("nothingYet"))}</p>'
                   f'<label class="btn" for="up">{escape(t("addDocument"))}</label></div>')
    notes = notes_mod.for_trip(con, trip_id)
    out.append(f'<h2 id="notes">{t("notes")}</h2>' + ui.note_list(notes, trip_id, t) + ui.note_form(trip_id, None, t))
    return "".join(out)


def _results(con, trip_id: int, t, entries, q: str) -> str:
    """What Search found, in groups. A booking's result opens its card, a note's the note, a file's the file
    or the booking it belongs to."""
    from . import ask
    hits = ask.search(con, trip_id, q)
    if not q.strip():
        return f'<p class="sub">{escape(t("searchHint"))}</p>'
    if not hits:
        return f'<p class="sub">{escape(t("searchNothing", q=q))}</p>'
    by_id = {e.item_id: e for e in entries}
    out = [f'<p class="sub">{escape(t("searchFound", n=len(hits)))}</p>']
    for kind, key in (("record", "searchBookings"), ("document", "files"), ("note", "notes")):
        some = [h for h in hits if h.kind == kind]
        if not some:
            continue
        out.append(f'<h2>{escape(t(key))}</h2><div class="rows">')
        for h in some:
            e = by_id.get(h.item_id)
            href = (url(f"/?trip={trip_id}#i{h.item_id}") if h.item_id
                    else ui.doc_href(h.doc_id, h.title) if h.doc_id
                    else bars.section_url(trip_id, "docs", f"#n{h.note_id}"))
            if kind == "record" and e is not None:
                when = (f'{short_day(t, e.start.date())}, {e.start:%H:%M}' if e.start else t("wishesNoDay"))
                out.append(ui.file_row(href, ui._icon_name(e), ui.title_of(e), when))
            else:
                icon = "edit" if kind == "note" else ui._file_icon(h.title)
                title = h.snippet if kind == "note" else h.title
                out.append(ui.file_row(href, icon, title, h.title if kind == "note" else h.snippet))
        out.append("</div>")
    return "".join(out)


def render(con, con_factory, account, visible, row, *, section: str = "timeline", kind: str = "", day: str = "",
           order: str = "", msg: str = "", pending: int = 0, q: str | None = None,
           today: date | None = None, now: datetime | None = None) -> str:
    """The whole page of one trip. `q` given makes it the search results."""
    trip_id = row["id"]
    t = i18n.translator(account.language)
    today = today or date.today()
    now = now or datetime.now()
    kind = kind if kinds_of(kind) else ""
    order = order if order in dict(ORDERS) else ""
    entries = timeline.build(con, trip_id)
    gaps, ignored = timeline.split_gaps(con, trip_id, entries)
    # In the order they stand on the page, so that the first is the one the summary line leads to.
    gaps = sorted(gaps, key=lambda g: (_gap_day(g, entries), g.starts))
    spans = spans_of(con, visible)
    span = spans.get(trip_id)
    visible = bars.in_order(visible, spans, today)
    active = [r for r in visible if not ui._archived(r)]
    archived = ui._archived(row)
    searching = q is not None

    # The line under the name: the trip's days, and the trip itself where no strip names it.
    context = bars.day_span(t, *(span or (None, None)))
    if section == "docs" and not searching:
        n = con.execute("SELECT count(*) c FROM documents WHERE trip_id=?", (trip_id,)).fetchone()["c"]
        context = t("fileCount", n=n)
    if archived:
        context = f'{row["name"]}, {t("archivedTag")}'
    elif searching:
        context = row["name"]
    elif len(active) < 2:
        context = f'{row["name"]}, {context}'

    options = "" if searching else _options(con, row, t, section=section, kind=kind, day=day, order=order,
                                            entries=entries, ignored=len(ignored))
    corner = ""
    if not searching:
        if section == "timeline":
            corner = bars.trip_tools(row, t)
        elif section == "map":
            corner = (f'<button type="button" class="b corner" data-fit aria-label="{escape(t("wholeTrip"))}" '
                      f'title="{escape(t("wholeTrip"))}">{ui.icon("fit")}</button>')
        elif not archived:
            corner = (f'<label class="b corner" for="up" tabindex="0" role="button" aria-label="{escape(t("addDocument"))}" '
                      f'title="{escape(t("addDocument"))}">{ui.icon("add")}</label>')
    head = bars.bars(visible, trip_id, account, t, section="" if searching else section, context=context,
                     options=options, corner=corner, q=q or "", searching=searching)

    note = f'<div class="flash" role="status">{escape(msg)}</div>' if msg else ""
    # The processing line carries the trip id, which the poller keys on, and a plain link that reloads.
    note += (f'<p class="sub" id="status" data-trip="{trip_id}"><strong>{t("processing", n=pending)}</strong>'
             f' · <a href="{bars.section_url(trip_id, section)}">{t("refresh")}</a></p>' if pending else "")
    cls = ' class="archived"' if archived else ""
    if searching:
        page = f'<div class="page"><main>{note}{_results(con, trip_id, t, entries, q)}</main></div>'
    elif section == "map":
        page = (f'<div class="page">{note}'
                + map_box(filtered(entries, kind, day), trip_id, home.load(con), t, kind=kind, day=day) + "</div>")
    elif section == "docs":
        page = (f'<div class="page"><main{cls}>{note}{upload_form(trip_id, t)}'
                f"{_documents(con, row, t, entries, order=order)}</main></div>")
    else:
        shown = filtered(entries, kind)
        body = _timeline(con, con_factory, row, t, entries, shown, gaps, kind=kind, today=today, now=now, span=span)
        side = map_box(shown, trip_id, home.load(con), t, kind=kind, fit=True, lazy=True) if entries else ""
        act = (f'<a class="act" href="#today" hidden>{escape(t("today"))}</a>'
               if span and span[0] <= today <= span[1] and not kind else "")
        page = (f'<div class="page{" two" if side else ""}"><main{cls}>{note}{upload_form(trip_id, t)}{body}</main>{side}</div>'
                + act + ui.ai_dialog(trip_id, t) + ui.add_dialog(trip_id, t))
    names = " ".join(n for n, on in (("onmap", section == "map" and not searching), ("finding", searching)) if on)
    place = "" if searching else f"hmtrip:{trip_id}:{section}:{kind}{day}{order}"
    return ui.page(row["name"], head + page, cls=names, place=place)


def map_box(entries, trip_id: int, home_at, t, *, kind: str = "", day: str = "", fit: bool = False,
            lazy: bool = False) -> str:
    """The room for the map. The script asks for a picture planned for exactly this box (bars.js); without
    one the standard picture stands in it. `lazy`: the pane beside the days is not drawn on a phone, so its
    picture is only fetched where it is shown."""
    from .export import mapview
    if not any(mapview.points(e) for e in entries):
        return f'<div class="mapbox"><p class="none">{escape(t("noPlacesYet"))}</p></div>'
    src = url(f"/map?trip={trip_id}") + (f"&kind={kind}" if kind else "") + (f"&day={day}" if day else "")
    whole = (f'<button type="button" class="b fitin" data-fit aria-label="{escape(t("wholeTrip"))}" '
             f'title="{escape(t("wholeTrip"))}">{ui.icon("fit")}</button>' if fit else "")
    tiles = f' data-tiles="{escape(url("/tile"))}"' if mapview.tiles_on() else ""
    return (f'<div class="mapbox" data-src="{escape(src)}"{tiles} data-zoom-in="{escape(t("zoomIn"))}" '
            f'data-zoom-out="{escape(t("zoomOut"))}">'
            f'<noscript><img src="{escape(src)}" alt="{escape(t("sectionMap"))}"></noscript>{whole}</div>')
