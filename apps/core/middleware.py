"""Request-scoped helpers: client IP behind proxies, request id propagation and
Permissions-Policy header."""

from __future__ import annotations

import contextlib
import contextvars
import ipaddress
import re
import uuid
from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, HttpResponse, HttpResponseBase
from django.middleware.locale import LocaleMiddleware
from django.utils import translation

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

REQUEST_ID_HEADER = "X-Request-ID"
_SAFE_ID = re.compile(r"^[A-Za-z0-9\-]{8,64}$")


class ClientIPMiddleware:
    """Replace REMOTE_ADDR (the proxy's address) with the client address from X-Forwarded-For.

    Only the entry appended by the last trusted proxy is used (`TRUSTED_PROXY_COUNT` from the
    right), so a client cannot spoof its IP by sending its own header. Requests without the
    header (Docker healthcheck, Prometheus) keep REMOTE_ADDR."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        count = getattr(settings, "TRUSTED_PROXY_COUNT", 0)
        if count > 0:
            hops = [h.strip() for h in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")]
            hops = [h for h in hops if h]
            if len(hops) >= count:
                candidate = hops[-count]
                with contextlib.suppress(ValueError):
                    request.META["REMOTE_ADDR"] = str(ipaddress.ip_address(candidate))
        return self.get_response(request)


class RequestIDMiddleware:
    """Attach a request id (from nginx `X-Request-ID` or generated) to the request, the log
    context and the response. No PII involved."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        incoming = request.headers.get(REQUEST_ID_HEADER, "")
        request_id = incoming if _SAFE_ID.fullmatch(incoming) else uuid.uuid4().hex
        request.request_id = request_id  # type: ignore[attr-defined]
        token = request_id_var.set(request_id)
        try:
            response = self.get_response(request)
        finally:
            request_id_var.reset(token)
        response[REQUEST_ID_HEADER] = request_id
        policy = getattr(settings, "PERMISSIONS_POLICY", "")
        if policy and "Permissions-Policy" not in response:
            response["Permissions-Policy"] = policy
        if getattr(settings, "ROBOTS_NOINDEX", False):  # demo / staging hosts (EA-14)
            response["X-Robots-Tag"] = "noindex, nofollow"
        return response


# --- Uzbek Cyrillic site version (/oz/, DECISIONS D-049) ----------------------------------------

CYRILLIC_LANGUAGE_TAG = "uz-Cyrl"
_TAG_TOKEN_RE = re.compile(
    r"(<script\b[^>]*>.*?</script\s*>|<style\b.*?</style\s*>|<!--.*?-->|<[^>]+>)",
    re.IGNORECASE | re.DOTALL,
)
_URL_ATTR_RE = re.compile(
    r"""(\s(?:href|action|formaction|hx-get|hx-post|hx-push-url|data-url|content)=["'])"""
    r"""((?:https?:)?(?://[^/"'\s]+)?)/uz(/|["'?#])""",
    re.IGNORECASE,
)
_ABSOLUTE_URL_RE = re.compile(r"(https?://[^/\"'\s]+)/uz/")
_HTML_LANG_RE = re.compile(r"""(<html\b[^>]*\slang=["'])uz(["'])""", re.IGNORECASE)


def cyrillic_prefix() -> str:
    return "/" + str(getattr(settings, "UZ_CYRILLIC_PREFIX", "oz")).strip("/") + "/"


def is_cyrillic_request(request: HttpRequest | None) -> bool:
    return getattr(request, "uz_script", "") == "cyrl"


def latin_to_cyrillic_path(path: str) -> str:
    """`/uz/…` → `/oz/…` (other paths unchanged)."""
    if path == "/uz" or path.startswith("/uz/"):
        return cyrillic_prefix() + path[4:]
    return path


def _rewrite_urls(html: str) -> str:
    """Point internal `/uz/` links at `/oz/` — except tags marked `data-script-keep` (the Latin
    entries of the language switcher and hreflang)."""
    prefix = cyrillic_prefix()

    def tag(token: str) -> str:
        if token.startswith("<!--") or "data-script-keep" in token[:400]:
            return token
        if token[:7].lower() == "<script":
            if "json" not in token[:120].lower():
                return token
            return _ABSOLUTE_URL_RE.sub(lambda m: m.group(1) + prefix, token)
        token = _URL_ATTR_RE.sub(
            lambda m: f"{m.group(1)}{m.group(2)}{prefix[:-1]}{m.group(3)}", token
        )
        return token.replace("%2Fuz%2F", "%2F" + prefix.strip("/") + "%2F")

    return "".join(
        tag(part) if part.startswith("<") else part for part in _TAG_TOKEN_RE.split(html) if part
    )


def cyrillic_html(html: str) -> str:
    from apps.core.uzcyrl import transliterate_html

    converted = _rewrite_urls(transliterate_html(html))
    return _HTML_LANG_RE.sub(rf"\g<1>{CYRILLIC_LANGUAGE_TAG}\g<2>", converted, count=1)


class UzCyrillicMiddleware:
    """Serve the Uzbek (Latin) tree in Cyrillic under `/oz/` (client answer D-047, D-049).

    The request is rewritten to `/uz/…` before routing, so Wagtail, i18n and the page cache work
    unchanged; the response is transliterated on the way out (text only, see `apps.core.uzcyrl`),
    links are moved to `/oz/`, `lang` becomes `uz-Cyrl`. Converted HTML is cached by the hash of
    the Latin HTML (with the CSP nonce masked), so cached pages cost one hash per request.
    Place after WhiteNoise and before LocaleMiddleware / PageCacheMiddleware.
    """

    NONCE_MASK = "__csp_nonce__"

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        prefix = cyrillic_prefix()
        path = request.path_info
        if not getattr(settings, "UZ_CYRILLIC_ENABLED", True) or not (
            path.startswith(prefix) or path == prefix[:-1]
        ):
            return self.get_response(request)
        if path == prefix[:-1]:
            from django.http import HttpResponsePermanentRedirect

            query = request.META.get("QUERY_STRING", "")
            return HttpResponsePermanentRedirect(prefix + (f"?{query}" if query else ""))
        latin = "/uz/" + path[len(prefix) :]
        request.path_info = latin
        request.path = request.META.get("SCRIPT_NAME", "").rstrip("/") + latin
        request.META["PATH_INFO"] = latin
        request.uz_script = "cyrl"  # type: ignore[attr-defined]
        response = self.get_response(request)
        return self.convert_response(request, response)

    def convert_response(self, request: HttpRequest, response: HttpResponse) -> HttpResponse:
        location = response.get("Location", "")
        if location:
            response["Location"] = _ABSOLUTE_URL_RE.sub(
                lambda m: m.group(1) + cyrillic_prefix(), latin_to_cyrillic_path(location)
            )
        if response.has_header("Content-Language"):
            response["Content-Language"] = CYRILLIC_LANGUAGE_TAG
        if response.streaming or not response.content:
            return response
        content_type = response.get("Content-Type", "")
        if content_type.startswith("text/html"):
            body = self._convert_html(request, response.content.decode(response.charset or "utf-8"))
        elif "xml" in content_type:  # per-language sitemap
            body = _ABSOLUTE_URL_RE.sub(
                lambda m: m.group(1) + cyrillic_prefix(), response.content.decode("utf-8")
            )
        else:
            return response
        response.content = body.encode(response.charset or "utf-8")
        if response.has_header("Content-Length"):
            response["Content-Length"] = str(len(response.content))
        return response

    def _convert_html(self, request: HttpRequest, html: str) -> str:
        return _cached_html(request, html, "uzcyrl", cyrillic_html)


NONCE_MASK = "__csp_nonce__"


def _cached_html(
    request: HttpRequest, html: str, namespace: str, convert: Callable[[str], str]
) -> str:
    """`convert(html)`, cached by the hash of the input with the per-request CSP nonce masked,
    so a cached page costs one hash per request."""
    import hashlib

    from django.core.cache import cache

    nonce = str(getattr(request, "csp_nonce", "") or "")
    masked = html.replace(nonce, NONCE_MASK) if nonce else html
    key = f"{namespace}:" + hashlib.sha256(masked.encode()).hexdigest()
    converted: str | None = cache.get(key)
    if converted is None:
        converted = convert(masked)
        cache.set(key, converted, 60 * 60)
    return converted.replace(NONCE_MASK, nonce) if nonce else converted


# --- Uzbek Latin in the 2027 alphabet (Law OʻRQ-1184, DECISIONS D-115) ---------------------------


class UzLatin2027Middleware:
    """Show `/uz/` pages in the 2027 Latin alphabet (oʻ → ö, gʻ → ğ, sh → ş, ch → ç).

    Content stays stored in the 1995 spelling; the visible text of the HTML response is
    converted on the way out (`apps.core.uzlatin2027`), cached like the Cyrillic version.
    Switch: `UZ_LATIN_2027` = on / off / auto (auto = from 22.04.2027, the day the law is in
    force). `/oz/` (Cyrillic) and `/ru/` are not touched. Place just before UzCyrillicMiddleware.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        from apps.core.uzlatin2027 import is_enabled

        path = request.path_info
        if not (path == "/uz" or path.startswith("/uz/")) or not is_enabled():
            return self.get_response(request)
        response = self.get_response(request)
        if (
            is_cyrillic_request(request)
            or response.streaming
            or not response.content
            or not response.get("Content-Type", "").startswith("text/html")
        ):
            return response
        from apps.core.uzlatin2027 import convert_html

        charset = response.charset or "utf-8"
        html = _cached_html(request, response.content.decode(charset), "uz2027", convert_html)
        response.content = html.encode(charset)
        if response.has_header("Content-Length"):
            response["Content-Length"] = str(len(response.content))
        return response


# --- Uzbek Latin first, whatever the browser's language (D-116) ------------------------------


def chosen_language(request: HttpRequest) -> str:
    """The language a visitor picked in the switcher (the `lang` cookie), else Uzbek Latin.

    The browser's Accept-Language is ignored on purpose: most devices in Uzbekistan are set to
    Russian, and the client wants the site to open in Uzbek (Latin)."""
    lang = request.COOKIES.get(settings.LANGUAGE_COOKIE_NAME, "")
    supported = {code for code, _ in settings.LANGUAGES}
    return lang if lang in supported else settings.LANGUAGE_CODE


class DefaultLanguageLocaleMiddleware(LocaleMiddleware):
    """Django's LocaleMiddleware, but a URL without a language prefix (`/ayollar/`) is sent to
    the visitor's chosen language or `/uz/` — not to the browser's language (D-116). Pages
    that are not language-prefixed (the CMS admin) keep Django's behaviour."""

    def process_response(
        self, request: HttpRequest, response: HttpResponseBase
    ) -> HttpResponseBase:
        if response.status_code == 404 and not translation.get_language_from_path(
            request.path_info
        ):
            translation.activate(chosen_language(request))
        return super().process_response(request, response)
