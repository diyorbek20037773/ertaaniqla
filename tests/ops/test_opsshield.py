"""Kiberqalqon, availability, backups and bot commands of the ops bot (opsshield.py, D-120)."""

from __future__ import annotations

import importlib.util
import json
import sys
import time
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "docker/scripts"
if "opsbot" not in sys.modules:
    _spec = importlib.util.spec_from_file_location("opsbot", SCRIPTS / "opsbot.py")
    assert _spec and _spec.loader
    _module = importlib.util.module_from_spec(_spec)
    sys.modules["opsbot"] = _module
    _spec.loader.exec_module(_module)
_shield_spec = importlib.util.spec_from_file_location("opsshield", SCRIPTS / "opsshield.py")
assert _shield_spec and _shield_spec.loader
shield: Any = importlib.util.module_from_spec(_shield_spec)
sys.modules["opsshield"] = shield
_shield_spec.loader.exec_module(shield)
opsbot: Any = sys.modules["opsbot"]

SS = """\
tcp   LISTEN 0 4096 0.0.0.0:443  0.0.0.0:* users:(("docker-proxy",pid=1,fd=8))
tcp   LISTEN 0 4096 0.0.0.0:22   0.0.0.0:* users:(("sshd",pid=2,fd=3))
tcp   LISTEN 0 4096 [::]:80      [::]:*    users:(("docker-proxy",pid=3,fd=8))
tcp   LISTEN 0 4096 127.0.0.1:5432 0.0.0.0:* users:(("postgres",pid=4,fd=3))
tcp   LISTEN 0 4096 127.0.0.53%lo:53 0.0.0.0:* users:(("systemd-resolve",pid=5,fd=14))
tcp   LISTEN 0 4096 0.0.0.0:6379 0.0.0.0:* users:(("redis-server",pid=6,fd=6))
udp   UNCONN 0 0    0.0.0.0:68   0.0.0.0:* users:(("dhclient",pid=7,fd=6))
udp   UNCONN 0 0    0.0.0.0:111  0.0.0.0:* users:(("rpcbind",pid=8,fd=6))
"""

UFW = """\
Status: active

     To                         Action      From
     --                         ------      ----
[ 1] 22/tcp                     LIMIT IN    Anywhere
[ 2] 80/tcp                     ALLOW IN    Anywhere
[ 3] 443/tcp                    ALLOW IN    Anywhere
[ 4] 8080/tcp                   ALLOW IN    Anywhere
[ 5] 3306                       DENY IN     Anywhere
[ 6] 8080/tcp (v6)              ALLOW IN    Anywhere (v6)
"""


# --- kiberqalqon -------------------------------------------------------------------------------
def test_only_unexpected_public_doors_are_flagged() -> None:
    listeners = shield.parse_listeners(SS)
    assert {(item.proto, item.port) for item in listeners} == {
        ("tcp", 443),
        ("tcp", 22),
        ("tcp", 80),
        ("tcp", 6379),
        ("udp", 68),
        ("udp", 111),
    }  # loopback postgres and the local resolver are not doors
    found = shield.unexpected_listeners(listeners)
    assert [(item.port, item.process) for item in found] == [
        (6379, "redis-server"),
        (111, "rpcbind"),
    ]


def test_firewall_rules_beyond_ssh_and_web_are_extra() -> None:
    active, rules = shield.parse_ufw(UFW)
    assert active and len(rules) == 6
    extra = shield.extra_open_rules(rules)
    assert [(rule.number, rule.port) for rule in extra] == [(4, "8080/tcp"), (6, "8080/tcp")]
    assert shield.parse_ufw("Status: inactive")[0] is False


def test_docker_published_ports() -> None:
    ps = (
        "ertaaniqla-prod-nginx-1 0.0.0.0:80->80/tcp, [::]:80->80/tcp, 0.0.0.0:443->443/tcp\n"
        "oops-db-1 0.0.0.0:5432->5432/tcp\nertaaniqla-prod-redis-1 6379/tcp"
    )
    assert shield.parse_docker_ports(ps) == {80, 443, 5432}
    rule = shield.docker_drop_rule(5432, "ens3")
    assert rule[:3] == ["DOCKER-USER", "-i", "ens3"] and "5432" in rule and rule[-1] == "DROP"


def test_shield_closes_but_never_touches_ssh_or_web(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    outputs = {
        ("ufw", "status", "numbered"): UFW,
        ("ip", "route", "show", "default"): "default via 1.2.3.1 dev ens3 onlink",
        ("docker", "ps", "--format", "{{.Names}} {{.Ports}}"): "x 0.0.0.0:443->443/tcp",
        ("systemctl", "is-active", "fail2ban"): "active",
        ("systemctl", "is-active", "unattended-upgrades"): "active",
        ("sshd", "-T"): "passwordauthentication no\npermitrootlogin without-password",
    }

    def fake_run(cmd: list[str], **kwargs: Any) -> tuple[int, bytes]:
        calls.append(cmd)
        return 0, outputs.get(tuple(cmd), "").encode()

    monkeypatch.setattr(shield, "run", fake_run)
    problems = shield.shield_problems()
    assert [p.key for p in problems] == ["shield:ufw-rules"]
    steps = problems[0].fix()
    assert "8080/tcp" in steps[0]
    deletes = [cmd for cmd in calls if cmd[:3] == ["ufw", "--force", "delete"]]
    assert deletes == [["ufw", "--force", "delete", "6"], ["ufw", "--force", "delete", "4"]]
    assert not any(
        cmd[:2] == ["ufw", "deny"] or "22" in cmd[3:] for cmd in calls if cmd[0] == "ufw"
    )


def test_shield_reports_weak_ssh_without_touching_it(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(cmd: list[str], **kwargs: Any) -> tuple[int, bytes]:
        if cmd[:2] == ["sshd", "-T"]:
            return 0, b"passwordauthentication yes\npermitrootlogin yes"
        if cmd[:2] == ["ufw", "status"]:
            return 0, b"Status: active\n"
        if cmd[:2] == ["systemctl", "is-active"]:
            return 0, b"active"
        return 0, b""

    monkeypatch.setattr(shield, "run", fake_run)
    [problem] = shield.shield_problems()
    assert problem.key == "shield:ssh" and problem.fix is None
    assert "parol bilan kirish" in problem.title


def test_security_message() -> None:
    facts = shield.SecurityFacts(
        firewall=True,
        open_ports=["22", "80", "443"],
        unexpected=[],
        banned_now=3,
        banned_total=41,
        ssh_failures=212,
        ssh_logins=["root ← 188.1.1.1"],
        updates=4,
        security_updates=2,
        reboot_required=True,
        reboot_packages=["linux-image"],
        cert_days=80,
    )
    text = shield.format_security(facts, opsbot.now())
    assert "🟡 Yangilanish kutilmoqda" in text and "212" in text and "80 kun qoldi" in text
    assert "linux-image" in text and "reboot" in text


# --- availability ------------------------------------------------------------------------------
def samples(
    start: int,
    count: int,
    bad: set[int] = frozenset(),
    dns_bad: set[int] = frozenset(),
    skip: set[int] = frozenset(),
) -> list[dict[str, Any]]:
    return [
        {
            "t": start + i * 300,
            "cpu": 10,
            "mem": 50,
            "disk": 49,
            "ms": 40,
            "site": i not in bad,
            "dns": i not in dns_bad,
        }
        for i in range(count)
        if i not in skip
    ]


def test_availability_counts_outages_and_gaps() -> None:
    start = 1_800_000_000
    day = samples(start, 288)
    full = shield.availability(day, start, start + 288 * 300)
    assert full is not None and full.percent == 100 and not full.outages

    dns = samples(start, 288, dns_bad={10, 11, 12})
    result = shield.availability(dns, start, start + 288 * 300)
    assert result is not None and result.down_seconds == 900  # three 5-min samples
    assert result.outages[0].reason.startswith("DNS")
    assert 98.9 < result.percent < 99.0

    gap = samples(start, 288, skip=set(range(100, 112)))  # the server was gone for an hour
    result = shield.availability(gap, start, start + 288 * 300)
    assert result is not None and result.outages[0].reason == "server javob bermadi"
    assert result.down_seconds == 13 * 300

    assert shield.availability([], start, start + 1) is None


def test_metrics_file_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "metrics.jsonl"
    for sample in samples(1_800_000_000, 3):
        shield.record_sample(path, sample)
    path.write_text(path.read_text() + "broken\n")
    assert [s["t"] for s in shield.load_samples(path, 1_800_000_300)] == [
        1_800_000_300,
        1_800_000_600,
    ]


def test_durations() -> None:
    assert shield.fmt_duration(20) == "1 daqiqa"
    assert shield.fmt_duration(3 * 3600 + 600) == "3 soat 10 daqiqa"
    assert shield.fmt_duration(3 * 86400) == "3 kun 0 soat"


# --- backups -----------------------------------------------------------------------------------
def test_files_are_split_for_telegram(tmp_path: Path) -> None:
    path = tmp_path / "media.tar.gz.enc"
    path.write_bytes(b"x" * 25)
    parts = shield.split(path, size=10)
    assert [name for name, _ in parts] == [f"media.tar.gz.enc.part{i}of3" for i in (1, 2, 3)]
    assert b"".join(data for _, data in parts) == b"x" * 25
    assert shield.split(path, size=100) == [("media.tar.gz.enc", b"x" * 25)]
    path.write_bytes(b"x" * 120)  # 12 parts: zero-padded, so a shell glob keeps their order
    names = [name for name, _ in shield.split(path, size=10)]
    assert names[1] == "media.tar.gz.enc.part02of12" and names == sorted(names)


def test_multipart_body() -> None:
    body, content_type = shield.multipart({"chat_id": "1"}, "document", "a.enc", b"\x00\x01")
    boundary = content_type.split("boundary=")[1]
    assert body.startswith(f"--{boundary}\r\n".encode()) and body.endswith(
        f"--{boundary}--\r\n".encode()
    )
    assert b'filename="a.enc"' in body and b"\x00\x01\r\n" in body


def test_offsite_refuses_without_a_passphrase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(shield, "settings", lambda: {"OPS_BACKUP_PASSPHRASE": "short"})
    config = opsbot.Config("t", ["1"], [], "https://ertaaniqla.uz", tmp_path)
    text = shield.offsite(config, media=False)
    assert "Yuborilmadi" in text and "set_backup_passphrase.sh" in text


# --- bot commands ------------------------------------------------------------------------------
def queue(
    inbox: Path, chat: int, command: str, age: float = 0, args: list[str] | None = None
) -> None:
    inbox.mkdir(parents=True, exist_ok=True)
    item = {"chat_id": chat, "command": command, "args": args or [], "at": time.time() - age}
    (inbox / f"{time.time_ns()}-{chat}.json").write_text(json.dumps(item))


def test_inbox_answers_by_role(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = opsbot.Config("t", ["100"], ["200"], "https://ertaaniqla.uz", tmp_path)
    answered: list[tuple[str, str]] = []
    sent: list[tuple[list[str], str]] = []
    monkeypatch.setattr(
        shield, "answer", lambda c, chat, role, cmd, args: answered.append((chat, cmd))
    )
    monkeypatch.setattr(
        opsbot, "telegram_send", lambda token, chats, text: sent.append((list(chats), text))
    )
    inbox = tmp_path / "inbox"
    queue(inbox, 100, "xavfsizlik")  # admin
    queue(inbox, 200, "status")  # viewer
    queue(inbox, 200, "xavfsizlik")  # viewer asks an admin command
    queue(inbox, 300, "status")  # a stranger
    queue(inbox, 100, "status", age=3600)  # stale
    queue(inbox, 200, "rm_rf")  # unknown → help
    assert shield.process_inbox(config) == 3
    assert answered == [("100", "xavfsizlik"), ("200", "status"), ("200", "yordam")]
    assert sent == [(["200"], "⛔ Bu buyruq faqat texnik administrator uchun.")]
    assert not list(inbox.glob("*.json"))


def test_help_and_menu_follow_the_role() -> None:
    assert "/xavfsizlik" in shield.help_text("admin") and "/restore_test" in shield.help_text(
        "admin"
    )
    viewer = shield.help_text("all")
    assert (
        "/status" in viewer
        and "/sla" in viewer
        and "/xavfsizlik" not in viewer
        and "/backup" not in viewer
    )
