/** Phase 15: operations dashboard, audit trail integrity, company notification settings, incident
 * notices, AI-assisted operations and the platform console (operations, flags, incidents). */
import { api } from "@/api/client";

export interface PageOf<T> { items: T[]; total: number; page: number; page_size: number; pages: number }

// --- Operations dashboard -------------------------------------------------------------------------

export interface ApiSummary {
  requests: number;
  server_errors: number;
  server_error_rate: number | null;
  trend: { date: string; requests: number; server_errors: number; client_errors: number; avg_ms: number | null; max_ms: number | null }[];
  slowest_routes: { method: string; route: string; requests: number; avg_ms: number | null; max_ms: number | null; server_errors: number }[];
  collected_since: string | null;
  window_start: string;
}

export interface OperationsOverview {
  generated_at: string;
  date_from: string;
  date_to: string;
  department_id: string | null;
  workflows: {
    runs: number;
    by_status: Record<string, number>;
    success_rate: number | null;
    most_failing: { workflow_id: string; name: string; failed: number }[];
  };
  approvals: {
    pending: number;
    overdue: number;
    oldest_pending_at: string | null;
    decided: number;
    decided_on_time_rate: number | null;
    escalated: number;
  };
  integrations: { connections: number; by_status: Record<string, number>; disabled: number };
  webhooks: { deliveries: number; by_status: Record<string, number>; success_rate: number | null };
  notifications: {
    in_app: number;
    email: Record<string, number>;
    email_failure_rate: number | null;
    push: Record<string, number>;
  };
  background_jobs: { failed: Record<string, number>; total_failed: number };
  api: ApiSummary;
  notes: string[];
}

export interface OpsFilters { date_from?: string; date_to?: string; department_id?: string }

export const operationsApi = {
  overview: (f: OpsFilters) => api.get<OperationsOverview>("/operations/overview", { ...f }),
  csvPath: (f: OpsFilters) => {
    const q = new URLSearchParams(Object.entries(f).filter(([, v]) => v) as [string, string][]).toString();
    return `/operations/overview.csv${q ? `?${q}` : ""}`;
  },
};

// --- Audit trail ----------------------------------------------------------------------------------

export const AUDIT_CATEGORIES = [
  ["authentication", "Sign-in and sessions"],
  ["access", "Roles and permissions"],
  ["employees", "Employee records"],
  ["payroll", "Payroll"],
  ["approvals", "Approvals"],
  ["workflows", "Workflows"],
  ["integrations", "Integrations"],
  ["exports", "Exports and downloads"],
  ["administration", "Administration"],
] as const;

export interface AuditSettings {
  retention_days: number | null;
  minimum_days: number;
  maximum_days: number;
  last_purge: { at: string; rows: number; retention_days: number } | null;
  categories: string[];
}

export interface AuditVerification {
  verified_at: string;
  intact: boolean;
  seals: number;
  ranges_checked: number;
  ranges_purged: number;
  rows_purged: number;
  unsealed_rows: number;
  problems: { seq: number; problem: string; expected?: number; found?: number }[];
  note: string;
}

export const auditTrailApi = {
  settings: () => api.get<AuditSettings>("/audit/settings"),
  setRetention: (retention_days: number | null) => api.put<AuditSettings>("/audit/settings", { retention_days }),
  verify: () => api.post<AuditVerification>("/audit/verify"),
  exportPath: (q: Record<string, string | undefined>) => {
    const s = new URLSearchParams(Object.entries(q).filter(([, v]) => v) as [string, string][]).toString();
    return `/audit-logs/export.csv${s ? `?${s}` : ""}`;
  },
};

// --- Company notification settings ----------------------------------------------------------------

export interface CategorySetting {
  category: string;
  email_enabled: boolean;
  push_enabled: boolean;
  email_subject: string | null;
  email_intro: string | null;
  default_subject: string;
  updated_at: string | null;
}

export type CategorySettingIn = Pick<CategorySetting, "category" | "email_enabled" | "push_enabled" | "email_subject" | "email_intro">;

export const companyNotificationsApi = {
  list: () => api.get<CategorySetting[]>("/notifications/company-settings"),
  save: (items: CategorySettingIn[]) => api.put<CategorySetting[]>("/notifications/company-settings", { items }),
};

// --- Incidents ------------------------------------------------------------------------------------

export type Severity = "minor" | "major" | "critical";
export type IncidentStatus = "investigating" | "identified" | "monitoring" | "resolved";

export interface Incident {
  id: string;
  title: string;
  severity: Severity;
  status: IncidentStatus;
  components: string[];
  public_message: string;
  started_at: string;
  resolved_at: string | null;
  updated_at: string;
  updates: { status: IncidentStatus; message: string; at: string; by?: string | null }[];
}

export const incidentsApi = {
  active: () => api.get<Incident[]>("/incidents/active"),
};

// --- AI-assisted operations -----------------------------------------------------------------------

export type AiStatus = "answered" | "template" | "unavailable" | "refused" | "invalid_output";

export interface ApprovalSummaryResult {
  status: AiStatus;
  summary: { headline: string; priorities: string[]; notes: string[] };
  notice: string;
  facts: {
    pending: number;
    overdue: number;
    oldest_pending_days: number;
    escalated_to_you: number;
    on_behalf_of_others: number;
    by_workflow: { workflow: string; pending: number; overdue: number }[];
  };
}

export interface ClassifyResult {
  status: AiStatus;
  classification: { category: string; urgency: "normal" | "high"; summary: string };
  route: string | null;
  needs_human: boolean;
  guidance: string;
  notice: string;
}

export interface ReportRequestResult {
  status: AiStatus;
  definition: { source: string; fields: string[]; filters?: unknown[]; group_by?: string | null; chart?: string };
  explanation: string;
  notice: string;
}

export interface ExplainResult {
  status: AiStatus;
  explanation: { cause: string; steps: string[] };
  notice: string;
  delivery: { provider: string; event: string; attempts: number; http_status: number | null; error: string | null };
}

export const aiOpsApi = {
  approvalSummary: () => api.post<ApprovalSummaryResult>("/assistant/ops/approval-summary"),
  classify: (text: string) => api.post<ClassifyResult>("/assistant/ops/classify", { text }),
  reportRequest: (text: string) => api.post<ReportRequestResult>("/assistant/ops/report-request", { text }),
  explainDelivery: (id: number) => api.post<ExplainResult>(`/integrations/deliveries/${id}/explain`),
};

// --- Company-wide integration deliveries ---------------------------------------------------------

export interface CompanyDelivery {
  id: number;
  connection_id: string;
  connection_name: string;
  provider: string;
  direction: "outbound" | "inbound";
  event_type: string;
  status: "pending" | "succeeded" | "failed";
  attempts: number;
  response_status: number | null;
  error: string | null;
  next_attempt_at: string | null;
  created_at: string;
  finished_at: string | null;
}

export const deliveriesApi = {
  list: (q: { status?: string; direction?: string; page?: number }) =>
    api.get<PageOf<CompanyDelivery>>("/integrations/deliveries", { ...q, page_size: 25 }),
};

// --- Platform console -----------------------------------------------------------------------------

export interface PlatformTenantHealth {
  tenant_id: string;
  name: string;
  slug: string;
  status: string;
  health: "attention" | "warnings" | "ok" | "inactive";
  active_users: number;
  employees: number;
  requests: number;
  server_errors: number;
  server_error_rate: number | null;
  failed_deliveries: number;
  failed_emails: number;
  failed_pushes: number;
  failed_workflow_runs: number;
}

export interface PlatformOperations {
  generated_at: string;
  days: number;
  worker: {
    last_periodic_pass: string | null;
    stale: boolean;
    jobs: { job: string; runs: number; failures: number; last_run_at: string | null; last_failure_at: string | null; avg_ms: number | null; max_ms: number | null; processed: number }[];
    recent_failures: { job: string; at: string; error: string | null }[];
  };
  integrations: { connections_by_status: Record<string, number>; pending_deliveries: number };
  totals: { failed_deliveries: number; failed_emails: number; failed_pushes: number; failed_workflow_runs: number };
  api: ApiSummary;
  tenants: PlatformTenantHealth[];
}

export interface FeatureFlag {
  key: string;
  description: string;
  enabled: boolean;
  reason: string | null;
  updated_by: string | null;
  updated_at: string | null;
}

export interface IncidentIn {
  title: string;
  severity: Severity;
  components: string[];
  public_message: string;
}

export const INCIDENT_COMPONENTS = ["api", "web_app", "workflows", "integrations", "notifications", "payroll", "reports", "ai", "billing"];

export const platformOpsApi = {
  operations: (days: number) => api.get<PlatformOperations>("/platform/operations", { days }),
  flags: () => api.get<FeatureFlag[]>("/platform/flags"),
  setFlag: (key: string, enabled: boolean, reason: string) => api.put<FeatureFlag[]>(`/platform/flags/${key}`, { enabled, reason }),
  incidents: () => api.get<Incident[]>("/platform/incidents"),
  openIncident: (body: IncidentIn) => api.post<Incident>("/platform/incidents", body),
  updateIncident: (id: string, body: { status: IncidentStatus; message: string }) =>
    api.post<Incident>(`/platform/incidents/${id}/updates`, body),
  verifyAudit: () => api.post<AuditVerification>("/platform/audit/verify"),
};
