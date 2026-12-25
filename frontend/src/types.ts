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
}

export interface WebAiTarget {
  id: string;
  name: string;
  url: string;
  enabled: boolean;
}

export interface Settings {
  ai_mode: "A" | "B" | "C" | "local_cli";
  web_ai_targets: WebAiTarget[];
  default_web_ai_id: string;
  api_provider: string;
  api_base_url: string;
  api_model: string;
  api_key_masked: string;
  api_key_set: boolean;
  hunter_key_masked: string;
  hunter_key_set: boolean;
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
  data_dir_ephemeral?: boolean;
  compliance: { auto_send: boolean; note: string };
  needs_profile?: boolean;
  completeness?: Completeness | null;
}

export interface Contact {
  id: number;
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

export interface Lead {
  id: number;
  company_name: string;
  website: string;
  domain?: string;
  country?: string;
  exclusion_flag?: string;
  exclusion_reason?: string;
  pipeline_status: string;
  last_completed_stage?: string;
  fail_reason?: string | null;
  tier?: string;
  score?: number | null;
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
  source_note?: string;
  created_at?: string;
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
  auto_send: boolean;
}

export interface WorkflowRun {
  run_id: string;
  status: string;
  error_message?: string | null;
  stats?: PipelineStats;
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

export interface ReviewFlag {
  code: string;
  label: string;
  detail?: string;
}

export interface ReviewItem {
  lead_id: number;
  draft_id: number;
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
  status?: string;
  subject?: string;
  body_en?: string;
  website_title?: string;
  website_excerpt?: string;
  follow_ups?: Draft[];
}

export interface CrmCustomer {
  id: number;
  profile_id: number;
  lead_id?: number | null;
  company_name: string;
  domain?: string;
  website?: string;
  country?: string;
  tier?: string;
  email?: string;
  mx_status?: string;
  stage: string;
  acquisition_channel?: string;
  acquisition_channel_label?: string;
  expected_amount_usd?: number | null;
  next_action?: string;
  next_action_due?: string;
  notes?: string;
  created_at?: string;
  updated_at?: string;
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
  compliance: { auto_send: boolean; note: string };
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
  imported?: { created: number; duplicates: number; input_count: number; lead_ids: number[] };
  stats: PipelineStats;
}

export interface LocalCliTestResult {
  ok: boolean;
  cli: string;
  elapsed_ms: number;
  output: string;
  error: string;
}
