import { useEffect, useState } from "react";
import { useOutletContext } from "react-router-dom";
import { api } from "../api";
import type { SuppressionEntry } from "../types";

type Ctx = { currentProfileId?: number | null; profileEpoch?: number };

const REASON_LABEL: Record<string, string> = {
  unsubscribed: "客户退订",
  bounced: "硬退信 / 无效邮箱",
  replied: "已回复（停止自动跟进）",
  competitor: "同行工厂 / 竞争对手",
  manual_block: "人工拉黑屏蔽",
};

export default function SuppressionPage({ embedded = false }: { embedded?: boolean }) {
  const ctx = useOutletContext<Ctx>() || {};
  const [items, setItems] = useState<SuppressionEntry[]>([]);
  const [query, setQuery] = useState("");
  const [matchValue, setMatchValue] = useState("");
  const [reason, setReason] = useState("manual_block");
  const [note, setNote] = useState("");
  const [csvText, setCsvText] = useState("email,domain,reason,note\n");
  const [uploadFile, setUploadFile] = useState<File | null>(null);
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
      setMessage("已加入退订黑名单。后续找客户、数据导入与开发信生成命中该记录时将自动跳过。");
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
    setMessage("");
    try {
      const result = uploadFile
        ? await api.importSuppressionFile(uploadFile)
        : await api.importSuppressionCsv(csvText);
      setMessage(`黑名单导入完成：新增 ${result.created} 条，更新 ${result.updated} 条。`);
      setUploadFile(null);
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
      const ok = window.confirm(
        "这是全局共享的退订黑名单条目，移除后会影响所有客户画像。确认移除？",
      );
      if (!ok) return;
    }
    setBusy(true);
    try {
      await api.removeSuppression(item.id, shared);
      setMessage(
        shared ? "已移除全局共享黑名单条目。" : "已从退订黑名单中移除该条目。",
      );
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "移除失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      {!embedded ? (
        <div className="page-head">
          <div>
            <h2>退订黑名单</h2>
            <p>
              集中管理客户退订、退信、已回复与同行屏蔽名单。找客户与导入时命中黑名单将自动标记「黑名单已跳过」。公共免费邮箱域名不支持整域拉黑，请按具体邮箱地址添加。
            </p>
          </div>
        </div>
      ) : null}

      {error ? <div className="error">{error}</div> : null}
      {message ? <div className="success">{message}</div> : null}

      <div className="grid-2">
        <div className="card">
          <h3>手动添加退订 / 屏蔽项</h3>
          <div className="grid-2">
            <label className="field">
              <span>邮箱或企业域名</span>
              <input
                value={matchValue}
                onChange={(event) => setMatchValue(event.target.value)}
                placeholder="sales@buyer.example 或 buyer.example"
              />
            </label>
            <label className="field">
              <span>屏蔽原因</span>
              <select value={reason} onChange={(event) => setReason(event.target.value)}>
                {Object.entries(REASON_LABEL).map(([id, label]) => (
                  <option key={id} value={id}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <label className="field" style={{ marginTop: 10 }}>
            <span>备注说明（选填）</span>
            <input
              value={note}
              onChange={(event) => setNote(event.target.value)}
              placeholder="例如：客户邮件要求不再联系 / 同行竞争工厂"
            />
          </label>
          <div className="btn-row" style={{ marginTop: 12 }}>
            <button
              type="button"
              className="primary"
              disabled={busy || !matchValue.trim()}
              onClick={addEntry}
            >
              加入退订黑名单
            </button>
          </div>
        </div>

        <div className="card">
          <h3>批量导入黑名单（CSV）</h3>
          <label className="field">
            <span>选择本地 CSV 文件（或直接在下方粘贴 CSV 文本）</span>
            <input
              type="file"
              accept=".csv,text/csv"
              onChange={(e) => setUploadFile(e.target.files?.[0] || null)}
            />
          </label>
          <label className="field" style={{ marginTop: 8 }}>
            <span>CSV 文本（表头：email,domain,reason,note）</span>
            <textarea
              value={csvText}
              onChange={(event) => setCsvText(event.target.value)}
              style={{ minHeight: 72 }}
            />
          </label>
          <div className="btn-row" style={{ marginTop: 10 }}>
            <button type="button" disabled={busy} onClick={importCsv}>
              {uploadFile ? `上传导入 ${uploadFile.name}` : "批量导入 CSV"}
            </button>
          </div>
        </div>
      </div>

      <div className="card" style={{ padding: 0, overflow: "hidden" }}>
        <div className="ecs-toolbar" style={{ padding: "12px 16px 0" }}>
          <div className="ecs-toolbar-left">
            <input
              style={{ minWidth: 260 }}
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") load(query).catch((err: Error) => setError(err.message));
              }}
              placeholder="搜索邮箱、域名、原因或备注…"
            />
            <button
              type="button"
              onClick={() => load(query).catch((err: Error) => setError(err.message))}
            >
              查询
            </button>
          </div>
          <div className="ecs-toolbar-right">
            <span className="muted" style={{ fontSize: 12 }}>
              共 {items.length} 条退订黑名单记录
            </span>
          </div>
        </div>

        <div style={{ overflowX: "auto", marginTop: 10 }}>
          <table className="ecs-table">
            <thead>
              <tr>
                <th>匹配类型</th>
                <th>邮箱 / 域名</th>
                <th>原因</th>
                <th>备注</th>
                <th>来源</th>
                <th>生效范围</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {items.length === 0 ? (
                <tr>
                  <td colSpan={7} style={{ textAlign: "center", padding: "30px 16px" }}>
                    <span className="muted">当前退订黑名单为空。</span>
                  </td>
                </tr>
              ) : (
                items.map((item) => (
                  <tr key={item.id}>
                    <td>{item.match_type === "email" ? "邮箱地址" : "企业域名"}</td>
                    <td style={{ fontWeight: 600 }}>{item.match_value}</td>
                    <td>
                      <span className="dedup-tag dedup-suppressed">
                        {REASON_LABEL[item.reason] || item.reason}
                      </span>
                    </td>
                    <td className="muted">{item.note || "—"}</td>
                    <td className="muted">{item.source || "manual"}</td>
                    <td>
                      {item.shared
                        ? "全部客户画像共享"
                        : (item.scope_label || "当前客户画像").replace(/档案/g, "客户画像")}
                    </td>
                    <td>
                      <button
                        type="button"
                        className="ecs-op-link danger-link"
                        disabled={busy}
                        onClick={() => remove(item)}
                      >
                        移除
                      </button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
