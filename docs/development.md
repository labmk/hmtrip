# Developing HMTrip

## Setup

```sh
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
python3 tools/build_reference.py          # station and airport lookup, gitignored
.venv/bin/python -m pytest -q             # path B skipped without a model
HMTRIP_BASE_PATH=/hmtrip .venv/bin/python -m pytest -q
```

`kitinerary-extractor`, poppler and `cjpeg` are in the image, not on the host, so the host skips
whole files. Run the suite in the image as well:

```sh
podman build -t localhost/hmtrip:vNNNN .
podman run --rm -v $PWD/tests:/app/tests:ro localhost/hmtrip:vNNNN \
  sh -c "pip install -q pytest httpx && cd /app && python -m pytest -q tests"
```

## Tests

- The corpus is synthetic (`tools/make_fixtures.py`): invented bookings, real public station codes
  so code resolution is tested for real. Real documents may sit in `tests/fixtures/private/`
  (gitignored); the same assertions then run against real barcodes.
- The suite runs with every outside service off (`tests/conftest.py`).
- The web fixture drains its ingest queue before the next test replaces its database.
- `tests/test_acceptance.py` checks booking import behaviour with regression fixtures.

## Render harnesses

`tools/shot_*.py` and `tools/verify_*` drive Chromium and WebKit against a running instance; the
Playwright image needs `pip install playwright` at run time. WebKit drops a `Secure` cookie on
http, so the instance runs with `HMTRIP_INSECURE_COOKIE=1`.

A harness needs an instance that contains what it checks:

| Harness | The instance must have |
|---|---|
| `shot_start` | no trips |
| `shot_cards` | a trip with two or more records, a PDF or image on a record, two or more warnings |
| `shot_bars` | nothing: it runs the app itself with invented trips |
| `shot_folds` | an admin account |
| `shot_deals` | a trip and a flight or train deal |
| `verify_carry.sh` | two trips, the second with two records, a document with rendered pages; a scratch container only |

Seed the way a person would: sign in, start a trip, upload the synthetic fixtures. Point a new
harness at the previous image first: a check that passes on both checks nothing. Assert the
invariant, not the structure.

## Languages

One JSON per language in `app/i18n/`; `en.json` is the key list. The native views use
English, Russian and German labels. The journey add and edit forms supply German input labels
and keep their English fallback strings and submitted field keys.

## CI

The checks run before the release workflow builds native Linux amd64 and arm64 images.
On main, the workflow publishes one release tag with both architectures and the app's
`hm.deploy` label. The HMC App Store selects the host's architecture.

## Release

Move `VERSION` on every change (`vendor/hmkit/tools/version-check`), add one line to
`CHANGELOG.md`. The image tag is the version without dots.

## README screenshot

In the app's test environment, install Playwright and its Chromium. With HMKit checked out beside
this repository, run `python3 ../hmkit/tools/readme_shot.py docs/fixtures/readme.py` to replace
`docs/images/main.png` using the local English fixture.
