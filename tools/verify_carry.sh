#!/bin/sh
# The carried copy and its outbox in Chromium and WebKit (tools/verify_carry.py), with the
# origin STOPPED for the offline phases: a browser's offline switch does not
# reach the service worker's fetches.
#
#   tools/verify_carry.sh <container> <base-url> <handle> <out-dir>
#
# The container is a scratch instance holding what verify_carry.py's docstring
# lists; it is stopped and started here, so never point this at a live one. It must trust
# tools/shot_auth.py's key (`python tools/shot_auth.py env` prints its HMTRIP_HMC_JWKS/AUD),
# and the sign-out phase needs HMC's /_hmc/logout in front of it, which a scratch one lacks.
set -eu
C=$1 BASE=$2 USER=$3 OUT=$4
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$OUT/profile"
up() { podman start "$C" >/dev/null; for i in $(seq 30); do
       curl -fsS "$BASE/health" >/dev/null 2>&1 && return; sleep 1; done; echo "origin never came up"; exit 2; }
run() { podman run --rm --network host -v "$HERE:/tools:ro" -v "$HERE/../vendor/hmkit/tools:/hmtoken:ro" -v "$OUT:/out:Z" \
          -v "$OUT/profile:/profile:Z" -e SHOT_USER="$USER" \
          -e SHOT_BASE="$BASE" -e ENGINE="$1" -e MODE="$2" -e DIRECT="${3:-0}" \
          mcr.microsoft.com/playwright/python:v1.49.0-jammy \
          sh -c "pip install -q playwright==1.49.0 2>/dev/null; python /tools/verify_carry.py" || FAIL=1; }
FAIL=0
# WebKit in the playwright image keeps nothing in Cache Storage, so its worker
# has no shell to fall back to; its offline phases load /offline directly with
# the origin up (verify_carry.py's docstring).
rm -rf "$OUT/profile/chromium" "$OUT/profile/webkit"
up; run chromium sync
podman stop -t 2 "$C" >/dev/null; run chromium offline
up; run chromium change
run chromium hang
podman stop -t 2 "$C" >/dev/null; run chromium offline
run chromium write
up; run chromium send
run chromium signout
run webkit sync
run webkit offline 1
run webkit change
run webkit offline 1
run webkit write 1
run webkit send
run webkit signout
exit $FAIL
