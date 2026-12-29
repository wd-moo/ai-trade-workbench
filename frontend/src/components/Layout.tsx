import { useEffect, useMemo, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { api } from "../api";
import {
  AI_AUTO_MODE_LABEL,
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
  const [peerReviewCount, setPeerReviewCount] = useState(0);
  const [robotOpen, setRobotOpen] = useState(false);
  const [robotFullscreen, setRobotFullscreen] = useState(false);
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
      const [st, peers] = await Promise.all([
        api.robotStatus(),
        api.peerReviewQueue().catch(() => ({ items: [], auto_send: false })),
      ]);
      setRobotStatus(st);
      setPeerReviewCount(peers.items?.length || 0);
    } catch {
      /* ignore */
    }
  }

  async function refreshDash() {
    const [nextDash, list] = await Promise.all([api.dashboard(), api.listProfiles()]);
    setDash(nextDash);
    setProfiles(list.items);
  }

  function openAutoMode(fullscreen = false) {
    setRobotFullscreen(fullscreen);
    setRobotOpen(true);
    refreshRobot();
  }

  useEffect(() => {
    refreshModules();
    refreshRobot();
  }, []);

  useEffect(() => {
    function onModulesUpdated() {
      refreshModules();
    }
    function onOpenRobot(event: Event) {
      const custom = event as CustomEvent<{ fullscreen?: boolean }>;
      openAutoMode(Boolean(custom.detail?.fullscreen));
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
    navigate("/pipeline?tab=profiles&create=1");
  }

  const outletContext = useMemo(
    () => ({
      refreshDash,
      refreshModules,
      refreshRobot,
      openRobotPanel: (fullscreen = false) => openAutoMode(fullscreen),
      robotStatus,
      peerReviewCount,
      enabledModules,
      currentProfileId,
      currentProfile,
      profileEpoch,
      profiles,
      switchProfile,
      openCreateCategory: openCreateProfileDrawer,
    }),
    [
      currentProfileId,
      currentProfile,
      profileEpoch,
      profiles,
      enabledModules,
      robotStatus,
      peerReviewCount,
      location.pathname,
    ],
  );

  function toggleGroup(id: string) {
    setOpenGroups((prev) => ({ ...prev, [id]: !prev[id] }));
  }

  const alertCount = (robotStatus?.pending_interventions_count ?? 0) + peerReviewCount;
  const robotIsAlert = Boolean(
    robotStatus?.is_alert || robotStatus?.needs_human || alertCount > 0,
  );
  const robotIsRunning = robotStatus?.status === "running" && !robotIsAlert;
  const robotDotClass = robotIsAlert
    ? "alert"
    : robotIsRunning
      ? "running"
      : robotStatus?.status === "paused"
        ? "paused"
        : "";

  const displayAiMode = dash?.ai_mode_code || (dash?.ai_mode === "local_cli" ? "C" : dash?.ai_mode) || "A";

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
                  ? group.items.map((item) => {
                      if (item.action === "ai_auto_mode") {
                        return (
                          <button
                            key={item.to}
                            type="button"
                            className={`nav-item ${robotOpen && robotFullscreen ? "active" : ""}`}
                            style={{
                              width: "calc(100% - 16px)",
                              border: 0,
                              background:
                                robotOpen && robotFullscreen ? "var(--brand-soft)" : undefined,
                              justifyContent: collapsed ? "center" : "flex-start",
                              textAlign: "left",
                            }}
                            title={`${AI_AUTO_MODE_LABEL}（一键进入纯黑全屏视图）`}
                            onClick={() => openAutoMode(true)}
                          >
                            <Icon name={item.icon} />
                            {!collapsed ? (
                              <>
                                <span className="nav-label">{item.label}</span>
                                <span className={`robot-dot ${robotDotClass}`} />
                              </>
                            ) : null}
                          </button>
                        );
                      }
                      return (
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
                      );
                    })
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
              onClick={() => openAutoMode(true)}
              title="一键进入 AI 自动模式纯黑全屏科技视图"
            >
              <span className={`robot-dot ${robotDotClass}`} />
              <Icon name="robot" />
              <span>
                {AI_AUTO_MODE_LABEL}
                {robotIsAlert
                  ? ` · 需人工介入(${alertCount || 1})`
                  : robotIsRunning
                    ? " · 运行中"
                    : ""}
              </span>
            </button>
            <button
              type="button"
              className="robot-topbar-btn"
              onClick={() => openAutoMode(false)}
              title="打开 AI 自动模式运行参数与每日报告抽屉"
              style={{ padding: "0 8px", fontWeight: 500 }}
            >
              <span>参数 / 日报</span>
            </button>
            <span className="status-chip">AI 模式 {displayAiMode}</span>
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
        fullscreen={robotFullscreen}
        onFullscreenChange={setRobotFullscreen}
        onClose={() => {
          setRobotOpen(false);
          setRobotFullscreen(false);
        }}
        profiles={profiles}
        initialStatus={robotStatus}
        onStatusChange={(st) => {
          setRobotStatus(st);
          refreshRobot();
        }}
      />
    </div>
  );
}
