import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useOutletContext } from "react-router-dom";
import { api } from "../api";
import Icon from "../components/Icons";
import { extractProfileKeywords } from "../constants";
import { AI_AUTO_MODE_LABEL } from "../nav";
import { profileTitle } from "../profileLabel";
import type {
  CrmOverview,
  Dashboard,
  Lead,
  PeerReviewItem,
  Profile,
  ReviewItem,
  RobotDailyReport,
  RobotStatus,
  SearchTemplate,
} from "../types";

type LayoutCtx = {
  openRobotPanel?: (fullscreen?: boolean) => void;
  robotStatus?: RobotStatus | null;
  peerReviewCount?: number;
  currentProfile?: Profile | null;
  currentProfileId?: number | null;
  profileEpoch?: number;
  enabledModules?: Record<string, boolean> | null;
};

export default function OverviewPage() {
  const ctx = useOutletContext<LayoutCtx>() || {};
  const navigate = useNavigate();

  const [dash, setDash] = useState<Dashboard | null>(null);
  const [robot, setRobot] = useState<RobotStatus | null>(ctx.robotStatus || null);
  const [dailyReport, setDailyReport] = useState<RobotDailyReport | null>(null);
  const [templates, setTemplates] = useState<SearchTemplate[]>([]);
  const [leads, setLeads] = useState<Lead[]>([]);
  const [crm, setCrm] = useState<CrmOverview | null>(null);
  const [reviews, setReviews] = useState<ReviewItem[]>([]);
  const [peers, setPeers] = useState<PeerReviewItem[]>([]);
  const [quickQuery, setQuickQuery] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    if (ctx.robotStatus) setRobot(ctx.robotStatus);
  }, [ctx.robotStatus]);

  useEffect(() => {
    let cancelled = false;
    async function loadAll() {
      try {
        const [
          dashRes,
          robotRes,
          dailyRes,
          tplRes,
          leadsRes,
          crmRes,
          reviewRes,
          peerRes,
        ] = await Promise.all([
          api.dashboard(),
          api.robotStatus().catch(() => null),
          api.robotDailyReport().catch(() => null),
          api.listSearchTemplates({ include_global: true }).catch(() => ({ items: [] })),
          api.listLeads({ profile_id: "all", run_id: "all" }).catch(() => ({ items: [] })),
          api.crmOverview({ profile_id: "all" }).catch(() => null),
          api.reviewQueue().catch(() => ({ items: [], auto_send: false })),
          api.peerReviewQueue().catch(() => ({ items: [], auto_send: false })),
        ]);
        if (cancelled) return;
        setDash(dashRes);
        if (robotRes) setRobot(robotRes);
        setDailyReport(dailyRes);
        setTemplates(tplRes.items || []);
        setLeads(leadsRes.items || []);
        setCrm(crmRes);
        setReviews(reviewRes.items || []);
        setPeers(peerRes.items || []);
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "加载概览数据失败");
      }
    }
    loadAll();
    return () => {
      cancelled = true;
    };
  }, [ctx.profileEpoch]);

  function openAutoMode(fullscreen: boolean) {
    if (ctx.openRobotPanel) {
      ctx.openRobotPanel(fullscreen);
    } else {
      window.dispatchEvent(
        new CustomEvent("haiyu:open-robot", { detail: { fullscreen } }),
      );
    }
  }

  function submitQuickSearch() {
    const q = quickQuery.trim();
    if (q) {
      navigate(`/pipeline?q=${encodeURIComponent(q)}`);
    } else {
      navigate("/pipeline");
    }
  }

  const pendingInterventionsCount = robot?.pending_interventions_count ?? 0;
  const peerPendingCount = peers.length;
  const totalAutoAlertCount = pendingInterventionsCount + peerPendingCount;
  const autoIsAlert = Boolean(robot?.is_alert || robot?.needs_human || totalAutoAlertCount > 0);
  const autoIsRunning = robot?.status === "running" && !autoIsAlert;

  const pendingDrafts = useMemo(
    () => reviews.filter((r) => !r.status || r.status === "needs_review" || r.status === "draft"),
    [reviews],
  );

  const validEmailLeadsCount = useMemo(
    () =>
      leads.filter(
        (l) =>
          Boolean(l.email) ||
          (l.contacts || []).some((c) => Boolean(c.email) && c.mx_status !== "invalid"),
      ).length,
    [leads],
  );

  const cleanedReadyLeadsCount = useMemo(
    () =>
      leads.filter(
        (l) =>
          l.tier === "A" ||
          l.tier === "B" ||
          l.tier === "C" ||
          l.status === "approved" ||
          l.pipeline_status === "researched" ||
          l.pipeline_status === "cleaned",
      ).length,
    [leads],
  );

  const crmCounts = crm?.funnel?.counts || {};
  const crmTotal = crm?.funnel?.total ?? 0;
  const crmContactedCount =
    (crmCounts.contacted || 0) +
    (crmCounts.replied || 0) +
    (crmCounts.sampling || 0) +
    (crmCounts.quoting || 0) +
    (crmCounts.won || 0);
  const crmEngagedCount =
    (crmCounts.replied || 0) +
    (crmCounts.sampling || 0) +
    (crmCounts.quoting || 0) +
    (crmCounts.won || 0);
  const crmWonCount = crmCounts.won || 0;
  const crmOverdueList = crm?.funnel?.overdue || [];

  const funnelStages = useMemo(() => {
    const base = Math.max(1, leads.length, crmTotal);
    return [
      {
        key: "leads_all",
        label: "1. 搜集入库线索",
        moduleLabel: "客户线索池",
        count: leads.length,
        pct: Math.min(100, Math.round((leads.length / base) * 100)),
        to: "/leads?tab=all&lifecycle_status=raw",
        hint: "全部多源搜集与去重线索",
      },
      {
        key: "leads_clean",
        label: "2. 已清洗与分级买家",
        moduleLabel: "客户线索池",
        count: cleanedReadyLeadsCount,
        pct: Math.min(100, Math.round((cleanedReadyLeadsCount / base) * 100)),
        to: "/leads?tab=all&lifecycle_status=ready",
        hint: `含有效邮箱线索 ${validEmailLeadsCount} 家`,
      },
      {
        key: "outreach_review",
        label: "3. 待审核开发信草稿",
        moduleLabel: "开发信",
        count: pendingDrafts.length,
        pct: Math.min(100, Math.round((pendingDrafts.length / base) * 100)),
        to: "/review?status=needs_review",
        hint: "零自动发信 · 待人工拍板",
      },
      {
        key: "crm_lead",
        label: "4. 正式转入客户库",
        moduleLabel: "客户管理",
        count: crmTotal,
        pct: Math.min(100, Math.round((crmTotal / base) * 100)),
        to: "/crm?stage=lead",
        hint: `潜在买家池 ${crmCounts.lead || 0} 家`,
      },
      {
        key: "crm_contacted",
        label: "5. 已首触与持续跟进",
        moduleLabel: "客户管理",
        count: crmContactedCount,
        pct: Math.min(100, Math.round((crmContactedCount / base) * 100)),
        to: "/crm?stage=contacted",
        hint: "人工确认发出首触后进入排期",
      },
      {
        key: "crm_replied",
        label: "6. 询盘回复 / 寄样报价",
        moduleLabel: "客户管理",
        count: crmEngagedCount,
        pct: Math.min(100, Math.round((crmEngagedCount / base) * 100)),
        to: "/crm?stage=replied",
        hint: `回复 ${crmCounts.replied || 0} · 寄样 ${crmCounts.sampling || 0} · 报价 ${crmCounts.quoting || 0}`,
      },
      {
        key: "crm_won",
        label: "7. 成交客户",
        moduleLabel: "客户管理",
        count: crmWonCount,
        pct: Math.min(100, Math.round((crmWonCount / base) * 100)),
        to: "/crm?stage=won",
        hint: crm?.funnel?.expected_amount_usd
          ? `预计金额 $${crm.funnel.expected_amount_usd.toLocaleString()}`
          : "点击筛选已成交买家",
      },
    ];
  }, [
    leads.length,
    cleanedReadyLeadsCount,
    validEmailLeadsCount,
    pendingDrafts.length,
    crmTotal,
    crmCounts,
    crmContactedCount,
    crmEngagedCount,
    crmWonCount,
    crm?.funnel?.expected_amount_usd,
  ]);

  const fallbackKeywords = useMemo(() => {
    const kws = extractProfileKeywords(dash?.current_profile);
    if (kws.length > 0) return kws.slice(0, 4);
    return ["solar inverter importer", "outdoor lighting distributor", "stainless tumbler wholesaler"];
  }, [dash?.current_profile]);

  const dueTodayCount = dash?.follow_up_due_today ?? 0;
  const overdueFollowupCount = dash?.follow_up_overdue ?? 0;
  const todayNewLeads = dailyReport?.new_leads_count ?? leads.length;

  return (
    <div>
      {error ? <div className="error">{error}</div> : null}

      {/* 顶部深色指挥中心 */}
      <section className="overview-command-center" aria-label="外贸获客指挥中心">
        <div className="overview-cc-top">
          <div className="overview-cc-title">
            <h2>工作台指挥中心</h2>
            <span className="overview-dark-badge">
              当前画像：
              <strong style={{ color: "#ffffff" }}>
                {dash?.current_profile ? profileTitle(dash.current_profile) : "自由搜索 / 全部画像"}
              </strong>
            </span>
            <span className="overview-dark-badge">
              零自动发信（auto_send = false）
            </span>
          </div>

          <div className="overview-auto-entry">
            <button
              type="button"
              className={`overview-auto-btn ${
                autoIsAlert ? "is-alert" : autoIsRunning ? "is-running" : ""
              }`}
              onClick={() => openAutoMode(true)}
              title="一键进入 AI 自动模式纯黑全屏视图"
            >
              <span
                className={`robot-dot ${
                  autoIsAlert ? "alert" : autoIsRunning ? "running" : ""
                }`}
              />
              <Icon name="robot" />
              <span>
                {AI_AUTO_MODE_LABEL} ·{" "}
                {autoIsAlert
                  ? `红色警示(${totalAutoAlertCount})`
                  : autoIsRunning
                    ? "自动运行中"
                    : robot?.status === "paused"
                      ? "已暂停"
                      : "待机中"}
              </span>
              <Icon name="fullscreen" />
            </button>
            <button
              type="button"
              className="overview-auto-btn"
              onClick={() => openAutoMode(false)}
            >
              运行配置 / 日报
            </button>
          </div>
        </div>

        {/* 大搜索框 */}
        <div className="overview-search-box">
          <div className="overview-search-input-wrap">
            <Icon name="pipeline" />
            <input
              value={quickQuery}
              onChange={(e) => setQuickQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  submitQuickSearch();
                }
              }}
              placeholder="输入海外目标产品或买家英文搜索词（如 solar inverter importer），回车直达找客户…"
            />
          </div>
          <button
            type="button"
            className="primary"
            style={{ height: 40, padding: "0 18px", fontWeight: 600 }}
            onClick={submitQuickSearch}
          >
            开始找客户
          </button>
        </div>

        {/* 快捷搜索模板标签 */}
        <div className="overview-tpl-row">
          <span style={{ color: "#9aa5b5" }}>快捷搜索模板：</span>
          {templates.length > 0
            ? templates.slice(0, 6).map((tpl) => (
                <button
                  key={tpl.id}
                  type="button"
                  className="overview-tpl-chip"
                  title={`关键词：${(tpl.keywords || []).join(" / ") || "画像默认"} · 国家：${
                    (tpl.countries || []).join("、") || "全部"
                  }${tpl.cities?.length ? ` · 城市：${tpl.cities.join("、")}` : ""}`}
                  onClick={() => navigate(`/pipeline?template_id=${tpl.id}`)}
                >
                  {tpl.is_default ? "★ " : ""}
                  {tpl.name}
                </button>
              ))
            : fallbackKeywords.map((kw) => (
                <button
                  key={kw}
                  type="button"
                  className="overview-tpl-chip"
                  onClick={() => navigate(`/pipeline?q=${encodeURIComponent(kw)}`)}
                >
                  {kw}
                </button>
              ))}
          <button
            type="button"
            className="overview-tpl-chip"
            style={{ borderColor: "rgba(105, 177, 255, 0.45)", color: "#91caff" }}
            onClick={() => navigate("/pipeline?manage_templates=1")}
          >
            + 管理模板
          </button>
        </div>

        {/* 今日核心指标卡片 */}
        <div className="overview-metrics-grid">
          <div className="overview-metric-card">
            <span>今日新增买家线索</span>
            <strong>{todayNewLeads}</strong>
            <em>
              合并补全 {dailyReport?.enriched_customers_count ?? 0} · 多源验证{" "}
              {dailyReport?.multi_source_verified_count ?? 0}
            </em>
          </div>
          <div className="overview-metric-card">
            <span>线索池总量 / 有效邮箱</span>
            <strong>
              {leads.length} <span style={{ fontSize: 13, color: "#91caff" }}>/ {validEmailLeadsCount}</span>
            </strong>
            <em>已清洗分级 {cleanedReadyLeadsCount} 家</em>
          </div>
          <div className="overview-metric-card">
            <span>客户管理 (CRM) 总数</span>
            <strong>{crmTotal}</strong>
            <em>已首触跟进 {crmContactedCount} · 成交 {crmWonCount}</em>
          </div>
          <div className="overview-metric-card">
            <span>待拍板开发信草稿</span>
            <strong style={{ color: pendingDrafts.length > 0 ? "#ffd666" : "#ffffff" }}>
              {pendingDrafts.length}
            </strong>
            <em>严守零自动发信，须人工确认</em>
          </div>
          <div className="overview-metric-card">
            <span>今日应跟进（含逾期）</span>
            <strong style={{ color: overdueFollowupCount > 0 ? "#ff7875" : "#ffffff" }}>
              {dueTodayCount}
            </strong>
            <em>
              逾期 {overdueFollowupCount} · 即将到期 {dash?.follow_up_upcoming ?? 0}
            </em>
          </div>
        </div>
      </section>

      {/* 下方：获客转化漏斗 + 「待我处理」人工拍板清单 */}
      <div className="overview-lower-grid">
        <div className="card" style={{ marginBottom: 0 }}>
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 8,
              marginBottom: 12,
            }}
          >
            <div>
              <h3 style={{ margin: 0 }}>全链路获客转化漏斗</h3>
              <span className="muted" style={{ fontSize: 12 }}>
                点击任一阶段即可携带对应筛选条件跳转至客户线索池、开发信或客户管理
              </span>
            </div>
            <Link className="ecs-op-link" to="/pipeline">
              继续找客户 →
            </Link>
          </div>

          <div className="funnel-list">
            {funnelStages.map((st) => (
              <button
                key={st.key}
                type="button"
                className="funnel-row-btn"
                onClick={() => navigate(st.to)}
              >
                <div>
                  <div style={{ fontWeight: 600, fontSize: 13, color: "var(--ink)" }}>
                    {st.label}
                  </div>
                  <span className="muted" style={{ fontSize: 11 }}>
                    {st.moduleLabel}
                  </span>
                </div>

                <div>
                  <div className="funnel-bar-track">
                    <div
                      className="funnel-bar-fill"
                      style={{ width: `${st.count > 0 ? Math.max(8, st.pct) : 0}%` }}
                    />
                  </div>
                  <div className="muted" style={{ fontSize: 11, marginTop: 4 }}>
                    {st.hint}
                  </div>
                </div>

                <div style={{ textAlign: "right", minWidth: 68 }}>
                  <strong style={{ fontSize: 16, color: "var(--brand)" }}>{st.count}</strong>
                  <div className="muted" style={{ fontSize: 11 }}>
                    查看 →
                  </div>
                </div>
              </button>
            ))}
          </div>
        </div>

        <div className="card" style={{ marginBottom: 0 }}>
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 8,
              marginBottom: 12,
            }}
          >
            <div>
              <h3 style={{ margin: 0 }}>「待我处理」人工拍板清单</h3>
              <span className="muted" style={{ fontSize: 12 }}>
                所有外发内容、同行边界判定与风控验证码均由业务员人工拍板
              </span>
            </div>
            <span className="tag ok" style={{ margin: 0 }}>
              零自动发信
            </span>
          </div>

          <div className="todo-gate-list">
            {/* 1. AI 自动模式验证码/渠道介入 */}
            <div className={`todo-gate-item ${pendingInterventionsCount > 0 ? "is-urgent" : ""}`}>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                  <strong>{AI_AUTO_MODE_LABEL}风控 / 验证码介入</strong>
                  <span
                    className={`tag ${pendingInterventionsCount > 0 ? "conflict" : ""}`}
                    style={{ margin: 0 }}
                  >
                    {pendingInterventionsCount} 项
                  </span>
                </div>
                <div className="muted" style={{ fontSize: 12, marginTop: 3 }}>
                  {pendingInterventionsCount > 0
                    ? robot?.pending_interventions?.[0]?.title || "搜索通道遇到风控验证，需人工解除或跳过渠道"
                    : "当前各搜索通道运行正常，无阻塞告警"}
                </div>
              </div>
              <button
                type="button"
                className={pendingInterventionsCount > 0 ? "danger" : ""}
                onClick={() => openAutoMode(true)}
              >
                {pendingInterventionsCount > 0 ? "立即介入" : "查看状态"}
              </button>
            </div>

            {/* 2. 疑似同行人工复核 */}
            <div className={`todo-gate-item ${peerPendingCount > 0 ? "is-urgent" : ""}`}>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                  <strong>疑似同行待人工拍板</strong>
                  <span
                    className={`tag ${peerPendingCount > 0 ? "warn" : ""}`}
                    style={{ margin: 0 }}
                  >
                    {peerPendingCount} 家
                  </span>
                </div>
                <div className="muted" style={{ fontSize: 12, marginTop: 3 }}>
                  {peerPendingCount > 0
                    ? `含 ${peers
                        .slice(0, 2)
                        .map((p) => p.company_name)
                        .join("、")} 等边界企业，需确认保留或排除`
                    : "暂无待人工复核的疑似同行线索"}
                </div>
              </div>
              <button
                type="button"
                className={peerPendingCount > 0 ? "navy" : ""}
                onClick={() => navigate("/leads?tab=ai_deep")}
              >
                去拍板
              </button>
            </div>

            {/* 3. 开发信草稿人工审核 */}
            <div className={`todo-gate-item ${pendingDrafts.length > 0 ? "is-warn" : ""}`}>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                  <strong>开发信草稿人工审核放行</strong>
                  <span
                    className={`tag ${pendingDrafts.length > 0 ? "warn" : ""}`}
                    style={{ margin: 0 }}
                  >
                    {pendingDrafts.length} 封
                  </span>
                </div>
                <div className="muted" style={{ fontSize: 12, marginTop: 3 }}>
                  {pendingDrafts.length > 0
                    ? `已准备 ${pendingDrafts.length} 封个性化英文开发信，系统绝不自动发信，请审核导出`
                    : "当前无待审开发信草稿"}
                </div>
              </div>
              <button
                type="button"
                className={pendingDrafts.length > 0 ? "primary" : ""}
                onClick={() => navigate("/review?status=needs_review")}
              >
                去审核
              </button>
            </div>

            {/* 4. 今日到期与逾期跟进 */}
            <div className={`todo-gate-item ${dueTodayCount > 0 ? "is-warn" : ""}`}>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                  <strong>今日到期与逾期跟进排期</strong>
                  <span
                    className={`tag ${overdueFollowupCount > 0 ? "conflict" : ""}`}
                    style={{ margin: 0 }}
                  >
                    {dueTodayCount} 项
                  </span>
                </div>
                <div className="muted" style={{ fontSize: 12, marginTop: 3 }}>
                  {dueTodayCount > 0
                    ? `今日到期 ${dash?.follow_up_due_on_today ?? 0} 项，已逾期 ${overdueFollowupCount} 项，需确认发送登记`
                    : "今日跟进任务已全部处理完毕"}
                </div>
              </div>
              <button
                type="button"
                className={dueTodayCount > 0 ? "navy" : ""}
                onClick={() => navigate("/followups")}
              >
                去跟进
              </button>
            </div>

            {/* 5. 客户管理逾期推进提醒 */}
            <div className={`todo-gate-item ${crmOverdueList.length > 0 ? "is-warn" : ""}`}>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                  <strong>CRM 下一步动作逾期客户</strong>
                  <span className="tag" style={{ margin: 0 }}>
                    {crmOverdueList.length} 家
                  </span>
                </div>
                <div className="muted" style={{ fontSize: 12, marginTop: 3 }}>
                  {crmOverdueList.length > 0
                    ? `含 ${crmOverdueList
                        .slice(0, 2)
                        .map((c) => c.company_name)
                        .join("、")} 等客户已超过计划跟进日期`
                    : "客户库内所有跟进计划均在有效期内"}
                </div>
              </div>
              <button type="button" onClick={() => navigate("/crm?overdue=1")}>
                查看客户
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
