import { useEffect, useState } from "react";
import { useOutletContext } from "react-router-dom";
import { api } from "../api";
import type { Lead } from "../types";

type Ctx = { currentProfileId?: number | null; profileEpoch?: number };

export default function LeadsPage() {
  const ctx = useOutletContext<Ctx>();
  const [items, setItems] = useState<Lead[]>([]);
  const [error, setError] = useState("");

  useEffect(() => {
    api.listLeads()
      .then((data) => setItems(data.items))
      .catch((err: Error) => setError(err.message));
  }, [ctx.currentProfileId, ctx.profileEpoch]);

  return (
    <div>
      <div className="page-head">
        <div>
          <h2>线索清洗与邮箱校验</h2>
          <p>按域名去重，过滤黄页、平台和中国同行。邮箱只从买家官网公开页面提取，并记录格式与 MX 校验原因。</p>
        </div>
      </div>
      {error ? <div className="error">{error}</div> : null}
      <div className="card">
        <table className="table">
          <thead>
            <tr>
              <th>买家</th>
              <th>过滤</th>
              <th>公开邮箱</th>
              <th>MX / 校验</th>
              <th>原因</th>
              <th>失败隔离</th>
            </tr>
          </thead>
          <tbody>
            {items.map((lead) => {
              const contact = (lead.contacts || []).find((item) => item.email) || lead.contacts?.[0];
              return (
                <tr key={lead.id}>
                  <td>
                    <div>{lead.company_name}</div>
                    <div className="muted">{lead.domain}</div>
                    <div className="muted">{lead.country || "国家待官网核对"}</div>
                  </td>
                  <td>
                    {lead.exclusion_flag && lead.exclusion_flag !== "none" ? (
                      <span className="tag warn">{lead.exclusion_flag}</span>
                    ) : (
                      <span className="tag ok">保留</span>
                    )}
                    <div className="muted">{lead.exclusion_reason}</div>
                  </td>
                  <td>{contact?.email || "未提取到"}</td>
                  <td>
                    <div>{contact?.mx_status || "unchecked"}</div>
                    <div className="muted">{contact?.verify_status || "not_found"}</div>
                  </td>
                  <td className="muted">{contact?.verify_reason || "—"}</td>
                  <td className="muted">{lead.fail_reason || "—"}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {items.length === 0 ? <p className="muted">暂无线索。请先在获客流水线导入或加载试跑数据。</p> : null}
      </div>
    </div>
  );
}
