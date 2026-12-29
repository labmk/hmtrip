# Running HMTrip

## Install

From HMC's App Store page. `hm-deploy.json` is the app's half: port 3000, `/health`, the `data`
and `storage` volumes, a read-only root with a `/tmp` tmpfs, limits, the uid and the probe. HMC
generates `HMTRIP_SECRET`. The app refuses to start without `HMTRIP_HMC_URL` and
`HMTRIP_HMC_APP_KEY`; it serves at once and takes HMC's first settings copy on a thread. The same
two variables reach HMC's AI gateway, so a model call needs nothing more and no provider key is set
here.

## Configuration

- Settings are HMC's, under Apps, HMTrip: model purposes (`ai_extract`, `ai_ask`; HMC holds the provider keys and
  the ladder), map tiles, weather, home, deal region and airports. A change reaches the app the moment HMC saves it.
- Plugins are the app's own, in HMC's page of HMTrip under Plugins: the Google Places key and the deal feeds. They
  are rows of the app's database (`plugin`, `plugin_feed`), so they travel with its backup. The key is sealed with
  `HMTRIP_SECRET`, the same deploy secret as the Immich keys: a restored backup under a new secret keeps the feeds
  and asks for the key again, and Plugins says so. Without `HMTRIP_SECRET` a key is refused, never stored in the clear.
- People and their level are HMC's People. Trip membership is visible in HMC's menu for HMTrip.
- For weather, choose the provider in **Apps → HMTrip** and enable **Show trip weather**. Accept
  the terms there for the free, non-commercial service. For commercial use, enter an Open-Meteo
  key in the HMTrip Plugins card or set the HTTP or HTTPS base address of a self-hosted server.
  HMC seals the key and records who accepted the free-service terms and when.
- `HMTRIP_LLM`: `none` or empty switches path B off until HMC holds the purpose; otherwise it is on
  and HMC chooses the model.
- `HMTRIP_IMMICH_URL`, `HMTRIP_IMMICH_WEB`: empty by default; set them to use a photo library.
- `HMTRIP_PASSKEY_RP` names the host used in calendar UIDs and the live-departures User-Agent.
- `HMTRIP_METRICS_TOKEN`: a bearer token for a remote scraper; unset admits nobody remote.
- `HMTRIP_BACKUP_KEEP`, `HMTRIP_BACKUP_DIR`: routine snapshots kept, and where.
- `HMTRIP_INSECURE_COOKIE=1` is for a WebKit test browser on http only; never in a deployment.

## Backup and restore

- HMC calls `POST api/admin/hmc/backup`, then backs up the app's directory. A snapshot is the
  database through `VACUUM INTO` plus `manifest.json`, one `.tar.gz` in `/data/backups`, written
  aside, fsynced and renamed before the 201; a second at once is 409. The originals in `/storage`
  are backed up as files.
- A snapshot taken before a pending schema migration is kept outside the routine count. Its
  manifest names the new version, so an older build refuses it; rolling back means putting its
  database back by hand.
- By hand: `python -m app.snapshots snapshot` inside the container.
- No restore route: HMC puts the directory back before the first start; `portability.restore`
  reads a snapshot.

## Monitoring

- `/health` answers 200 when the app serves, also with path B off.
- `/metrics` for private callers: entity counts, queue depth and the age of its oldest job,
  storage, extraction outcomes. `observability` names the families HMC's dashboard draws
  (`OBS_SERIES` in `app/web.py`).
- HMC's menu shows the recent extractions.

## Upgrade

HMC updates the image by tag after a snapshot; migrations run on start.

An installation that previously showed weather starts with weather off. An administrator
configures a provider and turns it on in HMC.

## Retired

The Telegram bot and the Immich connection were switched off by removing their way in; the code
stays. Turning either on again is a deliberate change.
