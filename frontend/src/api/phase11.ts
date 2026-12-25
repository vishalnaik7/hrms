import { api } from "@/api/client";
import type { ExecutionDetail } from "@/types/growth";

export interface Paged<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

// --- Enterprise dashboard ------------------------------------------------------------------------

export interface DashboardMetric {
  key: string;
  label: string;
  value: number | null;
  unit: string | null;
  secondary: number | null;
  link: string | null;
}

export interface DashboardSeries {
  key: string;
  label: string;
  points: [string, number][];
}

export interface DashboardSection {
  key: string;
  title: string;
  available: boolean;
  reason: "not_in_plan" | "no_permission" | "not_implemented" | null;
  note: string | null;
  metrics: DashboardMetric[];
  series: DashboardSeries[];
}

export interface EnterpriseDashboard {
  scope: "company" | "team";
  start: string;
  end: string;
  department_id: string | null;
  location_id: string | null;
  generated_at: string;
  sections: DashboardSection[];
}

export interface DashboardFilters {
  start?: string;
  end?: string;
  department_id?: string;
  location_id?: string;
}

export const enterpriseApi = {
  dashboard: (f: DashboardFilters) => api.get<EnterpriseDashboard>("/enterprise-dashboard", { ...f }),
  exportPath: (f: DashboardFilters) => {
    const p = new URLSearchParams(Object.entries(f).filter(([, v]) => v) as [string, string][]);
    const q = p.toString();
    return `/enterprise-dashboard/export${q ? `?${q}` : ""}`;
  },
};

// --- Workflows (Phase 11 additions) --------------------------------------------------------------

export interface WorkflowTemplate {
  key: string;
  name: string;
  description: string;
  trigger: string;
  trigger_label: string;
  note: string | null;
  available: boolean;
  reason: string | null;
}

export const workflowExtrasApi = {
  templates: () => api.get<WorkflowTemplate[]>("/workflows/templates"),
  fromTemplate: (key: string) => api.post<{ id: string }>(`/workflows/templates/${key}`),
  control: (runId: string, action: "pause" | "resume" | "cancel") => api.post<ExecutionDetail>(`/workflows/runs/${runId}/${action}`),
};

// --- AI governance -------------------------------------------------------------------------------

export interface AiCost {
  amount: string;
  currency: string;
  basis: "admin_prices";
}

export interface AiGovernanceSettings {
  external_ai_enabled: boolean;
  policy_answers_enabled: boolean;
  assistant_actions_enabled: boolean;
  daily_request_limit: number | null;
  monthly_token_quota: number | null;
  input_price_per_mtok: string | null;
  output_price_per_mtok: string | null;
  price_currency: string | null;
  config_version: number;
}

export interface AiGovernance {
  provider: { provider: string; model: string | null; configured: boolean; note: string };
  settings: AiGovernanceSettings;
  prompt_versions: Record<string, string>;
  period_days: number;
  requests: number;
  failed: number;
  failure_rate: number | null;
  latency_ms: { p50: number | null; p95: number | null };
  tokens: { input: number; output: number };
  estimated_cost: AiCost | null;
  quota: { monthly_token_quota: number | null; used_this_month: number; remaining: number | null };
  by_outcome: { kind: string; status: string; requests: number }[];
  by_model: { provider: string; model: string; prompt_version: string | null; requests: number; input_tokens: number; output_tokens: number; estimated_cost: AiCost | null }[];
  tool_calls: { tool: string; status: string; count: number }[];
}

export interface AiConfigVersion {
  version: number;
  settings: AiGovernanceSettings;
  prompt_versions: Record<string, string>;
  changed_by: string | null;
  changed_at: string;
}

export type AiGovernanceUpdate = Partial<Omit<AiGovernanceSettings, "external_ai_enabled" | "config_version">>;

export const aiGovernanceApi = {
  get: (days = 30) => api.get<AiGovernance>("/assistant/governance", { days }),
  update: (body: AiGovernanceUpdate) => api.patch<AiGovernance>("/assistant/governance", body),
  history: () => api.get<AiConfigVersion[]>("/assistant/governance/history"),
};

// --- Integrations --------------------------------------------------------------------------------

export interface SystemIntegration {
  key: string;
  label: string;
  status: string;
  detail: string | null;
  managed_by: string;
  category?: string;
}

export interface IntegrationCategory {
  key: string;
  label: string;
  adapters: string[];
  installation: string[];
  availability: "installation" | "available" | "via_webhook" | "not_available";
}

export interface IntegrationProvider {
  key: string;
  label: string;
  direction: "outbound" | "inbound" | "feed";
  description: string;
  secret: "generated" | "entered" | null;
  config_fields: string[];
  category?: string;
  serves?: string[];
}

export interface IntegrationConnection {
  id: string;
  provider: string;
  provider_label: string;
  direction: "outbound" | "inbound" | "feed";
  name: string;
  enabled: boolean;
  config: { url?: string; events?: string[]; timeout_seconds?: number; include?: string[]; department_id?: string };
  secret_set: boolean;
  status: "unverified" | "ok" | "failing" | "suspended";
  last_check_at: string | null;
  last_check_message: string | null;
  consecutive_failures: number;
  created_at: string;
  endpoint?: string;
  secret?: string;
  /** Feed connections: the full subscription path with its token, shown once. */
  feed_path?: string;
  category?: string;
}

export interface IntegrationsOverview {
  system: SystemIntegration[];
  providers: IntegrationProvider[];
  events: { key: string; label: string }[];
  connections_available: boolean;
  connections: IntegrationConnection[];
  categories?: IntegrationCategory[];
}

export interface IntegrationDelivery {
  id: number;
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

export interface DeliveryHealth {
  period_days: number;
  channels: Record<"email" | "push", { by_status: Record<string, number>; stuck_pending: number }>;
  in_app: { created: number; read: number };
  failed_by_type: { type: string; count: number }[];
}

export const integrationsApi = {
  overview: () => api.get<IntegrationsOverview>("/integrations"),
  create: (body: { provider: string; name: string; config: Record<string, unknown>; secret?: string }) =>
    api.post<IntegrationConnection>("/integrations/connections", body),
  update: (id: string, body: { name?: string; enabled?: boolean; config?: Record<string, unknown>; secret?: string }) =>
    api.patch<IntegrationConnection>(`/integrations/connections/${id}`, body),
  rotate: (id: string) => api.post<IntegrationConnection>(`/integrations/connections/${id}/rotate-secret`),
  test: (id: string) => api.post<{ ok: boolean; status: number | null; message: string }>(`/integrations/connections/${id}/test`),
  remove: (id: string) => api.delete(`/integrations/connections/${id}`),
  deliveries: (id: string, page = 1) => api.get<Paged<IntegrationDelivery>>(`/integrations/connections/${id}/deliveries`, { page }),
  retry: (deliveryId: number) => api.post<{ id: number; status: string }>(`/integrations/deliveries/${deliveryId}/retry`),
  deliveryHealth: (days = 7) => api.get<DeliveryHealth>("/notifications/delivery", { days }),
  retryFailedEmails: () => api.post<{ queued: number }>("/notifications/delivery/retry-failed"),
};

// --- Notifications (Phase 11 filters) ------------------------------------------------------------

export interface NotificationModule {
  module: string;
  total: number;
  unread: number;
}

export const notificationExtrasApi = {
  modules: () => api.get<NotificationModule[]>("/notifications/modules"),
};
