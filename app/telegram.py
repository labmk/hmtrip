"""Telegram ingest — throw documents at a chat, get the trip back.

The shape that makes this worth building: **one chat is one trip.** Membership
is explicit, so trip assignment — the fiddly part of the web path, with its
date-range matching and unfiled tray — simply does not arise here. Add the bot
to a group named for the trip and everything posted in it belongs to that trip.

It also matches how the documents actually arrive. Every file in the original
corpus was a phone export; a messenger is where they already are, and sharing to
a chat is one tap versus opening a web app and finding an upload button.

**This changes the threat model rather than extending it.** Documents transit
Telegram's servers. The same trade was accepted for ChatOps log lines, but a
booking confirmation carries names, an address and a door code, which is a
heavier thing to hand a third party than a log line. On-prem was the founding
premise; this path is a deliberate, bounded exception to it.

Deliberately a long-poller and nothing else. It receives, hands work to the same
ingest pipeline the web path uses, and replies. No command surface beyond a
couple of read-only verbs: this is not ChatOps and must never become a way to
run things on the box.

**Replies are batched.** A run of messages is answered once, when the chat goes
quiet, with what was filed and the resulting timeline — twenty per-file
acknowledgements answer none of the question the person actually asked, which is
what the trip looks like now.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import datetime, timezone
from pathlib import Path

from . import intents

API = "https://api.telegram.org"
# The app's icon as Telegram takes a bot's photo, a JPG. Committed, unlike the PWA's PNGs (icon.py): this
# image has no encoder for JPEG, and the photo is set once per token, not drawn per request.
PHOTO = Path(__file__).with_name("static") / "bot.jpg"

# How long a chat must go quiet before the batch is considered finished and
# summarised. Documents arrive one message at a time and each takes seconds to
# extract, so "a batch" is a run of messages rather than a single event — and
# the only reliable end marker is silence. Long enough to survive someone
# picking the next file out of their Files app, short enough that a lone ticket
# is still answered while they are looking at the phone.
BATCH_QUIET = 15.0

# The command surface, in one place: it drives the tappable keyboard, the
# BotFather-style menu registered at startup, and `/help`. A verb added here and
# nowhere else is the failure this list prevents — `/gaps` and the old `/bundle`
# were advertised in the help text for weeks with no handler behind them.
# Two verbs, and they are the two deliverables: what the trip looks like now,
# and the one file you carry when the phone dies. The bot is an assistant, not
# a cockpit — everything else it works out from what arrives (a document, a
# photograph, or a question), because a menu of ten verbs was a list of things
# a person had to learn before the tool was any use.
COMMANDS = [
    ("timeline", "the trip as it stands"),
    ("pdf_kit", "one printable PDF: timeline + every document"),
]

# **No reply keyboard.** The persistent grid under the text field was a second
# menu that had to be kept in step with the first, and it was not: it still
# offered verbs that had been deleted. Telegram's own `/` menu is fed from
# COMMANDS by `setMyCommands`, so there is one list and it cannot drift.
#
# Removing it from the code is not enough — a persistent keyboard lives in the
# client until something takes it away — so the first message this process
# sends to each chat carries `remove_keyboard`.
REMOVE_KEYBOARD = json.dumps({"remove_keyboard": True})

# Offered when the bot cannot tell a ticket from a holiday photograph. Two
# buttons, one tap, and it disappears once answered.
ASK_KEYBOARD = json.dumps({
    "keyboard": [[{"text": "Document"}, {"text": "Photo"}]],
    "resize_keyboard": True, "one_time_keyboard": True,
})

# Telegram will hand a bot at most 20 MB through getFile. Sample tickets are
# ~1 MB, but a scanned passport photo from a modern phone can exceed this, and
# the failure is a flat refusal from their side rather than anything we can
# retry — so it is reported to the sender instead of being swallowed.
MAX_DOWNLOAD = 20 * 1024 * 1024


@dataclass
class Config:
    token: str
    # Only these Telegram user ids may talk to the bot. Same gate as hmctl: the
    # bot is reachable by anyone who finds its username, so the allowlist is the
    # entire access-control story, and it is checked on the SENDER, never on the
    # chat — being in a group with the bot must not confer the ability to use it.
    allowed_users: set[int]
    # chat id -> trip id. A chat with no mapping is inert: the bot answers once
    # explaining how to bind it, and otherwise ignores the room. Auto-creating
    # trips from unknown chats would let anyone who adds the bot fill the disk.
    chat_trips: dict[int, int]
    storage: Path
    llm_provider: str | None = "ollama"
    poll_timeout: int = 50


@dataclass
class Batch:
    """Everything one person threw at a chat in one go.

    Held per chat rather than globally: two chats are two trips, and their
    summaries must not merge.
    """
    trip_id: int
    outcomes: list[tuple[str, str]] = dataclass_field(default_factory=list)
    last: float = 0.0
    announced: bool = False
    # Photographs alone do not change the itinerary, so they get a line and no
    # timeline picture: nothing about the trip moved, and a wall of cards after
    # every handful of holiday snaps is noise in a chat people also talk in.
    wants_summary: bool = False


class Telegram:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.offset = 0
        self.batches: dict[int, Batch] = {}
        # Last language chosen in each chat, for the messages that address the
        # room rather than a person.
        self._chat_lang: dict[int, str] = {}
        # Pictures the bot could not place, waiting on a one-word answer, and
        # the verdicts already given for a burst that arrived together — five
        # pictures in one album are one question, not five.
        self._pending: dict[int, dict] = {}
        self._group_verdicts: dict[str, str] = {}
        self._identity: dict = {}
        self._keyboard_cleared: set[int] = set()

    # --- transport -------------------------------------------------------
    def _call(self, method: str, params: dict | None = None, timeout: int = 60) -> dict:
        url = f"{API}/bot{self.cfg.token}/{method}"
        data = urllib.parse.urlencode(params or {}).encode()
        req = urllib.request.Request(url, data=data, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())

    def send(self, chat_id: int, text: str, silent: bool = False, *,
             html: bool = False, keyboard: bool | str = False) -> None:
        try:
            self._send(chat_id, text, silent, html=html, keyboard=keyboard)
        except urllib.error.HTTPError as e:
            # THE SUPERGROUP TRAP. Enabling Topics, or simply adding enough
            # members, upgrades a basic group to a supergroup — and that CHANGES
            # ITS CHAT ID. Every send to the old id then fails with 400 and a
            # `migrate_to_chat_id` in the error body. On this network that
            # failure has already cost an outage once, silently, because the
            # thing that broke was the notifier for backups breaking.
            #
            # `Spain 2026` is currently a BASIC group (-5486838508), so it is
            # exactly the kind that migrates. Rather than requiring someone to
            # notice, we follow the migration and keep going.
            new_id = self._migrated_to(e)
            if new_id is None:
                return
            trip = self.cfg.chat_trips.pop(chat_id, None)
            if trip is not None:
                self.cfg.chat_trips[new_id] = trip
            try:
                self._send(new_id, text, silent, html=html, keyboard=keyboard)
            except Exception:
                pass
        except Exception:
            pass  # a failed reply must never kill the poll loop

    @staticmethod
    def _migrated_to(err: urllib.error.HTTPError) -> int | None:
        try:
            body = json.loads(err.read().decode())
        except Exception:
            return None
        return (body.get("parameters") or {}).get("migrate_to_chat_id")

    def _send(self, chat_id: int, text: str, silent: bool, *,
              html: bool = False, keyboard: bool | str = False) -> None:
        params = {
            "chat_id": chat_id,
            "text": self._fit(text, html),
            "disable_notification": "true" if silent else "false",
        }
        if html:
            # HTML, never Markdown. Markdown breaks on _ * [ ( — all common in
            # filenames and place names — while HTML's escape surface is only
            # < > &, and `summary` escapes every interpolated value. A parse
            # failure does not render badly, it LOSES the message.
            params["parse_mode"] = "HTML"
        if keyboard:
            # A markup of its own — today only the two-button question, which
            # appears with it and disappears once answered.
            params["reply_markup"] = keyboard
        elif chat_id not in self._keyboard_cleared:
            # Take away the old persistent keyboard, once per chat per process.
            # Harmless where there is none; without it the deleted verbs stay
            # on the family's screens forever.
            self._keyboard_cleared.add(chat_id)
            params["reply_markup"] = REMOVE_KEYBOARD
        self._call("sendMessage", params)

    @staticmethod
    def _fit(text: str, html: bool) -> str:
        """Trim to Telegram's limit without splitting a tag.

        A blind `text[:4000]` can cut through `<b>…</b>`, and an unbalanced tag
        is a 400 — so the whole message vanishes rather than arriving short.
        Bold spans never contain a newline in what `summary` produces, so
        cutting at one is always safe.
        """
        if len(text) <= 4000:
            return text
        cut = text[:3900]
        if "\n" in cut:
            cut = cut[:cut.rindex("\n")]
        return cut + "\n…"

    def ensure_photo(self, marks: Path) -> bool:
        """The bot wears the app's icon: setMyProfilePhoto with PHOTO, a static
        photo uploaded in multipart as attach://icon, once per token and photo. `marks` keeps
        "<token sha>:<photo sha>" of the photo last set; the bot runs this at start, so at enroll and
        for a bot connected before. Whether it was set now; a refusal is asked again at the next start."""
        if not self.cfg.token or not PHOTO.exists():
            return False
        jpg = PHOTO.read_bytes()
        mark = f"{hashlib.sha256(self.cfg.token.encode()).hexdigest()[:12]}:{hashlib.sha256(jpg).hexdigest()[:12]}"
        if marks.exists() and marks.read_text().strip() == mark:
            return False
        boundary = "----hmtrip"
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="photo"\r\n\r\n'
                + json.dumps({"type": "static", "photo": "attach://icon"})
                + f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="icon"; filename="icon.jpg"\r\n'
                  "Content-Type: image/jpeg\r\n\r\n").encode() + jpg + f"\r\n--{boundary}--\r\n".encode()
        req = urllib.request.Request(
            f"{API}/bot{self.cfg.token}/setMyProfilePhoto", data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                ok = json.loads(r.read().decode()).get("ok", False)
        except Exception:
            ok = False
        if ok:
            marks.write_text(mark + "\n")
        return bool(ok)

    def send_document(self, chat_id: int, path: Path, caption: str = "") -> bool:
        """Upload a file. Bots may send at most 50 MB — a kit whose originals
        are photographed passports can exceed that, so the caller must be told."""
        if path.stat().st_size > 50 * 1024 * 1024:
            self.send(chat_id, f"{path.name} is {path.stat().st_size // (1 << 20)} MB, "
                               "over Telegram's 50 MB limit for bots. Fetch it from the web UI.")
            return False
        boundary = "----hmtrip"
        body = bytearray()

        def part(name: str, value: str) -> None:
            body.extend(f"--{boundary}\r\nContent-Disposition: form-data; "
                        f'name="{name}"\r\n\r\n{value}\r\n'.encode())

        part("chat_id", str(chat_id))
        if caption:
            part("caption", caption[:1000])
        body.extend(f"--{boundary}\r\nContent-Disposition: form-data; "
                    f'name="document"; filename="{path.name}"\r\n'
                    f"Content-Type: application/octet-stream\r\n\r\n".encode())
        body.extend(path.read_bytes())
        body.extend(f"\r\n--{boundary}--\r\n".encode())
        req = urllib.request.Request(
            f"{API}/bot{self.cfg.token}/sendDocument", data=bytes(body),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                return json.loads(r.read().decode()).get("ok", False)
        except Exception:
            return False

    def send_photo(self, chat_id: int, data: bytes, filename: str,
                   caption: str = "") -> bool:
        """Upload an in-memory image as a photo, so it previews in the chat.

        sendDocument would deliver the same bytes as a file you have to tap and
        wait for — which for a map defeats the point of sending one.
        """
        boundary = "----hmtrip-photo"
        body = bytearray()

        def part(name: str, value: str) -> None:
            body.extend(f"--{boundary}\r\nContent-Disposition: form-data; "
                        f'name="{name}"\r\n\r\n{value}\r\n'.encode())

        part("chat_id", str(chat_id))
        if caption:
            part("caption", caption[:1000])
        body.extend(f"--{boundary}\r\nContent-Disposition: form-data; "
                    f'name="photo"; filename="{filename}"\r\n'
                    f"Content-Type: image/png\r\n\r\n".encode())
        body.extend(data)
        body.extend(f"\r\n--{boundary}--\r\n".encode())
        req = urllib.request.Request(
            f"{API}/bot{self.cfg.token}/sendPhoto", data=bytes(body),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read().decode()).get("ok", False)
        except Exception:
            return False

    def download(self, file_id: str, dest_dir: Path) -> Path | None:
        meta = self._call("getFile", {"file_id": file_id})
        if not meta.get("ok"):
            return None
        info = meta["result"]
        if info.get("file_size", 0) > MAX_DOWNLOAD:
            return None
        remote = info["file_path"]
        dest = dest_dir / Path(remote).name
        url = f"{API}/file/bot{self.cfg.token}/{remote}"
        with urllib.request.urlopen(url, timeout=300) as r, dest.open("wb") as fh:
            fh.write(r.read())
        return dest

    # --- message handling -------------------------------------------------
    def _authorised(self, msg: dict) -> bool:
        return (msg.get("from") or {}).get("id") in self.cfg.allowed_users

    def handle(self, con: sqlite3.Connection, msg: dict) -> None:
        chat_id = (msg.get("chat") or {}).get("id")
        if chat_id is None:
            return
        # Telegram also announces a migration on the way in. Following it here
        # means the mapping is corrected before anyone posts a document to the
        # new id and gets told the chat is unbound.
        moved = msg.get("migrate_to_chat_id")
        if moved and chat_id in self.cfg.chat_trips:
            self.cfg.chat_trips[moved] = self.cfg.chat_trips.pop(chat_id)
            return
        if not self._authorised(msg):
            # Silent. Telling an unknown sender that they are not allowed both
            # confirms the bot is live and invites retries.
            return

        trip_id = self.cfg.chat_trips.get(chat_id)
        text = (msg.get("text") or msg.get("caption") or "").strip()

        if trip_id is None:
            self.send(chat_id, f"This chat is not bound to a trip yet.\n\n"
                               f"chat id: {chat_id}\n"
                               f"Add it to the bot's chat->trip mapping, then post again.")
            return

        t = self._t(con, msg)

        # The one verb. `/kit` and `/calendar` still work for anyone who knows
        # them — they are deliverables, not menu items — but nothing advertises
        # them any more.
        if text.startswith("/timeline"):
            self.flush(con, chat_id)      # never summarise a half-ingested batch
            if not self.send_timeline(con, chat_id, trip_id, t,
                                      self._headline(con, trip_id, t)):
                self.send(chat_id, self._digest(con, trip_id, t),
                          html=True)
            return
        if text.startswith("/pdf_kit") or text.startswith("/kit"):
            # `/kit` stays as an alias: it was the name for four days and a
            # verb that quietly stops working is worse than one nobody uses.
            self._send_kit(con, chat_id, trip_id)
            return
        if text.startswith("/calendar") or text.startswith("/files"):
            self._send_side_files(con, chat_id, trip_id)
            return
        if text.startswith("/start") or text.startswith("/help"):
            self.send(chat_id, self._help(t, chat_id, trip_id))
            return
        if text.startswith("/id"):
            self.send(chat_id, f"chat id: {chat_id}\nyour user id: {msg['from']['id']}")
            return
        # The whole first word, not a prefix: `/de` as a prefix would also
        # swallow any later verb that starts with those letters.
        verb = text.split()[0].split("@")[0][1:] if text.startswith("/") else ""
        if verb in ("en", "ru", "de"):
            code = verb
            self._set_language(con, msg, code)
            self.send(chat_id, self._t(con, msg, code).__call__("botLanguageSet"))
            return

        # --- attachments --------------------------------------------------
        doc = self._document_of(msg)
        if doc:
            self._route_attachment(con, chat_id, trip_id, doc, msg, text, t)
            return

        if not text:
            return

        # A slash-command that no longer exists must not become a question.
        # This bot's oldest recurring bug is an unadvertised verb falling
        # through to the free-text path — `/gaps` was once filed as a travel
        # note and sent to a language model. There is one verb now, so anything
        # else starting with a slash gets the short help and nothing more.
        if text.startswith("/"):
            if intents.addressed(msg, bot_id=self._bot_id(),
                                 bot_name=self._bot_name()):
                self.send(chat_id, self._help(t, chat_id, trip_id))
            return

        # --- an answer to the bot's own question ---------------------------
        pending = self._pending.get(chat_id)
        if pending:
            answer = intents.one_word_answer(text)
            if answer:
                self._pending.pop(chat_id, None)
                self._file_pending(con, chat_id, trip_id, pending, answer, t)
                return

        # --- text ----------------------------------------------------------
        # Only when spoken to. In a group a question mark means somebody asked
        # SOMEBODY something, and answering all of it is the mistake this
        # replaces.
        if not intents.addressed(msg, bot_id=self._bot_id(),
                                 bot_name=self._bot_name()):
            return

        cleaned = self._strip_mention(text)
        note = intents.note_request(cleaned)
        if note:
            target, body = note
            self._file_note(con, chat_id, trip_id, body, t, target=target)
            return

        # Everything else addressed to the bot is a question about the trip.
        self.send(chat_id, t("botThinking"), silent=True)
        from . import ask as ask_mod
        found = ask_mod.answer(con, trip_id, cleaned,
                               provider=self.cfg.llm_provider, lang=t.code)
        self.send(chat_id, found.text or t("noAnswer"))

    # --- routing an attachment -------------------------------------------

    def _route_attachment(self, con: sqlite3.Connection, chat_id: int,
                          trip_id: int, doc: dict, msg: dict, caption: str,
                          t) -> None:
        """Document, photograph, or a question to the sender.

        A PDF is a document and a video is a video; the only real decision is
        an image, and it is made from the evidence in this order: what the
        caption says, then what the file says about itself, then nothing — at
        which point the bot asks instead of guessing. **Once per burst**: five
        pictures arriving together are one question, not five.
        """
        kind = intents.kind_of_file(doc.get("file_name") or "",
                                    doc.get("mime_type") or "")
        if msg.get("photo") or msg.get("video"):
            kind = "video" if msg.get("video") else "image"
        if kind == "document":
            self._ingest_document(con, chat_id, trip_id, doc, t)
            return
        if kind == "video":
            self._to_album(con, chat_id, trip_id, doc, msg)
            return
        if kind != "image":
            self._ingest_document(con, chat_id, trip_id, doc, t)
            return

        group = msg.get("media_group_id")
        decided = self._group_verdicts.get(group) if group else None
        if decided:
            self._apply_verdict(con, chat_id, trip_id, doc, msg, decided, t)
            return

        verdict, _why = intents.picture_verdict(
            caption=caption, filename=doc.get("file_name") or "",
            width=doc.get("width"), height=doc.get("height"),
            meta=self._peek(doc))
        if verdict == "unsure":
            self._ask_which(con, chat_id, doc, msg, t)
            return
        if group:
            self._group_verdicts[group] = verdict
        self._apply_verdict(con, chat_id, trip_id, doc, msg, verdict, t)

    def _apply_verdict(self, con, chat_id: int, trip_id: int, doc: dict,
                       msg: dict, verdict: str, t) -> None:
        if verdict == "document":
            self._ingest_document(con, chat_id, trip_id, doc, t)
        else:
            self._to_album(con, chat_id, trip_id, doc, msg)

    def _ask_which(self, con, chat_id: int, doc: dict, msg: dict, t) -> None:
        """One question for the whole burst, answerable in one word."""
        held = self._pending.setdefault(chat_id, {"items": [], "asked": False})
        held["items"].append((doc, msg))
        if held["asked"]:
            return
        held["asked"] = True
        self.send(chat_id, t("botWhichIsIt"), keyboard=ASK_KEYBOARD)

    def _file_pending(self, con: sqlite3.Connection, chat_id: int, trip_id: int,
                      pending: dict, verdict: str, t) -> None:
        for doc, msg in pending.get("items", []):
            self._apply_verdict(con, chat_id, trip_id, doc, msg, verdict, t)

    def _peek(self, doc: dict) -> dict:
        """The image's own metadata, without keeping the file.

        Only for images sent as FILES: Telegram strips Exif from anything sent
        as a photo, so this returns nothing there and the bot falls through to
        asking — which is the honest outcome rather than a coin toss.
        """
        if not doc.get("file_name"):
            return {}
        from . import exif
        with tempfile.TemporaryDirectory() as tmp:
            path = self.download(doc["file_id"], Path(tmp))
            if path is None:
                return {}
            try:
                return exif.read(path.read_bytes()[:1 << 20])
            except Exception:                                  # noqa: BLE001
                return {}

    def _ingest_document(self, con: sqlite3.Connection, chat_id: int,
                         trip_id: int, doc: dict, t) -> None:
        from . import ingest as ingest_mod
        from .reference.codes import Reference
        with tempfile.TemporaryDirectory() as tmp:
            path = self.download(doc["file_id"], Path(tmp))
            if path is None:
                self.send(chat_id, t("botFileTooBig"))
                return
            # Telegram renames files on its side; the caption or the original
            # name is often the only hint of what a document is, and the
            # extractors use it.
            if doc.get("file_name"):
                named = path.with_name(doc["file_name"])
                path.rename(named)
                path = named
            rep = ingest_mod.ingest_file(con, trip_id, path, self.cfg.storage,
                                         ref=Reference(),
                                         llm_provider=self.cfg.llm_provider)
        self._collect(chat_id, trip_id, rep.filename, self._outcome(rep))

    # --- who is speaking, and in what language ----------------------------
    def _account(self, con: sqlite3.Connection, msg: dict):
        from . import accounts
        sender = (msg.get("from") or {}).get("id")
        return accounts.by_telegram(con, sender) if sender else None

    def _t(self, con: sqlite3.Connection, msg: dict, override: str | None = None):
        """The sender's own language.

        On the account rather than on the chat: a family group holds people who
        read different languages, and the bot answering the chat in one language
        would be answering half of it in the wrong one.
        """
        from . import i18n
        if override:
            return i18n.translator(override)
        acct = self._account(con, msg)
        return i18n.translator(acct.language if acct else None)

    def _lang_for_chat(self, chat_id: int):
        """A language for a message that is not a reply to anybody in particular.

        The batch acknowledgement and the "building…" notices are not addressed
        to one person, so they take the chat's own setting: whatever the last
        person to choose a language in this chat chose.
        """
        from . import i18n
        return i18n.translator(self._chat_lang.get(chat_id))

    def _set_language(self, con: sqlite3.Connection, msg: dict, code: str) -> None:
        from . import accounts
        acct = self._account(con, msg)
        if acct is None:
            sender = (msg.get("from") or {}).get("id")
            chat_id = (msg.get("chat") or {}).get("id")
            trip_id = self.cfg.chat_trips.get(chat_id)
            display = (msg.get("from") or {}).get("first_name") or "tg"
            if sender:
                acct = accounts.ensure_telegram_user(con, sender, display, trip_id)
        if acct:
            accounts.set_profile(con, acct.id, language=code)
        chat_id = (msg.get("chat") or {}).get("id")
        if chat_id is not None:
            self._chat_lang[chat_id] = code

    # --- batching ---------------------------------------------------------
    def _collect(self, chat_id: int, trip_id: int, what: str, outcome: str,
                 kind: str = "document") -> None:
        """Record one ingested thing and keep the batch open.

        Replying per file was the obvious first design and it is wrong for the
        workflow this tool exists for: dropping a folder of twenty documents
        produced twenty notifications, none of which answered the actual
        question — what does the trip look like now. So the acknowledgements are
        held and delivered once, attached to the timeline they produced.
        """
        batch = self.batches.get(chat_id)
        if batch is None or batch.trip_id != trip_id:
            batch = Batch(trip_id=trip_id)
            self.batches[chat_id] = batch
        if not batch.announced:
            # One immediate sign of life, because ingest of a big PDF takes
            # seconds and silence is indistinguishable from a dead bot.
            self.send(chat_id, self._lang_for_chat(chat_id)("botGotIt"), silent=True)
            batch.announced = True
        batch.outcomes.append((what, outcome))
        if kind != "photo":
            batch.wants_summary = True
        batch.last = time.monotonic()

    def flush(self, con: sqlite3.Connection, chat_id: int) -> bool:
        """Send the summary for one chat, if it has an open batch."""
        batch = self.batches.pop(chat_id, None)
        if batch is None:
            return False
        from . import summary
        t = self._lang_for_chat(chat_id)
        receipt = summary.batch_note(batch.outcomes, markup=True, t=t)
        # The same receipt without markup, for the photo caption. Telegram
        # captions are sent with no parse_mode here, so the HTML version turned
        # up in the chat as a literal "<b>Filed 1 item(s)</b>" — visible in the
        # family chat, which is where this was caught.
        plain_receipt = summary.batch_note(batch.outcomes, markup=False, t=t)
        if not batch.wants_summary:
            # Photographs only: say what landed, and stop there.
            self.send(chat_id, summary.batch_note(batch.outcomes, markup=False, t=t))
            return True
        digest = self._digest(con, batch.trip_id, t)
        # The map goes first and carries the receipt as its caption: a picture
        # of where the trip now runs answers "did that land correctly" faster
        # than reading twelve lines of times, and it is the half of the answer
        # the text cannot give.
        #
        # **Only if the picture actually went.** A trip whose records have no
        # coordinates has no map, and hanging the receipt on a caption that was
        # never sent would silently drop the "what was filed" half of the reply.
        # The picture answers "did that land correctly" faster than twelve
        # lines of times, and carries the receipt as its caption.
        drawn = self.send_timeline(con, chat_id, batch.trip_id, t, plain_receipt)
        if drawn:
            self.send_map(con, chat_id, batch.trip_id)
        else:
            body = f"{receipt}\n\n{digest}" if receipt else digest
            self.send(chat_id, body, html=True)
        return True

    def send_timeline(self, con: sqlite3.Connection, chat_id: int, trip_id: int,
                      t, caption: str = "") -> bool:
        """The timeline as a picture at phone width.

        A chat is a narrow column and twelve records of text is a wall. The
        picture is the same cards the phone shows, folded the same way — so it
        is read rather than skimmed. The text digest stays as the fallback: it
        is searchable, it survives a rendering failure, and it is what a screen
        reader can use.
        """
        from .export import snapshot
        try:
            png = snapshot.render(con, trip_id, t.code)
        except Exception:
            return False
        if not png:
            return False
        return self.send_photo(chat_id, png, "timeline.png", caption[:900])

    def send_map(self, con: sqlite3.Connection, chat_id: int, trip_id: int,
                 caption: str = "") -> bool:
        """Post the trip map as a photo. Silent about its own failure: a missing
        picture must not cost the summary that follows it."""
        from . import home, timeline
        from .export import mapview
        try:
            data = mapview.png_bytes(timeline.build(con, trip_id),
                                    home=home.load(con))
        except Exception:
            return False
        if not data:
            return False
        # Captions on a photo are plain text: the HTML the digest uses would
        # have to be escaped a second time here, and a parse failure loses the
        # picture as well as the words.
        import re
        plain = re.sub(r"<[^>]+>", "", caption).replace("&amp;", "&") \
                  .replace("&lt;", "<").replace("&gt;", ">")
        return self.send_photo(chat_id, data, "map.png", plain[:900])

    def flush_due(self, con: sqlite3.Connection, now: float | None = None) -> int:
        """Summarise every batch that has gone quiet. Called from the poll loop."""
        now = time.monotonic() if now is None else now
        due = [cid for cid, b in self.batches.items() if now - b.last >= BATCH_QUIET]
        for chat_id in due:
            try:
                self.flush(con, chat_id)
            except Exception:
                # A failed summary must not strand the batch: it has already been
                # popped, so the next drop starts clean rather than replaying
                # this one's contents.
                pass
        return len(due)

    @staticmethod
    def _outcome(rep) -> str:
        if rep.duplicate:
            return "already filed"
        bits = []
        if rep.item_ids:
            bits.append(f"{len(rep.item_ids)} record(s)")
        else:
            bits.append("nothing recognised — original filed and searchable")
        if rep.text_degraded:
            bits.append("no readable text layer, machine path only")
        for keep, dropped in rep.merged:
            bits.append(f"merged {dropped} into {keep}")
        for _, new in rep.renamed:
            bits.append(f"filed as {new}")
        bits += [f"! {e}" for e in rep.errors]
        return "; ".join(bits)

    # --- read-only answers -------------------------------------------------
    @staticmethod
    def _headline(con: sqlite3.Connection, trip_id: int, t) -> str:
        """The caption under the picture: what it is, and what still needs a
        person. Plain text — a photo caption is not parsed as HTML here."""
        from . import summary, timeline
        row = con.execute("SELECT name FROM trips WHERE id=?", (trip_id,)).fetchone()
        entries = timeline.build(con, trip_id)
        # gaps_for, not gaps: a warning somebody has decided to live with must
        # not come back through the bot.
        gaps = timeline.gaps_for(con, trip_id, entries)
        line = f"{row['name'] if row else ''} — {summary._span(entries)}".strip(" —")
        if gaps:
            line += "\n" + t("botAttention", n=len(gaps))
        return line

    @staticmethod
    def _digest(con: sqlite3.Connection, trip_id: int, t=None) -> str:
        from . import summary
        return summary.digest(con, trip_id, markup=True, t=t)

    def set_commands(self) -> bool:
        """Register the verbs with Telegram so they autocomplete and appear
        under the ☰ menu. Both bots on this network have an empty BotFather
        menu; there is no reason for a third."""
        try:
            res = self._call("setMyCommands", {"commands": json.dumps(
                [{"command": c, "description": d} for c, d in COMMANDS])})
            return bool(res.get("ok"))
        except Exception:
            # Cosmetic, and it must never stop the service from starting.
            return False

    def _send_kit(self, con: sqlite3.Connection, chat_id: int, trip_id: int) -> None:
        """The printable kit. Worth its own verb rather than living inside the
        zip: this is the one you forward to someone, or open at a desk."""
        import tempfile as _tempfile
        from .export import kit
        row = con.execute("SELECT name FROM trips WHERE id=?", (trip_id,)).fetchone()
        name = row["name"] if row else f"trip{trip_id}"
        safe = "".join(c if c.isalnum() else "-" for c in name)
        self.send(chat_id, self._lang_for_chat(chat_id)("botBuildingKit"), silent=True)
        with _tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / f"{safe}-kit.pdf"
            try:
                kit.build(con, trip_id, out)
            except Exception as e:          # noqa: BLE001 — the user must hear
                self.send(chat_id, f"The kit could not be built: "
                                   f"{type(e).__name__}. /calendar still works.")
                return
            ok = self.send_document(chat_id, out,
                                    caption=f"{name} — printable kit "
                                            f"({out.stat().st_size // 1024} KB)")
            if not ok:
                # send_document swallows its exceptions and returns False, so
                # without this the kit builds, the upload fails and the chat
                # simply never hears anything — the one outcome worth avoiding.
                self.send(chat_id, "The kit was built but the upload failed. "
                                   "Download it from the web UI.")

    def _send_side_files(self, con: sqlite3.Connection, chat_id: int,
                         trip_id: int) -> None:
        """The calendar — the one thing a PDF cannot be.

        It was two files until the KML went (2026-08-15): a map file needs an
        app that opens KML, and the map anyone actually looks at is drawn on
        the trip page and printed in the kit.
        """
        import tempfile as _tempfile
        from . import timeline
        from .export import calendar as ics
        row = con.execute("SELECT name FROM trips WHERE id=?", (trip_id,)).fetchone()
        name = row["name"] if row else f"trip{trip_id}"
        safe = "".join(c if c.isalnum() else "-" for c in name)
        self.send(chat_id, self._lang_for_chat(chat_id)("botSendingFiles"), silent=True)
        entries = timeline.build(con, trip_id)
        with _tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / f"{safe}.ics"
            path.write_bytes(ics.body(con, trip_id, entries))
            self.send_document(chat_id, path, caption=f"{name} — calendar")

    def _file_note(self, con: sqlite3.Connection, chat_id: int, trip_id: int,
                   body: str, t, target: str = "") -> None:
        """File a note, on a record if one was named and can be found.

        "a note on my stay at Valencia" has to become a row against `apt3`. The
        target is matched against the trip's own handles and place names; when
        nothing matches it becomes a trip-wide note **and says so**, because a
        note silently attached to the wrong record is worse than one attached
        to none.
        """
        from . import ingest as ingest_mod, notes as notes_mod
        item_id = self._resolve_target(con, trip_id, target) if target else None
        if item_id:
            notes_mod.add(con, trip_id, body, item_id=item_id)
            ref = con.execute("SELECT ref FROM items WHERE id=?",
                              (item_id,)).fetchone()["ref"]
            self.send(chat_id, t("botNoteOn", ref=ref or "?"))
            return
        rep = ingest_mod.ingest_note(con, trip_id, body,
                                     llm_provider=self.cfg.llm_provider)
        found = len(rep.item_ids)
        if target:
            self.send(chat_id, t("botNoteNoTarget", target=target[:40]))
            return
        first = " ".join(body.split())[:40]
        self._collect(chat_id, trip_id, f'note "{first}"',
                      f"{found} record(s)" if found else "kept as a plain note")

    def _resolve_target(self, con: sqlite3.Connection, trip_id: int,
                        target: str) -> int | None:
        """A handle (`apt3`), or a place the trip actually knows about."""
        from . import refs
        cleaned = " ".join((target or "").split()).strip(" .,:;")
        if not cleaned:
            return None
        for word in cleaned.replace(",", " ").split():
            found = refs.resolve(con, trip_id, word)
            if found:
                return found
        needle = cleaned.lower()
        rows = con.execute(
            "SELECT i.id, f.value FROM items i JOIN item_fields f ON f.item_id = i.id "
            "WHERE i.trip_id=? AND f.field IN "
            "('place_name','title','to_name','from_name')",
            (trip_id,)).fetchall()
        for row in rows:
            value = str(row["value"] or "").lower()
            if value and (value in needle or needle in value):
                return int(row["id"])
        # A city on its own: "the stay at Valencia" names a place the trip
        # visits rather than a record, so match what the records call home.
        for row in rows:
            for word in str(row["value"] or "").lower().replace(",", " ").split():
                if len(word) > 3 and word in needle:
                    return int(row["id"])
        return None

    def _me(self) -> dict:
        """`getMe`, once. The bot needs its own id to know it is being replied
        to, and its own @name to know it is being called."""
        if not self._identity:
            try:
                self._identity = self._call("getMe") or {}
            except Exception:                                  # noqa: BLE001
                self._identity = {"username": "", "id": 0}
        return self._identity

    def _bot_id(self) -> int | None:
        return self._me().get("id")

    def _bot_name(self) -> str:
        return str(self._me().get("username") or "")

    def _strip_mention(self, text: str) -> str:
        name = self._bot_name()
        cleaned = text.replace(f"@{name}", " ") if name else text
        return " ".join(cleaned.split())

    # --- photos ----------------------------------------------------------
    #
    # A picture in this chat is ambiguous by nature: a screenshot of a booking
    # is a document to be read, and a photo of the beach is a memory. Guessing
    # would be wrong half the time and wrong in the expensive direction — a
    # holiday snap fed to an extractor costs a model call and files nonsense.
    # So the mode is explicit, and it EXPIRES: an armed chat that stays armed
    # would quietly send next week's boarding pass to the photo album.

    def _is_picture(msg: dict, doc: dict) -> bool:
        if msg.get("photo") or msg.get("video"):
            return True
        mime = str(doc.get("mime_type") or "")
        name = str(doc.get("file_name") or "").lower()
        return (mime.startswith("image/") or mime.startswith("video/")
                or name.endswith((".jpg", ".jpeg", ".png", ".heic", ".heif",
                                  ".mov", ".mp4")))

    def _to_album(self, con: sqlite3.Connection, chat_id: int, trip_id: int,
                  doc: dict, msg: dict) -> None:
        """Straight into Immich. hmtrip never stores the bytes."""
        from . import immich as immich_mod, photos as photos_mod
        t = self._t(con, msg)
        with tempfile.TemporaryDirectory() as tmp:
            path = self.download(doc["file_id"], Path(tmp))
            if path is None:
                self.send(chat_id, t("botFileTooBig"))
                return
            name = doc.get("file_name") or f"{path.name}.jpg"
            taken = None
            if msg.get("date"):
                taken = datetime.fromtimestamp(int(msg["date"]), tz=timezone.utc)
            try:
                _, duplicate = photos_mod.add_upload(
                    con, trip_id, name, path.read_bytes(), taken)
            except immich_mod.ImmichError as e:
                self.send(chat_id, str(e))
                return
        self._collect(chat_id, trip_id, name,
                      t("botPhotoDuplicate") if duplicate else t("botPhotoAdded"),
                      kind="photo")

    @staticmethod
    def _document_of(msg: dict) -> dict | None:
        if msg.get("document"):
            return msg["document"]
        if msg.get("photo"):
            # Telegram sends a photo as several sizes; the last is the largest,
            # and anything smaller is likely unreadable once OCR'd.
            return msg["photo"][-1]
        return None

    @staticmethod
    def _help(t, chat_id: int, trip_id: int | None) -> str:
        bound = (t("botChatBound", trip=trip_id) if trip_id
                 else t("botChatUnbound"))
        verbs = "\n".join(f"  /{c:<9} {d}" for c, d in COMMANDS)
        return f"{t('botHelp')}\n\n{bound}\n{verbs}".rstrip()

    # --- loop -------------------------------------------------------------
    def poll_once(self, con: sqlite3.Connection) -> int:
        # A long poll must not hold the summary hostage. With a batch open the
        # loop checks back often enough that the digest lands a few seconds
        # after the last file rather than up to a minute later; with nothing
        # pending it goes back to sleeping on Telegram's side, which costs
        # nothing.
        wait = min(self.cfg.poll_timeout, 5) if self.batches else self.cfg.poll_timeout
        try:
            res = self._call("getUpdates", {
                "offset": self.offset, "timeout": wait,
                "allowed_updates": json.dumps(["message"]),
            }, timeout=wait + 15)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            time.sleep(5)   # transient network trouble is not worth a crash
            self.flush_due(con)
            return 0
        if not res.get("ok"):
            time.sleep(5)
            self.flush_due(con)
            return 0
        updates = res.get("result", [])
        for upd in updates:
            self.offset = max(self.offset, upd["update_id"] + 1)
            if "message" in upd:
                try:
                    self.handle(con, upd["message"])
                except Exception as e:
                    chat = (upd["message"].get("chat") or {}).get("id")
                    if chat:
                        self.send(chat, f"Something went wrong handling that: "
                                        f"{type(e).__name__}. It is logged; the "
                                        f"original file is safe.")
        self.flush_due(con)
        return len(updates)
