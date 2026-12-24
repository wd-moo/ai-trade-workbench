"""公开邮箱提取后的格式、MX 与免 25 端口分层。不猜测、不拼造邮箱。"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from email_validator import EmailNotValidError, validate_email

from ...config import REPO_ROOT

GENERIC_PREFIXES = {
    "info",
    "sales",
    "contact",
    "support",
    "service",
    "admin",
    "office",
    "hello",
    "marketing",
    "export",
    "inquiry",
    "customerservice",
    "enquiries",
}
ROLE_NEVER = {"abuse", "postmaster", "noreply", "no-reply", "no_reply", "mailer-daemon", "security"}
ROLE_AVOID = {"support", "admin", "billing", "helpdesk", "webmaster"}
ROLE_BUSINESS = {"info", "contact", "hello", "office", "sales", "marketing", "enquiries", "inquiry"}
ROLE_PURCHASING = {"purchasing", "purchase", "import", "imports", "buyer", "procurement", "sourcing"}
FREE_MAIL = {
    "gmail.com",
    "yahoo.com",
    "hotmail.com",
    "outlook.com",
    "qq.com",
    "163.com",
    "126.com",
    "icloud.com",
    "aol.com",
}
BLOCKLIST_PATH = REPO_ROOT / "third_party" / "disposable-email-domains" / "disposable_email_blocklist.conf"
TIER_LABELS = {
    "A_likely": "较可能可达",
    "B_uncertain": "存疑",
    "C_risky": "风险",
    "invalid": "无效",
}


def verify_email(
    email: str,
    check_mx: bool = True,
    *,
    website: str = "",
    source_url: str = "",
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "email": email,
        "syntax_ok": 0,
        "mx_status": "unchecked",
        "is_generic": 0,
        "verify_status": "do_not_send",
        "reason": "",
        "is_disposable": 0,
        "role_type": "personal",
        "same_domain": 0,
        "email_source_url": source_url or "",
        "is_free_mail": 0,
        "deliverability_tier": "invalid",
        "smtp_checked": 0,
    }
    local = email.split("@", 1)[0].lower() if "@" in email else ""
    domain = email.split("@", 1)[-1].lower() if "@" in email else ""
    result["role_type"] = classify_role_type(local)
    result["is_generic"] = 1 if result["role_type"] != "personal" else 0
    result["is_free_mail"] = 1 if domain in FREE_MAIL else 0
    result["is_disposable"] = 1 if is_disposable_domain(domain) else 0
    result["same_domain"] = 1 if _same_domain(domain, website) else 0
    try:
        validated = validate_email(email, check_deliverability=check_mx)
        result["email"] = validated.normalized
        result["syntax_ok"] = 1
        result["mx_status"] = "ok" if check_mx else "unchecked"
    except EmailNotValidError as exc:
        message = str(exc)
        result["reason"] = message
        if "domain" in message.lower() or "mx" in message.lower() or "deliver" in message.lower():
            result["syntax_ok"] = 1
            result["mx_status"] = "none"
        else:
            result["syntax_ok"] = 0
            result["mx_status"] = "unchecked"
        result["deliverability_tier"] = "invalid"
        result["verify_status"] = "do_not_send"
        result["reason"] = _reason_text(result, extra=message)
        return result
    except Exception as exc:
        result["mx_status"] = "error"
        result["deliverability_tier"] = "B_uncertain"
        result["verify_status"] = "caution"
        result["reason"] = _reason_text(result, extra=f"MX 查询异常：{exc}")
        return result

    result["deliverability_tier"] = deliverability_tier(result)
    result["verify_status"] = "do_not_send" if result["deliverability_tier"] in {"invalid", "C_risky"} else "caution"
    result["reason"] = _reason_text(result)
    return result


def classify_role_type(local: str) -> str:
    value = (local or "").lower()
    base = value.split("+", 1)[0]
    if base in ROLE_NEVER or base.startswith("noreply") or base.startswith("no-reply"):
        return "never"
    if base in ROLE_AVOID:
        return "avoid"
    if base in ROLE_PURCHASING:
        return "purchasing"
    if base in ROLE_BUSINESS or base.startswith("sales"):
        return "business_role"
    return "personal"


def deliverability_tier(item: dict[str, Any]) -> str:
    if not item.get("syntax_ok") or item.get("mx_status") in {"none", "error"}:
        return "invalid" if item.get("mx_status") == "none" or not item.get("syntax_ok") else "B_uncertain"
    if item.get("is_disposable") or item.get("role_type") == "never":
        return "C_risky"
    if item.get("role_type") == "avoid":
        return "C_risky"
    if item.get("is_free_mail") or not item.get("same_domain") or item.get("role_type") == "business_role":
        return "B_uncertain"
    if item.get("mx_status") == "ok" and item.get("same_domain") and not item.get("is_disposable"):
        return "A_likely"
    return "B_uncertain"


@lru_cache(maxsize=1)
def disposable_domains() -> set[str]:
    if not BLOCKLIST_PATH.exists():
        return set()
    domains = set()
    for line in BLOCKLIST_PATH.read_text(encoding="utf-8", errors="ignore").splitlines():
        value = line.strip().lower()
        if value and not value.startswith("#"):
            domains.add(value)
    return domains


def is_disposable_domain(domain: str) -> bool:
    host = (domain or "").lower().strip()
    if not host:
        return False
    blocked = disposable_domains()
    if host in blocked:
        return True
    parts = host.split(".")
    for index in range(1, len(parts) - 1):
        if ".".join(parts[index:]) in blocked:
            return True
    return False


def _same_domain(email_domain: str, website: str) -> bool:
    from .textutil import normalize_domain

    lead_domain = normalize_domain(website)
    if not lead_domain or not email_domain:
        return False
    return email_domain == lead_domain or email_domain.endswith("." + lead_domain)


def _reason_text(item: dict[str, Any], extra: str = "") -> str:
    tier = item.get("deliverability_tier") or "invalid"
    label = TIER_LABELS.get(tier, tier)
    bits = [
        "未经 SMTP 验证",
        f"分层：{label}",
        f"Role：{item.get('role_type')}",
    ]
    if item.get("is_disposable"):
        bits.append("一次性邮箱")
    if item.get("same_domain"):
        bits.append("来源与官网同域")
    elif item.get("email_source_url"):
        bits.append("已记录来源页")
    if extra:
        bits.append(extra)
    return "；".join(bits)
