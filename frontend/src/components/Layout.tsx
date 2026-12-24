import { useEffect, useMemo, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { api } from "../api";
import {
  NAV_GROUPS,
  SIDEBAR_COLLAPSED_KEY,
  SIDEBAR_GROUPS_KEY,
  findNav,
} from "../nav";
import type { Dashboard, Profile } from "../types";
import Icon from "./Icons";

function readCollapsed(): boolean {
  try {
    return localStorage.getItem(SIDEBAR_COLLAPSED_KEY) === "1";
  } catch {
    return false;
  }
}

function readOpenGroups(): Record<string, boolean> {
  const defaults = Object.fromEntries(NAV_GROUPS.map((group) => [group.id, true]));
  try {
    const raw = localStorage.getItem(SIDEBAR_GROUPS_KEY);
    if (!raw) return defaults;
    return { ...defaults, ...JSON.parse(raw) };
  } catch {
    return defaults;
  }
}

export default function Layout() {
  const [dash, setDash] = useState<Dashboard | null>(null);
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [collapsed, setCollapsed] = useState(readCollapsed);
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>(readOpenGroups);
  const [profileEpoch, setProfileEpoch] = useState(0);
  const location = useLocation();
  const navigate = useNavigate();
  const currentNav = findNav(location.pathname);

  async function refreshDash() {
    const [nextDash, list] = await Promise.all([api.dashboard(), api.listProfiles()]);
    setDash(nextDash);
    setProfiles(list.items);
  }

  useEffect(() => {
    refreshDash().catch(() => {
      setDash(null);
      setProfiles([]);
    });
  }, [location.pathname, profileEpoch]);

  useEffect(() => {
    localStorage.setItem(SIDEBAR_COLLAPSED_KEY, collapsed ? "1" : "0");
  }, [collapsed]);

  useEffect(() => {
    localStorage.setItem(SIDEBAR_GROUPS_KEY, JSON.stringify(openGroups));
  }, [openGroups]);

  const currentProfileId = dash?.current_profile?.id ?? null;
  const outletContext = useMemo(
    () => ({
      refreshDash,
      currentProfileId,
      profileEpoch,
    }),
    [currentProfileId, profileEpoch],
  );

  async function switchProfile(id: number) {
    await api.activateProfile(id);
    await refreshDash();
    setProfileEpoch((value) => value + 1);
    if (location.pathname === "/profiles") navigate("/profiles");
  }

  function toggleGroup(id: string) {
    setOpenGroups((prev) => ({ ...prev, [id]: !prev[id] }));
  }

  return (
    <div className={`console-shell ${collapsed ? "is-collapsed" : ""}`}>
      <aside className="console-sidebar">
        <div className="sidebar-brand">
          <span className="brand-mark">AI</span>
          {!collapsed ? (
            <div>
              <strong>海鱼工作台</strong>
              <em>外贸数字员工</em>
            </div>
          ) : null}
        </div>
        <nav className="sidebar-nav">
          {NAV_GROUPS.map((group) => {
            const opened = collapsed || openGroups[group.id] !== false;
            return (
              <div className="nav-group" key={group.id}>
                {!collapsed ? (
                  <button
                    type="button"
                    className="nav-group-title"
                    onClick={() => toggleGroup(group.id)}
                    aria-expanded={opened}
                  >
                    <span>{group.label}</span>
                    <span className="caret">{opened ? "▾" : "▸"}</span>
                  </button>
                ) : null}
                {opened
                  ? group.items.map((item) => (
                      <NavLink
                        key={item.to}
                        to={item.to}
                        title={item.stage ? `${item.label}（${item.stage}）` : item.label}
                        className={({ isActive }) => `nav-item ${isActive ? "active" : ""}`}
                      >
                        <Icon name={item.icon} />
                        {!collapsed ? <span className="nav-label">{item.label}</span> : null}
                        {!collapsed && item.stage ? <span className="nav-stage">{item.stage}</span> : null}
                      </NavLink>
                    ))
                  : null}
              </div>
            );
          })}
        </nav>
        <button
          type="button"
          className="sidebar-toggle"
          onClick={() => setCollapsed((value) => !value)}
          title={collapsed ? "展开导航" : "折叠导航"}
        >
          <Icon name={collapsed ? "expand" : "collapse"} />
          {!collapsed ? <span>折叠导航</span> : null}
        </button>
      </aside>

      <div className="console-main">
        <header className="console-topbar">
          <div className="topbar-left">
            <div className="topbar-product">
              <span className="brand-mark small">AI</span>
              <strong>海鱼外贸数字员工工作台</strong>
            </div>
            <nav className="breadcrumb" aria-label="面包屑">
              <span>工作台</span>
              {currentNav ? (
                <>
                  <span className="sep">/</span>
                  <span>{currentNav.group.label}</span>
                  <span className="sep">/</span>
                  <span className="current">{currentNav.item.label}</span>
                </>
              ) : null}
            </nav>
          </div>
          <div className="topbar-right">
            <label className="topbar-field">
              <span>当前档案</span>
              <select
                value={currentProfileId ?? ""}
                onChange={(event) => {
                  const id = Number(event.target.value);
                  if (id) switchProfile(id).catch(() => undefined);
                }}
              >
                {profiles.length === 0 ? <option value="">未选择</option> : null}
                {profiles.map((profile) => (
                  <option key={profile.id} value={profile.id}>
                    {profile.name}
                  </option>
                ))}
              </select>
            </label>
            <span className="status-chip">AI 模式 {dash?.ai_mode || "A"}</span>
            <span className="status-chip muted-chip">待跟进 {dash?.follow_up_due_today ?? 0}</span>
          </div>
        </header>
        {currentNav && currentNav.group.items.length > 1 ? (
          <div className="module-tabs">
            {currentNav.group.items.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                className={({ isActive }) => `module-tab ${isActive ? "active" : ""}`}
              >
                {item.label}
                {item.stage ? <em>{item.stage}</em> : null}
              </NavLink>
            ))}
          </div>
        ) : null}
        <div className="console-content">
          {dash?.data_dir_ephemeral ? (
            <div className="flash-bar">
              <div className="error">当前数据保存在临时目录，重启后会丢失</div>
            </div>
          ) : null}
          <Outlet context={outletContext} />
        </div>
      </div>
    </div>
  );
}
