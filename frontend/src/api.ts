async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const isFormData = typeof FormData !== "undefined" && init?.body instanceof FormData;
  const headers: Record<string, string> = isFormData
    ? { ...(init?.headers as Record<string, string> | undefined) }
    : {
        "Content-Type": "application/json",
        ...(init?.headers as Record<string, string> | undefined),
      };

  const response = await fetch(path, {
    ...init,
    headers,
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
    if (value !== undefined && value !== "") query.set(key, value);
  });
  const text = query.toString();
  return text ? `?${text}` : "";
}

export const api = {
  dashboard: () => request<import("./types").Dashboard>("/api/v1/dashboard"),

  // ---------- 客户画像 ----------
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
    request<{ ok: boolean; deleted_id: number }>(`/api/v1/profiles/${id}`, { method: "DELETE" }),
  activateProfile: (id: number) =>
    request<{ ok: boolean; current_profile_id: number; profile: import("./types").Profile }>(
      `/api/v1/profiles/${id}/activate`,
      { method: "POST" },
    ),
  profileAiChat: (payload: import("./types").ProfileAssistantChatRequest) =>
    request<import("./types").ProfileAssistantChatResponse>("/api/v1/profiles/ai-assistant/chat", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // ---------- 设置与模块开关 ----------
  getSettings: () => request<import("./types").Settings>("/api/v1/settings"),
  saveSettings: (payload: Record<string, unknown>) =>
    request<import("./types").Settings>("/api/v1/settings", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  getModules: () => request<import("./types").ModulesConfigResponse>("/api/v1/settings/modules"),
  updateModules: (payload: Record<string, boolean>) =>
    request<import("./types").ModulesConfigResponse>("/api/v1/settings/modules", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  getGoogleMapsSettings: () =>
    request<import("./types").GoogleMapsConfig>("/api/v1/settings/google-maps"),
  saveGoogleMapsSettings: (payload: Record<string, unknown>) =>
    request<import("./types").GoogleMapsConfig>("/api/v1/settings/google-maps", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  getSenderEmail: () =>
    request<import("./types").SenderEmailConfig>("/api/v1/settings/sender-email"),
  saveSenderEmail: (payload: Record<string, unknown>) =>
    request<import("./types").SenderEmailConfig>("/api/v1/settings/sender-email", {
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

  // ---------- AI 节点 ----------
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

  // ---------- 常用搜索模板 ----------
  listSearchTemplates: (params?: { profile_id?: number | string | null; include_global?: boolean }) =>
    request<{ items: import("./types").SearchTemplate[] }>(
      `/api/v1/search-templates${queryString({
        profile_id:
          params?.profile_id != null && params.profile_id !== ""
            ? String(params.profile_id)
            : undefined,
        include_global: params?.include_global ? "true" : undefined,
      })}`,
    ),
  createSearchTemplate: (payload: Record<string, unknown>) =>
    request<import("./types").SearchTemplate>("/api/v1/search-templates", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateSearchTemplate: (id: number, payload: Record<string, unknown>) =>
    request<import("./types").SearchTemplate>(`/api/v1/search-templates/${id}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteSearchTemplate: (id: number) =>
    request<{ ok: boolean; deleted_id: number }>(`/api/v1/search-templates/${id}`, {
      method: "DELETE",
    }),

  // ---------- 找客户与获客流水线 ----------
  pluggableChannels: () =>
    request<{ items: import("./types").PluggableChannel[] }>("/api/v1/channels"),
  pipelineChannels: () =>
    request<{ items: import("./types").AcquisitionChannel[] }>("/api/v1/pipeline/channels"),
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
  searchPlan: (payload: Record<string, unknown>) =>
    request<import("./types").SearchPlanResponse>("/api/v1/pipeline/search-plan", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  similarBuyers: (
    leadId: number,
    payload: {
      profile_id?: number | null;
      channels?: string[];
      limit?: number;
      countries?: string[];
      import?: boolean;
      selected_domains?: string[];
    } = {},
  ) =>
    request<import("./types").SimilarBuyersResponse>(`/api/v1/leads/${leadId}/similar-buyers`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  resumePipeline: (runId: string) =>
    request<{ stats: import("./types").PipelineStats }>(`/api/v1/pipeline/runs/${runId}/resume`, {
      method: "POST",
    }),
  latestRunResults: (params: Record<string, string | undefined> = {}) =>
    request<import("./types").LatestRunResults>(
      `/api/v1/pipeline/runs/latest${queryString(params)}`,
    ),
  runProgress: (runId: string, afterSeq = 0) =>
    request<import("./types").RunProgress>(
      `/api/v1/pipeline/runs/${encodeURIComponent(runId)}/progress${queryString({
        after_seq: afterSeq > 0 ? String(afterSeq) : undefined,
      })}`,
    ),
  loadTrial: () => request<{ ok: boolean }>("/api/v1/pipeline/load-trial", { method: "POST" }),
  listPipelineRuns: (profileId?: number | string | null) =>
    request<{ items: import("./types").WorkflowRun[] }>(
      `/api/v1/pipeline/runs${queryString({
        profile_id:
          profileId != null && profileId !== "" && profileId !== "all"
            ? String(profileId)
            : undefined,
      })}`,
    ),
  listLeads: (params: Record<string, string | undefined> = {}) =>
    request<import("./types").LeadsQueryResponse>(`/api/v1/leads${queryString(params)}`),
  leadsAnalytics: (params: { profile_id?: string | number | null; limit?: number } = {}) =>
    request<import("./types").LeadsAnalyticsResponse>(
      `/api/v1/leads/analytics${queryString({
        profile_id:
          params.profile_id != null && params.profile_id !== ""
            ? String(params.profile_id)
            : undefined,
        limit: params.limit != null ? String(params.limit) : undefined,
      })}`,
    ),
  importLeads: (payload: {
    profile_id?: number | null;
    rows?: Record<string, unknown>[];
    urls?: string[];
    csv_text?: string;
  }) =>
    request<import("./types").LeadImportResult>("/api/v1/leads/import", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  importLeadsFile: (file: File, profileId?: number | null) => {
    const form = new FormData();
    form.append("file", file);
    const qs = queryString({
      profile_id: profileId != null && profileId > 0 ? String(profileId) : undefined,
    });
    return request<import("./types").LeadImportResult>(`/api/v1/leads/import-file${qs}`, {
      method: "POST",
      body: form,
    });
  },
  cleanAndEnrichLeads: (payload: {
    lead_ids?: number[];
    profile_id?: number | null;
    check_mx?: boolean;
    enable_ai_deep?: false;
  }) =>
    request<import("./types").LeadCleanEnrichResult>("/api/v1/leads/clean-and-enrich", {
      method: "POST",
      body: JSON.stringify({
        lead_ids: payload.lead_ids || [],
        profile_id: payload.profile_id ?? undefined,
        check_mx: payload.check_mx ?? true,
        enable_ai_deep: false,
      }),
    }),
  aiDeepEnrichLeads: (payload: {
    lead_ids?: number[];
    profile_id?: number | null;
    check_mx?: boolean;
    modules?: string[];
  }) =>
    request<import("./types").LeadCleanEnrichResult>("/api/v1/leads/ai-deep-enrich", {
      method: "POST",
      body: JSON.stringify({
        lead_ids: payload.lead_ids || [],
        profile_id: payload.profile_id ?? undefined,
        check_mx: payload.check_mx ?? true,
        enable_ai_deep: true,
        modules: payload.modules,
      }),
    }),
  promoteLeads: (payload: {
    lead_ids: number[];
    profile_id?: number | null;
    allowed_lifecycles?: string[];
  }) =>
    request<import("./types").LeadPromoteResult>("/api/v1/leads/promote", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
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

  // ---------- 开发信（人工审核与模板） ----------
  reviewQueue: (profileId?: number | null) =>
    request<{
      items: import("./types").ReviewItem[];
      auto_send: boolean;
      review_label?: string;
      signature_hint?: string;
      needs_signature_before_send?: boolean;
    }>(
      `/api/v1/review-queue${queryString({
        profile_id: profileId != null ? String(profileId) : undefined,
      })}`,
    ),
  listOutreachTemplates: () =>
    request<import("./types").OutreachTemplatesResponse>("/api/v1/outreach-templates"),
  createOutreachTemplate: (payload: {
    name: string;
    subject_template: string;
    body_en_template: string;
    body_zh_template?: string;
    is_default?: boolean;
  }) =>
    request<import("./types").OutreachTemplate>("/api/v1/outreach-templates", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateOutreachTemplate: (
    id: number,
    payload: Partial<{
      name: string;
      subject_template: string;
      body_en_template: string;
      body_zh_template: string;
      is_default: boolean;
    }>,
  ) =>
    request<import("./types").OutreachTemplate>(`/api/v1/outreach-templates/${id}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  setDefaultOutreachTemplate: (id: number) =>
    request<import("./types").OutreachTemplate>(`/api/v1/outreach-templates/${id}/set-default`, {
      method: "POST",
    }),
  deleteOutreachTemplate: (id: number) =>
    request<{ ok: boolean; deleted_id: number }>(`/api/v1/outreach-templates/${id}`, {
      method: "DELETE",
    }),
  generateOutreachDrafts: (payload: {
    profile_id?: number | null;
    lead_ids?: number[];
    customer_ids?: number[];
    template_id?: number | null;
  }) =>
    request<import("./types").OutreachGenerateResponse>("/api/v1/outreach-templates/generate", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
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

  // ---------- 客户管理（CRM）与导入 ----------
  crmOverview: (params: Record<string, string | undefined> = {}) =>
    request<import("./types").CrmOverview>(`/api/v1/crm/overview${queryString(params)}`),
  crmAnalytics: (params: { profile_id?: string | number | null; days?: number } = {}) =>
    request<import("./types").CrmAnalyticsResponse>(
      `/api/v1/crm/analytics${queryString({
        profile_id:
          params.profile_id != null && params.profile_id !== ""
            ? String(params.profile_id)
            : undefined,
        days: params.days != null ? String(params.days) : undefined,
      })}`,
    ),
  crmCustomers: (params: Record<string, string | undefined> = {}) =>
    request<{
      items: import("./types").CrmCustomer[];
      funnel: import("./types").CrmFunnel;
      profile_scope: "all" | "profile" | "current";
      selected_profile_id: number | null;
      needs_profile: boolean;
      auto_send: boolean;
    }>(`/api/v1/crm/customers${queryString(params)}`),
  importCrmLeads: (profileId?: number | string | null) =>
    request<{ created: number; skipped: number; ineligible: number; auto_send: boolean }>(
      `/api/v1/crm/import-leads${queryString({
        profile_id: profileId != null ? String(profileId) : undefined,
      })}`,
      { method: "POST" },
    ),
  importCustomsFile: (
    file: File,
    options?: {
      profileId?: number | null;
      sourceLabel?: string;
      directImport?: boolean;
      target?: import("./types").CrmImportTarget;
    },
  ) => {
    const form = new FormData();
    form.append("file", file);
    if (options?.profileId) form.append("profile_id", String(options.profileId));
    if (options?.sourceLabel) form.append("source_label", options.sourceLabel);
    if (options?.directImport) form.append("direct_import", "true");
    if (options?.target) form.append("target", options.target);
    if (options?.target === "lead_pool") form.append("into_lead_pool", "true");
    return request<import("./types").CrmImportCustomsResult>("/api/v1/crm/import/customs", {
      method: "POST",
      body: form,
    });
  },
  importCustomsText: (payload: {
    csv_text: string;
    profile_id?: number | null;
    source_label?: string;
    direct_import?: boolean;
    target?: import("./types").CrmImportTarget;
    into_lead_pool?: boolean;
  }) =>
    request<import("./types").CrmImportCustomsResult>("/api/v1/crm/import/customs", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  importCustomersFile: (
    file: File,
    options?: {
      profileId?: number | null;
      sourceLabel?: string;
      sourceChannel?: string;
      directImport?: boolean;
      target?: import("./types").CrmImportTarget;
    },
  ) => {
    const form = new FormData();
    form.append("file", file);
    if (options?.profileId) form.append("profile_id", String(options.profileId));
    if (options?.sourceLabel) form.append("source_label", options.sourceLabel);
    if (options?.sourceChannel) form.append("source_channel", options.sourceChannel);
    if (options?.directImport) form.append("direct_import", "true");
    if (options?.target) form.append("target", options.target);
    if (options?.target === "lead_pool") form.append("into_lead_pool", "true");
    return request<import("./types").CrmImportCustomersResult>("/api/v1/crm/import/customers", {
      method: "POST",
      body: form,
    });
  },
  importCustomersText: (payload: {
    csv_text: string;
    profile_id?: number | null;
    source_label?: string;
    source_channel?: string;
    direct_import?: boolean;
    target?: import("./types").CrmImportTarget;
    into_lead_pool?: boolean;
  }) =>
    request<import("./types").CrmImportCustomersResult>("/api/v1/crm/import/customers", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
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

  // ---------- 样品寄送与回访 ----------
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

  // ---------- 跟进排期 ----------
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

  // ---------- 退订与黑名单（CRM 子模块） ----------
  listSuppression: (query?: string) =>
    request<{ items: import("./types").SuppressionEntry[]; reasons: { id: string; label: string }[] }>(
      query ? `/api/v1/crm/suppression?q=${encodeURIComponent(query)}` : "/api/v1/crm/suppression",
    ),
  addSuppression: (payload: Record<string, unknown>) =>
    request<{ ok: boolean; item: import("./types").SuppressionEntry }>("/api/v1/crm/suppression", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  importSuppressionCsv: (csvText: string) =>
    request<{ ok: boolean; created: number; updated: number; errors: string[] }>(
      "/api/v1/crm/suppression/import",
      {
        method: "POST",
        body: JSON.stringify({ csv_text: csvText }),
      },
    ),
  importSuppressionFile: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<{ ok: boolean; created: number; updated: number; errors: string[] }>(
      "/api/v1/crm/suppression/import-file",
      {
        method: "POST",
        body: form,
      },
    );
  },
  removeSuppression: (id: number, confirmShared = false) =>
    request<{ ok: boolean }>(
      `/api/v1/crm/suppression/${id}${confirmShared ? "?confirm_shared=true" : ""}`,
      { method: "DELETE" },
    ),

  // ---------- AI 自动模式运行 ----------
  robotStatus: () => request<import("./types").RobotStatus>("/api/v1/robot/status"),
  robotStart: (payload: Record<string, unknown> = {}) =>
    request<import("./types").RobotStatus>("/api/v1/robot/start", {
      method: "POST",
      body: JSON.stringify({ ...payload, auto_send: false }),
    }),
  robotStop: (mode: "paused" | "idle" = "paused", reason = "") =>
    request<import("./types").RobotStatus>("/api/v1/robot/stop", {
      method: "POST",
      body: JSON.stringify({ mode, reason }),
    }),
  robotLogs: (params: { limit?: number; after_id?: number; level?: string } = {}) =>
    request<{ items: import("./types").RobotLog[]; latest_id: number; count: number }>(
      `/api/v1/robot/logs${queryString({
        limit: params.limit != null ? String(params.limit) : undefined,
        after_id: params.after_id != null && params.after_id > 0 ? String(params.after_id) : undefined,
        level: params.level,
      })}`,
    ),
  robotResolveIntervention: (
    interventionId: number,
    payload: { action: "resume" | "skip_channel" | "pause"; resolution?: string; note?: string },
  ) =>
    request<{
      ok: boolean;
      intervention: import("./types").RobotIntervention;
      robot: import("./types").RobotStatus;
    }>(`/api/v1/robot/interventions/${interventionId}/resolve`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  robotDailyReport: (date?: string, profileId?: number | null) =>
    request<import("./types").RobotDailyReport>(
      `/api/v1/robot/daily-report${queryString({
        date,
        profile_id: profileId != null ? String(profileId) : undefined,
      })}`,
    ),
  robotGetReportConfig: () =>
    request<import("./types").RobotReportConfig>("/api/v1/robot/report-config"),
  robotUpdateReportConfig: (payload: Record<string, unknown>) =>
    request<import("./types").RobotReportConfig>("/api/v1/robot/report-config", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),

  // ---------- 询盘与报价 ----------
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
