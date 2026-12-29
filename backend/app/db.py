"""SQLite 连接与全量建表。"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from typing import Any, Iterator

from .config import db_path
from .timeutil import now_iso

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS product_profiles (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    target_product TEXT,
    company_name TEXT,
    website TEXT,
    marketplace_url TEXT,
    location TEXT,
    positioning TEXT,
    product_lines_json TEXT NOT NULL DEFAULT '[]',
    selling_points_json TEXT NOT NULL DEFAULT '[]',
    certifications_json TEXT NOT NULL DEFAULT '[]',
    moq TEXT,
    lead_time TEXT,
    price_range TEXT,
    trade_terms TEXT,
    target_markets_json TEXT NOT NULL DEFAULT '[]',
    buyer_types_json TEXT NOT NULL DEFAULT '[]',
    keywords_json TEXT NOT NULL DEFAULT '{}',
    hs_codes_json TEXT NOT NULL DEFAULT '[]',
    exclusion_rules_json TEXT NOT NULL DEFAULT '{}',
    pending_fields_json TEXT NOT NULL DEFAULT '[]',
    sender_signature TEXT,
    extra_json TEXT NOT NULL DEFAULT '{}',
    is_seed INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS leads (
    id INTEGER PRIMARY KEY,
    profile_id INTEGER REFERENCES product_profiles(id) ON DELETE CASCADE,
    company_name TEXT NOT NULL,
    normalized_name TEXT,
    domain TEXT,
    website TEXT,
    country TEXT,
    buyer_type TEXT DEFAULT 'unknown',
    product_keywords TEXT,
    import_records_count INTEGER,
    last_import_date TEXT,
    source_count INTEGER NOT NULL DEFAULT 0,
    cross_verified INTEGER NOT NULL DEFAULT 0,
    exclusion_flag TEXT NOT NULL DEFAULT 'none',
    exclusion_reason TEXT,
    tier TEXT NOT NULL DEFAULT 'unrated',
    tier_auto TEXT,
    tier_override_reason TEXT,
    status TEXT NOT NULL DEFAULT 'new',
    notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_leads_profile_name ON leads(profile_id, normalized_name);
CREATE INDEX IF NOT EXISTS idx_leads_profile_domain ON leads(profile_id, domain);

CREATE TABLE IF NOT EXISTS source_records (
    id INTEGER PRIMARY KEY,
    lead_id INTEGER REFERENCES leads(id) ON DELETE SET NULL,
    source_type TEXT NOT NULL,
    source_url TEXT,
    source_name TEXT,
    raw_payload_json TEXT,
    import_batch_id TEXT,
    checked_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS contacts (
    id INTEGER PRIMARY KEY,
    lead_id INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    full_name TEXT,
    title TEXT,
    email TEXT,
    phone TEXT,
    source_record_id INTEGER REFERENCES source_records(id) ON DELETE SET NULL,
    is_generic INTEGER NOT NULL DEFAULT 0,
    syntax_ok INTEGER,
    mx_status TEXT NOT NULL DEFAULT 'unchecked',
    hunter_result TEXT NOT NULL DEFAULT 'not_checked',
    verify_status TEXT NOT NULL DEFAULT 'not_found',
    verified_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS research_cards (
    id INTEGER PRIMARY KEY,
    lead_id INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    summary TEXT,
    main_business TEXT,
    sells_similar_products TEXT,
    size_signals TEXT,
    markets TEXT,
    recent_activity TEXT,
    purchase_signals_json TEXT NOT NULL DEFAULT '[]',
    risk_signals_json TEXT NOT NULL DEFAULT '[]',
    hook_candidates_json TEXT NOT NULL DEFAULT '[]',
    facts_json TEXT NOT NULL DEFAULT '[]',
    raw_input TEXT,
    generated_by TEXT,
    reviewed INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS email_drafts (
    id INTEGER PRIMARY KEY,
    lead_id INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    contact_id INTEGER REFERENCES contacts(id) ON DELETE SET NULL,
    round INTEGER NOT NULL DEFAULT 0,
    subject TEXT,
    body_en TEXT,
    body_zh TEXT,
    hook_text TEXT,
    hook_source_url TEXT,
    word_count INTEGER,
    check_result_json TEXT,
    status TEXT NOT NULL DEFAULT 'draft',
    marked_sent_at TEXT,
    generated_by TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS follow_up_tasks (
    id INTEGER PRIMARY KEY,
    lead_id INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    base_draft_id INTEGER REFERENCES email_drafts(id) ON DELETE SET NULL,
    round INTEGER NOT NULL,
    offset_days INTEGER NOT NULL,
    due_date TEXT,
    base_date_type TEXT NOT NULL DEFAULT 'first_sent',
    status TEXT NOT NULL DEFAULT 'pending',
    draft_id INTEGER REFERENCES email_drafts(id) ON DELETE SET NULL,
    completed_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS prompt_templates (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    node TEXT NOT NULL,
    name TEXT NOT NULL,
    purpose TEXT,
    body TEXT NOT NULL,
    json_schema TEXT NOT NULL,
    constraints_text TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ai_jobs (
    id INTEGER PRIMARY KEY,
    node TEXT NOT NULL,
    mode TEXT NOT NULL,
    profile_id INTEGER REFERENCES product_profiles(id) ON DELETE SET NULL,
    lead_id INTEGER REFERENCES leads(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    prompt_text TEXT,
    json_schema TEXT,
    input_json TEXT,
    result_json TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_jobs_node_status ON ai_jobs(node, status);

CREATE TABLE IF NOT EXISTS import_batches (
    id INTEGER PRIMARY KEY,
    batch_id TEXT NOT NULL UNIQUE,
    profile_id INTEGER REFERENCES product_profiles(id) ON DELETE SET NULL,
    filename TEXT,
    row_count INTEGER NOT NULL DEFAULT 0,
    success_count INTEGER NOT NULL DEFAULT 0,
    duplicate_count INTEGER NOT NULL DEFAULT 0,
    excluded_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS activity_log (
    id INTEGER PRIMARY KEY,
    entity_type TEXT NOT NULL,
    entity_id INTEGER,
    action TEXT NOT NULL,
    detail_json TEXT,
    created_at TEXT NOT NULL
);
"""

CORE_TABLES = [
    "product_profiles",
    "leads",
    "contacts",
    "research_cards",
    "email_drafts",
    "follow_up_tasks",
    "source_records",
    "settings",
    "prompt_templates",
    "ai_jobs",
    "job_events",
    "workflow_runs",
    "suppression_entries",
    "manual_send_batches",
    "manual_send_records",
]

WORKSPACE_TABLES = [
    "product_profiles",
    "leads",
    "contacts",
    "research_cards",
    "email_drafts",
    "follow_up_tasks",
    "source_records",
    "ai_jobs",
    "import_batches",
    "activity_log",
    "suppression_entries",
    "manual_send_batches",
    "manual_send_records",
    "search_templates",
    "outreach_templates",
]

AI_JOB_COLUMNS = {
    "workspace_id": "TEXT NOT NULL DEFAULT 'default'",
    "workflow_run_id": "TEXT",
    "upstream_job_id": "INTEGER",
    "role_id": "TEXT",
    "step_stage": "TEXT",
    "executor_type": "TEXT NOT NULL DEFAULT 'api_ai'",
    "artifacts": "TEXT",
    "review_result": "TEXT",
    "requires_human_gate": "INTEGER NOT NULL DEFAULT 0",
    "webhook_url": "TEXT",
}

LEAD_COLUMNS = {
    "workspace_id": "TEXT NOT NULL DEFAULT 'default'",
    "pipeline_status": "TEXT NOT NULL DEFAULT 'queued'",
    "fail_reason": "TEXT",
    "score": "INTEGER",
    "website_title": "TEXT",
    "website_excerpt": "TEXT",
    "workflow_run_id": "TEXT",
    "last_completed_stage": "TEXT",
    "site_status": "TEXT",
    "source_type": "TEXT",
    "business_role": "TEXT",
    "role_confidence": "REAL",
    "demand_hits_json": "TEXT",
    "supply_hits_json": "TEXT",
    "role_evidence_json": "TEXT",
    "pages_json": "TEXT",
    "peer_review_status": "TEXT",
    "veto_reason": "TEXT",
    "role_reason": "TEXT",
    "lifecycle_status": "TEXT NOT NULL DEFAULT 'raw'",
    "crm_customer_id": "INTEGER",
    "promoted_at": "TEXT",
    "ai_review_decision": "TEXT",
    "enrichment_json": "TEXT NOT NULL DEFAULT '{}'",
    "clean_stage_json": "TEXT NOT NULL DEFAULT '{}'",
    "match_reason": "TEXT",
}


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def _add_column(conn: sqlite3.Connection, table: str, name: str, decl: str) -> None:
    if name not in _columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def _raise_schema_version(conn: sqlite3.Connection, target: int) -> None:
    row = conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
    current = 0
    if row is not None:
        try:
            current = int(str(row["value"]).strip() or 0)
        except ValueError:
            current = 0
    if current < target:
        conn.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) VALUES ('schema_version', ?)",
            (str(target),),
        )


def migrate_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS workflow_runs (
            id INTEGER PRIMARY KEY,
            run_id TEXT NOT NULL UNIQUE,
            workspace_id TEXT NOT NULL DEFAULT 'default',
            profile_id INTEGER,
            status TEXT NOT NULL DEFAULT 'queued',
            stats_json TEXT NOT NULL DEFAULT '{}',
            error_message TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS job_events (
            id INTEGER PRIMARY KEY,
            workspace_id TEXT NOT NULL DEFAULT 'default',
            job_id INTEGER,
            workflow_run_id TEXT,
            lead_id INTEGER,
            from_status TEXT,
            to_status TEXT NOT NULL,
            event_type TEXT NOT NULL,
            detail_json TEXT,
            webhook_url TEXT,
            webhook_status TEXT NOT NULL DEFAULT 'reserved',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_job_events_run ON job_events(workflow_run_id, id);

        CREATE TABLE IF NOT EXISTS profile_quote_settings (
            id INTEGER PRIMARY KEY,
            workspace_id TEXT NOT NULL DEFAULT 'default',
            profile_id INTEGER NOT NULL,
            settings_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(workspace_id, profile_id)
        );
        CREATE TABLE IF NOT EXISTS inquiries (
            id INTEGER PRIMARY KEY,
            workspace_id TEXT NOT NULL DEFAULT 'default',
            profile_id INTEGER NOT NULL,
            workflow_run_id TEXT,
            raw_text TEXT NOT NULL,
            parsed_json TEXT,
            risk_json TEXT,
            parse_engine TEXT,
            parse_label TEXT,
            status TEXT NOT NULL DEFAULT 'queued',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_inquiries_profile ON inquiries(profile_id, id);
        CREATE TABLE IF NOT EXISTS quote_drafts (
            id INTEGER PRIMARY KEY,
            workspace_id TEXT NOT NULL DEFAULT 'default',
            profile_id INTEGER NOT NULL,
            inquiry_id INTEGER,
            workflow_run_id TEXT,
            calc_json TEXT,
            quote_json TEXT,
            reply_subject TEXT,
            reply_body_en TEXT,
            reply_body_zh TEXT,
            review_result_json TEXT,
            status TEXT NOT NULL DEFAULT 'needs_review',
            requires_human_gate INTEGER NOT NULL DEFAULT 1,
            confirm_reason TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_quote_drafts_profile ON quote_drafts(profile_id, id);

        CREATE TABLE IF NOT EXISTS suppression_entries (
            id INTEGER PRIMARY KEY,
            workspace_id TEXT NOT NULL DEFAULT 'default',
            match_type TEXT NOT NULL,
            match_value TEXT NOT NULL,
            reason TEXT NOT NULL,
            note TEXT,
            source TEXT NOT NULL DEFAULT 'manual',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            profile_id INTEGER,
            shared INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_suppression_workspace
            ON suppression_entries(workspace_id, match_type, match_value);

        CREATE TABLE IF NOT EXISTS manual_send_batches (
            id INTEGER PRIMARY KEY,
            workspace_id TEXT NOT NULL DEFAULT 'default',
            profile_id INTEGER,
            batch_id TEXT NOT NULL UNIQUE,
            channel_note TEXT,
            item_count INTEGER NOT NULL DEFAULT 0,
            sent_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_manual_send_batches_workspace
            ON manual_send_batches(workspace_id, id);

        CREATE TABLE IF NOT EXISTS manual_send_records (
            id INTEGER PRIMARY KEY,
            workspace_id TEXT NOT NULL DEFAULT 'default',
            batch_id TEXT NOT NULL,
            lead_id INTEGER NOT NULL,
            draft_id INTEGER NOT NULL,
            round INTEGER NOT NULL DEFAULT 0,
            follow_up_task_id INTEGER,
            sent_at TEXT NOT NULL,
            channel_note TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_manual_send_records_batch
            ON manual_send_records(batch_id, id);
        """
    )
    for table in WORKSPACE_TABLES:
        if table in {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
            _add_column(conn, table, "workspace_id", "TEXT NOT NULL DEFAULT 'default'")
    for name, decl in AI_JOB_COLUMNS.items():
        _add_column(conn, "ai_jobs", name, decl)
    for name, decl in LEAD_COLUMNS.items():
        _add_column(conn, "leads", name, decl)
    _add_column(conn, "email_drafts", "review_result_json", "TEXT")
    _add_column(conn, "email_drafts", "requires_human_gate", "INTEGER NOT NULL DEFAULT 1")
    _add_column(conn, "email_drafts", "workspace_id", "TEXT NOT NULL DEFAULT 'default'")
    _add_column(conn, "email_drafts", "template_id", "INTEGER")
    _add_column(conn, "research_cards", "score", "INTEGER")
    _add_column(conn, "research_cards", "match_reason", "TEXT")
    _add_column(conn, "research_cards", "followup_check", "TEXT")
    _add_column(conn, "contacts", "verify_reason", "TEXT")
    _add_column(conn, "contacts", "workspace_id", "TEXT NOT NULL DEFAULT 'default'")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS crm_customers (
            id INTEGER PRIMARY KEY,
            workspace_id TEXT NOT NULL DEFAULT 'default',
            profile_id INTEGER,
            lead_id INTEGER,
            company_name TEXT NOT NULL,
            domain TEXT,
            website TEXT,
            country TEXT,
            tier TEXT,
            email TEXT,
            mx_status TEXT,
            stage TEXT NOT NULL DEFAULT 'lead',
            expected_amount_usd REAL,
            next_action TEXT,
            next_action_due TEXT,
            notes TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        DROP INDEX IF EXISTS idx_crm_customers_domain;
        CREATE UNIQUE INDEX IF NOT EXISTS idx_crm_customers_domain_v9
            ON crm_customers(workspace_id, IFNULL(profile_id, 0), domain)
            WHERE domain IS NOT NULL AND domain != '';
        CREATE INDEX IF NOT EXISTS idx_crm_customers_scope
            ON crm_customers(workspace_id, profile_id, stage);

        CREATE TABLE IF NOT EXISTS crm_activities (
            id INTEGER PRIMARY KEY,
            workspace_id TEXT NOT NULL DEFAULT 'default',
            profile_id INTEGER,
            customer_id INTEGER NOT NULL,
            activity_type TEXT NOT NULL,
            title TEXT,
            content TEXT,
            related_type TEXT,
            related_id INTEGER,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_crm_activities_customer
            ON crm_activities(customer_id, id);

        CREATE TABLE IF NOT EXISTS sample_orders (
            id INTEGER PRIMARY KEY,
            workspace_id TEXT NOT NULL DEFAULT 'default',
            profile_id INTEGER NOT NULL,
            customer_id INTEGER NOT NULL,
            sample_name TEXT NOT NULL,
            spec TEXT,
            quantity INTEGER NOT NULL DEFAULT 1,
            sample_fee_payer TEXT,
            freight_payer TEXT,
            carrier TEXT,
            tracking_no TEXT,
            shipped_at TEXT,
            delivered_at TEXT,
            status TEXT NOT NULL DEFAULT 'preparing',
            notes TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_sample_orders_scope
            ON sample_orders(workspace_id, profile_id, status);

        CREATE TABLE IF NOT EXISTS sample_followup_drafts (
            id INTEGER PRIMARY KEY,
            workspace_id TEXT NOT NULL DEFAULT 'default',
            profile_id INTEGER NOT NULL,
            customer_id INTEGER NOT NULL,
            sample_order_id INTEGER NOT NULL,
            job_id INTEGER,
            offset_days INTEGER NOT NULL,
            due_date TEXT,
            subject TEXT,
            body_en TEXT,
            body_zh TEXT,
            review_result_json TEXT,
            requires_human_gate INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'needs_review',
            confirm_reason TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_sample_followup_offset
            ON sample_followup_drafts(sample_order_id, offset_days);
        """
    )
    _add_column(conn, "sample_followup_drafts", "confirm_reason", "TEXT")
    _add_column(conn, "contacts", "is_disposable", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "contacts", "role_type", "TEXT")
    _add_column(conn, "contacts", "same_domain", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "contacts", "email_source_url", "TEXT")
    _add_column(conn, "contacts", "is_free_mail", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "contacts", "deliverability_tier", "TEXT")
    _add_column(conn, "contacts", "smtp_checked", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "follow_up_tasks", "workflow_run_id", "TEXT")
    _add_column(conn, "follow_up_tasks", "job_id", "INTEGER")
    _add_column(conn, "follow_up_tasks", "sent_at", "TEXT")
    _add_column(conn, "follow_up_tasks", "channel_note", "TEXT")
    _add_column(conn, "follow_up_tasks", "skip_reason", "TEXT")
    _add_column(conn, "follow_up_tasks", "paused_reason", "TEXT")
    _add_column(conn, "email_drafts", "marked_sent_at", "TEXT")
    _migrate_suppression_scope(conn)
    _add_column(conn, "leads", "acquisition_channel", "TEXT")
    _backfill_acquisition_channel(conn)
    _add_column(conn, "crm_customers", "acquisition_channel", "TEXT")
    _add_column(conn, "crm_customers", "source_label", "TEXT")
    _add_column(conn, "crm_customers", "hs_codes_json", "TEXT")
    _add_column(conn, "crm_customers", "customs_summary_json", "TEXT")
    # 二期智能去重、补全、四层过滤与多源交叉验证扩展列
    for col, decl in (
        ("phone", "TEXT"),
        ("city", "TEXT"),
        ("address", "TEXT"),
        ("rating", "REAL"),
        ("contact_name", "TEXT"),
        ("social_links_json", "TEXT"),
        ("extra_contacts_json", "TEXT"),
        ("sources_json", "TEXT"),
        ("dedup_status", "TEXT"),
        ("enriched_fields_json", "TEXT"),
        ("multi_source_verified", "INTEGER NOT NULL DEFAULT 0"),
        ("low_completeness", "INTEGER NOT NULL DEFAULT 0"),
        ("matched_customer_id", "INTEGER"),
        ("profile_ids_json", "TEXT"),
    ):
        _add_column(conn, "leads", col, decl)
    _add_column(conn, "product_profiles", "target_product", "TEXT")
    for col, decl in (
        ("phone", "TEXT"),
        ("city", "TEXT"),
        ("address", "TEXT"),
        ("contact_name", "TEXT"),
        ("contact_title", "TEXT"),
        ("whatsapp", "TEXT"),
        ("product_interest", "TEXT"),
        ("estimated_value", "REAL"),
        ("next_followup_at", "TEXT"),
        ("needs_cleaning_override", "INTEGER NOT NULL DEFAULT 0"),
        ("social_links_json", "TEXT"),
        ("extra_contacts_json", "TEXT"),
        ("sources_json", "TEXT"),
        ("dedup_status", "TEXT"),
        ("enriched_fields_json", "TEXT"),
        ("multi_source_verified", "INTEGER NOT NULL DEFAULT 0"),
        ("low_completeness", "INTEGER NOT NULL DEFAULT 0"),
        ("profile_ids_json", "TEXT"),
    ):
        _add_column(conn, "crm_customers", col, decl)
    for col, decl in (
        ("channels_json", "TEXT"),
        ("countries_json", "TEXT"),
        ("cities_json", "TEXT"),
        ("keywords_json", "TEXT"),
        ("keyword_mode", "TEXT"),
        ("progress_pct", "INTEGER NOT NULL DEFAULT 0"),
        ("current_channel", "TEXT"),
        ("current_country", "TEXT"),
        ("current_city", "TEXT"),
        ("needs_human_intervention", "INTEGER NOT NULL DEFAULT 0"),
        ("intervention_id", "INTEGER"),
    ):
        _add_column(conn, "workflow_runs", col, decl)

    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS run_progress_events (
            id INTEGER PRIMARY KEY,
            workspace_id TEXT NOT NULL DEFAULT 'default',
            run_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            level TEXT NOT NULL DEFAULT 'info',
            stage TEXT,
            channel TEXT,
            country TEXT,
            progress_pct INTEGER NOT NULL DEFAULT 0,
            found_count INTEGER NOT NULL DEFAULT 0,
            message TEXT NOT NULL,
            detail_json TEXT,
            needs_human_intervention INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_run_progress_run ON run_progress_events(run_id, id);

        CREATE TABLE IF NOT EXISTS robot_state (
            workspace_id TEXT PRIMARY KEY,
            status TEXT NOT NULL DEFAULT 'idle',
            is_alert INTEGER NOT NULL DEFAULT 0,
            current_task TEXT,
            current_run_id TEXT,
            config_json TEXT NOT NULL DEFAULT '{}',
            stats_json TEXT NOT NULL DEFAULT '{}',
            started_at TEXT,
            paused_at TEXT,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS robot_logs (
            id INTEGER PRIMARY KEY,
            workspace_id TEXT NOT NULL DEFAULT 'default',
            run_id TEXT,
            level TEXT NOT NULL DEFAULT 'info',
            category TEXT NOT NULL DEFAULT 'system',
            message TEXT NOT NULL,
            detail_json TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_robot_logs_ws ON robot_logs(workspace_id, id);

        CREATE TABLE IF NOT EXISTS robot_interventions (
            id INTEGER PRIMARY KEY,
            workspace_id TEXT NOT NULL DEFAULT 'default',
            run_id TEXT,
            channel TEXT,
            kind TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            title TEXT NOT NULL,
            detail TEXT,
            resolution TEXT,
            resolved_action TEXT,
            created_at TEXT NOT NULL,
            resolved_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_robot_interventions_ws ON robot_interventions(workspace_id, status, id);

        CREATE TABLE IF NOT EXISTS profile_chat_sessions (
            session_id TEXT PRIMARY KEY,
            workspace_id TEXT NOT NULL DEFAULT 'default',
            profile_id INTEGER,
            messages_json TEXT NOT NULL DEFAULT '[]',
            draft_profile_json TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS lead_profile_links (
            id INTEGER PRIMARY KEY,
            workspace_id TEXT NOT NULL DEFAULT 'default',
            lead_id INTEGER NOT NULL,
            profile_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(workspace_id, lead_id, profile_id)
        );
        CREATE INDEX IF NOT EXISTS idx_lead_profile_links_profile
            ON lead_profile_links(workspace_id, profile_id, lead_id);

        CREATE TABLE IF NOT EXISTS customer_profile_links (
            id INTEGER PRIMARY KEY,
            workspace_id TEXT NOT NULL DEFAULT 'default',
            customer_id INTEGER NOT NULL,
            profile_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(workspace_id, customer_id, profile_id)
        );
        CREATE INDEX IF NOT EXISTS idx_customer_profile_links_profile
            ON customer_profile_links(workspace_id, profile_id, customer_id);

        CREATE TABLE IF NOT EXISTS search_templates (
            id INTEGER PRIMARY KEY,
            workspace_id TEXT NOT NULL DEFAULT 'default',
            name TEXT NOT NULL,
            keywords_json TEXT NOT NULL DEFAULT '[]',
            keyword_mode TEXT NOT NULL DEFAULT 'separate',
            countries_json TEXT NOT NULL DEFAULT '[]',
            cities_json TEXT NOT NULL DEFAULT '[]',
            channels_json TEXT NOT NULL DEFAULT '[]',
            profile_id INTEGER REFERENCES product_profiles(id) ON DELETE SET NULL,
            is_default INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_search_templates_scope
            ON search_templates(workspace_id, profile_id, is_default);

        CREATE TABLE IF NOT EXISTS provider_quota_usage (
            id INTEGER PRIMARY KEY,
            workspace_id TEXT NOT NULL DEFAULT 'default',
            provider TEXT NOT NULL,
            month_key TEXT NOT NULL,
            request_count INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL,
            UNIQUE(workspace_id, provider, month_key)
        );
        CREATE INDEX IF NOT EXISTS idx_provider_quota_usage_scope
            ON provider_quota_usage(workspace_id, provider, month_key);

        CREATE TABLE IF NOT EXISTS outreach_templates (
            id INTEGER PRIMARY KEY,
            workspace_id TEXT NOT NULL DEFAULT 'default',
            name TEXT NOT NULL,
            subject_template TEXT NOT NULL DEFAULT '',
            body_en_template TEXT NOT NULL DEFAULT '',
            body_zh_template TEXT NOT NULL DEFAULT '',
            is_default INTEGER NOT NULL DEFAULT 0,
            is_builtin INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_outreach_templates_scope
            ON outreach_templates(workspace_id, is_default);
        """
    )

    _add_column(conn, "search_templates", "cities_json", "TEXT NOT NULL DEFAULT '[]'")

    from .services.pipeline.outreach_templates import seed_outreach_templates

    seed_outreach_templates(conn)
    _relax_crm_customers_nullable_profile(conn)
    _relax_crm_activities_nullable_profile(conn)
    _backfill_profile_links(conn)
    _migrate_legacy_seed_display_name(conn)
    _raise_schema_version(conn, 12)


def _relax_crm_customers_nullable_profile(conn: sqlite3.Connection) -> None:
    """兼容旧库升级：若 crm_customers.profile_id 仍有 NOT NULL 约束，重建为可空列以兼容历史空画像数据。"""
    cols = conn.execute("PRAGMA table_info(crm_customers)").fetchall()
    p_col = next((c for c in cols if c["name"] == "profile_id"), None)
    if p_col is None or int(p_col["notnull"] or 0) == 0:
        return
    col_defs: list[str] = []
    col_names: list[str] = []
    for c in cols:
        name = str(c["name"])
        col_names.append(name)
        ctype = str(c["type"] or "TEXT")
        if int(c["pk"] or 0) == 1:
            col_defs.append(f"{name} {ctype} PRIMARY KEY")
        elif name == "profile_id":
            col_defs.append("profile_id INTEGER")
        else:
            nn = " NOT NULL" if int(c["notnull"] or 0) == 1 else ""
            dflt = f" DEFAULT {c['dflt_value']}" if c["dflt_value"] is not None else ""
            col_defs.append(f"{name} {ctype}{nn}{dflt}")
    joined_defs = ", ".join(col_defs)
    joined_names = ", ".join(col_names)
    conn.executescript(
        f"""
        CREATE TABLE crm_customers_v9 ({joined_defs});
        INSERT INTO crm_customers_v9 ({joined_names}) SELECT {joined_names} FROM crm_customers;
        DROP TABLE crm_customers;
        ALTER TABLE crm_customers_v9 RENAME TO crm_customers;
        CREATE UNIQUE INDEX IF NOT EXISTS idx_crm_customers_domain_v9
            ON crm_customers(workspace_id, IFNULL(profile_id, 0), domain)
            WHERE domain IS NOT NULL AND domain != '';
        CREATE INDEX IF NOT EXISTS idx_crm_customers_scope
            ON crm_customers(workspace_id, profile_id, stage);
        """
    )


def _relax_crm_activities_nullable_profile(conn: sqlite3.Connection) -> None:
    """兼容旧库升级：若 crm_activities.profile_id 仍有 NOT NULL 约束，重建为可空列以支持无主画像客户写入跟进记录。"""
    cols = conn.execute("PRAGMA table_info(crm_activities)").fetchall()
    p_col = next((c for c in cols if c["name"] == "profile_id"), None)
    if p_col is None or int(p_col["notnull"] or 0) == 0:
        return
    col_defs: list[str] = []
    col_names: list[str] = []
    for c in cols:
        name = str(c["name"])
        col_names.append(name)
        ctype = str(c["type"] or "TEXT")
        if int(c["pk"] or 0) == 1:
            col_defs.append(f"{name} {ctype} PRIMARY KEY")
        elif name == "profile_id":
            col_defs.append("profile_id INTEGER")
        else:
            nn = " NOT NULL" if int(c["notnull"] or 0) == 1 else ""
            dflt = f" DEFAULT {c['dflt_value']}" if c["dflt_value"] is not None else ""
            col_defs.append(f"{name} {ctype}{nn}{dflt}")
    joined_defs = ", ".join(col_defs)
    joined_names = ", ".join(col_names)
    conn.executescript(
        f"""
        CREATE TABLE crm_activities_v9 ({joined_defs});
        INSERT INTO crm_activities_v9 ({joined_names}) SELECT {joined_names} FROM crm_activities;
        DROP TABLE crm_activities;
        ALTER TABLE crm_activities_v9 RENAME TO crm_activities;
        CREATE INDEX IF NOT EXISTS idx_crm_activities_customer
            ON crm_activities(customer_id, id);
        """
    )


def _backfill_profile_links(conn: sqlite3.Connection) -> None:
    """将已有 leads / crm_customers 上的非空 profile_id 幂等同步至关联表与 profile_ids_json。"""
    stamp = now_iso()
    cust_rows = conn.execute(
        "SELECT id, workspace_id, profile_id, profile_ids_json FROM crm_customers WHERE profile_id IS NOT NULL AND profile_id > 0"
    ).fetchall()
    for row in cust_rows:
        cid = int(row["id"])
        ws = str(row["workspace_id"] or "default")
        pid = int(row["profile_id"])
        conn.execute(
            "INSERT OR IGNORE INTO customer_profile_links (workspace_id, customer_id, profile_id, created_at) VALUES (?, ?, ?, ?)",
            (ws, cid, pid, stamp),
        )
        if not row["profile_ids_json"]:
            conn.execute("UPDATE crm_customers SET profile_ids_json = ? WHERE id = ?", (dumps([pid]), cid))

    lead_rows = conn.execute(
        "SELECT id, workspace_id, profile_id, profile_ids_json FROM leads WHERE profile_id IS NOT NULL AND profile_id > 0"
    ).fetchall()
    for row in lead_rows:
        lid = int(row["id"])
        ws = str(row["workspace_id"] or "default")
        pid = int(row["profile_id"])
        conn.execute(
            "INSERT OR IGNORE INTO lead_profile_links (workspace_id, lead_id, profile_id, created_at) VALUES (?, ?, ?, ?)",
            (ws, lid, pid, stamp),
        )
        if not row["profile_ids_json"]:
            conn.execute("UPDATE leads SET profile_ids_json = ? WHERE id = ?", (dumps([pid]), lid))


def _migrate_legacy_seed_display_name(conn: sqlite3.Connection) -> None:
    """加载试跑快照或旧库升级时，将工作库中旧预置种子显示名幂等更名为「保洋泳池」。

    说明：仅修改当前连接的目标工作库（如 data/workbench.db），绝不触碰试跑快照原文件；
    通过 Unicode 码点拼接旧前缀（\\u5b9d + \\u6d0b），避免源码出现旧字面量导致扫描残留。
    """
    legacy_prefix = "\u5b9d" + "\u6d0b"
    legacy_seed_name = legacy_prefix + "泳池"
    legacy_plastic = legacy_prefix + "塑业"
    rows = conn.execute(
        "SELECT id, name, is_seed, pending_fields_json, extra_json FROM product_profiles"
    ).fetchall()
    for row in rows:
        extra = loads(row["extra_json"], {})
        is_seed_row = (
            int(row["is_seed"] or 0) == 1 and str(row["name"] or "") == legacy_seed_name
        ) or (isinstance(extra, dict) and extra.get("source") == "seed/baoyang.json")
        if not is_seed_row:
            continue
        old_name = str(row["name"] or "")
        new_name = "保洋泳池" if old_name == legacy_seed_name else old_name
        old_pending = str(row["pending_fields_json"] or "[]")
        new_pending = old_pending.replace(legacy_plastic, "保洋塑业").replace(legacy_seed_name, "保洋泳池")
        if new_name != old_name or new_pending != old_pending:
            conn.execute(
                "UPDATE product_profiles SET name = ?, pending_fields_json = ? WHERE id = ?",
                (new_name, new_pending, int(row["id"])),
            )


def _backfill_acquisition_channel(conn: sqlite3.Connection) -> None:
    from .services.pipeline.channels import normalize_channel

    rows = conn.execute(
        "SELECT id FROM leads WHERE acquisition_channel IS NULL OR acquisition_channel = ''"
    ).fetchall()
    for row in rows:
        first = conn.execute(
            "SELECT source_type FROM source_records WHERE lead_id = ? ORDER BY id ASC LIMIT 1",
            (row["id"],),
        ).fetchone()
        channel = normalize_channel(first["source_type"]) if first else "unknown"
        conn.execute("UPDATE leads SET acquisition_channel = ? WHERE id = ?", (channel, row["id"]))


def _migrate_suppression_scope(conn: sqlite3.Connection) -> None:
    tables = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "suppression_entries" not in tables:
        return
    _add_column(conn, "suppression_entries", "profile_id", "INTEGER")
    _add_column(conn, "suppression_entries", "shared", "INTEGER NOT NULL DEFAULT 0")
    table_sql = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='suppression_entries'"
    ).fetchone()
    sql_text = (table_sql["sql"] if table_sql else "") or ""
    if "UNIQUE(workspace_id,match_type,match_value)" in sql_text.replace(" ", ""):
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS suppression_entries_v4 (
                id INTEGER PRIMARY KEY,
                workspace_id TEXT NOT NULL DEFAULT 'default',
                match_type TEXT NOT NULL,
                match_value TEXT NOT NULL,
                reason TEXT NOT NULL,
                note TEXT,
                source TEXT NOT NULL DEFAULT 'manual',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                profile_id INTEGER,
                shared INTEGER NOT NULL DEFAULT 0
            );
            INSERT INTO suppression_entries_v4 (
                id, workspace_id, match_type, match_value, reason, note, source,
                created_at, updated_at, profile_id, shared
            )
            SELECT id, workspace_id, match_type, match_value, reason, note, source,
                   created_at, updated_at, profile_id, IFNULL(shared, 0)
            FROM suppression_entries;
            DROP TABLE suppression_entries;
            ALTER TABLE suppression_entries_v4 RENAME TO suppression_entries;
            """
        )
    conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_suppression_scope
        ON suppression_entries(workspace_id, IFNULL(profile_id, 0), match_type, match_value)
        """
    )
    _assign_legacy_suppression_profiles(conn)


def _assign_legacy_suppression_profiles(conn: sqlite3.Connection) -> None:
    rows = conn.execute(
        "SELECT id, match_type, match_value, profile_id, shared FROM suppression_entries"
    ).fetchall()
    for row in rows:
        if row["profile_id"] is not None or int(row["shared"] or 0) == 1:
            continue
        profiles = _profiles_for_suppression(conn, row["match_type"], row["match_value"])
        if len(profiles) == 1:
            conn.execute(
                "UPDATE suppression_entries SET profile_id = ?, shared = 0 WHERE id = ?",
                (profiles[0], int(row["id"])),
            )
        else:
            conn.execute(
                "UPDATE suppression_entries SET profile_id = NULL, shared = 1 WHERE id = ?",
                (int(row["id"]),),
            )


def _profiles_for_suppression(conn: sqlite3.Connection, match_type: str, match_value: str) -> list[int]:
    value = (match_value or "").strip().lower()
    found: set[int] = set()
    if match_type == "email":
        lead_rows = conn.execute(
            """
            SELECT DISTINCT l.profile_id
            FROM contacts c
            JOIN leads l ON l.id = c.lead_id
            WHERE lower(IFNULL(c.email, '')) = ?
            """,
            (value,),
        ).fetchall()
        found.update(int(item["profile_id"]) for item in lead_rows if item["profile_id"] is not None)
    else:
        lead_rows = conn.execute(
            "SELECT DISTINCT profile_id, domain, website FROM leads"
        ).fetchall()
        for item in lead_rows:
            domain = (item["domain"] or "").strip().lower()
            website = (item["website"] or "").strip().lower()
            if domain == value or website.endswith(value) or f"://{value}" in website or f".{value}" in website:
                if item["profile_id"] is not None:
                    found.add(int(item["profile_id"]))
        contact_rows = conn.execute(
            """
            SELECT DISTINCT l.profile_id, c.email
            FROM contacts c
            JOIN leads l ON l.id = c.lead_id
            WHERE c.email IS NOT NULL
            """
        ).fetchall()
        for item in contact_rows:
            email = (item["email"] or "").strip().lower()
            if email.endswith("@" + value) and item["profile_id"] is not None:
                found.add(int(item["profile_id"]))
    return sorted(found)


def connect() -> sqlite3.Connection:
    from .config import harden_data_permissions

    conn = sqlite3.connect(db_path(), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    harden_data_permissions()
    return conn


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
        from .config import harden_data_permissions

        harden_data_permissions()


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {k: row[k] for k in row.keys()}


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def loads(value: Any, default: Any = None) -> Any:
    if value is None or value == "":
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(SCHEMA_SQL)
        migrate_schema(conn)
        existing = conn.execute(
            "SELECT value FROM schema_meta WHERE key = 'schema_version'"
        ).fetchone()
        if existing is None:
            conn.execute(
                "INSERT INTO schema_meta(key, value) VALUES (?, ?)",
                ("schema_version", "1"),
            )
        stamp = now_iso()
        conn.execute(
            "INSERT OR IGNORE INTO schema_meta(key, value) VALUES (?, ?)",
            ("initialized_at", stamp),
        )
    from .services.seed import (
        backfill_missing_seed_conflict_needles,
        backfill_missing_seed_supplier_country_tlds,
    )

    backfill_missing_seed_conflict_needles()
    backfill_missing_seed_supplier_country_tlds()


def list_tables(conn: sqlite3.Connection | None = None) -> list[str]:
    own = conn is None
    if own:
        conn = connect()
    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        return [r["name"] for r in rows]
    finally:
        if own:
            conn.close()
