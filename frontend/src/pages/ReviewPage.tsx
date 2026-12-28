import { useEffect, useMemo, useState } from "react";
import { useOutletContext } from "react-router-dom";
import { api } from "../api";
import ProfileContextBar from "../components/ProfileContextBar";
import { safeHttpUrl } from "../safeUrl";
import type { ReviewItem } from "../types";

type Ctx = {
  currentProfileId?: number | null;
  profileEpoch?: number;
  openCreateCategory?: () => void;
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

export default function ReviewPage() {
  const ctx = useOutletContext<Ctx>();
  const [items, setItems] = useState<ReviewItem[]>([]);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [reviewLabel, setReviewLabel] = useState("规则初审");
  const [confirmReason, setConfirmReason] = useState("");
  const [signatureHint, setSignatureHint] = useState("");

  async function load() {
    const data = await api.reviewQueue();
    setItems(data.items);
    setReviewLabel(data.review_label || data.items[0]?.review_label || "规则初审");
    setSignatureHint(data.signature_hint || "");
    const first = data.items.find((item) => item.status === "needs_review") || data.items[0];
    if (first) select(first);
  }

  function select(item: ReviewItem, keepNotice = false) {
    setActiveId(item.draft_id);
    setSubject(item.subject || "");
    setBody(item.body_en || "");
    if (!keepNotice) {
      setError("");
      setMessage("");
    }
    setConfirmReason("");
  }

  useEffect(() => {
    load().catch((err: Error) => setError(err.message));
  }, [ctx.currentProfileId, ctx.profileEpoch]);

  const active = useMemo(() => items.find((item) => item.draft_id === activeId) || null, [items, activeId]);

  async function act(kind: "save" | "approve" | "reject") {
    if (!active) return;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      if (kind === "save") {
        const saved = await api.saveDraft(active.draft_id, { subject, body_en: body });
        if (saved.review_result?.decision === "block") {
          setError("改稿后触发红线拦截。请先改稿清除红线，或填写二次确认原因后再通过。");
        }
      }
      if (kind === "approve") {
        const blocked = active.review_result?.decision === "block";
        if (blocked) {
          const reason = confirmReason.trim();
          if (!reason) {
            setError("该草稿初审为拦截。请先改稿清除红线，或填写二次确认原因后再通过。");
            setBusy(false);
            return;
          }
          const ok = window.confirm(`该草稿仍为拦截状态。确认原因：${reason}\n通过后仍不会自动发信。是否继续？`);
          if (!ok) {
            setBusy(false);
            return;
          }
          await api.approveDraft(active.draft_id, {
            subject,
            body_en: body,
            confirm_blocked: true,
            confirm_reason: reason,
          });
        } else {
          await api.approveDraft(active.draft_id, { subject, body_en: body });
        }
      }
      if (kind === "reject") await api.rejectDraft(active.draft_id);
      setMessage(kind === "approve" ? "已人工通过。系统不会发送邮件，可导出 CSV 后由业务员自行处理。" : kind === "reject" ? "已驳回该草稿。" : "微调已保存。");
      const data = await api.reviewQueue();
      setItems(data.items);
      setReviewLabel(data.review_label || "规则初审");
      setSignatureHint(data.signature_hint || "");
      setSignatureHint(data.signature_hint || "");
      const refreshed = data.items.find((item) => item.draft_id === active.draft_id);
      if (refreshed) select(refreshed, true);
    } catch (err) {
      const messageText = err instanceof Error ? err.message : "操作失败";
      try {
        const data = await api.reviewQueue();
        setItems(data.items);
        setReviewLabel(data.review_label || "规则初审");
        setSignatureHint(data.signature_hint || "");
        const refreshed = data.items.find((item) => item.draft_id === active.draft_id);
        if (refreshed) {
          select(refreshed, true);
          if (refreshed.review_result?.decision === "block") {
            setError("改稿后新触发红线拦截。请先改稿清除红线，或填写二次确认原因后再通过。");
            setMessage("");
            return;
          }
        }
      } catch {
        /* 队列刷新失败时仍展示原始错误 */
      }
      setError(messageText);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <div className="page-head">
        <div>
          <h2>开发信</h2>
          <p>每条开发信草稿均经过独立{reviewLabel}，并强制人工审核门禁（requires_human_gate = true）。通过后仍不会自动发信。</p>
        </div>
        <div className="btn-row">
          <button className="primary" onClick={() => api.exportReviewCsv().catch((err: Error) => setError(err.message))}>
            导出 CSV
          </button>
        </div>
      </div>
      {error ? <div className="error">{error}</div> : null}
      {message ? <div className="success">{message}</div> : null}
      {signatureHint ? <div className="soft-warn compact">{signatureHint}</div> : null}
      <ProfileContextBar />
      <div className="review-layout">
        <div className="card review-list">
          {items.map((item) => (
            <button
              key={item.draft_id}
              className={item.draft_id === activeId ? "active" : ""}
              onClick={() => select(item)}
            >
              <strong>{item.company_name}</strong>
              <span>
                {item.tier} · {item.score ?? "—"} · {item.review_result?.decision || "未初审"} · {item.status}
              </span>
            </button>
          ))}
          {items.length === 0 ? <p className="muted">开发信草稿队列为空。</p> : null}
        </div>
        {active ? (
          <div className="card">
            <h3>{active.company_name}</h3>
            <p>
              {safeHttpUrl(active.website) ? (
                <a href={safeHttpUrl(active.website)} target="_blank" rel="noreferrer">
                  {active.website}
                </a>
              ) : (
                <span>{active.website || "—"}</span>
              )}
              　{active.country}
            </p>
            <div className="review-meta">
              <div>
                <span className="muted">买家摘要</span>
                <p>{decodeHtml(active.summary) || "—"}</p>
              </div>
              <div>
                <span className="muted">官网背调依据</span>
                <p>{decodeHtml(active.match_reason || active.website_excerpt) || "—"}</p>
              </div>
              <div>
                <span className="muted">邮箱分层（未经 SMTP 验证）</span>
                <p>
                  {active.email || "无公开邮箱"}　
                  {active.deliverability_tier === "A_likely"
                    ? "较可能可达"
                    : active.deliverability_tier === "C_risky"
                      ? "风险"
                      : active.deliverability_tier === "invalid"
                        ? "无效"
                        : "存疑"}
                </p>
                <p className="muted">{active.verify_reason}</p>
              </div>
              <div>
                <span className="muted">评分分层</span>
                <p>
                  {active.tier}　{active.score ?? "—"} 分
                </p>
              </div>
            </div>
            <div className={`conflict-box ${active.review_result?.decision === "block" ? "danger-box" : ""}`}>
              <strong>
                {active.review_label || active.review_result?.review_label || reviewLabel}：
                {active.review_result?.summary || "尚未初审"}
              </strong>
              <div>
                {(active.review_result?.flags || []).map((flag) => (
                  <span className="tag conflict" key={flag.code}>
                    {flag.label}
                  </span>
                ))}
              </div>
              <p className="muted">对外发信任务 requires_human_gate = true，必须人工确认。</p>
            </div>
            <label className="field">
              <span>英文主题</span>
              <input value={subject} onChange={(e) => setSubject(e.target.value)} />
            </label>
            <label className="field" style={{ marginTop: 10 }}>
              <span>英文开发信草稿</span>
              <textarea value={body} onChange={(e) => setBody(e.target.value)} style={{ minHeight: 180 }} />
            </label>
            {active.follow_ups?.length ? (
              <div style={{ marginTop: 12 }}>
                <span className="muted">3 / 7 / 14 天跟进草稿</span>
                {active.follow_ups.map((item) => (
                  <p key={item.id}>
                    第 {item.round} 封 · {item.subject}
                  </p>
                ))}
              </div>
            ) : null}
            {active.status === "approved" || active.status === "rejected" ? (
              <p className="muted" style={{ marginTop: 12 }}>
                当前状态：{active.status === "approved" ? "已人工通过" : "已驳回"}。系统不会发送邮件。
              </p>
            ) : (
              <>
                {active.review_result?.decision === "block" ? (
                  <label className="field" style={{ marginTop: 10 }}>
                    <span>拦截草稿二次确认原因</span>
                    <input
                      value={confirmReason}
                      onChange={(e) => setConfirmReason(e.target.value)}
                      placeholder="如需强行通过，请写明人工确认原因；更稳妥的做法是先改稿清除红线"
                    />
                  </label>
                ) : null}
                <div className="btn-row" style={{ marginTop: 12 }}>
                  <button disabled={busy} onClick={() => act("save")}>
                    微调保存
                  </button>
                  <button className="primary" disabled={busy} onClick={() => act("approve")}>
                    {active.review_result?.decision === "block" ? "二次确认后通过" : "一键通过"}
                  </button>
                  <button className="danger" disabled={busy} onClick={() => act("reject")}>
                    驳回
                  </button>
                </div>
              </>
            )}
          </div>
        ) : null}
      </div>
    </div>
  );
}
