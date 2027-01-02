import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useOutletContext, useSearchParams } from "react-router-dom";
import { api } from "../api";
import CollapsibleSection from "../components/CollapsibleSection";
import Icon from "../components/Icons";
import MultiSelectDropdown, { type MultiSelectOption } from "../components/MultiSelectDropdown";
import {
  COUNTRY_CITIES_MAP,
  COUNTRY_OPTIONS,
  DEDUP_LABEL_MAP,
  DEFAULT_LIMIT_PER_KEYWORD,
  GRID_SUBQUERY_CAP_PER_CITY,
  MAJOR_GRID_CITIES,
  MAX_LIMIT_PER_KEYWORD,
  MIN_LIMIT_PER_KEYWORD,
  channelShortLabel,
  clampLimitPerKeyword,
  extractProfileCountries,
  extractProfileKeywords,
  filterSearchableChannels,
  formatDateTimeShort,
  isChannelSelectable,
  profileLinkedCount,
} from "../constants";
import { profileTitle } from "../profileLabel";
import { safeHttpUrl } from "../safeUrl";
import type {
  LatestRunResults,
  PipelineOverview,
  PluggableChannel,
  Profile,
  RunProgress,
  SearchPlanResponse,
  SearchTemplate,
  StepResult,
} from "../types";
import ProfilesPage from "./ProfilesPage";

type Ctx = {
  profiles?: Profile[];
  currentProfileId?: number | null;
  profileEpoch?: number;
  enabledModules?: Record<string, boolean> | null;
  openRobotPanel?: (fullscreen?: boolean) => void;
  refreshDash?: () => Promise<void>;
};

const STEPS = [
  { key: "collect", no: "①", title: "搜集线索", desc: "按平权多搜索词、国家与城市多源检索，写入线索池并自动三级去重" },
  { key: "clean", no: "②", title: "线索清洗与邮箱校验", desc: "抓取官网、判定买家角色、提取邮箱并做 MX 校验" },
  { key: "research", no: "③", title: "背调与 A/B/C 分级", desc: "提取买家主营业务摘要并给出 A/B/C 分层" },
  { key: "draft", no: "④", title: "生成开发信草稿", desc: "生成个性化英文开发信草稿，强制停在人工审核门禁" },
] as const;

type StepState = { busy: boolean; ok?: string; err?: string };

function gridSubqueryCount(plan: SearchPlanResponse | null): number {
  if (!plan) return 0;
  if (typeof plan.grid === "number") return plan.grid;
  if (plan.grid && typeof plan.grid === "object") {
    if (plan.grid.enabled === false) return 0;
    const cities = plan.grid.cities;
    if (Array.isArray(cities) && cities.some((item) => item && typeof item === "object")) {
      return cities.reduce((sum, item) => {
        if (!item || typeof item !== "object") return sum;
        const row = item as { subqueries?: number; major?: boolean };
        if (row.major && Number(row.subqueries) > 1) return sum + Number(row.subqueries);
        return sum;
      }, 0);
    }
    if (typeof plan.grid.total_subqueries === "number" && plan.grid.enabled) {
      return Number(plan.grid.total_subqueries) || 0;
    }
    return Number(plan.grid.subquery_count ?? 0) || 0;
  }
  return 0;
}

function quotaRemainingLines(plan: SearchPlanResponse | null): string[] {
  const quota = plan?.quota;
  if (!quota) return [];
  const lines: string[] = [];
  if (Array.isArray(quota)) {
    for (const item of quota) {
      const name = item.provider || "渠道";
      const rem = item.remaining ?? item.free_quota_remaining ?? item.monthly_remaining;
      if (rem != null) lines.push(`${name} 剩余 ${rem}`);
    }
    return lines;
  }
  for (const [key, value] of Object.entries(quota)) {
    if (typeof value === "number") {
      lines.push(`${key} 剩余 ${value}`);
    } else if (value && typeof value === "object") {
      const rem = value.remaining ?? value.free_quota_remaining ?? value.monthly_remaining;
      if (rem != null) lines.push(`${value.provider || key} 剩余 ${rem}`);
    }
  }
  return lines;
}

function buildLocalSearchPlan(input: {
  keywords: string[];
  channels: string[];
  countries: string[];
  cities: string[];
  limitPerKeyword: number;
  gridCoverage: boolean;
}): SearchPlanResponse {
  const keywordCount = Math.max(1, input.keywords.length);
  const channelCount = Math.max(1, input.channels.length);
  const countryCount = Math.max(1, input.countries.length);
  const citySlots = input.cities.length > 0 ? input.cities.length : 1;
  const majorCities = input.cities.filter((c) => MAJOR_GRID_CITIES.has(c.trim().toLowerCase()));
  const gridCount =
    input.gridCoverage && majorCities.length > 0
      ? majorCities.length * GRID_SUBQUERY_CAP_PER_CITY
      : 0;
  const cityFactor = input.gridCoverage
    ? Math.max(citySlots, citySlots - majorCities.length + gridCount)
    : citySlots;
  const requests = keywordCount * channelCount * countryCount * Math.max(1, cityFactor);
  return {
    keywords: input.keywords,
    channels: input.channels,
    countries: input.countries,
    cities: input.cities,
    keyword_mode: "separate",
    limit_per_keyword: input.limitPerKeyword,
    requests,
    max_results: requests * input.limitPerKeyword,
    grid: {
      enabled: input.gridCoverage,
      subquery_count: gridCount,
      city_count: input.cities.length,
      cap_per_city: GRID_SUBQUERY_CAP_PER_CITY,
    },
    warnings: ["当前未能读取服务端搜索计划，以下为页面估算。"],
    auto_send: false,
  };
}

function formatTimer(totalSeconds: number): string {
  const mins = Math.floor(totalSeconds / 60);
  const secs = totalSeconds % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

function describeStepResult(step: string, r: StepResult): string {
  if (step === "collect") {
    const imp = r.imported;
    return `新增 ${imp?.created ?? 0} 条，合并补全 ${imp?.merged_enriched ?? 0} 条，重复 ${
      imp?.duplicate_unchanged ?? imp?.duplicates ?? 0
    } 条${imp?.suppressed_skipped ? `，黑名单跳过 ${imp.suppressed_skipped} 条` : ""}`;
  }
  const extra = r.auto_prepared ? `（其中 ${r.auto_prepared} 条已自动补做前置步骤）` : "";
  return `处理 ${r.processed ?? 0} 条，跳过 ${r.skipped ?? 0} 条，失败隔离 ${r.failed ?? 0} 条${extra}`;
}

type CitySelectProps = {
  countries: string[];
  selectedCities: string[];
  onChange: (cities: string[]) => void;
};

function CitySelectDropdown({ countries, selectedCities, onChange }: CitySelectProps) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const rootRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    function onDocClick(e: MouseEvent) {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    }
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, [open]);

  const suggestedCities = useMemo(() => {
    const pool: { city: string; country: string }[] = [];
    const seen = new Set<string>();
    const targetCountries =
      countries.length > 0
        ? countries
        : ["United States", "Germany", "United Kingdom", "Australia", "United Arab Emirates"];
    for (const ctry of targetCountries) {
      for (const city of COUNTRY_CITIES_MAP[ctry] || []) {
        const key = city.toLowerCase();
        if (!seen.has(key)) {
          seen.add(key);
          pool.push({ city, country: ctry });
        }
      }
    }
    for (const custom of selectedCities) {
      const key = custom.toLowerCase();
      if (!seen.has(key)) {
        seen.add(key);
        pool.push({ city: custom, country: "自定义城市" });
      }
    }
    return pool;
  }, [countries, selectedCities]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return suggestedCities;
    return suggestedCities.filter(
      (item) => item.city.toLowerCase().includes(q) || item.country.toLowerCase().includes(q),
    );
  }, [suggestedCities, query]);

  function toggleCity(city: string) {
    if (selectedCities.includes(city)) {
      onChange(selectedCities.filter((c) => c !== city));
    } else {
      onChange([...selectedCities, city]);
    }
  }

  function addCustomCity() {
    const val = query.trim();
    if (!val) return;
    const existing = suggestedCities.find((c) => c.city.toLowerCase() === val.toLowerCase());
    const canonical = existing ? existing.city : val;
    if (!selectedCities.includes(canonical)) {
      onChange([...selectedCities, canonical]);
    }
    setQuery("");
  }

  const trimmedQuery = query.trim();
  const canAddCustom =
    trimmedQuery.length > 0 &&
    !selectedCities.some((c) => c.toLowerCase() === trimmedQuery.toLowerCase());

  return (
    <div className="ms-dropdown" ref={rootRef}>
      <button
        type="button"
        className={`ms-trigger ${open ? "is-open" : ""}`}
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
      >
        <span className="ms-trigger-values">
          {selectedCities.length === 0 ? (
            <span className="ms-placeholder">全部城市（默认）</span>
          ) : (
            <>
              {selectedCities.slice(0, 3).map((city) => (
                <span className="ms-chip" key={city}>
                  {city}
                </span>
              ))}
              {selectedCities.length > 3 ? (
                <span className="ms-chip ms-chip-more">+{selectedCities.length - 3}</span>
              ) : null}
            </>
          )}
        </span>
        <span className="ms-caret">{open ? "▴" : "▾"}</span>
      </button>

      {open ? (
        <div className="ms-menu" role="listbox" aria-multiselectable="true">
          <div className="ms-menu-toolbar">
            <input
              className="ms-menu-search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  addCustomCity();
                }
              }}
              placeholder="搜索城市或输入任意英文城市名回车添加…"
            />
            <div className="ms-menu-actions">
              {canAddCustom ? (
                <button type="button" className="ms-action-btn" onClick={addCustomCity}>
                  + 添加
                </button>
              ) : null}
              <button type="button" className="ms-action-btn" onClick={() => onChange([])}>
                全部城市
              </button>
            </div>
          </div>

          <div className="ms-options-list">
            {canAddCustom ? (
              <div
                className="ms-option"
                onClick={addCustomCity}
                style={{ color: "var(--brand)", fontWeight: 600 }}
              >
                + 添加自定义城市「{trimmedQuery}」
              </div>
            ) : null}
            {filtered.length === 0 ? (
              <div className="muted" style={{ padding: 12, textAlign: "center" }}>
                输入英文城市名称后按回车即可指定城市
              </div>
            ) : (
              filtered.map((item) => {
                const checked = selectedCities.includes(item.city);
                return (
                  <label key={item.city} className="ms-option">
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleCity(item.city)}
                    />
                    <div className="ms-option-body">
                      <div className="ms-option-title">
                        <span>{item.city}</span>
                        <span className="muted" style={{ fontSize: 11 }}>
                          {item.country}
                        </span>
                      </div>
                    </div>
                  </label>
                );
              })
            )}
          </div>
        </div>
      ) : null}
    </div>
  );
}

export default function PipelinePage() {
  const ctx = useOutletContext<Ctx>() || {};
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();

  const quickAcquireEnabled = ctx.enabledModules?.quick_acquire !== false;
  const profilesEnabled = ctx.enabledModules?.profiles !== false;

  const rawTab = searchParams.get("tab");
  const activeTab: "discover" | "profiles" =
    rawTab === "profiles" && profilesEnabled
      ? "profiles"
      : !quickAcquireEnabled && profilesEnabled
        ? "profiles"
        : "discover";

  const [overview, setOverview] = useState<PipelineOverview | null>(null);
  const [pluggableChannels, setPluggableChannels] = useState<PluggableChannel[]>([]);
  const [selectedProfileId, setSelectedProfileId] = useState<number | null>(null);
  const [bottomProfilePickerId, setBottomProfilePickerId] = useState<string>("");

  // 并列平权搜索词（动态增删，固定提交 keyword_mode: "separate"）
  const [keywordInputs, setKeywordInputs] = useState<string[]>([""]);
  const [selectedCountries, setSelectedCountries] = useState<string[]>([]);
  const [selectedCities, setSelectedCities] = useState<string[]>([]);
  const [selectedChannels, setSelectedChannels] = useState<string[]>(["duckduckgo"]);
  const [limitPerKeyword, setLimitPerKeyword] = useState(DEFAULT_LIMIT_PER_KEYWORD);
  const [gridCoverage, setGridCoverage] = useState(false);
  const [searchPlan, setSearchPlan] = useState<SearchPlanResponse | null>(null);
  const [searchPlanLoading, setSearchPlanLoading] = useState(false);
  const [searchPlanError, setSearchPlanError] = useState("");
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [collectFinished, setCollectFinished] = useState(false);

  // 常用搜索模板与右侧管理抽屉
  const [templates, setTemplates] = useState<SearchTemplate[]>([]);
  const [activeTemplateId, setActiveTemplateId] = useState<number | null>(null);
  const [tplDrawerOpen, setTplDrawerOpen] = useState(false);
  const [editingTplId, setEditingTplId] = useState<number | null>(null);
  const [tplName, setTplName] = useState("");
  const [tplKeywords, setTplKeywords] = useState<string[]>([""]);
  const [tplCountries, setTplCountries] = useState<string[]>([]);
  const [tplCities, setTplCities] = useState<string[]>([]);
  const [tplChannels, setTplChannels] = useState<string[]>(["duckduckgo"]);
  const [tplProfileId, setTplProfileId] = useState<number | null>(null);
  const [tplIsDefault, setTplIsDefault] = useState(false);
  const [tplBusy, setTplBusy] = useState(false);
  const [tplNotice, setTplNotice] = useState("");

  // 实时计时器与运行进度（查找完成后自动收起，支持点击重新展开）
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  const [lastElapsedSeconds, setLastElapsedSeconds] = useState<number | null>(null);
  const [progressCollapsed, setProgressCollapsed] = useState(false);
  const [hasStartedCurrentRun, setHasStartedCurrentRun] = useState(false);
  const [latestResults, setLatestResults] = useState<LatestRunResults | null>(null);
  const [dedupFilter, setDedupFilter] = useState<string>("");
  const [onlyMultiVerified, setOnlyMultiVerified] = useState(false);
  const [runProgress, setRunProgress] = useState<RunProgress | null>(null);
  const [activeRunId, setActiveRunId] = useState<string | null>(null);

  const [busy, setBusy] = useState(false);
  const [steps, setSteps] = useState<Record<string, StepState>>({});
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const progressLogEndRef = useRef<HTMLDivElement | null>(null);
  const appliedUrlProfileRef = useRef<string | null>(null);
  const appliedUrlQueryRef = useRef<string | null>(null);
  const appliedUrlTplRef = useRef<string | null>(null);

  const profiles = ctx.profiles || [];

  async function loadSearchTemplates() {
    try {
      const res = await api.listSearchTemplates({ include_global: true });
      setTemplates(res.items || []);
    } catch {
      /* ignore */
    }
  }

  useEffect(() => {
    loadSearchTemplates();
    api
      .pluggableChannels()
      .then((res) => {
        const list = filterSearchableChannels(res.items);
        setPluggableChannels(list);
        const readyIds = list.filter((c) => isChannelSelectable(c)).map((c) => c.id);
        if (readyIds.length > 0) {
          const preferred = ["duckduckgo", "osm_overpass"].filter((id) => readyIds.includes(id));
          setSelectedChannels((prev) => {
            const validPrev = prev.filter((id) => readyIds.includes(id));
            return validPrev.length > 0
              ? validPrev
              : preferred.length
                ? preferred
                : [readyIds[0]];
          });
        }
      })
      .catch(() => undefined);
  }, []);

  // 实时计时器（00:00 递增）
  useEffect(() => {
    if (!busy) return;
    setElapsedSeconds(0);
    const timer = window.setInterval(() => {
      setElapsedSeconds((prev) => prev + 1);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [busy]);

  function applyProfileToForm(profile: Profile | null) {
    if (!profile) {
      setSelectedProfileId(null);
      setBottomProfilePickerId("");
      return;
    }
    setSelectedProfileId(profile.id);
    setBottomProfilePickerId(String(profile.id));
    setActiveTemplateId(null);
    const kws = extractProfileKeywords(profile);
    if (kws.length > 0) {
      setKeywordInputs(kws.slice(0, 6));
    } else if (profile.target_product?.trim()) {
      setKeywordInputs([profile.target_product.trim()]);
    } else if (profile.product_lines?.length) {
      const prodWords = profile.product_lines
        .map((l) => l.name || l.zh || "")
        .map((s) => s.trim())
        .filter(Boolean);
      if (prodWords.length) setKeywordInputs(prodWords.slice(0, 4));
    }
    const countries = extractProfileCountries(profile);
    if (countries.length > 0) {
      setSelectedCountries(countries);
    }
  }

  function applyTemplateToForm(tpl: SearchTemplate) {
    setActiveTemplateId(tpl.id);
    setKeywordInputs(tpl.keywords && tpl.keywords.length > 0 ? [...tpl.keywords] : [""]);
    setSelectedCountries(tpl.countries ? [...tpl.countries] : []);
    setSelectedCities(tpl.cities ? [...tpl.cities] : []);
    if (tpl.channels && tpl.channels.length > 0) {
      setSelectedChannels([...tpl.channels]);
    }
    if (tpl.profile_id) {
      setSelectedProfileId(tpl.profile_id);
      setBottomProfilePickerId(String(tpl.profile_id));
    }
  }

  // 支持 URL 参数：?profile_id= / ?q= / ?template_id= / ?manage_templates=1
  useEffect(() => {
    const pidParam = searchParams.get("profile_id");
    if (pidParam && profiles.length > 0 && appliedUrlProfileRef.current !== pidParam) {
      const pid = Number(pidParam);
      const target = profiles.find((p) => p.id === pid);
      if (target) {
        appliedUrlProfileRef.current = pidParam;
        applyProfileToForm(target);
      }
    }
    const qParam = searchParams.get("q");
    if (qParam && appliedUrlQueryRef.current !== qParam) {
      appliedUrlQueryRef.current = qParam;
      setKeywordInputs([qParam]);
    }
    if (searchParams.get("manage_templates") === "1") {
      openCreateTemplateDrawer();
      const next = new URLSearchParams(searchParams);
      next.delete("manage_templates");
      setSearchParams(next, { replace: true });
    }
  }, [searchParams, profiles]);

  useEffect(() => {
    const tplParam = searchParams.get("template_id");
    if (!tplParam || templates.length === 0) return;
    if (appliedUrlTplRef.current === tplParam) return;
    const target = templates.find((t) => String(t.id) === tplParam);
    if (target) {
      appliedUrlTplRef.current = tplParam;
      applyTemplateToForm(target);
    }
  }, [searchParams, templates]);

  useEffect(() => {
    if (!bottomProfilePickerId && ctx.currentProfileId) {
      setBottomProfilePickerId(String(ctx.currentProfileId));
    }
  }, [ctx.currentProfileId]);

  async function loadResultsAndOverview(
    pid = selectedProfileId,
    dFilter = dedupFilter,
    multiOnly = onlyMultiVerified,
  ) {
    const [ov, latest] = await Promise.all([
      api.pipelineOverview(undefined, pid),
      api.latestRunResults({
        profile_id: pid != null ? String(pid) : undefined,
        dedup_status: dFilter || undefined,
        multi_source_verified: multiOnly ? "true" : undefined,
      }),
    ]);
    setOverview(ov);
    setLatestResults(latest);
    if (latest.run_id && !activeRunId && latest.needs_human_intervention) {
      api
        .runProgress(latest.run_id)
        .then((prog) => {
          setRunProgress(prog);
          setProgressCollapsed(false);
        })
        .catch(() => undefined);
    }
  }

  useEffect(() => {
    if (activeTab !== "discover") return;
    loadResultsAndOverview(selectedProfileId, dedupFilter, onlyMultiVerified).catch(
      (err: Error) => setError(err.message),
    );
  }, [activeTab, selectedProfileId, dedupFilter, onlyMultiVerified, ctx.profileEpoch]);

  useEffect(() => {
    if (!activeRunId || !busy) return;
    const timer = window.setInterval(() => {
      api
        .runProgress(activeRunId)
        .then((prog) => setRunProgress(prog))
        .catch(() => undefined);
    }, 1500);
    return () => window.clearInterval(timer);
  }, [activeRunId, busy]);

  useEffect(() => {
    if (!progressCollapsed && runProgress?.events?.length) {
      progressLogEndRef.current?.scrollIntoView({ behavior: "smooth" });
    }
  }, [runProgress?.events?.length, progressCollapsed]);

  const countryOptions: MultiSelectOption[] = useMemo(() => {
    const known = new Set(COUNTRY_OPTIONS.map((c) => c.value));
    const extras: MultiSelectOption[] = selectedCountries
      .filter((c) => !known.has(c))
      .map((c) => ({ value: c, label: c, shortLabel: c }));
    return [
      ...COUNTRY_OPTIONS.map((c) => ({ value: c.value, label: c.label, shortLabel: c.zh })),
      ...extras,
    ];
  }, [selectedCountries]);

  const channelOptions: MultiSelectOption[] = useMemo(
    () =>
      pluggableChannels.map((ch) => ({
        value: ch.id,
        label: ch.name,
        shortLabel: channelShortLabel(ch.id),
        description: ch.config_hint,
        badgeText:
          isChannelSelectable(ch)
            ? "可用"
            : ch.enabled === false || ch.ui_status === "placeholder" || ch.placeholder
              ? "占位未开放"
              : ch.status === "needs_config"
                ? "需配 Key"
                : ch.status === "needs_install"
                  ? "需装组件"
                  : "占位未开放",
        badgeTone: isChannelSelectable(ch) ? "ok" : "warn",
        disabled: !isChannelSelectable(ch),
      })),
    [pluggableChannels],
  );

  const selectedProfile = useMemo(
    () => (selectedProfileId ? profiles.find((p) => p.id === selectedProfileId) || null : null),
    [profiles, selectedProfileId],
  );

  const profileKeywords = useMemo(
    () => extractProfileKeywords(selectedProfile),
    [selectedProfile],
  );

  const cleanedKeywords = useMemo(() => {
    const out: string[] = [];
    for (const raw of keywordInputs) {
      const val = raw.trim();
      if (val && !out.includes(val)) out.push(val);
    }
    return out;
  }, [keywordInputs]);

  const hasMajorCitySelected = useMemo(
    () => selectedCities.some((c) => MAJOR_GRID_CITIES.has(c.trim().toLowerCase())),
    [selectedCities],
  );

  const hasCustomsSource = selectedChannels.includes("customs_import");
  const useProfileKeywords = Boolean(
    selectedProfileId !== null && profileKeywords.length > 0 && cleanedKeywords.length === 0,
  );
  const canStart = cleanedKeywords.length > 0 || useProfileKeywords || hasCustomsSource;

  function switchTopTab(nextTab: "discover" | "profiles") {
    const next = new URLSearchParams(searchParams);
    if (nextTab === "profiles") {
      next.set("tab", "profiles");
    } else {
      next.delete("tab");
    }
    setSearchParams(next);
  }

  function updateKeywordAt(index: number, value: string) {
    setKeywordInputs((prev) => prev.map((item, idx) => (idx === index ? value : item)));
  }

  function addKeywordInput() {
    setKeywordInputs((prev) => [...prev, ""]);
  }

  function removeKeywordInput(index: number) {
    setKeywordInputs((prev) => {
      if (prev.length <= 1) return [""];
      return prev.filter((_, idx) => idx !== index);
    });
  }

  function buildSearchPayload() {
    return {
      profile_id: selectedProfileId ?? undefined,
      keywords: cleanedKeywords.length > 0 ? cleanedKeywords : undefined,
      keyword_mode: "separate",
      countries: selectedCountries.length > 0 ? selectedCountries : undefined,
      cities: selectedCities.length > 0 ? selectedCities : [],
      target_market: selectedCountries[0] || undefined,
      channels: selectedChannels.length > 0 ? selectedChannels : undefined,
      template_id: activeTemplateId ?? undefined,
      use_keyword_search: useProfileKeywords || hasCustomsSource || cleanedKeywords.length > 0,
      limit_per_keyword: clampLimitPerKeyword(limitPerKeyword),
      grid_coverage: gridCoverage,
    };
  }

  const planKeywords = useMemo(() => {
    if (cleanedKeywords.length > 0) return cleanedKeywords;
    if (useProfileKeywords) return profileKeywords;
    return [];
  }, [cleanedKeywords, useProfileKeywords, profileKeywords]);

  const searchPlanKey = useMemo(
    () =>
      JSON.stringify({
        keywords: planKeywords,
        channels: selectedChannels,
        countries: selectedCountries,
        cities: selectedCities,
        limit: clampLimitPerKeyword(limitPerKeyword),
        grid: gridCoverage,
        profile_id: selectedProfileId,
        customs: hasCustomsSource,
      }),
    [
      planKeywords,
      selectedChannels,
      selectedCountries,
      selectedCities,
      limitPerKeyword,
      gridCoverage,
      selectedProfileId,
      hasCustomsSource,
    ],
  );

  useEffect(() => {
    if (!canStart) {
      setSearchPlan(null);
      setSearchPlanError("");
      setSearchPlanLoading(false);
      return;
    }
    let cancelled = false;
    setSearchPlanLoading(true);
    const timer = window.setTimeout(() => {
      const payload = {
        profile_id: selectedProfileId ?? undefined,
        keywords: planKeywords.length > 0 ? planKeywords : undefined,
        keyword_mode: "separate",
        countries: selectedCountries.length > 0 ? selectedCountries : undefined,
        cities: selectedCities.length > 0 ? selectedCities : [],
        target_market: selectedCountries[0] || undefined,
        channels: selectedChannels.length > 0 ? selectedChannels : undefined,
        limit_per_keyword: clampLimitPerKeyword(limitPerKeyword),
        grid_coverage: gridCoverage,
      };
      api
        .searchPlan(payload)
        .then((res) => {
          if (cancelled) return;
          setSearchPlan(res);
          setSearchPlanError("");
        })
        .catch((err: Error) => {
          if (cancelled) return;
          setSearchPlan(
            buildLocalSearchPlan({
              keywords: planKeywords,
              channels: selectedChannels,
              countries: selectedCountries,
              cities: selectedCities,
              limitPerKeyword: clampLimitPerKeyword(limitPerKeyword),
              gridCoverage,
            }),
          );
          setSearchPlanError(err.message || "搜索计划预览暂不可用");
        })
        .finally(() => {
          if (!cancelled) setSearchPlanLoading(false);
        });
    }, 400);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [canStart, searchPlanKey]);

  async function requestCollectConfirm() {
    setError("");
    setMessage("");
    if (!canStart) {
      setError("请至少输入一个英文搜索词，或在底部一键填入客户画像后再开始搜集线索。");
      return;
    }
    if (!searchPlan) {
      setSearchPlan(
        buildLocalSearchPlan({
          keywords: planKeywords,
          channels: selectedChannels,
          countries: selectedCountries,
          cities: selectedCities,
          limitPerKeyword: clampLimitPerKeyword(limitPerKeyword),
          gridCoverage,
        }),
      );
    }
    setConfirmOpen(true);
  }

  async function startDiscovery() {
    setError("");
    setMessage("");
    setConfirmOpen(false);
    if (!canStart) {
      setError("请至少输入一个英文搜索词，或在底部一键填入客户画像后再开始搜集线索。");
      return;
    }
    const startTs = Date.now();
    setBusy(true);
    setCollectFinished(false);
    setElapsedSeconds(0);
    setLastElapsedSeconds(null);
    setProgressCollapsed(false);
    setHasStartedCurrentRun(true);
    setRunProgress({
      run_id: "pending",
      status: "running",
      progress_pct: 12,
      current_channel: selectedChannels[0] || "web_search",
      current_country: selectedCountries[0] || "",
      current_city: selectedCities[0] || "",
      channels: selectedChannels,
      countries: selectedCountries,
      cities: selectedCities,
      found_count: 0,
      needs_human_intervention: false,
      stats: {
        lead_count: 0,
        after_filter: 0,
        mx_ok: 0,
        tiers: { A: 0, B: 0, C: 0 },
        review_block: 0,
        review_flag: 0,
        review_pass: 0,
        failed: 0,
        needs_review: 0,
        auto_send: false,
      },
      events: [
        {
          id: 0,
          run_id: "pending",
          seq: 1,
          level: "info",
          stage: "intake",
          channel: selectedChannels.join(", "),
          country: selectedCountries.join(", "),
          progress_pct: 12,
          found_count: 0,
          message: `正在按平权独立模式（keyword_mode=separate）搜集线索并写入线索池${
            selectedCities.length > 0 ? `（指定城市：${selectedCities.join("、")}）` : "（覆盖全部城市）"
          }${selectedProfile ? ` · 关联画像：${profileTitle(selectedProfile)}` : ""}…`,
          needs_human_intervention: false,
          created_at: new Date().toISOString(),
        },
      ],
      latest_seq: 1,
      auto_send: false,
    });

    try {
      const payload = { ...buildSearchPayload(), collect_only: true };
      const result = await api.runPipeline(payload);
      const totalElapsed = Math.max(1, Math.round((Date.now() - startTs) / 1000));
      setLastElapsedSeconds(totalElapsed);
      const rid = result.run?.run_id;
      let needsAlert = false;
      if (rid) {
        setActiveRunId(rid);
        const fullProgress = await api.runProgress(rid);
        setRunProgress(fullProgress);
        needsAlert = Boolean(fullProgress.needs_human_intervention);
      }
      // 搜集完成后，无告警时自动收起滚动进度日志（支持点击重新展开）
      setProgressCollapsed(!needsAlert);
      await ctx.refreshDash?.();
      await loadResultsAndOverview(selectedProfileId, dedupFilter, onlyMultiVerified);
      setCollectFinished(true);
      setMessage(
        `本次线索搜集已完成（用时 ${formatTimer(totalElapsed)}）：入库/更新 ${result.stats.lead_count} 家买家。结果已进入线索池，未自动清洗、未生成开发信（严格零自动发信）。`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "线索搜集失败");
      setRunProgress(null);
    } finally {
      setBusy(false);
    }
  }

  async function runSingleStep(stepKey: string) {
    setError("");
    setMessage("");
    if (stepKey === "collect" && !canStart) {
      setSteps((s) => ({
        ...s,
        collect: { busy: false, err: "请先输入搜索词或在底部填入客户画像" },
      }));
      return;
    }
    setSteps((s) => ({ ...s, [stepKey]: { busy: true } }));
    try {
      const payload =
        stepKey === "collect"
          ? buildSearchPayload()
          : {
              profile_id: selectedProfileId ?? undefined,
              run_id: latestResults?.run_id || overview?.selected_run_id || undefined,
            };
      const res = await api.pipelineStep(stepKey, payload);
      if (stepKey === "collect") {
        setHasStartedCurrentRun(true);
        setCollectFinished(true);
        if (res.run_id) {
          setActiveRunId(res.run_id);
          api
            .runProgress(res.run_id)
            .then((prog) => {
              setRunProgress(prog);
              setProgressCollapsed(!prog.needs_human_intervention);
            })
            .catch(() => undefined);
        }
      }
      setSteps((s) => ({ ...s, [stepKey]: { busy: false, ok: describeStepResult(stepKey, res) } }));
      await ctx.refreshDash?.();
      await loadResultsAndOverview(selectedProfileId, dedupFilter, onlyMultiVerified);
    } catch (err) {
      setSteps((s) => ({
        ...s,
        [stepKey]: { busy: false, err: err instanceof Error ? err.message : "步骤执行失败" },
      }));
    }
  }

  async function handleResume(runId: string) {
    setBusy(true);
    setError("");
    try {
      await api.resumePipeline(runId);
      setHasStartedCurrentRun(true);
      const prog = await api.runProgress(runId);
      setRunProgress(prog);
      setProgressCollapsed(!prog.needs_human_intervention);
      await ctx.refreshDash?.();
      await loadResultsAndOverview(selectedProfileId, dedupFilter, onlyMultiVerified);
      setMessage("已从断点续跑完成。");
    } catch (err) {
      setError(err instanceof Error ? err.message : "断点续跑失败");
    } finally {
      setBusy(false);
    }
  }

  // ---------- 常用搜索模板抽屉操作 ----------
  function openCreateTemplateDrawer() {
    setEditingTplId(null);
    setTplName("");
    setTplKeywords(cleanedKeywords.length > 0 ? [...cleanedKeywords] : [""]);
    setTplCountries([...selectedCountries]);
    setTplCities([...selectedCities]);
    setTplChannels(selectedChannels.length > 0 ? [...selectedChannels] : ["duckduckgo"]);
    setTplProfileId(selectedProfileId);
    setTplIsDefault(false);
    setTplNotice("");
    setTplDrawerOpen(true);
  }

  function startEditTemplate(tpl: SearchTemplate) {
    setEditingTplId(tpl.id);
    setTplName(tpl.name);
    setTplKeywords(tpl.keywords && tpl.keywords.length > 0 ? [...tpl.keywords] : [""]);
    setTplCountries([...(tpl.countries || [])]);
    setTplCities([...(tpl.cities || [])]);
    setTplChannels(tpl.channels && tpl.channels.length > 0 ? [...tpl.channels] : ["duckduckgo"]);
    setTplProfileId(tpl.profile_id);
    setTplIsDefault(Boolean(tpl.is_default));
    setTplNotice("");
    setTplDrawerOpen(true);
  }

  async function saveTemplateForm() {
    const cleanName = tplName.trim();
    if (!cleanName) {
      setError("请填写常用搜索模板名称");
      return;
    }
    setTplBusy(true);
    setError("");
    setTplNotice("");
    try {
      const kws = tplKeywords.map((k) => k.trim()).filter(Boolean);
      const payload = {
        name: cleanName,
        keywords: kws,
        keyword_mode: "separate",
        countries: tplCountries,
        cities: tplCities,
        channels: tplChannels,
        profile_id: tplProfileId || null,
        is_default: tplIsDefault,
      };
      const saved = editingTplId
        ? await api.updateSearchTemplate(editingTplId, payload)
        : await api.createSearchTemplate(payload);
      await loadSearchTemplates();
      setEditingTplId(saved.id);
      setTplNotice(editingTplId ? `模板「${saved.name}」已更新。` : `已新增常用搜索模板「${saved.name}」。`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存搜索模板失败");
    } finally {
      setTplBusy(false);
    }
  }

  async function removeTemplate(id: number) {
    setTplBusy(true);
    setError("");
    try {
      await api.deleteSearchTemplate(id);
      if (activeTemplateId === id) setActiveTemplateId(null);
      if (editingTplId === id) openCreateTemplateDrawer();
      await loadSearchTemplates();
      setTplNotice("已删除该搜索模板。");
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除搜索模板失败");
    } finally {
      setTplBusy(false);
    }
  }

  const anyBusy = busy || Object.values(steps).some((s) => s.busy);
  const crmTargetUrl = selectedProfileId ? `/crm?profile_id=${selectedProfileId}` : "/crm";
  const resultTitle = hasStartedCurrentRun ? "本次搜索结果" : "上次搜索结果";
  const dedupCounts = latestResults?.dedup_counts;
  const resultItems = latestResults?.items || [];
  const hasHumanAlert = Boolean(
    runProgress?.needs_human_intervention || latestResults?.needs_human_intervention,
  );

  return (
    <div>
      {/* 页面顶部一级标签页：找客户 | 客户画像 */}
      <div className="console-top-tabs">
        <div className="console-top-tabs-list" role="tablist">
          {quickAcquireEnabled ? (
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "discover"}
              className={`console-top-tab ${activeTab === "discover" ? "active" : ""}`}
              onClick={() => switchTopTab("discover")}
            >
              <span>找客户</span>
            </button>
          ) : null}
          {profilesEnabled ? (
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "profiles"}
              className={`console-top-tab ${activeTab === "profiles" ? "active" : ""}`}
              onClick={() => switchTopTab("profiles")}
            >
              <span>客户画像</span>
              <span className="tab-count-badge">{profiles.length}</span>
            </button>
          ) : null}
        </div>
        <div className="muted" style={{ fontSize: 12 }}>
          全链路零自动外发（auto_send = false）
        </div>
      </div>

      {activeTab === "profiles" ? (
        <ProfilesPage
          embedded
          onUseProfile={(prof) => {
            applyProfileToForm(prof);
            const next = new URLSearchParams();
            next.set("profile_id", String(prof.id));
            setSearchParams(next);
          }}
        />
      ) : (
        <div>
          {error ? <div className="error">{error}</div> : null}
          {message ? <div className="success">{message}</div> : null}

          <div className="card">
            {/* 常用搜索模板栏（标题旁 + 号打开右侧抽屉） */}
            <div className="template-bar">
              <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                <strong style={{ fontSize: 13 }}>常用搜索模板</strong>
                <button
                  type="button"
                  className="template-plus-btn"
                  title="添加或管理常用搜索模板"
                  aria-label="添加或管理常用搜索模板"
                  onClick={openCreateTemplateDrawer}
                >
                  +
                </button>
              </div>
              {templates.length === 0 ? (
                <span className="muted" style={{ fontSize: 12 }}>
                  暂无模板，点击左侧「+」可将常用关键词、国家、城市与数据源保存为快捷模板
                </span>
              ) : (
                templates.map((tpl) => (
                  <button
                    key={tpl.id}
                    type="button"
                    className={`template-chip ${activeTemplateId === tpl.id ? "active" : ""}`}
                    title={`搜索词：${(tpl.keywords || []).join(" / ") || "画像默认"} · 国家：${
                      (tpl.countries || []).join("、") || "全部"
                    } · 城市：${tpl.cities?.length ? tpl.cities.join("、") : "全部城市"}`}
                    onClick={() => applyTemplateToForm(tpl)}
                  >
                    {tpl.is_default ? "★ " : ""}
                    {tpl.name}
                  </button>
                ))
              )}
            </div>

            {/* 谷歌风极简主搜索框 + 动态增删并列搜索框（keyword_mode: separate） */}
            <div className="gsearch-box-stack">
              <div className="gsearch-primary-row">
                <div className="gsearch-input-shell">
                  <Icon name="pipeline" />
                  <input
                    value={keywordInputs[0] ?? ""}
                    onChange={(e) => updateKeywordAt(0, e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") {
                        e.preventDefault();
                        requestCollectConfirm();
                      }
                    }}
                    placeholder={
                      useProfileKeywords
                        ? `已关联画像「${profileTitle(selectedProfile)}」共 ${profileKeywords.length} 个词，可直接搜索或输入覆盖`
                        : "输入海外买家或目标产品英文搜索词（如 solar inverter importer）"
                    }
                  />
                  {keywordInputs.length > 1 ? (
                    <button
                      type="button"
                      className="ecs-op-link"
                      onClick={() => removeKeywordInput(0)}
                      title="移除此搜索词"
                    >
                      删除
                    </button>
                  ) : null}
                </div>

                <button
                  type="button"
                  className="primary"
                  disabled={anyBusy}
                  onClick={requestCollectConfirm}
                  style={{ minHeight: 40, padding: "0 20px", borderRadius: 20, fontWeight: 600 }}
                >
                  {busy ? `搜集中 ${formatTimer(elapsedSeconds)}` : "开始搜集线索"}
                </button>
              </div>
              <div className="collect-helper-line muted">
                只入池，不自动清洗 / 不生成开发信。全链路零自动发信（auto_send = false）。
              </div>

              {keywordInputs.slice(1).map((val, idx) => {
                const realIdx = idx + 1;
                return (
                  <div className="gsearch-primary-row" key={realIdx}>
                    <div className="gsearch-input-shell">
                      <span className="muted" style={{ fontSize: 12 }}>
                        并列词 #{realIdx + 1}
                      </span>
                      <input
                        value={val}
                        onChange={(e) => updateKeywordAt(realIdx, e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") {
                            e.preventDefault();
                            requestCollectConfirm();
                          }
                        }}
                        placeholder="输入并列英文搜索词（平权独立检索，结果自动去重合并）"
                      />
                      <button
                        type="button"
                        className="ecs-op-link danger-link"
                        onClick={() => removeKeywordInput(realIdx)}
                      >
                        删除
                      </button>
                    </div>
                  </div>
                );
              })}

              <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                <button
                  type="button"
                  className="ecs-op-link"
                  style={{ fontWeight: 600 }}
                  onClick={addKeywordInput}
                >
                  + 增加搜索词
                </button>
                <span className="muted" style={{ fontSize: 12 }}>
                  多个搜索词采用平权分别检索（separate 模式），自动跨渠道三级去重合并
                </span>
              </div>
            </div>

            {/* 行 1：已选数据源（独立成行） */}
            <div className="criteria-line">
              <div className="criteria-line-label">搜索数据源</div>
              <div className="channel-limit-row">
                <MultiSelectDropdown
                  options={channelOptions}
                  selected={selectedChannels}
                  onChange={setSelectedChannels}
                  placeholder="选择搜索数据源（支持多选联合检索）"
                  searchPlaceholder="搜索数据源…"
                  maxVisibleChips={4}
                  selectAllLabel="全选可用"
                />
                <label className="limit-per-keyword-field">
                  <span>每词条数</span>
                  <input
                    type="number"
                    min={MIN_LIMIT_PER_KEYWORD}
                    max={MAX_LIMIT_PER_KEYWORD}
                    value={limitPerKeyword}
                    onChange={(e) => setLimitPerKeyword(clampLimitPerKeyword(Number(e.target.value)))}
                    aria-label="每词条数"
                  />
                </label>
              </div>
            </div>

            {/* 行 2：目标国家（内置小搜索框） + 城市（默认全部）（独立成行，不与数据源挤在同一行） */}
            <div className="criteria-line">
              <div className="criteria-line-label">目标国家与城市</div>
              <div>
                <div className="grid-2">
                  <div>
                    <div className="muted" style={{ fontSize: 11, marginBottom: 4 }}>
                      目标国家（下拉内置搜索，可多选）
                    </div>
                    <MultiSelectDropdown
                      options={countryOptions}
                      selected={selectedCountries}
                      onChange={setSelectedCountries}
                      placeholder="全部国家 / 选择目标国家"
                      searchPlaceholder="输入中英文搜索国家…"
                      maxVisibleChips={3}
                      searchable
                      selectAllLabel="全选"
                    />
                  </div>
                  <div>
                    <div className="muted" style={{ fontSize: 11, marginBottom: 4 }}>
                      目标城市（可选，默认全部城市；指定城市后按城市坐标检索）
                    </div>
                    <CitySelectDropdown
                      countries={selectedCountries}
                      selectedCities={selectedCities}
                      onChange={setSelectedCities}
                    />
                  </div>
                </div>

                <div
                  className="soft-hint"
                  style={{
                    marginTop: 8,
                    marginBottom: 0,
                    padding: "8px 12px",
                    borderColor: hasMajorCitySelected || gridCoverage ? "#91caff" : undefined,
                    background: hasMajorCitySelected || gridCoverage ? "#f0f7ff" : undefined,
                  }}
                >
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      flexWrap: "wrap",
                      gap: 8,
                    }}
                  >
                    <label
                      style={{
                        display: "inline-flex",
                        alignItems: "center",
                        gap: 6,
                        fontSize: 12,
                        fontWeight: 600,
                        cursor: "pointer",
                      }}
                    >
                      <input
                        type="checkbox"
                        checked={gridCoverage}
                        onChange={(e) => setGridCoverage(e.target.checked)}
                      />
                      <span>大城市深度网格覆盖</span>
                    </label>
                    {selectedCities.length > 0 ? (
                      <span className="tag" style={{ margin: 0 }}>
                        当前已选 {selectedCities.length} 个城市
                      </span>
                    ) : (
                      <span className="muted" style={{ fontSize: 11 }}>
                        当前默认覆盖所选国家全部城市
                      </span>
                    )}
                  </div>
                  <div className="muted" style={{ fontSize: 12, marginTop: 6, lineHeight: 1.55 }}>
                    开启后，纽约、洛杉矶、伦敦、汉堡、迪拜等大城市会按坐标拆分检索。每个大城市最多 4 个分区子查询。
                    {hasMajorCitySelected ? " 当前已选城市包含大城市，可按需打开网格覆盖。" : ""}
                  </div>
                </div>
              </div>
            </div>

            <div className="search-plan-panel">
              <div className="search-plan-head">
                <strong>搜索计划预览</strong>
                <span className="muted" style={{ fontSize: 12 }}>
                  {searchPlanLoading ? "正在估算请求次数…" : "开始前可核对关键词、渠道与预计调用次数"}
                </span>
              </div>
              {!canStart ? (
                <div className="muted" style={{ fontSize: 12 }}>
                  输入搜索词、关联画像关键词或勾选海关数据后，将显示预计请求次数。
                </div>
              ) : (
                <>
                  <div className="search-plan-stats">
                    <span>关键词 {(searchPlan?.keywords || planKeywords).length} 个</span>
                    <span>渠道 {(searchPlan?.channels || selectedChannels).length} 个</span>
                    <span>
                      国家 {(searchPlan?.countries || selectedCountries).length || "默认"} · 城市{" "}
                      {(searchPlan?.cities || selectedCities).length || "全部"}
                    </span>
                    <span>预计调用 {searchPlan?.requests ?? "—"} 次</span>
                    <span>结果上限 {searchPlan?.max_results ?? "—"} 条</span>
                    <span>网格子查询 {gridSubqueryCount(searchPlan)} 个</span>
                    <span>每词条数 {searchPlan?.limit_per_keyword ?? clampLimitPerKeyword(limitPerKeyword)}</span>
                  </div>
                  {quotaRemainingLines(searchPlan).length > 0 ? (
                    <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>
                      渠道剩余额度：{quotaRemainingLines(searchPlan).join(" · ")}
                    </div>
                  ) : null}
                  {searchPlanError ? (
                    <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>
                      {searchPlanError}
                    </div>
                  ) : null}
                  {(searchPlan?.warnings || []).length > 0 ? (
                    <ul className="search-plan-warnings">
                      {(searchPlan?.warnings || []).map((warn, idx) => (
                        <li key={`${warn}-${idx}`}>{warn}</li>
                      ))}
                    </ul>
                  ) : null}
                </>
              )}
            </div>

            {/* 底部：一键填入画像 & 计时/辅助入口 */}
            <div className="search-card-footer">
              <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                <span className="muted" style={{ fontSize: 12 }}>
                  关联客户画像：
                </span>
                <select
                  value={bottomProfilePickerId}
                  onChange={(e) => {
                    setBottomProfilePickerId(e.target.value);
                    if (!e.target.value) {
                      setSelectedProfileId(null);
                    }
                  }}
                  style={{ minWidth: 210 }}
                >
                  <option value="">不限定画像（自由搜索）</option>
                  {profiles.map((p) => (
                    <option key={p.id} value={String(p.id)}>
                      {profileTitle(p)}
                      {p.target_product ? ` · ${p.target_product}` : ""}（{profileLinkedCount(p)}）
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  className="navy"
                  disabled={!bottomProfilePickerId}
                  onClick={() => {
                    const target = profiles.find((p) => String(p.id) === bottomProfilePickerId);
                    if (target) {
                      applyProfileToForm(target);
                      setMessage(`已一键填入客户画像「${profileTitle(target)}」的搜索词与目标国家。`);
                    }
                  }}
                >
                  一键填入画像
                </button>
                {selectedProfile ? (
                  <span className="tag ok" style={{ margin: 0 }}>
                    已绑定：{profileTitle(selectedProfile)}
                  </span>
                ) : null}
                {profilesEnabled ? (
                  <button
                    type="button"
                    className="ecs-op-link"
                    onClick={() => switchTopTab("profiles")}
                  >
                    管理画像（{profiles.length}）→
                  </button>
                ) : null}
              </div>

              <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                {busy || lastElapsedSeconds !== null ? (
                  <span className="timer-pill" title="本次找客户实时计时">
                    ⏱ {busy ? formatTimer(elapsedSeconds) : `完成耗时 ${formatTimer(lastElapsedSeconds || 0)}`}
                  </span>
                ) : null}
                <Link
                  className="ecs-op-link"
                  to={hasStartedCurrentRun ? "/leads?run_id=latest" : "/leads"}
                >
                  前往线索池导入 / 清洗 →
                </Link>
              </div>
            </div>
          </div>

          {/* 动态滚动搜索进度面板（完成后自动收起，支持点击重新展开） */}
          {runProgress ? (
            <div className={`run-progress-card ${hasHumanAlert ? "is-alert" : ""}`}>
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  flexWrap: "wrap",
                  gap: 8,
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  <strong>
                    {hasHumanAlert
                      ? "搜索遇到验证码 / 风控，需要人工介入"
                      :                       busy
                        ? "正在多源检索并写入线索池…"
                        : `本次搜集已完成（批次 #${runProgress.run_id} · 100%）`}
                  </strong>
                  <span className="timer-pill">
                    ⏱ {busy ? formatTimer(elapsedSeconds) : formatTimer(lastElapsedSeconds || elapsedSeconds)}
                  </span>
                  {runProgress.current_channel ? (
                    <span className="tag" style={{ margin: 0 }}>
                      渠道：{channelShortLabel(runProgress.current_channel)}
                    </span>
                  ) : null}
                  {runProgress.current_country ? (
                    <span className="tag" style={{ margin: 0 }}>
                      国家：{runProgress.current_country}
                    </span>
                  ) : null}
                </div>
                <div className="btn-row">
                  {hasHumanAlert ? (
                    <button
                      type="button"
                      className="danger"
                      onClick={() => {
                        if (ctx.openRobotPanel) ctx.openRobotPanel(true);
                        else
                          window.dispatchEvent(
                            new CustomEvent("haiyu:open-robot", { detail: { fullscreen: true } }),
                          );
                      }}
                    >
                      进入 AI 自动模式处理介入
                    </button>
                  ) : null}
                  <button
                    type="button"
                    className="ecs-op-link"
                    onClick={() => setProgressCollapsed((prev) => !prev)}
                  >
                    {progressCollapsed
                      ? `展开滚动进度日志（${runProgress.events?.length || 0} 条）▾`
                      : "收起进度日志 ▴"}
                  </button>
                </div>
              </div>

              {!progressCollapsed ? (
                <>
                  <div className="progress-track">
                    <div
                      className="progress-fill"
                      style={{ width: `${Math.max(5, runProgress.progress_pct)}%` }}
                    />
                  </div>

                  <div className="rolling-log-box" style={{ maxHeight: 160 }}>
                    {(runProgress.events || []).map((ev) => (
                      <div className="rolling-log-line" key={`${ev.run_id}-${ev.seq}`}>
                        <span className="rolling-log-time">
                          {(ev.created_at || "").replace("T", " ").slice(11, 19) || "--:--:--"}
                        </span>
                        <span
                          className={`rolling-log-lvl ${
                            ev.needs_human_intervention ? "alert" : ev.level || "info"
                          }`}
                        >
                          [{ev.stage || "run"}]
                        </span>
                        <span style={{ flex: 1 }}>
                          {ev.message}
                          {ev.found_count > 0 ? `（累计发现 ${ev.found_count} 条）` : ""}
                        </span>
                      </div>
                    ))}
                    <div ref={progressLogEndRef} />
                  </div>
                </>
              ) : null}
            </div>
          ) : null}

          {collectFinished ? (
            <div className="collect-next-steps">
              <strong>下一步</strong>
              <span className="muted">线索已入池，清洗与草稿需另行手动执行。</span>
              <div className="btn-row">
                <Link className="btn primary" to="/leads?run_id=latest">
                  去线索池基础清洗
                </Link>
                <Link className="btn" to="/leads?run_id=latest">
                  查看本批次
                </Link>
              </div>
            </div>
          ) : null}

          {/* 搜索结果区 */}
          <div className="card" style={{ padding: 0, overflow: "hidden" }}>
            <div
              style={{
                padding: "14px 16px 12px",
                borderBottom: "1px solid var(--line)",
                display: "flex",
                flexWrap: "wrap",
                alignItems: "center",
                justifyContent: "space-between",
                gap: 10,
              }}
            >
              <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                <h3 style={{ margin: 0 }}>
                  <Link
                    to={crmTargetUrl}
                    title="点击跳转到客户管理查看完整漏斗与跟进记录"
                    style={{
                      color: "var(--ink)",
                      display: "inline-flex",
                      alignItems: "center",
                      gap: 6,
                    }}
                  >
                    <span>{resultTitle}</span>
                    <span style={{ color: "var(--brand)", fontSize: 12, fontWeight: 500 }}>
                      查看客户管理 →
                    </span>
                  </Link>
                </h3>
                {latestResults?.run_id ? (
                  <>
                    <span className="muted" style={{ fontSize: 12 }}>
                      批次 #{latestResults.run_id} ·{" "}
                      {formatDateTimeShort(latestResults.run?.created_at)}
                    </span>
                    <Link
                      className="ecs-op-link"
                      to={`/leads?run_id=latest${
                        selectedProfileId ? `&profile_id=${selectedProfileId}` : ""
                      }`}
                    >
                      在线索池筛选与清洗本批次 →
                    </Link>
                  </>
                ) : null}
              </div>

              <div className="btn-row" style={{ alignItems: "center" }}>
                <button
                  type="button"
                  className={dedupFilter === "" && !onlyMultiVerified ? "primary" : ""}
                  onClick={() => {
                    setDedupFilter("");
                    setOnlyMultiVerified(false);
                  }}
                >
                  全部 ({latestResults?.total ?? 0})
                </button>
                <button
                  type="button"
                  className={dedupFilter === "new" ? "primary" : ""}
                  onClick={() => setDedupFilter(dedupFilter === "new" ? "" : "new")}
                >
                  {DEDUP_LABEL_MAP.new.label} ({dedupCounts?.new ?? 0})
                </button>
                <button
                  type="button"
                  className={dedupFilter === "merged_enriched" ? "primary" : ""}
                  onClick={() =>
                    setDedupFilter(dedupFilter === "merged_enriched" ? "" : "merged_enriched")
                  }
                >
                  {DEDUP_LABEL_MAP.merged_enriched.label} ({dedupCounts?.merged_enriched ?? 0})
                </button>
                <button
                  type="button"
                  className={dedupFilter === "duplicate_unchanged" ? "primary" : ""}
                  onClick={() =>
                    setDedupFilter(
                      dedupFilter === "duplicate_unchanged" ? "" : "duplicate_unchanged",
                    )
                  }
                >
                  {DEDUP_LABEL_MAP.duplicate_unchanged.label} (
                  {dedupCounts?.duplicate_unchanged ?? 0})
                </button>
                <button
                  type="button"
                  className={onlyMultiVerified ? "primary" : ""}
                  onClick={() => setOnlyMultiVerified((v) => !v)}
                >
                  {DEDUP_LABEL_MAP.multi_source_verified.label} (
                  {dedupCounts?.multi_source_verified ?? 0})
                </button>
                <span
                  className="dedup-tag dedup-suppressed"
                  title={DEDUP_LABEL_MAP.suppressed_skipped.desc}
                >
                  {DEDUP_LABEL_MAP.suppressed_skipped.label}：{dedupCounts?.suppressed_skipped ?? 0}
                </span>
              </div>
            </div>

            <div style={{ overflowX: "auto" }}>
              <table className="ecs-table">
                <thead>
                  <tr>
                    <th>买家公司 / 官网</th>
                    <th>去重与验证状态</th>
                    <th>关联客户画像</th>
                    <th>来源数据源</th>
                    <th>国家 / 城市</th>
                    <th>邮箱 / 联系方式</th>
                    <th>分级</th>
                    <th>快捷操作</th>
                  </tr>
                </thead>
                <tbody>
                  {resultItems.length === 0 ? (
                    <tr>
                      <td colSpan={8} style={{ textAlign: "center", padding: "36px 16px" }}>
                        <span className="muted">
                          {latestResults?.run_id
                            ? "当前筛选条件下没有匹配的搜索结果。"
                            : "暂无搜索记录。在上方输入英文搜索词或底部一键填入客户画像，点击「开始搜集线索」即可写入线索池。"}
                        </span>
                      </td>
                    </tr>
                  ) : (
                    resultItems.map((lead) => {
                      const dKey = lead.dedup_status || "new";
                      const dMeta = DEDUP_LABEL_MAP[dKey] || DEDUP_LABEL_MAP.new;
                      const isMulti = Boolean(lead.multi_source_verified);
                      const primaryEmail =
                        lead.email ||
                        (lead.contacts || []).find((c) => c.email)?.email ||
                        "";
                      const srcs =
                        lead.sources && lead.sources.length > 0
                          ? lead.sources
                          : lead.acquisition_channel
                            ? [lead.acquisition_channel]
                            : [];
                      return (
                        <tr key={lead.id}>
                          <td style={{ minWidth: 200 }}>
                            <div style={{ fontWeight: 600 }}>{lead.company_name || "待解析企业"}</div>
                            {safeHttpUrl(lead.website) ? (
                              <a
                                href={safeHttpUrl(lead.website)}
                                target="_blank"
                                rel="noreferrer"
                                style={{ fontSize: 12 }}
                              >
                                {lead.website}
                              </a>
                            ) : (
                              <span className="muted" style={{ fontSize: 12 }}>
                                {lead.website || "暂无官网"}
                              </span>
                            )}
                          </td>

                          <td style={{ minWidth: 160 }}>
                            <span className={dMeta.className} title={dMeta.desc}>
                              {dMeta.label}
                            </span>
                            {isMulti ? (
                              <span
                                className={DEDUP_LABEL_MAP.multi_source_verified.className}
                                title={DEDUP_LABEL_MAP.multi_source_verified.desc}
                              >
                                {DEDUP_LABEL_MAP.multi_source_verified.label}
                              </span>
                            ) : null}
                            {(lead.enriched_fields || []).length > 0 ? (
                              <div className="muted" style={{ fontSize: 11, marginTop: 2 }}>
                                已补全：{(lead.enriched_fields || []).join("、")}
                              </div>
                            ) : null}
                          </td>

                          <td style={{ minWidth: 140 }}>
                            {(lead.profile_names || []).length > 0 ? (
                              (lead.profile_names || []).map((pname, idx) => (
                                <span className="profile-badge" key={`${pname}-${idx}`}>
                                  {pname}
                                </span>
                              ))
                            ) : (
                              <span className="muted" style={{ fontSize: 12 }}>
                                未关联画像
                              </span>
                            )}
                          </td>

                          <td style={{ minWidth: 130 }}>
                            {srcs.length > 0 ? (
                              srcs.map((s) => (
                                <span className="tag" key={s}>
                                  {channelShortLabel(s)}
                                </span>
                              ))
                            ) : (
                              <span className="tag">
                                {lead.acquisition_channel_label || "公开搜索"}
                              </span>
                            )}
                          </td>

                          <td>
                            <div>{lead.country || "—"}</div>
                            {lead.city ? (
                              <div className="muted" style={{ fontSize: 11 }}>
                                {lead.city}
                              </div>
                            ) : null}
                          </td>

                          <td style={{ minWidth: 160 }}>
                            <div>{primaryEmail || "—"}</div>
                            {lead.phone ? (
                              <div className="muted" style={{ fontSize: 12 }}>
                                {lead.phone}
                              </div>
                            ) : null}
                          </td>

                          <td>
                            {lead.tier ? (
                              <span
                                className={`tag ${
                                  lead.tier === "A" ? "ok" : lead.tier === "C" ? "warn" : ""
                                }`}
                              >
                                {lead.tier} 级
                              </span>
                            ) : (
                              <span className="muted">待分级</span>
                            )}
                          </td>

                          <td style={{ whiteSpace: "nowrap" }}>
                            <div className="ecs-ops">
                              <button
                                type="button"
                                className="ecs-op-link"
                                onClick={() => navigate(crmTargetUrl)}
                              >
                                去客户管理
                              </button>
                              <Link className="ecs-op-link" to="/review">
                                查看开发信
                              </Link>
                            </div>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>

            {(latestResults?.skipped_records || []).length > 0 ? (
              <div
                style={{
                  padding: "10px 16px",
                  borderTop: "1px solid var(--line)",
                  background: "#fff9f9",
                }}
              >
                <details>
                  <summary className="ecs-op-link danger-link">
                    查看本轮黑名单自动跳过记录（{latestResults!.skipped_records!.length} 条）
                  </summary>
                  <div style={{ marginTop: 8, display: "flex", flexWrap: "wrap", gap: 8 }}>
                    {latestResults!.skipped_records!.map((rec, idx) => (
                      <span className="dedup-tag dedup-suppressed" key={idx}>
                        {DEDUP_LABEL_MAP.suppressed_skipped.label}：
                        {rec.company_name || rec.domain || rec.email || rec.website}
                      </span>
                    ))}
                  </div>
                </details>
              </div>
            ) : null}
          </div>

          <CollapsibleSection
            title="分步执行与历史运行批次"
            summary={`线索池共 ${overview?.stats?.lead_count ?? 0} 条 · 有效邮箱 ${overview?.stats?.mx_ok ?? 0} 条 · 待审开发信 ${overview?.stats?.needs_review ?? 0} 封`}
          >
            <div className="step-grid" style={{ marginBottom: 12 }}>
              {STEPS.map((step) => {
                const st = steps[step.key] || { busy: false };
                return (
                  <div className="step-card" key={step.key}>
                    <strong>
                      {step.no} {step.title}
                    </strong>
                    <span className="muted">{step.desc}</span>
                    <button
                      type="button"
                      disabled={anyBusy}
                      onClick={() => runSingleStep(step.key)}
                    >
                      {st.busy ? "执行中…" : `单独运行 ${step.no}`}
                    </button>
                    {st.ok ? <div className="success">{st.ok}</div> : null}
                    {st.err ? <div className="error">{st.err}</div> : null}
                  </div>
                );
              })}
            </div>

            <div className="btn-row">
              {overview?.runs?.[0] ? (
                <button
                  type="button"
                  disabled={anyBusy}
                  onClick={() => handleResume(overview.runs[0].run_id)}
                >
                  断点续跑最近批次（#{overview.runs[0].run_id}）
                </button>
              ) : null}
              <Link
                className="btn"
                to={hasStartedCurrentRun ? "/leads?run_id=latest" : "/leads"}
              >
                进入客户线索池
              </Link>
              <Link className="btn" to="/review">
                审核开发信
              </Link>
            </div>
          </CollapsibleSection>
        </div>
      )}

      {confirmOpen ? (
        <div className="modal-backdrop" onClick={() => setConfirmOpen(false)}>
          <div className="modal-card search-plan-confirm" onClick={(e) => e.stopPropagation()}>
            <h3>确认开始搜集线索</h3>
            <p className="muted" style={{ marginTop: 0 }}>
              本次只把结果写入线索池，不会自动清洗，也不会生成开发信。请核对搜索计划后确认。
            </p>
            <div className="search-plan-stats">
              <span>关键词 {(searchPlan?.keywords || planKeywords).length} 个</span>
              <span>渠道 {(searchPlan?.channels || selectedChannels).length} 个</span>
              <span>
                国家 {(searchPlan?.countries || selectedCountries).length || "默认"} · 城市{" "}
                {(searchPlan?.cities || selectedCities).length || "全部"}
              </span>
              <span>预计调用 {searchPlan?.requests ?? "—"} 次</span>
              <span>结果上限 {searchPlan?.max_results ?? "—"} 条</span>
              <span>网格子查询 {gridSubqueryCount(searchPlan)} 个</span>
            </div>
            {quotaRemainingLines(searchPlan).length > 0 ? (
              <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>
                渠道剩余额度：{quotaRemainingLines(searchPlan).join(" · ")}
              </div>
            ) : null}
            {(searchPlan?.warnings || []).length > 0 ? (
              <ul className="search-plan-warnings">
                {(searchPlan?.warnings || []).map((warn, idx) => (
                  <li key={`confirm-${warn}-${idx}`}>{warn}</li>
                ))}
              </ul>
            ) : null}
            {searchPlanLoading ? (
              <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>
                搜索计划仍在更新，请稍候再确认。
              </div>
            ) : null}
            <div className="btn-row" style={{ marginTop: 16, justifyContent: "flex-end" }}>
              <button type="button" onClick={() => setConfirmOpen(false)}>
                取消
              </button>
              <button
                type="button"
                className="primary"
                disabled={anyBusy || searchPlanLoading}
                onClick={startDiscovery}
              >
                确认开始搜集线索
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {/* 右侧抽屉：添加 / 管理常用搜索模板（含 cities） */}
      {tplDrawerOpen ? (
        <div className="console-drawer-mask" onClick={() => setTplDrawerOpen(false)}>
          <aside
            className="console-drawer"
            role="dialog"
            aria-modal="true"
            aria-label="常用搜索模板管理"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="console-drawer-header">
              <h3>{editingTplId ? "编辑常用搜索模板" : "新增 / 管理常用搜索模板"}</h3>
              <div className="btn-row">
                {editingTplId ? (
                  <button type="button" onClick={openCreateTemplateDrawer}>
                    + 切换为新建
                  </button>
                ) : null}
                <button type="button" onClick={() => setTplDrawerOpen(false)}>
                  关闭
                </button>
              </div>
            </div>

            <div className="console-drawer-body">
              {tplNotice ? <div className="success">{tplNotice}</div> : null}
              {error ? <div className="error">{error}</div> : null}

              <div className="card">
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    marginBottom: 10,
                  }}
                >
                  <h3 style={{ margin: 0 }}>
                    {editingTplId ? `修改模板 #${editingTplId}` : "保存新搜索模板"}
                  </h3>
                  <button
                    type="button"
                    className="ecs-op-link"
                    onClick={() => {
                      setTplKeywords(cleanedKeywords.length > 0 ? [...cleanedKeywords] : [""]);
                      setTplCountries([...selectedCountries]);
                      setTplCities([...selectedCities]);
                      setTplChannels([...selectedChannels]);
                      setTplProfileId(selectedProfileId);
                    }}
                  >
                    带入当前页面搜索条件
                  </button>
                </div>

                <div className="grid-2" style={{ marginBottom: 10 }}>
                  <label className="field">
                    <span>模板名称（必填）</span>
                    <input
                      value={tplName}
                      onChange={(e) => setTplName(e.target.value)}
                      placeholder="例如：北美太阳能逆变器进口商"
                    />
                  </label>
                  <label className="field">
                    <span>关联客户画像（可选）</span>
                    <select
                      value={tplProfileId ?? ""}
                      onChange={(e) =>
                        setTplProfileId(e.target.value ? Number(e.target.value) : null)
                      }
                    >
                      <option value="">全局通用模板</option>
                      {profiles.map((p) => (
                        <option key={p.id} value={p.id}>
                          {profileTitle(p)}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>

                <div style={{ marginBottom: 10 }}>
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      marginBottom: 6,
                    }}
                  >
                    <strong style={{ fontSize: 12, color: "#4e5969" }}>
                      并列搜索词（平权分别搜索 separate）
                    </strong>
                    <button
                      type="button"
                      className="ecs-op-link"
                      onClick={() => setTplKeywords((prev) => [...prev, ""])}
                    >
                      + 增加搜索词
                    </button>
                  </div>
                  {tplKeywords.map((kw, idx) => (
                    <div key={idx} style={{ display: "flex", gap: 8, marginBottom: 6 }}>
                      <input
                        style={{ flex: 1 }}
                        value={kw}
                        onChange={(e) =>
                          setTplKeywords((prev) =>
                            prev.map((item, i) => (i === idx ? e.target.value : item)),
                          )
                        }
                        placeholder={`英文搜索词 #${idx + 1}`}
                      />
                      {tplKeywords.length > 1 ? (
                        <button
                          type="button"
                          onClick={() =>
                            setTplKeywords((prev) => prev.filter((_, i) => i !== idx))
                          }
                        >
                          删除
                        </button>
                      ) : null}
                    </div>
                  ))}
                </div>

                <div style={{ marginBottom: 10 }}>
                  <label className="field">
                    <span>搜索数据源</span>
                    <MultiSelectDropdown
                      options={channelOptions}
                      selected={tplChannels}
                      onChange={setTplChannels}
                      placeholder="选择数据源"
                      selectAllLabel="全选可用"
                    />
                  </label>
                </div>

                <div className="grid-2">
                  <label className="field">
                    <span>目标国家（内置搜索）</span>
                    <MultiSelectDropdown
                      options={countryOptions}
                      selected={tplCountries}
                      onChange={setTplCountries}
                      placeholder="全部国家 / 选择国家"
                      searchPlaceholder="搜索国家…"
                      selectAllLabel="全选"
                    />
                  </label>
                  <label className="field">
                    <span>目标城市（默认全部城市）</span>
                    <CitySelectDropdown
                      countries={tplCountries}
                      selectedCities={tplCities}
                      onChange={setTplCities}
                    />
                  </label>
                </div>

                <label className="check-line">
                  <input
                    type="checkbox"
                    checked={tplIsDefault}
                    onChange={(e) => setTplIsDefault(e.target.checked)}
                  />
                  设为默认常用搜索模板
                </label>

                <div className="btn-row" style={{ marginTop: 12 }}>
                  <button
                    type="button"
                    className="primary"
                    disabled={tplBusy}
                    onClick={saveTemplateForm}
                  >
                    {tplBusy ? "保存中…" : editingTplId ? "保存模板修改" : "保存为新模板"}
                  </button>
                </div>
              </div>

              <div className="card">
                <h3>已保存的常用搜索模板（{templates.length}）</h3>
                {templates.length === 0 ? (
                  <p className="muted">暂未保存任何模板。</p>
                ) : (
                  <table className="ecs-table">
                    <thead>
                      <tr>
                        <th>模板名称</th>
                        <th>搜索词 / 国家与城市</th>
                        <th>操作</th>
                      </tr>
                    </thead>
                    <tbody>
                      {templates.map((tpl) => (
                        <tr key={tpl.id}>
                          <td>
                            <strong>{tpl.name}</strong>
                            {tpl.is_default ? (
                              <span className="tag ok" style={{ marginLeft: 6 }}>
                                默认
                              </span>
                            ) : null}
                          </td>
                          <td style={{ fontSize: 12 }}>
                            <div>
                              词：{(tpl.keywords || []).join(" / ") || "按关联画像"}
                            </div>
                            <div className="muted">
                              国家：{(tpl.countries || []).join("、") || "全部"} · 城市：
                              {tpl.cities && tpl.cities.length > 0
                                ? tpl.cities.join("、")
                                : "全部城市"}
                            </div>
                          </td>
                          <td style={{ whiteSpace: "nowrap" }}>
                            <div className="ecs-ops">
                              <button
                                type="button"
                                className="ecs-op-link"
                                style={{ fontWeight: 600 }}
                                onClick={() => {
                                  applyTemplateToForm(tpl);
                                  setTplDrawerOpen(false);
                                }}
                              >
                                应用
                              </button>
                              <button
                                type="button"
                                className="ecs-op-link"
                                onClick={() => startEditTemplate(tpl)}
                              >
                                编辑
                              </button>
                              <button
                                type="button"
                                className="ecs-op-link danger-link"
                                disabled={tplBusy}
                                onClick={() => removeTemplate(tpl.id)}
                              >
                                删除
                              </button>
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            </div>
          </aside>
        </div>
      ) : null}
    </div>
  );
}
