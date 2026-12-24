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
          <p>海鱼 MVP A 线：按产品档案跑通抓取、清洗、背调、开发信、初审和人工确认。系统不会自动发信。</p>
        </div>
      </div>
      {error ? <div className="error">{error}</div> : null}
      <div className="stat-grid">
        <div className="stat-card">
          <span>当前品类 / 档案</span>
          <strong>{dash?.current_profile?.name || "未选择"}</strong>
        </div>
        <div className="stat-card">
          <span>档案数量</span>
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
            获客流水线
          </Link>
          <Link className="btn" to="/review">
            待确认开发信
          </Link>
          <Link className="btn" to="/followups">
            跟进排期工作台
          </Link>
          <Link className="btn" to="/profiles">
            产品档案与买家画像
          </Link>
          <Link className="btn" to="/settings">
            系统设置
          </Link>
        </div>
      </div>
      <div className="card">
        <h3>合规提示</h3>
        <p className="muted">
          {dash?.compliance.note || "系统不提供任何自动发邮件或发消息功能，对外内容须由用户本人审核后自行发出。"}
        </p>
      </div>
    </div>
  );
}
