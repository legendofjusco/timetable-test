#!/bin/bash
# Timetable Test: set up a fresh Ubuntu server (DigitalOcean Droplet) to run on its own.
# Run as root, from the folder the project was unpacked into:   bash deploy/setup.sh
#   - installs Python and the two packages Timetable Test needs
#   - runs the collector all the time (restarts it if it stops, and after a reboot)
#   - runs the nightly job (new schedules, score yesterday, rebuild, publish) at 5:30am Chicago time
# Safe to run again: it only updates what's already there.
set -euo pipefail

APP=/opt/timetable-test
SRC="$(cd "$(dirname "$0")/.." && pwd)"

echo "== Installing system packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q python3 python3-venv rsync

echo "== Adding 1 GB of swap (insurance for the nightly scoring)"
if ! swapon --show | grep -q /swapfile; then
  fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

echo "== Creating the 'tt' user that runs everything"
id tt >/dev/null 2>&1 || useradd --system --home "$APP" --shell /usr/sbin/nologin tt

echo "== Copying the project to $APP"
mkdir -p "$APP"
if [ "$SRC" != "$APP" ]; then
  rsync -a --exclude '.venv' --exclude '__pycache__' --exclude 'site' --exclude 'sample-data' "$SRC"/ "$APP"/
fi
chmod 600 "$APP/config.json"

echo "== Installing Python packages"
python3 -m venv "$APP/.venv"
"$APP/.venv/bin/pip" install -q --upgrade pip
"$APP/.venv/bin/pip" install -q -r "$APP/requirements.txt"
chown -R tt:tt "$APP"

echo "== Setting up the collector and the nightly job"
cat > /etc/systemd/system/tt-collect.service <<EOF
[Unit]
Description=Timetable Test collector (polls every city's live feed every minute)
After=network-online.target
Wants=network-online.target

[Service]
User=tt
WorkingDirectory=$APP
ExecStart=$APP/.venv/bin/python -m tt collect
Restart=always
RestartSec=30
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/tt-nightly.service <<EOF
[Unit]
Description=Timetable Test nightly: refresh schedules, score yesterday, rebuild and publish

[Service]
Type=oneshot
User=tt
WorkingDirectory=$APP
ExecStart=$APP/.venv/bin/python -m tt nightly
Environment=PYTHONUNBUFFERED=1
EOF

cat > /etc/systemd/system/tt-nightly.timer <<EOF
[Unit]
Description=Run the Timetable Test nightly job at 5:30am Chicago time

[Timer]
OnCalendar=*-*-* 05:30:00 America/Chicago
Persistent=true

[Install]
WantedBy=timers.target
EOF

systemctl daemon-reload
systemctl enable --now tt-collect.service
systemctl enable --now tt-nightly.timer

echo "== Turning on the firewall (only SSH comes in; everything this server does is outgoing)"
if command -v ufw >/dev/null; then
  ufw allow OpenSSH >/dev/null
  ufw --force enable >/dev/null
fi

echo "== Checking the feeds"
cd "$APP"
sudo -u tt "$APP/.venv/bin/python" -m tt check || true

echo
echo "Done. The collector is running."
echo "  See it working:      journalctl -u tt-collect -n 20"
echo "  Next nightly run:    systemctl list-timers tt-nightly.timer"
