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
    if (!name) {
      setError("请填写品类 / 产品名称");
      return;
    }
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
      const created = await api.createProfile({
        name,
        company_name: form.company_name.trim(),
        website: form.website.trim(),
        sender_signature: form.sender_signature.trim(),
        keywords: keywords.length ? { [name]: keywords } : {},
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
        <h3 id="create-category-title">新建品类</h3>
        <p className="muted">只需填写品类或产品名称，就可以马上切换并开始找客。其余信息可稍后补全。</p>
        {error ? <div className="error">{error}</div> : null}
        <label className="field">
          <span>品类 / 产品名称</span>
          <input
            value={form.name}
            onChange={(event) => patch("name", event.target.value)}
            placeholder="例如：充气划艇、不锈钢保温杯"
            autoFocus
          />
        </label>
        <button type="button" className="linkish" onClick={() => setMore((value) => !value)}>
          {more ? "收起选填信息" : "更多选填信息"}
        </button>
        {more ? (
          <div className="grid-2" style={{ marginTop: 12 }}>
            <label className="field">
              <span>产品英文关键词</span>
              <input
                value={form.keywords}
                onChange={(event) => patch("keywords", event.target.value)}
                placeholder="不填时用品类名称兜底"
              />
            </label>
            <label className="field">
              <span>公司名称</span>
              <input value={form.company_name} onChange={(event) => patch("company_name", event.target.value)} />
            </label>
            <label className="field">
              <span>官网</span>
              <input value={form.website} onChange={(event) => patch("website", event.target.value)} />
            </label>
            <label className="field">
              <span>目标市场</span>
              <input
                value={form.target_markets}
                onChange={(event) => patch("target_markets", event.target.value)}
                placeholder="例如：United States, Germany"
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
            {busy ? "创建中…" : "创建并切换"}
          </button>
          <button type="button" onClick={onClose} disabled={busy}>
            取消
          </button>
        </div>
      </div>
    </div>
  );
}
