"""hm-access/1 verification (hmkit contract/spec.md §3).

HMC issues the token; this app verifies it **locally**, with no call back to
HMC per request. Identity only — no roles, no groups, no app list travel in
it, so a valid token for someone hmtrip granted nothing is a refusal, never an
auto-created account (that mapping lives in `app.accounts`, keyed on
`users.hmc_sub`, not here).

`cryptography`'s Ed25519 primitives are used deliberately, never the kit's
pure-Python `hmtoken.py` reference implementation — a real dependency, audited
upstream, for a real deployment's tokens.
"""
from __future__ import annotations

import base64
import json
import os
import re
import sys
from typing import Any, Mapping

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

LEEWAY = 30
MAX_TTL = 900


def load_config(env: Mapping[str, str] | None = None) -> tuple[dict | None, str | None]:
    """Read `HMTRIP_HMC_JWKS` + `HMTRIP_HMC_AUD`. Both unset returns
    `(None, None)` — managed sign-in off, no token ever read. Exactly one set,
    or the JWKS not a valid JWKS object, refuses startup: a half-configured
    SSO is the case that silently accepts or silently ignores a token."""
    env = os.environ if env is None else env
    jwks_raw = env.get("HMTRIP_HMC_JWKS")
    aud = env.get("HMTRIP_HMC_AUD")
    if not jwks_raw and not aud:
        return None, None
    if not jwks_raw or not aud:
        sys.exit(
            "HMTRIP_HMC_JWKS and HMTRIP_HMC_AUD must both be set, or neither "
            "(hmkit contract/spec.md §3): a half-configured SSO is the "
            "case that silently accepts or silently ignores a token."
        )
    try:
        jwks = json.loads(jwks_raw)
    except ValueError as e:
        sys.exit(f"HMTRIP_HMC_JWKS is not valid JSON: {e}")
    if not isinstance(jwks, dict) or not isinstance(jwks.get("keys"), list):
        sys.exit("HMTRIP_HMC_JWKS must be a JWKS object with a \"keys\" array")
    return jwks, aud


_GOVERNOR = re.compile(r"^[a-z][a-z0-9-]{1,31}$")

# The `sub` of HMC's own token, HMC acting for itself (hmkit contract/spec.md
# §8). HMC never issues it to a person. This app accepts it on `admin.backup`, the
# menu and the events feed: nowhere else, and never as an account.
GOVERNOR_SUB = "hmc"


def load_managed_by(env: Mapping[str, str] | None = None, jwks: dict | None = None) -> str:
    """`HMTRIP_MANAGED_BY`: the governor named in the contract's `managed_by`
    (hmkit contract/spec.md §1). Contract 2.0 has no unmanaged app, so an unset
    value refuses startup (an app nobody governs would answer to nobody), and so
    does one set without the trust pair: an app that announces a governor whose
    tokens it cannot verify tells HMC it is enrolled while nobody can sign in."""
    env = os.environ if env is None else env
    raw = (env.get("HMTRIP_MANAGED_BY") or "").strip()
    if not raw:
        sys.exit("HMTRIP_MANAGED_BY is required: contract 2.0 has no unmanaged app, "
                 "hmtrip runs only under HMC")
    if not _GOVERNOR.match(raw):
        sys.exit(f"HMTRIP_MANAGED_BY must match ^[a-z][a-z0-9-]{{1,31}}$, got {raw!r}")
    if jwks is None:
        sys.exit("HMTRIP_MANAGED_BY needs HMTRIP_HMC_JWKS and HMTRIP_HMC_AUD: "
                 "a governor whose tokens this app cannot verify is not a governor")
    return raw


def _b64u_decode(s: str) -> bytes:
    pad = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + pad)


def _load_keys(jwks: dict) -> dict[str, Ed25519PublicKey]:
    out = {}
    for k in (jwks or {}).get("keys", []):
        if k.get("kty") != "OKP" or k.get("crv") != "Ed25519" or not k.get("kid"):
            continue
        try:
            raw = _b64u_decode(k["x"])
            out[k["kid"]] = Ed25519PublicKey.from_public_bytes(raw)
        except Exception:
            continue
    return out


def verify(token: str, jwks: dict, aud: str, now: int) -> tuple[str, dict[str, Any]]:
    """Verdict names are exactly the `expect` values in
    `tests/fixtures/hm-access-vectors.json` (vendored from hmkit
    `contract/vectors.json`). The eleven rules run in the spec's order and the
    first failure is the verdict — nothing in the claims is trusted before the
    signature holds (rule 4 precedes 5-11)."""
    parts = (token or "").split(".")
    if len(parts) != 3:
        return "malformed", {}
    header_b64, claims_b64, sig_b64 = parts
    try:
        header = json.loads(_b64u_decode(header_b64))
        claims = json.loads(_b64u_decode(claims_b64))
        sig = _b64u_decode(sig_b64)
    except Exception:
        return "malformed", {}
    # Valid base64url and valid JSON is not enough: `[1,2,3]` decodes cleanly
    # but has no .get() a claim name means anything on (contract/vectors.json
    # "claims/header is an array, not an object").
    if not isinstance(header, dict) or not isinstance(claims, dict):
        return "malformed", {}

    if header.get("alg") != "EdDSA":
        return "alg", claims

    kid = header.get("kid")
    keys = _load_keys(jwks)
    if kid not in keys:
        return "kid", claims

    signed = f"{header_b64}.{claims_b64}".encode("ascii")
    try:
        keys[kid].verify(sig, signed)
    except Exception:
        return "signature", claims

    if claims.get("iss") != "hmc":
        return "iss", claims
    if claims.get("aud") != aud:
        return "aud", claims
    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub:
        return "sub", claims
    iat, exp = claims.get("iat"), claims.get("exp")
    # type(x) is int, not isinstance: bool is an int subclass in Python, and a
    # JSON true/false must not silently pass as 1/0 here (contract/vectors.json
    # "iat and exp are booleans").
    if type(iat) is not int or type(exp) is not int:
        return "exp", claims
    if exp - iat > MAX_TTL:
        return "ttl", claims
    if now > exp + LEEWAY:
        return "expired", claims
    if iat > now + LEEWAY:
        return "iat", claims
    return "valid", claims
