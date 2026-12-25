/** Phase 18: leave year and accruals, statutory validation, compensation cycles, timesheets and
 * billable hours, continuous feedback, 1:1 meetings, recruitment analytics and grievances. */
import { api, apiRequest } from "@/api/client";
import type { PageOf } from "@/api/phase15";

type Fmt = "csv" | "xlsx" | "pdf";

/** Builds an API path with a query string for file downloads (``downloadFile`` takes a path). */
export function withQuery(path: string, q: Record<string, string | number | boolean | null | undefined>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(q)) if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  const s = p.toString();
  return s ? `${path}?${s}` : path;
}

// --- Leave year and accruals ---------------------------------------------------------------------

export type LeaveYearKind = "calendar" | "financial" | "custom";

export interface LeaveYearPeriod {
  start: string;
  end: string;
  label: string;
  start_month: number;
  kind: LeaveYearKind;
  transition: boolean;
}

export interface LeaveYearConfig {
  id: string;
  start_month: number;
  start_month_name: string;
  kind: LeaveYearKind;
  effective_from: string;
  note: string | null;
  created_at: string;
  future: boolean;
}

export interface LeaveYearOverview {
  current: LeaveYearPeriod;
  next: LeaveYearPeriod;
  configs: LeaveYearConfig[];
  history: { id: string; start: string; end: string; label: string; kind: LeaveYearKind; status: string; closed_at: string | null }[];
}

export interface AccrualRun {
  id: string;
  as_of: string;
  trigger: "scheduled" | "manual";
  status: string;
  credited: number;
  capped: number;
  year_end_entries: number;
  expired: number;
  error: string | null;
  started_at: string;
  finished_at: string | null;
}

export interface AccrualEntry {
  id: string;
  leave_type_id: string;
  leave_type: string;
  period_key: string;
  period_start: string;
  basis: string;
  entitled: string;
  credited: string;
  capped: boolean;
  created_at: string;
}

export const leaveYearApi = {
  overview: () => api.get<LeaveYearOverview>("/leave/year"),
  addConfig: (body: { start_month: number; effective_from: string; note?: string | null }) => api.post<LeaveYearConfig>("/leave/year/configs", body),
  deleteConfig: (id: string) => api.delete<void>(`/leave/year/configs/${id}`),
  runAccruals: () => api.post<AccrualRun>("/leave/accruals/run"),
  runs: (page = 1) => api.get<PageOf<AccrualRun>>("/leave/accruals/runs", { page }),
  history: (q: { employee_id?: string; leave_type_id?: string; page?: number }) => api.get<PageOf<AccrualEntry>>("/leave/accruals/history", { ...q }),
};

// --- Statutory validation -----------------------------------------------------------------------

export const VALIDATION_KINDS = ["pf", "esi", "pt", "lwf", "gratuity"] as const;
export type ValidationKind = (typeof VALIDATION_KINDS)[number];

export interface ValidationRun {
  id: string;
  rule_set_id: string;
  params_hash: string;
  total: number;
  passed: number;
  failed: number;
  results: { case_id: string; name: string; passed: boolean; expected: Record<string, unknown>; actual: Record<string, unknown> | null; differences: Record<string, { expected: unknown; actual: unknown }>; error?: string }[];
  run_by: string | null;
  created_at: string;
}

export interface RuleValidation {
  id: string;
  rule_set_id: string;
  validation_run_id: string | null;
  params_hash: string;
  outcome: "validated" | "rejected";
  validator_user_id: string;
  validator_name: string;
  qualification: string;
  organisation: string | null;
  scope: string;
  evidence: { title: string; url?: string | null; reference?: string | null }[];
  created_at: string;
  revoked_at: string | null;
  revoked_by: string | null;
  revoke_reason: string | null;
}

export type ValidationState = "validated" | "rejected" | "not_validated" | "stale";

export interface ValidationRuleStatus {
  rule_id: string;
  kind: string;
  jurisdiction: string;
  name: string;
  effective_from: string;
  effective_until: string | null;
  unconfirmed: boolean;
  engine_cases: number | null;
  state: ValidationState | string;
  validation: RuleValidation | null;
  last_run: ValidationRun | null;
}

export interface ValidationStatus {
  disclaimer: string;
  statutory_mode: string;
  production_enabled: boolean;
  production_enabled_by: string | null;
  production_enabled_at: string | null;
  production_note: string | null;
  ready_for_production: boolean;
  rules: ValidationRuleStatus[];
  validated: number;
  total: number;
}

export interface ValidationCase {
  id: string;
  kind: ValidationKind;
  jurisdiction: string;
  name: string;
  inputs: Record<string, unknown>;
  expected: Record<string, unknown>;
  source: string;
  status: "active" | "retired";
  created_by: string | null;
  created_at: string;
  updated_at: string;
}

export interface ValidationWrite {
  outcome: "validated" | "rejected";
  validation_run_id?: string | null;
  validator_name: string;
  qualification: string;
  organisation?: string | null;
  scope: string;
  evidence: { title: string; url?: string | null; reference?: string | null }[];
}

const C = "/payroll/compliance";
export const validationApi = {
  status: () => api.get<ValidationStatus>(`${C}/validation`),
  exportPath: (format: Fmt) => withQuery(`${C}/validation/export`, { format }),
  cases: (q: { kind?: string; jurisdiction?: string; status?: string; page?: number }) => api.get<PageOf<ValidationCase>>(`${C}/validation/cases`, { ...q }),
  createCase: (body: { kind: ValidationKind; jurisdiction: string; name: string; inputs: Record<string, unknown>; expected: Record<string, unknown>; source: string }) =>
    api.post<ValidationCase>(`${C}/validation/cases`, body),
  retireCase: (id: string) => api.post<ValidationCase>(`${C}/validation/cases/${id}/retire`),
  run: (ruleId: string) => api.post<ValidationRun>(`${C}/rules/${ruleId}/validation-runs`),
  runs: (ruleId: string) => api.get<PageOf<ValidationRun>>(`${C}/rules/${ruleId}/validation-runs`),
  record: (ruleId: string, body: ValidationWrite) => api.post<RuleValidation>(`${C}/rules/${ruleId}/validations`, body),
  revoke: (id: string, reason: string) => api.post<RuleValidation>(`${C}/validations/${id}/revoke`, { reason }),
  production: (enable: boolean, note: string) => api.post<unknown>(`${C}/validation/production`, { enable, note }),
};

// --- Compensation -------------------------------------------------------------------------------

export type CycleStatus = "draft" | "open" | "closed" | "applied" | "cancelled";
export type ProposalStatus = "draft" | "submitted" | "approved" | "rejected" | "applied" | "withdrawn";

export interface CompCycle {
  id: string;
  name: string;
  effective_date: string;
  status: CycleStatus;
  department_ids: string[];
  designation_ids: string[];
  employment_types: string[];
  min_service_months: number | null;
  budget_percent: string | null;
  currency: string;
  note: string | null;
  created_by: string | null;
  applied_by: string | null;
  applied_at: string | null;
  created_at: string;
  updated_at: string;
  version: number;
  proposal_counts: Partial<Record<ProposalStatus, number>>;
}

export interface CycleWrite {
  name: string;
  effective_date: string;
  department_ids?: string[];
  designation_ids?: string[];
  employment_types?: string[];
  min_service_months?: number | null;
  budget_percent?: string | null;
  note?: string | null;
}

export interface CompProposal {
  id: string;
  cycle_id: string;
  employee: { id: string; name: string; employee_code: string } | null;
  current_monthly: string;
  current_annual_ctc: string | null;
  change_type: "percent" | "fixed";
  change_value: string;
  proposed_monthly: string;
  proposed_annual_ctc: string | null;
  increase_monthly: string;
  increase_percent: string | null;
  currency: string;
  justification: string | null;
  status: ProposalStatus;
  proposed_by: string | null;
  submitted_at: string | null;
  decided_by: string | null;
  decided_at: string | null;
  decision_comment: string | null;
  applied_salary_configuration_id: string | null;
  applied_at: string | null;
  has_letter: boolean;
  created_at: string;
  version: number;
}

export interface EligibleEmployee {
  employee_id: string;
  name: string;
  employee_code: string;
  current_monthly: string | null;
  has_salary: boolean;
  has_proposal: boolean;
}

export interface CycleBudget {
  currency: string;
  eligible_monthly_total: string;
  budget_percent: string | null;
  budget_monthly: string | null;
  proposed_increase_monthly: string;
  approved_increase_monthly: string;
  over_budget: boolean;
}

export const compensationApi = {
  cycles: (q: { status?: string; page?: number } = {}) => api.get<PageOf<CompCycle>>("/compensation/cycles", { ...q }),
  cycle: (id: string) => api.get<CompCycle>(`/compensation/cycles/${id}`),
  createCycle: (body: CycleWrite) => api.post<CompCycle>("/compensation/cycles", body),
  transition: (id: string, to: "open" | "closed" | "cancelled") => api.post<CompCycle>(`/compensation/cycles/${id}/transition`, { to }),
  apply: (id: string) => api.post<CompCycle>(`/compensation/cycles/${id}/apply`),
  eligible: (id: string, q: { q?: string; page?: number } = {}) => api.get<PageOf<EligibleEmployee>>(`/compensation/cycles/${id}/eligible`, { ...q }),
  budget: (id: string) => api.get<CycleBudget>(`/compensation/cycles/${id}/budget`),
  proposals: (id: string, q: { status?: string; page?: number } = {}) => api.get<PageOf<CompProposal>>(`/compensation/cycles/${id}/proposals`, { ...q }),
  propose: (cycleId: string, body: { employee_id: string; change_type: "percent" | "fixed"; change_value: string; justification?: string | null }) =>
    api.post<CompProposal>(`/compensation/cycles/${cycleId}/proposals`, body),
  updateProposal: (id: string, body: { change_type?: "percent" | "fixed"; change_value?: string; justification?: string | null; version?: number }) =>
    api.patch<CompProposal>(`/compensation/proposals/${id}`, body),
  submit: (id: string) => api.post<CompProposal>(`/compensation/proposals/${id}/submit`),
  withdraw: (id: string) => api.post<CompProposal>(`/compensation/proposals/${id}/withdraw`),
  decide: (id: string, approve: boolean, comment: string | null) => api.post<CompProposal>(`/compensation/proposals/${id}/decision`, { approve, comment }),
  myLetters: () => api.get<{ proposal_id: string; cycle: string | null; effective_date: string | null; issued_on: string | null }[]>("/compensation/my-letters"),
  letterPath: (proposalId: string) => `/compensation/proposals/${proposalId}/letter`,
};

// --- Timesheets ---------------------------------------------------------------------------------

export type SheetStatus = "draft" | "submitted" | "approved" | "rejected";

export interface TimeEntryRow {
  id: string;
  task_id: string;
  task: string;
  project_id: string;
  project: string;
  client_name: string | null;
  work_date: string;
  minutes: number;
  billable: boolean;
  note: string | null;
}

export interface WeekSheet {
  id: string | null;
  user_id: string;
  user_name: string | null;
  employee_id: string | null;
  week_start: string;
  week_end: string;
  status: SheetStatus;
  total_minutes: number;
  billable_minutes: number;
  per_day: Record<string, number>;
  entries: TimeEntryRow[];
  submitted_at: string | null;
  decided_by: string | null;
  decided_at: string | null;
  decision_comment: string | null;
  version: number | null;
  editable: boolean;
  events?: { action: string; from_status: string | null; to_status: string | null; actor_user_id: string | null; comment: string | null; created_at: string }[];
}

export interface SheetSummary {
  id: string;
  user_id: string;
  user_name: string | null;
  employee_id: string | null;
  week_start: string;
  status: SheetStatus;
  total_minutes: number;
  billable_minutes: number;
  submitted_at: string | null;
  decided_at: string | null;
  can_decide: boolean;
}

export interface BillingRate {
  id: string;
  project_id: string | null;
  project: string | null;
  user_id: string | null;
  user: string | null;
  hourly_rate: string;
  currency: string;
  effective_from: string;
  created_at: string;
}

export interface BillableReport {
  from: string;
  to: string;
  group_by: "project" | "employee" | "client";
  priced: boolean;
  items: { key: string; label: string; hours: string; minutes: number; unrated_minutes: number | null; amounts: Record<string, string> | null }[];
  approved_billable_minutes: number;
  not_yet_billable_minutes: number;
  totals: Record<string, string> | null;
  note: string;
}

export interface BillableQuery {
  from: string;
  to: string;
  group_by?: "project" | "employee" | "client";
  project_id?: string;
}

export const timesheetApi = {
  week: (weekStart: string) => api.get<WeekSheet>("/timesheets/week", { week_start: weekStart }),
  tasks: (q?: string) => api.get<{ task_id: string; task: string; project_id: string; project: string; billable_default: boolean }[]>("/timesheets/tasks", { q }),
  addEntry: (body: { task_id: string; work_date: string; minutes: number; note?: string | null; billable?: boolean | null }) => api.post<WeekSheet>("/timesheets/entries", body),
  updateEntry: (id: string, body: { minutes?: number; note?: string | null; billable?: boolean }) => api.patch<WeekSheet>(`/timesheets/entries/${id}`, body),
  deleteEntry: (id: string) => api.delete<WeekSheet>(`/timesheets/entries/${id}`),
  submit: (weekStart: string, version: number | null) => api.post<WeekSheet>("/timesheets/submit", { week_start: weekStart, version }),
  list: (q: { status?: string; week_start?: string; employee_id?: string; mine?: boolean; page?: number }) => api.get<PageOf<SheetSummary>>("/timesheets", { ...q }),
  sheet: (id: string) => api.get<WeekSheet>(`/timesheets/${id}`),
  decide: (id: string, approve: boolean, comment: string | null) => api.post<WeekSheet>(`/timesheets/${id}/decision`, { approve, comment }),
  reopen: (id: string, reason: string) => api.post<WeekSheet>(`/timesheets/${id}/reopen`, { reason }),
  settings: () => api.get<{ lock_before: string | null; updated_at: string | null }>("/timesheets/settings"),
  saveSettings: (lock_before: string | null) => api.put<{ lock_before: string | null; updated_at: string | null }>("/timesheets/settings", { lock_before }),
  rates: (projectId?: string) => api.get<BillingRate[]>("/timesheets/rates", { project_id: projectId }),
  createRate: (body: { project_id?: string | null; user_id?: string | null; hourly_rate: string; currency: string; effective_from: string }) => api.post<BillingRate>("/timesheets/rates", body),
  deleteRate: (id: string) => api.delete<void>(`/timesheets/rates/${id}`),
  billable: (q: BillableQuery) => api.get<BillableReport>("/timesheets/billable", { ...q }),
  billablePath: (q: BillableQuery, format: Fmt) => withQuery("/timesheets/billable", { ...q, format }),
};

/** Monday of the week containing ``day`` (ISO date, local calendar). */
export function mondayOf(day: Date): string {
  const d = new Date(day.getFullYear(), day.getMonth(), day.getDate());
  d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
  return isoDay(d);
}

export function isoDay(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

export function addDays(iso: string, n: number): string {
  const [y, m, d] = iso.split("-").map(Number);
  return isoDay(new Date(y!, m! - 1, d! + n));
}

export const hours = (minutes: number) => (minutes / 60).toFixed(minutes % 60 ? 2 : 0);

// --- Feedback and 1:1s --------------------------------------------------------------------------

export type FeedbackKind = "praise" | "constructive" | "general";

export interface FeedbackEntry {
  id: string;
  giver_user_id: string | null;
  giver: string | null;
  recipient_employee_id: string;
  recipient: string | null;
  relationship: string;
  kind: FeedbackKind;
  visibility: "shared" | "manager_only";
  body: string;
  request_id: string | null;
  created_at: string;
}

export interface FeedbackRequest {
  id: string;
  requester_user_id: string;
  requester: string | null;
  responder_user_id: string;
  responder: string | null;
  subject_employee_id: string | null;
  subject: string | null;
  message: string | null;
  due_date: string | null;
  status: "open" | "completed" | "declined" | "cancelled";
  created_at: string;
  responded_at: string | null;
}

export interface Colleague {
  user_id: string;
  employee_id: string;
  name: string;
}

export const feedbackApi = {
  give: (body: { recipient_employee_id: string; kind: FeedbackKind; visibility: "shared" | "manager_only"; body: string; request_id?: string | null }) =>
    api.post<FeedbackEntry>("/feedback", body),
  list: (q: { scope: "received" | "given" | "team" | "all"; employee_id?: string; kind?: string; page?: number }) =>
    api.get<PageOf<FeedbackEntry> & { notice: string }>("/feedback", { ...q }),
  summary: (employeeId?: string) =>
    api.get<{ employee_id: string; since: string; by_kind: Record<FeedbackKind, number>; total: number; notice: string }>("/feedback/summary", { employee_id: employeeId }),
  colleagues: (q?: string) => api.get<Colleague[]>("/feedback/colleagues", { q }),
  request: (body: { responder_user_id: string; subject_employee_id?: string | null; message?: string | null; due_date?: string | null }) =>
    api.post<FeedbackRequest>("/feedback/requests", body),
  requests: (q: { direction: "incoming" | "outgoing"; status?: string; page?: number }) => api.get<PageOf<FeedbackRequest>>("/feedback/requests", { ...q }),
  decline: (id: string) => api.post<FeedbackRequest>(`/feedback/requests/${id}/decline`),
  cancel: (id: string) => api.post<FeedbackRequest>(`/feedback/requests/${id}/cancel`),
  remove: (id: string, reason: string) => apiRequest<void>(`/feedback/${id}`, { method: "DELETE", body: { reason } }),
};

export interface AgendaItem {
  id?: string | null;
  text: string;
  done: boolean;
  added_by?: string | null;
}

export interface MeetingSummary {
  id: string;
  series_id: string;
  manager_employee_id: string;
  manager: string | null;
  employee_id: string;
  employee: string | null;
  scheduled_at: string;
  duration_minutes: number;
  recurrence: "none" | "weekly" | "biweekly" | "monthly";
  status: "scheduled" | "completed" | "cancelled";
  title: string | null;
  follow_up_date: string | null;
  completed_at: string | null;
  cancelled_at: string | null;
  my_role: "manager" | "employee" | null;
  version: number;
}

export interface ActionItem {
  id: string;
  meeting_id: string;
  title: string;
  owner_employee_id: string | null;
  owner: string | null;
  due_date: string | null;
  done: boolean;
  done_at: string | null;
  created_at: string;
}

export interface MeetingDetail extends MeetingSummary {
  agenda?: AgendaItem[];
  shared_notes?: string | null;
  action_items?: ActionItem[];
  my_private_note?: string | null;
}

export const oneOnOneApi = {
  list: (q: { scope: "upcoming" | "past" | "all" | "company"; with_employee_id?: string; page?: number }) => api.get<PageOf<MeetingSummary>>("/one-on-ones", { ...q }),
  get: (id: string) => api.get<MeetingDetail>(`/one-on-ones/${id}`),
  create: (body: { with_employee_id: string; scheduled_at: string; duration_minutes: number; recurrence: string; title?: string | null; agenda?: AgendaItem[] }) =>
    api.post<MeetingDetail>("/one-on-ones", body),
  update: (id: string, body: Partial<{ scheduled_at: string; duration_minutes: number; title: string | null; agenda: AgendaItem[]; shared_notes: string | null; version: number }>) =>
    api.patch<MeetingDetail>(`/one-on-ones/${id}`, body),
  privateNote: (id: string, body: string | null) => api.put<MeetingDetail>(`/one-on-ones/${id}/private-note`, { body }),
  addItem: (id: string, body: { title: string; owner_employee_id?: string | null; due_date?: string | null }) => api.post<MeetingDetail>(`/one-on-ones/${id}/action-items`, body),
  setItemDone: (itemId: string, done: boolean) => api.post<MeetingDetail>(`/one-on-ones/action-items/${itemId}`, { done }),
  complete: (id: string, follow_up_date: string | null) => api.post<MeetingDetail>(`/one-on-ones/${id}/complete`, { follow_up_date }),
  cancel: (id: string, series: boolean) => api.post<MeetingDetail>(`/one-on-ones/${id}/cancel`, { series }),
};

// --- Recruitment analytics ----------------------------------------------------------------------

export interface DayStats {
  count: number;
  median_days: string | null;
  average_days: string | null;
}

export interface RecruitmentAnalytics {
  from: string;
  to: string;
  scope: "company" | "my_requisitions";
  note: string;
  applications: { total: number; active: number; hired: number; rejected: number; withdrawn: number };
  funnel: { stage_id: string | null; key: string; label: string; count: number; conversion_pct: string | null }[];
  sources: { source: string; applications: number; hired: number; hire_rate_pct: string | null }[];
  time_to_hire: DayStats;
  time_to_fill: DayStats;
  hires_by_department: { department_id: string | null; department: string; hires: number }[];
  offers: { sent: number; accepted: number; declined: number; expired: number; pending: number; acceptance_rate_pct: string | null };
  interviews: { total: number; completed: number; cancelled: number; no_show: number; scheduled: number; per_hire: string | null };
  requisitions: { open: number; open_vacancies: number; by_status: Record<string, number>; open_age: DayStats };
  top_rejection_reasons: { reason: string; count: number }[];
}

export interface AnalyticsQuery {
  from: string;
  to: string;
  requisition_id?: string;
  department_id?: string;
}

export const recruitmentAnalyticsApi = {
  get: (q: AnalyticsQuery) => api.get<RecruitmentAnalytics>("/recruitment/analytics", { ...q }),
  exportPath: (q: AnalyticsQuery, format: Fmt) => withQuery("/recruitment/analytics", { ...q, format }),
};

// --- Grievances ---------------------------------------------------------------------------------

export type GrievanceStatus = "submitted" | "acknowledged" | "investigating" | "resolved" | "closed" | "withdrawn" | "rejected";
export type GrievancePriority = "low" | "normal" | "high" | "urgent";
export type GrievanceAction = "acknowledge" | "investigate" | "resolve" | "close" | "reject";

export interface GrievanceCategory {
  id: string;
  name: string;
  description: string | null;
  sla_days: number;
  sensitive: boolean;
  status: "active" | "inactive";
}

export interface GrievanceSummary {
  id: string;
  reference: string;
  category: string | null;
  category_id: string;
  subject: string;
  status: GrievanceStatus;
  priority: GrievancePriority;
  confidential: boolean;
  due_at: string;
  overdue: boolean;
  created_at: string;
  resolved_at: string | null;
  closed_at: string | null;
  // Handler-only fields (absent for the complainant's own view)
  complainant_employee_id?: string | null;
  complainant?: string | null;
  assigned_to?: string | null;
  assignee?: string | null;
  escalation_level?: number;
}

export interface GrievanceDetail extends GrievanceSummary {
  description: string;
  resolution: string | null;
  respondent_employee_id: string | null;
  respondent: string | null;
  messages: { id: string; author: string | null; body: string; internal: boolean; created_at: string }[];
  history: { action: string; from_status: string | null; to_status: string | null; actor: string | null; note: string | null; internal: boolean; created_at: string }[];
  is_handler: boolean;
  is_complainant: boolean;
  version: number;
}

export interface GrievanceReport {
  total: number;
  open: number;
  overdue: number;
  escalated: number;
  by_status: Record<string, number>;
  by_category: Record<string, number>;
  by_priority: Record<string, number>;
  average_resolution_days: string | null;
  includes_confidential: boolean;
}

export const grievanceApi = {
  categories: (includeInactive = false) => api.get<GrievanceCategory[]>("/grievances/categories", { include_inactive: includeInactive }),
  createCategory: (body: Omit<GrievanceCategory, "id">) => api.post<GrievanceCategory>("/grievances/categories", body),
  updateCategory: (id: string, body: Omit<GrievanceCategory, "id">) => api.put<GrievanceCategory>(`/grievances/categories/${id}`, body),
  submit: (body: { category_id: string; subject: string; description: string; respondent_employee_id?: string | null; confidential: boolean; priority: GrievancePriority }) =>
    api.post<GrievanceDetail>("/grievances/cases", body),
  mine: (page = 1) => api.get<PageOf<GrievanceSummary>>("/grievances/mine", { page }),
  cases: (q: { status?: string; category_id?: string; priority?: string; assigned_to_me?: boolean; overdue?: boolean; page?: number }) =>
    api.get<PageOf<GrievanceSummary>>("/grievances/cases", { ...q }),
  get: (id: string) => api.get<GrievanceDetail>(`/grievances/cases/${id}`),
  update: (id: string, body: { priority?: GrievancePriority; confidential?: boolean }) => api.patch<GrievanceDetail>(`/grievances/cases/${id}`, body),
  transition: (id: string, action: GrievanceAction, note: string | null, version?: number) =>
    api.post<GrievanceDetail>(`/grievances/cases/${id}/transition`, { action, note, version }),
  assign: (id: string, userId: string | null) => api.post<GrievanceDetail>(`/grievances/cases/${id}/assign`, { user_id: userId }),
  message: (id: string, body: string, internal: boolean) => api.post<GrievanceDetail>(`/grievances/cases/${id}/messages`, { body, internal }),
  withdraw: (id: string, reason: string | null) => api.post<GrievanceDetail>(`/grievances/cases/${id}/withdraw`, { reason }),
  reopen: (id: string, reason: string) => api.post<GrievanceDetail>(`/grievances/cases/${id}/reopen`, { reason }),
  report: () => api.get<GrievanceReport>("/grievances/report"),
  handlers: (confidential = false) => api.get<{ user_id: string; name: string | null }[]>("/grievances/handlers", { confidential }),
};
