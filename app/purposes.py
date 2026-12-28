"""AI purposes (hmkit contract 1.6, spec.md §10, HMC#53): the jobs hmtrip uses a
language model for, and which model HMC says does each.

An app asks for a PURPOSE, never a model. HMC's household Models section maps
`text.extract` (path B, bookings out of prose) and `text.ask` (phrasing an
answer over a trip's records) to a backend and a model, and pushes the value
through `admin.config` like any other setting. This module is the app's side:
what each purpose accepts, what a held value means, and what happens while
nobody holds it.

WHILE THE OWNER IS `app`, BEHAVIOUR IS TODAY'S: `HMTRIP_LLM` picks the provider
(and `HMTRIP_ASK_MODEL` the ask model), so enrolling changes nothing until a
household chooses. Once HMC holds a purpose the held value governs. A value is
kept when HMC releases it (spec §6) but is not obeyed: hmtrip has no control of
its own for these, so "owned by the app" means the deployment's default, and an
admin who unenrolls gets that back rather than a model nobody can see.

`none` IS ALWAYS ACCEPTED and takes no model (spec §10).
The feature is off, not broken: with `text.extract` off the deterministic
readers (barcodes, wallet passes, KItinerary) still fill a trip and a note is
kept as written; with `text.ask` off a question still gets the structured
answer from the records.

OCR IS NOT DECLARED. hmtrip reads scans with Tesseract in six languages; the
household `ocr` default is PP-OCRv5 `eslav`, measured on hmedia's pictures,
not on travel documents. Declaring `ocr` would let HMC swap the reader under
bookings without a measurement, so it waits for one (HMC#53).

The value is stored like any instance setting (app/settings_store.py, one
owner per row), as JSON: a purpose is not a secret, but a second storage path
for one kind of setting is how the two drift apart.
"""
from __future__ import annotations

import json
import os
import sqlite3
from typing import Any

from . import settings_store

# The model a backend uses when a value names none (the providers' own
# defaults in app/extract/llm.py and app/ask.py, kept in one place here).
MODEL_DEFAULT = {"ollama": "qwen2.5:7b-instruct", "openai": "gpt-4.1",
                 "anthropic": "claude-sonnet-5", "gemini": "gemini-2.5-pro"}


def _default(backend: str, model: str | None = None) -> dict:
    if backend == "none":
        return {"backend": "none", "model": None, "endpoint": None}
    return {"backend": backend, "model": model or MODEL_DEFAULT[backend], "endpoint": None}


def _env_provider() -> str:
    """What the deployment does with nobody holding the purpose. `HMTRIP_LLM`
    empty means path B is off, which is exactly backend `none`. Read per call:
    the environment is the deployment's, and a test changes it."""
    p = os.environ.get("HMTRIP_LLM", "openai") or "none"
    return p if p == "none" or p in MODEL_DEFAULT else "none"


def default(key: str) -> dict:
    env = _env_provider()
    if key == "ai_extract":
        return _default(env)
    # the ask path's ollama model was the plain qwen2.5:7b
    return _default(env, os.environ.get("HMTRIP_ASK_MODEL")
                    or ("qwen2.5:7b" if env == "ollama" else None))

# HMC's gateway calls the model for both (contract 2.19), so either takes every backend it calls.
CHOICES = ["ollama", "openai", "anthropic", "gemini"]

# setting key -> what the schema, the PUT validator and the readers need.
PURPOSES = {
    "ai_extract": {
        "purpose": "text.extract",
        "label": "Booking reader model",
        "help": "reads bookings out of documents and notes that carry no barcode or pass, "
                "and labels the Deals page's offers",
        "choices": CHOICES,
    },
    "ai_ask": {
        "purpose": "text.ask",
        "label": "Question answering model",
        "help": "phrases the answer to a question about a trip from its records",
        "choices": CHOICES,
    },
}
KEYS = tuple(PURPOSES)


def ref_of(key: str) -> str:
    return f"ai/{PURPOSES[key]['purpose']}"


def schema_entry(key: str) -> dict:
    p = PURPOSES[key]
    return {"key": key, "layer": "instance", "type": "purpose", "ref": ref_of(key),
            "choices": list(p["choices"]), "default": default(key),
            "label": p["label"], "help": p["help"], "group": "ai"}


def normalise(key: str, value: Any) -> dict:
    """The stored form of a purpose value, or ValueError with the reason the
    400 carries. HMC compares the GET's value with what it pushed, so a value
    it sends complete comes back unchanged."""
    p = PURPOSES[key]
    if not isinstance(value, dict):
        raise ValueError("a purpose value is an object {backend, model, endpoint}")
    extra = sorted(set(value) - {"backend", "model", "endpoint"})
    if extra:
        raise ValueError(f"unknown field {extra[0]!r}")
    backend = value.get("backend")
    if backend == "none":
        return _default("none")
    if not isinstance(backend, str) or backend not in p["choices"]:
        raise ValueError(f"backend must be one of {', '.join(p['choices'])} or none")
    model, endpoint = value.get("model"), value.get("endpoint")
    if model is not None and not isinstance(model, str):
        raise ValueError("model must be a string")
    if endpoint is not None and not isinstance(endpoint, str):
        raise ValueError("endpoint must be a string or null")
    endpoint = (endpoint or "").strip() or None
    if endpoint and not endpoint.startswith(("http://", "https://")):
        raise ValueError("endpoint must be an http(s) URL")
    if backend != "ollama":
        endpoint = None     # a cloud provider's endpoint is its own; its key is the app's
    return {"backend": backend, "model": (model or "").strip() or MODEL_DEFAULT[backend],
            "endpoint": endpoint}


def stored(con: sqlite3.Connection, key: str) -> dict | None:
    raw = settings_store.get_secret(con, key)
    if not raw:
        return None
    try:
        return normalise(key, json.loads(raw))
    except (ValueError, TypeError):
        return None     # a row edited by hand: the default is safer than failing every upload


def effective(con: sqlite3.Connection, key: str) -> dict:
    """What hmtrip does for this purpose right now: HMC's value (a held one, or
    the declared default HMC answers with), the deployment default when that is
    not a valid one."""
    return stored(con, key) or default(key)


def provider(con: sqlite3.Connection, key: str) -> tuple[str | None, dict]:
    """(provider, cfg) for app/extract/llm.py and app/ask.py: None when off."""
    v = effective(con, key)
    if v["backend"] == "none":
        return None, {}
    cfg = {"model": v["model"]}
    if v["endpoint"]:
        cfg["host"] = v["endpoint"]
    return v["backend"], cfg
