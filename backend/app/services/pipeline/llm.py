"""可选的 OpenAI 兼容调用。失败时由调用方回退到确定性引擎。"""

from __future__ import annotations

import json
from typing import Any

from ..ai.json_extract import extract_json
from ..ai.providers import build_provider, normalize_mode
from ..settings_store import get_api_key_for_base_url, get_public_settings


def _selected_cli_id(settings: dict[str, Any]) -> str:
    from ..ai.local_cli import CLI_IDS

    cli_id = str(settings.get("local_cli_provider") or "").strip()
    if cli_id:
        return cli_id
    legacy_cli = str(settings.get("cli_name") or "").strip()
    return legacy_cli if legacy_cli in CLI_IDS else "gemini"


def _mode_c_cli_runnable(settings: dict[str, Any]) -> bool:
    from ..ai.local_cli import discover_local_clis, local_cli_disabled

    if local_cli_disabled():
        return False
    cli_id = _selected_cli_id(settings)
    custom_paths = settings.get("local_cli_custom_paths") or {}
    items = {item["id"]: item for item in discover_local_clis(custom_paths=custom_paths, hydrate=False)}
    return bool((items.get(cli_id) or {}).get("runnable"))


def llm_available() -> bool:
    settings = get_public_settings()
    mode = normalize_mode(settings.get("ai_mode") or "A")
    if mode == "A":
        return False
    if mode == "B":
        base_url = str(settings.get("api_base_url") or "")
        return bool(get_api_key_for_base_url(base_url))
    if mode == "C":
        return _mode_c_cli_runnable(settings)
    return False


def complete_json(prompt: str) -> dict[str, Any]:
    provider = build_provider()
    raw = provider.complete(prompt)
    parsed = extract_json(raw)
    if not isinstance(parsed, dict):
        raise ValueError("模型未返回 JSON 对象")
    return parsed


def research_prompt(lead: dict[str, Any], profile: dict[str, Any], page: dict[str, Any]) -> str:
    return (
        "根据买家官网公开正文做背调与 0-100 打分。只使用给定文本，不要编造邮箱或电话。"
        "不要写入未核实的认证、报价或合同承诺。\n"
        f"产品档案：{json.dumps({'name': profile.get('name'), 'product_lines': profile.get('product_lines'), 'buyer_types': profile.get('buyer_types')}, ensure_ascii=False)}\n"
        f"买家：{json.dumps({'company_name': lead.get('company_name'), 'website': lead.get('website'), 'country': lead.get('country')}, ensure_ascii=False)}\n"
        f"官网标题：{page.get('title')}\n官网摘要：{page.get('excerpt')}\n"
        "返回 JSON：summary, main_business, sells_similar_products, score, tier, match_reason, facts, hook。"
        "tier 只能是 A/B/C/excluded。facts 与 hook 必须带来源 URL。"
    )


def review_prompt(lead: dict[str, Any], draft: dict[str, Any], research: dict[str, Any]) -> str:
    return (
        "独立初审这封开发信草稿。检查事实是否能在背调来源核对，是否出现待确认参数、非目标买家、报价交期合同退款承诺。"
        "不要改写草稿。\n"
        f"买家：{json.dumps({'company_name': lead.get('company_name'), 'website': lead.get('website'), 'tier': lead.get('tier')}, ensure_ascii=False)}\n"
        f"背调：{json.dumps(research, ensure_ascii=False)}\n"
        f"草稿：{json.dumps({'subject': draft.get('subject'), 'body_en': draft.get('body_en')}, ensure_ascii=False)}\n"
        "返回 JSON：decision, flags, summary。decision 只能是 pass/flag/block。"
    )


def outreach_prompt(lead: dict[str, Any], profile: dict[str, Any], research: dict[str, Any]) -> str:
    from .profile_terms import SIGNATURE_PLACEHOLDER, signature_lines

    buyer_bits = [str(lead.get("company_name") or "").strip(), str(lead.get("website") or "").strip()]
    buyer = " ".join(bit for bit in buyer_bits if bit) or "未命名买家"
    signature = " / ".join(signature_lines(profile)) or SIGNATURE_PLACEHOLDER
    product_lines = profile.get("product_lines") or []
    product_fallback = str(profile.get("name") or "").strip()
    return (
        "写一封不超过 80 词的英文首触开发信，并给出第 3/7/14 天跟进草稿。"
        "禁止写入当前档案待确认冲突信息、未核实认证、报价、交期承诺或合同条款。"
        "署名使用档案 sender_signature、公司名与官网域名；都未配置时用 "
        f"{SIGNATURE_PLACEHOLDER}。不要编造买家事实。\n"
        f"买家：{buyer}\n"
        f"背调：{json.dumps(research, ensure_ascii=False)}\n"
        f"产品：{json.dumps(product_lines or ([product_fallback] if product_fallback else []), ensure_ascii=False)}\n"
        f"署名：{signature}\n"
        f"可用卖点：OEM/ODM 与公开产品线。档案名：{profile.get('name') or product_fallback or '未命名品类'}\n"
        "返回 JSON：subject, body_en, body_zh, hook_text, hook_source_url, follow_ups。"
    )
