import { useEffect, useMemo, useState } from "react";
import { useOutletContext } from "react-router-dom";
import { api } from "../api";
import ProfileContextBar from "../components/ProfileContextBar";
import { safeHttpUrl } from "../safeUrl";
import type { CrmCustomer, CrmCustomerDetail, CrmOverview } from "../types";
import { CHANNEL_OPTIONS } from "./LeadPoolPage";

type Ctx = { currentProfileId?: number | null; profileEpoch?: number };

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
  const ctx = useOutletContext<Ctx>();
  const [data, setData] = useState<CrmOverview | null>(null);
  const [view, setView] = useState<"board" | "list">("board");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [channel, setChannel] = useState("");

  async function exportAs(format: "csv" | "xlsx") {
    setExporting(true);
    setError("");
    try {
      await api.downloadExport("crm", format, { channel: channel || undefined });
    } catch (err) {
      setError(err instanceof Error ? err.message : "导出失败");
    } finally {
      setExporting(false);
    }
  }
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
  });

  async function load(selectedChannel = channel) {
    const overview = await api.crmOverview({ channel: selectedChannel || undefined });
    setData(overview);
  }

  useEffect(() => {
    load(channel).catch((err: Error) => setError(err.message));
    setDetail(null);
  }, [ctx.currentProfileId, ctx.profileEpoch, channel]);

  const customers = useMemo(() => {
    const raw = data?.customers || [];
    return channel ? raw.filter((item) => (item.acquisition_channel || "unknown") === channel) : raw;
  }, [data, channel]);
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

  async function importLeads() {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const result = await api.importCrmLeads();
      setMessage(`已转入 ${result.created} 家客户，跳过重复 ${result.skipped} 家。系统未发送任何邮件。`);
      await load();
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
      await api.createCrmCustomer({
        ...form,
        expected_amount_usd: form.expected_amount_usd ? Number(form.expected_amount_usd) : undefined,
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
      });
      setMessage("客户已加入当前企业档案的客户库。");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "新建失败");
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
      await load();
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
      await load();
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
      await load();
      await openDetail(detail.customer.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setBusy(false);
    }
  }

  async function addNote() {
    if (!detail) return;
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

  return (
    <div>
      <div className="page-head">
        <div>
          <h2>客户漏斗 CRM</h2>
          <p>
            按当前企业档案管理海外买家。可把已筛选线索一键转入客户库，并在 7 阶段漏斗中跟进。系统不会自动发信。
          </p>
        </div>
        <div className="btn-row">
          <button onClick={() => setView(view === "board" ? "list" : "board")}>
            {view === "board" ? "切换列表" : "切换看板"}
          </button>
          <button onClick={() => setCreating((value) => !value)}>手动新建客户</button>
          <button disabled={exporting} onClick={() => exportAs("csv")}>
            导出 CSV
          </button>
          <button disabled={exporting} onClick={() => exportAs("xlsx")}>
            导出 Excel
          </button>
          <button className="primary" disabled={busy} onClick={() => importLeads()}>
            一键转入已筛选线索
          </button>
        </div>
      </div>
      {error ? <div className="error">{error}</div> : null}
      {message ? <div className="success">{message}</div> : null}
      <ProfileContextBar />

      <div className="card">
        <div className="btn-row" style={{ alignItems: "flex-end" }}>
          <label className="field">
            <span>获客途径</span>
            <select value={channel} onChange={(e) => setChannel(e.target.value)}>
              <option value="">全部途径</option>
              {CHANNEL_OPTIONS.map((opt) => (
                <option key={opt.key} value={opt.key}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>
          <span className="muted" style={{ paddingBottom: 8 }}>
            当前显示 {customers.length} 家客户；导出 CSV / Excel 同步按所选获客途径过滤。
          </span>
        </div>
      </div>

      {funnel ? (
        <div className="stat-grid crm-funnel-stats">
          <div className="stat-card">
            <span>客户总数</span>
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

      {funnel ? (
        <div className="card">
          <h3>老板视角转化漏斗</h3>
          <div className="crm-stage-row">
            {funnel.stages.map((item) => (
              <div className="stage-chip" key={item.stage}>
                <strong>
                  {item.label} · {item.count}
                </strong>
                <span>预计 {item.amount_usd || 0} USD</span>
              </div>
            ))}
          </div>
          <p className="muted">
            {funnel.conversions.map((item) => `${item.from_label}→${item.to_label} ${item.rate}%`).join("　")}
          </p>
          {funnel.overdue.length ? (
            <div className="conflict-box">
              <strong>逾期未跟进客户</strong>
              {funnel.overdue.map((item) => (
                <div key={item.id}>
                  <button className="linkish" onClick={() => openDetail(item.id)}>
                    {item.company_name}
                  </button>
                  　{STAGE_LABEL[item.stage] || item.stage}　截止 {item.next_action_due}　{item.next_action || "未填写下一步"}
                </div>
              ))}
            </div>
          ) : (
            <p className="muted">当前没有逾期未跟进客户。</p>
          )}
        </div>
      ) : null}

      {creating ? (
        <div className="card">
          <h3>手动新建客户</h3>
          <div className="grid-3">
            <label className="field">
              <span>公司名称</span>
              <input value={form.company_name} onChange={(e) => setForm({ ...form, company_name: e.target.value })} />
            </label>
            <label className="field">
              <span>官网</span>
              <input value={form.website} onChange={(e) => setForm({ ...form, website: e.target.value })} />
            </label>
            <label className="field">
              <span>国家</span>
              <input value={form.country} onChange={(e) => setForm({ ...form, country: e.target.value })} />
            </label>
            <label className="field">
              <span>邮箱</span>
              <input value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
            </label>
            <label className="field">
              <span>预计订单金额 USD</span>
              <input
                value={form.expected_amount_usd}
                onChange={(e) => setForm({ ...form, expected_amount_usd: e.target.value })}
              />
            </label>
            <label className="field">
              <span>下一步行动</span>
              <input value={form.next_action} onChange={(e) => setForm({ ...form, next_action: e.target.value })} />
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
            <button className="primary" disabled={busy} onClick={() => createCustomer()}>
              保存客户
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
                  onDragStart={(event) => event.dataTransfer.setData("text/plain", String(item.id))}
                >
                  <button className="linkish" onClick={() => openDetail(item.id)}>
                    {item.company_name}
                  </button>
                  <div className="muted">
                    {item.tier || "未分级"} · {item.country || "国家待核对"}
                  </div>
                  <div className="muted">{item.email || "无有效 MX 邮箱"}</div>
                  <div className="muted">{item.next_action || "未填写下一步"}</div>
                  {item.stage !== "won" && item.stage !== "dormant" ? (
                    <div className="btn-row">
                      <button disabled={busy} onClick={() => advance(item.id)}>
                        推进
                      </button>
                    </div>
                  ) : null}
                </article>
              ))}
            </div>
          ))}
        </div>
      ) : (
        <div className="card">
          <table className="table">
            <thead>
              <tr>
                <th>客户</th>
                <th>阶段</th>
                <th>分级 / 邮箱</th>
                <th>获客途径</th>
                <th>预计金额 USD</th>
                <th>下一步</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {customers.map((item) => (
                <tr key={item.id}>
                  <td>
                    <button className="linkish" onClick={() => openDetail(item.id)}>
                      {item.company_name}
                    </button>
                    <div className="muted">{item.website}</div>
                    <div className="muted">{item.country}</div>
                  </td>
                  <td>{STAGE_LABEL[item.stage] || item.stage}</td>
                  <td>
                    <div>{item.tier || "未分级"}</div>
                    <div className="muted">{item.email || "无有效 MX 邮箱"}</div>
                  </td>
                  <td>
                    <span className="tag">{item.acquisition_channel_label || "未知来源"}</span>
                  </td>
                  <td>{item.expected_amount_usd ?? "—"}</td>
                  <td>
                    <div>{item.next_action || "—"}</div>
                    <div className="muted">{item.next_action_due || ""}</div>
                  </td>
                  <td>
                    <div className="btn-row">
                      <button disabled={busy} onClick={() => advance(item.id)}>
                        推进
                      </button>
                      <select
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
              ))}
            </tbody>
          </table>
          {customers.length === 0 ? <p className="muted">当前档案还没有客户。可转入获客线索或手动新建。</p> : null}
        </div>
      )}

      {detail ? (
        <div className="crm-drawer-mask" onClick={() => setDetail(null)}>
          <aside className="crm-drawer" onClick={(event) => event.stopPropagation()}>
            <div className="page-head">
              <div>
                <h2>{detail.customer.company_name}</h2>
                <p>
                  {safeHttpUrl(detail.customer.website) ? (
                    <a href={safeHttpUrl(detail.customer.website)} target="_blank" rel="noreferrer">
                      {detail.customer.website}
                    </a>
                  ) : (
                    detail.customer.website || "无官网"
                  )}
                  　{detail.customer.country}　{detail.customer.tier || "未分级"}
                </p>
              </div>
              <button onClick={() => setDetail(null)}>关闭</button>
            </div>
            <div className="grid-2">
              <label className="field">
                <span>阶段</span>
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
                        expected_amount_usd: event.target.value ? Number(event.target.value) : null,
                      },
                    })
                  }
                />
              </label>
              <label className="field">
                <span>下一步行动</span>
                <input
                  value={detail.customer.next_action || ""}
                  onChange={(event) =>
                    setDetail({ ...detail, customer: { ...detail.customer, next_action: event.target.value } })
                  }
                />
              </label>
              <label className="field">
                <span>截止日期</span>
                <input
                  type="date"
                  value={(detail.customer.next_action_due || "").slice(0, 10)}
                  onChange={(event) =>
                    setDetail({ ...detail, customer: { ...detail.customer, next_action_due: event.target.value } })
                  }
                />
              </label>
            </div>
            <div className="btn-row" style={{ margin: "12px 0" }}>
              <button className="primary" disabled={busy} onClick={() => saveDetail()}>
                保存跟进信息
              </button>
              <button disabled={busy} onClick={() => advance(detail.customer.id)}>
                一键推进阶段
              </button>
            </div>
            <h3>沟通时间线</h3>
            <label className="field">
              <span>手动记沟通纪要</span>
              <textarea value={note} onChange={(event) => setNote(event.target.value)} />
            </label>
            <div className="btn-row" style={{ margin: "8px 0 12px" }}>
              <button disabled={busy} onClick={() => addNote()}>
                保存纪要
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
          </aside>
        </div>
      ) : null}
    </div>
  );
}
