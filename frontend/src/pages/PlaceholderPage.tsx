export default function PlaceholderPage({
  title,
  milestone,
  summary,
}: {
  title: string;
  milestone: string;
  summary: string;
}) {
  return (
    <div className="card placeholder">
      <div className="page-head">
        <div>
          <h2>{title}</h2>
          <p>{summary}</p>
        </div>
        <span className="tag">{milestone} 即将交付</span>
      </div>
      <p className="muted">
        左侧导航已预留该页面。当前里程碑请先完成产品建档、买家画像与设置。系统全程不提供自动发邮件或发消息功能。
      </p>
    </div>
  );
}
