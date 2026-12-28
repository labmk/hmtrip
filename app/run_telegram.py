"""Telegram ingest service entry point.

    python -m app.run_telegram

Configuration is entirely environment-driven so nothing sensitive lives in the
repo. In production these come from the SOPS-encrypted Secret on the pod.

    HMTRIP_TG_TOKEN     bot token (its own — Telegram allows one getUpdates
                        consumer per token, and hmtgbot and Home Assistant
                        already hold one each)
    HMTRIP_TG_USERS     comma-separated Telegram user ids allowed to use it
    HMTRIP_TG_CHATS     chat_id:trip_id pairs, comma-separated
    HMTRIP_DB           sqlite path        (default ./data/hmtrip.sqlite)
    HMTRIP_STORAGE      originals dir      (default ./storage)
    HMTRIP_LLM          path B on or off   (default on; empty or `none` is off). The model is
                        HMC's choice per purpose, through its gateway (app/hmai.py)
"""
from __future__ import annotations

import os
import signal
import sys
from pathlib import Path

from . import db, settings_store
from .telegram import Config, Telegram
from .config import refuse_moved

refuse_moved()  # app/config.py: the same refusal as the web process

_stop = False


def _handle_signal(*_):
    global _stop
    _stop = True


def load_config() -> Config:
    token = os.environ.get("HMTRIP_TG_TOKEN", "").strip()
    if not token:
        sys.exit("HMTRIP_TG_TOKEN is not set")

    users = {int(u) for u in os.environ.get("HMTRIP_TG_USERS", "").replace(" ", "").split(",") if u}
    if not users:
        # Refuse rather than default to open. An allowlist that silently
        # defaults to "anyone" is the one failure mode that matters here: the
        # bot's username is discoverable and the chats hold travel documents.
        sys.exit("HMTRIP_TG_USERS is empty — refusing to run with no allowlist")

    chats: dict[int, int] = {}
    for pair in os.environ.get("HMTRIP_TG_CHATS", "").replace(" ", "").split(","):
        if not pair:
            continue
        chat, _, trip = pair.partition(":")
        chats[int(chat)] = int(trip)

    return Config(
        token=token,
        allowed_users=users,
        chat_trips=chats,
        storage=Path(os.environ.get("HMTRIP_STORAGE", "storage")),
        llm_provider=os.environ.get("HMTRIP_LLM", "ollama") or None,
    )


def main() -> None:
    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    cfg = load_config()
    con = db.connect(os.environ.get("HMTRIP_DB", "data/hmtrip.sqlite"))
    # hmtrip#182: HMC's copy of the settings (the OpenAI key path B reads), as in
    # the web process. The hand-over of the old rows is the web process's alone. Returns at
    # once; path B finds no key until the copy arrives.
    settings_store.start()
    bot = Telegram(cfg)
    registered = bot.set_commands()
    # beside the database, which is durable: the mark of the photo last set (Telegram.ensure_photo)
    photo = bot.ensure_photo(Path(os.environ.get("HMTRIP_DB", "data/hmtrip.sqlite")).with_name("telegram-photo"))
    print(f"hmtrip telegram: {len(cfg.allowed_users)} user(s), "
          f"{len(cfg.chat_trips)} chat(s), path B via {cfg.llm_provider}, "
          f"menu {'registered' if registered else 'NOT registered'}"
          + (", photo set" if photo else ""), flush=True)

    while not _stop:
        bot.poll_once(con)
    print("stopped", flush=True)


if __name__ == "__main__":
    main()
