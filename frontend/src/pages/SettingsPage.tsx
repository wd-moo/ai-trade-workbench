import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import CollapsibleSection from "../components/CollapsibleSection";
import { GOSOM_TRUSTED_DIRECTORY_HINT } from "../constants";
import type {
  GoogleMapsConfig,
  LocalCliScan,
  LocalCliTestResult,
  ModuleConfigItem,
  PromptTemplate,
  Settings,
  WebAiTarget,
} from "../types";

type CanonicalAiMode = "A" | "B" | "C";

function normalizeAiMode(mode?: string | null): CanonicalAiMode {
  if (mode === "B") return "B";
  if (mode === "C" || mode === "local_cli") return "C";
  return "A";
}

function statusText(status?: string): string {
  return (
    (
      {
        ready: "已发现",
        missing: "未安装",
        untrusted: "路径不可信",
        desktop_only: "仅桌面版",
        not_runnable: "暂不可用",
      } as Record<string, string>
    )[status || ""] || "未知"
  );
}

function statusTagClass(status?: string): string {
  return status === "ready" ? "ok" : status === "untrusted" ? "conflict" : "warn";
}

function sourceText(source?: string): string {
  return (
    (
      {
        custom: "自定义路径",
        PATH: "PATH",
        shell_path: "登录 shell PATH",
        common_dir: "常见安装目录",
        codex_app: "Codex 桌面版内置",
      } as Record<string, string>
    )[source || ""] ||
    source ||
    "—"
  );
}

function shellText(scan: LocalCliScan | null): string {
  const h = scan?.shell_hydration;
  if (!h) return "未扫描";
  if (h.ok) return `${h.shell}，读取到 ${h.segments} 个目录`;
  return `未使用：${h.reason}`;
}

const API_PROVIDER_LABELS: Record<string, string> = {
  serper: "Serper (Google Maps API)",
  serpapi: "SerpApi (Google Maps)",
  dataforseo: "DataForSEO Maps",
};

export default function SettingsPage() {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [gmaps, setGmaps] = useState<GoogleMapsConfig | null>(null);
  const [modules, setModules] = useState<ModuleConfigItem[]>([]);
  const [templates, setTemplates] = useState<PromptTemplate[]>([]);
  const [activeCode, setActiveCode] = useState("P1");

  // AI 模式详细配置右侧抽屉
  const [aiDrawerMode, setAiDrawerMode] = useState<CanonicalAiMode | null>(null);

  // 所有密钥与密码输入框仅暂存用户输入，保存后立即清空，绝不回显明文
  const [apiKey, setApiKey] = useState("");
  const [serperKeyInput, setSerperKeyInput] = useState("");
  const [serpapiKeyInput, setSerpapiKeyInput] = useState("");
  const [dfsLoginInput, setDfsLoginInput] = useState("");
  const [dfsPasswordInput, setDfsPasswordInput] = useState("");

  // Google Maps 路由与免费额度估算上限本地编辑态
  const [freeFirstEnabled, setFreeFirstEnabled] = useState(true);
  const [apiOrder, setApiOrder] = useState<string[]>(["serper", "serpapi", "dataforseo"]);
  const [serperQuotaLimit, setSerperQuotaLimit] = useState<number>(2500);
  const [serpapiQuotaLimit, setSerpapiQuotaLimit] = useState<number>(500);
  const [gosomCliPath, setGosomCliPath] = useState("");
  const [noiseDomainsText, setNoiseDomainsText] = useState("");

  const [error, setError] = useState("");
  const [ok, setOk] = useState("");
  const [busy, setBusy] = useState(false);
  const [scan, setScan] = useState<LocalCliScan | null>(null);
  const clis = scan?.items || [];
  const [cliTests, setCliTests] = useState<Record<string, LocalCliTestResult | "running">>({});

  function syncGmapsLocalState(cfg: GoogleMapsConfig, st: Settings) {
    setGmaps(cfg);
    const prio = cfg.priority || cfg.gmaps_provider_priority || [];
    setFreeFirstEnabled(prio.length === 0 || prio[0] === "free_first");
    const extractedApis = prio.filter((p) =>
      ["serper", "serpapi", "dataforseo"].includes(p),
    );
    for (const def of ["serper", "serpapi", "dataforseo"]) {
      if (!extractedApis.includes(def)) extractedApis.push(def);
    }
    setApiOrder(extractedApis);
    setSerperQuotaLimit(cfg.quota_limits?.serper ?? cfg.free_quota_defaults?.serper ?? 2500);
    setSerpapiQuotaLimit(cfg.quota_limits?.serpapi ?? cfg.free_quota_defaults?.serpapi ?? 500);
    setGosomCliPath(st.gmaps_scraper_cli_path || "");
  }

  async function scanClis(refresh = false) {
    try {
      setScan(await api.listLocalClis(refresh));
    } catch {
      /* 发布环境禁用本机 CLI 时静默跳过扫描 */
    }
  }

  async function testCli(id: string) {
    setCliTests((prev) => ({ ...prev, [id]: "running" }));
    try {
      const res = await api.testLocalCli(id, settings?.local_cli_model || "");
      setCliTests((prev) => ({ ...prev, [id]: res }));
    } catch (err) {
      setCliTests((prev) => ({
        ...prev,
        [id]: { ok: false, cli: id, elapsed_ms: 0, output: "", error: (err as Error).message },
      }));
    }
  }

  async function reload() {
    const [st, gmapsCfg, tpls, modRes] = await Promise.all([
      api.getSettings(),
      api.getGoogleMapsSettings(),
      api.listTemplates(),
      api.getModules(),
    ]);
    setSettings(st);
    syncGmapsLocalState(gmapsCfg, st);
    setTemplates(tpls.items);
    setModules(modRes.items);
    setNoiseDomainsText((st.noise_filter_domains || []).join("\n"));
  }

  useEffect(() => {
    reload().catch((err: Error) => setError(err.message));
    scanClis(false);
  }, []);

  const enabledModulesCount = useMemo(
    () => modules.filter((m) => m.enabled).length,
    [modules],
  );

  if (!settings) {
    return <div className="card">正在加载系统设置…</div>;
  }

  const activeAiMode = normalizeAiMode(settings.ai_mode_code || settings.ai_mode);
  const currentTemplate = templates.find((t) => t.code === activeCode) || templates[0];

  async function toggleModule(mod: ModuleConfigItem, nextEnabled: boolean) {
    if (mod.locked) return;
    setError("");
    setOk("");
    try {
      const res = await api.updateModules({ [mod.id]: nextEnabled });
      setModules(res.items);
      window.dispatchEvent(new CustomEvent("haiyu:modules-updated"));
      setOk(`模块「${mod.name}」已${nextEnabled ? "开启显示" : "隐藏"}。`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "模块开关更新失败");
    }
  }

  async function saveGeneralSettings(partial: Record<string, unknown> = {}) {
    setBusy(true);
    setError("");
    setOk("");
    try {
      const noiseList = noiseDomainsText
        .split(/[\n,，]+/)
        .map((s) => s.trim())
        .filter(Boolean);
      const payload: Record<string, unknown> = {
        ai_mode: normalizeAiMode(
          (partial.ai_mode as string | undefined) || settings!.ai_mode_code || settings!.ai_mode,
        ),
        web_ai_targets: settings!.web_ai_targets,
        default_web_ai_id: settings!.default_web_ai_id,
        api_base_url: settings!.api_base_url,
        api_model: settings!.api_model,
        api_provider: settings!.api_provider,
        cli_name: settings!.cli_name,
        cli_path: settings!.cli_path,
        local_cli_provider: settings!.local_cli_provider,
        local_cli_model: settings!.local_cli_model,
        local_cli_timeout_sec: settings!.local_cli_timeout_sec,
        noise_filter_domains: noiseList,
        ...partial,
      };
      if (apiKey.trim()) payload.api_key = apiKey.trim();
      const saved = await api.saveSettings(payload);
      setSettings(saved);
      setNoiseDomainsText((saved.noise_filter_domains || []).join("\n"));
      setApiKey("");
      setOk("设置已保存。所有密钥仅加密/隔离存储在本机，页面永不回显明文。");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function moveApiOrder(index: number, delta: -1 | 1) {
    const targetIdx = index + delta;
    if (targetIdx < 0 || targetIdx >= apiOrder.length) return;
    const next = [...apiOrder];
    const [picked] = next.splice(index, 1);
    next.splice(targetIdx, 0, picked);
    setApiOrder(next);
  }

  async function saveGoogleMapsConfig(clearTarget?: "serper" | "serpapi" | "dataforseo") {
    setBusy(true);
    setError("");
    setOk("");
    try {
      const nextPriority = [
        ...(freeFirstEnabled ? ["free_first"] : []),
        ...apiOrder,
        "gosom",
      ];
      const payload: Record<string, unknown> = {
        gmaps_provider_priority: nextPriority,
        gmaps_quota_limits: {
          serper: Math.max(0, Number(serperQuotaLimit) || 0),
          serpapi: Math.max(0, Number(serpapiQuotaLimit) || 0),
        },
        rpa_channels_enabled: false,
      };

      if (clearTarget === "serper") {
        payload.serper_api_key = "";
      } else if (serperKeyInput.trim()) {
        payload.serper_api_key = serperKeyInput.trim();
      }

      if (clearTarget === "serpapi") {
        payload.serpapi_api_key = "";
      } else if (serpapiKeyInput.trim()) {
        payload.serpapi_api_key = serpapiKeyInput.trim();
      }

      if (clearTarget === "dataforseo") {
        payload.dataforseo_login = "";
        payload.dataforseo_password = "";
      } else {
        if (dfsLoginInput.trim()) payload.dataforseo_login = dfsLoginInput.trim();
        if (dfsPasswordInput.trim()) payload.dataforseo_password = dfsPasswordInput.trim();
      }

      const savedGmaps = await api.saveGoogleMapsSettings(payload);

      // 同步保存本机 gosom 路径与噪音过滤域名（若有变更）
      const noiseList = noiseDomainsText
        .split(/[\n,，]+/)
        .map((s) => s.trim())
        .filter(Boolean);
      const savedSettings = await api.saveSettings({
        gmaps_scraper_cli_path: gosomCliPath.trim(),
        noise_filter_domains: noiseList,
      });

      setSettings(savedSettings);
      syncGmapsLocalState(savedGmaps, savedSettings);
      setSerperKeyInput("");
      setSerpapiKeyInput("");
      setDfsLoginInput("");
      setDfsPasswordInput("");
      setOk(
        clearTarget
          ? "已清除对应平台凭据。"
          : "Google Maps 三级额度路由与 API 凭据已保存（密钥仅存本机，页面永不回显明文）。",
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存 Google Maps 配置失败");
    } finally {
      setBusy(false);
    }
  }

  function updateTarget(id: string, patch: Partial<WebAiTarget>) {
    setSettings((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        web_ai_targets: prev.web_ai_targets.map((t) => (t.id === id ? { ...t, ...patch } : t)),
      };
    });
  }

  const serperQuota = gmaps?.quotas?.serper;
  const serpapiQuota = gmaps?.quotas?.serpapi;
  const gosomQuota = gmaps?.quotas?.gosom;
  const creds = gmaps?.credentials;

  const serperLimitVal = serperQuota?.free_quota_limit ?? serperQuotaLimit;
  const serperUsedVal = serperQuota?.total_used ?? 0;
  const serperRemVal =
    serperQuota?.free_quota_remaining ?? Math.max(0, serperLimitVal - serperUsedVal);
  const serperUsedPct =
    serperLimitVal > 0 ? Math.min(100, Math.round((serperUsedVal / serperLimitVal) * 100)) : 0;

  const configuredApiCount = [
    creds?.serper_api_key_configured,
    creds?.serpapi_api_key_configured,
    creds?.dataforseo_configured,
  ].filter(Boolean).length;

  return (
    <div>
      <div className="page-head">
        <div>
          <h2>系统设置</h2>
          <p>
            管理功能模块开关、Google Maps 三级额度路由、AI 模式（A / B / C）与数据备份。所有密钥永不回显明文，全程严守零自动发信。
          </p>
        </div>
      </div>

      {error || ok ? (
        <div className="flash-bar">
          {error ? <div className="error">{error}</div> : null}
          {ok ? <div className="success">{ok}</div> : null}
        </div>
      ) : null}

      {/* 1. 功能模块开关区域（默认支持折叠，复用 CollapsibleSection） */}
      <CollapsibleSection
        title="功能模块显示开关"
        summary={`当前已开启 ${enabledModulesCount} / ${modules.length} 个功能模块（点击展开按岗位定制左侧导航显示）`}
        defaultOpen={false}
      >
        <p className="muted" style={{ marginTop: 0 }}>
          按团队分工自由定制左侧导航栏与页面子功能标签页的显示，隐藏模块不会删除任何已有业务数据。
        </p>
        <div className="module-toggle-list">
          {modules.map((mod) => (
            <div
              key={mod.id}
              className={`module-toggle-item ${!mod.enabled ? "is-disabled" : ""}`}
            >
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                  <strong>{mod.name}</strong>
                  {mod.locked ? (
                    <span className="tag" style={{ margin: 0 }}>
                      核心常驻
                    </span>
                  ) : mod.is_sub_feature ? (
                    <span className="tag" style={{ margin: 0 }}>
                      客户管理子页
                    </span>
                  ) : mod.embed_in ? (
                    <span className="tag" style={{ margin: 0 }}>
                      找客户顶部标签页
                    </span>
                  ) : null}
                </div>
                <div className="muted" style={{ fontSize: 12, marginTop: 4, lineHeight: 1.45 }}>
                  {mod.description}
                </div>
              </div>
              <label
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 6,
                  cursor: mod.locked ? "not-allowed" : "pointer",
                  whiteSpace: "nowrap",
                  fontSize: 12,
                }}
              >
                <input
                  type="checkbox"
                  checked={mod.enabled}
                  disabled={mod.locked}
                  onChange={(e) => toggleModule(mod, e.target.checked)}
                />
                <span>{mod.enabled ? "显示" : "隐藏"}</span>
              </label>
            </div>
          ))}
        </div>
      </CollapsibleSection>

      {/* 2. AI 模式区域（默认支持折叠，统一为 A / B / C 卡片选择，详细配置收进右侧抽屉） */}
      <CollapsibleSection
        title="AI 模式（A 网页联动 / B API 直连 / C 本机 CLI）"
        summary={`当前模式：模式 ${activeAiMode}（${
          activeAiMode === "A"
            ? "网页联动"
            : activeAiMode === "B"
              ? "API 直连"
              : "本机 CLI"
        }）· 点击卡片切换或打开右侧抽屉配置明细`}
        defaultOpen={true}
      >
        <div className="mode-switch">
          {/* 模式 A */}
          <div
            className={`mode-card ${activeAiMode === "A" ? "active" : ""}`}
            onClick={() => setSettings({ ...settings, ai_mode: "A", ai_mode_code: "A" })}
          >
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                marginBottom: 6,
              }}
            >
              <h4 style={{ margin: 0 }}>模式 A · 网页联动</h4>
              <span className={`tag ${activeAiMode === "A" ? "ok" : ""}`} style={{ margin: 0 }}>
                {activeAiMode === "A" ? "当前启用" : "免 Key"}
              </span>
            </div>
            <p>
              无需配置 API Key。客户画像 AI 引导开箱即用，深度背调与草稿支持一键跳转网页 AI 联动回填。
            </p>
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                marginTop: 10,
                paddingTop: 8,
                borderTop: "1px dashed var(--line)",
              }}
            >
              <span className="muted" style={{ fontSize: 11 }}>
                默认目标：{settings.default_web_ai_id || "deepseek"}
              </span>
              <button
                type="button"
                className="ecs-op-link"
                onClick={(e) => {
                  e.stopPropagation();
                  setAiDrawerMode("A");
                }}
              >
                详细配置 →
              </button>
            </div>
          </div>

          {/* 模式 B */}
          <div
            className={`mode-card ${activeAiMode === "B" ? "active" : ""}`}
            onClick={() => setSettings({ ...settings, ai_mode: "B", ai_mode_code: "B" })}
          >
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                marginBottom: 6,
              }}
            >
              <h4 style={{ margin: 0 }}>模式 B · API 直连</h4>
              <span
                className={`tag ${
                  activeAiMode === "B" ? "ok" : settings.api_key_set ? "ok" : "warn"
                }`}
                style={{ margin: 0 }}
              >
                {activeAiMode === "B"
                  ? "当前启用"
                  : settings.api_key_set
                    ? "已配 Key"
                    : "待配 Key"}
              </span>
            </div>
            <p>
              通过 OpenAI 兼容接口直连大模型批量完成清洗、背调与开发信草稿。API Key 仅存本机，永不回显明文。
            </p>
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                marginTop: 10,
                paddingTop: 8,
                borderTop: "1px dashed var(--line)",
              }}
            >
              <span className="muted" style={{ fontSize: 11 }}>
                模型：{settings.api_model || "未指定"}{" "}
                {settings.api_key_set ? `(${settings.api_key_masked})` : ""}
              </span>
              <button
                type="button"
                className="ecs-op-link"
                onClick={(e) => {
                  e.stopPropagation();
                  setAiDrawerMode("B");
                }}
              >
                详细配置 →
              </button>
            </div>
          </div>

          {/* 模式 C */}
          <div
            className={`mode-card ${activeAiMode === "C" ? "active" : ""} ${
              !settings.mode_c_available ? "disabled" : ""
            }`}
            onClick={() => {
              if (settings.mode_c_available) {
                setSettings({ ...settings, ai_mode: "C", ai_mode_code: "C" });
              }
            }}
          >
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                marginBottom: 6,
              }}
            >
              <h4 style={{ margin: 0 }}>模式 C · 本机 CLI</h4>
              <span
                className={`tag ${
                  activeAiMode === "C"
                    ? "ok"
                    : settings.mode_c_available
                      ? ""
                      : "warn"
                }`}
                style={{ margin: 0 }}
              >
                {activeAiMode === "C"
                  ? "当前启用"
                  : settings.mode_c_available
                    ? "支持本地订阅"
                    : "环境禁用"}
              </span>
            </div>
            <p>
              复用本机已安装并登录的 Gemini / Codex / Claude / Grok 官方 CLI 订阅额度，免填 API Key。
            </p>
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                marginTop: 10,
                paddingTop: 8,
                borderTop: "1px dashed var(--line)",
              }}
            >
              <span className="muted" style={{ fontSize: 11 }}>
                主力 CLI：{settings.local_cli_provider || "gemini"}
              </span>
              <button
                type="button"
                className="ecs-op-link"
                onClick={(e) => {
                  e.stopPropagation();
                  setAiDrawerMode("C");
                }}
              >
                详细配置 →
              </button>
            </div>
          </div>
        </div>

        <div className="btn-row" style={{ marginTop: 12, alignItems: "center" }}>
          <button
            type="button"
            className="primary"
            disabled={busy}
            onClick={() => saveGeneralSettings({ ai_mode: activeAiMode })}
          >
            保存当前 AI 模式（模式 {activeAiMode}）
          </button>
          <button type="button" onClick={() => setAiDrawerMode(activeAiMode)}>
            打开模式 {activeAiMode} 详细配置抽屉
          </button>
        </div>
      </CollapsibleSection>

      {/* 3. Google Maps 三级额度路由（对接 GET/PUT /api/v1/settings/google-maps） */}
      <CollapsibleSection
        title="Google Maps 三级额度路由与数据源凭据"
        summary={`优先免费：${freeFirstEnabled ? "已开启" : "已关闭"} · Serper 剩余免费估算 ${serperRemVal} 次 · 已配 API 平台 ${configuredApiCount}/3 · 浏览器 RPA 占位禁用`}
        defaultOpen={true}
      >
        <div className="gmaps-tier-stack">
          {/* 第 1 级：优先免费 */}
          <div className="gmaps-tier-box">
            <div className="gmaps-tier-head">
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <strong>第 1 级 · 优先免费（Free-First 自动路由）</strong>
                <span className="tag ok" style={{ margin: 0 }}>
                  推荐默认
                </span>
              </div>
              <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12 }}>
                <input
                  type="checkbox"
                  checked={freeFirstEnabled}
                  onChange={(e) => setFreeFirstEnabled(e.target.checked)}
                />
                <span>优先消耗免费额度与本机免 Key 渠道</span>
              </label>
            </div>

            <div className="grid-3">
              {/* Serper 免费额度 */}
              <div className="card" style={{ marginBottom: 0, padding: 12 }}>
                <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 4 }}>
                  <strong style={{ fontSize: 13 }}>Serper 免费额度</strong>
                  <span className={`tag ${creds?.serper_api_key_configured ? "ok" : ""}`} style={{ margin: 0 }}>
                    {creds?.serper_api_key_configured ? "已配 Key" : "待配 Key"}
                  </span>
                </div>
                <div style={{ fontSize: 12, color: "var(--muted)" }}>
                  累计已用 <strong>{serperUsedVal}</strong> 次（本月{" "}
                  {serperQuota?.monthly_used ?? 0} 次） · 剩余估算{" "}
                  <strong style={{ color: "var(--brand)" }}>{serperRemVal}</strong> /{" "}
                  {serperLimitVal} 次
                </div>
                <div className="quota-bar-track">
                  <div className="quota-bar-fill" style={{ width: `${serperUsedPct}%` }} />
                </div>
                <div style={{ marginTop: 8, display: "flex", alignItems: "center", gap: 6 }}>
                  <span className="muted" style={{ fontSize: 11 }}>
                    免费额度基数：
                  </span>
                  <input
                    type="number"
                    min={0}
                    style={{ width: 88, minHeight: 26, padding: "2px 6px", fontSize: 12 }}
                    value={serperQuotaLimit}
                    onChange={(e) => setSerperQuotaLimit(Number(e.target.value) || 0)}
                  />
                </div>
              </div>

              {/* 本机 gosom */}
              <div className="card gosom-status-block" style={{ marginBottom: 0, padding: 12 }}>
                <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 4 }}>
                  <strong style={{ fontSize: 13 }}>本机 gosom 采集器</strong>
                  <span
                    className={`tag ${
                      gmaps?.gosom?.ready || gosomQuota?.configured ? "ok" : "warn"
                    }`}
                    style={{ margin: 0 }}
                  >
                    {gmaps?.gosom?.ready || gosomQuota?.configured ? "已就绪" : "未就绪"}
                  </span>
                </div>
                <div className="muted" style={{ fontSize: 12, marginBottom: 6 }}>
                  免费 Google Maps 首选本机 gosom（已累计调用 {gosomQuota?.total_used ?? 0} 次）
                </div>
                <div className="muted" style={{ fontSize: 12, marginBottom: 6, lineHeight: 1.5 }}>
                  受信目录：{gmaps?.gosom?.path_label || GOSOM_TRUSTED_DIRECTORY_HINT}
                </div>
                <div className="muted" style={{ fontSize: 12, marginBottom: 6, lineHeight: 1.5 }}>
                  {gmaps?.gosom?.install_hint ||
                    "未检测到时，可将开源 google-maps-scraper 放到受信目录，或在下方填写本机路径。"}
                </div>
                <input
                  value={gosomCliPath}
                  onChange={(e) => setGosomCliPath(e.target.value)}
                  placeholder="可选：指定本机 google-maps-scraper 路径"
                  style={{ width: "100%", minHeight: 28, fontSize: 12 }}
                />
              </div>

              {/* 基础免费兜底 */}
              <div className="card" style={{ marginBottom: 0, padding: 12 }}>
                <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 4 }}>
                  <strong style={{ fontSize: 13 }}>基础免费兜底</strong>
                  <span className="tag ok" style={{ margin: 0 }}>
                    始终就绪
                  </span>
                </div>
                <div className="muted" style={{ fontSize: 12, lineHeight: 1.55 }}>
                  OpenStreetMap Overpass 商业 POI + 免 Key 公开搜索引擎联合兜底（本月已调用{" "}
                  {gmaps?.quotas?.osm_overpass?.monthly_used ?? 0} 次），零 API 成本保底运行。
                </div>
              </div>
            </div>
          </div>

          {/* 第 2 级：用户自配 API */}
          <div className="gmaps-tier-box">
            <div className="gmaps-tier-head">
              <div>
                <strong>第 2 级 · 用户自配商业 API（Serper / SerpApi / DataForSEO）</strong>
                <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>
                  所有 API Key 与密码仅在点击保存时单向写入本机密钥库，界面永不回显明文。
                </div>
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                <span className="muted" style={{ fontSize: 12 }}>
                  调用顺序：
                </span>
                {apiOrder.map((prov, idx) => (
                  <span
                    key={prov}
                    className="tag"
                    style={{ margin: 0, display: "inline-flex", alignItems: "center", gap: 4 }}
                  >
                    <strong>
                      {idx + 1}. {prov}
                    </strong>
                    {idx > 0 ? (
                      <button
                        type="button"
                        className="ecs-op-link"
                        title="前移优先级"
                        onClick={() => moveApiOrder(idx, -1)}
                      >
                        ↑
                      </button>
                    ) : null}
                    {idx < apiOrder.length - 1 ? (
                      <button
                        type="button"
                        className="ecs-op-link"
                        title="后移优先级"
                        onClick={() => moveApiOrder(idx, 1)}
                      >
                        ↓
                      </button>
                    ) : null}
                  </span>
                ))}
              </div>
            </div>

            <div className="grid-3">
              {/* Serper */}
              <div className="card" style={{ marginBottom: 0, padding: 12 }}>
                <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 6 }}>
                  <strong>{API_PROVIDER_LABELS.serper}</strong>
                  <span
                    className={`tag ${creds?.serper_api_key_configured ? "ok" : ""}`}
                    style={{ margin: 0 }}
                  >
                    {creds?.serper_api_key_configured
                      ? `已配置 ${creds.serper_api_key_masked}`
                      : "未配置"}
                  </span>
                </div>
                <label className="field">
                  <span>Serper API Key</span>
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={serperKeyInput}
                    onChange={(e) => setSerperKeyInput(e.target.value)}
                    placeholder={
                      creds?.serper_api_key_configured
                        ? "留空保持原 Key 不变，输入新值可覆盖"
                        : "输入 Serper API Key"
                    }
                  />
                </label>
                {creds?.serper_api_key_configured ? (
                  <button
                    type="button"
                    className="ecs-op-link danger-link"
                    style={{ marginTop: 6 }}
                    disabled={busy}
                    onClick={() => saveGoogleMapsConfig("serper")}
                  >
                    清除已存 Serper Key
                  </button>
                ) : null}
              </div>

              {/* SerpApi */}
              <div className="card" style={{ marginBottom: 0, padding: 12 }}>
                <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 6 }}>
                  <strong>{API_PROVIDER_LABELS.serpapi}</strong>
                  <span
                    className={`tag ${creds?.serpapi_api_key_configured ? "ok" : ""}`}
                    style={{ margin: 0 }}
                  >
                    {creds?.serpapi_api_key_configured
                      ? `已配置 ${creds.serpapi_api_key_masked}`
                      : "未配置"}
                  </span>
                </div>
                <label className="field">
                  <span>
                    SerpApi Key（本月已用 {serpapiQuota?.monthly_used ?? 0} / 免费剩余{" "}
                    {serpapiQuota?.free_quota_remaining ?? serpapiQuotaLimit}）
                  </span>
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={serpapiKeyInput}
                    onChange={(e) => setSerpapiKeyInput(e.target.value)}
                    placeholder={
                      creds?.serpapi_api_key_configured
                        ? "留空保持原 Key 不变，输入新值可覆盖"
                        : "输入 SerpApi API Key"
                    }
                  />
                </label>
                <div
                  style={{
                    marginTop: 6,
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                  }}
                >
                  <span className="muted" style={{ fontSize: 11 }}>
                    月免额度：
                    <input
                      type="number"
                      min={0}
                      value={serpapiQuotaLimit}
                      onChange={(e) => setSerpapiQuotaLimit(Number(e.target.value) || 0)}
                      style={{
                        width: 68,
                        minHeight: 24,
                        padding: "1px 6px",
                        marginLeft: 4,
                        fontSize: 11,
                      }}
                    />
                  </span>
                  {creds?.serpapi_api_key_configured ? (
                    <button
                      type="button"
                      className="ecs-op-link danger-link"
                      disabled={busy}
                      onClick={() => saveGoogleMapsConfig("serpapi")}
                    >
                      清除 Key
                    </button>
                  ) : null}
                </div>
              </div>

              {/* DataForSEO */}
              <div className="card" style={{ marginBottom: 0, padding: 12 }}>
                <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 6 }}>
                  <strong>{API_PROVIDER_LABELS.dataforseo}</strong>
                  <span
                    className={`tag ${creds?.dataforseo_configured ? "ok" : ""}`}
                    style={{ margin: 0 }}
                  >
                    {creds?.dataforseo_configured ? "已配置" : "未配置"}
                  </span>
                </div>
                <label className="field" style={{ marginBottom: 6 }}>
                  <span>
                    Login 账号{" "}
                    {creds?.dataforseo_login_configured
                      ? `（已配 ${creds.dataforseo_login_masked}）`
                      : "（未配置）"}
                  </span>
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={dfsLoginInput}
                    onChange={(e) => setDfsLoginInput(e.target.value)}
                    placeholder={
                      creds?.dataforseo_login_configured
                        ? "留空保持原账号不变"
                        : "DataForSEO Login"
                    }
                  />
                </label>
                <label className="field">
                  <span>
                    API Password{" "}
                    {creds?.dataforseo_password_configured
                      ? `（已配 ${creds.dataforseo_password_masked}）`
                      : "（未配置）"}
                  </span>
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={dfsPasswordInput}
                    onChange={(e) => setDfsPasswordInput(e.target.value)}
                    placeholder={
                      creds?.dataforseo_password_configured
                        ? "留空保持原密码不变"
                        : "DataForSEO API Password"
                    }
                  />
                </label>
                {creds?.dataforseo_login_configured || creds?.dataforseo_password_configured ? (
                  <button
                    type="button"
                    className="ecs-op-link danger-link"
                    style={{ marginTop: 6 }}
                    disabled={busy}
                    onClick={() => saveGoogleMapsConfig("dataforseo")}
                  >
                    清除 DataForSEO 凭据
                  </button>
                ) : null}
              </div>
            </div>
          </div>

          {/* 第 3 级：浏览器 RPA 占位 */}
          <div className="gmaps-tier-box is-placeholder">
            <div className="gmaps-tier-head" style={{ marginBottom: 4 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <strong>第 3 级 · 浏览器 RPA（Google Maps 无头浏览器采集）</strong>
                <span className="tag warn" style={{ margin: 0 }}>
                  暂未开放 / 占位
                </span>
              </div>
              <label
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 6,
                  fontSize: 12,
                  color: "var(--muted)",
                  cursor: "not-allowed",
                }}
              >
                <input type="checkbox" checked={false} disabled readOnly />
                <span>默认禁用</span>
              </label>
            </div>
            <div className="muted" style={{ fontSize: 12 }}>
              {gmaps?.browser_rpa?.note ||
                "保留空入口占位，当前版本默认禁用，批量找客户不会调用浏览器 RPA 通道。"}
            </div>
          </div>
        </div>

        <div style={{ marginTop: 12 }}>
          <label className="field">
            <span>自定义过滤噪音平台域名（每行或逗号分隔，找客户时自动跳过）</span>
            <textarea
              value={noiseDomainsText}
              onChange={(e) => setNoiseDomainsText(e.target.value)}
              placeholder="例如：example-directory.com"
              style={{ minHeight: 56 }}
            />
          </label>
        </div>

        <div className="btn-row" style={{ marginTop: 12 }}>
          <button
            type="button"
            className="primary"
            disabled={busy}
            onClick={() => saveGoogleMapsConfig()}
          >
            {busy ? "保存中…" : "保存 Google Maps 三级路由与凭据"}
          </button>
        </div>
      </CollapsibleSection>

      {/* 4. 提示词模板 */}
      <CollapsibleSection title="提示词模板 P1–P6" summary="查看与编辑内置 AI 节点提示词">
        <div className="btn-row" style={{ marginBottom: 10 }}>
          {templates.map((tpl) => (
            <button
              key={tpl.code}
              className={activeCode === tpl.code ? "primary" : ""}
              onClick={() => setActiveCode(tpl.code)}
            >
              {tpl.code} {tpl.name}
            </button>
          ))}
        </div>
        {currentTemplate ? (
          <>
            <p className="muted">
              {currentTemplate.purpose} 约束：{currentTemplate.constraints_text}
            </p>
            <textarea
              className="prompt-box"
              value={currentTemplate.body}
              onChange={(e) =>
                setTemplates((prev) =>
                  prev.map((t) =>
                    t.code === currentTemplate.code ? { ...t, body: e.target.value } : t,
                  ),
                )
              }
            />
            <div className="btn-row" style={{ marginTop: 8 }}>
              <button
                className="primary"
                onClick={async () => {
                  setBusy(true);
                  try {
                    await api.saveTemplate(currentTemplate.code, currentTemplate.body);
                    setOk(`${currentTemplate.code} 已保存`);
                  } catch (err) {
                    setError((err as Error).message);
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                保存当前模板
              </button>
              <button
                onClick={async () => {
                  await api.resetTemplates();
                  await reload();
                  setOk("已恢复内置模板");
                }}
              >
                恢复内置模板
              </button>
            </div>
          </>
        ) : null}
      </CollapsibleSection>

      {/* 5. 一键备份 */}
      <CollapsibleSection title="一键备份" summary="导出本地数据 zip（不含任何明文密钥或密码）">
        <p className="muted">
          导出 zip，包含本地数据库与公开设置。自动剔除所有 API Key、DataForSEO 密码与 Webhook 密文。
        </p>
        <button
          className="navy"
          onClick={async () => {
            try {
              await api.exportBackup();
              setOk("备份已开始下载");
            } catch (err) {
              setError((err as Error).message);
            }
          }}
        >
          导出备份 zip
        </button>
      </CollapsibleSection>

      {/* 右侧抽屉：AI 模式 A / B / C 详细配置 */}
      {aiDrawerMode ? (
        <div className="console-drawer-mask" onClick={() => setAiDrawerMode(null)}>
          <aside
            className="console-drawer"
            role="dialog"
            aria-modal="true"
            aria-label={`模式 ${aiDrawerMode} 详细配置`}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="console-drawer-header">
              <h3>
                {aiDrawerMode === "A"
                  ? "模式 A · 网页联动详细配置"
                  : aiDrawerMode === "B"
                    ? "模式 B · API 直连详细配置"
                    : "模式 C · 本机 CLI 详细配置"}
              </h3>
              <button type="button" onClick={() => setAiDrawerMode(null)}>
                关闭
              </button>
            </div>

            <div className="console-drawer-body">
              <div className="pool-tabs" role="tablist">
                <button
                  type="button"
                  className={`pool-tab ${aiDrawerMode === "A" ? "active" : ""}`}
                  onClick={() => setAiDrawerMode("A")}
                >
                  模式 A（网页联动）
                </button>
                <button
                  type="button"
                  className={`pool-tab ${aiDrawerMode === "B" ? "active" : ""}`}
                  onClick={() => setAiDrawerMode("B")}
                >
                  模式 B（API 直连）
                </button>
                <button
                  type="button"
                  className={`pool-tab ${aiDrawerMode === "C" ? "active" : ""}`}
                  onClick={() => setAiDrawerMode("C")}
                >
                  模式 C（本机 CLI）
                </button>
              </div>

              {aiDrawerMode === "A" ? (
                <div className="card">
                  <h3>网页 AI 快捷目标</h3>
                  <p className="muted">
                    在模式 A 下，深度 AI 节点会自动生成结构化提示词并一键打开下方选定的默认网页 AI。
                  </p>
                  <table className="table">
                    <thead>
                      <tr>
                        <th>名称</th>
                        <th>网址（仅限 https://）</th>
                        <th>默认</th>
                      </tr>
                    </thead>
                    <tbody>
                      {settings.web_ai_targets.map((target) => (
                        <tr key={target.id}>
                          <td>
                            <input
                              value={target.name}
                              onChange={(e) => updateTarget(target.id, { name: e.target.value })}
                            />
                          </td>
                          <td>
                            <input
                              style={{ width: "100%" }}
                              value={target.url}
                              placeholder={target.id === "custom" ? "https://" : ""}
                              onChange={(e) => updateTarget(target.id, { url: e.target.value })}
                            />
                          </td>
                          <td>
                            <input
                              type="radio"
                              name="default-web-ai-drawer"
                              checked={settings.default_web_ai_id === target.id}
                              onChange={() =>
                                setSettings({ ...settings, default_web_ai_id: target.id })
                              }
                            />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : null}

              {aiDrawerMode === "B" ? (
                <div className="card">
                  <h3>OpenAI 兼容接口直连参数</h3>
                  <p className="muted">
                    API Key 仅在点击保存时写入本机 <code>settings.local.json</code> 并绑定当前接口域名，页面永不回显明文。
                  </p>
                  <div className="grid-2">
                    <label className="field">
                      <span>API Base URL</span>
                      <input
                        value={settings.api_base_url}
                        onChange={(e) =>
                          setSettings({ ...settings, api_base_url: e.target.value })
                        }
                        placeholder="https://api.deepseek.com/v1"
                      />
                    </label>
                    <label className="field">
                      <span>模型名称</span>
                      <input
                        value={settings.api_model}
                        onChange={(e) => setSettings({ ...settings, api_model: e.target.value })}
                        placeholder="deepseek-chat"
                      />
                    </label>
                  </div>
                  <label className="field" style={{ marginTop: 12 }}>
                    <span>
                      API Key{" "}
                      {settings.api_key_set
                        ? `（已配置 ${settings.api_key_masked}）`
                        : "（未配置）"}
                    </span>
                    <input
                      type="password"
                      autoComplete="new-password"
                      value={apiKey}
                      onChange={(e) => setApiKey(e.target.value)}
                      placeholder={
                        settings.api_key_set
                          ? "留空表示保持原 Key 不变，输入新值可覆盖"
                          : "输入 API Key（仅存本机）"
                      }
                    />
                  </label>
                  {settings.api_key_set ? (
                    <div style={{ marginTop: 10 }}>
                      <button
                        type="button"
                        className="danger"
                        disabled={busy}
                        onClick={() => saveGeneralSettings({ api_key: "" })}
                      >
                        清除已保存的本机 API Key
                      </button>
                    </div>
                  ) : null}
                </div>
              ) : null}

              {aiDrawerMode === "C" ? (
                <div>
                  {!settings.mode_c_available ? (
                    <div className="soft-warn">{settings.mode_c_note}</div>
                  ) : null}
                  <div className="card">
                    <div
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        marginBottom: 10,
                      }}
                    >
                      <h3 style={{ margin: 0 }}>本机已安装 AI CLI 扫描与选择</h3>
                      <button type="button" onClick={() => scanClis(true)}>
                        重新扫描本机 CLI
                      </button>
                    </div>

                    <div className="grid-2">
                      {clis.map((cli) => {
                        const test = cliTests[cli.id];
                        const runnable = cli.runnable !== false && cli.found;
                        return (
                          <div
                            key={cli.id}
                            className={`mode-card ${
                              settings.local_cli_provider === cli.id ? "active" : ""
                            } ${runnable ? "" : "disabled"}`}
                            onClick={() => {
                              if (runnable) {
                                setSettings({ ...settings, local_cli_provider: cli.id });
                              }
                            }}
                          >
                            <h4>
                              {cli.name}{" "}
                              <span className={`tag ${statusTagClass(cli.status)}`}>
                                {statusText(cli.status)}
                              </span>
                            </h4>
                            <p>
                              {cli.found
                                ? `${cli.path}（来源：${sourceText(cli.source)}）`
                                : cli.notes}
                            </p>
                            {cli.found ? <p>版本：{cli.version || "未知"}</p> : null}
                            {!cli.found && cli.install_hint ? (
                              <p className="muted">安装提示：{cli.install_hint}</p>
                            ) : null}
                            <div className="btn-row" style={{ marginTop: 8 }}>
                              <button
                                type="button"
                                disabled={!runnable || test === "running"}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  testCli(cli.id);
                                }}
                              >
                                {test === "running" ? "测试中…" : "连通测试"}
                              </button>
                            </div>
                            {test && test !== "running" ? (
                              <p className={test.ok ? "success" : "error"} style={{ marginTop: 6 }}>
                                {test.ok
                                  ? `成功 ${test.elapsed_ms}ms：${test.output}`
                                  : `失败：${test.error}`}
                              </p>
                            ) : null}
                          </div>
                        );
                      })}
                    </div>

                    <div className="grid-3" style={{ marginTop: 12 }}>
                      <label className="field">
                        <span>当前选中 CLI</span>
                        <input value={settings.local_cli_provider || "gemini"} readOnly />
                      </label>
                      <label className="field">
                        <span>指定模型名（可选）</span>
                        <input
                          value={settings.local_cli_model || ""}
                          onChange={(e) =>
                            setSettings({ ...settings, local_cli_model: e.target.value })
                          }
                          placeholder="留空使用 CLI 默认模型"
                        />
                      </label>
                      <label className="field">
                        <span>调用超时（秒）</span>
                        <input
                          type="number"
                          min={10}
                          max={300}
                          value={settings.local_cli_timeout_sec || 60}
                          onChange={(e) =>
                            setSettings({
                              ...settings,
                              local_cli_timeout_sec: Number(e.target.value) || 60,
                            })
                          }
                        />
                      </label>
                    </div>

                    <details style={{ marginTop: 12 }}>
                      <summary className="ecs-op-link">查看扫描环境详情</summary>
                      <p className="muted" style={{ marginTop: 8 }}>
                        登录 shell PATH：{shellText(scan)} · 已扫描目录{" "}
                        {scan?.scanned_dirs?.length ?? 0} 个。
                      </p>
                    </details>
                  </div>
                </div>
              ) : null}
            </div>

            <div className="console-drawer-footer">
              <span className="muted" style={{ fontSize: 12 }}>
                全程保持 auto_send = false，AI 输出仅生成草稿供人工拍板。
              </span>
              <div className="btn-row">
                <button type="button" disabled={busy} onClick={() => setAiDrawerMode(null)}>
                  取消
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => saveGeneralSettings()}
                >
                  仅保存参数
                </button>
                <button
                  type="button"
                  className="primary"
                  disabled={busy || (aiDrawerMode === "C" && !settings.mode_c_available)}
                  onClick={async () => {
                    await saveGeneralSettings({ ai_mode: aiDrawerMode });
                    setAiDrawerMode(null);
                  }}
                >
                  {busy ? "保存中…" : `保存并启用模式 ${aiDrawerMode}`}
                </button>
              </div>
            </div>
          </aside>
        </div>
      ) : null}
    </div>
  );
}
