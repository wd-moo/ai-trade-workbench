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
    profile_id INTEGER NOT NULL REFERENCES product_profiles(id) ON DELETE CASCADE,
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
}


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def _add_column(conn: sqlite3.Connection, table: str, name: str, decl: str) -> None:
    if name not in _columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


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
            profile_id INTEGER NOT NULL,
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
        CREATE UNIQUE INDEX IF NOT EXISTS idx_crm_customers_domain
            ON crm_customers(workspace_id, profile_id, domain)
            WHERE domain IS NOT NULL AND domain != '';
        CREATE INDEX IF NOT EXISTS idx_crm_customers_scope
            ON crm_customers(workspace_id, profile_id, stage);

        CREATE TABLE IF NOT EXISTS crm_activities (
            id INTEGER PRIMARY KEY,
            workspace_id TEXT NOT NULL DEFAULT 'default',
            profile_id INTEGER NOT NULL,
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
    conn.execute(
        "INSERT OR REPLACE INTO schema_meta(key, value) VALUES ('schema_version', '2')"
    )


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(db_path(), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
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
    from .services.seed import backfill_missing_seed_conflict_needles

    backfill_missing_seed_conflict_needles()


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
