import { useEffect, useState } from "react";
import { Link, useOutletContext } from "react-router-dom";
import { api } from "../api";
import CollapsibleSection from "../components/CollapsibleSection";
import ProfileContextBar from "../components/ProfileContextBar";
import { safeHttpUrl } from "../safeUrl";
import type { AcquisitionChannel, PipelineOverview, Profile, StepResult } from "../types";

type Ctx = {
  profiles?: Profile[];
  currentProfileId?: number | null;
  profileEpoch?: number;
  openCreateCategory?: () => void;
  refreshDash?: () => Promise<void>;
};

const STAGE_LABEL: Record<string, string> = {
  intake: "① 抓取",
  plan: "② 清洗",
  research: "③ 背调",
  execute: "④ 草稿",
  review: "⑤ 初审",
  deliver: "⑥ 人工确认",
};

const STEPS = [
  { key: "collect", no: "①", title: "搜集 / 导入线索", desc: "关键词搜索、手动网址或 CSV，写入线索池" },
  { key: "clean", no: "②", title: "线索清洗与邮箱校验", desc: "抓取官网、判定角色、提取邮箱并做 MX 校验" },
  { key: "research", no: "③", title: "背调与 A/B/C 分级", desc: "只做背调与分级，不生成开发信" },
  { key: "draft", no: "④", title: "生成开发信草稿", desc: "未背调的线索会先自动补背调；草稿须人工确认" },
] as const;

type StepState = { busy: boolean; ok?: string; err?: string };

function describe(step: string, r: StepResult): string {
  if (step === "collect") {
    const imp = r.imported;
    return `新增 ${imp?.created ?? 0} 条，重复 ${imp?.duplicates ?? 0} 条${(imp?.input_count ?? 0) === 0 ? "（搜索未返回结果）" : ""}`;
  }
  const extra = r.auto_prepared ? `，其中 ${r.auto_prepared} 条已自动补做前置步骤` : "";
  return `处理 ${r.processed ?? 0} 条，跳过 ${r.skipped ?? 0} 条，失败 ${r.failed ?? 0} 条${extra}`;
}

export default function PipelinePage() {
  const ctx = useOutletContext<Ctx>();
  const [data, setData] = useState<PipelineOverview | null>(null);
  const [channels, setChannels] = useState<AcquisitionChannel[]>([]);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [keywords, setKeywords] = useState("");
  const [market, setMarket] = useState("");
  const [csvText, setCsvText] = useState("");
  const [urls, setUrls] = useState("");
  const [linked, setLinked] = useState<number | null>(null);
  const [runScope, setRunScope] = useState("latest");
  const [steps, setSteps] = useState<Record<string, StepState>>({});

  async function load(scope = runScope, profileId = linked) {
    setData(await api.pipelineOverview(scope === "latest" ? undefined : scope, profileId));
  }

  function selectLinked(next: number | null) {
    setLinked(next);
    setRunScope("latest");
    setData(null);
    setSteps({});
    setError("");
    setMessage("");
  }

  useEffect(() => {
    let cancelled = false;
    api
      .pipelineOverview(runScope === "latest" ? undefined : runScope, linked)
      .then((res) => {
        if (!cancelled) setData(res);
      })
      .catch((err: Error) => {
        if (!cancelled) setError(err.message);
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentProfileId, ctx.profileEpoch, linked, runScope]);

  useEffect(() => {
    api.pipelineChannels().then((r) => setChannels(r.items)).catch(() => undefined);
  }, []);

  const linkedProfile =
    linked !== null
      ? (data?.profile?.id === linked ? data.profile : null) ||
        (ctx.profiles || []).find((item) => item.id === linked) ||
        null
      : null;
  const linkedKeywords = linkedProfile
    ? Object.values(linkedProfile.keywords || {})
        .flat()
        .map((word) => String(word || "").trim())
        .filter(Boolean)
    : [];
  const hasLinkedKeywords = linkedKeywords.length > 0;
  const hasManualInput = Boolean(keywords.trim() || urls.trim() || csvText.trim());
  const useProfileKeywords = Boolean(
    linked !== null && hasLinkedKeywords && !keywords.trim() && !urls.trim() && !csvText.trim(),
  );
  const hasInput = hasManualInput || Boolean(linked !== null && hasLinkedKeywords);
  const emptyMsg =
    linked !== null && !hasLinkedKeywords
      ? "所关联的产品档案尚未配置关键词，请至少输入关键词、网址或 CSV 之一，再启动获客"
      : "请至少输入关键词、网址或 CSV 之一，再启动获客";
  const linkedHint =
    linked === null
      ? "未关联时自动使用「快速获客」工作档案，请在下方输入关键词、网址或 CSV"
      : hasLinkedKeywords
        ? `已关联档案含 ${linkedKeywords.length} 个关键词：留空关键词可直接用该档案关键词启动，也可手填覆盖，并应用其排除规则与卖点`
        : "该档案尚未配置关键词，请在下方输入关键词、网址或 CSV（仍会应用该档案的排除规则与卖点）";

  function inputPayload() {
    return {
      profile_id: linked ?? undefined,
      keywords: keywords.trim() || undefined,
      target_market: market.trim() || undefined,
      urls: urls.split(/\s+/).map((item) => item.trim()).filter(Boolean),
      csv_text: csvText.trim() || undefined,
      use_keyword_search: useProfileKeywords || undefined,
    };
  }

  function scopeRunId(): string | undefined {
    if (runScope === "all") return "all";
    if (runScope === "latest") {
      if (linked !== null && data?.profile?.id !== linked) return undefined;
      return data?.selected_run_id || undefined;
    }
    return runScope;
  }

  async function afterRun(nextScope = runScope) {
    await ctx.refreshDash?.();
    await load(nextScope, linked);
  }

  async function runStep(key: string) {
    setError("");
    setMessage("");
    if (key === "collect" && !hasInput) {
      setSteps((s) => ({ ...s, collect: { busy: false, err: emptyMsg } }));
      return;
    }
    setSteps((s) => ({ ...s, [key]: { busy: true } }));
    try {
      const payload =
        key === "collect"
          ? inputPayload()
          : { profile_id: linked ?? undefined, run_id: scopeRunId() };
      const result = await api.pipelineStep(key, payload);
      setSteps((s) => ({ ...s, [key]: { busy: false, ok: describe(key, result) } }));
      const nextScope = key === "collect" && result.run_id ? result.run_id : runScope;
      if (nextScope !== runScope) setRunScope(nextScope);
      await afterRun(nextScope);
    } catch (err) {
      setSteps((s) => ({ ...s, [key]: { busy: false, err: err instanceof Error ? err.message : "步骤失败" } }));
    }
  }

  async function runPipeline() {
    setError("");
    setMessage("");
    if (!hasInput) {
      setError(emptyMsg);
      return;
    }
    setBusy(true);
    try {
      const p = inputPayload();
      const result = await api.runPipeline({
        profile_id: p.profile_id,
        keywords: p.keywords,
        target_market: p.target_market,
        urls: p.urls,
        csv_text: p.csv_text,
        use_keyword_search: p.use_keyword_search,
      });
      setMessage(
        `全链路已跑完：入库 ${result.stats.lead_count} 条，待确认 ${result.stats.needs_review} 条，失败隔离 ${result.stats.failed} 条。系统未发送任何邮件。`,
      );
      await afterRun();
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
      setMessage("已加载保洋真实试跑数据，可直接查看审核台。");
      await afterRun();
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载试跑数据失败");
    } finally {
      setBusy(false);
    }
  }

  const stats = data?.stats;
  const latest = data?.runs?.[0];
  const anyBusy = busy || Object.values(steps).some((s) => s.busy);

  return (
    <div>
      <div className="page-head">
        <div>
          <h2>快速获客</h2>
          <p>输入几个关键词即可开始，无需先建产品档案。需要更精准时再关联产品档案。全过程零自动发信。</p>
        </div>
        <div className="btn-row">
          <button className="primary" disabled={anyBusy} onClick={() => runPipeline()}>
            {busy ? "运行中…" : "一键全链路"}
          </button>
        </div>
      </div>
      {error ? <div className="error">{error}</div> : null}
      {message ? <div className="success">{message}</div> : null}

      <ProfileContextBar
        label="关联产品档案（精准模式，可选）"
        value={linked}
        onSelect={selectLinked}
        noneLabel="不关联（快速模式）"
        hint={linkedHint}
      />

      <div className="card">
        <h3>获客途径与输入</h3>
        <div className="channel-grid" style={{ marginBottom: 12 }}>
          {channels.map((ch) => (
            <div key={ch.key} className={`channel-card ${ch.status === "pending" ? "disabled" : ""}`}>
              <strong>{ch.label}</strong>{" "}
              {ch.status === "pending" ? <span className="tag warn">待接入</span> : <span className="tag ok">可用</span>}
              <p className="muted">{ch.note}</p>
            </div>
          ))}
        </div>
        <div className="grid-2">
          <label className="field">
            <span>关键词（逗号或换行分隔）→ 网页搜索</span>
            <textarea value={keywords} onChange={(e) => setKeywords(e.target.value)} placeholder="inflatable pool importer, pool float distributor" />
          </label>
          <label className="field">
            <span>目标市场 / 地区（可选）</span>
            <input value={market} onChange={(e) => setMarket(e.target.value)} placeholder="United States" />
          </label>
          <label className="field">
            <span>手动网址，每行一个</span>
            <textarea value={urls} onChange={(e) => setUrls(e.target.value)} placeholder="https://example-buyer.com" />
          </label>
          <label className="field">
            <span>CSV 批量导入（company_name, website, country）</span>
            <textarea value={csvText} onChange={(e) => setCsvText(e.target.value)} placeholder="company_name,website,country" />
          </label>
        </div>
      </div>

      <div className="card">
        <h3>分步执行</h3>
        <p className="muted">每一步都可以单独启动，对「统计范围」所选线索生效（默认最新一轮）。</p>
        <div className="step-grid">
          {STEPS.map((step) => {
            const state = steps[step.key] || { busy: false };
            return (
              <div className="step-card" key={step.key}>
                <strong>
                  {step.no} {step.title}
                </strong>
                <span className="muted">{step.desc}</span>
                <button disabled={anyBusy} onClick={() => runStep(step.key)}>
                  {state.busy ? "运行中…" : `运行步骤 ${step.no}`}
                </button>
                {state.ok ? <div className="success">{state.ok}</div> : null}
                {state.err ? <div className="error">{state.err}</div> : null}
              </div>
            );
          })}
        </div>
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

      <CollapsibleSection title="统计范围" summary={`当前：${data?.run_scope === "all" ? "全部线索" : data?.selected_run_id || "最新一轮"}`}>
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
      </CollapsibleSection>

      <CollapsibleSection title="流程阶段统计" summary={`A/B/C：${stats?.tiers?.A ?? 0} / ${stats?.tiers?.B ?? 0} / ${stats?.tiers?.C ?? 0}`}>
        <div className="stage-row">
          {["intake", "plan", "research", "execute", "review", "deliver"].map((stage) => (
            <div className="stage-chip" key={stage}>
              <strong>{STAGE_LABEL[stage]}</strong>
              <span>{(data?.leads || []).filter((lead) => (lead.last_completed_stage || "intake") === stage).length} 条停在此步</span>
            </div>
          ))}
        </div>
        <p className="muted">
          {data?.review_label || "规则初审"}拦截 {stats?.review_block ?? 0}　标记 {stats?.review_flag ?? 0}　通过建议 {stats?.review_pass ?? 0}
        </p>
      </CollapsibleSection>

      <CollapsibleSection title="当前档案与关键词" summary={data?.profile?.name || "未关联档案"}>
        <p>
          品类 {data?.profile?.name || "未选择"}
          {data?.profile?.company_name ? `　公司 ${data.profile.company_name}` : ""}
        </p>
        <div>
          {Object.entries(data?.profile?.keywords || {}).slice(0, 6).map(([line, words]) => (
            <span className="tag" key={line}>
              {line}: {(words || []).slice(0, 2).join(" / ")}
            </span>
          ))}
        </div>
      </CollapsibleSection>

      <CollapsibleSection title="运行记录" summary={latest ? `最近：${latest.run_id} · ${latest.status}` : "暂无任务"}>
        <div className="btn-row">
          <button disabled={anyBusy} onClick={() => loadTrial()}>
            加载保洋试跑数据
          </button>
          {latest ? (
            <>
              <button disabled={anyBusy} onClick={() => resume(latest.run_id)}>
                断点续跑
              </button>
              <Link className="btn" to="/review">
                打开待确认开发信
              </Link>
            </>
          ) : null}
        </div>
        {latest ? <p className="muted">{latest.error_message || "单条官网超时、无邮箱或接口异常会被隔离，不会中断整批。"}</p> : null}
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
      </CollapsibleSection>
    </div>
  );
}
