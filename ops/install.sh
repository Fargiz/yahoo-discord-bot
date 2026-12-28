#!/bin/bash
# Installs or updates Yahoo from the uploaded archive. Safe to run again.
set -euo pipefail
APP=/opt/yahoo
id yahoo >/dev/null 2>&1 || useradd --system --no-create-home --home-dir /var/lib/yahoo --shell /usr/sbin/nologin yahoo
install -d -m 755 "$APP"
rm -rf "$APP/yahoo" "$APP/ops"
tar -xzf "$1" -C "$APP" --no-same-owner
chmod -R u=rwX,go=rX "$APP/yahoo" "$APP/ops" "$APP/main.py" "$APP/requirements.txt"
[ -x "$APP/.venv/bin/python" ] || python3 -m venv "$APP/.venv"
"$APP/.venv/bin/python" -m pip install -q --disable-pip-version-check -r "$APP/requirements.txt"
install -m 644 "$APP"/ops/yahoo.service "$APP"/ops/yahoo-watch.service "$APP"/ops/yahoo-watch.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable -q yahoo
systemctl enable -q --now yahoo-watch.timer
rm -f "$1"
if [ -f "$APP/.env" ]; then
  systemctl restart yahoo; sleep 6
  systemctl is-active yahoo || true
  journalctl -u yahoo -n 8 --no-pager -o cat
else
  echo "Installed. Keys are missing: run python3 $APP/ops/set_keys.py"
fi
