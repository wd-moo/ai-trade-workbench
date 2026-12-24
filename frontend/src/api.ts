async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
    ...init,
  });
  if (!response.ok) {
    let message = `请求失败（${response.status}）`;
    try {
      const data = await response.json();
      if (typeof data.detail === "string") message = data.detail;
      else if (data.detail?.message) {
        message = data.detail.message;
        if (data.detail.details?.errors) {
          message += "\n" + data.detail.details.errors.join("\n");
        }
      }
    } catch {
      /* ignore */
    }
    throw new Error(message);
  }
  if (response.status === 204) return undefined as T;
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    return (await response.json()) as T;
  }
  return (await response.blob()) as T;
}

export const api = {
  dashboard: () => request<import("./types").Dashboard>("/api/v1/dashboard"),
  listProfiles: () =>
    request<{ items: import("./types").Profile[]; current_profile_id: number | null }>(
      "/api/v1/profiles",
    ),
  getProfile: (id: number) => request<import("./types").Profile>(`/api/v1/profiles/${id}`),
  createProfile: (payload: Partial<import("./types").Profile>) =>
    request<import("./types").Profile>("/api/v1/profiles", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateProfile: (id: number, payload: Partial<import("./types").Profile>) =>
    request<import("./types").Profile>(`/api/v1/profiles/${id}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteProfile: (id: number) =>
    request<{ ok: boolean }>(`/api/v1/profiles/${id}`, { method: "DELETE" }),
  activateProfile: (id: number) =>
    request<{ ok: boolean }>(`/api/v1/profiles/${id}/activate`, { method: "POST" }),
  importBaoyang: () =>
    request<{ action: string; profile: import("./types").Profile; conflict_items: unknown[] }>(
      "/api/v1/profiles/import-seed/baoyang",
      { method: "POST", body: JSON.stringify({ overwrite: true }) },
    ),
  getSettings: () => request<import("./types").Settings>("/api/v1/settings"),
  saveSettings: (payload: Record<string, unknown>) =>
    request<import("./types").Settings>("/api/v1/settings", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  listTemplates: () =>
    request<{ items: import("./types").PromptTemplate[] }>("/api/v1/prompt-templates"),
  saveTemplate: (code: string, body: string) =>
    request<import("./types").PromptTemplate>(`/api/v1/prompt-templates/${code}`, {
      method: "PUT",
      body: JSON.stringify({ body }),
    }),
  resetTemplates: () =>
    request<{ ok: boolean }>("/api/v1/prompt-templates/reset", { method: "POST" }),
  prepareNode: (node: string, payload: Record<string, unknown>) =>
    request<import("./types").PrepareResult>(`/api/v1/ai-nodes/${node}/prepare`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  applyNode: (node: string, payload: Record<string, unknown>) =>
    request<{ ok: boolean; applied: { profile?: import("./types").Profile } }>(
      `/api/v1/ai-nodes/${node}/apply`,
      { method: "POST", body: JSON.stringify(payload) },
    ),
  executeNode: (node: string, payload: Record<string, unknown>) =>
    request<{ ok: boolean; applied: { profile?: import("./types").Profile } }>(
      `/api/v1/ai-nodes/${node}/execute`,
      { method: "POST", body: JSON.stringify(payload) },
    ),
  pipelineOverview: (runId?: string) =>
    request<import("./types").PipelineOverview>(
      runId ? `/api/v1/pipeline/overview?run_id=${encodeURIComponent(runId)}` : "/api/v1/pipeline/overview",
    ),
  runPipeline: (payload: Record<string, unknown>) =>
    request<{ stats: import("./types").PipelineStats; run: import("./types").WorkflowRun }>(
      "/api/v1/pipeline/run",
      { method: "POST", body: JSON.stringify(payload) },
    ),
  resumePipeline: (runId: string) =>
    request<{ stats: import("./types").PipelineStats }>(`/api/v1/pipeline/runs/${runId}/resume`, {
      method: "POST",
    }),
  loadTrial: () => request<{ ok: boolean }>("/api/v1/pipeline/load-trial", { method: "POST" }),
  listLeads: () => request<{ items: import("./types").Lead[] }>("/api/v1/leads"),
  reviewQueue: () =>
    request<{ items: import("./types").ReviewItem[]; auto_send: boolean; review_label?: string }>("/api/v1/review-queue"),
  saveDraft: (draftId: number, payload: Record<string, unknown>) =>
    request<import("./types").ReviewItem>(`/api/v1/review-queue/${draftId}/save`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  approveDraft: (draftId: number, payload: Record<string, unknown>) =>
    request<import("./types").ReviewItem>(`/api/v1/review-queue/${draftId}/approve`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  rejectDraft: (draftId: number) =>
    request<import("./types").ReviewItem>(`/api/v1/review-queue/${draftId}/reject`, { method: "POST" }),
  exportReviewCsv: async () => {
    const response = await fetch("/api/v1/review-queue/export.csv");
    if (!response.ok) throw new Error("CSV 导出失败");
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "haiyu-review-queue.csv";
    a.click();
    URL.revokeObjectURL(url);
  },
  inquiryOverview: () => request<import("./types").InquiryOverview>("/api/v1/inquiries/overview"),
  saveInquirySettings: (settings: Record<string, unknown>) =>
    request<Record<string, unknown>>("/api/v1/inquiries/settings", {
      method: "PUT",
      body: JSON.stringify({ settings }),
    }),
  parseInquiry: (text: string) =>
    request<import("./types").InquiryParseResult>("/api/v1/inquiries/parse", {
      method: "POST",
      body: JSON.stringify({ text }),
    }),
  calculateInquiryCost: (inputs: Record<string, unknown>) =>
    request<import("./types").CostCalcResult>("/api/v1/inquiries/cost/calculate", {
      method: "POST",
      body: JSON.stringify({ inputs }),
    }),
  specExampleInputs: () =>
    request<{ inputs: Record<string, unknown> }>("/api/v1/inquiries/cost/spec-example"),
  generateQuote: (payload: Record<string, unknown>) =>
    request<import("./types").QuoteGenerateResult>("/api/v1/inquiries/quotes/generate", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  saveQuoteDraft: (draftId: number, payload: Record<string, unknown>) =>
    request<import("./types").QuoteDraft>(`/api/v1/inquiries/quotes/${draftId}/save`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  approveQuoteDraft: (draftId: number, payload: Record<string, unknown>) =>
    request<import("./types").QuoteDraft>(`/api/v1/inquiries/quotes/${draftId}/approve`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  rejectQuoteDraft: (draftId: number) =>
    request<import("./types").QuoteDraft>(`/api/v1/inquiries/quotes/${draftId}/reject`, { method: "POST" }),
  exportQuoteCsv: async (draftId: number, internal = false) => {
    const suffix = internal ? "?internal=true" : "";
    const response = await fetch(`/api/v1/inquiries/quotes/${draftId}/export.csv${suffix}`);
    if (!response.ok) {
      let message = "报价 CSV 导出失败";
      try {
        const data = await response.json();
        if (typeof data.detail === "string") message = data.detail;
      } catch {
        /* ignore */
      }
      throw new Error(message);
    }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `quotation-${draftId}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  },
  exportBackup: async () => {
    const response = await fetch("/api/v1/backup/export");
    if (!response.ok) throw new Error("备份导出失败");
    const blob = await response.blob();
    const disposition = response.headers.get("content-disposition") || "";
    const match = disposition.match(/filename="([^"]+)"/);
    const filename = match?.[1] || "workbench-backup.zip";
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  },
};
