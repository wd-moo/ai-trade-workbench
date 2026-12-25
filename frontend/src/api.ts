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

function queryString(params: Record<string, string | undefined>): string {
  const query = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value) query.set(key, value);
  });
  const text = query.toString();
  return text ? `?${text}` : "";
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
  listLocalClis: (refresh = false) =>
    request<import("./types").LocalCliScan>(
      refresh ? "/api/v1/settings/local-clis?refresh=true" : "/api/v1/settings/local-clis",
    ),
  testLocalCli: (cli: string, model?: string) =>
    request<import("./types").LocalCliTestResult>("/api/v1/settings/local-clis/test", {
      method: "POST",
      body: JSON.stringify({ cli, model }),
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
  pipelineOverview: (runId?: string, profileId?: number | null) =>
    request<import("./types").PipelineOverview>(
      `/api/v1/pipeline/overview${queryString({
        run_id: runId,
        profile_id: profileId != null ? String(profileId) : undefined,
      })}`,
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
  listLeads: (params: Record<string, string | undefined> = {}) =>
    request<{ items: import("./types").Lead[] }>(`/api/v1/leads${queryString(params)}`),
  pipelineChannels: () =>
    request<{ items: import("./types").AcquisitionChannel[] }>("/api/v1/pipeline/channels"),
  pipelineStep: (step: string, payload: Record<string, unknown>) =>
    request<import("./types").StepResult>(`/api/v1/pipeline/step/${step}`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  downloadExport: async (
    kind: "leads" | "crm",
    format: "csv" | "xlsx",
    params: Record<string, string | undefined> = {},
  ) => {
    const path = kind === "leads" ? "/api/v1/leads/export" : "/api/v1/crm/customers/export";
    const response = await fetch(`${path}${queryString({ ...params, format })}`);
    if (!response.ok) {
      let message = `导出失败（${response.status}）`;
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
    const link = document.createElement("a");
    link.href = url;
    link.download = `haiyu-${kind === "leads" ? "leads" : "customers"}.${format}`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  },
  getLead: (id: number) => request<import("./types").Lead>(`/api/v1/leads/${id}`),
  peerReviewQueue: () =>
    request<{ items: import("./types").PeerReviewItem[]; auto_send: boolean }>("/api/v1/peer-review-queue"),
  decidePeerReview: (leadId: number, payload: { decision: string; reason?: string }) =>
    request<import("./types").Lead>(`/api/v1/peer-review-queue/${leadId}`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  reviewQueue: () =>
    request<{
      items: import("./types").ReviewItem[];
      auto_send: boolean;
      review_label?: string;
      signature_hint?: string;
      needs_signature_before_send?: boolean;
    }>("/api/v1/review-queue"),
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
  crmOverview: (params: Record<string, string | undefined> = {}) =>
    request<import("./types").CrmOverview>(`/api/v1/crm/overview${queryString(params)}`),
  importCrmLeads: () =>
    request<{ created: number; skipped: number; ineligible: number; auto_send: boolean }>(
      "/api/v1/crm/import-leads",
      { method: "POST" },
    ),
  createCrmCustomer: (payload: Record<string, unknown>) =>
    request<import("./types").CrmCustomer>("/api/v1/crm/customers", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getCrmCustomer: (id: number) => request<import("./types").CrmCustomerDetail>(`/api/v1/crm/customers/${id}`),
  patchCrmCustomer: (id: number, payload: Record<string, unknown>) =>
    request<import("./types").CrmCustomer>(`/api/v1/crm/customers/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  changeCrmStage: (id: number, payload: Record<string, unknown>) =>
    request<import("./types").CrmCustomer>(`/api/v1/crm/customers/${id}/stage`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  addCrmNote: (id: number, content: string) =>
    request<import("./types").CrmActivity>(`/api/v1/crm/customers/${id}/notes`, {
      method: "POST",
      body: JSON.stringify({ content }),
    }),
  listSamples: () => request<import("./types").SampleBoard>("/api/v1/crm/samples"),
  createSample: (payload: Record<string, unknown>) =>
    request<import("./types").SampleOrder>("/api/v1/crm/samples", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  patchSample: (id: number, payload: Record<string, unknown>) =>
    request<import("./types").SampleOrder>(`/api/v1/crm/samples/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  setSampleStatus: (id: number, status: string) =>
    request<import("./types").SampleOrder>(`/api/v1/crm/samples/${id}/status`, {
      method: "POST",
      body: JSON.stringify({ status }),
    }),
  saveSampleDraft: (draftId: number, payload: Record<string, unknown>) =>
    request<import("./types").SampleFollowupDraft>(`/api/v1/crm/sample-drafts/${draftId}/save`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  approveSampleDraft: (draftId: number, payload: Record<string, unknown>) =>
    request<import("./types").SampleFollowupDraft>(`/api/v1/crm/sample-drafts/${draftId}/approve`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  rejectSampleDraft: (draftId: number) =>
    request<import("./types").SampleFollowupDraft>(`/api/v1/crm/sample-drafts/${draftId}/reject`, {
      method: "POST",
    }),
  exportSampleDraftsCsv: async (scope: "approved" | "all" = "approved") => {
    const response = await fetch(`/api/v1/crm/sample-drafts/export.csv?scope=${scope}`);
    if (!response.ok) throw new Error("回访草稿 CSV 导出失败");
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = scope === "all" ? "haiyu-sample-followups-all.csv" : "haiyu-sample-followups.csv";
    a.click();
    URL.revokeObjectURL(url);
  },
  followupWorkbench: () => request<import("./types").FollowupWorkbench>("/api/v1/followups/workbench"),
  markFirstSent: (payload: Record<string, unknown>) =>
    request<{ ok: boolean; workbench: import("./types").FollowupWorkbench; auto_send: boolean }>(
      "/api/v1/followups/mark-first-sent",
      { method: "POST", body: JSON.stringify(payload) },
    ),
  saveFollowup: (taskId: number, payload: Record<string, unknown>) =>
    request<import("./types").FollowupTask>(`/api/v1/followups/tasks/${taskId}/save`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  markFollowupSent: (taskId: number, payload: Record<string, unknown>) =>
    request<{ ok: boolean; auto_send: boolean }>(`/api/v1/followups/tasks/${taskId}/mark-sent`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  skipFollowup: (taskId: number, reason?: string) =>
    request<{ ok: boolean }>(`/api/v1/followups/tasks/${taskId}/skip`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),
  markReplied: (leadId: number, addSuppression = true) =>
    request<{ ok: boolean }>(`/api/v1/followups/leads/${leadId}/mark-replied`, {
      method: "POST",
      body: JSON.stringify({ add_suppression: addSuppression }),
    }),
  exportDueFollowupsCsv: async () => {
    const response = await fetch("/api/v1/followups/due.csv");
    if (!response.ok) throw new Error("待跟进 CSV 导出失败");
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "haiyu-followups-due.csv";
    a.click();
    URL.revokeObjectURL(url);
  },
  listSuppression: (query?: string) =>
    request<{ items: import("./types").SuppressionEntry[]; reasons: { id: string; label: string }[] }>(
      query ? `/api/v1/suppression?q=${encodeURIComponent(query)}` : "/api/v1/suppression",
    ),
  addSuppression: (payload: Record<string, unknown>) =>
    request<{ ok: boolean; item: import("./types").SuppressionEntry }>("/api/v1/suppression", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  importSuppressionCsv: (csvText: string) =>
    request<{ ok: boolean; created: number; updated: number; errors: string[] }>("/api/v1/suppression/import", {
      method: "POST",
      body: JSON.stringify({ csv_text: csvText }),
    }),
  removeSuppression: (id: number, confirmShared = false) =>
    request<{ ok: boolean }>(
      `/api/v1/suppression/${id}${confirmShared ? "?confirm_shared=true" : ""}`,
      { method: "DELETE" },
    ),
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
