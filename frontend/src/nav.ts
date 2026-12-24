export type NavItem = {
  to: string;
  label: string;
  icon: string;
  stage?: string;
};

export type NavGroup = {
  id: string;
  label: string;
  items: NavItem[];
};

export const NAV_GROUPS: NavGroup[] = [
  {
    id: "overview",
    label: "概览",
    items: [{ to: "/overview", label: "工作台概览", icon: "overview" }],
  },
  {
    id: "acquire",
    label: "获客",
    items: [
      { to: "/profiles", label: "产品档案与买家画像", icon: "profile" },
      { to: "/pipeline", label: "获客流水线", icon: "pipeline" },
      { to: "/leads", label: "线索清洗与邮箱校验", icon: "leads" },
      { to: "/peer-review", label: "疑似同行复核", icon: "leads" },
    ],
  },
  {
    id: "research",
    label: "背调与分级",
    items: [{ to: "/research", label: "背调与分层", icon: "research" }],
  },
  {
    id: "outreach",
    label: "开发信与跟进",
    items: [
      { to: "/review", label: "待确认开发信", icon: "outreach" },
      { to: "/followups", label: "跟进排期工作台", icon: "followup" },
      { to: "/suppression", label: "抑制名单", icon: "suppression" },
    ],
  },
  {
    id: "crm",
    label: "客户与样品跟单",
    items: [
      { to: "/crm", label: "客户漏斗 CRM", icon: "crm" },
      { to: "/samples", label: "样品寄送与回访", icon: "samples" },
    ],
  },
  {
    id: "inquiry",
    label: "询盘与报价",
    items: [
      { to: "/inquiries", label: "询盘解读与报价", icon: "inquiry" },
      { to: "/quotes", label: "报价审核台", icon: "quote" },
    ],
  },
  {
    id: "system",
    label: "系统",
    items: [{ to: "/settings", label: "设置", icon: "settings" }],
  },
];

export function findNav(pathname: string): { group: NavGroup; item: NavItem } | null {
  for (const group of NAV_GROUPS) {
    const item = group.items.find((entry) => pathname === entry.to || pathname.startsWith(`${entry.to}/`));
    if (item) return { group, item };
  }
  return null;
}

export const SIDEBAR_COLLAPSED_KEY = "workbench.sidebar.collapsed";
export const SIDEBAR_GROUPS_KEY = "workbench.sidebar.groups";
