"""hm-access/1 tokens: EdDSA (Ed25519) JWTs, stdlib only.

Used by tools/mock-hmc to issue tokens and by tests to produce the vectors in
contract/vectors.json. Apps should verify with a maintained library (Python:
`cryptography`; Swift: CryptoKit Curve25519.Signing); this module exists so the
kit's tools run with no dependency on any machine, including the Mac.

Ed25519 below is the RFC 8032 section 6 reference, unchanged in substance. It is
not constant-time: fine for a mock and for test vectors, never for HMC itself.
"""
import base64, hashlib, json, os, time

p = 2**255 - 19
L = 2**252 + 27742317777372353535851937790883648493
d = -121665 * pow(121666, p - 2, p) % p
I = pow(2, (p - 1) // 4, p)

def _inv(x): return pow(x, p - 2, p)
def _xrecover(y):
    xx = (y * y - 1) * _inv(d * y * y + 1)
    x = pow(xx, (p + 3) // 8, p)
    if (x * x - xx) % p: x = x * I % p
    return p - x if x % 2 else x
_By = 4 * _inv(5) % p
B = (_xrecover(_By), _By, 1, _xrecover(_By) * _By % p)

def _add(P, Q):
    A = (P[1] - P[0]) * (Q[1] - Q[0]) % p
    Bv = (P[1] + P[0]) * (Q[1] + Q[0]) % p
    C = 2 * P[3] * Q[3] * d % p
    D = 2 * P[2] * Q[2] % p
    E, F, G, H = Bv - A, D - C, D + C, Bv + A
    return (E * F % p, G * H % p, F * G % p, E * H % p)
def _mul(s, P):
    Q = (0, 1, 1, 0)
    while s:
        if s & 1: Q = _add(Q, P)
        P = _add(P, P); s >>= 1
    return Q
def _enc(P):
    zi = _inv(P[2]); x, y = P[0] * zi % p, P[1] * zi % p
    return (y | ((x & 1) << 255)).to_bytes(32, "little")
def _dec(s):
    y = int.from_bytes(s, "little"); sign = y >> 255; y &= (1 << 255) - 1
    if y >= p: raise ValueError("bad point")
    x = _xrecover(y)
    if (x * x * (d * y * y + 1) - (y * y - 1)) % p: raise ValueError("bad point")
    if (x & 1) != sign: x = p - x
    return (x, y, 1, x * y % p)
def _h(m): return int.from_bytes(hashlib.sha512(m).digest(), "little")
def _expand(seed):
    h = hashlib.sha512(seed).digest()
    a = int.from_bytes(h[:32], "little") & ((1 << 254) - 8) | (1 << 254)
    return a, h[32:]

def public_key(seed: bytes) -> bytes:
    return _enc(_mul(_expand(seed)[0], B))
def sign(seed: bytes, msg: bytes) -> bytes:
    a, prefix = _expand(seed); A = _enc(_mul(a, B))
    r = _h(prefix + msg) % L; R = _enc(_mul(r, B))
    s = (r + _h(R + A + msg) * a) % L
    return R + s.to_bytes(32, "little")
def verify(pub: bytes, msg: bytes, sig: bytes) -> bool:
    try:
        if len(sig) != 64: return False
        A, R = _dec(pub), _dec(sig[:32]); s = int.from_bytes(sig[32:], "little")
        if s >= L: return False
        k = _h(sig[:32] + pub + msg) % L
        return _enc(_mul(s, B)) == _enc(_add(R, _mul(k, A)))
    except ValueError:
        return False

def b64u(b: bytes) -> str: return base64.urlsafe_b64encode(b).rstrip(b"=").decode()
def unb64u(s: str) -> bytes: return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))

MAX_TTL = 900  # 15 minutes, contract/spec.md

def issue(seed, kid, iss, aud, sub, now=None, ttl=MAX_TTL, jti=None, apps=None):
    """apps: {app: "user" | "admin"}, the `apps` claim (spec.md §3, 1.65); None leaves it out."""
    now = int(time.time()) if now is None else now
    hdr = {"alg": "EdDSA", "typ": "JWT", "kid": kid}
    clm = {"iss": iss, "aud": aud, "sub": sub, "iat": now, "exp": now + ttl,
           "jti": jti or b64u(os.urandom(12))}
    if apps is not None: clm["apps"] = apps
    si = b64u(json.dumps(hdr, separators=(",", ":")).encode()) + "." + \
         b64u(json.dumps(clm, separators=(",", ":")).encode())
    return si + "." + b64u(sign(seed, si.encode()))

def check(token, keys, iss, aud, now=None, leeway=30):
    """Return the claims, or raise ValueError naming the first failed rule.
    keys: {kid: 32-byte public key}. The order of checks is the spec's."""
    now = int(time.time()) if now is None else now
    try:
        h64, c64, s64 = token.split(".")
        hdr, clm = json.loads(unb64u(h64)), json.loads(unb64u(c64))
    except Exception:
        raise ValueError("malformed")
    # JSON that is not an object ([1], "x", 3) is rule 1 too, not a crash later.
    if not isinstance(hdr, dict) or not isinstance(clm, dict): raise ValueError("malformed")
    if hdr.get("alg") != "EdDSA": raise ValueError("alg")
    pub = keys.get(hdr.get("kid"))
    if pub is None: raise ValueError("kid")
    if not verify(pub, (h64 + "." + c64).encode(), unb64u(s64)): raise ValueError("signature")
    if clm.get("iss") != iss: raise ValueError("iss")
    if clm.get("aud") != aud: raise ValueError("aud")
    if not isinstance(clm.get("sub"), str) or not clm["sub"]: raise ValueError("sub")
    exp, iat = clm.get("exp"), clm.get("iat")
    # type() and not isinstance(): a JSON true is a Python int, and true - true
    # passes rules 9-11. Every other verifier (Swift, Kotlin) rejects it.
    if type(exp) is not int or type(iat) is not int: raise ValueError("exp")
    if exp - iat > MAX_TTL: raise ValueError("ttl")
    if now > exp + leeway: raise ValueError("expired")
    if iat > now + leeway: raise ValueError("iat")
    return clm

def jwk(kid, pub): return {"kty": "OKP", "crv": "Ed25519", "kid": kid, "alg": "EdDSA", "use": "sig", "x": b64u(pub)}

def level(claims, app):
    """The person's level in `app` from the `apps` claim (spec.md §3, 1.65): "user", "admin",
    or None when the token names no level for it, which the app answers with 403."""
    lv = (claims.get("apps") or {}).get(app) if isinstance(claims.get("apps"), dict) else None
    return lv if lv in ("user", "admin") else None
