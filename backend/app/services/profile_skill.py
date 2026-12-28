"""AI 客户画像梳理多轮对话引导 Skill 服务。

支持：
- 多轮会话持久化（profile_chat_sessions 表：session_id / messages / draft_profile）
- 5 步结构化外贸客户画像引导：
  1) product_lines（核心产品）
  2) selling_points（核心卖点、认证、MOQ/交期）
  3) target_markets（目标国家/地区）
  4) buyer_types（目标买家类型）
  5) keywords（英文搜索关键词与排除规则）
- 兼容现有 AI 模式（local_cli / OpenAI 兼容 API 模式 B / 零 Key 离线规则引导兜底），离线无 Key 亦可完整走通并产出可直接保存的 draft_profile。
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from typing import Any

from ..db import dumps, get_conn, loads, row_to_dict
from ..timeutil import now_iso
from .ai.providers import build_provider, normalize_mode
from .profiles import empty_profile_payload, format_auto_profile_name, get_profile
from .settings_store import get_public_settings

logger = logging.getLogger(__name__)

SKILL_STEPS: tuple[tuple[str, str, str], ...] = (
    (
        "product_lines",
        "核心产品",
        "请问贵司主打出口的核心产品是什么？（例如：泳池设备、不锈钢保温杯、户外太阳能灯）",
    ),
    (
        "selling_points",
        "核心卖点与认证",
        "产品有哪些核心卖点、认证资质或起订量/交期优势？（例如：支持 OEM/ODM 贴牌、有 CE/FDA/EN71 认证、MOQ 300 件、25 天交货）",
    ),
    (
        "target_markets",
        "目标国家/地区",
        "计划重点开发哪些海外目标国家或地区？（例如：美国、德国、英国、澳大利亚、中东）",
    ),
    (
        "buyer_types",
        "目标买家类型",
        "希望寻找哪类海外买家角色？（例如：进口商 Importer、批发分销商 Distributor、连锁零售商 Retailer、品牌贴牌商、工程承包商）",
    ),
    (
        "keywords",
        "搜索关键词与排除词",
        "我已根据您的产品和买家角色预生成了英文搜索词。是否需要补充特定英文关键词，或补充需要排除的对象（如同行工厂、货代、C 端散客）？回复「确认」即可完成画像草案。",
    ),
)

_CN_EN_PRODUCT_HINTS: tuple[tuple[str, str], ...] = (
    ("充气泳池", "Inflatable swimming pool"),
    ("泳池设备", "Swimming pool equipment"),
    ("泳池", "Swimming pool supply"),
    ("浮排", "Inflatable pool float"),
    ("水上玩具", "Inflatable water toy"),
    ("保温杯", "Insulated stainless steel tumbler"),
    ("水杯", "Water bottle"),
    ("户外家具", "Outdoor patio furniture"),
    ("太阳能灯", "Solar LED light"),
    ("灯具", "LED lighting"),
    ("宠物用品", "Pet supplies"),
    ("宠物", "Pet products"),
    ("包装", "Custom packaging"),
    ("五金", "Hardware tools"),
    ("阀门", "Industrial valve"),
    ("医疗器械", "Medical consumables"),
    ("小家电", "Small home appliances"),
    ("箱包", "Bags and luggage"),
    ("服装", "Apparel"),
    ("汽配", "Auto parts"),
)

_CERT_TOKENS = (
    "ISO9001",
    "ISO14001",
    "ISO13485",
    "BSCI",
    "SEDEX",
    "CE",
    "FCC",
    "ROHS",
    "FDA",
    "LFGB",
    "UL",
    "ETL",
    "CSA",
    "EN71",
    "ASTM",
    "CPC",
    "REACH",
    "TUV",
    "TÜV",
    "SGS",
    "BRC",
    "GMP",
)

_MARKET_LEXICON: tuple[tuple[tuple[str, ...], str, str], ...] = (
    (("美国", "北美", "united states", "usa", "u.s."), "United States", "美国"),
    (("加拿大", "canada"), "Canada", "加拿大"),
    (("德国", "germany", "deutschland"), "Germany", "德国"),
    (("英国", "united kingdom", "uk", "britain"), "United Kingdom", "英国"),
    (("法国", "france"), "France", "法国"),
    (("意大利", "italy"), "Italy", "意大利"),
    (("西班牙", "spain"), "Spain", "西班牙"),
    (("荷兰", "netherlands"), "Netherlands", "荷兰"),
    (("欧洲", "欧盟", "europe", "eu"), "Europe", "欧洲"),
    (("澳大利亚", "澳洲", "australia"), "Australia", "澳洲"),
    (("新西兰", "new zealand"), "New Zealand", "新西兰"),
    (("日本", "japan"), "Japan", "日本"),
    (("韩国", "south korea", "korea"), "South Korea", "韩国"),
    (("阿联酋", "迪拜", "中东", "uae", "dubai", "middle east"), "United Arab Emirates", "阿联酋"),
    (("沙特", "saudi"), "Saudi Arabia", "沙特"),
    (("墨西哥", "mexico"), "Mexico", "墨西哥"),
    (("巴西", "南美", "brazil", "south america"), "Brazil", "巴西"),
    (("东南亚", "southeast asia"), "Southeast Asia", "东南亚"),
    (("南非", "south africa"), "South Africa", "南非"),
)

_BUYER_TYPE_LEXICON: tuple[tuple[tuple[str, ...], str], ...] = (
    (("进口商", "importer", "importers"), "Importer"),
    (("批发", "分销", "经销商", "代理商", "wholesaler", "distributor", "dealer"), "Wholesale Distributor"),
    (("连锁", "商超", "超市", "零售商", "retailer", "retail chain", "supermarket"), "Retail Chain / Retailer"),
    (("品牌商", "贴牌", "自有品牌", "brand owner", "private label"), "Brand Owner / Private Label"),
    (("工程", "承包商", "安装商", "项目商", "contractor", "installer"), "Contractor / Project Buyer"),
    (("电商", "独立站", "e-commerce", "online store"), "E-commerce Brand Buyer"),
)

_EXCLUSION_LEXICON: tuple[tuple[tuple[str, ...], str, str], ...] = (
    (("同行", "工厂", "厂家", "制造商", "生产商", "factory", "manufacturer"), "peer_factory", "manufacturer"),
    (("货代", "物流", "报关", "freight", "forwarder", "logistics"), "freight_forwarder", "freight forwarder"),
    (("散客", "个人", "c端", "亚马逊卖家", "消费者"), "b2c_retail_only", "retail consumer"),
)


def _load_or_init_session(
    session_id: str | None,
    *,
    profile_id: int | None = None,
    current_profile: dict[str, Any] | None = None,
    workspace_id: str = "default",
) -> tuple[str, list[dict[str, str]], dict[str, Any]]:
    sid = (session_id or "").strip() or uuid.uuid4().hex[:16]
    messages: list[dict[str, str]] = []
    draft = empty_profile_payload()
    draft["exclusion_rules"] = {
        "types": ["peer_factory", "freight_forwarder"],
        "keywords": ["manufacturer", "factory", "freight forwarder"],
        "self_names": [],
    }

    if profile_id:
        existing = get_profile(int(profile_id))
        if existing:
            for k in draft:
                if k in existing and existing[k] is not None:
                    draft[k] = existing[k]

    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM profile_chat_sessions WHERE session_id = ? AND workspace_id = ?",
            (sid, workspace_id),
        ).fetchone()
    if row is not None:
        record = row_to_dict(row) or {}
        messages = [m for m in loads(record.get("messages_json"), []) if isinstance(m, dict)]
        saved_draft = loads(record.get("draft_profile_json"), {})
        if isinstance(saved_draft, dict):
            for k, v in saved_draft.items():
                if v not in (None, "", [], {}):
                    draft[k] = v

    if isinstance(current_profile, dict):
        for k, v in current_profile.items():
            if k in draft and v not in (None, "", [], {}):
                draft[k] = v

    return sid, messages, draft


def _save_session(
    session_id: str,
    messages: list[dict[str, str]],
    draft: dict[str, Any],
    *,
    profile_id: int | None = None,
    workspace_id: str = "default",
) -> None:
    stamp = now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO profile_chat_sessions (
                session_id, workspace_id, profile_id, messages_json, draft_profile_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id) DO UPDATE SET
                profile_id = COALESCE(excluded.profile_id, profile_chat_sessions.profile_id),
                messages_json = excluded.messages_json,
                draft_profile_json = excluded.draft_profile_json,
                updated_at = excluded.updated_at
            """,
            (
                session_id,
                workspace_id,
                profile_id,
                dumps(messages[-40:]),
                dumps(draft),
                stamp,
            ),
        )


def _step_satisfied(draft: dict[str, Any], step_key: str) -> bool:
    if step_key == "product_lines":
        return bool(draft.get("product_lines"))
    if step_key == "selling_points":
        return bool(draft.get("selling_points") or draft.get("certifications") or draft.get("moq") or draft.get("lead_time"))
    if step_key == "target_markets":
        return bool(draft.get("target_markets"))
    if step_key == "buyer_types":
        return bool(draft.get("buyer_types"))
    if step_key == "keywords":
        extra = draft.get("extra") if isinstance(draft.get("extra"), dict) else {}
        has_kw = any(bool(v) for v in (draft.get("keywords") or {}).values())
        return bool(has_kw and extra.get("keywords_confirmed"))
    return False


def _evaluate_progress(draft: dict[str, Any]) -> tuple[list[str], list[str], str, str, int]:
    completed: list[str] = []
    missing: list[str] = []
    next_step = "ready"
    next_question = "客户画像核心要素已全部齐备，您可以一键回填并保存为客户画像，直接启动多源找客。"
    for key, _title, question in SKILL_STEPS:
        if _step_satisfied(draft, key):
            completed.append(key)
        else:
            missing.append(key)
            if next_step == "ready":
                next_step = key
                next_question = question
    pct = int(round(len(completed) / len(SKILL_STEPS) * 100))
    return completed, missing, next_step, next_question, pct


def _english_for_product(zh_or_en: str) -> str:
    text = zh_or_en.strip()
    if not text:
        return ""
    if all(ord(c) < 128 for c in text) and any(c.isalpha() for c in text):
        return text
    for zh_key, en_val in _CN_EN_PRODUCT_HINTS:
        if zh_key in text:
            return en_val
    return text


def _auto_build_keywords(draft: dict[str, Any]) -> dict[str, list[str]]:
    lines = draft.get("product_lines") or []
    buyers = [str(b).lower() for b in (draft.get("buyer_types") or [])]
    suffixes = ["importer", "wholesale distributor"]
    if any("retail" in b for b in buyers):
        suffixes.append("retail chain")
    if any("brand" in b or "private label" in b for b in buyers):
        suffixes.append("brand supplier")
    if any("contractor" in b for b in buyers):
        suffixes.append("contractor supply")

    kw_map: dict[str, list[str]] = dict(draft.get("keywords") or {})
    for line in lines[:4]:
        zh = str(line.get("zh") or line.get("name") or "").strip() if isinstance(line, dict) else str(line).strip()
        en = str(line.get("name") or "").strip() if isinstance(line, dict) else _english_for_product(zh)
        base = en or _english_for_product(zh)
        if not base:
            continue
        group_name = base
        generated = [f"{base.lower()} {suf}" for suf in suffixes[:3]]
        existing = list(kw_map.get(group_name) or [])
        for g in generated:
            if g not in existing:
                existing.append(g)
        kw_map[group_name] = existing[:6]
    return kw_map


def _extract_from_user_text(text: str, draft: dict[str, Any], active_step: str) -> list[str]:
    """从单轮用户自然语言回复中提取结构化画像字段，返回本轮识别到的维度摘要。"""
    msg = (text or "").strip()
    if not msg:
        return []
    lower = msg.lower()
    extracted_notes: list[str] = []

    # 1. 目标国家/地区识别
    markets = list(draft.get("target_markets") or [])
    existing_market_names = {str(m.get("market") if isinstance(m, dict) else m).lower() for m in markets}
    added_markets: list[str] = []
    for aliases, en_market, zh_label in _MARKET_LEXICON:
        if any(alias in lower for alias in aliases):
            if en_market.lower() not in existing_market_names:
                existing_market_names.add(en_market.lower())
                markets.append({"market": en_market, "priority": len(markets) + 1, "reason": f"对话指定目标市场（{zh_label}）"})
                added_markets.append(zh_label)
    if added_markets:
        draft["target_markets"] = markets
        extracted_notes.append(f"目标市场：{'、'.join(added_markets)}")

    # 2. 目标买家角色识别
    buyer_types = [str(x) for x in (draft.get("buyer_types") or [])]
    added_buyers: list[str] = []
    for aliases, canonical_buyer in _BUYER_TYPE_LEXICON:
        if any(alias in lower for alias in aliases):
            if canonical_buyer not in buyer_types:
                buyer_types.append(canonical_buyer)
                added_buyers.append(canonical_buyer)
    if added_buyers:
        draft["buyer_types"] = buyer_types
        extracted_notes.append(f"买家类型：{' / '.join(added_buyers)}")

    # 3. 认证、MOQ、交期与卖点识别
    certs = list(draft.get("certifications") or [])
    existing_certs = {str(c.get("name") if isinstance(c, dict) else c).upper() for c in certs}
    added_certs: list[str] = []
    for token in _CERT_TOKENS:
        if re.search(rf"(?<![A-Za-z]){re.escape(token)}(?![A-Za-z])", msg, flags=re.IGNORECASE):
            norm_c = "TÜV" if token in ("TUV", "TÜV") else token.upper()
            if norm_c not in existing_certs:
                existing_certs.add(norm_c)
                certs.append({"name": norm_c, "status": "claimed", "source": "ai_assistant"})
                added_certs.append(norm_c)
    if added_certs:
        draft["certifications"] = certs
        extracted_notes.append(f"认证资质：{', '.join(added_certs)}")

    moq_match = re.search(r"(?:moq|起订量|最小起订量)\s*[:：约为]*\s*([0-9,]+\s*(?:pcs|sets|units|件|套|个|箱)?)", msg, flags=re.IGNORECASE)
    if moq_match:
        draft["moq"] = moq_match.group(1).strip()
        extracted_notes.append(f"起订量：{draft['moq']}")

    lead_match = re.search(r"(?:交期|交货期|lead\s*time)\s*[:：约为]*\s*([0-9\-~～]+\s*(?:天|days|周|weeks))", msg, flags=re.IGNORECASE)
    if lead_match:
        draft["lead_time"] = lead_match.group(1).strip()
        extracted_notes.append(f"交期：{draft['lead_time']}")

    selling_triggers = ("oem", "odm", "定制", "工厂直供", "源头工厂", "现货", "质保", "专利", "防水", "环保", "私模", "样品")
    if active_step == "selling_points" or any(t in lower for t in selling_triggers):
        points = list(draft.get("selling_points") or [])
        existing_pt_texts = {str(p.get("text") if isinstance(p, dict) else p).lower() for p in points}
        segments = [
            s.strip()
            for s in re.split(r"[；;。\n]+", msg)
            if s.strip() and (active_step == "selling_points" or any(t in s.lower() for t in selling_triggers))
        ]
        added_pts = 0
        for seg in segments[:4]:
            if len(seg) >= 3 and seg.lower() not in existing_pt_texts:
                existing_pt_texts.add(seg.lower())
                points.append({"text": seg[:160], "status": "claimed", "source": "ai_assistant"})
                added_pts += 1
        if added_pts:
            draft["selling_points"] = points
            extracted_notes.append(f"核心卖点：{added_pts} 条")

    # 4. 核心产品识别（显式产品句式、内置行业词典或当前正处于第一步提问）
    product_lines = list(draft.get("product_lines") or [])
    existing_prod_names = {
        str(p.get("zh") or p.get("name") if isinstance(p, dict) else p).lower()
        for p in product_lines
    }
    candidate_products: list[tuple[str, str]] = []
    prod_match = re.search(
        r"(?:我们|公司|工厂|本厂|我司|咱们?)?(?:主要|重点|专门|专业)?(?:主打|主营|出口|生产|制造|经营|供应|销售|做|是|产品是|产品有|品类是)\s*[:：]?\s*([^。；;\n]+)",
        msg,
    )
    raw_prod_segment = prod_match.group(1) if prod_match else (msg if active_step == "product_lines" else "")
    if raw_prod_segment:
        # 剔除同句中顺带提到的市场/认证从句
        first_clause = re.split(r"(?:，主要|，卖到|，出口到|，目标|，有\s*[A-Z]{2}|，支持\s*OEM)", raw_prod_segment, flags=re.IGNORECASE)[0]
        for part in re.split(r"[、,，/和及与]+", first_clause):
            cleaned = re.sub(
                r"^(?:(?:我们|公司|工厂|本厂|我司|咱们?)(?:主要|重点|专门|专业)?|(?:主要|重点|专门|专业)|(?:做|是|有|生产|主营|主打|销售|出口|供应|等|各类|各种))+|(?:等产品|产品|系列)+$",
                "",
                part.strip(),
            ).strip()
            if 2 <= len(cleaned) <= 40 and cleaned.lower() not in {"你好", "开始", "确认", "可以", "好的"}:
                en_name = _english_for_product(cleaned)
                candidate_products.append((en_name, cleaned))
    else:
        for zh_key, en_val in _CN_EN_PRODUCT_HINTS:
            if zh_key in msg:
                candidate_products.append((en_val, zh_key))

    added_prods: list[str] = []
    for en_name, zh_name in candidate_products[:5]:
        if zh_name.lower() not in existing_prod_names and en_name.lower() not in existing_prod_names:
            existing_prod_names.add(zh_name.lower())
            existing_prod_names.add(en_name.lower())
            product_lines.append({"name": en_name, "zh": zh_name, "source": "ai_assistant"})
            added_prods.append(zh_name)
    if added_prods:
        draft["product_lines"] = product_lines
        extracted_notes.append(f"核心产品：{'、'.join(added_prods)}")

    # 5. 排除词与自定义英文搜索关键词识别
    excl = dict(draft.get("exclusion_rules") or {"types": [], "keywords": [], "self_names": []})
    excl_types = list(excl.get("types") or [])
    excl_kws = list(excl.get("keywords") or [])
    added_excl: list[str] = []
    for aliases, ex_type, ex_kw in _EXCLUSION_LEXICON:
        if any(alias in lower for alias in aliases) and ("排除" in msg or "不要" in msg or "过滤" in msg or active_step == "keywords"):
            if ex_type not in excl_types:
                excl_types.append(ex_type)
            if ex_kw not in excl_kws:
                excl_kws.append(ex_kw)
            added_excl.append(ex_kw)
    excl_match = re.search(r"(?:排除|不要|屏蔽|过滤)\s*[:：]?\s*([^。；;\n]+)", msg)
    if excl_match:
        for piece in re.split(r"[、,，/和及]+", excl_match.group(1)):
            tok = piece.strip()[:40]
            if tok and tok not in excl_kws:
                excl_kws.append(tok)
                added_excl.append(tok)
    if added_excl:
        excl["types"] = excl_types
        excl["keywords"] = excl_kws
        draft["exclusion_rules"] = excl
        extracted_notes.append(f"排除规则：{', '.join(dict.fromkeys(added_excl))}")

    # 自动合成英文搜索词，并吸收用户显式给出的英文短语
    if draft.get("product_lines"):
        draft["keywords"] = _auto_build_keywords(draft)

    en_phrases = re.findall(r"[A-Za-z][A-Za-z0-9\-]*(?:\s+[A-Za-z][A-Za-z0-9\-]*){1,5}", msg)
    ignore_en = {c.lower() for c in _CERT_TOKENS} | {"oem", "odm", "moq", "fob", "cif", "ddp"}
    clean_en_kws = [
        p.strip()
        for p in en_phrases
        if p.strip().lower() not in ignore_en and not p.strip().lower().startswith("moq ")
    ]
    if clean_en_kws and (active_step == "keywords" or "关键词" in msg or "keyword" in lower):
        kw_dict = dict(draft.get("keywords") or {})
        bucket_key = next(iter(kw_dict.keys()), "Custom Keywords")
        cur_list = list(kw_dict.get(bucket_key) or [])
        for phrase in clean_en_kws[:6]:
            if phrase not in cur_list:
                cur_list.append(phrase)
        kw_dict[bucket_key] = cur_list
        draft["keywords"] = kw_dict
        extracted_notes.append(f"英文关键词：{', '.join(clean_en_kws[:4])}")

    extra = dict(draft.get("extra") or {})
    confirm_words = ("确认", "可以", "没问题", "就这样", "完成", "好的", "ok", "yes", "不用补")
    if active_step == "keywords" and (clean_en_kws or added_excl or any(w in lower for w in confirm_words)):
        extra["keywords_confirmed"] = True
    elif ("关键词" in msg or "排除" in msg) and any(bool(v) for v in (draft.get("keywords") or {}).values()):
        extra["keywords_confirmed"] = True
    draft["extra"] = extra

    # 自动维护友好默认画像名称（若用户未手动固定自定义名称）
    if not extra.get("custom_name_locked"):
        if not str(draft.get("name") or "").strip() or re.search(r"-\d{4}$", str(draft.get("name") or "")):
            draft["name"] = format_auto_profile_name(draft)

    return extracted_notes


def _try_llm_refinement(
    messages: list[dict[str, str]],
    draft: dict[str, Any],
    requested_mode: str | None,
) -> tuple[str | None, str]:
    """当用户显式开启 local_cli 或已配置 API Key 的模式 B 时，尝试用模型增强提取；任何异常静默回退内置 Skill。"""
    settings = get_public_settings()
    selected = normalize_mode(requested_mode or settings.get("ai_mode") or "A")
    if selected not in {"B", "local_cli"}:
        return None, "builtin_skill"
    try:
        provider = build_provider(selected)
        recent_chat = "\n".join(f"{m['role']}: {m['content']}" for m in messages[-6:])
        prompt = (
            "你是海鱼外贸客户画像顾问。请根据以下对话与当前画像草案，输出严格 JSON 对象：\n"
            '{"reply": "简短中文顾问回复与下一步提问", "english_keywords": ["英文B2B搜索词1", "英文B2B搜索词2"], "positioning": "一句话定位"}\n\n'
            f"当前画像草案：{json.dumps({k: draft.get(k) for k in ('name', 'product_lines', 'target_markets', 'buyer_types', 'keywords')}, ensure_ascii=False)}\n"
            f"最近对话：\n{recent_chat}"
        )
        raw_out = provider.complete(prompt)
        m = re.search(r"\{.*\}", raw_out or "", flags=re.S)
        if not m:
            return None, "builtin_skill"
        parsed = json.loads(m.group(0))
        if not isinstance(parsed, dict):
            return None, "builtin_skill"
        kws = [str(k).strip() for k in (parsed.get("english_keywords") or []) if str(k).strip()]
        if kws:
            kw_map = dict(draft.get("keywords") or {})
            first_key = next(iter(kw_map.keys()), "AI Recommended")
            merged = list(dict.fromkeys([*(kw_map.get(first_key) or []), *kws]))[:8]
            kw_map[first_key] = merged
            draft["keywords"] = kw_map
        if parsed.get("positioning") and not draft.get("positioning"):
            draft["positioning"] = str(parsed["positioning"]).strip()[:200]
        reply = str(parsed.get("reply") or "").strip()
        engine = "local_cli" if selected == "local_cli" else "openai_compat"
        return (reply or None), engine
    except Exception as exc:
        logger.info("客户画像对话 Skill 回退内置离线引擎（mode=%s reason=%s）", selected, exc.__class__.__name__)
        return None, "builtin_skill"


def run_profile_assistant_chat(
    *,
    session_id: str | None = None,
    message: str | None = None,
    messages: list[dict[str, Any]] | None = None,
    current_profile: dict[str, Any] | None = None,
    profile_id: int | None = None,
    mode: str | None = None,
    workspace_id: str = "default",
) -> dict[str, Any]:
    sid, stored_messages, draft = _load_or_init_session(
        session_id,
        profile_id=profile_id,
        current_profile=current_profile,
        workspace_id=workspace_id,
    )

    if isinstance(current_profile, dict) and str(current_profile.get("name") or "").strip():
        extra = dict(draft.get("extra") or {})
        extra["custom_name_locked"] = True
        draft["extra"] = extra
        draft["name"] = str(current_profile["name"]).strip()

    # 合并调用方传入的完整历史或新增单条 message
    incoming_user_turns: list[str] = []
    if isinstance(messages, list) and messages:
        normalized_msgs: list[dict[str, str]] = []
        for item in messages:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role") or "user").strip().lower()
            if role not in {"user", "assistant"}:
                continue
            content = str(item.get("content") or "").strip()[:2000]
            if not content:
                continue
            normalized_msgs.append({"role": role, "content": content})
        # 若调用方传了新历史且尚未处理过其中的 user 消息，则按序提取
        prev_user_count = sum(1 for m in stored_messages if m.get("role") == "user")
        cur_users = [m["content"] for m in normalized_msgs if m["role"] == "user"]
        incoming_user_turns.extend(cur_users[prev_user_count:] if len(cur_users) > prev_user_count else cur_users[-1:])
        stored_messages = normalized_msgs

    if message is not None and str(message).strip():
        clean_msg = str(message).strip()[:2000]
        if not stored_messages or stored_messages[-1].get("role") != "user" or stored_messages[-1].get("content") != clean_msg:
            stored_messages.append({"role": "user", "content": clean_msg})
        if clean_msg not in incoming_user_turns:
            incoming_user_turns.append(clean_msg)

    extracted_summary: list[str] = []
    for user_text in incoming_user_turns:
        _, _, active_step, _, _ = _evaluate_progress(draft)
        notes = _extract_from_user_text(user_text, draft, active_step)
        for n in notes:
            if n not in extracted_summary:
                extracted_summary.append(n)

    if not str(draft.get("name") or "").strip():
        draft["name"] = format_auto_profile_name(draft)

    completed, missing, next_step, next_question, completion_pct = _evaluate_progress(draft)
    is_complete = next_step == "ready"

    llm_reply = None
    engine = "builtin_skill"
    if str(mode or "").strip().lower() not in {"offline", "rule", "builtin"} and incoming_user_turns:
        llm_reply, engine = _try_llm_refinement(stored_messages, draft, mode)

    if llm_reply:
        reply = llm_reply
    else:
        if not incoming_user_turns:
            reply = f"您好！我是海鱼外贸客户画像顾问，将分 5 步帮您快速梳理精准买家画像。\n\n{next_question}"
        elif is_complete:
            kw_preview = [w for words in (draft.get("keywords") or {}).values() for w in (words or [])][:4]
            ack = f"已记录（{'；'.join(extracted_summary)}）。\n" if extracted_summary else ""
            reply = (
                f"{ack}客户画像「{draft.get('name')}」已梳理完成！"
                f"核心搜索词示例：{', '.join(kw_preview) or '已生成'}。"
                "您可以直接点击保存画像并启动多渠道找客。"
            )
        else:
            ack = f"已为您提取并填入：{'；'.join(extracted_summary)}。\n\n" if extracted_summary else "收到，我们继续完善画像信息。\n\n"
            if next_step == "keywords":
                kw_preview = [w for words in (draft.get("keywords") or {}).values() for w in (words or [])][:4]
                preview_line = f"当前预生成英文搜索词：{', '.join(kw_preview)}。\n" if kw_preview else ""
                reply = f"{ack}{preview_line}{next_question}"
            else:
                reply = f"{ack}下一步：{next_question}"

    stored_messages.append({"role": "assistant", "content": reply})
    _save_session(sid, stored_messages, draft, profile_id=profile_id, workspace_id=workspace_id)

    # 输出干净的可直接保存的 draft_profile
    clean_draft = dict(draft)
    return {
        "session_id": sid,
        "reply": reply,
        "next_step": next_step,
        "next_question": next_question,
        "completion_pct": completion_pct,
        "completed_steps": completed,
        "missing_steps": missing,
        "is_complete": is_complete,
        "extracted_in_turn": extracted_summary,
        "engine": engine,
        "draft_profile": clean_draft,
        "messages": stored_messages,
        "auto_send": False,
    }
