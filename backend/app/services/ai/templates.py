"""内置 P1–P6 提示词模板（可在设置中编辑）。"""

from __future__ import annotations

from typing import Any

from ...db import dumps, get_conn
from ...timeutil import now_iso
from .schemas import TEMPLATE_SCHEMAS

DEFAULT_TEMPLATES: list[dict[str, Any]] = [
    {
        "code": "P1",
        "node": "sourcing",
        "name": "买家画像",
        "purpose": "由产品档案生成目标市场、买家类型、关键词、HS 候选、排除规则",
        "constraints_text": "HS 必须标「候选，需核实」；不得编造未出现在档案中的认证、产能或联系方式。",
        "body": """你是一名资深外贸获客顾问。请根据下方「产品档案」生成 B2B 买家画像与找客策略。

硬性要求：
1. 只输出一个 JSON 对象，不要 Markdown 代码块，不要解释性文字。
2. JSON 必须符合给定 Schema。
3. 所有 HS 编码的 status 必须为 "candidate_needs_verification"（候选，需核实），不得写成已确认归类。
4. 不得编造产品档案中没有的认证、价格、产能、联系方式。
5. 排除规则需覆盖同行工厂、货代、报关行、纯 C 端、无关公司、以及本公司自身名称。
6. 关键词使用英文，按产品线分组，面向进口商/批发商/分销商检索。

产品档案：
{{profile_json}}

JSON Schema：
{{json_schema}}
""",
    },
    {
        "code": "P2",
        "node": "cleaning",
        "name": "名单清洗辅助",
        "purpose": "公司名归一化、重复合并建议、字段补全与脏数据标注；同时为筛选节点提供同行/货代判断依据",
        "constraints_text": "只给建议标签，不删除数据。",
        "body": """你是外贸客户名单清洗助手。请根据产品档案与导入名单，给出清洗建议。

硬性要求：
1. 只输出一个 JSON 对象，不要 Markdown。
2. 只给建议，不要要求系统自动删除任何记录。
3. 公司名归一化：去掉 Ltd/Inc/LLC/GmbH/Co. 等法律后缀并给出 normalized_name。
4. 若判断为重复，填写 merge_with_lead_id；否则为 null。
5. 不得编造邮箱、电话或联系人。

产品档案：
{{profile_json}}

待清洗名单：
{{payload_json}}

JSON Schema：
{{json_schema}}
""",
    },
    {
        "code": "P3",
        "node": "research",
        "name": "背调卡",
        "purpose": "根据用户粘贴或导入的公开页面内容生成一页背调卡",
        "constraints_text": "每条事实必须带来源链接；没有就写「未查到」；禁止生成联系方式。",
        "body": """你是外贸客户背调助手。请仅根据用户提供的公开页面内容生成一页背调卡。

硬性要求：
1. 只输出一个 JSON 对象，不要 Markdown。
2. facts / purchase_signals / risk_signals / hook_candidates 中每一条都必须带 source_url。
3. 输入中没有的信息写「未查到」，禁止编造。
4. 禁止输出邮箱、电话、WhatsApp、联系人姓名等联系方式字段。
5. 无来源的内容不得作为钩子。

产品档案：
{{profile_json}}

客户与公开页面材料：
{{payload_json}}

JSON Schema：
{{json_schema}}
""",
    },
    {
        "code": "P4",
        "node": "scoring",
        "name": "分层建议",
        "purpose": "按规则给出 A/B/C/排除建议及理由",
        "constraints_text": "给出可解释的打分明细。",
        "body": """你是外贸客户分层助手。请根据匹配度、采购信号与风险信号给出 A/B/C/排除 建议。

默认规则：
- A：业务匹配且有采购信号，且未被排除
- B：业务匹配但采购信号弱或未知
- C：弱匹配或信息不足
- excluded：命中排除规则或明显不合适

硬性要求：
1. 只输出一个 JSON 对象，不要 Markdown。
2. 必须给出 score_breakdown 打分明细和 reasons。
3. 不得编造采购信号。

产品档案：
{{profile_json}}

客户与背调摘要：
{{payload_json}}

JSON Schema：
{{json_schema}}
""",
    },
    {
        "code": "P5",
        "node": "outreach",
        "name": "首封开发信",
        "purpose": "生成 ≤80 词英文首封 + 主题行 + 中文对照",
        "constraints_text": "单钩子，钩子必须来自背调卡事实；产品信息只能来自产品档案；未核实认证不得出现。",
        "body": """你是外贸开发信撰写助手。请生成一封个性化首封开发信草稿（系统不会自动发送）。

硬性要求：
1. 只输出一个 JSON 对象，不要 Markdown。
2. 英文正文不超过 80 词；只有一个与对方相关的钩子；一个行动请求。
3. 钩子必须来自背调卡事实，并填写 hook_source_url。
4. 产品事实只能来自产品档案中已核实或可引用的内容；未核实认证不得出现。
5. 冲突未确认的卖点（如面积、测试小时数）不得写入具体数字。
6. 必须提供中文对照 body_zh。
7. 主题行给出 2–3 个备选 subject_options。

产品档案：
{{profile_json}}

客户、联系人与背调卡：
{{payload_json}}

JSON Schema：
{{json_schema}}
""",
    },
    {
        "code": "P6",
        "node": "outreach",
        "name": "跟进草稿",
        "purpose": "第 3/7/14 天各一封 + 中文对照",
        "constraints_text": "每轮换角度、更短。",
        "body": """你是外贸跟进邮件撰写助手。请为首封之后的第 3/7/14 天各生成一封跟进草稿（系统不会自动发送）。

角度建议：
- 第 3 天：补充价值（规格、已核实信息、案例），更短
- 第 7 天：换角度（交期、MOQ、样品政策）
- 第 14 天：礼貌收尾

硬性要求：
1. 只输出一个 JSON 对象，不要 Markdown。
2. rounds 必须包含 round=1/2/3，offset_days=3/7/14。
3. 每封都要有英文正文和中文对照。
4. 不得编造认证、价格、产能；未核实内容不得写入。
5. 系统不会发送这些邮件，草稿仅供人工审核后由用户自行发出。

产品档案：
{{profile_json}}

首封与客户上下文：
{{payload_json}}

JSON Schema：
{{json_schema}}
""",
    },
]

# filtering 节点复用 P2 的判断口径，但使用独立 Schema 与补充说明
FILTERING_PROMPT_SUFFIX = """
补充任务（filtering 节点）：请识别同行工厂、货代、报关行、纯 C 端网站、无关公司及本公司自身，给出 exclusion_flag 建议。
只打标、不删除。exclusion_flag 只能是：none / peer_factory / freight_forwarder / customs_broker / b2c_only / unrelated / self / manual。
"""


def seed_prompt_templates(force: bool = False) -> None:
    stamp = now_iso()
    with get_conn() as conn:
        for item in DEFAULT_TEMPLATES:
            existing = conn.execute(
                "SELECT id FROM prompt_templates WHERE code = ?", (item["code"],)
            ).fetchone()
            schema = dumps(TEMPLATE_SCHEMAS[item["code"]])
            if existing and not force:
                continue
            if existing and force:
                conn.execute(
                    """
                    UPDATE prompt_templates
                    SET node=?, name=?, purpose=?, body=?, json_schema=?, constraints_text=?, updated_at=?
                    WHERE code=?
                    """,
                    (
                        item["node"],
                        item["name"],
                        item["purpose"],
                        item["body"].strip() + "\n",
                        schema,
                        item["constraints_text"],
                        stamp,
                        item["code"],
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO prompt_templates
                    (code, node, name, purpose, body, json_schema, constraints_text, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item["code"],
                        item["node"],
                        item["name"],
                        item["purpose"],
                        item["body"].strip() + "\n",
                        schema,
                        item["constraints_text"],
                        stamp,
                    ),
                )


def list_templates() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM prompt_templates ORDER BY code"
        ).fetchall()
        return [_template_row(r) for r in rows]


def get_template(code: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM prompt_templates WHERE code = ?", (code,)
        ).fetchone()
        return _template_row(row) if row else None


def get_template_for_node(node: str, variant: str | None = None) -> dict[str, Any]:
    mapping = {
        "sourcing": "P1",
        "cleaning": "P2",
        "filtering": "P2",
        "research": "P3",
        "scoring": "P4",
        "outreach": "P6" if variant == "follow_up" else "P5",
    }
    code = mapping[node]
    template = get_template(code)
    if template is None:
        seed_prompt_templates()
        template = get_template(code)
    if template is None:
        raise RuntimeError(f"缺少提示词模板 {code}")
    return template


def update_template(code: str, body: str | None = None, json_schema: str | None = None) -> dict[str, Any]:
    current = get_template(code)
    if current is None:
        raise KeyError(code)
    stamp = now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE prompt_templates
            SET body = COALESCE(?, body),
                json_schema = COALESCE(?, json_schema),
                updated_at = ?
            WHERE code = ?
            """,
            (body, json_schema, stamp, code),
        )
    updated = get_template(code)
    assert updated is not None
    return updated


def _template_row(row: Any) -> dict[str, Any]:
    from ...db import loads

    data = {k: row[k] for k in row.keys()}
    data["json_schema"] = loads(data.get("json_schema"), {})
    return data
