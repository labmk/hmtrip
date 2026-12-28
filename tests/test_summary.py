"""The batch reply: what the bot says after you throw a pile of files at it.

The requirement, in the operator's words: ingesting a batch should produce an
executive summary of the timeline, not an acknowledgement per file. So the
assertions here are mostly about what is *not* sent.
"""
from __future__ import annotations

import time

import pytest

from app import db, summary
from app.extract import reconcile
from app.model import ExtractedItem, LODGING, TRANSPORT
from app.telegram import BATCH_QUIET, Config, Telegram


@pytest.fixture
def con(tmp_path):
    c = db.connect(tmp_path / "t.sqlite")
    c.execute("INSERT INTO trips(id, name) VALUES(1,'August 2026 · Spain')")
    c.commit()
    return c


def add(con, kind, **fields):
    return reconcile.store(con, 1, None,
                           [(ExtractedItem(kind, fields, 0.95).clean(), "machine", None)])[0]


def trip(con):
    add(con, LODGING, place_name="Apartamentos Sinteticos",
        start_local="2026-08-14T15:00:00", end_local="2026-08-17T11:00:00")
    add(con, TRANSPORT, mode="train", number="06021",
        start_local="2026-08-17T11:34:00", end_local="2026-08-17T14:22:00",
        from_name="Málaga-María Zambrano", to_name="Madrid Atocha")


@pytest.fixture
def bot(tmp_path, monkeypatch):
    b = Telegram(Config(token="x", allowed_users={7}, chat_trips={100: 1},
                        storage=tmp_path / "store", llm_provider=None))
    b.sent = []
    monkeypatch.setattr(b, "send",
                        lambda chat, text, silent=False, **kw: b.sent.append((chat, text)))
    return b


def message(text: str = "", **extra) -> dict:
    # A PRIVATE chat since 2026-08-17: the bot answers only where it is being
    # spoken to, and in a private chat there is nobody else it could be for.
    return {"chat": {"id": 100, "type": "private"}, "from": {"id": 7},
            "text": text, **extra}


# --- the digest itself ----------------------------------------------------

def test_digest_names_the_trip_its_span_and_every_record(con):
    trip(con)
    out = summary.digest(con, 1)
    assert "August 2026 · Spain" in out
    assert "14–17 Aug 2026" in out
    assert "2 record(s)" in out
    assert "apt1" in out and "train1" in out, "records are named by their handles"
    assert "(2h 48m)" in out, "a journey's duration is the point of the timeline"


def test_digest_reports_what_is_missing(con):
    trip(con)
    add(con, TRANSPORT, mode="train", number="06132",
        start_local="2026-08-21T13:30:00", end_local="2026-08-21T15:24:00",
        from_name="Madrid-Chamartín-Clara Campoamor", to_name="Valencia Joaquín Sorolla")
    out = summary.digest(con, 1)
    assert "need attention" in out.lower()
    assert "no accommodation" in out


def test_digest_is_plain_text(con):
    """No markup at all: a Telegram parse failure does not render badly, it
    silently loses the message, and station names are full of _ * [ and <."""
    trip(con)
    out = summary.digest(con, 1)
    assert "<" not in out and "*" not in out and "_" not in out


def test_a_long_trip_is_truncated_but_says_so(con):
    for day in range(1, 20):
        add(con, "activity", place_name=f"Museum {day}",
            start_local=f"2026-08-{day:02d}T10:00:00")
    out = summary.digest(con, 1, max_lines=5)
    assert "and 14 more" in out


def test_an_empty_trip_says_so_rather_than_rendering_nothing(con):
    assert "Nothing filed yet" in summary.digest(con, 1)


# --- batching -------------------------------------------------------------

def test_a_batch_is_answered_once_not_per_message(con, bot):
    # Phrased as a note request since 2026-08-17: the bot shares a chat with
    # the family's own conversation and files only what it is asked to.
    trip(con)
    for i in range(4):
        bot.handle(con, message(f"note that number {i} arrived"))
    # One sign of life while it works, and nothing else until the chat settles.
    assert len(bot.sent) == 1 and "Got it" in bot.sent[0][1]

    bot.flush_due(con, now=time.monotonic() + BATCH_QUIET + 1)
    assert len(bot.sent) == 2
    reply = bot.sent[1][1]
    assert "Filed 4 item(s)" in reply
    assert "August 2026 · Spain" in reply, "the summary is the timeline, not a receipt"
    assert "train1" in reply


def test_the_batch_stays_open_while_files_keep_arriving(con, bot):
    bot.handle(con, message("note that the first one arrived"))
    bot.flush_due(con, now=time.monotonic())      # still busy
    assert len(bot.sent) == 1
    assert 100 in bot.batches


def test_asking_for_the_timeline_flushes_first(con, bot):
    """Otherwise /timeline answers from a half-ingested batch and the batch
    then repeats itself a few seconds later."""
    trip(con)
    bot.handle(con, message("note that this is a note"))
    bot.handle(con, message("/timeline"))
    assert not bot.batches
    assert "Filed 1 item(s)" in bot.sent[1][1]


def test_a_command_that_no_longer_exists_is_not_filed(con, bot):
    """`/gaps` used to fall through to the note path and reach the language
    model as free text. The verb is gone now (one keyboard button, `/timeline`)
    and a stray slash-command must still never become a travel note."""
    trip(con)
    bot.handle(con, message("/gaps"))
    assert not bot.batches
    assert con.execute("SELECT count(*) c FROM notes").fetchone()["c"] == 0


def test_a_stranger_gets_nothing_even_in_a_bound_chat(con, bot):
    bot.handle(con, {"chat": {"id": 100}, "from": {"id": 999}, "text": "/timeline"})
    assert bot.sent == []


def test_a_stay_is_counted_in_nights(con):
    trip(con)
    assert "(3 nights)" in summary.digest(con, 1)


# --- formatting -----------------------------------------------------------

def test_markup_escapes_an_ampersand_in_a_place_name(con):
    """The live trip contains "Retiro Park & Movistar Arena". One unescaped
    ampersand makes Telegram answer 400 and the message is LOST — the user
    simply never hears back from a batch they just dropped."""
    add(con, LODGING, place_name="Retiro Park & Movistar Arena <Salamanca>",
        start_local="2026-08-17T15:00:00", end_local="2026-08-21T11:00:00")
    out = summary.digest(con, 1, markup=True)
    assert "&amp;" in out and "&lt;Salamanca&gt;" in out
    assert "Park & Movistar" not in out, "a raw & would be a 400 from Telegram"


def test_markup_uses_only_bold(con):
    """Telegram rejects unknown tags outright."""
    trip(con)
    out = summary.digest(con, 1, markup=True)
    import re
    assert set(re.findall(r"</?([a-z]+)>", out)) <= {"b"}
    assert out.count("<b>") == out.count("</b>")


def test_day_headers_and_the_title_are_bold(con):
    trip(con)
    out = summary.digest(con, 1, markup=True)
    assert "<b>August 2026 · Spain — 14–17 Aug 2026</b>" in out
    assert "<b>Fri 14 Aug</b>" in out


def test_every_record_carries_an_icon(con):
    trip(con)
    out = summary.digest(con, 1, markup=True)
    assert "🏨" in out and "🚂" in out


def test_a_connector_shows_no_duration(con):
    """A taxi built by Connect spans the hole between two legs, so its
    "duration" is the gap, not a cab ride — printing it asserts something no
    document said."""
    add(con, TRANSPORT, mode="taxi", from_name="Atocha", to_name="Salamanca",
        start_local="2026-08-17T14:22:00", end_local="2026-08-17T15:00:00")
    add(con, TRANSPORT, mode="flight", number="FR5095", from_name="Nuremberg",
        to_name="Malaga", start_local="2026-08-14T11:45:00",
        end_local="2026-08-14T14:50:00")
    out = summary.digest(con, 1)
    taxi = [l for l in out.split("\n") if "taxi" in l][0]
    flight = [l for l in out.split("\n") if "flight" in l][0]
    assert "(0h 38m)" not in taxi
    assert "(3h 05m)" in flight, "a scheduled journey still states its duration"


def test_plain_mode_is_still_tag_free(con):
    trip(con)
    assert "<" not in summary.digest(con, 1)


def test_the_batch_reply_is_html(con, bot, monkeypatch):
    """HTML, never Markdown — a parse failure loses the message rather than
    rendering it badly. (It used to carry a reply keyboard too; that grid was a
    second menu that drifted out of step with the real one and is gone.)"""
    seen = {}
    monkeypatch.setattr(bot, "send", lambda chat, text, silent=False, **kw:
                        seen.update(kw) or None)
    trip(con)
    bot.handle(con, message("note that this is a note"))
    bot.flush(con, 100)
    assert seen.get("html")


def test_truncation_never_splits_a_tag(bot):
    """A blind text[:4000] can cut through <b>…</b>, and an unbalanced tag is a
    400 — the whole message vanishes rather than arriving short."""
    long = "\n".join(f"<b>day {i}</b>\n{'x' * 120}" for i in range(80))
    out = bot._fit(long, html=True)
    assert len(out) <= 4000
    assert out.count("<b>") == out.count("</b>")


def test_the_receipt_survives_when_the_picture_cannot_be_drawn(con, bot, monkeypatch):
    """The receipt rides as the picture's caption — but if the picture cannot
    be drawn, the "what was filed" half must not vanish with it."""
    monkeypatch.setattr(bot, "send_map", lambda *a, **k: False)
    monkeypatch.setattr(bot, "send_timeline", lambda *a, **k: False)
    trip(con)
    bot.handle(con, message("note that this is a note"))
    bot.flush(con, 100)
    assert "Filed 1 item(s)" in bot.sent[-1][1]


def test_the_receipt_moves_to_the_caption_when_the_picture_goes(con, bot, monkeypatch):
    """A picture of the timeline replaces the wall of text; the receipt becomes
    its caption rather than being repeated below it."""
    seen = {}
    monkeypatch.setattr(bot, "send_map", lambda *a, **k: True)
    monkeypatch.setattr(bot, "send_timeline",
                        lambda con_, chat, trip_, t, caption="": seen.update(
                            caption=caption) or True)
    trip(con)
    bot.handle(con, message("note that this is a note"))
    bot.flush(con, 100)
    assert "Filed 1 item(s)" in seen["caption"]
    assert not any("Filed 1 item(s)" in text for _, text in bot.sent[1:]), \
        "and is not repeated below it"
