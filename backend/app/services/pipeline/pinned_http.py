"""按已核对的公网 IP 发起请求，避免校验后再做一次独立 DNS 解析。"""

from __future__ import annotations

from urllib.parse import urlparse

import httpx

from .safe_url import UnsafeURL, resolve_pinned_target

MAX_RESPONSE_BYTES = 2_000_000


class _PinnedTransport(httpx.HTTPTransport):
    def __init__(self, hostname: str, pinned_ip: str) -> None:
        super().__init__()
        self._hostname = hostname
        self._pinned_ip = pinned_ip

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        original = request.url
        pinned_url = original.copy_with(host=self._pinned_ip)
        headers = httpx.Headers(request.headers)
        host_header = self._hostname
        if original.port and original.port not in {80, 443}:
            host_header = f"{self._hostname}:{original.port}"
        headers["Host"] = host_header
        pinned = httpx.Request(
            request.method,
            pinned_url,
            headers=headers,
            stream=request.stream,
            extensions={**request.extensions, "sni_hostname": self._hostname},
        )
        return super().handle_request(pinned)


def request_pinned(
    method: str,
    url: str,
    *,
    timeout: float,
    headers: dict[str, str] | None = None,
    json: dict | None = None,
    allow_loopback: bool = False,
    require_https: bool = False,
) -> httpx.Response:
    normalized, hostname, pinned_ip = resolve_pinned_target(
        url,
        allow_loopback=allow_loopback,
        require_https=require_https,
    )
    transport = _PinnedTransport(hostname, pinned_ip)
    with httpx.Client(
        transport=transport,
        follow_redirects=False,
        timeout=timeout,
        headers=headers,
    ) as client:
        response = client.request(method, normalized, json=json)
        content = response.read()
        if len(content) > MAX_RESPONSE_BYTES:
            raise RuntimeError("响应内容过大")
        return response


def redirect_target(current_url: str, location: str | None) -> str:
    if not location:
        raise RuntimeError("重定向缺少目标地址")
    return str(httpx.URL(current_url).join(location))


def hostname_of(url: str) -> str:
    host = (urlparse(url).hostname or "").strip().rstrip(".").lower()
    if not host:
        raise UnsafeURL("网址缺少主机名")
    return host
