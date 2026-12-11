"""Infrastructure views and middleware (M0)."""

from __future__ import annotations

import pytest
from django.test import Client, override_settings

pytestmark = pytest.mark.django_db


def test_healthz_is_plain_ok_and_uncached(client: Client) -> None:
    response = client.get("/healthz/")
    assert response.status_code == 200
    assert response.content == b"ok"
    assert "no-cache" in response["Cache-Control"]


def test_readyz_reports_db_and_cache(client: Client) -> None:
    response = client.get("/readyz/")
    assert response.status_code == 200
    body = response.json()
    assert body == {"status": "ok", "checks": {"db": "ok", "cache": "ok"}}


def test_root_redirects_to_default_language(client: Client) -> None:
    response = client.get("/")
    assert response.status_code == 302
    assert response["Location"] == "/uz/"


def test_root_ignores_the_browser_language(client: Client) -> None:
    """Most devices in Uzbekistan are set to Russian; the site still opens in Uzbek (D-116)."""
    for header in ("ru-RU,ru;q=0.9", "en-US,en;q=0.9", "uz-Cyrl,uz;q=0.9,ru;q=0.8"):
        assert client.get("/", HTTP_ACCEPT_LANGUAGE=header)["Location"] == "/uz/"


def test_root_honours_language_cookie_over_header(client: Client) -> None:
    client.cookies["lang"] = "ru"
    response = client.get("/", HTTP_ACCEPT_LANGUAGE="uz")
    assert response["Location"] == "/ru/"


def test_root_ignores_an_unknown_cookie_value(client: Client) -> None:
    client.cookies["lang"] = "en"
    assert client.get("/", HTTP_ACCEPT_LANGUAGE="ru")["Location"] == "/uz/"


@pytest.mark.django_db
def test_unprefixed_url_goes_to_uzbek_not_the_browser_language(client: Client) -> None:
    response = client.get("/ayollar/", HTTP_ACCEPT_LANGUAGE="ru-RU,ru;q=0.9")
    assert response.status_code == 302
    assert response["Location"] == "/uz/ayollar/"
    client.cookies["lang"] = "ru"
    assert client.get("/ayollar/", HTTP_ACCEPT_LANGUAGE="uz")["Location"] == "/ru/ayollar/"


def test_root_ignores_unsupported_language(client: Client) -> None:
    response = client.get("/", HTTP_ACCEPT_LANGUAGE="de")
    assert response["Location"] == "/uz/"


def test_robots_txt_hides_cms_and_lists_sitemap(client: Client) -> None:
    response = client.get("/robots.txt")
    assert response.status_code == 200
    text = response.content.decode()
    assert "Disallow: /cms/" in text
    assert "Sitemap: http://testserver/sitemap.xml" in text


def test_noindex_host_blocks_crawlers(client: Client, settings) -> None:
    """EA-14: a demo host sends X-Robots-Tag on every response and disallows everything."""
    assert "X-Robots-Tag" not in client.get("/healthz/")
    settings.ROBOTS_NOINDEX = True
    assert client.get("/healthz/")["X-Robots-Tag"] == "noindex, nofollow"
    assert client.get("/robots.txt").content.decode() == "User-agent: *\nDisallow: /\n"


def test_sitemap_index_lists_languages(client: Client) -> None:
    response = client.get("/sitemap.xml")
    assert response.status_code == 200
    text = response.content.decode()
    assert "/uz/sitemap.xml" in text
    assert "/oz/sitemap.xml" in text  # Uzbek Cyrillic (D-049)
    assert "/ru/sitemap.xml" in text


def test_language_sitemap_renders(client: Client) -> None:
    assert client.get("/uz/sitemap.xml").status_code == 200
    assert client.get("/ru/sitemap.xml").status_code == 200


def test_request_id_generated_and_echoed(client: Client) -> None:
    response = client.get("/healthz/")
    assert len(response["X-Request-ID"]) == 32


def test_request_id_from_proxy_is_kept_when_safe(client: Client) -> None:
    response = client.get("/healthz/", HTTP_X_REQUEST_ID="abc-123-def-456")
    assert response["X-Request-ID"] == "abc-123-def-456"


def test_request_id_from_proxy_is_replaced_when_unsafe(client: Client) -> None:
    response = client.get("/healthz/", HTTP_X_REQUEST_ID="<script>")
    assert response["X-Request-ID"] != "<script>"


def test_permissions_policy_header_present(client: Client) -> None:
    response = client.get("/healthz/")
    assert "camera=()" in response["Permissions-Policy"]


def test_metrics_disabled_without_credentials_setting(client: Client) -> None:
    assert client.get("/metrics").status_code == 403


@override_settings(METRICS_BASIC_AUTH="prom:secret")
def test_metrics_requires_basic_auth(client: Client) -> None:
    assert client.get("/metrics").status_code == 401
    import base64

    token = base64.b64encode(b"prom:secret").decode()
    response = client.get("/metrics", HTTP_AUTHORIZATION=f"Basic {token}")
    assert response.status_code == 200
    assert b"django_http_requests" in response.content or b"python_info" in response.content


def test_cms_admin_login_page_available(client: Client) -> None:
    response = client.get("/cms/login/")
    assert response.status_code == 200


def test_old_admin_url_is_not_used(client: Client) -> None:
    # LocaleMiddleware may first redirect to /uz/admin/; the final answer must be 404
    assert client.get("/admin/", follow=True).status_code == 404
    assert client.get("/uz/admin/").status_code == 404


def test_csp_header_is_nonce_based(client: Client) -> None:
    # any page rendered through base.html requests a nonce; the 404 page is always available
    response = client.get("/uz/no-such-page/")
    assert response.status_code == 404
    csp = response.get("Content-Security-Policy", "")
    assert "'nonce-" in csp
    assert "frame-ancestors 'none'" in csp


def test_404_page_uses_the_design_error_layout(client: Client) -> None:
    html = client.get("/ru/no-such-page/").content.decode()
    assert 'class="container error-page"' in html
    assert html.count("<h1") == 1
    assert 'href="/ru/"' in html  # back to the home page in the visitor's language


@pytest.mark.django_db
def test_404_offers_search_and_where_to_go(seeded, client: Client) -> None:
    """EA-34: the 404 page gives a way forward in the visitor's language."""
    response = client.get("/ru/net-takoy-stranitsy/")
    assert response.status_code == 404
    html = response.content.decode()
    assert 'action="/ru/poisk/"' in html
    assert 'href="/ru/zhenskiy/kuda-obratitsya/"' in html


def test_django_admin_can_be_switched_off(client: Client) -> None:
    """EA-24: DJANGO_ADMIN_ENABLED=false → /django-admin/ is gone; title is translated."""
    import importlib

    from django.urls import Resolver404, clear_url_caches, resolve

    import config.urls

    assert "Erta aniqla" in client.get("/django-admin/login/").content.decode()
    try:
        with override_settings(DJANGO_ADMIN_ENABLED=False):
            importlib.reload(config.urls)
            clear_url_caches()
            try:
                match = resolve("/django-admin/login/", urlconf=config.urls)
            except Resolver404:
                match = None
            # a Wagtail catch-all may still match the path; it must not be the admin
            assert match is None or match.namespace != "admin"
    finally:
        importlib.reload(config.urls)
        clear_url_caches()


def test_password_reset_needs_a_real_mail_backend() -> None:
    """No «Forgotten password?» while mail only goes to the console (prod without SMTP)."""
    import importlib
    import os

    from config.settings import base

    old = os.environ.get("EMAIL_URL")
    try:
        os.environ["EMAIL_URL"] = "consolemail://"
        assert importlib.reload(base).WAGTAIL_PASSWORD_RESET_ENABLED is False
        os.environ["EMAIL_URL"] = "smtp://mail.example.uz:587"
        assert importlib.reload(base).WAGTAIL_PASSWORD_RESET_ENABLED is True
    finally:
        if old is None:
            os.environ.pop("EMAIL_URL", None)
        else:
            os.environ["EMAIL_URL"] = old
        importlib.reload(base)


def test_visit_signal_answers_204_without_a_redirect(client: Client) -> None:
    """static/src/visit.js (D-118); in production nginx answers it before Django."""
    assert client.post("/v/?p=/uz/").status_code == 204
    assert client.get("/v/?p=/uz/").status_code == 204
    assert client.put("/v/").status_code == 405
