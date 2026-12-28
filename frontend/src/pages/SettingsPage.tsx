import { useEffect, useState } from "react";
import { api } from "../api";
import CollapsibleSection from "../components/CollapsibleSection";
import type {
  LocalCliScan,
  LocalCliTestResult,
  ModuleConfigItem,
  PromptTemplate,
  Settings,
  WebAiTarget,
} from "../types";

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

export default function SettingsPage() {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [modules, setModules] = useState<ModuleConfigItem[]>([]);
  const [templates, setTemplates] = useState<PromptTemplate[]>([]);
  const [activeCode, setActiveCode] = useState("P1");
  const [apiKey, setApiKey] = useState("");
  const [serperKey, setSerperKey] = useState("");
  const [noiseDomainsText, setNoiseDomainsText] = useState("");
  const [error, setError] = useState("");
  const [ok, setOk] = useState("");
  const [busy, setBusy] = useState(false);
  const [scan, setScan] = useState<LocalCliScan | null>(null);
  const clis = scan?.items || [];
  const [cliTests, setCliTests] = useState<Record<string, LocalCliTestResult | "running">>({});

  async function scanClis(refresh = false) {
    try {
      setScan(await api.listLocalClis(refresh));
    } catch {
      /* 发布环境禁用 local_cli 时静默忽略扫描提示 */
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
    const [st, tpls, modRes] = await Promise.all([
      api.getSettings(),
      api.listTemplates(),
      api.getModules(),
    ]);
    setSettings(st);
    setTemplates(tpls.items);
    setModules(modRes.items);
    setNoiseDomainsText((st.noise_filter_domains || []).join("\n"));
  }

  useEffect(() => {
    reload().catch((err: Error) => setError(err.message));
    scanClis(false);
  }, []);

  if (!settings) {
    return <div className="card">正在加载系统设置…</div>;
  }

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

  async function save(partial: Record<string, unknown> = {}) {
    setBusy(true);
    setError("");
    setOk("");
    try {
      const noiseList = noiseDomainsText
        .split(/[\n,，]+/)
        .map((s) => s.trim())
        .filter(Boolean);
      const payload: Record<string, unknown> = {
        ai_mode: settings!.ai_mode,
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
      if (serperKey.trim()) payload.serper_api_key = serperKey.trim();
      const saved = await api.saveSettings(payload);
      setSettings(saved);
      setNoiseDomainsText((saved.noise_filter_domains || []).join("\n"));
      setApiKey("");
      setSerperKey("");
      setOk("设置已保存。所有密钥仅保存在本机，界面以掩码显示。");
    } catch (err) {
      setError((err as Error).message);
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

  return (
    <div>
      <div className="page-head">
        <div>
          <h2>系统设置</h2>
          <p>管理功能模块显示开关、AI 模型模式、获客数据源密钥与本地数据备份。系统全程保持零自动发信。</p>
        </div>
      </div>
      {error || ok ? (
        <div className="flash-bar">
          {error ? <div className="error">{error}</div> : null}
          {ok ? <div className="success">{ok}</div> : null}
        </div>
      ) : null}

      {/* 功能模块独立显示开关 */}
      <div className="card">
        <h3>功能模块显示开关</h3>
        <p className="muted">
          按团队分工自由定制左侧导航栏与页面子功能标签页的显示，关闭显示不会删除已有业务数据。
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
      </div>

      {/* 获客数据源密钥与噪音过滤 */}
      <CollapsibleSection
        title="获客数据源加速密钥与平台域名过滤"
        summary={`Serper 高速搜索：${settings.serper_api_key_set ? `已配置 (${settings.serper_api_key_masked})` : "未配置（默认免 Key 搜索可用）"}`}
      >
        <div className="grid-2">
          <label className="field">
            <span>
              Serper API Key（可选，启用 Google 搜索 / Maps 高速 API 通道）
              {settings.serper_api_key_set ? ` · 已保存 ${settings.serper_api_key_masked}` : ""}
            </span>
            <input
              type="password"
              value={serperKey}
              placeholder={
                settings.serper_api_key_set
                  ? "留空保持不变，输入新 Key 可覆盖"
                  : "选填：不填也可正常使用免 Key 搜索、Overpass POI 与海关数据"
              }
              onChange={(e) => setSerperKey(e.target.value)}
            />
          </label>
          <label className="field">
            <span>自定义过滤噪音平台域名（每行或逗号分隔，找客户自动跳过）</span>
            <textarea
              value={noiseDomainsText}
              onChange={(e) => setNoiseDomainsText(e.target.value)}
              placeholder="例如：example-directory.com"
              style={{ minHeight: 68 }}
            />
          </label>
        </div>
        <div className="btn-row" style={{ marginTop: 12 }}>
          <button className="primary" onClick={() => save()} disabled={busy}>
            保存数据源配置
          </button>
          {settings.serper_api_key_set ? (
            <button
              type="button"
              onClick={() => save({ serper_api_key: "" })}
              disabled={busy}
            >
              清除 Serper Key
            </button>
          ) : null}
        </div>
      </CollapsibleSection>

      <div className="card">
        <h3>AI 默认模式</h3>
        <div className="mode-switch">
          <div
            className={`mode-card ${settings.ai_mode === "A" ? "active" : ""}`}
            onClick={() => setSettings({ ...settings, ai_mode: "A" })}
          >
            <h4>模式 A · 网页 AI 联动 / 内置离线顾问</h4>
            <p>免 API Key。客户画像 AI 对话顾问开箱可用；深度节点支持复制提示词与网页 AI 联动。</p>
          </div>
          <div
            className={`mode-card ${settings.ai_mode === "B" ? "active" : ""}`}
            onClick={() => setSettings({ ...settings, ai_mode: "B" })}
          >
            <h4>模式 B · 兼容 API 直连</h4>
            <p>自填 Base URL、模型名和 API Key。适合批量调用。Key 不进日志、不进备份。</p>
          </div>
          <div
            className={`mode-card ${settings.ai_mode === "local_cli" ? "active" : ""}`}
            onClick={() => setSettings({ ...settings, ai_mode: "local_cli" })}
          >
            <h4>本机 CLI 订阅模式</h4>
            <p>使用本机已登录的 Gemini / Codex / Claude / Grok CLI，优先本地订阅。</p>
          </div>
          <div
            className={`mode-card ${settings.ai_mode === "C" ? "active" : ""}`}
            onClick={() => setSettings({ ...settings, ai_mode: "C" })}
          >
            <h4>模式 C · 本机 CLI（预留）</h4>
            <p>{settings.mode_c_note}</p>
          </div>
        </div>
        <div className="btn-row" style={{ marginTop: 12 }}>
          <button className="primary" onClick={() => save()} disabled={busy}>
            保存模式
          </button>
        </div>
      </div>

      <CollapsibleSection
        title="本机 AI CLI（推荐 · 优先本地订阅）"
        summary="Gemini / Codex / Claude / Grok 本地订阅"
        defaultOpen={settings.ai_mode === "local_cli"}
      >
        <div className="btn-row" style={{ marginBottom: 10 }}>
          <button onClick={() => scanClis(true)}>重新扫描本机 CLI</button>
          <button
            className={settings.ai_mode === "local_cli" ? "primary" : ""}
            onClick={() => save({ ai_mode: "local_cli" })}
            disabled={busy}
          >
            {settings.ai_mode === "local_cli" ? "当前：本机 CLI 订阅模式" : "切换到本机 CLI 订阅模式"}
          </button>
        </div>
        <div className="mode-switch">
          {clis.map((cli) => {
            const test = cliTests[cli.id];
            const runnable = cli.runnable !== false && cli.found;
            return (
              <div
                key={cli.id}
                className={`mode-card ${settings.local_cli_provider === cli.id ? "active" : ""} ${runnable ? "" : "disabled"}`}
                onClick={() => {
                  if (runnable) setSettings({ ...settings, local_cli_provider: cli.id });
                }}
              >
                <h4>
                  {cli.name}{" "}
                  <span className={`tag ${statusTagClass(cli.status)}`}>
                    {statusText(cli.status)}
                  </span>
                </h4>
                <p>{cli.found ? `${cli.path}（来源：${sourceText(cli.source)}）` : cli.notes}</p>
                {cli.found ? <p>版本：{cli.version || "未知"}</p> : null}
                {cli.desktop_app_found ? <p className="muted">桌面版：{cli.desktop_app_path}</p> : null}
                {!cli.found && cli.install_hint ? (
                  <p className="muted">安装提示：{cli.install_hint}</p>
                ) : null}
                <div className="btn-row">
                  <button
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
                  <p className={test.ok ? "success" : "error"}>
                    {test.ok ? `成功 ${test.elapsed_ms}ms：${test.output}` : `失败：${test.error}`}
                  </p>
                ) : null}
              </div>
            );
          })}
          {(scan?.non_runnable || []).map((cli) => (
            <div key={cli.id} className="mode-card disabled">
              <h4>
                {cli.name} <span className="tag warn">暂不可用</span>
                {cli.desktop_app_found ? <span className="tag">已装桌面版</span> : null}
                {cli.found ? <span className="tag">已装命令行</span> : null}
              </h4>
              <p>{cli.notes}</p>
              {cli.desktop_app_path ? <p className="muted">桌面版：{cli.desktop_app_path}</p> : null}
              {cli.found ? <p className="muted">{cli.path}</p> : null}
              {cli.install_hint ? <p className="muted">{cli.install_hint}</p> : null}
            </div>
          ))}
        </div>
        <div className="grid-2" style={{ marginTop: 12 }}>
          <label className="field">
            <span>主力 CLI</span>
            <input value={settings.local_cli_provider || ""} readOnly />
          </label>
          <label className="field">
            <span>模型名（可选）</span>
            <input
              value={settings.local_cli_model || ""}
              placeholder="留空使用 CLI 默认模型"
              onChange={(e) => setSettings({ ...settings, local_cli_model: e.target.value })}
            />
          </label>
        </div>
        <div className="btn-row" style={{ marginTop: 12 }}>
          <button className="primary" onClick={() => save()} disabled={busy}>
            保存本机 CLI 设置
          </button>
        </div>
        <CollapsibleSection title="扫描详情与说明" summary="登录 shell PATH、扫描目录、安全说明">
          <p className="muted">
            自动发现本机已登录的 Gemini / Codex / Claude Code / Grok CLI，直接使用你的订阅额度，无需 API Key。仍需人工审核，系统不会自动发信。
          </p>
          <p className="muted">
            发现顺序：当前 PATH → 登录 shell PATH（{shellText(scan)}）→ 常见安装目录 → Codex / ChatGPT 桌面版内置 CLI。
          </p>
          <p className="muted">已扫描目录 {scan?.scanned_dirs?.length ?? 0} 个：</p>
          <ul className="muted">
            {(scan?.scanned_dirs || []).map((d) => (
              <li key={d.dir}>
                {d.dir}（{sourceText(d.source)}）
              </li>
            ))}
          </ul>
        </CollapsibleSection>
      </CollapsibleSection>

      <CollapsibleSection
        title="网页 AI 快捷入口"
        summary="模式 A 使用的网页 AI 网址"
        defaultOpen={settings.ai_mode === "A"}
      >
        <table className="table">
          <thead>
            <tr>
              <th>名称</th>
              <th>网址</th>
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
                    value={target.url}
                    placeholder={target.id === "custom" ? "https://" : ""}
                    onChange={(e) => updateTarget(target.id, { url: e.target.value })}
                  />
                </td>
                <td>
                  <input
                    type="radio"
                    name="default-web-ai"
                    checked={settings.default_web_ai_id === target.id}
                    onChange={() => setSettings({ ...settings, default_web_ai_id: target.id })}
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <button className="primary" onClick={() => save()} disabled={busy}>
          保存快捷入口
        </button>
      </CollapsibleSection>

      <CollapsibleSection
        title="OpenAI 兼容 API"
        summary="模式 B：Base URL / 模型 / Key"
        defaultOpen={settings.ai_mode === "B"}
      >
        <div className="grid-2">
          <label className="field">
            <span>Base URL</span>
            <input
              value={settings.api_base_url}
              onChange={(e) => setSettings({ ...settings, api_base_url: e.target.value })}
            />
          </label>
          <label className="field">
            <span>模型名</span>
            <input
              value={settings.api_model}
              onChange={(e) => setSettings({ ...settings, api_model: e.target.value })}
            />
          </label>
          <label className="field">
            <span>
              API Key {settings.api_key_set ? `（已保存 ${settings.api_key_masked}）` : "（未设置）"}
            </span>
            <input
              type="password"
              value={apiKey}
              placeholder={settings.api_key_set ? "留空表示不修改" : "仅保存在本机 data/settings.local.json"}
              onChange={(e) => setApiKey(e.target.value)}
            />
          </label>
        </div>
        <div className="btn-row" style={{ marginTop: 12 }}>
          <button className="primary" onClick={() => save()} disabled={busy}>
            保存 API 配置
          </button>
          <button onClick={() => save({ api_key: "" })} disabled={busy || !settings.api_key_set}>
            清除本机 Key
          </button>
        </div>
      </CollapsibleSection>

      <CollapsibleSection title="提示词模板 P1–P6" summary="查看与编辑内置提示词">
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

      <CollapsibleSection title="一键备份" summary="导出本地数据 zip">
        <p className="muted">导出 zip，包含本地数据库与公开设置。默认不含任何 API Key 或 Webhook 密文。</p>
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
    </div>
  );
}
