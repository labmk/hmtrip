"""HMC's sign-in for the suite (hmtrip#182): a throwaway Ed25519 key, set as HMTRIP_HMC_JWKS
before any test module imports the app, and the `hm_access` cookie a test signs in with.

The cookie path, not the header, is the default: spec §3 "Test the cookie path, not only the
header" (hmedia 6.01.0 tested only the header and every browser got 401)."""
from __future__ import annotations

import base64
import json
import os
import secrets
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

AUD = "https://hmc.test"
KID = "test-1"
_KEY = Ed25519PrivateKey.generate()


def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


JWKS = {"keys": [{"kty": "OKP", "crv": "Ed25519", "kid": KID,
                  "x": _b64u(_KEY.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))}]}


def install_env() -> None:
    os.environ["HMTRIP_HMC_JWKS"] = json.dumps(JWKS)
    os.environ["HMTRIP_HMC_AUD"] = AUD
    # Contract 2.0: no unmanaged app, so the suite starts as HMC's.
    os.environ["HMTRIP_MANAGED_BY"] = "hmc"


def token(sub: str = "hmadmin", level: str | None = "admin", **extra) -> str:
    now = int(time.time())
    claims = {"iss": "hmc", "aud": AUD, "sub": sub, "iat": now, "exp": now + 900,
              "jti": secrets.token_hex(8), **extra}
    if level is not None:
        claims["apps"] = {"hmtrip": level}
    head = _b64u(json.dumps({"alg": "EdDSA", "typ": "JWT", "kid": KID}).encode())
    body = _b64u(json.dumps(claims).encode())
    sig = _b64u(_KEY.sign(f"{head}.{body}".encode()))
    return f"{head}.{body}.{sig}"


def sign_in(client, sub: str = "hmadmin", level: str | None = "admin"):
    """Sign `client` in as HMC person `sub` at `level` (None: a token with no hmtrip entry)."""
    client.cookies.set("hm_access", token(sub, level))
    return client


def sign_out(client):
    client.cookies.delete("hm_access")
    return client
