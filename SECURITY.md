# Security policy

## Reporting a vulnerability

Use GitHub's private **Report a vulnerability** form on the repository's **Security** tab. Do not
open a public issue for anything that lets someone read data they should not.

## Supported versions

Only the newest release gets fixes.

## What HMTrip protects

HMTrip holds a household's tickets, bookings and notes: names, dates, booking numbers, barcodes.

- Every route checks HMC's sign-in token inside the app. A path that bypasses the reverse proxy
  gets no free pass. No token is refused with 401, and no entry for this app in it with 403.
- A trip a person is not on answers 404, as if it did not exist.
- HMC's own token reaches only backup, reset, events and people.
- `/metrics` answers private callers only, and refuses any request that carries
  `CF-Connecting-IP`. `HMTRIP_METRICS_TOKEN` admits a remote scraper.
- The Google Places key is stored sealed with `HMTRIP_SECRET` and never shown again.
- Documents stay on the server by default. A hosted model is an explicit choice made in HMC.
- Photo-library images are proxied by HMTrip, so the library's address and key never reach a phone.

## Accepted

- Access is per trip: a person on a trip sees everything filed in it.
- Administrators manage the household's travellers.
- If a hosted model is chosen, the text of the documents sent to it leaves the server.
- Copies do not un-copy: what a device already holds cannot be recalled.
