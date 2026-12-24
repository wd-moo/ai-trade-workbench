"""排除与一票否决：必须在规则评分和模型结果合并之后执行。"""

from __future__ import annotations

from typing import Any

VETO_FLAGS = {
    "dead_site",
    "parked",
    "media_directory",
    "peer_confirmed",
    "self",
    "unrelated",
    "freight_forwarder",
    "customs_broker",
    "peer_factory",
}


def b2c_should_exclude(profile: dict[str, Any] | None) -> bool:
    profile = profile or {}
    extra = profile.get("extra") or {}
    action = str(profile.get("b2c_only_action") or extra.get("b2c_only_action") or "downgrade_c")
    return action == "exclude"


def collect_veto(lead: dict[str, Any], profile: dict[str, Any] | None = None) -> dict[str, Any] | None:
    flag = str(lead.get("exclusion_flag") or "none")
    role = str(lead.get("business_role") or "")
    if role == "peer_confirmed":
        flag = "peer_confirmed"
    if flag == "b2c_only" and b2c_should_exclude(profile):
        return {"flag": "b2c_only", "reason": lead.get("exclusion_reason") or "档案配置将纯零售线索排除"}
    if flag in VETO_FLAGS:
        return {"flag": flag, "reason": lead.get("exclusion_reason") or lead.get("veto_reason") or flag}
    if lead.get("site_status") == "dead":
        return {"flag": "dead_site", "reason": "死站"}
    if lead.get("site_status") == "parked":
        return {"flag": "parked", "reason": "停泊或待售域名"}
    if lead.get("source_type") in {"directory", "media", "platform"}:
        return {"flag": "media_directory", "reason": "媒体、目录或平台站"}
    return None


def apply_final_veto(
    lead: dict[str, Any],
    research: dict[str, Any],
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    merged = dict(research)
    veto = collect_veto(lead, profile)
    if veto:
        merged["tier"] = "excluded"
        merged["veto_flag"] = veto["flag"]
        merged["veto_reason"] = veto["reason"]
        merged["match_reason"] = (
            (merged.get("match_reason") or "") + f" 一票否决：{veto['reason']}"
        ).strip()
        return merged
    if str(lead.get("exclusion_flag") or "") == "b2c_only" and not b2c_should_exclude(profile):
        if merged.get("tier") in {"A", "B"}:
            merged["tier"] = "C"
            merged["match_reason"] = ((merged.get("match_reason") or "") + " 纯零售线索按档案配置降为 C 级").strip()
    return merged
