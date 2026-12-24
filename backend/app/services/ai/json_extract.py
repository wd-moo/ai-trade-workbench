"""从用户粘贴或模型返回文本中提取 JSON。"""

from __future__ import annotations

import json
import re
from typing import Any


FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)


class JsonExtractError(ValueError):
    pass


def extract_json(raw: str | dict | list) -> Any:
    if isinstance(raw, (dict, list)):
        return raw
    if raw is None:
        raise JsonExtractError("回填内容为空")
    text = str(raw).strip()
    if not text:
        raise JsonExtractError("回填内容为空")

    candidates: list[str] = []
    for match in FENCE_RE.finditer(text):
        candidates.append(match.group(1).strip())
    candidates.append(text)

    # 截取第一个 { 或 [ 到最后一个对应括号
    start_obj = text.find("{")
    start_arr = text.find("[")
    starts = [i for i in (start_obj, start_arr) if i >= 0]
    if starts:
        start = min(starts)
        end_obj = text.rfind("}")
        end_arr = text.rfind("]")
        end = max(end_obj, end_arr)
        if end > start:
            candidates.append(text[start : end + 1])

    last_error: Exception | None = None
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError as exc:
            last_error = exc
            continue
    raise JsonExtractError(f"无法解析为 JSON：{last_error}")
