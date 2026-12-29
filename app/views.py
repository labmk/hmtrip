"""Contract 1.13 views (hmkit contract/spec.md §13, hmkit#221).

What a native client (hmobile) needs to draw HMTrip's content without code for
HMTrip: the two kinds routing already names (`trip`, `document`, app/routing.py),
with typed fields, the layouts they draw in and the actions on them.

**The itinerary** (`custom:hmtrip.itinerary`, hmobile#7):
a trip drawn as its days, bookings and gaps, as the trip page draws it. The
module gets its data from two read-only entities, `record` and `gap`, and the
trip detail's `itinerary` and `gaps` refs, so it needs no endpoint of its own
and the generic layouts can show both. A record stays read-only here: it is
reconciled from several documents and edited field by field with provenance,
which a generic form would flatten; the trip's web view stays where it is
edited. **Every display string is computed here by the trip page's own
functions** (`timeline.clock_span`, `duration_text`, `nights`): the clock is
the ticket's wall clock in the ticket's city, and a client converting it to
the phone's zone would print the wrong time. That rule has been fixed one
renderer at a time twice (timeline.duration_text); a fifth renderer gets the
strings, not the arithmetic. A gap's one action is ignore/restore, the panel's.

Scope is the reader's, exactly as the app's own screens: the trips
`accounts.trips_for` lists, and a document only inside one of them
(`routing.find`'s rule; an unfiled document is nobody's to browse). Writes go
through the functions the pages call (`trips.rename`, `trips.set_archived`,
`ingest.forget`), so the two cannot disagree on what is allowed.
"""
from __future__ import annotations

import hashlib
import mimetypes
import re
import sqlite3
from datetime import datetime
from pathlib import Path

from . import (accounts, feed, i18n, ingest, notes, pages, passcards, photos, places, records,
               mount, routing, stage, timeline, trips)
from .export import mapview
from .extract import reconcile
from .extract import text as textextract
from .model import KINDS, no_time_of_day

TRIPS = "api/hm/trips"
DOCS = "api/hm/documents"
RECORDS = "api/hm/records"
GAPS = "api/hm/gaps"
NOTES = "api/hm/notes"
PHOTOS = "api/hm/photos"
PASSES = "api/hm/passes"

def _f(key: str, type_: str, en: str, ru: str, **more) -> dict:
    return {"key": key, "type": type_, "label": {"en": en, "ru": ru}, **more}


# A record's expanded card (hmtrip#127 part 2). Opening hours and the exact map
# link come from the Places cache, read only, as the page does (gplaces.cached);
# the live board from the same lookups under the same deadline (live.for_entries).
DETAIL_FIELDS = [
    _f("provider", "text", "Operator", "Перевозчик"),
    _f("number", "text", "Number", "Рейс"),
    _f("travellers", "text", "Travellers", "Путешественники"),
    _f("coach", "text", "Coach", "Вагон"),
    _f("access_code", "text", "Door code", "Код двери"),
    _f("address", "text", "Address", "Адрес"),
    _f("map", "uri", "Map", "Карта"),
    # On the list too, with role `geo`: the trip page draws a map (ui.map_block).
    _f("where", "geo", "Location", "Место на карте", role="geo"),
    _f("hours", "text", "Opening hours", "Часы работы"),
    _f("phone", "text", "Phone", "Телефон"),
    _f("price", "text", "Price", "Цена"),
    _f("luggage", "text", "Luggage", "Багаж"),
    _f("air_conditioning", "text", "Air conditioning", "Кондиционер"),
    _f("washing_machine", "text", "Washing machine", "Стиральная машина"),
    _f("kitchen", "text", "Kitchen", "Кухня"),
    _f("wifi", "text", "Wi-Fi", "Wi-Fi"),
    # What the edit forms write and the card did not carry yet (hmtrip#127 part 4):
    # a phone prefills a form key from the field of the same key. `remark` is the
    # booking's own free text (item field `notes`; `notes` here is the note refs).
    _f("guests", "text", "Guests", "Гости"),
    _f("remark", "text", "Remark", "Примечание"),
    _f("doc_kind", "text", "Document", "Документ"),
    _f("doc_number", "text", "Document number", "Номер документа"),
    _f("doc_holder", "text", "Holder", "Владелец"),
    _f("doc_valid_from", "text", "Valid from", "Действует с"),
    _f("doc_valid_until", "text", "Valid until", "Действует до"),
    _f("platform", "text", "Platform", "Платформа"),
    _f("delay", "number", "Late, minutes", "Опоздание, мин"),
    _f("cancelled", "bool", "Cancelled", "Отменён"),
    _f("live_source", "text", "Live from", "Источник табло"),
    # A stay's days, one line each, as the card's bars (ui.weather_days); a typical
    # day past the forecast horizon says so. Absent for anything but a stay.
    _f("weather", "text", "Weather", "Погода"),
    _f("attachments", "file", "Files", "Файлы", many=True),
]
DETAIL_ONLY = {"documents"} | {f["key"] for f in DETAIL_FIELDS} - {"where"}
CARD_TEXT = ("provider", "number", "coach", "access_code", "address", "phone", "price",
             "luggage", "air_conditioning", "washing_machine", "kitchen", "wifi", "guests",
             "doc_kind", "doc_number", "doc_holder", "doc_valid_from", "doc_valid_until")

# The web's note box (ui.note_form): one text, saved as typed.
NOTE_FORM = [{"key": "body", "type": "string", "label": "Note"}]


def _add_note(path: str) -> dict:
    """The trip's and the record's "Add a note" (hmtrip#127 part 4): an item
    action that answers the fresh trip or record, whose `notes` names it."""
    return {"id": "note", "label": {"en": "Add a note", "ru": "Добавить заметку"},
            "method": "POST", "path": path + "/{id}/notes", "form": NOTE_FORM}


_BOOKING = {"transport": ("a journey", "поездку"), "lodging": ("a stay", "жильё"),
            "activity": ("an activity", "событие"), "wish": ("a wish", "желание"),
            "docref": ("a document", "документ")}


def _edits() -> list[dict]:
    """One edit per kind (contract 1.28 `when`): a stay's form has no coach box.
    The app still answers 400 for a record of another kind."""
    return [{"id": f"edit-{k}", "label": {"en": "Edit", "ru": "Изменить"},
             "method": "PATCH", "path": RECORDS + "/{id}/" + k, "when": {"type": [k]},
             # Contract 1.17: the client POSTs {} here when the person picks Edit and opens
             # the form with the answer; only Save writes (views.record_proposal).
             "prepare": RECORDS + "/{id}/proposal",
             "form": records.form_for(k)} for k in records.EDITABLE]


def _books() -> list[dict]:
    """The trip's "Add a journey" and the rest: item actions on the trip, as its
    "Add a note", because a 1.16 entity action carries only a choice filter."""
    return [{"id": f"book-{k}", "label": {"en": f"Add {en}", "ru": f"Добавить {ru}"},
             "method": "POST", "path": TRIPS + "/{id}/records/" + k,
             "form": records.form_for(k)} for k, (en, ru) in _BOOKING.items()]


# Contract 1.33 `file` inputs: the files are staged first (§16, app/stage.py),
# the action names their stage ids and attaches all of them or none. The types
# are `ingest`'s: what the readers and the document viewer handle.
def _file(key: str, label: str, many: bool = False) -> dict:
    return {"key": key, "type": "file", "label": label,
            "accepts": routing.ATTACH, "max_bytes": stage.MAX_BYTES, **({"many": True} if many else {})}


# The trip page's "Add documents" (ui upload form, web.upload): booking files,
# read deterministically first, then by the model (hmtrip#137, offline outbox).
ADD_DOCS = {"id": "documents", "label": {"en": "Add documents", "ru": "Добавить документы"},
            "method": "POST", "path": TRIPS + "/{id}/documents",
            "form": [_file("files", "Files", many=True)]}

# The trip page's "Tell the AI" (ui.ai_dialog, web.ai_note; hmtrip#127): words
# and an optional file, one submission, both to the model. The text is a note at
# once; the file skips the deterministic readers. Either may be empty, not both.
TELL_AI = {"id": "ai", "label": {"en": "Tell the AI", "ru": "Рассказать ИИ"},
           "method": "POST", "path": TRIPS + "/{id}/ai",
           "form": [{"key": "text", "type": "string", "label": "What and when",
                     "help": "Saved as a note now; the model reads it for bookings"},
                    _file("file", "File")]}


_DELETE_RECORD = {"id": "delete", "label": {"en": "Delete", "ru": "Удалить"},
                  "method": "DELETE", "path": RECORDS + "/{id}"}


# timeline.Gap.code: every kind of warning, for the `code` enum a gap action filters on.
GAP_CODES = ["unaccounted_nights", "location_discontinuity", "impossible_connection",
             "no_arrival_time"]


VIEWS = {"schema": "hm-views/1", "entities": [
    {
        "kind": "trip",
        "title": {"en": "Trips", "ru": "Поездки"},
        "icon": "trip",
        # A household has tens of trips, not thousands: one page, as the tab strip.
        "list": {"path": TRIPS, "page": "none", "search": True},
        "detail": {"path": TRIPS + "/{id}"},
        "fields": [
            {"key": "name", "type": "text", "role": "title", "label": {"en": "Name", "ru": "Название"}},
            {"key": "when", "type": "text", "role": "subtitle", "label": {"en": "Dates", "ru": "Даты"}},
            {"key": "start", "type": "date", "role": "date", "label": {"en": "From", "ru": "С"}},
            {"key": "end", "type": "date", "label": {"en": "To", "ru": "По"}},
            {"key": "records", "type": "number", "label": {"en": "Records", "ru": "Записи"}},
            {"key": "archived", "type": "bool", "label": {"en": "Archived", "ru": "В архиве"}},
            {"key": "documents", "type": "ref", "of": "document", "many": True,
             "label": {"en": "Documents", "ru": "Документы"}},
            # Detail only, in the trip page's order (timeline.build).
            {"key": "itinerary", "type": "ref", "of": "record", "many": True,
             "label": {"en": "Itinerary", "ru": "Маршрут"}},
            {"key": "gaps", "type": "ref", "of": "gap", "many": True,
             "label": {"en": "Needs attention", "ru": "Требует внимания"}},
            # The trip-wide notes, newest first as the page lists them (notes.for_trip).
            {"key": "notes", "type": "ref", "of": "note", "many": True,
             "label": {"en": "Notes", "ru": "Заметки"}},
            # The trip page's download row (hmtrip#127 part 3), the same routes.
            {"key": "kit", "type": "file", "label": {"en": "PDF kit", "ru": "PDF-комплект"}},
            {"key": "calendar", "type": "file", "label": {"en": "Calendar", "ru": "Календарь"}},
            # The trip page's map as its own SVG, tiles inside (`web.trip_map`); null when
            # nothing on the trip has a place, as the page then draws none (hmtrip#137).
            {"key": "map", "type": "image", "label": {"en": "Map", "ru": "Карта"}},
            {"key": "passes", "type": "file", "many": True,
             "label": {"en": "Wallet passes", "ru": "Посадочные в Wallet"}},
            # The Passes page's cards, one per .pkpass in the order the journeys happen
            # (passcards.cards): what a phone swipes through. `passes` above stays the files.
            {"key": "pass_cards", "type": "ref", "of": "pass", "many": True,
             "label": {"en": "Boarding passes", "ru": "Посадочные"}},
            # What "Save for offline" keeps that is a file: the kit and every original.
            {"key": "offline", "type": "file", "many": True,
             "label": {"en": "For offline", "ru": "Для офлайна"}},
        ],
        # A custom layout names this install (§13, contract 2.23 rule 8): hmtrip.itinerary standalone.
        "layouts": [f"custom:{mount.NAME}.itinerary", "list", "timeline"],
        "actions": [{
            # An entity action (1.16, hmobile#83): the trips page's "Start a trip".
            "id": "start", "label": {"en": "Start a trip", "ru": "Новая поездка"}, "method": "POST",
            "path": TRIPS,
            "form": [{"key": "name", "type": "string", "label": "Name",
                      "help": "Unique; empty names it after the month"}],
        }, {
            "id": "edit", "label": {"en": "Edit", "ru": "Изменить"}, "method": "PATCH",
            "path": TRIPS + "/{id}",
            "form": [
                {"key": "name", "type": "string", "label": "Name",
                 "help": "Unique: the next import files by name"},
                {"key": "archived", "type": "bool", "label": "Archived"},
            ],
        }, _add_note(TRIPS), *_books(), ADD_DOCS, TELL_AI],
    },
    {
        "kind": "document",
        "title": {"en": "Documents", "ru": "Документы"},
        "icon": "document",
        "list": {"path": DOCS, "page": "cursor", "search": True, "filters": [{"key": "trip"}]},
        "detail": {"path": DOCS + "/{id}"},
        "fields": [
            {"key": "name", "type": "text", "role": "title", "label": {"en": "File", "ru": "Файл"}},
            {"key": "kind", "type": "text", "role": "subtitle", "label": {"en": "Kind", "ru": "Тип"}},
            {"key": "page", "type": "image", "role": "thumb", "label": {"en": "First page", "ru": "Первая страница"}},
            {"key": "added", "type": "datetime", "role": "date", "label": {"en": "Added", "ru": "Добавлен"}},
            {"key": "trip", "type": "ref", "of": "trip", "label": {"en": "Trip", "ru": "Поездка"}},
            {"key": "pages", "type": "number", "label": {"en": "Pages", "ru": "Страниц"}},
            # The original, as the web's file row opens it (1.25): a pass with Wallet's type.
            {"key": "file", "type": "file", "label": {"en": "Original", "ru": "Оригинал"}},
            {"key": "bytes", "type": "number", "label": {"en": "Size, bytes", "ru": "Размер, байт"}},
            # Detail and sync item only (a list row leaves it out, as `pages`): the text the web's
            # search reads (`documents.text_cache`), so a phone with no network searches the same
            # content the page does and never re-runs an extraction (hmtrip#137).
            {"key": "text", "type": "text", "label": {"en": "Text", "ru": "Текст"}},
        ],
        "layouts": ["list", "gallery", "timeline"],
        # Only a file that backs no record: web.delete_file's rule, so a
        # booking never cites a document that is gone (a 403 says so).
        "actions": [{"id": "delete", "label": {"en": "Delete", "ru": "Удалить"},
                     "method": "DELETE", "path": DOCS + "/{id}"}],
    },
    {
        "kind": "record",
        "title": {"en": "Bookings", "ru": "Бронирования"},
        "icon": "ticket",
        # `?trip=` is search within a trip (1.16 field filter), combined with `q`.
        "list": {"path": RECORDS, "page": "cursor", "search": True, "filters": [{"key": "trip"}]},
        "detail": {"path": RECORDS + "/{id}"},
        "fields": [
            {"key": "title", "type": "text", "role": "title", "label": {"en": "Booking", "ru": "Бронь"}},
            # The trip page's ref chip, the household's short handle for the booking
            # (renamable on the web), not the operator's confirmation code.
            {"key": "ref", "type": "text", "label": {"en": "Ref", "ru": "Метка"}},
            # The day header's cities: the same text for every record of that day,
            # absent on a day with no journey or stay, and on an undated wish.
            {"key": "route", "type": "text", "label": {"en": "Day route", "ru": "Маршрут дня"}},
            {"key": "clock", "type": "text", "role": "subtitle", "label": {"en": "Time", "ru": "Время"}},
            {"key": "day", "type": "date", "role": "date", "label": {"en": "Day", "ru": "День"}},
            {"key": "type", "type": "enum", "choices": list(KINDS), "label": {"en": "Type", "ru": "Тип"}},
            {"key": "mode", "type": "text", "label": {"en": "By", "ru": "Транспорт"}},
            # A journey's distance (HMCrunchy's travel report:
            # "travel distance is hmtrip's"): great-circle between the two ends, times 1.2 on the
            # ground, `km_source` saying which. Null without both ends placed.
            {"key": "km", "type": "number", "label": {"en": "Distance, km", "ru": "Расстояние, км"}},
            # `mode` stays as typed ("taxi" is a person's word); this is what a reader counts by.
            {"key": "travel_mode", "type": "enum", "choices": ["flight", "train", "car", "bus", "ferry", "other"],
             "label": {"en": "Mode", "ru": "Вид транспорта"}},
            {"key": "km_source", "type": "text", "label": {"en": "Distance from", "ru": "Расстояние по"}},
            {"key": "duration", "type": "text", "label": {"en": "Duration", "ru": "В пути"}},
            {"key": "nights", "type": "number", "label": {"en": "Nights", "ru": "Ночей"}},
            {"key": "from", "type": "text", "label": {"en": "From", "ru": "Откуда"}},
            {"key": "to", "type": "text", "label": {"en": "To", "ru": "Куда"}},
            {"key": "place", "type": "text", "label": {"en": "Place", "ru": "Место"}},
            {"key": "confirmation", "type": "text", "label": {"en": "Reference", "ru": "Номер брони"}},
            {"key": "starts", "type": "datetime", "label": {"en": "Starts", "ru": "Начало"}},
            {"key": "ends", "type": "datetime", "label": {"en": "Ends", "ru": "Конец"}},
            {"key": "trip", "type": "ref", "of": "trip", "label": {"en": "Trip", "ru": "Поездка"}},
            {"key": "documents", "type": "ref", "of": "document", "many": True,
             "label": {"en": "Documents", "ru": "Документы"}},
            # Detail only from here (DETAIL_ONLY): the expanded card's rows, in its order
            # (ui.item), each absent where the booking does not say, never "no".
            *DETAIL_FIELDS,
            # The card's notes, oldest first as the card draws them (notes.for_item).
            {"key": "notes", "type": "ref", "of": "note", "many": True,
             "label": {"en": "Notes", "ru": "Заметки"}},
        ],
        "layouts": ["timeline", "list", "map"],
        "actions": [_add_note(RECORDS), *_edits(), _DELETE_RECORD],
    },
    {
        "kind": "gap",
        "title": {"en": "Needs attention", "ru": "Требует внимания"},
        "icon": "warning",
        "list": {"path": GAPS, "page": "none"},
        "detail": {"path": GAPS + "/{id}"},
        "fields": [
            {"key": "message", "type": "text", "role": "title", "label": {"en": "Warning", "ru": "Предупреждение"}},
            {"key": "remedy", "type": "text", "role": "subtitle", "label": {"en": "What to do", "ru": "Что сделать"}},
            {"key": "starts", "type": "date", "role": "date", "label": {"en": "From", "ru": "С"}},
            {"key": "ends", "type": "date", "label": {"en": "To", "ru": "По"}},
            {"key": "severity", "type": "enum", "choices": ["info", "warn", "error"],
             "label": {"en": "Severity", "ru": "Важность"}},
            # What the warning is about, so an action can say which warnings it is for (`when`).
            {"key": "code", "type": "enum", "choices": GAP_CODES,
             "label": {"en": "Kind", "ru": "Вид"}},
            {"key": "ignored", "type": "bool", "label": {"en": "Ignored", "ru": "Скрыто"}},
            {"key": "trip", "type": "ref", "of": "trip", "label": {"en": "Trip", "ru": "Поездка"}},
            {"key": "records", "type": "ref", "of": "record", "many": True,
             "label": {"en": "Between", "ru": "Между"}},
        ],
        "layouts": ["list", "timeline"],
        # The panel's three answers: the form it draws for each (`gap_block`), and the trip
        # back for the two that add a record, as "Add a journey" (the warning is then gone).
        "actions": [{
            "id": "ignore", "label": {"en": "Ignore", "ru": "Скрыть"}, "method": "PATCH",
            "path": GAPS + "/{id}",
            "form": [{"key": "ignored", "type": "bool", "label": "Ignored"}],
        }, {
            "id": "connect", "label": {"en": "Connect", "ru": "Соединить"}, "method": "POST",
            "path": GAPS + "/{id}/connect", "when": {"code": ["location_discontinuity"]},
            "form": [{"key": "mode", "type": "string", "label": "Taxi, tram, metro, walk",
                      "help": "What it was; empty is a transfer"}],
        }, {
            "id": "stay", "label": {"en": "Add a stay", "ru": "Добавить жильё"}, "method": "POST",
            "path": GAPS + "/{id}/stay", "when": {"code": ["unaccounted_nights"]},
            "form": [{"key": "place", "type": "string", "label": "Where did you sleep?",
                      "help": "Empty is just a stay"}],
        }],
    },
    {
        "kind": "photo",
        "title": {"en": "Photos", "ru": "Фото"},
        "icon": "photo",
        # The trips' galleries in the page's order (photos.assets); `?trip=` is one strip.
        "list": {"path": PHOTOS, "page": "cursor", "filters": [{"key": "trip"}]},
        "detail": {"path": PHOTOS + "/{id}"},
        "fields": [
            {"key": "name", "type": "text", "role": "title", "label": {"en": "File", "ru": "Файл"}},
            {"key": "thumb", "type": "image", "role": "thumb", "label": {"en": "Photo", "ru": "Фото"}},
            # The day it was taken, as the gallery groups; no clock, since EXIF has no zone.
            {"key": "day", "type": "date", "role": "date", "label": {"en": "Taken", "ru": "Снято"}},
            {"key": "where", "type": "geo", "role": "geo", "label": {"en": "Where", "ru": "Где"}},
            {"key": "trip", "type": "ref", "of": "trip", "label": {"en": "Trip", "ru": "Поездка"}},
            # Detail only: the viewer's picture, a video's stream, the original.
            {"key": "picture", "type": "image", "label": {"en": "Picture", "ru": "Снимок"}},
            {"key": "video", "type": "video", "label": {"en": "Video", "ru": "Видео"}},
            {"key": "original", "type": "file", "label": {"en": "Original", "ru": "Оригинал"}},
        ],
        "layouts": ["gallery", "timeline", "map", "list"],
        # A local gallery's photo only (photos.delete_local): an Immich asset is
        # not ours to delete, and that answers 403.
        "actions": [{"id": "delete", "label": {"en": "Delete", "ru": "Удалить"},
                     "method": "DELETE", "path": PHOTOS + "/{id}"}],
    },
    {
        "kind": "note",
        "title": {"en": "Notes", "ru": "Заметки"},
        "icon": "note",
        # Both filters are the web's places for a note: the trip's list and a record's card.
        "list": {"path": NOTES, "page": "cursor", "search": True,
                 "filters": [{"key": "trip"}, {"key": "record"}]},
        "detail": {"path": NOTES + "/{id}"},
        "fields": [
            {"key": "body", "type": "text", "role": "title", "label": {"en": "Note", "ru": "Заметка"}},
            {"key": "added", "type": "datetime", "role": "date", "label": {"en": "Added", "ru": "Добавлена"}},
            {"key": "edited", "type": "datetime", "label": {"en": "Edited", "ru": "Изменена"}},
            {"key": "trip", "type": "ref", "of": "trip", "label": {"en": "Trip", "ru": "Поездка"}},
            {"key": "record", "type": "ref", "of": "record", "label": {"en": "Booking", "ru": "Бронь"}},
        ],
        "layouts": ["list", "timeline"],
        "actions": [{
            "id": "edit", "label": {"en": "Edit", "ru": "Изменить"}, "method": "PATCH",
            "path": NOTES + "/{id}", "form": NOTE_FORM,
        }, {"id": "delete", "label": {"en": "Delete", "ru": "Удалить"},
            "method": "DELETE", "path": NOTES + "/{id}"}],
    },
    {
        "kind": "pass",
        "title": {"en": "Boarding passes", "ru": "Посадочные"},
        "icon": "ticket",
        # The Passes page's cards (passcards.cards), trip by trip in the journeys' order;
        # `?trip=` is one trip's carousel. Read only: a pass is a file somebody else issued.
        "list": {"path": PASSES, "page": "cursor", "filters": [{"key": "trip"}]},
        "detail": {"path": PASSES + "/{id}"},
        "fields": [
            # Operator and the record's city route, as the page's card heading.
            {"key": "title", "type": "text", "role": "title", "label": {"en": "Journey", "ru": "Поездка"}},
            # The passenger: six passes for one flight differ by nothing else.
            {"key": "who", "type": "text", "role": "subtitle", "label": {"en": "Passenger", "ru": "Пассажир"}},
            {"key": "ref", "type": "text", "label": {"en": "Ref", "ru": "Метка"}},
            # The web's glyph name for the kind of journey.
            {"key": "icon", "type": "text", "label": {"en": "Icon", "ru": "Значок"}},
            # The barcode as a PNG, black on white with its quiet zone: a raster, as a phone's
            # image loader cannot decode SVG. Null where the symbology is not drawn.
            {"key": "symbol", "type": "image", "label": {"en": "Barcode", "ru": "Штрих-код"}},
            {"key": "format", "type": "text", "label": {"en": "Barcode format", "ru": "Формат кода"}},
            # What stands in for a symbol that is not drawn: a truthful notice and the pass's own
            # payload, never a code made up. Null while `symbol` is there.
            {"key": "message", "type": "text", "label": {"en": "Barcode note", "ru": "О штрих-коде"}},
            *[_f(f"field{n}_{part}", "text", f"Field {n} {part}", f"Поле {n}: {ru}")
              for n in range(1, 5) for part, ru in (("label", "название"), ("value", "значение"))],
            {"key": "trip", "type": "ref", "of": "trip", "label": {"en": "Trip", "ru": "Поездка"}},
            # The .pkpass itself: Open in Wallet, as the web's button.
            {"key": "original", "type": "file", "label": {"en": "Original", "ru": "Оригинал"}},
        ],
        "layouts": [f"custom:{mount.NAME}.passes", "list"],
    },
]}

TRIP_FORM = {"name", "archived"}


def _trip_row(con: sqlite3.Connection, t) -> dict:
    s = trips.span(con, t["id"])
    start, end = (s[0].isoformat(), s[1].isoformat()) if s else (None, None)
    when = (start if start == end else f"{start} – {end}") if s else None
    return {"id": str(t["id"]), "name": t["name"], "when": when, "start": start, "end": end,
            "records": t["items"], "archived": bool(t["archived"])}


def trip_list(con: sqlite3.Connection, account, q: str = "") -> dict:
    ql = q.strip().lower()
    return {"items": [_trip_row(con, t) for t in accounts.trips_for(con, account)
                      if not ql or ql in (t["name"] or "").lower()], "next": None}


def trip_item(con: sqlite3.Connection, account, tid: int) -> dict | None:
    """The detail, or None when the reader may not see this trip (404)."""
    t = next((r for r in accounts.trips_for(con, account) if r["id"] == tid), None)
    if t is None:
        return None
    docs = [f"hm://{feed.APP}/document/{r['id']}" for r in con.execute(
        "SELECT id FROM documents WHERE trip_id=? ORDER BY id", (tid,))]
    entries = timeline.build(con, tid)
    return {**_trip_row(con, t), "documents": docs,
            "itinerary": [f"hm://{feed.APP}/record/{e.item_id}" for e in entries],
            "pass_cards": [f"hm://{feed.APP}/pass/{c['doc_id']}"
                           for c in passcards.cards(con, tid, entries)],
            "gaps": [f"hm://{feed.APP}/gap/{_gap_id(tid, g)}"
                     for g in timeline.gaps(entries)],
            "notes": [f"hm://{feed.APP}/note/{n['id']}" for n in notes.for_trip(con, tid)],
            "map": None if mapview.layout(entries).empty else f"map?trip={tid}",
            **_trip_files(con, tid, t["name"])}


def _trip_files(con: sqlite3.Connection, tid: int, name: str) -> dict:
    """The download row: `web.download_kit` and `web.download_calendar` name
    their files this way; passes are the `.pkpass` originals (empty: none, as
    the page draws no wallet button); offline is the page's list less what is
    a page or a rendering (`web.trip_page`'s offline_urls)."""
    safe = "".join(c if c.isalnum() else "-" for c in name)
    kit = {"path": f"kit?trip={tid}", "mime": "application/pdf", "name": f"{safe}-kit.pdf"}
    originals = [file_value(d) for d in con.execute(
        "SELECT * FROM documents WHERE trip_id=? ORDER BY id", (tid,))]
    return {"kit": kit,
            "calendar": {"path": f"calendar?trip={tid}", "mime": "text/calendar",
                         "name": f"{safe}.ics"},
            "passes": [f for f in originals if f["mime"] == "application/vnd.apple.pkpass"] or None,
            "offline": [kit, *originals]}


def trip_start(con: sqlite3.Connection, account, body, today) -> tuple[int, dict]:
    """(status, body): `trips.start`, the page's own; 201 and the new trip."""
    if not isinstance(body, dict) or set(body) - {"name"}:
        return 400, {"error": "only name"}
    if body.get("name") is not None and not isinstance(body["name"], str):
        return 400, {"error": "name: a string"}
    tid = trips.start(con, account.id, body.get("name"), today)
    if tid is None:
        return 400, {"error": "name: already taken"}
    from . import sync
    sync.created("trip", tid)
    return 201, trip_item(con, account, tid)


def trip_edit(con: sqlite3.Connection, account, tid: int, body) -> tuple[int, dict]:
    """(status, body): the form's keys only, answered with the fresh item."""
    if trip_item(con, account, tid) is None:
        return 404, {"error": "no such trip"}
    if not isinstance(body, dict) or not body or set(body) - TRIP_FORM:
        return 400, {"error": "only archived, name"}
    if "name" in body and not isinstance(body["name"], str):
        return 400, {"error": "name: a string"}
    if "archived" in body and not isinstance(body["archived"], bool):
        return 400, {"error": "archived: true or false"}
    # Both checked before either is written, so a refused name changes nothing.
    if "name" in body:
        row = con.execute("SELECT name FROM trips WHERE id=?", (tid,)).fetchone()
        if " ".join(body["name"].split()) != row["name"] and not trips.rename(con, tid, body["name"]):
            return 400, {"error": "name: empty or already taken"}
    if "archived" in body:
        trips.set_archived(con, tid, body["archived"])
    return 200, trip_item(con, account, tid)


# --- the itinerary: records and gaps ----------------------------------------

def _gap_id(tid: int, g: "timeline.Gap") -> str:
    """Gaps have no row (timeline.Gap.key): the id is the trip and a digest of
    the fact, so it survives a redraw and moves when the hole moves."""
    return f"{tid}-{hashlib.sha256(g.key.encode()).hexdigest()[:16]}"


def _value(e: "timeline.Entry", name: str):
    return (e.fields.get(name) or {}).get("value")


def _timed(e: "timeline.Entry") -> bool:
    return e.start is not None and not no_time_of_day(_value(e, "start_local"))


def _moment(e: "timeline.Entry", when, zone: str) -> str | None:
    """RFC 3339 only where the ticket's zone is known: a wall clock without
    one has no honest offset, and the `clock` text carries it instead."""
    tz = timeline._zone(e.fields, zone)
    if when is None or tz is None or not _timed(e):
        return None
    return when.replace(tzinfo=tz).isoformat()


def _record_row(tid: int, e: "timeline.Entry", docs: list[int], routes: dict) -> dict:
    timed = _timed(e)
    transport = e.kind == "transport"
    return {
        "id": str(e.item_id), "title": e.title, "ref": e.ref or None,
        "route": routes.get(e.start.date()) if e.start else None,
        "clock": timeline.clock_span(e) if timed else None,
        "day": e.start.date().isoformat() if e.start else None,
        "type": e.kind,
        "mode": _value(e, "mode") if transport else None,
        "travel_mode": mode_of(_value(e, "mode")) if transport else None,
        **(leg_km(e) if transport else {"km": None, "km_source": None}),
        "duration": timeline.duration_text(e) or None,
        "nights": timeline.nights(e),
        "from": _value(e, "from_name") if transport else None,
        "to": _value(e, "to_name") if transport else None,
        "place": None if transport else _value(e, "place_name"),
        "confirmation": _value(e, "confirmation"),
        "starts": _moment(e, e.start, "start_tz"),
        "ends": _moment(e, e.end, "end_tz"),
        "trip": f"hm://{feed.APP}/trip/{tid}",
        "documents": [f"hm://{feed.APP}/document/{d}" for d in docs],
        "where": _where(e),
    }


def _docs_of(con: sqlite3.Connection, item_id: int) -> list[int]:
    return [r[0] for r in con.execute(
        "SELECT document_id FROM item_documents WHERE item_id=? ORDER BY document_id",
        (item_id,))]


def _all_records(con: sqlite3.Connection, account) -> list[tuple[int, "timeline.Entry", dict]]:
    """Every record on the reader's trips, with its trip's day routes. A household
    has tens of trips and hundreds of records: building them all is the trip page's
    own cost."""
    out = []
    for t in accounts.trips_for(con, account):
        entries = timeline.build(con, t["id"])
        routes = places.day_routes(entries)
        out += [(t["id"], e, routes) for e in entries]
    return out


def _trip_filter(con: sqlite3.Connection, account, trip: str | None):
    """(status, ids): the reader's trip ids, or the one `?trip=` names (1.16:
    an id the reader cannot see is 404, as the trip detail)."""
    visible = [r["id"] for r in accounts.trips_for(con, account)]
    if trip is None:
        return 200, visible
    if not trip.isdigit() or int(trip) not in visible:
        return 404, []
    return 200, [int(trip)]


def record_page(con: sqlite3.Connection, account, after: str | None = None,
                limit: int = 50, q: str = "", trip: str | None = None) -> tuple[int, dict]:
    """(status, body): by day newest first, undated last; `next` the last id."""
    if after is not None and not after.isdigit():
        return 400, {"error": "malformed after"}
    st, scope = _trip_filter(con, account, trip)
    if st != 200:
        return st, {"error": "no such trip"}
    limit = max(1, min(limit, 200))
    rows = [r for r in _all_records(con, account) if r[0] in scope]
    ql = q.strip().lower()
    if ql:
        rows = [r for r in rows if ql in r[1].title.lower()]
    rows.sort(key=lambda r: (r[1].start is not None, r[1].start or datetime.min,
                             r[1].item_id), reverse=True)
    if after is not None:
        ids = [r[1].item_id for r in rows]
        if int(after) not in ids:
            return 400, {"error": "malformed after"}
        rows = rows[ids.index(int(after)) + 1:]
    page, more = rows[:limit], len(rows) > limit
    # The documents are the detail's: a list item leaves the key out (§13).
    return 200, {"items": [{k: v for k, v in _record_row(t, e, [], r).items() if k not in DETAIL_ONLY}
                           for t, e, r in page],
                 "next": str(page[-1][1].item_id) if more else None}


def file_value(d) -> dict:
    """A document as a §13 `file` (1.25): the route `web.original` serves, with
    the type it answers with, so a client hands a pass to Wallet and a PDF to
    a viewer without fetching it first."""
    name = d["filename"]
    mime = ("application/vnd.apple.pkpass" if name.lower().endswith(".pkpass")
            else mimetypes.guess_type(name)[0] or "application/octet-stream")
    out = {"path": f"files/{d['id']}", "mime": mime, "name": name}
    if d["byte_size"] is not None:
        out["bytes"] = d["byte_size"]
    return out


MODES = ("flight", "train", "car", "bus", "ferry")
GROUND = 1.2    # a road or a track is longer than the arc: the plan's factor where no route is known


def mode_of(raw) -> str:
    """One of flight, train, car, bus, ferry, other: what a reader counts by (E3)."""
    m = str(raw or "").strip().lower()
    return m if m in MODES else "other"


def leg_km(e: "timeline.Entry") -> dict:
    """`{km, km_source}` of a journey: the great-circle between its two placed ends, on the ground
    times 1.2. Rounded to whole km; null when either end has no coordinates."""
    import math
    try:
        a = float(_value(e, "from_lat")), float(_value(e, "from_lng"))
        b = float(_value(e, "to_lat")), float(_value(e, "to_lng"))
    except (TypeError, ValueError):
        return {"km": None, "km_source": None}
    if not all(-90 <= p[0] <= 90 and -180 <= p[1] <= 180 for p in (a, b)):
        return {"km": None, "km_source": None}
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    d = 2 * 6371.0 * math.asin(math.sqrt(math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2)
                                         * math.sin(math.radians(b[1] - a[1]) / 2) ** 2))
    if mode_of(_value(e, "mode")) == "flight":
        return {"km": round(d), "km_source": "great-circle"}
    return {"km": round(d * GROUND), "km_source": "great-circle x1.2"}


def _where(e: "timeline.Entry") -> dict | None:
    """The place, or a journey's arrival: where a map should open."""
    lat, lon = ((_value(e, "to_lat"), _value(e, "to_lng")) if e.kind == "transport"
                else (_value(e, "lat"), _value(e, "lng")))
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    return {"lat": lat, "lon": lon} if -90 <= lat <= 90 and -180 <= lon <= 180 else None


def _card(con: sqlite3.Connection, e: "timeline.Entry", docs: list[int], place, live) -> dict:
    """The expanded card's values, from the functions `ui.item` draws them with."""
    from . import gplaces, i18n, people
    out = {k: (str(_value(e, k)) if _value(e, k) not in (None, "") else None) for k in CARD_TEXT}
    out["remark"] = str(_value(e, "notes")) if _value(e, "notes") not in (None, "") else None
    lines = people.lines(people.for_item(con, e.item_id))
    out["travellers"] = "\n".join(lines) or None
    address = out["address"]
    out["map"] = (gplaces.maps_url(gplaces.query_for({"place_name": _value(e, "place_name"),
                                                       "address": address}) or address, place)
                  if address else None)
    t = i18n.translator(None)
    out["hours"] = None
    if place is not None and place["hours"]:
        whose = gplaces.found_name(place, str(_value(e, "place_name") or ""))
        out["hours"] = "\n".join(([whose] if whose else [])
                                 + [f"{d} {h}" for d, h in gplaces.week(place["hours"], t)]) or None
    out["platform"] = str(live.track) if live and live.track else None
    out["delay"] = live.delay_minutes if live and live.delay_minutes > 0 else None
    out["cancelled"] = True if live and live.cancelled else None
    out["live_source"] = (live.source or None) if live and (
        out["platform"] or out["delay"] or out["cancelled"]) else None
    marks = ",".join("?" * len(docs))
    rows = con.execute(f"SELECT * FROM documents WHERE id IN ({marks}) ORDER BY id",
                       docs).fetchall() if docs else []
    out["attachments"] = [file_value(d) for d in rows]
    return out


def record_item(con: sqlite3.Connection, account, rid: int, con_factory=None) -> dict | None:
    """The detail: the list row plus the expanded card. `con_factory` lets the
    live board run (it opens its own connections); without it there is none."""
    row = con.execute("SELECT trip_id FROM items WHERE id=?", (rid,)).fetchone()
    if row is None or not accounts.may_access(con, account, row["trip_id"]):
        return None
    entries = timeline.build(con, row["trip_id"])
    e = next((e for e in entries if e.item_id == rid), None)
    if e is None:
        return None
    live = None
    if con_factory is not None:
        from . import live as live_mod
        live = live_mod.for_entries(con_factory, [e]).get(rid)
    return record_detail(con, row["trip_id"], entries, e, places.day_routes(entries), live)


def record_detail(con: sqlite3.Connection, tid: int, entries, e: "timeline.Entry", routes,
                  live=None) -> dict:
    """One record's detail from its trip's built timeline: `record_item`, and
    the sync walk (app/sync.py), which renders a whole trip from one build."""
    from . import gplaces
    docs = _docs_of(con, e.item_id)
    return {**_record_row(tid, e, docs, routes),
            **_card(con, e, docs, gplaces.cached(con, [e.item_id]).get(e.item_id), live),
            "weather": _weather(con, tid, entries, e),
            "notes": [f"hm://{feed.APP}/note/{n['id']}" for n in notes.for_item(con, e.item_id)]}


def _own_record(con: sqlite3.Connection, account, rid: int):
    row = con.execute("SELECT id, trip_id, kind FROM items WHERE id=?", (rid,)).fetchone()
    return row if row is not None and accounts.may_access(con, account, row["trip_id"]) else None


def record_edit(con: sqlite3.Connection, account, rid: int, kind: str, body,
                con_factory=None) -> tuple[int, dict]:
    """`edit-<kind>`: 200 the fresh record. A record of another kind is 400 and
    nothing is written (contract 1.28: the app still checks `when`)."""
    row = _own_record(con, account, rid)
    if row is None or kind not in records.EDITABLE:
        return 404, {"error": "no such record"}
    if row["kind"] != kind:
        return 400, {"error": f"this booking is a {row['kind']}, not a {kind}"}
    if not isinstance(body, dict):
        return 400, {"error": "a JSON object expected"}
    values, err = records.from_api(con, rid, kind, body)
    if err:
        return 400, {"error": err}
    records.edit(con, rid, values)
    return 200, record_item(con, account, rid, con_factory)


def record_delete(con: sqlite3.Connection, account, rid: int) -> tuple[int, dict | None]:
    if _own_record(con, account, rid) is None:
        return 404, {"error": "no such record"}
    records.delete(con, rid)
    return 204, None


def record_create(con: sqlite3.Connection, account, tid: int, kind: str, body) -> tuple[int, dict]:
    """`book-<kind>` on a trip: 200 the fresh trip, as its "Add a note"."""
    if kind not in records.EDITABLE or trip_item(con, account, tid) is None:
        return 404, {"error": "no such trip"}
    if not isinstance(body, dict):
        return 400, {"error": "a JSON object expected"}
    values, err = records.from_api(con, None, kind, body)
    if err:
        return 400, {"error": err}
    values = {k: v for k, v in values.items() if v}
    if not values:
        return 400, {"error": "a booking needs at least one value"}
    from . import sync
    sync.created("record", records.create(con, tid, kind, values))
    return 200, trip_item(con, account, tid)


def record_proposal(con: sqlite3.Connection, account, rid: int, body) -> tuple[int, dict]:
    """`prepare` of every `edit-<kind>` (contract 1.17): `{values, proposals}` for the form.

    `values` are the record's own, which the form opens with; `proposals` are what the
    booking reader (`extract.llm`, the ingest's path B) makes of the record's documents,
    where it differs from them, for the phone to show beside the box with a Use choice. A
    blank box starts with the reader's value instead, since there is nothing to differ from.

    Nothing is written: the model's output goes to the client and only the form's Save, the
    ordinary `edit-<kind>`, changes the record. Access is checked before any model call
    (404), then the shape of the body (400). With the reader switched off there is nothing
    to propose and the answer is the values alone, which opens the form; only a reader that
    is on and fails is 503, because that is an outage the person can retry."""
    from . import purposes
    from .extract import llm
    row = _own_record(con, account, rid)
    if row is None or row["kind"] not in records.EDITABLE:
        return 404, {"error": "no such record"}
    if not isinstance(body, dict) or body:
        return 400, {"error": "an empty JSON object expected"}
    kind = row["kind"]
    item = record_item(con, account, rid)
    string_keys = {records.api_key(n) for n in records.EDITABLE[kind] if n not in records.MOMENTS}
    values: dict = {}
    for f in records.form_for(kind):
        v = item.get(f["key"]) if item else None
        if v not in (None, ""):
            values[f["key"]] = str(v) if f["key"] in string_keys else v
    provider = purposes.provider(con, "ai_extract")[0]
    if not provider or provider == "none":
        return 200, {"values": values, "proposals": {}}
    texts = []
    for d in con.execute(
            "SELECT d.* FROM documents d JOIN item_documents i ON i.document_id=d.id "
            "WHERE i.item_id=? ORDER BY d.id LIMIT 3", (rid,)).fetchall():
        text = ensure_text(con, d)["text_cache"] or ""
        if len(text.strip()) >= 40:
            texts.append((d["filename"], text, d["sha256"]))
    resolved = reconcile.resolve(con, rid)
    best, best_score = None, -1
    for name, text, sha in texts:
        res = llm.extract(text, hint=name, job=f"doc:{sha}")
        if res.off:         # the purpose is off in HMC: the values alone, as with no provider
            return 200, {"values": values, "proposals": {}}
        if res.error:
            return 503, {"error": "the booking reader is not available: " + res.error[:200]}
        for cand in res.items:
            if cand.kind != kind:
                continue
            # The candidate that agrees with the record on most of what it already holds
            # is the same booking read again; a document may list several.
            score = sum(1 for n, v in cand.fields.items()
                        if str(resolved.get(n, {}).get("value") or "") == str(v))
            if score > best_score:
                best, best_score = cand, score
    proposals: dict = {}
    if best is not None:
        for name in records.EDITABLE[kind]:
            if name in records.MOMENTS:
                continue
            v = best.fields.get(name)
            if v in (None, "") or not isinstance(v, (str, int, float)) or isinstance(v, bool):
                continue
            v, key = str(v).strip(), records.api_key(name)
            if key not in values:
                values[key] = v
            elif values[key] != v:
                proposals[key] = v
    return 200, {"values": values, "proposals": proposals}


def _weather(con: sqlite3.Connection, tid: int, entries, e: "timeline.Entry") -> str | None:
    """The stay's days as the card draws them (ui.weather_days, the same
    `weather.for_trip`): the past has none, and neither has anything but a stay."""
    from datetime import timedelta
    from . import i18n, weather
    from .model import LODGING
    if e.kind != LODGING or not e.start:
        return None
    forecast = weather.for_trip(con, tid, entries)
    t = i18n.translator(None)
    lines, day = [], e.start.date()
    while day <= (e.end or e.start).date():
        w = forecast.get(day)
        if w is not None:
            lines.append(f"{t(f'day{day.weekday()}')[:3]} {day:%d.%m} {w.icon} "
                         f"{round(w.tmin)}°…{round(w.tmax)}°"
                         + (f" ({t('typicalWeather')})" if w.typical else ""))
        day += timedelta(days=1)
    if not lines:
        return None
    lines.extend([f"{weather.ATTRIBUTION} (CC BY 4.0)", t("weatherDataSummary")])
    return "\n".join(lines)


def _gap_row(tid: int, g: "timeline.Gap", ignored: bool) -> dict:
    return {"id": _gap_id(tid, g), "code": g.code, "message": g.message, "remedy": g.remedy,
            "starts": g.starts.isoformat() if g.starts else None,
            "ends": g.ends.isoformat() if g.ends else None,
            "severity": g.severity, "ignored": ignored,
            "trip": f"hm://{feed.APP}/trip/{tid}",
            "records": [f"hm://{feed.APP}/record/{i}" for i in g.item_ids]}


def _gaps_of(con: sqlite3.Connection, tid: int) -> list[dict]:
    shown, hidden = timeline.split_gaps(con, tid)
    return [_gap_row(tid, g, False) for g in shown] + [_gap_row(tid, g, True) for g in hidden]


def gap_list(con: sqlite3.Connection, account) -> dict:
    """What still needs attention on the reader's trips, the panel's list; an
    ignored one is reached from its trip (`gaps`), as on the page."""
    out = []
    for t in accounts.trips_for(con, account):
        out += [g for g in _gaps_of(con, t["id"]) if not g["ignored"]]
    return {"items": out, "next": None}


def _find_gap(con: sqlite3.Connection, account, gid: str):
    tid, _, digest = gid.partition("-")
    if not tid.isdigit() or not digest or not accounts.may_access(con, account, int(tid)):
        return None, None
    return int(tid), next((g for g in _gaps_of(con, int(tid)) if g["id"] == gid), None)


def gap_item(con: sqlite3.Connection, account, gid: str) -> dict | None:
    return _find_gap(con, account, gid)[1]


def gap_edit(con: sqlite3.Connection, account, gid: str, body) -> tuple[int, dict]:
    """(status, body): `ignored` only, through the panel's timeline.ignore and
    timeline.restore, so the page, the digest and the kit honour it too."""
    tid, g = _find_gap(con, account, gid)
    if g is None:
        return 404, {"error": "no such gap"}
    if not isinstance(body, dict) or set(body) != {"ignored"} or not isinstance(body["ignored"], bool):
        return 400, {"error": "only ignored, true or false"}
    key = next(x.key for x in timeline.gaps(timeline.build(con, tid)) if _gap_id(tid, x) == gid)
    (timeline.ignore if body["ignored"] else timeline.restore)(con, tid, key)
    return 200, gap_item(con, account, gid)


def _gap_remedy(con: sqlite3.Connection, account, gid: str, body, action: str, code: str,
                key: str) -> tuple[int, dict]:
    """The panel's `connect` and `stay`, one input each: 200 the fresh trip, which no longer
    lists the warning. The gap's own dates and records are the form's hidden fields, so the
    client sends only what the person typed. 404 for a trip the person cannot see or a
    warning that is gone (its id names its dates and records, so a stale one is no match);
    400 names the key and changes nothing, so the phone keeps its draft."""
    tid, g = _find_gap(con, account, gid)
    if g is None:
        return 404, {"error": "no such gap"}
    if g["code"] != code:
        return 400, {"error": f"this warning is not {'a break in the journey' if code == 'location_discontinuity' else 'nights with no stay'}"}
    if not isinstance(body, dict):
        return 400, {"error": "a JSON object expected"}
    for k in body:
        if k != key:
            return 400, {"error": f"{k}: not a field of {action}"}
    value = body.get(key)
    if value is not None and not isinstance(value, str):
        return 400, {"error": f"{key}: a string expected"}
    value = value or ""
    if code == "location_discontinuity":
        a, b = (int(u.rsplit("/", 1)[1]) for u in g["records"])
        records.connect(con, tid, a, b, value)
    else:
        records.add_stay(con, tid, g["starts"] or "", g["ends"] or "", value)
    return 200, trip_item(con, account, tid)


def gap_connect(con: sqlite3.Connection, account, gid: str, body) -> tuple[int, dict]:
    """`connect`: the web's `/gaps/connect` (records.connect) for a break in the journey."""
    return _gap_remedy(con, account, gid, body, "connect", "location_discontinuity", "mode")


def gap_stay(con: sqlite3.Connection, account, gid: str, body) -> tuple[int, dict]:
    """`stay`: the web's `/gaps/stay` (records.add_stay) for nights with no accommodation."""
    return _gap_remedy(con, account, gid, body, "stay", "unaccounted_nights", "place")


def _added(created_at: str | None) -> str | None:
    """SQLite's datetime('now') is UTC without a zone; §13 wants an offset."""
    return created_at.replace(" ", "T") + "Z" if created_at else None


def _page(d) -> str | None:
    """The first page as a picture, where pages.render can make one."""
    suffix = Path(d["filename"]).suffix.lower()
    if suffix in pages.IMAGE or (suffix == pages.PDF and pages.available()):
        return f"files/{d['id']}/page/1.jpg"
    return None


def _doc_row(d) -> dict:
    return {"id": str(d["id"]), "name": d["filename"], "kind": d["kind"],
            "page": _page(d), "added": _added(d["created_at"]),
            "trip": f"hm://{feed.APP}/trip/{d['trip_id']}"}


def doc_page(con: sqlite3.Connection, account, after: str | None = None,
             limit: int = 50, q: str = "", trip: str | None = None) -> tuple[int, dict]:
    """(status, body): newest first, `next` the last id of a full page; `q`
    matches the name or the read text, as routing.search does."""
    if after is not None and not after.isdigit():
        return 400, {"error": "malformed after"}
    limit = max(1, min(limit, 200))
    st, visible = _trip_filter(con, account, trip)
    if st != 200:
        return st, {"error": "no such trip"}
    if not visible:
        return 200, {"items": [], "next": None}
    marks = ",".join("?" * len(visible))
    sql = f"SELECT * FROM documents WHERE trip_id IN ({marks})"
    args: list = list(visible)
    if after is not None:
        sql += " AND id < ?"
        args.append(int(after))
    if q.strip():
        ql = f"%{q.strip().lower()}%"
        sql += " AND (lower(filename) LIKE ? OR lower(text_cache) LIKE ?)"
        args += [ql, ql]
    rows = con.execute(sql + " ORDER BY id DESC LIMIT ?", (*args, limit + 1)).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    return 200, {"items": [_doc_row(d) for d in rows],
                 "next": str(rows[-1]["id"]) if more else None}


def doc_item(con: sqlite3.Connection, account, did: int) -> dict | None:
    d = routing.find(con, account, "document", did)
    return None if d is None else doc_detail(ensure_text(con, d))


def ensure_text(con: sqlite3.Connection, d, store: bool = False):
    """The row with its read text filled: ingest keeps `text_cache` for every file it
    takes in, so only a row from before that, or one whose extraction died, is empty
    (NULL). The same local extraction fills it (`textextract.from_file`, no model), so
    the detail says what the web's search matches. `store` writes it down, and "" is
    stored when the file has no text so it is not read again: the sync walk does (it
    already writes page counts and the log), a GET does not, since a read the contract
    calls zero-write must leave the database as it found it."""
    if d["text_cache"] is not None:
        return d
    try:
        got = textextract.from_file(Path(d["stored_path"]), d["media_type"]).text[:200000]
    except Exception:
        # An unreadable original is no reason to fail a detail or a walk; the text
        # stays NULL and the next read tries again.
        return d
    if not store:
        return {**dict(d), "text_cache": got}
    con.execute("UPDATE documents SET text_cache=? WHERE id=?", (got, d["id"]))
    con.commit()
    return con.execute("SELECT * FROM documents WHERE id=?", (d["id"],)).fetchone()


def doc_detail(d) -> dict:
    return {**_doc_row(d), "pages": d["page_count"], "bytes": d["byte_size"], "file": file_value(d),
            "text": d["text_cache"] or ""}


def doc_delete(con: sqlite3.Connection, account, did: int) -> tuple[int, dict | None]:
    """(status, body); the file on disk and its renderings go with the row."""
    d = routing.find(con, account, "document", did)
    if d is None:
        return 404, {"error": "no such document"}
    if routing.used(con, did):
        return 403, {"error": "this is part of an itinerary; remove the record in HMTrip"}
    stored = ingest.forget(con, did, via="ui", person=feed.person(account))
    if stored:
        pages.forget(Path(stored), did)
        try:
            Path(stored).unlink(missing_ok=True)
        except OSError:
            pass
    return 204, None


# --- notes (hmtrip#127 part 4) ------------------------------------------------
#
# The trip page's notes and a record card's, through app/notes.py as the page's
# `/note` and `/notes/{id}`. One difference, on purpose: the web's emptied box
# deletes, but a §13 action answers the fresh item, so an empty `body` is a 400
# that names the key and the phone keeps its draft; Delete is its own action.


def _note_row(n) -> dict:
    return {"id": str(n["id"]), "body": n["body"], "added": _added(n["created_at"]),
            "edited": _added(n["edited_at"]), "trip": f"hm://{feed.APP}/trip/{n['trip_id']}",
            "record": f"hm://{feed.APP}/record/{n['item_id']}" if n["item_id"] else None}


def note_body(body) -> tuple[str | None, str | None]:
    """(text, error): the form's one key, a string with something in it."""
    if not isinstance(body, dict) or set(body) != {"body"}:
        return None, "only body"
    if not isinstance(body["body"], str) or not body["body"].strip():
        return None, "body: empty"
    return body["body"].strip(), None


def note_target(con: sqlite3.Connection, account, kind: str, id_: int) -> tuple[int, int | None] | None:
    """(trip, record or None) the new note is filed under, or None (404)."""
    if kind == "trip":
        return (id_, None) if trip_item(con, account, id_) is not None else None
    row = con.execute("SELECT trip_id FROM items WHERE id=?", (id_,)).fetchone()
    if row is None or not accounts.may_access(con, account, row["trip_id"]):
        return None
    return row["trip_id"], id_


def note_page(con: sqlite3.Connection, account, after: str | None = None, limit: int = 50,
              q: str = "", trip: str | None = None, record: str | None = None) -> tuple[int, dict]:
    """(status, body): newest first, `next` the last id of a full page; `q`
    matches the text; `record` a record the reader cannot see is 404."""
    if after is not None and not after.isdigit():
        return 400, {"error": "malformed after"}
    limit = max(1, min(limit, 200))
    st, visible = _trip_filter(con, account, trip)
    if st != 200:
        return st, {"error": "no such trip"}
    if record is not None and (not record.isdigit()
                               or note_target(con, account, "record", int(record)) is None):
        return 404, {"error": "no such record"}
    if not visible:
        return 200, {"items": [], "next": None}
    sql = f"SELECT * FROM notes WHERE trip_id IN ({','.join('?' * len(visible))})"
    args: list = list(visible)
    if record is not None:
        sql += " AND item_id = ?"
        args.append(int(record))
    if after is not None:
        sql += " AND id < ?"
        args.append(int(after))
    if q.strip():
        sql += " AND lower(body) LIKE ?"
        args.append(f"%{q.strip().lower()}%")
    rows = con.execute(sql + " ORDER BY id DESC LIMIT ?", (*args, limit + 1)).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    return 200, {"items": [_note_row(n) for n in rows],
                 "next": str(rows[-1]["id"]) if more else None}


def note_item(con: sqlite3.Connection, account, nid: int) -> dict | None:
    n = notes.get(con, nid)
    if n is None or not accounts.may_access(con, account, n["trip_id"]):
        return None
    return _note_row(n)


def note_edit(con: sqlite3.Connection, account, nid: int, body) -> tuple[int, dict]:
    if note_item(con, account, nid) is None:
        return 404, {"error": "no such note"}
    text, err = note_body(body)
    if err:
        return 400, {"error": err}
    notes.edit(con, nid, text)
    return 200, note_item(con, account, nid)


def note_delete(con: sqlite3.Connection, account, nid: int) -> tuple[int, dict | None]:
    if note_item(con, account, nid) is None:
        return 404, {"error": "no such note"}
    notes.delete(con, nid)
    return 204, None


# --- photos (hmtrip#127 part 4) -----------------------------------------------
#
# The trip's gallery as the photos page draws it, every byte through the page's
# own proxy (`web.photo_media`, which checks `photos.may_serve`), so a phone
# never learns an Immich address or key. An asset id is unique only within its
# trip (album_assets' key), so the item id is `<trip>-<asset>`.

PHOTO_ID = re.compile(r"^(\d+)-([0-9A-Za-z-]{1,52})$")


def _photo_row(tid: int, a, detail: bool = False) -> dict:
    media = f"photo/{a['asset_id']}?trip={tid}&size="
    day = None
    if a["taken_at"]:
        try:
            day = datetime.fromisoformat(a["taken_at"].replace("Z", "+00:00")).date().isoformat()
        except ValueError:
            day = None
    row = {"id": f"{tid}-{a['asset_id']}", "name": a["filename"] or a["asset_id"],
           "thumb": media + "thumbnail", "day": day,
           "where": ({"lat": a["lat"], "lon": a["lon"]}
                     if a["lat"] is not None and a["lon"] is not None else None),
           "trip": f"hm://{feed.APP}/trip/{tid}"}
    if detail:
        video = a["kind"] == "VIDEO"
        name = a["filename"] or a["asset_id"]
        row |= {"picture": media + "preview", "video": media + "video" if video else None,
                "original": {"path": media + "original", "name": name.replace("/", "-"),
                             "mime": mimetypes.guess_type(name)[0]
                             or ("video/mp4" if video else "image/jpeg")}}
    return row


def photo_page(con: sqlite3.Connection, account, after: str | None = None, limit: int = 50,
               trip: str | None = None) -> tuple[int, dict]:
    """(status, body): trip by trip, each in its gallery's order; `next` the last id."""
    st, scope = _trip_filter(con, account, trip)
    if st != 200:
        return st, {"error": "no such trip"}
    limit = max(1, min(limit, 200))
    rows = [(tid, a) for tid in scope for a in photos.assets(con, tid)]
    if after is not None:
        ids = [f"{tid}-{a['asset_id']}" for tid, a in rows]
        if after not in ids:
            return 400, {"error": "malformed after"}
        rows = rows[ids.index(after) + 1:]
    page, more = rows[:limit], len(rows) > limit
    return 200, {"items": [_photo_row(tid, a) for tid, a in page],
                 "next": f"{page[-1][0]}-{page[-1][1]['asset_id']}" if more else None}


def _find_photo(con: sqlite3.Connection, account, pid: str):
    m = PHOTO_ID.match(pid)
    if m is None or not accounts.may_access(con, account, int(m.group(1))):
        return None
    a = con.execute("SELECT * FROM album_assets WHERE trip_id=? AND asset_id=?",
                    (int(m.group(1)), m.group(2))).fetchone()
    return (int(m.group(1)), a) if a is not None else None


def photo_item(con: sqlite3.Connection, account, pid: str) -> dict | None:
    found = _find_photo(con, account, pid)
    return _photo_row(*found, detail=True) if found else None


def photo_delete(con: sqlite3.Connection, account, pid: str) -> tuple[int, dict | None]:
    found = _find_photo(con, account, pid)
    if found is None:
        return 404, {"error": "no such photo"}
    if not photos.delete_local(con, found[0], found[1]["asset_id"]):
        return 403, {"error": "this photo is in Immich; delete it there"}
    return 204, None


# --- passes ----------------------------------------------------------------
#
# A pass is a `.pkpass` document seen as the Passes page's card (hmtrip#144), so
# its id is the document's and it is scoped as a document is. The cards are
# computed by `passcards.cards`, the page's own function, and not stored: a pass
# has no row of its own to drift from the file.

def pass_symbol(card: dict) -> str | None:
    """The route of the card's PNG barcode (web.pass_barcode), None when no
    symbol is drawn for it."""
    return f"files/{card['doc_id']}/barcode.png" if card["matrix"] else None


def _pass_message(card: dict, t) -> str | None:
    """The text that stands in for a symbol that is not drawn (null while it is):
    a notice in the reader's language, and the pass's own payload beneath it where
    there is one, as the page prints it. Never a code built from anything else."""
    if card["matrix"]:
        return None
    if not (card["format"] or card["message"]):
        return t("passNoBarcode")
    notice = t("passNoSymbol", fmt=card["format"] or "?")
    return f"{notice}\n{card['message']}" if card["message"] else notice


def _pass_row(tid: int, card: dict, t) -> dict:
    """List and detail alike: a card is small, and the carousel needs all of it."""
    row = {"id": str(card["doc_id"]), "title": card["title"], "who": card["who"],
           "ref": card["ref"] or None, "icon": card["icon"], "symbol": pass_symbol(card),
           "format": card["format"] or None, "message": _pass_message(card, t)}
    for n in range(1, 5):
        label, value = card["fields"][n - 1] if n <= len(card["fields"]) else (None, None)
        row[f"field{n}_label"], row[f"field{n}_value"] = label, value
    row["trip"] = f"hm://{feed.APP}/trip/{tid}"
    row["original"] = file_value({"id": card["doc_id"], "filename": card["filename"],
                                  "byte_size": card["byte_size"]})
    return row


def pass_page(con: sqlite3.Connection, account, after: str | None = None, limit: int = 50,
              trip: str | None = None) -> tuple[int, dict]:
    """(status, body): trip by trip, each in the Passes page's order; `next` the last id."""
    st, scope = _trip_filter(con, account, trip)
    if st != 200:
        return st, {"error": "no such trip"}
    limit = max(1, min(limit, 200))
    t = i18n.translator(account.language)
    rows = [(tid, c) for tid in scope for c in passcards.cards(con, tid)]
    if after is not None:
        ids = [str(c["doc_id"]) for _tid, c in rows]
        if after not in ids:
            return 400, {"error": "malformed after"}
        rows = rows[ids.index(after) + 1:]
    page, more = rows[:limit], len(rows) > limit
    return 200, {"items": [_pass_row(tid, c, t) for tid, c in page],
                 "next": str(page[-1][1]["doc_id"]) if more else None}


def find_pass(con: sqlite3.Connection, account, pid: str):
    """(trip id, card) of one pass the reader may see, else None: unknown, not a
    pass, unreadable and someone else's are one answer."""
    if not pid.isdigit():
        return None
    d = routing.find(con, account, "document", int(pid))
    if d is None or not d["filename"].lower().endswith(".pkpass"):
        return None
    card = next((c for c in passcards.cards(con, d["trip_id"]) if c["doc_id"] == d["id"]), None)
    return (d["trip_id"], card) if card else None


def pass_item(con: sqlite3.Connection, account, pid: str) -> dict | None:
    found = find_pass(con, account, pid)
    return _pass_row(found[0], found[1], i18n.translator(account.language)) if found else None


def pass_resources(card: dict) -> list[dict]:
    """What an offline copy of the pass needs: its barcode and the .pkpass. Both
    required, neither optional: a boarding pass that waits on the network to draw
    its code is no use at the gate."""
    f = file_value({"id": card["doc_id"], "filename": card["filename"],
                    "byte_size": card["byte_size"]})
    out = [{"path": f["path"], "sha256": card["sha256"], "bytes": card["byte_size"],
            "mime": f["mime"], "optional": False}]
    if card["matrix"]:
        raw = passcards.png(card["matrix"])
        out.insert(0, {"path": pass_symbol(card), "sha256": hashlib.sha256(raw).hexdigest(),
                       "bytes": len(raw), "mime": "image/png", "optional": False})
    return out
