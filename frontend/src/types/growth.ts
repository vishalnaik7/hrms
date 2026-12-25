// Growth plan (Phase 8): workflow automation, custom reports, headcount planning, pre-boarding.

// --- Workflows ------------------------------------------------------------------------------

export type FieldType = "ref" | "enum" | "number" | "date" | "string";

export interface TriggerField {
  name: string;
  label: string;
  type: FieldType;
  ref: string | null;
  values: string[];
  operators: string[];
}

export interface TriggerDef {
  key: string;
  label: string;
  description: string;
  feature: string | null;
  fields: TriggerField[];
}

export interface WorkflowCatalog {
  triggers: TriggerDef[];
  operators: Record<string, string>;
  actions: { type: StepType; label: string; description: string }[];
  limits: { max_conditions: number; max_steps: number; max_depth: number };
}

export interface Condition {
  field: string;
  op: string;
  value?: unknown;
}

export type PartyKind = "employee" | "manager" | "role" | "user";
export interface Party {
  kind: PartyKind;
  role_id?: number | null;
  user_id?: string | null;
}

export type StepType = "notify" | "email" | "create_task" | "approval" | "wait" | "audit" | "start_workflow" | "branch" | "goto" | "webhook" | "sms";
export type Step =
  | { type: "notify" | "email"; recipient: Party; title: string; body?: string | null }
  | { type: "create_task"; title: string; description?: string | null; assignee: Party; due_in_days: number; employee_visible?: boolean }
  | {
      type: "approval";
      approver: Party;
      title: string;
      instructions?: string | null;
      timeout_days: number;
      // Phase 11: parallel approvers and escalation.
      additional_approvers?: Party[];
      mode?: "all" | "any";
      escalate_to?: Party | null;
      escalation_days?: number;
    }
  | { type: "wait"; days: number }
  | { type: "audit"; note: string }
  | { type: "start_workflow"; workflow_id: string }
  | { type: "branch"; conditions: Condition[]; match: "all" | "any"; else_step: number }
  | { type: "goto"; step: number }
  | { type: "webhook"; url: string }
  | { type: "sms"; recipient: Party; text: string };

export interface Definition {
  conditions: Condition[];
  steps: Step[];
}

export type WorkflowStatus = "draft" | "active" | "paused" | "archived";

export interface Workflow {
  id: string;
  name: string;
  description: string | null;
  trigger: string;
  trigger_label: string;
  status: WorkflowStatus;
  draft: Definition;
  draft_changed: boolean;
  current_version: number | null;
  last_validated_at: string | null;
  created_at: string;
  updated_at: string;
  runs_last_30_days: number;
  webhook_secret_set?: boolean;
  failed_last_30_days: number;
}

export interface WorkflowVersion {
  id: string;
  version: number;
  trigger: string;
  definition: Definition;
  published_at: string;
  published_by: string | null;
}

export interface WorkflowDetail extends Workflow {
  versions: WorkflowVersion[];
}

export interface ValidationIssue {
  path: string;
  message: string;
  severity: "error" | "warning";
}

export interface ValidationResult {
  valid: boolean;
  issues: ValidationIssue[];
  preview: string[];
}

export interface Execution {
  id: string;
  workflow_id: string;
  workflow_name: string;
  version: number;
  event_type: string;
  employee: string | null;
  status: "queued" | "running" | "waiting_approval" | "waiting_until" | "succeeded" | "stopped" | "failed" | "paused" | "cancelled";
  paused_from?: string | null;
  current_step: number;
  attempts: number;
  error_summary: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  next_attempt_at: string | null;
}

export interface ExecutionDetail extends Execution {
  steps: { step_index: number; step_type: string; status: string; summary: string | null; finished_at: string }[];
  definition: Definition;
}

export interface WorkflowApproval {
  id: string;
  execution_id: string;
  workflow_name: string;
  title: string;
  instructions: string | null;
  employee: string | null;
  status: "pending" | "approved" | "rejected" | "expired";
  due_at: string | null;
  created_at: string;
  decided_by: string | null;
  decided_at: string | null;
  comment: string | null;
  can_decide: boolean;
}

// --- Report builder -------------------------------------------------------------------------

export interface RbField {
  id: string;
  label: string;
  type: FieldType;
  ref: string | null;
  values: string[];
  operators: string[];
  aggregations: string[];
  groupable: boolean;
  sensitivity: "standard" | "personal" | "compensation";
  available: boolean;
}

export interface RbSource {
  key: string;
  label: string;
  description: string;
  date_field: string | null;
  max_days: number | null;
  available: boolean;
  reason: string | null;
  fields: RbField[];
}

export type Chart = "table" | "bar" | "line" | "pie" | "kpi";

export interface RbDefinition {
  source: string;
  fields: string[];
  filters: { field: string; op: string; value?: unknown }[];
  group_by: { field: string; bucket: "none" | "month" | "year" }[];
  aggregations: { fn: string; field?: string | null }[];
  sort: { key: string; direction: "asc" | "desc" }[];
  date_range: { period: string; start?: string | null; end?: string | null } | null;
  chart: Chart;
}

export interface RbResult {
  columns: { key: string; label: string; type: string }[];
  rows: (string | number | null)[][];
  truncated: boolean;
  chart: Chart;
  range_start: string | null;
  range_end: string | null;
}

export interface CustomReport {
  id: string;
  name: string;
  description: string | null;
  source: string;
  source_label: string;
  definition: RbDefinition;
  chart: Chart;
  visibility: "private" | "shared";
  shared_role_ids: number[];
  owner: string | null;
  is_owner: boolean;
  can_edit: boolean;
  created_at: string;
  updated_at: string;
}

// --- Headcount ------------------------------------------------------------------------------

export type ScenarioStatus = "draft" | "submitted" | "approved" | "rejected" | "archived";

export interface Scenario {
  id: string;
  name: string;
  description: string | null;
  assumptions: string | null;
  period_start: string;
  period_end: string;
  department_ids: string[];
  location_ids: string[];
  status: ScenarioStatus;
  version: number;
  baseline_headcount: number | null;
  created_by: string | null;
  submitted_by: string | null;
  submitted_at: string | null;
  decided_by: string | null;
  decided_at: string | null;
  decision_comment: string | null;
  planned_total: number;
  budget_total: string | null;
  budget_visible: boolean;
  can_decide: boolean;
  created_at: string;
  updated_at: string;
}

export interface PlannedPosition {
  id: string;
  title: string;
  department_id: string | null;
  department: string | null;
  location_id: string | null;
  location: string | null;
  designation_id: string | null;
  employment_type: string;
  planned_count: number;
  filled_count: number;
  target_start_date: string;
  budget_amount: string | null;
  budget_currency: string | null;
  status: "planned" | "on_hold" | "cancelled";
  notes: string | null;
  manager_employee_id: string | null;
  fills: { employee_id: string; employee_name: string; employee_code: string; filled_at: string }[];
}

export interface ScenarioDetail extends Scenario {
  positions: PlannedPosition[];
  departures: { month: string; department_id: string | null; department: string | null; departures: number }[];
  history: { version: number; event: string; actor: string | null; comment: string | null; created_at: string }[];
}

export interface PositionWrite {
  title: string;
  department_id?: string | null;
  location_id?: string | null;
  employment_type: string;
  planned_count: number;
  target_start_date: string;
  budget_amount?: string | null;
  budget_currency?: string | null;
  status: PlannedPosition["status"];
  notes?: string | null;
}

export interface MetricRow {
  key: string;
  label: string;
  approved_headcount: number | null;
  active_employees: number;
  planned_positions: number;
  filled_positions: number;
  open_positions: number;
  remaining_capacity: number | null;
}

export interface HeadcountSummary {
  scenario_id: string | null;
  scenario_name: string | null;
  as_of: string;
  totals: MetricRow;
  by_department: MetricRow[];
  by_location: MetricRow[];
  months: { month: string; actual: number | null; forecast: number | null; planned_hires: number; expected_departures: number }[];
  definitions: Record<string, string>;
  // Phase 11: open hiring from Recruitment (counts only).
  recruitment_pipeline?: { department_id: string | null; department: string; open_requisitions: number; open_vacancies: number; accepted_offers_not_handed_over: number }[];
  recruitment_pipeline_unavailable?: string | null;
}

export interface CompareRow {
  id: string;
  name: string;
  status: ScenarioStatus;
  period_start: string;
  period_end: string;
  baseline: number;
  planned_hires: number;
  expected_departures: number;
  forecast_end: number;
  budget_total: string | null;
  by_department: Record<string, number>;
}

// --- Pre-boarding ---------------------------------------------------------------------------

export type PreboardingStatus = "draft" | "invited" | "in_progress" | "ready" | "joined" | "withdrawn";

export interface PreboardingTask {
  id: string;
  title: string;
  description: string | null;
  owner: "candidate" | "hr";
  kind: "task" | "document" | "information";
  assignee_user_id: string | null;
  assignee: string | null;
  document_category_id: string | null;
  document_category: string | null;
  due_date: string | null;
  overdue: boolean;
  status: "pending" | "completed" | "exception" | "cancelled";
  response_text: string | null;
  has_file: boolean;
  exception_note: string | null;
  completed_at: string | null;
  completed_by_candidate: boolean;
}

export interface PreboardingRecord {
  id: string;
  first_name: string;
  last_name: string;
  personal_email: string;
  phone: string | null;
  department_id: string | null;
  department: string | null;
  location_id: string | null;
  location: string | null;
  designation_id: string | null;
  designation: string | null;
  employment_type: string;
  planned_joining_date: string;
  hr_owner_user_id: string | null;
  hr_owner: string | null;
  manager_employee_id: string | null;
  manager: string | null;
  position_id: string | null;
  status: PreboardingStatus;
  employee_id: string | null;
  joined_at: string | null;
  version: number;
  tasks_total: number;
  tasks_done: number;
  tasks_overdue: number;
  exceptions: number;
  created_at: string;
}

export interface PreboardingDetail extends PreboardingRecord {
  joining_instructions: string | null;
  internal_notes: string | null;
  tasks: PreboardingTask[];
  invitations: { id: string; created_at: string; expires_at: string; revoked_at: string | null; last_used_at: string | null; active: boolean }[];
  possible_duplicates: { employee_id: string; employee_code: string; name: string; reason: string }[];
  template_version_id: string | null;
}

export interface PreboardingCreate {
  first_name: string;
  last_name: string;
  personal_email: string;
  phone?: string | null;
  department_id?: string | null;
  location_id?: string | null;
  employment_type: string;
  planned_joining_date: string;
  joining_instructions?: string | null;
  internal_notes?: string | null;
  use_template: boolean;
}

export interface JoinIn {
  mode: "create" | "link";
  employee_id?: string | null;
  employee_code?: string | null;
  work_email?: string | null;
  date_of_joining?: string | null;
  start_onboarding: boolean;
  confirm_open_tasks: boolean;
}

export interface JoinOut {
  record: PreboardingDetail;
  employee_id: string;
  documents_moved: number;
  onboarding_id: string | null;
  onboarding_error: string | null;
}

export interface PortalTask {
  id: string;
  title: string;
  description: string | null;
  kind: "task" | "document" | "information";
  document_category: string | null;
  due_date: string | null;
  status: "pending" | "completed";
  response_text: string | null;
  has_file: boolean;
}

export interface PortalView {
  first_name: string;
  company: string;
  planned_joining_date: string;
  department: string | null;
  location: string | null;
  designation: string | null;
  joining_instructions: string | null;
  hr_contact: string | null;
  status: PreboardingStatus;
  tasks: PortalTask[];
}
