#!/usr/bin/env bash
# Set the passphrase of the encrypted off-site backups (DECISIONS D-120) in the server's .env.
# Interactive, run by the developer — the passphrase is never shown, logged or sent anywhere:
#   ssh -t root@<server> bash /srv/ertaaniqla/prod/docker/scripts/set_backup_passphrase.sh
# Keep a copy in a password manager: without it the copies in Telegram cannot be opened.
set -euo pipefail
cd "$(dirname "$0")/../.."
read -rsp "Backup paroli (kamida 16 belgi): " first; echo
read -rsp "Yana bir marta: " second; echo
if [[ "${first}" != "${second}" ]]; then echo "Mos kelmadi — hech narsa o'zgarmadi."; exit 1; fi
if (( ${#first} < 16 )); then echo "Juda qisqa (kamida 16 belgi)."; exit 1; fi
if [[ "${first}" == *[\'\"\\\$\`]* || "${first}" == *" "* ]]; then
  echo "Parolda ' \" \\ \$ \` va bo'sh joy bo'lmasin."; exit 1
fi
cp -p .env ".env.bak-$(date +%Y%m%d)-backup-passphrase"
grep -v '^OPS_BACKUP_PASSPHRASE=' .env > .env.new || true
printf 'OPS_BACKUP_PASSPHRASE=%s\n' "${first}" >> .env.new
chmod --reference=.env .env.new && chown --reference=.env .env.new
mv .env.new .env
unset first second
echo "Saqlandi. Parolni parol menejeringizga ham yozib qo'ying. Sinash: Telegram'da /backup yubor"
