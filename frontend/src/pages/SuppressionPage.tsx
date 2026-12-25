import { useEffect, useState } from "react";
import { useOutletContext } from "react-router-dom";
import { api } from "../api";
import ProfileContextBar from "../components/ProfileContextBar";
import type { SuppressionEntry } from "../types";

type Ctx = { currentProfileId?: number | null; profileEpoch?: number };

const REASON_LABEL: Record<string, string> = {
  unsubscribed: "退订",
  bounced: "退信",
  replied: "已回复不再自动跟进",
  competitor: "同行",
  manual_block: "人工屏蔽",
};

export default function SuppressionPage() {
  const ctx = useOutletContext<Ctx>();
  const [items, setItems] = useState<SuppressionEntry[]>([]);
  const [query, setQuery] = useState("");
  const [matchValue, setMatchValue] = useState("");
  const [reason, setReason] = useState("manual_block");
  const [note, setNote] = useState("");
  const [csvText, setCsvText] = useState("email,domain,reason,note\n");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  async function load(nextQuery = query) {
    const data = await api.listSuppression(nextQuery);
    setItems(data.items);
  }

  useEffect(() => {
    load().catch((err: Error) => setError(err.message));
  }, [ctx.currentProfileId, ctx.profileEpoch]);

  async function addEntry() {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await api.addSuppression({ match_value: matchValue, reason, note });
      setMatchValue("");
      setNote("");
      setMessage("已写入抑制名单。命中线索会标为 suppressed，并阻止生成或通过跟进。");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "新增失败");
    } finally {
      setBusy(false);
    }
  }

  async function importCsv() {
    setBusy(true);
    setError("");
    try {
      const result = await api.importSuppressionCsv(csvText);
      setMessage(`CSV 导入完成：新增 ${result.created}，更新 ${result.updated}。`);
      if (result.errors?.length) setError(result.errors.join("\n"));
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "导入失败");
    } finally {
      setBusy(false);
    }
  }

  async function remove(item: SuppressionEntry) {
    const shared = Boolean(item.shared);
    if (shared) {
      const ok = window.confirm("这是所有档案共享的抑制条目，删除后会影响所有档案。确认删除？");
      if (!ok) return;
    }
    setBusy(true);
    try {
      await api.removeSuppression(item.id, shared);
      setMessage(shared ? "已移除共享抑制条目，所有档案都会受影响。" : "已移除该抑制条目。");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "移除失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <div className="page-head">
        <div>
          <h2>抑制名单</h2>
          <p>默认只作用于当前档案。迁移后无法确定来源档案的旧条目会标为「所有档案共享」。公共邮箱域名不能整域抑制，请改按具体邮箱添加。</p>
        </div>
      </div>
      {error ? <div className="error">{error}</div> : null}
      {message ? <div className="success">{message}</div> : null}
      <ProfileContextBar />
      <div className="card">
        <div className="grid-3">
          <label className="field">
            <span>邮箱或域名</span>
            <input
              value={matchValue}
              onChange={(event) => setMatchValue(event.target.value)}
              placeholder="sales@buyer.example 或 buyer.example"
            />
          </label>
          <label className="field">
            <span>原因</span>
            <select value={reason} onChange={(event) => setReason(event.target.value)}>
              {Object.entries(REASON_LABEL).map(([id, label]) => (
                <option key={id} value={id}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>备注</span>
            <input value={note} onChange={(event) => setNote(event.target.value)} />
          </label>
        </div>
        <div className="btn-row" style={{ marginTop: 12 }}>
          <button className="primary" disabled={busy || !matchValue.trim()} onClick={() => addEntry()}>
            新增抑制
          </button>
        </div>
      </div>
      <div className="card">
        <label className="field">
          <span>批量导入 CSV（email / domain / match_type / match_value / reason / note）</span>
          <textarea value={csvText} onChange={(event) => setCsvText(event.target.value)} />
        </label>
        <div className="btn-row" style={{ marginTop: 12 }}>
          <button disabled={busy} onClick={() => importCsv()}>
            导入 CSV
          </button>
        </div>
      </div>
      <div className="card">
        <div className="btn-row" style={{ marginBottom: 12 }}>
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="搜索邮箱、域名、原因或备注"
          />
          <button onClick={() => load(query).catch((err: Error) => setError(err.message))}>搜索</button>
        </div>
        <table className="table">
          <thead>
            <tr>
              <th>类型</th>
              <th>值</th>
              <th>原因</th>
              <th>备注</th>
              <th>来源</th>
              <th>范围</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => (
              <tr key={item.id}>
                <td>{item.match_type === "email" ? "邮箱" : "域名"}</td>
                <td>{item.match_value}</td>
                <td>{REASON_LABEL[item.reason] || item.reason}</td>
                <td className="muted">{item.note || "—"}</td>
                <td className="muted">{item.source || "manual"}</td>
                <td>{item.scope_label || (item.shared ? "所有档案共享" : "仅当前档案")}</td>
                <td>
                  <button className="danger" disabled={busy} onClick={() => remove(item)}>
                    移除
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {items.length === 0 ? <p className="muted">抑制名单为空。</p> : null}
      </div>
    </div>
  );
}
