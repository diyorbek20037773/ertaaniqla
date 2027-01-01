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
        "request": f"{extra.pop('method', 'GET')} {path} HTTP/2.0",
        "status": 200,
        "referer": "",
        "ua": ua,
        **extra,
    }
    return json.dumps(entry)


def signal(page: str, ua: str = PHONE, remote: str = "1.2.3.0", **extra: Any) -> str:
    """The visit signal static/src/visit.js sends from a page a browser shows."""
    return line(f"/v/?p={page}", ua=ua, remote=remote, status=204, method="POST", **extra)


def test_report_counts_people_whose_browser_showed_the_page() -> None:
    lines = [
        line("/uz/", referer="https://t.me/erta_aniqla"),
        signal("/uz/"),
        line("/uz/ayollar/", referer="https://ertaaniqla.uz/uz/"),  # same visitor, 2nd page
        signal("/uz/ayollar/"),
        line("/ru/", ua=PC, remote="5.6.7.0", referer="https://www.google.com/"),
        signal("/ru/", ua=PC, remote="5.6.7.0"),
        line("/oz/savol-javob/?q=x", ua=TG_APP, remote="9.9.9.0"),  # in-app: no referer
        signal("/oz/savol-javob/", ua=TG_APP, remote="9.9.9.0"),
        # a bot with a browser's user agent: downloads pages, never sends the signal
        line("/uz/", ua=PC, remote="66.66.66.0"),
        line("/ru/", ua=PC, remote="66.66.67.0"),
        # signals that do not count
        signal("/uz/", ua="Mozilla/5.0 (compatible; Googlebot/2.1)"),
        signal("/uz/", ua="curl/8.5"),
        signal("/cms/pages/"),  # not a site page
        signal("/uz/", host="evil.example"),
        line("/v/?p=/uz/", status=429),
        "not json",
        'nginx | {"broken": ',
    ]
    stats = opsbot.analyse(lines, HOSTS)
    assert stats.visitors == 3
    assert stats.pageviews == 4
    assert stats.mobile == 2
    assert stats.languages == {"uz": 2, "ru": 1, "oz": 1}
    assert stats.sources == {"Telegram": 2, "Google": 1}
    assert stats.pages["/uz/"] == 1 and stats.pages["/oz/savol-javob/"] == 1


def test_page_downloads_are_only_a_source_hint() -> None:
    assert opsbot.page_view(json.loads(line("/uz/")), HOSTS) == (f"1.2.3.0|{PHONE}", "/uz/")
    for path in ("/static/css/main.css", "/uz/favicon.ico", "/cms/login/", "/"):
        assert opsbot.page_view(json.loads(line(path)), HOSTS) is None
    assert opsbot.page_view(json.loads(line("/uz/", status=404)), HOSTS) is None


def test_report_text() -> None:
    stats = opsbot.analyse(
        [
            line("/uz/", referer="https://t.me/x"),
            signal("/uz/"),
            signal("/ru/", ua=PC, remote="2.2.2.0"),
        ],
        HOSTS,
    )
    before = opsbot.Stats(visitors=1)
    text = opsbot.format_report(
        dt.date(2026, 12, 10), stats, before, lambda p: f"T{p}", "kun davomida 100.00% ishladi"
    )
    assert "10-dekabr 2026, payshanba" in text
    assert "Tashrif buyuruvchilar  2  (+100% kechagiga nisbatan)" in text
    assert "50% / 50%" in text and "Til: o'zbekcha" in text
    assert "Telegram" in text and "1  (50%)" in text and "T/uz/" in text
    assert "<b>Sayt holati:</b> kun davomida 100.00% ishladi" in text
    assert text.count("<pre>") == text.count("</pre>") == 2
    empty = opsbot.format_report(dt.date(2026, 12, 10), opsbot.Stats(), None, str)
    assert "Tashrif buyuruvchilar  0" in empty and "Qayerdan" not in empty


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


# --- DNS outage is not a site outage (D-119) -----------------------------------------------------
SITE = "https://ertaaniqla.uz"


def dns_down(*args: Any, **kwargs: Any) -> Any:
    raise OSError("Temporary failure in name resolution")


@pytest.fixture
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(opsbot.time, "sleep", lambda seconds: None)


def test_site_is_checked_at_the_origin_not_through_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[tuple[str, str]] = []

    def origin(site: str, path: str, origin: str) -> int:
        asked.append((path, origin))
        return 200

    monkeypatch.setattr(opsbot, "origin_status", origin)
    monkeypatch.setattr(opsbot.socket, "getaddrinfo", dns_down)
    assert opsbot.site_problem(SITE, "127.0.0.1") is None
    assert asked == [("/healthz/", "127.0.0.1"), ("/uz/", "127.0.0.1")]

    monkeypatch.setattr(opsbot, "origin_status", lambda site, path, origin: 502)
    down = opsbot.site_problem(SITE, "127.0.0.1")
    assert down is not None and down.fix is not None


def test_dns_outage_is_reported_never_repaired(
    monkeypatch: pytest.MonkeyPatch, no_sleep: None
) -> None:
    monkeypatch.setattr(opsbot.socket, "getaddrinfo", dns_down)
    problem = opsbot.dns_problem(SITE)
    assert problem is not None and problem.key == "dns" and problem.fix is None
    assert "ertaaniqla.uz" in problem.title and "registrator" in problem.hint
    monkeypatch.setattr(opsbot.socket, "getaddrinfo", lambda *a, **k: [("addr",)])
    assert problem.healthy() and opsbot.dns_problem(SITE) is None


def test_one_cached_answer_in_three_counts_as_resolving(
    monkeypatch: pytest.MonkeyPatch, no_sleep: None
) -> None:
    answers = iter([OSError(), OSError(), [("addr",)]])

    def flaky(*args: Any, **kwargs: Any) -> Any:
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(opsbot.socket, "getaddrinfo", flaky)
    assert opsbot.resolves("ertaaniqla.uz")


def test_dns_outage_restarts_no_container(monkeypatch: pytest.MonkeyPatch, no_sleep: None) -> None:
    """2026-12-29: the registrar's name servers went dark and the watchdog restarted «web»."""
    healthy = [{"Service": s, "State": "running", "Health": "healthy"} for s in opsbot.SERVICES]
    containers = opsbot.Containers.parse(json.dumps(healthy))
    monkeypatch.setattr(opsbot.Containers, "read", classmethod(lambda cls: containers))
    monkeypatch.setattr(opsbot.socket, "getaddrinfo", dns_down)
    monkeypatch.setattr(opsbot, "origin_status", lambda site, path, origin: 200)
    for check in ("disk_problem", "memory_problem", "backup_problem"):
        monkeypatch.setattr(opsbot, check, lambda: None)
    monkeypatch.setattr(opsbot, "cert_problem", lambda site, origin: None)
    monkeypatch.setattr(opsbot, "shield_problems", lambda: [])
    config = opsbot.Config("t", ["1"], [], SITE, Path("."))
    assert [p.key for p in opsbot.find_problems(config)] == ["dns"]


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


def test_morning_report_sends_the_technical_summary_to_the_client_too(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config = opsbot.Config(
        token="t",
        alert_chats=["1"],
        report_chats=["2", "1"],
        site="https://ertaaniqla.uz",
        state_dir=tmp_path,
    )
    sent: list[tuple[list[str], str]] = []
    fake_shield = type(sys)("opsshield")
    fake_shield.tech_digest = lambda config, at: "DIGEST"  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "opsshield", fake_shield)
    monkeypatch.setattr(opsbot.Config, "load", classmethod(lambda cls: config))
    monkeypatch.setattr(opsbot, "report", lambda config, day: "VISITORS")
    monkeypatch.setattr(
        opsbot, "telegram_send", lambda token, chats, text: sent.append((list(chats), text))
    )

    assert opsbot.main(["opsbot.py", "report"]) == 0
    assert sent[1] == (["1", "2"], "DIGEST")  # developer and client, each once

    sent.clear()
    assert opsbot.main(["opsbot.py", "report", "2026-12-28"]) == 0  # a re-run for one day
    assert [text for _, text in sent] == ["VISITORS"]
