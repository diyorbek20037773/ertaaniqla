"""Kiberqalqon (cyber shield), metrics + availability, off-site backup, restore test and the
@ertaaniqla_news_bot commands of the ops bot (DECISIONS D-120). Used by opsbot.py; stdlib only,
runs on the VPS host as root.

  shield         firewall / exposed ports / SSH / fail2ban checks, closing what should not be
                 open (part of every watchdog run)
  metrics        one sample per watchdog run (CPU, RAM, disk, response time, site + DNS up) →
                 availability (SLA %), outages, RPO / RTO
  offsite        the newest database dump (and weekly the media), AES-256 encrypted with
                 OPS_BACKUP_PASSPHRASE, sent as Telegram documents to OPS_BACKUP_CHAT_IDS
  restore-test   the newest dump restored into a throw-away PostgreSQL container, counted, timed
  inbox          commands people send the bot (/status, /sla, /grafik …): the web app writes them
                 to OPS_STATE_DIR/inbox (only from the configured chat ids), a systemd path unit
                 starts `opsbot.py inbox`, the answer goes straight to that chat
"""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import opsbot as ob

ALLOWED_TCP = {22, 80, 443}  # SSH, HTTP, HTTPS — the only doors the server has
ALLOWED_UDP = {68, 546}  # DHCP client (v4, v6)
SAMPLE_SECONDS = 300  # the watchdog's timer
KEEP_METRICS = dt.timedelta(days=35)
TELEGRAM_FILE_LIMIT = 45 * 1024 * 1024  # bots may upload 50 MB; keep a margin
OFFSITE_MAX_AGE = dt.timedelta(hours=30)
RESTORE_CONTAINER = "ertaaniqla-restoretest"
CIPHER = ["-aes-256-cbc", "-pbkdf2", "-iter", "600000", "-md", "sha256"]
INBOX_MAX_AGE = 600  # seconds; an older command is dropped (the server was busy or down)


# --- plumbing -----------------------------------------------------------------------------------
def run(
    cmd: list[str],
    *,
    timeout: int = 300,
    env: dict[str, str] | None = None,
    stdin: bytes | None = None,
    stdout_path: Path | None = None,
) -> tuple[int, bytes]:
    """Run a fixed command; stdout to `stdout_path` (binary) or returned with stderr."""
    try:
        if stdout_path is not None:
            with stdout_path.open("wb") as out:
                done = subprocess.run(  # noqa: S603 - fixed commands
                    cmd,
                    cwd=ob.ROOT,
                    input=stdin,
                    stdout=out,
                    stderr=subprocess.PIPE,
                    timeout=timeout,
                    env={**os.environ, **(env or {})},
                    check=False,
                )
            return done.returncode, done.stderr
        done = subprocess.run(  # noqa: S603 - fixed commands
            cmd,
            cwd=ob.ROOT,
            input=stdin,
            capture_output=True,
            timeout=timeout,
            env={**os.environ, **(env or {})},
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return 1, type(error).__name__.encode()
    return done.returncode, done.stdout + done.stderr


def text(cmd: list[str], timeout: int = 120) -> str:
    return run(cmd, timeout=timeout)[1].decode("utf-8", "replace").strip()


def settings() -> dict[str, str]:
    return {**ob.read_env(ob.ROOT / ".env"), **os.environ}


def fmt_duration(seconds: float) -> str:
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"{max(minutes, 1)} daqiqa"
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return f"{hours} soat {minutes} daqiqa" if minutes else f"{hours} soat"
    return f"{hours // 24} kun {hours % 24} soat"


def table(rows: Iterable[tuple[str, str]]) -> str:
    """Aligned two-column block (Telegram <pre>) — the figures of a report."""
    rows = list(rows)
    width = max((len(label) for label, _ in rows), default=0)
    body = "\n".join(f"{label.ljust(width)}  {value}" for label, value in rows)
    return f"<pre>{ob.esc(body)}</pre>"


def header(title: str, at: dt.datetime) -> str:
    return f"<b>ERTA ANIQLA · {ob.esc(title)}</b>\n<i>{ob.esc(day_name(at))}, {at:%H:%M}</i>"


def day_name(at: dt.date | dt.datetime) -> str:
    return f"{at.day}-{ob.MONTHS[at.month - 1]} {at.year}, {ob.WEEKDAYS[at.weekday()]}"


def telegram_call(token: str, method: str, payload: dict[str, Any]) -> dict[str, Any]:
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{method}",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=ob.HTTP_TIMEOUT) as response:
            return dict(json.loads(response.read()))
    except (OSError, ValueError) as error:
        return {"ok": False, "description": type(error).__name__}


def multipart(
    fields: dict[str, str], file_field: str, filename: str, data: bytes
) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    parts: list[bytes] = []
    for name, value in fields.items():
        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        )
    parts.append(
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; '
            f'filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n'
        ).encode()
        + data
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def telegram_upload(
    token: str, chat: str, method: str, field: str, filename: str, data: bytes, caption: str
) -> bool:
    body, content_type = multipart(
        {"chat_id": chat, "caption": caption, "parse_mode": "HTML"}, field, filename, data
    )
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{method}",
        data=body,
        headers={"Content-Type": content_type},
    )
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            return bool(json.loads(response.read()).get("ok"))
    except (OSError, ValueError) as error:
        print(f"opsshield: {method} to {chat} failed: {type(error).__name__}")
        return False


# --- metrics and availability -------------------------------------------------------------------
def meminfo() -> tuple[int, int]:
    values: dict[str, int] = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, rest = line.partition(":")
            values[key] = int(rest.split()[0])
    except (OSError, ValueError, IndexError):
        return 0, 0
    return values.get("MemTotal", 0), values.get("MemAvailable", 0)


def take_sample(config: ob.Config) -> dict[str, Any]:
    load = os.getloadavg()[0] if hasattr(os, "getloadavg") else 0.0
    total, available = meminfo()
    started = time.monotonic()
    code = ob.origin_status(config.site, "/healthz/", config.origin)
    elapsed = round((time.monotonic() - started) * 1000)
    host = urllib.parse.urlsplit(config.site).hostname or ""
    return {
        "t": int(time.time()),
        "cpu": round(min(load / (os.cpu_count() or 1), 4.0) * 100),
        "mem": round((total - available) * 100 / total) if total else 0,
        "disk": ob.disk_percent(),
        "ms": elapsed if code == 200 else None,
        "site": code == 200,
        "dns": ob.resolves(host, attempts=2, pause=1.0) if host else True,
    }


def record_sample(path: Path, sample: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as out:
        out.write(json.dumps(sample) + "\n")
    if path.stat().st_size > 3_000_000:  # ~35 days at 5 min; drop the oldest
        cutoff = time.time() - KEEP_METRICS.total_seconds()
        kept = [s for s in load_samples(path) if s["t"] >= cutoff]
        path.write_text("".join(json.dumps(s) + "\n" for s in kept), encoding="utf-8")


def load_samples(path: Path, since: float = 0) -> list[dict[str, Any]]:
    samples = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in lines:
        try:
            sample = json.loads(line)
        except ValueError:
            continue
        if isinstance(sample, dict) and sample.get("t", 0) >= since:
            samples.append(sample)
    return sorted(samples, key=lambda s: s["t"])


@dataclass
class Outage:
    start: float
    end: float
    reason: str

    @property
    def seconds(self) -> float:
        return self.end - self.start


@dataclass
class Availability:
    percent: float
    down_seconds: float
    outages: list[Outage]
    measured_from: float


def availability(samples: list[dict[str, Any]], start: float, end: float) -> Availability | None:
    """Share of the window in which visitors could open the site — measured from the server every
    5 min (site served at the origin AND the name resolves). A gap in the samples (server or
    watchdog down) counts as an outage; the window starts at the first sample ever taken."""
    window = [s for s in samples if start <= s["t"] < end]
    if not samples or not window:
        return None
    start = max(start, samples[0]["t"])
    outages: list[Outage] = []
    current: Outage | None = None
    previous = start
    for sample in window:
        gap = sample["t"] - previous
        if gap > 2.5 * SAMPLE_SECONDS:  # missed at least two runs: the server was not there
            outages.append(Outage(previous, sample["t"], "server javob bermadi"))
        ok = bool(sample.get("site")) and bool(sample.get("dns"))
        if not ok:
            reason = "DNS (domen topilmadi)" if sample.get("site") else "sayt javob bermadi"
            if current is None:  # from the first failed check to the first good one
                current = Outage(sample["t"], sample["t"], reason)
            current.end = sample["t"]
        elif current is not None:
            current.end = sample["t"]
            outages.append(current)
            current = None
        previous = sample["t"]
    if current is not None:
        current.end = previous
        outages.append(current)
    span = max(end - start, 1)
    down = min(sum(o.seconds for o in outages), span)
    return Availability(round(100 - down * 100 / span, 3), down, outages, start)


# --- kiberqalqon (cyber shield) -----------------------------------------------------------------
@dataclass
class Listener:
    proto: str
    address: str
    port: int
    process: str


def parse_listeners(ss_output: str) -> list[Listener]:
    """Public sockets from `ss -Htulpn` (loopback and the local resolver are not doors)."""
    found = []
    for line in ss_output.splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        local = parts[4]
        address, _, port = local.rpartition(":")
        if not port.isdigit():
            continue
        address = address.strip("[]")
        if address.startswith(("127.", "::1")) or "%lo" in address or address == "::ffff:127.0.0.1":
            continue
        match = re.search(r'\(\("([^"]+)"', line)
        found.append(Listener(parts[0], address, int(port), match.group(1) if match else "?"))
    return found


def unexpected_listeners(listeners: list[Listener]) -> list[Listener]:
    return [
        item
        for item in listeners
        if (item.proto == "tcp" and item.port not in ALLOWED_TCP)
        or (item.proto == "udp" and item.port not in ALLOWED_UDP)
    ]


@dataclass
class UfwRule:
    number: int
    port: str
    action: str


def parse_ufw(numbered: str) -> tuple[bool, list[UfwRule]]:
    active = "Status: active" in numbered
    rules = []
    for match in re.finditer(
        r"^\[\s*(\d+)\]\s+(\S+)(?: \(v6\))?\s+(ALLOW|LIMIT|DENY|REJECT)", numbered, re.M
    ):
        rules.append(UfwRule(int(match.group(1)), match.group(2), match.group(3)))
    return active, rules


def extra_open_rules(rules: list[UfwRule]) -> list[UfwRule]:
    allowed = {f"{port}/tcp" for port in ALLOWED_TCP} | {str(port) for port in ALLOWED_TCP}
    return [
        rule for rule in rules if rule.action in ("ALLOW", "LIMIT") and rule.port not in allowed
    ]


def parse_docker_ports(docker_ps: str) -> set[int]:
    """Host ports Docker publishes to the world (`0.0.0.0:5432->5432/tcp`); Docker writes its own
    iptables rules, so ufw does not stand in front of these."""
    ports = set()
    for match in re.finditer(r"(?:0\.0\.0\.0|\[::\]|:::):(\d+)->", docker_ps):
        ports.add(int(match.group(1)))
    return ports


def outside_interface() -> str:
    match = re.search(r"\bdev (\S+)", text(["ip", "route", "show", "default"]))
    return match.group(1) if match else "eth0"


def docker_drop_rule(port: int, interface: str) -> list[str]:
    return [
        "DOCKER-USER",
        "-i",
        interface,
        "-p",
        "tcp",
        "-m",
        "conntrack",
        "--ctorigdstport",
        str(port),
        "--ctdir",
        "ORIGINAL",
        "-j",
        "DROP",
    ]


def docker_port_blocked(port: int, interface: str) -> bool:
    return run(["iptables", "-C", *docker_drop_rule(port, interface)], timeout=30)[0] == 0


def sshd_weaknesses() -> list[str]:
    config = text(["sshd", "-T"])
    weak = []
    if re.search(r"^passwordauthentication yes", config, re.M):
        weak.append("parol bilan kirish yoqilgan")
    if re.search(r"^permitrootlogin yes", config, re.M):
        weak.append("root parol bilan kira oladi")
    if re.search(r"^permitemptypasswords yes", config, re.M):
        weak.append("bo'sh parolga ruxsat bor")
    return weak


def service_active(name: str) -> bool:
    return text(["systemctl", "is-active", name]) == "active"


def shield_problems() -> list[ob.Problem]:
    """What the shield watches every 5 min. Repairs only ever close things; SSH (22) and the site
    (80/443) are never touched, so the shield cannot lock us out."""
    problems: list[ob.Problem] = []
    active, rules = parse_ufw(text(["ufw", "status", "numbered"]))
    if not active:

        def enable() -> list[str]:
            run(["ufw", "--force", "enable"], timeout=60)
            return ["Firewall qayta yoqildi (ufw --force enable)"]

        problems.append(
            ob.Problem(
                key="shield:ufw",
                title="Firewall (ufw) o'chiq — server portlari himoyasiz",
                healthy=lambda: parse_ufw(text(["ufw", "status", "numbered"]))[0],
                fix=enable,
                hint="Serverda: ufw status verbose",
            )
        )
    extra = extra_open_rules(rules)
    if active and extra:
        ports = ", ".join(sorted({rule.port for rule in extra}))

        def close_rules() -> list[str]:
            _, fresh = parse_ufw(text(["ufw", "status", "numbered"]))
            for rule in sorted(extra_open_rules(fresh), key=lambda r: -r.number):
                run(["ufw", "--force", "delete", str(rule.number)], timeout=60)
            return [f"Firewall'dagi ortiqcha ruxsat o'chirildi: {ports}"]

        problems.append(
            ob.Problem(
                key="shield:ufw-rules",
                title=f"Firewall'da kutilmagan ochiq port: {ports}",
                healthy=lambda: (
                    not extra_open_rules(parse_ufw(text(["ufw", "status", "numbered"]))[1])
                ),
                fix=close_rules,
                hint="Kim ochganini aniqlang: journalctl -t ufw; history",
            )
        )
    interface = outside_interface()
    exposed = sorted(
        port
        for port in parse_docker_ports(text(["docker", "ps", "--format", "{{.Names}} {{.Ports}}"]))
        if port not in ALLOWED_TCP and not docker_port_blocked(port, interface)
    )
    if exposed:
        names = ", ".join(map(str, exposed))

        def block() -> list[str]:
            for port in exposed:
                for tool in ("iptables", "ip6tables"):
                    run([tool, "-I", *docker_drop_rule(port, interface)], timeout=30)
            return [f"Docker ochgan port(lar) {names} tashqaridan yopildi (DOCKER-USER DROP)"]

        problems.append(
            ob.Problem(
                key="shield:docker-ports",
                title=f"Docker {names} portini internetga ochgan (ufw buni to'smaydi)",
                healthy=lambda: all(docker_port_blocked(p, interface) for p in exposed),
                fix=block,
                hint=(
                    "compose faylidagi `ports:` ni olib tashlang "
                    "(faqat nginx 80/443 ochiq bo'lishi kerak)"
                ),
            )
        )
    for unit, title in (
        ("fail2ban", "fail2ban (SSH hujumlarini bloklovchi) ishlamayapti"),
        ("unattended-upgrades", "Avtomatik xavfsizlik yangilanishlari o'chiq"),
    ):
        if not service_active(unit):

            def restart(unit: str = unit) -> list[str]:
                run(["systemctl", "restart", unit], timeout=120)
                return [f"«{unit}» qayta ishga tushirildi"]

            problems.append(
                ob.Problem(
                    key=f"shield:{unit}",
                    title=title,
                    healthy=lambda unit=unit: service_active(unit),
                    fix=restart,
                    hint=f"Serverda: systemctl status {unit}",
                )
            )
    weak = sshd_weaknesses()
    if weak:
        problems.append(
            ob.Problem(
                key="shield:ssh",
                title="SSH zaif sozlangan: " + ", ".join(weak),
                healthy=lambda: not sshd_weaknesses(),
                hint="/etc/ssh/sshd_config.d/00-hardening.conf: PasswordAuthentication no, "
                "PermitRootLogin prohibit-password; keyin systemctl reload ssh",
            )
        )
    return problems


@dataclass
class SecurityFacts:
    firewall: bool
    open_ports: list[str]
    unexpected: list[Listener]
    banned_now: int
    banned_total: int
    ssh_failures: int
    ssh_logins: list[str]
    updates: int
    security_updates: int
    reboot_required: bool
    reboot_packages: list[str]
    cert_days: int | None


def security_facts(config: ob.Config) -> SecurityFacts:
    active, rules = parse_ufw(text(["ufw", "status", "numbered"]))
    ports = sorted(
        {rule.port.split("/")[0] for rule in rules if rule.action in ("ALLOW", "LIMIT")},
        key=lambda port: (not port.isdigit(), int(port) if port.isdigit() else 0, port),
    )
    jail = text(["fail2ban-client", "status", "sshd"])
    now_banned = re.search(r"Currently banned:\s*(\d+)", jail)
    total_banned = re.search(r"Total banned:\s*(\d+)", jail)
    ssh_log = text(["journalctl", "-u", "ssh", "--since", "-24h", "-o", "cat", "--no-pager"], 120)
    failures = len(re.findall(r"Invalid user|Failed password|authentication failure", ssh_log))
    logins = sorted(set(re.findall(r"Accepted publickey for (\S+) from (\S+)", ssh_log)))
    upgrade = text(["apt-get", "-s", "-o", "Debug::NoLocking=1", "upgrade"], 300)
    installs = [line for line in upgrade.splitlines() if line.startswith("Inst ")]
    reboot_pkgs = Path("/var/run/reboot-required.pkgs")
    host = urllib.parse.urlsplit(config.site).hostname or ""
    return SecurityFacts(
        firewall=active,
        open_ports=ports,
        unexpected=unexpected_listeners(parse_listeners(text(["ss", "-Htulpn"]))),
        banned_now=int(now_banned.group(1)) if now_banned else 0,
        banned_total=int(total_banned.group(1)) if total_banned else 0,
        ssh_failures=failures,
        ssh_logins=[f"{user} ← {ip}" for user, ip in logins],
        updates=len(installs),
        security_updates=sum(1 for line in installs if "-security" in line),
        reboot_required=Path("/var/run/reboot-required").exists(),
        reboot_packages=sorted(set(reboot_pkgs.read_text().split()))
        if reboot_pkgs.exists()
        else [],
        cert_days=ob.cert_days_left(host, config.origin) if host else None,
    )


def format_security(facts: SecurityFacts, at: dt.datetime) -> str:
    verdict = "✅ Xavf aniqlanmadi"
    if not facts.firewall or facts.unexpected:
        verdict = "🔴 Diqqat talab qiladi"
    elif facts.security_updates or facts.reboot_required:
        verdict = "🟡 Yangilanish kutilmoqda"
    rows = [
        ("Firewall (ufw)", "yoqilgan" if facts.firewall else "O'CHIQ"),
        ("Ochiq portlar", ", ".join(facts.open_ports) or "—"),
        (
            "Kutilmagan port",
            ", ".join(f"{i.port}/{i.proto} ({i.process})" for i in facts.unexpected) or "yo'q",
        ),
        ("SSH: muvaffaqiyatsiz urinish (24 soat)", str(facts.ssh_failures)),
        ("fail2ban: hozir bloklangan IP", str(facts.banned_now)),
        ("fail2ban: jami bloklangan", str(facts.banned_total)),
        ("Yangilanishlar (xavfsizlik)", f"{facts.updates} ({facts.security_updates})"),
        ("Qayta yuklash kerak", "ha" if facts.reboot_required else "yo'q"),
        (
            "SSL sertifikat",
            f"{facts.cert_days} kun qoldi" if facts.cert_days is not None else "tekshirib bo'lmadi",
        ),
    ]
    lines = [header("Kiberqalqon", at), "", f"<b>{verdict}</b>", table(rows)]
    if facts.ssh_logins:
        lines.append(
            "<b>SSH orqali kirganlar (24 soat):</b> " + ob.esc(", ".join(facts.ssh_logins))
        )
    if facts.reboot_required:
        packages = ", ".join(facts.reboot_packages[:4]) or "tizim"
        lines.append(
            f"👉 Yangilangan paketlar ({ob.esc(packages)}) qayta yuklashni kutmoqda: "
            "sayt ~1–2 daqiqa to'xtaydi, tungi vaqtda <code>reboot</code> qiling."
        )
    return "\n".join(lines)


# --- backups: local, off-site, restore test -----------------------------------------------------
def backup_chats(config: ob.Config, env: dict[str, str]) -> list[str]:
    return ob.chat_ids(env.get("OPS_BACKUP_CHAT_IDS", "")) or config.alert_chats[:1]


def read_state(config: ob.Config, name: str) -> dict[str, Any]:
    try:
        return dict(json.loads((config.state_dir / name).read_text()))
    except (OSError, ValueError):
        return {}


def write_state(config: ob.Config, name: str, data: dict[str, Any]) -> None:
    config.state_dir.mkdir(parents=True, exist_ok=True)
    (config.state_dir / name).write_text(json.dumps(data))


def fetch_dump(target: Path) -> str:
    """Copy the newest nightly dump out of the backup container; returns its file name."""
    name = text(
        [
            "docker",
            "compose",
            "exec",
            "-T",
            "backup",
            "sh",
            "-c",
            'readlink "$BACKUP_DIR/latest.dump"',
        ]
    )
    code, err = run(
        ["docker", "compose", "exec", "-T", "backup", "sh", "-c", 'cat "$BACKUP_DIR/latest.dump"'],
        stdout_path=target,
        timeout=600,
    )
    if code != 0 or target.stat().st_size == 0:
        raise RuntimeError("dump olinmadi: " + err.decode("utf-8", "replace")[:200])
    return Path(name).name or "latest.dump"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def encrypt(source: Path, target: Path, passphrase: str) -> None:
    code, err = run(
        [
            "openssl",
            "enc",
            *CIPHER,
            "-salt",
            "-in",
            str(source),
            "-out",
            str(target),
            "-pass",
            "env:OPS_BACKUP_PASSPHRASE",
        ],
        env={"OPS_BACKUP_PASSPHRASE": passphrase},
        timeout=900,
    )
    if code != 0:
        raise RuntimeError("shifrlash xatosi: " + err.decode("utf-8", "replace")[:200])


def split(path: Path, size: int = TELEGRAM_FILE_LIMIT) -> list[tuple[str, bytes]]:
    data = path.read_bytes()
    if len(data) <= size:
        return [(path.name, data)]
    count = -(-len(data) // size)
    width = len(str(count))  # part02 sorts before part10, so `cat *.part*` joins them in order
    return [
        (f"{path.name}.part{i + 1:0{width}}of{count}", data[i * size : (i + 1) * size])
        for i in range(count)
    ]


def send_encrypted(
    config: ob.Config, chats: list[str], source: Path, label: str, passphrase: str
) -> tuple[bool, int]:
    encrypted = source.with_name(source.name + ".enc")
    encrypt(source, encrypted, passphrase)
    digest = sha256(source)
    parts = split(encrypted)
    ok = True
    for index, (name, data) in enumerate(parts, 1):
        caption = (
            f"🔐 <b>{ob.esc(label)}</b> · {index}/{len(parts)}\n"
            f"<code>{ob.esc(name)}</code> · {len(data) / 1048576:.1f} MB\n"
            f"SHA-256 (ochiq fayl): <code>{digest[:16]}…</code>\n"
            "AES-256, kalit: OPS_BACKUP_PASSPHRASE. Ochish: RUNBOOK §4.5."
        )
        for chat in chats:
            ok = (
                telegram_upload(config.token, chat, "sendDocument", "document", name, data, caption)
                and ok
            )
    encrypted.unlink(missing_ok=True)
    return ok, encrypted_size(parts)


def encrypted_size(parts: list[tuple[str, bytes]]) -> int:
    return sum(len(data) for _, data in parts)


def offsite(config: ob.Config, media: bool) -> str:
    env = settings()
    passphrase = env.get("OPS_BACKUP_PASSPHRASE", "")
    chats = backup_chats(config, env)
    at = ob.now()
    if len(passphrase) < 16:
        return (
            f"{header('Offsite backup', at)}\n\n🔴 <b>Yuborilmadi:</b> "
            "OPS_BACKUP_PASSPHRASE o'rnatilmagan (kamida 16 belgi). "
            "Serverda: <code>bash docker/scripts/set_backup_passphrase.sh</code>"
        )
    if not chats:
        return (
            f"{header('Offsite backup', at)}\n\n🔴 Qabul qiluvchi chat yo'q (OPS_ALERT_CHAT_IDS)."
        )
    work = Path(tempfile.mkdtemp(prefix="offsite-", dir=str(config.state_dir)))
    os.chmod(work, 0o700)
    state = read_state(config, "offsite.json")
    rows: list[tuple[str, str]] = []
    ok = True
    try:
        dump = work / "db.dump"
        name = fetch_dump(dump)
        dump = dump.rename(work / name)
        sent, size = send_encrypted(config, chats, dump, f"Baza: {name}", passphrase)
        ok = ok and sent
        rows.append(
            ("Baza", f"{name} · {size / 1048576:.1f} MB · {'yuborildi' if sent else 'XATO'}")
        )
        if sent:
            state["db"] = time.time()
        if media:
            archive = work / f"media-{at:%Y%m%d}.tar.gz"
            code, err = run(
                [
                    "docker",
                    "compose",
                    "exec",
                    "-T",
                    "web",
                    "tar",
                    "-C",
                    "/srv/media",
                    "-czf",
                    "-",
                    ".",
                ],
                stdout_path=archive,
                timeout=1800,
            )
            if code != 0:
                raise RuntimeError("media arxivi: " + err.decode("utf-8", "replace")[:200])
            sent, size = send_encrypted(
                config, chats, archive, f"Media: {archive.name}", passphrase
            )
            ok = ok and sent
            rows.append(("Media", f"{size / 1048576:.1f} MB · {'yuborildi' if sent else 'XATO'}"))
            if sent:
                state["media"] = time.time()
    except (RuntimeError, OSError) as error:
        ok = False
        rows.append(("Xato", str(error)[:300]))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    write_state(config, "offsite.json", state)
    verdict = "✅ Shifrlangan nusxa yuborildi" if ok else "🔴 Offsite backup muvaffaqiyatsiz"
    return f"{header('Offsite backup', at)}\n\n<b>{verdict}</b>\n{table(rows)}"


@dataclass
class RestoreResult:
    ok: bool
    seconds: float
    pages: int
    prod_pages: int
    tables: int
    dump: str
    error: str = ""


def psql_count(container_cmd: list[str], query: str) -> int:
    out = text([*container_cmd, "-tAc", query], 120)
    try:
        return int(out.splitlines()[-1])
    except (ValueError, IndexError):
        return -1


def restore_test(config: ob.Config) -> RestoreResult:
    """Restore the newest dump into a throw-away PostgreSQL (no network) and count what came back
    — a backup is only a backup once a restore from it has worked."""
    work = Path(tempfile.mkdtemp(prefix="restore-", dir=str(config.state_dir)))
    os.chmod(work, 0o700)
    dump_path = work / "db.dump"
    image = text(
        [
            "docker",
            "inspect",
            "-f",
            "{{.Config.Image}}",
            text(["docker", "compose", "ps", "-q", "db"]),
        ]
    )
    run(["docker", "rm", "-f", RESTORE_CONTAINER], timeout=60)
    name = "?"
    try:
        name = fetch_dump(dump_path)
        code, err = run(
            [
                "docker",
                "run",
                "-d",
                "--rm",
                "--name",
                RESTORE_CONTAINER,
                "--network",
                "none",
                "--memory",
                "512m",
                "-e",
                f"POSTGRES_PASSWORD={secrets.token_hex(16)}",
                "-e",
                "POSTGRES_DB=restore",
                image or "postgres:16-alpine",
            ],
            timeout=120,
        )
        if code != 0:
            raise RuntimeError(
                "test konteyneri ishga tushmadi: " + err.decode("utf-8", "replace")[:200]
            )
        for _ in range(60):
            if (
                run(
                    [
                        "docker",
                        "exec",
                        RESTORE_CONTAINER,
                        "pg_isready",
                        "-U",
                        "postgres",
                        "-d",
                        "restore",
                    ],
                    timeout=10,
                )[0]
                == 0
            ):
                break
            time.sleep(2)
        time.sleep(3)  # the image restarts postgres once after init
        run(["docker", "cp", str(dump_path), f"{RESTORE_CONTAINER}:/tmp/restore.dump"], timeout=300)
        started = time.monotonic()
        run(
            [
                "docker",
                "exec",
                RESTORE_CONTAINER,
                "pg_restore",
                "-U",
                "postgres",
                "-d",
                "restore",
                "--no-owner",
                "--no-acl",
                "/tmp/restore.dump",  # noqa: S108 - inside the throw-away container
            ],
            timeout=1800,
        )
        seconds = time.monotonic() - started
        psql = ["docker", "exec", RESTORE_CONTAINER, "psql", "-U", "postgres", "-d", "restore"]
        pages = psql_count(psql, "select count(*) from wagtailcore_page where live")
        tables = psql_count(
            psql, "select count(*) from information_schema.tables where table_schema='public'"
        )
        prod = psql_count(
            [
                "docker",
                "compose",
                "exec",
                "-T",
                "db",
                "sh",
                "-c",
                'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" "$@"',
                "psql",
            ],
            "select count(*) from wagtailcore_page where live",
        )
        result = RestoreResult(pages > 0 and tables > 0, seconds, pages, prod, tables, name)
    except (RuntimeError, OSError) as error:
        result = RestoreResult(False, 0, 0, 0, 0, name, str(error)[:300])
    finally:
        run(["docker", "rm", "-f", RESTORE_CONTAINER], timeout=60)
        shutil.rmtree(work, ignore_errors=True)
    write_state(config, "restore.json", {**result.__dict__, "t": time.time()})
    return result


def format_restore(result: RestoreResult, at: dt.datetime) -> str:
    verdict = "✅ Zaxira nusxadan tiklash ishlaydi" if result.ok else "🔴 Tiklash muvaffaqiyatsiz"
    rows = [
        ("Nusxa", result.dump),
        ("Tiklash vaqti (baza)", f"{result.seconds:.0f} soniya"),
        ("Jadvallar", str(result.tables)),
        ("Faol sahifalar (nusxa / hozir)", f"{result.pages} / {result.prod_pages}"),
    ]
    lines = [header("Restore test", at), "", f"<b>{verdict}</b>", table(rows)]
    if result.error:
        lines.append(f"Xato: <code>{ob.esc(result.error)}</code>")
    elif result.ok and result.prod_pages > result.pages:
        lines.append("ℹ️ Farq — nusxa olingandan keyin qo'shilgan sahifalar (RPO ichida).")
    return "\n".join(lines)


# --- reports ------------------------------------------------------------------------------------
def availability_rows(config: ob.Config, at: dt.datetime) -> list[tuple[str, str]]:
    samples = load_samples(config.state_dir / "metrics.jsonl")
    end = at.timestamp()
    rows = []
    for label, days in (("24 soat", 1), ("7 kun", 7), ("30 kun", 30)):
        result = availability(samples, end - days * 86400, end)
        if result is None:
            rows.append((label, "ma'lumot yig'ilmoqda"))
            continue
        down = f", uzilish {fmt_duration(result.down_seconds)}" if result.down_seconds else ""
        rows.append((label, f"{result.percent:.2f}%{down}"))
    return rows


def recovery_rows(config: ob.Config) -> list[tuple[str, str]]:
    local = ob.backup_age()
    off = read_state(config, "offsite.json")
    restore = read_state(config, "restore.json")
    rows = [
        ("RPO (yo'qolishi mumkin bo'lgan ma'lumot)", "≤ 24 soat (har kecha 02:00 nusxa)"),
        (
            "Oxirgi lokal nusxa",
            f"{fmt_duration(local.total_seconds())} oldin" if local else "topilmadi",
        ),
        (
            "Oxirgi offsite nusxa",
            f"{fmt_duration(time.time() - off['db'])} oldin"
            if off.get("db")
            else "hali yuborilmagan",
        ),
    ]
    if restore.get("t"):
        rows.append(
            (
                "RTO (bazani tiklash, sinovda)",
                f"{restore.get('seconds', 0):.0f} s · {'✓' if restore.get('ok') else 'XATO'} · "
                f"{fmt_duration(time.time() - restore['t'])} oldin",
            )
        )
    else:
        rows.append(("RTO (bazani tiklash)", "restore test hali o'tkazilmagan"))
    return rows


def format_sla(config: ob.Config, at: dt.datetime) -> str:
    samples = load_samples(config.state_dir / "metrics.jsonl")
    month = availability(samples, at.timestamp() - 30 * 86400, at.timestamp())
    lines = [
        header("Ishlash ko'rsatkichi (SLA)", at),
        "",
        "<b>Availability</b> — sayt ochilgan vaqt ulushi",
    ]
    lines.append(table(availability_rows(config, at)))
    lines.append("<i>Maqsad 99,9% = oyiga ko'pi bilan ~43 daqiqa uzilish.</i>")
    if month and month.outages:
        lines.append("\n<b>Uzilishlar (30 kun)</b>")
        for outage in month.outages[-8:]:
            start = dt.datetime.fromtimestamp(outage.start, ob.TZ)
            lines.append(
                f"• {start:%d.%m %H:%M} — {fmt_duration(outage.seconds)}, {ob.esc(outage.reason)}"
            )
    lines += ["", "<b>Zaxira va tiklash</b>", table(recovery_rows(config))]
    return "\n".join(lines)


def format_status(config: ob.Config, at: dt.datetime) -> str:
    sample = take_sample(config)
    containers = ob.Containers.read()

    def mark(service: str) -> str:
        ok = containers.state(service) == "running" and containers.health(service) != "unhealthy"
        return "✓" if ok else "✗"

    states = [f"{service} {mark(service)}" for service in ob.SERVICES]
    up = sample["site"] and sample["dns"]
    verdict = "✅ Sayt ishlayapti" if up else "🔴 Sayt foydalanuvchilarga ochilmayapti"
    if sample["site"] and not sample["dns"]:
        verdict += " (DNS — domen topilmayapti, server sog')"
    _total, available = meminfo()
    rows = [
        ("Javob vaqti", f"{sample['ms']} ms" if sample["ms"] is not None else "javob yo'q"),
        ("Domen (DNS)", "topilyapti" if sample["dns"] else "TOPILMAYAPTI"),
        ("CPU yuklama", f"{sample['cpu']}%"),
        ("Operativ xotira", f"{sample['mem']}% ({available // 1024} MB bo'sh)"),
        ("Disk", f"{sample['disk']}%"),
    ]
    rows += availability_rows(config, at)[:1]
    lines = [
        header("Holat", at),
        "",
        f"<b>{verdict}</b>",
        table(rows),
        "<b>Xizmatlar:</b> " + " · ".join(states),
    ]
    problems = ob.read_open_problems(config.state_dir / "state.json")
    if problems:
        lines.append("<b>Ochiq muammolar:</b> " + ob.esc("; ".join(problems)))
    return "\n".join(lines)


def tech_digest(config: ob.Config, at: dt.datetime) -> str:
    """The morning summary for the developer and the client: availability, security, backups."""
    facts = security_facts(config)
    samples = load_samples(config.state_dir / "metrics.jsonl", at.timestamp() - 86400)
    lines = [
        header("Texnik kunlik xulosa", at),
        "",
        "<b>Availability</b>",
        table(availability_rows(config, at)),
    ]
    if samples:
        cpu = [s["cpu"] for s in samples]
        mem = [s["mem"] for s in samples]
        times = [s["ms"] for s in samples if s.get("ms") is not None]
        rows = [
            ("CPU (o'rtacha / eng yuqori)", f"{sum(cpu) // len(cpu)}% / {max(cpu)}%"),
            ("Xotira (o'rtacha / eng yuqori)", f"{sum(mem) // len(mem)}% / {max(mem)}%"),
            ("Disk", f"{samples[-1]['disk']}%"),
        ]
        if times:
            ordered = sorted(times)
            p95 = max(0, int(len(ordered) * 0.95) - 1)
            rows.append(
                (
                    "Javob vaqti (median / 95%)",
                    f"{ordered[len(ordered) // 2]} / {ordered[p95]} ms",
                )
            )
        lines += ["<b>Resurslar (24 soat)</b>", table(rows)]
    lines += ["<b>Zaxira va tiklash</b>", table(recovery_rows(config))]
    security = format_security(facts, at).split("\n", 3)[-1]  # without the header lines
    lines += ["<b>Kiberqalqon</b>", security]
    return "\n".join(lines)


# --- charts (drawn by Pillow inside the web container) ------------------------------------------
CHART_CODE = r"""
import json, math, sys, datetime as dt
from PIL import Image, ImageDraw, ImageFont
data = json.load(sys.stdin)
W, H, PAD = 1200, 860, 60
img = Image.new("RGB", (W, H), "white")
d = ImageDraw.Draw(img)
def font(size):
    try:
        return ImageFont.truetype("DejaVuSans.ttf", size)
    except OSError:
        return ImageFont.load_default(size=size)
title, small = font(26), font(15)
d.text((PAD, 18), data["title"], fill="#1f2937", font=title)
panels = data["panels"]
pw, ph = (W - 3 * PAD) // 2, (H - 110 - 2 * PAD) // 2
t0, t1 = data["t0"], data["t1"]
tz = dt.timezone(dt.timedelta(hours=5))
for i, panel in enumerate(panels):
    x0 = PAD + (i % 2) * (pw + PAD); y0 = 90 + (i // 2) * (ph + PAD)
    d.text((x0, y0 - 24), panel["label"], fill="#374151", font=small)
    d.rectangle([x0, y0, x0 + pw, y0 + ph], outline="#d1d5db")
    floor = panel.get("min_top", 1)
    raw = max([v * 1.1 for _, v in panel["points"] if v is not None] + [floor])
    if floor == 100 and raw <= 100:  # percentages: a fixed 0-100 axis
        top = 100.0
    else:  # a round step, so the grid reads 50 / 100 / 150, not 43 / 86
        base = 10 ** math.floor(math.log10(raw / 4))
        step = next(m * base for m in (1, 2, 2.5, 5, 10) if m * base >= raw / 4)
        top = step * 4
    for frac in (0.25, 0.5, 0.75):
        y = y0 + ph - frac * ph
        d.line([x0, y, x0 + pw, y], fill="#f3f4f6")
        d.text((x0 + 4, y - 16), f"{top * frac:g}", fill="#9ca3af", font=small)
    for t, ok in data["down"]:
        if not ok:
            x = x0 + (t - t0) / max(t1 - t0, 1) * pw
            d.line([x, y0 + 1, x, y0 + ph - 1], fill="#fee2e2", width=3)
    prev = None
    for t, v in panel["points"]:
        if v is None:
            prev = None
            continue
        x = x0 + (t - t0) / max(t1 - t0, 1) * pw
        y = y0 + ph - v / top * ph
        if prev:
            d.line([prev, (x, y)], fill=panel["color"], width=2)
        prev = (x, y)
    for k in range(0, 25, 6):
        t = t0 + (t1 - t0) * k / 24
        x = x0 + k / 24 * pw
        label = dt.datetime.fromtimestamp(t, tz).strftime("%H:%M")
        d.text((x - 18, y0 + ph + 6), label, fill="#6b7280", font=small)
d.text((PAD, H - 34), data["footer"], fill="#6b7280", font=small)
img.save(sys.stdout.buffer, "PNG", optimize=True)
"""


def chart_png(config: ob.Config, at: dt.datetime, hours: int = 24) -> bytes | None:
    start = at.timestamp() - hours * 3600
    samples = load_samples(config.state_dir / "metrics.jsonl", start)
    if len(samples) < 3:
        return None
    payload = {
        "title": f"Erta aniqla server — oxirgi {hours} soat ({at:%d.%m.%Y %H:%M})",
        "t0": start,
        "t1": at.timestamp(),
        "down": [(s["t"], bool(s.get("site")) and bool(s.get("dns"))) for s in samples],
        "footer": "Qizil chiziqlar — sayt ochilmagan paytlar. Manba: server, har 5 daqiqada.",
        "panels": [
            {
                "label": "CPU yuklama, %",
                "color": "#2563eb",
                "points": [(s["t"], s["cpu"]) for s in samples],
                "min_top": 50,
            },
            {
                "label": "Operativ xotira, %",
                "color": "#7c3aed",
                "points": [(s["t"], s["mem"]) for s in samples],
                "min_top": 100,
            },
            {
                "label": "Javob vaqti, ms",
                "color": "#059669",
                "points": [(s["t"], s.get("ms")) for s in samples],
                "min_top": 200,
            },
            {
                "label": "Disk, %",
                "color": "#d97706",
                "points": [(s["t"], s["disk"]) for s in samples],
                "min_top": 100,
            },
        ],
    }
    code, out = run(
        ["docker", "compose", "exec", "-T", "web", "python", "-c", CHART_CODE],
        stdin=json.dumps(payload).encode(),
        timeout=120,
    )
    return out if code == 0 and out.startswith(b"\x89PNG") else None


# --- bot commands -------------------------------------------------------------------------------
# name → (who may run it, description shown in the bot's menu)
COMMANDS: dict[str, tuple[str, str]] = {
    "status": ("all", "Sayt va server holati hozir"),
    "hisobot": ("all", "Kecha saytga kirganlar hisoboti"),
    "sla": ("all", "Availability, uzilishlar, RPO/RTO"),
    "grafik": ("all", "Oxirgi 24 soat grafiklari"),
    "xavfsizlik": ("admin", "Kiberqalqon: portlar, firewall, hujumlar"),
    "backup": ("admin", "Zaxira nusxalar; /backup yubor — hozir yuborish"),
    "restore_test": ("admin", "Zaxira nusxani sinab tiklash"),
    "yordam": ("all", "Buyruqlar ro'yxati"),
}


def role_of(config: ob.Config, chat: str) -> str | None:
    if chat in config.alert_chats:
        return "admin"
    if chat in config.report_chats:
        return "all"
    return None


def allowed(role: str, command: str) -> bool:
    who = COMMANDS.get(command, ("admin", ""))[0]
    return role == "admin" or who == "all"


def help_text(role: str) -> str:
    lines = ["<b>ERTA ANIQLA · bot buyruqlari</b>", ""]
    lines += [
        f"/{name} — {ob.esc(desc)}" for name, (who, desc) in COMMANDS.items() if allowed(role, name)
    ]
    return "\n".join(lines)


def setup_commands(config: ob.Config) -> list[str]:
    """Show each person the commands of their role in the bot's menu (scope: their chat)."""
    done = []
    for chat in dict.fromkeys(config.alert_chats + config.report_chats):
        role = role_of(config, chat) or "all"
        commands = [
            {"command": name, "description": desc}
            for name, (who, desc) in COMMANDS.items()
            if allowed(role, name)
        ]
        result = telegram_call(
            config.token,
            "setMyCommands",
            {"commands": commands, "scope": {"type": "chat", "chat_id": int(chat)}},
        )
        done.append(f"{chat}: {'ok' if result.get('ok') else result.get('description')}")
    return done


def answer(config: ob.Config, chat: str, role: str, command: str, args: list[str]) -> None:
    send = lambda body: ob.telegram_send(config.token, [chat], body)  # noqa: E731
    at = ob.now()
    if command == "status":
        send(format_status(config, at))
    elif command == "hisobot":
        day = at.date() - dt.timedelta(days=1)
        if args:
            with contextlib.suppress(ValueError):
                day = dt.date.fromisoformat(args[0])
        send(ob.report(config, day))
    elif command == "sla":
        send(format_sla(config, at))
    elif command == "grafik":
        png = chart_png(config, at)
        if png is None:
            send("📈 Grafik uchun ma'lumot hali yetarli emas (har 5 daqiqada yig'iladi).")
        else:
            telegram_upload(
                config.token,
                chat,
                "sendPhoto",
                "photo",
                "grafik.png",
                png,
                "<b>ERTA ANIQLA · server grafiklari</b> (24 soat)",
            )
    elif command == "xavfsizlik":
        send(format_security(security_facts(config), at))
    elif command == "backup":
        if args and args[0].lower() in ("yubor", "send", "now"):
            send("⏳ Shifrlangan nusxa tayyorlanmoqda…")
            send(offsite(config, media="media" in [a.lower() for a in args]))
        else:
            send(
                f"{header('Zaxira nusxalar', at)}\n{table(recovery_rows(config))}\n"
                "Hozir yuborish: <code>/backup yubor</code> "
                "(media bilan: <code>/backup yubor media</code>)"
            )
    elif command == "restore_test":
        send("⏳ Restore test boshlandi (1–3 daqiqa)…")
        send(format_restore(restore_test(config), ob.now()))
    else:
        send(help_text(role))


def process_inbox(config: ob.Config) -> int:
    """Answer the commands the web app queued. Every file is removed before it is acted on, so a
    crash never repeats a command; the chat id is checked again here (the web app is not trusted
    with the role)."""
    inbox = config.state_dir / "inbox"
    handled = 0
    for path in sorted(inbox.glob("*.json"))[:10]:
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            item = {}
        path.unlink(missing_ok=True)
        chat = str(item.get("chat_id", ""))
        role = role_of(config, chat)
        command = str(item.get("command", "")).lower()
        if role is None or time.time() - float(item.get("at", 0)) > INBOX_MAX_AGE:
            continue
        if command not in COMMANDS:
            command = "yordam"
        if not allowed(role, command):
            ob.telegram_send(config.token, [chat], "⛔ Bu buyruq faqat texnik administrator uchun.")
            continue
        args = [str(a) for a in item.get("args", [])][:3]
        answer(config, chat, role, command, args)
        handled += 1
    return handled
