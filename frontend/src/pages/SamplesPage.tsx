import { useEffect, useMemo, useState } from "react";
import { useOutletContext } from "react-router-dom";
import { api } from "../api";
import ProfileContextBar from "../components/ProfileContextBar";
import type { CrmCustomer, Profile, SampleBoard, SampleFollowupDraft } from "../types";

type Ctx = { currentProfileId?: number | null; profileEpoch?: number };

const REVIEW_LABEL: Record<string, string> = {
  pass: "通过",
  flag: "标记",
  block: "拦截",
};

const DRAFT_STATUS_LABEL: Record<string, string> = {
  needs_review: "待人工确认",
  approved: "已通过",
  rejected: "已驳回",
};

function reviewDecisionLabel(decision?: string) {
  return REVIEW_LABEL[decision || ""] || "未初审";
}

function draftStatusLabel(status?: string) {
  return DRAFT_STATUS_LABEL[status || ""] || status || "待人工确认";
}

function productMismatchWarning(sampleName: string, profile: Profile | null) {
  const name = sampleName.trim().toLowerCase();
  if (!name || !profile) return "";
  const labels = (profile.product_lines || [])
    .map((line) => (typeof line === "string" ? line : line.name || line.zh || ""))
    .filter(Boolean);
  if (!labels.length) return "";
  const matched = labels.some((label) => {
    const token = label.toLowerCase();
    return token.length >= 3 && (name.includes(token) || token.includes(name));
  });
  if (matched) return "";
  return `样品名与当前客户画像产品「${labels[0]}」不一致，请核对后再安排寄送。该提示不阻止保存。`;
}

export default function SamplesPage() {
  const ctx = useOutletContext<Ctx>();
  const [board, setBoard] = useState<SampleBoard | null>(null);
  const [customers, setCustomers] = useState<CrmCustomer[]>([]);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [confirmReason, setConfirmReason] = useState("");
  const [form, setForm] = useState({
    customer_id: "",
    sample_name: "",
    spec: "",
    quantity: "1",
    sample_fee_payer: "卖方承担",
    freight_payer: "卖方承担",
    carrier: "DHL",
    tracking_no: "",
  });

  async function load() {
    const [samples, crm] = await Promise.all([api.listSamples(), api.crmOverview()]);
    setBoard(samples);
    setCustomers(crm.customers);
    setProfile(crm.profile);
    const first = samples.drafts.find((item) => item.status === "needs_review") || samples.drafts[0];
    if (first) select(first);
    else {
      setActiveId(null);
      setSubject("");
      setBody("");
    }
  }

  function select(item: SampleFollowupDraft) {
    setActiveId(item.id);
    setSubject(item.subject || "");
    setBody(item.body_en || "");
    setConfirmReason("");
  }

  useEffect(() => {
    load().catch((err: Error) => setError(err.message));
  }, [ctx.currentProfileId, ctx.profileEpoch]);

  const drafts = board?.drafts || [];
  const active = useMemo(() => drafts.find((item) => item.id === activeId) || null, [drafts, activeId]);

  async function createSample() {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await api.createSample({
        customer_id: Number(form.customer_id),
        sample_name: form.sample_name,
        spec: form.spec,
        quantity: Number(form.quantity || 1),
        sample_fee_payer: form.sample_fee_payer,
        freight_payer: form.freight_payer,
        carrier: form.carrier,
        tracking_no: form.tracking_no,
      });
      setMessage("样品单已创建。");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建失败");
    } finally {
      setBusy(false);
    }
  }

  async function setStatus(id: number, status: string) {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const result = await api.setSampleStatus(id, status);
      if (status === "delivered") {
        setMessage("样品已标记签收，并生成 +3 / +7 天英文回访草稿。请人工确认后导出，系统不会自动发信。");
      } else {
        setMessage(`样品单状态已更新为${result.status_label || status}。`);
      }
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "状态更新失败");
    } finally {
      setBusy(false);
    }
  }

  async function act(kind: "save" | "approve" | "reject") {
    if (!active) return;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      if (kind === "save") {
        const saved = await api.saveSampleDraft(active.id, { subject, body_en: body });
        if (saved.status === "needs_review" && (active.status === "approved" || active.status === "rejected")) {
          setMessage("草稿已修改并退回待人工确认，需重新初审和确认。系统不会发送邮件。");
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
          await api.approveSampleDraft(active.id, {
            subject,
            body_en: body,
            confirm_blocked: true,
            confirm_reason: reason,
          });
        } else {
          await api.approveSampleDraft(active.id, { subject, body_en: body });
        }
      }
      if (kind === "reject") await api.rejectSampleDraft(active.id);
      if (kind !== "save" || active.status === "needs_review") {
        setMessage(
          kind === "approve"
            ? "已人工通过。系统不会发送邮件，可导出已确认草稿 CSV 后由业务员自行处理。"
            : kind === "reject"
              ? "已驳回该回访草稿。"
              : "微调已保存。",
        );
      }
      await load();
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
          <h2>样品寄送与回访</h2>
          <p>
            跟踪样品型号、费用承担方、承运商与运单。标记已签收后生成英文回访草稿，须人工确认。系统不会自动发信。
          </p>
        </div>
        <div className="btn-row">
          <button className="primary" onClick={() => api.exportSampleDraftsCsv("approved").catch((err: Error) => setError(err.message))}>
            导出已确认 CSV
          </button>
          <button onClick={() => api.exportSampleDraftsCsv("all").catch((err: Error) => setError(err.message))}>
            导出全部（含未确认/拦截标记）
          </button>
        </div>
      </div>
      {error ? <div className="error">{error}</div> : null}
      {message ? <div className="success">{message}</div> : null}
      <ProfileContextBar />

      <div className="card">
        <h3>新建样品单</h3>
        <div className="grid-3">
          <label className="field">
            <span>关联客户</span>
            <select value={form.customer_id} onChange={(e) => setForm({ ...form, customer_id: e.target.value })}>
              <option value="">请选择客户</option>
              {customers.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.company_name}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>样品型号 / 名称</span>
            <input value={form.sample_name} onChange={(e) => setForm({ ...form, sample_name: e.target.value })} />
          </label>
        </div>
        {productMismatchWarning(form.sample_name, profile) ? (
          <div className="conflict-box" style={{ marginTop: 12 }}>
            {productMismatchWarning(form.sample_name, profile)}
          </div>
        ) : null}
        <div className="grid-3" style={{ marginTop: 12 }}>
          <label className="field">
            <span>规格</span>
            <input value={form.spec} onChange={(e) => setForm({ ...form, spec: e.target.value })} />
          </label>
          <label className="field">
            <span>数量</span>
            <input value={form.quantity} onChange={(e) => setForm({ ...form, quantity: e.target.value })} />
          </label>
          <label className="field">
            <span>样品费承担方</span>
            <select
              value={form.sample_fee_payer}
              onChange={(e) => setForm({ ...form, sample_fee_payer: e.target.value })}
            >
              {(board?.payers || []).map((item) => (
                <option key={item}>{item}</option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>运费承担方</span>
            <select value={form.freight_payer} onChange={(e) => setForm({ ...form, freight_payer: e.target.value })}>
              {(board?.payers || []).map((item) => (
                <option key={item}>{item}</option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>承运商</span>
            <select value={form.carrier} onChange={(e) => setForm({ ...form, carrier: e.target.value })}>
              {(board?.carriers || []).map((item) => (
                <option key={item}>{item}</option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>运单号</span>
            <input value={form.tracking_no} onChange={(e) => setForm({ ...form, tracking_no: e.target.value })} />
          </label>
        </div>
        <div className="btn-row" style={{ marginTop: 12 }}>
          <button className="primary" disabled={busy} onClick={() => createSample()}>
            保存样品单
          </button>
        </div>
      </div>

      <div className="card">
        <h3>样品单列表</h3>
        <table className="table">
          <thead>
            <tr>
              <th>客户 / 样品</th>
              <th>费用与物流</th>
              <th>状态</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            {(board?.items || []).map((item) => (
              <tr key={item.id}>
                <td>
                  <div>{item.company_name}</div>
                  <div>
                    {item.sample_name} {item.spec ? `· ${item.spec}` : ""} × {item.quantity}
                  </div>
                  {item.product_mismatch_warning ? <div className="muted">{item.product_mismatch_warning}</div> : null}
                </td>
                <td>
                  <div>样品费 {item.sample_fee_payer || "—"}</div>
                  <div>运费 {item.freight_payer || "—"}</div>
                  <div className="muted">
                    {item.carrier || "未填承运商"} {item.tracking_no || ""}
                  </div>
                </td>
                <td>
                  <span className="tag">{item.status_label || item.status}</span>
                  <div className="muted">{item.delivered_at ? `签收 ${item.delivered_at}` : item.shipped_at || ""}</div>
                </td>
                <td>
                  <div className="btn-row">
                    {(board?.statuses || [])
                      .filter((status) => status.value !== item.status)
                      .map((status) => (
                        <button key={status.value} disabled={busy} onClick={() => setStatus(item.id, status.value)}>
                          {status.label}
                        </button>
                      ))}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {(board?.items || []).length === 0 ? <p className="muted">还没有样品单。请先在客户漏斗中准备客户。</p> : null}
      </div>

      <div className="card">
        <h3>签收回访草稿（人工确认）</h3>
        <p className="muted">每条草稿强制 requires_human_gate = true，通过后仍不会自动发信。</p>
        <div className="review-layout">
          <div className="review-list">
            {drafts.map((item) => (
              <button key={item.id} className={item.id === activeId ? "active" : ""} onClick={() => select(item)}>
                <strong>
                  {item.company_name} · +{item.offset_days} 天
                </strong>
                <span>
                  {item.due_date} · 初审：{reviewDecisionLabel(item.review_result?.decision)} · {draftStatusLabel(item.status)}
                </span>
              </button>
            ))}
            {drafts.length === 0 ? <p className="muted">暂无回访草稿。将样品单标记为已签收后自动生成。</p> : null}
          </div>
          {active ? (
            <div>
              <div className={`conflict-box ${active.review_result?.decision === "block" ? "danger-box" : ""}`}>
                <strong>
                  初审：{reviewDecisionLabel(active.review_result?.decision)} · {draftStatusLabel(active.status)}
                </strong>
                <p className="muted">{active.review_result?.summary || "尚未初审"}</p>
                <div>
                  {(active.review_result?.flags || []).map((flag) => (
                    <span className="tag conflict" key={flag.code}>
                      {flag.label}
                    </span>
                  ))}
                </div>
              </div>
              <label className="field">
                <span>英文主题</span>
                <input value={subject} onChange={(e) => setSubject(e.target.value)} />
              </label>
              <label className="field" style={{ marginTop: 10 }}>
                <span>英文回访草稿</span>
                <textarea value={body} onChange={(e) => setBody(e.target.value)} style={{ minHeight: 180 }} />
              </label>
              {active.confirm_reason ? (
                <p className="muted" style={{ marginTop: 12 }}>
                  二次确认原因：{active.confirm_reason}
                </p>
              ) : null}
              {active.status === "approved" || active.status === "rejected" ? (
                <p className="muted" style={{ marginTop: 12 }}>
                  当前状态：{draftStatusLabel(active.status)}。修改后会退回待人工确认。系统不会发送邮件。
                </p>
              ) : null}
              {active.status !== "approved" && active.review_result?.decision === "block" ? (
                <label className="field" style={{ marginTop: 10 }}>
                  <span>拦截草稿二次确认原因</span>
                  <input value={confirmReason} onChange={(e) => setConfirmReason(e.target.value)} />
                </label>
              ) : null}
              <div className="btn-row" style={{ marginTop: 12 }}>
                <button disabled={busy} onClick={() => act("save")}>
                  {active.status === "needs_review" ? "微调保存" : "修改并重新确认"}
                </button>
                {active.status === "needs_review" ? (
                  <button className="primary" disabled={busy} onClick={() => act("approve")}>
                    {active.review_result?.decision === "block" ? "二次确认后通过" : "一键通过"}
                  </button>
                ) : null}
                {active.status === "needs_review" || active.status === "approved" ? (
                  <button className="danger" disabled={busy} onClick={() => act("reject")}>
                    驳回
                  </button>
                ) : null}
              </div>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}
