"""Sign-in for the render harnesses (hmtrip#182): HMC's token is the only way in, so a scratch
instance trusts a throwaway key and the browser carries the `hm_access` cookie signed with it.

  eval "$(python tools/shot_auth.py env)"      # before starting the instance under test
  python tools/shot_auth.py token [handle] [admin|user]

`SHOT_USER` is the HMC handle (default `hmadmin`), `SHOT_LEVEL` its level (default `admin`).
The key is a published constant on purpose: it is only ever trusted by an instance started from
the `env` line above, never by a real one. The token lives 15 minutes, so a long run mints a
fresh one per browser context (`cookie()`), not one up front.
"""
import json, os, sys
from pathlib import Path

for _p in (Path(__file__).resolve().parent.parent / "vendor" / "hmkit" / "tools", Path("/hmtoken")):
    if _p.is_dir():
        sys.path.insert(0, str(_p))
import hmtoken  # noqa: E402  (vendored, pure Python: the playwright image needs nothing installed)

SEED = b"hmtrip screenshot seed 32 bytes!"
KID, AUD = "shot-1", "https://hmc.shot"


def env() -> dict:
    jwks = {"keys": [hmtoken.jwk(KID, hmtoken.public_key(SEED))]}
    return {"HMTRIP_HMC_JWKS": json.dumps(jwks), "HMTRIP_HMC_AUD": AUD}


def token(sub: str | None = None, level: str | None = None) -> str:
    sub = sub or os.environ.get("SHOT_USER", "hmadmin")
    level = level or os.environ.get("SHOT_LEVEL", "admin")
    return hmtoken.issue(SEED, KID, "hmc", AUD, sub, apps={"hmtrip": level})


def cookie(base: str, sub: str | None = None, level: str | None = None) -> dict:
    """A playwright cookie for `context.add_cookies([...])`; `base` is the instance's origin."""
    return {"name": "hm_access", "value": token(sub, level), "url": base}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "env"
    if cmd == "env":
        for k, v in env().items():
            print(f"export {k}='{v}'")
    elif cmd == "token":
        print(token(*sys.argv[2:4]))
    else:
        raise SystemExit(__doc__)
