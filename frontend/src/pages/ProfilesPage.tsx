import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useOutletContext, useSearchParams } from "react-router-dom";
import { api } from "../api";
import CollapsibleSection from "../components/CollapsibleSection";
import Icon from "../components/Icons";
import MultiSelectDropdown, { type MultiSelectOption } from "../components/MultiSelectDropdown";
import {
  COUNTRY_OPTIONS,
  extractProfileCountries,
  extractProfileKeywords,
  formatDateTimeShort,
  profileLinkedCount,
} from "../constants";
import { profileTitle } from "../profileLabel";
import type {
  Certification,
  ExclusionRules,
  HsCode,
  ProductLine,
  Profile,
  ProfileChatMessage,
  SellingPoint,
  TargetMarket,
} from "../types";

type Ctx = {
  refreshDash?: () => Promise<void> | void;
  currentProfileId?: number | null;
  profileEpoch?: number;
};

type DrawerMode = "create" | "edit" | "copy" | "detail" | null;

type Props = {
  embedded?: boolean;
  onUseProfile?: (profile: Profile) => void;
};

const emptyProfileDraft = (): Partial<Profile> => ({
  name: "",
  target_product: "",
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
  exclusion_rules: {
    types: ["peer_factory", "freight_forwarder"],
    keywords: ["manufacturer", "factory", "freight forwarder"],
    self_names: [],
  },
  pending_fields: [],
  sender_signature: "",
  extra: {},
});

function summarizeProductsAndPoints(p: Profile): {
  targetProduct: string;
  products: string;
  points: string;
} {
  const prods = (p.product_lines || [])
    .map((line) => (typeof line === "string" ? line : line.zh || line.name || ""))
    .map((s) => s.trim())
    .filter(Boolean);
  const pts = (p.selling_points || [])
    .map((pt) => (typeof pt === "string" ? pt : pt.text || ""))
    .map((s) => s.trim())
    .filter(Boolean);
  const tp = (p.target_product || "").trim() || prods[0] || "";
  return {
    targetProduct: tp,
    products: prods.length
      ? prods.slice(0, 3).join("、") + (prods.length > 3 ? ` 等${prods.length}项` : "")
      : tp || "未填写产品线",
    points: pts.length ? pts.slice(0, 2).join("；") : p.moq ? `MOQ ${p.moq}` : "暂无卖点摘要",
  };
}

function summarizeCountries(p: Profile): string[] {
  return (p.target_markets || [])
    .map((m) => (typeof m === "string" ? m : m.market || ""))
    .map((s) => s.trim())
    .filter(Boolean);
}

function formatKeywordsTextarea(kw?: Record<string, string[]>): string {
  if (!kw) return "";
  return Object.entries(kw)
    .map(([group, words]) => {
      const list = (words || []).filter(Boolean);
      return list.length ? `${group}: ${list.join(", ")}` : "";
    })
    .filter(Boolean)
    .join("\n");
}

function parseKeywordsTextarea(raw: string, fallbackBucket = "Core Keywords"): Record<string, string[]> {
  const out: Record<string, string[]> = {};
  for (const rawLine of raw.split("\n")) {
    const line = rawLine.trim();
    if (!line) continue;
    const colonIdx = line.indexOf(":") >= 0 ? line.indexOf(":") : line.indexOf("：");
    if (colonIdx > 0) {
      const key = line.slice(0, colonIdx).trim();
      const words = line
        .slice(colonIdx + 1)
        .split(/[,，]/)
        .map((s) => s.trim())
        .filter(Boolean);
      if (key && words.length) out[key] = words;
    } else {
      const words = line
        .split(/[,，]/)
        .map((s) => s.trim())
        .filter(Boolean);
      if (words.length) {
        out[fallbackBucket] = [...(out[fallbackBucket] || []), ...words];
      }
    }
  }
  return out;
}

export default function ProfilesPage({ embedded = false, onUseProfile }: Props) {
  const ctx = useOutletContext<Ctx>() || {};
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();

  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [currentId, setCurrentId] = useState<number | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [expandedRowId, setExpandedRowId] = useState<number | null>(null);
  const [confirmDeleteProfile, setConfirmDeleteProfile] = useState<Profile | null>(null);

  // 右侧抽屉状态
  const [drawerMode, setDrawerMode] = useState<DrawerMode>(null);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [draft, setDraft] = useState<Partial<Profile>>(emptyProfileDraft());
  const [keywordsText, setKeywordsText] = useState("");

  // 抽屉内 AI 对话引导状态
  const [aiSessionId, setAiSessionId] = useState<string | null>(null);
  const [aiMessages, setAiMessages] = useState<ProfileChatMessage[]>([]);
  const [aiInput, setAiInput] = useState("");
  const [aiDraftResult, setAiDraftResult] = useState<Partial<Profile> | null>(null);
  const [aiPct, setAiPct] = useState(0);
  const [aiExtracted, setAiExtracted] = useState<string[]>([]);
  const [aiBusy, setAiBusy] = useState(false);
  const [aiCollapsed, setAiCollapsed] = useState(false);
  const chatEndRef = useRef<HTMLDivElement | null>(null);

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [ok, setOk] = useState("");

  async function reload() {
    const list = await api.listProfiles();
    setProfiles(list.items);
    setCurrentId(list.current_profile_id);
    await ctx.refreshDash?.();
  }

  useEffect(() => {
    reload().catch((err: Error) => setError(err.message));
  }, [ctx.profileEpoch]);

  useEffect(() => {
    if (searchParams.get("create") === "1") {
      openCreateDrawer();
      const next = new URLSearchParams(searchParams);
      next.delete("create");
      setSearchParams(next, { replace: true });
    }
  }, [searchParams]);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [aiMessages.length]);

  // 统计同一归一化目标产品关联的画像数，用于标识跨国自动合并分组
  const productGroupCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const item of profiles) {
      const key = (item.normalized_target_product || "").trim();
      if (key) counts[key] = (counts[key] || 0) + 1;
    }
    return counts;
  }, [profiles]);

  const filteredProfiles = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return profiles;
    return profiles.filter((item) => {
      const kw = extractProfileKeywords(item).join(" ");
      const mk = summarizeCountries(item).join(" ");
      const prod = summarizeProductsAndPoints(item);
      const blob = `${item.name} ${item.target_product || ""} ${item.company_name || ""} ${item.positioning || ""} ${prod.products} ${prod.points} ${mk} ${kw}`.toLowerCase();
      return blob.includes(q);
    });
  }, [profiles, searchQuery]);

  const countryOptions: MultiSelectOption[] = useMemo(() => {
    const existing = new Set(COUNTRY_OPTIONS.map((c) => c.value));
    const extras: MultiSelectOption[] = [];
    for (const m of draft.target_markets || []) {
      const val = typeof m === "string" ? m : m.market;
      if (val && !existing.has(val)) {
        existing.add(val);
        extras.push({ value: val, label: val, shortLabel: val });
      }
    }
    return [
      ...COUNTRY_OPTIONS.map((c) => ({ value: c.value, label: c.label, shortLabel: c.zh })),
      ...extras,
    ];
  }, [draft.target_markets]);

  const selectedDraftCountries = useMemo(() => extractProfileCountries(draft), [draft]);

  function resetAiAssistant(seedProfile?: Partial<Profile> | null, pid?: number | null) {
    setAiSessionId(null);
    setAiMessages([]);
    setAiInput("");
    setAiDraftResult(null);
    setAiExtracted([]);
    setAiPct(0);
    setAiCollapsed(false);
    setAiBusy(true);
    api
      .profileAiChat({
        profile_id: pid || undefined,
        current_profile: seedProfile || undefined,
      })
      .then((res) => {
        setAiSessionId(res.session_id);
        setAiMessages(res.messages || [{ role: "assistant", content: res.reply }]);
        setAiDraftResult(res.draft_profile);
        setAiPct(res.completion_pct);
      })
      .catch(() => {
        setAiMessages([
          {
            role: "assistant",
            content:
              "您好！请直接用中文描述您的目标产品、目标国家、优势卖点或买家类型（例如：我们主营太阳能逆变器 Solar Inverter，有 CE/UL 认证，主要开发美国和德国进口商），我会帮您自动整理并一键回填表单。",
          },
        ]);
      })
      .finally(() => setAiBusy(false));
  }

  function openCreateDrawer() {
    const fresh = emptyProfileDraft();
    setEditingId(null);
    setDraft(fresh);
    setKeywordsText("");
    setDrawerMode("create");
    setError("");
    setOk("");
    resetAiAssistant(fresh, null);
  }

  function openEditDrawer(item: Profile) {
    const cloned = JSON.parse(JSON.stringify(item)) as Partial<Profile>;
    setEditingId(item.id);
    setDraft(cloned);
    setKeywordsText(formatKeywordsTextarea(item.keywords));
    setDrawerMode("edit");
    setError("");
    setOk("");
    resetAiAssistant(cloned, item.id);
  }

  function openCopyDrawer(item: Profile) {
    const cloned = JSON.parse(JSON.stringify(item)) as Partial<Profile>;
    delete cloned.id;
    cloned.is_seed = 0;
    cloned.name = item.name ? `${item.name} - 副本` : "";
    setEditingId(null);
    setDraft(cloned);
    setKeywordsText(formatKeywordsTextarea(item.keywords));
    setDrawerMode("copy");
    setError("");
    setOk("");
    resetAiAssistant(cloned, null);
  }

  function openDetailDrawer(item: Profile) {
    setEditingId(item.id);
    setDraft(item);
    setKeywordsText(formatKeywordsTextarea(item.keywords));
    setDrawerMode("detail");
  }

  function closeDrawer() {
    setDrawerMode(null);
    setEditingId(null);
  }

  function patch<K extends keyof Profile>(key: K, value: Profile[K]) {
    setDraft((prev) => ({ ...prev, [key]: value }));
  }

  async function sendAiChat() {
    const msg = aiInput.trim();
    if (!msg || aiBusy) return;
    setAiInput("");
    const optimistic: ProfileChatMessage[] = [...aiMessages, { role: "user", content: msg }];
    setAiMessages(optimistic);
    setAiBusy(true);
    try {
      const res = await api.profileAiChat({
        session_id: aiSessionId,
        message: msg,
        current_profile: draft,
        profile_id: drawerMode === "edit" ? editingId : undefined,
      });
      setAiSessionId(res.session_id);
      setAiMessages(res.messages);
      setAiDraftResult(res.draft_profile);
      setAiPct(res.completion_pct);
      setAiExtracted(res.extracted_in_turn || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "AI 助手请求失败");
    } finally {
      setAiBusy(false);
    }
  }

  function applyAiResultToForm() {
    if (!aiDraftResult) return;
    const nextProductLines =
      aiDraftResult.product_lines && aiDraftResult.product_lines.length > 0
        ? aiDraftResult.product_lines
        : draft.product_lines || [];
    const inferredTargetProduct =
      (aiDraftResult.target_product || "").trim() ||
      (nextProductLines[0]?.name || "").trim() ||
      (nextProductLines[0]?.zh || "").trim() ||
      (draft.target_product || "").trim();

    const merged: Partial<Profile> = {
      ...draft,
      name: draft.name?.trim() ? draft.name : aiDraftResult.name || "",
      target_product: inferredTargetProduct,
      positioning: aiDraftResult.positioning || draft.positioning || "",
      product_lines: nextProductLines,
      selling_points:
        aiDraftResult.selling_points && aiDraftResult.selling_points.length > 0
          ? aiDraftResult.selling_points
          : draft.selling_points || [],
      certifications:
        aiDraftResult.certifications && aiDraftResult.certifications.length > 0
          ? aiDraftResult.certifications
          : draft.certifications || [],
      moq: aiDraftResult.moq || draft.moq || "",
      lead_time: aiDraftResult.lead_time || draft.lead_time || "",
      target_markets:
        aiDraftResult.target_markets && aiDraftResult.target_markets.length > 0
          ? aiDraftResult.target_markets
          : draft.target_markets || [],
      buyer_types:
        aiDraftResult.buyer_types && aiDraftResult.buyer_types.length > 0
          ? aiDraftResult.buyer_types
          : draft.buyer_types || [],
      keywords:
        aiDraftResult.keywords && Object.keys(aiDraftResult.keywords).length > 0
          ? aiDraftResult.keywords
          : draft.keywords || {},
      exclusion_rules: aiDraftResult.exclusion_rules || draft.exclusion_rules,
    };
    setDraft(merged);
    setKeywordsText(formatKeywordsTextarea(merged.keywords));
    setOk("已将 AI 生成的目标产品与画像要素一键回填至下方表单，请核对后点击「保存客户画像」。");
  }

  async function saveDrawerProfile() {
    setBusy(true);
    setError("");
    setOk("");
    try {
      const cleanProductLines = (draft.product_lines || []).filter(
        (l) => (l.name || "").trim() || (l.zh || "").trim(),
      );
      const resolvedTargetProduct =
        (draft.target_product || "").trim() ||
        (cleanProductLines[0]?.name || "").trim() ||
        (cleanProductLines[0]?.zh || "").trim();

      const fallbackBucket =
        resolvedTargetProduct ||
        draft.name?.trim() ||
        "Core Keywords";
      const parsedKw = parseKeywordsTextarea(keywordsText, fallbackBucket);
      const payload: Partial<Profile> = {
        name: (draft.name || "").trim(),
        target_product: resolvedTargetProduct,
        company_name: (draft.company_name || "").trim(),
        website: (draft.website || "").trim(),
        marketplace_url: (draft.marketplace_url || "").trim(),
        location: (draft.location || "").trim(),
        positioning: (draft.positioning || "").trim(),
        product_lines: cleanProductLines,
        selling_points: (draft.selling_points || []).filter((pt) => (pt.text || "").trim()),
        certifications: (draft.certifications || []).filter((c) => (c.name || "").trim()),
        moq: (draft.moq || "").trim(),
        lead_time: (draft.lead_time || "").trim(),
        price_range: (draft.price_range || "").trim(),
        trade_terms: (draft.trade_terms || "").trim(),
        target_markets: draft.target_markets || [],
        buyer_types: draft.buyer_types || [],
        keywords: parsedKw,
        hs_codes: (draft.hs_codes || []).filter((h) => (h.code || "").trim()),
        exclusion_rules: draft.exclusion_rules || { types: [], keywords: [], self_names: [] },
        sender_signature: (draft.sender_signature || "").trim(),
        extra: draft.extra || {},
      };

      const saved =
        drawerMode === "edit" && editingId
          ? await api.updateProfile(editingId, payload)
          : await api.createProfile(payload);

      closeDrawer();
      setOk(
        drawerMode === "edit"
          ? `客户画像「${saved.name}」已更新。`
          : drawerMode === "copy"
            ? `已复制并新建客户画像「${saved.name}」。`
            : `已新增客户画像「${saved.name}」。`,
      );
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存客户画像失败");
    } finally {
      setBusy(false);
    }
  }

  async function executeDelete(target: Profile) {
    setBusy(true);
    setError("");
    setOk("");
    try {
      await api.deleteProfile(target.id);
      setConfirmDeleteProfile(null);
      if (expandedRowId === target.id) setExpandedRowId(null);
      setOk(`已删除客户画像「${target.name}」（原有客户与线索已保留，仅解除画像关联）。`);
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    } finally {
      setBusy(false);
    }
  }

  function jumpToCustomers(profile: Profile) {
    navigate(`/crm?profile_id=${profile.id}`);
  }

  function useProfileToDiscover(profile: Profile) {
    if (onUseProfile) {
      onUseProfile(profile);
    } else {
      navigate(`/pipeline?tab=discover&profile_id=${profile.id}`);
    }
  }

  return (
    <div>
      {!embedded ? (
        <div className="page-head">
          <div>
            <h2>客户画像</h2>
            <p>
              统一管理目标产品、卖点、目标国家与搜索关键词。目标产品一致时，不同国家的多次搜索结果将自动合并。
            </p>
          </div>
          <div className="btn-row">
            <button type="button" className="primary" onClick={openCreateDrawer}>
              + 新增客户画像
            </button>
          </div>
        </div>
      ) : null}

      {/* 跨国家同目标产品自动合并规则清晰提示 */}
      <div
        className="soft-hint"
        style={{
          borderColor: "#91caff",
          background: "#f0f7ff",
          color: "#1f2329",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          flexWrap: "wrap",
          gap: 8,
        }}
      >
        <div>
          <strong style={{ color: "var(--brand)" }}>跨国合并规则：</strong>
          目标产品一致时，不同国家的多次搜索结果将自动合并（自动忽略大小写、连字符与英文单复数差异，在线索池与客户管理中按域名/邮箱非破坏性去重聚合）。
        </div>
      </div>

      {error ? <div className="error">{error}</div> : null}
      {ok ? <div className="success">{ok}</div> : null}

      <div className="card" style={{ padding: 0, overflow: "hidden" }}>
        <div className="ecs-toolbar" style={{ padding: "12px 16px 0" }}>
          <div className="ecs-toolbar-left">
            <button type="button" className="primary" onClick={openCreateDrawer}>
              + 新增客户画像
            </button>
            <input
              style={{ minWidth: 260 }}
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="按画像名称、目标产品、国家或关键词过滤…"
            />
          </div>
          <div className="ecs-toolbar-right">
            <span className="muted" style={{ fontSize: 12 }}>
              共 {filteredProfiles.length} 个客户画像
            </span>
            <button type="button" onClick={() => reload().catch((e: Error) => setError(e.message))}>
              刷新
            </button>
          </div>
        </div>

        <div style={{ overflowX: "auto", marginTop: 12 }}>
          <table className="ecs-table">
            <thead>
              <tr>
                <th>客户画像名称</th>
                <th>目标产品 / 核心卖点</th>
                <th>目标国家</th>
                <th>搜索关键词 / 买家角色</th>
                <th>关联线索数</th>
                <th>更新时间</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {filteredProfiles.length === 0 ? (
                <tr>
                  <td colSpan={7} style={{ textAlign: "center", padding: "36px 16px" }}>
                    <div className="muted" style={{ marginBottom: 10 }}>
                      {profiles.length === 0
                        ? "暂未创建客户画像。点击「新增客户画像」，可由右侧抽屉 AI 对话 1 分钟引导生成。"
                        : "没有符合过滤条件的客户画像。"}
                    </div>
                    {profiles.length === 0 ? (
                      <button type="button" className="primary" onClick={openCreateDrawer}>
                        + 新增客户画像
                      </button>
                    ) : null}
                  </td>
                </tr>
              ) : (
                filteredProfiles.map((item) => {
                  const summary = summarizeProductsAndPoints(item);
                  const countries = summarizeCountries(item);
                  const kws = extractProfileKeywords(item);
                  const linkedCount = profileLinkedCount(item);
                  const isExpanded = expandedRowId === item.id;
                  const isDefault = currentId === item.id;
                  const normKey = (item.normalized_target_product || "").trim();
                  const sharedProductCount = normKey ? productGroupCounts[normKey] || 0 : 0;
                  return (
                    <tr key={item.id}>
                      <td style={{ minWidth: 180 }}>
                        <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                          <button
                            type="button"
                            className="ecs-op-link"
                            style={{ fontWeight: 600, fontSize: 13 }}
                            onClick={() => openDetailDrawer(item)}
                          >
                            {profileTitle(item)}
                          </button>
                          {isDefault ? (
                            <span className="tag ok" style={{ margin: 0, fontSize: 11 }}>
                              当前默认
                            </span>
                          ) : null}
                        </div>
                        <div className="muted" style={{ fontSize: 12, marginTop: 3 }}>
                          {item.company_name || item.positioning || `ID: ${item.id}`}
                        </div>
                      </td>

                      <td style={{ minWidth: 210, maxWidth: 280 }}>
                        <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                          <strong style={{ fontWeight: 600 }}>
                            {summary.targetProduct || summary.products}
                          </strong>
                          {sharedProductCount > 1 ? (
                            <span
                              className="dedup-tag dedup-enriched"
                              style={{ margin: 0 }}
                              title="多个客户画像共享同一目标产品，跨国家搜索结果将自动合并"
                            >
                              同产品跨国合并({sharedProductCount})
                            </span>
                          ) : null}
                        </div>
                        <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>
                          {summary.points}
                        </div>
                      </td>

                      <td style={{ minWidth: 140 }}>
                        {countries.length === 0 ? (
                          <span className="muted">全球 / 未限定</span>
                        ) : (
                          <div>
                            {countries.slice(0, 3).map((m) => (
                              <span className="tag" key={m}>
                                {m}
                              </span>
                            ))}
                            {countries.length > 3 ? (
                              <span className="muted" style={{ fontSize: 12 }}>
                                +{countries.length - 3}
                              </span>
                            ) : null}
                          </div>
                        )}
                      </td>

                      <td style={{ minWidth: 190, maxWidth: 260 }}>
                        {kws.length > 0 ? (
                          <div>
                            {kws.slice(0, 2).map((kw) => (
                              <span className="tag" key={kw}>
                                {kw}
                              </span>
                            ))}
                            {kws.length > 2 ? (
                              <span className="muted" style={{ fontSize: 12 }}>
                                等 {kws.length} 个词
                              </span>
                            ) : null}
                          </div>
                        ) : (
                          <span className="muted">未配置英文关键词</span>
                        )}
                        {(item.buyer_types || []).length > 0 ? (
                          <div className="muted" style={{ fontSize: 11, marginTop: 2 }}>
                            买家：{item.buyer_types.slice(0, 2).join(" / ")}
                          </div>
                        ) : null}
                      </td>

                      <td style={{ whiteSpace: "nowrap" }}>
                        <button
                          type="button"
                          className={`ecs-count-pill ${linkedCount === 0 ? "zero" : ""}`}
                          title="点击查看关联客户线索"
                          onClick={() => jumpToCustomers(item)}
                        >
                          <span>{linkedCount}</span>
                          <span style={{ fontSize: 11, fontWeight: 400 }}>家客户</span>
                        </button>
                      </td>

                      <td className="muted" style={{ whiteSpace: "nowrap", fontSize: 12 }}>
                        {formatDateTimeShort(item.updated_at || item.created_at)}
                      </td>

                      <td style={{ minWidth: 250 }}>
                        <div className="ecs-ops">
                          <button
                            type="button"
                            className="ecs-op-link"
                            style={{ fontWeight: 600 }}
                            onClick={() => useProfileToDiscover(item)}
                          >
                            用此画像找客户
                          </button>
                          <button
                            type="button"
                            className="ecs-op-link"
                            onClick={() => jumpToCustomers(item)}
                          >
                            查看关联客户
                          </button>
                          <button
                            type="button"
                            className="ecs-op-link"
                            onClick={() => setExpandedRowId(isExpanded ? null : item.id)}
                          >
                            {isExpanded ? "收起详情" : "详情"}
                          </button>
                          <button
                            type="button"
                            className="ecs-op-link"
                            onClick={() => openEditDrawer(item)}
                          >
                            修改
                          </button>
                          <button
                            type="button"
                            className="ecs-op-link"
                            onClick={() => openCopyDrawer(item)}
                          >
                            复制
                          </button>
                          <button
                            type="button"
                            className="ecs-op-link danger-link"
                            onClick={() => setConfirmDeleteProfile(item)}
                          >
                            删除
                          </button>
                        </div>

                        {isExpanded ? (
                          <div
                            style={{
                              marginTop: 10,
                              padding: "10px 12px",
                              background: "#f8fafc",
                              border: "1px solid var(--line)",
                              borderRadius: 4,
                              fontSize: 12,
                            }}
                          >
                            <div>
                              <strong>目标产品：</strong>
                              {item.target_product || "—"}　<strong>定位：</strong>
                              {item.positioning || "—"}
                            </div>
                            <div style={{ marginTop: 4 }}>
                              <strong>MOQ：</strong>
                              {item.moq || "—"}　<strong>交期：</strong>
                              {item.lead_time || "—"}　<strong>认证：</strong>
                              {(item.certifications || []).map((c) => c.name).join("、") || "—"}
                            </div>
                            <div style={{ marginTop: 4 }}>
                              <strong>关联统计：</strong>
                              去重总计 {linkedCount} 家（客户库 {item.customer_count ?? 0} · 线索池{" "}
                              {item.lead_count ?? 0}）
                            </div>
                          </div>
                        ) : null}
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* 删除二次确认弹窗 */}
      {confirmDeleteProfile ? (
        <div
          className="modal-backdrop"
          role="presentation"
          onClick={() => setConfirmDeleteProfile(null)}
        >
          <div
            className="modal-card"
            role="dialog"
            aria-modal="true"
            onClick={(e) => e.stopPropagation()}
          >
            <h3>确认删除客户画像？</h3>
            <p style={{ lineHeight: 1.6 }}>
              即将删除客户画像 <strong>「{profileTitle(confirmDeleteProfile)}」</strong>。
            </p>
            <p className="muted" style={{ lineHeight: 1.6 }}>
              当前该画像关联了 <strong>{profileLinkedCount(confirmDeleteProfile)}</strong>{" "}
              家客户/线索。删除后不会删除已入库的客户数据，仅解除与该画像的绑定关系。
            </p>
            <div className="btn-row" style={{ marginTop: 16, justifyContent: "flex-end" }}>
              <button type="button" disabled={busy} onClick={() => setConfirmDeleteProfile(null)}>
                取消
              </button>
              <button
                type="button"
                className="danger"
                disabled={busy}
                onClick={() => executeDelete(confirmDeleteProfile)}
              >
                {busy ? "删除中…" : "确认删除"}
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {/* 右侧滑出抽屉：新增 / 修改 / 复制 / 详情 */}
      {drawerMode ? (
        <div className="console-drawer-mask" onClick={closeDrawer}>
          <aside
            className="console-drawer wide"
            role="dialog"
            aria-modal="true"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="console-drawer-header">
              <div>
                <h3>
                  {drawerMode === "create"
                    ? "新增客户画像"
                    : drawerMode === "edit"
                      ? `修改客户画像 · ${profileTitle(draft as Profile)}`
                      : drawerMode === "copy"
                        ? "复制客户画像（保存为新画像）"
                        : `客户画像详情 · ${profileTitle(draft as Profile)}`}
                </h3>
              </div>
              <div className="btn-row">
                {drawerMode === "detail" && editingId ? (
                  <>
                    <button
                      type="button"
                      className="primary"
                      onClick={() => {
                        const found = profiles.find((p) => p.id === editingId);
                        if (found) openEditDrawer(found);
                      }}
                    >
                      编辑此画像
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        const found = profiles.find((p) => p.id === editingId);
                        if (found) {
                          closeDrawer();
                          useProfileToDiscover(found);
                        }
                      }}
                    >
                      用此画像找客户
                    </button>
                  </>
                ) : null}
                <button type="button" onClick={closeDrawer}>
                  关闭
                </button>
              </div>
            </div>

            <div className="console-drawer-body">
              {error ? <div className="error">{error}</div> : null}
              {ok ? <div className="success">{ok}</div> : null}

              {drawerMode === "detail" ? (
                <div>
                  <div className="card">
                    <h3>核心画像摘要</h3>
                    <div className="grid-2">
                      <div>
                        <span className="muted">画像名称</span>
                        <p style={{ fontWeight: 600 }}>{profileTitle(draft as Profile)}</p>
                      </div>
                      <div>
                        <span className="muted">目标产品（跨国合并标识）</span>
                        <p style={{ fontWeight: 600 }}>
                          {draft.target_product || "未单独指定（默认取首条产品线）"}
                        </p>
                      </div>
                      <div>
                        <span className="muted">关联客户与线索</span>
                        <p>
                          <button
                            type="button"
                            className="ecs-count-pill"
                            onClick={() => {
                              if (editingId) {
                                closeDrawer();
                                navigate(`/crm?profile_id=${editingId}`);
                              }
                            }}
                          >
                            {profileLinkedCount(draft)} 家关联客户 → 查看
                          </button>
                        </p>
                      </div>
                      <div>
                        <span className="muted">MOQ / 交期 / 贸易术语</span>
                        <p>
                          MOQ {draft.moq || "—"} · 交期 {draft.lead_time || "—"} ·{" "}
                          {draft.trade_terms || "—"}
                        </p>
                      </div>
                    </div>
                    <div style={{ marginTop: 8 }}>
                      <span className="muted">对外署名公司 / 定位</span>
                      <p>
                        {draft.company_name || "未填公司名"} · {draft.website || "未填官网"} ·{" "}
                        {draft.positioning || "—"}
                      </p>
                    </div>
                  </div>

                  <div className="card">
                    <h3>产品线与核心卖点</h3>
                    <div style={{ marginBottom: 10 }}>
                      {(draft.product_lines || []).length === 0 ? (
                        <span className="muted">暂未填写产品线</span>
                      ) : (
                        (draft.product_lines || []).map((pl, idx) => (
                          <span className="tag ok" key={idx}>
                            {pl.zh || pl.name}
                            {pl.zh && pl.name && pl.zh !== pl.name ? ` (${pl.name})` : ""}
                          </span>
                        ))
                      )}
                    </div>
                    <ul>
                      {(draft.selling_points || []).map((pt, idx) => (
                        <li key={idx} style={{ marginBottom: 4 }}>
                          {pt.text}{" "}
                          {pt.status ? <span className="muted">（{pt.status}）</span> : null}
                        </li>
                      ))}
                    </ul>
                  </div>

                  <div className="card">
                    <h3>目标国家、买家角色与英文搜索词</h3>
                    <p>
                      <strong>目标国家：</strong>
                      {(draft.target_markets || []).map((m) => m.market).join("、") || "全球"}
                    </p>
                    <p>
                      <strong>买家类型：</strong>
                      {(draft.buyer_types || []).join(" / ") || "—"}
                    </p>
                    <p>
                      <strong>英文搜索词：</strong>
                    </p>
                    <div>
                      {extractProfileKeywords(draft).map((kw) => (
                        <span className="tag" key={kw}>
                          {kw}
                        </span>
                      ))}
                    </div>
                  </div>
                </div>
              ) : (
                <>
                  {/* 抽屉内嵌：AI 对话引导并支持一键回填表单字段（含 target_product） */}
                  <div className="ai-skill-panel">
                    <div className="ai-skill-head">
                      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                        <Icon name="sparkles" />
                        <strong style={{ color: "var(--brand)" }}>
                          AI 对话引导生成 / 优化客户画像
                        </strong>
                        <span className="tag" style={{ margin: 0 }}>
                          完成度 {aiPct}%
                        </span>
                      </div>
                      <div className="btn-row">
                        {aiDraftResult ? (
                          <button
                            type="button"
                            className="primary"
                            onClick={applyAiResultToForm}
                          >
                            一键回填表单字段
                          </button>
                        ) : null}
                        <button
                          type="button"
                          className="ecs-op-link"
                          onClick={() => setAiCollapsed((prev) => !prev)}
                        >
                          {aiCollapsed ? "展开对话" : "收起对话"}
                        </button>
                      </div>
                    </div>

                    <div className="ai-skill-progress">
                      <div
                        className="ai-skill-progress-bar"
                        style={{ width: `${Math.max(8, aiPct)}%` }}
                      />
                    </div>

                    {!aiCollapsed ? (
                      <>
                        <div className="ai-chat-messages">
                          {aiMessages.map((m, idx) => (
                            <div key={idx} className={`ai-chat-bubble ${m.role}`}>
                              {m.content}
                            </div>
                          ))}
                          <div ref={chatEndRef} />
                        </div>

                        {aiExtracted.length > 0 ? (
                          <div style={{ marginBottom: 8 }}>
                            <span className="muted" style={{ fontSize: 11, marginRight: 6 }}>
                              本轮识别：
                            </span>
                            {aiExtracted.map((note) => (
                              <span className="tag ok" key={note} style={{ fontSize: 11 }}>
                                {note}
                              </span>
                            ))}
                          </div>
                        ) : null}

                        <div className="ai-chat-input-row">
                          <input
                            value={aiInput}
                            disabled={aiBusy}
                            onChange={(e) => setAiInput(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === "Enter" && !e.shiftKey) {
                                e.preventDefault();
                                sendAiChat();
                              }
                            }}
                            placeholder="直接用大白话输入主营产品、认证与开发市场，AI 自动提取目标产品与搜索词…"
                          />
                          <button
                            type="button"
                            className="navy"
                            disabled={aiBusy || !aiInput.trim()}
                            onClick={sendAiChat}
                          >
                            {aiBusy ? "整理中…" : "发送"}
                          </button>
                          {aiDraftResult ? (
                            <button
                              type="button"
                              className="primary"
                              onClick={applyAiResultToForm}
                            >
                              一键回填
                            </button>
                          ) : null}
                        </div>
                      </>
                    ) : null}
                  </div>

                  {/* 结构化客户画像表单 */}
                  <div className="card">
                    <h3>核心目标产品与目标市场</h3>
                    <div className="grid-2">
                      <label className="field">
                        <span>目标产品（target_product · 跨国搜索合并主键）</span>
                        <input
                          value={draft.target_product || ""}
                          onChange={(e) => patch("target_product", e.target.value)}
                          placeholder="例如：Solar Inverter 或 户外太阳能灯"
                        />
                      </label>
                      <label className="field">
                        <span>客户画像名称（留空则按产品+国家自动命名）</span>
                        <input
                          value={draft.name || ""}
                          onChange={(e) => patch("name", e.target.value)}
                          placeholder="留空自动生成，如：Solar Inverter-美国"
                        />
                      </label>
                      <label className="field">
                        <span>目标国家 / 地区（内置搜索，支持多选）</span>
                        <MultiSelectDropdown
                          options={countryOptions}
                          selected={selectedDraftCountries}
                          onChange={(vals) =>
                            patch(
                              "target_markets",
                              vals.map((market, idx) => ({
                                market,
                                priority: idx + 1,
                              })) as TargetMarket[],
                            )
                          }
                          placeholder="选择重点开发的目标国家"
                          searchPlaceholder="输入中英文搜索国家…"
                          selectAllLabel="全选"
                        />
                      </label>
                      <label className="field">
                        <span>目标买家类型（逗号或斜杠分隔）</span>
                        <input
                          value={(draft.buyer_types || []).join(", ")}
                          onChange={(e) =>
                            patch(
                              "buyer_types",
                              e.target.value
                                .split(/[,，/\n]+/)
                                .map((s) => s.trim())
                                .filter(Boolean),
                            )
                          }
                          placeholder="Importer, Wholesale Distributor, Retail Chain"
                        />
                      </label>
                    </div>

                    <div
                      className="soft-hint"
                      style={{
                        marginTop: 10,
                        marginBottom: 10,
                        borderColor: "#91caff",
                        background: "#f5f9ff",
                        fontSize: 12,
                      }}
                    >
                      提示：<strong>目标产品一致时，不同国家的多次搜索结果将自动合并</strong>
                      （例如分别创建美国、德国两套画像且目标产品均填 <code>Solar Inverter</code>，系统将自动合并跨国买家线索）。
                    </div>

                    <label className="field">
                      <span>一句话定位说明（选填）</span>
                      <input
                        value={draft.positioning || ""}
                        onChange={(e) => patch("positioning", e.target.value)}
                        placeholder="例如：面向欧美中高端连锁商超的 OEM/ODM 供应商"
                      />
                    </label>
                  </div>

                  <div className="card">
                    <h3>产品线明细、卖点与英文搜索词</h3>
                    <div style={{ marginBottom: 12 }}>
                      <div
                        style={{
                          display: "flex",
                          justifyContent: "space-between",
                          alignItems: "center",
                          marginBottom: 6,
                        }}
                      >
                        <strong style={{ fontSize: 12, color: "#4e5969" }}>细分产品线</strong>
                        <button
                          type="button"
                          onClick={() =>
                            patch("product_lines", [
                              ...(draft.product_lines || []),
                              { name: "", zh: "" } as ProductLine,
                            ])
                          }
                        >
                          + 添加产品
                        </button>
                      </div>
                      {(draft.product_lines || []).length === 0 ? (
                        <p className="muted" style={{ margin: "4px 0 8px" }}>
                          可点击右上角「+ 添加产品」，或在上方 AI 对话中输入主营产品一键回填。
                        </p>
                      ) : (
                        (draft.product_lines || []).map((line, idx) => (
                          <div
                            key={idx}
                            style={{
                              display: "grid",
                              gridTemplateColumns: "1fr 1fr auto",
                              gap: 8,
                              marginBottom: 6,
                            }}
                          >
                            <input
                              placeholder="中文产品名（如：户外太阳能灯）"
                              value={line.zh || ""}
                              onChange={(e) => {
                                const next = [...(draft.product_lines || [])];
                                next[idx] = { ...line, zh: e.target.value };
                                patch("product_lines", next);
                              }}
                            />
                            <input
                              placeholder="英文产品名（如：Solar LED garden light）"
                              value={line.name || ""}
                              onChange={(e) => {
                                const next = [...(draft.product_lines || [])];
                                next[idx] = { ...line, name: e.target.value };
                                patch("product_lines", next);
                              }}
                            />
                            <button
                              type="button"
                              onClick={() =>
                                patch(
                                  "product_lines",
                                  (draft.product_lines || []).filter((_, i) => i !== idx),
                                )
                              }
                            >
                              删除
                            </button>
                          </div>
                        ))
                      )}
                    </div>

                    <label className="field">
                      <span>英文搜索关键词（每行一组「产品线: 词1, 词2」或直接用逗号分隔英文词）</span>
                      <textarea
                        value={keywordsText}
                        onChange={(e) => setKeywordsText(e.target.value)}
                        placeholder="Solar LED light: solar light importer, outdoor lighting distributor"
                        style={{ minHeight: 82 }}
                      />
                    </label>

                    <div style={{ marginTop: 12 }}>
                      <div
                        style={{
                          display: "flex",
                          justifyContent: "space-between",
                          alignItems: "center",
                          marginBottom: 6,
                        }}
                      >
                        <strong style={{ fontSize: 12, color: "#4e5969" }}>核心卖点</strong>
                        <button
                          type="button"
                          onClick={() =>
                            patch("selling_points", [
                              ...(draft.selling_points || []),
                              { text: "", status: "claimed" } as SellingPoint,
                            ])
                          }
                        >
                          + 添加卖点
                        </button>
                      </div>
                      {(draft.selling_points || []).map((pt, idx) => (
                        <div
                          key={idx}
                          style={{
                            display: "grid",
                            gridTemplateColumns: "1fr 140px auto",
                            gap: 8,
                            marginBottom: 6,
                          }}
                        >
                          <input
                            placeholder="卖点描述（如：支持私模定制 OEM/ODM，25 天快交）"
                            value={pt.text || ""}
                            onChange={(e) => {
                              const next = [...(draft.selling_points || [])];
                              next[idx] = { ...pt, text: e.target.value };
                              patch("selling_points", next);
                            }}
                          />
                          <select
                            value={pt.status || "claimed"}
                            onChange={(e) => {
                              const next = [...(draft.selling_points || [])];
                              next[idx] = { ...pt, status: e.target.value };
                              patch("selling_points", next);
                            }}
                          >
                            <option value="claimed">企业声称</option>
                            <option value="verified">已核实</option>
                            <option value="unverified">待核实</option>
                          </select>
                          <button
                            type="button"
                            onClick={() =>
                              patch(
                                "selling_points",
                                (draft.selling_points || []).filter((_, i) => i !== idx),
                              )
                            }
                          >
                            删除
                          </button>
                        </div>
                      ))}
                    </div>
                  </div>

                  <CollapsibleSection
                    title="认证、MOQ、HS 编码与排除规则（可选）"
                    summary="认证资质、贸易条款、同行排除词与发件署名"
                  >
                    <div className="grid-2">
                      <label className="field">
                        <span>起订量 MOQ</span>
                        <input
                          value={draft.moq || ""}
                          onChange={(e) => patch("moq", e.target.value)}
                          placeholder="例如：300 pcs"
                        />
                      </label>
                      <label className="field">
                        <span>交货期</span>
                        <input
                          value={draft.lead_time || ""}
                          onChange={(e) => patch("lead_time", e.target.value)}
                          placeholder="例如：20-25 天"
                        />
                      </label>
                      <label className="field">
                        <span>认证资质（逗号分隔）</span>
                        <input
                          value={(draft.certifications || []).map((c) => c.name).join(", ")}
                          onChange={(e) =>
                            patch(
                              "certifications",
                              e.target.value
                                .split(/[,，]+/)
                                .map((s) => s.trim())
                                .filter(Boolean)
                                .map((name) => ({ name, status: "claimed" }) as Certification),
                            )
                          }
                          placeholder="CE, FCC, ROHS, FDA"
                        />
                      </label>
                      <label className="field">
                        <span>候选 HS 编码（逗号分隔）</span>
                        <input
                          value={(draft.hs_codes || []).map((h) => h.code).join(", ")}
                          onChange={(e) =>
                            patch(
                              "hs_codes",
                              e.target.value
                                .split(/[,，]+/)
                                .map((s) => s.trim())
                                .filter(Boolean)
                                .map(
                                  (code) =>
                                    ({
                                      code,
                                      status: "candidate_needs_verification",
                                    }) as HsCode,
                                ),
                            )
                          }
                          placeholder="例如：940542, 392690"
                        />
                      </label>
                      <label className="field">
                        <span>排除关键词（过滤同行工厂/货代，逗号分隔）</span>
                        <input
                          value={(draft.exclusion_rules?.keywords || []).join(", ")}
                          onChange={(e) => {
                            const exclusion_rules: ExclusionRules = {
                              ...(draft.exclusion_rules || {}),
                              keywords: e.target.value
                                .split(/[,，]+/)
                                .map((s) => s.trim())
                                .filter(Boolean),
                            };
                            patch("exclusion_rules", exclusion_rules);
                          }}
                          placeholder="manufacturer, factory, freight forwarder"
                        />
                      </label>
                      <label className="field">
                        <span>贸易术语 / 价格带</span>
                        <input
                          value={draft.trade_terms || ""}
                          onChange={(e) => patch("trade_terms", e.target.value)}
                          placeholder="FOB / CIF / DDP"
                        />
                      </label>
                      <label className="field">
                        <span>对外署名公司名（开发信落款用）</span>
                        <input
                          value={draft.company_name || ""}
                          onChange={(e) => patch("company_name", e.target.value)}
                        />
                      </label>
                      <label className="field">
                        <span>企业官网</span>
                        <input
                          value={draft.website || ""}
                          onChange={(e) => patch("website", e.target.value)}
                          placeholder="https://"
                        />
                      </label>
                      <label className="field">
                        <span>邮件发件人署名</span>
                        <input
                          value={draft.sender_signature || ""}
                          onChange={(e) => patch("sender_signature", e.target.value)}
                          placeholder="例如：Sales Team | Your Company"
                        />
                      </label>
                      <label className="field">
                        <span>所在地</span>
                        <input
                          value={draft.location || ""}
                          onChange={(e) => patch("location", e.target.value)}
                        />
                      </label>
                    </div>
                  </CollapsibleSection>
                </>
              )}
            </div>

            {drawerMode !== "detail" ? (
              <div className="console-drawer-footer">
                <span className="muted" style={{ fontSize: 12 }}>
                  {drawerMode === "copy"
                    ? "保存后将创建一条全新客户画像，不影响原画像及其关联线索。"
                    : "目标产品一致时，不同国家的多次搜索结果将自动合并。"}
                </span>
                <div className="btn-row">
                  <button type="button" disabled={busy} onClick={closeDrawer}>
                    取消
                  </button>
                  <button
                    type="button"
                    className="primary"
                    disabled={busy}
                    onClick={saveDrawerProfile}
                  >
                    {busy ? "保存中…" : "保存客户画像"}
                  </button>
                </div>
              </div>
            ) : null}
          </aside>
        </div>
      ) : null}
    </div>
  );
}
