type Props = {
  onCreate: () => void;
};

export default function EmptyProfileGuide({ onCreate }: Props) {
  return (
    <div className="card empty">
      <h3>还没有可用品类</h3>
      <p className="muted">新建一个品类名称后，就可以搜索客户、导入线索并生成开发信草稿。公司名和官网都可以稍后补。</p>
      <div className="btn-row" style={{ justifyContent: "center" }}>
        <button className="primary" type="button" onClick={onCreate}>
          + 新建品类
        </button>
      </div>
    </div>
  );
}
