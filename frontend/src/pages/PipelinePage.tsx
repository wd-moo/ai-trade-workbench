import { useEffect, useState } from "react";
import { Link, useOutletContext } from "react-router-dom";
import { api } from "../api";
import EmptyProfileGuide from "../components/EmptyProfileGuide";
import { safeHttpUrl } from "../safeUrl";
import type { PipelineOverview } from "../types";

type Ctx = {
  currentProfileId?: number | null;
  profileEpoch?: number;
  openCreateCategory?: () => void;
};

const STAGE_LABEL: Record<string, string> = {
  intake: "① 抓取",
  plan: "② 清洗",
  execute: "③④ 背调写信",
  review: "⑤ 初审",
  deliver: "⑥ 人工确认",
};

export default function PipelinePage() {
  const ctx = useOutletContext<Ctx>();
  const [data, setData] = useState<PipelineOverview | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [csvText, setCsvText] = useState("");
  const [urls, setUrls] = useState("");
  const [useSearch, setUseSearch] = useState(false);
  const [runScope, setRunScope] = useState("latest");

  async function load(scope = runScope) {
    const overview = await api.pipelineOverview(scope === "latest" ? undefined : scope);
    setData(overview);
  }

  useEffect(() => {
    load().catch((err: Error) => setError(err.message));
  }, [ctx.currentProfileId, ctx.profileEpoch, runScope]);

  async function runPipeline() {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const rows = urls
        .split(/\s+/)
        .map((item) => item.trim())
        .filter(Boolean)
        .map((website) => ({ website, company_name: "" }));
      const result = await api.runPipeline({
        csv_text: csvText || undefined,
        rows,
        use_keyword_search: useSearch,
      });
      setMessage(
        `流水线已跑完：入库 ${result.stats.lead_count} 条，待确认 ${result.stats.needs_review} 条，失败隔离 ${result.stats.failed} 条。系统未发送任何邮件。`,
      );
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "流水线失败");
    } finally {
      setBusy(false);
    }
  }

  async function resume(runId: string) {
    setBusy(true);
    setError("");
    try {
      await api.resumePipeline(runId);
      setMessage("已从失败或未完成步骤断点续跑。");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "续跑失败");
    } finally {
      setBusy(false);
    }
  }

  async function loadTrial() {
    setBusy(true);
    setError("");
    try {
      await api.loadTrial();
      setMessage("已加载宝洋真实试跑数据，可直接查看审核台。");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载试跑数据失败");
    } finally {
      setBusy(false);
    }
  }

  const stats = data?.stats;
  const latest = data?.runs?.[0];

  if (data?.needs_profile || (!ctx.currentProfileId && data && !data.profile)) {
    return <EmptyProfileGuide onCreate={() => ctx.openCreateCategory?.()} />;
  }

  return (
    <div>
      <div className="page-head">
        <div>
          <h2>获客流水线</h2>
          <p>
            当前品类：{data?.profile?.name || "未选择"}。80% 流程固化，关键词与排除规则随品类切换。全过程零自动发信。
          </p>
        </div>
        <div className="btn-row">
          <button className="primary" disabled={busy} onClick={() => runPipeline()}>
            {busy ? "运行中…" : "启动全链路"}
          </button>
          <button disabled={busy} onClick={() => loadTrial()}>
            加载宝洋试跑数据
          </button>
        </div>
      </div>
      {error ? <div className="error">{error}</div> : null}
      {message ? <div className="success">{message}</div> : null}

      <div className="card">
        <h3>统计范围</h3>
        <label className="field">
          <span>默认展示最新一轮，也可查看历史轮次或全部线索</span>
          <select value={runScope} onChange={(e) => setRunScope(e.target.value)}>
            <option value="latest">最新一轮</option>
            <option value="all">全部轮次</option>
            {(data?.runs || []).map((run) => (
              <option key={run.run_id} value={run.run_id}>
                历史轮次 {run.run_id} · {run.status}
              </option>
            ))}
          </select>
        </label>
        <p className="muted">
          当前范围：{data?.run_scope === "all" ? "全部线索" : data?.selected_run_id || "最新一轮"}
        </p>
      </div>

      <div className="stat-grid">
        <div className="stat-card">
          <span>线索总数</span>
          <strong>{stats?.lead_count ?? 0}</strong>
        </div>
        <div className="stat-card">
          <span>过滤后买家</span>
          <strong>{stats?.after_filter ?? 0}</strong>
        </div>
        <div className="stat-card">
          <span>有效 MX 邮箱</span>
          <strong>{stats?.mx_ok ?? 0}</strong>
        </div>
        <div className="stat-card">
          <span>待人工确认</span>
          <strong>{stats?.needs_review ?? 0}</strong>
        </div>
      </div>

      <div className="card">
        <h3>当前企业配置与关键词</h3>
        <p>
          品类 {data?.profile?.name || "未选择"}
          {data?.profile?.company_name ? `　公司 ${data.profile.company_name}` : ""}
          {data?.profile?.website ? `　官网 ${data.profile.website}` : ""}
        </p>
        <div>
          {Object.entries(data?.profile?.keywords || {}).slice(0, 6).map(([line, words]) => (
            <span className="tag" key={line}>
              {line}: {(words || []).slice(0, 2).join(" / ")}
            </span>
          ))}
        </div>
        <p className="muted">切换顶部「当前品类 / 档案」即可更换品类与关键词。缺少公司名或市场时仍可启动流水线。</p>
      </div>

      <div className="card">
        <h3>六步状态</h3>
        <div className="stage-row">
          {["intake", "plan", "execute", "review", "deliver"].map((stage) => (
            <div className="stage-chip" key={stage}>
              <strong>{STAGE_LABEL[stage]}</strong>
              <span>
                {
                  (data?.leads || []).filter((lead) => {
                    if (stage === "deliver") {
                      return lead.last_completed_stage === "deliver" || ["approved", "rejected"].includes(lead.pipeline_status);
                    }
                    if (stage === "review") {
                      return lead.last_completed_stage === "review" || lead.pipeline_status === "needs_review";
                    }
                    if (stage === "intake") {
                      return lead.pipeline_status === "failed" || lead.last_completed_stage === "intake";
                    }
                    return lead.last_completed_stage === stage;
                  }).length
                }{" "}
                条停在此步
              </span>
            </div>
          ))}
        </div>
        <p className="muted">
          A/B/C：{stats?.tiers?.A ?? 0} / {stats?.tiers?.B ?? 0} / {stats?.tiers?.C ?? 0}　{data?.review_label || "规则初审"}拦截 {stats?.review_block ?? 0}　标记{" "}
          {stats?.review_flag ?? 0}　通过建议 {stats?.review_pass ?? 0}
        </p>
      </div>

      <div className="grid-2">
        <div className="card">
          <h3>导入公开线索</h3>
          <label className="field">
            <span>CSV（company_name, website, country）</span>
            <textarea value={csvText} onChange={(e) => setCsvText(e.target.value)} placeholder="company_name,website,country" />
          </label>
          <label className="field" style={{ marginTop: 10 }}>
            <span>或粘贴官网 URL，每行一个</span>
            <textarea value={urls} onChange={(e) => setUrls(e.target.value)} placeholder="https://example-buyer.com" />
          </label>
          <label className="check-line">
            <input type="checkbox" checked={useSearch} onChange={(e) => setUseSearch(e.target.checked)} />
            同时按当前档案关键词做公开网页搜索
          </label>
        </div>
        <div className="card">
          <h3>最近任务</h3>
          {latest ? (
            <>
              <p>
                任务 {latest.run_id}　状态 <span className="tag">{latest.status}</span>
              </p>
              <p className="muted">{latest.error_message || "单条官网超时、无邮箱或接口异常会被隔离，不会中断整批。"}</p>
              <div className="btn-row">
                <button disabled={busy} onClick={() => resume(latest.run_id)}>
                  断点续跑
                </button>
                <Link className="btn" to="/review">
                  打开待确认开发信
                </Link>
              </div>
            </>
          ) : (
            <p className="muted">还没有流水线任务。可先加载试跑数据，或导入真实官网后启动。</p>
          )}
        </div>
      </div>

      <div className="card">
        <h3>任务与失败原因</h3>
        <table className="table">
          <thead>
            <tr>
              <th>公司</th>
              <th>步骤</th>
              <th>状态</th>
              <th>分层</th>
              <th>失败原因</th>
            </tr>
          </thead>
          <tbody>
            {(data?.leads || []).map((lead) => (
              <tr key={lead.id}>
                <td>
                  <div>{lead.company_name}</div>
                  {safeHttpUrl(lead.website) ? (
                    <a href={safeHttpUrl(lead.website)} target="_blank" rel="noreferrer">
                      {lead.website}
                    </a>
                  ) : (
                    <span className="muted">{lead.website || "—"}</span>
                  )}
                </td>
                <td>{(lead.last_completed_stage && STAGE_LABEL[lead.last_completed_stage]) || lead.last_completed_stage || "intake"}</td>
                <td>{lead.pipeline_status}</td>
                <td>{lead.tier || "unrated"}</td>
                <td className="muted">{lead.fail_reason || (lead.exclusion_flag !== "none" ? lead.exclusion_flag : "—")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
