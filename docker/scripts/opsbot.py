#!/usr/bin/env python3
"""Ops bot of the production VPS (DECISIONS D-118). Runs on the host (stdlib only) from the
systemd timers in docker/systemd/, and talks through the portal's Telegram bot.

  opsbot.py watchdog       every 5 min: check the site, fix what a script can fix, and tell
                           OPS_ALERT_CHAT_IDS what broke, what was done and whether it helped
  opsbot.py report [DATE]  daily: visitors of DATE (default: yesterday, Tashkent) from the nginx
                           access log → OPS_REPORT_CHAT_IDS (and the alert chats)
  opsbot.py test           one test message to every configured chat

Config comes from the checkout's .env: TELEGRAM_NEWS_BOT_TOKEN, OPS_ALERT_CHAT_IDS,
OPS_REPORT_CHAT_IDS (comma-separated chat ids — a person gets theirs by sending /start to the
bot), SITE_BASE_URL, OPS_ORIGIN (where this server's nginx listens, default 127.0.0.1: the site
is checked there, so a DNS outage is reported as one and not "fixed" by restarting containers —
D-119). State (open problems) lives in OPS_STATE_DIR (/var/lib/ertaaniqla-ops).
Nothing here stores visitors' data: the report only counts the (already anonymised) log lines.
"""

from __future__ import annotations

import datetime as dt
import html
import http.client
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
TZ = ZoneInfo("Asia/Tashkent")
SERVICES = ("web", "worker", "beat", "nginx", "db", "redis", "backup")
DEPLOY_GRACE = dt.timedelta(minutes=10)  # a container this young: a deploy is running
MAX_FIX_ATTEMPTS = 2  # per problem, then only reminders until someone fixes it
REMIND_EVERY = dt.timedelta(hours=1)
DISK_FIX_PERCENT = 85
DISK_ALERT_PERCENT = 90
MEMORY_MIN_MB = 150
CERT_MIN_DAYS = 14
BACKUP_MAX_AGE = dt.timedelta(hours=26)
HTTP_TIMEOUT = 15
MONTHS = [
    "yanvar",
    "fevral",
    "mart",
    "aprel",
    "may",
    "iyun",
    "iyul",
    "avgust",
    "sentabr",
    "oktabr",
    "noyabr",
    "dekabr",
]
WEEKDAYS = ["dushanba", "seshanba", "chorshanba", "payshanba", "juma", "shanba", "yakshanba"]


# --- config and plumbing ------------------------------------------------------------------------
def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip("'\"")
    return values


def chat_ids(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if re.fullmatch(r"-?\d+", part.strip())]


@dataclass
class Config:
    token: str
    alert_chats: list[str]
    report_chats: list[str]
    site: str
    state_dir: Path
    origin: str = "127.0.0.1"

    @classmethod
    def load(cls) -> Config:
        env = {**read_env(ROOT / ".env"), **os.environ}
        return cls(
            token=env.get("TELEGRAM_NEWS_BOT_TOKEN", ""),
            alert_chats=chat_ids(env.get("OPS_ALERT_CHAT_IDS", "")),
            report_chats=chat_ids(env.get("OPS_REPORT_CHAT_IDS", "")),
            site=env.get("SITE_BASE_URL", "https://ertaaniqla.uz").rstrip("/"),
            state_dir=Path(env.get("OPS_STATE_DIR", "/var/lib/ertaaniqla-ops")),
            origin=env.get("OPS_ORIGIN", "127.0.0.1") or "127.0.0.1",
        )


def telegram_send(token: str, chats: Iterable[str], text: str) -> None:
    """HTML message to each chat; a failure is printed (journal), never raised."""
    for chat in dict.fromkeys(chats):
        data = json.dumps(
            {"chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
        ).encode()
        request = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=data,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
                response.read()
        except (OSError, urllib.error.URLError) as error:
            print(f"opsbot: telegram to {chat} failed: {type(error).__name__}", file=sys.stderr)


def run(*cmd: str, timeout: int = 300) -> tuple[int, str]:
    try:
        done = subprocess.run(  # noqa: S603 - fixed commands
            cmd, cwd=ROOT, capture_output=True, text=True, timeout=timeout, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return 1, f"{type(error).__name__}"
    return done.returncode, (done.stdout + done.stderr).strip()


def compose(*args: str, timeout: int = 300) -> tuple[int, str]:
    return run("docker", "compose", *args, timeout=timeout)


def http_status(url: str) -> int:
    request = urllib.request.Request(url, headers={"User-Agent": "ertaaniqla-opsbot/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
            return int(response.status)
    except urllib.error.HTTPError as error:
        return int(error.code)
    except OSError:
        return 0


class OriginHTTPS(http.client.HTTPSConnection):
    """HTTPS to `origin` (this server's nginx) under the site's own name — the same SNI, Host and
    certificate check a visitor gets, without asking DNS where the site is (D-119)."""

    def __init__(self, host: str, origin: str, **kwargs: Any) -> None:
        super().__init__(host, **kwargs)
        self.origin = origin

    def connect(self) -> None:
        sock = socket.create_connection((self.origin, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)  # type: ignore[attr-defined]


def origin_status(site: str, path: str, origin: str) -> int:
    """Status of site+path served by `origin`; 0 when it cannot be reached at all."""
    parts = urllib.parse.urlsplit(site)
    if parts.scheme != "https" or not parts.hostname:
        return http_status(site + path)
    connection = OriginHTTPS(
        parts.hostname,
        origin,
        port=parts.port or 443,
        timeout=HTTP_TIMEOUT,
        context=ssl.create_default_context(),
    )
    try:
        connection.request("GET", path, headers={"User-Agent": "ertaaniqla-opsbot/1.0"})
        return int(connection.getresponse().status)
    except (OSError, http.client.HTTPException):
        return 0
    finally:
        connection.close()


def resolves(host: str, attempts: int = 3, pause: float = 2.0) -> bool:
    """Does the name resolve? While a registrar's name servers are failing, resolver caches
    still answer now and then — one answer in `attempts` counts as resolving, so only a name
    that is really gone raises (and flaps) the alarm."""
    for attempt in range(attempts):
        try:
            if socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM):
                return True
        except OSError:
            pass
        if attempt + 1 < attempts:
            time.sleep(pause)
    return False


def now() -> dt.datetime:
    return dt.datetime.now(TZ)


def esc(text: object) -> str:
    return html.escape(str(text), quote=False)


# --- watchdog -----------------------------------------------------------------------------------
@dataclass
class Problem:
    """Something wrong. `healthy()` re-checks it; `fix()` (if any) tries a repair and returns the
    steps it took, in plain words; `hint` is what a person should do when the script cannot."""

    key: str
    title: str
    healthy: Callable[[], bool]
    fix: Callable[[], list[str]] | None = None
    hint: str = ""


@dataclass
class Containers:
    """`docker compose ps -a --format json` — one JSON object per line (compose v2.21+) or an
    array (older compose)."""

    by_service: dict[str, dict[str, object]] = field(default_factory=dict)

    @classmethod
    def read(cls) -> Containers:
        code, out = compose("ps", "-a", "--format", "json", timeout=60)
        return cls.parse(out if code == 0 else "")

    @classmethod
    def parse(cls, out: str) -> Containers:
        rows: list[dict[str, object]] = []
        text = out.strip()
        if text.startswith("["):
            rows = json.loads(text)
        else:
            for line in text.splitlines():
                if line.strip().startswith("{"):
                    rows.append(json.loads(line))
        return cls({str(row.get("Service")): row for row in rows})

    def state(self, service: str) -> str:
        row = self.by_service.get(service)
        return str(row.get("State", "")) if row else "missing"

    def health(self, service: str) -> str:
        row = self.by_service.get(service)
        return str(row.get("Health", "")) if row else ""

    def youngest_age(self, at: dt.datetime) -> dt.timedelta:
        ages = []
        for row in self.by_service.values():
            created = str(row.get("CreatedAt", ""))[:25]  # 2026-12-11 09:30:55 +0500
            try:
                ages.append(at - dt.datetime.strptime(created, "%Y-%m-%d %H:%M:%S %z"))
            except ValueError:
                continue
        return min(ages, default=dt.timedelta.max)


def container_problems(containers: Containers) -> list[Problem]:
    problems = []
    for service in SERVICES:
        state, health = containers.state(service), containers.health(service)
        if state == "running" and health != "unhealthy":
            continue

        def healthy(service: str = service) -> bool:
            fresh = Containers.read()
            return fresh.state(service) == "running" and fresh.health(service) != "unhealthy"

        def fix(service: str = service, unhealthy: bool = state == "running") -> list[str]:
            if unhealthy:
                code, _ = compose("restart", service)
                steps = [f"«{service}» qayta ishga tushirildi (docker compose restart)"]
            else:
                code, _ = compose("up", "-d", service)
                steps = [f"«{service}» ishga tushirildi (docker compose up -d)"]
            if code != 0:
                steps.append("buyruq xato bilan tugadi")
            time.sleep(60 if service == "web" else 20)  # health checks need a moment
            return steps

        label = "sog'lom emas (unhealthy)" if state == "running" else f"ishlamayapti ({state})"
        problems.append(
            Problem(
                key=f"container:{service}",
                title=f"«{service}» konteyneri {label}",
                healthy=healthy,
                fix=fix,
                hint=f"Serverda: docker compose logs --tail 100 {service}",
            )
        )
    return problems


def site_problem(site: str, origin: str = "127.0.0.1") -> Problem | None:
    """The site as this server serves it. Checked at the origin, not through DNS: on 2026-12-29
    the registrar's name servers went dark, the old check could not find the site and
    restarted «web» for nothing (D-119). DNS is dns_problem's business."""

    def healthy() -> bool:
        return all(origin_status(site, path, origin) == 200 for path in ("/healthz/", "/uz/"))

    if healthy():
        return None

    def fix() -> list[str]:
        steps = []
        compose("exec", "-T", "nginx", "nginx", "-s", "reload", timeout=60)
        steps.append("nginx qayta yuklandi (eski konteyner manzilini unutishi uchun)")
        time.sleep(5)
        if healthy():
            return steps
        compose("restart", "web")
        steps.append("«web» (Django) qayta ishga tushirildi")
        time.sleep(60)
        compose("exec", "-T", "nginx", "nginx", "-s", "reload", timeout=60)
        steps.append("nginx yana qayta yuklandi")
        time.sleep(5)
        return steps

    return Problem(
        key="site",
        title=f"Sayt javob bermayapti ({site}/uz/ yoki /healthz/)",
        healthy=healthy,
        fix=fix,
        hint="Serverda: docker compose ps; docker compose logs --tail 100 web nginx",
    )


def dns_problem(site: str) -> Problem | None:
    """Visitors cannot find the site: its name does not resolve. Nothing on this server can fix
    that (the domain's name servers are the registrar's), so it is reported, never "repaired"."""
    host = urllib.parse.urlsplit(site).hostname or ""
    if not host or resolves(host):
        return None
    return Problem(
        key="dns",
        title=f"«{host}» domeni DNS'da topilmayapti — tashrifchilar saytni ocholmaydi "
        "(server va sayt o'zi ishlayapti)",
        healthy=lambda: resolves(host),
        hint=f"Domen registratori (NS serverlari) javob bermayapti — unga murojaat qiling. "
        f"Tekshirish: dig +trace {host}",
    )


def disk_percent() -> int:
    usage = shutil.disk_usage("/")
    return round(usage.used * 100 / usage.total)


def disk_problem() -> Problem | None:
    if disk_percent() < DISK_FIX_PERCENT:
        return None

    def fix() -> list[str]:
        before = disk_percent()
        run("docker", "builder", "prune", "-af")
        run("docker", "image", "prune", "-f")  # dangling only: the rollback image stays
        run("journalctl", "--vacuum-size=200M")
        run("apt-get", "clean")
        return [
            "Docker keshi va keraksiz image'lar, eski tizim loglari tozalandi",
            f"disk: {before}% → {disk_percent()}%",
        ]

    return Problem(
        key="disk",
        title=f"Disk to'lib qolyapti: {disk_percent()}%",
        healthy=lambda: disk_percent() < DISK_ALERT_PERCENT,
        fix=fix,
        hint="Serverda: du -xh / --max-depth=2 | sort -h | tail; eski backup va media",
    )


def memory_available_mb() -> int:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except OSError:
        pass
    return 10**6


def memory_problem() -> Problem | None:
    if memory_available_mb() >= MEMORY_MIN_MB:
        return None
    return Problem(
        key="memory",
        title=f"Operativ xotira kam qoldi: {memory_available_mb()} MB",
        healthy=lambda: memory_available_mb() >= MEMORY_MIN_MB,
        hint="Serverda: docker stats --no-stream (qaysi konteyner ko'p yeyapti)",
    )


def cert_days_left(host: str, origin: str = "") -> int | None:
    try:
        context = ssl.create_default_context()
        with (
            socket.create_connection((origin or host, 443), timeout=HTTP_TIMEOUT) as sock,
            context.wrap_socket(sock, server_hostname=host) as tls,
        ):
            not_after = str((tls.getpeercert() or {}).get("notAfter", ""))
        expires = dt.datetime.fromtimestamp(ssl.cert_time_to_seconds(not_after), dt.UTC)
    except (OSError, ValueError):
        return None
    return (expires - dt.datetime.now(dt.UTC)).days


def cert_problem(site: str, origin: str = "") -> Problem | None:
    host = urllib.parse.urlsplit(site).hostname or ""
    days = cert_days_left(host, origin)
    if days is None or days >= CERT_MIN_DAYS:
        return None
    return Problem(
        key="cert",
        title=f"SSL sertifikat {days} kundan keyin tugaydi",
        healthy=lambda: (cert_days_left(host, origin) or 0) >= CERT_MIN_DAYS,
        hint="Serverda: docker compose logs --tail 50 certbot (yangilanish ishlamayapti)",
    )


def backup_age() -> dt.timedelta | None:
    code, out = compose("exec", "-T", "backup", "cat", "/backups/metrics/backup.prom", timeout=60)
    match = re.search(r"^ertaaniqla_backup_last_success_timestamp (\d+)", out, re.M)
    if code != 0 or not match:
        return None
    return dt.datetime.now(dt.UTC) - dt.datetime.fromtimestamp(int(match.group(1)), dt.UTC)


def backup_problem() -> Problem | None:
    age = backup_age()
    if age is None or age <= BACKUP_MAX_AGE:
        return None

    def fix() -> list[str]:
        code, _ = compose("exec", "-T", "backup", "/scripts/backup.sh", timeout=1800)
        return ["Backup qo'lda ishga tushirildi" + ("" if code == 0 else " — xato bilan tugadi")]

    return Problem(
        key="backup",
        title=f"Oxirgi backup {int(age.total_seconds() // 3600)} soat oldin olingan",
        healthy=lambda: (backup_age() or dt.timedelta.max) <= BACKUP_MAX_AGE,
        fix=fix,
        hint="Serverda: docker compose logs --tail 100 backup",
    )


def shield_problems() -> list[Problem]:
    """The cyber shield's checks (opsshield.py, D-120): firewall, exposed ports, SSH, fail2ban."""
    import opsshield

    return opsshield.shield_problems()


def read_open_problems(state_file: Path) -> list[str]:
    try:
        state = json.loads(state_file.read_text())
    except (OSError, ValueError):
        return []
    return [str(entry.get("title", key)) for key, entry in state.items() if isinstance(entry, dict)]


def find_problems(config: Config) -> list[Problem]:
    problems: list[Problem] = []
    disk = disk_problem()
    if disk:
        problems.append(disk)
    dns = dns_problem(config.site)  # outside this server: no deploy grace, no repair
    if dns:
        problems.append(dns)
    problems += shield_problems()  # the host's doors do not depend on a deploy either
    containers = Containers.read()
    if containers.youngest_age(now()) < DEPLOY_GRACE:
        return problems  # a deploy (or a fix) is running: give the containers time
    problems += container_problems(containers)
    if not any(p.key in ("container:web", "container:nginx") for p in problems):
        site = site_problem(config.site, config.origin)
        if site:
            problems.append(site)
    for check in (memory_problem, backup_problem):
        found = check()
        if found:
            problems.append(found)
    cert = cert_problem(config.site, config.origin)
    if cert:
        problems.append(cert)
    return problems


def watchdog(
    problems: list[Problem],
    state_file: Path,
    send: Callable[[str], None],
    at: dt.datetime,
) -> dict[str, dict[str, object]]:
    """Fix and report. State keeps the open problems between runs, so a problem is announced
    once, repaired at most MAX_FIX_ATTEMPTS times, then reminded hourly; its end is announced."""
    try:
        state: dict[str, dict[str, object]] = json.loads(state_file.read_text())
    except (OSError, ValueError):
        state = {}
    stamp = at.strftime("%d.%m %H:%M")
    found = {problem.key: problem for problem in problems}
    for key, problem in found.items():
        entry = state.setdefault(
            key, {"since": at.timestamp(), "attempts": 0, "last_alert": 0, "title": problem.title}
        )
        attempts = int(str(entry["attempts"]))
        if problem.fix and attempts < MAX_FIX_ATTEMPTS:
            entry["attempts"] = attempts + 1
            steps = problem.fix()
            fixed = problem.healthy()
            lines = [f"🔴 <b>Muammo</b> ({stamp}): {esc(problem.title)}", "🛠 <b>Qilingan ish:</b>"]
            lines += [f"• {esc(step)}" for step in steps]
            if fixed:
                lines.append("✅ <b>Hal bo'ldi</b> — avtomatik tuzatildi.")
                state.pop(key)
            else:
                lines.append(f"❌ <b>Hal bo'lmadi</b> (urinish {attempts + 1}/{MAX_FIX_ATTEMPTS}).")
                if problem.hint:
                    lines.append(f"👉 {esc(problem.hint)}")
                entry["last_alert"] = at.timestamp()
            send("\n".join(lines))
            continue
        last = float(str(entry["last_alert"]))
        if at.timestamp() - last < REMIND_EVERY.total_seconds():
            continue
        first = last == 0
        head = "🔴 <b>Muammo</b>" if first else "⏰ <b>Hali hal bo'lmagan</b>"
        lines = [f"{head} ({stamp}): {esc(problem.title)}"]
        if first and not problem.fix:
            lines.append("ℹ️ Buni skript o'zi tuzata olmaydi.")
        if problem.hint:
            lines.append(f"👉 {esc(problem.hint)}")
        entry["last_alert"] = at.timestamp()
        send("\n".join(lines))
    for key in [key for key in state if key not in found]:
        entry = state.pop(key)
        minutes = max(1, round((at.timestamp() - float(str(entry["since"]))) / 60))
        send(f"✅ <b>Tiklandi</b> ({stamp}): {esc(entry['title'])} — {minutes} daqiqa davom etdi.")
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps(state))
    return state


# --- daily report -------------------------------------------------------------------------------
BOT_RE = re.compile(
    r"bot|crawl|spider|slurp|preview|fetch|monitor|uptime|scan|curl|wget|python|go-http|java/|"
    r"okhttp|axios|node|headless|lighthouse|pa11y|httpclient|libwww|facebookexternalhit|"
    r"whatsapp|telegrambot|vkshare|yandex(?:images|metrika|webmaster|favicons|screenshot)|"
    r"semrush|ahrefs|petal|bytespider|gpt|claude|ertaaniqla",
    re.I,
)
ASSET_RE = re.compile(r"\.[a-z0-9]{2,5}$", re.I)
SKIP_PREFIXES = ("/static/", "/media/", "/documents/", "/cms", "/django-admin", "/i18n/")
PAGE_RE = re.compile(r"^/(uz|ru|oz)(/|$)")
MOBILE_RE = re.compile(r"Mobi|Android|iPhone|iPad", re.I)
# in-app browsers send no referer but name themselves in the user agent
APP_SOURCES = (
    ("Telegram", re.compile(r"Telegram", re.I)),
    ("Instagram", re.compile(r"Instagram", re.I)),
    ("Facebook", re.compile(r"FBAN|FBAV|FB_IAB", re.I)),
)
SOURCES = (
    ("Telegram", re.compile(r"(^|\.)t\.me$|telegram", re.I)),
    ("Instagram", re.compile(r"instagram", re.I)),
    ("Facebook", re.compile(r"facebook|fb\.com", re.I)),
    ("Google", re.compile(r"google", re.I)),
    ("Yandex", re.compile(r"yandex|ya\.ru", re.I)),
)


@dataclass
class Stats:
    visitors: int = 0
    pageviews: int = 0
    mobile: int = 0
    languages: Counter[str] = field(default_factory=Counter)
    sources: Counter[str] = field(default_factory=Counter)
    pages: Counter[str] = field(default_factory=Counter)


def _person(entry: dict[str, object], hosts: set[str]) -> str | None:
    """The visitor key (anonymised IP + user agent) of a browser request to our host, else None."""
    ua = str(entry.get("ua", ""))
    if str(entry.get("host", "")).lower() not in hosts or "Mozilla/" not in ua or BOT_RE.search(ua):
        return None
    return f"{entry.get('remote', '')}|{ua}"


def page_view(entry: dict[str, object], hosts: set[str]) -> tuple[str, str] | None:
    """(visitor key, path) when the log line is a browser downloading a page, else None. Bots
    with a browser's user agent pass this too — only `beacon` proves a person saw the page."""
    method, _, rest = str(entry.get("request", "")).partition(" ")
    path = urllib.parse.unquote(rest.rsplit(" ", 1)[0].split("?", 1)[0])
    person = _person(entry, hosts)
    if (
        person is None
        or method != "GET"
        or entry.get("status") not in (200, 304)
        or not PAGE_RE.match(path)
        or path.startswith(SKIP_PREFIXES)
        or ASSET_RE.search(path)
    ):
        return None
    return person, path


def beacon(entry: dict[str, object], hosts: set[str]) -> tuple[str, str] | None:
    """(visitor key, page path) for the visit signal of static/src/visit.js: sent by the page's
    JavaScript, so a person's browser really showed that page (D-118)."""
    method, _, rest = str(entry.get("request", "")).partition(" ")
    target, _, query = rest.rsplit(" ", 1)[0].partition("?")
    page = urllib.parse.parse_qs(query).get("p", [""])[0]
    person = _person(entry, hosts)
    if (
        person is None
        or target != "/v/"
        or method not in ("GET", "POST")
        or entry.get("status") not in (200, 204)
        or not PAGE_RE.match(page)
    ):
        return None
    return person, page


def source_of(referer: str, ua: str, hosts: set[str]) -> str:
    host = (urllib.parse.urlsplit(referer).hostname or "").lower()
    if not host or host in hosts:
        for name, pattern in APP_SOURCES:
            if pattern.search(ua):
                return name
        return "To'g'ridan-to'g'ri"
    for name, pattern in SOURCES:
        if pattern.search(host):
            return name
    return "Boshqa saytlar"


def analyse(lines: Iterable[str], hosts: set[str]) -> Stats:
    """People = visitors whose browser sent the visit signal; where they came from = the referer
    of the first page they downloaded (the signal's own referer is our page)."""
    stats = Stats()
    seen: set[str] = set()
    came_from: dict[str, str] = {}
    for line in lines:
        start = line.find("{")
        if start < 0:
            continue
        try:
            entry = json.loads(line[start:])
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        view = page_view(entry, hosts)
        if view:
            came_from.setdefault(view[0], str(entry.get("referer", "")))
            continue
        signal = beacon(entry, hosts)
        if not signal:
            continue
        visitor, path = signal
        stats.pageviews += 1
        stats.pages[path if path.endswith("/") else path + "/"] += 1
        stats.languages[path[1:3]] += 1
        if visitor not in seen:
            seen.add(visitor)
            stats.visitors += 1
            ua = visitor.split("|", 1)[1]
            stats.sources[source_of(came_from.get(visitor, ""), ua, hosts)] += 1
            if MOBILE_RE.search(ua):
                stats.mobile += 1
    return stats


def percent(part: int, whole: int) -> int:
    return round(part * 100 / whole) if whole else 0


def page_title(site: str, path: str) -> str:
    request = urllib.request.Request(site + path, headers={"User-Agent": "ertaaniqla-opsbot/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
            body = response.read(200_000).decode("utf-8", "replace")
    except OSError:
        return path
    match = re.search(r"<title>(.*?)</title>", body, re.S)
    title = html.unescape(match.group(1)).strip() if match else ""
    return re.split(r"\s+[—|–-]\s+(?:Erta aniqla|Эрта аниқла)", title)[0].strip() or path


def pre_table(rows: list[tuple[str, str]]) -> str:
    """Aligned figures in a Telegram <pre> block."""
    width = max((len(label) for label, _ in rows), default=0)
    return (
        "<pre>"
        + esc("\n".join(f"{label.ljust(width)}  {value}" for label, value in rows))
        + "</pre>"
    )


def format_report(
    day: dt.date,
    stats: Stats,
    before: Stats | None,
    title: Callable[[str], str],
    health: str = "",
) -> str:
    when = f"{day.day}-{MONTHS[day.month - 1]} {day.year}, {WEEKDAYS[day.weekday()]}"
    lines = ["<b>ERTA ANIQLA · Kunlik hisobot</b>", f"<i>{when}</i>", ""]
    trend = ""
    if before and before.visitors:
        change = round((stats.visitors - before.visitors) * 100 / before.visitors)
        trend = f"  ({'+' if change >= 0 else ''}{change}% kechagiga nisbatan)"
    rows = [
        ("Tashrif buyuruvchilar", f"{stats.visitors}{trend}"),
        ("Ko'rilgan sahifalar", str(stats.pageviews)),
    ]
    if stats.visitors:
        mobile = percent(stats.mobile, stats.visitors)
        rows.append(("Telefon / kompyuter", f"{mobile}% / {100 - mobile}%"))
        names = {"uz": "o'zbekcha", "ru": "ruscha", "oz": "kirill"}
        rows += [
            (f"Til: {names[code]}", f"{percent(n, stats.pageviews)}%")
            for code, n in stats.languages.most_common()
            if code in names
        ]
    lines += ["<b>Asosiy ko'rsatkichlar</b>", pre_table(rows)]
    if stats.visitors:
        lines += ["<b>Qayerdan kelishdi</b>"]
        lines.append(
            pre_table(
                [
                    (name, f"{n}  ({percent(n, stats.visitors)}%)")
                    for name, n in stats.sources.most_common(6)
                ]
            )
        )
        lines += ["<b>Eng ko'p o'qilgan sahifalar</b>"]
        for number, (path, n) in enumerate(stats.pages.most_common(5), 1):
            lines.append(f"{number}. {esc(title(path))} — <b>{n}</b>")
    if health:
        lines += ["", f"<b>Sayt holati:</b> {esc(health)}"]
    lines += [
        "",
        "<i>Sahifani brauzerda haqiqatan ochgan odamlar sanaladi, botlar hisobga olinmaydi.</i>",
    ]
    return "\n".join(lines)


def day_lines(day: dt.date) -> list[str]:
    start = dt.datetime.combine(day, dt.time(), TZ)
    end = start + dt.timedelta(days=1)
    _, out = compose(
        "logs",
        "--no-log-prefix",
        "--since",
        start.isoformat(),
        "--until",
        end.isoformat(),
        "nginx",
        timeout=300,
    )
    return out.splitlines()


def report(config: Config, day: dt.date) -> str:
    import opsshield

    host = urllib.parse.urlsplit(config.site).hostname or "ertaaniqla.uz"
    hosts = {host, f"www.{host}"}
    stats = analyse(day_lines(day), hosts)
    before = analyse(day_lines(day - dt.timedelta(days=1)), hosts)
    start = dt.datetime.combine(day, dt.time(), TZ).timestamp()
    samples = opsshield.load_samples(config.state_dir / "metrics.jsonl", start - 3600)
    up = opsshield.availability(samples, start, start + 86400)
    health = ""
    if up is not None:
        health = f"kun davomida {up.percent:.2f}% ishladi"
        health += (
            f" (uzilish {opsshield.fmt_duration(up.down_seconds)})"
            if up.down_seconds
            else ", uzilishsiz"
        )
    return format_report(day, stats, before, lambda path: page_title(config.site, path), health)


# --- entry point --------------------------------------------------------------------------------
def extra_command(config: Config, command: str, args: list[str]) -> int:
    """Commands of opsshield.py (D-120)."""
    import opsshield

    at = now()
    if command == "inbox":
        opsshield.process_inbox(config)
    elif command == "offsite":
        text = opsshield.offsite(config, media="--media" in args)
        print(text)
        if "Yuborilmadi" in text or "muvaffaqiyatsiz" in text or "--media" in args:
            telegram_send(config.token, config.alert_chats, text)
    elif command == "restore-test":
        text = opsshield.format_restore(opsshield.restore_test(config), now())
        print(text)
        telegram_send(config.token, config.alert_chats, text)
    elif command == "setup":
        print("\n".join(opsshield.setup_commands(config)))
    elif command == "security":
        print(opsshield.format_security(opsshield.security_facts(config), at))
    elif command == "sla":
        print(opsshield.format_sla(config, at))
    elif command == "status":
        print(opsshield.format_status(config, at))
    return 0


def main(argv: list[str]) -> int:
    config = Config.load()
    command = argv[1] if len(argv) > 1 else ""
    if not config.token:
        print("opsbot: TELEGRAM_NEWS_BOT_TOKEN is not set", file=sys.stderr)
        return 2
    if command in ("inbox", "offsite", "restore-test", "setup", "security", "sla", "status"):
        return extra_command(config, command, argv[2:])
    if command == "watchdog":
        if (ROOT / ".ops-pause").exists():  # maintenance: `touch .ops-pause`, remove after
            return 0
        import opsshield

        opsshield.record_sample(config.state_dir / "metrics.jsonl", opsshield.take_sample(config))
        problems = find_problems(config)
        watchdog(
            problems,
            config.state_dir / "state.json",
            lambda text: telegram_send(config.token, config.alert_chats, text),
            now(),
        )
        return 0
    if command == "report":
        day = dt.date.fromisoformat(argv[2]) if len(argv) > 2 else now().date() - dt.timedelta(1)
        text = report(config, day)
        print(text)
        telegram_send(config.token, config.report_chats + config.alert_chats, text)
        if len(argv) <= 2:  # the scheduled morning run: the technical summary too
            import opsshield

            # the client sees the server and the attacks it turned away, too (D-121)
            digest_chats = list(dict.fromkeys(config.alert_chats + config.report_chats))
            telegram_send(config.token, digest_chats, opsshield.tech_digest(config, now()))
        return 0
    if command == "test":
        telegram_send(
            config.token,
            config.alert_chats + config.report_chats,
            f"✅ «Erta aniqla» ops bot ishlayapti ({now():%d.%m.%Y %H:%M}).",
        )
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
