"""The ops bot of the VPS (docker/scripts/opsbot.py, DECISIONS D-118): visitor report from the
nginx access log and the self-healing watchdog's announce → fix → report → recover cycle."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("opsbot", ROOT / "docker/scripts/opsbot.py")
assert _spec and _spec.loader
opsbot: Any = importlib.util.module_from_spec(_spec)
sys.modules["opsbot"] = opsbot
_spec.loader.exec_module(opsbot)

HOSTS = {"ertaaniqla.uz", "www.ertaaniqla.uz"}
PHONE = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/131 Mobile Safari/537.36"
PC = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36"
TG_APP = PHONE + " Telegram-Android/11.5.0"


def line(path: str, ua: str = PHONE, remote: str = "1.2.3.0", **extra: Any) -> str:
    entry = {
        "time": "2026-12-10T10:00:00+00:00",
        "remote": remote,
        "host": "ertaaniqla.uz",
        "request": f"GET {path} HTTP/2.0",
        "status": 200,
        "referer": "",
        "ua": ua,
        **extra,
    }
    return json.dumps(entry)


def test_report_counts_people_not_bots_or_files() -> None:
    lines = [
        line("/uz/", referer="https://t.me/erta_aniqla"),
        line("/uz/ayollar/", referer="https://ertaaniqla.uz/uz/"),  # same visitor, 2nd page
        line("/ru/", ua=PC, remote="5.6.7.0", referer="https://www.google.com/"),
        line("/oz/savol-javob/?q=x", ua=TG_APP, remote="9.9.9.0"),  # in-app: no referer
        line("/uz/", ua=PC, remote="5.6.7.0", status=304),  # revalidated page still counts
        line("/static/css/main.css"),  # a file
        line("/uz/favicon.ico"),
        line("/cms/login/"),
        line("/uz/", ua="Mozilla/5.0 (compatible; Googlebot/2.1)"),
        line("/uz/", ua="TelegramBot (like TwitterBot)"),
        line("/uz/", ua="curl/8.5"),
        line("/uz/", status=404),
        line("/", status=302),
        line("/uz/", host="evil.example"),
        "not json",
        'nginx | {"broken": ',
    ]
    stats = opsbot.analyse(lines, HOSTS)
    assert stats.visitors == 3
    assert stats.pageviews == 5
    assert stats.mobile == 2
    assert stats.languages == {"uz": 3, "ru": 1, "oz": 1}
    assert stats.sources == {"Telegram": 2, "Google": 1}
    assert stats.pages["/uz/"] == 2 and stats.pages["/oz/savol-javob/"] == 1


def test_report_text() -> None:
    stats = opsbot.analyse(
        [line("/uz/", referer="https://t.me/x"), line("/ru/", ua=PC, remote="2.2.2.0")], HOSTS
    )
    before = opsbot.Stats(visitors=1)
    text = opsbot.format_report(dt.date(2026, 12, 10), stats, before, lambda p: f"T{p}")
    assert "10-dekabr 2026 (payshanba)" in text
    assert "Tashrif buyuruvchilar: <b>2</b> (+100% oldingi kunga nisbatan)" in text
    assert "Telefondan: 50%" in text and "o'zbekcha 50%" in text
    assert "• Telegram — 1" in text and "T/uz/" in text
    empty = opsbot.format_report(dt.date(2026, 12, 10), opsbot.Stats(), None, str)
    assert "<b>0</b>" in empty and "Qayerdan" not in empty


def test_chat_ids_and_env(tmp_path: Path) -> None:
    assert opsbot.chat_ids(" 123, -100456 ,@name,, x") == ["123", "-100456"]
    env = tmp_path / ".env"
    env.write_text("# c\nA=1\nB='two'\nbroken\n", encoding="utf-8")
    assert opsbot.read_env(env) == {"A": "1", "B": "two"}


def test_compose_ps_both_formats() -> None:
    row = {"Service": "web", "State": "running", "Health": "healthy"}
    lines = opsbot.Containers.parse(json.dumps(row) + "\n" + json.dumps({**row, "Service": "db"}))
    array = opsbot.Containers.parse(json.dumps([row]))
    assert lines.state("db") == "running" and array.health("web") == "healthy"
    assert array.state("redis") == "missing"
    problems = opsbot.container_problems(array)
    assert {p.key for p in problems} == {f"container:{s}" for s in opsbot.SERVICES if s != "web"}


# --- watchdog -----------------------------------------------------------------------------------
class Flaky:
    """A problem that a fix repairs after `needs` attempts."""

    def __init__(self, needs: int, fixable: bool = True) -> None:
        self.needs, self.tries = needs, 0
        self.fixable = fixable

    def problem(self) -> Any:
        def fix() -> list[str]:
            self.tries += 1
            return ["nginx qayta yuklandi"]

        return opsbot.Problem(
            key="site",
            title="Sayt javob bermayapti",
            healthy=lambda: self.tries >= self.needs,
            fix=fix if self.fixable else None,
            hint="logs",
        )


AT = dt.datetime(2026, 12, 11, 12, 0, tzinfo=opsbot.TZ)


def test_watchdog_fixes_and_reports_how(tmp_path: Path) -> None:
    sent: list[str] = []
    state = tmp_path / "state.json"
    flaky = Flaky(needs=1)
    assert opsbot.watchdog([flaky.problem()], state, sent.append, AT) == {}
    assert len(sent) == 1
    assert "Muammo" in sent[0] and "nginx qayta yuklandi" in sent[0] and "Hal bo'ldi" in sent[0]


def test_watchdog_retries_then_reminds_then_announces_recovery(tmp_path: Path) -> None:
    sent: list[str] = []
    state = tmp_path / "state.json"
    flaky = Flaky(needs=99)
    for minutes in (0, 5, 10, 30):  # two repairs, then quiet until the hourly reminder
        opsbot.watchdog([flaky.problem()], state, sent.append, AT + dt.timedelta(minutes=minutes))
    assert flaky.tries == 2 and len(sent) == 2
    assert "urinish 1/2" in sent[0] and "urinish 2/2" in sent[1] and "👉 logs" in sent[1]
    opsbot.watchdog([flaky.problem()], state, sent.append, AT + dt.timedelta(minutes=70))
    assert "Hali hal bo'lmagan" in sent[-1]
    opsbot.watchdog([], state, sent.append, AT + dt.timedelta(minutes=80))
    assert "Tiklandi" in sent[-1] and "80 daqiqa" in sent[-1]
    assert json.loads(state.read_text()) == {}


def test_watchdog_problem_without_a_fix_is_announced_once(tmp_path: Path) -> None:
    sent: list[str] = []
    state = tmp_path / "state.json"
    flaky = Flaky(needs=99, fixable=False)
    for minutes in (0, 5, 10):
        opsbot.watchdog([flaky.problem()], state, sent.append, AT + dt.timedelta(minutes=minutes))
    assert len(sent) == 1 and "o'zi tuzata olmaydi" in sent[0]


def test_watchdog_survives_a_broken_state_file(tmp_path: Path) -> None:
    state = tmp_path / "state.json"
    state.write_text("{not json")
    opsbot.watchdog([], state, lambda text: None, AT)
    assert json.loads(state.read_text()) == {}


@pytest.mark.parametrize(
    ("referer", "ua", "source"),
    [
        ("", PHONE, "To'g'ridan-to'g'ri"),
        ("https://ertaaniqla.uz/uz/", PHONE, "To'g'ridan-to'g'ri"),
        ("", TG_APP, "Telegram"),
        ("", PHONE + " Instagram 300.0", "Instagram"),
        ("https://l.facebook.com/", PHONE, "Facebook"),
        ("https://yandex.uz/search", PC, "Yandex"),
        ("https://kun.uz/news", PC, "Boshqa saytlar"),
    ],
)
def test_sources(referer: str, ua: str, source: str) -> None:
    assert opsbot.source_of(referer, ua, HOSTS) == source
