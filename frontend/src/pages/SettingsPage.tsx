import { useEffect, useState } from "react";
import { api } from "../api";
import CollapsibleSection from "../components/CollapsibleSection";
import type { LocalCliInfo, LocalCliScan, LocalCliTestResult, PromptTemplate, Settings, WebAiTarget } from "../types";

function statusText(status?: string): string {
  return (
    { ready: "已发现", missing: "未安装", untrusted: "路径不可信", desktop_only: "仅桌面版", not_runnable: "暂不可用" } as Record<string, string>
  )[status || ""] || "未知";
}

function statusTagClass(status?: string): string {
  return status === "ready" ? "ok" : status === "untrusted" ? "conflict" : "warn";
}

function sourceText(source?: string): string {
  return (
    {
      custom: "自定义路径",
      PATH: "PATH",
      shell_path: "登录 shell PATH",
      common_dir: "常见安装目录",
      codex_app: "Codex 桌面版内置",
    } as Record<string, string>
  )[source || ""] || source || "—";
}

function shellText(scan: LocalCliScan | null): string {
  const h = scan?.shell_hydration;
  if (!h) return "未扫描";
  if (h.ok) return `${h.shell}，读取到 ${h.segments} 个目录`;
  return `未使用：${h.reason}`;
}

export default function SettingsPage() {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [templates, setTemplates] = useState<PromptTemplate[]>([]);
  const [activeCode, setActiveCode] = useState("P1");
  const [apiKey, setApiKey] = useState("");
  const [error, setError] = useState("");
  const [ok, setOk] = useState("");
  const [busy, setBusy] = useState(false);
  const [scan, setScan] = useState<LocalCliScan | null>(null);
  const clis = scan?.items || [];
  const [cliTests, setCliTests] = useState<Record<string, LocalCliTestResult | "running">>({});

  async function scanClis(refresh = false) {
    try {
      setScan(await api.listLocalClis(refresh));
    } catch (err) {
      setError((err as Error).message);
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
    const [st, tpls] = await Promise.all([api.getSettings(), api.listTemplates()]);
    setSettings(st);
    setTemplates(tpls.items);
  }

  useEffect(() => {
    reload().catch((err: Error) => setError(err.message));
    scanClis(false);
  }, []);

  if (!settings) {
    return <div className="card">正在加载设置…</div>;
  }

  const currentTemplate = templates.find((t) => t.code === activeCode) || templates[0];

  async function save(partial: Record<string, unknown> = {}) {
    setBusy(true);
    setError("");
    setOk("");
    try {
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
        ...partial,
      };
      if (apiKey.trim()) payload.api_key = apiKey.trim();
      const saved = await api.saveSettings(payload);
      setSettings(saved);
      setApiKey("");
      setOk("设置已保存。API Key 仅保存在本机，界面以掩码显示。");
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
          <h2>设置</h2>
          <p>默认使用网页 AI 一键联动，无需填写 API Key。密钥只存在本机，备份不含 Key。</p>
        </div>
      </div>
      {error || ok ? (
        <div className="flash-bar">
          {error ? <div className="error">{error}</div> : null}
          {ok ? <div className="success">{ok}</div> : null}
        </div>
      ) : null}



      <div className="card">
        <h3>AI 默认模式</h3>
        <div className="mode-switch">
          <div
            className={`mode-card ${settings.ai_mode === "A" ? "active" : ""}`}
            onClick={() => setSettings({ ...settings, ai_mode: "A" })}
          >
            <h4>模式 A · 网页 AI 联动</h4>
            <p>免 API Key。复制提示词，打开 DeepSeek / 通义 / ChatGPT / Gemini，再粘贴 JSON 回填。</p>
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
            <p>使用本机已登录的 Gemini / Codex / Claude / Grok CLI，优先本地订阅。（Antigravity CLI 暂未开放）</p>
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
                  {cli.name} <span className={`tag ${statusTagClass(cli.status)}`}>{statusText(cli.status)}</span>
                </h4>
                <p>{cli.found ? `${cli.path}（来源：${sourceText(cli.source)}）` : cli.notes}</p>
                {cli.found ? <p>版本：{cli.version || "未知"}</p> : null}
                {cli.desktop_app_found ? <p className="muted">桌面版：{cli.desktop_app_path}</p> : null}
                {!cli.found && cli.install_hint ? <p className="muted">安装提示：{cli.install_hint}</p> : null}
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
            发现顺序：当前 PATH → 登录 shell PATH（{shellText(scan)}）→ 常见安装目录（Homebrew、~/.local/bin、Volta、asdf/mise shims、nvm/fnm、pnpm/yarn/bun、~/.grok/bin）→ Codex / ChatGPT 桌面版内置 CLI。
            真实路径不在可信安装目录内的可执行文件会被忽略。Antigravity 仅检测，不会作为执行后端。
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
            <span>API Key {settings.api_key_set ? `（已保存 ${settings.api_key_masked}）` : "（未设置）"}</span>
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
          <button
            onClick={() => save({ api_key: "" })}
            disabled={busy || !settings.api_key_set}
          >
            清除本机 Key
          </button>
        </div>
      </CollapsibleSection>

      <CollapsibleSection
        title="模式 C 占位"
        summary="预留，当前不调用"
        defaultOpen={settings.ai_mode === "C"}
      >
        <div className="grid-2">
          <label className="field">
            <span>CLI 名称</span>
            <input
              value={settings.cli_name || ""}
              onChange={(e) => setSettings({ ...settings, cli_name: e.target.value })}
              placeholder="例如 gemini / qwen"
            />
          </label>
          <label className="field">
            <span>CLI 路径</span>
            <input
              value={settings.cli_path || ""}
              onChange={(e) => setSettings({ ...settings, cli_path: e.target.value })}
              placeholder="本机可执行文件路径（M1 不调用）"
            />
          </label>
        </div>
        <p className="muted">M1 仅保留抽象 Provider 接口与设置位，不会实际调用本机 CLI。</p>
        <button onClick={() => save()} disabled={busy}>
          保存 CLI 占位
        </button>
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
                  prev.map((t) => (t.code === currentTemplate.code ? { ...t, body: e.target.value } : t)),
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
        <p className="muted">导出 zip，包含本地数据库与公开设置。默认不含 API Key。</p>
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
