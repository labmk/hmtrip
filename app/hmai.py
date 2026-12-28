"""hmai: an app's AI calls through HMC's gateway (contract 2.21, spec.md §10 The gateway, The ladder, Embeddings).

Vendored into an app beside hmstate.py, stdlib only. The app names a purpose and a job; HMC picks
the model, holds the key, meters the call and answers.

    ai = hmai.from_env("HMFIN")                     # HMFIN_HMC_URL, HMFIN_HMC_APP_KEY
    r = ai.run("text.extract", {"prompt": p, "images": [png], "format": "json"}, job=sha)
    r["output"], r["model"], r["usage"], r["cost"]

`run` raises `Unusable` (422: empty, cut or not JSON), `NoModel` (409: the purpose is off),
`LadderEnd` (409: no rung left for this job), `Unavailable` (502, 404 from an HMC before 2.19, or
HMC unreachable) and `Refused` (401, 403).

A 503 `busy` (2.31: another model has the machine) is no failure: the same request is sent again after
HMC's `Retry-After`, for `PATIENCE` seconds (`ASK_PATIENCE` for `text.ask`, where a person waits), then
`Busy`, an `Unavailable`: the app tries the item later. It is never a reason to climb the ladder. A worker
with other work to do sets `ai.patience = 0` and comes back to the item within two minutes, while HMC
still knows how long the job has waited.

`climb` is the ladder from the app's side: it runs `basic`, and while the app's `check` rejects
the answer, calls again with `rung="next"` until `check` passes or the ladder ends.

    got = ai.climb("text.extract", inp, job=sha, check=lambda r: "" if balanced(r) else "balances differ")
    got["answer"]       # the accepted answer, or None: a person reads the item
    got["attempts"]     # every rung tried, in order: {"rung", "model", "outcome", "why"}

`embed` turns texts into unit vectors on the `embed.text` purpose's model; it raises `TooLong`
(413: a text is longer than the model's context) and otherwise as `run`.

    r = ai.embed("embed.text", ["a document", "a prompt"], job=sha)
    r["vectors"], r["model"]
"""
from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.request

TIMEOUT = 660   # HMC waits up to 600 s on the provider
PATIENCE, ASK_PATIENCE = 3600, 600   # how long a busy machine is waited for


class Error(Exception):
    def __init__(self, why: str, body: dict | None = None):
        super().__init__(why)
        self.body = body or {}


class Unusable(Error): pass      # noqa: E701
class NoModel(Error): pass       # noqa: E701
class Unavailable(Error): pass   # noqa: E701
class Busy(Unavailable): pass    # noqa: E701
class Refused(Error): pass       # noqa: E701
class LadderEnd(Error): pass     # noqa: E701
class TooLong(Error): pass       # noqa: E701


class Gateway:
    def __init__(self, url: str, key: str, timeout: float = TIMEOUT):
        self.url, self.key, self.timeout = url.rstrip("/"), key, timeout
        self.patience: float | None = None   # None: PATIENCE, or ASK_PATIENCE for text.ask

    def run(self, purpose: str, input: dict, job: str, rung: str = "basic") -> dict:
        """One call. `input["images"]` may hold bytes; they go as base64."""
        inp = dict(input)
        if inp.get("images"):
            inp["images"] = [base64.b64encode(b).decode() if isinstance(b, (bytes, bytearray)) else b
                             for b in inp["images"]]
        return self._post("/_hmc/ai/run", {"purpose": purpose, "job": job[:128], "rung": rung, "input": inp})

    def embed(self, purpose: str, texts: list[str], job: str) -> dict:
        """One vector per text, in order, each of length 1 (spec.md §10 Embeddings)."""
        return self._post("/_hmc/ai/embed", {"purpose": purpose, "job": job[:128], "input": {"texts": list(texts)}})

    def _post(self, path: str, payload: dict) -> dict:
        patience = self.patience
        if patience is None:
            patience = ASK_PATIENCE if payload["purpose"] == "text.ask" else PATIENCE
        end = time.monotonic() + patience
        while True:
            try:
                return self._send(path, payload)
            except Busy as e:
                if time.monotonic() + e.after > end:
                    raise
                time.sleep(e.after)

    def _send(self, path: str, payload: dict) -> dict:
        body = json.dumps(payload).encode()
        req = urllib.request.Request(self.url + path, data=body, method="POST", headers={
            "Authorization": f"Bearer {self.key}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            try:
                got = json.loads(e.read() or b"{}")
            except ValueError:
                got = {}
            why = got.get("why") or got.get("error") or f"HMC answered {e.code}"
            if e.code == 409 and got.get("error") == "ladder_end":
                raise LadderEnd(why, got) from None
            if e.code == 503 and got.get("error") == "busy":
                busy, after = Busy(why, got), e.headers.get("Retry-After") or ""
                busy.after = min(max(int(after), 1), 60) if after.isascii() and after.isdigit() else 2
                raise busy from None
            raise {413: TooLong, 422: Unusable, 409: NoModel, 401: Refused, 403: Refused}.get(e.code, Unavailable)(why, got) from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise Unavailable(f"HMC unreachable: {getattr(e, 'reason', e)}") from None

    def climb(self, purpose: str, input: dict, job: str, check) -> dict:
        """The ladder until `check(answer)` returns "" (accepted) or the ladder ends. `check` names
        what is wrong in a few words when it rejects. {"answer": dict | None, "attempts": [...],
        "why": str}; `why` says why nothing was accepted. `NoModel`, `Refused` and an HMC
        that cannot be reached at the first call are raised, as `run` raises them; `Busy` at any call."""
        attempts, rung = [], "basic"
        while True:
            try:
                r = self.run(purpose, input, job, rung)
            except Busy:   # nothing read the item: neither a stronger model nor a person is due
                raise
            except (Unusable, LadderEnd, Unavailable) as e:
                if rung == "basic" and isinstance(e, Unavailable) and not e.body:
                    raise
                attempts += e.body.get("attempts") or []
                return {"answer": None, "attempts": attempts, "why": str(e)}
            tried = list(r.get("attempts") or [{"rung": r.get("rung"), "model": r.get("model"), "outcome": "ok", "why": ""}])
            why = check(r) or ""
            if not why:
                return {"answer": r, "attempts": attempts + tried, "why": ""}
            tried[-1] = {**tried[-1], "outcome": "rejected", "why": why}
            attempts += tried
            if not r.get("next"):
                return {"answer": None, "attempts": attempts, "why": why}
            rung = "next"


def from_env(prefix: str) -> Gateway:
    return Gateway(os.environ[f"{prefix}_HMC_URL"], os.environ[f"{prefix}_HMC_APP_KEY"])
