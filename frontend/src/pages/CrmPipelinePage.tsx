import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useOutletContext, useSearchParams } from "react-router-dom";
import { api } from "../api";
import Icon from "../components/Icons";
import {
  ALL_CHANNEL_FILTER_OPTIONS,
  COUNTRY_OPTIONS,
  DEDUP_LABEL_MAP,
  formatDateTimeShort,
  profileLinkedCount,
} from "../constants";
import { profileTitle } from "../profileLabel";
import { safeHttpUrl } from "../safeUrl";
import type {
  CrmAnalyticsResponse,
  CrmCustomer,
  CrmCustomerDetail,
  CrmImportCustomersResult,
  CrmImportCustomsResult,
  CrmImportTarget,
  CrmOverview,
  Profile,
} from "../types";
import SuppressionPage from "./SuppressionPage";

type Ctx = {
  profiles?: Profile[];
  currentProfileId?: number | null;
  profileEpoch?: number;
  enabledModules?: Record<string, boolean> | null;
  refreshDash?: () => Promise<void>;
};

const STAGES = [
  { id: "lead", label: "潜在买家" },
  { id: "contacted", label: "已首触" },
  { id: "replied", label: "已回复询盘" },
  { id: "sampling", label: "打样/寄样中" },
  { id: "quoting", label: "报价谈判" },
  { id: "won", label: "成交" },
  { id: "dormant", label: "沉睡" },
];

const STAGE_LABEL = Object.fromEntries(STAGES.map((item) => [item.id, item.label]));

type CustomerFormState = {
  company_name: string;
  country: string;
  profile_id: string;
  city: string;
  website: string;
  contact_name: string;
  contact_title: string;
  email: string;
  phone: string;
  whatsapp: string;
  source_channel: string;
  tier: string;
  stage: string;
  product_interest: string;
  estimated_value: string;
  next_followup_at: string;
  next_action: string;
  notes: string;
};

const EMPTY_FORM: CustomerFormState = {
  company_name: "",
  country: "",
  profile_id: "",
  city: "",
  website: "",
  contact_name: "",
  contact_title: "",
  email: "",
  phone: "",
  whatsapp: "",
  source_channel: "customer_import",
  tier: "",
  stage: "lead",
  product_interest: "",
  estimated_value: "",
  next_followup_at: "",
  next_action: "",
  notes: "",
};

function customerToForm(c: CrmCustomer): CustomerFormState {
  const amt = c.estimated_value ?? c.expected_amount_usd;
  return {
    company_name: c.company_name || "",
    country: c.country || "",
    profile_id: c.profile_id ? String(c.profile_id) : "",
    city: c.city || "",
    website: c.website || "",
    contact_name: c.contact_name || "",
    contact_title: c.contact_title || "",
    email: c.email || "",
    phone: c.phone || "",
    whatsapp: c.whatsapp || "",
    source_channel: c.source_channel || c.acquisition_channel || "",
    tier: c.tier && ["A", "B", "C"].includes(c.tier.toUpperCase()) ? c.tier.toUpperCase() : "",
    stage: c.stage || "lead",
    product_interest: c.product_interest || "",
    estimated_value: amt != null ? String(amt) : "",
    next_followup_at: (c.next_followup_at || c.next_action_due || "").slice(0, 10),
    next_action: c.next_action || "",
    notes: c.notes || "",
  };
}

function checkDirectImportKeywords(
  csvText: string,
  expectedKeywords: string[],
): { validRows: number; matchedRows: number; warning: string } {
  const lines = csvText
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean);
  if (lines.length < 2) {
    return {
      validRows: 0,
      matchedRows: 0,
      warning: "粘贴文本少于 2 行（需包含表头行 + 至少 1 行数据）。",
    };
  }
  const dataLines = lines.slice(1);
  if (expectedKeywords.length === 0) {
    return { validRows: dataLines.length, matchedRows: dataLines.length, warning: "" };
  }
  const loweredKws = expectedKeywords.map((k) => k.toLowerCase()).filter(Boolean);
  let matched = 0;
  for (const row of dataLines) {
    const low = row.toLowerCase();
    if (loweredKws.some((kw) => low.includes(kw))) matched += 1;
  }
  const warn =
    matched === 0 && loweredKws.length > 0
      ? `基础关键词检查提示：${dataLines.length} 行数据中未检测到当前画像产品词（${loweredKws
          .slice(0, 3)
          .join(" / ")}），仍允许直接录入（可选字段将留白并标记待数据清洗）。`
      : "";
  return { validRows: dataLines.length, matchedRows: matched, warning: warn };
}

/* ---------- 轻量纯 React / SVG 图表组件（无重型第三方依赖） ---------- */
function SvgStageFunnelChart({
  stages,
}: {
  stages: CrmAnalyticsResponse["stage_funnel"]["stages"];
}) {
  const maxCount = Math.max(1, ...stages.map((s) => s.count));
  const rowH = 34;
  const svgH = stages.length * rowH + 12;
  const colors = ["#1677ff", "#2f54eb", "#13c2c2", "#52c41a", "#faad14", "#389e0d", "#8f959e"];

  return (
    <svg
      viewBox={`0 0 520 ${svgH}`}
      style={{ width: "100%", height: "auto", display: "block" }}
      role="img"
      aria-label="客户跟进阶段漏斗图"
    >
      {stages.map((st, idx) => {
        const y = idx * rowH + 6;
        const barMaxW = 250;
        const barW = st.count > 0 ? Math.max(14, Math.round((st.count / maxCount) * barMaxW)) : 4;
        const xOffset = 110 + Math.round((barMaxW - barW) / 2);
        const color = colors[idx % colors.length];
        return (
          <g key={st.stage}>
            <text x={102} y={y + 19} textAnchor="end" fontSize="12" fill="#4e5969">
              {st.label}
            </text>
            <rect x={110} y={y + 4} width={barMaxW} height={22} rx={4} fill="#f2f3f5" />
            <rect x={xOffset} y={y + 4} width={barW} height={22} rx={4} fill={color} opacity={0.88} />
            <text x={370} y={y + 19} fontSize="12" fontWeight={600} fill="#1f2329">
              {st.count} 家 ({st.share_pct}%)
            </text>
            {st.amount_usd > 0 ? (
              <text x={456} y={y + 19} fontSize="11" fill="#646a73">
                ${Math.round(st.amount_usd).toLocaleString()}
              </text>
            ) : null}
          </g>
        );
      })}
    </svg>
  );
}

function SvgHorizontalBarChart({
  rows,
  emptyText,
}: {
  rows: { label: string; count: number; subText: string; color?: string }[];
  emptyText: string;
}) {
  if (rows.length === 0) {
    return <p className="muted" style={{ margin: "16px 0" }}>{emptyText}</p>;
  }
  const maxVal = Math.max(1, ...rows.map((r) => r.count));
  const rowH = 32;
  const svgH = rows.length * rowH + 10;

  return (
    <svg
      viewBox={`0 0 520 ${svgH}`}
      style={{ width: "100%", height: "auto", display: "block" }}
      role="img"
      aria-label="分布柱状图"
    >
      {rows.map((r, idx) => {
        const y = idx * rowH + 5;
        const barMaxW = 230;
        const barW = r.count > 0 ? Math.max(8, Math.round((r.count / maxVal) * barMaxW)) : 2;
        const labelShort = r.label.length > 14 ? `${r.label.slice(0, 13)}…` : r.label;
        return (
          <g key={`${r.label}-${idx}`}>
            <text x={126} y={y + 18} textAnchor="end" fontSize="12" fill="#4e5969">
              {labelShort}
            </text>
            <rect x={136} y={y + 5} width={barMaxW} height={18} rx={3} fill="#f2f3f5" />
            <rect
              x={136}
              y={y + 5}
              width={barW}
              height={18}
              rx={3}
              fill={r.color || "#1677ff"}
            />
            <text x={376} y={y + 18} fontSize="12" fontWeight={600} fill="#1f2329">
              {r.count}
            </text>
            <text x={412} y={y + 18} fontSize="11" fill="#646a73">
              {r.subText}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

export default function CrmPipelinePage() {
  const ctx = useOutletContext<Ctx>() || {};
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();

  const suppressionEnabled = ctx.enabledModules?.suppression !== false;
  const rawTab = searchParams.get("tab") || "customers";
  const activeTab: "customers" | "analytics" | "suppression" =
    rawTab === "suppression" && suppressionEnabled
      ? "suppression"
      : rawTab === "analytics"
        ? "analytics"
        : "customers";

  const rawProfileParam = searchParams.get("profile_id");
  const selectedProfileFilter: string =
    rawProfileParam && rawProfileParam !== "all" && /^\d+$/.test(rawProfileParam)
      ? rawProfileParam
      : "all";

  const [profiles, setProfiles] = useState<Profile[]>(ctx.profiles || []);
  const [data, setData] = useState<CrmOverview | null>(null);
  const [analytics, setAnalytics] = useState<CrmAnalyticsResponse | null>(null);
  const [view, setView] = useState<"list" | "board">("list");

  // 多维筛选状态：画像 / 目标产品 / 分级(A/B/C/未评级) / 国家 / 渠道 / 有效邮箱 / 跟进状态或时间 / 关键词
  const [productFilter, setProductFilter] = useState<string>(
    () => searchParams.get("product") || "",
  );
  const [tierFilter, setTierFilter] = useState<string>(() => searchParams.get("tier") || "");
  const [countryFilter, setCountryFilter] = useState<string>(
    () => searchParams.get("country") || "",
  );
  const [channelFilter, setChannelFilter] = useState<string>(
    () => searchParams.get("channel") || "",
  );
  const [emailFilter, setEmailFilter] = useState<string>(
    () => searchParams.get("has_email") || "",
  );
  const [stageFilter, setStageFilter] = useState<string>(() => searchParams.get("stage") || "");
  const [followupFilter, setFollowupFilter] = useState<string>(() =>
    searchParams.get("overdue") === "1" ? "overdue" : searchParams.get("outreach_status") || "",
  );
  const [keywordQuery, setKeywordQuery] = useState<string>(() => searchParams.get("q") || "");

  // 新建 / 编辑客户右侧抽屉（共用完整外贸字段表单）
  const [drawerMode, setDrawerMode] = useState<"closed" | "create" | "edit">("closed");
  const [detail, setDetail] = useState<CrmCustomerDetail | null>(null);
  const [form, setForm] = useState<CustomerFormState>(EMPTY_FORM);
  const [note, setNote] = useState("");

  // 导入名单引导框 & 直接导入弹窗（direct_import=true）
  const [importGuideOpen, setImportGuideOpen] = useState<boolean>(
    () => rawTab === "import",
  );
  const [directImportOpen, setDirectImportOpen] = useState(false);
  const [importTarget, setImportTarget] = useState<CrmImportTarget>("lead_pool");
  const [directImportKind, setDirectImportKind] = useState<"customers" | "customs">("customers");
  const [importProfileId, setImportProfileId] = useState<string>("");
  const [directFile, setDirectFile] = useState<File | null>(null);
  const [directCsvText, setDirectCsvText] = useState<string>("");
  const [directSourceLabel, setDirectSourceLabel] = useState<string>("展会与黄页客户名录");
  const [directSourceChannel, setDirectSourceChannel] = useState<string>("customer_import");
  const [directCheckKeyword, setDirectCheckKeyword] = useState<string>("");
  const [customsResult, setCustomsResult] = useState<CrmImportCustomsResult | null>(null);
  const [customersResult, setCustomersResult] = useState<CrmImportCustomersResult | null>(null);

  const [busy, setBusy] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  useEffect(() => {
    if (searchParams.get("tab") === "import") {
      setImportGuideOpen(true);
      const next = new URLSearchParams(searchParams);
      next.delete("tab");
      setSearchParams(next, { replace: true });
    }
    const stParam = searchParams.get("stage");
    if (stParam !== null) setStageFilter(stParam);
    if (searchParams.get("overdue") === "1") setFollowupFilter("overdue");
  }, [searchParams]);

  async function loadProfilesList() {
    const res = await api.listProfiles();
    setProfiles(res.items);
    if (!importProfileId) {
      if (selectedProfileFilter !== "all") setImportProfileId(selectedProfileFilter);
      else if (res.current_profile_id) setImportProfileId(String(res.current_profile_id));
      else if (res.items[0]) setImportProfileId(String(res.items[0].id));
    }
  }

  useEffect(() => {
    loadProfilesList().catch(() => undefined);
  }, [ctx.profileEpoch]);

  useEffect(() => {
    if (selectedProfileFilter !== "all") {
      setImportProfileId(selectedProfileFilter);
    }
  }, [selectedProfileFilter]);

  const backendQueryParams = useMemo<Record<string, string | undefined>>(() => {
    let outreachStatus: string | undefined;
    let needsCleaning: string | undefined;
    if (
      followupFilter === "none" ||
      followupFilter === "draft" ||
      followupFilter === "sent" ||
      followupFilter === "replied"
    ) {
      outreachStatus = followupFilter;
    } else if (followupFilter === "needs_cleaning") {
      needsCleaning = "true";
    }
    return {
      profile_id: selectedProfileFilter === "all" ? "all" : selectedProfileFilter,
      product: productFilter.trim() || undefined,
      tier: tierFilter || undefined,
      country: countryFilter || undefined,
      source_channel: channelFilter || undefined,
      has_email: emailFilter || undefined,
      stage: stageFilter || undefined,
      outreach_status: outreachStatus,
      needs_cleaning: needsCleaning,
      q: keywordQuery.trim() || undefined,
    };
  }, [
    selectedProfileFilter,
    productFilter,
    tierFilter,
    countryFilter,
    channelFilter,
    emailFilter,
    stageFilter,
    followupFilter,
    keywordQuery,
  ]);

  async function loadCustomers() {
    const overview = await api.crmOverview(backendQueryParams);
    setData(overview);
  }

  async function loadCrmAnalytics() {
    const res = await api.crmAnalytics({
      profile_id: selectedProfileFilter === "all" ? "all" : selectedProfileFilter,
      days: 30,
    });
    setAnalytics(res);
  }

  useEffect(() => {
    if (activeTab === "customers") {
      loadCustomers().catch((err: Error) => setError(err.message));
    } else if (activeTab === "analytics") {
      loadCrmAnalytics().catch((err: Error) => setError(err.message));
    }
  }, [activeTab, backendQueryParams, ctx.profileEpoch]);

  function switchSubTab(nextTab: "customers" | "analytics" | "suppression") {
    const next = new URLSearchParams(searchParams);
    if (nextTab === "customers") next.delete("tab");
    else next.set("tab", nextTab);
    setSearchParams(next);
  }

  function handleProfileFilterChange(nextVal: string) {
    const next = new URLSearchParams(searchParams);
    if (!nextVal || nextVal === "all") next.delete("profile_id");
    else next.set("profile_id", nextVal);
    setSearchParams(next);
  }

  const productOptions = useMemo(() => {
    const seen = new Set<string>();
    const out: string[] = [];
    for (const p of profiles) {
      const tp = (p.target_product || "").trim();
      if (tp && !seen.has(tp.toLowerCase())) {
        seen.add(tp.toLowerCase());
        out.push(tp);
      }
      for (const pl of p.product_lines || []) {
        const name = (pl.name || pl.zh || "").trim();
        if (name && !seen.has(name.toLowerCase())) {
          seen.add(name.toLowerCase());
          out.push(name);
        }
      }
    }
    return out;
  }, [profiles]);

  // 前端补充按跟进日期过滤（逾期未跟进 / 7天内待跟进 / 未设跟进日期）
  const customers = useMemo(() => {
    const rawList = data?.customers || [];
    if (
      followupFilter !== "overdue" &&
      followupFilter !== "upcoming7" &&
      followupFilter !== "no_followup_date"
    ) {
      return rawList;
    }
    const today = new Date().toISOString().slice(0, 10);
    const in7 = new Date(Date.now() + 7 * 86400_000).toISOString().slice(0, 10);
    return rawList.filter((item) => {
      const due = (item.next_followup_at || item.next_action_due || "").slice(0, 10);
      if (followupFilter === "no_followup_date") return !due;
      if (item.stage === "won" || item.stage === "dormant") return false;
      if (followupFilter === "overdue") return Boolean(due && due < today);
      return Boolean(due && due >= today && due <= in7);
    });
  }, [data?.customers, followupFilter]);

  const funnel = data?.funnel;

  const grouped = useMemo(() => {
    const map: Record<string, CrmCustomer[]> = {};
    for (const stage of STAGES) map[stage.id] = [];
    for (const item of customers) {
      const stage = map[item.stage] ? item.stage : "lead";
      map[stage].push(item);
    }
    return map;
  }, [customers]);

  async function exportAs(format: "csv" | "xlsx") {
    setExporting(true);
    setError("");
    try {
      await api.downloadExport("crm", format, backendQueryParams);
    } catch (err) {
      setError(err instanceof Error ? err.message : "导出失败");
    } finally {
      setExporting(false);
    }
  }

  // 直接下拉切换任意合法阶段（无线性推进按钮）
  async function moveStage(id: number, nextStage: string) {
    setBusy(true);
    setError("");
    try {
      await api.patchCrmCustomer(id, { stage: nextStage });
      await loadCustomers();
      if (detail?.customer.id === id) {
        const refreshed = await api.getCrmCustomer(id);
        setDetail(refreshed);
        setForm(customerToForm(refreshed.customer));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "阶段更新失败");
    } finally {
      setBusy(false);
    }
  }

  function openCreateDrawer() {
    const defaultPid =
      selectedProfileFilter !== "all"
        ? selectedProfileFilter
        : ctx.currentProfileId
          ? String(ctx.currentProfileId)
          : profiles[0]
            ? String(profiles[0].id)
            : "";
    setDetail(null);
    setForm({ ...EMPTY_FORM, profile_id: defaultPid });
    setNote("");
    setError("");
    setDrawerMode("create");
  }

  async function openEditDrawer(id: number) {
    setError("");
    try {
      const det = await api.getCrmCustomer(id);
      setDetail(det);
      setForm(customerToForm(det.customer));
      setNote("");
      setDrawerMode("edit");
    } catch (err) {
      setError(err instanceof Error ? err.message : "无法加载客户详情");
    }
  }

  async function handleSaveCustomerForm() {
    const cleanName = form.company_name.trim();
    const cleanCountry = form.country.trim();
    if (!cleanName) {
      setError("请填写必填项：公司名称 *");
      return;
    }
    if (!cleanCountry) {
      setError("请填写必填项：国家 / 地区 *");
      return;
    }
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const targetPid = form.profile_id ? Number(form.profile_id) : undefined;
      const estNum = form.estimated_value.trim() ? Number(form.estimated_value.trim()) : null;
      const payload: Record<string, unknown> = {
        company_name: cleanName,
        country: cleanCountry,
        profile_id: targetPid,
        city: form.city.trim(),
        website: form.website.trim(),
        contact_name: form.contact_name.trim(),
        contact_title: form.contact_title.trim(),
        email: form.email.trim(),
        phone: form.phone.trim(),
        whatsapp: form.whatsapp.trim(),
        source_channel: form.source_channel || undefined,
        tier: form.tier,
        stage: form.stage || "lead",
        product_interest: form.product_interest.trim(),
        estimated_value: estNum != null && !Number.isNaN(estNum) ? estNum : null,
        expected_amount_usd: estNum != null && !Number.isNaN(estNum) ? estNum : null,
        next_followup_at: form.next_followup_at.trim(),
        next_action_due: form.next_followup_at.trim(),
        next_action: form.next_action.trim(),
        notes: form.notes,
      };

      if (drawerMode === "create") {
        if (targetPid && targetPid !== ctx.currentProfileId) {
          await api.activateProfile(targetPid);
        }
        await api.createCrmCustomer(payload);
        setDrawerMode("closed");
        setMessage(`已新建客户「${cleanName}」。`);
      } else if (detail) {
        await api.patchCrmCustomer(detail.customer.id, payload);
        const refreshed = await api.getCrmCustomer(detail.customer.id);
        setDetail(refreshed);
        setForm(customerToForm(refreshed.customer));
        setMessage(`已保存客户「${cleanName}」的全部外贸信息。`);
      }
      await loadCustomers();
      await loadProfilesList();
      await ctx.refreshDash?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存客户信息失败");
    } finally {
      setBusy(false);
    }
  }

  async function addNote() {
    if (!detail || !note.trim()) return;
    setBusy(true);
    setError("");
    try {
      await api.addCrmNote(detail.customer.id, note);
      setNote("");
      setDetail(await api.getCrmCustomer(detail.customer.id));
    } catch (err) {
      setError(err instanceof Error ? err.message : "纪要保存失败");
    } finally {
      setBusy(false);
    }
  }

  // 点击未评级 / needs_cleaning 客户的「去数据清洗」入口
  async function jumpToLeadPoolCleaning(item: CrmCustomer) {
    setBusy(true);
    setError("");
    try {
      if (!item.lead_id) {
        await api.importLeads({
          profile_id: item.profile_id || undefined,
          rows: [
            {
              company_name: item.company_name,
              website: item.website || "",
              email: item.email || "",
              phone: item.phone || "",
              country: item.country || "",
              city: item.city || "",
              contact_name: item.contact_name || "",
            },
          ],
        });
      }
      navigate(`/leads?q=${encodeURIComponent(item.company_name)}`);
    } catch {
      navigate(`/leads?q=${encodeURIComponent(item.company_name)}`);
    } finally {
      setBusy(false);
    }
  }

  // 导入去向：进入线索池（target=lead_pool）或直接写入客户库（direct_import=true）
  const activeImportProfile = useMemo(
    () => (importProfileId ? profiles.find((p) => String(p.id) === importProfileId) || null : null),
    [profiles, importProfileId],
  );

  const keywordCheckInfo = useMemo(() => {
    if (!directCsvText.trim()) return null;
    const kws: string[] = [];
    if (directCheckKeyword.trim()) {
      kws.push(
        ...directCheckKeyword
          .split(/[,，/]+/)
          .map((s) => s.trim())
          .filter(Boolean),
      );
    } else if (activeImportProfile?.target_product) {
      kws.push(activeImportProfile.target_product);
    }
    return checkDirectImportKeywords(directCsvText, kws);
  }, [directCsvText, directCheckKeyword, activeImportProfile]);

  async function handleDirectImportSubmit() {
    if (!directFile && !directCsvText.trim()) {
      setError("请选择 Excel (.xlsx) / CSV 文件，或粘贴 CSV 文本");
      return;
    }
    if (!directFile && keywordCheckInfo && keywordCheckInfo.validRows === 0) {
      setError(keywordCheckInfo.warning);
      return;
    }
    setBusy(true);
    setError("");
    setMessage("");
    setCustomsResult(null);
    setCustomersResult(null);
    try {
      const pid = importProfileId ? Number(importProfileId) : null;
      const toLeadPool = importTarget === "lead_pool";
      if (directImportKind === "customs") {
        const res = directFile
          ? await api.importCustomsFile(directFile, {
              profileId: pid,
              sourceLabel: directSourceLabel.trim() || (toLeadPool ? "海关提单导入线索池" : "海关提单直接导入"),
              directImport: !toLeadPool,
              target: importTarget,
            })
          : await api.importCustomsText({
              csv_text: directCsvText,
              profile_id: pid,
              source_label: directSourceLabel.trim() || (toLeadPool ? "海关提单导入线索池" : "海关提单直接导入"),
              direct_import: !toLeadPool,
              target: importTarget,
              into_lead_pool: toLeadPool,
            });
        setCustomsResult(res);
        const leadCount = res.lead_ids?.length ?? (toLeadPool ? res.created : 0);
        setMessage(
          `海关数据导入完成（去向 ${(res.target || importTarget) === "lead_pool" ? "线索池" : "客户库"}）：读取 ${res.input_rows} 行 → 归并 ${res.merged_groups} 组，新增 ${res.created} 条，生成线索 ${leadCount} 条。${
            toLeadPool ? "已进入线索池，请继续基础清洗。" : "已直接写入客户库。"
          }`,
        );
      } else {
        const res = directFile
          ? await api.importCustomersFile(directFile, {
              profileId: pid,
              sourceLabel: directSourceLabel.trim() || (toLeadPool ? "客户名单导入线索池" : "客户名单直接导入"),
              sourceChannel: directSourceChannel,
              directImport: !toLeadPool,
              target: importTarget,
            })
          : await api.importCustomersText({
              csv_text: directCsvText,
              profile_id: pid,
              source_label: directSourceLabel.trim() || (toLeadPool ? "客户名单导入线索池" : "客户名单直接导入"),
              source_channel: directSourceChannel,
              direct_import: !toLeadPool,
              target: importTarget,
              into_lead_pool: toLeadPool,
            });
        setCustomersResult(res);
        const leadCount = res.lead_ids?.length ?? (toLeadPool ? res.created : 0);
        setMessage(
          `客户名单导入完成（去向 ${(res.target || importTarget) === "lead_pool" ? "线索池" : "客户库"}）：读取 ${res.input_rows} 行，新增 ${res.created} 条，生成线索 ${leadCount} 条，黑名单跳过 ${res.suppressed_skipped} 家。${
            toLeadPool ? "已进入线索池，请继续基础清洗。" : "未评级记录已标注「去数据清洗」入口。"
          }`,
        );
      }
      setDirectFile(null);
      setDirectCsvText("");
      await loadCustomers();
      await loadProfilesList();
      await ctx.refreshDash?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "直接导入失败");
    } finally {
      setBusy(false);
    }
  }

  const activeFilterProfile =
    selectedProfileFilter !== "all"
      ? profiles.find((p) => String(p.id) === selectedProfileFilter) || null
      : null;

  const hasActiveFilters =
    selectedProfileFilter !== "all" ||
    Boolean(productFilter) ||
    Boolean(tierFilter) ||
    Boolean(countryFilter) ||
    Boolean(channelFilter) ||
    Boolean(emailFilter) ||
    Boolean(stageFilter) ||
    Boolean(followupFilter) ||
    Boolean(keywordQuery);

  function resetAllFilters() {
    setProductFilter("");
    setTierFilter("");
    setCountryFilter("");
    setChannelFilter("");
    setEmailFilter("");
    setStageFilter("");
    setFollowupFilter("");
    setKeywordQuery("");
    handleProfileFilterChange("all");
  }

  return (
    <div>
      {/* 顶部一级标签页：客户列表与漏斗 | 多维分析 | 退订黑名单 */}
      <div className="console-top-tabs">
        <div className="console-top-tabs-list" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "customers"}
            className={`console-top-tab ${activeTab === "customers" ? "active" : ""}`}
            onClick={() => switchSubTab("customers")}
          >
            <span>客户列表与漏斗</span>
            {funnel ? <span className="tab-count-badge">{funnel.total}</span> : null}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "analytics"}
            className={`console-top-tab ${activeTab === "analytics" ? "active" : ""}`}
            onClick={() => switchSubTab("analytics")}
          >
            <span>多维数据分析</span>
          </button>
          {suppressionEnabled ? (
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "suppression"}
              className={`console-top-tab ${activeTab === "suppression" ? "active" : ""}`}
              onClick={() => switchSubTab("suppression")}
            >
              <span>退订黑名单</span>
            </button>
          ) : null}
        </div>
        <div className="muted" style={{ fontSize: 12 }}>
          非破坏性去重合并 · 直接下拉改阶段 · 零自动发信
        </div>
      </div>

      {error ? <div className="error">{error}</div> : null}
      {message ? <div className="success">{message}</div> : null}

      {/* ==================== 标签页 3：退订黑名单 ==================== */}
      {activeTab === "suppression" ? (
        <SuppressionPage embedded />
      ) : activeTab === "analytics" ? (
        /* ==================== 标签页 2：多维数据分析（纯 React/SVG） ==================== */
        <div>
          <div className="page-head">
            <div>
              <h2>
                客户多维数据分析
                {activeFilterProfile ? ` · ${profileTitle(activeFilterProfile)}` : ""}
              </h2>
              <p>基于客户库实时统计国家分布、7 阶段转化漏斗、A/B/C 分级结构与各获客渠道转化率。</p>
            </div>
            <div className="btn-row" style={{ alignItems: "center" }}>
              <label className="field" style={{ flexDirection: "row", alignItems: "center" }}>
                <span>客户画像范围：</span>
                <select
                  value={selectedProfileFilter}
                  onChange={(e) => handleProfileFilterChange(e.target.value)}
                >
                  <option value="all">全部客户画像</option>
                  {profiles.map((prof) => (
                    <option key={prof.id} value={String(prof.id)}>
                      {profileTitle(prof)}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          </div>

          <div className="stat-grid">
            <div className="stat-card">
              <span>客户总数</span>
              <strong>{analytics?.total_customers ?? 0}</strong>
            </div>
            <div className="stat-card">
              <span>成交客户 / 成交率</span>
              <strong>
                {analytics?.won_count ?? 0}{" "}
                <em style={{ fontStyle: "normal", fontSize: 14, color: "var(--ok)" }}>
                  ({analytics?.won_rate ?? 0}%)
                </em>
              </strong>
            </div>
            <div className="stat-card">
              <span>预计成单总额 USD</span>
              <strong>${(analytics?.expected_amount_usd ?? 0).toLocaleString()}</strong>
            </div>
            <div className="stat-card">
              <span>A 级高意向客户</span>
              <strong>{analytics?.tier_counts?.A ?? 0}</strong>
            </div>
          </div>

          <div className="svg-chart-grid">
            <div className="card" style={{ marginBottom: 0 }}>
              <h3>跟进阶段转化漏斗</h3>
              {analytics?.stage_funnel?.stages ? (
                <SvgStageFunnelChart stages={analytics.stage_funnel.stages} />
              ) : (
                <p className="muted">暂无漏斗数据</p>
              )}
              {(analytics?.stage_funnel?.conversions || []).length > 0 ? (
                <div
                  className="muted"
                  style={{
                    fontSize: 11,
                    marginTop: 8,
                    paddingTop: 8,
                    borderTop: "1px solid var(--line)",
                    display: "flex",
                    flexWrap: "wrap",
                    gap: "4px 12px",
                  }}
                >
                  {analytics!.stage_funnel.conversions.map((c) => (
                    <span key={`${c.from}-${c.to}`}>
                      {c.from_label}→{c.to_label}: <strong>{c.rate}%</strong>
                    </span>
                  ))}
                </div>
              ) : null}
            </div>

            <div className="card" style={{ marginBottom: 0 }}>
              <h3>国家 / 市场分布（Top 8）</h3>
              <SvgHorizontalBarChart
                emptyText="暂无国家分布数据"
                rows={(analytics?.country_distribution || []).slice(0, 8).map((item) => ({
                  label: item.country,
                  count: item.count,
                  subText: `${item.share_pct}% · 成交 ${item.won_count}`,
                  color: "#1677ff",
                }))}
              />
            </div>
          </div>

          <div className="svg-chart-grid">
            <div className="card" style={{ marginBottom: 0 }}>
              <h3>A / B / C / 未评级分级分布</h3>
              <SvgHorizontalBarChart
                emptyText="暂无客户分级数据"
                rows={(analytics?.tier_distribution || []).map((item) => ({
                  label: item.tier === "unrated" ? "未评级" : `${item.tier} 级客户`,
                  count: item.count,
                  subText: `${item.share_pct}% · $${Math.round(
                    item.expected_amount_usd,
                  ).toLocaleString()}`,
                  color:
                    item.tier === "A"
                      ? "#389e0d"
                      : item.tier === "B"
                        ? "#1677ff"
                        : item.tier === "C"
                          ? "#d48806"
                          : "#8f959e",
                }))}
              />
            </div>

            <div className="card" style={{ marginBottom: 0 }}>
              <h3>来源渠道分布与触达转化</h3>
              <SvgHorizontalBarChart
                emptyText="暂无来源渠道数据"
                rows={(analytics?.source_channel_conversion || []).slice(0, 8).map((item) => ({
                  label: item.label || item.source_channel,
                  count: item.total,
                  subText: `触达 ${item.contact_rate}% · 回复 ${item.reply_rate}%`,
                  color: "#2f54eb",
                }))}
              />
            </div>
          </div>

          {(analytics?.profile_comparison || []).length > 0 ? (
            <div className="card">
              <h3>各客户画像表现对比</h3>
              <table className="ecs-table">
                <thead>
                  <tr>
                    <th>客户画像</th>
                    <th>客户数</th>
                    <th>关联线索数</th>
                    <th>A 级客户</th>
                    <th>触达率 %</th>
                    <th>成交率 %</th>
                    <th>预计金额 USD</th>
                  </tr>
                </thead>
                <tbody>
                  {analytics!.profile_comparison.map((row, idx) => (
                    <tr key={`${row.profile_id ?? "unbound"}-${idx}`}>
                      <td>
                        <strong>{row.profile_name}</strong>
                      </td>
                      <td>{row.customer_count}</td>
                      <td>{row.lead_count}</td>
                      <td>{row.tier_a_count}</td>
                      <td>{row.contact_rate}%</td>
                      <td>{row.won_rate}%</td>
                      <td>${row.expected_amount_usd.toLocaleString()}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </div>
      ) : (
        /* ==================== 标签页 1：客户列表与漏斗 ==================== */
        <div>
          <div className="page-head">
            <div>
              <h2>
                客户管理
                {activeFilterProfile ? ` · ${profileTitle(activeFilterProfile)}` : ""}
              </h2>
              <p>
                沉淀已确认跟进的海外买家：支持多维筛选、任意阶段直接下拉切换与完整外贸档案管理。
              </p>
            </div>
            <div className="btn-row">
              <button
                type="button"
                onClick={() => setView(view === "list" ? "board" : "list")}
              >
                {view === "list" ? "切换 7 阶段看板" : "切换列表视图"}
              </button>
              <button type="button" onClick={() => setImportGuideOpen(true)}>
                <Icon name="upload" />
                <span style={{ marginLeft: 4 }}>导入名单</span>
              </button>
              <button type="button" className="primary" onClick={openCreateDrawer}>
                + 手动新建客户
              </button>
              <button type="button" disabled={exporting} onClick={() => exportAs("csv")}>
                导出 CSV
              </button>
              <button type="button" disabled={exporting} onClick={() => exportAs("xlsx")}>
                导出 Excel
              </button>
            </div>
          </div>

          {/* 多维筛选面板 */}
          <div className="card">
            <div className="filter-grid-compact">
              <label className="field">
                <span>客户画像</span>
                <select
                  value={selectedProfileFilter}
                  onChange={(e) => handleProfileFilterChange(e.target.value)}
                >
                  <option value="all">全部客户画像</option>
                  {profiles.map((prof) => (
                    <option key={prof.id} value={String(prof.id)}>
                      {profileTitle(prof)}（{profileLinkedCount(prof)}）
                    </option>
                  ))}
                </select>
              </label>

              <label className="field">
                <span>目标产品</span>
                <input
                  list="crm-product-options"
                  value={productFilter}
                  onChange={(e) => setProductFilter(e.target.value)}
                  placeholder="输入或选择产品线"
                />
                <datalist id="crm-product-options">
                  {productOptions.map((prod) => (
                    <option key={prod} value={prod} />
                  ))}
                </datalist>
              </label>

              <label className="field">
                <span>分级</span>
                <select value={tierFilter} onChange={(e) => setTierFilter(e.target.value)}>
                  <option value="">全部分级</option>
                  <option value="A">A 级</option>
                  <option value="B">B 级</option>
                  <option value="C">C 级</option>
                  <option value="unrated">未评级</option>
                </select>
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
                <span>来源渠道</span>
                <select
                  value={channelFilter}
                  onChange={(e) => setChannelFilter(e.target.value)}
                >
                  <option value="">全部渠道</option>
                  {ALL_CHANNEL_FILTER_OPTIONS.map((opt) => (
                    <option key={opt.key} value={opt.key}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </label>

              <label className="field">
                <span>有效邮箱</span>
                <select value={emailFilter} onChange={(e) => setEmailFilter(e.target.value)}>
                  <option value="">全部</option>
                  <option value="true">有联系邮箱</option>
                  <option value="false">暂无邮箱</option>
                </select>
              </label>

              <label className="field">
                <span>跟进阶段</span>
                <select value={stageFilter} onChange={(e) => setStageFilter(e.target.value)}>
                  <option value="">全部阶段</option>
                  {STAGES.map((st) => (
                    <option key={st.id} value={st.id}>
                      {st.label}
                    </option>
                  ))}
                </select>
              </label>

              <label className="field">
                <span>跟进状态 / 时间</span>
                <select
                  value={followupFilter}
                  onChange={(e) => setFollowupFilter(e.target.value)}
                >
                  <option value="">全部跟进状态</option>
                  <option value="overdue">逾期未跟进</option>
                  <option value="upcoming7">近 7 天内待跟进</option>
                  <option value="no_followup_date">未设下次跟进时间</option>
                  <option value="needs_cleaning">待数据清洗</option>
                  <option value="none">未触达</option>
                  <option value="draft">已有待审草稿</option>
                  <option value="sent">已首触跟进</option>
                  <option value="replied">客户已回复</option>
                </select>
              </label>

              <label className="field">
                <span>关键词</span>
                <input
                  value={keywordQuery}
                  onChange={(e) => setKeywordQuery(e.target.value)}
                  placeholder="公司名 / 联系人 / 邮箱 / WhatsApp / 产品"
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
              <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                <span className="muted" style={{ fontSize: 12 }}>
                  当前匹配 <strong>{customers.length}</strong> 家客户
                </span>
                {hasActiveFilters ? (
                  <button type="button" className="ecs-op-link" onClick={resetAllFilters}>
                    重置筛选
                  </button>
                ) : null}
              </div>
              <button
                type="button"
                className="ecs-op-link"
                onClick={() => switchSubTab("analytics")}
              >
                查看国家 / 漏斗 / 分级 / 渠道图表分析 →
              </button>
            </div>
          </div>

          {funnel ? (
            <div className="stat-grid crm-funnel-stats">
              <div className="stat-card">
                <span>{activeFilterProfile ? "该画像关联客户数" : "全部画像客户总数"}</span>
                <strong>{funnel.total}</strong>
              </div>
              <div className="stat-card">
                <span>成交转化率</span>
                <strong>{funnel.won_rate}%</strong>
              </div>
              <div className="stat-card">
                <span>预计成单总额 USD</span>
                <strong>${funnel.expected_amount_usd.toLocaleString()}</strong>
              </div>
              <div className="stat-card">
                <span>逾期未跟进</span>
                <strong>{funnel.overdue_count}</strong>
              </div>
            </div>
          ) : null}

          {view === "board" ? (
            <div className="crm-board">
              {STAGES.map((stage) => (
                <div
                  className="crm-column"
                  key={stage.id}
                  onDragOver={(event) => event.preventDefault()}
                  onDrop={(event) => {
                    const id = Number(event.dataTransfer.getData("text/plain"));
                    if (id) moveStage(id, stage.id).catch(() => undefined);
                  }}
                >
                  <div className="crm-column-head">
                    <strong>{stage.label}</strong>
                    <span>{grouped[stage.id]?.length || 0}</span>
                  </div>
                  {(grouped[stage.id] || []).map((item) => {
                    const isUnrated =
                      !item.tier || !["A", "B", "C"].includes(item.tier.toUpperCase());
                    return (
                      <article
                        className="crm-card"
                        key={item.id}
                        draggable
                        onDragStart={(event) =>
                          event.dataTransfer.setData("text/plain", String(item.id))
                        }
                      >
                        <button
                          type="button"
                          className="linkish"
                          style={{ fontWeight: 600 }}
                          onClick={() => openEditDrawer(item.id)}
                        >
                          {item.company_name}
                        </button>
                        <div className="muted" style={{ fontSize: 12, marginTop: 3 }}>
                          {isUnrated ? "未评级" : `${item.tier} 级`} ·{" "}
                          {item.country || "国家待补全"}
                        </div>
                        <div className="muted" style={{ fontSize: 12 }}>
                          {item.email || item.phone || item.whatsapp || "待补全联系方式"}
                        </div>
                        <div style={{ marginTop: 8 }}>
                          <select
                            className="stage-select-inline"
                            style={{ width: "100%" }}
                            disabled={busy}
                            value={item.stage}
                            aria-label={`切换 ${item.company_name} 的阶段`}
                            onChange={(e) => moveStage(item.id, e.target.value)}
                          >
                            {STAGES.map((st) => (
                              <option key={st.id} value={st.id}>
                                {st.label}
                              </option>
                            ))}
                          </select>
                        </div>
                      </article>
                    );
                  })}
                </div>
              ))}
            </div>
          ) : (
            <div className="card" style={{ padding: 0, overflow: "hidden" }}>
              <div style={{ overflowX: "auto" }}>
                <table className="ecs-table">
                  <thead>
                    <tr>
                      <th>客户名称 / 官网</th>
                      <th>画像 / 意向产品</th>
                      <th>跟进阶段（直接切换）</th>
                      <th>分级</th>
                      <th>联系人 / 联系方式</th>
                      <th>来源渠道</th>
                      <th>预估金额 USD</th>
                      <th>下次跟进</th>
                      <th>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {customers.length === 0 ? (
                      <tr>
                        <td colSpan={9} style={{ textAlign: "center", padding: "38px 16px" }}>
                          <div className="muted" style={{ marginBottom: 10 }}>
                            {hasActiveFilters
                              ? "当前多维筛选条件下暂无匹配客户。"
                              : "当前暂无客户记录，可前往「客户线索池」清洗后转入或点击上方「导入名单 / 手动新建客户」。"}
                          </div>
                          <div className="btn-row" style={{ justifyContent: "center" }}>
                            <Link className="btn primary" to="/leads">
                              前往客户线索池挑选转入
                            </Link>
                            <button type="button" onClick={() => setImportGuideOpen(true)}>
                              导入名单
                            </button>
                            <button type="button" onClick={openCreateDrawer}>
                              + 手动新建客户
                            </button>
                          </div>
                        </td>
                      </tr>
                    ) : (
                      customers.map((item) => {
                        const dKey = item.dedup_status || "";
                        const dMeta = dKey ? DEDUP_LABEL_MAP[dKey] : null;
                        const tierUpper = (item.tier || "").toUpperCase();
                        const isRated =
                          tierUpper === "A" || tierUpper === "B" || tierUpper === "C";
                        const showCleanEntry = Boolean(item.needs_cleaning || !isRated);
                        const estVal = item.estimated_value ?? item.expected_amount_usd;
                        const nextFu = item.next_followup_at || item.next_action_due || "";
                        return (
                          <tr key={item.id}>
                            <td style={{ minWidth: 190 }}>
                              <button
                                type="button"
                                className="ecs-op-link"
                                style={{ fontWeight: 600, fontSize: 13, textAlign: "left" }}
                                onClick={() => openEditDrawer(item.id)}
                              >
                                {item.company_name}
                              </button>
                              <div>
                                {safeHttpUrl(item.website) ? (
                                  <a
                                    href={safeHttpUrl(item.website)}
                                    target="_blank"
                                    rel="noreferrer"
                                    style={{ fontSize: 12 }}
                                  >
                                    {item.website}
                                  </a>
                                ) : (
                                  <span className="muted" style={{ fontSize: 12 }}>
                                    {item.website || "—"}
                                  </span>
                                )}
                              </div>
                              <div className="muted" style={{ fontSize: 11 }}>
                                {item.country || "—"}
                                {item.city ? ` · ${item.city}` : ""}
                              </div>
                            </td>

                            <td style={{ minWidth: 145 }}>
                              {item.product_interest || item.target_product ? (
                                <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 3 }}>
                                  {item.product_interest || item.target_product}
                                </div>
                              ) : null}
                              {(item.profile_names || []).length > 0 ? (
                                (item.profile_names || []).map((pn, idx) => (
                                  <span className="profile-badge" key={`${pn}-${idx}`}>
                                    {pn}
                                  </span>
                                ))
                              ) : (
                                <span className="muted" style={{ fontSize: 12 }}>
                                  未绑定画像
                                </span>
                              )}
                            </td>

                            <td style={{ whiteSpace: "nowrap" }}>
                              <select
                                className="stage-select-inline"
                                disabled={busy}
                                value={item.stage}
                                aria-label={`切换 ${item.company_name} 的跟进阶段`}
                                onChange={(e) => moveStage(item.id, e.target.value)}
                              >
                                {STAGES.map((st) => (
                                  <option key={st.id} value={st.id}>
                                    {st.label}
                                  </option>
                                ))}
                              </select>
                            </td>

                            <td style={{ minWidth: 120 }}>
                              <div>
                                {isRated ? (
                                  <span
                                    className={`tag ${
                                      tierUpper === "A"
                                        ? "ok"
                                        : tierUpper === "C"
                                          ? "warn"
                                          : ""
                                    }`}
                                  >
                                    {tierUpper} 级
                                  </span>
                                ) : (
                                  <span className="muted" style={{ fontSize: 12 }}>
                                    未评级
                                  </span>
                                )}
                              </div>
                              {showCleanEntry ? (
                                <button
                                  type="button"
                                  className="clean-jump-pill"
                                  style={{ marginTop: 4 }}
                                  disabled={busy}
                                  onClick={() => jumpToLeadPoolCleaning(item)}
                                  title="同步至客户线索池进行去重、官网校验与分级"
                                >
                                  去数据清洗 →
                                </button>
                              ) : null}
                            </td>

                            <td style={{ minWidth: 170 }}>
                              {item.contact_name ? (
                                <div style={{ fontSize: 12, fontWeight: 600 }}>
                                  {item.contact_name}
                                  {item.contact_title ? ` (${item.contact_title})` : ""}
                                </div>
                              ) : null}
                              <div style={{ fontSize: 12 }}>
                                {item.email || <span className="muted">无邮箱</span>}
                              </div>
                              {item.phone || item.whatsapp ? (
                                <div className="muted" style={{ fontSize: 11 }}>
                                  {item.phone || ""}
                                  {item.phone && item.whatsapp ? " · " : ""}
                                  {item.whatsapp ? `WA: ${item.whatsapp}` : ""}
                                </div>
                              ) : null}
                            </td>

                            <td style={{ minWidth: 140 }}>
                              <div>
                                <span className="tag">
                                  {item.acquisition_channel_label || "未知来源"}
                                </span>
                              </div>
                              {dMeta ? (
                                <span className={dMeta.className}>{dMeta.label}</span>
                              ) : null}
                            </td>

                            <td>
                              {estVal != null ? `$${Number(estVal).toLocaleString()}` : "—"}
                            </td>

                            <td style={{ minWidth: 130 }}>
                              <div style={{ fontSize: 12 }}>
                                {nextFu ? nextFu.slice(0, 10) : "—"}
                              </div>
                              {item.next_action ? (
                                <div className="muted" style={{ fontSize: 11 }}>
                                  {item.next_action}
                                </div>
                              ) : null}
                              <div className="muted" style={{ fontSize: 11 }}>
                                更新：{formatDateTimeShort(item.updated_at || item.created_at)}
                              </div>
                            </td>

                            <td style={{ whiteSpace: "nowrap" }}>
                              <div className="ecs-ops">
                                <button
                                  type="button"
                                  className="ecs-op-link"
                                  onClick={() => openEditDrawer(item.id)}
                                >
                                  编辑 / 跟进详情
                                </button>
                              </div>
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {funnel && funnel.overdue.length > 0 ? (
            <div className="conflict-box" style={{ marginTop: 12 }}>
              <strong>逾期未跟进提醒（{funnel.overdue.length} 家）</strong>
              {funnel.overdue.map((item) => (
                <div key={item.id} style={{ marginTop: 4 }}>
                  <button
                    type="button"
                    className="ecs-op-link"
                    onClick={() => openEditDrawer(item.id)}
                  >
                    {item.company_name}
                  </button>
                  　{STAGE_LABEL[item.stage] || item.stage}　截止 {item.next_action_due}　
                  {item.next_action || "未填写下一步"}
                </div>
              ))}
            </div>
          ) : null}
        </div>
      )}

      {/* ==================== 弹窗 1：导入名单前置引导框 ==================== */}
      {importGuideOpen ? (
        <div className="modal-backdrop" onClick={() => setImportGuideOpen(false)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <h3>先进入线索池清洗，还是直接写入客户库？</h3>
            <p style={{ lineHeight: 1.65, margin: "8px 0 12px" }}>
              海关提单、展会名片、海外黄页或历史客户名单默认先进入<strong>客户线索池</strong>，便于免费规则去重与邮箱 MX 校验（0 Token）。只有名单已人工核实、确认无需再清洗时，才直接写入客户库。
            </p>
            <div className="soft-hint" style={{ fontSize: 12, lineHeight: 1.6 }}>
              • <strong>推荐路径</strong>：进入线索池 → 0 Token 基础清洗 → 择优转入客户库。
              <br />• <strong>直接写入客户库</strong>：选填字段允许留白，未评级客户将自动标注「去数据清洗」快捷入口。
            </div>
            <div className="btn-row" style={{ marginTop: 16, justifyContent: "flex-end" }}>
              <button
                type="button"
                onClick={() => {
                  setImportGuideOpen(false);
                  setImportTarget("crm");
                  setCustomersResult(null);
                  setCustomsResult(null);
                  setDirectImportOpen(true);
                }}
              >
                直接写入客户库
              </button>
              <button
                type="button"
                className="primary"
                onClick={() => {
                  setImportGuideOpen(false);
                  setImportTarget("lead_pool");
                  setCustomersResult(null);
                  setCustomsResult(null);
                  setDirectImportOpen(true);
                }}
              >
                进入线索池
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {/* ==================== 弹窗 2：不同意引导后直接导入客户库（direct_import=true） ==================== */}
      {directImportOpen ? (
        <div className="modal-backdrop" onClick={() => setDirectImportOpen(false)}>
          <div
            className="modal-card"
            style={{ width: "min(680px, 100%)" }}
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
              <h3 style={{ margin: 0 }}>
                {importTarget === "lead_pool"
                  ? "导入到客户线索池（默认）"
                  : "直接写入客户库（direct_import = true）"}
              </h3>
              <button type="button" onClick={() => setDirectImportOpen(false)}>
                关闭
              </button>
            </div>
            <p className="muted" style={{ marginTop: 0, marginBottom: 12 }}>
              {importTarget === "lead_pool"
                ? "海关、展会与客户名单默认进入线索池。导入后可先做 0 Token 基础清洗，再择优转入客户库。"
                : "仅在名单已人工核实时使用。选填字段允许留白；导入后自动做非破坏性三级主键去重，未评级或信息不完整的客户会显示「去数据清洗」入口。"}
            </p>

            <div className="pool-tabs" style={{ marginBottom: 12 }}>
              <button
                type="button"
                className={`pool-tab ${directImportKind === "customers" ? "active" : ""}`}
                onClick={() => {
                  setDirectImportKind("customers");
                  setDirectSourceLabel("展会与黄页客户名录");
                }}
              >
                客户名单 / 展会 / 黄页（CSV / Excel）
              </button>
              <button
                type="button"
                className={`pool-tab ${directImportKind === "customs" ? "active" : ""}`}
                onClick={() => {
                  setDirectImportKind("customs");
                  setDirectSourceLabel("海关提单数据");
                }}
              >
                海关提单数据归并（CSV / Excel）
              </button>
            </div>

            <div className="grid-2" style={{ marginBottom: 10 }}>
              <label className="field">
                <span>关联客户画像（可选）</span>
                <select
                  value={importProfileId}
                  onChange={(e) => setImportProfileId(e.target.value)}
                >
                  <option value="">不绑定特定画像</option>
                  {profiles.map((p) => (
                    <option key={p.id} value={String(p.id)}>
                      {profileTitle(p)}
                    </option>
                  ))}
                </select>
              </label>

              <label className="field">
                <span>来源批次备注</span>
                <input
                  value={directSourceLabel}
                  onChange={(e) => setDirectSourceLabel(e.target.value)}
                  placeholder="如：2026 秋交会名片直接录入"
                />
              </label>
            </div>

            <div className="grid-2" style={{ marginBottom: 10 }}>
              {directImportKind === "customers" ? (
                <label className="field">
                  <span>来源渠道分类</span>
                  <select
                    value={directSourceChannel}
                    onChange={(e) => setDirectSourceChannel(e.target.value)}
                  >
                    <option value="customer_import">展会名录 / 客户名单 / 黄页</option>
                    <option value="csv_import">通用 CSV 客户表</option>
                  </select>
                </label>
              ) : null}

              <label className="field">
                <span>基础关键词检查（可选，用于核对名单行业相关性）</span>
                <input
                  value={directCheckKeyword}
                  onChange={(e) => setDirectCheckKeyword(e.target.value)}
                  placeholder={
                    activeImportProfile?.target_product
                      ? `默认按「${activeImportProfile.target_product}」提示`
                      : "如 solar, lighting, distributor"
                  }
                />
              </label>
            </div>

            <label className="field" style={{ marginBottom: 10 }}>
              <span>上传 .xlsx 或 .csv 文件（上限 2MB）</span>
              <input
                type="file"
                accept=".xlsx,.csv,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                onChange={(e) => setDirectFile(e.target.files?.[0] || null)}
              />
            </label>

            <label className="field">
              <span>
                或粘贴 CSV 文本（
                {directImportKind === "customs"
                  ? "支持 importer/采购商, hs_code, product_desc, amount_usd, country 等列"
                  : "仅公司名必填，website, email, phone, whatsapp, country, city, contact_name 等可选留白"}
                ）
              </span>
              <textarea
                value={directCsvText}
                onChange={(e) => setDirectCsvText(e.target.value)}
                placeholder={
                  directImportKind === "customs"
                    ? "importer,hs_code,product_desc,amount_usd,country\nPacific Patio Imports LLC,940542,Solar LED Garden Light,48500,United States"
                    : "company_name,country,website,email,contact_name\nNordic Home Retail AB,Sweden,https://nordichomeretail.se,buying@nordichomeretail.se,Erik Lind"
                }
                style={{ minHeight: 100 }}
              />
            </label>

            {keywordCheckInfo ? (
              <div
                className="soft-hint"
                style={{
                  marginTop: 10,
                  marginBottom: 0,
                  borderColor: keywordCheckInfo.warning ? "var(--warn-line)" : "#bae0ff",
                  background: keywordCheckInfo.warning ? "var(--warn-bg)" : "#f5f9ff",
                }}
              >
                <div style={{ fontSize: 12 }}>
                  已识别有效数据行：<strong>{keywordCheckInfo.validRows}</strong> 行
                  {keywordCheckInfo.warning ? ` · ${keywordCheckInfo.warning}` : " · 基础格式检查通过"}
                </div>
              </div>
            ) : null}

            {customersResult ? (
              <div className="soft-hint" style={{ marginTop: 10, marginBottom: 0 }}>
                导入完成：去向 <strong>{(customersResult.target || importTarget) === "lead_pool" ? "线索池" : "客户库"}</strong> · 新增{" "}
                <strong>{customersResult.created}</strong> 条 · 生成线索{" "}
                <strong>{customersResult.lead_ids?.length ?? customersResult.created}</strong> 条 · 合并补全{" "}
                <strong>{customersResult.updated}</strong> 家 · 黑名单跳过{" "}
                {customersResult.suppressed_skipped} 家。
              </div>
            ) : null}
            {customsResult ? (
              <div className="soft-hint" style={{ marginTop: 10, marginBottom: 0 }}>
                海关导入完成：去向 <strong>{(customsResult.target || importTarget) === "lead_pool" ? "线索池" : "客户库"}</strong> · 归并{" "}
                {customsResult.merged_groups} 组 · 新增 <strong>{customsResult.created}</strong> 条 · 生成线索{" "}
                <strong>{customsResult.lead_ids?.length ?? customsResult.created}</strong> 条 · 合并补全{" "}
                <strong>{customsResult.updated}</strong> 家。
              </div>
            ) : null}

            <div className="btn-row" style={{ marginTop: 16, justifyContent: "flex-end" }}>
              <button
                type="button"
                onClick={() => {
                  setDirectImportOpen(false);
                  setImportGuideOpen(true);
                }}
              >
                返回选择去向
              </button>
              <button
                type="button"
                className="primary"
                disabled={busy}
                onClick={handleDirectImportSubmit}
              >
                {busy
                  ? "导入中…"
                  : importTarget === "lead_pool"
                    ? "确认导入线索池"
                    : "确认直接写入客户库"}
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {/* ==================== 右侧抽屉：手动新建 / 编辑客户（完整外贸字段 + 时间线） ==================== */}
      {drawerMode !== "closed" ? (
        <div className="console-drawer-mask" onClick={() => setDrawerMode("closed")}>
          <aside
            className="console-drawer"
            role="dialog"
            aria-modal="true"
            aria-label={drawerMode === "create" ? "手动新建客户" : "编辑客户与跟进详情"}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="console-drawer-header">
              <div>
                <h3>
                  {drawerMode === "create"
                    ? "手动新建外贸客户"
                    : `客户详情与编辑 · ${detail?.customer.company_name || ""}`}
                </h3>
                <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>
                  带 <span style={{ color: "var(--danger)" }}>*</span> 为必填项（公司名称、国家），其余外贸字段均为选填
                </div>
              </div>
              <button type="button" onClick={() => setDrawerMode("closed")}>
                关闭
              </button>
            </div>

            <div className="console-drawer-body">
              <div className="card">
                <h3>基础企业与地区信息</h3>
                <div className="grid-2">
                  <label className="field">
                    <span>
                      公司名称 (company_name) <strong style={{ color: "var(--danger)" }}>*</strong>
                    </span>
                    <input
                      required
                      value={form.company_name}
                      onChange={(e) => setForm({ ...form, company_name: e.target.value })}
                      placeholder="例如：Nordic Home Retail AB"
                    />
                  </label>

                  <label className="field">
                    <span>
                      国家 / 地区 (country) <strong style={{ color: "var(--danger)" }}>*</strong>
                    </span>
                    <input
                      required
                      list="crm-country-datalist"
                      value={form.country}
                      onChange={(e) => setForm({ ...form, country: e.target.value })}
                      placeholder="例如：United States / Germany"
                    />
                    <datalist id="crm-country-datalist">
                      {COUNTRY_OPTIONS.map((c) => (
                        <option key={c.value} value={c.value}>
                          {c.zh}
                        </option>
                      ))}
                    </datalist>
                  </label>

                  <label className="field">
                    <span>城市 (city · 选填)</span>
                    <input
                      value={form.city}
                      onChange={(e) => setForm({ ...form, city: e.target.value })}
                      placeholder="例如：Hamburg / Los Angeles"
                    />
                  </label>

                  <label className="field">
                    <span>企业官网 (website · 选填)</span>
                    <input
                      value={form.website}
                      onChange={(e) => setForm({ ...form, website: e.target.value })}
                      placeholder="https://example.com"
                    />
                  </label>

                  <label className="field">
                    <span>关联客户画像 (profile_id · 选填)</span>
                    <select
                      value={form.profile_id}
                      onChange={(e) => setForm({ ...form, profile_id: e.target.value })}
                    >
                      <option value="">不指定 / 使用默认画像</option>
                      {profiles.map((p) => (
                        <option key={p.id} value={String(p.id)}>
                          {profileTitle(p)}
                        </option>
                      ))}
                    </select>
                  </label>

                  <label className="field">
                    <span>来源渠道 (source_channel · 选填)</span>
                    <select
                      value={form.source_channel}
                      onChange={(e) => setForm({ ...form, source_channel: e.target.value })}
                    >
                      <option value="">未指定</option>
                      {ALL_CHANNEL_FILTER_OPTIONS.map((opt) => (
                        <option key={opt.key} value={opt.key}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
              </div>

              <div className="card">
                <h3>决策人与多渠道联系方式（选填）</h3>
                <div className="grid-2">
                  <label className="field">
                    <span>联系人姓名 (contact_name)</span>
                    <input
                      value={form.contact_name}
                      onChange={(e) => setForm({ ...form, contact_name: e.target.value })}
                      placeholder="例如：Erik Lind"
                    />
                  </label>

                  <label className="field">
                    <span>职位 / 头衔 (contact_title)</span>
                    <input
                      value={form.contact_title}
                      onChange={(e) => setForm({ ...form, contact_title: e.target.value })}
                      placeholder="例如：Purchasing Director / Buyer"
                    />
                  </label>

                  <label className="field">
                    <span>联系邮箱 (email)</span>
                    <input
                      type="email"
                      value={form.email}
                      onChange={(e) => setForm({ ...form, email: e.target.value })}
                      placeholder="buying@example.com"
                    />
                  </label>

                  <label className="field">
                    <span>电话 (phone)</span>
                    <input
                      value={form.phone}
                      onChange={(e) => setForm({ ...form, phone: e.target.value })}
                      placeholder="+49 40 123456"
                    />
                  </label>

                  <label className="field">
                    <span>WhatsApp (whatsapp)</span>
                    <input
                      value={form.whatsapp}
                      onChange={(e) => setForm({ ...form, whatsapp: e.target.value })}
                      placeholder="+49 170 1234567"
                    />
                  </label>

                  <label className="field">
                    <span>意向产品 (product_interest)</span>
                    <input
                      value={form.product_interest}
                      onChange={(e) => setForm({ ...form, product_interest: e.target.value })}
                      placeholder="客户询购或主营的目标产品"
                    />
                  </label>
                </div>
              </div>

              <div className="card">
                <h3>漏斗阶段、分级与跟进排期（选填）</h3>
                <div className="grid-3">
                  <label className="field">
                    <span>跟进阶段 (stage)</span>
                    <select
                      value={form.stage}
                      onChange={(e) => setForm({ ...form, stage: e.target.value })}
                    >
                      {STAGES.map((st) => (
                        <option key={st.id} value={st.id}>
                          {st.label}
                        </option>
                      ))}
                    </select>
                  </label>

                  <label className="field">
                    <span>客户分级 (tier)</span>
                    <select
                      value={form.tier}
                      onChange={(e) => setForm({ ...form, tier: e.target.value })}
                    >
                      <option value="">未评级</option>
                      <option value="A">A 级（重点高潜）</option>
                      <option value="B">B 级（常规跟进）</option>
                      <option value="C">C 级（观察培育）</option>
                    </select>
                  </label>

                  <label className="field">
                    <span>预估金额 USD (estimated_value)</span>
                    <input
                      type="number"
                      min="0"
                      step="100"
                      value={form.estimated_value}
                      onChange={(e) => setForm({ ...form, estimated_value: e.target.value })}
                      placeholder="例如：25000"
                    />
                  </label>
                </div>

                <div className="grid-2" style={{ marginTop: 10 }}>
                  <label className="field">
                    <span>下次跟进日期 (next_followup_at)</span>
                    <input
                      type="date"
                      value={form.next_followup_at}
                      onChange={(e) => setForm({ ...form, next_followup_at: e.target.value })}
                    />
                  </label>

                  <label className="field">
                    <span>下一步跟进动作</span>
                    <input
                      value={form.next_action}
                      onChange={(e) => setForm({ ...form, next_action: e.target.value })}
                      placeholder="例如：寄送电子目录 / 跟进样品反馈"
                    />
                  </label>
                </div>

                <label className="field" style={{ marginTop: 10 }}>
                  <span>客户备注 (notes)</span>
                  <textarea
                    value={form.notes}
                    onChange={(e) => setForm({ ...form, notes: e.target.value })}
                    placeholder="记录买家采购习惯、包装认证偏好、关键背景等…"
                    style={{ minHeight: 72 }}
                  />
                </label>
              </div>

              {/* 编辑态下展示沟通与导入时间线 */}
              {drawerMode === "edit" && detail ? (
                <div className="card">
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      marginBottom: 8,
                    }}
                  >
                    <h3 style={{ margin: 0 }}>沟通与导入时间线</h3>
                    {detail.customer.needs_cleaning ? (
                      <button
                        type="button"
                        className="clean-jump-pill"
                        onClick={() => jumpToLeadPoolCleaning(detail.customer)}
                      >
                        去线索池数据清洗 →
                      </button>
                    ) : null}
                  </div>
                  <label className="field">
                    <span>新增沟通纪要</span>
                    <textarea
                      value={note}
                      onChange={(e) => setNote(e.target.value)}
                      placeholder="填写邮件往来、电话/WhatsApp 沟通或报价反馈要点…"
                      style={{ minHeight: 64 }}
                    />
                  </label>
                  <div className="btn-row" style={{ margin: "8px 0 14px" }}>
                    <button
                      type="button"
                      disabled={busy || !note.trim()}
                      onClick={addNote}
                    >
                      添加沟通纪要
                    </button>
                  </div>
                  <ul className="crm-timeline">
                    {detail.timeline.map((item) => (
                      <li key={String(item.id)}>
                        <strong>{item.title}</strong>
                        <div className="muted">{item.created_at || item.activity_type}</div>
                        <div>{item.content}</div>
                      </li>
                    ))}
                  </ul>
                  {detail.timeline.length === 0 ? (
                    <p className="muted" style={{ margin: 0 }}>
                      暂无沟通记录。
                    </p>
                  ) : null}
                </div>
              ) : null}
            </div>

            <div className="console-drawer-footer">
              <span className="muted" style={{ fontSize: 12 }}>
                全程零自动发信（auto_send = false）
              </span>
              <div className="btn-row">
                <button type="button" onClick={() => setDrawerMode("closed")}>
                  取消
                </button>
                <button
                  type="button"
                  className="primary"
                  disabled={busy || !form.company_name.trim() || !form.country.trim()}
                  onClick={handleSaveCustomerForm}
                >
                  {busy
                    ? "保存中…"
                    : drawerMode === "create"
                      ? "创建客户"
                      : "保存客户修改"}
                </button>
              </div>
            </div>
          </aside>
        </div>
      ) : null}
    </div>
  );
}
