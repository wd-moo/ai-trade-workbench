"""免 Key 本机 RPA 浏览器抓取与白名单开源抓取器适配器（google_maps_rpa / google_search_rpa）。

安全与合规约束：
1. 插件化可选运行：未安装 Playwright/Chromium（及未配置 google-maps-scraper）时返回结构化清晰安装提示，绝不崩溃、绝不伪造数据。
2. 严禁绕过反爬/验证码：一旦检测到 CAPTCHA / unusual traffic / Turnstile / 访问拦截页，立即中止并抛出 HumanInterventionRequired，联动 AI 机器人触发红灯人工介入。
3. 开源 CLI 适配器严守路径白名单：禁止 shell=True，固定参数列表传参，校验绝对路径、禁止 /tmp 与系统目录、禁止通用解释器（bash/python/node 等）与路径穿越。
"""

from __future__ import annotations

import importlib.util
import json
import os
import random
import re
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

from ..ai.local_cli import (
    _ENV_KEEP,
    _FORBIDDEN_ROOTS,
    _GENERIC_INTERPRETERS,
    _SHELL_META,
    _is_forbidden_path,
    _safe_existing_path_entries,
    _under,
    local_cli_disabled,
)
from .textutil import normalize_domain

GMAPS_SCRAPER_BIN_NAME = "google-maps-scraper"
PLAYWRIGHT_INSTALL_CMD = "pip install playwright && playwright install chromium"
GMAPS_CLI_INSTALL_HINT = (
    "可选方案：将开源 gosom/google-maps-scraper 编译或下载至 ~/.local/bin/google-maps-scraper（或 ~/go/bin/google-maps-scraper），"
    "并在系统设置中配置 gmaps_scraper_cli_path。"
)

_CAPTCHA_PATTERNS = (
    "google.com/sorry",
    "unusual traffic",
    "our systems have detected unusual traffic",
    "g-recaptcha",
    "recaptcha",
    "hcaptcha",
    "turnstile",
    "verify you are human",
    "detected automated queries",
    "请完成安全验证",
)


class RpaNotInstalledError(ValueError):
    """本机未安装 Playwright 或未配置白名单抓取器时抛出，携带结构化安装引导。"""

    def __init__(self, channel: str, detail_info: dict[str, Any]) -> None:
        self.channel = channel
        self.install_guide = detail_info
        super().__init__(str(detail_info.get("message") or "未安装 RPA 运行环境"))


class HumanInterventionRequired(RuntimeError):
    """抓取遇到验证码或反爬拦截，需转人工处理并点亮机器人红灯。"""

    def __init__(self, *, channel: str, kind: str, title: str, detail: str = "") -> None:
        self.channel = channel
        self.kind = kind
        self.title = title
        self.detail = detail
        super().__init__(f"{title}：{detail}" if detail else title)


def _scraper_trusted_roots() -> list[str]:
    home = Path.home()
    roots = [
        str(home / ".local/bin"),
        str(home / "go/bin"),
        str(home / "bin"),
        "/opt/homebrew/bin",
        "/opt/homebrew",
        "/usr/local/bin",
        "/usr/local",
        "/home/linuxbrew/.linuxbrew/bin",
        "/home/linuxbrew/.linuxbrew",
    ]
    if not local_cli_disabled():
        for d in (os.environ.get("HAIYU_TEST_CLI_TRUSTED_DIRS") or "").split(os.pathsep):
            d = d.strip()
            if d and os.path.isabs(d):
                roots.extend([os.path.normpath(d), os.path.realpath(d)])
    out: list[str] = []
    for r in roots:
        norm = os.path.normpath(r)
        out.append(norm)
        try:
            real = os.path.realpath(norm)
            if not _is_forbidden_path(real):
                out.append(real)
        except OSError:
            pass
    return out


def validate_gmaps_scraper_path(raw_path: Any) -> str:
    """严格校验 google-maps-scraper 可执行文件白名单路径。"""
    msg = "google-maps-scraper 路径无效、非普通可执行文件或不在允许目录白名单内"
    if local_cli_disabled():
        raise ValueError("发布环境已禁用本机抓取器 CLI")
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ValueError(msg)
    text = raw_path.strip()
    if _SHELL_META.search(text) or not os.path.isabs(text) or ".." in Path(text).parts:
        raise ValueError(msg)
    try:
        orig = os.path.normpath(text)
        real = os.path.realpath(orig)
    except (OSError, RuntimeError, ValueError):
        raise ValueError(msg) from None

    orig_name = os.path.basename(orig)
    real_name = os.path.basename(real)
    if orig_name != GMAPS_SCRAPER_BIN_NAME or real_name != GMAPS_SCRAPER_BIN_NAME:
        raise ValueError(msg)
    if _GENERIC_INTERPRETERS.match(orig_name) or _GENERIC_INTERPRETERS.match(real_name):
        raise ValueError(msg)
    if _is_forbidden_path(orig, _FORBIDDEN_ROOTS) or _is_forbidden_path(real, _FORBIDDEN_ROOTS):
        raise ValueError(msg)
    trusted = _scraper_trusted_roots()
    if not any(_under(orig, r) for r in trusted) or not any(_under(real, r) for r in trusted):
        raise ValueError(msg)
    if not (os.path.isfile(real) and os.access(real, os.X_OK)):
        raise ValueError(msg)
    return real


GOSOM_INSTALL_HINT = "请将 gosom 的 google-maps-scraper 可执行文件放到 ~/.local/bin 或 ~/go/bin。"


def _gosom_path_label(cli_path: str) -> str:
    """只返回受信目录标签，避免把完整家目录路径暴露给前端。"""
    if not cli_path:
        return ""
    try:
        parent = os.path.realpath(os.path.dirname(cli_path))
    except OSError:
        parent = os.path.dirname(cli_path)
    home = Path.home()
    labels = (
        (os.path.realpath(str(home / ".local/bin")), "~/.local/bin"),
        (os.path.realpath(str(home / "go/bin")), "~/go/bin"),
        (os.path.realpath(str(home / "bin")), "~/bin"),
        (os.path.realpath("/opt/homebrew/bin"), "/opt/homebrew/bin"),
        (os.path.realpath("/usr/local/bin"), "/usr/local/bin"),
    )
    for root, label in labels:
        if parent == root:
            return label
    return "trusted-bin"


def get_gosom_status() -> dict[str, Any]:
    from ..settings_store import get_public_settings

    configured = str(get_public_settings().get("gmaps_scraper_cli_path") or "").strip()
    cli = _discover_gmaps_scraper_cli(configured)
    return {
        "ready": bool(cli),
        "path_label": _gosom_path_label(cli) if cli else "",
        "install_hint": GOSOM_INSTALL_HINT,
    }


def _discover_gmaps_scraper_cli(configured_path: str = "") -> str:
    if local_cli_disabled():
        return ""
    if configured_path:
        try:
            return validate_gmaps_scraper_path(configured_path)
        except ValueError:
            return ""
    home = Path.home()
    candidates = [
        str(home / ".local/bin" / GMAPS_SCRAPER_BIN_NAME),
        str(home / "go/bin" / GMAPS_SCRAPER_BIN_NAME),
        "/opt/homebrew/bin/" + GMAPS_SCRAPER_BIN_NAME,
        "/usr/local/bin/" + GMAPS_SCRAPER_BIN_NAME,
        str(home / "bin" / GMAPS_SCRAPER_BIN_NAME),
    ]
    for d in (os.environ.get("HAIYU_TEST_CLI_TRUSTED_DIRS") or "").split(os.pathsep):
        if d.strip() and os.path.isabs(d.strip()):
            candidates.insert(0, os.path.join(d.strip(), GMAPS_SCRAPER_BIN_NAME))
    for cand in candidates:
        try:
            return validate_gmaps_scraper_path(cand)
        except ValueError:
            continue
    return ""


def _detect_chrome_binary() -> str:
    candidates = (
        "/usr/bin/google-chrome",
        "/usr/bin/google-chrome-stable",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
    )
    for p in candidates:
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return ""


def _playwright_available() -> bool:
    try:
        return importlib.util.find_spec("playwright") is not None
    except (ImportError, ValueError):
        return False


def detect_rpa_runtime() -> dict[str, Any]:
    from ..settings_store import get_public_settings

    configured_cli = str(get_public_settings().get("gmaps_scraper_cli_path") or "").strip()
    pw_ok = _playwright_available()
    chrome_bin = _detect_chrome_binary()
    gmaps_cli = _discover_gmaps_scraper_cli(configured_cli)
    return {
        "playwright_installed": pw_ok,
        "chrome_binary": chrome_bin,
        "gmaps_scraper_cli": gmaps_cli,
        "google_search_rpa_ready": pw_ok,
        "google_maps_rpa_ready": bool(pw_ok or gmaps_cli),
    }


def build_rpa_install_guide(channel: str) -> dict[str, Any]:
    runtime = detect_rpa_runtime()
    chrome_bin = runtime.get("chrome_binary") or ""
    chrome_note = f"（已检测到本机浏览器：{chrome_bin}）" if chrome_bin else ""
    guide: dict[str, Any] = {
        "code": "rpa_not_installed",
        "channel": channel,
        "message": (
            f"{channel} 免 Key 抓取通道尚未就绪：当前 Python 环境未安装 Playwright{chrome_note}。"
            f"请先在服务端虚拟环境执行：{PLAYWRIGHT_INSTALL_CMD}"
        ),
        "pip_command": PLAYWRIGHT_INSTALL_CMD,
        "chrome_detected": bool(chrome_bin),
        "chrome_binary": chrome_bin,
    }
    if channel == "google_maps_rpa":
        guide["cli_alternative"] = GMAPS_CLI_INSTALL_HINT
    return guide


def get_rpa_status() -> dict[str, Any]:
    """汇总本机无头 RPA 运行时状态与各通道可复制安装指引。默认标记为可选占位且默认禁用。"""
    from ..settings_store import get_public_settings

    rpa_enabled = bool(get_public_settings().get("rpa_channels_enabled", False))
    runtime = detect_rpa_runtime()
    guides = {
        "google_maps_rpa": build_rpa_install_guide("google_maps_rpa"),
        "google_search_rpa": build_rpa_install_guide("google_search_rpa"),
    }
    maps_ready = bool(runtime.get("google_maps_rpa_ready"))
    search_ready = bool(runtime.get("google_search_rpa_ready"))
    overall_status = "placeholder" if not rpa_enabled else ("ready" if (maps_ready or search_ready) else "needs_install")
    return {
        **runtime,
        "status": overall_status,
        "enabled": rpa_enabled,
        "default_enabled": False,
        "placeholder": not rpa_enabled,
        "placeholder_note": "浏览器 RPA 保留可选空入口，默认禁用（暂不默认开启）。",
        "runtime": runtime,
        "runtime_ready": bool(maps_ready or search_ready),
        "headless": True,
        "headless_default": True,
        "headless_note": "Playwright 默认以无头模式（headless=True）后台运行，绝不抢占用户鼠标或键盘。",
        "channels": {
            "google_maps_rpa": {
                "id": "google_maps_rpa",
                "status": "placeholder" if not rpa_enabled else ("ready" if maps_ready else "needs_install"),
                "enabled": rpa_enabled,
                "default_enabled": False,
                "placeholder": not rpa_enabled,
                "ready": maps_ready,
                "runtime_ready": maps_ready,
                "install_guide": guides["google_maps_rpa"],
            },
            "google_search_rpa": {
                "id": "google_search_rpa",
                "status": "placeholder" if not rpa_enabled else ("ready" if search_ready else "needs_install"),
                "enabled": rpa_enabled,
                "default_enabled": False,
                "placeholder": not rpa_enabled,
                "ready": search_ready,
                "runtime_ready": search_ready,
                "install_guide": guides["google_search_rpa"],
            },
        },
        "install_guides": guides,
        "copyable_commands": {
            "playwright": PLAYWRIGHT_INSTALL_CMD,
            "google_maps_rpa": guides["google_maps_rpa"]["pip_command"],
            "google_search_rpa": guides["google_search_rpa"]["pip_command"],
        },
    }


def contains_captcha_or_block(url: str = "", html_or_text: str = "") -> bool:
    blob = f"{url}\n{html_or_text[:20000]}".lower()
    return any(marker in blob for marker in _CAPTCHA_PATTERNS)


def run_gmaps_scraper_cli(
    query: str,
    *,
    cli_path: str,
    limit: int = 10,
    timeout_sec: int = 45,
) -> list[dict[str, Any]]:
    """安全调用白名单 google-maps-scraper 二进制（固定 argv，禁止 shell=True）。"""
    resolved_bin = validate_gmaps_scraper_path(cli_path)
    clean_query = re.sub(r"[\r\n\x00]+", " ", (query or "").strip())[:200]
    if not clean_query:
        return []

    env = {k: os.environ[k] for k in _ENV_KEEP if os.environ.get(k)}
    env["PATH"] = os.pathsep.join(_safe_existing_path_entries(env.get("PATH") or ""))

    with tempfile.TemporaryDirectory(prefix="haiyu-gmaps-cli-") as workdir:
        in_file = os.path.join(workdir, "queries.txt")
        out_file = os.path.join(workdir, "results.json")
        Path(in_file).write_text(clean_query + "\n", encoding="utf-8")
        argv = [
            resolved_bin,
            "-input",
            in_file,
            "-results",
            out_file,
            "-json",
            "-depth",
            "1",
            "-exit-on-inactivity",
            "20s",
        ]
        try:
            proc = subprocess.Popen(
                argv,
                shell=False,
                cwd=workdir,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                start_new_session=True,
            )
        except OSError as exc:
            raise ValueError(f"无法启动 google-maps-scraper：{exc.__class__.__name__}") from exc

        try:
            stdout_b, stderr_b = proc.communicate(timeout=max(5, min(timeout_sec, 120)))
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                pass
            raise ValueError("google-maps-scraper 抓取超时") from None

        combined_log = (stdout_b + b"\n" + stderr_b).decode("utf-8", "replace")
        if contains_captcha_or_block("", combined_log):
            raise HumanInterventionRequired(
                channel="google_maps_rpa",
                kind="captcha",
                title="Google Maps 抓取触发验证码或访问限制",
                detail="google-maps-scraper 检测到验证码/异常流量提示，已暂停自动抓取等待人工确认。",
            )
        if proc.returncode != 0 and not os.path.isfile(out_file):
            raise ValueError(f"google-maps-scraper 退出码异常（{proc.returncode}）")

        raw_output = Path(out_file).read_text(encoding="utf-8", errors="replace") if os.path.isfile(out_file) else combined_log

    try:
        from ..settings_store import record_provider_usage

        record_provider_usage("gosom", 1)
    except Exception:
        pass
    return parse_gmaps_scraper_json_output(raw_output, limit=limit)


def parse_gmaps_scraper_json_output(raw_text: str, limit: int = 10) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    text = (raw_text or "").strip()
    if not text:
        return []
    parsed_entries: list[Any] = []
    if text.startswith("["):
        try:
            data = json.loads(text)
            if isinstance(data, list):
                parsed_entries = data
        except json.JSONDecodeError:
            parsed_entries = []
    if not parsed_entries:
        for line in text.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                parsed_entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue

    for entry in parsed_entries:
        if not isinstance(entry, dict):
            continue
        title = str(entry.get("title") or entry.get("name") or "").strip()
        website = str(entry.get("website") or entry.get("web_site") or entry.get("link") or "").strip()
        phone = str(entry.get("phone") or entry.get("phone_number") or "").strip()
        address = str(entry.get("address") or entry.get("complete_address") or "").strip()
        rating = entry.get("review_rating") if entry.get("review_rating") is not None else entry.get("rating")
        category = str(entry.get("category") or "").strip()
        emails = entry.get("emails")
        email = str(emails[0]).strip() if isinstance(emails, list) and emails else str(entry.get("email") or "").strip()
        domain = normalize_domain(website) if website else ""
        if not title and not domain:
            continue
        records.append(
            {
                "company_name": title or domain,
                "website": f"https://{domain}/" if domain else website,
                "domain": domain,
                "phone": phone,
                "email": email,
                "address": address,
                "rating": rating,
                "acquisition_channel": "google_maps_rpa",
                "source_type": "google_maps_rpa",
                "source_name": "Google Maps Scraper CLI",
                "notes": " · ".join(p for p in (category, address) if p)[:300] or "Google Maps RPA 结果",
            }
        )
        if len(records) >= limit:
            break
    return records


def _polite_sleep(min_sec: float = 0.6, max_sec: float = 1.6) -> None:
    if max_sec > 0:
        time.sleep(random.uniform(max(0.0, min_sec), max(min_sec, max_sec)))


def _playwright_scrape_google_search(
    query: str,
    *,
    limit: int = 8,
    min_delay: float = 0.6,
    max_delay: float = 1.5,
) -> list[dict[str, Any]]:
    from playwright.sync_api import sync_playwright  # type: ignore[import-not-found]

    chrome_bin = _detect_chrome_binary()
    launch_kwargs: dict[str, Any] = {"headless": True}
    if chrome_bin:
        launch_kwargs["executable_path"] = chrome_bin

    url = f"https://www.google.com/search?q={quote_plus(query)}&hl=en&num={max(10, min(limit * 2, 20))}"
    results: list[dict[str, Any]] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(**launch_kwargs)
        try:
            context = browser.new_context(locale="en-US")
            page = context.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=20_000)
            _polite_sleep(min_delay, max_delay)
            cur_url = page.url or ""
            html = page.content() or ""
            if contains_captcha_or_block(cur_url, html):
                raise HumanInterventionRequired(
                    channel="google_search_rpa",
                    kind="captcha",
                    title="Google 搜索触发验证码或异常流量拦截",
                    detail="浏览器检测到 Google 验证码/风控页面，已按合规红线停止自动点击，等待人工介入处理。",
                )
            for _ in range(2):
                page.mouse.wheel(0, 700)
                _polite_sleep(min_delay * 0.5, max_delay * 0.6)
            raw_items = page.evaluate(
                """() => Array.from(document.querySelectorAll('div#search a[href^="http"]')).map(a => ({
                    href: a.href || '',
                    title: (a.querySelector('h3') ? a.querySelector('h3').innerText : a.innerText) || ''
                }))"""
            )
            seen: set[str] = set()
            for item in raw_items or []:
                href = str((item or {}).get("href") or "").strip()
                title = str((item or {}).get("title") or "").strip()
                if not href or not title or "google." in href:
                    continue
                domain = normalize_domain(href)
                if not domain or domain in seen:
                    continue
                seen.add(domain)
                results.append(
                    {
                        "company_name": title[:160],
                        "website": f"https://{domain}/",
                        "domain": domain,
                        "acquisition_channel": "google_search_rpa",
                        "source_type": "public_search",
                        "source_name": "Google Search RPA (Playwright)",
                        "notes": "Google 搜索免 Key RPA 提取",
                    }
                )
                if len(results) >= limit:
                    break
        finally:
            browser.close()
    return results


def _playwright_scrape_google_maps(
    query: str,
    *,
    limit: int = 8,
    min_delay: float = 0.7,
    max_delay: float = 1.6,
) -> list[dict[str, Any]]:
    from playwright.sync_api import sync_playwright  # type: ignore[import-not-found]

    chrome_bin = _detect_chrome_binary()
    launch_kwargs: dict[str, Any] = {"headless": True}
    if chrome_bin:
        launch_kwargs["executable_path"] = chrome_bin

    url = f"https://www.google.com/maps/search/{quote_plus(query)}?hl=en"
    results: list[dict[str, Any]] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(**launch_kwargs)
        try:
            context = browser.new_context(locale="en-US")
            page = context.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=25_000)
            _polite_sleep(min_delay, max_delay)
            cur_url = page.url or ""
            html = page.content() or ""
            if contains_captcha_or_block(cur_url, html):
                raise HumanInterventionRequired(
                    channel="google_maps_rpa",
                    kind="captcha",
                    title="Google Maps 触发验证码或访问限制",
                    detail="浏览器检测到 Google Maps 验证码或拦截页，已停止自动抓取并等待人工介入。",
                )
            for _ in range(3):
                page.mouse.wheel(0, 900)
                _polite_sleep(min_delay * 0.5, max_delay * 0.6)
            cards = page.evaluate(
                """() => Array.from(document.querySelectorAll('[role="article"], .Nv2PK')).map(el => {
                    const titleEl = el.querySelector('.qBF1Pd, [aria-label]');
                    const siteEl = el.querySelector('a[data-value="Website"], a.lcr4fd');
                    const text = el.innerText || '';
                    return {
                        title: titleEl ? (titleEl.innerText || titleEl.getAttribute('aria-label') || '') : '',
                        website: siteEl ? (siteEl.href || '') : '',
                        text
                    };
                })"""
            )
            for card in cards or []:
                title = str((card or {}).get("title") or "").strip()
                website = str((card or {}).get("website") or "").strip()
                raw_text = str((card or {}).get("text") or "")
                if not title:
                    continue
                phone_m = re.search(r"(\+?\d[\d\s().\-]{6,18}\d)", raw_text)
                rating_m = re.search(r"\b([1-5]\.\d)\b", raw_text)
                lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip() and ln.strip() != title]
                address = next((ln for ln in lines if any(ch.isdigit() for ch in ln) and len(ln) > 6), "")
                domain = normalize_domain(website) if website and "google." not in website else ""
                results.append(
                    {
                        "company_name": title[:160],
                        "website": f"https://{domain}/" if domain else "",
                        "domain": domain,
                        "phone": phone_m.group(1).strip() if phone_m else "",
                        "address": address[:240],
                        "rating": float(rating_m.group(1)) if rating_m else None,
                        "acquisition_channel": "google_maps_rpa",
                        "source_type": "google_maps_rpa",
                        "source_name": "Google Maps RPA (Playwright)",
                        "notes": f"Google Maps RPA · {address[:200]}".strip(" ·"),
                    }
                )
                if len(results) >= limit:
                    break
        finally:
            browser.close()
    return results


def search_google_maps_rpa(query: str, *, limit: int = 8) -> list[dict[str, Any]]:
    runtime = detect_rpa_runtime()
    if runtime["gmaps_scraper_cli"]:
        return run_gmaps_scraper_cli(query, cli_path=runtime["gmaps_scraper_cli"], limit=limit)
    if runtime["playwright_installed"]:
        return _playwright_scrape_google_maps(query, limit=limit)
    raise RpaNotInstalledError("google_maps_rpa", build_rpa_install_guide("google_maps_rpa"))


def search_google_search_rpa(query: str, *, limit: int = 8) -> list[dict[str, Any]]:
    runtime = detect_rpa_runtime()
    if runtime["playwright_installed"]:
        return _playwright_scrape_google_search(query, limit=limit)
    raise RpaNotInstalledError("google_search_rpa", build_rpa_install_guide("google_search_rpa"))
