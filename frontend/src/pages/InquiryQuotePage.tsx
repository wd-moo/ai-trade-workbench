import { useEffect, useMemo, useState } from "react";
import { useLocation, useOutletContext } from "react-router-dom";
import { api } from "../api";
import ProfileContextBar from "../components/ProfileContextBar";
import type { CostCalcResult, InquiryOverview, InquiryParsed, QuoteDraft } from "../types";

type Ctx = { currentProfileId?: number | null; profileEpoch?: number };

const COST_FIELDS: { key: string; label: string; type?: string }[] = [
  { key: "product_name", label: "目标产品名称" },
  { key: "quantity", label: "报价数量", type: "number" },
  { key: "moq", label: "MOQ 起订量", type: "number" },
  { key: "purchase_unit_price_cny", label: "采购/出厂单价 CNY", type: "number" },
  { key: "packaging_cny", label: "出口包装费 CNY/件", type: "number" },
  { key: "domestic_transport_cny", label: "国内运输费 CNY/整单", type: "number" },
  { key: "port_charges_cny", label: "报关及港杂费 CNY/整单", type: "number" },
  { key: "other_domestic_cny", label: "其他国内费用 CNY/整单", type: "number" },
  { key: "vat_rate", label: "增值税率（小数）", type: "number" },
  { key: "tax_rebate_rate", label: "出口退税率（小数）", type: "number" },
  { key: "fx_cny_per_usd", label: "汇率（1 USD = ? CNY）", type: "number" },
  { key: "target_profit_rate", label: "目标利润率（小数）", type: "number" },
  { key: "min_margin_rate", label: "最低售价毛利红线（小数）", type: "number" },
  { key: "ocean_freight_amount", label: "海运费金额", type: "number" },
  { key: "insurance_rate", label: "保险费率（小数）", type: "number" },
  { key: "insurance_markup", label: "投保加成", type: "number" },
  { key: "buyer_target_price_usd", label: "买家目标价 USD（反推毛利）", type: "number" },
  { key: "quote_validity_days", label: "报价有效期（天）", type: "number" },
  { key: "payment_terms", label: "付款方式" },
];

function num(value: unknown): string {
  if (value === null || value === undefined || value === "") return "";
  return String(value);
}

function pct(value?: number | null) {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return `${(value * 100).toFixed(2)}%`;
}

export default function InquiryQuotePage() {
  const ctx = useOutletContext<Ctx>();
  const location = useLocation();
  const reviewFocus = location.pathname.startsWith("/quotes");
  const [overview, setOverview] = useState<InquiryOverview | null>(null);
  const [text, setText] = useState("");
  const [parsed, setParsed] = useState<InquiryParsed | null>(null);
  const [inquiryId, setInquiryId] = useState<number | null>(null);
  const [settings, setSettings] = useState<Record<string, unknown>>({});
  const [calc, setCalc] = useState<CostCalcResult | null>(null);
  const [draft, setDraft] = useState<QuoteDraft | null>(null);
  const [replySubject, setReplySubject] = useState("");
  const [replyBody, setReplyBody] = useState("");
  const [confirmReason, setConfirmReason] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  async function load() {
    const data = await api.inquiryOverview();
    setOverview(data);
    setSettings(data.settings || {});
    if (!text && data.sample_inquiry) setText("");
    const latest = data.latest_draft;
    if (latest) selectDraft(latest);
  }

  function selectDraft(item: QuoteDraft) {
    setDraft(item);
    setCalc(item.calc || null);
    setReplySubject(item.reply_subject || "");
    setReplyBody(item.reply_body_en || "");
    setConfirmReason("");
  }

  useEffect(() => {
    load().catch((err: Error) => setError(err.message));
  }, [ctx.currentProfileId, ctx.profileEpoch]);

  const drafts = overview?.drafts || [];
  const profileName = overview?.profile?.name || "未选择客户画像";

  const calcInputs = useMemo(() => ({ ...settings }), [settings]);

  function patchSetting(key: string, value: string) {
    setSettings((prev) => {
      const next = { ...prev };
      if (value === "") next[key] = key === "product_name" || key === "payment_terms" ? "" : null;
      else if (COST_FIELDS.find((field) => field.key === key)?.type === "number") next[key] = Number(value);
      else next[key] = value;
      return next;
    });
  }

  async function fillSample() {
    setError("");
    const sample = overview?.sample_inquiry || (await api.inquiryOverview()).sample_inquiry;
    setText(sample);
  }

  async function parseNow() {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const result = await api.parseInquiry(text);
      setParsed(result.parsed);
      setInquiryId(result.inquiry.id);
      setSettings((prev) => ({
        ...prev,
        quantity: result.parsed.quantity ?? prev.quantity,
        quote_term: result.parsed.incoterm || prev.quote_term,
        buyer_target_price_usd: result.parsed.target_price_usd ?? prev.buyer_target_price_usd,
        product_name: result.parsed.product || prev.product_name,
      }));
      setMessage(`${result.parsed.parse_label || "规则解读"}完成。系统不会自动发信。`);
      const data = await api.inquiryOverview();
      setOverview(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "解读失败");
    } finally {
      setBusy(false);
    }
  }

  async function saveSettings() {
    setBusy(true);
    setError("");
    try {
      const saved = await api.saveInquirySettings(settings);
      setSettings(saved);
      setMessage("当前客户画像的成本参数已保存。");
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setBusy(false);
    }
  }

  async function fillSpecExample() {
    const data = await api.specExampleInputs();
    setSettings((prev) => ({ ...prev, ...data.inputs }));
  }

  async function calculateNow() {
    setBusy(true);
    setError("");
    try {
      const result = await api.calculateInquiryCost(calcInputs);
      setCalc(result);
      if (result.below_margin_floor) {
        setError("测算毛利率低于当前客户画像的最低毛利红线，生成报价后将进入拦截初审。");
      } else {
        setMessage("成本核算已更新。");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "核算失败");
    } finally {
      setBusy(false);
    }
  }

  async function generateNow() {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await api.saveInquirySettings(settings);
      let activeInquiryId = inquiryId;
      let nextInputs = { ...calcInputs };
      if (!activeInquiryId && text.trim()) {
        const parsedResult = await api.parseInquiry(text);
        setParsed(parsedResult.parsed);
        activeInquiryId = parsedResult.inquiry.id;
        setInquiryId(activeInquiryId);
        if (parsedResult.parsed.quantity != null) nextInputs.quantity = parsedResult.parsed.quantity;
        if (parsedResult.parsed.incoterm) nextInputs.quote_term = parsedResult.parsed.incoterm;
        if (parsedResult.parsed.target_price_usd != null) {
          nextInputs.buyer_target_price_usd = parsedResult.parsed.target_price_usd;
        }
        setSettings((prev) => ({ ...prev, ...nextInputs }));
      }
      const result = await api.generateQuote({
        inquiry_id: activeInquiryId,
        text: activeInquiryId ? undefined : text,
        inputs: nextInputs,
      });
      setDraft(result.draft);
      setCalc(result.calc);
      setReplySubject(result.draft.reply_subject || "");
      setReplyBody(result.draft.reply_body_en || "");
      setInquiryId(result.inquiry.id);
      setParsed(result.inquiry.parsed || parsed);
      const data = await api.inquiryOverview();
      setOverview(data);
      setMessage(
        `${result.draft.review_label || "规则初审"}已完成，草稿进入待确认。通过后仍不会自动发信。`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "生成报价失败");
    } finally {
      setBusy(false);
    }
  }

  async function act(kind: "save" | "approve" | "reject") {
    if (!draft) return;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      if (kind === "save") {
        const saved = await api.saveQuoteDraft(draft.id, {
          reply_subject: replySubject,
          reply_body_en: replyBody,
        });
        selectDraft(saved);
        setMessage("草稿已保存并重新初审。");
      }
      if (kind === "approve") {
        const blocked = draft.review_result?.decision === "block";
        if (blocked) {
          const reason = confirmReason.trim();
          if (!reason) {
            setError("该报价初审为拦截。请先改稿清除红线，或填写二次确认原因后再通过。");
            setBusy(false);
            return;
          }
          const ok = window.confirm(`该报价仍为拦截状态。确认原因：${reason}\n通过后仍不会自动发信。是否继续？`);
          if (!ok) {
            setBusy(false);
            return;
          }
          const approved = await api.approveQuoteDraft(draft.id, {
            reply_subject: replySubject,
            reply_body_en: replyBody,
            confirm_blocked: true,
            confirm_reason: reason,
          });
          selectDraft(approved);
        } else {
          const approved = await api.approveQuoteDraft(draft.id, {
            reply_subject: replySubject,
            reply_body_en: replyBody,
          });
          selectDraft(approved);
        }
        setMessage("已人工通过。系统不会发送邮件，可导出 HTML/CSV 后由业务员自行处理。");
      }
      if (kind === "reject") {
        const rejected = await api.rejectQuoteDraft(draft.id);
        selectDraft(rejected);
        setMessage("已驳回该报价草稿。");
      }
      const data = await api.inquiryOverview();
      setOverview(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "操作失败");
    } finally {
      setBusy(false);
    }
  }

  function printQuote(internal = false) {
    if (!draft?.id) return;
    const suffix = internal ? "?internal=true" : "";
    window.open(`/api/v1/inquiries/quotes/${draft.id}/export.html${suffix}`, "_blank");
  }

  return (
    <div>
      <div className="page-head">
        <div>
          <h2>{reviewFocus ? "报价审核台" : "询盘解读与报价"}</h2>
          <p>
            当前客户画像：{profileName}。支持规则解读与可选模型解读，报价和回复必须人工确认。系统不会自动发信。
          </p>
        </div>
        <div className="btn-row">
          <button onClick={() => fillSample().catch((err: Error) => setError(err.message))}>填入示例询盘</button>
          <button className="primary" disabled={busy} onClick={() => generateNow()}>
            生成报价草稿
          </button>
        </div>
      </div>
      {error ? <div className="error">{error}</div> : null}
      {message ? <div className="success">{message}</div> : null}
      <ProfileContextBar />

      <div className="inquiry-grid">
        <div className="card">
          <h3>英文询盘</h3>
          <label className="field">
            <span>粘贴海外买家英文询盘邮件</span>
            <textarea value={text} onChange={(e) => setText(e.target.value)} style={{ minHeight: 220 }} />
          </label>
          <div className="btn-row" style={{ marginTop: 10 }}>
            <button disabled={busy || !text.trim()} onClick={() => parseNow()}>
              解读询盘
            </button>
          </div>
        </div>
        <div className="card">
          <h3>结构化解读 {parsed?.parse_label ? `· ${parsed.parse_label}` : ""}</h3>
          {parsed ? (
            <>
              <p>买家：{parsed.buyer_company || "—"}　{parsed.buyer_country || ""}　{parsed.buyer_email || ""}</p>
              <p>产品：{parsed.product || "—"}　规格：{parsed.specs || "—"}</p>
              <p>
                数量：{parsed.quantity ?? "—"}　术语：{parsed.incoterm || "—"}　目标价：
                {parsed.target_price_usd ?? "—"}　交期：{parsed.lead_time || "—"}
              </p>
              <p>认证/包装：{parsed.certifications || "—"}　{parsed.packaging || ""}</p>
              <p className="muted">{parsed.moq_check?.detail}</p>
              <div>
                {(parsed.risks || []).map((risk) => (
                  <span className="tag conflict" key={risk.code}>
                    {risk.label}
                  </span>
                ))}
              </div>
              {(parsed.missing_fields || []).length ? (
                <p className="muted">缺失：{(parsed.missing_fields || []).join("、")}</p>
              ) : null}
            </>
          ) : (
            <p className="muted">解读后将显示买家、数量、术语、目标价和风险红线。</p>
          )}
        </div>
      </div>

      <div className="card">
        <h3>客户画像成本参数与实时核算</h3>
        <p className="muted">采购成本、退税率和毛利红线按当前客户画像独立保存，切换画像后互不影响。</p>
        <div className="grid-3">
          {COST_FIELDS.map((field) => (
            <label className="field" key={field.key}>
              <span>{field.label}</span>
              <input
                type={field.type || "text"}
                step="any"
                value={num(settings[field.key])}
                onChange={(e) => patchSetting(field.key, e.target.value)}
              />
            </label>
          ))}
          <label className="field">
            <span>采购价是否含增值税</span>
            <select
              value={settings.purchase_includes_vat ? "1" : "0"}
              onChange={(e) => setSettings((prev) => ({ ...prev, purchase_includes_vat: e.target.value === "1" }))}
            >
              <option value="1">含税</option>
              <option value="0">不含税</option>
            </select>
          </label>
          <label className="field">
            <span>是否计入出口退税</span>
            <select
              value={settings.include_tax_rebate ? "1" : "0"}
              onChange={(e) => setSettings((prev) => ({ ...prev, include_tax_rebate: e.target.value === "1" }))}
            >
              <option value="0">否</option>
              <option value="1">是</option>
            </select>
          </label>
          <label className="field">
            <span>利润率口径</span>
            <select
              value={String(settings.profit_mode || "markup")}
              onChange={(e) => setSettings((prev) => ({ ...prev, profit_mode: e.target.value }))}
            >
              <option value="markup">成本加成</option>
              <option value="margin">售价毛利</option>
            </select>
          </label>
          <label className="field">
            <span>本单报价术语</span>
            <select
              value={String(settings.quote_term || parsed?.incoterm || "FOB")}
              onChange={(e) => setSettings((prev) => ({ ...prev, quote_term: e.target.value }))}
            >
              <option value="EXW">EXW</option>
              <option value="FOB">FOB</option>
              <option value="CFR">CFR</option>
              <option value="CIF">CIF</option>
            </select>
          </label>
        </div>
        <div className="btn-row" style={{ marginTop: 12 }}>
          <button disabled={busy} onClick={() => saveSettings()}>
            保存成本参数
          </button>
          <button disabled={busy} onClick={() => fillSpecExample().catch((err: Error) => setError(err.message))}>
            填入公式示例数字
          </button>
          <button className="primary" disabled={busy} onClick={() => calculateNow()}>
            实时核算
          </button>
        </div>
      </div>

      {calc ? (
        <div className="card">
          <h3>EXW / FOB / CFR / CIF 结果</h3>
          {calc.below_margin_floor ? (
            <div className="margin-alert">
              低毛利红线告警：测算售价毛利率 {pct(calc.reverse?.sales_margin ?? calc.order.sales_margin)}，低于红线{" "}
              {pct(calc.min_margin_rate)}。
            </div>
          ) : null}
          <table className="table">
            <thead>
              <tr>
                <th>术语</th>
                <th>对外报价 USD</th>
                <th>保本价 USD</th>
                <th>整单金额 USD</th>
              </tr>
            </thead>
            <tbody>
              {["EXW", "FOB", "CFR", "CIF"].map((term) => (
                <tr key={term}>
                  <td>{term}</td>
                  <td>{calc.quoted_usd[term]?.toFixed(2)}</td>
                  <td>{calc.breakeven_usd[term]?.toFixed(2)}</td>
                  <td>{calc.order_amount_usd[term]?.toFixed(2)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p>
            本单 {calc.quote_term} 单价 {calc.quoted_unit_usd.toFixed(2)} USD　整单利润 {calc.order.profit_cny.toFixed(2)}{" "}
            CNY　售价毛利率 {pct(calc.order.sales_margin)}　成本加成率 {pct(calc.order.markup_rate)}
          </p>
          {calc.reverse ? (
            <p>
              按买家目标价 {calc.reverse.target_price_usd} USD 反推：售价毛利率 {pct(calc.reverse.sales_margin)}，利润{" "}
              {calc.reverse.profit_cny.toFixed(2)} CNY
            </p>
          ) : null}
          {(calc.warnings || []).map((item) => (
            <span className="tag warn" key={item}>
              {item}
            </span>
          ))}
        </div>
      ) : null}

      <div className="review-layout">
        <div className="card review-list">
          <h3>报价审核队列</h3>
          {drafts.map((item) => (
            <button
              key={item.id}
              className={item.id === draft?.id ? "active" : ""}
              onClick={() => selectDraft(item)}
            >
              <strong>
                #{item.id} {String(item.quote?.product || "报价草稿")}
              </strong>
              <span>
                {item.review_result?.decision || "未初审"} · {item.status} · {item.review_label || "规则初审"}
              </span>
            </button>
          ))}
          {drafts.length === 0 ? <p className="muted">还没有报价草稿。</p> : null}
        </div>
        {draft ? (
          <div className="card">
            <h3>报价单与英文回复草稿</h3>
            <div className={`conflict-box ${draft.review_result?.decision === "block" ? "danger-box" : ""}`}>
              <strong>
                {draft.review_label || draft.review_result?.review_label || "规则初审"}：
                {draft.review_result?.summary || "尚未初审"}
              </strong>
              <div>
                {(draft.review_result?.flags || []).map((flag) => (
                  <span className="tag conflict" key={flag.code + flag.label}>
                    {flag.label}
                  </span>
                ))}
              </div>
              <p className="muted">报价任务 requires_human_gate = true，必须人工确认。通过后绝不自动发信。</p>
            </div>
            {draft.status !== "approved" ? (
              <div className="margin-alert">
                {draft.status === "rejected"
                  ? "已驳回：当前内容仅供内部查看，不能对外导出。"
                  : draft.review_result?.decision === "block"
                    ? "已拦截：当前内容仅供内部查看，不能对外导出。"
                    : "未审核：当前内容仅供内部查看，不能对外导出。"}
              </div>
            ) : null}
            <div className="quote-preview">
              {[
                `Seller: ${draft.quote?.seller || ""}`,
                `Buyer: ${draft.quote?.buyer || ""}`,
                `Product: ${draft.quote?.product || ""}`,
                `Quantity: ${draft.quote?.quantity || ""}`,
                `MOQ: ${draft.quote?.moq || ""}`,
                `Incoterm: ${draft.quote?.incoterm || ""}`,
                `Unit price USD: ${draft.quote?.unit_price_usd || ""}`,
                `Total USD: ${draft.quote?.total_usd || ""}`,
                `Payment: ${draft.quote?.payment_terms || ""}`,
                `Valid until: ${draft.quote?.valid_until || ""}`,
              ].join("\n")}
            </div>
            <p>
              术语 {String(draft.quote?.incoterm || "")}　单价 USD {String(draft.quote?.unit_price_usd || "")}　合计 USD{" "}
              {String(draft.quote?.total_usd || "")}　有效期 {String(draft.quote?.valid_until || "")}
            </p>
            <label className="field">
              <span>英文回复主题</span>
              <input value={replySubject} onChange={(e) => setReplySubject(e.target.value)} />
            </label>
            <label className="field" style={{ marginTop: 10 }}>
              <span>英文询盘回复草稿</span>
              <textarea value={replyBody} onChange={(e) => setReplyBody(e.target.value)} style={{ minHeight: 180 }} />
            </label>
            {draft.status === "approved" ? (
              <>
                <p className="muted" style={{ marginTop: 12 }}>
                  当前状态：已人工通过。系统不会发送邮件。改稿后会退回待审核。
                </p>
                <div className="btn-row" style={{ marginTop: 12 }}>
                  <button disabled={busy} onClick={() => act("save")}>
                    改稿并退回待审核
                  </button>
                  <button disabled={busy} onClick={() => printQuote(false)}>
                    打印 HTML
                  </button>
                  <button
                    disabled={busy}
                    onClick={() => api.exportQuoteCsv(draft.id, false).catch((err: Error) => setError(err.message))}
                  >
                    导出 CSV
                  </button>
                </div>
              </>
            ) : draft.status === "rejected" ? (
              <>
                <p className="muted" style={{ marginTop: 12 }}>
                  当前状态：已驳回。系统不会发送邮件。改稿保存后会重新进入审核，不能直接通过。
                </p>
                <div className="btn-row" style={{ marginTop: 12 }}>
                  <button disabled={busy} onClick={() => act("save")}>
                    改稿并重新审核
                  </button>
                  <button disabled={busy} onClick={() => printQuote(true)}>
                    内部预览（已驳回）
                  </button>
                </div>
              </>
            ) : (
              <>
                {draft.review_result?.decision === "block" ? (
                  <label className="field" style={{ marginTop: 10 }}>
                    <span>拦截草稿二次确认原因</span>
                    <input
                      value={confirmReason}
                      onChange={(e) => setConfirmReason(e.target.value)}
                      placeholder="如需强行通过，请写明人工确认原因"
                    />
                  </label>
                ) : null}
                <div className="btn-row" style={{ marginTop: 12 }}>
                  <button disabled={busy} onClick={() => act("save")}>
                    微调保存
                  </button>
                  <button className="primary" disabled={busy} onClick={() => act("approve")}>
                    {draft.review_result?.decision === "block" ? "二次确认后通过" : "一键通过"}
                  </button>
                  <button className="danger" disabled={busy} onClick={() => act("reject")}>
                    驳回
                  </button>
                  <button disabled={busy} onClick={() => printQuote(true)}>
                    {draft.review_result?.decision === "block" ? "内部预览（已拦截）" : "内部预览（未审核）"}
                  </button>
                </div>
              </>
            )}
          </div>
        ) : (
          <div className="card">
            <p className="muted">生成报价后，可在此预览、初审、通过或驳回。</p>
          </div>
        )}
      </div>
    </div>
  );
}
