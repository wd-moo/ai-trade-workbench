type Props = {
  onCreate: () => void;
};

export default function EmptyProfileGuide({ onCreate }: Props) {
  return (
    <div className="card empty">
      <h3>还没有客户画像</h3>
      <p className="muted">
        新增一条客户画像（支持名称留空自动命名，也可用 AI 对话引导生成），即可绑定找客搜索并沉淀关联客户线索。
      </p>
      <div className="btn-row" style={{ justifyContent: "center" }}>
        <button className="primary" type="button" onClick={onCreate}>
          + 新增客户画像
        </button>
      </div>
    </div>
  );
}
