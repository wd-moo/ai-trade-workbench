import { useEffect, useMemo, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { api } from "../api";
import {
  NAV_GROUPS,
  SIDEBAR_COLLAPSED_KEY,
  SIDEBAR_GROUPS_KEY,
  filterNavGroups,
  findNav,
} from "../nav";
import type { Dashboard, Profile, RobotStatus } from "../types";
import CompletenessBanner from "./CompletenessBanner";
import CreateCategoryModal from "./CreateCategoryModal";
import Icon from "./Icons";
import RobotDrawer from "./RobotDrawer";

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
  const [enabledModules, setEnabledModules] = useState<Record<string, boolean> | null>(null);
  const [robotStatus, setRobotStatus] = useState<RobotStatus | null>(null);
  const [robotOpen, setRobotOpen] = useState(false);
  const [collapsed, setCollapsed] = useState(readCollapsed);
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>(readOpenGroups);
  const [profileEpoch, setProfileEpoch] = useState(0);
  const [createOpen, setCreateOpen] = useState(false);
  const location = useLocation();
  const navigate = useNavigate();

  const visibleNavGroups = useMemo(() => filterNavGroups(enabledModules), [enabledModules]);
  const currentNav = findNav(location.pathname, visibleNavGroups) || findNav(location.pathname);

  async function refreshModules() {
    try {
      const res = await api.getModules();
      setEnabledModules(res.enabled_map);
    } catch {
      /* ignore */
    }
  }

  async function refreshRobot() {
    try {
      const st = await api.robotStatus();
      setRobotStatus(st);
    } catch {
      /* ignore */
    }
  }

  async function refreshDash() {
    const [nextDash, list] = await Promise.all([api.dashboard(), api.listProfiles()]);
    setDash(nextDash);
    setProfiles(list.items);
  }

  useEffect(() => {
    refreshModules();
    refreshRobot();
  }, []);

  useEffect(() => {
    function onModulesUpdated() {
      refreshModules();
    }
    function onOpenRobot() {
      refreshRobot();
      setRobotOpen(true);
    }
    window.addEventListener("haiyu:modules-updated", onModulesUpdated);
    window.addEventListener("haiyu:open-robot", onOpenRobot);
    return () => {
      window.removeEventListener("haiyu:modules-updated", onModulesUpdated);
      window.removeEventListener("haiyu:open-robot", onOpenRobot);
    };
  }, []);

  useEffect(() => {
    const timer = window.setInterval(() => {
      refreshRobot();
    }, 10000);
    return () => window.clearInterval(timer);
  }, []);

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

  const currentProfile = dash?.current_profile ?? null;
  const currentProfileId = currentProfile?.id ?? null;

  async function switchProfile(id: number) {
    await api.activateProfile(id);
    await refreshDash();
    setProfileEpoch((value) => value + 1);
  }

  async function afterCreated(profile: Profile) {
    setCreateOpen(false);
    await api.activateProfile(profile.id);
    await refreshDash();
    setProfileEpoch((value) => value + 1);
  }

  function openCreateProfileDrawer() {
    if (location.pathname === "/pipeline") {
      navigate("/pipeline?tab=profiles&create=1");
    } else {
      setCreateOpen(true);
    }
  }

  const outletContext = useMemo(
    () => ({
      refreshDash,
      refreshModules,
      refreshRobot,
      openRobotPanel: () => setRobotOpen(true),
      enabledModules,
      currentProfileId,
      currentProfile,
      profileEpoch,
      profiles,
      switchProfile,
      openCreateCategory: openCreateProfileDrawer,
    }),
    [currentProfileId, currentProfile, profileEpoch, profiles, enabledModules, location.pathname],
  );

  function toggleGroup(id: string) {
    setOpenGroups((prev) => ({ ...prev, [id]: !prev[id] }));
  }

  const robotIsAlert = Boolean(
    robotStatus?.is_alert ||
      robotStatus?.needs_human ||
      (robotStatus?.pending_interventions_count ?? 0) > 0,
  );
  const robotIsRunning = robotStatus?.status === "running" && !robotIsAlert;
  const robotDotClass = robotIsAlert
    ? "alert"
    : robotIsRunning
      ? "running"
      : robotStatus?.status === "paused"
        ? "paused"
        : "";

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
          {visibleNavGroups.map((group) => {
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
                        {!collapsed && item.stage ? (
                          <span className="nav-stage">{item.stage}</span>
                        ) : null}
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
            <button
              type="button"
              className={`robot-topbar-btn ${
                robotIsAlert ? "is-alert" : robotIsRunning ? "is-running" : ""
              }`}
              onClick={() => setRobotOpen(true)}
              title="打开 AI 机器人自动运行与工作日报面板"
            >
              <span className={`robot-dot ${robotDotClass}`} />
              <Icon name="robot" />
              <span>
                AI 机器人
                {robotIsAlert
                  ? ` · 需人工介入(${robotStatus?.pending_interventions_count || 1})`
                  : robotIsRunning
                    ? " · 运行中"
                    : ""}
              </span>
            </button>
            <span className="status-chip">AI 模式 {dash?.ai_mode || "A"}</span>
            {enabledModules?.followups !== false ? (
              <NavLink className="status-chip muted-chip" to="/followups">
                待跟进 {dash?.follow_up_due_today ?? 0}
              </NavLink>
            ) : null}
          </div>
        </header>

        <div className="console-content">
          {dash?.data_dir_ephemeral ? (
            <div className="flash-bar">
              <div className="error">当前数据保存在临时目录，重启后会丢失</div>
            </div>
          ) : null}
          {profiles.length === 0 ? (
            <div className="soft-hint muted">
              还没有客户画像，可直接去「找客户」输入关键词开始，或
              <button
                type="button"
                className="link-btn"
                onClick={() => navigate("/pipeline?tab=profiles&create=1")}
              >
                新增客户画像
              </button>
              （支持 AI 对话一键生成）。
            </div>
          ) : (
            <CompletenessBanner
              profileId={currentProfileId}
              completeness={currentProfile?.completeness}
            />
          )}
          <Outlet context={outletContext} />
        </div>
      </div>

      <CreateCategoryModal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        onCreated={afterCreated}
      />
      <RobotDrawer
        open={robotOpen}
        onClose={() => setRobotOpen(false)}
        profiles={profiles}
        initialStatus={robotStatus}
        onStatusChange={setRobotStatus}
      />
    </div>
  );
}
