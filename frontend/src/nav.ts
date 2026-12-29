export const AI_AUTO_MODE_LABEL = "AI 自动模式";

export type NavItem = {
  to: string;
  label: string;
  icon: string;
  moduleId: string;
  stage?: string;
  action?: "ai_auto_mode";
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
    items: [
      { to: "/overview", label: "工作台概览", icon: "overview", moduleId: "overview" },
      {
        to: "#ai-auto-mode",
        label: AI_AUTO_MODE_LABEL,
        icon: "robot",
        moduleId: "ai_auto_mode",
        action: "ai_auto_mode",
      },
    ],
  },
  {
    id: "acquire",
    label: "找客户与线索",
    items: [
      { to: "/pipeline", label: "找客户", icon: "pipeline", moduleId: "quick_acquire" },
      { to: "/leads", label: "客户线索池", icon: "leads", moduleId: "lead_pool" },
    ],
  },
  {
    id: "crm",
    label: "客户与样品",
    items: [
      { to: "/crm", label: "客户管理", icon: "crm", moduleId: "crm" },
      { to: "/samples", label: "样品寄送与回访", icon: "samples", moduleId: "samples" },
    ],
  },
  {
    id: "outreach",
    label: "开发信与跟进",
    items: [
      { to: "/review", label: "开发信", icon: "outreach", moduleId: "review" },
      { to: "/followups", label: "跟进排期工作台", icon: "followup", moduleId: "followups" },
    ],
  },
  {
    id: "inquiry",
    label: "询盘与报价",
    items: [
      { to: "/inquiries", label: "询盘解读与报价", icon: "inquiry", moduleId: "inquiry_quote" },
      { to: "/quotes", label: "报价审核台", icon: "quote", moduleId: "inquiry_quote" },
    ],
  },
  {
    id: "system",
    label: "系统",
    items: [{ to: "/settings", label: "系统设置", icon: "settings", moduleId: "settings" }],
  },
];

export function filterNavGroups(enabledMap?: Record<string, boolean> | null): NavGroup[] {
  if (!enabledMap) return NAV_GROUPS;
  return NAV_GROUPS.map((group) => {
    const visibleItems = group.items.filter((item) => {
      if (item.moduleId === "settings" || item.action === "ai_auto_mode") return true;
      if (item.moduleId === "quick_acquire") {
        // 找客户页面内嵌客户画像 Tab，任一开启均展示入口
        const qaEnabled = enabledMap.quick_acquire !== false;
        const profEnabled = enabledMap.profiles !== false;
        return qaEnabled || profEnabled;
      }
      return enabledMap[item.moduleId] !== false;
    });
    return { ...group, items: visibleItems };
  }).filter((group) => group.items.length > 0);
}

export function findNav(
  pathname: string,
  groups: NavGroup[] = NAV_GROUPS,
): { group: NavGroup; item: NavItem } | null {
  for (const group of groups) {
    const item = group.items.find(
      (entry) =>
        !entry.action && (pathname === entry.to || pathname.startsWith(`${entry.to}/`)),
    );
    if (item) return { group, item };
  }
  return null;
}

export const SIDEBAR_COLLAPSED_KEY = "workbench.sidebar.collapsed";
export const SIDEBAR_GROUPS_KEY = "workbench.sidebar.groups";
