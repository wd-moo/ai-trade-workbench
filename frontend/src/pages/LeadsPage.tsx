import { useEffect, useState } from "react";
import { useOutletContext } from "react-router-dom";
import { api } from "../api";
import { safeHttpUrl } from "../safeUrl";
import type { Contact, Lead } from "../types";

type Ctx = {
  currentProfileId?: number | null;
  profileEpoch?: number;
  openCreateCategory?: () => void;
};

const TIER_LABEL: Record<string, string> = {
  A_likely: "较可能可达",
  B_uncertain: "存疑",
  C_risky: "风险",
  invalid: "无效",
};

function emailTierText(contact?: Contact) {
  if (!contact?.email) return "未提取到";
  const tier = TIER_LABEL[contact.deliverability_tier || ""] || "存疑";
  return `${tier}（未经 SMTP 验证）`;
}

export default function LeadsPage({ embedded = false }: { embedded?: boolean }) {
  const ctx = useOutletContext<Ctx>();
  const [items, setItems] = useState<Lead[]>([]);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api.listLeads()
      .then((data) => {
        setItems(data.items);
        setActiveId((current) => current || data.items[0]?.id || null);
      })
      .catch((err: Error) => setError(err.message));
  }, [ctx.currentProfileId, ctx.profileEpoch]);

  const active = items.find((item) => item.id === activeId) || null;

  return (
    <div>
      {!embedded ? (
      <div className="page-head">
        <div>
          <h2>线索清洗与邮箱校验</h2>
          <p>多页抓取公开官网，判定商业角色并分层邮箱。邮箱只从公开页面提取，结果均未经 SMTP 验证。</p>
        </div>
      </div>
      ) : null}
      {error ? <div className="error">{error}</div> : null}
      <div className="lead-layout">
        {active ? (
          <div className="card" id="lead-detail">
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
            <div className="review-meta">
              <div>
                <span className="muted">站点状态 / 来源</span>
                <p>
                  {active.site_status || "—"} / {active.source_type || "—"}
                </p>
              </div>
              <div>
                <span className="muted">角色判定</span>
                <p>
                  {active.business_role || "unknown"}　置信度 {active.role_confidence ?? "—"}
                </p>
                <p className="muted">{active.role_reason || active.exclusion_reason || "暂无角色说明"}</p>
              </div>
            </div>
            <div>
              <span className="muted">角色证据（原文片段与来源 URL）</span>
              {(active.role_evidence || []).length === 0 ? <p className="muted">暂无角色证据。</p> : null}
              {(active.role_evidence || []).map((item, index) => (
                <p key={`${item.url}-${index}`}>
                  [{item.side}] {item.term}　{item.snippet}
                  <br />
                  {safeHttpUrl(item.url) ? (
                    <a href={safeHttpUrl(item.url)} target="_blank" rel="noreferrer">
                      {item.url}
                    </a>
                  ) : (
                    <span className="muted">{item.url}</span>
                  )}
                </p>
              ))}
            </div>
            <div style={{ marginTop: 12 }}>
              <span className="muted">抓取页面</span>
              {(active.pages || []).length === 0 ? <p className="muted">暂无多页抓取记录。旧试跑数据需重新跑流水线后才会写入 pages。</p> : null}
              {(active.pages || []).map((page) => (
                <p key={page.url}>
                  {page.status}　{page.title || "无标题"}　
                  {safeHttpUrl(page.url) ? (
                    <a href={safeHttpUrl(page.url)} target="_blank" rel="noreferrer">
                      {page.url}
                    </a>
                  ) : (
                    page.url
                  )}
                </p>
              ))}
            </div>
            <div style={{ marginTop: 12 }}>
              <span className="muted">邮箱分层（未经 SMTP 验证）</span>
              {(active.contacts || []).map((contact) => (
                <p key={contact.id}>
                  {contact.email || "无公开邮箱"}　{emailTierText(contact)}
                  <br />
                  Role：{contact.role_type || "—"}　同域：{contact.same_domain ? "是" : "否"}　来源：
                  {contact.email_source_url || "—"}
                  <br />
                  <span className="muted">{contact.verify_reason || "—"}</span>
                </p>
              ))}
            </div>
          </div>
        ) : null}
        <div className="card">
          <table className="table">
            <thead>
              <tr>
                <th>买家</th>
                <th>角色 / 过滤</th>
                <th>公开邮箱</th>
                <th>邮箱分层</th>
                <th>失败隔离</th>
              </tr>
            </thead>
            <tbody>
              {items.map((lead) => {
                const contact = (lead.contacts || []).find((item) => item.email) || lead.contacts?.[0];
                return (
                  <tr key={lead.id} className={lead.id === activeId ? "active-row" : ""} onClick={() => setActiveId(lead.id)}>
                    <td>
                      <div>{lead.company_name}</div>
                      <div className="muted">{lead.domain}</div>
                    </td>
                    <td>
                      <div>{lead.business_role || "unknown"}</div>
                      {lead.exclusion_flag && lead.exclusion_flag !== "none" ? (
                        <span className="tag warn">{lead.exclusion_flag}</span>
                      ) : (
                        <span className="tag ok">保留</span>
                      )}
                    </td>
                    <td>{contact?.email || "未提取到"}</td>
                    <td>
                      <div className="nowrap">{emailTierText(contact)}</div>
                      <div className="muted">{contact?.role_type || "—"}</div>
                    </td>
                    <td className="muted">{lead.fail_reason || "—"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {items.length === 0 ? <p className="muted">暂无线索。请先在获客流水线导入或加载试跑数据。</p> : null}
        </div>
      </div>
    </div>
  );
}
