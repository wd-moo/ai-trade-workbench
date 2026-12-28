import { useEffect, useState } from "react";
import { useOutletContext, useSearchParams } from "react-router-dom";
import { api } from "../api";
import CollapsibleSection from "../components/CollapsibleSection";
import ProfileContextBar from "../components/ProfileContextBar";
import { ALL_CHANNEL_FILTER_OPTIONS, DEDUP_LABEL_MAP, profileLinkedCount } from "../constants";
import { profileTitle } from "../profileLabel";
import { safeHttpUrl } from "../safeUrl";
import type { Lead, Profile } from "../types";
import LeadsPage from "./LeadsPage";
import PeerReviewPage from "./PeerReviewPage";
import ResearchPage from "./ResearchPage";

type Ctx = {
  profiles?: Profile[];
  currentProfileId?: number | null;
  profileEpoch?: number;
};

const TABS = [
  { key: "all", label: "全部线索" },
  { key: "clean", label: "清洗与邮箱校验" },
  { key: "peer", label: "疑似同行复核" },
  { key: "research", label: "背调与 A/B/C 分级" },
] as const;

export const CHANNEL_OPTIONS = ALL_CHANNEL_FILTER_OPTIONS;

function AllLeadsTab() {
  const ctx = useOutletContext<Ctx>() || {};
  const profiles = ctx.profiles || [];
  const [items, setItems] = useState<Lead[]>([]);
  const [profileFilter, setProfileFilter] = useState<string>("all");
  const [tier, setTier] = useState("");
  const [channel, setChannel] = useState("");
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const filters = {
    profile_id: profileFilter,
    tier: tier || undefined,
    channel: channel || undefined,
    status: status || undefined,
    run_id: "all",
  };

  useEffect(() => {
    api
      .listLeads(filters)
      .then((data) => setItems(data.items))
      .catch((err: Error) => setError(err.message));
  }, [ctx.currentProfileId, ctx.profileEpoch, profileFilter, tier, channel, status]);

  async function exportAs(format: "csv" | "xlsx") {
    setBusy(true);
    setError("");
    try {
      await api.downloadExport("leads", format, filters);
    } catch (err) {
      setError(err instanceof Error ? err.message : "导出失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      {error ? <div className="error">{error}</div> : null}
      <div className="card">
        <div className="btn-row" style={{ alignItems: "flex-end" }}>
          <label className="field" style={{ minWidth: 210 }}>
            <span>客户画像</span>
            <select value={profileFilter} onChange={(e) => setProfileFilter(e.target.value)}>
              <option value="all">全部客户画像</option>
              {profiles.map((p) => (
                <option key={p.id} value={String(p.id)}>
                  {profileTitle(p)}（{profileLinkedCount(p)}）
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>来源数据源</span>
            <select value={channel} onChange={(e) => setChannel(e.target.value)}>
              <option value="">全部数据源</option>
              {CHANNEL_OPTIONS.map((opt) => (
                <option key={opt.key} value={opt.key}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>分级</span>
            <select value={tier} onChange={(e) => setTier(e.target.value)}>
              <option value="">全部</option>
              <option value="A">A</option>
              <option value="B">B</option>
              <option value="C">C</option>
              <option value="excluded">已排除</option>
            </select>
          </label>
          <label className="field">
            <span>状态</span>
            <select value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="">全部</option>
              <option value="new">新线索</option>
              <option value="needs_review">待确认</option>
              <option value="approved">已通过</option>
              <option value="excluded">已排除</option>
              <option value="failed">失败</option>
            </select>
          </label>
          <button disabled={busy} onClick={() => exportAs("csv")}>
            导出 CSV
          </button>
          <button disabled={busy} onClick={() => exportAs("xlsx")}>
            导出 Excel
          </button>
        </div>
        <p className="muted" style={{ marginTop: 8 }}>
          导出的是当前筛选结果。CSV 为 UTF-8 带 BOM，可直接用 Excel 打开。
        </p>
        <table className="ecs-table" style={{ marginTop: 10 }}>
          <thead>
            <tr>
              <th>买家公司</th>
              <th>关联客户画像</th>
              <th>去重状态 / 来源</th>
              <th>国家</th>
              <th>邮箱 / MX</th>
              <th>分级</th>
              <th>流程状态</th>
            </tr>
          </thead>
          <tbody>
            {items.length === 0 ? (
              <tr>
                <td colSpan={7} className="muted" style={{ textAlign: "center", padding: "28px 16px" }}>
                  暂无线索。去「找客户」选择客户画像或输入关键词即可开始。
                </td>
              </tr>
            ) : null}
            {items.map((lead) => {
              const contact = (lead.contacts || []).find((c) => c.email) || lead.contacts?.[0];
              const dMeta = lead.dedup_status ? DEDUP_LABEL_MAP[lead.dedup_status] : null;
              return (
                <tr key={lead.id}>
                  <td>
                    <div style={{ fontWeight: 600 }}>{lead.company_name}</div>
                    {safeHttpUrl(lead.website) ? (
                      <a href={safeHttpUrl(lead.website)} target="_blank" rel="noreferrer">
                        {lead.website}
                      </a>
                    ) : (
                      <span className="muted">{lead.website || "—"}</span>
                    )}
                  </td>
                  <td>
                    {(lead.profile_names || []).length > 0 ? (
                      (lead.profile_names || []).map((pn, i) => (
                        <span className="profile-badge" key={`${pn}-${i}`}>
                          {pn}
                        </span>
                      ))
                    ) : (
                      <span className="muted">未关联画像</span>
                    )}
                  </td>
                  <td>
                    <span className="tag" title={lead.source_note || ""}>
                      {lead.acquisition_channel_label || "未知来源"}
                    </span>
                    {dMeta ? <span className={dMeta.className}>{dMeta.label}</span> : null}
                    {lead.multi_source_verified ? (
                      <span className={DEDUP_LABEL_MAP.multi_source_verified.className}>
                        {DEDUP_LABEL_MAP.multi_source_verified.label}
                      </span>
                    ) : null}
                  </td>
                  <td>{lead.country || "—"}</td>
                  <td>
                    {lead.email || contact?.email || "—"}
                    {contact?.email && contact?.mx_status ? (
                      <span className="muted"> · {contact.mx_status}</span>
                    ) : null}
                  </td>
                  <td>{lead.tier || "—"}</td>
                  <td>{lead.status || lead.pipeline_status}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export default function LeadPoolPage() {
  const [params, setParams] = useSearchParams();
  const raw = params.get("tab") || "all";
  const tab = TABS.some((item) => item.key === raw) ? raw : "all";

  return (
    <div>
      <div className="page-head">
        <div>
          <h2>客户线索池</h2>
          <p>所有数据源发现的线索汇总于此：清洗与邮箱校验、同行复核、背调分级均在上方标签页内完成。</p>
        </div>
      </div>
      {tab !== "all" ? <ProfileContextBar /> : null}
      <div className="pool-tabs" role="tablist">
        {TABS.map((item) => (
          <button
            key={item.key}
            type="button"
            role="tab"
            aria-selected={tab === item.key}
            className={`pool-tab ${tab === item.key ? "active" : ""}`}
            onClick={() => setParams(item.key === "all" ? {} : { tab: item.key })}
          >
            {item.label}
          </button>
        ))}
      </div>
      {tab === "all" ? <AllLeadsTab /> : null}
      {tab === "clean" ? <LeadsPage embedded /> : null}
      {tab === "peer" ? <PeerReviewPage embedded /> : null}
      {tab === "research" ? <ResearchPage embedded /> : null}
      <CollapsibleSection title="说明" summary="邮箱与合规">
        <p className="muted">邮箱只从公开页面提取，均未经 SMTP 验证；系统不会自动发送任何邮件。</p>
      </CollapsibleSection>
    </div>
  );
}
