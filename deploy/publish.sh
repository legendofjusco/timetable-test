#!/bin/bash
# Publish the built site to Cloudflare Pages. The nightly job runs this (it's the deploy command in config.json).
# Layout on the web:  neon-avocado.com/transit/...  is Timetable Test;  neon-avocado.com/  sends visitors there for now.
set -euo pipefail
APP="$(cd "$(dirname "$0")/.." && pwd)"
ENV_FILE=/etc/timetable-test/cloudflare.env
[ -r "$ENV_FILE" ] || { echo "publish: $ENV_FILE is missing; run deploy/publish-setup.sh first"; exit 1; }
# shellcheck disable=SC1090
source "$ENV_FILE"
# CI=1 keeps wrangler from stopping to ask a question when it's run from a terminal
export CLOUDFLARE_API_TOKEN CLOUDFLARE_ACCOUNT_ID WRANGLER_SEND_METRICS=false CI=1
export PATH=/opt/node/bin:$PATH

OUT="$APP/publish"
rm -rf "$OUT.new"
mkdir -p "$OUT.new/transit"
cp -a "$APP/site/." "$OUT.new/transit/"
# the front page of the domain: until there's a neon-avocado.com home page, go straight to Timetable Test
if [ -f "$APP/deploy/home/index.html" ]; then
  cp -a "$APP/deploy/home/." "$OUT.new/"
else
  printf '/  /transit/  302\n' > "$OUT.new/_redirects"
fi
# neon art pieces: the pages themselves, plus any files the nightly build makes for them (the 'L' map's timetable)
[ -d "$APP/deploy/art" ] && cp -a "$APP/deploy/art/." "$OUT.new/"
[ -d "$APP/site-art" ] && cp -a "$APP/site-art/." "$OUT.new/"
rm -rf "$OUT"; mv "$OUT.new" "$OUT"

echo "publish: uploading $(find "$OUT" -type f | wc -l) files to Cloudflare..."
# give up after 15 minutes instead of hanging, so a stuck upload shows up as an error
timeout 900 /opt/tt-node/node_modules/.bin/wrangler pages deploy "$OUT" --project-name "$CF_PROJECT" --branch main --commit-dirty=true < /dev/null \
  || { echo "publish: the upload to Cloudflare failed or took over 15 minutes"; exit 1; }
echo "publish: done"
