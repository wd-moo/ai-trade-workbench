import { useEffect, useMemo, useState } from "react";
import { useOutletContext, useSearchParams } from "react-router-dom";
import { api } from "../api";
import Icon from "../components/Icons";
import ProfileContextBar from "../components/ProfileContextBar";
import { safeHttpUrl } from "../safeUrl";
import type {
  OutreachTemplate,
  OutreachTemplateVariable,
  Profile,
  ReviewItem,
  SenderEmailConfig,
} from "../types";

type Ctx = {
  profiles?: Profile[];
  currentProfileId?: number | null;
  profileEpoch?: number;
  refreshDash?: () => Promise<void>;
};

function decodeHtml(value?: string | null) {
  if (!value) return "";
  return value
    .replace(/&amp;/g, "&")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'");
}

function deliverabilityText(tier?: string | null): string {
  if (tier === "A_likely") return "较可能可达";
  if (tier === "C_risky") return "风险";
  if (tier === "invalid") return "无效";
  return "存疑";
}

function statusLabel(status?: string | null): { text: string; cls: string } {
  if (status === "approved") return { text: "已人工通过", cls: "tag ok" };
  if (status === "rejected") return { text: "已驳回", cls: "tag conflict" };
  return { text: "待人工审核", cls: "tag warn" };
}

function decisionBadge(decision?: string | null): { text: string; cls: string } {
  if (decision === "pass") return { text: "初审通过", cls: "tag ok" };
  if (decision === "block") return { text: "红线拦截", cls: "tag conflict" };
  if (decision === "flag") return { text: "需留意", cls: "tag warn" };
  return { text: "待初审", cls: "tag" };
}

export default function ReviewPage() {
  const ctx = useOutletContext<Ctx>() || {};
  const [searchParams] = useSearchParams();

  const [items, setItems] = useState<ReviewItem[]>([]);
  const [reviewLabel, setReviewLabel] = useState("规则初审");
  const [signatureHint, setSignatureHint] = useState("");

  // 列表筛选
  const [statusFilter, setStatusFilter] = useState<string>(
    () => searchParams.get("status") || "",
  );
  const [tierFilter, setTierFilter] = useState<string>("");
  const [keywordQuery, setKeywordQuery] = useState<string>("");

  // 右侧抽屉 1：开发信草稿审阅与编辑
  const [reviewDrawerOpen, setReviewDrawerOpen] = useState(false);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [subject, setSubject] = useState("");
  const [bodyEn, setBodyEn] = useState("");
  const [bodyZh, setBodyZh] = useState("");
  const [confirmReason, setConfirmReason] = useState("");

  // 右侧抽屉 2：发件邮箱配置（SMTP 密码单向提交，永不回显明文）
  const [senderDrawerOpen, setSenderDrawerOpen] = useState(false);
  const [senderCfg, setSenderCfg] = useState<SenderEmailConfig | null>(null);
  const [senderName, setSenderName] = useState("");
  const [senderEmail, setSenderEmail] = useState("");
  const [smtpHost, setSmtpHost] = useState("");
  const [smtpPort, setSmtpPort] = useState("587");
  const [smtpSecurity, setSmtpSecurity] = useState<"tls" | "ssl" | "none">("tls");
  const [smtpUsername, setSmtpUsername] = useState("");
  const [smtpPasswordInput, setSmtpPasswordInput] = useState("");
  const [senderNotice, setSenderNotice] = useState("");

  // 右侧抽屉 3：内置 / 自定义 / 默认开发信模板管理 & 按模板生成草稿
  const [tplDrawerOpen, setTplDrawerOpen] = useState(false);
  const [templates, setTemplates] = useState<OutreachTemplate[]>([]);
  const [tplVariables, setTplVariables] = useState<OutreachTemplateVariable[]>([]);
  const [selectedGenerateTplId, setSelectedGenerateTplId] = useState<string>("");
  const [editingTplId, setEditingTplId] = useState<number | null>(null);
  const [tplName, setTplName] = useState("");
  const [tplSubject, setTplSubject] = useState("");
  const [tplBodyEn, setTplBodyEn] = useState("");
  const [tplBodyZh, setTplBodyZh] = useState("");
  const [tplIsDefault, setTplIsDefault] = useState(false);
  const [tplNotice, setTplNotice] = useState("");

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  async function loadQueue() {
    const data = await api.reviewQueue();
    setItems(data.items);
    setReviewLabel(data.review_label || data.items[0]?.review_label || "规则初审");
    setSignatureHint(data.signature_hint || "");
    return data.items;
  }

  async function loadSenderConfig() {
    const cfg = await api.getSenderEmail();
    setSenderCfg(cfg);
    setSenderName(cfg.display_name || "");
    setSenderEmail(cfg.email || "");
    setSmtpHost(cfg.smtp_host || "");
    setSmtpPort(String(cfg.smtp_port || 587));
    setSmtpSecurity(cfg.smtp_ssl ? "ssl" : cfg.smtp_tls ? "tls" : "none");
    setSmtpUsername(cfg.smtp_username || "");
    // 铁律：永远清空密码输入框，绝不回显任何密码字符
    setSmtpPasswordInput("");
  }

  async function loadTemplates() {
    const res = await api.listOutreachTemplates();
    setTemplates(res.items || []);
    setTplVariables(res.variables || []);
    const defTpl = (res.items || []).find((t) => t.is_default) || res.items?.[0];
    if (defTpl && !selectedGenerateTplId) {
      setSelectedGenerateTplId(String(defTpl.id));
    }
  }

  useEffect(() => {
    loadQueue().catch((err: Error) => setError(err.message));
    loadSenderConfig().catch(() => undefined);
    loadTemplates().catch(() => undefined);
  }, [ctx.currentProfileId, ctx.profileEpoch]);

  useEffect(() => {
    const st = searchParams.get("status");
    if (st !== null) setStatusFilter(st);
  }, [searchParams]);

  const filteredItems = useMemo(() => {
    const q = keywordQuery.trim().toLowerCase();
    return items.filter((item) => {
      if (statusFilter) {
        if (statusFilter === "needs_review") {
          if (item.status && item.status !== "needs_review" && item.status !== "draft") {
            return false;
          }
        } else if (item.status !== statusFilter) {
          return false;
        }
      }
      if (tierFilter && (item.tier || "").toUpperCase() !== tierFilter.toUpperCase()) {
        return false;
      }
      if (q) {
        const blob = [
          item.company_name,
          item.website,
          item.country,
          item.email,
          item.subject,
          item.progress_label,
        ]
          .filter(Boolean)
          .join(" ")
          .toLowerCase();
        if (!blob.includes(q)) return false;
      }
      return true;
    });
  }, [items, statusFilter, tierFilter, keywordQuery]);

  const active = useMemo(
    () => items.find((item) => item.draft_id === activeId) || null,
    [items, activeId],
  );

  function openReviewDrawer(item: ReviewItem, keepNotice = false) {
    setActiveId(item.draft_id);
    setSubject(item.subject || "");
    setBodyEn(item.body_en || "");
    setBodyZh(item.body_zh || "");
    setConfirmReason("");
    if (!keepNotice) {
      setError("");
      setMessage("");
    }
    setReviewDrawerOpen(true);
  }

  async function actOnDraft(kind: "save" | "approve" | "reject") {
    if (!active) return;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      if (kind === "save") {
        const saved = await api.saveDraft(active.draft_id, {
          subject,
          body_en: bodyEn,
          body_zh: bodyZh,
        });
        if (saved.review_result?.decision === "block") {
          setError("改稿后触发红线拦截。请先改稿清除红线，或填写二次确认原因后再人工批准。");
        } else {
          setMessage("草稿微调已保存（零自动发信）。");
        }
      } else if (kind === "approve") {
        const blocked = active.review_result?.decision === "block";
        if (blocked) {
          const reason = confirmReason.trim();
          if (!reason) {
            setError("该草稿初审为拦截状态。请先改稿清除红线，或填写二次确认原因后再批准。");
            setBusy(false);
            return;
          }
          const ok = window.confirm(
            `该草稿仍含红线提示。二次确认原因：${reason}\n人工批准后系统仍不会自动发信，是否继续？`,
          );
          if (!ok) {
            setBusy(false);
            return;
          }
          await api.approveDraft(active.draft_id, {
            subject,
            body_en: bodyEn,
            body_zh: bodyZh,
            confirm_blocked: true,
            confirm_reason: reason,
          });
        } else {
          await api.approveDraft(active.draft_id, {
            subject,
            body_en: bodyEn,
            body_zh: bodyZh,
          });
        }
        setMessage("已人工批准通过。系统绝不自动发送邮件，可导出 CSV 由业务员外发。");
      } else {
        await api.rejectDraft(active.draft_id);
        setMessage("已驳回该开发信草稿。");
      }

      const refreshedList = await loadQueue();
      const refreshed = refreshedList.find((x) => x.draft_id === active.draft_id);
      if (refreshed) openReviewDrawer(refreshed, true);
      await ctx.refreshDash?.();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "操作失败";
      try {
        const refreshedList = await loadQueue();
        const refreshed = refreshedList.find((x) => x.draft_id === active.draft_id);
        if (refreshed) {
          openReviewDrawer(refreshed, true);
          if (refreshed.review_result?.decision === "block") {
            setError("改稿后触发红线拦截。请先改稿清除红线，或填写二次确认原因后再通过。");
            setMessage("");
            return;
          }
        }
      } catch {
        /* ignore */
      }
      setError(msg);
    } finally {
      setBusy(false);
    }
  }

  // ---------- 发件邮箱配置保存（SMTP 密码单向提交、永不回显） ----------
  async function handleSaveSenderEmail() {
    setBusy(true);
    setError("");
    setSenderNotice("");
    try {
      const payload: Record<string, unknown> = {
        display_name: senderName.trim(),
        email: senderEmail.trim(),
        smtp_host: smtpHost.trim(),
        smtp_port: Number(smtpPort) || 587,
        smtp_tls: smtpSecurity === "tls",
        smtp_ssl: smtpSecurity === "ssl",
        smtp_username: smtpUsername.trim() || senderEmail.trim(),
        auto_send: false,
        requires_human_gate: true,
      };
      if (smtpPasswordInput.trim()) {
        payload.smtp_password = smtpPasswordInput.trim();
      }
      const saved = await api.saveSenderEmail(payload);
      setSenderCfg(saved);
      setSmtpPasswordInput(""); // 单向提交后立即抹除内存输入
      setSenderNotice("发件邮箱配置已加密落盘（密码已脱敏隐藏，系统严格保持零自动发信）。");
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存发件邮箱配置失败");
    } finally {
      setBusy(false);
    }
  }

  // ---------- 开发信模板 CRUD、设默认与按模板生成草稿 ----------
  function startNewTemplate() {
    setEditingTplId(null);
    setTplName("");
    setTplSubject("{{product}} inquiry for {{company_name}}");
    setTplBodyEn(
      "Hello {{company_name}} team,\n\nWe noticed {{hook}} and wanted to introduce our {{product}} lineup ({{selling_point}}).\nWould you be open to a quick catalog review?\n\nBest regards,\n{{signature}}",
    );
    setTplBodyZh("");
    setTplIsDefault(false);
    setTplNotice("");
  }

  function startEditOutreachTemplate(tpl: OutreachTemplate) {
    setEditingTplId(tpl.id);
    setTplName(tpl.name);
    setTplSubject(tpl.subject_template);
    setTplBodyEn(tpl.body_en_template);
    setTplBodyZh(tpl.body_zh_template || "");
    setTplIsDefault(tpl.is_default);
    setTplNotice("");
  }

  async function handleSaveOutreachTemplate() {
    if (!tplName.trim() || !tplSubject.trim() || !tplBodyEn.trim()) {
      setError("请填写模板名称、英文邮件主题模板与英文正文模板");
      return;
    }
    setBusy(true);
    setError("");
    setTplNotice("");
    try {
      const payload = {
        name: tplName.trim(),
        subject_template: tplSubject.trim(),
        body_en_template: tplBodyEn.trim(),
        body_zh_template: tplBodyZh.trim(),
        is_default: tplIsDefault,
      };
      const saved = editingTplId
        ? await api.updateOutreachTemplate(editingTplId, payload)
        : await api.createOutreachTemplate(payload);
      await loadTemplates();
      setEditingTplId(saved.id);
      setSelectedGenerateTplId(String(saved.id));
      setTplNotice(
        editingTplId ? `已更新模板「${saved.name}」。` : `已新建自定义模板「${saved.name}」。`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存开发信模板失败");
    } finally {
      setBusy(false);
    }
  }

  async function handleSetDefaultTemplate(id: number) {
    setBusy(true);
    setError("");
    setTplNotice("");
    try {
      const updated = await api.setDefaultOutreachTemplate(id);
      await loadTemplates();
      setSelectedGenerateTplId(String(updated.id));
      setTplNotice(`已将「${updated.name}」设为默认开发信模板。`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "设置默认模板失败");
    } finally {
      setBusy(false);
    }
  }

  async function handleDeleteTemplate(tpl: OutreachTemplate) {
    if (tpl.is_builtin) return;
    if (!window.confirm(`确认删除自定义模板「${tpl.name}」？`)) return;
    setBusy(true);
    setError("");
    setTplNotice("");
    try {
      await api.deleteOutreachTemplate(tpl.id);
      if (editingTplId === tpl.id) startNewTemplate();
      await loadTemplates();
      setTplNotice(`已删除模板「${tpl.name}」。`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除模板失败");
    } finally {
      setBusy(false);
    }
  }

  async function handleGenerateFromTemplate(templateId?: number) {
    setBusy(true);
    setError("");
    setMessage("");
    setTplNotice("");
    try {
      const effTplId =
        templateId ?? (selectedGenerateTplId ? Number(selectedGenerateTplId) : undefined);
      const res = await api.generateOutreachDrafts({
        profile_id: ctx.currentProfileId ?? undefined,
        template_id: effTplId,
      });
      await loadQueue();
      await ctx.refreshDash?.();
      const noticeText = `已按模板生成 ${res.generated} 封待人工审核草稿（严格零自动发信）。`;
      setTplNotice(noticeText);
      setMessage(noticeText);
    } catch (err) {
      setError(err instanceof Error ? err.message : "按模板生成草稿失败");
    } finally {
      setBusy(false);
    }
  }

  const pendingCount = useMemo(
    () => items.filter((i) => !i.status || i.status === "needs_review" || i.status === "draft").length,
    [items],
  );
  const approvedCount = useMemo(
    () => items.filter((i) => i.status === "approved").length,
    [items],
  );

  return (
    <div>
      <div className="page-head">
        <div>
          <h2>开发信</h2>
          <p>
            每条草稿均经独立{reviewLabel}并强制停在人工审核门禁（requires_human_gate = true）。点击任意行在右侧抽屉审阅，系统全程零自动发信。
          </p>
        </div>
        <div className="btn-row">
          <button
            type="button"
            onClick={() => {
              setSenderNotice("");
              loadSenderConfig().catch(() => undefined);
              setSenderDrawerOpen(true);
            }}
          >
            <Icon name="settings" />
            <span style={{ marginLeft: 4 }}>
              发件邮箱配置{senderCfg?.configured ? " (已配)" : ""}
            </span>
          </button>
          <button
            type="button"
            onClick={() => {
              if (!editingTplId && !tplName) startNewTemplate();
              setTplDrawerOpen(true);
            }}
          >
            开发信模板管理 ({templates.length})
          </button>
          <button
            type="button"
            className="primary"
            onClick={() =>
              api.exportReviewCsv().catch((err: Error) => setError(err.message))
            }
          >
            导出已审草稿 CSV
          </button>
        </div>
      </div>

      {error ? <div className="error">{error}</div> : null}
      {message ? <div className="success">{message}</div> : null}
      {signatureHint ? <div className="soft-warn compact">{signatureHint}</div> : null}

      <ProfileContextBar />

      {/* 筛选与按模板快捷生成栏 */}
      <div className="card">
        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            alignItems: "flex-end",
            justifyContent: "space-between",
            gap: 12,
          }}
        >
          <div className="btn-row" style={{ alignItems: "flex-end" }}>
            <label className="field" style={{ minWidth: 150 }}>
              <span>审核状态</span>
              <select
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
              >
                <option value="">全部草稿 ({items.length})</option>
                <option value="needs_review">待人工审核 ({pendingCount})</option>
                <option value="approved">已人工通过 ({approvedCount})</option>
                <option value="rejected">已驳回</option>
              </select>
            </label>

            <label className="field" style={{ minWidth: 130 }}>
              <span>买家分级</span>
              <select value={tierFilter} onChange={(e) => setTierFilter(e.target.value)}>
                <option value="">全部分级</option>
                <option value="A">A 级</option>
                <option value="B">B 级</option>
                <option value="C">C 级</option>
              </select>
            </label>

            <label className="field" style={{ minWidth: 210 }}>
              <span>关键词搜索</span>
              <input
                value={keywordQuery}
                onChange={(e) => setKeywordQuery(e.target.value)}
                placeholder="公司名 / 邮箱 / 主题 / 轮次"
              />
            </label>
          </div>

          <div className="btn-row" style={{ alignItems: "flex-end" }}>
            <label className="field" style={{ minWidth: 190 }}>
              <span>选用开发信模板生成草稿</span>
              <select
                value={selectedGenerateTplId}
                onChange={(e) => setSelectedGenerateTplId(e.target.value)}
              >
                {templates.map((t) => (
                  <option key={t.id} value={String(t.id)}>
                    {t.is_default ? "★ " : ""}
                    {t.name}
                    {t.is_builtin ? " (内置)" : " (自定义)"}
                  </option>
                ))}
              </select>
            </label>
            <button
              type="button"
              className="navy"
              disabled={busy || templates.length === 0}
              onClick={() => handleGenerateFromTemplate()}
            >
              {busy ? "生成中…" : "按所选模板生成草稿"}
            </button>
          </div>
        </div>
      </div>

      {/* 开发信主表格（含新增「开发进度」轮次列，点击行弹出右侧审阅抽屉） */}
      <div className="card" style={{ padding: 0, overflow: "hidden" }}>
        <div style={{ overflowX: "auto" }}>
          <table className="ecs-table">
            <thead>
              <tr>
                <th>买家公司 / 官网</th>
                <th>开发进度（轮次）</th>
                <th>英文邮件主题</th>
                <th>收件邮箱 / 可达分层</th>
                <th>分级 / 评分</th>
                <th>初审结论</th>
                <th>审核状态</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {filteredItems.length === 0 ? (
                <tr>
                  <td colSpan={8} className="muted" style={{ textAlign: "center", padding: 36 }}>
                    当前筛选条件下暂无开发信草稿。可在上方选择模板点击「按所选模板生成草稿」，或先前往「找客户 / 客户线索池」准备买家。
                  </td>
                </tr>
              ) : (
                filteredItems.map((item) => {
                  const roundNo = item.round ?? 1;
                  const totalRounds = item.total_rounds ?? 4;
                  const progText =
                    item.progress_label ||
                    (roundNo === 1 ? "第 1 轮 · 首封开发信" : `第 ${roundNo} 轮 · 跟进`);
                  const isReplied = progText.includes("已回复");
                  const isFirst = roundNo === 1 && !isReplied;
                  const st = statusLabel(item.status);
                  const dec = decisionBadge(item.review_result?.decision);
                  return (
                    <tr
                      key={item.draft_id}
                      className={item.draft_id === activeId && reviewDrawerOpen ? "active-row" : ""}
                      onClick={() => openReviewDrawer(item)}
                      style={{ cursor: "pointer" }}
                    >
                      <td style={{ minWidth: 190 }}>
                        <div style={{ fontWeight: 600 }}>{item.company_name}</div>
                        <div className="muted" style={{ fontSize: 12 }}>
                          {item.website || "—"}
                          {item.country ? ` · ${item.country}` : ""}
                        </div>
                      </td>

                      <td style={{ whiteSpace: "nowrap" }}>
                        <span
                          className={`progress-round-pill ${
                            isReplied ? "is-replied" : isFirst ? "is-first" : ""
                          }`}
                        >
                          {progText}
                        </span>
                        <div className="muted" style={{ fontSize: 11, marginTop: 2 }}>
                          轮次 {roundNo} / {totalRounds}
                        </div>
                      </td>

                      <td style={{ maxWidth: 260 }}>
                        <div
                          style={{
                            fontWeight: 500,
                            overflow: "hidden",
                            textOverflow: "ellipsis",
                            whiteSpace: "nowrap",
                          }}
                          title={item.subject || ""}
                        >
                          {item.subject || "（未填主题）"}
                        </div>
                      </td>

                      <td style={{ minWidth: 160 }}>
                        <div>{item.email || <span className="muted">无公开邮箱</span>}</div>
                        <div className="muted" style={{ fontSize: 11 }}>
                          {deliverabilityText(item.deliverability_tier)} · MX:{" "}
                          {item.mx_status || "unchecked"}
                        </div>
                      </td>

                      <td style={{ whiteSpace: "nowrap" }}>
                        <strong>{item.tier || "—"}</strong> · {item.score ?? "—"} 分
                      </td>

                      <td style={{ whiteSpace: "nowrap" }}>
                        <span className={dec.cls}>{dec.text}</span>
                      </td>

                      <td style={{ whiteSpace: "nowrap" }}>
                        <span className={st.cls}>{st.text}</span>
                      </td>

                      <td
                        style={{ whiteSpace: "nowrap" }}
                        onClick={(e) => e.stopPropagation()}
                      >
                        <button
                          type="button"
                          className="ecs-op-link"
                          style={{ fontWeight: 600 }}
                          onClick={() => openReviewDrawer(item)}
                        >
                          审阅 / 编辑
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

      {/* ==================== 右侧抽屉 1：审阅 / 编辑开发信草稿 ==================== */}
      {reviewDrawerOpen && active ? (
        <div className="console-drawer-mask" onClick={() => setReviewDrawerOpen(false)}>
          <aside
            className="console-drawer"
            role="dialog"
            aria-modal="true"
            aria-label="审阅编辑开发信草稿"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="console-drawer-header">
              <div>
                <h3>{active.company_name}</h3>
                <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>
                  {safeHttpUrl(active.website) ? (
                    <a href={safeHttpUrl(active.website)} target="_blank" rel="noreferrer">
                      {active.website}
                    </a>
                  ) : (
                    active.website || "无官网"
                  )}
                  {active.country ? ` · ${active.country}` : ""} ·{" "}
                  <strong>
                    {active.progress_label || "第 1 轮 · 首封开发信"}（{active.round ?? 1}/
                    {active.total_rounds ?? 4}）
                  </strong>
                </div>
              </div>
              <button type="button" onClick={() => setReviewDrawerOpen(false)}>
                关闭
              </button>
            </div>

            <div className="console-drawer-body">
              <div className="review-meta" style={{ marginTop: 0 }}>
                <div>
                  <span className="muted">买家业务摘要</span>
                  <p>{decodeHtml(active.summary) || "—"}</p>
                </div>
                <div>
                  <span className="muted">官网切入依据</span>
                  <p>{decodeHtml(active.match_reason || active.website_excerpt) || "—"}</p>
                </div>
                <div>
                  <span className="muted">收件邮箱分层（未经 SMTP 发信验证）</span>
                  <p>
                    {active.email || "无公开邮箱"} ·{" "}
                    {deliverabilityText(active.deliverability_tier)}
                  </p>
                  <p className="muted" style={{ fontSize: 11 }}>
                    {active.verify_reason || ""}
                  </p>
                </div>
                <div>
                  <span className="muted">买家分级与评分</span>
                  <p>
                    {active.tier || "—"} 级 · {active.score ?? "—"} 分
                  </p>
                </div>
              </div>

              <div
                className={`conflict-box ${
                  active.review_result?.decision === "block" ? "danger-box" : ""
                }`}
              >
                <strong>
                  {active.review_label || active.review_result?.review_label || reviewLabel}：
                  {active.review_result?.summary || "已就绪待人工核对"}
                </strong>
                <div style={{ marginTop: 4 }}>
                  {(active.review_result?.flags || []).map((flag) => (
                    <span className="tag conflict" key={flag.code}>
                      {flag.label}
                    </span>
                  ))}
                </div>
                <p className="muted" style={{ margin: "4px 0 0", fontSize: 12 }}>
                  人工门禁生效（requires_human_gate = true，auto_send = false）：批准仅标记草稿可导出，绝不自动发信。
                </p>
              </div>

              <label className="field">
                <span>英文邮件主题 (Subject)</span>
                <input value={subject} onChange={(e) => setSubject(e.target.value)} />
              </label>

              <label className="field" style={{ marginTop: 10 }}>
                <span>英文开发信正文 (Body EN)</span>
                <textarea
                  value={bodyEn}
                  onChange={(e) => setBodyEn(e.target.value)}
                  style={{ minHeight: 200 }}
                />
              </label>

              <label className="field" style={{ marginTop: 10 }}>
                <span>中文对照说明（内部审阅参考，不外发）</span>
                <textarea
                  value={bodyZh}
                  onChange={(e) => setBodyZh(e.target.value)}
                  style={{ minHeight: 72 }}
                />
              </label>

              {active.review_result?.decision === "block" && active.status !== "approved" ? (
                <label className="field" style={{ marginTop: 10 }}>
                  <span>红线拦截草稿二次确认原因（强行批准必填；推荐先改稿清除红线）</span>
                  <input
                    value={confirmReason}
                    onChange={(e) => setConfirmReason(e.target.value)}
                    placeholder="填写人工核实放行原因…"
                  />
                </label>
              ) : null}

              {active.follow_ups?.length ? (
                <div className="card" style={{ marginTop: 12, marginBottom: 0 }}>
                  <h3>后续跟进轮次排期预览（3 / 7 / 14 天）</h3>
                  {active.follow_ups.map((fu) => (
                    <div
                      key={fu.id}
                      style={{
                        padding: "6px 0",
                        borderBottom: "1px solid var(--line)",
                        fontSize: 12,
                      }}
                    >
                      <strong>第 {(fu.round || 0) + 1} 轮跟进</strong> · {fu.subject}
                    </div>
                  ))}
                </div>
              ) : null}
            </div>

            <div className="console-drawer-footer">
              <span className="muted" style={{ fontSize: 12 }}>
                状态：{statusLabel(active.status).text} · 零自动发信
              </span>
              <div className="btn-row">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => actOnDraft("save")}
                >
                  保存草稿
                </button>
                <button
                  type="button"
                  className="danger"
                  disabled={busy}
                  onClick={() => actOnDraft("reject")}
                >
                  驳回
                </button>
                <button
                  type="button"
                  className="primary"
                  disabled={busy}
                  onClick={() => actOnDraft("approve")}
                >
                  {active.review_result?.decision === "block"
                    ? "二次确认后批准"
                    : "人工批准通过"}
                </button>
              </div>
            </div>
          </aside>
        </div>
      ) : null}

      {/* ==================== 右侧抽屉 2：发件邮箱配置（单向密码提交 + 零自动发信） ==================== */}
      {senderDrawerOpen ? (
        <div className="console-drawer-mask" onClick={() => setSenderDrawerOpen(false)}>
          <aside
            className="console-drawer"
            role="dialog"
            aria-modal="true"
            aria-label="发件邮箱配置"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="console-drawer-header">
              <div>
                <h3>发件邮箱配置</h3>
                <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>
                  凭据仅保存在本机隔离配置中，SMTP 密码单向提交、永不回显明文
                </div>
              </div>
              <button type="button" onClick={() => setSenderDrawerOpen(false)}>
                关闭
              </button>
            </div>

            <div className="console-drawer-body">
              <div className="soft-warn compact">
                <strong>零自动发信安全声明（auto_send = false / requires_human_gate = true）：</strong>
                <p style={{ margin: "4px 0 0" }}>
                  保存发件邮箱与 SMTP 参数不会触发任何后台自动发信任务。所有开发信必须经业务员逐封人工审核确认。
                </p>
              </div>

              {senderNotice ? <div className="success">{senderNotice}</div> : null}

              <div className="card">
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    marginBottom: 12,
                  }}
                >
                  <h3 style={{ margin: 0 }}>发件人身份与服务器参数</h3>
                  <span className={`tag ${senderCfg?.configured ? "ok" : "warn"}`}>
                    {senderCfg?.configured ? "已完成配置" : "待补全配置"}
                  </span>
                </div>

                <div className="grid-2">
                  <label className="field">
                    <span>发件人显示名 (display_name)</span>
                    <input
                      value={senderName}
                      onChange={(e) => setSenderName(e.target.value)}
                      placeholder="例如：Alex Chen | Overseas Sales"
                    />
                  </label>

                  <label className="field">
                    <span>发件邮箱地址 (email)</span>
                    <input
                      type="email"
                      value={senderEmail}
                      onChange={(e) => setSenderEmail(e.target.value)}
                      placeholder="sales@your-company.com"
                    />
                  </label>

                  <label className="field">
                    <span>SMTP 服务器主机 (smtp_host)</span>
                    <input
                      value={smtpHost}
                      onChange={(e) => setSmtpHost(e.target.value)}
                      placeholder="例如：smtp.office365.com / smtp.exmail.qq.com"
                    />
                  </label>

                  <label className="field">
                    <span>SMTP 端口 (smtp_port)</span>
                    <input
                      type="number"
                      min="1"
                      max="65535"
                      value={smtpPort}
                      onChange={(e) => setSmtpPort(e.target.value)}
                      placeholder="587 或 465"
                    />
                  </label>

                  <label className="field">
                    <span>传输加密方式</span>
                    <select
                      value={smtpSecurity}
                      onChange={(e) =>
                        setSmtpSecurity(e.target.value as "tls" | "ssl" | "none")
                      }
                    >
                      <option value="tls">STARTTLS（推荐 · 常用端口 587）</option>
                      <option value="ssl">SSL / TLS（常用端口 465）</option>
                      <option value="none">无加密</option>
                    </select>
                  </label>

                  <label className="field">
                    <span>SMTP 登录账号（可选，默认同发件邮箱）</span>
                    <input
                      value={smtpUsername}
                      onChange={(e) => setSmtpUsername(e.target.value)}
                      placeholder={senderEmail || "默认同发件邮箱"}
                    />
                  </label>
                </div>

                <label className="field" style={{ marginTop: 12 }}>
                  <span>
                    SMTP 密码 / 客户端专用授权码（单向加密保存，永不回显明文）
                    {senderCfg?.smtp_password_configured ? (
                      <em
                        style={{
                          fontStyle: "normal",
                          color: "var(--ok)",
                          marginLeft: 8,
                          fontWeight: 500,
                        }}
                      >
                        已配置：{senderCfg.smtp_password_masked}
                      </em>
                    ) : null}
                  </span>
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={smtpPasswordInput}
                    onChange={(e) => setSmtpPasswordInput(e.target.value)}
                    placeholder={
                      senderCfg?.smtp_password_configured
                        ? "已保存授权码，留空则保持不变；输入新密码将覆盖更新"
                        : "输入邮箱 SMTP 密码或应用专用密码"
                    }
                  />
                </label>
              </div>
            </div>

            <div className="console-drawer-footer">
              <span className="muted" style={{ fontSize: 12 }}>
                保存后绝不出现在备份包或前端明文响应中
              </span>
              <div className="btn-row">
                <button type="button" onClick={() => setSenderDrawerOpen(false)}>
                  取消
                </button>
                <button
                  type="button"
                  className="primary"
                  disabled={busy}
                  onClick={handleSaveSenderEmail}
                >
                  {busy ? "保存中…" : "保存发件邮箱配置"}
                </button>
              </div>
            </div>
          </aside>
        </div>
      ) : null}

      {/* ==================== 右侧抽屉 3：开发信模板管理（内置/自定义/设默认/生成草稿） ==================== */}
      {tplDrawerOpen ? (
        <div className="console-drawer-mask" onClick={() => setTplDrawerOpen(false)}>
          <aside
            className="console-drawer wide"
            role="dialog"
            aria-modal="true"
            aria-label="开发信模板管理"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="console-drawer-header">
              <div>
                <h3>开发信模板管理（内置 / 自定义 / 默认）</h3>
                <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>
                  支持占位变量动态填充买家背调切入点与我方产品卖点；生成的草稿全部进入人工审核队列
                </div>
              </div>
              <div className="btn-row">
                <button type="button" onClick={startNewTemplate}>
                  + 新建自定义模板
                </button>
                <button type="button" onClick={() => setTplDrawerOpen(false)}>
                  关闭
                </button>
              </div>
            </div>

            <div className="console-drawer-body">
              {tplNotice ? <div className="success">{tplNotice}</div> : null}

              <div className="card">
                <h3>全部模板列表（{templates.length}）</h3>
                <table className="ecs-table">
                  <thead>
                    <tr>
                      <th>模板名称</th>
                      <th>类型 / 状态</th>
                      <th>英文主题模板</th>
                      <th>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {templates.map((tpl) => (
                      <tr key={tpl.id}>
                        <td>
                          <strong>{tpl.name}</strong>
                        </td>
                        <td style={{ whiteSpace: "nowrap" }}>
                          <span className="tag">
                            {tpl.is_builtin ? "系统内置" : "自定义"}
                          </span>
                          {tpl.is_default ? (
                            <span className="tag ok">默认模板</span>
                          ) : null}
                        </td>
                        <td className="muted" style={{ fontSize: 12 }}>
                          {tpl.subject_template}
                        </td>
                        <td style={{ whiteSpace: "nowrap" }}>
                          <div className="ecs-ops">
                            <button
                              type="button"
                              className="ecs-op-link"
                              style={{ fontWeight: 600 }}
                              disabled={busy}
                              onClick={() => handleGenerateFromTemplate(tpl.id)}
                            >
                              生成草稿
                            </button>
                            {!tpl.is_default ? (
                              <button
                                type="button"
                                className="ecs-op-link"
                                disabled={busy}
                                onClick={() => handleSetDefaultTemplate(tpl.id)}
                              >
                                设为默认
                              </button>
                            ) : null}
                            <button
                              type="button"
                              className="ecs-op-link"
                              onClick={() => startEditOutreachTemplate(tpl)}
                            >
                              编辑
                            </button>
                            {!tpl.is_builtin ? (
                              <button
                                type="button"
                                className="ecs-op-link danger-link"
                                disabled={busy}
                                onClick={() => handleDeleteTemplate(tpl)}
                              >
                                删除
                              </button>
                            ) : null}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="card">
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    flexWrap: "wrap",
                    gap: 8,
                    marginBottom: 10,
                  }}
                >
                  <h3 style={{ margin: 0 }}>
                    {editingTplId ? `编辑模板 #${editingTplId}` : "新建自定义开发信模板"}
                  </h3>
                  <label className="check-line" style={{ margin: 0, fontSize: 12 }}>
                    <input
                      type="checkbox"
                      checked={tplIsDefault}
                      onChange={(e) => setTplIsDefault(e.target.checked)}
                    />
                    <span>保存后设为默认模板</span>
                  </label>
                </div>

                {tplVariables.length > 0 ? (
                  <div className="soft-hint" style={{ fontSize: 12 }}>
                    <div style={{ marginBottom: 4, fontWeight: 600 }}>
                      点击变量标签可追加到英文正文模板末尾：
                    </div>
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                      {tplVariables.map((v) => (
                        <button
                          key={v.key}
                          type="button"
                          className="template-chip"
                          onClick={() =>
                            setTplBodyEn((prev) => `${prev}${prev ? " " : ""}${v.token}`)
                          }
                          title={v.label}
                        >
                          {v.token} · {v.label}
                        </button>
                      ))}
                    </div>
                  </div>
                ) : null}

                <div className="grid-2">
                  <label className="field">
                    <span>模板名称 *</span>
                    <input
                      value={tplName}
                      onChange={(e) => setTplName(e.target.value)}
                      placeholder="例如：北美批发商新品目录破冰信"
                    />
                  </label>
                  <label className="field">
                    <span>英文邮件主题模板 *</span>
                    <input
                      value={tplSubject}
                      onChange={(e) => setTplSubject(e.target.value)}
                      placeholder="{{product}} supply inquiry for {{company_name}}"
                    />
                  </label>
                </div>

                <label className="field" style={{ marginTop: 10 }}>
                  <span>英文正文模板 *（建议勿包含虚假产能或保底价格承诺词）</span>
                  <textarea
                    value={tplBodyEn}
                    onChange={(e) => setTplBodyEn(e.target.value)}
                    style={{ minHeight: 150 }}
                  />
                </label>

                <label className="field" style={{ marginTop: 10 }}>
                  <span>中文对照说明模板（选填）</span>
                  <textarea
                    value={tplBodyZh}
                    onChange={(e) => setTplBodyZh(e.target.value)}
                    style={{ minHeight: 68 }}
                  />
                </label>

                <div className="btn-row" style={{ marginTop: 12 }}>
                  <button
                    type="button"
                    className="primary"
                    disabled={busy}
                    onClick={handleSaveOutreachTemplate}
                  >
                    {busy
                      ? "保存中…"
                      : editingTplId
                        ? "保存模板修改"
                        : "创建自定义模板"}
                  </button>
                </div>
              </div>
            </div>
          </aside>
        </div>
      ) : null}
    </div>
  );
}
