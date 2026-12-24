import { useEffect, useMemo, useRef, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { api } from "../api";
import {
  NAV_GROUPS,
  SIDEBAR_COLLAPSED_KEY,
  SIDEBAR_GROUPS_KEY,
  findNav,
} from "../nav";
import { profileSubtitle, profileTitle } from "../profileLabel";
import type { Dashboard, Profile } from "../types";
import CompletenessBanner from "./CompletenessBanner";
import CreateCategoryModal from "./CreateCategoryModal";
import EmptyProfileGuide from "./EmptyProfileGuide";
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
  const [switcherOpen, setSwitcherOpen] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const switcherRef = useRef<HTMLDivElement | null>(null);
  const location = useLocation();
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

  useEffect(() => {
    function onDocClick(event: MouseEvent) {
      if (!switcherRef.current?.contains(event.target as Node)) setSwitcherOpen(false);
    }
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, []);

  const currentProfile = dash?.current_profile ?? null;
  const currentProfileId = currentProfile?.id ?? null;
  const outletContext = useMemo(
    () => ({
      refreshDash,
      currentProfileId,
      currentProfile,
      profileEpoch,
      openCreateCategory: () => setCreateOpen(true),
    }),
    [currentProfileId, currentProfile, profileEpoch],
  );

  async function switchProfile(id: number) {
    await api.activateProfile(id);
    await refreshDash();
    setProfileEpoch((value) => value + 1);
    setSwitcherOpen(false);
  }

  async function afterCreated(profile: Profile) {
    setCreateOpen(false);
    await api.activateProfile(profile.id);
    await refreshDash();
    setProfileEpoch((value) => value + 1);
  }

  function toggleGroup(id: string) {
    setOpenGroups((prev) => ({ ...prev, [id]: !prev[id] }));
  }

  const currentSubtitle = profileSubtitle(currentProfile);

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
            <div className="category-switcher" ref={switcherRef}>
              <span className="switcher-label">当前品类 / 档案</span>
              <button
                type="button"
                className="switcher-toggle"
                onClick={() => setSwitcherOpen((value) => !value)}
                aria-expanded={switcherOpen}
              >
                <span>
                  <strong>{currentProfile ? profileTitle(currentProfile) : "未选择品类"}</strong>
                  {currentSubtitle ? <em>{currentSubtitle}</em> : null}
                </span>
                <span className="caret">{switcherOpen ? "▴" : "▾"}</span>
              </button>
              {switcherOpen ? (
                <div className="switcher-menu">
                  {profiles.length === 0 ? <div className="switcher-empty">还没有品类</div> : null}
                  {profiles.map((profile) => {
                    const subtitle = profileSubtitle(profile);
                    return (
                      <button
                        type="button"
                        key={profile.id}
                        className={profile.id === currentProfileId ? "active" : ""}
                        onClick={() => switchProfile(profile.id).catch(() => undefined)}
                      >
                        <strong>{profileTitle(profile)}</strong>
                        {subtitle ? <em>{subtitle}</em> : null}
                      </button>
                    );
                  })}
                  <button
                    type="button"
                    className="switcher-create"
                    onClick={() => {
                      setSwitcherOpen(false);
                      setCreateOpen(true);
                    }}
                  >
                    + 新建品类
                  </button>
                </div>
              ) : null}
            </div>
            <button type="button" className="navy topbar-create" onClick={() => setCreateOpen(true)}>
              + 新建品类
            </button>
            <span className="status-chip">AI 模式 {dash?.ai_mode || "A"}</span>
            <NavLink className="status-chip muted-chip" to="/followups">
              待跟进 {dash?.follow_up_due_today ?? 0}
            </NavLink>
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
          {profiles.length === 0 ? (
            <EmptyProfileGuide onCreate={() => setCreateOpen(true)} />
          ) : (
            <CompletenessBanner profileId={currentProfileId} completeness={currentProfile?.completeness} />
          )}
          {profiles.length === 0 && location.pathname !== "/settings" ? null : (
            <Outlet context={outletContext} />
          )}
        </div>
      </div>
      <CreateCategoryModal open={createOpen} onClose={() => setCreateOpen(false)} onCreated={afterCreated} />
    </div>
  );
}
