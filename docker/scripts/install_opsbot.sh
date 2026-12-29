#!/usr/bin/env bash
# Install / update the ops bot on the production VPS (DECISIONS D-118, D-120; RUNBOOK §4.4–4.5):
# watchdog + kiberqalqon (5 min), daily report, bot commands inbox, off-site backup, restore test.
# Run as root from the checkout:  bash docker/scripts/install_opsbot.sh
# Needs in .env: TELEGRAM_NEWS_BOT_TOKEN, OPS_ALERT_CHAT_IDS, OPS_REPORT_CHAT_IDS;
# for the off-site backup also OPS_BACKUP_PASSPHRASE (docker/scripts/set_backup_passphrase.sh).
set -euo pipefail
cd "$(dirname "$0")/../.."
for unit in docker/systemd/ertaaniqla-*.{service,timer,path}; do
  install -m 0644 "${unit}" /etc/systemd/system/
done
install -d -m 0700 /var/lib/ertaaniqla-ops
# the web container (uid 1000, mounted as /ops-inbox) writes command files here, root reads them
install -d -m 0770 -o 1000 -g 1000 /var/lib/ertaaniqla-ops/inbox
chmod 0711 /var/lib/ertaaniqla-ops  # the container may pass through to the inbox, not list
systemctl daemon-reload
systemctl enable --now \
  ertaaniqla-watchdog.timer ertaaniqla-report.timer ertaaniqla-inbox.path \
  ertaaniqla-offsite.timer ertaaniqla-offsite-media.timer ertaaniqla-restoretest.timer
/usr/bin/python3 docker/scripts/opsbot.py setup  # the commands menu of each person's chat
systemctl list-timers --no-pager 'ertaaniqla-*'
