"""The bot as an assistant: three things arrive, and it works out which.

Telegram is never contacted — `send`, `send_photo` and `download` are replaced
— so what is asserted is what the bot decided, not what a network did.

The surface is one verb (`/timeline`). Everything else is inferred: a document,
a photograph, or something said to the bot. The tests below are mostly about
the boundaries between those three, because that is where a wrong guess costs
something: a boarding pass in the holiday album, or a family's conversation
filed as travel notes.
"""
from __future__ import annotations

import pytest

from app import db, intents, telegram

CHAT, USER, TRIP, BOT_ID = -100200300, 42, 1, 9999


def message(text: str = "", private: bool = False, **extra) -> dict:
    msg = {"chat": {"id": CHAT, "type": "private" if private else "group"},
           "from": {"id": USER}, "date": 1786000000}
    if text:
        msg["text"] = text
    msg.update(extra)
    return msg


def photo(width: int = 1280, height: int = 960, **extra) -> dict:
    """An image sent as a photo: Telegram gives no filename and no metadata."""
    return message(photo=[{"file_id": "f1", "width": width, "height": height}],
                   **extra)


def as_file(name: str, **extra) -> dict:
    return message(document={"file_id": "f1", "file_name": name}, **extra)


@pytest.fixture
def con(tmp_path):
    c = db.connect(tmp_path / "t.sqlite")
    db.migrate(c)
    c.execute("INSERT INTO trips(id, name) VALUES(?, 'Spain 2026')", (TRIP,))
    c.execute("INSERT INTO users(id, username, role) VALUES(1,'m','admin')")
    c.commit()
    return c


@pytest.fixture
def bot(monkeypatch, tmp_path, con):
    from app import photos
    monkeypatch.setattr(photos, "PHOTOS_DIR", tmp_path / "photos")
    photos.start_local(con, TRIP, 1, "Spain 2026")
    cfg = telegram.Config(token="x", allowed_users={USER},
                          chat_trips={CHAT: TRIP},
                          storage=tmp_path / "store", llm_provider=None)
    b = telegram.Telegram(cfg)
    b.sent, b.filed, b.albumed = [], [], []
    b._identity = {"id": BOT_ID, "username": "novakovi_travel_bot"}
    monkeypatch.setattr(b, "send",
                        lambda chat, text, *a, **k: b.sent.append(text))
    monkeypatch.setattr(b, "send_photo",
                        lambda chat, data, name, caption="": b.sent.append(caption))
    monkeypatch.setattr(b, "_ingest_document",
                        lambda con_, chat, trip, doc, t: b.filed.append(doc))
    monkeypatch.setattr(b, "_to_album",
                        lambda con_, chat, trip, doc, msg: b.albumed.append(doc))
    monkeypatch.setattr(b, "_peek", lambda doc: getattr(b, "meta", {}))
    return b


# --- what arrives, and where it goes --------------------------------------

def test_a_pdf_is_a_document(bot, con):
    bot.handle(con, as_file("boarding.pdf"))
    assert len(bot.filed) == 1 and not bot.albumed


def test_a_screenshot_sent_as_a_file_is_a_document(bot, con):
    """Measured on the operator's own screenshots: PNG, 1290x2796 — the exact
    iPhone screen — and no capture date. Cameras do not write PNG."""
    bot.meta = {"width": 1290, "height": 2796, "taken_at": None, "lat": None}
    bot.handle(con, as_file("IMG_4645.PNG"))
    assert len(bot.filed) == 1 and not bot.albumed


def test_a_camera_photo_sent_as_a_file_goes_to_the_album(bot, con):
    from datetime import datetime
    bot.meta = {"width": 4032, "height": 3024,
                "taken_at": datetime(2026, 8, 17, 9, 0), "lat": 36.7}
    bot.handle(con, as_file("IMG_1523.jpg"))
    assert len(bot.albumed) == 1 and not bot.filed


def test_a_caption_settles_it(bot, con):
    """What the person said beats anything the file says about itself."""
    bot.handle(con, photo(caption="our tickets for tomorrow"))
    assert len(bot.filed) == 1 and not bot.albumed
    bot.handle(con, photo(caption="фото с пляжа"))
    assert len(bot.albumed) == 1


def test_an_image_with_no_evidence_is_asked_about(bot, con):
    """Telegram strips the filename and every Exif field from an image sent as
    a photo, so there is nothing left to reason from. Asking beats a coin toss:
    a boarding pass in the album is a missing record."""
    bot.handle(con, photo())
    assert not bot.filed and not bot.albumed
    assert bot.sent and "document or a photo" in bot.sent[0].lower()


def test_the_one_word_answer_files_what_was_waiting(bot, con):
    bot.handle(con, photo())
    bot.handle(con, message("document"))
    assert len(bot.filed) == 1 and not bot.albumed

    bot.sent.clear()
    bot.handle(con, photo())
    bot.handle(con, message("Фото"))
    assert len(bot.albumed) == 1


def test_a_burst_is_one_question_not_five(bot, con):
    """Five pictures posted together are one decision. Asking five times is how
    a helpful bot becomes the thing people mute."""
    for i in range(5):
        bot.handle(con, photo(media_group_id="mg1"))
    assert len(bot.sent) == 1
    bot.handle(con, message("photo"))
    assert len(bot.albumed) == 5


# --- what is said, and to whom --------------------------------------------

def test_the_family_talking_is_left_alone(bot, con):
    """The failure this replaces: every message filed, each with a receipt and
    a timeline picture, and somebody's password stored as a trip note."""
    bot.handle(con, message("Мы сейчас идем в музей Пикассо"))
    bot.handle(con, message("Он же в Барселоне?"))
    assert bot.sent == []
    assert con.execute("SELECT count(*) c FROM notes").fetchone()["c"] == 0


def test_a_question_is_answered_when_the_bot_is_addressed(bot, con, monkeypatch):
    from app import ask as ask_mod
    asked = []
    monkeypatch.setattr(ask_mod, "answer",
                        lambda *a, **k: asked.append(a[2]) or type(
                            "R", (), {"text": "yes"})())
    bot.handle(con, message("@novakovi_travel_bot does apt2 have a washing machine?"))
    assert asked == ["does apt2 have a washing machine?"]
    assert bot.sent[-1] == "yes"


def test_a_reply_to_the_bot_continues_the_conversation(bot, con, monkeypatch):
    from app import ask as ask_mod
    monkeypatch.setattr(ask_mod, "answer",
                        lambda *a, **k: type("R", (), {"text": "at 11:45"})())
    bot.handle(con, message("and what time?",
                            reply_to_message={"from": {"id": BOT_ID}}))
    assert bot.sent[-1] == "at 11:45"


def test_a_note_is_attached_to_the_record_it_names(bot, con):
    con.execute("INSERT INTO items(id, trip_id, kind, ref) "
                "VALUES(5, ?, 'lodging', 'apt3')", (TRIP,))
    con.execute("INSERT INTO item_fields(item_id, field, value, path) "
                "VALUES(5, 'place_name', 'Alojamiento junto al Oceanogràfic', 'human')")
    con.commit()
    bot.handle(con, message("please add a note to my stay at Oceanogràfic "
                            "that the lift is broken", private=True))
    row = con.execute("SELECT item_id, body FROM notes").fetchone()
    assert row["item_id"] == 5 and "lift is broken" in row["body"]


def test_a_note_whose_target_is_unknown_is_kept_and_said_so(bot, con):
    """A note silently attached to the wrong record is worse than one attached
    to none."""
    bot.handle(con, message("add a note to the hotel in Lisbon that it is nice",
                            private=True))
    row = con.execute("SELECT item_id FROM notes").fetchone()
    assert row is not None and row["item_id"] is None
    assert any("Lisbon" in m for m in bot.sent)


def test_a_dead_command_never_becomes_a_question(bot, con, monkeypatch):
    """This bot's oldest recurring bug: an unadvertised verb falling through to
    the free-text path. /gaps was once filed as a note and sent to a model."""
    from app import ask as ask_mod
    monkeypatch.setattr(ask_mod, "answer",
                        lambda *a, **k: pytest.fail("a command reached the model"))
    bot.handle(con, message("/gaps", private=True))
    assert con.execute("SELECT count(*) c FROM notes").fetchone()["c"] == 0


# --- the one verb ---------------------------------------------------------

def test_timeline_sends_no_map(bot, con, monkeypatch):
    """Two pictures for one question was one too many."""
    drawn = []
    monkeypatch.setattr(bot, "send_timeline", lambda *a, **k: drawn.append("t") or True)
    monkeypatch.setattr(bot, "send_map",
                        lambda *a, **k: pytest.fail("the map is not sent any more"))
    bot.handle(con, message("/timeline"))
    assert drawn == ["t"]


def test_there_is_one_menu_and_no_reply_keyboard():
    """The persistent grid was a second menu to keep in step with the first,
    and it was not: it still offered verbs that had been deleted. Telegram's
    own / menu is fed from COMMANDS, so there is one list and it cannot drift.
    """
    assert [c for c, _ in telegram.COMMANDS] == ["timeline", "pdf_kit"]
    assert not hasattr(telegram, "KEYBOARD")


def test_the_stale_keyboard_is_taken_away_from_the_chat(monkeypatch, tmp_path):
    """Deleting it from the code leaves it on the family's screens: a
    persistent keyboard lives in the client until something removes it."""
    import json
    cfg = telegram.Config(token="x", allowed_users={USER},
                          chat_trips={CHAT: TRIP},
                          storage=tmp_path / "store", llm_provider=None)
    b = telegram.Telegram(cfg)
    calls = []
    monkeypatch.setattr(b, "_call", lambda method, params=None, **k:
                        calls.append((method, params)) or {})
    b.send(CHAT, "first thing after the deploy")
    b.send(CHAT, "and the next one")
    first, second = calls[0][1], calls[1][1]
    assert json.loads(first["reply_markup"]) == {"remove_keyboard": True}
    assert "reply_markup" not in second, "once per chat, not on every message"


def test_the_question_still_carries_its_two_buttons(bot, con):
    """The one-word answer is meant to be one tap; that markup is transient and
    goes away when it is answered."""
    import json
    sent = []
    bot.send = lambda chat, text, *a, **k: sent.append(k.get("keyboard"))
    bot.handle(con, photo())
    assert json.loads(sent[0])["keyboard"] == [[{"text": "Document"},
                                                {"text": "Photo"}]]


def test_the_kit_answers_to_both_names(bot, con, monkeypatch):
    """`/kit` was the name for four days; a verb that quietly stops working is
    worse than one nobody uses."""
    sent = []
    monkeypatch.setattr(bot, "_send_kit", lambda *a: sent.append("kit"))
    bot.handle(con, message("/pdf_kit"))
    bot.handle(con, message("/kit"))
    assert sent == ["kit", "kit"]


def test_the_bot_wears_the_apps_icon_once_per_token_and_photo(bot, monkeypatch, tmp_path):
    """setMyProfilePhoto with the app's icon as a static JPG in multipart at the bot's start; the mark
    beside the database keeps the same token and photo from being sent again."""
    import io
    import json as _json
    sent, answer = [], {"ok": True, "result": True}

    class Reply(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def urlopen(req, timeout=None):
        sent.append(req)
        return Reply(_json.dumps(answer).encode())
    monkeypatch.setattr(telegram.urllib.request, "urlopen", urlopen)
    marks = tmp_path / "telegram-photo"
    assert bot.ensure_photo(marks) is True
    assert sent[0].full_url.endswith("/setMyProfilePhoto") and b"attach://icon" in sent[0].data
    assert telegram.PHOTO.read_bytes() in sent[0].data and telegram.PHOTO.read_bytes()[:3] == b"\xff\xd8\xff"
    assert bot.ensure_photo(marks) is False and len(sent) == 1
    bot.cfg.token, answer["ok"] = "y", False
    assert bot.ensure_photo(marks) is False and len(sent) == 2 and marks.read_text().strip().startswith(
        __import__("hashlib").sha256(b"x").hexdigest()[:12])
