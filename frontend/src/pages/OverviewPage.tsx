import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import type { Dashboard } from "../types";

export default function OverviewPage() {
  const [dash, setDash] = useState<Dashboard | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api.dashboard().then(setDash).catch((err: Error) => setError(err.message));
  }, []);

  return (
    <div>
      <div className="page-head">
        <div>
          <h2>工作台概览</h2>
          <p>
            围绕「客户画像」对齐目标产品与海外买家线索，串联多源找客、三级去重合并、官网清洗背调、开发信草稿审核与客户管理漏斗。全程零自动发信。
          </p>
        </div>
      </div>
      {error ? <div className="error">{error}</div> : null}
      <div className="stat-grid">
        <div className="stat-card">
          <span>当前默认客户画像</span>
          <strong>{dash?.current_profile?.name || "未选择"}</strong>
        </div>
        <div className="stat-card">
          <span>客户画像总数</span>
          <strong>{dash?.profile_count ?? 0}</strong>
        </div>
        <div className="stat-card">
          <span>今日应跟进（含逾期）</span>
          <strong>{dash?.follow_up_due_today ?? 0}</strong>
        </div>
        <div className="stat-card">
          <span>AI 模式</span>
          <strong>模式 {dash?.ai_mode || "A"}</strong>
        </div>
      </div>
      <div className="card">
        <h3>快捷入口</h3>
        <div className="btn-row">
          <Link className="btn primary" to="/pipeline">
            找客户
          </Link>
          <Link className="btn" to="/pipeline?tab=profiles">
            客户画像
          </Link>
          <Link className="btn" to="/crm">
            客户管理
          </Link>
          <Link className="btn" to="/review">
            开发信
          </Link>
          <Link className="btn" to="/followups">
            跟进排期工作台
          </Link>
          <Link className="btn" to="/settings">
            系统设置
          </Link>
        </div>
      </div>
      <div className="card">
        <h3>合规与安全门禁</h3>
        <p className="muted">
          {dash?.compliance.note ||
            "系统严格保持 auto_send = false / requires_human_gate = true，不提供任何自动发邮件或发消息功能，所有对外内容须由业务员人工确认后自行发出。"}
        </p>
      </div>
    </div>
  );
}
