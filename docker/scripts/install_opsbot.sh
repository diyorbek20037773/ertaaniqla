#!/usr/bin/env bash
# Install / update the ops bot timers on the production VPS (DECISIONS D-118, RUNBOOK §4.4).
# Run as root from the checkout:  bash docker/scripts/install_opsbot.sh
# Needs in .env: TELEGRAM_NEWS_BOT_TOKEN, OPS_ALERT_CHAT_IDS, OPS_REPORT_CHAT_IDS.
set -euo pipefail
cd "$(dirname "$0")/../.."
for unit in docker/systemd/ertaaniqla-{watchdog,report}.{service,timer}; do
  install -m 0644 "${unit}" /etc/systemd/system/
done
mkdir -p /var/lib/ertaaniqla-ops
systemctl daemon-reload
systemctl enable --now ertaaniqla-watchdog.timer ertaaniqla-report.timer
systemctl list-timers --no-pager 'ertaaniqla-*'
