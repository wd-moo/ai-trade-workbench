"""6 大 AI 能力节点的 JSON Schema（OpenAPI / 回填校验共用）。"""

from __future__ import annotations

from typing import Any

HS_STATUS = "candidate_needs_verification"

SOURCING_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "P1 买家画像 / sourcing",
    "type": "object",
    "additionalProperties": True,
    "required": [
        "target_markets",
        "buyer_types",
        "keywords",
        "hs_codes",
        "exclusion_rules",
    ],
    "properties": {
        "target_markets": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["market"],
                "properties": {
                    "market": {"type": "string", "minLength": 1},
                    "priority": {"type": "integer", "minimum": 1},
                    "reason": {"type": "string"},
                    "source": {"type": "string"},
                },
            },
        },
        "buyer_types": {
            "type": "array",
            "minItems": 1,
            "items": {
                "oneOf": [
                    {"type": "string", "minLength": 1},
                    {
                        "type": "object",
                        "required": ["type"],
                        "properties": {
                            "type": {"type": "string"},
                            "why": {"type": "string"},
                        },
                    },
                ]
            },
        },
        "keywords": {
            "type": "object",
            "minProperties": 1,
            "additionalProperties": {
                "type": "array",
                "items": {"type": "string", "minLength": 1},
            },
        },
        "hs_codes": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["code"],
                "properties": {
                    "code": {"type": "string", "minLength": 1},
                    "applies_to": {"type": "string"},
                    "status": {
                        "type": "string",
                        "description": "必须为 candidate_needs_verification（候选，需核实）",
                    },
                    "note": {"type": "string"},
                },
            },
        },
        "exclusion_rules": {
            "type": "object",
            "required": ["types", "keywords"],
            "properties": {
                "types": {"type": "array", "items": {"type": "string"}},
                "keywords": {"type": "array", "items": {"type": "string"}},
                "self_names": {"type": "array", "items": {"type": "string"}},
            },
        },
        "sourcing_strategy": {"type": "string"},
        "notes": {"type": "string"},
    },
}

CLEANING_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "P2 名单清洗 / cleaning",
    "type": "object",
    "additionalProperties": True,
    "required": ["suggestions"],
    "properties": {
        "suggestions": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["company_name"],
                "properties": {
                    "lead_id": {"type": ["integer", "null"]},
                    "company_name": {"type": "string"},
                    "normalized_name": {"type": "string"},
                    "merge_with_lead_id": {"type": ["integer", "null"]},
                    "field_completions": {"type": "object"},
                    "dirty_flags": {"type": "array", "items": {"type": "string"}},
                    "notes": {"type": "string"},
                },
            },
        }
    },
}

FILTERING_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "AI 筛选 / filtering",
    "type": "object",
    "additionalProperties": True,
    "required": ["suggestions"],
    "properties": {
        "suggestions": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["company_name", "exclusion_flag", "reason"],
                "properties": {
                    "lead_id": {"type": ["integer", "null"]},
                    "company_name": {"type": "string"},
                    "exclusion_flag": {
                        "type": "string",
                        "enum": [
                            "none",
                            "peer_factory",
                            "freight_forwarder",
                            "customs_broker",
                            "b2c_only",
                            "unrelated",
                            "self",
                            "manual",
                        ],
                    },
                    "reason": {"type": "string"},
                    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                },
            },
        }
    },
}

RESEARCH_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "P3 背调卡 / research",
    "type": "object",
    "additionalProperties": True,
    "required": ["summary", "facts"],
    "properties": {
        "summary": {"type": "string"},
        "main_business": {"type": "string"},
        "sells_similar_products": {"type": "string", "enum": ["yes", "no", "unknown"]},
        "size_signals": {"type": "string"},
        "markets": {"type": "string"},
        "recent_activity": {"type": "string"},
        "purchase_signals": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["text", "source_url"],
                "properties": {
                    "text": {"type": "string"},
                    "source_url": {"type": "string"},
                },
            },
        },
        "risk_signals": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["text", "source_url"],
                "properties": {
                    "text": {"type": "string"},
                    "source_url": {"type": "string"},
                },
            },
        },
        "hook_candidates": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["text", "source_url"],
                "properties": {
                    "text": {"type": "string"},
                    "source_url": {"type": "string"},
                },
            },
        },
        "facts": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["text", "source_url"],
                "properties": {
                    "text": {"type": "string"},
                    "source_url": {"type": "string"},
                    "checked_at": {"type": "string"},
                },
            },
        },
    },
}

SCORING_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "P4 分层建议 / scoring",
    "type": "object",
    "additionalProperties": True,
    "required": ["tier", "reasons", "score_breakdown"],
    "properties": {
        "tier": {"type": "string", "enum": ["A", "B", "C", "excluded"]},
        "reasons": {"type": "array", "items": {"type": "string"}, "minItems": 1},
        "score_breakdown": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["dimension", "score", "reason"],
                "properties": {
                    "dimension": {"type": "string"},
                    "score": {"type": "number"},
                    "reason": {"type": "string"},
                },
            },
        },
    },
}

OUTREACH_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "P5/P6 开发信与跟进 / outreach",
    "type": "object",
    "additionalProperties": True,
    "required": ["subject_options", "body_en", "body_zh"],
    "properties": {
        "subject_options": {
            "type": "array",
            "minItems": 1,
            "items": {"type": "string"},
        },
        "body_en": {"type": "string", "minLength": 1},
        "body_zh": {"type": "string", "minLength": 1},
        "hook_text": {"type": "string"},
        "hook_source_url": {"type": "string"},
        "word_count": {"type": "integer", "minimum": 0},
        "follow_ups": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["round", "offset_days", "subject", "body_en", "body_zh"],
                "properties": {
                    "round": {"type": "integer", "enum": [1, 2, 3]},
                    "offset_days": {"type": "integer", "enum": [3, 7, 14]},
                    "subject": {"type": "string"},
                    "body_en": {"type": "string"},
                    "body_zh": {"type": "string"},
                },
            },
        },
    },
}

FOLLOW_UP_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "P6 跟进草稿",
    "type": "object",
    "additionalProperties": True,
    "required": ["rounds"],
    "properties": {
        "rounds": {
            "type": "array",
            "minItems": 3,
            "items": {
                "type": "object",
                "required": ["round", "offset_days", "subject", "body_en", "body_zh"],
                "properties": {
                    "round": {"type": "integer", "enum": [1, 2, 3]},
                    "offset_days": {"type": "integer", "enum": [3, 7, 14]},
                    "subject": {"type": "string"},
                    "body_en": {"type": "string"},
                    "body_zh": {"type": "string"},
                },
            },
        }
    },
}

NODE_SCHEMAS: dict[str, dict[str, Any]] = {
    "sourcing": SOURCING_SCHEMA,
    "cleaning": CLEANING_SCHEMA,
    "filtering": FILTERING_SCHEMA,
    "research": RESEARCH_SCHEMA,
    "scoring": SCORING_SCHEMA,
    "outreach": OUTREACH_SCHEMA,
}

TEMPLATE_SCHEMAS: dict[str, dict[str, Any]] = {
    "P1": SOURCING_SCHEMA,
    "P2": CLEANING_SCHEMA,
    "P3": RESEARCH_SCHEMA,
    "P4": SCORING_SCHEMA,
    "P5": OUTREACH_SCHEMA,
    "P6": FOLLOW_UP_SCHEMA,
}

AI_NODES = ("sourcing", "cleaning", "filtering", "research", "scoring", "outreach")
