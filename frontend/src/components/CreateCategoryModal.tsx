import { useState } from "react";
import { api } from "../api";
import type { Profile, TargetMarket } from "../types";

type Props = {
  open: boolean;
  onClose: () => void;
  onCreated: (profile: Profile) => void;
};

const emptyForm = {
  name: "",
  product_zh: "",
  keywords: "",
  company_name: "",
  website: "",
  target_markets: "",
  sender_signature: "",
};

export default function CreateCategoryModal({ open, onClose, onCreated }: Props) {
  const [form, setForm] = useState(emptyForm);
  const [more, setMore] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  if (!open) return null;

  function patch<K extends keyof typeof emptyForm>(key: K, value: string) {
    setForm((prev) => ({ ...prev, [key]: value }));
  }

  async function submit() {
    const name = form.name.trim();
    const prod = form.product_zh.trim();
    setBusy(true);
    setError("");
    try {
      const keywords = form.keywords
        .split(/[,，]/)
        .map((item) => item.trim())
        .filter(Boolean);
      const target_markets: TargetMarket[] = form.target_markets
        .split(/[,，]/)
        .map((item) => item.trim())
        .filter(Boolean)
        .map((market, index) => ({ market, priority: index + 1 }));
      const bucket = prod || name || "Core Product";
      const created = await api.createProfile({
        name: name || undefined,
        target_product: prod || undefined,
        product_lines: prod ? [{ name: prod, zh: prod }] : [],
        company_name: form.company_name.trim(),
        website: form.website.trim(),
        sender_signature: form.sender_signature.trim(),
        keywords: keywords.length ? { [bucket]: keywords } : {},
        target_markets,
      });
      setForm(emptyForm);
      setMore(false);
      onCreated(created);
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="modal-backdrop" role="presentation" onClick={onClose}>
      <div
        className="modal-card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="create-category-title"
        onClick={(event) => event.stopPropagation()}
      >
        <h3 id="create-category-title">新增客户画像</h3>
        <p className="muted">
          填写目标产品与市场即可快速新建客户画像；画像名称可留空由系统自动生成。完整 AI 对话引导可在「找客户 → 客户画像」抽屉中使用。
        </p>
        {error ? <div className="error">{error}</div> : null}
        <div className="grid-2">
          <label className="field">
            <span>客户画像名称（可留空自动命名）</span>
            <input
              value={form.name}
              onChange={(event) => patch("name", event.target.value)}
              placeholder="例如：北美户外照明批发商"
              autoFocus
            />
          </label>
          <label className="field">
            <span>主打出口产品</span>
            <input
              value={form.product_zh}
              onChange={(event) => patch("product_zh", event.target.value)}
              placeholder="例如：不锈钢保温杯、户外太阳能灯"
            />
          </label>
        </div>
        <button type="button" className="linkish" onClick={() => setMore((value) => !value)}>
          {more ? "收起选填信息" : "更多选填信息"}
        </button>
        {more ? (
          <div className="grid-2" style={{ marginTop: 12 }}>
            <label className="field">
              <span>英文搜索关键词</span>
              <input
                value={form.keywords}
                onChange={(event) => patch("keywords", event.target.value)}
                placeholder="例如：solar garden light importer"
              />
            </label>
            <label className="field">
              <span>目标国家 / 地区</span>
              <input
                value={form.target_markets}
                onChange={(event) => patch("target_markets", event.target.value)}
                placeholder="例如：United States, Germany"
              />
            </label>
            <label className="field">
              <span>对外署名公司名</span>
              <input
                value={form.company_name}
                onChange={(event) => patch("company_name", event.target.value)}
              />
            </label>
            <label className="field">
              <span>企业官网</span>
              <input
                value={form.website}
                onChange={(event) => patch("website", event.target.value)}
              />
            </label>
            <label className="field">
              <span>发件署名</span>
              <input
                value={form.sender_signature}
                onChange={(event) => patch("sender_signature", event.target.value)}
              />
            </label>
          </div>
        ) : null}
        <div className="btn-row" style={{ marginTop: 16 }}>
          <button className="primary" disabled={busy} onClick={() => submit()}>
            {busy ? "保存中…" : "保存并启用"}
          </button>
          <button type="button" onClick={onClose} disabled={busy}>
            取消
          </button>
        </div>
      </div>
    </div>
  );
}
