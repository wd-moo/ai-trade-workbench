import { useEffect, useState } from "react";
import { useOutletContext } from "react-router-dom";
import { api } from "../api";
import { safeHttpUrl } from "../safeUrl";
import type { PeerReviewItem } from "../types";

type Ctx = { currentProfileId?: number | null; profileEpoch?: number };

export default function PeerReviewPage({ embedded = false }: { embedded?: boolean }) {
  const ctx = useOutletContext<Ctx>();
  const [items, setItems] = useState<PeerReviewItem[]>([]);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  async function load() {
    const data = await api.peerReviewQueue();
    setItems(data.items);
    setActiveId((current) => current || data.items[0]?.lead_id || null);
  }

  useEffect(() => {
    load().catch((err: Error) => setError(err.message));
  }, [ctx.currentProfileId, ctx.profileEpoch]);

  const active = items.find((item) => item.lead_id === activeId) || null;

  async function decide(decision: "peer" | "buyer") {
    if (!active) return;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await api.decidePeerReview(active.lead_id, { decision, reason });
      setMessage(decision === "peer" ? "已确认为同行并排除。" : "已确认为买家，放行继续。");
      setReason("");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "复核失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      {!embedded ? (
      <div className="page-head">
        <div>
          <h2>疑似同行人工复核</h2>
          <p>peer_suspected 不会直接删除。请根据证据片段确认是同行并排除，或确认为买家后放行。</p>
        </div>
      </div>
      ) : null}
      {error ? <div className="error">{error}</div> : null}
      {message ? <div className="success">{message}</div> : null}
      <div className="review-layout">
        <div className="card review-list">
          {items.map((item) => (
            <button
              key={item.lead_id}
              className={item.lead_id === activeId ? "active" : ""}
              onClick={() => setActiveId(item.lead_id)}
            >
              <strong>{item.company_name}</strong>
              <span>
                {item.business_role} · {item.score ?? "—"}
              </span>
            </button>
          ))}
          {items.length === 0 ? <p className="muted">当前没有待复核的疑似同行。</p> : null}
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
                active.website
              )}
            </p>
            <p className="muted">{active.role_reason}</p>
            {(active.role_evidence || []).map((item, index) => (
              <p key={`${item.url}-${index}`}>
                [{item.side}] {item.term}　{item.snippet}
                <br />
                {safeHttpUrl(item.url) ? (
                  <a href={safeHttpUrl(item.url)} target="_blank" rel="noreferrer">
                    {item.url}
                  </a>
                ) : (
                  item.url
                )}
              </p>
            ))}
            <label className="field">
              <span>复核说明</span>
              <input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="可选，记录人工判断依据" />
            </label>
            <div className="btn-row" style={{ marginTop: 12 }}>
              <button className="danger" disabled={busy} onClick={() => decide("peer")}>
                确认为同行并排除
              </button>
              <button className="primary" disabled={busy} onClick={() => decide("buyer")}>
                确认为买家并放行
              </button>
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}
