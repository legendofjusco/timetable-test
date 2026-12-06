#!/bin/bash
# One-time: let the server publish the site to Cloudflare Pages.  Run as root:  bash /opt/timetable-test/deploy/publish-setup.sh
#   - installs Node.js and Cloudflare's publishing tool (wrangler)
#   - asks for your Cloudflare account ID and API token and keeps them in a file only the server can read
#   - creates the Pages project and publishes once, to its own *.pages.dev address (not your domain yet)
set -euo pipefail
APP=/opt/timetable-test
PROJECT=neon-avocado

echo "== Installing Node.js 22"
if ! /opt/node/bin/node --version 2>/dev/null | grep -q '^v22\.'; then
  base=https://nodejs.org/dist/latest-v22.x
  tmp=$(mktemp -d)
  curl -fsSL "$base/SHASUMS256.txt" -o "$tmp/SHASUMS256.txt"
  f=$(awk '/linux-x64\.tar\.xz$/ {print $2}' "$tmp/SHASUMS256.txt")
  curl -fsSL "$base/$f" -o "$tmp/$f"
  (cd "$tmp" && grep " $f\$" SHASUMS256.txt | sha256sum -c -)
  rm -rf /opt/node && mkdir -p /opt/node
  tar -xJf "$tmp/$f" -C /opt/node --strip-components=1
  rm -rf "$tmp"
fi
export PATH=/opt/node/bin:$PATH
node --version

echo "== Installing wrangler (Cloudflare's publishing tool)"
mkdir -p /opt/tt-node
npm install --silent --no-fund --no-audit --prefix /opt/tt-node wrangler@4
chmod -R a+rX /opt/node /opt/tt-node            # the tt user runs these
chmod a+rx /opt/tt-node/node_modules/@esbuild/*/bin/esbuild 2>/dev/null || true
/opt/tt-node/node_modules/.bin/wrangler --version

echo "== Cloudflare details"
mkdir -p /etc/timetable-test
if [ ! -s /etc/timetable-test/cloudflare.env ]; then
  while true; do
    read -rp  "Cloudflare account ID: " acct
    acct=$(echo "$acct" | tr -d '[:space:]')
    [[ "$acct" =~ ^[0-9a-f]{32}$ ]] && break
    echo "  That doesn't look like an account ID (32 letters and numbers). Try again."
  done
  while true; do
    read -rsp "Cloudflare API token, just the token itself (it won't show as you paste): " token; echo
    token=$(echo "$token" | tr -d '[:space:]')
    if [[ ! "$token" =~ ^[A-Za-z0-9_-]{30,}$ ]]; then
      echo "  That isn't just a token (it has quotes, spaces or other text in it). Copy only the token value and try again."
      continue
    fi
    ok=$(curl -s "https://api.cloudflare.com/client/v4/user/tokens/verify" -H "Authorization: Bearer $token" | grep -c '"success":true' || true)
    [ "$ok" = "0" ] && ok=$(curl -s "https://api.cloudflare.com/client/v4/accounts/$acct/tokens/verify" -H "Authorization: Bearer $token" | grep -c '"success":true' || true)
    [ "$ok" != "0" ] && { echo "  Token works."; break; }
    echo "  Cloudflare didn't accept that token. Check you copied all of it, and try again."
  done
  (umask 077; printf 'CLOUDFLARE_ACCOUNT_ID=%q\nCLOUDFLARE_API_TOKEN=%q\nCF_PROJECT=%q\n' "$acct" "$token" "$PROJECT" > /etc/timetable-test/cloudflare.env)
fi
chown tt:tt /etc/timetable-test/cloudflare.env
chmod 600 /etc/timetable-test/cloudflare.env
# shellcheck disable=SC1091
source /etc/timetable-test/cloudflare.env
export CLOUDFLARE_API_TOKEN CLOUDFLARE_ACCOUNT_ID WRANGLER_SEND_METRICS=false

echo "== Creating the Pages project '$PROJECT' (fine if it already exists)"
sudo -u tt --preserve-env=CLOUDFLARE_API_TOKEN,CLOUDFLARE_ACCOUNT_ID,WRANGLER_SEND_METRICS,PATH \
  /opt/tt-node/node_modules/.bin/wrangler pages project create "$PROJECT" --production-branch main || true

echo "== Turning on publishing in the nightly job"
"$APP/.venv/bin/python" - <<EOF
import json
p = "$APP/config.json"
c = json.load(open(p, encoding="utf-8"))
c.setdefault("deploy", {})["command"] = "bash deploy/publish.sh"
json.dump(c, open(p, "w", encoding="utf-8"), indent=2)
EOF
chown tt:tt "$APP/config.json"; chmod 600 "$APP/config.json"

echo "== Building and publishing once"
cd "$APP"
sudo -u tt PATH=/opt/node/bin:$PATH .venv/bin/python -m tt build
sudo -u tt PATH=/opt/node/bin:$PATH bash deploy/publish.sh

echo
echo "Done. The site is up at the *.pages.dev address printed above (not on neon-avocado.com yet)."
echo "From now on the nightly job rebuilds and publishes it after scoring."
