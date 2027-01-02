import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api";
import {
  COUNTRY_OPTIONS,
  channelShortLabel,
  extractProfileCountries,
  extractProfileKeywords,
  filterSearchableChannels,
  isChannelSelectable,
} from "../constants";
import { AI_AUTO_MODE_LABEL } from "../nav";
import { profileTitle } from "../profileLabel";
import type {
  PeerReviewItem,
  PluggableChannel,
  Profile,
  RobotDailyReport,
  RobotLog,
  RobotReportConfig,
  RobotStatus,
} from "../types";
import Icon from "./Icons";
import MultiSelectDropdown, { type MultiSelectOption } from "./MultiSelectDropdown";

type Props = {
  open: boolean;
  fullscreen?: boolean;
  onFullscreenChange?: (fullscreen: boolean) => void;
  onClose: () => void;
  profiles: Profile[];
  initialStatus: RobotStatus | null;
  onStatusChange: (status: RobotStatus) => void;
};

const STATUS_LABEL: Record<string, string> = {
  idle: "待机中",
  running: "自动运行中",
  needs_human: "需人工介入（红色警示）",
  paused: "已暂停",
};

export default function RobotDrawer({
  open,
  fullscreen = false,
  onFullscreenChange,
  onClose,
  profiles,
  initialStatus,
  onStatusChange,
}: Props) {
  const navigate = useNavigate();
  const [tab, setTab] = useState<"control" | "report">("control");
  const [status, setStatus] = useState<RobotStatus | null>(initialStatus);
  const [peerItems, setPeerItems] = useState<PeerReviewItem[]>([]);
  const [logs, setLogs] = useState<RobotLog[]>([]);
  const [channels, setChannels] = useState<PluggableChannel[]>([]);
  const [selectedProfileId, setSelectedProfileId] = useState<number | null>(null);
  const [selectedChannels, setSelectedChannels] = useState<string[]>([
    "duckduckgo",
    "osm_overpass",
  ]);
  const [selectedCountries, setSelectedCountries] = useState<string[]>(["United States"]);
  const [keywords, setKeywords] = useState("");
  const [executeNow, setExecuteNow] = useState(true);
  const [resolutionNotes, setResolutionNotes] = useState<Record<number, string>>({});

  const [reportDate, setReportDate] = useState("");
  const [report, setReport] = useState<RobotDailyReport | null>(null);
  const [reportCfg, setReportCfg] = useState<RobotReportConfig>({
    enabled: false,
    recipient_email: "",
    webhook_type: "",
    push_time: "18:00",
    webhook_configured: false,
    webhook_url_masked: "",
  });
  const [webhookInput, setWebhookInput] = useState("");

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const logEndRef = useRef<HTMLDivElement | null>(null);
  const latestLogIdRef = useRef<number>(0);

  useEffect(() => {
    if (initialStatus) setStatus(initialStatus);
  }, [initialStatus]);

  useEffect(() => {
    if (!open || !fullscreen) return;
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        onClose();
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, fullscreen, onClose]);

  async function refreshStatusAndLogs(resetLogs = false) {
    const [st, logRes, peersRes] = await Promise.all([
      api.robotStatus(),
      api.robotLogs({
        limit: 80,
        after_id: resetLogs ? 0 : latestLogIdRef.current,
      }),
      api.peerReviewQueue().catch(() => ({ items: [] as PeerReviewItem[], auto_send: false })),
    ]);
    setStatus(st);
    setPeerItems(peersRes.items || []);
    onStatusChange(st);
    if (resetLogs) {
      setLogs(logRes.items);
      latestLogIdRef.current = logRes.latest_id;
    } else if (logRes.items.length > 0) {
      setLogs((prev) => [...prev, ...logRes.items].slice(-200));
      latestLogIdRef.current = logRes.latest_id;
    }
  }

  useEffect(() => {
    if (!open) return;
    setError("");
    setMessage("");
    latestLogIdRef.current = 0;
    refreshStatusAndLogs(true).catch((err: Error) => setError(err.message));
    api
      .pluggableChannels()
      .then((res) => setChannels(filterSearchableChannels(res.items)))
      .catch(() => undefined);
    api
      .robotDailyReport()
      .then((rep) => {
        setReport(rep);
        setReportDate(rep.date);
        if (rep.report_config) setReportCfg(rep.report_config);
      })
      .catch(() => undefined);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const timer = window.setInterval(() => {
      refreshStatusAndLogs(false).catch(() => undefined);
    }, 3500);
    return () => window.clearInterval(timer);
  }, [open]);

  useEffect(() => {
    if (open && (fullscreen || tab === "control")) {
      logEndRef.current?.scrollIntoView({ behavior: "smooth" });
    }
  }, [logs.length, open, tab, fullscreen]);

  const channelOptions: MultiSelectOption[] = useMemo(
    () =>
      channels.map((ch) => ({
        value: ch.id,
        label: ch.name,
        shortLabel: channelShortLabel(ch.id),
        description: ch.config_hint,
        badgeText:
          isChannelSelectable(ch)
            ? "可用"
            : ch.enabled === false || ch.ui_status === "placeholder" || ch.placeholder
              ? "占位未开放"
              : ch.status === "needs_config"
                ? "需配 Key"
                : ch.status === "needs_install"
                  ? "需装组件"
                  : "占位未开放",
        badgeTone: isChannelSelectable(ch) ? "ok" : "warn",
        disabled: !isChannelSelectable(ch),
      })),
    [channels],
  );

  const countryOptions: MultiSelectOption[] = useMemo(
    () =>
      COUNTRY_OPTIONS.map((c) => ({
        value: c.value,
        label: c.label,
        shortLabel: c.zh,
      })),
    [],
  );

  function handleSelectProfile(raw: string) {
    const pid = raw ? Number(raw) : null;
    setSelectedProfileId(pid);
    if (pid) {
      const prof = profiles.find((p) => p.id === pid);
      if (prof) {
        const kws = extractProfileKeywords(prof);
        if (kws.length) setKeywords(kws.slice(0, 5).join(", "));
        const markets = extractProfileCountries(prof);
        if (markets.length) setSelectedCountries(markets);
      }
    }
  }

  async function handleStart() {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const next = await api.robotStart({
        profile_id: selectedProfileId || undefined,
        channels: selectedChannels.length ? selectedChannels : ["duckduckgo"],
        countries: selectedCountries.length ? selectedCountries : undefined,
        keywords: keywords.trim() || undefined,
        execute_now: executeNow,
        auto_clean: true,
        auto_research: true,
        auto_draft: true,
        auto_send: false,
      });
      setStatus(next);
      onStatusChange(next);
      await refreshStatusAndLogs(false);
      setMessage(
        executeNow
          ? `${AI_AUTO_MODE_LABEL}已启动并完成首轮自动找客与草稿准备（严格停在人工审核门禁，零自动发信，所有外发需人工拍板）。`
          : `${AI_AUTO_MODE_LABEL}已进入后台自动运行（严格保持零自动发信，外发动作需人工拍板）。`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "启动失败");
    } finally {
      setBusy(false);
    }
  }

  async function handleStop(mode: "paused" | "idle") {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const next = await api.robotStop(
        mode,
        mode === "paused" ? "人工点击暂停" : "人工停止自动运行",
      );
      setStatus(next);
      onStatusChange(next);
      await refreshStatusAndLogs(false);
      setMessage(
        mode === "paused"
          ? `已暂停 ${AI_AUTO_MODE_LABEL}。`
          : `${AI_AUTO_MODE_LABEL}已停止并回到待机。`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "操作失败");
    } finally {
      setBusy(false);
    }
  }

  async function handleResolve(
    interventionId: number,
    action: "resume" | "skip_channel" | "pause",
  ) {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const note = (resolutionNotes[interventionId] || "").trim();
      const res = await api.robotResolveIntervention(interventionId, {
        action,
        resolution:
          note ||
          (action === "resume"
            ? "人工已完成验证并恢复运行"
            : action === "skip_channel"
              ? "跳过受阻数据源继续运行其余渠道"
              : "人工暂停排查"),
      });
      setStatus(res.robot);
      onStatusChange(res.robot);
      await refreshStatusAndLogs(false);
      setMessage("人工介入警示已处理。");
    } catch (err) {
      setError(err instanceof Error ? err.message : "处理失败");
    } finally {
      setBusy(false);
    }
  }

  async function handlePeerDecision(leadId: number, decision: "buyer" | "peer") {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await api.decidePeerReview(leadId, {
        decision,
        reason: decision === "buyer" ? "人工拍板确认为目标买家" : "人工拍板确认为同行并排除",
      });
      await refreshStatusAndLogs(false);
      setMessage(decision === "buyer" ? "已人工拍板放行该买家线索。" : "已确认为同行并排除。");
    } catch (err) {
      setError(err instanceof Error ? err.message : "同行复核处理失败");
    } finally {
      setBusy(false);
    }
  }

  async function loadDailyReport(dateVal = reportDate) {
    setBusy(true);
    setError("");
    try {
      const rep = await api.robotDailyReport(dateVal || undefined, selectedProfileId);
      setReport(rep);
      setReportDate(rep.date);
      if (rep.report_config) setReportCfg(rep.report_config);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载日报失败");
    } finally {
      setBusy(false);
    }
  }

  async function saveReportConfig(clearWebhook = false) {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const payload: Record<string, unknown> = {
        enabled: reportCfg.enabled,
        recipient_email: reportCfg.recipient_email.trim(),
        webhook_type: reportCfg.webhook_type,
        push_time: reportCfg.push_time.trim() || "18:00",
        webhook_url: clearWebhook
          ? ""
          : webhookInput.trim()
            ? webhookInput.trim()
            : "__UNCHANGED__",
      };
      const saved = await api.robotUpdateReportConfig(payload);
      setReportCfg(saved);
      setWebhookInput("");
      setMessage(
        clearWebhook
          ? "已清除 Webhook 推送地址。"
          : "每日工作报告推送配置已保存（Webhook 已做 HTTPS 443 公网校验并脱敏存储）。",
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存推送配置失败");
    } finally {
      setBusy(false);
    }
  }

  if (!open) return null;

  const pendingInterventions = status?.pending_interventions || [];
  const hasCaptchaOrChannelAlert = Boolean(
    status?.is_alert || status?.needs_human || (status?.pending_interventions_count ?? 0) > 0,
  );
  const hasPeerAlert = peerItems.length > 0;
  const isAlert = hasCaptchaOrChannelAlert || hasPeerAlert;
  const totalAlertCount =
    (status?.pending_interventions_count || pendingInterventions.length) + peerItems.length;
  const isRunning = status?.status === "running" && !isAlert;

  // ========== 纯黑全屏科技感视图 ==========
  if (fullscreen) {
    return (
      <div
        className={`auto-mode-fullscreen ${isAlert ? "is-alert" : ""}`}
        role="dialog"
        aria-modal="true"
        aria-label={`${AI_AUTO_MODE_LABEL}纯黑全屏视图`}
      >
        <header className="auto-mode-fs-topbar">
          <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
            <span className="brand-mark">AI</span>
            <strong style={{ fontSize: 16, color: "#ffffff" }}>{AI_AUTO_MODE_LABEL}</strong>
            <span
              className={`overview-dark-badge ${
                isAlert ? "alert" : isRunning ? "brand" : ""
              }`}
            >
              <span
                className={`robot-dot ${
                  isAlert ? "alert" : isRunning ? "running" : ""
                }`}
              />
              <span>
                {isAlert
                  ? `红色警示 · ${totalAlertCount} 项需人工介入`
                  : STATUS_LABEL[status?.status || "idle"] || status?.status}
              </span>
            </span>
            <span className="overview-dark-badge">
              零自动发信（auto_send = false）· 所有外发动作需人工拍板
            </span>
          </div>

          <div className="btn-row">
            <button
              type="button"
              className="auto-mode-fs-btn primary"
              disabled={busy}
              onClick={handleStart}
            >
              {busy ? "执行中…" : isRunning ? "再执行一轮自动获客" : `启动 ${AI_AUTO_MODE_LABEL}`}
            </button>
            {status?.status === "running" || status?.status === "needs_human" ? (
              <button
                type="button"
                className="auto-mode-fs-btn"
                disabled={busy}
                onClick={() => handleStop("paused")}
              >
                暂停
              </button>
            ) : null}
            <button
              type="button"
              className="auto-mode-fs-btn"
              onClick={() => onFullscreenChange?.(false)}
            >
              任务参数与日报
            </button>
            <button
              type="button"
              className="auto-mode-fs-btn"
              onClick={onClose}
              title="退出纯黑全屏视图（Esc）"
            >
              <Icon name="exitFullscreen" />
              <span>退出全屏</span>
            </button>
          </div>
        </header>

        <div className="auto-mode-fs-stage">
          <div className="auto-mode-fs-avatar">
            <span className="auto-mode-fs-ring" />
            <span className="auto-mode-fs-ring delay" />
            <Icon name="robot" />
          </div>

          <h2 style={{ margin: "0 0 8px", fontSize: 22, fontWeight: 600, color: "#ffffff" }}>
            {isAlert
              ? "检测到验证码风控或疑似同行，等待您人工介入拍板"
              : isRunning
                ? status?.current_task || "正在多源搜集买家线索、清洗官网并准备待审开发信草稿…"
                : "海鱼数字员工待机中 · 一键启动全自动搜客、去重清洗与草稿准备"}
          </h2>
          <p style={{ margin: 0, maxWidth: 640, color: "#9aa5b5", fontSize: 13, lineHeight: 1.6 }}>
            安全红线保护中：系统仅自动执行公开检索、三级去重合并、官网清洗背调与开发信草稿撰写；
            <strong style={{ color: "#e6edf3" }}>绝不自动发信</strong>，所有对外邮件与消息必须经您本人审核拍板后发出。
          </p>

          {error ? (
            <div className="error" style={{ marginTop: 14, maxWidth: 680, width: "100%" }}>
              {error}
            </div>
          ) : null}
          {message ? (
            <div className="success" style={{ marginTop: 14, maxWidth: 680, width: "100%" }}>
              {message}
            </div>
          ) : null}

          {isAlert ? (
            <div className="auto-mode-fs-alerts">
              {pendingInterventions.map((item) => (
                <div className="auto-mode-fs-alert-card" key={`int-${item.id}`}>
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: 8,
                      marginBottom: 6,
                    }}
                  >
                    <strong style={{ color: "#ffccc7" }}>
                      [验证码 / 渠道介入 #{item.id}] {item.title}
                    </strong>
                    {item.channel ? (
                      <span className="overview-dark-badge alert">
                        {channelShortLabel(item.channel)}
                      </span>
                    ) : null}
                  </div>
                  {item.detail ? (
                    <div style={{ fontSize: 12, color: "#ffd8bf", marginBottom: 8 }}>
                      {item.detail}
                    </div>
                  ) : null}
                  <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                    <input
                      style={{
                        flex: 1,
                        minWidth: 200,
                        background: "#120709",
                        borderColor: "#820014",
                        color: "#fff",
                      }}
                      placeholder="处理备注（选填，例如：已完成验证 / 切换渠道）"
                      value={resolutionNotes[item.id] || ""}
                      onChange={(e) =>
                        setResolutionNotes((prev) => ({ ...prev, [item.id]: e.target.value }))
                      }
                    />
                    <button
                      type="button"
                      className="auto-mode-fs-btn primary"
                      disabled={busy}
                      onClick={() => handleResolve(item.id, "resume")}
                    >
                      一键恢复运行
                    </button>
                    <button
                      type="button"
                      className="auto-mode-fs-btn"
                      disabled={busy}
                      onClick={() => handleResolve(item.id, "skip_channel")}
                    >
                      跳过该渠道继续
                    </button>
                    <button
                      type="button"
                      className="auto-mode-fs-btn danger"
                      disabled={busy}
                      onClick={() => handleResolve(item.id, "pause")}
                    >
                      转入暂停
                    </button>
                  </div>
                </div>
              ))}

              {peerItems.length > 0 ? (
                <div className="auto-mode-fs-alert-card">
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      flexWrap: "wrap",
                      gap: 8,
                      marginBottom: 8,
                    }}
                  >
                    <strong style={{ color: "#ffccc7" }}>
                      [AI 拿不准的疑似同行] 共 {peerItems.length} 家企业需人工拍板确认身份
                    </strong>
                    <button
                      type="button"
                      className="auto-mode-fs-btn"
                      onClick={() => {
                        onClose();
                        navigate("/leads?tab=peer");
                      }}
                    >
                      前往疑似同行复核台查看证据 →
                    </button>
                  </div>
                  {peerItems.slice(0, 3).map((peer) => (
                    <div
                      key={peer.lead_id}
                      style={{
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
                        flexWrap: "wrap",
                        gap: 8,
                        padding: "8px 10px",
                        borderRadius: 4,
                        background: "rgba(0, 0, 0, 0.36)",
                        border: "1px solid rgba(255, 77, 79, 0.35)",
                        marginBottom: 6,
                      }}
                    >
                      <div style={{ minWidth: 0 }}>
                        <strong style={{ color: "#ffffff" }}>{peer.company_name}</strong>
                        <span style={{ color: "#ffb8b8", fontSize: 12, marginLeft: 8 }}>
                          {peer.website}
                        </span>
                        {peer.role_reason ? (
                          <div style={{ fontSize: 12, color: "#ffd8bf", marginTop: 2 }}>
                            原因：{peer.role_reason}
                          </div>
                        ) : null}
                      </div>
                      <div className="btn-row">
                        <button
                          type="button"
                          className="auto-mode-fs-btn primary"
                          disabled={busy}
                          onClick={() => handlePeerDecision(peer.lead_id, "buyer")}
                        >
                          拍板为买家（保留）
                        </button>
                        <button
                          type="button"
                          className="auto-mode-fs-btn danger"
                          disabled={busy}
                          onClick={() => handlePeerDecision(peer.lead_id, "peer")}
                        >
                          确认为同行（排除）
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              ) : null}
            </div>
          ) : null}
        </div>

        <footer className="auto-mode-fs-logdock">
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              marginBottom: 6,
              fontSize: 12,
              color: "#8b96a8",
            }}
          >
            <span>实时滚动工作日志（共 {logs.length} 条 · 每 3.5 秒自动同步）</span>
            <div style={{ display: "flex", gap: 12, alignItems: "center" }}>
              <button
                type="button"
                className="ecs-op-link"
                style={{ color: "#69b1ff" }}
                onClick={() => refreshStatusAndLogs(true)}
              >
                立即刷新日志
              </button>
              <button
                type="button"
                className="ecs-op-link"
                style={{ color: "#69b1ff" }}
                onClick={() => {
                  onClose();
                  navigate("/review");
                }}
              >
                前往开发信审核拍板 →
              </button>
            </div>
          </div>
          <div className="rolling-log-box">
            {logs.length === 0 ? (
              <div style={{ color: "#7f8c9f" }}>
                暂无运行日志。点击右上角「启动 {AI_AUTO_MODE_LABEL}」后，数字员工的工作轨迹将在此实时滚动输出。
              </div>
            ) : (
              logs.map((log) => (
                <div className="rolling-log-line" key={log.id}>
                  <span className="rolling-log-time">
                    {(log.created_at || "").replace("T", " ").slice(11, 19) || "--:--:--"}
                  </span>
                  <span className={`rolling-log-lvl ${log.level}`}>
                    [{String(log.level || "info").toUpperCase()}]
                  </span>
                  <span style={{ flex: 1, wordBreak: "break-word" }}>{log.message}</span>
                </div>
              ))
            )}
            <div ref={logEndRef} />
          </div>
        </footer>
      </div>
    );
  }

  // ========== 右侧控制台抽屉视图（参数配置与日报推送） ==========
  return (
    <div className="console-drawer-mask" onClick={onClose}>
      <aside
        className="console-drawer"
        role="dialog"
        aria-modal="true"
        aria-label={`${AI_AUTO_MODE_LABEL}控制面板`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="console-drawer-header">
          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <Icon name="robot" />
            <h3>{AI_AUTO_MODE_LABEL}</h3>
            <span className={`tag ${isAlert ? "conflict" : isRunning ? "ok" : ""}`} style={{ margin: 0 }}>
              {isAlert
                ? `需人工介入 (${totalAlertCount})`
                : STATUS_LABEL[status?.status || "idle"] || status?.status}
            </span>
          </div>
          <div className="btn-row">
            <button
              type="button"
              className="navy"
              onClick={() => onFullscreenChange?.(true)}
              style={{ gap: 6 }}
            >
              <Icon name="fullscreen" />
              <span>纯黑全屏视图</span>
            </button>
            <button type="button" onClick={onClose}>
              关闭
            </button>
          </div>
        </div>

        <div className="console-drawer-body">
          {error ? <div className="error">{error}</div> : null}
          {message ? <div className="success">{message}</div> : null}

          <div
            className={`robot-hero ${
              isAlert ? "is-alert" : isRunning ? "is-running" : ""
            }`}
          >
            <div className="robot-avatar-wrap">
              {isRunning || isAlert ? <span className="robot-radar-ring" /> : null}
              <Icon name="robot" />
            </div>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontWeight: 600, fontSize: 14, marginBottom: 4 }}>
                {isAlert
                  ? `红色警示：当前有 ${totalAlertCount} 项（验证码或疑似同行）需人工介入`
                  : status?.current_task || "待机中：可一键自动跑通多源找客、官网清洗、去重背调与开发信草稿"}
              </div>
              <div className="muted" style={{ fontSize: 12 }}>
                安全门禁：<strong>auto_send = false · requires_human_gate = true</strong>（严守零自动发信，所有外发动作必须由人工拍板确认）
              </div>
            </div>
          </div>

          {isAlert ? (
            <div className="conflict-box danger-box" style={{ marginBottom: 14 }}>
              <strong style={{ color: "var(--danger)", display: "block", marginBottom: 8 }}>
                需要人工介入（点击下方按钮处理验证码或疑似同行）
              </strong>
              {pendingInterventions.map((item) => (
                <div
                  key={item.id}
                  style={{
                    background: "#fff",
                    border: "1px solid #ffa39e",
                    borderRadius: 4,
                    padding: "10px 12px",
                    marginBottom: 8,
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                    <strong>
                      #{item.id} {item.title}
                    </strong>
                    {item.channel ? (
                      <span className="tag warn" style={{ margin: 0 }}>
                        {channelShortLabel(item.channel)}
                      </span>
                    ) : null}
                  </div>
                  {item.detail ? (
                    <p className="muted" style={{ margin: "6px 0" }}>
                      {item.detail}
                    </p>
                  ) : null}
                  <input
                    style={{ width: "100%", margin: "6px 0 8px" }}
                    placeholder="处理备注（选填，例如：已在浏览器完成验证 / 切换渠道）"
                    value={resolutionNotes[item.id] || ""}
                    onChange={(e) =>
                      setResolutionNotes((prev) => ({ ...prev, [item.id]: e.target.value }))
                    }
                  />
                  <div className="btn-row">
                    <button
                      type="button"
                      className="primary"
                      disabled={busy}
                      onClick={() => handleResolve(item.id, "resume")}
                    >
                      一键恢复运行
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => handleResolve(item.id, "skip_channel")}
                    >
                      跳过该数据源继续
                    </button>
                    <button
                      type="button"
                      className="danger"
                      disabled={busy}
                      onClick={() => handleResolve(item.id, "pause")}
                    >
                      转入暂停
                    </button>
                  </div>
                </div>
              ))}

              {peerItems.length > 0 ? (
                <div
                  style={{
                    background: "#fff",
                    border: "1px solid #ffa39e",
                    borderRadius: 4,
                    padding: "10px 12px",
                  }}
                >
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      marginBottom: 6,
                    }}
                  >
                    <strong>AI 拿不准的疑似同行（{peerItems.length} 家待人工拍板）</strong>
                    <button
                      type="button"
                      className="ecs-op-link"
                      onClick={() => {
                        onClose();
                        navigate("/leads?tab=peer");
                      }}
                    >
                      查看全部证据 →
                    </button>
                  </div>
                  {peerItems.slice(0, 3).map((peer) => (
                    <div
                      key={peer.lead_id}
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        gap: 8,
                        padding: "6px 0",
                        borderTop: "1px dashed var(--line)",
                      }}
                    >
                      <div style={{ fontSize: 12 }}>
                        <strong>{peer.company_name}</strong>{" "}
                        <span className="muted">{peer.website}</span>
                      </div>
                      <div className="btn-row">
                        <button
                          type="button"
                          className="primary"
                          disabled={busy}
                          onClick={() => handlePeerDecision(peer.lead_id, "buyer")}
                        >
                          保留为买家
                        </button>
                        <button
                          type="button"
                          className="danger"
                          disabled={busy}
                          onClick={() => handlePeerDecision(peer.lead_id, "peer")}
                        >
                          排除同行
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              ) : null}
            </div>
          ) : null}

          <div className="pool-tabs" role="tablist">
            <button
              type="button"
              className={`pool-tab ${tab === "control" ? "active" : ""}`}
              onClick={() => setTab("control")}
            >
              运行控制与实时日志
            </button>
            <button
              type="button"
              className={`pool-tab ${tab === "report" ? "active" : ""}`}
              onClick={() => {
                setTab("report");
                loadDailyReport().catch(() => undefined);
              }}
            >
              每日工作报告与推送
            </button>
          </div>

          {tab === "control" ? (
            <>
              <div className="card">
                <h3>自动运行任务参数</h3>
                <div className="grid-2">
                  <label className="field">
                    <span>关联客户画像</span>
                    <select
                      value={selectedProfileId ?? ""}
                      onChange={(e) => handleSelectProfile(e.target.value)}
                    >
                      <option value="">默认使用当前或自动画像</option>
                      {profiles.map((p) => (
                        <option key={p.id} value={p.id}>
                          {profileTitle(p)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="field">
                    <span>目标国家（多选）</span>
                    <MultiSelectDropdown
                      options={countryOptions}
                      selected={selectedCountries}
                      onChange={setSelectedCountries}
                      placeholder="不限国家 / 选择目标国家"
                      selectAllLabel="全选"
                    />
                  </label>
                  <label className="field">
                    <span>数据源（多选）</span>
                    <MultiSelectDropdown
                      options={channelOptions}
                      selected={selectedChannels}
                      onChange={setSelectedChannels}
                      placeholder="选择自动搜索数据源"
                      selectAllLabel="全选可用"
                    />
                  </label>
                  <label className="field">
                    <span>补充英文搜索词（选填，逗号分隔）</span>
                    <input
                      value={keywords}
                      onChange={(e) => setKeywords(e.target.value)}
                      placeholder="留空则读取所选客户画像的关键词"
                    />
                  </label>
                </div>
                <label className="check-line">
                  <input
                    type="checkbox"
                    checked={executeNow}
                    onChange={(e) => setExecuteNow(e.target.checked)}
                  />
                  启动时立即执行一轮自动找客、清洗、背调与开发信草稿生成（外发需人工拍板）
                </label>
                <div className="btn-row" style={{ marginTop: 12 }}>
                  <button
                    type="button"
                    className="primary"
                    disabled={busy}
                    onClick={handleStart}
                  >
                    {busy
                      ? "执行中…"
                      : isRunning
                        ? "更新配置并再跑一轮"
                        : `启动 ${AI_AUTO_MODE_LABEL}`}
                  </button>
                  <button
                    type="button"
                    className="navy"
                    onClick={() => onFullscreenChange?.(true)}
                  >
                    进入纯黑全屏视图
                  </button>
                  {status?.status === "running" || status?.status === "needs_human" ? (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => handleStop("paused")}
                    >
                      暂停运行
                    </button>
                  ) : null}
                  {status?.status !== "idle" ? (
                    <button
                      type="button"
                      className="danger"
                      disabled={busy}
                      onClick={() => handleStop("idle")}
                    >
                      停止并回待机
                    </button>
                  ) : null}
                </div>
              </div>

              <div className="card">
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    marginBottom: 8,
                  }}
                >
                  <h3 style={{ margin: 0 }}>实时滚动工作日志</h3>
                  <button
                    type="button"
                    className="ecs-op-link"
                    onClick={() => refreshStatusAndLogs(true)}
                  >
                    刷新日志
                  </button>
                </div>
                <div className="rolling-log-box">
                  {logs.length === 0 ? (
                    <div style={{ color: "#7f8c9f" }}>
                      暂无运行日志。点击上方「启动 {AI_AUTO_MODE_LABEL}」后将在此实时滚动展示进度。
                    </div>
                  ) : (
                    logs.map((log) => (
                      <div className="rolling-log-line" key={log.id}>
                        <span className="rolling-log-time">
                          {(log.created_at || "").replace("T", " ").slice(11, 19) || "--:--:--"}
                        </span>
                        <span className={`rolling-log-lvl ${log.level}`}>
                          [{String(log.level || "info").toUpperCase()}]
                        </span>
                        <span style={{ flex: 1, wordBreak: "break-word" }}>{log.message}</span>
                      </div>
                    ))
                  )}
                  <div ref={logEndRef} />
                </div>
              </div>
            </>
          ) : (
            <>
              <div className="card">
                <div
                  style={{
                    display: "flex",
                    flexWrap: "wrap",
                    justifyContent: "space-between",
                    alignItems: "center",
                    gap: 8,
                    marginBottom: 12,
                  }}
                >
                  <h3 style={{ margin: 0 }}>每日工作报告预览</h3>
                  <div className="btn-row">
                    <input
                      type="date"
                      value={reportDate}
                      onChange={(e) => {
                        setReportDate(e.target.value);
                        loadDailyReport(e.target.value).catch(() => undefined);
                      }}
                    />
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => loadDailyReport(reportDate)}
                    >
                      刷新报告
                    </button>
                  </div>
                </div>

                {report ? (
                  <>
                    <div className="stat-grid" style={{ gridTemplateColumns: "repeat(3, 1fr)" }}>
                      <div className="stat-card">
                        <span>执行找客批次</span>
                        <strong>{report.batches_count}</strong>
                      </div>
                      <div className="stat-card">
                        <span>新增买家线索</span>
                        <strong>{report.new_leads_count}</strong>
                      </div>
                      <div className="stat-card">
                        <span>合并补全老客户</span>
                        <strong>{report.enriched_customers_count}</strong>
                      </div>
                      <div className="stat-card">
                        <span>多源交叉验证</span>
                        <strong>{report.multi_source_verified_count}</strong>
                      </div>
                      <div className="stat-card">
                        <span>黑名单自动跳过</span>
                        <strong>{report.suppressed_skipped_count}</strong>
                      </div>
                      <div className="stat-card">
                        <span>待人工拍板开发信</span>
                        <strong>{report.pending_review_drafts_count}</strong>
                      </div>
                    </div>
                    <div
                      style={{
                        background: "#f7f8fa",
                        border: "1px solid var(--line)",
                        borderRadius: 4,
                        padding: "10px 12px",
                        lineHeight: 1.6,
                        marginBottom: 8,
                      }}
                    >
                      {report.summary_text}
                    </div>
                    <button
                      type="button"
                      onClick={() => {
                        navigator.clipboard
                          .writeText(report.summary_text)
                          .then(() => setMessage("日报摘要已复制到剪贴板。"))
                          .catch(() => undefined);
                      }}
                    >
                      复制日报摘要
                    </button>
                  </>
                ) : (
                  <p className="muted">正在加载日报数据…</p>
                )}
              </div>

              <div className="card">
                <h3>日报定时推送配置（Webhook / 邮件）</h3>
                <p className="muted">
                  仅推送每日工作统计摘要，绝不对外发送开发信（auto_send = false）。Webhook 强制校验 HTTPS 443 公网地址并脱敏保存。
                </p>
                <label className="check-line" style={{ marginBottom: 12 }}>
                  <input
                    type="checkbox"
                    checked={reportCfg.enabled}
                    onChange={(e) =>
                      setReportCfg({ ...reportCfg, enabled: e.target.checked })
                    }
                  />
                  开启每日工作报告定时汇总推送
                </label>
                <div className="grid-2">
                  <label className="field">
                    <span>每日推送时间（HH:MM）</span>
                    <input
                      value={reportCfg.push_time}
                      onChange={(e) =>
                        setReportCfg({ ...reportCfg, push_time: e.target.value })
                      }
                      placeholder="18:00"
                    />
                  </label>
                  <label className="field">
                    <span>接收报告邮箱（选填）</span>
                    <input
                      type="email"
                      value={reportCfg.recipient_email}
                      onChange={(e) =>
                        setReportCfg({ ...reportCfg, recipient_email: e.target.value })
                      }
                      placeholder="boss@company.com"
                    />
                  </label>
                  <label className="field">
                    <span>群消息 Webhook 类型</span>
                    <select
                      value={reportCfg.webhook_type}
                      onChange={(e) =>
                        setReportCfg({ ...reportCfg, webhook_type: e.target.value })
                      }
                    >
                      <option value="">不启用 Webhook</option>
                      <option value="feishu">飞书群 Webhook</option>
                      <option value="wecom">企业微信群 Webhook</option>
                      <option value="dingtalk">钉钉群 Webhook</option>
                      <option value="slack">Slack Webhook</option>
                      <option value="generic">通用 HTTPS JSON Webhook</option>
                    </select>
                  </label>
                  <label className="field">
                    <span>
                      Webhook URL（仅限 https:// 标准 443 端口）
                      {reportCfg.webhook_configured
                        ? ` · 已配置 ${reportCfg.webhook_url_masked}`
                        : ""}
                    </span>
                    <input
                      type="password"
                      value={webhookInput}
                      onChange={(e) => setWebhookInput(e.target.value)}
                      placeholder={
                        reportCfg.webhook_configured
                          ? "留空保持原配置不变，输入新地址可覆盖"
                          : "https://open.feishu.cn/open-apis/bot/v2/hook/..."
                      }
                    />
                  </label>
                </div>
                <div className="btn-row" style={{ marginTop: 12 }}>
                  <button
                    type="button"
                    className="primary"
                    disabled={busy}
                    onClick={() => saveReportConfig(false)}
                  >
                    保存推送配置
                  </button>
                  {reportCfg.webhook_configured ? (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => saveReportConfig(true)}
                    >
                      清除已保存 Webhook
                    </button>
                  ) : null}
                </div>
              </div>
            </>
          )}
        </div>
      </aside>
    </div>
  );
}
