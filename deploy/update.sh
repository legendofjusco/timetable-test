#!/bin/bash
# Install new code that was copied to /root/tt-update.tgz. Run as root:  bash /opt/timetable-test/deploy/update.sh
# Only the code changes (tt/, deploy/, requirements.txt); data, keys and settings are left alone.
set -euo pipefail
APP=/opt/timetable-test
PKG=/root/tt-update.tgz
[ -f "$PKG" ] || { echo "No $PKG to install."; exit 1; }
tmp=$(mktemp -d)
tar -xzf "$PKG" -C "$tmp"
for part in tt deploy; do
  [ -d "$tmp/$part" ] && rsync -a --delete --exclude '__pycache__' "$tmp/$part/" "$APP/$part/"
done
[ -f "$tmp/requirements.txt" ] && cp "$tmp/requirements.txt" "$APP/"
# new settings (a city's key, say) travel as config-patch.json and are merged into the server's config.json
if [ -f "$tmp/config-patch.json" ]; then
  "$APP/.venv/bin/python" - "$tmp/config-patch.json" "$APP/config.json" <<'PY'
import json, sys
patch, path = json.load(open(sys.argv[1], encoding="utf-8")), sys.argv[2]
c = json.load(open(path, encoding="utf-8"))
for cid, v in patch.get("cities", {}).items():
    c.setdefault("cities", {}).setdefault(cid, {}).update(v)
json.dump(c, open(path, "w", encoding="utf-8"), indent=2)
print("Settings merged:", ", ".join(patch.get("cities", {})))
PY
  chmod 600 "$APP/config.json"
fi
rm -rf "$tmp" "$PKG"
"$APP/.venv/bin/pip" install -q -r "$APP/requirements.txt"
chown -R tt:tt "$APP"
systemctl restart tt-collect
sleep 3
systemctl is-active --quiet tt-collect && echo "Updated. The collector restarted and is running." || { echo "The collector did NOT start:"; journalctl -u tt-collect -n 20 --no-pager; exit 1; }
