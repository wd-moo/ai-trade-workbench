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
      { to: "/pipeline", label: "快速获客", icon: "pipeline" },
      { to: "/profiles", label: "产品档案与买家画像", icon: "profile", stage: "精准模式（可选）" },
      { to: "/leads", label: "客户线索池", icon: "leads" },
    ],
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
