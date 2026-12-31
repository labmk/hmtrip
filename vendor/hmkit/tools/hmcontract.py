"""Shared by contract-check and mount-check: fetch, validate, report. Stdlib only.

The validator interprets exactly the JSON Schema subset contract/hm-app.schema.json
uses (type, required, properties, additionalProperties, enum, pattern, items,
minimum, $ref into $defs). A keyword it does not know is an error, not a pass:
a validator that skips what it cannot read reports a clean contract it never
checked. That is why there is no jsonschema dependency and no silent subset.
"""
import calendar, datetime, hashlib, json, re, ssl, sys, urllib.error, urllib.parse, urllib.request
from pathlib import Path
import math

SCHEMA = Path(__file__).resolve().parent.parent / "contract" / "hm-app.schema.json"
SETTINGS = SCHEMA.with_name("hm-settings.schema.json")
DEPLOY = SCHEMA.with_name("hm-deploy.schema.json")
VIEWS = SCHEMA.with_name("hm-views.schema.json")
MENU = SCHEMA.with_name("hm-menu.schema.json")
SUPPORTED_MAJOR = 2
KNOWN = {"$schema", "$id", "title", "description", "type", "required", "properties",
         "additionalProperties", "enum", "pattern", "items", "minimum", "$ref", "$defs"}
TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}

def _is(v, t):
    if t == "integer": return isinstance(v, int) and not isinstance(v, bool)
    if t == "number": return isinstance(v, (int, float)) and not isinstance(v, bool)
    return isinstance(v, TYPES[t]) and not (t != "boolean" and isinstance(v, bool))

SUPPORTED = (2, 36)  # spec.md §0; every minor adds optional keys or routes only, a major breaks. 2.0: the push and standalone paths went (admin.schema, admin.config, admin.users), `settings` is required; 2.1: `place`, App state `household`; 2.2: `place` status and observability; 2.3: the person's profile, `profile`, `task/profile`; 2.4: `kinds`, kind rules, event `kind`; 2.5: `POST <kinds>`, a kind rule's state; 2.6: the news carrier `hm-news/1`; 2.7: menu `commands` and the `link` node; 2.8: `people`; 2.9: menu `section`; 2.10: a resource's `filters`, item `note` and `actions`, an app's own `link`, a facts node's `children`; 2.11: household `birth_date` for an app declaring it in `profile`; 2.12: a plugin is the app's, settings `place: plugins` deprecated; 2.13: a facts command's `open`; 2.14: `attention`; 2.15: provider key refs `llm/<provider>`; 2.16: a `set` input's `tree`; 2.17: a tree's tick is its node alone; 2.18: receipts `q` is words; 2.19: `ai.gateway`, POST /_hmc/ai/run; 2.20: the ladder, `rung: next`, `ladder_end`; 2.21: POST /_hmc/ai/embed, no `llm` ref handed to an app; 2.22: `widgets`, `wallpaper`, GET widgets, wallpaper, devices; 2.23: instances, GET apps `product`, `<PREFIX>_DISPLAY_NAME`, `app` is the base path's name; 2.24: Send to, /_hmc/api/sends, App state `siblings`; 2.25: `sync.offline` storage classes, a Resource's `class` and `at`, `sync.window`, a list's `window`; 2.26: a list's `range`; 2.27: a text or picture purpose without `choices`; 2.28: settings `place: plugins` refused, Location `region`; 2.29: a widget card's `role`, `starts`, `places`; 2.31: the gateway's 503 `busy`; 2.32: `readings`; 2.33: `readings` `hand`; 2.34: Account `style`; 2.35: GET push, PUT and DELETE push/<id>; 2.36: labels, helps and choices_texts in action inputs

# spec.md §10 (1.6). A purpose is the job, never the model; the list is closed so HMC can
# show who uses what. `none` is a backend of every purpose: the feature is off, not broken,
# so no app depends on a heavy local engine (HMC#53).
PURPOSES = ("text.extract", "text.label", "text.ask", "embed.image", "embed.text", "ocr", "vision.describe", "vision.extract")
BENCHMARK_TIMEOUT_S = 600  # spec.md §10 (1.50): one job may take minutes; HMC waits this long
BACKENDS = ("none", "onnx", "ollama", "openai", "anthropic", "gemini")

def purpose_choices(st):
    """The backends a purpose setting's value may name (spec.md §10, 2.27): its `choices`, and every
    backend for a text or picture purpose that lists none, which HMC's gateway answers."""
    return st.get("choices") or (BACKENDS if gateway_purpose(st) else [])

def gateway_purpose(st):
    return st.get("type") == "purpose" and str(st.get("ref", "")).startswith(("ai/text.", "ai/vision."))

def purpose_errors(val, choices, at):
    """A purpose value (spec.md §10): {backend, model?, endpoint?}; `none` always allowed."""
    if not isinstance(val, dict): return [f"{at}: a purpose value is an object"]
    errs = [f"{at}: unknown field {k!r}" for k in val if k not in ("backend", "model", "endpoint")]
    b = val.get("backend")
    if b not in BACKENDS: return errs + [f"{at}: backend {b!r} is not one of {', '.join(BACKENDS)}"]
    if b != "none" and b not in choices: errs.append(f"{at}: backend {b!r} is not in the setting's choices")
    if b == "none":
        if val.get("model") is not None: errs.append(f"{at}: backend none takes no model")
    elif not (isinstance(val.get("model"), str) and val["model"]):
        errs.append(f"{at}: backend {b} needs a model")
    if val.get("endpoint") is not None and not isinstance(val["endpoint"], str):
        errs.append(f"{at}: endpoint is a URL string or null")
    return errs

# spec.md §6 (1.35): the household's home, a point and a radius, never postcode or address text.
PRECISIONS = ("none", "country", "city", "postcode", "address")
LOCATION_KEYS = ("precision", "lat", "lon", "radius_m", "country", "region", "city", "timezone")

def location_errors(val, at):
    """A Location value (spec.md §6, 1.35)."""
    if not isinstance(val, dict): return [f"{at}: a location value is an object"]
    errs = [f"{at}: unknown field {k!r}" for k in val if k not in LOCATION_KEYS]
    p = val.get("precision")
    if p not in PRECISIONS: return errs + [f"{at}: precision {p!r} is not one of {', '.join(PRECISIONS)}"]
    if p == "none":
        return errs + [f"{at}: precision none carries no {k}" for k in val if k != "precision"]
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    if not (num(val.get("lat")) and -90 <= val["lat"] <= 90): errs.append(f"{at}: lat is a number in -90..90")
    if not (num(val.get("lon")) and -180 <= val["lon"] <= 180): errs.append(f"{at}: lon is a number in -180..180")
    if not (num(val.get("radius_m")) and val["radius_m"] > 0): errs.append(f"{at}: radius_m is a positive number")
    if not (isinstance(val.get("country"), str) and re.fullmatch(r"[A-Z]{2}", val["country"])):
        errs.append(f"{at}: country is an ISO 3166 code")
    if val.get("region") is not None and not (isinstance(val["region"], str)
                                               and re.fullmatch(r"[A-Z]{2}-[A-Z0-9]{1,3}", val["region"])
                                               and val["region"][:2] == val.get("country")):
        errs.append(f"{at}: region is an ISO 3166-2 code of the country (2.28)")
    for k in ("city", "timezone"):
        if val.get(k) is not None and not isinstance(val[k], str): errs.append(f"{at}: {k} is a string")
    return errs

# spec.md §10 (1.42): what one job of a purpose costs on each model HMC can reach, from its catalogue.
COST_KEYS = ("cloud", "currency", "per_job", "kwh_per_job", "s_per_job", "why")

def costs_errors(val, at):
    """A Costs value (spec.md §10, 1.42): {as_of, currency, kwh_price, models: {label: {purpose: cost}}}."""
    if not isinstance(val, dict): return [f"{at}: a costs value is an object"]
    errs = [f"{at}: unknown field {k!r}" for k in val if k not in ("as_of", "currency", "kwh_price", "models")]
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and x >= 0
    if not (isinstance(val.get("currency"), str) and re.fullmatch(r"[A-Z]{3}", val["currency"])):
        errs.append(f"{at}: currency is an ISO 4217 code")
    if val.get("kwh_price") is not None and not num(val["kwh_price"]): errs.append(f"{at}: kwh_price is a number or null")
    if not isinstance(val.get("models"), dict): return errs + [f"{at}: models is an object"]
    for label, per in val["models"].items():
        if not (isinstance(label, str) and "/" in label): errs.append(f"{at}.models: {label!r} is not <backend>/<model>")
        if not isinstance(per, dict): errs.append(f"{at}.models[{label!r}]: an object of purposes"); continue
        for p, c in per.items():
            a = f"{at}.models[{label!r}][{p!r}]"
            if p not in PURPOSES: errs.append(f"{a}: unknown purpose"); continue
            if not isinstance(c, dict): errs.append(f"{a}: an object"); continue
            errs += [f"{a}: unknown field {k!r}" for k in c if k not in COST_KEYS]
            if not isinstance(c.get("cloud"), bool): errs.append(f"{a}: cloud is true or false")
            for k in ("per_job", "kwh_per_job", "s_per_job"):
                if c.get(k) is not None and not num(c[k]): errs.append(f"{a}: {k} is a number or null")
            if c.get("per_job") is None and not c.get("why"): errs.append(f"{a}: no per_job needs a why (never 0 for unknown)")
            if c.get("per_job") is not None and not (isinstance(c.get("currency"), str) and re.fullmatch(r"[A-Z]{3}", c["currency"])):
                errs.append(f"{a}: a per_job names its currency")
    return errs

def of_kind(ref_id, kind):
    """spec.md §6: an id is of kind K when it equals K or starts with K/."""
    return ref_id == kind or ref_id.startswith(kind + "/")

# What 2.0 removed, and what to do instead (spec.md §0). A 1.x app is refused with this, not with
# a pattern mismatch, because a pattern says nothing about why the document is wrong.
REMOVED_ADMIN = {"schema": "declare `settings` (spec.md §6) and read the values from App state",
                 "config": "HMC holds the values; read them from App state",
                 "users": "access is the token's `apps` claim (spec.md §7), the app keeps no accounts",
                 "access": "access is the token's `apps` claim (spec.md §7)"}

def removed_errors(doc):
    """The reasons a 1.x document is refused by a 2.x reader (spec.md §0): its contract, and
    every `admin` key 2.0 removed. [] for a document of this major."""
    if not isinstance(doc, dict): return []
    errs = []
    c = str(doc.get("contract", ""))
    if c.split(".")[0].isdigit() and int(c.split(".")[0]) < SUPPORTED_MAJOR:
        errs.append(f"contract {c} is refused: HMC speaks contract {SUPPORTED_MAJOR}.x only (spec.md §0)")
    adm = doc.get("admin")
    for k in sorted(set(REMOVED_ADMIN) & set(adm if isinstance(adm, dict) else ())):
        errs.append(f"admin.{k} was removed in contract 2.0: {REMOVED_ADMIN[k]}")
    if doc.get("managed_by") is None and "managed_by" in doc:
        errs.append("managed_by is null: an app runs only under HMC and refuses to start without it")
    return errs

def newer_minor(doc):
    """True when doc declares a higher minor of the supported major (spec.md §1)."""
    try: ma, mi = (int(x) for x in str(doc.get("contract", "")).split("."))
    except (ValueError, AttributeError): return False
    return ma == SUPPORTED[0] and mi > SUPPORTED[1]

def validate(doc, schema=None, root=None, at="$", ignored=None):
    """ignored: a list collects unknown keys instead of failing on them. Only for a
    document of a higher minor, which may add keys this reader has never seen."""
    schema = schema if schema is not None else json.loads(SCHEMA.read_text())
    root = root or schema
    errs = []
    bad = set(schema) - KNOWN
    if bad: return [f"{at}: schema uses unsupported keyword(s) {sorted(bad)}"]
    if "$ref" in schema:
        name = schema["$ref"].split("/")[-1]
        return validate(doc, root["$defs"][name], root, at, ignored)
    if "type" in schema:
        ts = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_is(doc, t) for t in ts):
            return [f"{at}: expected {'/'.join(ts)}, got {type(doc).__name__}"]
    if "enum" in schema and doc not in schema["enum"]:
        errs.append(f"{at}: {doc!r} not one of {schema['enum']}")
    if "pattern" in schema and isinstance(doc, str) and not re.search(schema["pattern"], doc):
        errs.append(f"{at}: {doc!r} does not match {schema['pattern']}")
    if "minimum" in schema and _is(doc, "number") and doc < schema["minimum"]:
        errs.append(f"{at}: {doc} < {schema['minimum']}")
    if isinstance(doc, dict):
        for k in schema.get("required", []):
            if k not in doc: errs.append(f"{at}: missing required {k!r}")
        props = schema.get("properties", {})
        for k, v in doc.items():
            if k in props: errs += validate(v, props[k], root, f"{at}.{k}", ignored)
            elif schema.get("additionalProperties") is False and ignored is not None:
                ignored.append(f"{at}.{k}")
            elif schema.get("additionalProperties") is False:
                errs.append(f"{at}: unknown key {k!r} (declare it in the schema, or drop it)")
    if isinstance(doc, list) and "items" in schema:
        for i, v in enumerate(doc): errs += validate(v, schema["items"], root, f"{at}[{i}]", ignored)
    return errs

_CTX = ssl.create_default_context()
def fetch(url, headers=None, method="GET", data=None, timeout=10):
    """(status, headers, body) without following redirects; never raises on HTTP status.
    data: bytes, or a str/dict encoded as UTF-8 (dict as JSON) -- for a PUT/POST body."""
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k): return None
    op = urllib.request.build_opener(NoRedirect, urllib.request.HTTPSHandler(context=_CTX))
    if data is not None and not isinstance(data, bytes):
        data = json.dumps(data).encode() if isinstance(data, dict) else str(data).encode()
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        r = op.open(req, timeout=timeout); return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()

def base_url(url):
    return url if url.endswith("/") else url + "/"

class Report:
    def __init__(self, name): self.name, self.rows = name, []
    def ok(self, what): self.rows.append(("PASS", what, ""))
    def fail(self, what, why): self.rows.append(("FAIL", what, why))
    def warn(self, what, why): self.rows.append(("WARN", what, why))
    def check(self, cond, what, why):
        (self.ok(what) if cond else self.fail(what, why)); return cond
    @property
    def passed(self): return not any(r[0] == "FAIL" for r in self.rows)
    def emit(self, as_json=False):
        if as_json:
            print(json.dumps({"check": self.name, "passed": self.passed,
                              "results": [{"status": s, "check": w, "why": y} for s, w, y in self.rows]}, indent=1))
        else:
            for s, w, y in self.rows: print(f"{s}  {w}" + (f"  -- {y}" if y else ""))
            print(f"{self.name}: {'PASS' if self.passed else 'FAIL'} "
                  f"({sum(r[0]=='FAIL' for r in self.rows)} failed, {sum(r[0]=='WARN' for r in self.rows)} warnings)")
        return 0 if self.passed else 1

NAME_MAX = 9


def product_name(doc, rep):
    """A product's name fits a phone's bar at the one title size (design/maui.md P2). Only the CLI
    asks, for an app's CI: HMC enrolls an install under a display name somebody typed."""
    name = doc.get("name") or doc["app"]
    rep.check(len(name) <= NAME_MAX, f"name has at most {NAME_MAX} characters", f"{name!r} has {len(name)}")


def contract(url, rep, base=None):
    """Fetch and validate <url>/.well-known/hm-app.json into rep. Returns the doc or None."""
    u = base_url(url)
    st, h, body = fetch(u + ".well-known/hm-app.json")
    if not rep.check(st == 200, "contract is served", f"HTTP {st} at {u}.well-known/hm-app.json"): return None
    ct = (h.get("Content-Type") or "").split(";")[0].strip()
    rep.check(ct == "application/json", "contract Content-Type is application/json", f"got {ct!r}")
    try: doc = json.loads(body)
    except ValueError as e:
        rep.fail("contract is JSON", str(e)); return None
    rerrs = removed_errors(doc)
    if not rep.check(not rerrs, "contract is 2.x, with no removed key", "; ".join(rerrs)): return None
    ignored = [] if isinstance(doc, dict) and newer_minor(doc) else None
    errs = validate(doc, ignored=ignored)
    if ignored:
        rep.warn("keys from a newer minor ignored",
                 f"contract {doc['contract']} > {SUPPORTED[0]}.{SUPPORTED[1]}: {', '.join(ignored)}")
    if not rep.check(not errs, "contract matches hm-app.schema.json", "; ".join(errs)): return None
    purposes = (doc.get("ai") or {}).get("purposes", [])
    if "ai" in doc:
        rep.check(len(set(purposes)) == len(purposes), "ai.purposes has no duplicates", f"got {purposes}")
    berrs = benchmark_doc_errors(doc)
    if berrs or "benchmark" in (doc.get("ai") or {}):
        rep.check(not berrs, "ai.benchmark matches spec.md §10", "; ".join(berrs))
    serrs = storage_errors(doc)
    if "storage" in doc or "backup" in (doc.get("admin") or {}):
        rep.check(not serrs, "storage matches spec.md §8", "; ".join(serrs))
    if "settings" in doc:
        declared_settings(doc, rep)
    if "observability" in doc:
        observability(u, doc["observability"], rep)
    major = int(doc["contract"].split(".")[0])
    rep.check(major == SUPPORTED_MAJOR, f"contract major {SUPPORTED_MAJOR}", f"got {doc['contract']}")
    if base is not None:
        want = base.rstrip("/") or "/"
        got = doc.get("base_path", "/")
        rep.check(got == want, f"base_path is {want}", f"contract says {got!r}: the app does not know where it is mounted")
        if want != "/":
            # 2.23, spec.md §2 rule 8: the app names itself by its base path, so a second install
            # under another name is its own app (HMC refuses the enroll otherwise)
            rep.check(doc.get("app") == want.rsplit("/", 1)[-1], f"app is {want.rsplit('/', 1)[-1]}",
                      f"contract says {doc.get('app')!r}: not instance-clean, the name is written into the code")
    st, _, _ = fetch(u + doc["health"])
    rep.check(st == 200, f"health route {doc['health']} answers 200", f"HTTP {st}")
    if "icon" in doc:
        st, _, _ = fetch(u + doc["icon"])
        rep.check(st == 200, f"icon {doc['icon']} answers 200", f"HTTP {st}")
    return doc

def settings_errors(doc):
    """hm-settings/1 (spec.md §6): the schema, plus the rules the subset cannot say."""
    errs = validate(doc, json.loads(SETTINGS.read_text()))
    if errs: return errs
    seen = set()
    for i, st in enumerate(doc["settings"]):
        at = f"$.settings[{i}]"
        if st["key"] in seen: errs.append(f"{at}: key {st['key']!r} declared twice")
        seen.add(st["key"])
        if st["type"] == "secret" and "default" in st:
            errs.append(f"{at}: a secret has no default (it would be served to every reader)")
        if st["type"] in ("enum", "purpose") and not st.get("choices") and not (
                gateway_purpose(st) and "choices" not in st):   # 2.27
            errs.append(f"{at}: an {st['type']} needs choices")
        if st["type"] not in ("enum", "purpose") and "choices" in st:
            errs.append(f"{at}: choices on a {st['type']}")
        ai_ref = st.get("ref", "").startswith("ai/") and st.get("ref") != "ai/costs"
        if st["type"] == "purpose":
            if not ai_ref: errs.append(f"{at}: a purpose setting names its purpose, ref ai/<purpose>")
            bad = [c for c in st.get("choices", []) if c not in BACKENDS]
            if bad: errs.append(f"{at}: unknown backends in choices {bad}")
            if "default" in st: errs += purpose_errors(st["default"], purpose_choices(st), f"{at}.default")
        elif ai_ref: errs.append(f"{at}: ref {st['ref']} needs type purpose")
        if (st["type"] == "location") != (st.get("ref") == "hm/location"):
            errs.append(f"{at}: type location and ref hm/location go together")
        if st["type"] == "location" and "default" in st:
            errs.append(f"{at}: a location has no default (it is the household's, from HMC)")
        if (st["type"] == "costs") != (st.get("ref") == "ai/costs"):
            errs.append(f"{at}: type costs and ref ai/costs go together")
        if st["type"] == "costs" and "default" in st:
            errs.append(f"{at}: costs have no default (they are HMC's catalogue)")
    keys = {st["key"] for st in doc["settings"]}
    for i, st in enumerate(doc["settings"]):     # 1.34: the cascade and the action
        at = f"$.settings[{i}]"
        if "choices_labels" in st:
            if st["type"] != "enum": errs.append(f"{at}: choices_labels only on an enum")
            extra = set(st["choices_labels"]) - set(st.get("choices") or [])
            if extra: errs.append(f"{at}: choices_labels for values not in choices {sorted(extra)}")
        dep = st.get("depends_on")
        if dep is not None and (dep == st["key"] or dep not in keys):
            errs.append(f"{at}: depends_on {dep!r} is not another key of this document")
        if "choices_url" in st and st["type"] != "string":
            errs.append(f"{at}: choices_url only on a string")
        for k in re.findall(r"\{(\w+)\}", st.get("choices_url", "")):
            if k not in keys: errs.append(f"{at}: choices_url names {k!r}, not a key of this document")
        act = st.get("action")
        if act is not None:
            if st["layer"] != "instance" or st["type"] not in ("string", "int", "url"):
                errs.append(f"{at}: an action fills a writable string, int or url")
            bad = [k for k in act.get("sends", []) if k not in keys]
            if bad: errs.append(f"{at}: action sends unknown keys {bad}")
    return errs

def config_errors(values, schema):
    """A settings read, `{"values": {key: {...}}}` (spec.md §6), against the declared items.
    The one rule that is the point: a secret's value is never in a read."""
    if not isinstance(values, dict) or not isinstance(values.get("values"), dict):
        return ["$: expected {\"values\": {...}}"]
    types = {s["key"]: s["type"] for s in schema["settings"]}
    choices = {s["key"]: purpose_choices(s) if s["type"] == "purpose" else s.get("choices", []) for s in schema["settings"]}
    errs = []
    for k, v in values["values"].items():
        at = f"$.values.{k}"
        if k not in types: errs.append(f"{at}: not declared in settings"); continue
        if not isinstance(v, dict): errs.append(f"{at}: expected an object"); continue
        if types[k] == "secret":
            if "value" in v: errs.append(f"{at}: SECRET RETURNED -- a secret is reported as set/fp only")
            if not isinstance(v.get("set"), bool): errs.append(f"{at}: a secret carries set: true|false")
            if v.get("set") and not re.fullmatch(r"[0-9a-f]{12}", str(v.get("fp", ""))):
                errs.append(f"{at}: a set secret carries fp, 12 hex of SHA-256")
        elif "value" not in v: errs.append(f"{at}: missing value")
        elif types[k] == "purpose": errs += purpose_errors(v["value"], choices[k], f"{at}.value")
        elif types[k] == "location" and v["value"] is not None: errs += location_errors(v["value"], f"{at}.value")
        elif types[k] == "costs" and v["value"] is not None: errs += costs_errors(v["value"], f"{at}.value")
        if not (v.get("ref") is None or isinstance(v.get("ref"), str)): errs.append(f"{at}: ref is a string or null")
    for k, t in types.items():
        if k not in values["values"]: errs.append(f"$.values: {k!r} declared but not reported")
    return errs

def declared_settings(doc, rep):
    """`settings` in the document (contract 2.0, spec.md §1): hm-settings/1 items, the bots'
    keys among them, and every declared AI purpose with one purpose setting (§10), since HMC
    keeps the values and a purpose without a setting could not be given a model."""
    sch = {"schema": "hm-settings/1", "settings": doc["settings"]}
    errs = settings_errors(sch)
    if not rep.check(not errs, "settings are hm-settings/1 items", "; ".join(errs)): return
    bots = {k for b in doc.get("bots", []) for k in b.get("settings", [])}
    missing = bots - {s["key"] for s in doc["settings"]}
    rep.check(not missing, "bots[].settings are declared settings", f"not in settings: {sorted(missing)}")
    declared, settings = set((doc.get("ai") or {}).get("purposes", [])), sch_purposes(sch)
    if not declared and not settings: return
    rep.check(set(settings) <= declared, "purpose settings are declared in ai.purposes",
              f"not declared: {sorted(set(settings) - declared)}")
    rep.check(declared <= set(settings), "every declared purpose has a purpose setting",
              f"HMC cannot give a model to {sorted(declared - set(settings))}")
    rep.check(len(settings) == sum(s["type"] == "purpose" for s in sch["settings"]),
              "one setting per purpose", "a purpose is named by two settings")

def sch_purposes(sch):
    return {s["ref"][3:]: s for s in sch["settings"] if s["type"] == "purpose"}

def series_seen(text, name):
    """spec.md §12: a declared series is exposed when a sample or a `# TYPE` line names it."""
    return re.search(rf"^(?:# TYPE {re.escape(name)} |{re.escape(name)}[{{ ])", text, re.M) is not None

def observability(u, obs, rep):
    """contract 1.10, spec.md §12: the metrics answer this (private) caller and carry every
    declared series; a declared dashboard is a dashboard model."""
    names = [s["name"] for s in obs.get("series", [])]
    rep.check(len(set(names)) == len(names), "observability.series names each once", f"got {names}")
    st, _, body = fetch(u + obs["metrics"])
    if rep.check(st == 200, f"metrics {obs['metrics']} answers 200", f"HTTP {st} (run from a private address)"):
        text = body.decode(errors="replace") if isinstance(body, bytes) else body
        missing = [n for n in names if not series_seen(text, n)]
        rep.check(not missing, "every declared series is exposed", f"not in the exposition: {', '.join(missing)}")
    if "dashboard" in obs:
        st, _, body = fetch(u + obs["dashboard"])
        try: d = json.loads(body) if st == 200 else None
        except ValueError: d = None
        rep.check(isinstance(d, dict) and isinstance(d.get("panels"), list),
                  f"dashboard {obs['dashboard']} is a Grafana dashboard model",
                  f"HTTP {st}" if st != 200 else "not a JSON object with a panels list")

def storage_errors(doc):
    """contract 1.3, spec.md §8: what the schema cannot say about `storage`. The paths
    must be distinct (two names for one directory is one directory backed up as two),
    and an app that declares admin.backup must say where its snapshots land, or HMC
    has nothing to hand zerobyte."""
    errs, st = [], doc.get("storage")
    adm = doc.get("admin") or {}
    if "reset" in adm and "backup" not in adm:
        errs.append("$.admin.reset: requires admin.backup (the snapshot is the undo, spec.md §15)")
    if st is None:
        if "backup" in adm: errs.append("$.storage: missing, but admin.backup is declared")
        return errs
    if not isinstance(st, dict): return errs  # the schema already failed it
    paths = [(k, str(v).rstrip("/")) for k, v in st.items()]
    for i, (k, v) in enumerate(paths):
        for k2, v2 in paths[i + 1:]:
            if v == v2: errs.append(f"$.storage: {k} and {k2} are the same path {v!r}")
    if "backup" in adm and "snapshots" not in st:
        errs.append("$.storage.snapshots: required when admin.backup is declared")
    return errs

# HMC fills these five from the house (spec.md §9); an app that sets one would
# override the governor's own trust anchor with a value baked into the image, or (2.23)
# give every install of it one display name.
HOUSE_ENV = ("BASE_PATH", "MANAGED_BY", "HMC_AUD", "HMC_JWKS", "DISPLAY_NAME")

def deploy_errors(doc):
    """contract 1.4, spec.md §9: the hm.deploy label. Schema first, then what the
    schema subset cannot say: counts, maxima, distinct names, string env values,
    and the house's variables left to the house."""
    errs = validate(doc, json.loads(DEPLOY.read_text()))
    if errs or not isinstance(doc, dict): return errs
    if not 1 <= doc["port"] <= 65535: errs.append("$.port: 1 to 65535")
    env = doc.get("env", {})
    prefix = doc.get("env_prefix") or doc["name"].upper()
    if len(env) > 48: errs.append("$.env: at most 48 names")
    for k, v in env.items():
        if not re.match(r"^[A-Z_][A-Z0-9_]{0,63}$", k) or not isinstance(v, str) or len(v) > 4096:
            errs.append(f"$.env.{k}: a NAME and a string of at most 4096 characters")
        if k in {f"{prefix}_{h}" for h in HOUSE_ENV}:
            errs.append(f"$.env.{k}: set by HMC from the house, never by the image")
    names = [s["name"] for s in doc.get("secrets", [])]
    if len(names) > 32 or len(set(names)) != len(names):
        errs.append("$.secrets: at most 32, each name once")
    if set(names) & set(env): errs.append("$.secrets: a name is both a plain env and a secret")
    for i, s in enumerate(doc.get("secrets", [])):
        if s.get("generate") and s.get("optional"):
            errs.append(f"$.secrets[{i}]: generate and optional together mean nothing")
    vols = doc.get("volumes", [])
    vnames = [v["name"] for v in vols]
    if len(vols) > 6 or len(set(vnames)) != len(vnames) or "data" not in vnames:
        errs.append("$.volumes: 1 to 6, each name once, one of them named data")
    if any(re.match(r"^(tmpfs-[0-9]+|postgres|shared-.*)$", n) for n in vnames):
        errs.append("$.volumes: tmpfs-<n>, postgres and shared-* are reserved names")
    tmpfs = doc.get("tmpfs", [])
    if len(tmpfs) > 2 or any(not 1 <= t["size_mb"] <= 4096 for t in tmpfs):
        errs.append("$.tmpfs: at most 2, each 1 to 4096 MB")
    if tmpfs and "memory" not in doc.get("limits", {}):
        errs.append("$.tmpfs: needs limits.memory (the only bound on a tmpfs)")
    mounts = [v["mount"] for v in vols] + [t["mount"] for t in tmpfs]
    if len(set(mounts)) != len(mounts): errs.append("$.volumes/tmpfs: a mount path twice")
    if any(".." in m.split("/") for m in mounts): errs.append("$.volumes/tmpfs: no ..")
    caps = doc.get("capabilities", [])
    if len(set(caps)) != len(caps): errs.append("$.capabilities: each once")
    if doc.get("run_as", 1) > 65535: errs.append("$.run_as: 1 to 65535")
    probes = [("$.probe", doc.get("probe"))] + [
        (f"$.sidecars[{i}].probe", sc.get("probe")) for i, sc in enumerate(doc.get("sidecars", []))]
    for at, pr in probes:
        if pr and not (1 <= len(pr["exec"]) <= 8 and all(1 <= len(a) <= 256 for a in pr["exec"])):
            errs.append(f"{at}.exec: 1 to 8 strings of at most 256 characters")
    scs = doc.get("sidecars", [])
    if len(scs) > 2 or len({sc["name"] for sc in scs}) != len(scs):
        errs.append("$.sidecars: at most 2, each name once")
    for i, sc in enumerate(scs):
        if not 1 <= len(sc["command"]) <= 16: errs.append(f"$.sidecars[{i}].command: 1 to 16 strings")
        if set(sc.get("readonly", [])) - set(vnames): errs.append(f"$.sidecars[{i}].readonly: names from volumes")
    return errs

SNAPSHOT_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

def backup_errors(body):
    """GET admin.backup body (contract 1.3, spec.md §8)."""
    errs = []
    if not isinstance(body, dict): return ["$: expected an object"]
    keep = body.get("keep")
    if not _is(keep, "integer") or keep < 1: errs.append("$.keep: expected an integer >= 1")
    snaps = body.get("snapshots")
    if not isinstance(snaps, list): return errs + ["$.snapshots: expected an array"]
    last = None
    for i, e in enumerate(snaps):
        at = f"$.snapshots[{i}]"
        if not isinstance(e, dict): errs.append(f"{at}: expected an object"); continue
        extra = set(e) - {"id", "created", "bytes", "trigger"}
        if extra: errs.append(f"{at}: unknown key(s) {sorted(extra)}")
        if not isinstance(e.get("id"), str) or not SNAPSHOT_ID.match(e["id"]):
            errs.append(f"{at}.id: must match [A-Za-z0-9._-]{{1,64}} (it is a file name)")
        for k in ("created", "bytes"):
            if not _is(e.get(k), "integer") or e[k] < 0: errs.append(f"{at}.{k}: expected an integer >= 0")
        if e.get("trigger") not in ("hmc", "admin", "cli", "migration"):
            errs.append(f"{at}.trigger: {e.get('trigger')!r} not one of hmc, admin, cli, migration")
        c = e.get("created")
        if _is(c, "integer"):
            if last is not None and c > last: errs.append(f"{at}: not newest first")
            last = c
    return errs

def backup(url, doc, rep, token=None, gov=None):
    """admin.backup (contract 1.3). Unauthenticated it must refuse; with the governor's token
    (HMC's nightly caller), else an admin's, the GET body is validated and a POST sent as
    text/plain must be refused with 415. Never a real POST: a check that writes a snapshot on
    every enroll is a check with side effects. The governor's first: an app under managed only
    takes HMC's token alone on admin.backup (HMC#557), and hmbi and hmtrip ran without --token
    to get past "answers an admin", so their body went unchecked (hmarchivist 1.02.0, 2026-12-06)."""
    u, adm = base_url(url), doc.get("admin") or {}
    if "backup" not in adm: return
    st, _, _ = fetch(u + adm["backup"])
    rep.check(st in (401, 403), "admin.backup refuses a stranger", f"HTTP {st} unauthenticated")
    if not (gov or token):
        rep.warn("admin.backup body not checked", "pass --gov-token (HMC's) or --token (an admin's) to validate it")
        return
    auth = {"Authorization": "Bearer " + (gov or token)}
    st, _, body = fetch(u + adm["backup"], auth)
    if not rep.check(st == 200, "admin.backup answers " + ("the governor" if gov else "an admin"), f"HTTP {st}"): return
    try: parsed = json.loads(body)
    except ValueError as e: rep.fail("admin.backup is JSON", str(e)); return
    errs = backup_errors(parsed)
    rep.check(not errs, "admin.backup GET matches spec.md §8", "; ".join(errs))
    plain = dict(auth); plain["Content-Type"] = "text/plain"
    st, _, _ = fetch(u + adm["backup"], plain, method="POST", data={})
    rep.check(st == 415, "admin.backup POST without JSON content type refuses", f"HTTP {st}")

def benchmark_doc_errors(doc):
    """contract 1.50, spec.md §10: ai.benchmark names declared purposes, once each, and the
    route and the list come together: a route with nothing to time, or a list HMC cannot call,
    is a declaration nobody can use."""
    errs, ai, adm = [], doc.get("ai") or {}, doc.get("admin") or {}
    bench = ai.get("benchmark")
    if bench is None:
        if "benchmark" in adm: errs.append("$.ai.benchmark: missing, but admin.benchmark is declared")
        return errs
    if not isinstance(bench, list): return errs  # the schema already failed it
    if len(set(bench)) != len(bench): errs.append(f"$.ai.benchmark: duplicates in {bench}")
    extra = sorted(set(bench) - set(ai.get("purposes", [])))
    if extra: errs.append(f"$.ai.benchmark: not in ai.purposes: {', '.join(extra)}")
    if bench and "benchmark" not in adm: errs.append("$.admin.benchmark: required when ai.benchmark names a purpose")
    return errs

def benchmark_errors(body, purpose):
    """POST admin.benchmark 200 body (contract 1.50, spec.md §10): one job of the asked purpose,
    timed in seconds, on the model the app runs now."""
    if not isinstance(body, dict): return ["not a JSON object"]
    errs = []
    if body.get("purpose") != purpose: errs.append(f"purpose {body.get('purpose')!r}, asked {purpose!r}")
    for k in ("backend", "model"):
        if not isinstance(body.get(k), str) or not body.get(k): errs.append(f"{k}: a non-empty string")
    if body.get("backend") == "none": errs.append("backend none: an off purpose is 409, not a figure")
    s = body.get("s_per_job")
    if isinstance(s, bool) or not isinstance(s, (int, float)) or s <= 0: errs.append("s_per_job: a positive number")
    if body.get("jobs") != 1: errs.append("jobs: 1")
    return errs

def benchmark(url, doc, rep, token=None, run=False):
    """admin.benchmark (contract 1.50). Unauthenticated it must refuse; with an admin token a
    purpose it does not time is 404 and a text/plain POST is 415. A real job only with `run`:
    it may take minutes and loads the model, which an enroll check must not do by surprise."""
    u, adm = base_url(url), doc.get("admin") or {}
    if "benchmark" not in adm: return
    bench = (doc.get("ai") or {}).get("benchmark", [])
    st, _, _ = fetch(u + adm["benchmark"], {"Content-Type": "application/json"}, method="POST",
                     data={"purpose": bench[0] if bench else "ocr"})
    rep.check(st in (401, 403), "admin.benchmark refuses a stranger", f"HTTP {st} unauthenticated")
    if not token:
        rep.warn("admin.benchmark not checked", "pass --token (an admin's hm-access token) to check it")
        return
    auth = {"Authorization": "Bearer " + token}
    plain = {**auth, "Content-Type": "text/plain"}
    st, _, _ = fetch(u + adm["benchmark"], plain, method="POST", data={"purpose": bench[0] if bench else "ocr"})
    rep.check(st == 415, "admin.benchmark POST without JSON content type refuses", f"HTTP {st}")
    json_auth = {**auth, "Content-Type": "application/json"}
    other = next((p for p in PURPOSES if p not in bench), None)
    if other:
        st, _, _ = fetch(u + adm["benchmark"], json_auth, method="POST", data={"purpose": other})
        rep.check(st == 404, f"admin.benchmark answers 404 for {other}, which it does not time", f"HTTP {st}")
    if not run: return  # an enroll check must not load a model; --benchmark times one job each
    for purpose in bench:
        st, _, body = fetch(u + adm["benchmark"], json_auth, method="POST", data={"purpose": purpose},
                            timeout=BENCHMARK_TIMEOUT_S)
        if not rep.check(st == 200, f"admin.benchmark times {purpose}", f"HTTP {st}"): continue
        try: parsed = json.loads(body)
        except ValueError as e: rep.fail(f"admin.benchmark {purpose} is JSON", str(e)); continue
        errs = benchmark_errors(parsed, purpose)
        rep.check(not errs, f"admin.benchmark {purpose} matches spec.md §10", "; ".join(errs))

RESET_KEY = re.compile(r"^[a-z][a-z0-9_.:-]{0,63}$")

def reset_errors(body):
    """GET admin.reset body (contract 1.20, spec.md §15). `all` is always offered, and each
    scope says what it would delete now, so the admin sees the size before confirming."""
    errs = []
    if not isinstance(body, dict): return ["$: expected an object"]
    scopes = body.get("scopes")
    if not isinstance(scopes, list): return ["$.scopes: expected an array"]
    seen = set()
    for i, sc in enumerate(scopes):
        at = f"$.scopes[{i}]"
        if not isinstance(sc, dict): errs.append(f"{at}: expected an object"); continue
        k = sc.get("key")
        if not isinstance(k, str) or not RESET_KEY.match(k):
            errs.append(f"{at}.key: must match [a-z][a-z0-9_.:-]{{0,63}}")
        elif k in seen: errs.append(f"{at}.key: {k!r} twice")
        else: seen.add(k)
        for f in ("label", "description"):
            if not isinstance(sc.get(f), str) or not sc[f].strip(): errs.append(f"{at}.{f}: expected a non-empty string")
        c = sc.get("counts")
        if not isinstance(c, dict) or not c: errs.append(f"{at}.counts: expected a non-empty object")
        else:
            for n, v in c.items():
                if not _is(v, "integer") or v < 0: errs.append(f"{at}.counts.{n}: expected an integer >= 0")
    if "all" not in seen: errs.append("$.scopes: no `all` scope (it is always offered)")
    return errs

def reset(url, doc, rep, token=None):
    """admin.reset (contract 1.20). Unauthenticated it must refuse; with an admin token the
    GET body is validated, a POST as text/plain must be 415 and one naming another app 400.
    NEVER a real reset: the wrong confirm is what keeps this check from deleting data."""
    u, adm = base_url(url), doc.get("admin") or {}
    if "reset" not in adm: return
    st, _, _ = fetch(u + adm["reset"])
    rep.check(st in (401, 403), "admin.reset refuses a stranger", f"HTTP {st} unauthenticated")
    if not token:
        rep.warn("admin.reset body not checked", "pass --token (an admin's hm-access token) to validate it")
        return
    auth = {"Authorization": "Bearer " + token}
    st, _, body = fetch(u + adm["reset"], auth)
    if not rep.check(st == 200, "admin.reset answers an admin", f"HTTP {st}"): return
    try: parsed = json.loads(body)
    except ValueError as e: rep.fail("admin.reset is JSON", str(e)); return
    errs = reset_errors(parsed)
    rep.check(not errs, "admin.reset GET matches spec.md §15", "; ".join(errs))
    plain = dict(auth); plain["Content-Type"] = "text/plain"
    wrong = {"scope": "all", "confirm": "not-" + str(doc.get("app")), "snapshot": "none"}
    st, _, _ = fetch(u + adm["reset"], plain, method="POST", data=wrong)
    rep.check(st == 415, "admin.reset POST without JSON content type refuses", f"HTTP {st}")
    st, _, _ = fetch(u + adm["reset"], {**auth, "Content-Type": "application/json"}, method="POST", data=wrong)
    rep.check(st == 400, "admin.reset refuses a confirm naming another app", f"HTTP {st}")

# spec.md §11 (1.8): routing. The shapes are checked here once, so HMC, contract-check, the
# mock and the vectors all reach the same verdict on the same body.
URI = re.compile(r"^hm://([a-z][a-z0-9]{1,23})/([a-z][a-z0-9_-]{0,31})/([A-Za-z0-9._-]{1,64})$")
ROUTING = ("ingest", "resolve", "search", "events", "classify", "file", "kinds")

def uri_errors(uri, at, app=None):
    m = URI.match(uri) if isinstance(uri, str) else None
    if not m: return [f"{at}: {uri!r} is not hm://<app>/<kind>/<id>"]
    if app and m.group(1) != app: return [f"{at}: {uri!r} names app {m.group(1)!r}, not {app!r}"]
    return []

def from_errors(f, at, app=None):
    if not isinstance(f, dict): return [f"{at}: expected an object"]
    errs = [f"{at}: unknown key(s) {sorted(set(f) - {'app', 'uri', 'label'})}"] if set(f) - {"app", "uri", "label"} else []
    if not isinstance(f.get("label"), str) or not f["label"].strip(): errs.append(f"{at}.label: expected a non-empty string")
    errs += uri_errors(f.get("uri"), f"{at}.uri", f.get("app"))
    if app and f.get("app") != app: errs.append(f"{at}.app: {f.get('app')!r}, expected {app!r}")
    return errs

def _keys(body, need, opt, at="$"):
    if not isinstance(body, dict): return [f"{at}: expected an object"]
    errs = [f"{at}: missing required {k!r}" for k in need if k not in body]
    extra = set(body) - set(need) - set(opt)
    return errs + ([f"{at}: unknown key(s) {sorted(extra)}"] if extra else [])

def ingest_errors(body, app=None):
    """201/200 body of ingest."""
    errs = _keys(body, ("from", "duplicate"), ("labelled",))
    if errs: return errs
    if not isinstance(body["duplicate"], bool): errs.append("$.duplicate: expected a boolean")
    if "labelled" in body and body["labelled"] is not True:
        errs.append("$.labelled: only true, and only when a label hint labelled the item (1.48)")
    return errs + from_errors(body["from"], "$.from", app)

def resolve_errors(body, app=None, kinds=None):
    """GET resolve body."""
    errs = _keys(body, ("uri", "label", "url", "kind"), ("thumb",))
    if errs: return errs
    errs += uri_errors(body["uri"], "$.uri", app)
    if "thumb" in body and (not isinstance(body["thumb"], str)
                            or validate(body["thumb"], {"$ref": "#/$defs/rel"}, json.loads(SCHEMA.read_text()))):
        errs.append("$.thumb: must be relative to the base path (1.47)")
    if not isinstance(body["label"], str) or not body["label"].strip(): errs.append("$.label: expected a non-empty string")
    if not isinstance(body["url"], str) or validate(body["url"], {"$ref": "#/$defs/rel"}, json.loads(SCHEMA.read_text())):
        errs.append("$.url: must be relative to the base path (no scheme, no leading /, no ../)")
    m = URI.match(body["uri"]) if isinstance(body["uri"], str) else None
    if m and body["kind"] != m.group(2): errs.append(f"$.kind: {body['kind']!r} is not the uri's kind")
    if kinds is not None and body["kind"] not in kinds: errs.append(f"$.kind: {body['kind']!r} not in entities")
    return errs

def search_errors(body, app=None):
    errs = _keys(body, ("rows", "partial"), ())
    if errs: return errs
    if not isinstance(body["partial"], bool): errs.append("$.partial: expected a boolean")
    if not isinstance(body["rows"], list): return errs + ["$.rows: expected an array"]
    for i, r in enumerate(body["rows"]):
        at = f"$.rows[{i}]"
        e = _keys(r, ("from",), ("snippet", "score"), at)
        if e: errs += e; continue
        errs += from_errors(r["from"], at + ".from", app)
        if "snippet" in r and not isinstance(r["snippet"], str): errs.append(f"{at}.snippet: expected a string")
        if "score" in r and not _is(r["score"], "number"): errs.append(f"{at}.score: expected a number")
    return errs

EVENT_TYPES, EVENT_VIA = ("added", "removed"), ("ui", "bot", "mail", "ingest")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
LABEL_WORD = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
KIND_WORD = LABEL_WORD   # 2.4: a kind is the same lowercase word as a label
APP_HANDLE = re.compile(r"^[a-z][a-z0-9]{1,23}$")

def events_errors(body, app=None):
    errs = _keys(body, ("events", "cursor"), ())
    if errs: return errs
    if not isinstance(body["cursor"], str) or not body["cursor"]: errs.append("$.cursor: expected a non-empty string")
    if not isinstance(body["events"], list): return errs + ["$.events: expected an array"]
    last, ids = None, set()
    for i, e in enumerate(body["events"]):
        at = f"$.events[{i}]"
        k = _keys(e, ("id", "at", "type", "sha256", "from", "person", "via"), ("kind",), at)
        if k: errs += k; continue
        if "kind" in e and (not isinstance(e["kind"], str) or not KIND_WORD.fullmatch(e["kind"])):
            errs.append(f"{at}.kind: expected a lowercase kind word (2.4)")
        if not isinstance(e["id"], str) or not e["id"]: errs.append(f"{at}.id: expected a non-empty string")
        elif e["id"] in ids: errs.append(f"{at}.id: {e['id']!r} repeated")
        else: ids.add(e["id"])
        if not _is(e["at"], "integer") or e["at"] < 0: errs.append(f"{at}.at: expected unix seconds")
        elif last is not None and e["at"] < last: errs.append(f"{at}: not oldest first")
        else: last = e["at"]
        if e["type"] not in EVENT_TYPES: errs.append(f"{at}.type: {e['type']!r} not one of {', '.join(EVENT_TYPES)}")
        if e["via"] not in EVENT_VIA: errs.append(f"{at}.via: {e['via']!r} not one of {', '.join(EVENT_VIA)}")
        if e["sha256"] is not None and (not isinstance(e["sha256"], str) or not SHA256.match(e["sha256"])):
            errs.append(f"{at}.sha256: expected lowercase hex sha256 or null")
        if not isinstance(e["person"], str) or not e["person"]: errs.append(f"{at}.person: expected a non-empty string")
        errs += from_errors(e["from"], at + ".from", app)
    return errs

CLASSIFY_MAX_BYTES = 2 * 1024 * 1024
CLASSIFY_MAX_RULES = 16
CLASSIFY_MAX_PAGE = 500
CLASSIFY_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
CLASSIFY_METHODS = ("zero-shot", "few-shot", "combined")
CLASSIFY_MAX_DIM = 4096


def _classify_number(value):
    if not _is(value, "number"): return False
    try: return math.isfinite(value)
    except OverflowError: return False


def _classify_size_errors(body):
    try:
        if len(json.dumps(body, ensure_ascii=False, allow_nan=False).encode()) > CLASSIFY_MAX_BYTES:
            return ["$: classify body exceeds 2 MiB"]
    except (TypeError, ValueError, OverflowError):
        return ["$: expected finite JSON data"]
    return []


def classify_basis_errors(basis, ids=None, model=None):
    """Source-issued scoring data, keyed by ruleset. No per-item vectors."""
    if not isinstance(basis, dict): return ["$.basis: expected an object"]
    errs = _classify_size_errors(basis)
    if not 1 <= len(basis) <= CLASSIFY_MAX_RULES:
        errs.append("$.basis: expected 1 to 16 rulesets")
    if ids is not None and set(basis) != set(ids):
        errs.append("$.basis: expected every requested ruleset")
    for rid, entry in basis.items():
        at = f"$.basis.{rid}"
        if not isinstance(rid, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", rid):
            errs.append(f"{at}: invalid ruleset id")
        k = _keys(entry, ("model", "method", "scales"), ("example_centroid", "other_centroid"), at)
        if k: errs += k; continue
        if not isinstance(entry["model"], str) or not entry["model"]:
            errs.append(f"{at}.model: expected the model id")
        if model is not None and entry["model"] != model:
            errs.append(f"{at}.model: differs from response model")
        method = entry["method"]
        if method not in CLASSIFY_METHODS: errs.append(f"{at}.method: unknown scoring method")
        dims = []
        for key in ("example_centroid", "other_centroid"):
            if method == "zero-shot":
                if key in entry: errs.append(f"{at}.{key}: zero-shot has no centroids")
                continue
            vec = entry.get(key)
            if (not isinstance(vec, list) or not 1 <= len(vec) <= CLASSIFY_MAX_DIM
                    or not all(_classify_number(v) for v in vec)):
                errs.append(f"{at}.{key}: expected 1 to 4096 finite components")
            else:
                dims.append(len(vec))
                if key == "example_centroid" and not any(vec):
                    errs.append(f"{at}.{key}: expected a nonzero centroid")
        if len(dims) == 2 and dims[0] != dims[1]: errs.append(f"{at}: centroid dimensions differ")
        scales = entry["scales"]
        expected = {"zero_shot", "few_shot"} if method == "combined" else set()
        if not isinstance(scales, dict) or set(scales) != expected:
            errs.append(f"{at}.scales: expected {sorted(expected)}")
        elif any(not _classify_number(v) or v <= 0 for v in scales.values()):
            errs.append(f"{at}.scales: expected positive finite scales")
    return errs


def classify_request_errors(body):
    errs = _keys(body, ("rulesets",), ("uri", "all", "limit", "after", "basis"))
    if errs: return errs
    errs += _classify_size_errors(body)
    if body.get("all") is True:
        if "uri" in body: errs.append("$: uri and all are mutually exclusive")
        limit = body.get("limit", 200)
        if not _is(limit, "integer") or not 1 <= limit <= CLASSIFY_MAX_PAGE:
            errs.append("$.limit: expected an integer from 1 to 500")
        after = body.get("after")
        if after is not None and (not isinstance(after, str) or not CLASSIFY_ID.fullmatch(after)):
            errs.append("$.after: expected the last item id or null")
    else:
        if "all" in body: errs.append("$.all: expected true, or omit it for a single item")
        if "limit" in body or "after" in body: errs.append("$: limit and after require all:true")
        errs += uri_errors(body.get("uri"), "$.uri")
    sets = body["rulesets"]
    if not isinstance(sets, list) or not 1 <= len(sets) <= CLASSIFY_MAX_RULES:
        return errs + ["$.rulesets: expected 1 to 16 rulesets"]
    seen = set()
    for i, r in enumerate(sets):
        at = f"$.rulesets[{i}]"
        k = _keys(r, ("id",), ("prompts", "examples"), at)
        if k: errs += k; continue
        rid = r["id"]
        if not isinstance(rid, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", rid):
            errs.append(f"{at}.id: expected a word")
        elif rid in seen: errs.append(f"{at}.id: repeated ruleset")
        else: seen.add(rid)
        p, x = r.get("prompts", []), r.get("examples", [])
        if not isinstance(p, list) or not all(isinstance(v, str) and v.strip() for v in p):
            errs.append(f"{at}.prompts: expected non-empty strings")
        if not isinstance(x, list): errs.append(f"{at}.examples: expected an array"); x = []
        for j, u in enumerate(x): errs += uri_errors(u, f"{at}.examples[{j}]")
        if not p and not x: errs.append(f"{at}: needs prompts or examples")
    if "basis" in body:
        errs += classify_basis_errors(body["basis"], seen)
        if not errs:
            for r in sets:
                if body["basis"][r["id"]]["method"] in ("zero-shot", "combined") and not r.get("prompts"):
                    errs.append(f"$.basis.{r['id']}: this method needs prompts")
    return errs


def _classify_scores_errors(scores, ids=None, at="$.scores"):
    if not isinstance(scores, dict): return [f"{at}: expected an object"]
    errs = [f"{at}.{k}: expected a finite number" for k, v in scores.items() if not _classify_number(v)]
    if ids is not None and set(scores) != set(ids): errs.append(f"{at}: expected scores for every requested rule")
    return errs


def classify_errors(body, ids=None):
    errs = _keys(body, ("scores", "model"), ("basis",))
    if errs: return errs
    if not isinstance(body["model"], str) or not body["model"]: errs.append("$.model: expected the model id")
    score_ids = ids if ids is not None else body["basis"].keys() if isinstance(body.get("basis"), dict) else None
    errs += _classify_scores_errors(body["scores"], score_ids)
    if "basis" in body:
        errs += classify_basis_errors(body["basis"], ids, model=body["model"])
    return errs


def classify_all_errors(body, ids=None, app=None, limit=None, after=None):
    errs = _keys(body, ("items", "model", "basis", "next", "total", "scored", "missing"), ())
    if errs: return errs
    if not isinstance(body["model"], str) or not body["model"]: errs.append("$.model: expected the model id")
    errs += classify_basis_errors(body["basis"], ids, model=body["model"])
    score_ids = ids if ids is not None else body["basis"].keys() if isinstance(body["basis"], dict) else None
    for key in ("total", "scored", "missing"):
        if not _is(body[key], "integer") or body[key] < 0: errs.append(f"$.{key}: expected a non-negative count")
    counts_ok = all(_is(body[k], "integer") and body[k] >= 0 for k in ("total", "scored", "missing"))
    if counts_ok and body["scored"] + body["missing"] != body["total"]:
        errs.append("$: scored + missing must equal total")
    if counts_ok and body["scored"] == 0:
        errs.append("$: no usable vectors requires HTTP 409 no_vectors")
    nxt = body["next"]
    if nxt is not None and (not isinstance(nxt, str) or not CLASSIFY_ID.fullmatch(nxt)):
        errs.append("$.next: expected the last item id or null")
    items = body["items"]
    if not isinstance(items, list): return errs + ["$.items: expected an array"]
    if len(items) > CLASSIFY_MAX_PAGE or (limit is not None and len(items) > limit):
        errs.append("$.items: exceeds the page limit")
    if counts_ok and len(items) > body["scored"]: errs.append("$.items: exceeds scored count")
    seen = set()
    previous = after
    for i, item in enumerate(items):
        at = f"$.items[{i}]"
        k = _keys(item, ("from", "sha256", "scores"), ("labels",), at)
        if k: errs += k; continue
        errs += from_errors(item["from"], at + ".from", app)
        labels = item.get("labels", [])
        if (not isinstance(labels, list) or len(set(map(str, labels))) != len(labels)
                or not all(isinstance(w, str) and LABEL_WORD.fullmatch(w) for w in labels)):
            errs.append(f"{at}.labels: distinct words from ingest.labels (1.49)")
        uri = item["from"].get("uri") if isinstance(item["from"], dict) else None
        if isinstance(uri, str):
            if uri in seen: errs.append(f"{at}.from.uri: repeated item")
            seen.add(uri)
            iid = uri.rsplit("/", 1)[-1]
            if previous is not None and (iid == previous or
                    (iid.isascii() and iid.isdigit() and previous.isascii() and previous.isdigit()
                     and int(iid) <= int(previous))):
                errs.append(f"{at}.from.uri: items must follow stable id order strictly after the last id")
            previous = iid
        if not isinstance(item["sha256"], str) or not SHA256.fullmatch(item["sha256"]):
            errs.append(f"{at}.sha256: expected lowercase hex sha256")
        errs += _classify_scores_errors(item["scores"], score_ids, at + ".scores")
    if nxt is not None:
        last = items[-1].get("from") if items and isinstance(items[-1], dict) else None
        uri = last.get("uri") if isinstance(last, dict) else None
        if not isinstance(uri, str) or nxt != uri.rsplit("/", 1)[-1]:
            errs.append("$.next: must be the last returned item id")
    return errs


def kinds_errors(body):
    """spec.md §11 `kinds` (2.4): the app's kinds, the apps it suggests and the apps the person linked."""
    errs = _keys(body, ("kinds",), ())
    if errs: return errs
    if not isinstance(body["kinds"], list): return ["$.kinds: expected an array"]
    seen = set()
    for i, k in enumerate(body["kinds"]):
        at = f"$.kinds[{i}]"
        e = _keys(k, ("kind", "suggest", "route"), (), at)
        if e: errs += e; continue
        if not isinstance(k["kind"], str) or not KIND_WORD.fullmatch(k["kind"]):
            errs.append(f"{at}.kind: expected a lowercase kind word")
        elif k["kind"] in seen: errs.append(f"{at}.kind: {k['kind']!r} repeated")
        else: seen.add(k["kind"])
        for key in ("suggest", "route"):
            apps = k[key]
            if not isinstance(apps, list) or not all(isinstance(a, str) and APP_HANDLE.fullmatch(a) for a in apps):
                errs.append(f"{at}.{key}: expected an array of app handles")
            elif len(set(apps)) != len(apps): errs.append(f"{at}.{key}: an app named twice")
    return errs


PERSON_STATES = ("proposed", "bound", "ignored")   # 2.8


def person_errors(p, at="$"):
    """spec.md §11 `people` (2.8): one Person, the answer of `PUT <people>/<id>` and an entry of the list."""
    errs = _keys(p, ("id", "name", "handle", "state", "count"), (), at)
    if errs: return errs
    if not isinstance(p["id"], str) or not CLASSIFY_ID.fullmatch(p["id"]): errs.append(f"{at}.id: expected [A-Za-z0-9._-]{{1,64}}")
    if not isinstance(p["name"], str) or not p["name"].strip(): errs.append(f"{at}.name: expected a non-empty string")
    if p["state"] not in PERSON_STATES: errs.append(f"{at}.state: expected one of {', '.join(PERSON_STATES)}")
    h = p["handle"]
    if h is not None and (not isinstance(h, str) or not CLASSIFY_ID.fullmatch(h)): errs.append(f"{at}.handle: expected a household handle or null")
    elif (p["state"] == "bound") != (h is not None): errs.append(f"{at}: handle is set exactly when state is bound")
    if type(p["count"]) is not int or p["count"] < 0: errs.append(f"{at}.count: expected an integer of 0 or more")
    return errs


def people_errors(body):
    """spec.md §11 `people` (2.8): the people an app found, each proposed, bound or ignored."""
    errs = _keys(body, ("label", "people"), ())
    if errs: return errs
    if not isinstance(body["label"], str) or not 1 <= len(body["label"]) <= 40: errs.append("$.label: expected a string of 1 to 40 characters")
    if not isinstance(body["people"], list): return errs + ["$.people: expected an array"]
    seen = set()
    for i, p in enumerate(body["people"]):
        at = f"$.people[{i}]"
        errs += person_errors(p, at)
        if isinstance(p, dict) and isinstance(p.get("id"), str):
            if p["id"] in seen: errs.append(f"{at}.id: {p['id']!r} repeated")
            seen.add(p["id"])
    return errs


KIND_STATES = ("trying", "live", "stopped")


def kind_states_errors(body):
    """spec.md §11 `kinds` (2.5): HMC's `POST <kinds>`, each kind rule of the source and its state."""
    errs = _keys(body, ("rules",), ())
    if errs: return errs
    if not isinstance(body["rules"], list): return ["$.rules: expected an array"]
    seen = set()
    for i, r in enumerate(body["rules"]):
        at = f"$.rules[{i}]"
        e = _keys(r, ("kind", "app", "state"), (), at)
        if e: errs += e; continue
        if not isinstance(r["kind"], str) or not KIND_WORD.fullmatch(r["kind"]):
            errs.append(f"{at}.kind: expected a lowercase kind word")
        if not isinstance(r["app"], str) or not APP_HANDLE.fullmatch(r["app"]):
            errs.append(f"{at}.app: expected an app handle")
        if r["state"] not in KIND_STATES:
            errs.append(f"{at}.state: expected one of {', '.join(KIND_STATES)}")
        pair = (r["kind"], r["app"]) if isinstance(r["kind"], str) and isinstance(r["app"], str) else None
        if pair in seen: errs.append(f"{at}: the same kind and app twice")
        seen.add(pair)
    return errs


NEWS_TYPE = "application/vnd.hm.news+json"   # 2.6, spec.md §11 "The news carrier"
NEWS_MAX = 64 * 1024

def news_errors(doc):
    """spec.md §11 `hm-news/1` (2.6): one routed news topic, headline to sources, never the article text."""
    if not isinstance(doc, dict): return ["$: expected an object"]
    errs = []
    if doc.get("schema") != "hm-news/1": errs.append("$.schema: expected hm-news/1")
    errs += uri_errors(doc.get("topic"), "$.topic")
    def text(k, hi, lo=1):
        v = doc.get(k)
        if not isinstance(v, str) or not lo <= len(v) <= hi: errs.append(f"$.{k}: expected a string of {lo} to {hi} characters")
    text("headline", 200); text("summary", 1200)
    if not isinstance(doc.get("language"), str) or not LANG.fullmatch(doc["language"]): errs.append("$.language: expected a language code")
    if doc.get("machine_written") not in (True, False): errs.append("$.machine_written: expected a boolean")
    if type(doc.get("published")) is not int or doc["published"] < 0: errs.append("$.published: expected unix seconds")
    if "kind" in doc and not (isinstance(doc["kind"], str) and KIND_WORD.fullmatch(doc["kind"])):
        errs.append("$.kind: expected a lowercase kind word")
    if doc.get("where") is not None and not (isinstance(doc["where"], str) and 1 <= len(doc["where"]) <= 100):
        errs.append("$.where: expected null or a string of at most 100 characters")
    for k, n, hi in (("facts", 6, 400), ("who", 5, 100)):
        v = doc.get(k, [])
        if not isinstance(v, list) or len(v) > n or any(not isinstance(x, str) or not 1 <= len(x) <= hi for x in v):
            errs.append(f"$.{k}: expected at most {n} strings of at most {hi} characters")
    src = doc.get("sources")
    if not isinstance(src, list) or not 1 <= len(src) <= 20:
        return errs + ["$.sources: expected 1 to 20 sources"]
    for i, x in enumerate(src):
        at = f"$.sources[{i}]"
        e = _keys(x, ("title", "url", "feed"), (), at)
        if e: errs += e; continue
        if not isinstance(x["url"], str) or not re.fullmatch(r"https?://[^\s]{1,2000}", x["url"]):
            errs.append(f"{at}.url: expected an http(s) address")
        for k in ("title", "feed"):
            if not isinstance(x[k], str) or len(x[k]) > 200: errs.append(f"{at}.{k}: expected a string of at most 200 characters")
    return errs

def kind_items_errors(body, app=None, limit=None):
    """spec.md §11 `kinds` (2.4): one page of the items now of a kind, paged as classify `all`."""
    errs = _keys(body, ("items", "next"), ())
    if errs: return errs
    nxt = body["next"]
    if nxt is not None and (not isinstance(nxt, str) or not CLASSIFY_ID.fullmatch(nxt)):
        errs.append("$.next: expected the last item id or null")
    items = body["items"]
    if not isinstance(items, list): return errs + ["$.items: expected an array"]
    if len(items) > CLASSIFY_MAX_PAGE or (limit is not None and len(items) > limit):
        errs.append("$.items: exceeds the page limit")
    seen = set()
    for i, item in enumerate(items):
        at = f"$.items[{i}]"
        k = _keys(item, ("from", "sha256"), (), at)
        if k: errs += k; continue
        errs += from_errors(item["from"], at + ".from", app)
        uri = item["from"].get("uri") if isinstance(item["from"], dict) else None
        if isinstance(uri, str):
            if uri in seen: errs.append(f"{at}.from.uri: repeated item")
            seen.add(uri)
        if not isinstance(item["sha256"], str) or not SHA256.fullmatch(item["sha256"]):
            errs.append(f"{at}.sha256: expected lowercase hex sha256")
    if nxt is not None:
        last = items[-1].get("from") if items and isinstance(items[-1], dict) else None
        uri = last.get("uri") if isinstance(last, dict) else None
        if not isinstance(uri, str) or nxt != uri.rsplit("/", 1)[-1]:
            errs.append("$.next: must be the last returned item id")
    return errs


def classify_no_vectors_errors(body):
    errs = _keys(body, ("error", "code", "model", "total", "scored", "missing"), ())
    if errs: return errs
    if not isinstance(body["error"], str) or not body["error"].strip(): errs.append("$.error: expected a reason")
    if body["code"] != "no_vectors": errs.append("$.code: expected no_vectors")
    if not isinstance(body["model"], str) or not body["model"]: errs.append("$.model: expected the model id")
    for key in ("total", "scored", "missing"):
        if not _is(body[key], "integer") or body[key] < 0: errs.append(f"$.{key}: expected a non-negative count")
    if body["scored"] != 0 or body["missing"] != body["total"]:
        errs.append("$: no_vectors requires scored 0 and missing equal to total")
    return errs


# spec.md §4 Home (1.52): the person's launcher order and default app, kept by HMC.
HOME_KEYS_MAX = 500
HOME_KEY_BYTES = 128

def home_order_errors(order):
    """`order` of PUT home or of GET apps `home`: distinct non-empty keys, bounded."""
    if not isinstance(order, list): return ["$.order: expected an array"]
    errs = [f"$.order: {len(order)} keys, at most {HOME_KEYS_MAX}"] if len(order) > HOME_KEYS_MAX else []
    for i, k in enumerate(order):
        if not isinstance(k, str) or not k or len(k.encode()) > HOME_KEY_BYTES:
            errs.append(f"$.order[{i}]: {k!r} is not a key of 1 to {HOME_KEY_BYTES} bytes")
    if len(set(k for k in order if isinstance(k, str))) != len(order): errs.append("$.order: a key appears twice")
    return errs

def home_errors(apps_body):
    """GET apps body (1.52): `home` agrees with the rows, which come in its order."""
    home, rows = apps_body.get("home"), apps_body.get("apps")
    errs = _keys(home, ("order", "default"), ()) if isinstance(home, dict) else ["$.home: expected an object"]
    if errs or not isinstance(rows, list): return errs or ["$.apps: expected an array"]
    errs = home_order_errors(home["order"])
    names = [r.get("app") for r in rows]
    placed = [n for n in names if n in home["order"]]
    if placed != [k for k in home["order"] if k in names]: errs.append("$.apps: not in home.order")
    if placed != names[:len(placed)]: errs.append("$.apps: an unplaced app comes before a placed one")
    if names[len(placed):] != sorted(names[len(placed):]): errs.append("$.apps: unplaced apps are not by app")
    marked = [r.get("app") for r in rows if r.get("default") is True]
    if any(not isinstance(r.get("default"), bool) for r in rows): errs.append("$.apps[].default: expected a boolean")
    if marked != ([home["default"]] if home["default"] is not None else []):
        errs.append("$.apps: default rows disagree with home.default")
    return errs


# spec.md §11 badge and §4 Badges (1.51). An id is the app's own; HMC counts each once.
BADGE_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
BADGE_MAX = 5000
BADGE_STATES = ("ok", "stale", "failed")

def badge_errors(body, app=None):
    """GET <badge> body: {items: [id]}, distinct ids, at most BADGE_MAX."""
    errs = _keys(body, ("items",), ())
    if errs: return errs
    items = body["items"]
    if not isinstance(items, list): return ["$.items: expected an array"]
    if len(items) > BADGE_MAX: errs.append(f"$.items: {len(items)} ids, at most {BADGE_MAX}")
    for i, x in enumerate(items):
        if not isinstance(x, str) or not BADGE_ID.match(x): errs.append(f"$.items[{i}]: {x!r} is not an id [A-Za-z0-9._:-]{{1,128}}")
    if len(set(x for x in items if isinstance(x, str))) != len(items): errs.append("$.items: an id appears twice")
    return errs

# spec.md §11 attention (2.14): what waits on the household's admin in the app's own menu.
ATTENTION_MAX = 100
ATTENTION_TEXT = 200

def attention_errors(body, nodes=None):
    """GET <attention> body: {items: [{id, text, node}]}; `nodes`, the app's menu node ids, when known."""
    errs = _keys(body, ("items",), ())
    if errs: return errs
    items = body["items"]
    if not isinstance(items, list): return ["$.items: expected an array"]
    if len(items) > ATTENTION_MAX: errs.append(f"$.items: {len(items)} items, at most {ATTENTION_MAX}")
    seen = set()
    for i, x in enumerate(items):
        at = f"$.items[{i}]"
        e = _keys(x, ("id", "text", "node"), (), at)
        if e: errs += e; continue
        if not isinstance(x["id"], str) or not BADGE_ID.match(x["id"]): errs.append(f"{at}.id: {x['id']!r} is not an id [A-Za-z0-9._:-]{{1,128}}")
        elif x["id"] in seen: errs.append(f"{at}.id: {x['id']!r} appears twice")
        else: seen.add(x["id"])
        if not isinstance(x["text"], str) or not x["text"].strip() or len(x["text"]) > ATTENTION_TEXT:
            errs.append(f"{at}.text: one sentence of 1 to {ATTENTION_TEXT} characters")
        if not isinstance(x["node"], str) or not x["node"]: errs.append(f"{at}.node: a menu node id")
        elif nodes is not None and x["node"] not in nodes: errs.append(f"{at}.node: {x['node']!r} is not a node of the app's menu")
    return errs

def badges_errors(body):
    """HMC's GET badges body, and its arithmetic: what a client may rely on without redoing it."""
    errs = _keys(body, ("as_of", "complete", "total", "hmc", "apps"), ())
    if errs: return errs
    count = lambda v: _is(v, "integer") and v >= 0
    if not isinstance(body["complete"], bool): errs.append("$.complete: expected a boolean")
    if not count(body["total"]): errs.append("$.total: expected a non-negative count")
    h = body["hmc"]
    e = _keys(h, ("attention",), (), "$.hmc")
    if e: return errs + e
    if not count(h["attention"]): errs.append("$.hmc.attention: expected a non-negative count")
    if not isinstance(body["apps"], list): return errs + ["$.apps: expected an array"]
    seen, total, ok = set(), h["attention"] if count(h["attention"]) else 0, True
    for i, r in enumerate(body["apps"]):
        at = f"$.apps[{i}]"
        e = _keys(r, ("app", "state", "count", "attention", "incoming", "as_of"), (), at)
        if e: errs += e; continue
        if r["app"] in seen: errs.append(f"{at}.app: {r['app']!r} has two rows")
        seen.add(r["app"])
        if r["state"] not in BADGE_STATES: errs.append(f"{at}.state: {r['state']!r} not one of {BADGE_STATES}"); continue
        ok = ok and r["state"] == "ok"
        if not count(r["attention"]) or not count(r["count"]): errs.append(f"{at}: attention and count are counts"); continue
        if r["state"] == "failed":
            if r["incoming"] is not None or r["as_of"] is not None: errs.append(f"{at}: a failed row has incoming and as_of null")
            if r["count"] != r["attention"]: errs.append(f"{at}.count: a failed row counts its attention alone")
        else:
            if not count(r["incoming"]): errs.append(f"{at}.incoming: expected a count"); continue
            if not isinstance(r["as_of"], str): errs.append(f"{at}.as_of: expected a time")
            if r["count"] != r["attention"] + r["incoming"]: errs.append(f"{at}.count: not attention + incoming")
        total += r["count"]
    if not errs and body["total"] != total: errs.append(f"$.total: {body['total']}, the rows and hmc add up to {total}")
    if not errs and body["complete"] != ok: errs.append("$.complete: true exactly when every row is ok")
    return errs

def badge(url, doc, rep, token=None):
    """spec.md §11 badge (1.51): refuses a stranger, answers the person, and a read changes nothing."""
    if "badge" not in doc: return
    u = base_url(url) + doc["badge"]
    st, _, _ = fetch(u)
    rep.check(st == 401, "badge refuses a stranger", f"HTTP {st} unauthenticated")
    if not token:
        rep.warn("badge body not checked", "pass --token (a person's hm-access token) to validate it"); return
    auth, bodies = {"Authorization": "Bearer " + token}, []
    for _ in range(2):
        st, _, body = fetch(u, auth)
        if not rep.check(st == 200, "badge answers the person", f"HTTP {st}"): return
        b = _json(rep, "badge", body)
        if b is None: return
        e = badge_errors(b)
        if not rep.check(not e, "badge body matches spec.md §11", "; ".join(e)): return
        bodies.append(sorted(b["items"]))
    rep.check(bodies[0] == bodies[1], "reading the badge changes nothing", "a second read answered other items")



# spec.md §11 widgets and wallpaper, §4 Widgets (2.22). A card is drawn from its template alone.
TEMPLATES = ("stat", "list", "image", "progress", "status")
SENSITIVITY = ("room", "personal", "private")
LEVELS = ("ok", "warn", "bad")
ROLES = ("agenda", "trip", "photo", "news")            # 2.29: what a card is for
PLACE_KINDS = ("stay", "see", "eat", "transport")
PLACES_MAX = 30
CARDS_MAX, ROWS_MAX, TREND_MAX, STATUS_ITEMS_MAX = 20, 5, 30, 6
SOURCES_MAX, IMAGES_MAX = 20, 200
REL = re.compile(r"^(?!/)(?!.*://)[^\s]{1,512}$")

def _text(v, n, at, errs, opt=False):
    if v is None and opt: return
    if not isinstance(v, str) or not v.strip() or len(v) > n: errs.append(f"{at}: a text of 1 to {n} characters")

def _title(v, at, errs, n=40):
    if not isinstance(v, dict) or "en" not in v: errs.append(f"{at}: a text per language, en always"); return
    for k, t in v.items(): _text(t, n, f"{at}.{k}", errs)

def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)

def _rel(v, at, errs):
    if not isinstance(v, str) or not REL.match(v): errs.append(f"{at}: a rel path")

def _uri(v, at, errs):
    if not isinstance(v, str) or not v.startswith("hm://"): errs.append(f"{at}: an hm:// uri")

DATA = {"stat": (("value",), ("unit", "delta", "trend", "note")), "list": (("rows",), ()),
        "image": (("image",), ("caption",)), "progress": (("value", "max"), ("label",)),
        "status": (("level", "text"), ("items",))}

def data_errors(t, d, at):
    errs = _keys(d, *DATA[t], at=at)
    if errs: return errs
    if t == "stat":
        _text(d["value"], 24, f"{at}.value", errs)
        for k, n in (("unit", 12), ("delta", 12), ("note", 80)): _text(d.get(k), n, f"{at}.{k}", errs, True)
        if "trend" in d and not (isinstance(d["trend"], list) and len(d["trend"]) <= TREND_MAX and all(map(_num, d["trend"]))):
            errs.append(f"{at}.trend: at most {TREND_MAX} numbers")
    elif t == "list":
        rows = d["rows"]
        if not isinstance(rows, list) or len(rows) > ROWS_MAX: return [f"{at}.rows: at most {ROWS_MAX} rows"]
        for i, r in enumerate(rows):
            a = f"{at}.rows[{i}]"; e = _keys(r, ("text",), ("sub", "at", "uri"), at=a)
            if e: errs += e; continue
            _text(r["text"], 80, a + ".text", errs); _text(r.get("sub"), 80, a + ".sub", errs, True)
            if "at" in r and not (isinstance(r["at"], str) and DATETIME.match(r["at"])): errs.append(a + ".at: RFC 3339")
            if "uri" in r: _uri(r["uri"], a + ".uri", errs)
    elif t == "image":
        _rel(d["image"], f"{at}.image", errs); _text(d.get("caption"), 80, f"{at}.caption", errs, True)
    elif t == "progress":
        if not (_num(d["value"]) and _num(d["max"]) and d["max"] > 0): errs.append(f"{at}: value and max numbers, max above 0")
        _text(d.get("label"), 40, f"{at}.label", errs, True)
    else:
        if d["level"] not in LEVELS: errs.append(f"{at}.level: one of {LEVELS}")
        _text(d["text"], 80, f"{at}.text", errs)
        items = d.get("items", [])
        if not isinstance(items, list) or len(items) > STATUS_ITEMS_MAX: errs.append(f"{at}.items: at most {STATUS_ITEMS_MAX}")
        else:
            for i, it in enumerate(items):
                a = f"{at}.items[{i}]"; e = _keys(it, ("text", "level"), (), at=a)
                if e: errs += e; continue
                _text(it["text"], 80, a + ".text", errs)
                if it["level"] not in LEVELS: errs.append(f"{a}.level: one of {LEVELS}")
    return errs

def place_errors(v, at):
    """A trip card's `places` (2.29)."""
    if not isinstance(v, list) or len(v) > PLACES_MAX: return [f"{at}: at most {PLACES_MAX} places"]
    errs = []
    for i, p in enumerate(v):
        a = f"{at}[{i}]"; e = _keys(p, ("name", "kind", "lat", "lon"), ("uri",), at=a)
        if e: errs += e; continue
        _text(p["name"], 80, a + ".name", errs)
        if p["kind"] not in PLACE_KINDS: errs.append(f"{a}.kind: one of {PLACE_KINDS}")
        for k, n in (("lat", 90), ("lon", 180)):
            if not (_num(p[k]) and -n <= p[k] <= n): errs.append(f"{a}.{k}: a number in -{n}..{n}")
        if "uri" in p: _uri(p["uri"], a + ".uri", errs)
    return errs

def card_errors(c, at, feed=False):
    opt = ("uri", "role", "starts", "places") + (("app", "masked") if feed else ())
    errs = _keys(c, ("id", "title", "template", "data", "sensitivity", "refresh"), opt, at=at)
    if errs: return errs
    if not isinstance(c["id"], str) or not BADGE_ID.match(c["id"]): errs.append(f"{at}.id: [A-Za-z0-9._:-]{{1,128}}")
    _title(c["title"], f"{at}.title", errs)
    if c["sensitivity"] not in SENSITIVITY: errs.append(f"{at}.sensitivity: one of {SENSITIVITY}")
    if not (isinstance(c["refresh"], int) and not isinstance(c["refresh"], bool) and 900 <= c["refresh"] <= 86400):
        errs.append(f"{at}.refresh: seconds, 900 to 86400")
    if "uri" in c: _uri(c["uri"], at + ".uri", errs)
    if c["template"] not in TEMPLATES: return errs + [f"{at}.template: one of {TEMPLATES}"]
    if "role" in c and c["role"] not in ROLES: errs.append(f"{at}.role: one of {ROLES}")
    if feed and c.get("masked"):
        if c["data"] != {}: errs.append(f"{at}.data: {{}} on a masked card")
        errs += [f"{at}.{k}: not on a masked card" for k in ("starts", "places") if k in c]
        return errs
    if "starts" in c:
        if c["template"] != "stat": errs.append(f"{at}.starts: on a stat only")
        if not (isinstance(c["starts"], str) and DATETIME.match(c["starts"])): errs.append(f"{at}.starts: RFC 3339")
    if "places" in c:
        if c.get("role") != "trip": errs.append(f"{at}.places: on role trip only")
        errs += place_errors(c["places"], at + ".places")
    return errs + data_errors(c["template"], c["data"], at + ".data")

def widgets_errors(body, app=None):
    """GET <widgets> body: {cards: [Card]}, distinct ids, at most CARDS_MAX."""
    errs = _keys(body, ("cards",), ())
    if errs: return errs
    cards = body["cards"]
    if not isinstance(cards, list) or len(cards) > CARDS_MAX: return [f"$.cards: at most {CARDS_MAX}"]
    for i, c in enumerate(cards): errs += card_errors(c, f"$.cards[{i}]")
    ids = [c.get("id") for c in cards if isinstance(c, dict)]
    if len(set(map(str, ids))) != len(ids): errs.append("$.cards: ids are distinct")
    return errs

def widgets_feed_errors(body):
    """HMC's GET widgets body (§4 Widgets): every card valid, masked ones empty, room means room only."""
    errs = _keys(body, ("as_of", "surface", "cards", "apps"), ())
    if errs: return errs
    if body["surface"] not in ("home", "lock", "room"): errs.append("$.surface: home, lock or room")
    for i, c in enumerate(body["cards"]):
        errs += card_errors(c, f"$.cards[{i}]", feed=True)
        if not isinstance(c, dict): continue
        if body["surface"] == "room" and c.get("sensitivity") != "room": errs.append(f"$.cards[{i}]: only room cards on room")
        if body["surface"] == "lock" and c.get("sensitivity") == "private" and not c.get("masked"):
            errs.append(f"$.cards[{i}]: a private card is masked on lock")
        if body["surface"] == "home" and c.get("masked"): errs.append(f"$.cards[{i}]: nothing is masked on home")
    for i, a in enumerate(body["apps"]):
        e = _keys(a, ("app", "state", "as_of"), (), at=f"$.apps[{i}]")
        errs += e or ([] if a["state"] in BADGE_STATES else [f"$.apps[{i}].state: one of {BADGE_STATES}"])
    return errs

def wallpaper_sources_errors(body, app=None):
    """GET <wallpaper> body: {sources: [{id, title}]}."""
    errs = _keys(body, ("sources",), ())
    if errs: return errs
    src = body["sources"]
    if not isinstance(src, list) or len(src) > SOURCES_MAX: return [f"$.sources: at most {SOURCES_MAX}"]
    for i, x in enumerate(src):
        a = f"$.sources[{i}]"; e = _keys(x, ("id", "title"), (), at=a)
        if e: errs += e; continue
        if not isinstance(x["id"], str) or not BADGE_ID.match(x["id"]): errs.append(a + ".id: [A-Za-z0-9._:-]{1,128}")
        _title(x["title"], a + ".title", errs)
    return errs

def wallpaper_images_errors(body, app=None):
    """GET <wallpaper>?source= body: {images: [{id, image, uri?}]}."""
    errs = _keys(body, ("images",), ())
    if errs: return errs
    im = body["images"]
    if not isinstance(im, list) or len(im) > IMAGES_MAX: return [f"$.images: at most {IMAGES_MAX}"]
    for i, x in enumerate(im):
        a = f"$.images[{i}]"; e = _keys(x, ("id", "image"), ("uri",), at=a)
        if e: errs += e; continue
        if not isinstance(x["id"], str) or not BADGE_ID.match(x["id"]): errs.append(a + ".id: [A-Za-z0-9._:-]{1,128}")
        _rel(x["image"], a + ".image", errs)
        if "uri" in x: _uri(x["uri"], a + ".uri", errs)
    return errs

# spec.md §11 readings (2.32): documents an outside agent reads in place of the app's model.
READINGS_MAX = 200

def readings_errors(body):
    """GET <readings> body: {hold, waiting, items: [{id, name, mime, state, hint?, taken?}]}."""
    errs = _keys(body, ("hold", "waiting", "items"), ())
    if errs: return errs
    if not isinstance(body["hold"], bool): errs.append("$.hold: expected a boolean")
    n = body["waiting"]
    if isinstance(n, bool) or not isinstance(n, int) or n < 0: errs.append("$.waiting: a non-negative count")
    items = body["items"]
    if not isinstance(items, list): return errs + ["$.items: expected an array"]
    if len(items) > READINGS_MAX: errs.append(f"$.items: {len(items)} items, at most {READINGS_MAX}")
    seen = set()
    for i, x in enumerate(items):
        at = f"$.items[{i}]"
        e = _keys(x, ("id", "name", "mime", "state"), ("hint", "taken"), at)
        if e: errs += e; continue
        if not isinstance(x["id"], str) or not BADGE_ID.match(x["id"]): errs.append(f"{at}.id: {x['id']!r} is not an id [A-Za-z0-9._:-]{{1,128}}")
        elif x["id"] in seen: errs.append(f"{at}.id: {x['id']!r} appears twice")
        else: seen.add(x["id"])
        if x["state"] not in ("waiting", "failed"): errs.append(f"{at}.state: waiting or failed")
        for k in ("name", "mime"):
            if not isinstance(x[k], str) or not x[k]: errs.append(f"{at}.{k}: expected text")
        if x.get("hint") is not None and not isinstance(x["hint"], str): errs.append(f"{at}.hint: expected text")
        if not isinstance(x.get("taken", False), bool): errs.append(f"{at}.taken: expected a boolean")
    return errs

def hand_errors(body):
    """POST <readings>/hand body (2.33): {id, name, state, duplicate, lease?, until?}."""
    errs = _keys(body, ("id", "name", "state", "duplicate"), ("lease", "until"))
    if errs: return errs
    if not isinstance(body["id"], str) or not BADGE_ID.match(body["id"]): errs.append("$.id: not an id [A-Za-z0-9._:-]{1,128}")
    for k in ("name", "state"):
        if not isinstance(body[k], str) or not body[k]: errs.append(f"$.{k}: expected text")
    if not isinstance(body["duplicate"], bool): errs.append("$.duplicate: expected a boolean")
    if ("lease" in body) != ("until" in body): errs.append("$: lease and until come together")
    if "lease" in body and (not isinstance(body["lease"], str) or not body["lease"]): errs.append("$.lease: expected text")
    if "until" in body and (isinstance(body["until"], bool) or not isinstance(body["until"], int)): errs.append("$.until: unix seconds")
    return errs

def readings(url, doc, rep, token=None):
    """spec.md §11 readings (2.32): refuses a stranger and a person. A person's token is what this
    tool holds, and it must not open documents the governor alone hands out."""
    if "readings" not in doc: return
    u = base_url(url) + doc["readings"]
    for path in ("", "/instructions"):
        st, _, _ = fetch(u + path)
        rep.check(st == 401, f"readings{path} refuses a stranger", f"HTTP {st} unauthenticated")
        if token:
            st, _, _ = fetch(u + path, {"Authorization": "Bearer " + token})
            rep.check(st == 403, f"readings{path} refuses a person", f"HTTP {st}")

def widgets(url, doc, rep, token=None):
    """spec.md §11 widgets (2.22): refuses a stranger, answers the person, a read changes nothing."""
    if "widgets" not in doc: return
    u = base_url(url) + doc["widgets"]
    st, _, _ = fetch(u)
    rep.check(st == 401, "widgets refuses a stranger", f"HTTP {st} unauthenticated")
    if not token:
        rep.warn("widgets body not checked", "pass --token (a person's hm-access token) to validate it"); return
    st, _, body = fetch(u, {"Authorization": "Bearer " + token})
    if not rep.check(st == 200, "widgets answers the person", f"HTTP {st}"): return
    b = _json(rep, "widgets", body)
    if b is None: return
    e = widgets_errors(b)
    rep.check(not e, "widgets body matches spec.md §11", "; ".join(e))

def wallpaper(url, doc, rep, token=None):
    """spec.md §11 wallpaper (2.22): sources, each source's images, and an image answers."""
    if "wallpaper" not in doc: return
    u = base_url(url) + doc["wallpaper"]
    st, _, _ = fetch(u)
    rep.check(st == 401, "wallpaper refuses a stranger", f"HTTP {st} unauthenticated")
    if not token:
        rep.warn("wallpaper body not checked", "pass --token (a person's hm-access token) to validate it"); return
    auth = {"Authorization": "Bearer " + token}
    st, _, body = fetch(u, auth)
    if not rep.check(st == 200, "wallpaper answers the person", f"HTTP {st}"): return
    b = _json(rep, "wallpaper", body)
    if b is None: return
    e = wallpaper_sources_errors(b)
    if not rep.check(not e, "wallpaper sources match spec.md §11", "; ".join(e)) or not b["sources"]: return
    src = b["sources"][0]["id"]
    st, _, body = fetch(u + ("&" if "?" in u else "?") + "source=" + urllib.parse.quote(src), auth)
    if not rep.check(st == 200, "a wallpaper source answers", f"HTTP {st}"): return
    b = _json(rep, "wallpaper images", body)
    if b is None: return
    e = wallpaper_images_errors(b)
    if not rep.check(not e, "wallpaper images match spec.md §11", "; ".join(e)) or not b["images"]: return
    st, h, _ = fetch(base_url(url) + b["images"][0]["image"] + "?w=320&h=180", auth)
    ct = (h or {}).get("content-type", "") if isinstance(h, dict) else ""
    rep.check(st == 200, "a wallpaper image answers at a size", f"HTTP {st} {ct}")

def app_menu(url, doc, rep, token=None, gov=None):
    """spec.md §4 Menu, an app's own nodes (1.71): the menu and every read it names answer the
    governor only, the body is hm-menu/1 with the app's ids and paths, and each read answers its
    kind's shape. Read-only: no form, create or action is ever sent."""
    if "menu" not in doc: return
    u = base_url(url)
    st, _, _ = fetch(u + doc["menu"])
    rep.check(st == 401, "menu refuses a stranger", f"HTTP {st} unauthenticated")
    if token:
        st, _, _ = fetch(u + doc["menu"], {"Authorization": "Bearer " + token})
        rep.check(st == 403, "menu refuses a person's token", f"HTTP {st}: it is the governor's route")
    if not gov:
        rep.warn("menu body not checked", "pass --gov-token (the governor's token) to validate it"); return
    g = {"Authorization": "Bearer " + gov, "X-HM-Actor": "contract-check"}
    def get(path, what):
        st, _, body = fetch(u + path, g)
        if not rep.check(st == 200, f"{what} answers the governor", f"HTTP {st}"): return None
        return _json(rep, what, body)
    b = get(doc["menu"], "menu")
    if b is None: return
    e = app_menu_errors(b)
    if not rep.check(not e, "menu body matches spec.md §4 Menu (1.71)", "; ".join(e)): return
    shapes = {"facts": lambda r: None if isinstance(r.get("values"), dict) else "expected {values}",
              "form": lambda r: None if isinstance(r.get("values"), dict) else "expected {values}",
              "log": lambda r: None if isinstance(r.get("lines"), list) else "expected {lines}",
              "series": lambda r: "; ".join(series_errors(r)) or None}
    def walk(nodes, parent):
        for n in nodes:
            if n["kind"] == "group" and "load" in n:
                c = get(n["load"], f"menu {n['id']} load")
                if c is None: continue
                e = app_menu_errors(c) + [f"{x['id']!r} is not under {n['id']!r}" for x in c.get("children", [])
                                          if isinstance(x, dict) and not str(x.get("id")).startswith(n["id"] + "/")]
                if rep.check(not e, f"menu {n['id']} load matches spec.md §4 Menu", "; ".join(e)): walk(c["children"], n["id"])
            walk(n.get("children", []), n["id"])
            if n["kind"] == "resource":
                r = get(n["list"], f"menu {n['id']} list")
                if r is not None:
                    ok = isinstance(r.get("items"), list) and all(isinstance(i, dict) and {"id", "title"} <= set(i) for i in r["items"])
                    rep.check(ok, f"menu {n['id']} list is {{items: [{{id, title, facts}}]}}", "expected {items}")
            elif "read" in n and n["kind"] in shapes:
                r = get(n["read"], f"menu {n['id']} read")
                if r is not None:
                    e = shapes[n["kind"]](r)
                    rep.check(not e, f"menu {n['id']} read matches its kind", e or "")
    walk(b["children"], None)


PAYLOADS = {"ingest": ingest_errors, "badge": badge_errors, "badges": badges_errors,
            "widgets": widgets_errors, "readings": readings_errors, "readings.hand": hand_errors, "widgets.feed": widgets_feed_errors,
            "wallpaper.sources": wallpaper_sources_errors, "wallpaper.images": wallpaper_images_errors, "resolve": resolve_errors, "search": search_errors,
            "events": events_errors, "classify.request": classify_request_errors, "classify": classify_errors,
            "classify.all": classify_all_errors, "classify.no_vectors": classify_no_vectors_errors,
            "kinds": kinds_errors, "kinds.items": kind_items_errors,
            "people": people_errors, "person": person_errors}

FILENAME = re.compile(r'filename="([ !#-\[\]-~]{1,255})"')   # printable ASCII, no quote and no backslash

def file_errors(status, headers, body, event_sha=None):
    """spec.md §11 `file` (1.63): the 200 answer, checked against the digest the event named."""
    errs = []
    if status != 200: return [f"HTTP {status}, want 200"]
    sha = (headers.get("X-HM-Sha256") or "")
    if not re.fullmatch(r"[0-9a-f]{64}", sha): errs.append("X-HM-Sha256 is not lowercase hex of 64 digits")
    elif sha != hashlib.sha256(body).hexdigest(): errs.append("X-HM-Sha256 is not the digest of the body")
    elif event_sha and sha != event_sha: errs.append("X-HM-Sha256 differs from the sha256 of the item's event")
    if not (headers.get("Content-Type") or "").strip(): errs.append("no Content-Type")
    cd = headers.get("Content-Disposition") or ""
    if not cd.startswith("attachment") or not FILENAME.search(cd): errs.append("Content-Disposition lacks an ASCII filename")
    return errs

def routing_doc_errors(doc):
    """Rules the schema subset cannot say (spec.md §11)."""
    errs = []
    if any(k in doc for k in ROUTING) and not doc.get("entities"):
        errs.append("routing routes need entities: a uri's kind is one of them")
    if "classify" in doc and not {"embed.image", "embed.text"} & set((doc.get("ai") or {}).get("purposes", [])):
        errs.append("classify needs ai.purposes embed.image or embed.text (1.62)")
    if "file" in doc and "classify" not in doc:
        # the bytes exist to copy what a ruleset chose; without classify nothing is ever chosen (1.63)
        errs.append("file needs classify: it serves the bytes of an item a ruleset copies (1.63)")
    if "kinds" in doc and ("classify" not in doc or "file" not in doc):
        # a kind rule copies without scoring, and the copy needs the original bytes (2.4)
        errs.append("kinds needs classify and file: a kind rule copies the item's original bytes (2.4)")
    into = (doc.get("ingest") or {}).get("into") or []
    if set(into) - set(doc.get("entities") or []):
        errs.append("ingest.into names a kind not in entities (1.26)")
    if len(set(into)) != len(into):
        errs.append("ingest.into names a kind twice")
    if (doc.get("ingest") or {}).get("into_only") and not into:
        errs.append("ingest.into_only without into: no upload could ever reach the app (1.31)")
    scan = (doc.get("ingest") or {}).get("scan")
    if scan is not None:
        # the phone sends one PDF of the scanned pages, and a scan has no item to file into (1.64)
        if not {"application/pdf", "application/*"} & set((doc.get("ingest") or {}).get("accepts") or []):
            errs.append("ingest.scan needs accepts application/pdf: the phone sends one PDF (1.64)")
        if (doc.get("ingest") or {}).get("into_only"):
            errs.append("ingest.scan beside into_only: a scan has no item to file into (1.64)")
        if isinstance(scan, dict) and "hint" in scan and scan["hint"] not in ((doc.get("ingest") or {}).get("hints") or []):
            errs.append("ingest.scan.hint is not one of hints: the phone sends it as the hint (1.64)")
    labels = (doc.get("ingest") or {}).get("labels") or []
    if set(labels) - set((doc.get("ingest") or {}).get("hints") or []):
        errs.append("ingest.labels names a word not in hints: HMC sends a label as a hint (1.48)")
    return errs

def _json(rep, what, body):
    try: return json.loads(body)
    except ValueError as e: rep.fail(f"{what} is JSON", str(e)); return None

def people(url, doc, rep, token=None, gov=None):
    """spec.md §11 `people` (2.8). Read-only: the one write it sends names an id no app holds."""
    if "people" not in doc: return
    u, auth = base_url(url) + doc["people"], {"Authorization": "Bearer " + token} if token else {}
    if token:
        st, _, _ = fetch(u, auth)
        rep.check(st == 403, "people refuses a person's token", f"HTTP {st}: it is the governor's route")
    if not gov:
        rep.warn("people body not checked", "pass --gov-token (the governor's token) to validate it")
        return
    gauth = {"Authorization": "Bearer " + gov}
    st, _, body = fetch(u, gauth)
    if rep.check(st == 200, "people answers the governor", f"HTTP {st}"):
        b = _json(rep, "people", body)
        e = people_errors(b) if b is not None else ["not JSON"]
        rep.check(not e, "people body matches spec.md §11", "; ".join(e))
    st, _, _ = fetch(u + "/no-such-person-0", {**gauth, "Content-Type": "application/json"}, "PUT", {"state": "ignored"})
    rep.check(st == 404, "people PUT answers 404 for an unknown id", f"HTTP {st}")


def routing(url, doc, rep, token=None, gov=None):
    """spec.md §11 (1.8). Read-only: never a real upload, never a DELETE."""
    u, app = base_url(url), doc["app"]
    routes = {k: (doc[k]["url"] if k == "ingest" else doc[k]) for k in ROUTING if k in doc}
    if not routes: return
    errs = routing_doc_errors(doc)
    rep.check(not errs, "routing declarations match spec.md §11", "; ".join(errs))
    for k, r in sorted(routes.items()):
        method = "POST" if k in ("ingest", "classify") else "GET"
        st, _, _ = fetch(u + r + ("?q=x" if k == "search" else "?uri=hm://" + app + "/x/none" if k == "resolve" else ""),
                         method=method, data=b"" if method == "POST" else None)
        rep.check(st == 401, f"{k} refuses a stranger", f"HTTP {st} unauthenticated")
    if not token:
        rep.warn("routing bodies not checked", "pass --token (a person's hm-access token) to validate them")
    else:
        auth = {"Authorization": "Bearer " + token}
        kinds = doc.get("entities")
        rows = []
        if "search" in routes:
            st, _, body = fetch(u + routes["search"] + "?q=a&limit=5", auth)
            if rep.check(st == 200, "search answers the person", f"HTTP {st}"):
                b = _json(rep, "search", body)
                if b is not None:
                    e = search_errors(b, app)
                    if rep.check(not e, "search body matches spec.md §11", "; ".join(e)): rows = b["rows"]
            st, _, _ = fetch(u + routes["search"] + "?q=", auth)
            rep.check(st == 400, "search refuses an empty q", f"HTTP {st}")
        if "resolve" in routes:
            from urllib.parse import quote
            st, _, _ = fetch(u + routes["resolve"] + "?uri=" + quote(f"hm://{app}/{(kinds or ['x'])[0]}/no-such-item-0"), auth)
            rep.check(st == 404, "resolve answers 404 for an unknown uri", f"HTTP {st}")
            for r in rows[:3]:
                st, _, body = fetch(u + routes["resolve"] + "?uri=" + quote(r["from"]["uri"]), auth)
                if rep.check(st == 200, f"resolve answers {r['from']['uri']}", f"HTTP {st}: search returned it"):
                    b = _json(rep, "resolve", body)
                    if b is not None:
                        e = resolve_errors(b, app, kinds)
                        rep.check(not e, "resolve body matches spec.md §11", "; ".join(e))
        if "ingest" in routes:
            st, _, _ = fetch(u + routes["ingest"], {**auth, "Content-Type": "application/json"}, "POST", {})
            rep.check(st == 415, "ingest refuses a body that is not multipart", f"HTTP {st}")
        for k in ("events", "classify", "file", "kinds"):
            if k not in routes: continue
            if k in ("events", "kinds"): st, _, _ = fetch(u + routes[k], auth)
            elif k == "file": st, _, _ = fetch(u + routes[k] + "?uri=hm://" + app + "/x/none", auth)
            else: st, _, _ = fetch(u + routes[k], {**auth, "Content-Type": "application/json"}, "POST", {})
            rep.check(st == 403, f"{k} refuses a person's token", f"HTTP {st}: it is the governor's route")
    if not gov:
        if "events" in routes or "classify" in routes or "file" in routes or "kinds" in routes:
            rep.warn("events/classify/file/kinds bodies not checked", "pass --gov-token (the governor's token) to validate them")
        return
    gauth = {"Authorization": "Bearer " + gov}
    events_page = []
    if "events" in routes:
        st, _, body = fetch(u + routes["events"] + "?limit=20", gauth)
        if rep.check(st == 200, "events answers the governor", f"HTTP {st}"):
            b = _json(rep, "events", body)
            if b is not None:
                e = events_errors(b, app)
                if rep.check(not e, "events body matches spec.md §11", "; ".join(e)):
                    from urllib.parse import quote
                    st, _, body = fetch(u + routes["events"] + "?after=" + quote(b["cursor"]), gauth)
                    b2 = _json(rep, "events", body) if st == 200 else None
                    rep.check(st == 200 and b2 is not None and not events_errors(b2, app),
                              "events resumes from its own cursor", f"HTTP {st}")
                    events_page = b["events"]
    if "file" in routes:
        from urllib.parse import quote
        st, _, _ = fetch(u + routes["file"] + "?uri=" + quote(f"hm://{app}/{(doc.get('entities') or ['x'])[0]}/no-such-item-0"), gauth)
        rep.check(st == 404, "file answers 404 for an unknown uri", f"HTTP {st}")
        # an item the events page named and still holds; a read, never a write
        ev = next((e for e in events_page if e["type"] == "added" and e.get("sha256")), None)
        if not ev: rep.warn("file bytes not checked", "no added event with a sha256 on the first page")
        else:
            st, h, body = fetch(u + routes["file"] + "?uri=" + quote(ev["from"]["uri"]), gauth, timeout=60)
            if st == 404: rep.warn("file bytes not checked", "the first event's item is gone")
            else:
                e = file_errors(st, h, body, ev["sha256"])
                rep.check(not e, "file answers the item's bytes (spec.md §11)", "; ".join(e))
    if "kinds" in routes:
        st, _, body = fetch(u + routes["kinds"], gauth)
        if rep.check(st == 200, "kinds answers the governor", f"HTTP {st}"):
            b = _json(rep, "kinds", body)
            e = kinds_errors(b) if b is not None else ["not JSON"]
            rep.check(not e, "kinds body matches spec.md §11", "; ".join(e))
    if "classify" in routes:
        req = {"uri": f"hm://{app}/{(doc.get('entities') or ['x'])[0]}/no-such-item-0",
               "rulesets": [{"id": "probe", "prompts": ["a photo"]}]}
        st, _, _ = fetch(u + routes["classify"], {**gauth, "Content-Type": "application/json"}, "POST", req)
        rep.check(st in (404, 409), "classify answers 404 for an unknown uri (409 with the purpose off)", f"HTTP {st}")
        st, _, _ = fetch(u + routes["classify"], {**gauth, "Content-Type": "text/plain"}, "POST", req)
        rep.check(st == 415, "classify refuses a body that is not JSON", f"HTTP {st}")
        if tuple(map(int, doc["contract"].split("."))) >= (1, 32):
            # Probe only a small page. This is read-only, even on a real archive.
            batch = {"all": True, "rulesets": req["rulesets"], "limit": 2}
            st, _, body = fetch(u + routes["classify"], {**gauth, "Content-Type": "application/json"}, "POST", batch)
            if st == 409:
                unavailable = _json(rep, "classify all unavailable", body)
                rep.check(isinstance(unavailable, dict) and isinstance(unavailable.get("error"), str)
                          and bool(unavailable["error"].strip()), "classify all unavailable includes a reason", "HTTP 409")
                if isinstance(unavailable, dict) and unavailable.get("code") == "no_vectors":
                    errs = classify_no_vectors_errors(unavailable)
                    rep.check(not errs, "classify no_vectors reports whole-app coverage", "; ".join(errs))
                rep.warn("classify all scoring not checked", "HTTP 409: enable the image backend and provide usable vectors")
            if rep.check(st in (200, 409), "classify all answers the governor (409 when unavailable)", f"HTTP {st}") and st == 200:
                b = _json(rep, "classify all", body)
                errs = classify_all_errors(b, ["probe"], app, 2) if b is not None else ["not JSON"]
                if not errs and not b["items"]: errs.append("$: initial page must include usable items")
                if rep.check(not errs, "classify all body matches spec.md §11", "; ".join(errs)):
                    if b["items"]:
                        item = b["items"][0]
                        single = {"uri": item["from"]["uri"], "rulesets": batch["rulesets"], "basis": b["basis"]}
                        st1, _, raw = fetch(u + routes["classify"], {**gauth, "Content-Type": "application/json"}, "POST", single)
                        one = _json(rep, "classify with basis", raw) if st1 == 200 else None
                        rep.check(one is not None and not classify_errors(one, ["probe"])
                                  and one["scores"] == item["scores"] and one["model"] == b["model"]
                                  and one.get("basis") == b["basis"],
                                  "classify all and single use the same source basis", f"HTTP {st1}")
                    if b["next"] is not None:
                        st2, _, raw = fetch(u + routes["classify"], {**gauth, "Content-Type": "application/json"},
                                           "POST", {**batch, "after": b["next"], "basis": b["basis"]})
                        two = _json(rep, "classify all next", raw) if st2 == 200 else None
                        rep.check(two is not None and not classify_all_errors(two, ["probe"], app, 2, after=b["next"])
                                  and two["basis"] == b["basis"] and two["model"] == b["model"]
                                  and not ({i["from"]["uri"] for i in b["items"]}
                                           & {i["from"]["uri"] for i in two["items"]}),
                                  "classify all resumes after the last item id", f"HTTP {st2}")

# spec.md §13 (1.13). A generic client draws an entity in a layout from the field that holds
# each role, so a layout without its role has nothing to draw (gallery: thumb, timeline: date,
# map: geo), and a role's field must hold a value that layout can use.
LAYOUT_ROLE = {"gallery": "thumb", "timeline": "date", "map": "geo"}
ROLE_TYPES = {"title": ("text",), "subtitle": ("text", "number", "date", "datetime", "enum", "uri"),
              "thumb": ("image",), "date": ("date", "datetime"), "geo": ("geo",)}
LANG = re.compile(r"^[a-z]{2}$")
ITEM_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
DATE = re.compile(r"^\d{4}(-(0[1-9]|1[0-2])(-(0[1-9]|[12]\d|3[01]))?)?$")
DATETIME = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d(\.\d+)?)?(Z|[+-]\d\d:\d\d)$")
HTTP = re.compile(r"^https?://\S+$")

def _text_errors(t, at):
    if not isinstance(t, dict): return []
    return [f"{at}.{k}: a label per language, keys are two-letter codes and values strings"
            for k, v in t.items() if not LANG.match(k) or not isinstance(v, str) or not v.strip()]

# the list's own query parameters (spec.md §13): a filter key cannot shadow one
LIST_PARAMS = ("limit", "after", "q", "order", "histogram", "until", "match", "near", "from", "to")
FILTER_TYPES = ("bool", "enum", "ref")   # what a field filter (1.16) may name

def _filter_errors(filters, fields, at, app_doc=None):
    """list.filters (spec.md §13): each key once and none of the list's own parameters; a choice
    filter (1.15) has a path and a label, a field filter (1.16) names a bool, enum or ref field.
    A choice filter's `of` (1.33) is one of the document's sync.kinds, checked when it is known."""
    errs, seen = [], set()
    for j, f in enumerate(filters):
        fa = f"{at}.list.filters[{j}]"
        if f["key"] in LIST_PARAMS: errs.append(f"{fa}: key {f['key']!r} is a list parameter (1.15)")
        if f["key"] in seen: errs.append(f"{fa}: key {f['key']!r} declared twice (1.15)")
        seen.add(f["key"])
        if "path" in f:
            if "{" in f["path"]: errs.append(f"{fa}.path: takes no placeholder (1.15)")
            if "label" not in f: errs.append(f"{fa}: a choice filter needs a label (1.15)")
            if "of" in f and app_doc is not None and f["of"] not in (app_doc.get("sync") or {}).get("kinds", []):
                errs.append(f"{fa}: of {f['of']!r} is not one of the document's sync.kinds (1.33)")
            fd = fields.get(f["key"])
            if fd is not None and not ("of" in f and fd["type"] == "ref" and fd.get("many") and fd.get("of") == f["of"]):
                errs.append(f"{fa}: a field keyed {f['key']!r} is the filter's membership, a many ref of its `of` (1.54)")
            if "default_label" in f: errs += _text_errors(f["default_label"], f"{fa}.default_label")
            if "{" in f.get("seen", ""): errs.append(f"{fa}.seen: takes no placeholder (2.30)")
            if "create" in f:
                errs += _text_errors(f["create"]["label"], f"{fa}.create.label")
                errs += _form_errors(f["create"]["form"], f"{fa}.create", localized=True)
        else:
            fd = fields.get(f["key"])
            # A many ref may be filtered on (1.44): a photo shows several people, and
            # `?who=<id>` is the photographs one of them is in. A many bool or enum may not.
            if fd is None or fd["type"] not in FILTER_TYPES or (fd.get("many") and fd["type"] != "ref"):
                errs.append(f"{fa}: without a path, key {f['key']!r} names a bool, enum or ref field, "
                            "not many unless a ref (1.16, 1.44)")
            if "create" in f: errs.append(f"{fa}.create: only a choice filter (with a path) is created into (1.16)")
            if "of" in f: errs.append(f"{fa}.of: only a choice filter (with a path) names a carried kind (1.33)")
            for w in ("default_label", "seen"):
                if w in f: errs.append(f"{fa}.{w}: only a choice filter (with a path) has one (2.30)")
        if "label" in f: errs += _text_errors(f["label"], f"{fa}.label")
    return errs

def _form_errors(inputs, at, localized=False):
    """An action form as hm-settings/1 fields; date/datetime (1.16), item (1.30), file (1.33),
    items and lines (1.39) inputs exist only in action forms, so hm-settings/1 sees them as strings
    (and never sees their `of`, `accepts`, `max_bytes`, `many` or `max`)."""
    errs = []
    view_keys = ("labels", "helps", "choices_texts") if localized else ()
    if localized:
        for i, x in enumerate(inputs):
            field = f"{at}.form[{i}]"
            for plain, key in (("label", "labels"), ("help", "helps")):
                if key in x:
                    errs += _text_errors(x[key], f"{field}.{key}")
                    if x[key].get("en") != x.get(plain):
                        errs.append(f"{field}.{key}.en: must equal {plain}")
            if "choices_texts" in x:
                if x["type"] != "enum":
                    errs.append(f"{field}.choices_texts: requires an enum input")
                for choice, texts in x["choices_texts"].items():
                    choice_at = f"{field}.choices_texts.{choice}"
                    if choice not in x.get("choices", []):
                        errs.append(f"{choice_at}: not one of choices")
                    if not isinstance(texts, dict) or "en" not in texts:
                        errs.append(f"{choice_at}: requires an en text")
                    else:
                        errs += _text_errors(texts, choice_at)
    form = [{**{k: v for k, v in x.items() if k not in FILE_KEYS + ("of", "max") + view_keys}, "layer": "instance",
             "type": "string" if x["type"] in ("date", "datetime", "item", "items", "file", "lines") else x["type"]}
            for x in inputs]
    return errs + [m.replace("$.settings", at + ".form") for m in settings_errors({"schema": "hm-settings/1", "settings": form})]


FILE_KEYS = ("accepts", "max_bytes", "many")   # what only a `file` input carries (1.33)
FILE_ACCEPTS = re.compile(r"^[a-z]+/([a-z0-9.+-]+|\*)$")

def _file_input_errors(inputs, at, app_doc=None):
    """spec.md §13 (1.33): `accepts`, `max_bytes` and `many` belong to a `file` input only, and a
    `file` input needs the app to declare sync.stage (where the file is staged first). With no
    document at hand the declaration is not known and is checked in the combined path."""
    errs = []
    for j, x in enumerate(inputs):
        xa = f"{at}.form[{j}]"
        if x["type"] != "file":
            errs += [f"{xa}.{k}: only a file input has it (1.33)" for k in FILE_KEYS if k in x]
            continue
        errs += [f"{xa}.accepts: {a!r} is not type/subtype or type/* (1.33)" for a in x.get("accepts", []) if not FILE_ACCEPTS.match(a)]
        if app_doc is not None and "stage" not in (app_doc.get("sync") or {}):
            errs.append(f"{xa}: a file input needs the document to declare sync.stage (1.33)")
    return errs

def _item_input_errors(inputs, at, kinds):
    """spec.md §13 (1.30, 1.39): an `item` or `items` input names, in `of`, one of the document's
    entities, and `of` belongs to those inputs only; `max` belongs to a `lines` input only. A list
    input takes no default: the prefill comes from the item. The schema subset has no if/then, so
    it is checked here."""
    errs = []
    for j, x in enumerate(inputs):
        xa, picks = f"{at}.form[{j}]", x["type"] in ("item", "items")
        if picks != ("of" in x): errs.append(f"{xa}: `of` names the kind of an item or items input, and only of those (1.30, 1.39)")
        elif picks and x["of"] not in kinds: errs.append(f"{xa}: of {x['of']!r} is not one of the document's entities (1.30)")
        if "max" in x and x["type"] != "lines": errs.append(f"{xa}: max only on a lines input (1.39)")
        if x["type"] in ("items", "lines") and "default" in x: errs.append(f"{xa}: an {x['type']} input takes no default (1.39)")
    return errs

def _action_errors(a, aa):
    """An item action names {id}; an entity or many action (1.16) is a POST without it."""
    has_id = "{id}" in a["path"]
    if a["path"].replace("{id}", "").count("{"): return [f"{aa}.path: only {{id}} may be named"]
    if a["path"].count("{id}") > 1: return [f"{aa}.path: names {{id}} at most once"]
    if a.get("many") and has_id: return [f"{aa}: a many action names no {{id}} (1.16)"]
    if not has_id and a["method"] != "POST":
        return [f"{aa}: an action without {{id}} acts on the entity or many items, a POST (1.16)"]
    if "prepare" in a:
        path = a["prepare"]
        if (not has_id or a.get("many") or a["method"] == "DELETE" or not a.get("form")
                or path.count("{id}") != 1 or "{" in path.replace("{id}", "") or "}" in path.replace("{id}", "")):
            return [f"{aa}.prepare: requires a non-delete item form and exactly one {{id}}"]
    return []

def _when_errors(a, fields, aa):
    """spec §13 (1.28): an item action's `when` names enum fields and some of their choices."""
    if "{id}" not in a["path"] or a.get("many"): return [f"{aa}.when: only an item action has an item to match"]
    if not a["when"]: return [f"{aa}.when: names at least one field"]
    errs = []
    for k, vals in a["when"].items():
        f = fields.get(k)
        if not f or f["type"] != "enum": errs.append(f"{aa}.when: {k!r} is not an enum field"); continue
        if not vals: errs.append(f"{aa}.when.{k}: lists at least one choice")
        if len(set(vals)) != len(vals): errs.append(f"{aa}.when.{k}: a choice listed twice")
        bad = [v for v in vals if v not in f.get("choices", [])]
        if bad: errs.append(f"{aa}.when.{k}: {bad} not among the field's choices")
    return errs

def offered(action, item):
    """spec §13 (1.28): whether a client offers this action on this item."""
    return all(item.get(k) in vals for k, vals in (action.get("when") or {}).items())

def prepared_form_errors(body, action):
    """spec §13 (1.17): typed initial values and separate plain-text proposals.

    Used by response tests/SDK adapters; the read-only checker never calls a
    preparation endpoint because doing so can incur a model cost.
    """
    schema = json.loads(VIEWS.read_text())
    errs = validate(body, schema["$defs"]["preparedForm"], schema)
    if errs: return errs
    fields = {x["key"]: x for x in action.get("form", [])}
    for group in ("values", "proposals"):
        for key, value in body[group].items():
            field = fields.get(key)
            at = f"$.{group}.{key}"
            if field is None or field["type"] == "secret":
                errs.append(f"{at}: must name a non-secret form input"); continue
            typ = field["type"]
            if group == "proposals":
                if typ != "string" or not isinstance(value, str):
                    errs.append(f"{at}: a proposal is plain text for a string input")
                continue
            expected = {"string": "string", "url": "string", "date": "string", "datetime": "string",
                        "enum": "string", "int": "integer", "bool": "boolean"}[typ]
            if not _is(value, expected):
                errs.append(f"{at}: expected {expected}"); continue
            if typ == "enum" and value not in field.get("choices", []):
                errs.append(f"{at}: not a declared choice")
            if typ in ("date", "datetime"):
                from datetime import date, datetime
                try:
                    if typ == "date":
                        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value): raise ValueError()
                        date.fromisoformat(value)
                    else:
                        if "T" not in value or datetime.fromisoformat(value).tzinfo is None: raise ValueError()
                except ValueError: errs.append(f"{at}: invalid {typ} wire value")
    return errs


def _gallery_errors(g, at):
    """gallery.columns (spec.md §13, 1.15): 1 to 6 each, once. The schema subset has no maximum."""
    cols = (g or {}).get("columns")
    if cols is None: return []
    errs = []
    if not cols: errs.append(f"{at}.gallery.columns: empty (1.15), leave it out for the default")
    errs += [f"{at}.gallery.columns[{j}]: {c} is not 1 to 6 (1.15)" for j, c in enumerate(cols) if c > 6]
    if len(set(cols)) != len(cols): errs.append(f"{at}.gallery.columns: a count listed twice (1.15)")
    return errs

# --- hm-menu/1 (spec.md §4 Menu, 1.21) ---------------------------------------------------------

MENU_KEYS = {"group": ({"children", "load"}, set()), "settings": ({"schema", "config"}, {"schema", "config"}),
             "facts": ({"read", "fields", "commands", "children"}, {"read", "fields"}),   # children: 2.10
             "form": ({"submit", "form", "read", "confirm", "once", "poll"}, {"submit", "form"}),
             "resource": ({"list", "create", "actions", "commands", "filters"}, {"list"}), "log": ({"read"}, {"read"}),
             "series": ({"read"}, {"read"}),   # 1.45
             "link": ({"href", "sub"}, {"href"})}   # 2.7: HMC's own page; 2.10: in an app's menu, the app's own page
MENU_COMMON = {"id", "title", "kind", "place", "section"}   # place: 2.1, an app's top-level node only (app_menu_errors); section: 2.9, HMC's menu only

def _menu_path_errors(path, at, item=False):
    """{app} anywhere, {id} only in a resource's item action, nothing else."""
    rest = path.replace("{app}", "").replace("{id}", "") if item else path.replace("{app}", "")
    return [f"{at}: names only {{app}}{' and {id}' if item else ''}"] if "{" in rest or "}" in rest else []

MENU_ONLY_TYPES = ("set", "lines", "file")   # 1.36, file 1.71: menu-form inputs, not §13 views forms nor §6 settings

def _menu_input_errors(form, at):
    """spec.md §4 Menu (1.36): `set` picks several of `choices` (a default is a list of distinct
    choices in their order), `lines` is a list of short texts (a default is non-empty strings
    without a line break, at most `max`); `max` is only a `lines` key, `choices_labels` only on an
    enum or a `set`, naming choices. The schema has checked the keys' types."""
    errs = []
    for j, x in enumerate(form):
        xa, t = f"{at}.form[{j}]", x["type"]
        if "max" in x and t != "lines": errs.append(f"{xa}: max only on a lines input (1.36)")
        if "tree" in x and t != "set": errs.append(f"{xa}: tree only on a set input (2.16)")
        for k in ("accepts", "max_bytes"):
            if k in x and t != "file": errs.append(f"{xa}: {k} only on a file input (1.71)")
        if t == "file":
            if "default" in x: errs.append(f"{xa}: a file input takes no default (1.71)")
            if "choices" in x: errs.append(f"{xa}: a file input takes no choices (1.71)")
            if any(y["key"] == "body" for y in form):
                errs.append(f"{at}: a form with a file input keys nothing body, the part its other values go in (1.71)")
            continue
        if "choices_labels" in x:
            if t not in ("enum", "set"): errs.append(f"{xa}: choices_labels only on an enum or a set")
            extra = set(x["choices_labels"]) - set(x.get("choices") or [])
            if extra: errs.append(f"{xa}: choices_labels for values not in choices {sorted(extra)}")
        if t not in MENU_ONLY_TYPES:
            if isinstance(x.get("default"), list): errs.append(f"{xa}: a list default is only for a set or lines input (1.36)")
            continue
        d = x.get("default")
        if t == "set":
            ch = x.get("choices") or []
            if not ch: errs.append(f"{xa}: a set needs choices (1.36)")
            if len(set(ch)) != len(ch): errs.append(f"{xa}: choices has a value twice (1.36)")
            if d is not None:
                if not isinstance(d, list): errs.append(f"{xa}.default: a list of choices (1.36)")
                elif [c for c in ch if c in d] != d: errs.append(f"{xa}.default: distinct entries of choices, in their order (1.36)")
        else:
            if "choices" in x: errs.append(f"{xa}: a lines input takes no choices (1.36)")
            if d is not None:
                if not isinstance(d, list): errs.append(f"{xa}.default: a list of texts (1.36)")
                else:
                    if any(not v.strip() or "\n" in v or "\r" in v for v in d):
                        errs.append(f"{xa}.default: each line non-empty and without a line break (1.36)")
                    if "max" in x and len(d) > x["max"]: errs.append(f"{xa}.default: more than max lines (1.36)")
    return errs

def _menu_write_errors(w, at, item=False):
    errs = _menu_path_errors(w["submit"]["path"] if "submit" in w else w["path"], at, item)
    form = w.get("form") or []
    for j, x in enumerate(form):
        # 1.24 withdrew it: a household value is chosen in a settings node (§6), as §13 forms
        # never took one; nothing declared it
        if "ref" in x: errs.append(f"{at}.form[{j}]: a form input takes no ref (a settings field does)")
    errs += _menu_input_errors(form, at)
    # set and lines (1.36) exist only in a menu form, so hm-settings/1 sees them as strings
    # (without the keys it has no word for)
    errs += _form_errors([{k: v for k, v in x.items() if k != "ref"} if x["type"] not in MENU_ONLY_TYPES else
                          {k: v for k, v in x.items() if k in ("key", "label", "help")} | {"type": "string"}
                          for x in form], at)
    if "confirm" in w: errs += _text_errors(w["confirm"]["label"], f"{at}.confirm.label")
    if w.get("once") and w.get("poll"): errs.append(f"{at}: once answers the value, poll an operation: not both")
    return errs

def menu_errors(doc, app=False):
    """hm-menu/1: the schema, plus what the subset cannot say (see hm-menu.schema.json). `app`: the
    nodes are an app's own (1.71), whose `link` names the app's page, relative (2.10)."""
    errs = validate(doc, json.loads(MENU.read_text()))
    if errs: return errs
    seen = set()
    def node(n, at, parent):
        out = []
        if n["id"] in seen: out.append(f"{at}: id {n['id']!r} twice")
        seen.add(n["id"])
        if parent and not n["id"].startswith(parent + "/"): out.append(f"{at}: id {n['id']!r} is not under {parent!r}")
        out += _text_errors(n["title"], f"{at}.title")
        if "section" in n: out += _text_errors(n["section"], f"{at}.section")
        allowed, need = MENU_KEYS[n["kind"]]
        extra = set(n) - MENU_COMMON - allowed
        if extra: out.append(f"{at}: a {n['kind']} takes no {sorted(extra)}")
        missing = need - set(n)
        if missing: out.append(f"{at}: a {n['kind']} needs {sorted(missing)}")
        if n["kind"] == "group" and ("children" in n) == ("load" in n):
            out.append(f"{at}: a group has children or load, one of them")
        for k in ("load", "schema", "config", "read", "list", "sub"):
            if k in n: out += _menu_path_errors(n[k], f"{at}.{k}")
        if n["kind"] == "link" and "href" in n and n["href"].startswith("/_hmc/") == app:
            out.append(f"{at}.href: " + ("an app's link names its own page, relative, no leading / (2.10)" if app
                                         else "HMC's link names a page of its own, /_hmc/... (2.7)"))
        # 2.10: the list is read with ?filter=<id>, the first filter the default, so two at least
        fl = n.get("filters", [])
        if fl and len(fl) < 2: out.append(f"{at}.filters: two at least; one filter is the list itself (2.10)")
        if len({f["id"] for f in fl}) != len(fl): out.append(f"{at}.filters: an id twice")
        for j, f in enumerate(fl): out += _text_errors(f["label"], f"{at}.filters[{j}].label")
        if n["kind"] == "facts":
            out += [f"{at}.children[{j}]: a facts node holds resource or log nodes only (2.10)"
                    for j, c in enumerate(n.get("children", [])) if c.get("kind") not in ("resource", "log")]
            for j, f in enumerate(n["fields"]): out += _text_errors(f["label"], f"{at}.fields[{j}].label")
        if n["kind"] == "form" and not missing: out += _menu_write_errors(n, at)
        if "create" in n: out += _menu_write_errors(n["create"], f"{at}.create")
        for j, a in enumerate(n.get("actions", [])):
            aa = f"{at}.actions[{j}]"
            out += _text_errors(a["label"], f"{aa}.label") + _menu_write_errors(a, aa, item=True)
            if "{id}" not in a["path"]: out.append(f"{aa}.path: an item action names {{id}}")
            if "open" in a: out.append(f"{aa}.open: only a facts node's command is drawn open")
        # 2.7: a command is an action of the node itself (no item), so it names no {id}
        cmds = n.get("commands", [])
        if len({c["id"] for c in cmds}) != len(cmds): out.append(f"{at}.commands: an id twice")
        for j, a in enumerate(cmds):
            aa = f"{at}.commands[{j}]"
            out += _text_errors(a["label"], f"{aa}.label") + _menu_write_errors(a, aa, item=True)
            if "{id}" in a["path"]: out.append(f"{aa}.path: a command acts on the node and names no {{id}}")
            # 2.13: one settings form drawn under the facts, never a destructive one
            if a.get("open") and (n["kind"] != "facts" or "form" not in a or "confirm" in a):
                out.append(f"{aa}.open: only a facts node's command with a form and no confirm is drawn open")
        if sum(bool(c.get("open")) for c in cmds) > 1: out.append(f"{at}.commands: open twice")
        for j, c in enumerate(n.get("children", [])): out += node(c, f"{at}.children[{j}]", n["id"])
        return out
    for i, n in enumerate(doc["sections"]): errs += node(n, f"$.sections[{i}]", None)
    return errs

APP_MENU_KINDS = ("group", "facts", "form", "resource", "log", "series", "link")   # 1.71: no settings; link 2.10

def app_menu_errors(body):
    """`GET <menu>` (spec.md §4 Menu, *An app's own nodes*, 1.71): {children: [Node]} with the
    app's own ids (HMC prefixes apps/hm/<app>/menu/), paths that are the app's routes (relative,
    no {app}), no settings node and no poll anywhere."""
    if not isinstance(body, dict) or not isinstance(body.get("children"), list):
        return ["$: expected {children: [Node]}"]
    def pre(n):
        return {**n, "id": "menu/" + n["id"], **({"children": [pre(c) for c in n["children"]]}
                                                  if isinstance(n.get("children"), list) else {})} \
            if isinstance(n, dict) and isinstance(n.get("id"), str) else n
    errs = [e.replace("'menu/", "'") for e in menu_children_errors({"children": [pre(n) for n in body["children"]]}, "menu", app=True)]
    if errs: return errs
    def walk(n, at):
        out = []
        if n["kind"] not in APP_MENU_KINDS: out.append(f"{at}: an app's menu has no {n['kind']} node (1.71)")
        if "section" in n: out.append(f"{at}: an app's node takes no section; HMC captions the app's nodes (2.9)")
        if "place" in n and at.count("children") > 1: out.append(f"{at}: place only on a top-level node; a child goes where its parent goes (2.1)")
        writes = [n, n.get("create") or {}, *n.get("actions", []), *n.get("commands", [])]
        if any(w.get("poll") for w in writes): out.append(f"{at}: an app's node takes no poll; HMC polls only its own operations (1.71)")
        paths = [n.get(k) for k in ("load", "read", "list")] + [(n.get("submit") or {}).get("path"),
                 ((n.get("create") or {}).get("submit") or {}).get("path")] + [a["path"] for a in n.get("actions", []) + n.get("commands", [])]
        for x in filter(None, paths):
            if "{app}" in x: out.append(f"{at}: {x!r} names {{app}}; an app's path is its own route (1.71)")
        for j, c in enumerate(n.get("children", [])): out += walk(c, f"{at}.children[{j}]")
        return out
    for i, n in enumerate(body["children"]): errs += walk(n, f"$.children[{i}]")
    return errs

def menu_children_errors(body, parent, app=False):
    """`GET menu/apps/<app>` (or any group's load): {children}, each under the group's id."""
    if not isinstance(body, dict) or not isinstance(body.get("children"), list):
        return ["$: expected {children: [Node]}"]
    return menu_errors({"schema": "hm-menu/1", "sections": [
        {"id": parent, "title": {"en": "-"}, "kind": "group", "children": body["children"]}]}, app=app)

SERIES_STATES = ("current", "stale", "no data")

def series_errors(body):
    """A `series` node's read (spec.md §4 Menu, 1.45): {state, detail, start, end, step, series}.
    `ok` carries the series; `off` and `error` say why in `detail` and carry none. Each series's
    points are [t, v] numbers, ascending, inside the window, at most (end - start) / step + 1;
    `no data` has none. A missing sample is a missing point, never a 0 (the client draws a gap)."""
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
    if not isinstance(body, dict): return ["$: expected an object"]
    errs = []
    st = body.get("state")
    if st not in ("ok", "off", "error"): errs.append("$.state: ok, off or error")
    for k in ("start", "end", "step"):
        if not num(body.get(k)): errs.append(f"$.{k}: a number (unix seconds; step in seconds)")
    if not isinstance(body.get("detail", ""), str): errs.append("$.detail: text")
    ser = body.get("series")
    if not isinstance(ser, list): return errs + ["$.series: a list"]
    if errs: return errs
    if st != "ok":
        if ser: errs.append(f"$.series: {st} carries no series")
        if not str(body.get("detail") or "").strip(): errs.append(f"$.detail: {st} says why")
        return errs
    start, end, step = body["start"], body["end"], body["step"]
    if step <= 0 or end < start: return ["$: step above 0 and end not before start"]
    most, ids = int((end - start) // step) + 1, set()
    for i, x in enumerate(ser):
        at = f"$.series[{i}]"
        if not isinstance(x, dict) or set(x) != {"id", "title", "unit", "state", "points"}:
            errs.append(f"{at}: exactly id, title, unit, state, points"); continue
        if not isinstance(x["id"], str) or not re.fullmatch(r"[a-z][a-z0-9_]*", x["id"]): errs.append(f"{at}.id: a word")
        elif x["id"] in ids: errs.append(f"{at}.id: {x['id']!r} twice")
        ids.add(x["id"])
        if not isinstance(x["title"], dict) or not str(x["title"].get("en") or "").strip():
            errs.append(f"{at}.title: a text per language, en always")
        else: errs += _text_errors(x["title"], f"{at}.title")
        if not isinstance(x["unit"], str): errs.append(f"{at}.unit: text")
        if x["state"] not in SERIES_STATES: errs.append(f"{at}.state: one of {list(SERIES_STATES)}")
        pts = x["points"]
        if not isinstance(pts, list) or any(not isinstance(q, list) or len(q) != 2 or not all(map(num, q)) for q in pts):
            errs.append(f"{at}.points: [[t, v]] numbers"); continue
        if x["state"] == "no data" and pts: errs.append(f"{at}: no data carries no points")
        if x["state"] != "no data" and not pts: errs.append(f"{at}: no points is the state no data")
        if len(pts) > most: errs.append(f"{at}.points: more than (end - start) / step + 1 = {most}")
        ts = [q[0] for q in pts]
        if ts != sorted(set(ts)): errs.append(f"{at}.points: ascending by t, each t once")
        if ts and (ts[0] < start or ts[-1] > end): errs.append(f"{at}.points: inside start..end")
    return errs

def views_errors(doc, app_doc=None):
    """hm-views/1 (spec.md §13): the schema, plus the rules the subset cannot say.
    app_doc, when given, is the app's hm-app.json: every kind is one of its `entities`
    (a ref is a uri, and a uri's kind must resolve), and a custom layout names this app."""
    errs = validate(doc, json.loads(VIEWS.read_text()))
    if errs: return errs
    app = (app_doc or {}).get("app")
    declared = (app_doc or {}).get("entities")
    kinds = set()
    for i, e in enumerate(doc["entities"]):
        at = f"$.entities[{i}]"
        if e["kind"] in kinds: errs.append(f"{at}: kind {e['kind']!r} declared twice")
        kinds.add(e["kind"])
        if app_doc is not None and e["kind"] not in (declared or []):
            errs.append(f"{at}: kind {e['kind']!r} is not in the contract's entities")
        errs += _text_errors(e["title"], f"{at}.title")
        if e["detail"]["path"].count("{id}") != 1: errs.append(f"{at}.detail.path: names {{id}} exactly once")
        if "{" in e["list"]["path"]: errs.append(f"{at}.list.path: takes no placeholder")
        keys, roles = set(), {}
        for j, f in enumerate(e["fields"]):
            fa = f"{at}.fields[{j}]"
            if f["key"] in keys: errs.append(f"{fa}: key {f['key']!r} declared twice")
            if f["key"] == "id": errs.append(f"{fa}: id is every item's own key, not a field")
            keys.add(f["key"])
            if (f["type"] == "ref") != ("of" in f): errs.append(f"{fa}: `of` names the kind of a ref, and only of a ref")
            if (f["type"] == "enum") != bool(f.get("choices")): errs.append(f"{fa}: choices on an enum, and only on an enum")
            if "label" in f: errs += _text_errors(f["label"], f"{fa}.label")
            r = f.get("role")
            if r is None: continue
            if r in roles: errs.append(f"{fa}: role {r!r} already held by {roles[r]!r}")
            roles[r] = f["key"]
            if f["type"] not in ROLE_TYPES[r] or f.get("many"):
                errs.append(f"{fa}: role {r} needs one {'/'.join(ROLE_TYPES[r])}, not {'many ' if f.get('many') else ''}{f['type']}")
        if "title" not in roles: errs.append(f"{at}: no field has role title (every layout draws one)")
        if e["list"].get("picture") and not e["list"].get("search"):
            errs.append(f"{at}.list.picture: needs search, it is a search by picture (1.16)")
        if e["list"].get("histogram") and "date" not in roles:
            errs.append(f"{at}.list.histogram: needs a field with role date (1.14)")
        if e["list"].get("order") and "date" not in roles:
            errs.append(f"{at}.list.order: needs a field with role date (1.46)")
        if e["list"].get("window") and "date" not in roles:
            errs.append(f"{at}.list.window: needs a field with role date, it is counted in days (2.25)")
        if e["list"].get("range"):
            end = next((f for f in e["fields"] if f["key"] == e["list"]["range"].get("end")), None)
            if "date" not in roles:
                errs.append(f"{at}.list.range: needs a field with role date, the start of an item (2.26)")
            if not end or end["type"] not in ("date", "datetime"):
                errs.append(f"{at}.list.range.end: names no date or datetime field (2.26)")
        if e["list"].get("near") and "thumb" not in roles:
            errs.append(f"{at}.list.near: needs a field with role thumb, it compares pictures (1.41)")
        pv = e["list"].get("preview")
        if pv is not None:
            pf = next((f for f in e["fields"] if f["key"] == pv), None)
            if not pf or pf["type"] != "image" or pf.get("many") or pf.get("role"):
                errs.append(f"{at}.list.preview: names {pv!r}, which must be one image field of this entity, "
                            "not many, with no role (1.43)")
            elif "thumb" not in roles:
                errs.append(f"{at}.list.preview: needs a field with role thumb, it is the thumb's larger copy (1.43)")
        if "map" in e:
            mp = e["map"]["path"]
            if "map" not in e["layouts"]: errs.append(f"{at}.map: only on an entity with the map layout (1.61)")
            if "geo" not in roles: errs.append(f"{at}.map: needs a field with role geo (1.61)")
            if "{" in mp or mp == e["list"]["path"]: errs.append(f"{at}.map.path: takes no placeholder and is not the list's (1.61)")
        errs += _filter_errors(e["list"].get("filters", []), {f["key"]: f for f in e["fields"]}, at, app_doc)
        errs += _gallery_errors(e.get("gallery"), at)
        if not e["layouts"]: errs.append(f"{at}: layouts is empty")
        for l in e["layouts"]:
            if l in LAYOUT_ROLE and LAYOUT_ROLE[l] not in roles:
                errs.append(f"{at}: layout {l} needs a field with role {LAYOUT_ROLE[l]}")
            if l.startswith("custom:") and app and l.split(":", 1)[1].split(".")[0] != app:
                errs.append(f"{at}: layout {l} names another app's module, not {app!r}")
        if len(set(e["layouts"])) != len(e["layouts"]): errs.append(f"{at}: a layout listed twice")
        ids = set()
        for j, a in enumerate(e.get("actions", [])):
            aa = f"{at}.actions[{j}]"
            if a["id"] in ids: errs.append(f"{aa}: id {a['id']!r} declared twice")
            ids.add(a["id"])
            errs += _text_errors(a["label"], f"{aa}.label")
            if a["method"] == "DELETE" and a.get("form"): errs.append(f"{aa}: a DELETE takes no form")
            errs += _action_errors(a, aa)
            if "when" in a: errs += _when_errors(a, {f["key"]: f for f in e["fields"]}, aa)
            if a.get("form"): errs += _form_errors(a["form"], aa, localized=True)
    for i, e in enumerate(doc["entities"]):
        for j, a in enumerate(e.get("actions", [])):
            errs += _item_input_errors(a.get("form", []), f"$.entities[{i}].actions[{j}]", kinds)
            errs += _file_input_errors(a.get("form", []), f"$.entities[{i}].actions[{j}]", app_doc)
        for j, f in enumerate(e["list"].get("filters", [])):
            if "create" in f:
                errs += _item_input_errors(f["create"]["form"], f"$.entities[{i}].list.filters[{j}].create", kinds)
                errs += _file_input_errors(f["create"]["form"], f"$.entities[{i}].list.filters[{j}].create", app_doc)
    if "help" in doc: errs += _text_errors(doc["help"], "$.help")
    if "ask" in doc and "{" in doc["ask"]["path"]: errs.append("$.ask.path: takes no placeholder (1.16)")
    return errs

def _rel_value(v):
    return not validate(v, {"type": "string", "pattern": r"^(?![a-zA-Z][a-zA-Z0-9+.-]*:)(?!/)(?!\.\./)\S+$"})

FILE_MIME = re.compile(r"^[\w.+-]+/[\w.+-]+$")

def _file_value(v):
    """A `file` value (spec.md §13, 1.25): {path, mime, name, bytes?} and no other key."""
    if not isinstance(v, dict) or not {"path", "mime", "name"} <= set(v) or set(v) - {"path", "mime", "name", "bytes"}:
        return False
    return (_rel_value(v["path"]) and isinstance(v["mime"], str) and bool(FILE_MIME.match(v["mime"]))
            and isinstance(v["name"], str) and bool(v["name"]) and "/" not in v["name"]
            and ("bytes" not in v or (isinstance(v["bytes"], int) and not isinstance(v["bytes"], bool) and v["bytes"] >= 0)))

def value_errors(v, f, at):
    """One item value against its field (spec.md §13, "Items"). null is an empty value."""
    if v is None: return []
    if f.get("many"):
        if not isinstance(v, list): return [f"{at}: a many field is a list"]
        return [m for i, x in enumerate(v) for m in value_errors(x, {**f, "many": False}, f"{at}[{i}]")]
    t = f["type"]
    ok = {"text": lambda: isinstance(v, str),
          "number": lambda: _is(v, "number"),
          "bool": lambda: isinstance(v, bool),
          "date": lambda: isinstance(v, str) and bool(DATE.match(v)),
          "datetime": lambda: isinstance(v, str) and bool(DATETIME.match(v)),
          "image": lambda: _rel_value(v),
          "video": lambda: _rel_value(v),
          "file": lambda: _file_value(v),
          "geo": lambda: isinstance(v, dict) and set(v) == {"lat", "lon"} and _is(v["lat"], "number")
                         and _is(v["lon"], "number") and -90 <= v["lat"] <= 90 and -180 <= v["lon"] <= 180,
          "ref": lambda: not uri_errors(v, at) and URI.match(v).group(2) == f["of"],
          "uri": lambda: isinstance(v, str) and bool(HTTP.match(v) or URI.match(v)),
          "enum": lambda: v in f.get("choices", [])}[t]
    if ok(): return []
    want = {"date": "YYYY, YYYY-MM or YYYY-MM-DD", "datetime": "RFC 3339 with an offset",
            "image": "a path relative to the base", "video": "a path relative to the base",
            "file": "{path, mime, name, bytes?} with a relative path", "geo": "{lat, lon} in degrees",
            "ref": f"hm://<app>/{f.get('of')}/<id>", "uri": "an http(s) URL or an hm:// uri",
            "enum": f"one of {f.get('choices')}"}.get(t, t)
    return [f"{at}: {v!r} is not {want}"]

MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

NEAR_MAX = 200   # ids one `near=` asks about (spec.md §13, 1.41)

def near_errors(body, asked):
    """`?near=<ids>` (spec.md §13, 1.41): groups of two or more asked ids, `missing` asked ids,
    each id at most once in the whole answer, nothing when `model` is null."""
    if not isinstance(body, dict): return ["$: not an object"]
    errs, seen = [], set()
    model, groups, missing = body.get("model"), body.get("groups"), body.get("missing")
    if model is not None and not (isinstance(model, str) and model.strip()):
        errs.append("$.model: a model name or null")
    if not isinstance(groups, list): return errs + ["$.groups: a list"]
    if not isinstance(missing, list): return errs + ["$.missing: a list"]
    if model is None and groups: errs.append("$.groups: empty while model is null")
    for j, g in enumerate(groups):
        if not isinstance(g, list) or len(g) < 2:
            errs.append(f"$.groups[{j}]: two or more ids"); continue
        for i in g:
            if i not in asked: errs.append(f"$.groups[{j}]: {i!r} was not asked")
            elif i in seen: errs.append(f"$.groups[{j}]: {i!r} answered twice")
            seen.add(i)
    for i in missing:
        if i not in asked: errs.append(f"$.missing: {i!r} was not asked")
        elif i in seen: errs.append(f"$.missing: {i!r} answered twice")
        seen.add(i)
    return errs

def item_days(item, start, end):
    """The first and last day an item touches (spec.md §13 Range, 2.26), each `YYYY-MM-DD` as its own
    value prints it; None when it has no start. A value that prints a month or a year is all of it."""
    a, b = item.get(start), item.get(end)
    if not isinstance(a, str) or not a: return None
    def last(v):
        d = v[:10]
        if len(d) == 10: return d
        y, m = int(d[:4]), int(d[5:7]) if len(d) >= 7 else 12
        return f"{y:04}-{m:02}-{calendar.monthrange(y, m)[1]:02}"
    lo = (a[:10] + "-01-01"[len(a[:10]) - 4:]) if len(a) < 10 else a[:10]
    if not isinstance(b, str) or not b: return lo, last(a)
    hi = last(b)
    if re.match(r"T00:00(:00(\.0+)?)?(?!:?\d)", b[10:]):   # midnight ends the day before
        hi = (datetime.date.fromisoformat(hi) - datetime.timedelta(days=1)).isoformat()
    return lo, max(hi, last(a))


def range_params(q, days):
    """(from, to) of a §13 Range read (2.26) as printed days; ValueError says what a 400 answers."""
    lo, hi = q.get("from", ""), q.get("to", "")
    if not all(re.fullmatch(r"\d{4}-\d\d-\d\d", v) for v in (lo, hi)): raise ValueError("from=YYYY-MM-DD&to=YYYY-MM-DD")
    try: n = (datetime.date.fromisoformat(hi) - datetime.date.fromisoformat(lo)).days + 1
    except ValueError: raise ValueError("from=YYYY-MM-DD&to=YYYY-MM-DD") from None
    if not 1 <= n <= days: raise ValueError(f"from and to: 1 to {days} days")
    if any(k in q for k in ("until", "order", "histogram")): raise ValueError("from and to: not with until, order or histogram")
    return lo, hi


def _range(rep, u, lp, auth, e, k, items):
    """§13 Range (2.26): one day of a listed item answers it, nothing off that day, and the refusals."""
    date, end = next(f["key"] for f in e["fields"] if f.get("role") == "date"), e["list"]["range"]["end"]
    n = e["list"]["range"]["days"]
    # the item that runs longest is read on its last day: the one a list by start would miss
    held = sorted(((d, i["id"]) for i in items if (d := item_days(i, date, end))),
                  key=lambda x: datetime.date.fromisoformat(x[0][1]) - datetime.date.fromisoformat(x[0][0]))
    if held:
        day, want = held[-1][0][1], held[-1][1]
        st, _, body = fetch(f"{u}{lp}?from={day}&to={day}&limit=200", auth)
        b = _json(rep, f"{k} range", body) if st == 200 else None
        errs = page_errors(b, e) if b is not None else [f"HTTP {st}"]
        if b is not None and not errs:
            off = [i["id"] for i in b["items"] if not (d := item_days(i, date, end)) or not d[0] <= day <= d[1]]
            if off: errs.append(f"items {off[:3]} do not touch {day}")
            if want not in [i["id"] for i in b["items"]] and b["next"] is None: errs.append(f"{want} touches {day} and is missing")
            starts = [i[date] for i in b["items"]]
            if [s[:10] for s in starts] != sorted(s[:10] for s in starts): errs.append("not oldest start first")
        rep.check(not errs, f"{k} list answers from={day}&to={day} (2.26)", "; ".join(errs))
    far = (datetime.date(2026, 1, 1) + datetime.timedelta(days=n)).isoformat()
    bad = {}
    for q in ("from=2026-01-01", "from=nope&to=2026-01-01", "from=2026-01-02&to=2026-01-01", f"from=2026-01-01&to={far}"):
        st, _, _ = fetch(f"{u}{lp}?{q}", auth)
        if st != 400: bad[q] = st
    rep.check(not bad, f"{k} list refuses a malformed or too long range (2.26)", str(bad))


def histogram_errors(body):
    """`?histogram=month` (spec.md §13, 1.14): months newest first, each once, counts positive."""
    errs = _keys(body, ("buckets",), ())
    if errs: return errs
    if not isinstance(body["buckets"], list): return ["$.buckets: expected an array"]
    keys = []
    for i, b in enumerate(body["buckets"]):
        at = f"$.buckets[{i}]"
        if not isinstance(b, dict) or set(b) != {"key", "count"}: errs.append(f"{at}: {{key, count}}"); continue
        if not (isinstance(b["key"], str) and MONTH.match(b["key"])): errs.append(f"{at}.key: YYYY-MM")
        if not (_is(b["count"], "number") and isinstance(b["count"], int) and b["count"] > 0):
            errs.append(f"{at}.count: a positive integer (only months that have items)")
        keys.append(b["key"])
    if len(set(keys)) != len(keys): errs.append("$.buckets: a month repeated")
    if keys != sorted(keys, reverse=True): errs.append("$.buckets: newest month first")
    return errs

def filter_errors(body):
    """`GET <filter.path>` (spec.md §13, 1.15): {items: [{id, title, unread?}], unread?}, each id
    once; `unread` (2.30) a count, of the unfiltered choice at the top."""
    errs = _keys(body, ("items",), ("unread",))
    if errs: return errs
    count = lambda n: isinstance(n, int) and not isinstance(n, bool) and n >= 0
    if "unread" in body and not count(body["unread"]): errs.append("$.unread: an integer, 0 or more (2.30)")
    if not isinstance(body["items"], list): return ["$.items: expected an array"]
    ids = []
    for i, c in enumerate(body["items"]):
        at = f"$.items[{i}]"
        if not isinstance(c, dict) or set(c) - {"unread"} != {"id", "title"}: errs.append(f"{at}: {{id, title, unread?}}"); continue
        if "unread" in c and not count(c["unread"]): errs.append(f"{at}.unread: an integer, 0 or more (2.30)")
        if not (isinstance(c["id"], str) and ITEM_ID.match(c["id"])): errs.append(f"{at}.id: [A-Za-z0-9._-]{{1,64}}")
        if not (isinstance(c["title"], str) and c["title"].strip()): errs.append(f"{at}.title: a non-empty string")
        ids.append(c["id"])
    if len(set(map(str, ids))) != len(ids): errs.append("$.items: an id repeated")
    return errs

def ask_errors(body):
    """`POST <ask.path>` (spec.md §13, 1.16): {answer, refs}, refs hm uris. contract-check never
    calls it (a model run); tests and a client's own checks do."""
    errs = _keys(body, ("answer", "refs"), ())
    if errs: return errs
    if not (isinstance(body["answer"], str) and body["answer"].strip()): errs.append("$.answer: a non-empty string")
    if not isinstance(body["refs"], list): return errs + ["$.refs: expected an array"]
    for i, r in enumerate(body["refs"]): errs += uri_errors(r, f"$.refs[{i}]")
    return errs

def item_errors(item, entity, at="$"):
    if not isinstance(item, dict): return [f"{at}: an item is an object"]
    errs = [] if isinstance(item.get("id"), str) and ITEM_ID.match(item["id"]) else [f"{at}.id: [A-Za-z0-9._-]{{1,64}}"]
    fields = {f["key"]: f for f in entity["fields"]}
    for k, v in item.items():
        if k == "id": continue
        if k not in fields: errs.append(f"{at}: key {k!r} is not a declared field"); continue
        errs += value_errors(v, fields[k], f"{at}.{k}")
    return errs

def page_errors(body, entity):
    errs = _keys(body, ("items", "next"), ())
    if errs: return errs
    if not (body["next"] is None or isinstance(body["next"], str) and body["next"]):
        errs.append("$.next: an opaque non-empty string, or null on the last page")
    if entity["list"].get("page", "cursor") == "none" and body["next"] is not None:
        errs.append("$.next: page none answers everything at once, next is null")
    if not isinstance(body["items"], list): return errs + ["$.items: expected an array"]
    ids = [i.get("id") for i in body["items"] if isinstance(i, dict)]
    if len(set(ids)) != len(ids): errs.append("$.items: an id repeated")
    for i, it in enumerate(body["items"]): errs += item_errors(it, entity, f"$.items[{i}]")
    return errs

def order_errors(newest, oldest, date):
    """`list.order` (1.46): the date role non-increasing by default, non-decreasing with
    order=oldest; undated items last in both."""
    errs = []
    for name, page, rev in (("default", newest, True), ("order=oldest", oldest, False)):
        vals = [i.get(date) if isinstance(i.get(date), str) and i.get(date) else None
                for i in page["items"]]
        seen_none = False
        for a, b in zip(vals, vals[1:]):
            if a is None:
                seen_none = True
            if seen_none and b is not None:
                errs.append(f"{name}: a dated item after an undated one"); break
            if a is not None and b is not None and ((a < b) if rev else (a > b)):
                errs.append(f"{name}: {a} before {b}"); break
    return errs

def _order(rep, u, lp, auth, e, k):
    date = next(f["key"] for f in e["fields"] if f.get("role") == "date")
    pages = []
    for q in ("?limit=5", "?order=oldest&limit=5"):
        st, _, body = fetch(u + lp + q, auth)
        b = _json(rep, f"{k} order", body) if st == 200 else None
        err = page_errors(b, e) if b is not None else [f"HTTP {st}"]
        if not rep.check(not err, f"{k} list answers {q[1:]} (1.46)", "; ".join(err)): return
        pages.append(b)
    oerr = order_errors(pages[0], pages[1], date)
    rep.check(not oerr, f"{k} list orders by its date role (1.46)", "; ".join(oerr))
    st, _, _ = fetch(u + lp + "?order=sideways", auth)
    rep.check(st == 400, f"{k} list refuses an unknown order", f"HTTP {st}")

def map_index_errors(b):
    """spec.md §13 `map` (1.61): `{items: [{id, geo, date?, thumb?}]}`, each id once."""
    if not isinstance(b, dict) or set(b) != {"items"} or not isinstance(b["items"], list):
        return ["$: {items: [...]} and nothing else"]
    errs, seen = [], set()
    for i, x in enumerate(b["items"]):
        at = f"$.items[{i}]"
        if not isinstance(x, dict) or not set(x) <= {"id", "geo", "date", "thumb"}:
            errs.append(f"{at}: keys id, geo, date, thumb only"); continue
        if not isinstance(x.get("id"), str) or not x["id"]: errs.append(f"{at}.id: a non-empty string")
        elif x["id"] in seen: errs.append(f"{at}.id: {x['id']!r} twice")
        else: seen.add(x["id"])
        g = x.get("geo")
        if not (isinstance(g, dict) and set(g) == {"lat", "lon"}
                and all(isinstance(g[c], (int, float)) and not isinstance(g[c], bool) for c in g)
                and -90 <= g["lat"] <= 90 and -180 <= g["lon"] <= 180):
            errs.append(f"{at}.geo: {{lat, lon}} in range")
        for key in ("date", "thumb"):
            if key in x and not isinstance(x[key], str): errs.append(f"{at}.{key}: a string")
    return errs

def _map_index(rep, u, auth, e):
    """spec.md §13 `map` (1.61): the index refuses a stranger, answers its shape with an ETag,
    and 304 to that tag."""
    k, mp = e["kind"], e["map"]["path"]
    st, _, _ = fetch(u + mp)
    rep.check(st == 401, f"{k} map index refuses a stranger", f"HTTP {st} unauthenticated")
    st, h, body = fetch(u + mp, auth)
    b = _json(rep, f"{k} map index", body) if st == 200 else None
    merr = map_index_errors(b) if b is not None else [f"HTTP {st}"]
    tag = h.get("ETag") if h is not None else None
    if not merr and not tag: merr.append("no ETag")
    if not rep.check(not merr, f"{k} map index matches spec.md §13 (1.61)", "; ".join(merr)): return
    st, _, body = fetch(u + mp, dict(auth, **{"If-None-Match": tag}))
    rep.check(st == 304 and not body, f"{k} map index answers 304 to its own ETag (1.61)", f"HTTP {st}")

def views(url, doc, rep, token=None):
    """spec.md §13 (1.13; random, histogram 1.14; filters 1.15; field filters, picture 1.16).
    Read-only: lists and details only, never an action or ask."""
    if "views" not in doc: return
    u = base_url(url)
    st, _, _ = fetch(u + doc["views"])
    rep.check(st == 401, "views refuses a stranger", f"HTTP {st} unauthenticated")
    if not token:
        rep.warn("views not checked", "pass --token (a person's hm-access token) to validate them"); return
    auth = {"Authorization": "Bearer " + token}
    st, _, body = fetch(u + doc["views"], auth)
    if not rep.check(st == 200, "views answers the person", f"HTTP {st}"): return
    v = _json(rep, "views", body)
    if v is None: return
    errs = views_errors(v, doc)
    if not rep.check(not errs, "views match hm-views.schema.json and spec.md §13", "; ".join(errs)): return
    from urllib.parse import quote
    for e in v["entities"]:
        if "map" in e: _map_index(rep, u, auth, e)
    for e in v["entities"]:
        k, lp = e["kind"], e["list"]["path"]
        st, _, _ = fetch(u + lp)
        rep.check(st == 401, f"{k} list refuses a stranger", f"HTTP {st} unauthenticated")
        st, _, body = fetch(u + lp + "?limit=3", auth)
        if not rep.check(st == 200, f"{k} list answers the person", f"HTTP {st}"): continue
        b = _json(rep, f"{k} list", body)
        if b is None: continue
        perr = page_errors(b, e)
        if not rep.check(not perr, f"{k} list page matches spec.md §13", "; ".join(perr)): continue
        if b["next"]:
            st, _, body = fetch(u + lp + "?limit=3&after=" + quote(b["next"]), auth)
            b2 = _json(rep, f"{k} list", body) if st == 200 else None
            rep.check(b2 is not None and not page_errors(b2, e), f"{k} list resumes from its own next", f"HTTP {st}")
        if e["list"].get("search"):
            st, _, body = fetch(u + lp + "?q=a&limit=3", auth)
            b2 = _json(rep, f"{k} search", body) if st == 200 else None
            rep.check(b2 is not None and not page_errors(b2, e), f"{k} list answers q=", f"HTTP {st}")
        if e["list"].get("random"):
            st, _, body = fetch(u + lp + "?order=random&limit=3", auth)
            b2 = _json(rep, f"{k} random", body) if st == 200 else None
            rerr = page_errors(b2, e) if b2 is not None else [f"HTTP {st}"]
            if b2 is not None and not rerr:
                if b2["next"] is not None: rerr.append("$.next: a random draw is one page, next is null")
                if len(b2["items"]) > 3: rerr.append(f"$.items: {len(b2['items'])} for limit=3")
            rep.check(not rerr, f"{k} list answers order=random (1.14)", "; ".join(rerr))
        if e["list"].get("order"):
            _order(rep, u, lp, auth, e, k)
        if e["list"].get("range"):
            st, _, body = fetch(u + lp, auth)
            _range(rep, u, lp, auth, e, k, (json.loads(body) or {}).get("items") or [] if st == 200 else [])
        if e["list"].get("histogram"):
            st, _, body = fetch(u + lp + "?histogram=month", auth)
            h = _json(rep, f"{k} histogram", body) if st == 200 else None
            herr = histogram_errors(h) if h is not None else [f"HTTP {st}"]
            if rep.check(not herr, f"{k} list answers histogram=month (1.14)", "; ".join(herr)) and h["buckets"]:
                month = h["buckets"][0]["key"]
                date = next(f["key"] for f in e["fields"] if f.get("role") == "date")
                st, _, body = fetch(u + lp + "?limit=3&until=" + month, auth)
                b2 = _json(rep, f"{k} until", body) if st == 200 else None
                uerr = page_errors(b2, e) if b2 is not None else [f"HTTP {st}"]
                if b2 is not None and not uerr:
                    late = [i["id"] for i in b2["items"] if isinstance(i.get(date), str) and i[date][:7] > month]
                    if late: uerr.append(f"items {late} are dated after {month}")
                    if not b2["items"]: uerr.append(f"nothing until {month}, the histogram counts {h['buckets'][0]['count']}")
                rep.check(not uerr, f"{k} list answers until={month} (1.14)", "; ".join(uerr))
            st, _, _ = fetch(u + lp + "?until=nope", auth)
            rep.check(st == 400, f"{k} list refuses a malformed until", f"HTTP {st}")
        for fl in e["list"].get("filters", []):
            if "path" not in fl:
                _field_filter(rep, u, lp, auth, e, fl, v["entities"], doc.get("app")); continue
            key = fl["key"]
            st, _, _ = fetch(u + fl["path"])
            rep.check(st == 401, f"{k} filter {key} refuses a stranger", f"HTTP {st} unauthenticated")
            st, _, body = fetch(u + fl["path"], auth)
            c = _json(rep, f"{k} filter {key}", body) if st == 200 else None
            cerr = filter_errors(c) if c is not None else [f"HTTP {st}"]
            if rep.check(not cerr, f"{k} filter {key} answers its choices (1.15)", "; ".join(cerr)) and c["items"]:
                st, _, body = fetch(u + lp + "?limit=3&" + key + "=" + quote(c["items"][0]["id"]), auth)
                b2 = _json(rep, f"{k} {key}", body) if st == 200 else None
                ferr = page_errors(b2, e) if b2 is not None else [f"HTTP {st}"]
                rep.check(not ferr, f"{k} list answers {key}= (1.15)", "; ".join(ferr))
            st, _, _ = fetch(u + lp + "?" + key + "=no-such-choice-0", auth)
            rep.check(st == 404, f"{k} list answers 404 for an unknown {key}", f"HTTP {st}")
            if "seen" in fl:   # 2.30: never called as the person, whose counts it would clear
                st, _, _ = fetch(u + fl["seen"], method="POST")
                rep.check(st in (401, 403), f"{k} filter {key} seen refuses a stranger", f"HTTP {st} unauthenticated")
        if e["list"].get("picture"):
            st, _, body = fetch(u + lp + "?q=a&match=picture&limit=3", auth)
            b2 = _json(rep, f"{k} picture", body) if st == 200 else None
            perr2 = page_errors(b2, e) if b2 is not None else [f"HTTP {st}"]
            if b2 is not None and not perr2 and b2["next"] is not None: perr2.append("$.next: picture guesses are one page")
            rep.check(not perr2, f"{k} list answers match=picture (1.16)", "; ".join(perr2))
            st, _, _ = fetch(u + lp + "?q=a&match=nope", auth)
            rep.check(st == 400, f"{k} list refuses a malformed match", f"HTTP {st}")
        if e["list"].get("near") and b["items"]:
            asked = [it["id"] for it in b["items"][:3]]
            st, _, body = fetch(u + lp + "?near=" + ",".join(quote(i) for i in asked), auth)
            n = _json(rep, f"{k} near", body) if st == 200 else None
            nerr = near_errors(n, asked) if n is not None else [f"HTTP {st}"]
            rep.check(not nerr, f"{k} list answers near= (1.41)", "; ".join(nerr))
            st, _, _ = fetch(u + lp + "?near=", auth)
            rep.check(st == 400, f"{k} list refuses an empty near", f"HTTP {st}")
        dp = e["detail"]["path"]
        st, _, _ = fetch(u + dp.replace("{id}", "no-such-item-0"), auth)
        rep.check(st == 404, f"{k} detail answers 404 for an unknown id", f"HTTP {st}")
        if b["items"]:
            iid = b["items"][0]["id"]
            st, _, body = fetch(u + dp.replace("{id}", quote(iid)), auth)
            if rep.check(st == 200, f"{k} detail answers {iid}", f"HTTP {st}: the list returned it"):
                d = _json(rep, f"{k} detail", body)
                if d is not None:
                    derr = item_errors(d, e) + ([] if d.get("id") == iid else [f"$.id: {d.get('id')!r}, asked for {iid!r}"])
                    rep.check(not derr, f"{k} detail matches spec.md §13", "; ".join(derr))
        else:
            rep.warn(f"{k} detail not checked", "the list is empty for this person")

def _field_filter(rep, u, lp, auth, e, fl, entities, app):
    """A field filter (spec.md §13, 1.16): the list at its first value carries that value."""
    from urllib.parse import quote
    k, key = e["kind"], fl["key"]
    f = next(x for x in e["fields"] if x["key"] == key)
    if f["type"] == "bool": val, want, bad = "true", True, "nope"
    elif f["type"] == "enum": val = want = f["choices"][0]; bad = "no-such-choice-0"
    else:
        of = next((x for x in entities if x["kind"] == f["of"]), None)
        if of is None:
            rep.warn(f"{k} filter {key} not checked", f"{f['of']} is not an entity of these views"); return
        st, _, body = fetch(u + of["list"]["path"] + "?limit=1", auth)
        first = (_json(rep, f"{f['of']} list", body) or {}).get("items") if st == 200 else None
        if not first:
            rep.warn(f"{k} filter {key} not checked", f"no {f['of']} for this person"); return
        val = first[0]["id"]; want = f"hm://{app}/{f['of']}/{val}"; bad = None
    st, _, body = fetch(u + lp + "?limit=3&" + key + "=" + quote(val), auth)
    b = _json(rep, f"{k} {key}", body) if st == 200 else None
    ferr = page_errors(b, e) if b is not None else [f"HTTP {st}"]
    if b is not None and not ferr:
        off = [i["id"] for i in b["items"] if key in i and i[key] != want]
        if off: ferr.append(f"items {off} do not carry {key}={val}")
    rep.check(not ferr, f"{k} list answers {key}={val} (1.16)", "; ".join(ferr))
    if bad:
        st, _, _ = fetch(u + lp + "?" + key + "=" + bad, auth)
        rep.check(st == 400, f"{k} list refuses a malformed {key}", f"HTTP {st}")
    else:
        st, _, _ = fetch(u + lp + "?" + key + "=no-such-item-0", auth)
        rep.check(st == 404, f"{k} list answers 404 for an unknown {key}", f"HTTP {st}")

# ---------------------------------------------------------------- the carried copy (spec.md §16, 1.29)

ETAG = re.compile(r'^"(0|[1-9][0-9]{0,17})"$')

def sync_doc_errors(doc, views_doc=None):
    """`sync` beside the rest of the document: its kinds are entities, and views' kinds when given."""
    s = doc.get("sync")
    if not s: return []
    kinds, errs = s["kinds"], []
    if not kinds: errs.append("sync.kinds is empty: name the kinds carried whole")
    if len(set(kinds)) != len(kinds): errs.append("sync.kinds names a kind twice")
    if set(kinds) - set(doc.get("entities") or []): errs.append("sync.kinds names a kind not in entities")
    if views_doc is not None and set(kinds) - {e["kind"] for e in views_doc.get("entities", [])}:
        errs.append("sync.kinds names a kind the views do not declare")
    ids = [c.get("id") for c in s.get("offline") or [] if isinstance(c, dict)]
    if len(set(ids)) != len(ids): errs.append("sync.offline names a class twice")
    for i, c in enumerate(s.get("offline") or []):
        if isinstance(c, dict): errs += _text_errors(c.get("label"), f"sync.offline[{i}].label")
    for k, d in (s.get("window") or {}).items():
        if k not in kinds: errs.append(f"sync.window.{k}: not a carried kind")
        if not (_rev(d) and d >= 1): errs.append(f"sync.window.{k}: a number of days, at least 1")
        elif views_doc is not None:
            e = next((e for e in views_doc.get("entities", []) if e["kind"] == k), None)
            if e and not any(f.get("role") == "date" for f in e.get("fields", [])):
                errs.append(f"sync.window.{k}: the kind has no field with role date to age it by (2.25)")
    return errs

STAGE_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
ISO_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

def stage_errors(s, at="$"):
    """A Stage (spec.md §16, 1.33): {id, sha256, bytes, mime, name, expires, attached}."""
    errs = _keys(s, ("id", "sha256", "bytes", "mime", "name", "expires", "attached"), (), at)
    if errs: return errs
    if not (isinstance(s["id"], str) and STAGE_UUID.match(s["id"])): errs.append(f"{at}.id: a lowercase UUID")
    if not (isinstance(s["sha256"], str) and SHA256.match(s["sha256"])): errs.append(f"{at}.sha256: 64 lowercase hex")
    if not _rev(s["bytes"]): errs.append(f"{at}.bytes: a non-negative integer")
    if not (isinstance(s["mime"], str) and FILE_MIME.match(s["mime"])): errs.append(f"{at}.mime: type/subtype")
    if not (isinstance(s["name"], str) and s["name"]): errs.append(f"{at}.name: a filename")
    if not (isinstance(s["expires"], str) and ISO_UTC.match(s["expires"])): errs.append(f"{at}.expires: ISO 8601 UTC")
    if s["attached"] is not None: errs += uri_errors(s["attached"], f"{at}.attached")
    return errs

def _rev(v): return isinstance(v, int) and not isinstance(v, bool) and v >= 0

def resource_errors(r, at, classes=None):
    """A Resource (spec.md §16): {path, sha256, bytes, mime, optional}, and from 2.25 `class` with
    `at`. classes, when given, is the declared `sync.offline` ids."""
    errs = _keys(r, ("path", "sha256", "bytes", "mime", "optional"), ("class", "at"), at)
    if errs: return errs
    if ("class" in r) != ("at" in r): errs.append(f"{at}: `class` and `at` come together (2.25)")
    elif "class" in r:
        if classes is not None and r["class"] not in classes: errs.append(f"{at}.class: {r['class']!r} is not one of sync.offline")
        if r["at"] is not None and not (isinstance(r["at"], str) and ISO_UTC.match(r["at"])): errs.append(f"{at}.at: ISO 8601 UTC, or null")
        if r["optional"] is not True: errs.append(f"{at}.optional: true on a Resource with a class, so an older client may leave it")
    if not _rel_value(r["path"]): errs.append(f"{at}.path: relative to the base")
    if not (isinstance(r["sha256"], str) and SHA256.match(r["sha256"])): errs.append(f"{at}.sha256: 64 lowercase hex")
    if not _rev(r["bytes"]): errs.append(f"{at}.bytes: a non-negative integer")
    if not (isinstance(r["mime"], str) and FILE_MIME.match(r["mime"])): errs.append(f"{at}.mime: type/subtype")
    if not isinstance(r["optional"], bool): errs.append(f"{at}.optional: a boolean")
    return errs

def change_errors(c, at, app=None, kinds=None, entities=None, as_of=None, classes=None):
    """A Change: an item {uri, rev, item, resources} or a tombstone {uri, rev, deleted, reason?}."""
    if not isinstance(c, dict): return [f"{at}: expected an object"]
    errs = (_keys(c, ("uri", "rev", "deleted"), ("reason",), at) if "deleted" in c
            else _keys(c, ("uri", "rev", "item", "resources"), (), at))
    if errs: return errs
    errs += uri_errors(c["uri"], f"{at}.uri", app)
    if not _rev(c["rev"]): errs.append(f"{at}.rev: a non-negative integer")
    elif as_of is not None and c["rev"] > as_of: errs.append(f"{at}.rev: {c['rev']} is after as_of {as_of}")
    if errs: return errs
    kind, iid = URI.match(c["uri"]).group(2, 3)
    if kinds is not None and kind not in kinds: errs.append(f"{at}.uri: {kind!r} is not a carried kind")
    if "deleted" in c:
        if c["deleted"] is not True: errs.append(f"{at}.deleted: true, or no deleted key")
        if "reason" in c and c["reason"] != "revoked": errs.append(f"{at}.reason: revoked")
        return errs
    if not isinstance(c["resources"], list): errs.append(f"{at}.resources: expected an array")
    else:
        for i, r in enumerate(c["resources"]): errs += resource_errors(r, f"{at}.resources[{i}]", classes)
    if entities and kind in entities:
        errs += item_errors(c["item"], entities[kind], f"{at}.item")
        if isinstance(c["item"], dict) and c["item"].get("id") != iid: errs.append(f"{at}.item.id: not the uri's id {iid!r}")
    elif not isinstance(c["item"], dict): errs.append(f"{at}.item: an object")
    return errs

def sync_page_errors(body, app=None, kinds=None, entities=None, classes=None):
    errs = _keys(body, ("as_of", "scope", "next", "changes"), ())
    if errs: return errs
    if not _rev(body["as_of"]): errs.append("$.as_of: a non-negative integer")
    if not (isinstance(body["scope"], str) and body["scope"]): errs.append("$.scope: an opaque non-empty string")
    if not (body["next"] is None or isinstance(body["next"], str) and body["next"]):
        errs.append("$.next: an opaque non-empty string, or null on the last page")
    if not isinstance(body["changes"], list): return errs + ["$.changes: expected an array"]
    uris = [c.get("uri") for c in body["changes"] if isinstance(c, dict)]
    if len(set(uris)) != len(uris): errs.append("$.changes: a uri repeated in one page")
    as_of = body["as_of"] if _rev(body["as_of"]) else None
    for i, c in enumerate(body["changes"]): errs += change_errors(c, f"$.changes[{i}]", app, kinds, entities, as_of, classes)
    return errs

def sync(url, doc, rep, token=None):
    """spec.md §16 (1.29). Walks, never an action; with sync.stage (1.33) it stages one synthetic file and deletes it."""
    if "sync" not in doc: return
    u, app, path = base_url(url), doc["app"], doc["sync"]["url"]
    st, _, _ = fetch(u + path)
    rep.check(st == 401, "sync refuses a stranger", f"HTTP {st} unauthenticated")
    if not token:
        rep.warn("sync not checked", "pass --token (a person's hm-access token) to walk it"); return
    auth = {"Authorization": "Bearer " + token}
    v = None
    if "views" in doc:
        st, _, body = fetch(u + doc["views"], auth)
        v = _json(rep, "views", body) if st == 200 else None
    errs = sync_doc_errors(doc, v)
    if not rep.check(not errs, "sync declaration matches spec.md §16", "; ".join(errs)): return
    kinds = set(doc["sync"]["kinds"])
    entities = {e["kind"]: e for e in (v or {}).get("entities", []) if e["kind"] in kinds}
    classes = {c["id"] for c in doc["sync"].get("offline") or []}
    from urllib.parse import quote

    def walk(since):
        q, seen, as_of, n = f"?limit=2{'' if since is None else f'&since={since}'}", set(), None, 0
        while True:
            st, _, body = fetch(u + path + q, auth)
            b = _json(rep, "sync page", body) if st == 200 else None
            perr = sync_page_errors(b, app, kinds, entities, classes) if b is not None else [f"HTTP {st}"]
            if b is not None and not perr:
                if as_of is None: as_of = b["as_of"]
                elif b["as_of"] != as_of: perr.append(f"$.as_of moved from {as_of} to {b['as_of']} within one walk")
                if b["next"] in seen: perr.append("$.next: repeated, a walk that never ends")
            if perr: return rep.fail(f"sync {'snapshot' if since is None else 'since'} page matches spec.md §16", "; ".join(perr))
            n += len(b["changes"])
            if b["next"] is None:
                rep.ok(f"sync walks {'a snapshot' if since is None else f'since={since}'} to its end ({n} changes, as_of {as_of})")
                return as_of
            seen.add(b["next"]); q = "?limit=2&after=" + quote(b["next"])

    as_of = walk(None)
    if as_of is None: return
    walk(as_of)
    st, _, _ = fetch(u + path + f"?since={as_of + 10**9}", auth)
    rep.check(st == 410, "sync answers 410 for a since ahead of the log", f"HTTP {st}")
    st, _, _ = fetch(u + path + "?since=abc", auth)
    rep.check(st == 400, "sync answers 400 for a malformed since", f"HTTP {st}")
    if "stage" in doc["sync"]: stage(u, doc["sync"]["stage"], rep, auth)

def stage(u, path, rep, auth):
    """spec.md §16 Staged files (1.33): the probe stages a synthetic file under a fresh UUID, repeats
    it, sends other bytes under the UUID, reads it back, deletes it and reads it again. Attaches
    nothing, and leaves nothing: the stage is deleted at the end (and expires anyway)."""
    import uuid
    uid = str(uuid.uuid4()); url = u + path.rstrip("/") + "/" + uid

    def put(data, sha=None):
        b = "contract-check-" + uuid.uuid4().hex
        body = (f'--{b}\r\nContent-Disposition: form-data; name="sha256"\r\n\r\n{sha or hashlib.sha256(data).hexdigest()}\r\n'
                f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="probe.txt"\r\nContent-Type: text/plain\r\n\r\n').encode() \
               + data + f"\r\n--{b}--\r\n".encode()
        st, _, out = fetch(url, {**auth, "Content-Type": "multipart/form-data; boundary=" + b}, "PUT", body)
        return st, _json(rep, "stage", out) if out else None

    st, _, _ = fetch(url, method="PUT", data=b"")
    rep.check(st == 401, "stage refuses a stranger", f"HTTP {st} unauthenticated")
    first, other = b"hm contract-check stage probe\n", b"hm contract-check stage probe, other bytes\n"
    st, a = put(first)
    if not rep.check(st == 201, "stage stores a new file (201)", f"HTTP {st}"): return
    errs = stage_errors(a)
    if not rep.check(not errs and a["id"] == uid and a["attached"] is None and a["bytes"] == len(first)
                     and a["sha256"] == hashlib.sha256(first).hexdigest(), "stage answers a Stage (spec.md §16)", "; ".join(errs) or "id, bytes, sha256 or attached differ"):
        fetch(url, auth, "DELETE"); return
    st, b = put(first)
    keep = lambda x: {k: v for k, v in (x or {}).items() if k != "expires"}   # a repeat PUT may move expires
    rep.check(st == 200 and keep(b) == keep(a), "stage answers the same Stage for the same UUID and bytes (200)", f"HTTP {st}")
    st, b = put(other)
    rep.check(st == 409 and isinstance(b, dict) and keep(b.get("stage")) == keep(a), "stage refuses other bytes under the UUID (409 with the Stage)", f"HTTP {st}")
    st, _ = put(first, "0" * 64)
    rep.check(st == 400, "stage refuses a sha256 that does not match the bytes (400)", f"HTTP {st}")
    st, _, out = fetch(url, auth)
    rep.check(st == 200 and keep(_json(rep, "stage", out)) == keep(a), "stage reads back (200)", f"HTTP {st}")
    st, _, _ = fetch(url, auth, "DELETE")
    rep.check(st == 204, "stage deletes an unattached stage (204)", f"HTTP {st}")
    st, _, _ = fetch(url, auth)
    rep.check(st == 404, "stage is gone after the delete (404)", f"HTTP {st}")
