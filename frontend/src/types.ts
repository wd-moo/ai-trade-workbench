export type JsonMap = Record<string, unknown>;

export interface ProductLine {
  name: string;
  zh?: string;
  features?: string[];
  count_on_site?: number;
  source?: string;
}

export interface SellingPoint {
  text: string;
  source?: string;
  url?: string;
  status?: string;
  note?: string;
}

export interface Certification {
  name: string;
  source?: string;
  status?: string;
}

export interface TargetMarket {
  market: string;
  priority?: number;
  source?: string;
  reason?: string;
}

export interface HsCode {
  code: string;
  applies_to?: string;
  status?: string;
  note?: string;
}

export interface ExclusionRules {
  types?: string[];
  keywords?: string[];
  self_names?: string[];
}

export interface ConflictItem {
  field: string;
  index?: number;
  label: string;
  title: string;
  detail?: string;
  note?: string;
}

export interface CompletenessWarning {
  field: string;
  message: string;
  affects?: string;
}

export interface Completeness {
  ready: boolean;
  missing: string[];
  warnings: CompletenessWarning[];
  needs_signature_before_send?: boolean;
}

export interface Profile {
  id: number;
  name: string;
  target_product?: string;
  normalized_target_product?: string;
  company_name: string;
  website: string;
  marketplace_url: string;
  location: string;
  positioning: string;
  product_lines: ProductLine[];
  selling_points: SellingPoint[];
  certifications: Certification[];
  moq: string;
  lead_time: string;
  price_range: string;
  trade_terms: string;
  target_markets: TargetMarket[];
  buyer_types: string[];
  keywords: Record<string, string[]>;
  hs_codes: HsCode[];
  exclusion_rules: ExclusionRules;
  pending_fields: string[];
  sender_signature: string;
  extra: JsonMap;
  is_seed: number;
  created_at: string;
  updated_at: string;
  conflict_items: ConflictItem[];
  pending_tags: string[];
  completeness?: Completeness;
  display_label?: string;
  linked_customer_count?: number;
  linked_lead_count?: number;
  associated_leads_count?: number;
  customer_count?: number;
  lead_count?: number;
}

export interface ProfileChatMessage {
  role: "user" | "assistant";
  content: string;
}

export interface ProfileAssistantChatRequest {
  session_id?: string | null;
  message?: string | null;
  messages?: ProfileChatMessage[] | null;
  current_profile?: Partial<Profile> | null;
  draft_profile?: Partial<Profile> | null;
  profile_id?: number | null;
  mode?: string | null;
}

export interface ProfileAssistantChatResponse {
  session_id: string;
  reply: string;
  next_step: string;
  next_question: string;
  completion_pct: number;
  completed_steps: string[];
  missing_steps: string[];
  is_complete: boolean;
  extracted_in_turn: string[];
  engine: string;
  draft_profile: Partial<Profile>;
  messages: ProfileChatMessage[];
  auto_send: boolean;
}

export interface WebAiTarget {
  id: string;
  name: string;
  url: string;
  enabled: boolean;
}

export interface AiModeMeta {
  code: "A" | "B" | "C";
  id: string;
  value: string;
  aliases?: string[];
  number?: number;
  badge: string;
  name: string;
  title: string;
  summary: string;
  available: boolean;
  configured: boolean;
  requires_api_key: boolean;
}

export interface ProviderQuotaInfo {
  provider: string;
  configured: boolean;
  key_masked: string;
  month_key: string;
  monthly_requests: number;
  monthly_used: number;
  total_requests: number;
  total_used: number;
  free_quota_limit: number | null;
  free_quota_remaining: number | null;
  quota_period: string;
  is_free_source: boolean;
  login_configured?: boolean;
  login_masked?: string;
  password_configured?: boolean;
  password_masked?: string;
}

export interface GosomInstallStatus {
  ready: boolean;
  path_label?: string;
  install_hint?: string;
}

export interface GoogleMapsConfig {
  priority: string[];
  gmaps_provider_priority: string[];
  free_quota_defaults: {
    serper: number;
    serpapi: number;
  };
  quota_limits: Record<string, number>;
  quotas: Record<string, ProviderQuotaInfo>;
  credentials: {
    serper_api_key_configured: boolean;
    serper_api_key_masked: string;
    serpapi_api_key_configured: boolean;
    serpapi_api_key_masked: string;
    dataforseo_configured: boolean;
    dataforseo_login_configured: boolean;
    dataforseo_login_masked: string;
    dataforseo_password_configured: boolean;
    dataforseo_password_masked: string;
  };
  browser_rpa: {
    id: string;
    status: string;
    enabled: boolean;
    default_enabled: boolean;
    note: string;
  };
  gosom?: GosomInstallStatus;
  auto_send: boolean;
}

export interface SearchTemplate {
  id: number;
  name: string;
  keywords: string[];
  keyword_mode: string;
  countries: string[];
  cities: string[];
  city?: string;
  channels: string[];
  profile_id: number | null;
  is_default: boolean;
  created_at?: string;
  updated_at?: string;
}

export interface Settings {
  ai_mode: "A" | "B" | "C" | "local_cli";
  ai_mode_code?: "A" | "B" | "C";
  ai_mode_display?: string;
  ai_modes?: AiModeMeta[];
  web_ai_targets: WebAiTarget[];
  default_web_ai_id: string;
  api_provider: string;
  api_base_url: string;
  api_model: string;
  api_key_masked: string;
  api_key_set: boolean;
  hunter_key_masked: string;
  hunter_key_set: boolean;
  serper_api_key_masked?: string;
  serper_api_key_set?: boolean;
  serper_api_key_configured?: boolean;
  serpapi_api_key_masked?: string;
  serpapi_api_key_set?: boolean;
  serpapi_api_key_configured?: boolean;
  dataforseo_configured?: boolean;
  dataforseo_login_masked?: string;
  dataforseo_login_configured?: boolean;
  dataforseo_password_masked?: string;
  dataforseo_password_configured?: boolean;
  cli_name: string;
  cli_path: string;
  local_cli_provider: string;
  local_cli_model: string;
  local_cli_timeout_sec: number;
  local_cli_custom_paths: Record<string, string>;
  follow_up_schedule_days: number[];
  current_profile_id: number | null;
  mode_c_available: boolean;
  mode_c_note: string;
  module_toggles?: Record<string, boolean>;
  noise_filter_domains?: string[];
  gmaps_scraper_cli_path?: string;
  gmaps_provider_priority?: string[];
  gmaps_quota_limits?: Record<string, number>;
  gmaps_quotas?: Record<string, ProviderQuotaInfo>;
  rpa_channels_enabled?: boolean;
}

export interface ModuleConfigItem {
  id: string;
  key: string;
  name: string;
  description: string;
  group: string;
  routes: string[];
  order: number;
  default_enabled: boolean;
  locked: boolean;
  is_sub_feature: boolean;
  parent_module: string | null;
  nav_visible: boolean;
  embed_in: string | null;
  tab_parent: string | null;
  enabled: boolean;
}

export interface ModulesConfigResponse {
  items: ModuleConfigItem[];
  modules: Record<string, boolean>;
  enabled_map: Record<string, boolean>;
}

export interface PromptTemplate {
  code: string;
  node: string;
  name: string;
  purpose: string;
  body: string;
  json_schema: JsonMap;
  constraints_text: string;
  updated_at: string;
}

export interface Dashboard {
  app: string;
  version: string;
  current_profile: Profile | null;
  profile_count: number;
  follow_up_due_today: number;
  follow_up_overdue?: number;
  follow_up_due_on_today?: number;
  follow_up_upcoming?: number;
  ai_mode: string;
  ai_mode_code?: string;
  data_dir_ephemeral?: boolean;
  compliance: { auto_send: boolean; note: string };
  needs_profile?: boolean;
  completeness?: Completeness | null;
}

export interface Contact {
  id: number;
  full_name?: string | null;
  email?: string | null;
  mx_status?: string;
  verify_status?: string;
  verify_reason?: string;
  syntax_ok?: number;
  is_generic?: number;
  is_disposable?: number;
  role_type?: string;
  same_domain?: number;
  email_source_url?: string;
  deliverability_tier?: string;
  smtp_checked?: number;
}

export interface LeadPage {
  url?: string;
  title?: string;
  text?: string;
  status?: string;
}

export interface RoleEvidence {
  side?: string;
  term?: string;
  url?: string;
  snippet?: string;
}

export interface ResearchCard {
  summary?: string;
  main_business?: string;
  match_reason?: string;
  score?: number;
  facts?: { text?: string; source_url?: string }[];
}

export interface Draft {
  id: number;
  round: number;
  subject?: string;
  body_en?: string;
  body_zh?: string;
  status?: string;
}

export type DedupStatus =
  | "new"
  | "merged_enriched"
  | "duplicate_unchanged"
  | "suppressed_skipped";

export interface DedupCounts {
  new: number;
  merged_enriched: number;
  duplicate_unchanged: number;
  suppressed_skipped: number;
  multi_source_verified: number;
  low_completeness?: number;
  noise_filtered?: number;
}

export type LeadLifecycleStatus =
  | "raw"
  | "cleaning"
  | "needs_review"
  | "ready"
  | "promoted"
  | "rejected";

export interface Lead {
  id: number;
  profile_id?: number | null;
  profile_ids?: number[];
  profile_names?: string[];
  target_product?: string;
  target_products?: string[];
  normalized_target_product?: string;
  company_name: string;
  website: string;
  domain?: string;
  country?: string;
  city?: string;
  phone?: string;
  email?: string;
  address?: string;
  contact_name?: string;
  product_keywords?: string;
  matched_keyword?: string;
  purchase_signals?: string[];
  purchase_signal_score?: number | null;
  notes?: string;
  social_links?: string[];
  exclusion_flag?: string;
  exclusion_reason?: string;
  pipeline_status: string;
  lifecycle_status?: LeadLifecycleStatus | string;
  ai_review_decision?: string | null;
  enrichment?: JsonMap | null;
  clean_stage?: JsonMap | null;
  last_completed_stage?: string;
  fail_reason?: string | null;
  tier?: string;
  score?: number | null;
  match_reason?: string;
  website_title?: string;
  website_excerpt?: string;
  contacts?: Contact[];
  research?: ResearchCard | null;
  drafts?: Draft[];
  site_status?: string;
  source_type?: string;
  business_role?: string;
  role_confidence?: number;
  role_reason?: string;
  demand_hits?: RoleEvidence[];
  supply_hits?: RoleEvidence[];
  role_evidence?: RoleEvidence[];
  pages?: LeadPage[];
  peer_review_status?: string;
  veto_reason?: string;
  status?: string;
  acquisition_channel?: string;
  acquisition_channel_label?: string;
  sources?: string[];
  source_note?: string;
  dedup_status?: DedupStatus | string;
  multi_source_verified?: boolean | number;
  low_completeness?: boolean | number;
  enriched_fields?: string[];
  matched_customer_id?: number | null;
  crm_customer_id?: number | null;
  in_crm?: boolean;
  promoted_at?: string | null;
  workflow_run_id?: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface LeadsQueryResponse {
  items: Lead[];
  total?: number;
  stats?: PipelineStats;
  run_scope?: string;
  selected_run_id?: string | null;
  needs_profile?: boolean;
  product_groups?: { product_key: string; product_label: string; count: number; profile_ids: number[] }[];
  auto_send?: boolean;
}

export interface LeadImportResult {
  created: number;
  duplicates: number;
  merged_enriched?: number;
  duplicate_unchanged?: number;
  suppressed_skipped?: number;
  noise_filtered?: number;
  multi_source_verified?: number;
  lead_ids: number[];
  input_count?: number;
  items?: Lead[];
  requires_human_gate?: boolean;
  auto_send?: boolean;
}

export interface LeadCleanEnrichResult {
  processed: number;
  counts: { ready?: number; needs_review?: number; rejected?: number };
  dedup_merged_count: number;
  enable_ai_deep: boolean;
  llm_calls: number;
  lead_ids: number[];
  skipped_promoted: number[];
  missing_ids: number[];
  items: Lead[];
  selected_modules?: string[];
  requires_human_gate: boolean;
  auto_send: boolean;
}

export interface LeadPromoteResult {
  selected_count: number;
  created_count: number;
  merged_count: number;
  skipped_count: number;
  promoted: number;
  created_customers: number;
  merged_customers: number;
  promoted_lead_ids: number[];
  customer_ids: number[];
  already_promoted: number[];
  ineligible: { lead_id: number; lifecycle_status: string; reason: string }[];
  missing_ids: number[];
  items: Lead[];
  requires_human_gate: boolean;
  auto_send: boolean;
}

export interface LeadAnalyticsHistoryItem {
  run_id: string;
  profile_id?: number | null;
  status?: string;
  created_at?: string;
  searched_at?: string;
  keywords: string[];
  keyword_mode?: string;
  countries: string[];
  cities: string[];
  channels: string[];
  raw_count: number;
  cleaned_count: number;
  valid_email_count: number;
  promoted_count: number;
  effective_rate_pct: number;
}

export interface LeadsAnalyticsSummary {
  total_runs: number;
  total_leads: number;
  raw_count: number;
  uncleaned_count: number;
  cleaned_count: number;
  rejected_count: number;
  valid_email_count: number;
  promoted_count: number;
  effective_rate_pct: number;
  cleaning_pass_rate_pct: number;
  valid_email_rate_pct: number;
  promotion_rate_pct: number;
}

export interface LeadsAnalyticsResponse {
  history: LeadAnalyticsHistoryItem[];
  runs: LeadAnalyticsHistoryItem[];
  summary: LeadsAnalyticsSummary;
  overall: LeadsAnalyticsSummary;
  auto_send: boolean;
}

export interface PeerReviewItem {
  lead_id: number;
  company_name: string;
  website: string;
  business_role?: string;
  role_confidence?: number;
  role_reason?: string;
  role_evidence?: RoleEvidence[];
  demand_hits?: RoleEvidence[];
  supply_hits?: RoleEvidence[];
  pages?: LeadPage[];
  tier?: string;
  score?: number | null;
}

export interface PipelineStats {
  fetched?: number;
  lead_count: number;
  after_filter: number;
  excluded?: number;
  emails_found?: number;
  mx_ok: number;
  workflow_run_id?: string | null;
  scope?: string;
  tiers: Record<string, number>;
  review_block: number;
  review_flag: number;
  review_pass: number;
  failed: number;
  needs_review: number;
  isolated_failures?: number;
  suppressed_skipped?: number;
  merged_enriched?: number;
  duplicate_unchanged?: number;
  multi_source_verified?: number;
  auto_send: boolean;
}

export interface WorkflowRun {
  run_id: string;
  profile_id?: number | null;
  status: string;
  error_message?: string | null;
  progress_pct?: number;
  current_channel?: string;
  current_country?: string;
  current_city?: string;
  channels?: string[];
  countries?: string[];
  cities?: string[];
  keywords?: string[];
  keyword_mode?: string;
  needs_human_intervention?: boolean;
  intervention_id?: number | null;
  stats?: PipelineStats;
  created_at?: string;
  updated_at?: string;
}

export interface RunProgressEvent {
  id: number;
  run_id: string;
  seq: number;
  level: string;
  stage: string;
  channel: string;
  country: string;
  progress_pct: number;
  found_count: number;
  message: string;
  detail?: JsonMap | null;
  needs_human_intervention: boolean;
  created_at: string;
}

export interface RunProgress {
  run_id: string;
  status: string;
  progress_pct: number;
  current_channel: string;
  current_country: string;
  current_city?: string;
  channels: string[];
  countries: string[];
  cities?: string[];
  found_count: number;
  needs_human_intervention: boolean;
  intervention_id?: number | null;
  stats: PipelineStats;
  events: RunProgressEvent[];
  latest_seq: number;
  auto_send: boolean;
}

export interface SkippedRecord {
  company_name?: string;
  website?: string;
  domain?: string;
  email?: string;
  reason?: string;
  dedup_status?: string;
  channel?: string;
}

export interface LatestRunResults {
  run: WorkflowRun | null;
  run_id: string | null;
  status?: string;
  channels?: string[];
  countries?: string[];
  needs_human_intervention: boolean;
  intervention_id?: number | null;
  dedup_counts: DedupCounts;
  items: Lead[];
  total: number;
  skipped_records?: SkippedRecord[];
  auto_send: boolean;
}

export interface PipelineOverview {
  profile: Profile | null;
  stats: PipelineStats;
  runs: WorkflowRun[];
  leads: Lead[];
  compliance: { auto_send: boolean; note: string };
  review_label?: string;
  run_scope?: string;
  selected_run_id?: string | null;
  needs_profile?: boolean;
  completeness?: Completeness | null;
}

export interface PluggableChannel {
  id: string;
  name: string;
  category: string;
  requires_api_key: boolean;
  configured: boolean;
  status: "ready" | "needs_config" | "needs_install" | "pending";
  enabled?: boolean;
  ui_status?: string;
  placeholder?: boolean;
  quality_note: string;
  recommended: boolean;
  config_hint: string;
  install_guide?: JsonMap;
}

export interface ReviewFlag {
  code: string;
  label: string;
  detail?: string;
}

export interface ReviewItem {
  lead_id: number;
  draft_id: number;
  round?: number;
  total_rounds?: number;
  progress_label?: string;
  template_id?: number | null;
  company_name: string;
  website: string;
  country?: string;
  summary?: string;
  match_reason?: string;
  score?: number | null;
  tier?: string;
  email?: string | null;
  mx_status?: string;
  verify_status?: string;
  verify_reason?: string;
  deliverability_tier?: string;
  review_result?: {
    decision?: string;
    review_status?: string;
    summary?: string;
    flags?: ReviewFlag[];
    review_engine?: string;
    review_label?: string;
  } | null;
  review_label?: string;
  requires_human_gate?: boolean;
  auto_send?: boolean;
  status?: string;
  subject?: string;
  body_en?: string;
  body_zh?: string;
  website_title?: string;
  website_excerpt?: string;
  follow_ups?: Draft[];
}

export interface SenderEmailConfig {
  display_name: string;
  sender_name?: string;
  email: string;
  email_address?: string;
  smtp_host: string;
  smtp_port: number;
  smtp_tls: boolean;
  use_tls?: boolean;
  smtp_ssl: boolean;
  smtp_username: string;
  smtp_password_configured: boolean;
  smtp_password_set?: boolean;
  smtp_password_masked: string;
  configured: boolean;
  auto_send: false;
  requires_human_gate: true;
}

export interface OutreachTemplateVariable {
  key: string;
  token: string;
  label: string;
}

export interface OutreachTemplate {
  id: number;
  workspace_id?: string;
  name: string;
  subject_template: string;
  body_en_template: string;
  body_zh_template: string;
  is_default: boolean;
  is_builtin: boolean;
  created_at?: string;
  updated_at?: string;
}

export interface OutreachTemplatesResponse {
  items: OutreachTemplate[];
  variables: OutreachTemplateVariable[];
  requires_human_gate: boolean;
  auto_send: boolean;
}

export interface OutreachGenerateResponse {
  generated: number;
  skipped?: number;
  template_id?: number | null;
  template_name?: string;
  draft_ids?: number[];
  items?: ReviewItem[];
  requires_human_gate: boolean;
  auto_send: boolean;
}

export interface CrmCustomer {
  id: number;
  profile_id: number | null;
  profile_ids?: number[];
  profile_names?: string[];
  target_product?: string;
  target_products?: string[];
  lead_id?: number | null;
  company_name: string;
  domain?: string;
  website?: string;
  country?: string;
  city?: string;
  phone?: string;
  whatsapp?: string;
  address?: string;
  contact_name?: string;
  contact_title?: string;
  product_interest?: string;
  tier?: string;
  email?: string;
  mx_status?: string;
  has_email?: boolean;
  outreach_status?: string;
  needs_cleaning?: boolean;
  stage: string;
  source_channel?: string;
  source_label?: string;
  acquisition_channel?: string;
  acquisition_channel_label?: string;
  sources?: string[];
  source_note?: string;
  dedup_status?: DedupStatus | string;
  multi_source_verified?: boolean | number;
  low_completeness?: boolean | number;
  enriched_fields?: string[];
  estimated_value?: number | null;
  expected_amount_usd?: number | null;
  next_action?: string;
  next_action_due?: string;
  next_followup_at?: string;
  notes?: string;
  created_at?: string;
  updated_at?: string;
}

export interface CrmAnalyticsResponse {
  selected_profile_id: number | null;
  profile_scope: string;
  total_customers: number;
  won_count: number;
  won_rate: number;
  expected_amount_usd: number;
  country_distribution: {
    country: string;
    count: number;
    won_count: number;
    expected_amount_usd: number;
    share_pct: number;
    won_rate: number;
  }[];
  stage_funnel: {
    total: number;
    counts: Record<string, number>;
    amounts: Record<string, number>;
    stages: {
      stage: string;
      label: string;
      count: number;
      amount_usd: number;
      share_pct: number;
    }[];
    conversions: { from: string; to: string; from_label: string; to_label: string; rate: number }[];
    won_rate: number;
    expected_amount_usd: number;
  };
  tier_distribution: {
    tier: string;
    count: number;
    share_pct: number;
    won_count: number;
    won_rate: number;
    expected_amount_usd: number;
  }[];
  tier_counts: Record<string, number>;
  source_channel_conversion: {
    source_channel: string;
    label: string;
    total: number;
    contacted_or_beyond: number;
    replied_or_beyond: number;
    won_count: number;
    expected_amount_usd: number;
    contact_rate: number;
    reply_rate: number;
    won_rate: number;
  }[];
  profile_comparison: {
    profile_id: number | null;
    profile_name: string;
    customer_count: number;
    lead_count: number;
    tier_a_count: number;
    contacted_or_beyond: number;
    replied_or_beyond: number;
    won_count: number;
    contact_rate: number;
    won_rate: number;
    expected_amount_usd: number;
  }[];
  recent_activity_trend: {
    date: string;
    count: number;
    by_type: Record<string, number>;
  }[];
  requires_human_gate: boolean;
  auto_send: boolean;
}

export interface CrmFunnel {
  total: number;
  counts: Record<string, number>;
  amounts: Record<string, number>;
  stages: { stage: string; label: string; count: number; amount_usd: number }[];
  conversions: { from: string; to: string; from_label: string; to_label: string; rate: number }[];
  won_rate: number;
  expected_amount_usd: number;
  overdue: { id: number; company_name: string; stage: string; next_action?: string; next_action_due?: string }[];
  overdue_count: number;
  auto_send: boolean;
}

export interface CrmOverview {
  profile: Profile | null;
  customers: CrmCustomer[];
  funnel: CrmFunnel;
  profile_scope?: "all" | "profile" | "current";
  selected_profile_id?: number | null;
  needs_profile?: boolean;
  compliance: { auto_send: boolean; note: string };
}

export interface CrmImportCustomsResult {
  ok?: boolean;
  source_label: string;
  input_rows: number;
  merged_groups: number;
  created: number;
  updated: number;
  skipped_rows: number;
  suppressed_skipped: number;
  customer_ids: number[];
  lead_ids?: number[];
  target?: "lead_pool" | "crm" | string;
  groups?: {
    buyer_name?: string;
    hs_code?: string;
    shipment_count?: number;
    total_amount_usd?: number;
    latest_date?: string;
    products?: string[];
  }[];
  auto_send: boolean;
}

export interface CrmImportCustomersResult {
  ok: boolean;
  channel: string;
  source_label: string;
  input_rows: number;
  created: number;
  updated: number;
  skipped: number;
  suppressed_skipped: number;
  noise_filtered: number;
  customer_ids: number[];
  lead_ids?: number[];
  target?: "lead_pool" | "crm" | string;
  auto_send: boolean;
}

export type CrmImportTarget = "lead_pool" | "crm";

export interface SearchPlanGrid {
  enabled?: boolean;
  subquery_count?: number;
  total_subqueries?: number;
  city_count?: number;
  cap?: number;
  cap_per_city?: number;
  cities?: string[] | { city?: string; subqueries?: number; major?: boolean }[];
}

export interface SearchPlanQuotaItem {
  provider?: string;
  remaining?: number | null;
  free_quota_remaining?: number | null;
  monthly_remaining?: number | null;
}

export interface SearchPlanResponse {
  keywords: string[];
  channels: string[] | { id?: string; label?: string }[];
  countries: string[];
  cities: string[];
  keyword_mode?: string;
  limit_per_keyword?: number;
  requests?: number;
  max_results?: number;
  grid?: SearchPlanGrid | number | null;
  quota?: Record<string, SearchPlanQuotaItem | number | null> | SearchPlanQuotaItem[];
  gosom?: GosomInstallStatus | boolean | null;
  warnings?: string[];
  auto_send?: boolean;
}

export interface SimilarBuyerItem {
  company_name?: string;
  website?: string;
  domain?: string;
  country?: string;
  city?: string;
  reason?: string;
  match_reason?: string;
  similarity_reason?: string;
  source_channel?: string;
  acquisition_channel?: string;
  channel?: string;
  sources?: string[];
}

export interface SimilarBuyersResponse {
  source_lead?: Partial<Lead> | null;
  queries?: string[] | { query?: string; channel?: string }[];
  items?: SimilarBuyerItem[];
  imported?: number | number[] | { id?: number }[];
  imported_count?: number;
  skipped?: number | { domain?: string; reason?: string }[];
  auto_send?: boolean;
  requires_human_gate?: boolean;
  lead_ids?: number[];
}

export interface CrmActivity {
  id: number | string;
  activity_type: string;
  title?: string;
  content?: string;
  created_at?: string;
}

export interface CrmCustomerDetail {
  customer: CrmCustomer;
  activities: CrmActivity[];
  timeline: CrmActivity[];
  samples: SampleOrder[];
  followup_drafts: SampleFollowupDraft[];
  outreach_drafts: { id: number; round?: number; subject?: string; status?: string }[];
  auto_send: boolean;
}

export interface SampleOrder {
  id: number;
  customer_id: number;
  company_name?: string;
  customer_email?: string;
  sample_name: string;
  spec?: string;
  quantity?: number;
  sample_fee_payer?: string;
  freight_payer?: string;
  carrier?: string;
  tracking_no?: string;
  shipped_at?: string;
  delivered_at?: string;
  status: string;
  status_label?: string;
  notes?: string;
  followup_drafts?: SampleFollowupDraft[];
  product_mismatch_warning?: string | null;
}

export interface SampleFollowupDraft {
  id: number;
  customer_id: number;
  sample_order_id: number;
  job_id?: number | null;
  company_name?: string;
  email?: string;
  offset_days: number;
  due_date?: string;
  subject?: string;
  body_en?: string;
  body_zh?: string;
  status?: string;
  confirm_reason?: string;
  requires_human_gate?: boolean;
  review_label?: string;
  review_result?: {
    decision?: string;
    summary?: string;
    flags?: ReviewFlag[];
    review_label?: string;
  } | null;
}

export interface SampleBoard {
  items: SampleOrder[];
  drafts: SampleFollowupDraft[];
  carriers: string[];
  payers: string[];
  statuses: { value: string; label: string }[];
}

export interface ProfileBrief {
  id: number | null;
  name: string;
  company_name: string;
  website: string;
  sender_signature: string;
  product: string;
  signature_lines: string[];
  company_name_pending?: boolean;
  display_name?: string;
}

export interface SuppressionEntry {
  id: number;
  workspace_id: string;
  match_type: string;
  match_value: string;
  reason: string;
  note?: string | null;
  source?: string;
  created_at?: string;
  profile_id?: number | null;
  shared?: boolean;
  scope_label?: string;
}

export interface FollowupTask {
  id: number;
  lead_id: number;
  draft_id: number;
  round: number;
  offset_days: number;
  due_date?: string;
  status: string;
  timing?: string;
  company_name?: string;
  website?: string;
  email?: string | null;
  subject?: string;
  body_en?: string;
  body_zh?: string;
  review_result?: ReviewItem["review_result"];
  workspace_id?: string;
  workflow_run_id?: string;
  job_id?: number;
  role_id?: string;
  step_stage?: string;
  requires_human_gate?: boolean;
  auto_send?: boolean;
}

export interface FirstTouchItem {
  lead_id: number;
  draft_id: number;
  company_name: string;
  website: string;
  email?: string | null;
  subject?: string;
  body_en?: string;
  status?: string;
  profile?: ProfileBrief;
}

export interface SendBatch {
  id: number;
  batch_id: string;
  channel_note?: string | null;
  item_count: number;
  sent_at: string;
}

export interface FollowupWorkbench {
  profile: ProfileBrief;
  pending_first_touch: FirstTouchItem[];
  due_followups: FollowupTask[];
  upcoming_followups: FollowupTask[];
  batches: SendBatch[];
  counts: { due_today: number; overdue: number; due_total: number; upcoming?: number };
  follow_up_due_today: number;
  follow_up_upcoming?: number;
  auto_send: boolean;
  compliance: { auto_send: boolean; note: string };
}

export interface InquiryRisk {
  code: string;
  label: string;
  detail?: string;
}

export interface InquiryParsed {
  buyer_company?: string;
  buyer_country?: string;
  buyer_email?: string;
  product?: string;
  specs?: string;
  quantity?: number | null;
  target_price_usd?: number | null;
  incoterm?: string;
  lead_time?: string;
  certifications?: string;
  packaging?: string;
  payment_terms?: string;
  risks?: InquiryRisk[];
  missing_fields?: string[];
  parse_engine?: string;
  parse_label?: string;
  moq_check?: { moq?: number | null; quantity?: number | null; below_moq?: boolean; detail?: string };
}

export interface InquiryRecord {
  id: number;
  raw_text: string;
  parsed?: InquiryParsed;
  risks?: InquiryRisk[];
  parse_label?: string;
  workflow_run_id?: string;
  status?: string;
}

export interface CostCalcResult {
  quoted_usd: Record<string, number>;
  breakeven_usd: Record<string, number>;
  order_amount_usd: Record<string, number>;
  quote_term: string;
  quoted_unit_usd: number;
  cost_base_cny: Record<string, number>;
  order: {
    revenue_cny: number;
    revenue_usd: number;
    cost_cny: number;
    profit_cny: number;
    profit_usd: number;
    sales_margin: number;
    markup_rate: number;
  };
  reverse?: {
    target_price_usd: number;
    sales_margin: number;
    markup_rate: number;
    profit_cny: number;
  } | null;
  min_margin_rate: number;
  below_margin_floor: boolean;
  below_breakeven: boolean;
  warnings: string[];
  inputs?: Record<string, unknown>;
}

export interface QuoteDraft {
  id: number;
  inquiry_id?: number | null;
  workflow_run_id?: string | null;
  calc?: CostCalcResult;
  quote?: Record<string, unknown>;
  reply_subject?: string;
  reply_body_en?: string;
  reply_body_zh?: string;
  review_result?: {
    decision?: string;
    summary?: string;
    flags?: ReviewFlag[];
    review_label?: string;
    blocked?: boolean;
  };
  review_label?: string;
  status?: string;
  requires_human_gate?: boolean;
  auto_send?: boolean;
}

export interface InquiryOverview {
  profile: Profile | null;
  settings: Record<string, unknown>;
  sample_inquiry: string;
  inquiries: InquiryRecord[];
  drafts: QuoteDraft[];
  latest_draft: QuoteDraft | null;
  auto_send: boolean;
  review_label?: string;
}

export interface InquiryParseResult {
  inquiry: InquiryRecord;
  parsed: InquiryParsed;
  workflow_run_id: string;
  auto_send: boolean;
}

export interface QuoteGenerateResult {
  draft: QuoteDraft;
  inquiry: InquiryRecord;
  calc: CostCalcResult;
  review: QuoteDraft["review_result"];
  auto_send: boolean;
}

export interface PrepareResult {
  job_id: number;
  node: string;
  mode: string;
  status: string;
  template_code: string;
  prompt: string;
  json_schema: JsonMap;
  web_ai_targets: WebAiTarget[];
  selected_web_ai: WebAiTarget | null;
  profile_id: number | null;
  hint: string;
}

export interface LocalCliInfo {
  id: string;
  name: string;
  command: string;
  found: boolean;
  path: string;
  version: string;
  source: string;
  notes: string;
  runnable?: boolean;
  status?: string;
  install_hint?: string;
  desktop_app_found?: boolean;
  desktop_app_path?: string;
}

export interface LocalCliScan {
  items: LocalCliInfo[];
  non_runnable: LocalCliInfo[];
  shell_hydration: { ok: boolean; shell: string; reason: string; cached?: boolean; segments: number };
  scanned_dirs: { dir: string; source: string }[];
}

export interface AcquisitionChannel {
  key: string;
  label: string;
  status: "live" | "pending";
  note: string;
}

export interface StepResult {
  step: string;
  run_id?: string;
  processed?: number;
  skipped?: number;
  failed?: number;
  auto_prepared?: number;
  lead_ids?: number[];
  imported?: {
    created: number;
    duplicates: number;
    merged_enriched?: number;
    duplicate_unchanged?: number;
    suppressed_skipped?: number;
    multi_verified_count?: number;
    input_count?: number;
    lead_ids: number[];
  };
  stats: PipelineStats;
}

export interface LocalCliTestResult {
  ok: boolean;
  cli: string;
  elapsed_ms: number;
  output: string;
  error: string;
}

export interface RobotIntervention {
  id: number;
  workspace_id?: string;
  run_id?: string | null;
  channel?: string;
  kind?: string;
  status: "pending" | "resolved" | string;
  title: string;
  detail?: string;
  resolution?: string;
  resolved_action?: string;
  created_at: string;
  resolved_at?: string | null;
}

export interface RobotLog {
  id: number;
  run_id?: string | null;
  level: "info" | "warn" | "error" | "alert" | "success" | string;
  category: string;
  message: string;
  detail?: JsonMap | null;
  created_at: string;
}

export interface RobotStatus {
  status: "idle" | "running" | "needs_human" | "paused";
  is_alert: boolean;
  red_light: boolean;
  needs_human: boolean;
  current_task: string;
  current_run_id?: string | null;
  config: {
    profile_id?: number | null;
    channels?: string[];
    countries?: string[];
    keywords?: string[];
    auto_clean?: boolean;
    auto_research?: boolean;
    auto_draft?: boolean;
    requires_human_gate: true;
    auto_send: false;
  };
  stats: Record<string, unknown>;
  pending_interventions_count: number;
  pending_interventions: RobotIntervention[];
  started_at?: string | null;
  paused_at?: string | null;
  updated_at?: string | null;
  compliance: {
    auto_send: false;
    requires_human_gate: true;
    note: string;
  };
  last_execution?: {
    run?: WorkflowRun;
    stats?: PipelineStats;
  };
}

export interface RobotReportConfig {
  enabled: boolean;
  recipient_email: string;
  webhook_type: "" | "feishu" | "dingtalk" | "wecom" | "slack" | "generic" | string;
  push_time: string;
  webhook_configured: boolean;
  webhook_url_masked: string;
}

export interface RobotDailyReport {
  date: string;
  batches_count: number;
  new_leads_count: number;
  enriched_customers_count: number;
  duplicate_unchanged_count: number;
  suppressed_skipped_count: number;
  multi_source_verified_count: number;
  interventions_count: number;
  pending_interventions_count: number;
  interventions: RobotIntervention[];
  pending_review_drafts_count: number;
  channels_breakdown: Record<string, number>;
  summary_text: string;
  report_config: RobotReportConfig;
  compliance: {
    auto_send: false;
    requires_human_gate: true;
  };
}
