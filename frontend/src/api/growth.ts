import { api, ApiError, downloadFile } from "@/api/client";
import type { Page } from "@/types/api";
import type { ReportRun } from "@/types/strength";
import type {
  CompareRow,
  CustomReport,
  Definition,
  Execution,
  ExecutionDetail,
  HeadcountSummary,
  JoinIn,
  JoinOut,
  PortalView,
  PositionWrite,
  PreboardingCreate,
  PreboardingDetail,
  PreboardingRecord,
  RbDefinition,
  RbResult,
  RbSource,
  Scenario,
  ScenarioDetail,
  ValidationResult,
  Workflow,
  WorkflowApproval,
  WorkflowCatalog,
  WorkflowDetail,
} from "@/types/growth";

export const workflowsApi = {
  catalog: () => api.get<WorkflowCatalog>("/workflows/catalog"),
  list: (page = 1, status?: string) => api.get<Page<Workflow>>("/workflows", { page, status }),
  get: (id: string) => api.get<WorkflowDetail>(`/workflows/${id}`),
  create: (body: { name: string; description?: string | null; trigger: string; definition: Definition }) =>
    api.post<WorkflowDetail>("/workflows", body),
  update: (id: string, body: { name?: string; description?: string | null; definition?: Definition }) =>
    api.patch<WorkflowDetail>(`/workflows/${id}`, body),
  validate: (id: string) => api.post<ValidationResult>(`/workflows/${id}/validate`),
  publish: (id: string) => api.post<WorkflowDetail>(`/workflows/${id}/publish`),
  setStatus: (id: string, action: "pause" | "resume" | "archive") => api.post<WorkflowDetail>(`/workflows/${id}/${action}`),
  clone: (id: string) => api.post<WorkflowDetail>(`/workflows/${id}/clone`),
  rotateWebhookSecret: (id: string) => api.post<{ secret: string }>(`/workflows/${id}/webhook-secret`),
  runs: (q: { workflow_id?: string; status?: string; page?: number }) => api.get<Page<Execution>>("/workflows/runs", q),
  run: (id: string) => api.get<ExecutionDetail>(`/workflows/runs/${id}`),
  retry: (id: string) => api.post<ExecutionDetail>(`/workflows/runs/${id}/retry`),
  approvals: (includeDecided = false) => api.get<WorkflowApproval[]>("/workflow-approvals", { include_decided: includeDecided }),
  decide: (id: string, approve: boolean, comment?: string) =>
    api.post<WorkflowApproval>(`/workflow-approvals/${id}/decision`, { approve, comment: comment || null }),
};

export const reportBuilderApi = {
  sources: () => api.get<RbSource[]>("/report-builder/sources"),
  preview: (d: RbDefinition) => api.post<RbResult>("/report-builder/preview", d),
  list: () => api.get<CustomReport[]>("/report-builder/reports"),
  get: (id: string) => api.get<CustomReport>(`/report-builder/reports/${id}`),
  save: (body: { name: string; description?: string | null; definition: RbDefinition }, id?: string) =>
    id ? api.put<CustomReport>(`/report-builder/reports/${id}`, body) : api.post<CustomReport>("/report-builder/reports", body),
  remove: (id: string) => api.delete(`/report-builder/reports/${id}`),
  clone: (id: string) => api.post<CustomReport>(`/report-builder/reports/${id}/clone`),
  share: (id: string, visibility: "private" | "shared", roleIds: number[]) =>
    api.put<CustomReport>(`/report-builder/reports/${id}/sharing`, { visibility, role_ids: roleIds }),
  run: (id: string) => api.post<RbResult>(`/report-builder/reports/${id}/run`),
  export: (id: string) => api.post<ReportRun>(`/report-builder/reports/${id}/export`),
  exports: (page = 1) => api.get<Page<ReportRun>>("/report-builder/exports", { page }),
  download: (run: ReportRun) =>
    downloadFile(`/report-builder/exports/${run.id}/download`, `custom-report-${run.created_at.slice(0, 10)}.${run.format ?? "csv"}`),
};

export const headcountApi = {
  summary: (scenarioId?: string) => api.get<HeadcountSummary>("/headcount/summary", { scenario_id: scenarioId }),
  compare: (ids: string[]) => {
    const qs = ids.map((i) => `ids=${encodeURIComponent(i)}`).join("&");
    return api.get<CompareRow[]>(`/headcount/compare?${qs}`);
  },
  list: (status?: string) => api.get<Scenario[]>("/headcount/scenarios", { status }),
  get: (id: string) => api.get<ScenarioDetail>(`/headcount/scenarios/${id}`),
  create: (body: ScenarioWrite) => api.post<ScenarioDetail>("/headcount/scenarios", body),
  update: (id: string, body: ScenarioWrite) => api.put<ScenarioDetail>(`/headcount/scenarios/${id}`, body),
  addPosition: (id: string, body: PositionWrite) => api.post<ScenarioDetail>(`/headcount/scenarios/${id}/positions`, body),
  updatePosition: (id: string, pid: string, body: PositionWrite) =>
    api.put<ScenarioDetail>(`/headcount/scenarios/${id}/positions/${pid}`, body),
  removePosition: (id: string, pid: string) => api.delete<ScenarioDetail>(`/headcount/scenarios/${id}/positions/${pid}`),
  setDepartures: (id: string, items: { month: string; department_id?: string | null; departures: number }[]) =>
    api.put<ScenarioDetail>(`/headcount/scenarios/${id}/departures`, { items }),
  submit: (id: string, comment?: string) => api.post<ScenarioDetail>(`/headcount/scenarios/${id}/submit`, { comment: comment || null }),
  decide: (id: string, approve: boolean, comment?: string) =>
    api.post<ScenarioDetail>(`/headcount/scenarios/${id}/decision`, { approve, comment: comment || null }),
  archive: (id: string) => api.post<ScenarioDetail>(`/headcount/scenarios/${id}/archive`),
  clone: (id: string) => api.post<ScenarioDetail>(`/headcount/scenarios/${id}/clone`),
  fill: (id: string, pid: string, employeeId: string) =>
    api.post<ScenarioDetail>(`/headcount/scenarios/${id}/positions/${pid}/fills`, { employee_id: employeeId }),
  unfill: (id: string, pid: string, employeeId: string) =>
    api.delete<ScenarioDetail>(`/headcount/scenarios/${id}/positions/${pid}/fills/${employeeId}`),
};

export interface ScenarioWrite {
  name: string;
  description?: string | null;
  assumptions?: string | null;
  period_start: string;
  period_end: string;
  department_ids: string[];
  location_ids: string[];
}

export const preboardingApi = {
  list: (q: { status?: string; search?: string; page?: number }) => api.get<Page<PreboardingRecord>>("/preboarding", q),
  get: (id: string) => api.get<PreboardingDetail>(`/preboarding/${id}`),
  create: (body: PreboardingCreate) => api.post<PreboardingDetail>("/preboarding", body),
  update: (id: string, body: Record<string, unknown> & { version: number }) => api.patch<PreboardingDetail>(`/preboarding/${id}`, body),
  addTask: (id: string, body: { title: string; owner: "candidate" | "hr"; kind: string; due_date?: string | null; description?: string | null; document_category_id?: string | null }) =>
    api.post<PreboardingDetail>(`/preboarding/${id}/tasks`, body),
  taskAction: (id: string, taskId: string, body: { action: "complete" | "reopen" | "exception" | "cancel"; note?: string | null }) =>
    api.post<PreboardingDetail>(`/preboarding/${id}/tasks/${taskId}`, body),
  taskFile: (id: string, taskId: string, name: string) => downloadFile(`/preboarding/${id}/tasks/${taskId}/file`, name),
  invite: (id: string) => api.post<PreboardingDetail>(`/preboarding/${id}/invite`),
  revoke: (id: string) => api.post<PreboardingDetail>(`/preboarding/${id}/revoke`),
  withdraw: (id: string) => api.post<PreboardingDetail>(`/preboarding/${id}/withdraw`),
  join: (id: string, body: JoinIn) => api.post<JoinOut>(`/preboarding/${id}/join`, body),
};

// --- Candidate portal -------------------------------------------------------------------------
// Separate from the HRMS client: its own short-lived token, kept in memory only, never the
// HRMS session (and never sent with it).

const BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "/api/v1";

async function portalFetch<T>(path: string, token: string | null, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { "X-Requested-With": "XMLHttpRequest" };
  if (token) headers.Authorization = `Bearer ${token}`;
  if (typeof init.body === "string") headers["Content-Type"] = "application/json";
  const r = await fetch(`${BASE_URL}${path}`, { ...init, headers, credentials: "omit" });
  if (!r.ok) {
    let message = r.statusText || "Request failed";
    let code = "http_error";
    try {
      const body = (await r.json()) as { error: { code: string; message: string } };
      message = body.error.message;
      code = body.error.code;
    } catch {
      /* keep the status text */
    }
    throw new ApiError(r.status, code, message);
  }
  return (await r.json()) as T;
}

export const portalApi = {
  session: (token: string) =>
    portalFetch<{ access_token: string; expires_in: number }>("/preboarding-portal/session", null, {
      method: "POST",
      body: JSON.stringify({ token }),
    }),
  me: (token: string) => portalFetch<PortalView>("/preboarding-portal/me", token),
  complete: (token: string, taskId: string, responseText?: string) =>
    portalFetch<PortalView>(`/preboarding-portal/tasks/${taskId}/complete`, token, {
      method: "POST",
      body: JSON.stringify({ response_text: responseText || null }),
    }),
  upload: (token: string, taskId: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return portalFetch<PortalView>(`/preboarding-portal/tasks/${taskId}/upload`, token, { method: "POST", body: form });
  },
};
