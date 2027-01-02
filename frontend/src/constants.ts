import type { PluggableChannel, Profile } from "./types";

export interface CountryOption {
  value: string;
  label: string;
  zh: string;
}

export const COUNTRY_OPTIONS: CountryOption[] = [
  { value: "United States", label: "美国 (United States)", zh: "美国" },
  { value: "Germany", label: "德国 (Germany)", zh: "德国" },
  { value: "United Kingdom", label: "英国 (United Kingdom)", zh: "英国" },
  { value: "Australia", label: "澳大利亚 (Australia)", zh: "澳大利亚" },
  { value: "Canada", label: "加拿大 (Canada)", zh: "加拿大" },
  { value: "France", label: "法国 (France)", zh: "法国" },
  { value: "Italy", label: "意大利 (Italy)", zh: "意大利" },
  { value: "Spain", label: "西班牙 (Spain)", zh: "西班牙" },
  { value: "Netherlands", label: "荷兰 (Netherlands)", zh: "荷兰" },
  { value: "United Arab Emirates", label: "阿联酋 / 中东 (UAE)", zh: "阿联酋" },
  { value: "Saudi Arabia", label: "沙特阿拉伯 (Saudi Arabia)", zh: "沙特" },
  { value: "Japan", label: "日本 (Japan)", zh: "日本" },
  { value: "South Korea", label: "韩国 (South Korea)", zh: "韩国" },
  { value: "Mexico", label: "墨西哥 (Mexico)", zh: "墨西哥" },
  { value: "Brazil", label: "巴西 (Brazil)", zh: "巴西" },
  { value: "Southeast Asia", label: "东南亚 (Southeast Asia)", zh: "东南亚" },
  { value: "New Zealand", label: "新西兰 (New Zealand)", zh: "新西兰" },
  { value: "South Africa", label: "南非 (South Africa)", zh: "南非" },
  { value: "Europe", label: "欧洲通用 (Europe)", zh: "欧洲" },
];

export const COUNTRY_CITIES_MAP: Record<string, string[]> = {
  "United States": [
    "Los Angeles",
    "New York",
    "Houston",
    "Chicago",
    "Miami",
    "Dallas",
    "Atlanta",
    "Seattle",
  ],
  Germany: ["Hamburg", "Munich", "Berlin", "Frankfurt", "Cologne", "Stuttgart", "Dusseldorf"],
  "United Kingdom": ["London", "Manchester", "Birmingham", "Leeds", "Glasgow", "Liverpool"],
  Australia: ["Sydney", "Melbourne", "Brisbane", "Perth", "Adelaide"],
  Canada: ["Toronto", "Vancouver", "Montreal", "Calgary"],
  France: ["Paris", "Lyon", "Marseille", "Lille"],
  Italy: ["Milan", "Rome", "Turin", "Bologna", "Naples"],
  Spain: ["Madrid", "Barcelona", "Valencia", "Bilbao"],
  Netherlands: ["Amsterdam", "Rotterdam", "Eindhoven", "Utrecht"],
  "United Arab Emirates": ["Dubai", "Abu Dhabi", "Sharjah"],
  "Saudi Arabia": ["Riyadh", "Jeddah", "Dammam"],
  Japan: ["Tokyo", "Osaka", "Nagoya", "Yokohama"],
  "South Korea": ["Seoul", "Busan", "Incheon"],
  Mexico: ["Mexico City", "Monterrey", "Guadalajara"],
  Brazil: ["Sao Paulo", "Rio de Janeiro", "Curitiba"],
  "New Zealand": ["Auckland", "Wellington", "Christchurch"],
  "South Africa": ["Johannesburg", "Cape Town", "Durban"],
};

export const DEFAULT_LIMIT_PER_KEYWORD = 20;
export const MIN_LIMIT_PER_KEYWORD = 1;
export const MAX_LIMIT_PER_KEYWORD = 50;
export const GRID_SUBQUERY_CAP_PER_CITY = 4;
export const GOSOM_TRUSTED_DIRECTORY_HINT =
  "~/.local/bin/google-maps-scraper 或 ~/go/bin/google-maps-scraper";

export function clampLimitPerKeyword(value: number): number {
  if (!Number.isFinite(value)) return DEFAULT_LIMIT_PER_KEYWORD;
  return Math.min(MAX_LIMIT_PER_KEYWORD, Math.max(MIN_LIMIT_PER_KEYWORD, Math.round(value)));
}

export const MAJOR_GRID_CITIES = new Set([
  "los angeles",
  "new york",
  "houston",
  "chicago",
  "miami",
  "dallas",
  "london",
  "hamburg",
  "munich",
  "berlin",
  "paris",
  "milan",
  "madrid",
  "barcelona",
  "dubai",
  "tokyo",
  "osaka",
  "seoul",
  "sydney",
  "melbourne",
  "toronto",
  "sao paulo",
  "mexico city",
]);

export const CHANNEL_LABEL_MAP: Record<string, string> = {
  google_maps_rpa: "Google Maps (浏览器 RPA · 占位)",
  google_search_rpa: "Google 搜索 (浏览器 RPA · 占位)",
  osm_overpass: "OpenStreetMap 商业 POI",
  duckduckgo: "DuckDuckGo 网页搜索",
  bing: "Bing 国际搜索",
  customs_import: "海关提单数据",
  google_search: "Google 搜索 (API)",
  google_maps: "Google Maps (三级路由)",
  customer_import: "客户名单/展会/黄页导入",
  web_search: "网页搜索",
  manual_url: "手动网址",
  csv_import: "CSV 导入",
  linkedin_search: "LinkedIn 检索",
  b2b_directory: "海外行业黄页",
  trial: "试跑样本",
  unknown: "未知来源",
};

export const ALL_CHANNEL_FILTER_OPTIONS = [
  { key: "duckduckgo", label: "DuckDuckGo 网页搜索" },
  { key: "bing", label: "Bing 国际搜索" },
  { key: "osm_overpass", label: "OpenStreetMap POI" },
  { key: "google_maps_rpa", label: "Google Maps (免Key RPA)" },
  { key: "google_search_rpa", label: "Google 搜索 (免Key RPA)" },
  { key: "customs_import", label: "海关数据导入" },
  { key: "customer_import", label: "名单/展会/黄页导入" },
  { key: "google_search", label: "Google 搜索 (Serper)" },
  { key: "google_maps", label: "Google Maps (Serper)" },
  { key: "web_search", label: "网页搜索" },
  { key: "manual_url", label: "手动网址" },
  { key: "csv_import", label: "CSV 导入" },
  { key: "trial", label: "试跑样本" },
  { key: "unknown", label: "未知来源" },
];

export const DEDUP_LABEL_MAP: Record<
  string,
  { label: string; className: string; desc: string }
> = {
  new: {
    label: "新增线索",
    className: "dedup-tag dedup-new",
    desc: "首次发现并新入库的潜在买家",
  },
  merged_enriched: {
    label: "合并补全",
    className: "dedup-tag dedup-enriched",
    desc: "命中已有客户或线索，非破坏性补全了缺失联系方式或画像关联",
  },
  duplicate_unchanged: {
    label: "重复未变更",
    className: "dedup-tag dedup-unchanged",
    desc: "库内已存在相同买家且无新增字段",
  },
  multi_source_verified: {
    label: "多源交叉验证",
    className: "dedup-tag dedup-verified",
    desc: "两个及以上独立数据源交叉命中确认",
  },
  suppressed_skipped: {
    label: "黑名单已跳过",
    className: "dedup-tag dedup-suppressed",
    desc: "命中退订或黑名单抑制规则，自动跳过不打扰",
  },
};

export function channelShortLabel(id?: string | null): string {
  if (!id) return "默认搜索";
  return CHANNEL_LABEL_MAP[id] || id;
}

export function extractProfileKeywords(profile?: Partial<Profile> | null): string[] {
  if (!profile?.keywords) return [];
  const list: string[] = [];
  for (const values of Object.values(profile.keywords)) {
    if (Array.isArray(values)) {
      for (const word of values) {
        const clean = String(word || "").trim();
        if (clean && !list.includes(clean)) list.push(clean);
      }
    }
  }
  return list;
}

export function extractProfileCountries(profile?: Partial<Profile> | null): string[] {
  if (!profile?.target_markets) return [];
  const out: string[] = [];
  for (const item of profile.target_markets) {
    const raw = typeof item === "string" ? item : item?.market || "";
    const clean = String(raw).trim();
    if (!clean) continue;
    const matched = COUNTRY_OPTIONS.find(
      (opt) =>
        opt.value.toLowerCase() === clean.toLowerCase() ||
        opt.zh === clean ||
        clean.toLowerCase().includes(opt.value.toLowerCase()),
    );
    const val = matched ? matched.value : clean;
    if (!out.includes(val)) out.push(val);
  }
  return out;
}

export function profileLinkedCount(profile?: Partial<Profile> | null): number {
  if (!profile) return 0;
  if (typeof profile.linked_customer_count === "number") return profile.linked_customer_count;
  if (typeof profile.linked_lead_count === "number") return profile.linked_lead_count;
  if (typeof profile.associated_leads_count === "number") return profile.associated_leads_count;
  return (profile.customer_count || 0) + (profile.lead_count || 0);
}

/** 过滤可在找客户批量搜索下拉中勾选的数据源（排除纯独立客户名录导入通道 customer_import） */
export function filterSearchableChannels(items: PluggableChannel[]): PluggableChannel[] {
  return items.filter((ch) => ch.id !== "customer_import");
}

export function isChannelSelectable(ch: PluggableChannel): boolean {
  if (ch.enabled === false) return false;
  if (ch.placeholder || ch.ui_status === "placeholder") return false;
  return ch.status === "ready";
}

export function formatDateTimeShort(iso?: string | null): string {
  if (!iso) return "—";
  const text = String(iso).replace("T", " ");
  return text.length > 16 ? text.slice(0, 16) : text;
}
