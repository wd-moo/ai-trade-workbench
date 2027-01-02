import { useEffect, useMemo, useState } from "react";
import { Link, useOutletContext, useSearchParams } from "react-router-dom";
import { api } from "../api";
import Icon from "../components/Icons";
import {
  ALL_CHANNEL_FILTER_OPTIONS,
  COUNTRY_OPTIONS,
  DEDUP_LABEL_MAP,
  channelShortLabel,
  formatDateTimeShort,
  profileLinkedCount,
} from "../constants";
import { profileTitle } from "../profileLabel";
import { safeHttpUrl } from "../safeUrl";
import type {
  Contact,
  Lead,
  LeadCleanEnrichResult,
  LeadImportResult,
  LeadPromoteResult,
  LeadsAnalyticsResponse,
  PeerReviewItem,
  Profile,
  SimilarBuyerItem,
  SimilarBuyersResponse,
  WorkflowRun,
} from "../types";

type Ctx = {
  profiles?: Profile[];
  currentProfileId?: number | null;
  profileEpoch?: number;
  refreshDash?: () => Promise<void>;
};

type PoolTabKey = "all" | "ai_deep" | "analytics";
type SortByKey = "created_at" | "tier" | "lifecycle_status" | "score";
type SortOrderKey = "asc" | "desc";

const TABS: { key: PoolTabKey; label: string }[] = [
  { key: "all", label: "全部线索" },
  { key: "ai_deep", label: "AI 深度挖掘" },
  { key: "analytics", label: "数据分析" },
];

export const CHANNEL_OPTIONS = ALL_CHANNEL_FILTER_OPTIONS;

const LIFECYCLE_META: Record<string, { label: string; className: string }> = {
  raw: { label: "待清洗", className: "tag" },
  cleaning: { label: "清洗中", className: "tag" },
  needs_review: { label: "待人工复核", className: "tag warn" },
  ready: { label: "已清洗就绪", className: "tag ok" },
  promoted: { label: "已转入客户库", className: "dedup-tag dedup-verified" },
  rejected: { label: "已排除", className: "tag conflict" },
};

const DELIVERABILITY_LABEL: Record<string, string> = {
  A_likely: "较可能可达",
  B_uncertain: "存疑",
  C_risky: "风险",
  invalid: "无效",
};

const AI_DEEP_MODULES = [
  {
    id: "crawl_products",
    title: "官网深爬与主营产品",
    desc: "多页提取 About / Products 核心业务摘要与终端品类定位",
    estTokensPerLead: 260,
  },
  {
    id: "decision_contacts",
    title: "决策人 / 联系方式",
    desc: "优先免费正则提取公开采购邮箱、电话与社媒主页，缺口辅助补全",
    estTokensPerLead: 120,
  },
  {
    id: "peer_review",
    title: "AI 同行判断（附证据）",
    desc: "识别海外买家 vs 同行工厂，仅模糊边界转人工复核并保留原文证据",
    estTokensPerLead: 240,
  },
  {
    id: "buying_signals",
    title: "采购信号识别",
    desc: "识别 Wholesale / Distributor / OEM / 门店分销等真实 B2B 采购信号",
    estTokensPerLead: 180,
  },
  {
    id: "tier_pitch",
    title: "A/B/C 分级与切入点",
    desc: "结合目标产品线综合打分（0-100），给出 A/B/C 分级与首封开发信切入点",
    estTokensPerLead: 280,
  },
] as const;

function resolveTab(rawTab: string | null): PoolTabKey {
  if (rawTab === "ai_deep" || rawTab === "peer" || rawTab === "research") return "ai_deep";
  if (rawTab === "analytics") return "analytics";
  return "all";
}

function getLeadLifecycle(lead: Lead): string {
  if (lead.lifecycle_status) return String(lead.lifecycle_status);
  if (lead.in_crm || lead.crm_customer_id) return "promoted";
  if (lead.status === "excluded" || lead.status === "suppressed" || lead.tier === "excluded") {
    return "rejected";
  }
  if (lead.peer_review_status === "pending" || lead.business_role === "peer_suspected") {
    return "needs_review";
  }
  if (
    lead.tier === "A" ||
    lead.tier === "B" ||
    lead.tier === "C" ||
    lead.pipeline_status === "cleaned"
  ) {
    return "ready";
  }
  return "raw";
}

function pickPrimaryContact(lead: Lead): Contact | undefined {
  const list = lead.contacts || [];
  return list.find((c) => Boolean(c.email)) || list[0];
}

function matchedKeywordLabel(lead: Lead): string {
  return (lead.matched_keyword || lead.product_keywords || "").trim() || "—";
}

function purchaseSignalList(lead: Lead): string[] {
  if (Array.isArray(lead.purchase_signals)) {
    return lead.purchase_signals.map((item) => String(item).trim()).filter(Boolean);
  }
  return [];
}

function similarItemDomain(item: SimilarBuyerItem): string {
  if (item.domain) return item.domain;
  const site = item.website || "";
  try {
    return site ? new URL(site.startsWith("http") ? site : `https://${site}`).hostname : "";
  } catch {
    return site.replace(/^https?:\/\//, "").split("/")[0] || "";
  }
}

function similarQueryText(queries: SimilarBuyersResponse["queries"]): string[] {
  if (!queries) return [];
  return queries
    .map((item) => (typeof item === "string" ? item : item.query || ""))
    .map((text) => text.trim())
    .filter(Boolean);
}

function similarImportedCount(res: SimilarBuyersResponse): number {
  if (typeof res.imported_count === "number") return res.imported_count;
  if (typeof res.imported === "number") return res.imported;
  if (Array.isArray(res.imported)) return res.imported.length;
  if (Array.isArray(res.lead_ids)) return res.lead_ids.length;
  return 0;
}

function similarSkippedCount(res: SimilarBuyersResponse): number {
  if (typeof res.skipped === "number") return res.skipped;
  if (Array.isArray(res.skipped)) return res.skipped.length;
  return 0;
}

export default function LeadPoolPage() {
  const ctx = useOutletContext<Ctx>() || {};
  const profiles = ctx.profiles || [];
  const [searchParams, setSearchParams] = useSearchParams();

  const tab = resolveTab(searchParams.get("tab"));

  // 搜索批次逻辑：刚完成搜索带 run_id=latest / from_search=1 / 具体批次进入时默认对应批次；首次直接进入默认 all
  const initialRunParam = searchParams.get("run_id");
  const fromSearchParam = searchParams.get("from_search") === "1";
  const [runScope, setRunScope] = useState<string>(() => {
    if (initialRunParam && initialRunParam.trim()) return initialRunParam.trim();
    if (fromSearchParam) return "latest";
    return "all";
  });
  const [profileFilter, setProfileFilter] = useState<string>(
    () => searchParams.get("profile_id") || "all",
  );
  const [productFilter, setProductFilter] = useState<string>(
    () => searchParams.get("product") || "",
  );
  const [countryFilter, setCountryFilter] = useState<string>(
    () => searchParams.get("country") || "",
  );
  const [cityFilter, setCityFilter] = useState<string>(() => searchParams.get("city") || "");
  const [channelFilter, setChannelFilter] = useState<string>(
    () => searchParams.get("channel") || "",
  );
  const [tierFilter, setTierFilter] = useState<string>(() => searchParams.get("tier") || "");
  const [lifecycleFilter, setLifecycleFilter] = useState<string>(
    () => searchParams.get("lifecycle_status") || "",
  );
  const [keywordQuery, setKeywordQuery] = useState<string>(() => searchParams.get("q") || "");

  // 表头排序状态
  const [sortBy, setSortBy] = useState<SortByKey>("created_at");
  const [sortOrder, setSortOrder] = useState<SortOrderKey>("desc");

  // 数据与勾选状态
  const [items, setItems] = useState<Lead[]>([]);
  const [runs, setRuns] = useState<WorkflowRun[]>([]);
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [detailLead, setDetailLead] = useState<Lead | null>(null);
  const [peerItems, setPeerItems] = useState<PeerReviewItem[]>([]);
  const [analytics, setAnalytics] = useState<LeadsAnalyticsResponse | null>(null);

  // 多方式导入弹窗（支持 /leads?import=1 自动打开）
  const [importOpen, setImportOpen] = useState<boolean>(
    () => searchParams.get("import") === "1",
  );
  const [importMode, setImportMode] = useState<"file" | "urls" | "csv">("file");
  const [importProfileId, setImportProfileId] = useState<string>("");
  const [importFile, setImportFile] = useState<File | null>(null);
  const [importUrlsText, setImportUrlsText] = useState<string>("");
  const [importCsvText, setImportCsvText] = useState<string>("");
  const [importResult, setImportResult] = useState<LeadImportResult | null>(null);

  // 转入客户管理简洁汇总确认弹窗
  const [promoteConfirmOpen, setPromoteConfirmOpen] = useState(false);
  const [includeRawOnPromote, setIncludeRawOnPromote] = useState(false);
  const [promoteResult, setPromoteResult] = useState<LeadPromoteResult | null>(null);

  // AI 深度挖掘配置与结果
  const [checkedModules, setCheckedModules] = useState<string[]>(
    AI_DEEP_MODULES.map((m) => m.id),
  );
  const [lastEnrichResult, setLastEnrichResult] = useState<LeadCleanEnrichResult | null>(null);
  const [peerNote, setPeerNote] = useState("");

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  const [similarLead, setSimilarLead] = useState<Lead | null>(null);
  const [similarResult, setSimilarResult] = useState<SimilarBuyersResponse | null>(null);
  const [similarSelected, setSimilarSelected] = useState<string[]>([]);
  const [similarBusy, setSimilarBusy] = useState(false);
  const [similarImported, setSimilarImported] = useState<number | null>(null);

  // 监听 URL 参数变化（例如从客户管理点「去数据清洗」或「前往线索池导入」跳转过来）
  useEffect(() => {
    if (searchParams.get("import") === "1") {
      setImportOpen(true);
      const next = new URLSearchParams(searchParams);
      next.delete("import");
      setSearchParams(next, { replace: true });
    }
    const urlRun = searchParams.get("run_id");
    if (urlRun) setRunScope(urlRun);
    else if (searchParams.get("from_search") === "1") setRunScope("latest");

    const urlLc = searchParams.get("lifecycle_status");
    if (urlLc !== null) setLifecycleFilter(urlLc);
    const urlQ = searchParams.get("q");
    if (urlQ !== null) setKeywordQuery(urlQ);
    const urlPid = searchParams.get("profile_id");
    if (urlPid !== null) setProfileFilter(urlPid || "all");
  }, [searchParams]);

  useEffect(() => {
    if (!importProfileId) {
      if (profileFilter !== "all") setImportProfileId(profileFilter);
      else if (ctx.currentProfileId) setImportProfileId(String(ctx.currentProfileId));
      else if (profiles[0]) setImportProfileId(String(profiles[0].id));
    }
  }, [profileFilter, ctx.currentProfileId, profiles]);

  const productOptions = useMemo(() => {
    const seen = new Set<string>();
    const list: string[] = [];
    for (const p of profiles) {
      const tp = (p.target_product || "").trim();
      if (tp && !seen.has(tp.toLowerCase())) {
        seen.add(tp.toLowerCase());
        list.push(tp);
      }
      for (const pl of p.product_lines || []) {
        const name = (pl.name || pl.zh || "").trim();
        if (name && !seen.has(name.toLowerCase())) {
          seen.add(name.toLowerCase());
          list.push(name);
        }
      }
    }
    return list;
  }, [profiles]);

  const currentQueryParams = useMemo<Record<string, string | undefined>>(
    () => ({
      profile_id: profileFilter || "all",
      run_id: runScope || "all",
      product: productFilter.trim() || undefined,
      country: countryFilter || undefined,
      city: cityFilter.trim() || undefined,
      channel: channelFilter || undefined,
      tier: tierFilter || undefined,
      lifecycle_status: lifecycleFilter || undefined,
      q: keywordQuery.trim() || undefined,
      sort_by: sortBy,
      sort_order: sortOrder,
    }),
    [
      profileFilter,
      runScope,
      productFilter,
      countryFilter,
      cityFilter,
      channelFilter,
      tierFilter,
      lifecycleFilter,
      keywordQuery,
      sortBy,
      sortOrder,
    ],
  );

  async function loadLeadsList() {
    const res = await api.listLeads(currentQueryParams);
    setItems(res.items || []);
  }

  async function loadRunsHistory() {
    const res = await api.listPipelineRuns(profileFilter !== "all" ? profileFilter : undefined);
    setRuns(res.items || []);
  }

  async function loadPeerQueue() {
    const res = await api.peerReviewQueue();
    setPeerItems(res.items || []);
  }

  async function loadAnalyticsData() {
    const res = await api.leadsAnalytics({
      profile_id: profileFilter !== "all" ? profileFilter : "all",
      limit: 50,
    });
    setAnalytics(res);
  }

  useEffect(() => {
    loadRunsHistory().catch(() => undefined);
  }, [profileFilter, ctx.profileEpoch]);

  useEffect(() => {
    loadLeadsList().catch((err: Error) => setError(err.message));
  }, [currentQueryParams, ctx.currentProfileId, ctx.profileEpoch]);

  useEffect(() => {
    if (tab === "ai_deep") {
      loadPeerQueue().catch(() => undefined);
    } else if (tab === "analytics") {
      loadAnalyticsData().catch((err: Error) => setError(err.message));
    }
  }, [tab, profileFilter, ctx.profileEpoch]);

  function switchTab(nextTab: PoolTabKey) {
    const next = new URLSearchParams(searchParams);
    if (nextTab === "all") next.delete("tab");
    else next.set("tab", nextTab);
    setSearchParams(next);
  }

  function toggleSort(column: SortByKey) {
    if (sortBy === column) {
      setSortOrder((prev) => (prev === "asc" ? "desc" : "asc"));
    } else {
      setSortBy(column);
      setSortOrder(column === "tier" || column === "lifecycle_status" ? "asc" : "desc");
    }
  }

  function renderSortArrow(column: SortByKey) {
    if (sortBy !== column) return <span className="th-sort-arrow">⇅</span>;
    return <span className="th-sort-arrow">{sortOrder === "asc" ? "▲" : "▼"}</span>;
  }

  const visibleIds = useMemo(() => items.map((l) => l.id), [items]);
  const allVisibleSelected =
    visibleIds.length > 0 && visibleIds.every((id) => selectedIds.includes(id));

  function toggleSelectAllVisible() {
    if (allVisibleSelected) {
      const visibleSet = new Set(visibleIds);
      setSelectedIds((prev) => prev.filter((id) => !visibleSet.has(id)));
    } else {
      setSelectedIds((prev) => Array.from(new Set([...prev, ...visibleIds])));
    }
  }

  function toggleSelectOne(id: number) {
    setSelectedIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id],
    );
  }

  const selectedLeadObjects = useMemo(() => {
    const idSet = new Set(selectedIds);
    return items.filter((l) => idSet.has(l.id));
  }, [items, selectedIds]);

  const promotePreviewStats = useMemo(() => {
    let readyOrReview = 0;
    let rawCount = 0;
    let alreadyPromoted = 0;
    let rejectedCount = 0;
    for (const l of selectedLeadObjects) {
      const lc = getLeadLifecycle(l);
      if (lc === "promoted") alreadyPromoted += 1;
      else if (lc === "rejected") rejectedCount += 1;
      else if (lc === "raw" || lc === "cleaning") rawCount += 1;
      else readyOrReview += 1;
    }
    return { readyOrReview, rawCount, alreadyPromoted, rejectedCount };
  }, [selectedLeadObjects]);

  function resetFilters() {
    setRunScope("all");
    setProfileFilter("all");
    setProductFilter("");
    setCountryFilter("");
    setCityFilter("");
    setChannelFilter("");
    setTierFilter("");
    setLifecycleFilter("");
    setKeywordQuery("");
  }

  async function handleExport(format: "csv" | "xlsx") {
    setBusy(true);
    setError("");
    try {
      await api.downloadExport("leads", format, currentQueryParams);
    } catch (err) {
      setError(err instanceof Error ? err.message : "导出失败");
    } finally {
      setBusy(false);
    }
  }

  // 基础清洗（默认 0 Token，显式传 enable_ai_deep: false）
  async function handleBasicClean() {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const pid = profileFilter !== "all" ? Number(profileFilter) : undefined;
      const res = await api.cleanAndEnrichLeads({
        lead_ids: selectedIds.length > 0 ? selectedIds : [],
        profile_id: pid,
        check_mx: true,
        enable_ai_deep: false,
      });
      setMessage(
        `基础清洗完成（0 Token 消耗，LLM 调用 ${res.llm_calls} 次）：处理 ${res.processed} 条 → 就绪 ${
          res.counts.ready ?? 0
        } 条、待人工复核 ${res.counts.needs_review ?? 0} 条、规则去重合并 ${
          res.dedup_merged_count
        } 条、排除 ${res.counts.rejected ?? 0} 条。`,
      );
      await loadLeadsList();
      await ctx.refreshDash?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "基础清洗失败");
    } finally {
      setBusy(false);
    }
  }

  // 多方式导入提交
  async function handleSubmitImport() {
    setBusy(true);
    setError("");
    setMessage("");
    setImportResult(null);
    try {
      const pid = importProfileId ? Number(importProfileId) : null;
      let res: LeadImportResult;
      if (importMode === "file") {
        if (!importFile) {
          setError("请选择要上传的 CSV 或 Excel (.xlsx) 文件");
          setBusy(false);
          return;
        }
        res = await api.importLeadsFile(importFile, pid);
        setImportFile(null);
      } else if (importMode === "urls") {
        const urls = importUrlsText
          .split(/[\r\n,;，；]+/)
          .map((u) => u.trim())
          .filter(Boolean);
        if (urls.length === 0) {
          setError("请至少输入一个企业官网网址");
          setBusy(false);
          return;
        }
        res = await api.importLeads({ profile_id: pid, urls });
        setImportUrlsText("");
      } else {
        if (!importCsvText.trim()) {
          setError("请粘贴 CSV 或名单文本");
          setBusy(false);
          return;
        }
        res = await api.importLeads({ profile_id: pid, csv_text: importCsvText });
        setImportCsvText("");
      }
      setImportResult(res);
      setRunScope("all");
      setMessage(
        `线索导入完成：新增 ${res.created} 条，合并补全 ${
          res.merged_enriched ?? 0
        } 条，重复未变更 ${res.duplicate_unchanged ?? res.duplicates ?? 0} 条${
          res.suppressed_skipped ? `，黑名单跳过 ${res.suppressed_skipped} 条` : ""
        }。可点击「基础清洗（0 Token）」完成去重校验。`,
      );
      await loadLeadsList();
      await ctx.refreshDash?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "线索导入失败");
    } finally {
      setBusy(false);
    }
  }

  // 确认转入客户管理
  async function handleConfirmPromote() {
    if (selectedIds.length === 0) return;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const pid = profileFilter !== "all" ? Number(profileFilter) : undefined;
      const res = await api.promoteLeads({
        lead_ids: selectedIds,
        profile_id: pid,
        allowed_lifecycles: includeRawOnPromote
          ? ["ready", "needs_review", "raw"]
          : ["ready", "needs_review"],
      });
      setPromoteResult(res);
      setPromoteConfirmOpen(false);
      setSelectedIds([]);
      setMessage(
        `已转入客户管理：勾选 ${res.selected_count} 条 → 新增客户 ${res.created_count} 家、合并补全老客户 ${res.merged_count} 家、跳过 ${res.skipped_count} 条（全程零自动发信）。`,
      );
      await loadLeadsList();
      await ctx.refreshDash?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "转入客户管理失败");
    } finally {
      setBusy(false);
    }
  }

  // AI 深度挖掘执行（支持「先试跑 5 条」与「对已选线索开始挖掘」）
  const candidateDeepLeads = useMemo(
    () =>
      items.filter((l) => {
        const lc = getLeadLifecycle(l);
        return lc !== "promoted" && lc !== "rejected";
      }),
    [items],
  );

  const perLeadEstTokens = useMemo(() => {
    const activeMods = AI_DEEP_MODULES.filter((m) => checkedModules.includes(m.id));
    return activeMods.reduce((acc, item) => acc + item.estTokensPerLead, 0);
  }, [checkedModules]);

  async function handleRunAiDeep(mode: "trial5" | "selected") {
    if (checkedModules.length === 0) {
      setError("请至少勾选 1 个 AI 深度挖掘模块");
      return;
    }
    let targetIds: number[] = [];
    if (mode === "trial5") {
      const source = selectedIds.length > 0 ? selectedIds : candidateDeepLeads.map((l) => l.id);
      targetIds = source.slice(0, 5);
    } else {
      targetIds = [...selectedIds];
    }
    if (targetIds.length === 0) {
      setError(
        mode === "trial5"
          ? "当前没有可试跑的待挖掘线索，请先在「全部线索」导入或找客户。"
          : "请先勾选需要挖掘的线索，或点击左侧「先试跑 5 条」。",
      );
      return;
    }
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const pid = profileFilter !== "all" ? Number(profileFilter) : undefined;
      const res = await api.aiDeepEnrichLeads({
        lead_ids: targetIds,
        profile_id: pid,
        check_mx: true,
        modules: checkedModules,
      });
      setLastEnrichResult(res);
      setMessage(
        `${mode === "trial5" ? "试跑 5 条" : "AI 深度挖掘"}已完成：处理 ${
          res.processed
        } 条（大模型按需调用 ${res.llm_calls} 次）→ 清洗就绪 ${
          res.counts.ready ?? 0
        } 条、疑似同行/待人工复核 ${res.counts.needs_review ?? 0} 条、排除 ${
          res.counts.rejected ?? 0
        } 条。`,
      );
      await Promise.all([loadLeadsList(), loadPeerQueue()]);
      await ctx.refreshDash?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "AI 深度挖掘执行失败");
    } finally {
      setBusy(false);
    }
  }

  async function handlePeerDecision(leadId: number, decision: "buyer" | "peer") {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const updated = await api.decidePeerReview(leadId, { decision, reason: peerNote });
      setPeerNote("");
      setMessage(
        decision === "buyer"
          ? `已确认「${updated.company_name}」为目标海外买家并放行。`
          : `已确认「${updated.company_name}」为同行并排除。`,
      );
      await Promise.all([loadLeadsList(), loadPeerQueue()]);
      if (detailLead?.id === leadId) setDetailLead(updated);
      await ctx.refreshDash?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "同行复核操作失败");
    } finally {
      setBusy(false);
    }
  }

  function toggleModule(modId: string) {
    setCheckedModules((prev) =>
      prev.includes(modId) ? prev.filter((x) => x !== modId) : [...prev, modId],
    );
  }

  async function openSimilarBuyers(lead: Lead) {
    setSimilarLead(lead);
    setSimilarResult(null);
    setSimilarSelected([]);
    setSimilarImported(null);
    setSimilarBusy(true);
    setError("");
    try {
      const res = await api.similarBuyers(lead.id, {
        profile_id: lead.profile_id ?? (profileFilter !== "all" ? Number(profileFilter) : undefined),
        limit: 10,
        import: false,
      });
      setSimilarResult(res);
      const domains = (res.items || []).map(similarItemDomain).filter(Boolean);
      setSimilarSelected(domains);
    } catch (err) {
      setError(err instanceof Error ? err.message : "查找相似买家失败");
    } finally {
      setSimilarBusy(false);
    }
  }

  async function importSimilarBuyers() {
    if (!similarLead) return;
    if (similarSelected.length === 0) {
      setError("请至少勾选 1 家相似买家再加入线索池");
      return;
    }
    setSimilarBusy(true);
    setError("");
    try {
      const res = await api.similarBuyers(similarLead.id, {
        profile_id: similarLead.profile_id ?? (profileFilter !== "all" ? Number(profileFilter) : undefined),
        limit: 10,
        import: true,
        selected_domains: similarSelected,
      });
      setSimilarResult(res);
      const importedCount = similarImportedCount(res);
      const skippedCount = similarSkippedCount(res);
      setSimilarImported(importedCount);
      setMessage(
        `已将 ${importedCount} 家相似买家加入线索池${skippedCount ? `，跳过 ${skippedCount} 家` : ""}。`,
      );
      await loadLeadsList();
      await ctx.refreshDash?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "相似买家入池失败");
    } finally {
      setSimilarBusy(false);
    }
  }

  const hasActiveFilters =
    runScope !== "all" ||
    profileFilter !== "all" ||
    Boolean(productFilter) ||
    Boolean(countryFilter) ||
    Boolean(cityFilter) ||
    Boolean(channelFilter) ||
    Boolean(tierFilter) ||
    Boolean(lifecycleFilter) ||
    Boolean(keywordQuery);

  return (
    <div>
      {/* 顶部控制台标准 3 标签页：全部线索 | AI 深度挖掘 | 数据分析 */}
      <div className="console-top-tabs">
        <div className="console-top-tabs-list" role="tablist">
          {TABS.map((item) => (
            <button
              key={item.key}
              type="button"
              role="tab"
              aria-selected={tab === item.key}
              className={`console-top-tab ${tab === item.key ? "active" : ""}`}
              onClick={() => switchTab(item.key)}
            >
              {item.key === "ai_deep" ? <Icon name="sparkles" /> : null}
              <span>{item.label}</span>
              {item.key === "all" ? (
                <span className="tab-count-badge">{items.length}</span>
              ) : null}
              {item.key === "ai_deep" && peerItems.length > 0 ? (
                <span className="tab-count-badge">{peerItems.length}</span>
              ) : null}
            </button>
          ))}
        </div>
        <div className="muted" style={{ fontSize: 12 }}>
          基础清洗默认 0 Token · AI 深挖按需触发 · 零自动发信
        </div>
      </div>

      {error ? <div className="error">{error}</div> : null}
      {message ? <div className="success">{message}</div> : null}

      {/* ==================== 标签页 1：全部线索 ==================== */}
      {tab === "all" ? (
        <div>
          {/* 顶部工具栏 */}
          <div className="page-head">
            <div>
              <h2>客户线索池</h2>
              <p>
                多源检索与导入的潜在买家统一在此沉淀去重：默认基础清洗 0 Token，确认后勾选转入客户管理。
              </p>
            </div>
            <div className="btn-row">
              <button type="button" onClick={() => setImportOpen(true)}>
                <Icon name="upload" />
                <span style={{ marginLeft: 4 }}>多方式导入</span>
              </button>
              <button type="button" disabled={busy} onClick={() => handleExport("csv")}>
                导出 CSV
              </button>
              <button type="button" disabled={busy} onClick={() => handleExport("xlsx")}>
                导出 Excel
              </button>
              <button
                type="button"
                className="navy"
                disabled={busy}
                onClick={handleBasicClean}
                title="只执行规则去重、公开网页抓取、邮箱语法与 MX 校验及确定性评分，不调用大模型（0 Token）"
              >
                {selectedIds.length > 0
                  ? `基础清洗已选 (${selectedIds.length}) · 0 Token`
                  : "基础清洗（默认 0 Token）"}
              </button>
              <button
                type="button"
                onClick={() => switchTab("ai_deep")}
                title="前往独立标签页按需勾选模块执行 AI 深度挖掘"
              >
                <Icon name="sparkles" />
                <span style={{ marginLeft: 4 }}>
                  AI 深度挖掘{selectedIds.length > 0 ? ` (${selectedIds.length})` : ""}
                </span>
              </button>
              <button
                type="button"
                className="primary"
                disabled={busy || selectedIds.length === 0}
                onClick={() => {
                  setIncludeRawOnPromote(false);
                  setPromoteConfirmOpen(true);
                }}
                title={
                  selectedIds.length === 0
                    ? "请先在下方列表勾选要转入客户管理的线索"
                    : "将已勾选线索非破坏性去重转入客户管理"
                }
              >
                转入客户管理 ({selectedIds.length})
              </button>
            </div>
          </div>

          {promoteResult ? (
            <div className="soft-hint" style={{ borderColor: "#b7eb8f", background: "#f6ffed" }}>
              <strong>最近一次转入汇总：</strong>已选 {promoteResult.selected_count} 条 → 新增客户{" "}
              <strong>{promoteResult.created_count}</strong> 家 · 合并补全老客户{" "}
              <strong>{promoteResult.merged_count}</strong> 家 · 跳过{" "}
              <strong>{promoteResult.skipped_count}</strong> 条。{" "}
              <Link className="ecs-op-link" to="/crm">
                前往客户管理查看 →
              </Link>
            </div>
          ) : null}

          {/* 多维筛选面板 */}
          <div className="card">
            <div className="filter-grid-compact">
              <label className="field">
                <span>搜索批次</span>
                <select value={runScope} onChange={(e) => setRunScope(e.target.value)}>
                  <option value="all">全部数据</option>
                  <option value="latest">最近一次搜索</option>
                  {runs.map((r) => (
                    <option key={r.run_id} value={r.run_id}>
                      #{r.run_id.slice(0, 8)} · {formatDateTimeShort(r.created_at)}
                      {r.keywords?.length ? ` · ${r.keywords.slice(0, 2).join("/")}` : ""}
                    </option>
                  ))}
                </select>
              </label>

              <label className="field">
                <span>客户画像</span>
                <select
                  value={profileFilter}
                  onChange={(e) => setProfileFilter(e.target.value)}
                >
                  <option value="all">全部客户画像</option>
                  {profiles.map((p) => (
                    <option key={p.id} value={String(p.id)}>
                      {profileTitle(p)}（{profileLinkedCount(p)}）
                    </option>
                  ))}
                </select>
              </label>

              <label className="field">
                <span>产品线（跨国合并）</span>
                <input
                  list="lead-product-options"
                  value={productFilter}
                  onChange={(e) => setProductFilter(e.target.value)}
                  placeholder="输入或选产品跨画像合并"
                />
                <datalist id="lead-product-options">
                  {productOptions.map((prod) => (
                    <option key={prod} value={prod} />
                  ))}
                </datalist>
              </label>

              <label className="field">
                <span>国家 / 地区</span>
                <select
                  value={countryFilter}
                  onChange={(e) => setCountryFilter(e.target.value)}
                >
                  <option value="">全部国家</option>
                  {COUNTRY_OPTIONS.map((c) => (
                    <option key={c.value} value={c.value}>
                      {c.zh} ({c.value})
                    </option>
                  ))}
                </select>
              </label>

              <label className="field">
                <span>城市</span>
                <input
                  value={cityFilter}
                  onChange={(e) => setCityFilter(e.target.value)}
                  placeholder="如 Los Angeles / Hamburg"
                />
              </label>

              <label className="field">
                <span>来源渠道</span>
                <select
                  value={channelFilter}
                  onChange={(e) => setChannelFilter(e.target.value)}
                >
                  <option value="">全部数据源</option>
                  {CHANNEL_OPTIONS.map((opt) => (
                    <option key={opt.key} value={opt.key}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </label>

              <label className="field">
                <span>分级</span>
                <select value={tierFilter} onChange={(e) => setTierFilter(e.target.value)}>
                  <option value="">全部分级</option>
                  <option value="A">A 级（高匹配）</option>
                  <option value="B">B 级（中匹配）</option>
                  <option value="C">C 级（基础匹配）</option>
                  <option value="unrated">未分级</option>
                  <option value="excluded">已排除</option>
                </select>
              </label>

              <label className="field">
                <span>流程状态</span>
                <select
                  value={lifecycleFilter}
                  onChange={(e) => setLifecycleFilter(e.target.value)}
                >
                  <option value="">全部状态</option>
                  <option value="raw">待清洗 (raw)</option>
                  <option value="ready">已清洗就绪 (ready)</option>
                  <option value="needs_review">待人工复核 (needs_review)</option>
                  <option value="promoted">已转入客户库 (promoted)</option>
                  <option value="rejected">已排除 (rejected)</option>
                </select>
              </label>

              <label className="field">
                <span>关键词检索</span>
                <input
                  value={keywordQuery}
                  onChange={(e) => setKeywordQuery(e.target.value)}
                  placeholder="公司名 / 域名 / 邮箱 / 联系人"
                />
              </label>
            </div>

            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                flexWrap: "wrap",
                gap: 8,
                marginTop: 10,
                paddingTop: 10,
                borderTop: "1px solid var(--line)",
              }}
            >
              <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                <span className="muted" style={{ fontSize: 12 }}>
                  当前筛选匹配 <strong>{items.length}</strong> 条线索
                  {selectedIds.length > 0 ? (
                    <>
                      {" "}
                      · 已勾选 <strong style={{ color: "var(--brand)" }}>{selectedIds.length}</strong>{" "}
                      条
                    </>
                  ) : null}
                </span>
                {selectedIds.length > 0 ? (
                  <button
                    type="button"
                    className="ecs-op-link"
                    onClick={() => setSelectedIds([])}
                  >
                    清空勾选
                  </button>
                ) : null}
                {hasActiveFilters ? (
                  <button type="button" className="ecs-op-link" onClick={resetFilters}>
                    重置全部筛选
                  </button>
                ) : null}
              </div>
              <span className="muted" style={{ fontSize: 12 }}>
                点击表头「分级 / 评分 / 流程状态 / 创建时间」可升降序排序；导出自动同步当前筛选与排序
              </span>
            </div>
          </div>

          {/* 线索主表格 */}
          <div className="card" style={{ padding: 0, overflow: "hidden" }}>
            <div style={{ overflowX: "auto" }}>
              <table className="ecs-table">
                <thead>
                  <tr>
                    <th style={{ width: 36 }}>
                      <input
                        type="checkbox"
                        checked={allVisibleSelected}
                        onChange={toggleSelectAllVisible}
                        aria-label="全选当前列表线索"
                      />
                    </th>
                    <th>买家公司 / 官网</th>
                    <th>命中关键词</th>
                    <th>采购信号</th>
                    <th>产品线 / 关联画像</th>
                    <th>来源与去重状态</th>
                    <th>国家 / 城市</th>
                    <th>公开邮箱 / 联系方式</th>
                    <th>
                      <button
                        type="button"
                        className={`th-sort-btn ${sortBy === "tier" ? "is-active" : ""}`}
                        onClick={() => toggleSort("tier")}
                      >
                        <span>分级</span>
                        {renderSortArrow("tier")}
                      </button>
                    </th>
                    <th>
                      <button
                        type="button"
                        className={`th-sort-btn ${sortBy === "score" ? "is-active" : ""}`}
                        onClick={() => toggleSort("score")}
                      >
                        <span>评分</span>
                        {renderSortArrow("score")}
                      </button>
                    </th>
                    <th>
                      <button
                        type="button"
                        className={`th-sort-btn ${
                          sortBy === "lifecycle_status" ? "is-active" : ""
                        }`}
                        onClick={() => toggleSort("lifecycle_status")}
                      >
                        <span>流程状态</span>
                        {renderSortArrow("lifecycle_status")}
                      </button>
                    </th>
                    <th>
                      <button
                        type="button"
                        className={`th-sort-btn ${sortBy === "created_at" ? "is-active" : ""}`}
                        onClick={() => toggleSort("created_at")}
                      >
                        <span>创建时间</span>
                        {renderSortArrow("created_at")}
                      </button>
                    </th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {items.length === 0 ? (
                    <tr>
                      <td colSpan={13} style={{ textAlign: "center", padding: "36px 16px" }}>
                        <div className="muted" style={{ marginBottom: 10 }}>
                          {hasActiveFilters
                            ? "当前筛选条件下暂无匹配线索。"
                            : "线索池暂无数据，可前往「找客户」多源检索或点击右上角「多方式导入」。"}
                        </div>
                        <div className="btn-row" style={{ justifyContent: "center" }}>
                          <Link className="btn primary" to="/pipeline">
                            去多渠道找客户
                          </Link>
                          <button type="button" onClick={() => setImportOpen(true)}>
                            多方式导入名单 / 网址
                          </button>
                        </div>
                      </td>
                    </tr>
                  ) : (
                    items.map((lead) => {
                      const contact = pickPrimaryContact(lead);
                      const primaryEmail = lead.email || contact?.email || "";
                      const dMeta = lead.dedup_status ? DEDUP_LABEL_MAP[lead.dedup_status] : null;
                      const lc = getLeadLifecycle(lead);
                      const lcMeta = LIFECYCLE_META[lc] || { label: lc, className: "tag" };
                      const checked = selectedIds.includes(lead.id);
                      const tierVal = (lead.tier || "").toUpperCase();
                      return (
                        <tr key={lead.id} className={checked ? "active-row" : ""}>
                          <td onClick={(e) => e.stopPropagation()}>
                            <input
                              type="checkbox"
                              checked={checked}
                              onChange={() => toggleSelectOne(lead.id)}
                              aria-label={`勾选 ${lead.company_name}`}
                            />
                          </td>
                          <td style={{ minWidth: 200 }}>
                            <button
                              type="button"
                              className="ecs-op-link"
                              style={{ fontWeight: 600, fontSize: 13, textAlign: "left" }}
                              onClick={() => setDetailLead(lead)}
                            >
                              {lead.company_name || lead.domain || "待解析企业"}
                            </button>
                            <div>
                              {safeHttpUrl(lead.website) ? (
                                <a
                                  href={safeHttpUrl(lead.website)}
                                  target="_blank"
                                  rel="noreferrer"
                                  style={{ fontSize: 12 }}
                                >
                                  {lead.website}
                                </a>
                              ) : (
                                <span className="muted" style={{ fontSize: 12 }}>
                                  {lead.website || "—"}
                                </span>
                              )}
                            </div>
                          </td>

                          <td style={{ minWidth: 120 }}>
                            <span className="tag">{matchedKeywordLabel(lead)}</span>
                          </td>

                          <td style={{ minWidth: 140 }}>
                            {purchaseSignalList(lead).length > 0 ? (
                              <div className="signal-tag-row">
                                {purchaseSignalList(lead).map((sig) => (
                                  <span className="signal-tag" key={sig}>
                                    {sig}
                                  </span>
                                ))}
                              </div>
                            ) : (
                              <span className="muted" style={{ fontSize: 12 }}>
                                —
                              </span>
                            )}
                            {lead.purchase_signal_score != null && lead.purchase_signal_score > 0 ? (
                              <div className="muted" style={{ fontSize: 11, marginTop: 2 }}>
                                信号分 {lead.purchase_signal_score}
                              </div>
                            ) : null}
                          </td>

                          <td style={{ minWidth: 150 }}>
                            {lead.target_product ? (
                              <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 3 }}>
                                {lead.target_product}
                              </div>
                            ) : null}
                            {(lead.profile_names || []).length > 0 ? (
                              (lead.profile_names || []).map((pn, i) => (
                                <span className="profile-badge" key={`${pn}-${i}`}>
                                  {pn}
                                </span>
                              ))
                            ) : (
                              <span className="muted" style={{ fontSize: 12 }}>
                                未关联画像
                              </span>
                            )}
                          </td>

                          <td style={{ minWidth: 150 }}>
                            <span className="tag" title={lead.source_note || ""}>
                              {lead.acquisition_channel_label || "公开渠道"}
                            </span>
                            {dMeta ? <span className={dMeta.className}>{dMeta.label}</span> : null}
                            {lead.multi_source_verified ? (
                              <span className={DEDUP_LABEL_MAP.multi_source_verified.className}>
                                {DEDUP_LABEL_MAP.multi_source_verified.label}
                              </span>
                            ) : null}
                          </td>

                          <td>
                            <div>{lead.country || "—"}</div>
                            {lead.city ? (
                              <div className="muted" style={{ fontSize: 11 }}>
                                {lead.city}
                              </div>
                            ) : null}
                          </td>

                          <td style={{ minWidth: 170 }}>
                            <div>{primaryEmail || "—"}</div>
                            {contact?.email && contact.mx_status ? (
                              <div className="muted" style={{ fontSize: 11 }}>
                                MX: {contact.mx_status}
                                {contact.deliverability_tier
                                  ? ` · ${
                                      DELIVERABILITY_LABEL[contact.deliverability_tier] || "存疑"
                                    }`
                                  : ""}
                              </div>
                            ) : lead.phone ? (
                              <div className="muted" style={{ fontSize: 11 }}>
                                {lead.phone}
                              </div>
                            ) : null}
                          </td>

                          <td>
                            {tierVal === "A" || tierVal === "B" || tierVal === "C" ? (
                              <span
                                className={`tag ${
                                  tierVal === "A" ? "ok" : tierVal === "C" ? "warn" : ""
                                }`}
                              >
                                {tierVal} 级
                              </span>
                            ) : tierVal === "EXCLUDED" ? (
                              <span className="tag conflict">已排除</span>
                            ) : (
                              <span className="muted">未分级</span>
                            )}
                          </td>

                          <td>{lead.score ?? "—"}</td>

                          <td style={{ whiteSpace: "nowrap" }}>
                            <span className={lcMeta.className}>{lcMeta.label}</span>
                            {lc === "promoted" ? (
                              <div style={{ marginTop: 2 }}>
                                <Link
                                  className="ecs-op-link"
                                  style={{ fontSize: 11 }}
                                  to="/crm"
                                >
                                  已在客户库 →
                                </Link>
                              </div>
                            ) : null}
                          </td>

                          <td className="muted" style={{ whiteSpace: "nowrap", fontSize: 12 }}>
                            {formatDateTimeShort(lead.created_at)}
                          </td>
                          <td style={{ whiteSpace: "nowrap" }}>
                            <button
                              type="button"
                              className="ecs-op-link"
                              disabled={similarBusy}
                              onClick={() => openSimilarBuyers(lead)}
                            >
                              找相似买家
                            </button>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      ) : null}

      {/* ==================== 标签页 2：AI 深度挖掘 ==================== */}
      {tab === "ai_deep" ? (
        <div>
          <div className="page-head">
            <div>
              <h2>AI 深度挖掘</h2>
              <p>
                默认绝不后台自动运行。仅在业务员显式勾选模块并点击执行时按需调用，最大化节省大模型 Token。
              </p>
            </div>
            <div className="btn-row">
              <span className="status-chip">按需人工触发 · 省 Token</span>
              <span className="status-chip muted-chip">严格零自动发信</span>
            </div>
          </div>

          {/* 瀑布式省 Token 机制说明 */}
          <div className="waterfall-banner">
            <div style={{ fontWeight: 600, marginBottom: 4, color: "var(--ink)" }}>
              瀑布式免费规则优先 · 仅信息缺口调用 AI 机制
            </div>
            <div className="muted" style={{ fontSize: 12, lineHeight: 1.6 }}>
              1. <strong>第一层（0 Token 免费规则）</strong>：域名/邮箱/公司名三级去重、公开官网抓取、正则提取采购邮箱/电话/社媒链接、DNS MX 校验与黑名单比对全部本地免费完成；
              <br />
              2. <strong>第二层（按需缺口调 AI）</strong>：仅对通过合规过滤的有效网站，按下方勾选模块提取主营业务摘要、边界同行研判（仅模糊企业转人工复核）与首封切入点；
              <br />
              3. <strong>第三层（安全确定性回退）</strong>：若未配置模式 B/C 大模型密钥或上游超时，自动无缝回退本地确定性评分规则，绝不中断流程。
            </div>
          </div>

          {/* 5 大模块化勾选 */}
          <div className="card">
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                flexWrap: "wrap",
                gap: 8,
                marginBottom: 12,
              }}
            >
              <h3 style={{ margin: 0 }}>选择要执行的深度挖掘模块</h3>
              <div className="btn-row">
                <button
                  type="button"
                  className="ecs-op-link"
                  onClick={() => setCheckedModules(AI_DEEP_MODULES.map((m) => m.id))}
                >
                  全选模块
                </button>
                <button
                  type="button"
                  className="ecs-op-link"
                  onClick={() => setCheckedModules(["crawl_products", "peer_review", "tier_pitch"])}
                >
                  仅选核心精简组合
                </button>
              </div>
            </div>

            <div className="ai-module-grid">
              {AI_DEEP_MODULES.map((mod) => {
                const checked = checkedModules.includes(mod.id);
                return (
                  <label
                    key={mod.id}
                    className={`ai-module-card ${checked ? "is-checked" : ""}`}
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleModule(mod.id)}
                    />
                    <div>
                      <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 4 }}>
                        {mod.title}
                      </div>
                      <div className="muted" style={{ fontSize: 12, lineHeight: 1.5 }}>
                        {mod.desc}
                      </div>
                      <div className="muted" style={{ fontSize: 11, marginTop: 6 }}>
                        预计缺口消耗：~{mod.estTokensPerLead} Tokens / 条
                      </div>
                    </div>
                  </label>
                );
              })}
            </div>

            {/* 预计 Token 消耗估算与触发按钮 */}
            <div
              style={{
                marginTop: 14,
                paddingTop: 14,
                borderTop: "1px solid var(--line)",
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                flexWrap: "wrap",
                gap: 12,
              }}
            >
              <div>
                <div style={{ fontSize: 13 }}>
                  已选模块 <strong>{checkedModules.length}</strong> / {AI_DEEP_MODULES.length} 个 ·
                  单条峰值估算约 <strong>~{perLeadEstTokens}</strong> Tokens（免费规则已命中的字段不重复消耗）
                </div>
                <div className="muted" style={{ fontSize: 12, marginTop: 3 }}>
                  先试跑 5 条预计消耗：
                  <strong>
                    ~{(Math.min(5, Math.max(1, candidateDeepLeads.length)) * perLeadEstTokens).toLocaleString()} Tokens
                  </strong>
                  {" · "}
                  当前在「全部线索」已勾选 <strong>{selectedIds.length}</strong> 条
                  {selectedIds.length > 0
                    ? `（预计 ~${(selectedIds.length * perLeadEstTokens).toLocaleString()} Tokens）`
                    : `（待挖掘候选共 ${candidateDeepLeads.length} 条，可先试跑 5 条验证效果）`}
                </div>
              </div>

              <div className="btn-row">
                <button
                  type="button"
                  onClick={() => switchTab("all")}
                >
                  去列表勾选线索
                </button>
                <button
                  type="button"
                  className="navy"
                  disabled={busy || candidateDeepLeads.length === 0 || checkedModules.length === 0}
                  onClick={() => handleRunAiDeep("trial5")}
                >
                  {busy ? "挖掘运行中…" : "先试跑 5 条"}
                </button>
                <button
                  type="button"
                  className="primary"
                  disabled={busy || selectedIds.length === 0 || checkedModules.length === 0}
                  onClick={() => handleRunAiDeep("selected")}
                >
                  {busy ? "挖掘运行中…" : `对已选线索开始挖掘 (${selectedIds.length})`}
                </button>
              </div>
            </div>
          </div>

          {/* 本次挖掘结果即时展示 */}
          {lastEnrichResult ? (
            <div className="card">
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  marginBottom: 10,
                }}
              >
                <h3 style={{ margin: 0 }}>
                  本轮深度挖掘结果（共 {lastEnrichResult.processed} 条 · LLM 调用{" "}
                  {lastEnrichResult.llm_calls} 次）
                </h3>
                <button
                  type="button"
                  className="ecs-op-link"
                  onClick={() => {
                    setSelectedIds(
                      lastEnrichResult.items
                        .filter((x) => getLeadLifecycle(x) === "ready")
                        .map((x) => x.id),
                    );
                    switchTab("all");
                  }}
                >
                  带入就绪买家去转入客户库 →
                </button>
              </div>
              <table className="ecs-table">
                <thead>
                  <tr>
                    <th>买家公司</th>
                    <th>分级 / 评分</th>
                    <th>同行与角色研判</th>
                    <th>主营摘要与切入点依据</th>
                    <th>状态</th>
                  </tr>
                </thead>
                <tbody>
                  {lastEnrichResult.items.map((lead) => {
                    const lc = getLeadLifecycle(lead);
                    const lcMeta = LIFECYCLE_META[lc] || { label: lc, className: "tag" };
                    return (
                      <tr key={lead.id}>
                        <td>
                          <button
                            type="button"
                            className="ecs-op-link"
                            style={{ fontWeight: 600 }}
                            onClick={() => setDetailLead(lead)}
                          >
                            {lead.company_name}
                          </button>
                          <div className="muted" style={{ fontSize: 12 }}>
                            {lead.website || lead.domain || "—"}
                          </div>
                        </td>
                        <td>
                          <strong>{lead.tier || "—"}</strong> · {lead.score ?? "—"} 分
                        </td>
                        <td style={{ fontSize: 12 }}>
                          <div>{lead.business_role || "buyer"}</div>
                          <div className="muted">{lead.role_reason || "—"}</div>
                        </td>
                        <td style={{ fontSize: 12, maxWidth: 360 }}>
                          <div>{lead.research?.summary || lead.website_excerpt || "—"}</div>
                          {lead.match_reason || lead.research?.match_reason ? (
                            <div className="muted" style={{ marginTop: 2 }}>
                              切入点：{lead.match_reason || lead.research?.match_reason}
                            </div>
                          ) : null}
                        </td>
                        <td>
                          <span className={lcMeta.className}>{lcMeta.label}</span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : null}

          {/* 疑似同行待人工复核面板（附原文证据） */}
          <div className="card">
            <h3>AI 疑似同行待人工拍板（{peerItems.length}）</h3>
            {peerItems.length === 0 ? (
              <p className="muted" style={{ margin: 0 }}>
                当前没有待人工复核的疑似同行线索（高置信同行已自动标记排除，明确海外买家已放行就绪）。
              </p>
            ) : (
              <table className="ecs-table">
                <thead>
                  <tr>
                    <th>企业名称 / 官网</th>
                    <th>疑似原因与原文证据</th>
                    <th>人工拍板操作</th>
                  </tr>
                </thead>
                <tbody>
                  {peerItems.map((peer) => (
                    <tr key={peer.lead_id}>
                      <td style={{ minWidth: 190 }}>
                        <div style={{ fontWeight: 600 }}>{peer.company_name}</div>
                        {safeHttpUrl(peer.website) ? (
                          <a href={safeHttpUrl(peer.website)} target="_blank" rel="noreferrer">
                            {peer.website}
                          </a>
                        ) : (
                          <span className="muted">{peer.website}</span>
                        )}
                      </td>
                      <td style={{ fontSize: 12 }}>
                        <div>{peer.role_reason || "兼具制造与经销词汇，需人工确认"}</div>
                        {(peer.role_evidence || []).slice(0, 3).map((ev, idx) => (
                          <div className="muted" key={idx} style={{ marginTop: 3 }}>
                            [{ev.side}] <code>{ev.term}</code>：{ev.snippet}
                          </div>
                        ))}
                      </td>
                      <td style={{ whiteSpace: "nowrap" }}>
                        <div className="btn-row">
                          <button
                            type="button"
                            className="primary"
                            disabled={busy}
                            onClick={() => handlePeerDecision(peer.lead_id, "buyer")}
                          >
                            确认为买家放行
                          </button>
                          <button
                            type="button"
                            className="danger"
                            disabled={busy}
                            onClick={() => handlePeerDecision(peer.lead_id, "peer")}
                          >
                            确认为同行排除
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>
      ) : null}

      {/* ==================== 标签页 3：数据分析 ==================== */}
      {tab === "analytics" ? (
        <div>
          <div className="page-head">
            <div>
              <h2>线索池有效率与历史搜索分析</h2>
              <p>实时统计各搜索批次原始入库、清洗后有效买家、有效邮箱覆盖率与转入客户库表现。</p>
            </div>
            <div className="btn-row" style={{ alignItems: "center" }}>
              <label className="field" style={{ flexDirection: "row", alignItems: "center" }}>
                <span>客户画像范围：</span>
                <select
                  value={profileFilter}
                  onChange={(e) => setProfileFilter(e.target.value)}
                >
                  <option value="all">全部客户画像</option>
                  {profiles.map((p) => (
                    <option key={p.id} value={String(p.id)}>
                      {profileTitle(p)}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          </div>

          <div className="stat-grid">
            <div className="stat-card">
              <span>线索池累计原始线索</span>
              <strong>{analytics?.summary.raw_count ?? 0}</strong>
              <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                历史搜索 {analytics?.summary.total_runs ?? 0} 批次 · 待清洗{" "}
                {analytics?.summary.uncleaned_count ?? 0} 条
              </div>
            </div>
            <div className="stat-card">
              <span>清洗后有效客户 / 有效率</span>
              <strong>
                {analytics?.summary.cleaned_count ?? 0}{" "}
                <em
                  style={{
                    fontStyle: "normal",
                    fontSize: 14,
                    color: "var(--ok)",
                    fontWeight: 600,
                  }}
                >
                  ({analytics?.summary.effective_rate_pct ?? 0}%)
                </em>
              </strong>
              <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                已清洗样本通过率 {analytics?.summary.cleaning_pass_rate_pct ?? 0}% · 已过滤排除{" "}
                {analytics?.summary.rejected_count ?? 0} 条
              </div>
            </div>
            <div className="stat-card">
              <span>有效公开邮箱覆盖</span>
              <strong>
                {analytics?.summary.valid_email_count ?? 0}{" "}
                <em
                  style={{
                    fontStyle: "normal",
                    fontSize: 14,
                    color: "var(--brand)",
                  }}
                >
                  ({analytics?.summary.valid_email_rate_pct ?? 0}%)
                </em>
              </strong>
              <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                通过语法与域名非退订校验
              </div>
            </div>
            <div className="stat-card">
              <span>已转入客户管理 (CRM)</span>
              <strong>
                {analytics?.summary.promoted_count ?? 0}{" "}
                <em style={{ fontStyle: "normal", fontSize: 14, color: "var(--muted)" }}>
                  ({analytics?.summary.promotion_rate_pct ?? 0}%)
                </em>
              </strong>
              <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                人工勾选去重转入正式跟单
              </div>
            </div>
          </div>

          <div className="card" style={{ padding: 0, overflow: "hidden" }}>
            <div style={{ padding: "14px 16px", borderBottom: "1px solid var(--line)" }}>
              <h3 style={{ margin: 0 }}>历史搜索记录明细</h3>
            </div>
            <div style={{ overflowX: "auto" }}>
              <table className="ecs-table">
                <thead>
                  <tr>
                    <th>搜索时间 / 批次</th>
                    <th>关键词</th>
                    <th>国家 / 城市</th>
                    <th>原始条数</th>
                    <th>清洗后条数</th>
                    <th>有效邮箱数</th>
                    <th>转入客户数</th>
                    <th>有效率 %</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {(analytics?.history || []).length === 0 ? (
                    <tr>
                      <td colSpan={9} className="muted" style={{ textAlign: "center", padding: 32 }}>
                        暂无历史搜索记录。前往「找客户」启动多渠道搜索后将在此自动汇总。
                      </td>
                    </tr>
                  ) : (
                    (analytics?.history || []).map((row) => (
                      <tr key={row.run_id}>
                        <td style={{ whiteSpace: "nowrap" }}>
                          <div style={{ fontWeight: 600 }}>
                            {formatDateTimeShort(row.searched_at || row.created_at)}
                          </div>
                          <div className="muted" style={{ fontSize: 11 }}>
                            #{row.run_id.slice(0, 10)}
                          </div>
                        </td>
                        <td style={{ maxWidth: 240 }}>
                          {row.keywords?.length ? (
                            row.keywords.map((kw, i) => (
                              <span className="tag" key={`${kw}-${i}`}>
                                {kw}
                              </span>
                            ))
                          ) : (
                            <span className="muted">画像/导入批次</span>
                          )}
                        </td>
                        <td style={{ fontSize: 12 }}>
                          <div>{row.countries?.length ? row.countries.join("、") : "全部国家"}</div>
                          {row.cities?.length ? (
                            <div className="muted">城市：{row.cities.join("、")}</div>
                          ) : null}
                        </td>
                        <td>{row.raw_count}</td>
                        <td>
                          <strong>{row.cleaned_count}</strong>
                        </td>
                        <td>{row.valid_email_count}</td>
                        <td>{row.promoted_count}</td>
                        <td>
                          <span
                            className={`tag ${
                              row.effective_rate_pct >= 50
                                ? "ok"
                                : row.effective_rate_pct > 0
                                  ? ""
                                  : "warn"
                            }`}
                          >
                            {row.effective_rate_pct}%
                          </span>
                        </td>
                        <td style={{ whiteSpace: "nowrap" }}>
                          <button
                            type="button"
                            className="ecs-op-link"
                            onClick={() => {
                              setRunScope(row.run_id);
                              switchTab("all");
                            }}
                          >
                            查看该批次 →
                          </button>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      ) : null}

      {/* ==================== 弹窗 1：多方式导入线索弹窗 ==================== */}
      {importOpen ? (
        <div className="modal-backdrop" onClick={() => setImportOpen(false)}>
          <div
            className="modal-card"
            style={{ width: "min(640px, 100%)" }}
            onClick={(e) => e.stopPropagation()}
          >
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                marginBottom: 12,
              }}
            >
              <h3 style={{ margin: 0 }}>导入候选买家到客户线索池</h3>
              <button type="button" onClick={() => setImportOpen(false)}>
                关闭
              </button>
            </div>
            <p className="muted" style={{ marginTop: 0, marginBottom: 12 }}>
              支持 CSV / Excel (.xlsx)、批量手动网址、展会/黄页/海关名录文本导入；入池时自动执行三级主键去重与黑名单拦截，随后可 0 Token 清洗后再择优转入客户管理。
            </p>

            <label className="field" style={{ marginBottom: 12 }}>
              <span>关联客户画像（可选）</span>
              <select
                value={importProfileId}
                onChange={(e) => setImportProfileId(e.target.value)}
              >
                <option value="">不限定画像（后续按产品/画像关联）</option>
                {profiles.map((p) => (
                  <option key={p.id} value={String(p.id)}>
                    {profileTitle(p)}
                  </option>
                ))}
              </select>
            </label>

            <div className="pool-tabs" style={{ marginBottom: 12 }}>
              <button
                type="button"
                className={`pool-tab ${importMode === "file" ? "active" : ""}`}
                onClick={() => setImportMode("file")}
              >
                上传 CSV / Excel 文件
              </button>
              <button
                type="button"
                className={`pool-tab ${importMode === "urls" ? "active" : ""}`}
                onClick={() => setImportMode("urls")}
              >
                手动输入网址列表
              </button>
              <button
                type="button"
                className={`pool-tab ${importMode === "csv" ? "active" : ""}`}
                onClick={() => setImportMode("csv")}
              >
                粘贴 CSV / 名单文本
              </button>
            </div>

            {importMode === "file" ? (
              <label className="field">
                <span>选择 .csv 或 .xlsx 文件（上限 2MB，单次最多 200 行，自动识别中英文表头）</span>
                <input
                  type="file"
                  accept=".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                  onChange={(e) => setImportFile(e.target.files?.[0] || null)}
                />
              </label>
            ) : importMode === "urls" ? (
              <label className="field">
                <span>每行输入一个海外买家企业官网 URL（单次最多 200 条）</span>
                <textarea
                  value={importUrlsText}
                  onChange={(e) => setImportUrlsText(e.target.value)}
                  placeholder={"https://nordic-outdoor.example.com\nhttps://pacific-lighting.example.com"}
                  style={{ minHeight: 120 }}
                />
              </label>
            ) : (
              <label className="field">
                <span>粘贴带表头的 CSV 文本（支持 company_name/公司名, website/官网, email/邮箱, country/国家, phone/电话 等）</span>
                <textarea
                  value={importCsvText}
                  onChange={(e) => setImportCsvText(e.target.value)}
                  placeholder={
                    "company_name,website,email,country,city\nNordic Home Retail AB,https://nordichomeretail.se,buying@nordichomeretail.se,Sweden,Stockholm"
                  }
                  style={{ minHeight: 120 }}
                />
              </label>
            )}

            {importResult ? (
              <div className="soft-hint" style={{ marginTop: 12, marginBottom: 0 }}>
                导入成功：新增 <strong>{importResult.created}</strong> 条 · 合并补全{" "}
                <strong>{importResult.merged_enriched ?? 0}</strong> 条 · 重复未变更{" "}
                {importResult.duplicate_unchanged ?? importResult.duplicates ?? 0} 条。
              </div>
            ) : null}

            <div className="btn-row" style={{ marginTop: 16, justifyContent: "flex-end" }}>
              <button type="button" onClick={() => setImportOpen(false)}>
                取消
              </button>
              <button
                type="button"
                className="primary"
                disabled={busy}
                onClick={handleSubmitImport}
              >
                {busy ? "导入去重中…" : "确认导入线索池"}
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {/* ==================== 弹窗 2：转入客户管理简洁汇总确认框 ==================== */}
      {promoteConfirmOpen ? (
        <div className="modal-backdrop" onClick={() => setPromoteConfirmOpen(false)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <h3>确认转入客户管理</h3>
            <p className="muted" style={{ marginTop: 4 }}>
              已勾选 <strong style={{ color: "var(--ink)" }}>{selectedIds.length}</strong> 条线索准备转入正式客户库（CRM）：
            </p>

            <div className="soft-hint" style={{ lineHeight: 1.7 }}>
              <div>
                • 已清洗就绪 / 待复核可转入：<strong>{promotePreviewStats.readyOrReview}</strong> 条
              </div>
              {promotePreviewStats.rawCount > 0 ? (
                <div>
                  • 尚未清洗（raw）：<strong>{promotePreviewStats.rawCount}</strong> 条
                </div>
              ) : null}
              {promotePreviewStats.alreadyPromoted + promotePreviewStats.rejectedCount > 0 ? (
                <div>
                  • 已在客户库或已排除（将自动跳过）：
                  <strong>
                    {promotePreviewStats.alreadyPromoted + promotePreviewStats.rejectedCount}
                  </strong>{" "}
                  条
                </div>
              ) : null}
              <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>
                合并去重规则：按「官网域名 → 联系邮箱 → 归一化公司名 + 国家」三级主键自动匹配现有客户库，非破坏性补全缺失联系方式与画像关联，绝不覆盖已有人工跟进阶段与纪要，严格零自动发信。
              </div>
            </div>

            {promotePreviewStats.rawCount > 0 ? (
              <label className="check-line" style={{ fontSize: 12 }}>
                <input
                  type="checkbox"
                  checked={includeRawOnPromote}
                  onChange={(e) => setIncludeRawOnPromote(e.target.checked)}
                />
                <span>
                  同时允许未清洗（raw）的 {promotePreviewStats.rawCount} 条线索直接转入（推荐先点「基础清洗 0 Token」）
                </span>
              </label>
            ) : null}

            <div className="btn-row" style={{ marginTop: 16, justifyContent: "flex-end" }}>
              <button type="button" onClick={() => setPromoteConfirmOpen(false)}>
                取消
              </button>
              <button
                type="button"
                className="primary"
                disabled={busy}
                onClick={handleConfirmPromote}
              >
                {busy ? "正在转入…" : `确认转入 (${selectedIds.length} 条)`}
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {/* ==================== 右侧抽屉：单条线索详情与证据检视 ==================== */}
      {detailLead ? (
        <div className="console-drawer-mask" onClick={() => setDetailLead(null)}>
          <aside className="console-drawer" onClick={(e) => e.stopPropagation()}>
            <div className="console-drawer-header">
              <div>
                <h3>{detailLead.company_name}</h3>
                <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>
                  {safeHttpUrl(detailLead.website) ? (
                    <a href={safeHttpUrl(detailLead.website)} target="_blank" rel="noreferrer">
                      {detailLead.website}
                    </a>
                  ) : (
                    detailLead.website || "无官网"
                  )}
                  {detailLead.country ? ` · ${detailLead.country}` : ""}
                  {detailLead.city ? ` / ${detailLead.city}` : ""}
                </div>
              </div>
              <div className="btn-row">
                <button
                  type="button"
                  onClick={() => openSimilarBuyers(detailLead)}
                >
                  找相似买家
                </button>
                <button type="button" onClick={() => setDetailLead(null)}>
                  关闭
                </button>
              </div>
            </div>

            <div className="console-drawer-body">
              <div className="card">
                <h3>命中关键词与采购信号</h3>
                <p style={{ margin: "0 0 6px" }}>命中关键词：{matchedKeywordLabel(detailLead)}</p>
                {purchaseSignalList(detailLead).length > 0 ? (
                  <div className="signal-tag-row">
                    {purchaseSignalList(detailLead).map((sig) => (
                      <span className="signal-tag" key={sig}>
                        {sig}
                      </span>
                    ))}
                    {detailLead.purchase_signal_score != null && detailLead.purchase_signal_score > 0 ? (
                      <span className="muted" style={{ fontSize: 12 }}>
                        信号分 {detailLead.purchase_signal_score}
                      </span>
                    ) : null}
                  </div>
                ) : (
                  <p className="muted" style={{ margin: 0 }}>
                    暂无规则采购信号
                  </p>
                )}
              </div>

              <div className="review-meta">
                <div>
                  <span className="muted">流程状态与分级</span>
                  <p>
                    {LIFECYCLE_META[getLeadLifecycle(detailLead)]?.label ||
                      getLeadLifecycle(detailLead)}{" "}
                    · 分级 {detailLead.tier || "未分级"}（{detailLead.score ?? "—"} 分）
                  </p>
                </div>
                <div>
                  <span className="muted">角色判定与站点状态</span>
                  <p>
                    {detailLead.business_role || "unknown"}（置信度{" "}
                    {detailLead.role_confidence ?? "—"}） · {detailLead.site_status || "—"}
                  </p>
                </div>
              </div>

              <div className="card">
                <h3>背调摘要与切入依据</h3>
                <p style={{ margin: "0 0 6px" }}>
                  {detailLead.research?.summary || detailLead.website_excerpt || "尚未执行清洗或背调。"}
                </p>
                <p className="muted" style={{ margin: 0 }}>
                  匹配依据：{detailLead.match_reason || detailLead.research?.match_reason || detailLead.role_reason || "—"}
                </p>
              </div>

              <div className="card">
                <h3>公开邮箱与联系方式（未经 SMTP 发信验证）</h3>
                {detailLead.phone ? <p>电话：{detailLead.phone}</p> : null}
                {(detailLead.contacts || []).filter((c) => c.email).length === 0 ? (
                  <p className="muted" style={{ margin: 0 }}>
                    {detailLead.email || "暂未提取到公开邮箱"}
                  </p>
                ) : (
                  (detailLead.contacts || [])
                    .filter((c) => c.email)
                    .map((c) => (
                      <div
                        key={c.id}
                        style={{
                          padding: "8px 0",
                          borderBottom: "1px solid var(--line)",
                          fontSize: 12,
                        }}
                      >
                        <strong>{c.email}</strong> · MX: {c.mx_status || "unchecked"} ·{" "}
                        {DELIVERABILITY_LABEL[c.deliverability_tier || ""] || "存疑"}
                        <div className="muted" style={{ marginTop: 2 }}>
                          角色：{c.role_type || "—"} · 来源：{c.email_source_url || "公开页面"} ·{" "}
                          {c.verify_reason || ""}
                        </div>
                      </div>
                    ))
                )}
              </div>

              {(detailLead.role_evidence || []).length > 0 ? (
                <div className="card">
                  <h3>同行 / 买家原文证据片段</h3>
                  {(detailLead.role_evidence || []).map((ev, idx) => (
                    <p key={idx} style={{ fontSize: 12 }}>
                      [{ev.side}] <strong>{ev.term}</strong>：{ev.snippet}
                      {ev.url && safeHttpUrl(ev.url) ? (
                        <>
                          <br />
                          <a href={safeHttpUrl(ev.url)} target="_blank" rel="noreferrer">
                            {ev.url}
                          </a>
                        </>
                      ) : null}
                    </p>
                  ))}
                </div>
              ) : null}

              {getLeadLifecycle(detailLead) === "needs_review" ||
              detailLead.peer_review_status === "pending" ? (
                <div className="card">
                  <h3>人工复核拍板</h3>
                  <label className="field">
                    <span>复核备注（可选）</span>
                    <input
                      value={peerNote}
                      onChange={(e) => setPeerNote(e.target.value)}
                      placeholder="记录判断依据…"
                    />
                  </label>
                  <div className="btn-row" style={{ marginTop: 10 }}>
                    <button
                      type="button"
                      className="primary"
                      disabled={busy}
                      onClick={() => handlePeerDecision(detailLead.id, "buyer")}
                    >
                      确认为目标买家放行
                    </button>
                    <button
                      type="button"
                      className="danger"
                      disabled={busy}
                      onClick={() => handlePeerDecision(detailLead.id, "peer")}
                    >
                      确认为同行并排除
                    </button>
                  </div>
                </div>
              ) : null}
            </div>
          </aside>
        </div>
      ) : null}

      {similarLead ? (
        <div className="modal-backdrop" onClick={() => setSimilarLead(null)}>
          <div
            className="modal-card similar-buyer-panel"
            style={{ width: "min(720px, 100%)" }}
            onClick={(e) => e.stopPropagation()}
          >
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                marginBottom: 10,
              }}
            >
              <h3 style={{ margin: 0 }}>找相似买家 · {similarLead.company_name}</h3>
              <button type="button" onClick={() => setSimilarLead(null)}>
                关闭
              </button>
            </div>
            <p className="muted" style={{ marginTop: 0 }}>
              根据当前线索生成检索词，勾选候选后加入线索池。本操作不会自动发信。
            </p>
            {similarBusy && !similarResult ? (
              <p className="muted">正在查找相似买家…</p>
            ) : null}
            {similarQueryText(similarResult?.queries).length > 0 ? (
              <div className="soft-hint">
                <strong>生成的检索词</strong>
                <div className="signal-tag-row" style={{ marginTop: 6 }}>
                  {similarQueryText(similarResult?.queries).map((query) => (
                    <span className="tag" key={query}>
                      {query}
                    </span>
                  ))}
                </div>
              </div>
            ) : null}
            {(similarResult?.items || []).length === 0 && similarResult && !similarBusy ? (
              <p className="muted">未找到相似买家。可稍后更换渠道或国家后再试。</p>
            ) : null}
            {(similarResult?.items || []).length > 0 ? (
              <table className="ecs-table">
                <thead>
                  <tr>
                    <th style={{ width: 36 }}>勾选</th>
                    <th>候选买家</th>
                    <th>相似原因</th>
                    <th>来源渠道</th>
                  </tr>
                </thead>
                <tbody>
                  {(similarResult?.items || []).map((item, idx) => {
                    const domain = similarItemDomain(item);
                    const checked = Boolean(domain && similarSelected.includes(domain));
                    const channel =
                      item.source_channel ||
                      item.acquisition_channel ||
                      item.channel ||
                      (item.sources || [])[0] ||
                      "";
                    return (
                      <tr key={`${domain || item.company_name || idx}`}>
                        <td>
                          <input
                            type="checkbox"
                            checked={checked}
                            disabled={!domain}
                            onChange={() => {
                              if (!domain) return;
                              setSimilarSelected((prev) =>
                                prev.includes(domain)
                                  ? prev.filter((x) => x !== domain)
                                  : [...prev, domain],
                              );
                            }}
                          />
                        </td>
                        <td>
                          <div style={{ fontWeight: 600 }}>{item.company_name || domain || "待解析企业"}</div>
                          <div className="muted" style={{ fontSize: 12 }}>
                            {item.website || domain || "—"}
                          </div>
                        </td>
                        <td style={{ fontSize: 12 }}>
                          {item.similarity_reason || item.reason || item.match_reason || "—"}
                        </td>
                        <td>
                          <span className="tag">{channelShortLabel(channel)}</span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            ) : null}
            {similarImported != null ? (
              <div className="soft-hint" style={{ marginTop: 10 }}>
                已加入线索池 {similarImported} 家。
              </div>
            ) : null}
            <div className="btn-row" style={{ marginTop: 16, justifyContent: "flex-end" }}>
              <button type="button" onClick={() => setSimilarLead(null)}>
                取消
              </button>
              <button
                type="button"
                className="primary"
                disabled={similarBusy || similarSelected.length === 0}
                onClick={importSimilarBuyers}
              >
                {similarBusy ? "处理中…" : `加入线索池 (${similarSelected.length})`}
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
