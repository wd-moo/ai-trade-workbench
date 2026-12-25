import { useEffect, useState } from "react";
import { useOutletContext } from "react-router-dom";
import { api } from "../api";
import { safeHttpUrl } from "../safeUrl";
import type { Lead } from "../types";

type Ctx = {
  currentProfileId?: number | null;
  profileEpoch?: number;
  openCreateCategory?: () => void;
};

export default function ResearchPage({ embedded = false }: { embedded?: boolean }) {
  const ctx = useOutletContext<Ctx>();
  const [items, setItems] = useState<Lead[]>([]);
  const [error, setError] = useState("");

  useEffect(() => {
    api.listLeads()
      .then((data) => setItems(data.items.filter((lead) => lead.exclusion_flag === "none" || !lead.exclusion_flag)))
      .catch((err: Error) => setError(err.message));
  }, [ctx.currentProfileId, ctx.profileEpoch]);

  return (
    <div>
      {!embedded ? (
      <div className="page-head">
        <div>
          <h2>官网背调与分层</h2>
          <p>未配置 API Key 时使用确定性规则和官网结构化摘要，不阻塞演示。分数 0–100，并给出 A/B/C。</p>
        </div>
      </div>
      ) : null}
      {error ? <div className="error">{error}</div> : null}
      <div className="card">
        <table className="table">
          <thead>
            <tr>
              <th>买家</th>
              <th>分层</th>
              <th>分数</th>
              <th>背调摘要</th>
              <th>匹配依据</th>
            </tr>
          </thead>
          <tbody>
            {items.map((lead) => (
              <tr key={lead.id}>
                <td>
                  <div>{lead.company_name}</div>
                  {safeHttpUrl(lead.website) ? (
                    <a href={safeHttpUrl(lead.website)} target="_blank" rel="noreferrer">
                      {lead.website_title || lead.website}
                    </a>
                  ) : (
                    <span>{lead.website_title || lead.website || "—"}</span>
                  )}
                </td>
                <td>
                  <span className={`tag ${lead.tier === "A" ? "ok" : lead.tier === "C" ? "warn" : ""}`}>{lead.tier}</span>
                </td>
                <td>{lead.score ?? "—"}</td>
                <td>{lead.research?.summary || lead.website_excerpt || "—"}</td>
                <td className="muted">{lead.research?.match_reason || "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
