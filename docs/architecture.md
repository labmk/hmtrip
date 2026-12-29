# HMTrip architecture

## Context

- **HMC** installs and runs it, issues the sign-in token, holds its settings, people and model
  purposes, delivers `ingest`, backs it up and draws its menu.
- **People** use the server-rendered web app (it works without JavaScript; a service worker
  carries trips offline), HMobile and HMDroid through `views` and `sync`.
- **Models** through purposes: `text.extract` (path B, and the labels on a deal) and `text.ask`
  (phrasing an answer). Every call goes to HMC's gateway `POST /_hmc/ai/run` through the vendored
  `hmai.py` client: the job is the document's hash, the note's id, the deal's id or the question,
  and HMC picks the model, climbs its ladder when the app's own check of an answer fails
  (`extract/llm.py`), holds the provider's key and meters the call. The app holds no key and no
  provider request; a purpose that is off in HMC leaves the deterministic readers and the
  structured answer in charge. Embeddings and OCR stay in the app.
- **Outside services**, each off until enabled: map tiles, weather, Google Places, live
  departures, deal feeds, an Immich photo library. Google Places is asked in the background only, for live trips;
  its answer (hours, coordinates, whether one eats there) is the cache `place_info`, and coordinates a document
  carries win over it.
- **Weather** reads one provider choice from HMC. Free weather requires explicit acceptance,
  commercial requests use only the customer endpoints, and self-hosted requests use the configured
  base address. A customer key stays in memory. An unavailable customer archive leaves the
  forecast visible, with attribution on the timeline and stay details.

## Building blocks

| Module | Does |
|---|---|
| `web.py`, `pages.py`, `ui.py` | HTTP surface and server-rendered pages |
| `bars.py`, `trip_page.py`, `static/bars.*` | The controls around every page; the open trip's sections and search |
| `ingest.py`, `filenames.py`, `exif.py` | Store originals by content hash, queue extraction |
| `extract/` | Path A (`kitinerary-extractor`, wallet passes), path B (two-pass model extraction) |
| `reference/`, `refs.py`, `places.py` | Station and airport codes to names and zones, offline |
| `records.py`, `dedupe.py`, `people.py` | Reconciliation per field, one record per booking, one row per traveller |
| `travellers.py` | The household-level person behind a traveller on trips; contract `people` |
| `trips.py`, `timeline.py` | Trip identity and assignment; the timeline, durations, gaps |
| `export/` | The PDF kit (hand-written PDF writer), calendar, map SVG, pass barcodes |
| `ask.py`, `intents.py`, `notes.py` | Questions over the trip; notes and Tell the AI |
| `views.py`, `sync.py`, `stage.py`, `api_v1.py` | Native views, the carried copy, staged files, the upload API |
| `moves.py`, `outside.py` | What changed since a walk: writes counted per trip, files read outside the database |
| `widgets.py` | Contract `widgets`: the next trip `stat` (countdown, then next leg, with the places around the stay of the day) and the next legs `list`, both role `trip` |
| `routing.py`, `feed.py` | HMC `ingest`, `resolve`, `search`, `events` |
| `photos.py`, `immich.py`, `thumbs.py`, `photocopy.py` | Photos, local or in Immich, and the files a phone keeps |
| `deals.py`, `weather.py`, `gplaces.py`, `live.py` | Optional outside services |
| `menu.py`, `plugins.py` | HMC's menu nodes: Plugins, status, trip membership, recent extractions; the plugin values |
| `sso.py`, `hmstate.py`, `settings_store.py`, `accounts.py` | Token verification; settings and people from HMC |
| `snapshots.py`, `portability.py`, `db.py` | Backup snapshot and restore; SQLite with numbered migrations |
| `metrics.py` | One list of metric names, rendered at `/metrics` |
| `static/carry.js` | The carried copy and the outbox in the browser |

## Data and storage

- `/data`: `hmtrip.sqlite` (WAL), `backups/`. `/storage`: the originals, content-addressed, plus
  `.stages/` and `.cache/` (regenerable).
- **Originals are the source of truth**, stored once by sha256; every extraction is derived and
  re-runnable.
- **Every extracted value is a row** in `item_fields` with its path and confidence. The winner is
  chosen at read time, `human > reference > machine > llm`, and the losers stay visible. A wide
  table would make losing a field the silent default.
- The reference layer speaks only when the machine value is absent or a bare code. A date-only
  value never displaces a timestamp for the same day, unless a person typed it.
- The Deals day boundary follows HMC’s household time zone. The app uses the home’s time zone
  if that setting is empty and the server’s local day if neither zone is available.
- Every local time is stored with its zone; a duration converts both sides to UTC before
  subtracting. What is shown is the wall clock on the ticket.
- A scheduled service is identified by its number and the day it runs; an ad-hoc transfer keeps
  its minute. Several seats are one booking with a seat list.
- `users` rows stay because trips, memberships, deals and photo keys are keyed by them; a row is
  found by HMC's `sub`, its role rewritten from the level.
- `persons` is one appearance of a human on one trip; `traveller` is the human, one per folded
  name across trips (`persons.traveller_id`), `proposed`, `bound` to an HMC household handle or
  `ignored`. `traveller_key` keeps every spelling a traveller has been known by, so a rename or a
  merge does not let the old spelling propose the same human again. `persons.user_id` stays the
  app account; the traveller's `handle` is the household binding.
- Household people are synced into `traveller` (bound) at every read of App state and every read
  of `people`; a proposed traveller whose key matches a household display binds to it. Rename
  rewrites `persons.name` on every trip; an ignored traveller keeps its rows and shows no name.
- A document id is never reused (AUTOINCREMENT), so an old receipt never opens a newer file.

## Extraction

- **Both paths run on every document**, as peers. Path A reads barcodes (IATA BCBP, UIC 918.3),
  wallet passes and JSON-LD to the second; path B reads prose, which about half of what a family
  receives is.
- Path B classifies first, then extracts against a schema narrowed to those kinds; every field is
  required and nullable, and document validity fields are named `doc_valid_*` so stay dates do not
  land there.
- A wallet pass's times are local wall time despite the `Z` (`ignoresTimeZone`); its barcode is
  encoded with the pass's stated `messageEncoding`.
- Scans are read by Tesseract; `ocr` is not declared, since the household reader was not measured
  on travel documents.
- `none` turns path B off; barcodes, passes and structured confirmations still fill a trip.

## Trips and the timeline

- Trip identity is month, year and country. Assignment is by date range; overlapping trips go to
  the tray rather than a guess. Archived trips take no new documents.
- `timeline.clock_span()`, `duration_text()` and `nights()` are the only definitions; every
  renderer (page, kit, digest) uses them. A connector prints no duration: it spans a gap.
- `people.attach()` is the only writer of `item_persons` and consolidates travellers there.

## The pages

- The controls follow hmkit `design/maui.md`: the same places in Timeline, Map and Documents.
  `bars.bars()` is the only writer of a header.
- Sections, options and tabs are links and `<details>`; `static/bars.js` adds what a link cannot do
  (the day on top, Today, the kept scroll place, search as the person types). With no script the
  dialogs are part of the page.
- A warning is drawn in its day, in the order the page has, and numbered so; the bot and the kit print
  `Gap.message`.
- `/map` takes the size of its box and plans the picture for it, clear of the bars; its ground comes from
  `/tile/{z}/{x}/{y}` as the view moves, through the server's own tile cache. Without a size it is the
  carried copy's picture, tiles inside.
- Two choices of this app: the line under the name is the trip's days, or the day on top while
  scrolling, because the tabs already name the trip; the offline page keeps its own list, because it is
  drawn from the carried copy with no server.

## The kit

- Originals are appended, never re-rendered: a barcode rasterised at a lower DPI is refused at the
  gate. Progressive JPEGs are transcoded losslessly with `jpegtran`.
- The PDF writer is stdlib only, with an embedded CID font and a ToUnicode map so search and copy
  work. It is built once per content and cached, with no clock in it, so a sync walk neither
  rebuilds it nor moves a revision.

## The carried copy and the outbox

- `GET api/hm/sync` walks a per-person revision log: a snapshot, then changes since a cursor,
  paged. Revisions are observed by rendering, not bumped per write path, so no writer is missed.
- A walk renders only the trips that moved since the person's last walk. Triggers count the writes per
  trip (`moves.py`), the forecast and tile caches name the files they read (`outside.py`), and the day,
  HMC's settings and the reader are compared. The first walk after a start renders every trip.
- A new table goes into `moves.py`, as counted or as not carried with the reason; a test asks for it.
- Sharing brings items in; unsharing sends `revoked` tombstones, kept 90 days. A cursor older than
  the floor, or ahead of the counter after a restore, is 410 and the client takes a snapshot.
- Every views action takes `Idempotency-Key`; edits and deletes take `If-Match` (412 with the
  current item, 410 with the tombstone). Files go first to `PUT api/hm/stage/<uuid>`, safe to
  repeat; an action names its stages and is all or none.
- The browser commits a walk only with the last page and every required file, hash checked. One
  database per account; sign-out deletes it. Offline writes wait in the outbox and are sent in
  order before every walk. A 412 is sent again over the revision it names, at most three times (the
  latest change wins); another 4xx stops with the draft kept.
- The service worker is network-first with a deadline: after a few seconds without an answer it
  serves the shell, because network-first with no deadline is network-only on a dropped link.
- Carried: trips with kit, calendar, map, records, gaps, notes, documents with originals, rendered
  pages and search text, passes, photos. Network only: the live board, weather, ask.
- A photo's files fall into three classes the person budgets on the phone: thumbnails, screen size,
  originals and videos. A file is named only once `photocopy.py` holds and has hashed it, on a thread a
  walk wakes, so a walk never waits for a renderer or for Immich.
- An Immich album is read again when its last read is an hour old; its thumbnails and previews are kept
  in `/data/photos`, a cache. Its originals and videos stay network reads. The browser copy keeps no
  photo file: it has no budget to set.

## Plugins

What the app reads from or asks of a third party is set up once for the household, by the admin, in the app's
menu: a top-level group with `place: plugins`, which HMC draws in the app's card under Plugins. The values are the
app's own rows, not HMC settings, so the code that uses a value is the code that checks it: the Google Places key
(a `form` with a write-only secret input and a Check command that asks Google and answers what it said) and the
deal feeds (a `resource` with create, edit and remove). The key is sealed with `HMTRIP_SECRET`; a form never reads
it back and an empty one keeps it. A feed list that is empty is Deals off. An earlier HMC setting of either, while it is still declared, is read
once at the first copy of HMC's state, behind a mark that keeps a removed value from coming back.

## Interfaces

- Contract level in `app/web.py`. Declares `settings` (`INSTANCE_SETTINGS`), `menu`,
  `admin.backup`, `ingest` (hints booking, ticket; `into` a trip; resumable; `scan`; PDFs, images, passes
  and readable UTF-8 `text/plain`, stored as `.txt`; staged attach keeps `routing.ATTACH`), `resolve`,
  `search`, `events`, `views`, `people`, `sync` with `stage`, `observability`, the `text.extract` and
  `text.ask` purposes with `ai.gateway`.
- **Instance-clean** (hmkit contract 2.23): HMC may run the image twice under two names.
  `mount.NAME` (the base path's name, `hmtrip` standalone) is the contract's `app`, the token's
  apps entry, the HMC app key's name, every `hm://<name>/` URI, the service worker's cache and the
  carried copy's storage prefix; nothing writes the literal. `mount.DISPLAY` (`HMTRIP_DISPLAY_NAME`,
  set by HMC) names the web manifest. `tests/test_mount.py` runs it as `/hmtripanna`.
- `profile`: the document declares `["birth_date"]` (contract 2.11); HMC's App state then carries
  `birth_date` (YYYY-MM-DD or null) on each household entry.
- `people`: `GET api/hm/people` answers `{label: "trips", people}` (id, name, handle, state, count
  of trips); `PUT api/hm/people/<id>` takes `name`, `handle` (a bound handle merges into it) and
  `state`. HMC's token only.
- `api/v1`: trips, a trip's timeline, document and photo uploads for a native client; errors are
  `{"error": "text"}`.
- Access: the `apps` claim on every request; no entry is 403, no token 401 (a page goes to HMC's
  sign-in). HMC's own token reaches only backup, reset, events and `people`. A trip a person is not
  on is 404.
- `/metrics` admits a caller only if no address the request carries is global, and refuses any
  request with `CF-Connecting-IP`; the refusal is 404. `HMTRIP_METRICS_TOKEN` admits a remote
  scraper.

## Quality rules

- No identity-document vault: passports stay in the password manager; trip-scoped document
  references are allowed.
- Documents stay home by default; a hosted model is an explicit choice.
- No house's details as code defaults (Immich address, calendar UID host).
- Never drop a field an extractor produced.
- The test corpus is synthetic; real documents never enter git.
- The image builds with no network.
