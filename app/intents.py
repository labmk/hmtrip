"""What did this message mean? — the bot's whole reasoning, in one place.

The bot used to be a command surface: a keyboard of verbs, and anything that
was not a verb got filed as a note. In a chat the family also talks in, that
was wrong in both directions — it ignored what people actually said and it
filed what they said to each other.

So there are three things a person does here: **send documents**, **send
photographs**, and **ask about the trip**. Nothing else is a feature, and the
bot's job is to work out which of the three just happened.

Two rules keep this honest:

* **Only answer when spoken to.** In a group, a question mark means somebody
  asked *somebody* something. The bot replies when it is mentioned, when the
  message replies to one of its own, or in a private chat where there is
  nobody else it could be for.
* **Ask when the evidence runs out.** A confident guess is filed immediately;
  an unconfident one becomes a one-word question. Guessing quietly is how a
  boarding pass ends up in the holiday album.
"""
from __future__ import annotations

import re

# Extensions that are documents by their nature. No inspection needed.
DOC_EXTENSIONS = (".pdf", ".eml", ".ics", ".doc", ".docx", ".pages", ".rtf",
                  ".txt", ".html", ".htm", ".pkpass", ".xls", ".xlsx", ".csv")
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".gif")
VIDEO_EXTENSIONS = (".mov", ".mp4", ".m4v", ".avi", ".mkv")

# A caption that says what the picture is. The person told us; nothing beats it.
SAYS_DOCUMENT = re.compile(
    r"\b(ticket|tickets|boarding|pass|booking|reservation|confirmation|invoice|"
    r"receipt|voucher|itinerary|check[- ]?in|"
    r"билет|билеты|посадочн|бронь|брони|бронирован|подтвержд|счёт|счет|чек|"
    r"ваучер|регистрац)", re.I)
SAYS_PHOTO = re.compile(
    r"\b(photo|photos|picture|pictures|pic|pics|snap|selfie|"
    r"фото|фотк|фотограф|снимок|снимки|селфи)", re.I)

# "add a note to apt3 that the door sticks" — the third thing people do, and
# the only one that needs a phrase because there is no file to look at.
NOTE_REQUEST = re.compile(
    r"^\s*(?:please\s+)?(?:add|make|write|save|keep|put)?\s*a?\s*"
    r"(?:note|reminder)\b(?P<rest>.*)$", re.I | re.S)
NOTE_REQUEST_RU = re.compile(
    r"^\s*(?:пожалуйста[,\s]*)?(?:добавь|запиши|запомни|сохрани|отметь)\s*"
    r"(?:заметку|заметка|примечание)?\b(?P<rest>.*)$", re.I | re.S)
# Where the note text starts, after the target has been named.
NOTE_BODY_SPLIT = re.compile(r"\b(?:that|saying|:|что|о том,? что)\b", re.I)
# "…to my stay at Valencia", "…for apt3", "…к отелю в Валенсии"
NOTE_TARGET = re.compile(
    r"\b(?:to|for|on|about|к|для|про|о)\b\s+(?P<target>[^,:]{2,60})", re.I)

# Screens are the giveaway for a screenshot: an exact device resolution, in
# either orientation. Not a whitelist of phones — a rule about proportions
# would call a cropped photograph a screenshot, and this must not.
SCREEN_SIZES = {
    (1290, 2796), (1179, 2556), (1284, 2778), (1170, 2532), (1125, 2436),
    (1242, 2688), (1242, 2208), (1080, 1920), (1080, 2340), (1440, 3120),
    (750, 1334), (828, 1792), (640, 1136), (2048, 2732), (1668, 2388),
    (1536, 2048), (1620, 2160), (2732, 2048), (2388, 1668),
}


def is_screen_size(width: int | None, height: int | None) -> bool:
    if not width or not height:
        return False
    return (width, height) in SCREEN_SIZES or (height, width) in SCREEN_SIZES


def kind_of_file(filename: str, mime: str = "") -> str:
    """'document' | 'image' | 'video' | 'other', from the name and mime alone."""
    name = (filename or "").lower()
    mime = (mime or "").lower()
    if name.endswith(DOC_EXTENSIONS) or mime.startswith(("application/pdf", "text/")):
        return "document"
    if name.endswith(VIDEO_EXTENSIONS) or mime.startswith("video/"):
        return "video"
    if name.endswith(IMAGE_EXTENSIONS) or mime.startswith("image/"):
        return "image"
    return "other"


def picture_verdict(*, caption: str = "", filename: str = "",
                    meta: dict | None = None, width: int | None = None,
                    height: int | None = None) -> tuple[str, str]:
    """Is this picture a document or a photograph? Returns (verdict, why).

    Verdict is 'document', 'photo' or 'unsure'. The order is the order of
    trust: what the person said, then what the file says about itself, then
    nothing — at which point the bot asks rather than guesses.

    **The middle rung only exists for images sent as FILES.** Telegram
    recompresses an image sent as a photo to about 1280px and strips the
    filename and every Exif field with it, so for that path there is no
    evidence at all — measured, not assumed. Text density was tried as a
    substitute and thrown away: a photograph of a shop window OCR'd to more
    words than a screenshot of a booking.
    """
    meta = meta or {}
    if caption:
        if SAYS_DOCUMENT.search(caption):
            return "document", "the caption says so"
        if SAYS_PHOTO.search(caption):
            return "photo", "the caption says so"

    name = (filename or "").lower()
    if name.endswith(".png") and not meta.get("taken_at"):
        # PNG straight off a phone is a screenshot; cameras do not write PNG.
        return "document", "a PNG with no camera metadata is a screenshot"
    if is_screen_size(width or meta.get("width"), height or meta.get("height")) \
            and not meta.get("taken_at"):
        return "document", "the size is a phone screen, and there is no capture date"
    if meta.get("taken_at") or meta.get("lat") is not None:
        return "photo", "it carries a capture date from a camera"
    if name.startswith(("screenshot", "снимок", "screen shot", "img_") ) and \
            name.endswith(".png"):
        return "document", "the filename is a screenshot's"
    return "unsure", "nothing in the file says which it is"


ANSWER_DOCUMENT = re.compile(
    r"^\s*(doc|docs|document|documents|ticket|booking|"
    r"док|документ|документы|билет|бронь)\b", re.I)
ANSWER_PHOTO = re.compile(
    r"^\s*(photo|photos|picture|pictures|pic|gallery|"
    r"фото|фотки|картинк|галере)\b", re.I)


def one_word_answer(text: str) -> str | None:
    """'document', 'photo' or None — the reply to the bot's own question."""
    if ANSWER_DOCUMENT.match(text or ""):
        return "document"
    if ANSWER_PHOTO.match(text or ""):
        return "photo"
    return None


def note_request(text: str) -> tuple[str, str] | None:
    """('target or empty', 'note body') if this is somebody asking for a note.

    "add a note to my stay at Valencia that the lift is broken" ->
    ("my stay at Valencia", "the lift is broken"). The target is resolved
    against the trip elsewhere; here it is only separated out.
    """
    match = NOTE_REQUEST.match(text or "") or NOTE_REQUEST_RU.match(text or "")
    if not match:
        return None
    rest = (match.group("rest") or "").strip(" :,-—")
    if not rest:
        return None
    target = ""
    split = NOTE_BODY_SPLIT.search(rest)
    if split:
        head, body = rest[:split.start()], rest[split.end():]
        found = NOTE_TARGET.search(head)
        target = (found.group("target").strip() if found else head.strip(" :,-—"))
        rest = body.strip(" :,-—")
    return (target, rest) if rest else None


def addressed(msg: dict, *, bot_id: int | None, bot_name: str = "") -> bool:
    """Is the bot being spoken to, rather than overhearing?

    True in a private chat (there is nobody else it could be for), when the
    message replies to something the bot said (that is a conversation), or when
    its @name appears. Anything else in a group is other people talking, and
    the mistake this replaces was answering all of it.
    """
    chat_type = str((msg.get("chat") or {}).get("type") or "")
    if chat_type == "private":
        return True
    reply_to = msg.get("reply_to_message") or {}
    if bot_id and (reply_to.get("from") or {}).get("id") == bot_id:
        return True
    text = f"{msg.get('text') or ''} {msg.get('caption') or ''}"
    return bool(bot_name) and f"@{bot_name.lower()}" in text.lower()
