import { useEffect, useMemo, useState } from "react";
import { useOutletContext } from "react-router-dom";
import CollapsibleSection from "../components/CollapsibleSection";
import ProfileContextBar from "../components/ProfileContextBar";
import { api } from "../api";
import { safeHttpUrl } from "../safeUrl";
import type {
  Certification,
  ExclusionRules,
  HsCode,
  PrepareResult,
  ProductLine,
  Profile,
  SellingPoint,
  Settings,
  TargetMarket,
} from "../types";

type Ctx = {
  refreshDash?: () => void;
  currentProfileId?: number | null;
  profileEpoch?: number;
  openCreateCategory?: () => void;
};

const emptyProfile = (): Partial<Profile> => ({
  name: "",
  company_name: "",
  website: "",
  marketplace_url: "",
  location: "",
  positioning: "",
  product_lines: [],
  selling_points: [],
  certifications: [],
  moq: "",
  lead_time: "",
  price_range: "",
  trade_terms: "",
  target_markets: [],
  buyer_types: [],
  keywords: {},
  hs_codes: [],
  exclusion_rules: { types: [], keywords: [], self_names: [] },
  pending_fields: [],
  sender_signature: "",
  extra: {},
});

export default function ProfilesPage() {
  const ctx = useOutletContext<Ctx>();
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [current, setCurrent] = useState<Profile | null>(null);
  const [draft, setDraft] = useState<Partial<Profile>>(emptyProfile());
  const [settings, setSettings] = useState<Settings | null>(null);
  const [error, setError] = useState("");
  const [ok, setOk] = useState("");
  const [busy, setBusy] = useState(false);
  const [webAiId, setWebAiId] = useState("deepseek");
  const [prepared, setPrepared] = useState<PrepareResult | null>(null);
  const [paste, setPaste] = useState("");

  const conflictIndexes = useMemo(() => {
    const set = new Set<number>();
    (current?.conflict_items || []).forEach((item) => {
      if (item.field === "selling_points" && typeof item.index === "number") set.add(item.index);
    });
    return set;
  }, [current]);

  async function reload(selectId?: number) {
    const [list, st] = await Promise.all([api.listProfiles(), api.getSettings()]);
    setProfiles(list.items);
    setSettings(st);
    setWebAiId(st.default_web_ai_id || "deepseek");
    const id = selectId || list.current_profile_id || list.items[0]?.id;
    if (id) {
      const profile = list.items.find((p) => p.id === id) || (await api.getProfile(id));
      setCurrent(profile);
      setDraft(profile);
    } else {
      setCurrent(null);
      setDraft(emptyProfile());
    }
    ctx.refreshDash?.();
  }

  useEffect(() => {
    reload(ctx.currentProfileId || undefined).catch((err: Error) => setError(err.message));
  }, [ctx.profileEpoch, ctx.currentProfileId]);

  function patch<K extends keyof Profile>(key: K, value: Profile[K]) {
    setDraft((prev) => ({ ...prev, [key]: value }));
  }

  async function save() {
    setBusy(true);
    setError("");
    setOk("");
    try {
      if (!draft.name?.trim()) throw new Error("请填写品类 / 产品名称");
      const saved = current
        ? await api.updateProfile(current.id, draft)
        : await api.createProfile(draft);
      setOk("档案已保存");
      await reload(saved.id);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function createBlank() {
    setCurrent(null);
    setDraft({ ...emptyProfile(), name: "未命名产品档案" });
    setPrepared(null);
    setOk("");
  }

  async function importSeed() {
    const exists = profiles.some((p) => p.is_seed || p.name === "保洋泳池");
    if (
      exists &&
      !window.confirm("已存在保洋泳池预置档案。重新导入会覆盖该档案当前内容，是否继续？")
    ) {
      return;
    }
    setBusy(true);
    setError("");
    setOk("");
    try {
      const result = await api.importBaoyang();
      setOk(`已导入保洋泳池预置配置（${result.profile.product_lines.length} 条产品线）。冲突项已标为「待确认」。`);
      await reload(result.profile.id);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function removeCurrent() {
    if (!current) return;
    if (!window.confirm(`确定删除档案「${current.name}」？`)) return;
    setBusy(true);
    try {
      await api.deleteProfile(current.id);
      setOk("档案已删除");
      await reload();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function switchProfile(id: number) {
    await api.activateProfile(id);
    await reload(id);
    setPrepared(null);
  }

  async function prepareSourcing() {
    if (!current) {
      setError("请先保存产品档案");
      return;
    }
    setBusy(true);
    setError("");
    setOk("");
    try {
      const result = await api.prepareNode("sourcing", {
        profile_id: current.id,
        mode: settings?.ai_mode || "A",
        web_ai_id: webAiId,
      });
      setPrepared(result);
      await navigator.clipboard.writeText(result.prompt);
      const target =
        result.web_ai_targets.find((t) => t.id === webAiId) || result.selected_web_ai;
      const openUrl = safeHttpUrl(target?.url);
      if (openUrl) window.open(openUrl, "_blank", "noopener,noreferrer");
      setOk("提示词已复制。请在打开的网页 AI 中粘贴，再把返回的 JSON 贴回下方。");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function executeSourcing() {
    if (!current) return;
    setBusy(true);
    setError("");
    try {
      const mode = settings?.ai_mode === "local_cli" ? "local_cli" : "B";
      const result = await api.executeNode("sourcing", {
        profile_id: current.id,
        mode,
      });
      setOk(mode === "local_cli" ? "已通过本机 CLI 生成并写回买家画像" : "已通过兼容 API 生成并写回买家画像");
      if (result.applied.profile) await reload(result.applied.profile.id);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function applyPaste() {
    if (!current || !prepared) return;
    setBusy(true);
    setError("");
    setOk("");
    try {
      const result = await api.applyNode("sourcing", {
        job_id: prepared.job_id,
        profile_id: current.id,
        raw_text: paste,
      });
      setOk("Schema 校验通过，买家画像已写回产品档案");
      setPaste("");
      if (result.applied.profile) await reload(result.applied.profile.id);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const keywordsText = Object.entries(draft.keywords || {})
    .map(([k, v]) => `${k}: ${(v || []).join(", ")}`)
    .join("\n");

  return (
    <div>
      <div className="page-head">
        <div>
          <h2>产品建档与买家画像</h2>
          <p>只需品类 / 产品名称即可保存。公司名、官网、市场和署名都可以稍后补全。保洋泳池与保温杯是可编辑、可删除的示例。</p>
        </div>
        <div className="btn-row">
          <button className="primary" onClick={() => ctx.openCreateCategory?.() || createBlank()}>
            + 新建品类
          </button>
          <button onClick={createBlank}>新建空白档案</button>
          <button className="navy" onClick={importSeed} disabled={busy}>
            一键导入保洋泳池预置配置
          </button>
        </div>
      </div>

      {error || ok ? (
        <div className="flash-bar">
          {error ? <div className="error">{error}</div> : null}
          {ok ? <div className="success">{ok}</div> : null}
        </div>
      ) : null}

      <ProfileContextBar />

      {current ? (
      <div className="card" id="ai-profile-card">
        <h3>AI 生成 / 优化买家画像（sourcing 节点）</h3>
        <p className="muted">
          默认模式 A：复制带完整上下文的提示词，打开网页 AI，再把 JSON 粘贴回来校验入库。模式 B 可在设置中开启后直连。
        </p>
        <div className="grid-2">
          <label className="field">
            <span>网页 AI</span>
            <select value={webAiId} onChange={(e) => setWebAiId(e.target.value)}>
              {(settings?.web_ai_targets || []).map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>当前模式</span>
            <input value={`模式 ${settings?.ai_mode || "A"}`} readOnly />
          </label>
        </div>
        <div className="btn-row" style={{ marginTop: 12 }}>
          <button className="primary" onClick={prepareSourcing} disabled={busy || !current}>
            复制提示词并打开网页 AI
          </button>
          {settings?.ai_mode === "B" || settings?.ai_mode === "local_cli" ? (
            <button className="navy" onClick={executeSourcing} disabled={busy || !current}>
              {settings?.ai_mode === "local_cli" ? "使用本机 CLI 直接生成" : "使用兼容 API 直接生成"}
            </button>
          ) : null}
        </div>
        {prepared ? (
          <div style={{ marginTop: 12 }}>
            <label className="field">
              <span>已生成提示词（任务 #{prepared.job_id}）</span>
              <textarea className="prompt-box" readOnly value={prepared.prompt} />
            </label>
            <div className="btn-row" style={{ margin: "8px 0" }}>
              <button
                onClick={() => navigator.clipboard.writeText(prepared.prompt)}
              >
                再次复制提示词
              </button>
            </div>
            <label className="field">
              <span>粘贴 AI 返回的 JSON</span>
              <textarea
                className="prompt-box"
                value={paste}
                onChange={(e) => setPaste(e.target.value)}
                placeholder='{"target_markets":[...],"buyer_types":[...],"keywords":{...},"hs_codes":[...],"exclusion_rules":{...}}'
              />
            </label>
            <button className="primary" onClick={applyPaste} disabled={busy || !paste.trim()}>
              校验并写回档案
            </button>
          </div>
        ) : null}
      </div>
      ) : null}

      {profiles.length === 0 && !draft.name ? (
        <div className="card empty">
          <h3>还没有产品档案</h3>
          <p className="muted">新建一个品类名称即可开始。示例档案可随时编辑或删除。</p>
          <div className="btn-row" style={{ justifyContent: "center" }}>
            <button className="primary" onClick={() => ctx.openCreateCategory?.() || createBlank()}>
              + 新建品类
            </button>
            <button className="navy" onClick={importSeed}>
              导入保洋预置
            </button>
          </div>
        </div>
      ) : (
        <div className="split">
          <div className="card profile-list">
            <h3>档案列表</h3>
            {profiles.map((item) => (
              <button
                key={item.id}
                className={current?.id === item.id ? "active" : ""}
                onClick={() => switchProfile(item.id)}
              >
                <span>{item.name}</span>
                {item.is_seed ? <span className="tag">预置</span> : null}
              </button>
            ))}
          </div>

          <div>
            {(current?.conflict_items || []).length > 0 ? (
              <div className="card">
                <h3>冲突项</h3>
                {current!.conflict_items.map((item, idx) => (
                  <div className="conflict-box" key={idx}>
                    <span className="tag conflict">{item.label}</span>
                    <strong>{item.title}</strong>
                    <div className="muted">{item.detail || item.note}</div>
                  </div>
                ))}
              </div>
            ) : null}

            {(current?.pending_tags || []).length > 0 ? (
              <div className="card">
                <h3>待补充</h3>
                {current!.pending_tags.map((tag) => (
                  <span className="tag warn" key={tag}>
                    {tag}
                  </span>
                ))}
              </div>
            ) : null}

            <div className="card">
              <h3>基本信息</h3>
              <div className="grid-2">
                <label className="field">
                  <span>品类 / 产品名称</span>
                  <input value={draft.name || ""} onChange={(e) => patch("name", e.target.value)} />
                </label>
                <label className="field">
                  <span>对外署名公司名（选填）</span>
                  <input
                    value={draft.company_name || ""}
                    onChange={(e) => patch("company_name", e.target.value)}
                  />
                </label>
                <label className="field">
                  <span>官网（选填）</span>
                  <input value={draft.website || ""} onChange={(e) => patch("website", e.target.value)} />
                </label>
                <label className="field">
                  <span>平台店铺</span>
                  <input
                    value={draft.marketplace_url || ""}
                    onChange={(e) => patch("marketplace_url", e.target.value)}
                  />
                </label>
                <label className="field">
                  <span>所在地</span>
                  <input value={draft.location || ""} onChange={(e) => patch("location", e.target.value)} />
                </label>
                <label className="field">
                  <span>邮件署名（选填）</span>
                  <input
                    value={draft.sender_signature || ""}
                    onChange={(e) => patch("sender_signature", e.target.value)}
                  />
                </label>
              </div>
              <label className="field" style={{ marginTop: 12 }}>
                <span>定位说明</span>
                <textarea
                  value={draft.positioning || ""}
                  onChange={(e) => patch("positioning", e.target.value)}
                />
              </label>
            </div>

            <CollapsibleSection title="产品线" summary="产品线与关键词">
              <table className="table">
                <thead>
                  <tr>
                    <th>英文名</th>
                    <th>中文名</th>
                    <th>来源</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {(draft.product_lines || []).map((line, idx) => (
                    <tr key={idx}>
                      <td>
                        <input
                          value={line.name || ""}
                          onChange={(e) => {
                            const next = [...(draft.product_lines || [])];
                            next[idx] = { ...line, name: e.target.value };
                            patch("product_lines", next);
                          }}
                        />
                      </td>
                      <td>
                        <input
                          value={line.zh || ""}
                          onChange={(e) => {
                            const next = [...(draft.product_lines || [])];
                            next[idx] = { ...line, zh: e.target.value };
                            patch("product_lines", next);
                          }}
                        />
                      </td>
                      <td>
                        <input
                          value={line.source || ""}
                          onChange={(e) => {
                            const next = [...(draft.product_lines || [])];
                            next[idx] = { ...line, source: e.target.value };
                            patch("product_lines", next);
                          }}
                        />
                      </td>
                      <td>
                        <button
                          onClick={() =>
                            patch(
                              "product_lines",
                              (draft.product_lines || []).filter((_, i) => i !== idx),
                            )
                          }
                        >
                          删除
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <button
                onClick={() =>
                  patch("product_lines", [
                    ...(draft.product_lines || []),
                    { name: "", zh: "", features: [] } as ProductLine,
                  ])
                }
              >
                添加产品线
              </button>
            </CollapsibleSection>

            <CollapsibleSection title="卖点" summary="卖点与核实状态">
              {(draft.selling_points || []).map((point, idx) => (
                <div
                  key={idx}
                  className={point.status === "conflict" || conflictIndexes.has(idx) ? "conflict-box" : ""}
                  style={{ marginBottom: 8 }}
                >
                  {point.status === "conflict" ? <span className="tag conflict">待确认</span> : null}
                  <div className="grid-2">
                    <label className="field">
                      <span>内容</span>
                      <input
                        value={point.text || ""}
                        onChange={(e) => {
                          const next = [...(draft.selling_points || [])];
                          next[idx] = { ...point, text: e.target.value };
                          patch("selling_points", next);
                        }}
                      />
                    </label>
                    <label className="field">
                      <span>核实状态</span>
                      <select
                        value={point.status || "claimed"}
                        onChange={(e) => {
                          const next = [...(draft.selling_points || [])];
                          next[idx] = { ...point, status: e.target.value };
                          patch("selling_points", next);
                        }}
                      >
                        <option value="claimed">页面声称</option>
                        <option value="verified">已核实</option>
                        <option value="unverified">未核实</option>
                        <option value="conflict">冲突待确认</option>
                      </select>
                    </label>
                    <label className="field">
                      <span>来源</span>
                      <input
                        value={point.source || ""}
                        onChange={(e) => {
                          const next = [...(draft.selling_points || [])];
                          next[idx] = { ...point, source: e.target.value };
                          patch("selling_points", next);
                        }}
                      />
                    </label>
                    <label className="field">
                      <span>来源链接</span>
                      <input
                        value={point.url || ""}
                        onChange={(e) => {
                          const next = [...(draft.selling_points || [])];
                          next[idx] = { ...point, url: e.target.value };
                          patch("selling_points", next);
                        }}
                      />
                    </label>
                  </div>
                  {point.note ? <p className="muted">{point.note}</p> : null}
                  <button
                    onClick={() =>
                      patch(
                        "selling_points",
                        (draft.selling_points || []).filter((_, i) => i !== idx),
                      )
                    }
                  >
                    删除卖点
                  </button>
                </div>
              ))}
              <button
                onClick={() =>
                  patch("selling_points", [
                    ...(draft.selling_points || []),
                    { text: "", status: "claimed" } as SellingPoint,
                  ])
                }
              >
                添加卖点
              </button>
            </CollapsibleSection>

            <CollapsibleSection title="待确认冲突词" summary="冲突词">
              <p className="muted">只拦截这里显式列出的词。未配置时不会按其他企业的冲突项误拦。</p>
              <label className="field">
                <span>每行一个冲突词</span>
                <textarea
                  value={((draft.extra?.conflict_needles as string[] | undefined) || []).join("\n")}
                  onChange={(e) =>
                    patch("extra", {
                      ...(draft.extra || {}),
                      conflict_needles: e.target.value
                        .split(/\n+/)
                        .map((item) => item.trim())
                        .filter(Boolean),
                    })
                  }
                  placeholder="例如：未确认的法定名称、面积或测试时长"
                  style={{ minHeight: 120 }}
                />
              </label>
            </CollapsibleSection>

            <CollapsibleSection title="认证与商务条款" summary="认证、MOQ、交期">
              {(draft.certifications || []).map((cert, idx) => (
                <div className="grid-3" key={idx} style={{ marginBottom: 8 }}>
                  <input
                    placeholder="认证名"
                    value={cert.name || ""}
                    onChange={(e) => {
                      const next = [...(draft.certifications || [])];
                      next[idx] = { ...cert, name: e.target.value };
                      patch("certifications", next);
                    }}
                  />
                  <select
                    value={cert.status || "unverified"}
                    onChange={(e) => {
                      const next = [...(draft.certifications || [])];
                      next[idx] = { ...cert, status: e.target.value };
                      patch("certifications", next);
                    }}
                  >
                    <option value="unverified">未核实</option>
                    <option value="verified">已核实</option>
                  </select>
                  <button
                    onClick={() =>
                      patch(
                        "certifications",
                        (draft.certifications || []).filter((_, i) => i !== idx),
                      )
                    }
                  >
                    删除
                  </button>
                </div>
              ))}
              <button
                onClick={() =>
                  patch("certifications", [
                    ...(draft.certifications || []),
                    { name: "", status: "unverified" } as Certification,
                  ])
                }
              >
                添加认证
              </button>
              <div className="grid-2" style={{ marginTop: 12 }}>
                <label className="field">
                  <span>MOQ</span>
                  <input value={draft.moq || ""} onChange={(e) => patch("moq", e.target.value)} />
                </label>
                <label className="field">
                  <span>交期</span>
                  <input value={draft.lead_time || ""} onChange={(e) => patch("lead_time", e.target.value)} />
                </label>
                <label className="field">
                  <span>价格带（选填）</span>
                  <input
                    value={draft.price_range || ""}
                    onChange={(e) => patch("price_range", e.target.value)}
                  />
                </label>
                <label className="field">
                  <span>贸易术语</span>
                  <input
                    value={draft.trade_terms || ""}
                    onChange={(e) => patch("trade_terms", e.target.value)}
                  />
                </label>
              </div>
            </CollapsibleSection>

            <CollapsibleSection title="买家画像" summary="目标市场、买家类型、排除规则">
              <p className="muted">可由 sourcing 节点生成，也可手工修改后保存。HS 编码一律视为候选，需核实。</p>
              <label className="field">
                <span>目标市场（选填，每行：市场,优先级）</span>
                <textarea
                  value={(draft.target_markets || [])
                    .map((m) => `${m.market}${m.priority ? "," + m.priority : ""}`)
                    .join("\n")}
                  onChange={(e) => {
                    const target_markets: TargetMarket[] = e.target.value
                      .split("\n")
                      .map((line) => line.trim())
                      .filter(Boolean)
                      .map((line) => {
                        const [market, priority] = line.split(",");
                        return { market: market.trim(), priority: priority ? Number(priority) : 1 };
                      });
                    patch("target_markets", target_markets);
                  }}
                />
              </label>
              <label className="field" style={{ marginTop: 10 }}>
                <span>买家类型（选填，每行一个）</span>
                <textarea
                  value={(draft.buyer_types || []).join("\n")}
                  onChange={(e) =>
                    patch(
                      "buyer_types",
                      e.target.value.split("\n").map((s) => s.trim()).filter(Boolean),
                    )
                  }
                />
              </label>
              <label className="field" style={{ marginTop: 10 }}>
                <span>英文关键词（选填，每行：产品线: kw1, kw2；不填时用品类名称兜底）</span>
                <textarea
                  value={keywordsText}
                  onChange={(e) => {
                    const keywords: Record<string, string[]> = {};
                    e.target.value.split("\n").forEach((line) => {
                      const idx = line.indexOf(":");
                      if (idx < 0) return;
                      const key = line.slice(0, idx).trim();
                      const values = line
                        .slice(idx + 1)
                        .split(",")
                        .map((s) => s.trim())
                        .filter(Boolean);
                      if (key) keywords[key] = values;
                    });
                    patch("keywords", keywords);
                  }}
                />
              </label>
              <h3 style={{ marginTop: 16 }}>HS 候选</h3>
              {(draft.hs_codes || []).map((hs, idx) => (
                <div className="grid-3" key={idx} style={{ marginBottom: 8 }}>
                  <input
                    value={hs.code || ""}
                    onChange={(e) => {
                      const next = [...(draft.hs_codes || [])];
                      next[idx] = { ...hs, code: e.target.value, status: "candidate_needs_verification" };
                      patch("hs_codes", next);
                    }}
                  />
                  <input
                    value={hs.applies_to || ""}
                    placeholder="适用产品"
                    onChange={(e) => {
                      const next = [...(draft.hs_codes || [])];
                      next[idx] = { ...hs, applies_to: e.target.value };
                      patch("hs_codes", next);
                    }}
                  />
                  <span className="tag warn">候选，需核实</span>
                </div>
              ))}
              <button
                onClick={() =>
                  patch("hs_codes", [
                    ...(draft.hs_codes || []),
                    { code: "", status: "candidate_needs_verification" } as HsCode,
                  ])
                }
              >
                添加 HS 候选
              </button>
              <label className="field" style={{ marginTop: 12 }}>
                <span>排除关键词（逗号分隔）</span>
                <input
                  value={(draft.exclusion_rules?.keywords || []).join(", ")}
                  onChange={(e) => {
                    const exclusion_rules: ExclusionRules = {
                      ...(draft.exclusion_rules || {}),
                      keywords: e.target.value.split(",").map((s) => s.trim()).filter(Boolean),
                    };
                    patch("exclusion_rules", exclusion_rules);
                  }}
                />
              </label>
            </CollapsibleSection>

            <div className="btn-row">
              <button className="primary" onClick={save} disabled={busy}>
                保存档案
              </button>
              {current ? (
                <button className="danger" onClick={removeCurrent} disabled={busy}>
                  删除档案
                </button>
              ) : null}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
