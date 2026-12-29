"""AI Provider 抽象：模式 A 网页联动 / 模式 B API 直连 / 模式 C 本机 CLI（兼容历史 local_cli 存值）。"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import Any

from ...logging_setup import get_redacting_filter, redact_text
from ..pipeline.pinned_http import request_pinned
from ..pipeline.safe_url import assert_llm_base_url, published_host
from ..settings_store import get_api_key, get_api_key_for_base_url, get_public_settings

logger = logging.getLogger(__name__)


class LLMProvider(ABC):
    mode: str

    @abstractmethod
    def complete(self, prompt: str) -> str:
        raise NotImplementedError


class WebPasteProvider(LLMProvider):
    """模式 A：不调用外部模型，只准备提示词，等待用户粘贴回填。"""

    mode = "A"

    def complete(self, prompt: str) -> str:
        raise RuntimeError("模式 A 不直接调用模型，请复制提示词到网页 AI 后粘贴 JSON 回填")


class OpenAICompatProvider(LLMProvider):
    """模式 B：OpenAI 兼容 Chat Completions。"""

    mode = "B"

    def __init__(self, base_url: str, model: str, api_key: str, timeout: float = 60.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._api_key = api_key
        self.timeout = timeout
        get_redacting_filter().add_secret(api_key)

    def complete(self, prompt: str) -> str:
        base_url = assert_llm_base_url(self.base_url)
        url = f"{base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "temperature": 0.2,
            "messages": [
                {
                    "role": "system",
                    "content": "You are a careful B2B export assistant. Reply with a single JSON object only.",
                },
                {"role": "user", "content": prompt},
            ],
        }
        logger.info("调用兼容 API：base_url=%s model=%s", self.base_url, self.model)
        try:
            response = request_pinned(
                "POST",
                url,
                timeout=self.timeout,
                headers=headers,
                json=payload,
                allow_loopback=not published_host(),
                require_https=published_host(),
            )
        except Exception as exc:
            logger.error("兼容 API 请求失败：%s", redact_text(str(exc), [self._api_key]))
            raise RuntimeError("兼容 API 请求失败，请检查 Base URL 与网络") from exc

        if response.status_code >= 400:
            logger.error(
                "兼容 API 返回错误 status=%s body=%s",
                response.status_code,
                redact_text(response.text[:500], [self._api_key]),
            )
            raise RuntimeError(f"兼容 API 返回 HTTP {response.status_code}")

        data = response.json()
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError("兼容 API 返回格式无法解析") from exc
        if not content:
            raise RuntimeError("兼容 API 返回空内容")
        return str(content)


class LocalCliPlaceholderProvider(LLMProvider):
    """模式 C：本机官方 CLI 桥接占位，M1 不执行。"""

    mode = "C"

    def __init__(self, cli_name: str | None = None, cli_path: str | None = None) -> None:
        self.cli_name = cli_name or ""
        self.cli_path = cli_path or ""

    def complete(self, prompt: str) -> str:
        raise RuntimeError(
            "模式 C（本机官方 CLI 桥接）已预留接口，M1 尚未启用。请改用模式 A 或模式 B。"
        )


def normalize_mode(mode: str | None) -> str:
    """将 AI 模式编码归一化为统一对外展示位 A / B / C（内部将历史 local_cli 存值映射到 C）。"""
    text = str(mode or "").strip()
    if text.lower() == "local_cli":
        return "C"
    return text.upper()


def normalize_stored_ai_mode(mode: str | None) -> str:
    """规范化持久化存值：保留显式传入的 local_cli 兼容值，禁止破坏旧库存值。"""
    text = str(mode or "").strip()
    if text.lower() == "local_cli":
        return "local_cli"
    return text.upper()


class LocalCliProvider(LLMProvider):
    """模式 C（兼容 local_cli）：调用本机已登录的官方 AI CLI（订阅优先）。"""

    mode = "C"

    def __init__(self, cli_id: str, model: str = "", timeout_sec: int = 60, custom_paths: dict | None = None) -> None:
        self.cli_id = cli_id
        self.model = model
        self.timeout_sec = timeout_sec
        self.custom_paths = custom_paths or {}

    def complete(self, prompt: str) -> str:
        from .local_cli import LocalCliError, run_cli

        try:
            return run_cli(
                self.cli_id,
                prompt + "\n\nReply with a single JSON object only.",
                model=self.model,
                timeout_sec=self.timeout_sec,
                custom_paths=self.custom_paths,
            )
        except LocalCliError as exc:
            raise RuntimeError(f"模式 C（本机 CLI）调用失败：{exc}") from exc


def build_provider(mode: str | None = None) -> LLMProvider:
    settings = get_public_settings()
    selected = normalize_mode(mode or settings.get("ai_mode") or "A")
    if selected == "A":
        return WebPasteProvider()
    if selected == "B":
        base_url = (settings.get("api_base_url") or "").strip()
        model = (settings.get("api_model") or "").strip()
        if not base_url or not model:
            raise RuntimeError("模式 B 需要填写 Base URL 与模型名")
        api_key = get_api_key_for_base_url(base_url)
        if not api_key:
            if get_api_key():
                raise RuntimeError("更换 Base URL 后请重新填写 API Key")
            raise RuntimeError("模式 B 需要先在设置页填写 API Key")
        return OpenAICompatProvider(base_url=assert_llm_base_url(base_url), model=model, api_key=api_key)
    if selected == "C":
        from .local_cli import CLI_IDS, local_cli_disabled

        if local_cli_disabled():
            raise RuntimeError("发布环境已禁用模式 C（本机 CLI / local_cli）")
        legacy_cli = str(settings.get("cli_name") or "").strip()
        cli_id = str(settings.get("local_cli_provider") or "").strip()
        if not cli_id:
            cli_id = legacy_cli if legacy_cli in CLI_IDS else "gemini"
        return LocalCliProvider(
            cli_id=cli_id,
            model=str(settings.get("local_cli_model") or ""),
            timeout_sec=settings.get("local_cli_timeout_sec") or 60,
            custom_paths=settings.get("local_cli_custom_paths") or {},
        )
    raise RuntimeError(f"未知 AI 模式：{selected}")
