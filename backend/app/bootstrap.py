"""应用启动时建表并写入默认模板与设置。"""

from __future__ import annotations

from .db import init_db
from .logging_setup import setup_logging
from .services.ai.templates import seed_prompt_templates
from .services.pipeline.outreach_templates import seed_outreach_templates
from .services.seed import (
    backfill_missing_seed_conflict_needles,
    backfill_missing_seed_supplier_country_tlds,
    ensure_example_seeds,
)
from .services.settings_store import bind_unbound_api_key, seed_default_settings


def bootstrap() -> None:
    setup_logging()
    init_db()
    seed_default_settings()
    seed_prompt_templates()
    seed_outreach_templates()
    ensure_example_seeds()
    backfill_missing_seed_conflict_needles()
    backfill_missing_seed_supplier_country_tlds()
    bind_unbound_api_key()
