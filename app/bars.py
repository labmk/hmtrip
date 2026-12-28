"""The bars around every page: MAUI, hmkit `design/maui.md`.

One header and one set of controls, each at the place the shared framework gives it (P1 to P10), so a
person who knows another HM app already knows where things are here. The page only says what stands in
them: its name, the line under it, its options, its tools. Nothing here knows what a booking is.

ONE COPY OF EACH CONTROL. The sections, Search and the corner button stand at the bottom of a phone
and in the header of a wide window; CSS moves the same element (`static/bars.css`). They sit inside
the header, so nothing that makes a containing block for `position:fixed` (a transform, a filter, a
backdrop-filter) may ever be put on the header itself.

It all works with JavaScript off: sections, trips and options are links, menus are `<details>`,
Search is a link to its page. `static/bars.js` adds what a link cannot do.
"""
from __future__ import annotations

from datetime import date
from html import escape

from . import i18n, ui
from .mount import url

SECTIONS = (("timeline", "sectionTimeline"), ("map", "sectionMap"), ("docs", "sectionDocs"))


def section_url(trip_id: int, section: str = "timeline", extra: str = "") -> str:
    view = "" if section == "timeline" else f"&view={section}"
    return url(f"/?trip={trip_id}{view}{extra}")


def day_span(t, first: date | None, last: date | None) -> str:
    """`12 – 18 June`: the trip's days, in the reader's language. A dash and no word, so that one
    pattern serves every language."""
    if first is None or last is None:
        return t("noDatesYet")

    def one(d: date) -> str:
        return f'{d.day} {t(f"month{d.month}")}'
    if first == last:
        return one(first)
    if first.year != last.year:
        return f"{one(first)} {first.year} – {one(last)} {last.year}"
    if first.month == last.month:
        return f"{first.day} – {one(last)}"
    # Two months: short names, so the line fits beside the sections on a tablet.
    def brief(d: date) -> str:
        return f'{d.day} {t(f"month{d.month}")[:3]}'
    return f"{brief(first)} – {brief(last)}"


def in_order(rows, spans: dict, today: date) -> list:
    """The trips as a person reaches for them: the one under way or coming next first, then the later
    ones, those with no dates yet, and the past, latest first. `spans` is {trip id: (first, last)}."""
    def key(row):
        span = spans.get(row["id"])
        if span is None:
            return (1, 0, -row["id"])
        first, last = span
        if last >= today:
            return (0, first.toordinal(), row["id"])
        return (2, -last.toordinal(), -row["id"])
    return sorted(rows, key=key)


def menu(name: str, icon: str, label: str, items: str, *, cls: str = "", dot: bool = False) -> str:
    """One dropdown. A `<details>`, so it opens with no script; `ui.JS` keeps aria-expanded true to it."""
    return (f'<details class="hdr-menu {name}{cls}">'
            f'<summary class="b" aria-haspopup="menu" aria-label="{escape(label)}" title="{escape(label)}">'
            f'{ui.icon(icon)}{"<i class=\"dot\"></i>" if dot else ""}</summary>'
            f'<div class="hdr-panel" role="menu" aria-label="{escape(label)}">{items}</div></details>')


def link(text: str, href: str, *, on: bool | None = None) -> str:
    """A row of a menu. `on` given makes it one of a choice, marked when it is the current one."""
    role = 'menuitem' if on is None else 'menuitemradio'
    checked = "" if on is None else f' aria-checked="{"true" if on else "false"}"'
    return (f'<a role="{role}"{checked} href="{escape(href)}">{escape(text)}'
            f'{ui.icon("check") if on else ""}</a>')


def opener(text: str, dialog: str) -> str:
    return f'<button type="button" role="menuitem" data-open="{dialog}">{escape(text)}</button>'


RULE = '<hr role="none">'


def trip_tools(row, t) -> str:
    """The corner button in the Timeline: put something in, then the trip itself, then the rest."""
    tid = row["id"]
    items = ""
    if not ui._archived(row):
        items += (f'<label role="menuitem" tabindex="0" for="up">{escape(t("addDocument"))}</label>'
                  + opener(t("tellTheAi"), "ai"))
    items += opener(t("addByHand"), "byhand") + opener(t("newTrip"), "newtrip") + RULE
    items += (opener(t("tripItself"), "thistrip") + link(t("deals"), url("/deals")) + RULE
              + link(t("askAi"), url(f"/ask?trip={tid}")))
    return menu("tools", "tools", t("tripTools"), items, cls=" corner")


def this_trip_dialog(row, t) -> str:
    """Rename, archive and delete, in one place. Delete asks on a page of its own."""
    tid = row["id"]
    archived = ui._archived(row)
    verb, explains = (("unarchive", "unarchiveExplains") if archived else ("archive", "archiveExplains"))
    return (f'<dialog id="thistrip" class="confirm"><div class="dlg-head">{escape(row["name"])}</div>'
            f'<div class="dlg-body"><form method="post" action="{url(f"/trips/{tid}/rename")}">'
            f'<div class="row"><input type="text" name="name" value="{escape(row["name"])}" '
            f'aria-label="{escape(t("newTripName"))}"><button class="ghost">{escape(t("rename"))}</button></div></form>'
            f'<p class="sub">{escape(t(explains))}</p>'
            f'<div class="bar"><form method="post" action="{url(f"/trips/{tid}/{verb}")}">'
            f'<button class="ghost">{escape(t(verb))}</button></form>'
            f'<a class="btn ghost danger" href="{url(f"/trips/{tid}/delete")}">{escape(t("deleteTrip"))}</a>'
            f'<button type="button" id="thistrip-close" class="ghost">{escape(t("close"))}</button>'
            "</div></div></dialog>")


def offline_dialog(t) -> str:
    """Offline mode: whether this browser keeps the trips. Filled and answered by static/carry.js, whose
    menu entry stays hidden where there is no script to do it. It replaced a question that stood above
    every page until it was answered."""
    return (f'<dialog id="offlinemode" class="confirm"><div class="dlg-head">{escape(t("offlineMode"))}</div>'
            f'<div class="dlg-body"><label class="switch"><input type="checkbox" id="carry-keep"> '
            f'{escape(t("keepTrips"))}</label><p class="sub">{escape(t("keepTripsHint"))}</p>'
            f'<p id="carry-status" class="carry-status" role="status" hidden>{ui.icon("offline")}<span></span></p>'
            f'<div class="bar"><button type="button" id="offlinemode-close" class="ghost">{escape(t("close"))}'
            "</button></div></div></dialog>")


def search_form(trip_id: int, name: str, t, q: str = "", *, open_: bool = False) -> str:
    """Search over the open trip. On a phone the round button opens the field in place (bars.js); with no
    script it is a link to the page that has the field open."""
    label = t("searchTrip", name=name)
    return (f'<form class="find" method="get" action="{url("/search")}" role="search">'
            f'<input type="hidden" name="trip" value="{trip_id}">{ui.icon("search")}'
            f'<input type="search" name="q" value="{escape(q)}" placeholder="{escape(label)}" '
            f'aria-label="{escape(label)}" autocomplete="off"{" autofocus" if open_ else ""}>'
            f'<a class="findx" href="{url(f"/?trip={trip_id}")}" aria-label="{escape(t("close"))}" '
            f'title="{escape(t("close"))}">{ui.icon("close")}</a></form>'
            f'<a class="b findbtn" href="{url(f"/search?trip={trip_id}")}" aria-label="{escape(label)}" '
            f'title="{escape(label)}">{ui.icon("search")}</a>')


def strip(rows, current_id: int, section: str, t) -> str:
    """The trips, one tap each, from two up (P10). The section stays; archived trips are not in it."""
    if len(rows) < 2:
        return ""
    out = []
    for row in rows:
        cls = ' class="on" aria-current="page"' if row["id"] == current_id else ""
        out.append(f'<a href="{section_url(row["id"], section)}"{cls}>'
                   f'<span class="lbl">{escape(row["name"])}</span></a>')
    return f'<nav class="tabs" aria-label="{escape(t("trips"))}">{"".join(out)}</nav>'


def bars(trips, current_id: int, account, t=None, *, back: str = "", title: str = "", context: str = "",
         section: str = "", options: str = "", corner: str = "", q: str = "", searching: bool = False,
         context_attr: str = "") -> str:
    """The header with everything in it, and the dialogs its menus open.

    A page of the open trip gives `section` (and `trips` in the strip's order); a page below one gives
    `back` and `title`, and Back then takes the mark's place.
    """
    t = t or i18n.translator(getattr(account, "language", None))
    if back:
        lead = (f'<a class="b back" href="{escape(back)}" aria-label="{escape(t("back"))}" '
                f'title="{escape(t("back"))}">{ui.icon("back")}</a>')
    else:
        # P1. <hm-bar> puts HMC's own button first in this slot; the link behind it is the same way
        # home for the moment before that and with no script.
        lead = ('<div class="lead" data-hm-bar-slot="b hmc">'
                '<a class="b hmc hmc0" href="/_hmc/" aria-label="HMC">HMC</a></div>')
    trip = next((r for r in trips if r["id"] == current_id), None) if current_id else None
    active = [r for r in trips if not ui._archived(r)]
    name = (f'<div class="name"><h1>{escape(title or "HMTrip")}</h1>'
            f'<p id="context"{context_attr}>{escape(context)}</p></div>')
    pill = find = ""
    if trip is not None and (section or searching):
        links = "".join(
            f'<a href="{section_url(current_id, s)}"{" class=\"on\" aria-current=\"page\"" if s == section else ""}>'
            f"{escape(t(key))}</a>" for s, key in SECTIONS)
        pill = f'<nav class="pill" aria-label="{escape(t("sections"))}">{links}</nav>'
        find = search_form(current_id, trip["name"], t, q, open_=searching)
    row = (f'{lead}{name}{pill}<span class="sp"></span>{ui.net_dot(t)}{find}{options}{corner}'
           + ui.account_menu(t, bool(getattr(account, "is_admin", False))))
    dialogs = offline_dialog(t) + ui.new_trip_dialog(t)
    if section and trip is not None:
        dialogs += this_trip_dialog(trip, t)
    return (f'<header class="top" data-offline="{escape(t("offlineWord"))}"><div class="toprow">{row}</div>'
            + (strip(active, current_id, section, t) if section else "")
            + "</header>" + dialogs)
