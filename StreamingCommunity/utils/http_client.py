from __future__ import annotations

import os
from typing import Any, cast

import httpx2
import ua_generator

from StreamingCommunity.tls import httpx_verify

# curl_cffi is a native extension: it is unavailable on Android. The rest of
# the code keeps calling ``create_client_curl``; on hosts without the native
# module we transparently fall back to httpx2.
try:
    if os.environ.get("STREAMINGCOMMUNITY_DISABLE_CURL_CFFI"):
        raise ImportError("curl_cffi disabled by environment")

    from curl_cffi import requests as curl_requests
    from curl_cffi.requests import BrowserTypeLiteral, ProxySpec
    from curl_cffi.requests.exceptions import RequestException as CurlRequestException

    HAS_CURL_CFFI = True
except Exception:  # ImportError or a broken native build
    curl_requests = None  # type: ignore[assignment]
    BrowserTypeLiteral = str  # type: ignore[misc,assignment]
    ProxySpec = dict  # type: ignore[misc,assignment]
    CurlRequestException = httpx2.HTTPError  # type: ignore[misc,assignment]
    HAS_CURL_CFFI = False

# Internal utilities
from StreamingCommunity.utils import config_manager

# Variables
ua = ua_generator.generate(device="desktop", browser=("chrome", "edge"))
CONF_PROXY = config_manager.config.get_dict("REQUESTS", "proxy") or {}
USE_PROXY = bool(config_manager.config.get_bool("REQUESTS", "use_proxy"))


def _get_timeout() -> int:
    try:
        return int(config_manager.config.get_int("REQUESTS", "timeout"))
    except (ValueError, TypeError):
        return 20


def _get_verify() -> bool:
    try:
        return bool(config_manager.config.get_bool("REQUESTS", "verify"))
    except (ValueError, TypeError):
        return True


def _get_proxies() -> ProxySpec | None:
    """Return proxies dict if `USE_PROXY` is true and proxy config is present, else None."""
    if not USE_PROXY:
        return None

    try:
        proxies = (
            CONF_PROXY
            if isinstance(CONF_PROXY, dict)
            else config_manager.config.get_dict("REQUESTS", "proxy")
        )
        if not isinstance(proxies, dict):
            return None

        # Normalize empty strings
        cleaned: dict[str, str] = {}
        for scheme, url in proxies.items():
            if isinstance(url, str) and url.strip():
                cleaned[scheme] = url.strip()

        # Use cast() so Pyright accepts cleaned as a valid ProxySpec
        return cast(ProxySpec, cleaned) if cleaned else None
    except (AttributeError, TypeError):
        return None


def _default_headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    headers = {"User-Agent": get_userAgent()}
    if extra:
        headers.update(extra)
    return headers


def create_client(
    *,
    headers: dict[str, str] | None = None,
    cookies: dict[str, str] | None = None,
    timeout: float | None = None,
    verify: bool | None = None,
    proxies: dict[str, str] | None = None,
    http2: bool = False,
    follow_redirects: bool = True,
) -> httpx2.Client:
    """Factory for a configured httpx2.Client."""
    proxy_val = proxies if proxies is not None else _get_proxies()
    proxy_arg: str | None = None

    if isinstance(proxy_val, dict):
        proxy_arg = proxy_val.get("https") or proxy_val.get("http")
    elif isinstance(proxy_val, str):
        proxy_arg = proxy_val

    verify_value = _get_verify() if verify is None else verify
    return httpx2.Client(
        headers=_default_headers(headers),
        cookies=cookies,
        timeout=timeout if timeout is not None else _get_timeout(),
        verify=httpx_verify(verify_value),
        follow_redirects=follow_redirects,
        http2=http2,
        proxy=proxy_arg,
    )


def create_async_client(
    *,
    headers: dict[str, str] | None = None,
    cookies: dict[str, str] | None = None,
    timeout: float | None = None,
    verify: bool | None = None,
    proxies: dict[str, str] | None = None,
    http2: bool = False,
    follow_redirects: bool = True,
) -> httpx2.AsyncClient:
    """Factory for a configured httpx2.AsyncClient."""
    proxy_val = proxies if proxies is not None else _get_proxies()
    proxy_arg: str | None = None

    if isinstance(proxy_val, dict):
        proxy_arg = proxy_val.get("https") or proxy_val.get("http")
    elif isinstance(proxy_val, str):
        proxy_arg = proxy_val

    verify_value = _get_verify() if verify is None else verify
    return httpx2.AsyncClient(
        headers=_default_headers(headers),
        cookies=cookies,
        timeout=timeout if timeout is not None else _get_timeout(),
        verify=httpx_verify(verify_value),
        follow_redirects=follow_redirects,
        http2=http2,
        proxy=proxy_arg,
    )


def create_client_curl(
    *,
    headers: dict[str, str] | None = None,
    cookies: dict[str, str] | None = None,
    timeout: float | None = None,
    verify: bool | None = None,
    proxies: ProxySpec | None = None,
    impersonate: BrowserTypeLiteral | None = "chrome142",
    allow_redirects: bool = True,
) -> Any:
    """Factory for a configured curl_cffi session.

    Falls back to :class:`httpx2.Client` when curl_cffi is not installed
    (Android builds ship without the native module).
    """
    proxy_value = proxies if proxies is not None else _get_proxies()
    verify_value = _get_verify() if verify is None else verify

    if not HAS_CURL_CFFI:
        proxy_arg: str | None = None
        if isinstance(proxy_value, dict):
            proxy_arg = proxy_value.get("https") or proxy_value.get("http")
        elif isinstance(proxy_value, str):
            proxy_arg = proxy_value

        return httpx2.Client(
            headers=_default_headers(headers),
            cookies=cookies,
            timeout=timeout if timeout is not None else _get_timeout(),
            verify=httpx_verify(verify_value),
            follow_redirects=allow_redirects,
            proxy=proxy_arg,
        )

    session = curl_requests.Session(  # type: ignore[union-attr]
        headers=_default_headers(headers),
        cookies=cookies,
        timeout=timeout if timeout is not None else _get_timeout(),
        verify=verify_value,
        proxies=proxy_value,
        impersonate=impersonate,
        allow_redirects=allow_redirects,
    )
    return session


def get_userAgent() -> str:
    return str(ua_generator.generate().text)


def get_headers() -> dict[str, str]:
    return dict(ua.headers.get())


def get_my_location() -> dict[str, Any]:
    try:
        url = "https://ip-api.com/json/?fields=status,country,countryCode,city,query"
        with create_client(headers=get_headers()) as client:
            response = client.get(url, timeout=4)
        data = response.json()

        if isinstance(data, dict) and data.get("status") == "success":
            return {
                "country": data.get("country"),
                "country_code": data.get("countryCode"),
                "city": data.get("city"),
                "ip": data.get("query"),
            }
        return {"status": "fail", "country_code": "XX"}
    except (httpx2.HTTPError, ValueError, KeyError) as e:
        return {"status": "fail", "country_code": "XX", "error": str(e)}


def check_region_availability(allowed_regions: list[str], site_name: str) -> bool:
    try:
        location = get_my_location()
        if location.get("status") == "fail" or "error" in location:
            return True

        current_country = location.get("country_code")
        if current_country and current_country not in allowed_regions:
            print(
                f"Site: {site_name}, unavailable outside {', '.join(allowed_regions)}."
            )
            return False
    except (AttributeError, TypeError):
        pass

    return True
