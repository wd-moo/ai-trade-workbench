import { useEffect, useMemo, useState } from "react";
import { Link, useOutletContext, useSearchParams } from "react-router-dom";
import { api } from "../api";
import Icon from "../components/Icons";
import {
  ALL_CHANNEL_FILTER_OPTIONS,
  DEDUP_LABEL_MAP,
  formatDateTimeShort,
  profileLinkedCount,
} from "../constants";
import { profileTitle } from "../profileLabel";
import { safeHttpUrl } from "../safeUrl";
import type {
  CrmCustomer,
  CrmCustomerDetail,
  CrmImportCustomersResult,
  CrmImportCustomsResult,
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

export default function CrmPipelinePage() {
  const ctx = useOutletContext<Ctx>() || {};
  const [searchParams, setSearchParams] = useSearchParams();

  const suppressionEnabled = ctx.enabledModules?.suppression !== false;
  const rawTab = searchParams.get("tab") || "customers";
  const activeTab: "customers" | "import" | "suppression" =
    rawTab === "suppression" && suppressionEnabled
      ? "suppression"
      : rawTab === "import"
        ? "import"
        : "customers";

  // 客户画像筛选：默认 "all"（全部客户画像，按最近更新排序），与 URL ?profile_id= 双向同步
  const rawProfileParam = searchParams.get("profile_id");
  const selectedProfileFilter: string =
    rawProfileParam && rawProfileParam !== "all" && /^\d+$/.test(rawProfileParam)
      ? rawProfileParam
      : "all";

  const [profiles, setProfiles] = useState<Profile[]>(ctx.profiles || []);
  const [data, setData] = useState<CrmOverview | null>(null);
  const [view, setView] = useState<"list" | "board">("list");
  const [channel, setChannel] = useState("");
  const [dedupStatus, setDedupStatus] = useState("");
  const [onlyMultiVerified, setOnlyMultiVerified] = useState(false);

  const [detail, setDetail] = useState<CrmCustomerDetail | null>(null);
  const [note, setNote] = useState("");
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState({
    company_name: "",
    website: "",
    country: "",
    email: "",
    expected_amount_usd: "",
    next_action: "",
    next_action_due: "",
    profile_id: "",
  });

  // 海关提单与客户名单导入状态
  const [importProfileId, setImportProfileId] = useState<string>("");
  const [customsFile, setCustomsFile] = useState<File | null>(null);
  const [customsLabel, setCustomsLabel] = useState("海关提单数据");
  const [customsCsv, setCustomsCsv] = useState("");
  const [customsResult, setCustomsResult] = useState<CrmImportCustomsResult | null>(null);

  const [customersFile, setCustomersFile] = useState<File | null>(null);
  const [customersLabel, setCustomersLabel] = useState("展会与黄页客户名录");
  const [customersChannel, setCustomersChannel] = useState("customer_import");
  const [customersCsv, setCustomersCsv] = useState("");
  const [customersResult, setCustomersResult] = useState<CrmImportCustomersResult | null>(null);

  const [busy, setBusy] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  async function loadProfilesList() {
    const res = await api.listProfiles();
    setProfiles(res.items);
    if (!importProfileId) {
      if (selectedProfileFilter !== "all") {
        setImportProfileId(selectedProfileFilter);
      } else if (res.current_profile_id) {
        setImportProfileId(String(res.current_profile_id));
      } else if (res.items[0]) {
        setImportProfileId(String(res.items[0].id));
      }
    }
  }

  async function loadCustomers(
    pFilter = selectedProfileFilter,
    chFilter = channel,
    dFilter = dedupStatus,
    multiFilter = onlyMultiVerified,
  ) {
    const overview = await api.crmOverview({
      profile_id: pFilter === "all" ? "all" : pFilter,
      channel: chFilter || undefined,
      dedup_status: dFilter || undefined,
      multi_source_verified: multiFilter ? "true" : undefined,
    });
    setData(overview);
  }

  useEffect(() => {
    loadProfilesList().catch(() => undefined);
  }, [ctx.profileEpoch]);

  useEffect(() => {
    if (selectedProfileFilter !== "all") {
      setImportProfileId(selectedProfileFilter);
    }
  }, [selectedProfileFilter]);

  useEffect(() => {
    if (activeTab !== "customers") return;
    loadCustomers(selectedProfileFilter, channel, dedupStatus, onlyMultiVerified).catch(
      (err: Error) => setError(err.message),
    );
    setDetail(null);
  }, [
    activeTab,
    selectedProfileFilter,
    channel,
    dedupStatus,
    onlyMultiVerified,
    ctx.profileEpoch,
  ]);

  function switchSubTab(nextTab: "customers" | "import" | "suppression") {
    const next = new URLSearchParams(searchParams);
    if (nextTab === "customers") {
      next.delete("tab");
    } else {
      next.set("tab", nextTab);
    }
    setSearchParams(next);
  }

  function handleProfileFilterChange(nextVal: string) {
    const next = new URLSearchParams(searchParams);
    if (!nextVal || nextVal === "all") {
      next.delete("profile_id");
    } else {
      next.set("profile_id", nextVal);
    }
    setSearchParams(next);
  }

  const customers = data?.customers || [];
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
      await api.downloadExport("crm", format, {
        profile_id: selectedProfileFilter === "all" ? "all" : selectedProfileFilter,
        channel: channel || undefined,
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "导出失败");
    } finally {
      setExporting(false);
    }
  }

  async function importEligibleLeads() {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const result = await api.importCrmLeads(selectedProfileFilter);
      setMessage(
        `已从线索池转入 ${result.created} 家客户，跳过已存在 ${result.skipped} 家。系统严格零自动发信。`,
      );
      await loadCustomers();
      await loadProfilesList();
      await ctx.refreshDash?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "转入失败");
    } finally {
      setBusy(false);
    }
  }

  async function createCustomer() {
    setBusy(true);
    setError("");
    try {
      const targetPid =
        form.profile_id
          ? Number(form.profile_id)
          : selectedProfileFilter !== "all"
            ? Number(selectedProfileFilter)
            : undefined;
      if (targetPid && targetPid !== ctx.currentProfileId) {
        await api.activateProfile(targetPid);
      }
      await api.createCrmCustomer({
        company_name: form.company_name,
        website: form.website || undefined,
        country: form.country || undefined,
        email: form.email || undefined,
        expected_amount_usd: form.expected_amount_usd ? Number(form.expected_amount_usd) : undefined,
        next_action: form.next_action || undefined,
        next_action_due: form.next_action_due || undefined,
        profile_id: targetPid,
      });
      setCreating(false);
      setForm({
        company_name: "",
        website: "",
        country: "",
        email: "",
        expected_amount_usd: "",
        next_action: "",
        next_action_due: "",
        profile_id: "",
      });
      setMessage("已手动新建客户并写入客户库。");
      await loadCustomers();
      await loadProfilesList();
      await ctx.refreshDash?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "新建客户失败");
    } finally {
      setBusy(false);
    }
  }

  async function handleCustomsImport() {
    if (!customsFile && !customsCsv.trim()) {
      setError("请选择海关提单 Excel/CSV 文件，或在文本框中粘贴 CSV 数据");
      return;
    }
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const pid = importProfileId ? Number(importProfileId) : null;
      const res = customsFile
        ? await api.importCustomsFile(customsFile, {
            profileId: pid,
            sourceLabel: customsLabel.trim() || "海关提单数据",
          })
        : await api.importCustomsText({
            csv_text: customsCsv,
            profile_id: pid,
            source_label: customsLabel.trim() || "海关提单数据",
          });
      setCustomsResult(res);
      setCustomsFile(null);
      setCustomsCsv("");
      setMessage(
        `海关提单导入完成：读取 ${res.input_rows} 行，按采购商+HS编码归并 ${res.merged_groups} 组，新增客户 ${res.created} 家，合并补全 ${res.updated} 家。`,
      );
      await loadProfilesList();
      await ctx.refreshDash?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "海关数据导入失败");
    } finally {
      setBusy(false);
    }
  }

  async function handleCustomersImport() {
    if (!customersFile && !customersCsv.trim()) {
      setError("请选择客户名单 Excel/CSV 文件，或在文本框中粘贴 CSV 数据");
      return;
    }
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const pid = importProfileId ? Number(importProfileId) : null;
      const res = customersFile
        ? await api.importCustomersFile(customersFile, {
            profileId: pid,
            sourceLabel: customersLabel.trim() || "客户名单导入",
            sourceChannel: customersChannel,
          })
        : await api.importCustomersText({
            csv_text: customersCsv,
            profile_id: pid,
            source_label: customersLabel.trim() || "客户名单导入",
            source_channel: customersChannel,
          });
      setCustomersResult(res);
      setCustomersFile(null);
      setCustomersCsv("");
      setMessage(
        `客户名单导入完成：读取 ${res.input_rows} 行，新增客户 ${res.created} 家，非破坏性补全老客户 ${res.updated} 家，黑名单跳过 ${res.suppressed_skipped} 家。`,
      );
      await loadProfilesList();
      await ctx.refreshDash?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "客户名单导入失败");
    } finally {
      setBusy(false);
    }
  }

  async function openDetail(id: number) {
    setError("");
    try {
      setDetail(await api.getCrmCustomer(id));
      setNote("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "无法打开客户详情");
    }
  }

  async function moveStage(id: number, stage: string) {
    setBusy(true);
    setError("");
    try {
      await api.changeCrmStage(id, { stage });
      await loadCustomers();
      if (detail?.customer.id === id) await openDetail(id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "阶段更新失败");
    } finally {
      setBusy(false);
    }
  }

  async function advance(id: number) {
    setBusy(true);
    setError("");
    try {
      await api.changeCrmStage(id, { advance: true });
      await loadCustomers();
      if (detail?.customer.id === id) await openDetail(id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "推进失败");
    } finally {
      setBusy(false);
    }
  }

  async function saveDetail() {
    if (!detail) return;
    setBusy(true);
    setError("");
    try {
      await api.patchCrmCustomer(detail.customer.id, {
        expected_amount_usd: detail.customer.expected_amount_usd,
        next_action: detail.customer.next_action,
        next_action_due: detail.customer.next_action_due,
        notes: detail.customer.notes,
        email: detail.customer.email,
        country: detail.customer.country,
      });
      setMessage("客户跟进信息已保存。");
      await loadCustomers();
      await openDetail(detail.customer.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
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
      await openDetail(detail.customer.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "纪要保存失败");
    } finally {
      setBusy(false);
    }
  }

  const activeFilterProfile =
    selectedProfileFilter !== "all"
      ? profiles.find((p) => String(p.id) === selectedProfileFilter) || null
      : null;

  return (
    <div>
      {/* 顶部子标签页：客户列表与漏斗 | 海关与名单导入 | 退订黑名单 */}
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
            aria-selected={activeTab === "import"}
            className={`console-top-tab ${activeTab === "import" ? "active" : ""}`}
            onClick={() => switchSubTab("import")}
          >
            <Icon name="upload" />
            <span>海关与客户名单导入</span>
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
          非破坏性去重合并 · 零自动发信
        </div>
      </div>

      {error ? <div className="error">{error}</div> : null}
      {message ? <div className="success">{message}</div> : null}

      {activeTab === "suppression" ? (
        <SuppressionPage embedded />
      ) : activeTab === "import" ? (
        <div>
          <div className="card">
            <div
              style={{
                display: "flex",
                flexWrap: "wrap",
                alignItems: "center",
                justifyContent: "space-between",
                gap: 12,
              }}
            >
              <div>
                <h3 style={{ margin: "0 0 4px" }}>选择导入绑定的客户画像</h3>
                <p className="muted" style={{ margin: 0 }}>
                  导入支持 Excel（.xlsx）与 CSV（上限 2MB），自动做三级主键去重合并，保留并追加客户画像关联，绝不覆盖人工跟进记录。
                </p>
              </div>
              <label className="field" style={{ minWidth: 260 }}>
                <span>关联客户画像</span>
                <select
                  value={importProfileId}
                  onChange={(e) => setImportProfileId(e.target.value)}
                >
                  {profiles.length === 0 ? (
                    <option value="">请先在「找客户 → 客户画像」新建画像</option>
                  ) : null}
                  {profiles.map((p) => (
                    <option key={p.id} value={String(p.id)}>
                      {profileTitle(p)}（已关联 {profileLinkedCount(p)} 家）
                    </option>
                  ))}
                </select>
              </label>
            </div>
          </div>

          <div className="grid-2">
            {/* 海关提单导入 */}
            <div className="card">
              <h3>① 海关提单数据导入（Excel / CSV）</h3>
              <p className="muted">
                自动按「采购商 + HS 编码」归并多票提单，汇总累计采购次数与金额，并支持在「找客户」数据源中联合检索。
              </p>
              <label className="field">
                <span>数据来源标注</span>
                <input
                  value={customsLabel}
                  onChange={(e) => setCustomsLabel(e.target.value)}
                  placeholder="例如：2026 北美海关提单数据"
                />
              </label>
              <label className="field" style={{ marginTop: 10 }}>
                <span>上传 .xlsx 或 .csv 文件（最大 2MB）</span>
                <input
                  type="file"
                  accept=".xlsx,.csv,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                  onChange={(e) => setCustomsFile(e.target.files?.[0] || null)}
                />
              </label>
              <label className="field" style={{ marginTop: 10 }}>
                <span>或直接粘贴 CSV 文本（支持 importer/采购商, hs_code, product_desc, amount_usd, country 等列）</span>
                <textarea
                  value={customsCsv}
                  onChange={(e) => setCustomsCsv(e.target.value)}
                  placeholder={"importer,hs_code,product_desc,amount_usd,country,date\nPacific Patio Imports LLC,940542,Solar LED Garden Light,48500,United States,2026-10-15"}
                  style={{ minHeight: 96 }}
                />
              </label>
              <div className="btn-row" style={{ marginTop: 12 }}>
                <button
                  type="button"
                  className="primary"
                  disabled={busy || profiles.length === 0}
                  onClick={handleCustomsImport}
                >
                  {busy ? "导入归并中…" : "导入海关提单数据"}
                </button>
              </div>
              {customsResult ? (
                <div className="soft-hint" style={{ marginTop: 12 }}>
                  <strong>海关提单归并结果：</strong>
                  读取 {customsResult.input_rows} 行 → 归并 {customsResult.merged_groups} 组 · 新增客户{" "}
                  <strong>{customsResult.created}</strong> 家 · 合并补全{" "}
                  <strong>{customsResult.updated}</strong> 家 · 黑名单跳过{" "}
                  {customsResult.suppressed_skipped} 家。{" "}
                  <button
                    type="button"
                    className="link-btn"
                    onClick={() => {
                      const next = new URLSearchParams();
                      if (importProfileId) next.set("profile_id", importProfileId);
                      setSearchParams(next);
                    }}
                  >
                    查看已导入客户 →
                  </button>
                </div>
              ) : null}
            </div>

            {/* 客户名单 / 展会名片 / 黄页导入 */}
            <div className="card">
              <h3>② 客户名单 / 展会名录 / 黄页导入（Excel / CSV）</h3>
              <p className="muted">
                批量导入广交会/海外展会名片、历史客户表或行业黄页导出表（支持中英文表头：公司名、官网、邮箱、电话、国家、联系人）。
              </p>
              <div className="grid-2">
                <label className="field">
                  <span>来源渠道分类</span>
                  <select
                    value={customersChannel}
                    onChange={(e) => setCustomersChannel(e.target.value)}
                  >
                    <option value="customer_import">展会名录 / 客户名单 / 黄页</option>
                    <option value="csv_import">通用 CSV 客户表</option>
                  </select>
                </label>
                <label className="field">
                  <span>来源批次备注</span>
                  <input
                    value={customersLabel}
                    onChange={(e) => setCustomersLabel(e.target.value)}
                    placeholder="例如：2026 秋交会名片 / Europages 名录"
                  />
                </label>
              </div>
              <label className="field" style={{ marginTop: 10 }}>
                <span>上传 .xlsx 或 .csv 文件（最大 2MB）</span>
                <input
                  type="file"
                  accept=".xlsx,.csv,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                  onChange={(e) => setCustomersFile(e.target.files?.[0] || null)}
                />
              </label>
              <label className="field" style={{ marginTop: 10 }}>
                <span>或直接粘贴 CSV 文本（支持 company_name/公司名, website, email, phone, country, contact_name 等列）</span>
                <textarea
                  value={customersCsv}
                  onChange={(e) => setCustomersCsv(e.target.value)}
                  placeholder={"company_name,website,email,phone,country,contact_name\nNordic Home Retail AB,https://nordichomeretail.se,buying@nordichomeretail.se,+46-8-555123,Sweden,Erik Lind"}
                  style={{ minHeight: 96 }}
                />
              </label>
              <div className="btn-row" style={{ marginTop: 12 }}>
                <button
                  type="button"
                  className="primary"
                  disabled={busy || profiles.length === 0}
                  onClick={handleCustomersImport}
                >
                  {busy ? "导入去重中…" : "导入客户名单"}
                </button>
              </div>
              {customersResult ? (
                <div className="soft-hint" style={{ marginTop: 12 }}>
                  <strong>客户名录导入结果：</strong>
                  读取 {customersResult.input_rows} 行 · 新增客户{" "}
                  <strong>{customersResult.created}</strong> 家 · 合并补全{" "}
                  <strong>{customersResult.updated}</strong> 家 · 黑名单跳过{" "}
                  {customersResult.suppressed_skipped} 家。{" "}
                  <button
                    type="button"
                    className="link-btn"
                    onClick={() => {
                      const next = new URLSearchParams();
                      if (importProfileId) next.set("profile_id", importProfileId);
                      setSearchParams(next);
                    }}
                  >
                    查看已导入客户 →
                  </button>
                </div>
              ) : null}
            </div>
          </div>
        </div>
      ) : (
        <div>
          <div className="page-head">
            <div>
              <h2>
                客户管理
                {activeFilterProfile ? ` · ${profileTitle(activeFilterProfile)}` : ""}
              </h2>
              <p>
                默认展示全部客户画像下的海外买家（按最近更新排序），选择客户画像即可精准过滤。系统全程零自动发信。
              </p>
            </div>
            <div className="btn-row">
              <button
                type="button"
                onClick={() => setView(view === "list" ? "board" : "list")}
              >
                {view === "list" ? "切换 7 阶段看板" : "切换列表视图"}
              </button>
              <button type="button" onClick={() => switchSubTab("import")}>
                导入海关 / 客户名单
              </button>
              <button type="button" onClick={() => setCreating((v) => !v)}>
                + 手动新建客户
              </button>
              <button type="button" disabled={exporting} onClick={() => exportAs("csv")}>
                导出 CSV
              </button>
              <button type="button" disabled={exporting} onClick={() => exportAs("xlsx")}>
                导出 Excel
              </button>
              <button
                type="button"
                className="primary"
                disabled={busy}
                onClick={importEligibleLeads}
              >
                一键转入线索池买家
              </button>
            </div>
          </div>

          {/* 阿里云控制台风格筛选栏：第一项为「客户画像」下拉（默认全部客户画像） */}
          <div className="card">
            <div className="btn-row" style={{ alignItems: "flex-end" }}>
              <label className="field" style={{ minWidth: 230 }}>
                <span>客户画像</span>
                <select
                  value={selectedProfileFilter}
                  onChange={(e) => handleProfileFilterChange(e.target.value)}
                >
                  <option value="all">全部客户画像（按最近更新）</option>
                  {profiles.map((prof) => (
                    <option key={prof.id} value={String(prof.id)}>
                      {profileTitle(prof)}（{profileLinkedCount(prof)}）
                    </option>
                  ))}
                </select>
              </label>

              <label className="field" style={{ minWidth: 160 }}>
                <span>来源数据源</span>
                <select value={channel} onChange={(e) => setChannel(e.target.value)}>
                  <option value="">全部数据源</option>
                  {ALL_CHANNEL_FILTER_OPTIONS.map((opt) => (
                    <option key={opt.key} value={opt.key}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </label>

              <label className="field" style={{ minWidth: 150 }}>
                <span>去重合并状态</span>
                <select value={dedupStatus} onChange={(e) => setDedupStatus(e.target.value)}>
                  <option value="">全部状态</option>
                  <option value="new">{DEDUP_LABEL_MAP.new.label}</option>
                  <option value="merged_enriched">{DEDUP_LABEL_MAP.merged_enriched.label}</option>
                  <option value="duplicate_unchanged">
                    {DEDUP_LABEL_MAP.duplicate_unchanged.label}
                  </option>
                </select>
              </label>

              <label className="check-line" style={{ margin: "0 8px 6px" }}>
                <input
                  type="checkbox"
                  checked={onlyMultiVerified}
                  onChange={(e) => setOnlyMultiVerified(e.target.checked)}
                />
                仅看多源交叉验证
              </label>

              {(selectedProfileFilter !== "all" || channel || dedupStatus || onlyMultiVerified) ? (
                <button
                  type="button"
                  style={{ marginBottom: 1 }}
                  onClick={() => {
                    setChannel("");
                    setDedupStatus("");
                    setOnlyMultiVerified(false);
                    handleProfileFilterChange("all");
                  }}
                >
                  重置筛选
                </button>
              ) : null}

              <span className="muted" style={{ paddingBottom: 7, marginLeft: "auto" }}>
                当前匹配 <strong>{customers.length}</strong> 家客户
              </span>
            </div>
          </div>

          {funnel ? (
            <div className="stat-grid crm-funnel-stats">
              <div className="stat-card">
                <span>
                  {activeFilterProfile ? "该画像关联客户数" : "全部画像客户总数"}
                </span>
                <strong>{funnel.total}</strong>
              </div>
              <div className="stat-card">
                <span>成交转化率</span>
                <strong>{funnel.won_rate}%</strong>
              </div>
              <div className="stat-card">
                <span>预计成单总额 USD</span>
                <strong>{funnel.expected_amount_usd}</strong>
              </div>
              <div className="stat-card">
                <span>逾期未跟进</span>
                <strong>{funnel.overdue_count}</strong>
              </div>
            </div>
          ) : null}

          {creating ? (
            <div className="card">
              <h3>手动新建客户</h3>
              <div className="grid-3">
                <label className="field">
                  <span>公司名称 *</span>
                  <input
                    value={form.company_name}
                    onChange={(e) => setForm({ ...form, company_name: e.target.value })}
                  />
                </label>
                <label className="field">
                  <span>关联客户画像</span>
                  <select
                    value={
                      form.profile_id ||
                      (selectedProfileFilter !== "all" ? selectedProfileFilter : "")
                    }
                    onChange={(e) => setForm({ ...form, profile_id: e.target.value })}
                  >
                    <option value="">使用当前默认客户画像</option>
                    {profiles.map((p) => (
                      <option key={p.id} value={String(p.id)}>
                        {profileTitle(p)}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  <span>企业官网</span>
                  <input
                    value={form.website}
                    onChange={(e) => setForm({ ...form, website: e.target.value })}
                  />
                </label>
                <label className="field">
                  <span>国家 / 地区</span>
                  <input
                    value={form.country}
                    onChange={(e) => setForm({ ...form, country: e.target.value })}
                  />
                </label>
                <label className="field">
                  <span>联系邮箱</span>
                  <input
                    value={form.email}
                    onChange={(e) => setForm({ ...form, email: e.target.value })}
                  />
                </label>
                <label className="field">
                  <span>预计订单金额 USD</span>
                  <input
                    value={form.expected_amount_usd}
                    onChange={(e) =>
                      setForm({ ...form, expected_amount_usd: e.target.value })
                    }
                  />
                </label>
                <label className="field">
                  <span>下一步跟进动作</span>
                  <input
                    value={form.next_action}
                    onChange={(e) => setForm({ ...form, next_action: e.target.value })}
                  />
                </label>
                <label className="field">
                  <span>截止日期</span>
                  <input
                    type="date"
                    value={form.next_action_due}
                    onChange={(e) => setForm({ ...form, next_action_due: e.target.value })}
                  />
                </label>
              </div>
              <div className="btn-row" style={{ marginTop: 12 }}>
                <button
                  type="button"
                  className="primary"
                  disabled={busy || !form.company_name.trim()}
                  onClick={createCustomer}
                >
                  保存客户
                </button>
                <button type="button" onClick={() => setCreating(false)}>
                  取消
                </button>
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
                  {(grouped[stage.id] || []).map((item) => (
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
                        onClick={() => openDetail(item.id)}
                      >
                        {item.company_name}
                      </button>
                      <div style={{ marginTop: 4 }}>
                        {(item.profile_names || []).map((pn, i) => (
                          <span className="profile-badge" key={`${pn}-${i}`}>
                            {pn}
                          </span>
                        ))}
                      </div>
                      <div className="muted" style={{ fontSize: 12 }}>
                        {item.tier || "未分级"} · {item.country || "国家待核对"}
                      </div>
                      <div className="muted" style={{ fontSize: 12 }}>
                        {item.email || item.phone || "待补全联系方式"}
                      </div>
                      {item.stage !== "won" && item.stage !== "dormant" ? (
                        <div className="btn-row">
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => advance(item.id)}
                          >
                            推进阶段
                          </button>
                        </div>
                      ) : null}
                    </article>
                  ))}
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
                      <th>关联客户画像</th>
                      <th>跟进阶段</th>
                      <th>分级 / 联系方式</th>
                      <th>来源与验证</th>
                      <th>预计金额 USD</th>
                      <th>下一步计划</th>
                      <th>最近更新</th>
                      <th>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {customers.length === 0 ? (
                      <tr>
                        <td colSpan={9} style={{ textAlign: "center", padding: "38px 16px" }}>
                          <div className="muted" style={{ marginBottom: 10 }}>
                            {activeFilterProfile
                              ? `客户画像「${profileTitle(activeFilterProfile)}」下暂无关联客户。`
                              : "当前暂无客户记录。"}
                          </div>
                          <div className="btn-row" style={{ justifyContent: "center" }}>
                            <Link
                              className="btn primary"
                              to={
                                activeFilterProfile
                                  ? `/pipeline?profile_id=${activeFilterProfile.id}`
                                  : "/pipeline"
                              }
                            >
                              去多渠道找客户
                            </Link>
                            <button type="button" onClick={() => switchSubTab("import")}>
                              导入海关 / 客户名单
                            </button>
                          </div>
                        </td>
                      </tr>
                    ) : (
                      customers.map((item) => {
                        const dKey = item.dedup_status || "";
                        const dMeta = dKey ? DEDUP_LABEL_MAP[dKey] : null;
                        return (
                          <tr key={item.id}>
                            <td style={{ minWidth: 190 }}>
                              <button
                                type="button"
                                className="ecs-op-link"
                                style={{ fontWeight: 600, fontSize: 13 }}
                                onClick={() => openDetail(item.id)}
                              >
                                {item.company_name}
                              </button>
                              <div className="muted" style={{ fontSize: 12 }}>
                                {item.website || "—"}
                              </div>
                              <div className="muted" style={{ fontSize: 11 }}>
                                {item.country || ""}
                                {item.city ? ` · ${item.city}` : ""}
                              </div>
                            </td>

                            <td style={{ minWidth: 140 }}>
                              {(item.profile_names || []).length > 0 ? (
                                (item.profile_names || []).map((pn, idx) => (
                                  <span className="profile-badge" key={`${pn}-${idx}`}>
                                    {pn}
                                  </span>
                                ))
                              ) : (
                                <span className="muted" style={{ fontSize: 12 }}>
                                  历史未绑定画像
                                </span>
                              )}
                            </td>

                            <td style={{ whiteSpace: "nowrap" }}>
                              <span className="tag ok">
                                {STAGE_LABEL[item.stage] || item.stage}
                              </span>
                            </td>

                            <td style={{ minWidth: 160 }}>
                              <div>{item.tier ? `${item.tier} 级` : "未分级"}</div>
                              <div className="muted" style={{ fontSize: 12 }}>
                                {item.email || item.phone || "待补全邮箱/电话"}
                              </div>
                            </td>

                            <td style={{ minWidth: 150 }}>
                              <div>
                                <span className="tag">
                                  {item.acquisition_channel_label || "未知来源"}
                                </span>
                              </div>
                              {dMeta ? (
                                <span className={dMeta.className}>{dMeta.label}</span>
                              ) : null}
                              {item.multi_source_verified ? (
                                <span className={DEDUP_LABEL_MAP.multi_source_verified.className}>
                                  {DEDUP_LABEL_MAP.multi_source_verified.label}
                                </span>
                              ) : null}
                            </td>

                            <td>{item.expected_amount_usd ?? "—"}</td>

                            <td style={{ minWidth: 140 }}>
                              <div>{item.next_action || "—"}</div>
                              <div className="muted" style={{ fontSize: 11 }}>
                                {item.next_action_due || ""}
                              </div>
                            </td>

                            <td className="muted" style={{ whiteSpace: "nowrap", fontSize: 12 }}>
                              {formatDateTimeShort(item.updated_at || item.created_at)}
                            </td>

                            <td style={{ whiteSpace: "nowrap" }}>
                              <div className="ecs-ops">
                                <button
                                  type="button"
                                  className="ecs-op-link"
                                  onClick={() => openDetail(item.id)}
                                >
                                  跟进详情
                                </button>
                                <button
                                  type="button"
                                  className="ecs-op-link"
                                  disabled={busy}
                                  onClick={() => advance(item.id)}
                                >
                                  推进
                                </button>
                                <select
                                  style={{ minHeight: 26, padding: "2px 6px", fontSize: 12 }}
                                  value={item.stage}
                                  onChange={(event) => moveStage(item.id, event.target.value)}
                                >
                                  {STAGES.map((stage) => (
                                    <option key={stage.id} value={stage.id}>
                                      {stage.label}
                                    </option>
                                  ))}
                                </select>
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
                    onClick={() => openDetail(item.id)}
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

      {/* 客户详情与沟通时间线抽屉 */}
      {detail ? (
        <div className="console-drawer-mask" onClick={() => setDetail(null)}>
          <aside className="console-drawer" onClick={(event) => event.stopPropagation()}>
            <div className="console-drawer-header">
              <div>
                <h3>{detail.customer.company_name}</h3>
                <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>
                  {safeHttpUrl(detail.customer.website) ? (
                    <a
                      href={safeHttpUrl(detail.customer.website)}
                      target="_blank"
                      rel="noreferrer"
                    >
                      {detail.customer.website}
                    </a>
                  ) : (
                    detail.customer.website || "无官网"
                  )}
                  　{detail.customer.country || ""}　{detail.customer.tier || "未分级"}
                </div>
              </div>
              <button type="button" onClick={() => setDetail(null)}>
                关闭
              </button>
            </div>

            <div className="console-drawer-body">
              <div style={{ marginBottom: 12 }}>
                <span className="muted" style={{ fontSize: 12, marginRight: 6 }}>
                  关联客户画像：
                </span>
                {(detail.customer.profile_names || []).length > 0 ? (
                  (detail.customer.profile_names || []).map((pn, idx) => (
                    <span className="profile-badge" key={`${pn}-${idx}`}>
                      {pn}
                    </span>
                  ))
                ) : (
                  <span className="muted" style={{ fontSize: 12 }}>
                    未关联特定客户画像
                  </span>
                )}
              </div>

              <div className="grid-2">
                <label className="field">
                  <span>当前阶段</span>
                  <select
                    value={detail.customer.stage}
                    onChange={(event) => moveStage(detail.customer.id, event.target.value)}
                  >
                    {STAGES.map((stage) => (
                      <option key={stage.id} value={stage.id}>
                        {stage.label}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  <span>预计订单金额 USD</span>
                  <input
                    value={detail.customer.expected_amount_usd ?? ""}
                    onChange={(event) =>
                      setDetail({
                        ...detail,
                        customer: {
                          ...detail.customer,
                          expected_amount_usd: event.target.value
                            ? Number(event.target.value)
                            : null,
                        },
                      })
                    }
                  />
                </label>
                <label className="field">
                  <span>联系邮箱</span>
                  <input
                    value={detail.customer.email || ""}
                    onChange={(event) =>
                      setDetail({
                        ...detail,
                        customer: { ...detail.customer, email: event.target.value },
                      })
                    }
                  />
                </label>
                <label className="field">
                  <span>国家 / 地区</span>
                  <input
                    value={detail.customer.country || ""}
                    onChange={(event) =>
                      setDetail({
                        ...detail,
                        customer: { ...detail.customer, country: event.target.value },
                      })
                    }
                  />
                </label>
                <label className="field">
                  <span>下一步行动</span>
                  <input
                    value={detail.customer.next_action || ""}
                    onChange={(event) =>
                      setDetail({
                        ...detail,
                        customer: { ...detail.customer, next_action: event.target.value },
                      })
                    }
                  />
                </label>
                <label className="field">
                  <span>截止日期</span>
                  <input
                    type="date"
                    value={(detail.customer.next_action_due || "").slice(0, 10)}
                    onChange={(event) =>
                      setDetail({
                        ...detail,
                        customer: {
                          ...detail.customer,
                          next_action_due: event.target.value,
                        },
                      })
                    }
                  />
                </label>
              </div>
              <label className="field" style={{ marginTop: 10 }}>
                <span>客户备注</span>
                <textarea
                  value={detail.customer.notes || ""}
                  onChange={(event) =>
                    setDetail({
                      ...detail,
                      customer: { ...detail.customer, notes: event.target.value },
                    })
                  }
                  style={{ minHeight: 68 }}
                />
              </label>

              <div className="btn-row" style={{ margin: "12px 0 18px" }}>
                <button
                  type="button"
                  className="primary"
                  disabled={busy}
                  onClick={saveDetail}
                >
                  保存跟进信息
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => advance(detail.customer.id)}
                >
                  一键推进阶段
                </button>
              </div>

              <h3>沟通与导入时间线</h3>
              <label className="field">
                <span>记录沟通纪要</span>
                <textarea
                  value={note}
                  onChange={(event) => setNote(event.target.value)}
                  placeholder="填写邮件往来、电话拜访或报价沟通要点…"
                  style={{ minHeight: 68 }}
                />
              </label>
              <div className="btn-row" style={{ margin: "8px 0 14px" }}>
                <button
                  type="button"
                  disabled={busy || !note.trim()}
                  onClick={addNote}
                >
                  添加纪要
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
              {detail.timeline.length === 0 ? <p className="muted">暂无沟通记录。</p> : null}
            </div>
          </aside>
        </div>
      ) : null}
    </div>
  );
}
