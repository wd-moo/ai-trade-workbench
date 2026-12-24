"""公开网址校验：只允许 http/https 的公网地址，拒绝内网、回环和云 metadata。"""

from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urlparse, urlunparse

BLOCKED_HOSTS = {
    "localhost",
    "localhost.localdomain",
    "metadata",
    "metadata.google.internal",
    "metadata.goog",
    "instance-data",
}
BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home", ".corp")


class UnsafeURL(ValueError):
    """调用方给出的地址不能作为公开网页或外部接口访问。"""


def published_host() -> bool:
    return bool(os.environ.get("CURSOR_APP_ID", "").strip() or os.environ.get("VERCEL", "").strip())


def normalize_public_website(url: str) -> str:
    """导入线索时规范化官网地址。不做 DNS 解析，抓取时再核对解析结果。"""
    return _normalize_http_url(url, resolve=False, allow_loopback=False)


def assert_fetchable_url(url: str) -> str:
    """抓取前确认目标是公网 http/https，并核对 DNS 解析结果。"""
    return _normalize_http_url(url, resolve=True, allow_loopback=False)


def resolve_pinned_target(
    url: str,
    *,
    allow_loopback: bool = False,
    require_https: bool = False,
) -> tuple[str, str, str]:
    """解析并返回 (规范化 URL, 主机名, 已核对的 IP)。后续请求必须连这个 IP。"""
    normalized = _normalize_http_url(url, resolve=False, allow_loopback=allow_loopback)
    parsed = urlparse(normalized)
    if require_https and parsed.scheme != "https":
        raise UnsafeURL("只接受 HTTPS 地址")
    host = (parsed.hostname or "").strip().rstrip(".").lower()
    pinned_ip = _pick_pinned_ip(host, allow_loopback=allow_loopback)
    return normalized, host, pinned_ip


def normalize_llm_base_url(url: str) -> str:
    """保存设置时只做字面校验，真正请求前再核对 DNS。"""
    return _normalize_llm_base_url(url, resolve=False)


def assert_llm_base_url(url: str) -> str:
    """模式 B 的兼容接口地址。本机运行允许回环地址，发布环境只允许公网 HTTPS。"""
    return _normalize_llm_base_url(url, resolve=True)


def _normalize_llm_base_url(url: str, *, resolve: bool) -> str:
    allow_loopback = not published_host()
    normalized = _normalize_http_url(url, resolve=resolve, allow_loopback=allow_loopback)
    parsed = urlparse(normalized)
    if published_host() and parsed.scheme != "https":
        raise UnsafeURL("发布环境的模型接口只接受公网 HTTPS 地址")
    if not allow_loopback and parsed.scheme != "https":
        raise UnsafeURL("模型接口只接受 HTTPS 地址")
    return normalized.rstrip("/")


def assert_optional_http_url(url: str | None) -> str:
    value = (url or "").strip()
    if not value:
        return ""
    return _normalize_http_url(value, resolve=False, allow_loopback=False)


def _normalize_http_url(url: str, *, resolve: bool, allow_loopback: bool) -> str:
    raw = (url or "").strip()
    if not raw:
        raise UnsafeURL("网址不能为空")
    incoming = urlparse(raw)
    if incoming.scheme and incoming.scheme.lower() not in {"http", "https"}:
        raise UnsafeURL("只接受 http 或 https 网址")
    if "://" not in raw:
        raw = "https://" + raw
    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme not in {"http", "https"}:
        raise UnsafeURL("只接受 http 或 https 网址")
    if parsed.username or parsed.password:
        raise UnsafeURL("网址不能包含账号信息")
    host = (parsed.hostname or "").strip().rstrip(".").lower()
    if not host:
        raise UnsafeURL("网址缺少主机名")
    if host in BLOCKED_HOSTS or host.endswith(BLOCKED_SUFFIXES):
        if not (allow_loopback and host in {"localhost", "localhost.localdomain"}):
            raise UnsafeURL("不能访问本机或内网地址")
    if host.isdigit():
        raise UnsafeURL("不能使用数字主机名")
    _check_host_addresses(host, resolve=resolve, allow_loopback=allow_loopback)
    netloc = host
    if parsed.port:
        netloc = f"{host}:{parsed.port}"
    path = parsed.path or ""
    return urlunparse((scheme, netloc, path, "", parsed.query, ""))


def _check_host_addresses(host: str, *, resolve: bool, allow_loopback: bool) -> None:
    literal = _as_ip(host)
    if literal is not None:
        _assert_ip_allowed(literal, allow_loopback=allow_loopback)
        return
    if not resolve:
        return
    _pick_pinned_ip(host, allow_loopback=allow_loopback)


def _pick_pinned_ip(host: str, *, allow_loopback: bool) -> str:
    literal = _as_ip(host)
    if literal is not None:
        _assert_ip_allowed(literal, allow_loopback=allow_loopback)
        return str(literal)
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeURL("无法解析该公网主机名") from exc
    if not infos:
        raise UnsafeURL("无法解析该公网主机名")
    pinned = ""
    for info in infos:
        address = info[4][0]
        ip = _as_ip(address)
        if ip is None:
            raise UnsafeURL("主机名解析结果无效")
        _assert_ip_allowed(ip, allow_loopback=allow_loopback)
        if not pinned:
            pinned = str(ip)
    if not pinned:
        raise UnsafeURL("无法解析该公网主机名")
    return pinned


def _as_ip(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _assert_ip_allowed(ip: ipaddress.IPv4Address | ipaddress.IPv6Address, *, allow_loopback: bool) -> None:
    if allow_loopback and ip.is_loopback:
        return
    if (
        ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    ):
        raise UnsafeURL("不能访问本机、内网或保留地址")
