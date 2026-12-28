import { useEffect, useMemo, useState } from "react";
import { useOutletContext } from "react-router-dom";
import { api } from "../api";
import ProfileContextBar from "../components/ProfileContextBar";
import type { FirstTouchItem, FollowupTask, FollowupWorkbench } from "../types";

type Ctx = {
  currentProfileId?: number | null;
  profileEpoch?: number;
  refreshDash?: () => Promise<void>;
};

const REASON_HINT = "系统不会自动发信。请先导出或复制草稿，由业务员自行发出后再回来标记。";

export default function FollowupsPage() {
  const ctx = useOutletContext<Ctx>();
  const [data, setData] = useState<FollowupWorkbench | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [channelNote, setChannelNote] = useState("企业邮箱人工发出");
  const [activeFirstId, setActiveFirstId] = useState<number | null>(null);
  const [activeTaskId, setActiveTaskId] = useState<number | null>(null);
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [addRepliedSuppression, setAddRepliedSuppression] = useState(true);

  async function load(keepNotice = false) {
    const next = await api.followupWorkbench();
    setData(next);
    const first = next.pending_first_touch[0];
    const due = next.due_followups[0];
    if (due) selectTask(due, keepNotice);
    else if (first) selectFirst(first, keepNotice);
    else {
      setActiveFirstId(null);
      setActiveTaskId(null);
    }
    if (ctx.refreshDash) await ctx.refreshDash();
  }

  function selectFirst(item: FirstTouchItem, keepNotice = false) {
    setActiveFirstId(item.draft_id);
    setActiveTaskId(null);
    setSubject(item.subject || "");
    setBody(item.body_en || "");
    if (!keepNotice) {
      setError("");
      setMessage("");
    }
  }

  function selectTask(item: FollowupTask, keepNotice = false) {
    setActiveTaskId(item.id);
    setActiveFirstId(null);
    setSubject(item.subject || "");
    setBody(item.body_en || "");
    if (!keepNotice) {
      setError("");
      setMessage("");
    }
  }

  useEffect(() => {
    load().catch((err: Error) => setError(err.message));
  }, [ctx.currentProfileId, ctx.profileEpoch]);

  const activeFirst = useMemo(
    () => data?.pending_first_touch.find((item) => item.draft_id === activeFirstId) || null,
    [data, activeFirstId],
  );
  const activeTask = useMemo(() => {
    const pool = [...(data?.due_followups || []), ...(data?.upcoming_followups || [])];
    return pool.find((item) => item.id === activeTaskId) || null;
  }, [data, activeTaskId]);

  const profile = data?.profile;
  const signature = (profile?.signature_lines || []).filter(Boolean).join(" · ");

  async function copyDraft() {
    const text = `Subject: ${subject}\n\n${body}`;
    try {
      await navigator.clipboard.writeText(text);
      setMessage("草稿已复制。请由业务员自行发出，系统不会发送邮件。");
    } catch {
      setError("复制失败，请手动选择正文。");
    }
  }

  async function markFirst(draftIds: number[]) {
    setBusy(true);
    setError("");
    try {
      const result = await api.markFirstSent({ draft_ids: draftIds, channel_note: channelNote });
      setData(result.workbench);
      setMessage("已记录人工首触发出，并生成 3/7/14 天跟进任务。系统没有发送任何邮件。");
      if (ctx.refreshDash) await ctx.refreshDash();
      const due = result.workbench.due_followups[0];
      const upcoming = result.workbench.upcoming_followups[0];
      const pending = result.workbench.pending_first_touch[0];
      if (due) selectTask(due, true);
      else if (pending) selectFirst(pending, true);
      else if (upcoming) selectTask(upcoming, true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "标记失败");
    } finally {
      setBusy(false);
    }
  }

  async function saveTask() {
    if (!activeTask) return;
    setBusy(true);
    setError("");
    try {
      const saved = await api.saveFollowup(activeTask.id, { subject, body_en: body });
      if (saved.review_result?.decision === "block") {
        setError("跟进草稿触发红线拦截。请先清除客户画像冲突词或承诺类红线。");
      } else {
        setMessage("跟进草稿已保存，仍须人工确认后自行发出。");
      }
      const next = await api.followupWorkbench();
      setData(next);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setBusy(false);
    }
  }

  async function markTaskSent() {
    if (!activeTask) return;
    setBusy(true);
    setError("");
    try {
      await api.markFollowupSent(activeTask.id, { subject, body_en: body, channel_note: channelNote });
      setMessage("已记录该跟进由人工发出。系统没有发送任何邮件。");
      await load(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "标记失败");
    } finally {
      setBusy(false);
    }
  }

  async function skipTask() {
    if (!activeTask) return;
    setBusy(true);
    try {
      await api.skipFollowup(activeTask.id, "人工跳过本次");
      setMessage("已跳过本次跟进。");
      await load(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "跳过失败");
    } finally {
      setBusy(false);
    }
  }

  async function replied(leadId: number) {
    setBusy(true);
    try {
      await api.markReplied(leadId, addRepliedSuppression);
      setMessage("已标记客户回复，并暂停后续第 7/14 天跟进。");
      await load(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "操作失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <div className="page-head">
        <div>
          <h2>跟进排期工作台</h2>
          <p>
            当前客户画像 {profile?.name || "未选择"}
            {profile?.sender_signature && profile.sender_signature !== profile.name
              ? ` · ${profile.sender_signature}`
              : ""}
            {profile?.company_name && profile.company_name !== profile.name
              ? ` · ${profile.company_name}${profile.company_name_pending ? "（待确认）" : ""}`
              : ""}
            {profile?.product ? ` · ${profile.product}` : ""}
            。{REASON_HINT}
          </p>
        </div>
        <div className="btn-row">
          <button className="primary" onClick={() => api.exportDueFollowupsCsv().catch((err: Error) => setError(err.message))}>
            导出今日待跟进 CSV
          </button>
        </div>
      </div>
      {error ? <div className="error">{error}</div> : null}
      {message ? <div className="success">{message}</div> : null}
      <ProfileContextBar />
      <div className="stat-grid followup-stats">
        <div className="stat-card">
          <span>待人工首触</span>
          <strong>{data?.pending_first_touch.length ?? 0}</strong>
        </div>
        <div className="stat-card">
          <span>今日到期</span>
          <strong>{data?.counts.due_today ?? 0}</strong>
        </div>
        <div className="stat-card">
          <span>已逾期</span>
          <strong>{data?.counts.overdue ?? 0}</strong>
        </div>
        <div className="stat-card">
          <span>今日应跟进（含逾期）</span>
          <strong>{data?.follow_up_due_today ?? 0}</strong>
        </div>
        <div className="stat-card">
          <span>未到期</span>
          <strong>{data?.counts.upcoming ?? data?.follow_up_upcoming ?? 0}</strong>
        </div>
      </div>
      <div className="card">
        <label className="field">
          <span>人工发出渠道备注</span>
          <input value={channelNote} onChange={(event) => setChannelNote(event.target.value)} />
        </label>
        <p className="muted" style={{ marginTop: 8 }}>
          署名读取当前客户画像：{signature || profile?.sender_signature || "未填写署名"}。对外任务 requires_human_gate = true。
        </p>
      </div>
      <div className="review-layout">
        <div className="card review-list">
          <h3>待发出首触</h3>
          {(data?.pending_first_touch || []).map((item) => (
            <button
              key={item.draft_id}
              className={item.draft_id === activeFirstId ? "active" : ""}
              onClick={() => selectFirst(item)}
            >
              <strong>{item.company_name}</strong>
              <span>{item.email || "无公开邮箱"} · 已通过审核</span>
            </button>
          ))}
          {(data?.pending_first_touch || []).length === 0 ? <p className="muted">暂无待发出的已通过首触草稿。</p> : null}
          {data?.pending_first_touch.length ? (
            <button disabled={busy} onClick={() => markFirst(data.pending_first_touch.map((item) => item.draft_id))}>
              将当前列表全部标记已首触发出
            </button>
          ) : null}
          <h3 style={{ marginTop: 16 }}>今日到期 / 已逾期</h3>
          {(data?.due_followups || []).map((item) => (
            <button
              key={item.id}
              className={item.id === activeTaskId ? "active" : ""}
              onClick={() => selectTask(item)}
            >
              <strong>
                {item.company_name} · +{item.offset_days} 天
              </strong>
              <span>
                {item.due_date} · {item.timing === "overdue" ? "已逾期" : "今日到期"}
              </span>
            </button>
          ))}
          {(data?.due_followups || []).length === 0 ? <p className="muted">今天没有到期跟进。</p> : null}
          <h3 style={{ marginTop: 16 }}>未到期跟进</h3>
          {(data?.upcoming_followups || []).map((item) => (
            <button
              key={item.id}
              className={item.id === activeTaskId ? "active" : ""}
              onClick={() => selectTask(item)}
            >
              <strong>
                {item.company_name} · +{item.offset_days} 天
              </strong>
              <span>{item.due_date}</span>
            </button>
          ))}
        </div>
        <div className="card">
          {activeFirst ? (
            <>
              <h3>{activeFirst.company_name}</h3>
              <p className="muted">
                {activeFirst.website}　{activeFirst.email || "无公开邮箱"}
              </p>
              <label className="field">
                <span>英文主题</span>
                <input value={subject} onChange={(event) => setSubject(event.target.value)} readOnly />
              </label>
              <label className="field" style={{ marginTop: 10 }}>
                <span>首触草稿（只记录人工发出）</span>
                <textarea value={body} readOnly style={{ minHeight: 180 }} />
              </label>
              <div className="btn-row" style={{ marginTop: 12 }}>
                <button onClick={() => copyDraft()}>复制草稿</button>
                <button className="primary" disabled={busy} onClick={() => markFirst([activeFirst.draft_id])}>
                  标记已首触发出
                </button>
              </div>
            </>
          ) : null}
          {activeTask ? (
            <>
              <h3>
                {activeTask.company_name} · 第 {activeTask.round} 封跟进
              </h3>
              <p className="muted">
                到期 {activeTask.due_date}　{activeTask.email || "无公开邮箱"}　role_id={activeTask.role_id}　
                {activeTask.requires_human_gate ? "须人工确认" : ""}
              </p>
              {activeTask.review_result?.decision === "block" ? (
                <div className="conflict-box danger-box">
                  <strong>规则初审拦截：{activeTask.review_result.summary}</strong>
                </div>
              ) : null}
              <label className="field">
                <span>英文主题</span>
                <input value={subject} onChange={(event) => setSubject(event.target.value)} />
              </label>
              <label className="field" style={{ marginTop: 10 }}>
                <span>跟进草稿</span>
                <textarea value={body} onChange={(event) => setBody(event.target.value)} style={{ minHeight: 180 }} />
              </label>
              <label className="check-line">
                <input
                  type="checkbox"
                  checked={addRepliedSuppression}
                  onChange={(event) => setAddRepliedSuppression(event.target.checked)}
                />
                客户已回复时加入退订黑名单（停止后续自动跟进提醒）
              </label>
              <div className="btn-row" style={{ marginTop: 12 }}>
                <button disabled={busy} onClick={() => saveTask()}>
                  微调保存
                </button>
                <button onClick={() => copyDraft()}>复制草稿</button>
                <button className="primary" disabled={busy} onClick={() => markTaskSent()}>
                  微调后标记已发
                </button>
                <button disabled={busy} onClick={() => skipTask()}>
                  跳过本次
                </button>
                <button className="navy" disabled={busy} onClick={() => replied(activeTask.lead_id)}>
                  客户已回复
                </button>
              </div>
            </>
          ) : null}
          {!activeFirst && !activeTask ? <p className="muted">请选择左侧的首触草稿或跟进任务。</p> : null}
        </div>
      </div>
      <div className="card">
        <h3>人工发信批次记录</h3>
        <table className="table">
          <thead>
            <tr>
              <th>批次</th>
              <th>发出时间</th>
              <th>条数</th>
              <th>渠道备注</th>
            </tr>
          </thead>
          <tbody>
            {(data?.batches || []).map((batch) => (
              <tr key={batch.batch_id}>
                <td>{batch.batch_id}</td>
                <td>{batch.sent_at}</td>
                <td>{batch.item_count}</td>
                <td>{batch.channel_note || "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {(data?.batches || []).length === 0 ? <p className="muted">还没有人工发信批次。标记已发出后会出现在这里。</p> : null}
      </div>
    </div>
  );
}
