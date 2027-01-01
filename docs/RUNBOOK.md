# RUNBOOK — Erta aniqla operations

Audience: the one developer/SRE. Every procedure here has been run at least once (M6 gate).
Spec references: `docs/ENGINEERING_SPEC.md` §11. Threat model: `docs/SECURITY.md`.

| Item | Value |
|---|---|
| Hosts | `ertaaniqla.uz` (canonical), `www.ertaaniqla.uz`, `oncoportal.uz`, `www.oncoportal.uz` → 301 to canonical; staging `staging.ertaaniqla.uz` |
| Server | 1 VPS in Uzbekistan (8 vCPU / 16 GB / 1 TB NVMe), Ubuntu 22.04/24.04, Docker + Compose |
| Layout | `/srv/ertaaniqla/prod` and `/srv/ertaaniqla/staging` = git checkouts; each has its own `.env` (chmod 600) and compose project (`ertaaniqla-prod`, `ertaaniqla-staging`) |
| Compose | `docker compose -p ertaaniqla-<env> -f compose.yml -f compose.prod.yml [--profile monitoring]` — alias below as `dc` |
| Images | `ghcr.io/<org>/ertaaniqla/web:<12-char sha>` built by CI; `:latest` = last green main |
| Data | volumes `pgdata`, `redisdata`, `media`, `static`, `letsencrypt`, `backups`, `nginx-cache`, `prometheus-data`, `grafana-data` |
| RPO / RTO | 24 h / 2 h (nightly dump + restic; restore procedure below) |
| Data residency | VPS and the restic bucket **must** be inside Uzbekistan (ЗРУ-547, `docs/SECURITY.md`) |

```bash
# on the server, as the deploy user
cd /srv/ertaaniqla/prod
alias dc='docker compose -p ertaaniqla-prod -f compose.yml -f compose.prod.yml'
```

## 1. Deploy

### 1.1 Normal (CI/CD) — environments and promotion (D-088)

```mermaid
flowchart LR
  dev1[Developers] -->|push / PR| main[(main / master)]
  main -->|CI green| DEV[Dev
dev.ertaaniqla.uz]
  main -->|make promote
fast-forward| stage[(stage)]
  stage -->|CI green| STG[Staging · QA
staging.ertaaniqla.uz]
  stage -->|make release VERSION=vX.Y.Z
GitHub Release| REL{release.yml
passed staging?
approval}
  REL -->|same image, no rebuild| PROD[Prod
ertaaniqla.uz]
  PROD --> MON[monitor.yml · Alertmanager · Sentry]
  MON -->|incident issue + Telegram| dev1
```

| Step | Branch / trigger | What runs | Where |
|---|---|---|---|
| 1. Code | push or pull request to any branch | `ci.yml`: ruff · mypy · pytest (≥ 85 %) · translations · pip-audit · `check --deploy` · tailwind budgets · pa11y · Lighthouse (best of 3) · SonarQube (when configured) | GitHub |
| 2. Dev | push to `main` / `master` | + image `ghcr.io/<repo>/web:<12-char sha>` (trivy, SBOM, `nginx -t`, compose config) → **deploy-dev** | `dev.<DOMAIN>` (basic auth) |
| 3. Staging | `make promote` (fast-forward `main` → `stage`) | the same image (no rebuild) → **deploy-staging**, auto-rollback on a failed smoke test; QA tests here | `staging.<DOMAIN>` (basic auth) |
| 4. Prod | `make release VERSION=v1.4.0` (GitHub Release of the `stage` commit) | `release.yml`: semver tag · commit on `stage` · staging ran exactly this commit successfully · image exists → tags `v1.4.0` + `prod` → waits for the `prod` reviewers → deploy, auto-rollback | `<DOMAIN>` |
| 5. Monitoring | every 10 min | `monitor.yml` probes prod from outside (health, pages, response time, TLS); a failure opens one `incident` issue (assigned to `ONCALL`) + Telegram, recovery closes it. Inside the server: Prometheus / Alertmanager → Telegram (`--profile monitoring`), Sentry / GlitchTip | GitHub issues, Telegram |

**Single-server mode (D-100, current):** only the prod VPS exists, so `DEPLOY_ENVIRONMENTS=prod-direct`
and every green CI run on `master` deploys that image straight to prod (`deploy-prod-direct`:
smoke test, automatic rollback to `.deploy.prev.env`). Stop it with `DEPLOY_ENVIRONMENTS=none`;
roll back by hand with GitHub → Actions → Rollback. When dev and staging servers exist, switch to
`dev,staging,prod` and the path below.

A fix for an incident takes the same road: branch → `main` (dev) → `stage` (QA) → release.
Urgent hotfix: fix on `main`, `make promote`, QA checks staging, `make release` — the gates stay;
only the time between the steps is short. `rollback.yml` (§2) restores the previous image at once.

Deploy = `docker/scripts/deploy.sh <env> <tag>` over SSH (`deploy.yml`, reusable): remember the
running image → move the server checkout to the deployed commit (compose files, nginx config) →
`pull` → `run --rm migrate` (migrations + `check --deploy`) → `up -d --no-deps --wait web` (the new
container must pass `/healthz/` before nginx routes to it) → `up -d worker beat backup` (+ nginx on
prod) → `smoke.sh` (`/readyz/` + 7 pages, basic auth on dev / staging) → Telegram. With
`AUTO_ROLLBACK=1` (staging, prod) a failed smoke test redeploys the previous image and the job
fails. After a deploy, one manual check of the HTML cache (D-093): the first request below
answers `X-Page-Cache: MISS` or `HIT` with an `ETag`, the second `304` with no
`Content-Security-Policy` header.

```bash
etag=$(curl -sI https://www.ertaaniqla.uz/uz/ | tr -d '\r' | awk -F': ' 'tolower($1)=="etag"{print $2}')
curl -sI -H "If-None-Match: $etag" https://www.ertaaniqla.uz/uz/ | head -12
```

Migrations must be **expand/contract** (spec §11.3): the previous image must still work
with the new schema, so a rollback never needs a DB restore.

**GitHub configuration** (`REVIEWERS="you" bash scripts/github_setup.sh` creates the environments,
branch policies, the `stage` branch and its protection, the `incident` label):

| Where | Name | Value |
|---|---|---|
| Environment `dev` / `staging` / `prod` → variables | `DEPLOY_HOST` | VPS address |
| | `DEPLOY_USER` | `deploy` (default) |
| | `DEPLOY_PATH` | `/srv/ertaaniqla/<env>` (default) |
| | `DOMAIN` | `dev.ertaaniqla.uz` / `staging.ertaaniqla.uz` / `ertaaniqla.uz` |
| Environment → secrets | `DEPLOY_SSH_KEY` | private key of the `deploy` user |
| | `SMOKE_AUTH` | `user:password` of the basic auth (dev, staging only) |
| | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALERT_CHAT_ID` | alert bot |
| Environment `prod` → protection | Required reviewers | who approves production; deployment tags `v*` |
| Repository variables | `DEPLOY_ENVIRONMENTS` | `dev,staging,prod` — the environments that exist (`none` until the VPS is ready: the pipeline stays green and deploys nothing) |
| | `MONITOR_URL` | `https://ertaaniqla.uz` (empty = monitor off) |
| | `ONCALL` | GitHub logins for incident issues, comma-separated |
| Repository secrets | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALERT_CHAT_ID` | for `monitor.yml` |

The server pulls the image from GHCR: if the package is private, `docker login ghcr.io` once as
`deploy` with a read-only token. Until the VPS exists the Railway demo (builds `master`, §1.4)
plays the dev role; switch its auto-deploy off once `dev.<DOMAIN>` runs.

### 1.2 Manual deploy from a laptop

```bash
DEPLOY_HOST=vps.example.uz IMAGE_BASE=ghcr.io/<org>/ertaaniqla/web SMOKE_URL=https://ertaaniqla.uz \
  make deploy ENV=prod TAG=<12-char sha>
```

### 1.3 Deploy from scratch (new VPS, ≤ 1 h)

```bash
# as root on the fresh VPS
curl -fsSL https://raw.githubusercontent.com/<org>/ertaaniqla/master/scripts/bootstrap_vps.sh | \
  REPO=https://github.com/<org>/ertaaniqla.git ENV_NAME=prod SSH_PUBKEY="ssh-ed25519 AAAA… you" \
  SSH_ALLOW_FROM="<your ip>/32" bash
```
The script installs Docker, creates `deploy`, hardens sshd, ufw (22 restricted / 80 / 443), fail2ban, unattended-upgrades, 4 GB swap, sysctl, clones the repo and prints the remaining steps:

1. Fill `/srv/ertaaniqla/prod/.env` (every variable is documented in `.env.example`; generate `DJANGO_SECRET_KEY`, `PII_ENCRYPTION_KEYS`, `POSTGRES_PASSWORD`, `METRICS_BASIC_AUTH`, `GRAFANA_ADMIN_PASSWORD`; paste Turnstile, Sentry, restic, Telegram values from the password manager).
2. `export WEB_IMAGE=ghcr.io/<org>/ertaaniqla/web:<tag>; dc pull; dc up -d db redis`.
3. Data: `make restore DATE=latest` (see §3) **or** first install: `dc run --rm web python manage.py seed_content --lang uz,ru && dc run --rm web python manage.py import_institutions data/institutions.csv && dc run --rm web python manage.py createsuperuser`.
4. TLS: `DOMAIN=ertaaniqla.uz DOMAIN_ALT="www.ertaaniqla.uz oncoportal.uz www.oncoportal.uz" LETSENCRYPT_EMAIL=… make tls-init` (placeholder cert → nginx up → real cert → reload; renewal is automatic, `nginx-reloader` reloads nginx after each renewal).
5. `make prod-up` (adds the monitoring profile). `bash docker/scripts/smoke.sh https://ertaaniqla.uz`.
6. Point DNS (A/AAAA for all four hosts + staging) at the VPS. Optional Cloudflare in front (DNS + DDoS only, "Full (strict)" TLS mode) — the origin works without it.

Timing on a clean VPS: bootstrap 10 min, image pull 3 min, restore 5 min, TLS 2 min, monitoring 3 min.

Absolute URLs (canonical, hreflang, OG, share links, sitemaps) come from the Wagtail Site record;
the `migrate` role runs `manage.py sync_site`, which copies `SITE_BASE_URL` into it (D-075). After
changing the domain, set `SITE_BASE_URL` and redeploy (or run `sync_site` once).

### 1.4 Railway demo host (retired 2026-10-20, D-099)

> Production runs on the VPS since 2026-10-20 (D-099): `ssh root@217.29.115.144` (key only),
> `cd /srv/ertaaniqla/prod && docker compose ps` (COMPOSE_FILE / project name come from `.env`).
> On Railway the GitHub source is disconnected and every deployment removed; the Postgres and
> media volumes still exist. The notes below are kept for history.


No nginx, no worker. `scripts/railway_set_vars.ps1` sets everything, including the demo flags
`ROBOTS_NOINDEX=true`, `SERVE_MEDIA=true`, `DJANGO_ADMIN_ENABLED=false`, `SEED_DEMO_ON_START=1`
and `EMAIL_URL=consolemail://`. Add a Railway **volume mounted at `/srv/media`** (the image's
`MEDIA_ROOT`; `RAILWAY_RUN_UID=0` lets the process write to the root-owned volume) or uploads and
OG images vanish on redeploy (`regenerate_social_images` re-renders the OG ones on start). The
start-up seed only fills an empty database — to push new seed text into a seeded demo, run
`python manage.py seed_home_design` fills only EMPTY landing blocks (final design, D-081) and is
safe on a live site; the Railway start-up runs it. `railway run python manage.py seed_content` by hand (it overwrites page bodies: never after
editors started working).

**Custom domain `www.ertaaniqla.uz` (D-092, live since 2026-10-19).** Railway has no static IP and
only takes a CNAME plus a `_railway-verify` TXT (both required; with only the CNAME Railway answers
404). A subdomain can hold a CNAME in any DNS. The domain is the developer's (Eskiz account): on
2026-10-16 its nameservers moved from the old host's `ns1/ns2.spincrus.ru` to `ns1/ns2.eskiz.uz`
(the .uz registry published it days later), and the zone is edited in Eskiz → DNS hosting:

| Type | Name | Value |
|---|---|---|
| CNAME | `www` | `sdz2j1tf.up.railway.app` |
| TXT | `_railway-verify.www` | `railway-verify=2473ee7fa264df73cc29f71ff5276ff0a8fb9fb9e2a77342109faa183edd615e` |
| A | `@`, `mail`, `webmail` | `205.251.138.125` (the old cPanel host: mailboxes, and the bare domain) |
| MX / TXT | `@` | `10 mail.ertaaniqla.uz` / `v=spf1 +mx +ip4:205.251.138.125 ~all` |

`SITE_BASE_URL=https://www.ertaaniqla.uz` (the start-up runs `sync_site`). The bare
`ertaaniqla.uz` still opens the old site until the old host 301-redirects it to
`https://www.ertaaniqla.uz/` (cPanel → Redirects, or `public_html/.htaccess`).

**Alternative: the bare apex on Railway (D-091).** The apex cannot hold a CNAME next to MX/TXT;
it needs CNAME flattening, hence DNS at Cloudflare:

1. Cloudflare → Add site `ertaaniqla.uz` (Free) → *Upload DNS zone file* →
   `docs/dns/ertaaniqla.uz.zone` (or, after a quick scan, delete the scanned records and use
   DNS → Records → Import). Check the apex CNAME is **DNS only** (grey).
2. Rules → Redirect Rules → template «Redirect from WWW to root» → 301, keep query string.
3. At the registrar replace `ns1/ns2.spincrus.ru` with the two Cloudflare nameservers.
4. When `https://ertaaniqla.uz/healthz/` answers 200 with an `x-railway-edge` header, set
   `SITE_BASE_URL=https://ertaaniqla.uz` (the redeploy runs `sync_site`) and smoke-test.

`DJANGO_ALLOWED_HOSTS` / `DJANGO_CSRF_TRUSTED_ORIGINS` list the apex, www and
`ertaaniqla-production.up.railway.app`: once a custom domain exists `RAILWAY_PUBLIC_DOMAIN` is the
custom domain, so the railway.app name is no longer added by `prod.py`. Keep the apex grey: a
proxied apex adds Cloudflare to `X-Forwarded-For`, and with `TRUSTED_PROXY_COUNT=1` every
visitor would share Cloudflare's address for rate limits (set it to `2` if the proxy is ever
turned on, with SSL/TLS mode **Full**, not Full (strict) — Railway's instruction). Mail stays on
the previous cPanel host (205.251.138.125); its records are in the zone file.

## 2. Rollback

* Automatic: staging and prod deploys roll back by themselves when the smoke test fails (`AUTO_ROLLBACK=1`; the previous image is kept in `/srv/ertaaniqla/<env>/.deploy.prev.env`).
* GitHub → Actions → **Rollback** → environment + image tag (12-char sha from the CI run, a release `v1.2.3`, or `dc images web`). Same zero-downtime path, then smoke test; prod still waits for its reviewers.
* Manual: `make deploy ENV=prod TAG=<previous sha>`.
* Rollback never reverts migrations. If a migration itself is the problem, restore the DB (§3) **and** roll back the image, then fix forward.

## 3. Backups & restore

* `backup` container (same image as web) runs `docker/scripts/backup_cron.sh`: **02:00 Asia/Tashkent** `backup.sh` → `pg_dump -Fc` into the `backups` volume (`/backups/ertaaniqla-<UTC stamp>.dump`, `latest.dump` symlink, 7 local copies) → `restic backup` of dump + `/srv/media` (raw video uploads excluded) to `RESTIC_REPOSITORY` → `restic forget --keep-daily 7 --keep-weekly 4 --keep-monthly 6 --prune` → `restic check` (5 % data). Success writes `backup.prom` for the `BackupTooOld` alert (> 26 h). Failure → Telegram.
* **Weekly restore test** Sunday 03:30: `restore_test.sh` restores `latest.dump` into a scratch database `ertaaniqla_restore_test` on the same server, counts `wagtailcore_page` (≥ 10), drops it, writes `restore_test.prom`; failure → Telegram + `RestoreTestTooOld` alert after 8 days.
* Run now: `make backup` · `make restore-test`.

### 3.1 Restore (disaster)

```bash
make maintenance-on                                  # nginx serves the maintenance page
dc stop web worker beat
make restore DATE=2026-09-14                         # newest local dump of that day; "latest"; or a path
#   no local dump → fetched from the newest restic snapshot of that day (needs RESTIC_* in .env)
#   the target DB is dropped and recreated, then pg_restore --jobs=2; prints the page count
dc run --rm backup restic restore latest --target / --include /srv/media   # media, if lost
dc up -d web worker beat
make maintenance-off
bash docker/scripts/smoke.sh https://ertaaniqla.uz
```
Restore into a scratch container (what the M6 gate ran):
`docker run -d --name scratch --network ertaaniqla-prod_default -e POSTGRES_PASSWORD=x postgres:16-alpine` then
`dc run --rm -e PGPASSWORD=x backup /scripts/restore.sh latest postgres://postgres:x@scratch:5432/check`.

### 3.2 Media

Media lives in the `media` volume (`/srv/media` in containers) and in every restic snapshot. Raw video uploads (`videos/source/`) are excluded — only transcoded renditions matter; editors can re-upload.

## 4. Incident response

| Symptom | First look | Action |
|---|---|---|
| GitHub issue `🔴 Production incident` (monitor.yml) | the issue's probe table, the linked run | same as `SiteDown` below; the issue closes itself on the next green probe — write the cause and the fix commit in it before that |
| Telegram: `SiteDown` / smoke failed | `dc ps`, `dc logs --tail 200 nginx web`, `curl -sI https://ertaaniqla.uz/healthz/` | `dc up -d --wait web`; if the image is bad → Rollback (§2) |
| `High5xxRate` | Sentry (release = git sha), `dc logs web` (JSON, `request_id`) | roll back if it started with a deploy; otherwise fix forward |
| `HighLatencyP95` | Grafana overview (DB connections, cache hit ratio, CPU) | check slow queries (`log_min_duration_statement=500` → `dc logs db`), Redis up?, page cache enabled (`PAGE_CACHE_SECONDS`) |
| `PostgresDown` / `RedisDown` | `dc logs db redis`, disk space | `dc up -d db redis`; if disk full → §5 |
| `DiskAlmostFull` | `df -h`, `docker system df`, `/backups`, media size | `docker system prune -f`, lower `BACKUP_RETENTION_DAILY`, move media to S3 (`MEDIA_STORAGE=s3`) |
| `BackupTooOld` | `dc logs backup` | fix credentials / bucket, `make backup` |
| `CertificateExpiringSoon` | `dc logs certbot nginx-reloader` | `dc run --rm certbot renew --force-renewal && dc exec nginx nginx -s reload` |
| `CeleryQueueBacklog` | `dc logs worker`, ffmpeg errors | `dc restart worker`; stuck video → set status `failed` in CMS and re-upload |
| CMS lockout (axes) | `dc run --rm web python manage.py axes_reset` | rotate the password if brute force is suspected |
| Defacement / suspicious edit | Wagtail revision history (`/cms/pages/<id>/history/`) | revert revision, disable the user, rotate secrets (§6) |
| Telegram: `CmsAccountLockout` / `CmsLoginFailuresSpike` | Grafana → *logs & audit* (failed logins, `ip` prefix, `username_hash`) | same prefix repeatedly → block it in nginx; a real editor → `axes_reset_username`; if a known account is targeted, rotate its password and check its 2FA devices |
| Telegram: `PrivilegeChange` | Grafana → *logs & audit*, CMS → Reports → Site history (actor) | unexpected → disable the actor and the target (§6 "CMS user compromise") |
| Slow page, cause unknown | Jaeger UI (`ssh -L 16686:127.0.0.1:16686`), service `ertaaniqla-web`, sort by duration; or click `trace_id` in a Loki line | N+1 → fix the query; slow external call → add a timeout |
| Spam through forms | `dc logs web \| grep ratelimited`, Turnstile dashboard | lower `FORM_RATE`, block IPs in nginx `cms_allowlist`-style snippet, temporary `waffle` flag off |

Maintenance page: `make maintenance-on` / `make maintenance-off` (nginx checks the flag on every request; 503 + `Retry-After`).

Logs: JSON on stdout for every container (`dc logs -f --tail 200 web`), request id in `X-Request-Id` (nginx) = `request_id` (Django), `trace_id` = Jaeger trace. nginx access log anonymises the last IPv4 octet. Searchable history (30 days): Grafana → Explore → Loki or the *logs & audit* dashboard (§9.3).

### 4.4 Ops bot: watchdog + daily report (D-118)

`docker/scripts/opsbot.py` runs on the VPS host from systemd timers and writes through
@ertaaniqla_news_bot. It covers the small server, where Prometheus/Alertmanager are off (D-086);
the external GitHub probe (`monitor.yml`, `MONITOR_URL`) covers «the whole VPS is down».

| Check (every 5 min) | Automatic fix | Then |
|---|---|---|
| a service (web, worker, beat, nginx, db, redis, backup) not running / unhealthy | `docker compose up -d` / `restart` it | re-check; 2 attempts, then hourly reminders |
| `/healthz/` or `/uz/` not 200 **at the origin** (127.0.0.1:443 under the site's name, `OPS_ORIGIN`; D-119) | `nginx -s reload` (stale upstream after a manual restart), then restart `web` | re-check |
| the domain does not resolve (3 tries) | — never «repaired»: the name servers are the registrar's (Eskiz) | alert with a hint; contact the registrar |
| disk ≥ 85 % | builder cache, dangling images, journal, apt cache (the rollback image stays) | alert if still ≥ 90 % |
| last backup > 26 h | run `backup.sh` now | re-check |
| RAM < 150 MB available, TLS < 14 days | — (alert with a hint) | hourly reminders |

Every problem is reported once with the steps taken and the result («Hal bo'ldi» / «Hal
bo'lmadi» + what to run), and again when it is gone («Tiklandi», with its duration). For 10 min
after any container was (re)created — a deploy — only the disk is checked. Maintenance:
`touch /srv/ertaaniqla/prod/.ops-pause` stops the watchdog until the file is removed.

Daily at 09:00 the report counts yesterday's visitors from the nginx access log. A person =
anonymised IP + user agent whose browser sent the **visit signal** (`static/src/visit.js` →
`/v/?p=<path>`, answered 204 by nginx, no cookie): bots that only download HTML — most of the
raw traffic, many with a browser's user agent — never send it. Where people came from = the
referer of their first page download (in-app Telegram/Instagram browsers by user agent).
Visitors, pages, phone/computer, language, sources, top 5 pages, change vs the day before →
`OPS_REPORT_CHAT_IDS` and `OPS_ALERT_CHAT_IDS`. The nginx location is in the template: after
changing it run `dc restart nginx` (deploy only reloads, it does not re-render templates).

```bash
# chat ids: each person sends /start to @ertaaniqla_news_bot; it answers their id (also logged:
dc logs web | grep "telegram: /start"   # needs `manage.py telegram_news setup` once — it adds "message")
# .env: OPS_ALERT_CHAT_IDS=…  OPS_REPORT_CHAT_IDS=…
sudo bash docker/scripts/install_opsbot.sh            # install / update the timers
python3 docker/scripts/opsbot.py test                 # a test message to every chat
python3 docker/scripts/opsbot.py report 2026-12-10    # a report for a given day
journalctl -u ertaaniqla-watchdog -n 50               # what the watchdog did
```

### 4.5 Kiberqalqon, SLA, off-site copies, restore test (D-120)

`docker/scripts/opsshield.py` is the second half of the ops bot (same timers, same bot).

| What | When | Automatic action |
|---|---|---|
| metrics sample (CPU, RAM, disk, response ms, site, DNS → `/var/lib/ertaaniqla-ops/metrics.jsonl`) | every 5 min (watchdog) | — |
| a port listening outside loopback other than 22/80/443 | every 5 min | alert (stop the program that opened it) |
| a ufw rule for another port / ufw off | every 5 min | rule **deleted** / ufw **enabled** |
| a container port published past nginx | every 5 min | `DROP` in `DOCKER-USER` (remove the `ports:` from compose) |
| fail2ban / unattended-upgrades stopped | every 5 min | restarted |
| weak sshd settings (password login, root password login, many tries) | every 5 min | alert only |
| external scan: all TCP ports, TLS, certificate, headers, sensitive paths | Mon 03:17 Tashkent (GitHub `security-scan.yml`) | result to Telegram, ❌ fails the run |
| encrypted DB dump → Telegram | daily 03:30 | — (alert on failure) |
| encrypted media archive → Telegram | Sun 04:00 | — |
| restore test (latest dump → throw-away postgres, `--network none`) | Sun 05:00 | result + RTO to Telegram |

The shield never touches 22, 80 or 443 and never opens anything. Something it closed that
should be open → add the port to `ALLOWED_TCP` in `opsshield.py` in a reviewed commit (then
open it in ufw); otherwise it is closed again within 5 minutes.

**Bot commands** (private chat with @ertaaniqla_news_bot; only the chat ids in `.env`):
everyone — `/status`, `/hisobot [YYYY-MM-DD]`, `/sla`, `/grafik`, `/yordam`; admin
(`OPS_ALERT_CHAT_IDS`) — `/xavfsizlik`, `/backup [yubor [media]]`, `/restore_test`. The webhook
only drops a JSON file into `/var/lib/ertaaniqla-ops/inbox` (mounted in `web` as `/ops-inbox`);
`ertaaniqla-inbox.path` starts the host bot, which checks the chat id and role again. A reply
«Server buyruqlari hozircha ulanmagan» = the inbox is missing or not writable by uid 1000 →
run `install_opsbot.sh` and `dc up -d web`.

**SLA terms in the reports:** availability = share of 5-min samples with the site reachable by
users (origin **and** DNS; a missing sample — server or watchdog down — counts as down), target
99.9 % (≈ 43 min a month). RPO = how much data a disaster may lose: ≤ 24 h (nightly dump). RTO =
how long restoring the database takes: measured by the weekly restore test.

```bash
sudo bash docker/scripts/install_opsbot.sh          # timers, inbox (uid 1000), the bot's command menu
dc up -d web                                        # once, so web gets the /ops-inbox mount
sudo bash docker/scripts/set_backup_passphrase.sh   # developer only: types the passphrase (≥ 16)
python3 docker/scripts/opsbot.py status|security|sla   # print the reports here, send nothing
python3 docker/scripts/opsbot.py offsite [--media]  # send an encrypted copy now
python3 docker/scripts/opsbot.py restore-test       # run the restore test now
gh workflow run security-scan.yml                   # external scan now (from the laptop)
journalctl -u ertaaniqla-offsite -u ertaaniqla-restoretest -n 50
```

**Restoring from an off-site copy** (the passphrase is kept by the developer outside the
server — without it the copies cannot be read): download every part of the file from the
Telegram chat (`…part1of3`, `…part2of3`, …; a single file has no suffix), then

```bash
cat <name>.enc.part* > backup.enc                   # one file: just rename it
openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -md sha256 -in backup.enc -out backup.dump
sha256sum backup.dump                               # starts with the hash in the caption
# then restore.sh with backup.dump; media (media-YYYYMMDD.tar.gz): tar -xzf … -C <media volume>
```

### 4.6 Kalitlarni yangilash (secret rotation) — «.env o'g'irlangan bo'lsa»

Use when the production `.env`, a `.env.bak-*` copy or a laptop copy of it may have been seen by
someone else, or somebody unknown may have logged in to the server. §6 is the short reference
table; this is the incident procedure, in order.

**What a stolen `.env` gives, and what it does not.** `db` and `redis` are not published to the
internet (only nginx 80/443; the shield drops anything else), so `POSTGRES_PASSWORD` alone does
not open the database from outside. The dangerous pairs: `PII_ENCRYPTION_KEYS` + any dump = the
personal data in clear; `OPS_BACKUP_PASSPHRASE` + `TELEGRAM_NEWS_BOT_TOKEN` = the bot can copy the
encrypted off-site dumps out of the admin chat and the passphrase opens them; `DJANGO_SECRET_KEY`
= forged sessions / password-reset links and the Telegram webhook secret.

**Rules.** The developer generates or types every new value **on the server**; it never goes
through a chat, an issue, e-mail or a commit. The commands below write new values into `.env`
without printing them. Here `dc` = plain `docker compose` in `/srv/ertaaniqla/prod` (the `.env`
sets `COMPOSE_FILE` and the project; do **not** use the alias at the top of this file — it lacks
`compose.small.yml`). A changed variable needs the container **re-created** (`dc up -d …`), not
`restart`; after `web` is re-created run `dc exec nginx nginx -s reload` (stale upstream → 502).

```bash
ssh -i ~/.ssh/ertaaniqla root@217.29.115.144
cd /srv/ertaaniqla/prod
cp -p .env ".env.bak-$(date +%Y%m%d)-rotate"        # once, before the first change
# helper for this shell only: set VAR=value in .env, keep owner deploy and mode 600, print nothing
setenv() { grep -q "^$1=" .env || echo "$1=" >> .env; sed -i "s|^$1=.*|$1=$2|" .env; chown deploy:deploy .env; chmod 600 .env; }
```

#### Step 0 — contain (first 15 minutes)

```bash
last -ai | head -20                                  # who logged in, from where
journalctl -u ssh --since -14d | grep -E "Accepted|Invalid user" | tail -50
cat /root/.ssh/authorized_keys /home/deploy/.ssh/authorized_keys   # 1 line each: developer, GitHub deploy
awk -F: '$3>=1000 && $3<65534 {print $1}' /etc/passwd             # only: deploy
getent group sudo docker                             # nobody unexpected
ls -la /etc/cron.d /var/spool/cron/crontabs; systemctl list-timers --all --no-pager
docker ps -a --format '{{.Names}}  {{.Image}}'       # only ertaaniqla-prod-* (and the migrate one-shot)
git status --short                                   # checkout clean except .env*
python3 docker/scripts/opsbot.py security            # ports, ufw, fail2ban, SSH logins 24 h
sshd -T | grep -E "^(passwordauthentication|permitrootlogin)"   # no / without-password
```

Anything unexplained (a key, user, cron job, container, a root login from an unknown IP) → the
host is **compromised**: do not clean it. Build a new VPS (§1.3), restore the latest dump (§3.1),
rotate everything below **on the new host**, move DNS; ask dicloud to keep the old VPS powered
off for evidence. Nothing unexplained → rotate in place, in this order:

| # | Secret | Protects | Who | Restart |
|---|---|---|---|---|
| 1 | developer SSH key (`~/.ssh/ertaaniqla` → `/root/.ssh/authorized_keys`) | root on the VPS | developer | — |
| 2 | GitHub deploy key (`DEPLOY_SSH_KEY`, env `prod` → `/home/deploy/.ssh/authorized_keys`) | deploys | developer | — |
| 3 | `TELEGRAM_NEWS_BOT_TOKEN` | news webhook, ops bot, off-site copies in Telegram | developer (@BotFather) | web worker beat |
| 4 | `OPS_BACKUP_PASSPHRASE` | off-site copies | developer (types it) | — |
| 5 | `DJANGO_SECRET_KEY` | sessions, reset links, webhook secret | developer (runs the command) | web worker beat |
| 6 | `POSTGRES_PASSWORD` (+ `DATABASE_URL`) | database | developer (runs the command) | web worker beat backup |
| 7 | `PII_ENCRYPTION_KEYS` | personal data in DB and dumps | developer (runs the command) | web worker beat, twice |
| 8 | `TURNSTILE_SECRET_KEY` | form anti-spam | developer (Cloudflare) | web worker |
| 9 | `METRICS_BASIC_AUTH` | `/metrics` | developer (runs the command) | web |
| 10 | `GRAFANA_ADMIN_PASSWORD`, `SONAR_DB_PASSWORD` | services **not running** on the small server | developer | — |

Empty today, nothing to rotate: `RESTIC_PASSWORD`, `AWS_*`, `S3_*`, `SENTRY_DSN`, `TELEGRAM_BOT_TOKEN`
(server), `EMAIL_URL` has no credentials. If one of them is set later, rotate it at its provider
and per §6. Redis has no password: it is reachable only inside the compose network.

#### 1. Developer SSH key (laptop, PowerShell)

```powershell
ssh-keygen -t ed25519 -f $HOME\.ssh\ertaaniqla-new -C "ertaaniqla root"      # with a passphrase
type $HOME\.ssh\ertaaniqla-new.pub | ssh -i $HOME\.ssh\ertaaniqla root@217.29.115.144 "cat >> /root/.ssh/authorized_keys"
ssh -i $HOME\.ssh\ertaaniqla-new root@217.29.115.144 true                      # must work before the next line
$old = (Get-Content $HOME\.ssh\ertaaniqla.pub).Split(' ')[1]
ssh -i $HOME\.ssh\ertaaniqla-new root@217.29.115.144 "sed -i '\|$old|d' /root/.ssh/authorized_keys"
ssh -i $HOME\.ssh\ertaaniqla root@217.29.115.144 true                          # must fail: Permission denied
Remove-Item $HOME\.ssh\ertaaniqla, $HOME\.ssh\ertaaniqla.pub
Rename-Item $HOME\.ssh\ertaaniqla-new ertaaniqla; Rename-Item $HOME\.ssh\ertaaniqla-new.pub ertaaniqla.pub
```

#### 2. GitHub deploy key (laptop, in an empty temp folder)

```powershell
ssh-keygen -t ed25519 -N '""' -C "github-deploy" -f deploy_new
type deploy_new.pub | ssh -i $HOME\.ssh\ertaaniqla root@217.29.115.144 "cat >> /home/deploy/.ssh/authorized_keys"
ssh -i deploy_new deploy@217.29.115.144 "docker compose version"               # works
gh secret set DEPLOY_SSH_KEY --env prod < deploy_new
type deploy_new.pub | ssh -i $HOME\.ssh\ertaaniqla root@217.29.115.144 "cat > /home/deploy/.ssh/authorized_keys"   # only the new key remains
Remove-Item deploy_new, deploy_new.pub                                         # the private key lives only in GitHub now
gh run list -w ci.yml -b master -L 1; gh run rerun <id>                        # redeploys the same commit; must go green
```

#### 3. Telegram bot token (`TELEGRAM_NEWS_BOT_TOKEN`)

@BotFather → `/mybots` → @ertaaniqla_news_bot → *API Token* → *Revoke current token* (the old
token stops working at once). On the server:

```bash
read -rsp "Yangi bot token: " t; echo; setenv TELEGRAM_NEWS_BOT_TOKEN "$t"; unset t
dc up -d --no-deps --wait web worker beat && dc exec nginx nginx -s reload
dc exec web python manage.py telegram_news setup    # new token → new webhook secret
dc exec web python manage.py telegram_news status   # pending_update_count: 0, no last_error_message
python3 docker/scripts/opsbot.py test               # the host bot reads .env on every run — no restart
```

Check: `/status` in the bot answers. The alerts bot of GitHub Actions (repo secrets
`TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALERT_CHAT_ID`) is a different bot and is not in the server `.env`;
rotate it only if the laptop or the GitHub account leaked: revoke in @BotFather → `gh secret set
TELEGRAM_BOT_TOKEN` (asks without echo) → `gh workflow run security-scan.yml` → the result arrives.

#### 4. Off-site backup passphrase (`OPS_BACKUP_PASSPHRASE`)

```bash
ssh -t -i ~/.ssh/ertaaniqla root@217.29.115.144 bash /srv/ertaaniqla/prod/docker/scripts/set_backup_passphrase.sh
python3 docker/scripts/opsbot.py offsite             # a new copy under the new passphrase (or /backup yubor)
```

≥ 16 characters (use the password manager's generator, 24+), no `' " \ $` backtick or space. Copies
already in Telegram open **only with the old passphrase**: keep it in the password manager as
«backup passphrase, copies until YYYY-MM-DD» while those copies exist — or, once a new copy and a
restore test (step *Verify*) passed, delete the old copy messages in the chat (the leaked
passphrase opens them).

#### 5. `DJANGO_SECRET_KEY`

```bash
setenv DJANGO_SECRET_KEY "$(python3 -c 'import secrets; print(secrets.token_urlsafe(64))')"
dc up -d --no-deps --wait web worker beat && dc exec nginx nginx -s reload
dc exec web python manage.py telegram_news setup     # the webhook secret is derived from SECRET_KEY
```

Every CMS session ends (sessions live in Redis and are signed with the key) — editors log in
again, their 2FA devices stay; password-reset links already sent stop working; the Telegram
webhook answers 403 until `setup`. Do not add `SECRET_KEY_FALLBACKS`: cutting off stolen
sessions is the point. Check: log in to `/cms/` with 2FA; `telegram_news status`.

#### 6. `POSTGRES_PASSWORD` (at night: new app connections fail for ≈ 1 min)

```bash
new=$(openssl rand -hex 24)
printf "ALTER USER ertaaniqla PASSWORD '%s';\n" "$new" | dc exec -T db psql -U ertaaniqla -q
setenv POSTGRES_PASSWORD "$new"
sed -i -E "s|^(DATABASE_URL=postgres://[^:]+:)[^@]*@|\1${new}@|" .env; chown deploy:deploy .env; chmod 600 .env
unset new
dc up -d --no-deps --wait web worker beat backup && dc exec nginx nginx -s reload
dc exec -T backup /scripts/backup.sh && dc exec -T backup ls -la /backups | tail -3   # a fresh dump
```

`psql` inside the `db` container uses the local socket (`trust`), so it needs no password; the app
connects over TCP (`scram-sha-256`). Compose builds `DATABASE_URL` / `PGPASSWORD` of web, worker,
beat and backup from `POSTGRES_PASSWORD`. The `POSTGRES_PASSWORD` of the `db` service itself only
matters when `pgdata` is first created — the `ALTER USER` is what changes it; `db` is not
re-created (`--no-deps`). The restore test uses its own random password.

#### 7. `PII_ENCRYPTION_KEYS` (newest first; rotation command `rotate_pii_keys`)

```bash
new=$(dc exec -T web python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())")
sed -i "s|^PII_ENCRYPTION_KEYS=|PII_ENCRYPTION_KEYS=${new},|" .env; chown deploy:deploy .env; chmod 600 .env; unset new
dc up -d --no-deps --wait web worker beat && dc exec nginx nginx -s reload
dc exec web python manage.py rotate_pii_keys          # "<model>: N row(s) re-encrypted (…)", "done: N row(s)"
# only after "done": drop the old key(s) = everything after the first comma
sed -i -E "s|^(PII_ENCRYPTION_KEYS=[^,]+),.*|\1|" .env; chown deploy:deploy .env; chmod 600 .env
dc up -d --no-deps --wait web worker beat && dc exec nginx nginx -s reload
dc exec web python manage.py rotate_pii_keys          # again, with the new key only: succeeds = no row left on the old key
```

Never drop the old key before `rotate_pii_keys` printed `done` — rows still under it become
unreadable. Dumps made before the rotation (`/backups`, 7 days; the Telegram copies) hold PII under
the **old** key: keep it in the password manager as «PII key, dumps until YYYY-MM-DD» as long as
those dumps exist. Check: open a recent form submission in the CMS — contact fields readable.

#### 8. Turnstile (`TURNSTILE_SECRET_KEY`)

Cloudflare dashboard (the client's account) → Turnstile → the site's widget → *Rotate Secret Key*.
`TURNSTILE_SITE_KEY` is public (it is in every page), it does not need rotating.

```bash
read -rsp "Turnstile secret: " t; echo; setenv TURNSTILE_SECRET_KEY "$t"; unset t
dc up -d --no-deps --wait web worker && dc exec nginx nginx -s reload
```

Check: send a test question through a public form → accepted; `dc logs --tail 100 web | grep -i turnstile` — no errors.

#### 9–10. `METRICS_BASIC_AUTH`, `GRAFANA_ADMIN_PASSWORD`, `SONAR_DB_PASSWORD`

```bash
setenv METRICS_BASIC_AUTH "prometheus:$(openssl rand -hex 24)"
dc up -d --no-deps --wait web && dc exec nginx nginx -s reload
setenv GRAFANA_ADMIN_PASSWORD "$(openssl rand -hex 24)"   # monitoring profile is off (D-086): nothing to restart
setenv SONAR_DB_PASSWORD "$(openssl rand -hex 24)"        # SonarQube is not running on this server
```

`/metrics` is also limited to internal networks by nginx. Grafana keeps its own copy of the admin
password after its first start: if the monitoring profile is ever on, change it in Grafana too.

#### Verify (after all steps)

```bash
for p in /uz/ /ru/ /healthz/; do curl -s -o /dev/null -w "$p %{http_code}\n" --resolve ertaaniqla.uz:443:127.0.0.1 https://ertaaniqla.uz$p; done   # all 200
dc ps                                                 # all healthy
python3 docker/scripts/opsbot.py status; python3 docker/scripts/opsbot.py security
python3 docker/scripts/opsbot.py offsite              # new passphrase works (Telegram: «yuborildi»)
python3 docker/scripts/opsbot.py restore-test         # new dump restores; RTO in Telegram
gh workflow run security-scan.yml                     # from the laptop: external scan green
```

Plus: CMS login with 2FA, bot `/status`, one test form submission, the next deploy green.

#### Clean up

```bash
ls -la /srv/ertaaniqla/prod/.env.bak-*               # every one of them holds leaked secrets
shred -u /srv/ertaaniqla/prod/.env.bak-*              # only after the new .env is in the password manager
```

Delete any other copy (laptop Downloads, scratch files, old password-manager entries of the
leaked values — except the old PII key and backup passphrase kept *labelled* for old dumps).
Write the incident (what leaked, when, what was rotated) in `docs/DECISIONS.md` / the incident issue.

#### Oldini olish (prevention)

- The current `.env` is kept in the developer's password manager (secure note) and updated after
  every change. It is **not** in any backup: without `PII_ENCRYPTION_KEYS` a restored database has
  unreadable personal data, without `OPS_BACKUP_PASSPHRASE` the Telegram copies cannot be opened,
  and `DJANGO_SECRET_KEY` must be recreated. Copy it only through your own terminal
  (`ssh -t … less /srv/ertaaniqla/prod/.env`), never through a chat, e-mail or Telegram.
- Old PII keys and old backup passphrases stay in the password manager, labelled with dates, while
  dumps made with them exist; after that they are deleted.
- `.env.bak-*` files are deleted once the `.env` they precede is saved in the password manager —
  each editing script (`set_backup_passphrase.sh`, manual edits) leaves one behind.
- Reboot after kernel / libc updates (`/xavfsizlik` → «Qayta yuklash kerak», or
  `/var/run/reboot-required`): at night, `systemctl reboot`; measured 2027-01-01: site back in
  ≈ 2 min, every container returns by itself (`restart: unless-stopped`), timers resume.
- SSH keys carry a passphrase; only the developer and the GitHub deploy key are in
  `authorized_keys`. Anyone else gets their own key line, removed when they leave.
- 2FA on every account that can reach production: GitHub, Telegram (cloud password), Eskiz,
  dicloud, Cloudflare.

## 5. Routine operations

| When | What |
|---|---|
| Daily (automatic) | backup 02:00; certbot renew check every 12 h; Dependabot PRs Monday |
| Weekly (automatic) | restore test Sunday 03:30; base image rebuild + trivy (GitHub `Weekly rebuild`, Monday 02:00 UTC) |
| Weekly (you, 10 min) | Grafana overview; Sentry new issues; merge Dependabot PRs after CI green |
| Monthly | `docker system prune -f`; check disk (`df -h`, `docker system df`); review `pip-audit` output in CI |
| Quarterly | full restore drill into a scratch container (§3.1) and a **timed** rebuild on a throw-away VPS (§1.3); rotate `METRICS_BASIC_AUTH` and Grafana password |
| Before launch | `docs/LAUNCH_CHECKLIST.md` (M7) |

Useful commands:
```bash
dc ps; dc top web                              # state
dc exec web python manage.py shell             # Django shell
dc run --rm web python manage.py rebuild_search
dc run --rm web python manage.py purge_pii     # manual retention run (beat does it nightly)
dc exec redis redis-cli info memory
docker exec ertaaniqla-prod-db-1 psql -U ertaaniqla -c 'select count(*) from wagtailcore_page'
ssh -L 3000:127.0.0.1:3000 -L 16686:127.0.0.1:16686 deploy@vps   # Grafana :3000, Jaeger :16686
dc run --rm web python manage.py find_placeholders --fail   # launch gate: no [[TODO]]/[[VERIFY]] live
```

### 5.0 Telegram channel → news (D-109)

Every post of the channel @erta_aniqla becomes a published news item in the channel's own list
«Yangiliklar» (uz → /uz/yangiliklar/, ru → /ru/novosti/ since `client_update_20261101`;
«Foydali maʼlumotlar» moved to /uz/foydali-malumotlar/, /ru/poleznaya-informatsiya/; the list with
«Telegram channel posts» ticked in the CMS, D-109 2026-10-31), a bilingual post → both, linked as a translation); an edited post updates the
item while nobody has edited it in the CMS. Code: `apps/posts/telegram.py`, webhook
`/telegram/webhook/` (secret header, 403 otherwise).

1. A bot of its own (not the alerts bot): @BotFather → `/newbot`; add the bot to the channel as
   an **administrator** (no rights needed — admins are the only bots Telegram sends posts to).
2. Production `.env`: `TELEGRAM_NEWS_BOT_TOKEN=<token>`, `TELEGRAM_NEWS_CHANNEL=erta_aniqla`;
   `dc up -d --no-deps --wait web worker` (recreate so the variables are read), then
   **`dc exec nginx nginx -s reload`** — nginx keeps the old container's IP and answers 502
   (stale cached pages hide it) until reloaded. Done on prod 2026-10-30.
3. Once: `dc exec web python manage.py telegram_news setup` — checks the bot is an admin of the
   channel and registers `<SITE_BASE_URL>/telegram/webhook/` (max_connections=1).
4. Check: `dc exec web python manage.py telegram_news status` → `pending_update_count: 0`, no
   `last_error_message`. Logs: logger `ertaaniqla.telegram`.

Earlier posts (a bot never sees posts from before it joined): `dc exec web python manage.py
telegram_news import --last 20` reads the public page t.me/s/erta_aniqla and publishes the last N
posts the same way, with their own dates (safe to run again: published posts are skipped). Done
on prod 2026-10-30 with 20, then with 100 = the whole channel (87 posts with words, ids 31–262;
they date from Apr–Dec 2025, so they list after the 2026 items). Big videos show Telegram's
«Media is too big — view in Telegram» in the embed: Telegram's own limit. Not covered by Telegram: a **deleted** post (unpublish the item in the CMS). Rotating the token or `DJANGO_SECRET_KEY` changes the webhook secret: run `setup`
again. Stop: `telegram_news remove`.

### 5.1 CMS users, roles and 2FA

Roles are the groups **Editor**, **Medical Reviewer**, **Admin** (`apps/users/roles.py`, DECISIONS
D-040/D-041); they and the "Medical review" workflow are re-ensured after every `migrate`
(`manage.py setup_roles` does the same by hand; it never removes permissions).

```bash
dc exec web python manage.py createsuperuser                       # developer account
dc exec web python manage.py shell -c "from apps.users.models import User; from django.contrib.auth.models import Group; u=User.objects.get(username='NAME'); u.groups.set([Group.objects.get(name='Editor')])"
# lost phone: delete the user's TOTP device(s); at the next login they enrol a new one
dc exec web python manage.py shell -c "from django_otp.plugins.otp_totp.models import TOTPDevice; TOTPDevice.objects.filter(user__username='NAME').delete()"
dc run --rm web python manage.py axes_reset_username NAME           # unlock after 5 failed logins
```

- A user is in **one** role. Doctors get *Organisation* filled (shown in the badge).
- `create_demo_staff` is for dev and **staging UAT only** (`--allow-non-debug`); it refuses prod
  settings unless `ENVIRONMENT=staging`. Remove demo users before launch (LAUNCH_CHECKLIST §3).

## 6. Secret rotation

| Secret | How |
|---|---|
| `DJANGO_SECRET_KEY` | new 64-char value in `.env` → `dc up -d web worker beat`. Sessions and password-reset links are invalidated; users log in again. |
| `PII_ENCRYPTION_KEYS` (Fernet) | **prepend** the new key (comma-separated, newest first) → `dc up -d web worker beat` → `dc run --rm web python manage.py rotate_pii_keys` (re-encrypts every row with the newest key) → remove the old key from `.env` → restart. Never remove the old key before the rotation command finished. |
| `POSTGRES_PASSWORD` | `dc exec db psql -U ertaaniqla -c "ALTER USER ertaaniqla PASSWORD 'new'"` → update `.env` → `dc up -d` (web, worker, beat, backup, postgres-exporter read it) |
| `RESTIC_PASSWORD` | `dc run --rm backup restic key add` (enter new) → update `.env` → `restic key remove <old id>` |
| `TURNSTILE_*`, `SENTRY_DSN`, `TELEGRAM_*`, `METRICS_BASIC_AUTH`, `GRAFANA_ADMIN_PASSWORD` | update `.env` → `dc up -d` for the services that use them |
| Deploy SSH key | new key pair → `authorized_keys` of `deploy` → GitHub secret `DEPLOY_SSH_KEY` → remove the old line |
| After a leak of `.env` | follow §4.6: contain first, then this table in its order, with exact commands |
| CMS user compromise | Wagtail → Users → disable; `dc run --rm web python manage.py changepassword <user>`; check revisions; rotate `DJANGO_SECRET_KEY` |

## 7. Staging and dev

Both are set up the same way (dev: `/srv/ertaaniqla/dev`, project `ertaaniqla-dev`,
`dev.<DOMAIN>`, `DEV_DOMAIN` / `DEV_UPSTREAM` in the prod `.env`, same htpasswd file; together
they use ≈ 1 GB next to production — `compose.staging.yml` keeps them small). Never load a raw
production dump into them: it holds personal data (spec §8) — seed them with `seed_content`.

Same VPS, second compose project, no public ports. The **production nginx** serves
`https://staging.<DOMAIN>` (certificate includes it — `STAGING_DOMAIN` in `.env`, added by
`init_letsencrypt.sh`), proxies to `ertaaniqla-staging-web-1:8000` on the prod network and
requires HTTP basic auth (`X-Robots-Tag: noindex`).

```bash
# once
sudo -u deploy git clone <repo> /srv/ertaaniqla/staging && cd /srv/ertaaniqla/staging
cp .env.example .env      # ENVIRONMENT=staging, own POSTGRES_PASSWORD/SECRET_KEY/PII keys,
                          # DJANGO_ALLOWED_HOSTS=staging.ertaaniqla.uz, SITE_BASE_URL=https://staging.ertaaniqla.uz,
                          # RESTIC_REPOSITORY empty (local dumps only)
docker run --rm httpd:2.4-alpine htpasswd -nbB editor 's3cret' > /srv/ertaaniqla/staging.htpasswd
# in the PROD .env:  STAGING_DOMAIN=staging.ertaaniqla.uz  STAGING_HTPASSWD=/srv/ertaaniqla/staging.htpasswd
cd /srv/ertaaniqla/prod && dc up -d nginx     # picks up the htpasswd mount + vhost

# run / update (CI does this on every push to main via deploy.sh staging)
cd /srv/ertaaniqla/staging
docker compose -p ertaaniqla-staging -f compose.yml -f compose.prod.yml -f compose.staging.yml up -d
```
`compose.staging.yml` parks nginx/certbot/nginx-reloader in an unused profile, joins the web
container to `ertaaniqla-prod_default`, and keeps backups local. Seed it with `seed_content`
(+ `import_institutions`); a copy of prod only after removing personal data.

## 8. Scaling notes

* `docker compose up -d --scale web=2` works (stateless web; sessions in Redis; nginx upstream resolves both).
* PgBouncer only when connections exceed ~200 (TODO_HARDENING H-004).
* Media to S3-compatible storage inside Uzbekistan: set `MEDIA_STORAGE=s3` + `S3_*`, run `dc run --rm web python manage.py migrate_media_to_s3` (M8 if needed) — `django-storages` is already wired.

## 9. Delivery pipeline, code analysis, traces, logs, audit (ADR-0005)

```
local:  git commit (pre-commit: ruff, format, secrets) → git push (pre-push: ruff, mypy, pytest -x)
        full local gate before a risky push: make ci-local  (check + tailwind + docker image)
CI:     quality (ruff, mypy, pytest ≥85 %, pip-audit, translations, check --deploy)
        → sonarqube (scan + quality gate)  ┐
        → frontend → a11y-perf             ┴→ build (buildx, trivy, SBOM, push ghcr.io, nginx -t, compose/promtool)
CD:     deploy-staging (auto) → deploy-prod (approval) → smoke → Telegram;  rollback.yml = any tag
ops:    Prometheus+Alertmanager (metrics) · Loki+Alloy (logs, audit) · Jaeger (traces) · Grafana · Sentry
```

### 9.1 Local hooks (once per clone)

```bash
uv run pre-commit install        # installs pre-commit AND pre-push hooks
make ci-local                    # optional full gate (needs Docker)
```

### 9.2 SonarQube (self-hosted)

```bash
# on the VPS, once (vm.max_map_count is set by bootstrap_vps.sh; check: sysctl vm.max_map_count)
sudo -u deploy git clone <repo> /srv/ertaaniqla/sonarqube && cd /srv/ertaaniqla/sonarqube
cp .env.example .env && sed -i "s/^SONAR_DB_PASSWORD=.*/SONAR_DB_PASSWORD=$(openssl rand -hex 24)/" .env
make sonar-up                     # compose project ertaaniqla-sonarqube, joins the prod network
```
DNS: `sonar.<DOMAIN>` → the VPS. Certificate: set `SONAR_DOMAIN` in the **prod** `.env` and add the
name to the existing certificate:
`dc run --rm certbot certonly --webroot -w /var/www/certbot --expand -d <every existing name> -d sonar.<DOMAIN> && dc exec nginx nginx -s reload`
(on a fresh VPS `make tls-init` includes `SONAR_DOMAIN` automatically).

First login `https://sonar.<DOMAIN>` as `admin` / `admin` → change the password immediately →
*Administration → Security*: **Force user authentication = on** → *Projects → Create* `ertaaniqla`
(main branch `master`) → *My Account → Security*: generate a **project analysis token**.
GitHub → Settings → Secrets and variables → Actions: variable `SONAR_HOST_URL=https://sonar.<DOMAIN>`,
secret `SONAR_TOKEN`. From the next push the `sonarqube` job runs; a failed quality gate stops
the image build. Local scan: `make test && SONAR_HOST_URL=… SONAR_TOKEN=… make sonar`.
Upgrade: bump the image tag in `compose.sonarqube.yml`, `make sonar-up`, open
`https://sonar.<DOMAIN>/setup` if it asks for a database migration. No backup needed: every
result is rebuilt by the next scan.

### 9.3 Logs (Loki + Alloy) and audit

Part of `make prod-up` (profile `monitoring`). Alloy reads every container's stdout through the
docker socket (read-only) and ships it to Loki (30 days). Labels: `project`, `service`,
`container`, `stream`, `level`; everything else via `| json`.

```logql
{project="ertaaniqla-prod", service="web"} | json | levelname="ERROR"
{project="ertaaniqla-prod", service="web"} |= "ertaaniqla.audit" | json | event="auth.login_failed"
{project="ertaaniqla-prod", service="nginx"} | json | status >= 500
{project="ertaaniqla-prod"} |= "<request_id or trace_id>"
```
Dashboard *Erta aniqla — logs & audit*: failed logins, lockouts, privilege changes, error volume,
audit trail, error stream (click `trace_id` → Jaeger). Audit alerts live in
`docker/monitoring/loki-rules/fake/audit.yml` (Loki ruler → Alertmanager → Telegram).

The same audit events (except unknown usernames and deleted users) are visible without Grafana
in **CMS → Reports → Site history** ("Login", "Failed login", "Roles", "Personal data viewed", …)
and in each user's / question's history.

Audit events: `auth.login`, `auth.logout`, `auth.login_failed`, `auth.lockout`,
`auth.password_changed`, `user.created`, `user.deleted`, `user.superuser_changed`,
`user.staff_changed`, `user.active_changed`, `user.groups_changed`, `role.permissions_changed`,
`2fa.device_added`, `2fa.device_removed`, `pii.viewed`, `cms.<wagtail action>`.

### 9.4 Traces (OpenTelemetry → Jaeger)

Enable in the prod `.env`: `OTEL_EXPORTER_OTLP_ENDPOINT=http://jaeger:4318` → `dc up -d web worker beat`.
Sampling 10 % (`OTEL_TRACES_SAMPLER_ARG`); switch off instantly with `OTEL_SDK_DISABLED=true`.
UI: `ssh -L 16686:127.0.0.1:16686 deploy@vps` → http://localhost:16686 (services `ertaaniqla-web`,
`ertaaniqla-worker`, `ertaaniqla-beat`). Spans: request → SQL statements (no parameters) → Celery
publish → task. `/healthz/`, `/readyz/`, `/metrics` and static files are not traced. Staging has
no Jaeger: leave the endpoint empty there.

## 10. Local production rehearsal (laptop)

Runs the **production image** with nginx (TLS), worker, beat, backup and the whole `monitoring`
profile on a developer machine, as compose project `ertaaniqla-local` (the dev stack is untouched).
The first run (2026-09-24) found five production bugs that unit tests could not see: healthcheck
`Host: localhost` rejected by `ALLOWED_HOSTS`, Prometheus scrape redirected to https, nginx
keeping the old `web` IP after a recreate (502), worker/beat/backup inheriting the web
healthcheck, and the Celery queue metric never being exported.

1. `.env.localprod` (gitignored): copy `.env.example`, then set `DJANGO_SETTINGS_MODULE=config.settings.prod`,
   `DOMAIN=ertaaniqla.localhost`, `DJANGO_ALLOWED_HOSTS=ertaaniqla.localhost`,
   `DJANGO_CSRF_TRUSTED_ORIGINS=https://ertaaniqla.localhost`, `WEB_IMAGE=ertaaniqla/web:prod`,
   `OTEL_EXPORTER_OTLP_ENDPOINT=http://jaeger:4318`, fresh `DJANGO_SECRET_KEY`, `PII_ENCRYPTION_KEYS`,
   `POSTGRES_PASSWORD`, `METRICS_BASIC_AUTH`, `GRAFANA_ADMIN_PASSWORD`, `TURNSTILE_SECRET_KEY=local-dummy`,
   `TELEGRAM_BOT_TOKEN=000000:dummy`, `TELEGRAM_ALERT_CHAT_ID=-1` (alertmanager refuses to start without them).
   **Never `DOMAIN=localhost`**: prod sends HSTS with `includeSubDomains` for a year and the
   browser would force https on every other local project.
2. Self-signed certificate into the `ertaaniqla-local_letsencrypt` volume (step 1 of
   `docker/scripts/init_letsencrypt.sh`, with `-p ertaaniqla-local` and the local compose files).
3. `make local-prod-up`, then seed:
   `docker exec ertaaniqla-local-web-1 sh -c "python manage.py seed_content --lang uz,ru && python manage.py import_institutions data/institutions.sample.csv && python manage.py rebuild_search"`
   and `createsuperuser` (2FA enrolment happens on first CMS login).
4. Site `https://ertaaniqla.localhost/` (accept the certificate), CMS `/cms/`,
   Grafana `http://127.0.0.1:3000`, Jaeger `http://127.0.0.1:16686`.
   Differences from a server: node-exporter sees the Docker VM (no disk panel), blackbox skips
   certificate verification. `make local-prod-down` stops it; volumes are kept.

## Small server (D-086)

For a budget VPS (2 vCPU / 2–4 GB RAM / 40–60 GB SSD) add the third compose file and leave the
monitoring and ClamAV profiles off:

```
docker compose -f compose.yml -f compose.prod.yml -f compose.small.yml up -d
```

It lowers Postgres to 128 MB shared buffers, Redis to 64 MB, gunicorn to 2 workers and Celery to
one process, and keeps logs to 3 × 10 MB per service. Videos are YouTube embeds (no transcoding).
Watch `docker stats` the first weeks: if memory stays above 80 %, raise the VPS to 4 GB RAM (no
reinstall). Backups must leave the server: restic to another host, or copy the nightly archive to
the client's own disk.
