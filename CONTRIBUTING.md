# Contributing

## What you can do

- **Use it**: run, change, share and sell it under the [MIT licence](LICENSE). Keep the licence text with it.
- **Report a problem or ask for a feature**: open an issue. Remove names, addresses and keys from logs first.
- **Send a change**: fork the repository and open a pull request. For a larger change open an issue first.
- **Report a security problem**: privately, as [SECURITY.md](SECURITY.md) describes, never in an issue.

Only the maintainers merge. The checks of a first pull request start after a maintainer allows them; a pull
request is merged when they are green and the change fits the project, or closed with the reason. What you
send is published under the same licence.

## Run the tests

```sh
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest -q
HMTRIP_BASE_PATH=/hmtrip .venv/bin/python -m pytest -q
```

The second run checks the app mounted under a path, as HMC serves it. Some tests need tools that
are in the image only; [docs/development.md](docs/development.md) shows how to run those too.

## Make a change

- Every change moves `VERSION` by one position (`x.yy.z`: technology, feature, fix; the middle
  part always has two digits) and resets the ones below it.
- Add one plain line to `CHANGELOG.md`.
- Check with `vendor/hmkit/tools/version-check . origin/main`.
- Use invented data only: no real person, booking, address or document in a test, fixture or
  screenshot. `tools/make_fixtures.py` makes the synthetic documents the tests use.
- Translations: the interface is in English, German and Russian, one JSON file each in `app/i18n/`.
- A test pins behaviour that can break again, not a one-time fix.

To report a vulnerability, see [SECURITY.md](SECURITY.md).
