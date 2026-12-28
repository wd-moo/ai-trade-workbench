import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useOutletContext, useSearchParams } from "react-router-dom";
import { api } from "../api";
import CollapsibleSection from "../components/CollapsibleSection";
import MultiSelectDropdown, { type MultiSelectOption } from "../components/MultiSelectDropdown";
import {
  COUNTRY_OPTIONS,
  DEDUP_LABEL_MAP,
  channelShortLabel,
  extractProfileCountries,
  extractProfileKeywords,
  filterSearchableChannels,
  formatDateTimeShort,
  profileLinkedCount,
} from "../constants";
import { profileTitle } from "../profileLabel";
import { safeHttpUrl } from "../safeUrl";
import type {
  LatestRunResults,
  PipelineOverview,
  PluggableChannel,
  Profile,
  RunProgress,
  StepResult,
} from "../types";
import ProfilesPage from "./ProfilesPage";

type Ctx = {
  profiles?: Profile[];
  currentProfileId?: number | null;
  profileEpoch?: number;
  enabledModules?: Record<string, boolean> | null;
  openRobotPanel?: () => void;
  refreshDash?: () => Promise<void>;
};

const STEPS = [
  { key: "collect", no: "①", title: "搜集 / 导入线索", desc: "多源搜索、手动网址或 CSV，写入线索池并自动三级去重" },
  { key: "clean", no: "②", title: "线索清洗与邮箱校验", desc: "抓取官网、判定买家角色、提取邮箱并做 MX 校验" },
  { key: "research", no: "③", title: "背调与 A/B/C 分级", desc: "提取买家主营业务摘要并给出 A/B/C 分层" },
  { key: "draft", no: "④", title: "生成开发信草稿", desc: "生成个性化英文开发信草稿，强制停在人工审核门禁" },
] as const;

type StepState = { busy: boolean; ok?: string; err?: string };

function describeStepResult(step: string, r: StepResult): string {
  if (step === "collect") {
    const imp = r.imported;
    return `新增 ${imp?.created ?? 0} 条，合并补全 ${imp?.merged_enriched ?? 0} 条，重复 ${imp?.duplicate_unchanged ?? imp?.duplicates ?? 0} 条${
      imp?.suppressed_skipped ? `，黑名单跳过 ${imp.suppressed_skipped} 条` : ""
    }`;
  }
  const extra = r.auto_prepared ? `（其中 ${r.auto_prepared} 条已自动补做前置步骤）` : "";
  return `处理 ${r.processed ?? 0} 条，跳过 ${r.skipped ?? 0} 条，失败隔离 ${r.failed ?? 0} 条${extra}`;
}

export default function PipelinePage() {
  const ctx = useOutletContext<Ctx>() || {};
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();

  const quickAcquireEnabled = ctx.enabledModules?.quick_acquire !== false;
  const profilesEnabled = ctx.enabledModules?.profiles !== false;

  const rawTab = searchParams.get("tab");
  const activeTab: "discover" | "profiles" =
    rawTab === "profiles" && profilesEnabled
      ? "profiles"
      : !quickAcquireEnabled && profilesEnabled
        ? "profiles"
        : "discover";

  const [overview, setOverview] = useState<PipelineOverview | null>(null);
  const [pluggableChannels, setPluggableChannels] = useState<PluggableChannel[]>([]);
  const [selectedProfileId, setSelectedProfileId] = useState<number | null>(null);
  const [keywords, setKeywords] = useState("");
  const [selectedCountries, setSelectedCountries] = useState<string[]>([]);
  const [selectedChannels, setSelectedChannels] = useState<string[]>(["duckduckgo"]);
  const [urls, setUrls] = useState("");
  const [csvText, setCsvText] = useState("");

  // 搜索进度与结果区状态（默认展示「上次搜索结果」，启动运行后切换为「本次搜索结果」）
  const [hasStartedCurrentRun, setHasStartedCurrentRun] = useState(false);
  const [latestResults, setLatestResults] = useState<LatestRunResults | null>(null);
  const [dedupFilter, setDedupFilter] = useState<string>("");
  const [onlyMultiVerified, setOnlyMultiVerified] = useState(false);
  const [runProgress, setRunProgress] = useState<RunProgress | null>(null);
  const [activeRunId, setActiveRunId] = useState<string | null>(null);

  const [busy, setBusy] = useState(false);
  const [steps, setSteps] = useState<Record<string, StepState>>({});
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const progressLogEndRef = useRef<HTMLDivElement | null>(null);
  const appliedUrlProfileRef = useRef<string | null>(null);

  const profiles = ctx.profiles || [];

  // 加载可插拔数据源列表
  useEffect(() => {
    api
      .pluggableChannels()
      .then((res) => {
        const list = filterSearchableChannels(res.items);
        setPluggableChannels(list);
        const readyIds = list.filter((c) => c.status === "ready").map((c) => c.id);
        if (readyIds.length > 0) {
          const preferred = ["duckduckgo", "osm_overpass"].filter((id) => readyIds.includes(id));
          setSelectedChannels((prev) =>
            prev.length > 0 ? prev.filter((id) => readyIds.includes(id)) : preferred.length ? preferred : [readyIds[0]],
          );
        }
      })
      .catch(() => undefined);
  }, []);

  // 应用某个客户画像到搜索条件
  function applyProfileToForm(profile: Profile | null) {
    if (!profile) {
      setSelectedProfileId(null);
      return;
    }
    setSelectedProfileId(profile.id);
    const kws = extractProfileKeywords(profile);
    if (kws.length > 0) {
      setKeywords(kws.join(", "));
    } else if (profile.product_lines?.length) {
      const prodWords = profile.product_lines
        .map((l) => l.name || l.zh || "")
        .map((s) => s.trim())
        .filter(Boolean);
      if (prodWords.length) setKeywords(prodWords.join(", "));
    }
    const countries = extractProfileCountries(profile);
    if (countries.length > 0) {
      setSelectedCountries(countries);
    }
  }

  // 支持从 URL ?profile_id=<id> 一键带入客户画像并填入条件
  useEffect(() => {
    const pidParam = searchParams.get("profile_id");
    if (!pidParam || profiles.length === 0) return;
    if (appliedUrlProfileRef.current === pidParam) return;
    const pid = Number(pidParam);
    if (Number.isInteger(pid) && pid > 0) {
      const target = profiles.find((p) => p.id === pid);
      if (target) {
        appliedUrlProfileRef.current = pidParam;
        applyProfileToForm(target);
      }
    }
  }, [searchParams, profiles]);

  async function loadResultsAndOverview(
    pid = selectedProfileId,
    dFilter = dedupFilter,
    multiOnly = onlyMultiVerified,
  ) {
    const [ov, latest] = await Promise.all([
      api.pipelineOverview(undefined, pid),
      api.latestRunResults({
        profile_id: pid != null ? String(pid) : undefined,
        dedup_status: dFilter || undefined,
        multi_source_verified: multiOnly ? "true" : undefined,
      }),
    ]);
    setOverview(ov);
    setLatestResults(latest);
    if (latest.run_id && !activeRunId) {
      // 若最近一次运行有进度记录且包含人工介入告警，同步读取进度摘要
      if (latest.needs_human_intervention) {
        api
          .runProgress(latest.run_id)
          .then((prog) => setRunProgress(prog))
          .catch(() => undefined);
      }
    }
  }

  useEffect(() => {
    if (activeTab !== "discover") return;
    loadResultsAndOverview(selectedProfileId, dedupFilter, onlyMultiVerified).catch(
      (err: Error) => setError(err.message),
    );
  }, [activeTab, selectedProfileId, dedupFilter, onlyMultiVerified, ctx.profileEpoch]);

  // 当正在运行或需要实时追踪 run_id 时轮询进度
  useEffect(() => {
    if (!activeRunId || !busy) return;
    const timer = window.setInterval(() => {
      api
        .runProgress(activeRunId)
        .then((prog) => setRunProgress(prog))
        .catch(() => undefined);
    }, 1500);
    return () => window.clearInterval(timer);
  }, [activeRunId, busy]);

  useEffect(() => {
    if (runProgress?.events?.length) {
      progressLogEndRef.current?.scrollIntoView({ behavior: "smooth" });
    }
  }, [runProgress?.events?.length]);

  const countryOptions: MultiSelectOption[] = useMemo(() => {
    const known = new Set(COUNTRY_OPTIONS.map((c) => c.value));
    const extras: MultiSelectOption[] = selectedCountries
      .filter((c) => !known.has(c))
      .map((c) => ({ value: c, label: c, shortLabel: c }));
    return [
      ...COUNTRY_OPTIONS.map((c) => ({ value: c.value, label: c.label, shortLabel: c.zh })),
      ...extras,
    ];
  }, [selectedCountries]);

  const channelOptions: MultiSelectOption[] = useMemo(
    () =>
      pluggableChannels.map((ch) => ({
        value: ch.id,
        label: ch.name,
        shortLabel: channelShortLabel(ch.id),
        description: ch.config_hint,
        badgeText:
          ch.status === "ready"
            ? "可用"
            : ch.status === "needs_config"
              ? "需配 Key"
              : ch.status === "needs_install"
                ? "需装组件"
                : "待接入",
        badgeTone: ch.status === "ready" ? "ok" : "warn",
        disabled: ch.status !== "ready",
      })),
    [pluggableChannels],
  );

  const selectedProfile = useMemo(
    () => (selectedProfileId ? profiles.find((p) => p.id === selectedProfileId) || null : null),
    [profiles, selectedProfileId],
  );

  const profileKeywords = useMemo(
    () => extractProfileKeywords(selectedProfile),
    [selectedProfile],
  );

  const hasCustomsSource = selectedChannels.includes("customs_import");
  const hasManualInput = Boolean(keywords.trim() || urls.trim() || csvText.trim());
  const useProfileKeywords = Boolean(
    selectedProfileId !== null && profileKeywords.length > 0 && !keywords.trim(),
  );
  const canStart = hasManualInput || useProfileKeywords || hasCustomsSource;

  function switchTopTab(nextTab: "discover" | "profiles") {
    const next = new URLSearchParams(searchParams);
    if (nextTab === "profiles") {
      next.set("tab", "profiles");
    } else {
      next.delete("tab");
    }
    setSearchParams(next);
  }

  function handleProfileSelectChange(raw: string) {
    if (!raw) {
      setSelectedProfileId(null);
      const next = new URLSearchParams(searchParams);
      next.delete("profile_id");
      setSearchParams(next, { replace: true });
      return;
    }
    const pid = Number(raw);
    const found = profiles.find((p) => p.id === pid) || null;
    applyProfileToForm(found);
    const next = new URLSearchParams(searchParams);
    next.set("profile_id", String(pid));
    setSearchParams(next, { replace: true });
  }

  function buildSearchPayload() {
    const cleanUrls = urls
      .split(/\s+/)
      .map((u) => u.trim())
      .filter(Boolean);
    return {
      profile_id: selectedProfileId ?? undefined,
      keywords: keywords.trim() || undefined,
      countries: selectedCountries.length > 0 ? selectedCountries : undefined,
      target_market: selectedCountries[0] || undefined,
      channels: selectedChannels.length > 0 ? selectedChannels : undefined,
      urls: cleanUrls.length > 0 ? cleanUrls : undefined,
      csv_text: csvText.trim() || undefined,
      use_keyword_search: useProfileKeywords || hasCustomsSource || Boolean(keywords.trim()),
    };
  }

  async function startDiscovery() {
    setError("");
    setMessage("");
    if (!canStart) {
      setError("请先选择含关键词的客户画像，或输入英文搜索关键词 / 补充网址 / 勾选海关数据源后再开始找客户。");
      return;
    }
    setBusy(true);
    setHasStartedCurrentRun(true);
    setRunProgress({
      run_id: "pending",
      status: "running",
      progress_pct: 12,
      current_channel: selectedChannels[0] || "web_search",
      current_country: selectedCountries[0] || "",
      channels: selectedChannels,
      countries: selectedCountries,
      found_count: 0,
      needs_human_intervention: false,
      stats: {
        lead_count: 0,
        after_filter: 0,
        mx_ok: 0,
        tiers: { A: 0, B: 0, C: 0 },
        review_block: 0,
        review_flag: 0,
        review_pass: 0,
        failed: 0,
        needs_review: 0,
        auto_send: false,
      },
      events: [
        {
          id: 0,
          run_id: "pending",
          seq: 1,
          level: "info",
          stage: "intake",
          channel: selectedChannels.join(", "),
          country: selectedCountries.join(", "),
          progress_pct: 12,
          found_count: 0,
          message: `正在启动多源找客户${
            selectedProfile ? `（已绑定客户画像：${profileTitle(selectedProfile)}）` : ""
          }，执行公开检索、三级去重合并、官网清洗与草稿准备…`,
          needs_human_intervention: false,
          created_at: new Date().toISOString(),
        },
      ],
      latest_seq: 1,
      auto_send: false,
    });

    try {
      const payload = buildSearchPayload();
      const result = await api.runPipeline(payload);
      const rid = result.run?.run_id;
      if (rid) {
        setActiveRunId(rid);
        const fullProgress = await api.runProgress(rid);
        setRunProgress(fullProgress);
      }
      await ctx.refreshDash?.();
      await loadResultsAndOverview(selectedProfileId, dedupFilter, onlyMultiVerified);
      setMessage(
        `本次找客户已完成：关联入库/更新 ${result.stats.lead_count} 家买家，生成待审核开发信 ${result.stats.needs_review} 封（严格零自动发信）。`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "找客户运行失败");
      setRunProgress(null);
    } finally {
      setBusy(false);
    }
  }

  async function runSingleStep(stepKey: string) {
    setError("");
    setMessage("");
    if (stepKey === "collect" && !canStart) {
      setSteps((s) => ({
        ...s,
        collect: { busy: false, err: "请先输入关键词、网址、CSV 或选择含关键词的客户画像" },
      }));
      return;
    }
    setSteps((s) => ({ ...s, [stepKey]: { busy: true } }));
    try {
      const payload =
        stepKey === "collect"
          ? buildSearchPayload()
          : {
              profile_id: selectedProfileId ?? undefined,
              run_id: latestResults?.run_id || overview?.selected_run_id || undefined,
            };
      const res = await api.pipelineStep(stepKey, payload);
      if (stepKey === "collect") {
        setHasStartedCurrentRun(true);
        if (res.run_id) {
          setActiveRunId(res.run_id);
          api
            .runProgress(res.run_id)
            .then(setRunProgress)
            .catch(() => undefined);
        }
      }
      setSteps((s) => ({ ...s, [stepKey]: { busy: false, ok: describeStepResult(stepKey, res) } }));
      await ctx.refreshDash?.();
      await loadResultsAndOverview(selectedProfileId, dedupFilter, onlyMultiVerified);
    } catch (err) {
      setSteps((s) => ({
        ...s,
        [stepKey]: { busy: false, err: err instanceof Error ? err.message : "步骤执行失败" },
      }));
    }
  }

  async function handleResume(runId: string) {
    setBusy(true);
    setError("");
    try {
      await api.resumePipeline(runId);
      setHasStartedCurrentRun(true);
      const prog = await api.runProgress(runId);
      setRunProgress(prog);
      await ctx.refreshDash?.();
      await loadResultsAndOverview(selectedProfileId, dedupFilter, onlyMultiVerified);
      setMessage("已从断点续跑完成。");
    } catch (err) {
      setError(err instanceof Error ? err.message : "断点续跑失败");
    } finally {
      setBusy(false);
    }
  }

  const anyBusy = busy || Object.values(steps).some((s) => s.busy);
  const crmTargetUrl = selectedProfileId ? `/crm?profile_id=${selectedProfileId}` : "/crm";
  const resultTitle = hasStartedCurrentRun ? "本次搜索结果" : "上次搜索结果";
  const dedupCounts = latestResults?.dedup_counts;
  const resultItems = latestResults?.items || [];
  const hasHumanAlert = Boolean(
    runProgress?.needs_human_intervention || latestResults?.needs_human_intervention,
  );

  return (
    <div>
      {/* 页面顶部一级标签页：找客户 | 客户画像 */}
      <div className="console-top-tabs">
        <div className="console-top-tabs-list" role="tablist">
          {quickAcquireEnabled ? (
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "discover"}
              className={`console-top-tab ${activeTab === "discover" ? "active" : ""}`}
              onClick={() => switchTopTab("discover")}
            >
              <span>找客户</span>
            </button>
          ) : null}
          {profilesEnabled ? (
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "profiles"}
              className={`console-top-tab ${activeTab === "profiles" ? "active" : ""}`}
              onClick={() => switchTopTab("profiles")}
            >
              <span>客户画像</span>
              <span className="tab-count-badge">{profiles.length}</span>
            </button>
          ) : null}
        </div>
        <div className="muted" style={{ fontSize: 12 }}>
          全链路零自动外发（auto_send = false）
        </div>
      </div>

      {activeTab === "profiles" ? (
        <ProfilesPage
          embedded
          onUseProfile={(prof) => {
            applyProfileToForm(prof);
            const next = new URLSearchParams();
            next.set("profile_id", String(prof.id));
            setSearchParams(next);
          }}
        />
      ) : (
        <div>
          {error ? <div className="error">{error}</div> : null}
          {message ? <div className="success">{message}</div> : null}

          {/* 紧凑多源找客户搜索栏 */}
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
              <div>
                <h3 style={{ margin: 0 }}>多渠道批量找客户</h3>
                <span className="muted" style={{ fontSize: 12 }}>
                  选择客户画像可一键带入搜索词与目标国家，本次发现的线索将自动关联至该客户画像。
                </span>
              </div>
              {profilesEnabled ? (
                <button
                  type="button"
                  className="ecs-op-link"
                  onClick={() => switchTopTab("profiles")}
                >
                  管理客户画像（{profiles.length}）→
                </button>
              ) : null}
            </div>

            <div className="discovery-filter-grid">
              <label className="field">
                <span>客户画像（一键填入条件）</span>
                <select
                  value={selectedProfileId ?? ""}
                  onChange={(e) => handleProfileSelectChange(e.target.value)}
                >
                  <option value="">不限定画像（自由搜索）</option>
                  {profiles.map((p) => (
                    <option key={p.id} value={p.id}>
                      {profileTitle(p)}（{profileLinkedCount(p)}）
                    </option>
                  ))}
                </select>
              </label>

              <label className="field">
                <span>搜索关键词（英文逗号分隔）</span>
                <input
                  value={keywords}
                  onChange={(e) => setKeywords(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      startDiscovery();
                    }
                  }}
                  placeholder={
                    useProfileKeywords
                      ? `已绑定画像 ${profileKeywords.length} 个搜索词，可留空直接搜或输入覆盖`
                      : "例如：solar light importer, outdoor lighting distributor"
                  }
                />
              </label>

              <label className="field">
                <span>目标国家（多选）</span>
                <MultiSelectDropdown
                  options={countryOptions}
                  selected={selectedCountries}
                  onChange={setSelectedCountries}
                  placeholder="全部国家 / 多选国家"
                  searchPlaceholder="搜索国家…"
                  selectAllLabel="全选"
                />
              </label>

              <label className="field">
                <span>数据源（多选）</span>
                <MultiSelectDropdown
                  options={channelOptions}
                  selected={selectedChannels}
                  onChange={setSelectedChannels}
                  placeholder="选择搜索数据源"
                  searchPlaceholder="搜索数据源…"
                  selectAllLabel="全选可用"
                />
              </label>

              <div style={{ display: "flex", gap: 8 }}>
                <button
                  type="button"
                  className="primary"
                  disabled={anyBusy}
                  onClick={startDiscovery}
                  style={{ minWidth: 116 }}
                >
                  {busy ? "搜索运行中…" : "开始找客户"}
                </button>
              </div>
            </div>

            <details style={{ marginTop: 10 }}>
              <summary className="ecs-op-link" style={{ display: "inline-block" }}>
                + 补充手动网址或粘贴 CSV 名单（可选）
              </summary>
              <div className="grid-2" style={{ marginTop: 10 }}>
                <label className="field">
                  <span>手动输入买家官网网址（每行一个）</span>
                  <textarea
                    value={urls}
                    onChange={(e) => setUrls(e.target.value)}
                    placeholder="https://example-importer.com"
                    style={{ minHeight: 68 }}
                  />
                </label>
                <label className="field">
                  <span>粘贴 CSV 行（company_name,website,country）</span>
                  <textarea
                    value={csvText}
                    onChange={(e) => setCsvText(e.target.value)}
                    placeholder="company_name,website,country"
                    style={{ minHeight: 68 }}
                  />
                </label>
              </div>
            </details>
          </div>

          {/* 动态滚动搜索进度面板 */}
          {runProgress ? (
            <div className={`run-progress-card ${hasHumanAlert ? "is-alert" : ""}`}>
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  flexWrap: "wrap",
                  gap: 8,
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <strong>
                    {hasHumanAlert
                      ? "搜索遇到验证码 / 风控，需要人工介入"
                      : busy
                        ? "正在多源检索与清洗买家线索…"
                        : `最近运行进度（批次 #${runProgress.run_id} · ${runProgress.progress_pct}%）`}
                  </strong>
                  {runProgress.current_channel ? (
                    <span className="tag" style={{ margin: 0 }}>
                      渠道：{channelShortLabel(runProgress.current_channel)}
                    </span>
                  ) : null}
                  {runProgress.current_country ? (
                    <span className="tag" style={{ margin: 0 }}>
                      市场：{runProgress.current_country}
                    </span>
                  ) : null}
                </div>
                <div className="btn-row">
                  {hasHumanAlert ? (
                    <button
                      type="button"
                      className="danger"
                      onClick={() => {
                        if (ctx.openRobotPanel) ctx.openRobotPanel();
                        else window.dispatchEvent(new CustomEvent("haiyu:open-robot"));
                      }}
                    >
                      一键处理人工介入
                    </button>
                  ) : null}
                  {!busy ? (
                    <button
                      type="button"
                      className="ecs-op-link"
                      onClick={() => setRunProgress(null)}
                    >
                      收起进度
                    </button>
                  ) : null}
                </div>
              </div>

              <div className="progress-track">
                <div
                  className="progress-fill"
                  style={{ width: `${Math.max(5, runProgress.progress_pct)}%` }}
                />
              </div>

              <div className="rolling-log-box" style={{ maxHeight: 150 }}>
                {(runProgress.events || []).map((ev) => (
                  <div className="rolling-log-line" key={`${ev.run_id}-${ev.seq}`}>
                    <span className="rolling-log-time">
                      {(ev.created_at || "").replace("T", " ").slice(11, 19) || "--:--:--"}
                    </span>
                    <span
                      className={`rolling-log-lvl ${
                        ev.needs_human_intervention ? "alert" : ev.level || "info"
                      }`}
                    >
                      [{ev.stage || "run"}]
                    </span>
                    <span style={{ flex: 1 }}>
                      {ev.message}
                      {ev.found_count > 0 ? `（累计发现 ${ev.found_count} 条）` : ""}
                    </span>
                  </div>
                ))}
                <div ref={progressLogEndRef} />
              </div>
            </div>
          ) : null}

          {/* 搜索结果区：默认「上次搜索结果」，启动后切换为「本次搜索结果」，标题可点击跳客户管理 */}
          <div className="card" style={{ padding: 0, overflow: "hidden" }}>
            <div
              style={{
                padding: "14px 16px 12px",
                borderBottom: "1px solid var(--line)",
                display: "flex",
                flexWrap: "wrap",
                alignItems: "center",
                justifyContent: "space-between",
                gap: 10,
              }}
            >
              <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                <h3 style={{ margin: 0 }}>
                  <Link
                    to={crmTargetUrl}
                    title="点击跳转到客户管理查看完整漏斗与跟进记录"
                    style={{
                      color: "var(--ink)",
                      display: "inline-flex",
                      alignItems: "center",
                      gap: 6,
                    }}
                  >
                    <span>{resultTitle}</span>
                    <span style={{ color: "var(--brand)", fontSize: 12, fontWeight: 500 }}>
                      查看客户管理 →
                    </span>
                  </Link>
                </h3>
                {latestResults?.run_id ? (
                  <span className="muted" style={{ fontSize: 12 }}>
                    批次 #{latestResults.run_id} ·{" "}
                    {formatDateTimeShort(latestResults.run?.created_at)}
                  </span>
                ) : null}
              </div>

              {/* 中文去重合并统计与快捷筛选 */}
              <div className="btn-row" style={{ alignItems: "center" }}>
                <button
                  type="button"
                  className={dedupFilter === "" && !onlyMultiVerified ? "primary" : ""}
                  onClick={() => {
                    setDedupFilter("");
                    setOnlyMultiVerified(false);
                  }}
                >
                  全部 ({latestResults?.total ?? 0})
                </button>
                <button
                  type="button"
                  className={dedupFilter === "new" ? "primary" : ""}
                  onClick={() => setDedupFilter(dedupFilter === "new" ? "" : "new")}
                >
                  {DEDUP_LABEL_MAP.new.label} ({dedupCounts?.new ?? 0})
                </button>
                <button
                  type="button"
                  className={dedupFilter === "merged_enriched" ? "primary" : ""}
                  onClick={() =>
                    setDedupFilter(dedupFilter === "merged_enriched" ? "" : "merged_enriched")
                  }
                >
                  {DEDUP_LABEL_MAP.merged_enriched.label} ({dedupCounts?.merged_enriched ?? 0})
                </button>
                <button
                  type="button"
                  className={dedupFilter === "duplicate_unchanged" ? "primary" : ""}
                  onClick={() =>
                    setDedupFilter(
                      dedupFilter === "duplicate_unchanged" ? "" : "duplicate_unchanged",
                    )
                  }
                >
                  {DEDUP_LABEL_MAP.duplicate_unchanged.label} (
                  {dedupCounts?.duplicate_unchanged ?? 0})
                </button>
                <button
                  type="button"
                  className={onlyMultiVerified ? "primary" : ""}
                  onClick={() => setOnlyMultiVerified((v) => !v)}
                >
                  {DEDUP_LABEL_MAP.multi_source_verified.label} (
                  {dedupCounts?.multi_source_verified ?? 0})
                </button>
                <span className="dedup-tag dedup-suppressed" title={DEDUP_LABEL_MAP.suppressed_skipped.desc}>
                  {DEDUP_LABEL_MAP.suppressed_skipped.label}：{dedupCounts?.suppressed_skipped ?? 0}
                </span>
              </div>
            </div>

            <div style={{ overflowX: "auto" }}>
              <table className="ecs-table">
                <thead>
                  <tr>
                    <th>买家公司 / 官网</th>
                    <th>去重与验证状态</th>
                    <th>关联客户画像</th>
                    <th>来源数据源</th>
                    <th>国家 / 地区</th>
                    <th>邮箱 / 联系方式</th>
                    <th>分级</th>
                    <th>快捷操作</th>
                  </tr>
                </thead>
                <tbody>
                  {resultItems.length === 0 ? (
                    <tr>
                      <td colSpan={8} style={{ textAlign: "center", padding: "36px 16px" }}>
                        <span className="muted">
                          {latestResults?.run_id
                            ? "当前筛选条件下没有匹配的搜索结果。"
                            : "暂无搜索记录。在上方选择客户画像或输入关键词，点击「开始找客户」即可启动。"}
                        </span>
                      </td>
                    </tr>
                  ) : (
                    resultItems.map((lead) => {
                      const dKey = lead.dedup_status || "new";
                      const dMeta = DEDUP_LABEL_MAP[dKey] || DEDUP_LABEL_MAP.new;
                      const isMulti = Boolean(lead.multi_source_verified);
                      const primaryEmail =
                        lead.email ||
                        (lead.contacts || []).find((c) => c.email)?.email ||
                        "";
                      const srcs =
                        lead.sources && lead.sources.length > 0
                          ? lead.sources
                          : lead.acquisition_channel
                            ? [lead.acquisition_channel]
                            : [];
                      return (
                        <tr key={lead.id}>
                          <td style={{ minWidth: 200 }}>
                            <div style={{ fontWeight: 600 }}>{lead.company_name || "待解析企业"}</div>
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
                                {lead.website || "暂无官网"}
                              </span>
                            )}
                          </td>

                          <td style={{ minWidth: 160 }}>
                            <span className={dMeta.className} title={dMeta.desc}>
                              {dMeta.label}
                            </span>
                            {isMulti ? (
                              <span
                                className={DEDUP_LABEL_MAP.multi_source_verified.className}
                                title={DEDUP_LABEL_MAP.multi_source_verified.desc}
                              >
                                {DEDUP_LABEL_MAP.multi_source_verified.label}
                              </span>
                            ) : null}
                            {(lead.enriched_fields || []).length > 0 ? (
                              <div className="muted" style={{ fontSize: 11, marginTop: 2 }}>
                                已补全：{(lead.enriched_fields || []).join("、")}
                              </div>
                            ) : null}
                          </td>

                          <td style={{ minWidth: 140 }}>
                            {(lead.profile_names || []).length > 0 ? (
                              (lead.profile_names || []).map((pname, idx) => (
                                <span className="profile-badge" key={`${pname}-${idx}`}>
                                  {pname}
                                </span>
                              ))
                            ) : (
                              <span className="muted" style={{ fontSize: 12 }}>
                                未关联画像
                              </span>
                            )}
                          </td>

                          <td style={{ minWidth: 130 }}>
                            {srcs.length > 0 ? (
                              srcs.map((s) => (
                                <span className="tag" key={s}>
                                  {channelShortLabel(s)}
                                </span>
                              ))
                            ) : (
                              <span className="tag">
                                {lead.acquisition_channel_label || "公开搜索"}
                              </span>
                            )}
                          </td>

                          <td>{lead.country || "—"}</td>

                          <td style={{ minWidth: 160 }}>
                            <div>{primaryEmail || "—"}</div>
                            {lead.phone ? (
                              <div className="muted" style={{ fontSize: 12 }}>
                                {lead.phone}
                              </div>
                            ) : null}
                          </td>

                          <td>
                            {lead.tier ? (
                              <span
                                className={`tag ${
                                  lead.tier === "A" ? "ok" : lead.tier === "C" ? "warn" : ""
                                }`}
                              >
                                {lead.tier} 级
                              </span>
                            ) : (
                              <span className="muted">待分级</span>
                            )}
                          </td>

                          <td style={{ whiteSpace: "nowrap" }}>
                            <div className="ecs-ops">
                              <button
                                type="button"
                                className="ecs-op-link"
                                onClick={() => navigate(crmTargetUrl)}
                              >
                                去客户管理
                              </button>
                              <Link className="ecs-op-link" to="/review">
                                查看开发信
                              </Link>
                            </div>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>

            {(latestResults?.skipped_records || []).length > 0 ? (
              <div style={{ padding: "10px 16px", borderTop: "1px solid var(--line)", background: "#fff9f9" }}>
                <details>
                  <summary className="ecs-op-link danger-link">
                    查看本轮黑名单自动跳过记录（{latestResults!.skipped_records!.length} 条）
                  </summary>
                  <div style={{ marginTop: 8, display: "flex", flexWrap: "wrap", gap: 8 }}>
                    {latestResults!.skipped_records!.map((rec, idx) => (
                      <span className="dedup-tag dedup-suppressed" key={idx}>
                        {DEDUP_LABEL_MAP.suppressed_skipped.label}：
                        {rec.company_name || rec.domain || rec.email || rec.website}
                      </span>
                    ))}
                  </div>
                </details>
              </div>
            ) : null}
          </div>

          {/* 进阶分步控制与批次统计（可折叠，保持界面清爽） */}
          <CollapsibleSection
            title="分步执行与历史运行批次"
            summary={`线索池共 ${overview?.stats?.lead_count ?? 0} 条 · 有效邮箱 ${overview?.stats?.mx_ok ?? 0} 条 · 待审开发信 ${overview?.stats?.needs_review ?? 0} 封`}
          >
            <div className="step-grid" style={{ marginBottom: 12 }}>
              {STEPS.map((step) => {
                const st = steps[step.key] || { busy: false };
                return (
                  <div className="step-card" key={step.key}>
                    <strong>
                      {step.no} {step.title}
                    </strong>
                    <span className="muted">{step.desc}</span>
                    <button
                      type="button"
                      disabled={anyBusy}
                      onClick={() => runSingleStep(step.key)}
                    >
                      {st.busy ? "执行中…" : `单独运行 ${step.no}`}
                    </button>
                    {st.ok ? <div className="success">{st.ok}</div> : null}
                    {st.err ? <div className="error">{st.err}</div> : null}
                  </div>
                );
              })}
            </div>

            <div className="btn-row">
              {overview?.runs?.[0] ? (
                <button
                  type="button"
                  disabled={anyBusy}
                  onClick={() => handleResume(overview.runs[0].run_id)}
                >
                  断点续跑最近批次（#{overview.runs[0].run_id}）
                </button>
              ) : null}
              <Link className="btn" to="/leads">
                进入客户线索池
              </Link>
              <Link className="btn" to="/review">
                审核开发信
              </Link>
            </div>
          </CollapsibleSection>
        </div>
      )}
    </div>
  );
}
