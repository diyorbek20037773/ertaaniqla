# PROGRESS.md — autopilot state (read this first after a context reset)

> Written as instructions to a future me who remembers nothing.
> Rules: AUTOPILOT_PROMPT.md. Constitution: docs/ENGINEERING_SPEC.md. Spec: docs/TZ_concept_ru.md (wins).
> Narrate in Uzbek; code/commits/dev docs in English.

## Environment facts (verified 2026-09-15)

- Windows 11, Git Bash + PowerShell. Python 3.12.0 at `C:/Users/diyor/AppData/Local/Programs/Python/Python312/python.exe`; `uv 0.12.9` manages the venv (`.venv`, Python 3.12).
- Docker Desktop 29.x installed; daemon must be started manually (`Start-Process "C:\Program Files\Docker\Docker\Docker Desktop.exe"`).
- Local PostgreSQL 18 service running on 5432 (used only as fallback; compose runs postgres:16-alpine on **5433** to avoid the clash).
- gettext at `C:/Users/diyor/AppData/Local/Programs/gettext-iconv/bin` (prepend to PATH before `makemessages` / `compilemessages`).
- `winget` is not on PATH inside the PowerShell tool: call `$env:LOCALAPPDATA\Microsoft\WindowsApps\winget.exe`. GNU make / ffmpeg winget installs were re-run 2026-09-15 (verify with `Get-Command make, ffmpeg` after refreshing PATH).
- Node 22 available; `npm run build` → `static/dist/` (CSS 2.6 KB gz, JS 37.7 KB gz; budgets 40/50 KB).
- Host port 8000 is taken by another compose project (`uvaleniya`); `.env` sets `WEB_PORT=8001` and `INSTALL_DEV=1` (dev image with debug toolbar).
- Docker on Windows/Git Bash: prefix `MSYS_NO_PATHCONV=1` when passing `-e VAR=/path` or `-v` (otherwise `/tmp/...` becomes `C:/Users/...` **inside the container/bind mount** — this once created a `C:` directory in the repo that broke the image build context).
- Tools without make: `.venv/Scripts/ruff`, `.venv/Scripts/mypy`, `.venv/Scripts/python -m pytest --cov`, `.venv/Scripts/python scripts/check_translations.py`.

## DESIGN RULE (developer instruction, 2026-09-15 — applies to every milestone)

The UI design is made by a separate designer and arrives later (Figma). Until then:

- Build everything **design-independent at full quality**: models, blocks, i18n, seed tree, search,
  media, directory, tools, forms, security, DevOps, tests.
- Visual layer = **clean WIREFRAME level only**: semantic HTML, correct component structure in
  `templates/components/`, tokens in `static/src/tokens.css`, neutral grey palette, system font,
  simple spacing. **No** visual polish, illustrations, animations, custom icons, hero art,
  pixel-level styling.
- Every visual decision lives in exactly two places: `static/src/tokens.css` and
  `templates/components/`. Designer's work must be applicable later **without touching Python**.
- M2 and M5: skip the "beautiful design" parts; keep accessibility, performance budgets, print CSS,
  structure.
- New milestone **M5b — Design integration** (run when Figma arrives).
- Deliver `docs/COMPONENT_INVENTORY.md` (ru + uz): every UI component and page template with
  purpose, fields, states (mobile/desktop, empty/error) — hand-off document for the designer.
  Created in M1 once the component set exists; kept current in every later milestone.

## Decisions taken so far (details in docs/DECISIONS.md)

- D-001 Django **5.2 LTS** + Wagtail **7.0 LTS** instead of 5.1/6.x (EOL; wagtail-localize needs ≥5.2/≥7.0). ADR-0001.
- D-002 Compose Postgres published on host port 5433.
- D-003 Wireframe-only UI until Figma arrives (see DESIGN RULE).
- D-004 In-house `EncryptedTextField` (Fernet). D-005 custom User/Image/Document models in M0.
- D-006 static Celery beat schedule. D-007 CMS at `/cms/`. D-008 Turnstile. D-009 FTS config `ertaaniqla`.
- D-010 DirectoryPage inside women section + short-URL redirects. D-011 provider iframes, no oEmbed. D-012 two banners (site + home). D-013 women care/after `show_in_menus=False`. D-014 `<details>` nav/accordions. D-015 regions/services/locales via data migrations.
- D-016…D-026 (M2–M4): bilingual search, OG task, video pipeline, consent in `clean()`, upload hardening, Leaflet bundle, tool texts in CMS, no separate route page, anti-spam stack, retention jobs, glossary tooltips.
- D-027 Alpine CSP build. D-028 page cache = version-bump middleware. D-029 Metrika only after consent. D-030 share bar order + story image. D-031 `MaterialsPage` in media_library. D-032 pa11y/Lighthouse CI job.
- D-033 nginx official image + envsubst templates, gzip only. D-034 pg_dump + restic, weekly restore test into scratch DB. D-035 bash-loop scheduler. D-036 monitoring compose profile. D-037 staging = 2nd compose project behind prod nginx. D-038 PG client 16 pinned. D-039 TLS placeholder bootstrap.

## Milestones

- [x] Read ENGINEERING_SPEC, TZ, AUTOPILOT_PROMPT fully.
- [x] **M0 — Scaffold** — DONE, tagged `m0` (commit d87c7b2)
  - [x] PROGRESS.md (this file)
  - [x] pyproject.toml + uv.lock, .python-version (Django 5.2.17, Wagtail 7.0.x, 136 packages)
  - [x] config/ (settings base/dev/prod/test/build, urls, wsgi, asgi, celery)
  - [x] apps/: all 14 apps registered; `core` (healthz/readyz/robots/sitemaps/metrics, request-id middleware, JSON logging, Sentry scrub, `EncryptedTextField`, FTS migration), `users.User`, `media_library.PortalImage/PortalDocument`
  - [x] templates/base.html + components (header, nav, lang_switch, footer), 404/429/500/lockout; static/src (tokens.css, input.css, main.js); package.json; tailwind.config.js; `npm run build` OK
  - [x] Makefile (all §15 targets), compose.yml/.dev/.prod, docker/web/Dockerfile (multi-stage, `INSTALL_DEV` arg), docker/scripts (entrypoint, wait-for, healthcheck). docker/nginx + backup scripts → M6
  - [x] .env.example (every variable), .gitignore, .dockerignore, .editorconfig, .pre-commit-config.yaml
  - [x] .github/workflows/ci.yml (quality · frontend budgets · build + trivy)
  - [x] docs/TZ_TRACE.md, docs/DECISIONS.md, docs/ADR/0001-stack.md, 0002-dmed.md, 0003-i18n.md, docs/TODO_HARDENING.md
  - [x] tests: 36 tests (infra, fields, sentry, degraded paths, prod settings + `check --deploy`), coverage 94.9 %
  - [x] locale/uz + ru `django.po` filled (46 strings, real Uzbek Latin + Russian) and compiled; translation check green
  - [x] ruff clean · mypy clean (50 files) · pip-audit clean · prod image builds
  - [x] Gate: compose web on :8001 → healthz 200, readyz {db ok, cache ok}, / → /uz/, /uz/ 200, /cms/login/ 200, 404 page OK; tagged `m0`
- [x] **M1 — Content model + i18n + seeded tree** — DONE, tagged `m1`
  - [x] `BasePage` (og_image, noindex, reviewed_by/at, medically_verified, `get_section`, `reading_time`, `verified_badge`) — `apps/core/models.py`
  - [x] `HomePage` (hero, section cards, stats ≤3, featured articles ≤6 / videos ≤3, home banner), `SectionIndexPage` (section_key, tagline, colours, icon, intro, `get_menu_items`), `TopicIndexPage`, `ArticlePage`, `DirectoryPage` (list + GET filters; map/HTMX/CSV in M4), `Video` snippet (fields per spec; transcoding M3), `Term`, `Institution/Region/Service` (+ data migration: 14 regions, 8 services)
  - [x] all 18 blocks of spec §4.3 in `apps/articles/blocks.py` + `templates/blocks/*.html` + clean/render tests; embeds parsed offline (`apps/articles/embeds.py`, D-011)
  - [x] `SiteSettings` (hotline, socials, footer/disclaimer/legal uz+ru, emergency banner, partner logos, Metrika)
  - [x] Locales uz/ru via core migration 0002; hreflang + x-default; canonical = Wagtail Site hostname; language switcher → translated counterpart → section → root; `uz_Cyrl` .po stub
  - [x] `seed_content --lang uz,ru` — full TZ tree (2 sections, 4 topics, 17 articles, 1 directory, home) ×2 locales, glossary terms, redirects `/uz/qayerga-murojaat/`, idempotent (2nd run: created=0 updated=0, ~2.5 s)
  - [x] base layout, `data-section` theming + CMS colour override (nonce'd style), mega-menu (`<details>`, 5 items/section, cached 1 h + signal invalidation), breadcrumbs, footer (disclaimer, hotline, socials, partners), `print.css` skeleton, `components.css`
  - [x] `docs/COMPONENT_INVENTORY.md` (ru+uz), `docs/CONTENT_MODEL.md`, DECISIONS D-010…D-015, TZ_TRACE rows updated
  - [x] 238 new UI strings translated uz+ru (`scripts/translations_m1.py`), check green
  - [x] Gate: `test_every_live_page_returns_200_in_both_languages` (54 pages), `assertNumQueries` ≤ 40 on section index, translations complete, Playwright 390 px screenshots (10) in `tests/e2e/screenshots/`, menu + language-switch e2e green; coverage 94.65 %; ruff/mypy clean; `check --deploy` OK
- [x] **M2 — Components, home, search** — DONE, tagged `m2` (structure + a11y only, D-003)
  - [x] every block rendered with structure/a11y in both locales (`test_every_block_renders_in_both_locales`); steps, columns, cards, symptom urgency (colour + icon + text), stat, callouts, table, faq `<details>`, quote, cta, embed click-to-load — all from M1
  - [x] home: section cards, stats strip, featured articles/videos, settings banner (M1) — verified by `tests/home`
  - [x] search: `apps/search` — Postgres FTS (`ertaaniqla` = simple + unaccent) over both locales, uz/ru synonym groups, Latin↔Cyrillic transliteration, apostrophe normalisation, FTS + title autocomplete merge, visitor language first; view at `/uz/qidiruv/?q=` / `/ru/poisk/?q=` (translated URL segment), HTMX search-as-you-type + plain GET fallback; `rebuild_search` command
  - [x] axe-core (Playwright init script, CSP-safe) on 6 pages: 0 serious/critical (children brand darkened to #8a5a00 for 4.5:1)
  - [x] Gate: search tests (uz "saraton" → ru «рак» pages; «скрининг» → `/uz/ayollar/skrining/`), block render both locales, a11y e2e green, coverage 95 %
- [x] **M3 — Media & stories** — DONE, tagged `m3`
  - [x] `media_library.services`: ffmpeg/ffprobe pipeline (720p/480p H.264 + poster → default storage, status machine uploaded→processing→ready/failed with error text), Celery task `media_library.transcode_video` (queue `media`, enqueued on upload via post_save + on_commit); MIME sniffing (libmagic) for videos/documents/VTT, WebVTT check, EXIF/XMP strip (+ orientation) on image upload
  - [x] private documents: `before_serve_document` hook → 404 for anonymous / users without `choose_document`
  - [x] OG image per page: `apps/core/og.py` (Pillow, bundled DejaVu, section colour, 1200×630), task `core.generate_og_image` on `page_published` → `BasePage.og_image_generated`; `base.html` `og:image` fallback + width/height
  - [x] `stories`: `StoryIndexPage` (`/uz/hikoyalar/` `/ru/istorii/`, section filter tabs) + `PatientStoryPage` (person_display_name, section, diagnosis_short, summary, hero, body, is_anonymised, consent_obtained, consent_guardian, private consent_document); `clean()` blocks publishing without consent (guardian for children); seeded in both languages
  - [x] Gate: container integration test transcodes a generated 2 s 1280×720 sample → 720p + 480p + poster (`docker exec ertaaniqla-web-1 … pytest -m integration`); publishing a story without consent raises ValidationError; OG task produces a 1200×630 PNG; 31 new UI strings uz+ru; coverage 94 %
- [x] **M4 — Directory, tools, FAQ, feedback, glossary** — DONE, tagged `m4`
  - [x] directory: `import_institutions` CSV (upsert by external_id, dry-run, row validation) + `data/institutions.sample.csv` (12 fake rows), HTMX filters (`_results.html` partial), Leaflet map bundle `static/dist/map.js` (D-021) with JSON data island, list fallback
  - [x] tools: `screening.py` rules (mammography 45–65/2y, ultrasound ≤44/2y, HPV 30–50), `selfcheck.py` scoring; `ToolsIndexPage`, `ScreeningToolPage`, `SelfCheckPage` (women + children) with CMS texts, waffle flags, disclaimer, HTMX results, nothing stored
  - [x] faq: `Question` (encrypted contact, consent-gated publication, snippet moderation), `FAQPage` form (honeypot, Turnstile, 5/min rate limit, HTMX), moderator e-mail via Celery, `faq.purge_contacts` beat job
  - [x] feedback: `FeedbackSubmission` + `FeedbackPage`, `feedback.purge_old_submissions` beat job (180 d)
  - [x] glossary: `GlossaryPage` (letters, section, search) + `glossary_wrap` filter on rich_text blocks (cached, invalidated on Term save)
  - [x] shared: `apps/core/antispam.py`, `apps/core/forms.py` (AntiSpamFormMixin, aria error attrs), `apps/core/mail.py` (templated Celery e-mail), footer site links (cached), form components
  - [x] seed: tools index + 3 tool pages, FAQ, feedback, glossary pages in uz+ru (placeholders only); 111 new UI strings uz+ru
  - [x] Gate: screening boundary tests, self-check scoring, purge jobs (freezegun), rate limit (6th POST → 429), CSV import (idempotent, dry-run, invalid rows), HTMX directory filter + map data, e2e a11y on 10 pages, coverage 93 %
- [x] **M5 — SEO, a11y, perf, print, blogger kit** — DONE, tagged `m5` (structure only, D-003)
  - [x] JSON-LD `@graph` per page (`apps/core/seo.py`, `BasePage.get_jsonld`): Organization (+ContactPoint), BreadcrumbList, MedicalWebPage/Article with reviewedBy + lastReviewed, FAQPage, VideoObject (video blocks), MedicalClinic (directory ≤ 50); `{% jsonld %}` on every page incl. search view
  - [x] sitemaps per language: `/sitemap.xml` index → `/uz/sitemap.xml`, `/ru/sitemap.xml` (`apps/core/sitemaps.py`, skips noindex + flag-off tools); robots.txt; canonical; OG/Twitter; Yandex/Google site verification via env; favicon.svg (+ lazy `/favicon.ico` redirect)
  - [x] share bar `{% share_bar %}` (Telegram, WhatsApp, Facebook, copy link, story image 1080×1920 generated on publish → `BasePage.story_image_generated`; migrations `*_story_image_and_privacy`)
  - [x] `MaterialsPage` (blogger kit) `/uz/materiallar/` `/ru/materialy/` — `apps/media_library/materials.py`, audience filter, copy caption/hashtags, seeded uz+ru
  - [x] Yandex.Metrika behind consent banner (`components/consent_banner.html`, `static/src/analytics.js`, `SiteSettings.metrika_id` + `privacy_page`); no GA/GTM
  - [x] accessibility toolbar (`components/a11y_toolbar.html`, `static/src/a11y.js`, tokens react to `html[data-font-scale|data-contrast|data-reduce-motion]`, early nonce'd apply in `base.html`)
  - [x] full `print.css` (article, patient route, self-exam steps, checklists, tools, glossary; chrome hidden, accordions expanded, site-name footer)
  - [x] images: Wagtail `{% picture %}` WebP + JPEG `srcset` in cards/hero; `core.prefetch_renditions` task on publish
  - [x] anonymous page cache `apps/core/cache.PageCacheMiddleware` (version bump on publish/unpublish/move/delete/settings; nonce swap; `PAGE_CACHE_SECONDS` 0 dev/test, 300 prod), nav/footer/glossary fragment caches
  - [x] Alpine switched to CSP build (D-027): `copyButton`, `embedFacade`, `selfCheck` in `main.js`; htmx indicator CSS in components.css; e2e asserts zero CSP console errors
  - [x] CI job `a11y-perf`: seeded preview server → `pa11y-ci` (8 URLs, WCAG2AA) + Lighthouse CI (3 URLs, LCP < 2.5 s, CLS < 0.1, TBT < 200 ms); `make pa11y`, `make lighthouse`; `tests/perf/test_budgets.py` (CSS ≤ 40 KB gz, JS ≤ 50 KB gz, HTML ≤ 60 KB gz)
  - [x] docs: TZ_TRACE (F6, F7, F9, F13, F15, W-05, W-13, C-12, A5–A8 → done), DECISIONS D-027…D-032, TODO_HARDENING H-011…H-014, CONTENT_MODEL (MaterialsPage, SEO), COMPONENT_INVENTORY (share, toolbar, consent, materials, picture)
  - [x] Gate: `tests/core/test_seo.py` (JSON-LD structure per type, sitemaps, share, story image, WebP), `tests/core/test_page_cache.py` (publish → next request MISS with new content), `tests/perf/test_budgets.py`, `tests/media_library/test_materials.py`, `tests/e2e/test_print.py` (print media + toolbar persistence), `tests/e2e/test_csp_alpine.py`; pa11y-ci 8/8 · Lighthouse local: perf 0.98/0.99/0.98, a11y 1.00, LCP 2.1/2.0/2.1 s, CLS 0, TBT 130/48/86 ms
- [x] **M5b — Design integration** — DONE 2026-09-24, tagged `m5b` (ADR-0006, D-056…D-063)
  - [x] M5b-1 tokens/fonts/assets · M5b-2/3 primitives, header, section tabs · M5b-4 landing · M5b-5 content surfaces · M5b-6 remaining pages
  - [x] fixes found: desktop menu missing (nav.js), purged urgency modifiers, untranslated hero strings, a11y-toolbar CLS 0.16 (no-wrap row), font preload
  - [x] Gate: pa11y-ci 9/9 · Lighthouse on compressed preview LCP 2.05/1.85/1.89 s, CLS 0, TBT ≤ 37 ms, a11y 1.00 · e2e 52 passed (axe, print, 390 + 1280 px screenshots) · TZ_TRACE E-11 done, E-13 contrast deviation
  - [ ] **M5c** children's section visuals — waiting for the client's Figma frames (D-060)
- [x] **M6 — Production DevOps** — DONE, tagged `m6`
  - [x] `compose.prod.yml`: nginx (templates + envsubst, `DOMAIN`/`DOMAIN_ALT`/`STAGING_*`), certbot + `nginx-reloader`, limits (web 4g, db 4g + tuned postgres flags, worker 2g, redis 640m, backup 1g), json-file 50m×5, `backup` container, `clamav` profile, **`monitoring` profile** (prometheus, alertmanager→Telegram, grafana on 127.0.0.1:3000, nginx/postgres/redis/node/blackbox exporters); `compose.staging.yml` (no ports, joins prod network)
  - [x] `docker/nginx/`: `nginx.conf` (JSON anonymised log, rate zones general 30r/s · cms_login 5r/m · form_post 10r/m POST-only, micro-cache, 444 default vhost, stub_status :8080), `templates/ertaaniqla.conf.template` (80→443, alt hosts→canonical, TLS 1.2/1.3 + OCSP, maintenance flag → 503 page, `/healthz/` `/readyz/` `/metrics` (internal), `/cms/` 512m + allow-list, forms zone, micro-cache 10 s, staging vhost with basic auth + lazy upstream), snippets (security headers, cache: static 1y immutable / media 30d / mp4 byte-range + throttle / **404 for `/media/documents/` and `/media/videos/source/`**, gzip + gzip_static, proxy, tls, cms_allowlist), `maintenance/maintenance.html` (uz+ru)
  - [x] scripts: `backup.sh` (pg_dump -Fc + restic 7d/4w/6m + check + textfile metrics), `restore.sh` (local dump / restic snapshot → drop+create → pg_restore, page count), `restore_test.sh` (weekly, scratch DB), `backup_cron.sh` (loop scheduler, Asia/Tashkent), `notify.sh` (Telegram), `init_letsencrypt.sh` (placeholder cert → real cert), `nginx_test.sh` (`nginx -t` in the image), `deploy.sh` (ssh: pull → migrate → `up --wait web` → worker/beat/backup/nginx → smoke), `smoke.sh`, `scripts/bootstrap_vps.sh` (docker, deploy user, sshd, ufw, fail2ban, unattended-upgrades, swap, sysctl, clone)
  - [x] monitoring: `prometheus.yml` (placeholders filled by sed at start), `alert_rules.yml` (12 rules: TargetDown, SiteDown, High5xxRate >1 %, HighLatencyP95 >1 s, DiskAlmostFull >80 %, BackupTooOld >26 h, RestoreTestTooOld, CertificateExpiringSoon <14 d, CeleryQueueBacklog >100, PostgresDown, RedisDown, HostMemoryPressure), `alertmanager.yml` (Telegram), `blackbox.yml`, Grafana provisioning + `ertaaniqla-overview.json` (18 panels)
  - [x] CI: `build` job + SBOM (syft) + `nginx -t` + compose config + promtool/amtool; `deploy-staging` (auto on main) → `deploy-prod` (environment approval); `rollback.yml` (workflow_dispatch env + tag); `weekly-rebuild.yml` (base image + trivy → :latest); `.github/dependabot.yml`
  - [x] image: Postgres client pinned to **16** (PGDG; Debian trixie ships 17 → dumps unrestorable on PG16, found by the gate); `collectstatic --ignore=src` (manifest storage choked on `static/src/map.css` `@import`)
  - [x] commands (spec §6/§8, were missing): `purge_pii` (+ `--dry-run`), `rotate_pii_keys`, `check_links` (+ `--external`) with tests
  - [x] `.env.example`: DOMAIN/DOMAIN_ALT/STAGING_*/LETSENCRYPT_EMAIL/WEB_IMAGE/GRAFANA_*/BACKUP_AT…, plus previously undocumented MEDIA_ROOT, DJANGO_EMAIL_BACKEND, DEV_LOCMEM_CACHE, TEST_DATABASE_URL (now enforced by `tests/ops/test_ops_config.py::test_env_example_documents_every_setting`)
  - [x] Makefile: `restore-test`, `nginx-test`, `compose-check`, `ops-check`, `prod-up/down`, `tls-init`, `maintenance-on/off`; `deploy` takes `TAG`
  - [x] docs: `docs/RUNBOOK.md` (deploy, rollback, backup/restore, incident table, routine ops, secret rotation, staging, scaling), `docs/SECURITY.md` (assets, 7 threat classes → controls, reporting, accepted risks), ADR-0004, DECISIONS D-033…D-039, TODO_HARDENING H-015…H-019, TZ_TRACE F8 + E-01/E-05/E-07/E-10 → done
  - [x] Gate (run 2026-09-16 on this machine): `docker compose -f compose.yml -f compose.prod.yml --profile monitoring --profile clamav config` valid (+ staging stack); prod image builds (`ertaaniqla/web:local`, pg_dump 16.15); `check --deploy` green (test); `nginx -t` in `nginx:1.27-alpine` → "syntax is ok / test is successful"; promtool 12 rules OK, amtool OK; **backup → restore into a scratch `postgres:16-alpine` container: 71 pages, 12 institutions, 6 terms**; restic path (local repo) backup + forget + check OK; `restore_test.sh` → "OK (71 pages)"; `tests/ops` 17 passed
- [x] **M7 — Editors, workflow, UAT, launch checklist** — DONE, tagged `m7-release-candidate`
  - [x] roles `apps/users/roles.py` (Editor / Medical Reviewer / Admin; page perms on tree root, collection + snippet perms; Wagtail default "Editors"/"Moderators" groups removed while empty); `ensure_roles()` runs on post_migrate + `manage.py setup_roles` (D-040)
  - [x] `MedicalReviewTask` (only group members act — superusers cannot fake a review) + "Medical review" workflow on the root page (all locales); `WAGTAIL_FINISH_WORKFLOW_ACTION = apps.users.workflows.publish_with_medical_review` stamps `medically_verified`/`last_reviewed_by`/`last_reviewed_at` then publishes (D-041)
  - [x] review fields `editable=False` + `exclude_fields_in_copy` (translations/copies start unreviewed; localize does not sync them); read-only `templates/core/panels/review_status.html`
  - [x] BUG FOUND: `PortalImage`/`PortalDocument` lacked `choose_*` permissions → non-superusers could not use choosers (migration media_library 0006)
  - [x] BUG FOUND: django-otp 1.7 + wagtail-2fa 1.8 → code form always "Please select a device." (nobody could pass 2FA). Fix `apps/users/otp.py` (D-042)
  - [x] `create_demo_staff` (dev / staging-UAT only, D-043); e2e `tests/e2e/test_cms_workflow.py` (editor ru article → uz translation → reviewer approves → live in both with badge) + CMS screenshots `cms-01…10`
  - [x] `docs/EDITOR_GUIDE_ru.md` + `_uz.md`, `docs/LAUNCH_CHECKLIST.md`, RUNBOOK §5.1, `find_placeholders` command
  - [x] `tests/perf/locustfile.py` + local run (below)
  - [x] client answers (`TUSHUNTIRISH_uz (2).md`, untracked file of the developer) → DECISIONS D-044…D-048; TZ_TRACE section G; final trace pass (only CL-01 uz-Cyrl todo, E-11 blocked by Figma, M7-08 UAT needs people)
- [x] **M7b — Uzbek Cyrillic (client answer D-047)** — DONE, tagged `m7b`
  - [x] D-049: runtime transliteration of the uz (Latin) tree under `/oz/`; `apps/core/uzcyrl.py` (letter rules, e/э, ʼ/ъ, sʼh, tsiya→ция, EXCEPTIONS/STEMS, brands + Roman numerals kept, HTML/JSON-aware, `translate="no"` / `data-no-translit` opt-out)
  - [x] `apps/core/middleware.UzCyrillicMiddleware` (after WhiteNoise): path rewrite, text + URL conversion, `lang="uz-Cyrl"`, Content-Language, Location + sitemap rewrite, converted HTML cached by hash with CSP nonce masked; `UZ_CYRILLIC_ENABLED` (in .env.example)
  - [x] 3-way language switch + hreflang `uz-Cyrl` (`core_tags.language_versions`, `data-script-keep`), sitemap index `/oz/sitemap.xml`, `/` → `/oz/` for `Accept-Language: uz-Cyrl`, nginx form zone `(uz|oz|ru)`, footer/header placeholders `translate="no"`
  - [x] tests `tests/core/test_uzcyrl.py` (word table, HTML/JSON, every live uz page 200 under /oz/, alternates, search, HTMX directory + map island, forms, page cache shared, switch-off); e2e: screenshots home-oz / article-symptoms-oz, language switch Latin↔Cyrillic, axe on 2 /oz/ pages; pa11y URL added
  - [x] docs: EDITOR_GUIDE ru/uz §5.3, COMPONENT_INVENTORY, TZ_TRACE CL-01 done, TODO_HARDENING H-023
- [x] **OPS+ — CI/CD, code analysis, tracing, central logs, audit (developer request 2026-09-17)** — branch `ops/cicd-observability`, ADR-0005, D-050…D-055
  - [x] developer chose: stay on Compose (no K8s/ArgoCD), SonarQube self-hosted
  - [x] local: pre-commit installs pre-push hook (ruff, mypy, pytest -x); `make ci-local`, `make sonar`, `make sonar-up`
  - [x] SonarQube: `sonar-project.properties`, `compose.sonarqube.yml` (26.9 community + PG16), nginx vhost `sonar.<DOMAIN>` (lazy upstream), TLS name, `vm.max_map_count`; CI job `sonarqube` (skipped until `vars.SONAR_HOST_URL`), build/deploy `if` conditions accept skipped but not failed gate; coverage `relative_files = true`
  - [x] tracing: `apps/core/tracing.py` (OTel Django/psycopg/Celery → OTLP → Jaeger v2), init in `config/wsgi.py` + Celery `worker_process_init`/`beat_init`, span PII scrub, `trace_id` in JSON logs
  - [x] logs: Loki 3.7 + Alloy 1.19 + `monitoring-init` (volume chown) in profile `monitoring`; Loki ruler audit alerts; Grafana Loki datasource (trace links) + dashboard `ertaaniqla-logs-audit`
  - [x] audit: `apps/core/audit.py` + `AuditContextMiddleware` + receivers in `CoreConfig.ready` + `apps/core/wagtail_hooks.py`; 15 event types + `cms.*` mirror; 30 new uz/ru strings
  - [x] docs: ADR-0005, RUNBOOK §4 rows + §9, SECURITY, DECISIONS D-050…D-055, TODO_HARDENING H-017 done + H-024…H-028, LAUNCH_CHECKLIST §5
  - [x] verified on this machine (2026-09-17): `nginx -t` OK with sonar vhost; `compose config` (prod + profiles, sonarqube) OK; SonarQube stack healthy + real scan → quality gate PASSED; Jaeger v2 healthy, Django request exported, no query string / UA / IP in span tags, `/healthz/` not traced; Loki+Alloy ingest docker logs, `level` label, secret masking, audit LogQL query, ruler rules `health: ok`; Grafana provisions Loki datasource + dashboard and runs the LogQL
- [ ] M8 — launch (needs client: domain, VPS, content, design)
- [ ] **Design 2026-10** (client frames `docs/Erta aniqla/`, D-077; branch `feat/design-2026-10`)
  - [x] Phase 1 «Bosh sahifa»: landing blocks (question topic cards, news lead + rows, video and article rows), news / articles / videos lists with topic pills, video watch page, question hub, footer site map, Yandex logo, contact icons; CMS: news/articles under their lists, videos under Snippets, «most asked» flag on questions, info cards on the FAQ page, footer columns in Site settings
  - [x] Phase 2 «Koʻkrak bezi saratoni»: awareness page = intro + `accordion` block (bosqichlari / sabablari / belgilari / shifokor-korigi / oz-ozini-tekshirish, anchors shared with the footer, ru skeleton too); new blocks `numbered_cards`, `check_row`, `highlight`, `pill_title`; diagnostics illustrations and pictograms, risk icons and self-exam pictures re-cropped in the 2026-10 colours; plain page background. TZ «стадии» (0–4 capsules) and the statistics card are kept (TZ wins)
  - [x] Phase 3 «Bachadon boʻyni saratoni»: awareness page = intro + accordion (shakllari / bosqichlari / xavf-omillari / belgilari / aniqlash-usullari / diagnostika-tanlash); new `method_cards` block, `icon_tiles_bright` layout, pink labelled frames, three-column sign list, flat alert disc and CTA; treatment page = frame 9 + the TZ 4-step route. Frame 8 («Xavf omillari» page — its tab label replaces «Skrining» only in that frame) is merged into the «xavf-omillari» section; the footer link points there (deviation, tell the client)
  - [x] D-079 (client: approved design wins over the TZ): TZ extras removed from the redesigned pages, no header logo, «Aa» accessibility dropdown, lilac/light header pills, flat active states, new pink banner; footer keeps one small disclaimer + privacy row (client choice)
  - [x] QA: unit 554 passed, e2e 58 passed (axe incl. high contrast on the new pages — new tokens overridden in the high-contrast theme), Lighthouse/pa11y not re-run locally
  - [x] Hover/focus feedback (developer request 2026-10-07): buttons and pills scale 1.05, cards lift 4px; pointer devices only, off with reduced motion (OS or «Aa» menu)
  - [x] Fix: page and footer caches are keyed on the static-manifest hash, so a deploy no longer leaves cached pages pointing at deleted hashed CSS (seen on /uz/ and /oz/ after e4cf39b)
  - Open with the client: which «tepa qism» is «Kontent tayyorlanmoqda» (developer asks)
  - [x] Client answers 2026-10-08 (D-080): hotline 1303 + address in the footer icons; moderation e-mails to info@cancercenter.uz and n.akhatov@asr.gov.uz (SMTP still missing on Railway — console backend); feedback submissions notify too; placeholder map for the client (page → block → text)
  - Client, later / waiting: social links (client sends), partner logos (requested), institutions CSV (being prepared), Turnstile keys (will be obtained); privacy policy text — later; children's section design — next stage, women's oncology is the priority; server stays on Railway for now (VPS later)
  - Client, last step: CMS accounts — 2 admins per oncology section (women now; children and others later), each limited to its own section (Wagtail group page permissions on the section subtree + topic-scoped snippets); client asks for plain login/password — 2FA is a TZ/spec requirement, confirm with the client before relaxing it; editor video guide uz + ru (3–5 min); Telegram notifications, admin dashboard panels
  - [x] Final design (D-081, `docs/oxirigi_variant/`): tokens + serif fonts, header / footer, landing (CMS-editable blocks, `seed_home_design`), news / articles / videos lists, question page with categories and the dark form panel, topic pages restyled with the new banner; mobile checked at 390 px (no horizontal scroll); unit 561 passed (coverage 92.75 %), e2e 58 passed (axe incl. high contrast)
  - [x] FAQ (developer 2026-10-08): the question page lists the design's most asked questions per topic and language (`seed_faq_questions`, editorial, answers = [[TODO]]/[[VERIFY]] for the doctors, reported by `find_placeholders`); the list is filtered by page language; landing «Barcha savollar» button
  - [x] Directory filled from the Ministry list (D-082): 2 929 institutions in 14 regions, samples hidden, 30 per page + search; no phones / hours / coordinates in the file — the map stays empty until coordinates come
  - [x] Directory map (D-083): region shapes coloured by count, district numbers at district centres, click → filter; per-institution pins need coordinates from the client
  - [x] Client changes 2026-10-13 (D-084): «Savol-javob» tab per disease with the client's 13 Q&A, header item removed, «Umumiy maʼlumot» / «Biz haqimizda», scrolling banner with pause; Russian Q&A — translator
  - [x] YouTube channel sync (D-085): new channel videos appear in «Videoroliklar» automatically (2 imported)
  - [x] Small server option (D-086): `compose.small.yml` for a 2 vCPU / 2–4 GB / 40–60 GB VPS (client budget ≈ 1 mln so'm a year)
  - [x] Hosting chosen (2026-10-14, D-086): KVM VPS 2 vCPU / 4 GB RAM / 60 GB SSD, Ubuntu 24.04, root SSH, static IPv4, unlimited traffic, TAS-IX 100 Mbit/s, external 10 Mbit/s, data centre in Zangiota (Uzbekistan), daily provider snapshot kept 3 days; 182 000 so'm/month. Run with `compose.small.yml`; our own nightly backup still leaves the server. Waiting for: IP + SSH access, DNS of ertaaniqla.uz, Turnstile keys, SMTP
  - [x] Client requests 2026-10-15 (D-087): «Bolalar saratoni» hidden (Site settings switch, default off; 404 + left out of menus, footer, filters, lists, search, sitemap), «coming soon» note under the landing cards, the two verified screening blocks without `[[VERIFY]]`, lex.uz resolutions on «Biz haqimizda», social links, every `[[TODO]]`/`[[VERIFY]]` stripped from public pages (data kept), news list → «Foydali maʼlumotlar» + header item, first news item from the client's template. Live sites: `python manage.py client_update_20261015` once after the deploy. unit 595 passed (coverage 93.1 %), e2e 58 passed
  - [x] CI/CD with dev / staging / prod (D-088): `ci.yml` (main → dev, stage → staging, build once), `release.yml` (GitHub Release of a staging-tested commit → prod after approval, auto-rollback), `rollback.yml`, `monitor.yml` (prod probe every 10 min → `incident` issue + Telegram), reusable `deploy.yml`, `deploy.sh dev|staging|prod` with auto-rollback, `make promote` / `make release`, `scripts/github_setup.sh` (not run yet — needs the developer's go-ahead), dev vhost; CI fixes (audit test on a fresh DB, Lighthouse best of 3, smoke without the hidden section). GitHub CI fully green on master since fbb5571+trivy pin (first time since 2026-10-13: urllib3 2.8.0, trivy-action pinned to the v0.36.0 SHA, preview server without `uv run`). Waiting: developer's go-ahead for `scripts/github_setup.sh`; VPS → environments' vars/secrets → `DEPLOY_ENVIRONMENTS=dev,staging,prod`, `MONITOR_URL`
  - [x] Russian content + interface (D-089): women's pages, 13 questions and the news item translated (`ru_women.json`, doctor review pending — translators' notes sent to the client); 197 interface strings made formal. Live sites: `python manage.py apply_ru_translations` once
  - [x] Client requests 2026-10-16 (D-090): header menu no longer opens under the page (desktop, every page; e2e guard), videos of the topic under «Foydali maʼlumotlar», 10 client news (5 breast, 5 cervical, uz + ru) via `scripts/news_docx.py` + `publish_client_news`, strip above the footer (Site settings). Live sites: `python manage.py publish_client_news` after the deploy
  - [x] Developer report 2026-10-16 (D-093, D-094): HTML revalidates (ETag/304, no stale menu after a deploy), /oz/ cached apart, header row and panels fit at every width and text size, YouTube sync with retries + channel-page fallback, CMS «Translate this page» makes a draft and no longer fails on text cards without a picture, Word import keeps tracked insertions; videos get a Russian title in the CMS (D-095); VPS nginx: no CSP on 304s, `lang` cookie in the micro-cache key, `make nginx-cache-test` in CI
  - [x] Doctor feedback 2026-10-25 (D-105): screening route block (region + district → polyclinic / Centre branch), colposcopy-branch flag, CMV removed from the infections tile; live: `client_update_20261025`
  - [ ] Waiting for the doctor (D-105): the 14 branches, precancer block (the full route text came 2026-11-16, D-113) — `docs/review/2026-10-25_skrining_RShM_dlya_vracha.md`
  - [x] Expert review 2026-10-26 + doctor's «Читка» (D-106): screening ages (PQ-402 cohorts, ultrasound 30–44), breast treatment criteria, terminology, local-immunity group, about/home consistency, directory card; live: `client_update_20261030`; report `docs/expert_analysis/Erta_aniqla_ekspert_xulosa_natija.docx`
  - [x] Launch 2026-10-30: «test mode» ribbon (D-107), site open to search engines (D-108)
  - [x] Telegram channel → news (D-109): bot webhook `/telegram/webhook/`, every @erta_aniqla post → published uz/ru news item (RUNBOOK §5.0); prod: token in `.env` + `telegram_news setup`, the whole channel (87 posts, ids 31–262) via `telegram_news import --last 100`; QA 2026-10-31: all 146 uz/ru pages 200; own list «Yangiliklar» (/uz/yangiliklar/, «Foydali maʼlumotlar» → /uz/foydali-malumotlar/) via `client_update_20261031` + `client_update_20261101`
  - [x] Full QA 2026-11-02 (D-110): crawl of 341 pages + 1 982 links clean, e2e green; footer anchors, meta descriptions, unique titles, Telegram language/reposts/links fixed; prod: `client_update_20261102`
  - [x] Security check 2026-11-02 (D-111): only 22/80/443 open, SSH key-only + fail2ban, TLS 1.2/1.3, probes refused, audits clean; duplicate security headers fixed
  - [x] «Yangiliklar» moving rows (D-112): two rows in opposite directions, `posts/_news_marquee.html`, also on the home page
  - [x] Doctor's patient route + client wording without «murojaat» (D-113, 2026-11-16); prod: `client_update_20261116`; Uzbek translation sent for checking (`docs/review/2026-11-16_marshrut_tarjima_tekshiruv.md`)
  - [x] Directory filter: region → section → type (options follow the first two); footer: vertical agency logo + Ministry of Health, one smaller height (D-114, 2026-11-17)
  - [x] 2027 Uzbek Latin alphabet (D-115, 2026-12-10; Law OʻRQ-1184, in force 22.04.2027): /uz/ pages converted on output (oʻ→ö gʻ→ğ sh→ş ch→ç), content stays in the 1995 spelling, search accepts both; switch `UZ_LATIN_2027` = auto (on from 22.04.2027) | on | off; prod set to `on` 2026-12-10
  - [x] Site opens in Uzbek Latin whatever the browser's language (D-116, 2026-12-10): `/` and unprefixed URLs → `lang` cookie or `/uz/`
  - [x] CMS QA (D-117, 2026-12-11): «Forgotten password?» hidden while prod has no SMTP. Open: editor accounts, Yandex.Metrika id, MONITOR_URL + Telegram alert secrets
  - [x] Ops bot (D-118, 2026-12-11): watchdog every 5 min with automatic fixes + daily visitor report via @ertaaniqla_news_bot; `MONITOR_URL` on; prod `.env` OPS_ALERT_CHAT_IDS (developer) + OPS_REPORT_CHAT_IDS (Nariman aka), test message sent 2026-12-11; visitors counted by the `/v/` visit signal. CMS: superuser `nariman` added. Open: GitHub secret TELEGRAM_BOT_TOKEN (developer sets it; TELEGRAM_ALERT_CHAT_ID is set)
  - [x] DNS incident 2026-12-29 (D-119): registrar Eskiz's ns1/ns2 down → ertaaniqla.uz did not resolve (server healthy); watchdog now checks the site at the origin and reports DNS separately (no container restarts). Open: second DNS provider (developer's Eskiz/Cloudflare accounts). Agents: `.claude/agents/devops.md` (project), Didox/contract agent kept on the developer's PC only
  - [x] Security patches 2026-12-29: Django 5.2.17 → 5.2.20 (15 CVEs), sqlparse 0.6.1; Pillow CVE-2026-137940 (ImageMath, no fix released, not reachable here) ignored in CI pip-audit — remove when Pillow ships a fix
  - [x] Kiberqalqon + SLA + off-site + restore test (D-120, 2026-12-29): `opsshield.py` with the watchdog (metrics, closes unexpected ports/rules, restarts fail2ban/unattended-upgrades), weekly external nmap/TLS/header scan (`security-scan.yml`), availability/RPO/RTO in the reports, encrypted dump → Telegram daily and media weekly, weekly restore test, bot commands via the inbox; reports redesigned. Server steps after deploy: `install_opsbot.sh`, developer runs `set_backup_passphrase.sh`, dispatch the scan (RUNBOOK §4.5). Open: reboot for the pending kernel update
  - [x] Client gets the morning technical summary too (D-121, 2027-01-01): `opsbot.py report` sends the digest to alert + report chats; test `test_morning_report_sends_the_technical_summary_to_the_client_too`. Takes effect after deploy (no server step).
  - [x] Deploy keeps only the running + rollback web image (D-122, 2027-01-01); same day: kernel reboot 6.8.0-151 → 163 (~2 min down), 43 old images removed by hand (disk 53 % → 17 %), RUNBOOK 4.6 secret rotation.
  - [ ] Launch leftovers: real Turnstile keys (Cloudflare account — client), SMTP (mailbox — client), off-server backup closed by the client 2026-10-30 (no second server; nightly local dumps stay on the VPS; a provider snapshot can be added if the tariff has one)
  - [ ] Waiting for the gynaecologic oncologist (D-106): the result-by-result routing table (NILM, ASC-US … CIN, AIS), a source for the international breast recommendations, phones/verification of the registry
  - [x] Continuous deployment (D-100, 2026-10-20): green CI on master → prod VPS (smoke test + automatic rollback); GitHub environments, protected `stage`, prod vars and CI deploy key set; deploy.sh fixed (stdin, image check, rollback target)
  - [x] Production on the VPS (D-099, 2026-10-20): https://ertaaniqla.uz (www → apex), dicloud vm673 217.29.115.144, Railway data migrated and compared, Let's Encrypt, Railway stopped (volumes kept). Open: client's Turnstile keys → `ENVIRONMENT=prod`; SMTP; `ROBOTS_NOINDEX=false` at launch; off-server backups (restic target); GitHub `DEPLOY_ENVIRONMENTS` / `DEPLOY_HOST` / `DEPLOY_SSH_KEY` for CD (github_setup.sh, needs the developer's permission); delete the Railway project when no longer needed
  - [x] www.ertaaniqla.uz → Railway (D-092, RUNBOOK §1.4): live 2026-10-19 (NS → `ns1/ns2.eskiz.uz`, zone in Eskiz DNS hosting, mail kept on the old cPanel host), `SITE_BASE_URL=https://www.ertaaniqla.uz`. Still open: the bare `ertaaniqla.uz` shows the old site until the old host redirects it; demo flags on the real domain (`ROBOTS_NOINDEX=true`, Turnstile test keys, console e-mail). Unused: Railway domain `ertaaniqla.uz` + `docs/dns/ertaaniqla.uz.zone` (Cloudflare plan, D-091)
  - [x] Client 2026-10-19 (D-097): ribbon favicon; video description uz / ru on the watch page; six Anhor.uz interviews via `python manage.py client_update_20261019` (done on Railway 2026-10-19); agency (white, uz / ru) and Hamroh (white) logos next to Yandex in the footer (D-098)
  - [x] Client videos 2026-10-20 (D-101): four more Anhor.uz programmes via `python manage.py client_update_20261020` (run once on the VPS after the deploy)
  - Waiting (client): Russian translation of new news items (wagtail-localize), VPS IP/SSH, Turnstile, SMTP
  - Open with the client: two landing files differ — «lending new (1).png» (no video / article rows, cards titled «Eng koʻp beriladigan savollar») was implemented; the titles are CMS fields
- [x] FINAL REPORT → docs/FINAL_REPORT_uz.md (2026-09-17)
- [ ] **Railway audit fixes** (external audit 2026-09-27 by Claude in Chrome, prompt in
  `docs/CHROME_AUDIT_PROMPT.md`; findings EA-01…EA-38; report text lives in the developer's chat).
  Batches: P0 → P1 code → P2/P3; client/doctor/designer items listed, not coded.
  - [x] EA-01 absolute URLs `http://localhost` → `sync_site` from `SITE_BASE_URL` (D-075)
  - [x] EA-02 FAQ 500 (eager Celery + no SMTP) → `apps/core/queue.enqueue_on_commit`, Railway `EMAIL_URL=consolemail://`
  - [x] EA-03 HTMX dropped 400/429/500 → `responseHandling`, in-form 429 partial, error line, focus, no double submit
  - [x] EA-07 (Railway data) → `SEED_DEMO_ON_START=1` seeds + imports sample institutions, **empty DB only** (`--if-empty`, EA-27)
  - [x] P1 code: EA-04 `SERVE_MEDIA` + `regenerate_social_images` · EA-05 privacy page (outline, lawyer text TODO) linked from forms + footer · EA-06 deploy check on Turnstile test keys · EA-08 search hides flag-off tools · EA-09 tabs keep the disease · EA-10 tab bar reachable + active tab in view · EA-11 `yoʻ`/escaped apostrophe transliteration · EA-12 glossary block richtext · EA-13 unique titles/descriptions · EA-14 `ROBOTS_NOINDEX`
  - [x] P2/P3 code: EA-15 directory in footer · EA-16 language switch keeps `q`/filters · EA-18 high-contrast boundaries · EA-22 visitor-friendly placeholder notes · EA-24 `DJANGO_ADMIN_ENABLED` + translated admin title · **EA-25 CSRF pages were page-cached (would 403 once warm) → never cached** · EA-27 · EA-32 manifest + theme-color · EA-33 illustration width/height · EA-34 404 search + directory · EA-35 print
  - [x] Checked, no change: EA-28 honeypot already in `aria-hidden` wrapper · EA-33(c) banner `sizes=900px` matches its CSS `min-width: 900px` · EA-37 header search ring is on `.site-search:focus-within` · EA-30 `autocomplete="off"` on contact is deliberate (privacy)
  - [ ] Decisions for others (not coded): EA-05 policy text (client lawyer) · EA-06 real Turnstile keys (client Cloudflare) · EA-15 hotline number (client) · EA-20 body line-height 1.2 and EA-21 visible h1 / breadcrumbs on women's pages (designer, Figma pixel-perfect D-059) · EA-23 one screening rule set (doctor) · EA-29 tools publication (doctor sign-off) · EA-31/EA-36 Cyrillic OG images, logo/brand per language (designer/client) · EA-32 PNG touch icons (designer)
  - [ ] Later (TODO_HARDENING H-030…): EA-17 search `<mark>`/fuzzy/Cyrillic on /oz/ · EA-19 mobile a11y toolbar panel · EA-26 JSON-LD WebSite/SearchAction, reviewedBy · EA-38 Railway cold starts
  - [x] Railway follow-up done 2026-09-28 (`scripts/railway_audit_followup.ps1`): master fast-forwarded (Railway builds `master`), `/srv/media` volume, seed text applied once (created=2 updated=21), 4 feedback + 5 question AUDIT TEST rows deleted, 7/7 live checks OK. NEXT: re-run the Chrome audit (prompt has a "previous findings" section).
  - (history) Railway actions for the developer: re-run `scripts/railway_set_vars.ps1` (new vars), add a Railway **volume at `/srv/media`** (+ `RAILWAY_RUN_UID=0`), redeploy; the DB is already seeded, so seed text changes (EA-05 privacy page, EA-22) need one manual `railway run python manage.py seed_content` (safe now: no CMS edits yet) — then delete the audit test messages (`[AUDIT TEST - please delete]`) in the CMS

## Last command run (2026-09-24, M5b gate)

```
ruff / format / mypy / translations      → clean (125 files), uz + ru complete
pytest --cov                             → 468 passed, 1 skipped, coverage 92.36 %
pytest tests/e2e -m e2e (dev :8001)      → 52 passed
npx pa11y-ci                             → 9/9 URLs passed
lhci (preview :8002, STATIC_COMPRESSED)  → LCP 2046/1847/1892 ms, CLS 0, TBT 0/0/37, perf 0.99–1.0, a11y 1.0
```

## Earlier run (2026-09-24, M5b resume)

```
ruff check . / format --check            → All checks passed / 217 files already formatted
mypy                                     → Success: no issues found in 125 source files
pytest --cov                             → 464 passed, 1 skipped (ffmpeg on host), coverage 92.36 %
scripts/check_translations.py            → translations: uz + ru complete
```

## Previous run (2026-09-17, M7b close)

```
ruff check . / format                    → All checks passed
mypy                                     → Success: no issues found in 122 source files
pytest --cov                             → 432 passed, 1 skipped (ffmpeg on host), coverage 92 %
scripts/check_translations.py            → translations: uz + ru complete
pytest tests/e2e -m e2e (dev :8001)      → 41 passed (incl. /oz/ screenshots, Latin↔Cyrillic switch, axe on /oz/)
docker/scripts/nginx_test.sh             → syntax is ok / test is successful
M7 locust (unchanged): 28 736 req, 0 failures, page p95 32 ms (prod-settings image, dev laptop)
```

## Next concrete action

**M5b — Design integration (IN PROGRESS, paused 2026-09-23 on branch `feat/m5b-design-integration`).**
Figma: `https://www.figma.com/design/y76CeUEqpXAuCtaJxB5LUk/Erta-aniqla` (7 desktop frames, 1728 px,
no variables). Decisions: `docs/ADR/0006-design-system-figma.md` + D-056…D-060.

Done and committed:
- **M5b-1** `static/src/tokens.css` (Figma palette, gradients, glass, fluid `clamp()` scale, radii),
  `static/src/fonts.css` + self-hosted Albert Sans / Manrope-Cyrillic woff2, 18 assets in
  `static/img/figma/` (svgo'd), `tailwind.config.js`, ADR-0006, CI gate changes
  (Lighthouse a11y warn 0.90, pa11y contrast ignores, new axe high-contrast e2e test).
- **M5b-2/3** primitives in `components.css` (`.u-gradient-text`, `.glass`, `.pill*`, `.icon-button`,
  `.section-heading`, `.capsule-card`, `.stage-card`, `.label-chip`); header with the ASDR logo +
  language/search pills; `{% section_tabs %}` (`apps/core/templatetags/core_tags.py` +
  `templates/components/section_tabs.html`) rendering the inner-page pill bar.

Also committed (b89bb7f):
- **M5b-4** landing page (`templates/home/home_page.html`: blobs, hero, two capsule cards,
  three check cards from `HomePage.get_quick_checks`), `NavItem.key`, `tests/home/test_home.py`.
- **M5b-5** content surfaces restyled (card/callout/steps/symptom/stat/page-header flower icon,
  buttons, search input, footer), `print.css` flattens glass/gradients, COMPONENT_INVENTORY updated.

Next:
- [x] **M5b-6** (fc62be5) tools, directory, faq, feedback, glossary, search, stories, materials,
  share/a11y toolbar/consent, 404/429/500 — landing primitives only (D-061). Desktop 1280 px
  screenshots + feedback/search added to `tests/e2e/test_screens.py`.
- [x] **Bugs found on the way (7c41764):** desktop header had NO menu (Chrome 131+
  `::details-content`, fixed with CSS + `static/src/nav.js`, D-062); Tailwind purged data-built
  modifiers → callout/tool-result urgency colours never rendered since M2 (safelist + purge test,
  D-063); M5b-4 hero strings never extracted → English buttons on /uz/ (translated + test
  `tests/core/test_translations_extracted.py`).
- [x] **M5b-7** gate (see milestone list). CI preview now serves .gz/.br (`STATIC_COMPRESSED=1`,
  test settings) — before, Lighthouse measured uncompressed assets (LCP 2.9–3.1 s false fail).
  Local Lighthouse: never use the config's `temporary-public-storage` upload — pass
  `--upload.target=filesystem` (reports would be public).

**Local prod rehearsal (2026-09-24, ef317b8 + 2d59959):** `make local-prod-up` (RUNBOOK §10) — prod
image + nginx TLS + worker/beat/backup + monitoring as project `ertaaniqla-local` at
https://ertaaniqla.localhost (never `localhost`: HSTS). Found and fixed 5 prod bugs (healthcheck Host
400, /metrics 301, nginx stale upstream 502, non-web roles unhealthy, Celery queue metric missing).
Verified: `up --wait` green, Prometheus 9/9 targets up, both Grafana dashboards populated, audit
event → Loki with trace_id, backup OK. Local creds live in `.env.localprod` (gitignored).
Image tags: `ertaaniqla/web:prod` (prod, no dev deps) — keep `:local` for the dev stack.

**M5d — Figma fidelity (developer request 2026-09-24, IN PROGRESS).** The developer compared the
site with the Figma PNG exports in `templates/erta aniqla/` (14 files; sliced copies can be
regenerated) and asked for an exact match. Decisions D-064…D-067 (Figma nav + tabs; Figma medical
copy seeded with [[VERIFY: doctor]]; breast/cervical = two sibling pages; assets from Figma).
Figma MCP hit the **Starter-plan call limit** after 3 calls — everything else comes from the PNGs.
Saved: `static/img/figma/women/banner.svg` (mosaic, exported via MCP); breast-awareness texts
(100 layers, exact) in scratchpad `figma/breast_awareness_texts.json` → to be moved into
`apps/core/seed/figma_women.py` (U+FFFD in them = lost ’: oʻ/gʻ→ʻ, else ʼ, quotes → “ ”).
Figma values (MCP): tabs bar h74 r50 border 2px rgba(183,0,83,.36) bg white 36% gap 80, label 24px
#800049, active 217×62 gradient #ff477e→#701c44; disease pills 722×70 r50 bold 32px, active
gradient, inactive glass + gradient text #d5507f→#6f2a42.

Phases (commit after each):
**RESUME POINT (2026-09-24, C done):**
- DONE A (a6a4011), B (6f2156a, 8bf6859), C (b23ade6 WIP + 4b7a35c + docs commit): women tree =
  5 variant-group topics × {breast, cervical} + hidden directory; uz = Figma copy, ru = skeleton +
  every TZ bullet verbatim (D-068). Support + cervical pages compared with the PNGs and fixed
  (rights capsules staggered 1 | 2+3 | 4+5, capsule lists with flower bullets, ALL-CAPS capsule
  titles larger + gradient, narrow untitled 4-capsule stages). Seeder bug fixed: `order_children`
  re-reads the parent before every `move` (fresh DB → treebeard path collision).
- `pytest --ignore=tests/e2e`: **489 passed, 1 skipped** (ffmpeg); ruff/format/mypy clean;
  translations uz+ru complete (45 new block labels translated). e2e paths updated to the new URLs
  but e2e NOT run yet (phase E).
- Visual compare tool: scratchpad `compare.py <path> <figma png> <prefix>` (run from Git Bash
  with `MSYS_NO_PATHCONV=1`, else `/uz/...` becomes `C:/Program Files/Git/uz/...`); `crop.py`,
  `ink.py` (text colour + glyph height from the PNG), `probe.py` (computed styles).
- Known small gaps vs Figma (accepted): route capsule copy ~26px vs ~30px in Figma; Figma bold
  sub-heads in cards are pink («Prognoz va kasallik kechishi») — Wagtail rich text has no colour.
- DONE D (20d6a56 header, 1799f10 landing): Figma header (D-069), «Haqimizda»/«Shifokorlar» pages, landing hero/capsules/check cards. 492 passed.
- DONE E (a3aa824, tag `m5d`): ruff/format/mypy clean; pytest 492 passed, 1 skipped (ffmpeg); translations uz+ru complete; `make e2e` (E2E_BASE_URL=http://localhost:8001) 52 passed incl. axe; pa11y-ci 9/9 URLs 0 errors; Lighthouse on the CI-like compressed preview (test settings, STATIC_COMPRESSED=1, runserver :8002 on the dev DB), 3 runs mobile 3G: LCP 2.0–2.4 s, CLS 0, TBT ≤ 111 ms. (The dev stack itself serves uncompressed assets + debug toolbar → LCP ~3.2 s, not representative.) Banner WebP below desktop.
- M5d COMPLETE. Open items for the developer: the findings list below; `lighthouserc.json` uploads reports to Google's temporary-public-storage (pre-existing; switch to `filesystem` if the pages must not leave the machine).
- Findings to report: Figma screening ages 40–75 vs TZ 45–65 (kept + VERIFY); cervical «Sabablari» cards copied from breast in Figma (TZ risk headings used); «Bezi jigarrang epiteliy» likely a mistranslation (kept for the doctor); Figma support frame ends with a duplicated box (not reproduced); landing check-card labels differ from the tool titles (D-069).
- NEXT: M5c (children's Figma frames when the client delivers) and M8 (launch inputs).
- **Client answers to the findings (2026-09-25, `docs/5 та банд.docx`, D-071):**
  - [x] 1 breast screening: 40–75 sentence kept; free-screening card = client's PQ-402 text, whole
    paragraph → https://lex.uz/docs/7232845 (uz + ru), test `test_breast_screening_links_the_pq402_programme`
  - [x] 4 duplicated support box — confirmed, not added
  - [ ] 2 cervical «Sabablari» cards — WAITING for the client's text (Nariman)
  - [ ] 3 «Bezi jigarrang epiteliy» — WAITING, client is checking the texts
  - [ ] 5 landing check-card labels — WAITING, client is checking the texts
  - open question sent back: new text says HPV at 30, 40, 50 y; TZ + Figma programme card say 30–50 (yearly)

- [x] A assets: crop from PNGs → `static/img/figma/women/` (10 risk icons, mammography/UTT/MRT,
  4 self-exam figures, "!" icon) — 1× only (MCP limit), note in D-067.
- [x] B blocks + CSS: page bg blobs (pink/lime), banner, tabs, disease switch, section h2 w/ flower,
  `text_card` (title, rich text, width full|narrow), steps `layout` capsules(+arrows)/illustrated,
  cards_grid icon cards, two/three columns as glass cards with flower bullets, callout `alert`
  (gradient "!"), centred CTA pill, `method_card` (lime label + image). Migrations for block changes.
- [x] C IA + seed (4b7a35c): women → 5 tabs (awareness, screening, treatment, support, after) × {breast,
  cervical} ArticlePages; TopicIndexPage/SectionIndexPage `is_variant_group` → 302 to first child;
  directory kept (CTA target, not in tabs); old keys (what/risk/symptoms/who/where/state/care)
  removed with Wagtail redirects; TZ care/after columns kept inside support/after pages.
- [x] D header (Asosiy · Haqimizda · Bo'limlar▾ · Shifokorlar · Savol-Javob + Uz pill + search),
  new pages Haqimizda/Shifokorlar, landing hero/capsules/check cards per Figma.
- [x] E verify: Playwright 1728/390 screenshots side-by-side with PNGs, make check, e2e, a11y,
  Lighthouse, TZ_TRACE deviation rows, commit + tag `m5d`.

**Next:** M5c (client frames) and M8 (launch inputs).

**Blocker of 2026-09-23 RESOLVED (2026-09-24):** root cause = **C: drive full (0.2 GB free)**;
Docker's WSL VHD (`%LOCALAPPDATA%\Docker\wsl`, ~42 GB) lives on C:, image export hit ENOSPC and
the daemon crashed → every API call 500. Fix (developer approved): `npm cache clean --force`,
`uv cache clean`, %TEMP% files older than 7 days, `docker builder prune` (22 GB inside the VHD).
C: now ~7.8 GB free. If it recurs: prune again, or move the disk image to D: (Docker Desktop →
Settings → Resources → Advanced → Disk image location). Also: a stale `ertaaniqla/web:local`
without dev deps made `migrate` fail (`No module named 'debug_toolbar'`) → rebuild the image.

After M5b: FINAL REPORT → `docs/FINAL_REPORT_uz.md` (Uzbek, AUTOPILOT § FINAL REPORT), then M8
(launch — client inputs, see LAUNCH_CHECKLIST).

(M7 note kept for history:) Start **M7 — Editors, workflow, UAT, launch checklist** (AUTOPILOT gate): Wagtail groups
Editor / Medical Reviewer / Admin, 2-step workflow, badge, 2FA, editor guides, launch checklist,
locust, final TZ_TRACE pass; gate e2e ru→uz→approve, commit + tag `m7-release-candidate`.

(M6 note kept for history:) Start **M6 — Production DevOps** (AUTOPILOT gate): `compose.prod.yml` limits/logging (web 4 GB,
db 4 GB + tuned postgres conf, redis 512 MB, worker 2 GB; `restart: unless-stopped`; json-file
50m×5); `docker/nginx/` (nginx.conf, sites/ertaaniqla.conf, snippets/{security,cache,gzip}.conf:
TLS 1.2/1.3 + OCSP, brotli/gzip, `/static/` 1y immutable, `/media/` 30d + mp4 byte-range,
micro-cache 10 s for anonymous HTML keyed on lang cookie, rate zones 30 r/s general · 5 r/m
`/cms/login/` · 10 r/m form POST, `client_max_body_size 512m` only on `/cms/`, 444 for unknown
hosts, dotfile block, maintenance flag `/srv/maintenance.flag`, `/metrics` basic-auth);
certbot service + renew hook; `scripts/bootstrap_vps.sh` (docker, ufw, fail2ban,
unattended-upgrades, swap 4 GB, sysctl, clone, restore); `backup` container (`pg_dump -Fc` +
restic to S3-compatible in UZ, retention 7d/4w/6m, weekly restore test script, alert on
failure); Prometheus exporters (nginx, postgres, redis, node) + Grafana dashboards JSON +
alert rules → Telegram (profile `monitoring`); CI: build → syft SBOM → trivy → push GHCR →
deploy over SSH (`docker compose pull && run --rm migrate && up -d --no-deps --wait web worker
beat`) → smoke `/readyz/` + 3 pages → Telegram; rollback workflow_dispatch; staging compose
project; `docs/RUNBOOK.md` + `docs/SECURITY.md`. Gate: `compose config` valid, prod image
builds, `check --deploy` green, backup → restore into scratch container (run it), `nginx -t`
in a container, commit + tag `m6`.

(M5 note kept for history:) Start **M5 — SEO, a11y, performance, print, blogger kit**: JSON-LD (MedicalWebPage/Article
with reviewedBy, Organization, BreadcrumbList, FAQPage, VideoObject, MedicalClinic), sitemaps
per language (Wagtail sitemap + Site), share bar (Telegram first), `MaterialsPage` (blogger
kit: downloads, captions uz/ru, hashtags), Yandex.Metrika behind a consent banner
(`apps/analytics`), accessibility toolbar (font ×1.25/×1.5, contrast, reduced motion;
localStorage), full print stylesheets, image `srcset`/WebP renditions, per-view cache with
signal invalidation + nav fragment cache, bundle-size test, pa11y-ci config.

(M4 note kept for history:) Start **M4 — Directory, tools, FAQ, feedback, glossary**: `import_institutions` CSV command +
`data/institutions.sample.csv` (fake), Leaflet map (self-hosted JS via npm, OSM tiles) + HTMX
region/type filters on `DirectoryPage`; `apps/tools` (screening helper — table-driven rules
mammography 45–65/2y, ultrasound <45/2y, HPV 30–50; women's symptom self-check; children's
warning-signs checklist; patient-route page) behind waffle flags; `apps/faq` Question form
(honeypot, Turnstile, rate limit, encrypted contact, consent) → moderation → `FAQPage`, purge
job; `apps/feedback` form + retention job (Celery beat); glossary tooltip tag + glossary page.

(M3 note kept for history:) Start **M3 — Media & stories**: Celery `transcode_video` (ffmpeg 720p/480p + poster, status
machine on `media_library.Video`), VTT subtitles already on the model, galleries/documents
exist as blocks; OG image generation task (Pillow, section colour) on publish;
`stories.PatientStoryPage` with consent enforcement (`consent_obtained`, `consent_guardian`
for minors, private consent document, `is_anonymised`), stories index at `/uz/hikoyalar/`.
ffmpeg: not on host PATH — check `Get-Command ffmpeg`; the Docker image has it (CI installs it).
Remember: restart the web container after adding new templatetag/app modules.
