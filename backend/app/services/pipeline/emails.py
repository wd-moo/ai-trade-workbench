"""公开邮箱提取后的格式与 MX 校验。不猜测、不拼造邮箱。"""

from __future__ import annotations

from typing import Any

from email_validator import EmailNotValidError, validate_email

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


def verify_email(email: str, check_mx: bool = True) -> dict[str, Any]:
    result = {
        "email": email,
        "syntax_ok": 0,
        "mx_status": "unchecked",
        "is_generic": 0,
        "verify_status": "do_not_send",
        "reason": "",
    }
    local = email.split("@", 1)[0].lower() if "@" in email else ""
    result["is_generic"] = 1 if local in GENERIC_PREFIXES or local.startswith("sales") else 0
    try:
        validated = validate_email(email, check_deliverability=check_mx)
        result["email"] = validated.normalized
        result["syntax_ok"] = 1
        result["mx_status"] = "ok" if check_mx else "unchecked"
        if result["is_generic"]:
            result["verify_status"] = "caution"
            result["reason"] = "语法正确且 MX 可解析，但是通用邮箱"
        else:
            result["verify_status"] = "sendable" if check_mx else "caution"
            result["reason"] = "语法正确" + ("，MX 记录存在" if check_mx else "，未做 MX 检查")
    except EmailNotValidError as exc:
        message = str(exc)
        result["reason"] = message
        if "domain" in message.lower() or "mx" in message.lower() or "deliver" in message.lower():
            result["syntax_ok"] = 1
            result["mx_status"] = "none"
            result["verify_status"] = "do_not_send"
        else:
            result["syntax_ok"] = 0
            result["mx_status"] = "unchecked"
            result["verify_status"] = "do_not_send"
    except Exception as exc:
        result["mx_status"] = "error"
        result["verify_status"] = "caution"
        result["reason"] = f"MX 查询异常：{exc}"
    return result
