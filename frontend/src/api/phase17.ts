/** Phase 17: cost centres, dated organisation changes, privacy requests and legal holds, data
 * classification and access history, workflow insights and platform tenant usage. */
import { api } from "@/api/client";
import type { PageOf } from "@/api/phase15";

// --- Organisation -------------------------------------------------------------------------------

export interface CostCenter {
  id: string;
  code: string;
  name: string;
  description: string | null;
  status: "active" | "inactive";
  departments: { id: string; name: string; code: string }[];
  created_at: string;
}

export type OrgChangeStatus = "scheduled" | "applied" | "cancelled" | "failed";

export interface OrgChange {
  id: string;
  batch_id: string | null;
  employee_id: string;
  employee_name: string;
  employee_code: string;
  changes: Record<string, string | null>;
  previous: Record<string, string | null> | null;
  effective_date: string;
  reason: string;
  status: OrgChangeStatus;
  failure_reason: string | null;
  created_by_email: string | null;
  created_at: string;
  applied_at: string | null;
  cancelled_at: string | null;
}

export interface OrgChangeItem {
  employee_id: string;
  effective_date: string;
  department_id?: string;
  location_id?: string | null;
  manager_id?: string | null;
}

export const orgAdminApi = {
  costCenters: (includeInactive = false) => api.get<CostCenter[]>("/org/cost-centers", { include_inactive: includeInactive }),
  createCostCenter: (body: { code: string; name: string; description?: string | null }) => api.post<CostCenter>("/org/cost-centers", body),
  updateCostCenter: (id: string, body: { name?: string; description?: string | null; status?: "active" | "inactive" }) =>
    api.patch<CostCenter>(`/org/cost-centers/${id}`, body),
  setDepartmentCostCenter: (departmentId: string, costCenterId: string | null) =>
    api.put<CostCenter | null>(`/org/departments/${departmentId}/cost-center`, { cost_center_id: costCenterId }),
  changes: (q: { status?: string; employee_id?: string; page?: number; page_size?: number }) => api.get<PageOf<OrgChange>>("/org/changes", { ...q }),
  submit: (body: { reason: string; items: OrgChangeItem[] }) =>
    api.post<{ batch_id: string; applied: number; scheduled: number; items: OrgChange[] }>("/org/changes", body),
  cancel: (id: string) => api.post<OrgChange>(`/org/changes/${id}/cancel`),
};

// --- Privacy and governance ---------------------------------------------------------------------

export const PRIVACY_TYPES = ["access", "correction", "erasure", "export", "restriction", "objection"] as const;
export type PrivacyType = (typeof PRIVACY_TYPES)[number];
export type PrivacyStatus = "received" | "in_progress" | "completed" | "rejected";

export interface PrivacyRequest {
  id: string;
  reference: string;
  request_type: PrivacyType;
  status: PrivacyStatus;
  employee_id: string | null;
  employee_name: string | null;
  requester_name: string | null;
  received_on: string;
  due_on: string;
  overdue: boolean;
  description: string | null;
  resolution: string | null;
  assigned_to: string | null;
  legal_hold: boolean;
  created_at: string;
  closed_at: string | null;
}

export interface LegalHold {
  id: string;
  employee_id: string;
  employee_name: string;
  matter: string;
  reason: string;
  placed_at: string;
  placed_by_email: string | null;
  released_at: string | null;
  release_reason: string | null;
}

export interface ClassifiedField {
  area: string;
  field: string;
  classification: "public" | "internal" | "confidential" | "restricted";
  access: string;
  notes: string | null;
}

export interface AccessEntry { at: string; action: string; resource_type: string; actor_email: string | null; request_id: string | null }

export const privacyApi = {
  requests: (q: { status?: string; open_only?: boolean; page?: number }) => api.get<PageOf<PrivacyRequest>>("/privacy/requests", { ...q }),
  create: (body: { request_type: PrivacyType; employee_id?: string | null; requester_name?: string | null; received_on: string; due_on?: string | null; description?: string | null }) =>
    api.post<PrivacyRequest>("/privacy/requests", body),
  update: (id: string, body: { status: PrivacyStatus; resolution?: string | null }) => api.patch<PrivacyRequest>(`/privacy/requests/${id}`, body),
  holds: (includeReleased = false) => api.get<LegalHold[]>("/privacy/legal-holds", { include_released: includeReleased }),
  placeHold: (body: { employee_id: string; matter: string; reason: string }) => api.post<LegalHold>("/privacy/legal-holds", body),
  releaseHold: (id: string, reason: string) => api.post<LegalHold>(`/privacy/legal-holds/${id}/release`, { reason }),
  classification: () => api.get<ClassifiedField[]>("/privacy/classification"),
  accessHistory: (employeeId: string, page = 1) => api.get<PageOf<AccessEntry>>(`/privacy/employees/${employeeId}/access-history`, { page }),
};

// --- Workflow intelligence ----------------------------------------------------------------------

export interface WorkflowInsight {
  workflow_id: string;
  name: string;
  status: string;
  runs: number;
  succeeded: number;
  failed: number;
  in_progress: number;
  success_rate_pct: number | null;
  retried_runs: number;
  duration_p50_s: number | null;
  duration_p95_s: number | null;
  failing_steps: { step: number; type: string; failures: number }[];
  error_groups: { pattern: string; count: number }[];
}

export interface Insights {
  days: number;
  generated_at: string;
  definition: string;
  totals: { runs: number; succeeded: number; failed: number; in_progress: number };
  workflows: WorkflowInsight[];
}

export interface Bottleneck {
  workflow_id: string;
  workflow: string;
  step: number;
  title: string;
  decided: number;
  avg_hours: number | null;
  p95_hours: number | null;
  pending: number;
  overdue: number;
  escalated_or_expired: number;
}

export interface WorkflowVersionInfo { id: string; version: number; trigger: string; steps: number; conditions: number; published_at: string; published_by_email: string | null; current: boolean; runs: number }

export interface VersionDiff {
  from_version: number;
  to_version: number;
  identical: boolean;
  trigger: { from: string; to: string } | null;
  conditions: { from: unknown[]; to: unknown[] } | null;
  steps: { step: number; change: "added" | "removed" | "changed"; type: string | null; fields: { field: string; from: unknown; to: unknown }[] }[];
}

export const workflowInsightsApi = {
  insights: (days: number) => api.get<Insights>("/workflows/insights", { days }),
  bottlenecks: (days: number) => api.get<{ days: number; definition: string; steps: Bottleneck[] }>("/workflows/bottlenecks", { days }),
  versions: (id: string) => api.get<WorkflowVersionInfo[]>(`/workflows/${id}/versions`),
  compare: (id: string, from: number, to: number) => api.get<VersionDiff>(`/workflows/${id}/compare`, { from, to }),
};

// --- Platform tenant usage ----------------------------------------------------------------------

export type Health = "ok" | "warning" | "critical";

export interface TenantUsage {
  tenant_id: string;
  generated_at: string;
  window_days: number;
  api_window_days: number;
  employees: number;
  active_users: number;
  storage: { files: number; bytes: number };
  api: { requests: number; server_errors: number; client_errors: number; server_error_rate_pct: number | null; avg_ms: number | null; last_request_at: string | null };
  jobs: Record<string, Record<string, number>>;
  subscription: { status: string | null; plan: string | null; plan_code: string | null; current_period_end: string | null };
  entitlements: { features: string[]; granted_by_override: string[]; removed_by_override: string[] };
  limits: { key: string; used: number; limit: number | null; enforced: boolean; overridden: boolean; warning: "ok" | "near" | "at_limit" | "over" }[];
  health: { status: Health; indicators: { key: string; status: Health; detail: string }[] };
}

export interface PlatformAuditEntry { id: number; action: string; created_at: string; actor_email: string | null; metadata: Record<string, unknown> | null }

export const tenantAdminApi = {
  usage: (id: string) => api.get<TenantUsage>(`/platform/tenants/${id}/usage`),
  history: (id: string, page = 1) => api.get<PageOf<PlatformAuditEntry>>(`/platform/tenants/${id}/history`, { page }),
};
