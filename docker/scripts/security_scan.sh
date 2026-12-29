#!/usr/bin/env bash
# External security scan of OUR production server (DECISIONS D-120) — what an attacker sees from
# the internet: every TCP port, TLS versions and strength, security headers, files that must
# never be served. Run weekly by .github/workflows/security-scan.yml; by hand:
#   bash docker/scripts/security_scan.sh https://ertaaniqla.uz
# Only for hosts we own. Exit 1 when something is wrong; a Markdown report goes to stdout.
set -uo pipefail
URL="${1:?base URL}"
HOST="${URL#*://}"; HOST="${HOST%%/*}"
EXPECTED_PORTS="${EXPECTED_PORTS:-22,80,443}"
FAILED=0
fail() { echo "- ❌ $*"; FAILED=1; }
ok() { echo "- ✅ $*"; }

echo "### Tashqi xavfsizlik skaneri — ${HOST} ($(date -u '+%Y-%m-%d %H:%M') UTC)"
echo
echo "**Ochiq portlar (barcha 65535 TCP)**"
open="$(nmap -Pn -sT -p- -T4 --min-rate 800 --max-retries 1 -oG - "${HOST}" 2>/dev/null \
  | grep -oE '[0-9]+/open' | cut -d/ -f1 | sort -n | paste -sd, -)"
if [[ "${open}" == "${EXPECTED_PORTS}" ]]; then
  ok "faqat ${open} ochiq"
else
  fail "ochiq: ${open:-hech biri}; kutilgan: ${EXPECTED_PORTS}"
fi

echo
echo "**TLS**"
tls="$(nmap -Pn -p 443 --script ssl-enum-ciphers "${HOST}" 2>/dev/null)"
for old in SSLv3 TLSv1.0 TLSv1.1; do
  if grep -q "${old}:" <<<"${tls}"; then fail "eski protokol yoqilgan: ${old}"; fi
done
grade="$(grep -oE 'least strength: [A-F]' <<<"${tls}" | tail -1 | awk '{print $3}')"
if [[ "${grade}" == "A" ]]; then ok "TLS 1.2/1.3, shifrlar bahosi A"; else fail "shifrlar bahosi: ${grade:-aniqlanmadi}"; fi
days="$(echo | openssl s_client -servername "${HOST}" -connect "${HOST}:443" 2>/dev/null \
  | openssl x509 -noout -enddate 2>/dev/null | cut -d= -f2)"
if [[ -n "${days}" ]]; then
  left=$(( ($(date -d "${days}" +%s) - $(date +%s)) / 86400 ))
  if (( left >= 14 )); then ok "sertifikat ${left} kun amal qiladi"; else fail "sertifikat ${left} kunda tugaydi"; fi
else
  fail "sertifikatni o'qib bo'lmadi"
fi

echo
echo "**Xavfsizlik headerlari** (${URL}/uz/)"
headers="$(curl -sSI --max-time 20 "${URL}/uz/" | tr -d '\r')"
for name in Strict-Transport-Security Content-Security-Policy X-Content-Type-Options Referrer-Policy; do
  if grep -qi "^${name}:" <<<"${headers}"; then ok "${name}"; else fail "${name} yo'q"; fi
done
if grep -qiE '^x-frame-options:|frame-ancestors' <<<"${headers}"; then ok "clickjacking himoyasi"; else fail "X-Frame-Options / frame-ancestors yo'q"; fi
if grep -qiE '^server: .*[0-9]' <<<"${headers}"; then fail "server versiyasini oshkor qiladi: $(grep -i '^server:' <<<"${headers}")"; else ok "server versiyasi yashirin"; fi

echo
echo "**Hech qachon ochilmasligi kerak bo'lgan manzillar**"
exposed=0
for path in /.env /.git/HEAD /.git/config /docker-compose.yml /compose.yml /backups/ /media/../.env /server-status /phpmyadmin/; do
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 --path-as-is "${URL}${path}")"
  if [[ "${code}" == "200" ]]; then fail "${path} → 200 (ochiq!)"; exposed=1; fi
done
if [[ "${exposed}" == "0" ]]; then ok "maxfiy fayllar ochilmaydi"; fi
code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 "http://${HOST}/uz/")"
if [[ "${code}" == "301" || "${code}" == "308" ]]; then ok "HTTP → HTTPS yo'naltiriladi"; else fail "http:// javobi ${code} (HTTPS'ga yo'naltirish kutilgan)"; fi

exit "${FAILED}"
