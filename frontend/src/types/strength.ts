// Strength plan (Phase 7) API shapes. Mirrors backend/app/schemas/{templates,travel,assets,analytics,
// timeline,surveys,report_library,reminders,verification,sso,esignature}.py.
import type { EmployeeRef } from "@/types/api";

// --- Onboarding templates ---------------------------------------------------------------
export type TaskCategory = "hr" | "it" | "finance" | "facilities" | "manager" | "employee" | "compliance" | "other";
export type OwnerType = "employee" | "manager" | "record_creator" | "user";
export type ChecklistKind = "onboarding" | "offboarding";
/** Templates also serve pre-boarding (Growth plan). */
export type TemplateKind = ChecklistKind | "preboarding";

export interface TaskConditions {
  employment_types?: string[] | null;
  department_ids?: string[] | null;
  location_ids?: string[] | null;
  designation_ids?: string[] | null;
}

export interface TemplateTaskWrite {
  title: string;
  description?: string | null;
  category: TaskCategory;
  owner_type: OwnerType;
  owner_user_id?: string | null;
  due_offset_days: number;
  employee_visible: boolean;
  document_category_id?: string | null;
  conditions?: TaskConditions | null;
}

export interface TemplateTask extends TemplateTaskWrite {
  id: string;
  position: number;
  owner_name: string | null;
  document_category: string | null;
}

export interface TemplateSummary {
  id: string;
  kind: TemplateKind;
  name: string;
  description: string | null;
  status: "active" | "archived";
  department_id: string | null;
  location_id: string | null;
  designation_id: string | null;
  employment_type: string | null;
  department: string | null;
  location: string | null;
  designation: string | null;
  current_version: number | null;
  task_count: number;
  updated_at: string;
}

export interface TemplateVersion {
  id: string;
  version: number;
  note: string | null;
  created_at: string;
  created_by: string | null;
  task_count: number;
  records_using: number;
}

export interface TemplateDetail extends TemplateSummary {
  tasks: TemplateTask[];
  versions: TemplateVersion[];
}

export interface GenerateResult {
  template_id: string;
  template_name: string;
  version: number;
  created: number;
  skipped_existing: number;
  skipped_by_condition: number;
}

export interface OnboardingDashboard {
  kind: ChecklistKind;
  open_records: number;
  not_started: number;
  in_progress: number;
  completed_last_30_days: number;
  overdue_tasks: number;
  records_with_overdue: number;
  average_completion_percent: number | null;
  by_department: { department: string; open: number }[];
  overdue_by_category: { category: string; overdue: number }[];
}

export interface OverdueTask {
  task_id: string;
  record_id: string;
  title: string;
  category: string | null;
  employee: EmployeeRef;
  department: string | null;
  assignee: string | null;
  due_date: string;
  days_overdue: number;
}

export interface ActivityItem {
  action: string;
  actor: string | null;
  at: string;
  fields: string[];
}

// --- Travel -----------------------------------------------------------------------------
export type TravelStatus = "draft" | "submitted" | "under_review" | "approved" | "rejected" | "cancelled" | "completed";

export interface TravelWrite {
  purpose: string;
  origin?: string | null;
  destination: string;
  start_date: string;
  end_date: string;
  estimated_amount: string;
  currency: string;
  notes?: string | null;
}

export interface TravelRequest {
  id: string;
  employee: EmployeeRef;
  department: string | null;
  purpose: string;
  origin: string | null;
  destination: string;
  start_date: string;
  end_date: string;
  days: number;
  estimated_amount: string;
  currency: string;
  notes: string | null;
  status: TravelStatus;
  submitted_at: string | null;
  decided_at: string | null;
  decided_by: string | null;
  decision_comment: string | null;
  completed_at: string | null;
  created_at: string;
  version: number;
  attachment_count: number;
  can_edit: boolean;
  can_submit: boolean;
  can_withdraw: boolean;
  can_review: boolean;
  can_complete: boolean;
}

export interface TravelDetail extends TravelRequest {
  attachments: { id: string; name: string | null; content_type: string; size_bytes: number; uploaded_at: string }[];
  history: { action: string; actor: string | null; comment: string | null; at: string }[];
}

export interface BudgetRow {
  key: string;
  currency: string;
  trips: number;
  estimated_amount: string;
}

export interface TravelSummary {
  year: number;
  by_month: BudgetRow[];
  by_department: BudgetRow[];
  totals: BudgetRow[];
  pending: number;
}

// --- Assets -----------------------------------------------------------------------------
export type AssetStatus = "available" | "assigned" | "in_maintenance" | "lost" | "retired";
export type AssetCondition = "new" | "good" | "fair" | "poor" | "damaged";

export interface AssetCategory {
  id: string;
  name: string;
  code: string;
  status: string;
  asset_count: number;
}

export interface AssetWrite {
  asset_tag: string;
  category_id: string;
  make?: string | null;
  model?: string | null;
  serial_number?: string | null;
  condition: AssetCondition;
  location_id?: string | null;
  purchase_date?: string | null;
  notes?: string | null;
}

export interface Asset {
  id: string;
  asset_tag: string;
  category_id: string;
  condition: AssetCondition;
  make: string | null;
  model: string | null;
  serial_number: string | null;
  location_id: string | null;
  purchase_date: string | null;
  notes: string | null;
  category: string;
  status: AssetStatus;
  location: string | null;
  version: number;
  holder: EmployeeRef | null;
  assigned_at: string | null;
  expected_return_date: string | null;
  created_at: string;
  updated_at: string;
}

export interface AssetAssignment {
  id: string;
  employee: EmployeeRef;
  assigned_at: string;
  assigned_by: string | null;
  expected_return_date: string | null;
  condition_at_assignment: string;
  assignment_notes: string | null;
  returned_at: string | null;
  received_by: string | null;
  condition_at_return: string | null;
  return_notes: string | null;
  end_reason: string | null;
  overdue: boolean;
}

export interface AssetDetail extends Asset {
  assignments: AssetAssignment[];
}

export interface AssetEvent {
  id: number;
  event: string;
  employee: string | null;
  actor: string | null;
  details: Record<string, unknown> | null;
  occurred_at: string;
}

export interface MyAsset {
  asset_tag: string;
  category: string;
  make: string | null;
  model: string | null;
  serial_number: string | null;
  assigned_at: string;
  expected_return_date: string | null;
  returned_at: string | null;
  condition_at_assignment: string;
}

export interface AssetSummary {
  by_status: Record<AssetStatus, number>;
  by_category: ({ category: string; total: number } & Record<string, number | string>)[];
  overdue_returns: number;
  assigned_employees: number;
}

// --- People analytics -------------------------------------------------------------------
export interface AnalyticsSection {
  key: string;
  title: string;
  definition: string;
  available: boolean;
  reason: string | null;
  data: Record<string, unknown>;
}

export interface PeopleAnalytics {
  start: string;
  end: string;
  timezone: string;
  department_id: string | null;
  location_id: string | null;
  min_group_size: number;
  headcount: number;
  headcount_hidden: boolean;
  data_quality: { exited_without_exit_date: number };
  generated_at: string;
  sections: AnalyticsSection[];
}

export interface GroupCount {
  label: string;
  count: number | null;
  suppressed?: boolean;
}

// --- Timeline ---------------------------------------------------------------------------
export interface TimelineEvent {
  id: string;
  type: string;
  title: string;
  detail: string | null;
  occurred_at: string;
  actor: string | null;
  link: string | null;
}

export interface TimelinePage {
  employee_id: string;
  items: TimelineEvent[];
  page: number;
  page_size: number;
  has_more: boolean;
  types: string[];
}

// --- Surveys ----------------------------------------------------------------------------
export type SurveyKind = "exit" | "pulse" | "engagement";
export type QuestionType = "rating" | "scale_10" | "single_choice" | "multi_choice" | "yes_no" | "text";

export interface QuestionWrite {
  text: string;
  type: QuestionType;
  options?: string[] | null;
  required: boolean;
}

export interface Question extends QuestionWrite {
  id: string;
  position: number;
}

export interface SurveyWrite {
  kind: SurveyKind;
  title: string;
  description?: string | null;
  anonymous: boolean;
  questions: QuestionWrite[];
  audience: { all: boolean; department_ids?: string[]; location_ids?: string[] };
  opens_at?: string | null;
  closes_at?: string | null;
  response_days?: number | null;
  min_group_size: number;
  retention_days?: number | null;
}

export interface Survey {
  id: string;
  kind: SurveyKind;
  title: string;
  description: string | null;
  anonymous: boolean;
  status: "draft" | "open" | "closed" | "archived";
  audience: SurveyWrite["audience"] | null;
  opens_at: string | null;
  closes_at: string | null;
  response_days: number | null;
  min_group_size: number;
  retention_days: number | null;
  opened_at: string | null;
  closed_at: string | null;
  created_at: string;
  question_count: number;
  invited: number;
  completed: number;
  privacy_note: string;
}

export interface SurveyDetail extends Survey {
  questions: Question[];
}

export interface MySurvey {
  survey_id: string;
  kind: SurveyKind;
  title: string;
  description: string | null;
  anonymous: boolean;
  privacy_note: string;
  status: "pending" | "completed";
  due_on: string | null;
  closes_at: string | null;
  question_count: number;
}

export interface SurveyForm {
  survey_id: string;
  title: string;
  description: string | null;
  anonymous: boolean;
  privacy_note: string;
  questions: Question[];
}

export interface AnswerIn {
  question_id: string;
  number?: number | null;
  text?: string | null;
  choices?: number[] | null;
}

export interface QuestionResult {
  question_id: string;
  text: string;
  type: QuestionType;
  answered: number;
  average: number | null;
  distribution: { value: number; label: string; count: number }[] | null;
  texts: string[] | null;
}

export interface SurveyResults {
  survey_id: string;
  anonymous: boolean;
  invited: number;
  completed: number;
  responses: number;
  completion_rate: number | null;
  min_group_size: number;
  hidden: boolean;
  questions: QuestionResult[];
}

export interface IndividualResponse {
  response_id: string;
  employee_code: string | null;
  full_name: string | null;
  submitted_on: string;
  answers: Record<string, string>;
}

// --- Reports ----------------------------------------------------------------------------
export interface ReportFilters {
  period?: string | null;
  start?: string | null;
  end?: string | null;
  department_id?: string | null;
  location_id?: string | null;
  employment_type?: string | null;
  status?: string | null;
  leave_type_id?: string | null;
  category_id?: string | null;
}

export interface ReportDefinition {
  key: string;
  title: string;
  description: string;
  columns: string[];
  filters: { name: string; label: string; kind: string; options: string[] | null }[];
  available: boolean;
  reason: string | null;
}

export interface ReportPreview {
  report_key: string;
  columns: string[];
  rows: string[][];
  truncated: boolean;
  start: string | null;
  end: string | null;
}

export interface SavedReport {
  id: string;
  name: string;
  report_key: string;
  report_title: string;
  filters: ReportFilters;
  schedule: "none" | "daily" | "weekly" | "monthly";
  next_run_at: string | null;
  last_run_at: string | null;
  created_at: string;
}

export interface ReportRun {
  id: string;
  report_key: string;
  report_title: string;
  saved_report_id: string | null;
  saved_report_name: string | null;
  trigger: string;
  status: "queued" | "running" | "succeeded" | "failed" | "expired";
  row_count: number | null;
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  downloadable: boolean;
  // Phase 11: output format.
  format?: ReportFormat;
}

export type ReportFormat = "csv" | "xlsx" | "pdf";

// --- Reminders --------------------------------------------------------------------------
export interface ReminderRule {
  kind: string;
  description: string;
  enabled: boolean;
  days_before: number;
  repeat_every_days: number | null;
  max_reminders: number;
  configured: boolean;
  last_run_on: string | null;
}

// --- Attendance verification ------------------------------------------------------------
export type VerificationMode = "off" | "optional" | "required";

export interface VerificationPolicy {
  selfie_mode: VerificationMode;
  location_mode: VerificationMode;
  effective_selfie_mode: VerificationMode;
  effective_location_mode: VerificationMode;
  selfie_available: boolean;
  location_available: boolean;
  outside_action: "flag" | "block";
  max_accuracy_m: number;
  selfie_retention_days: number;
  location_retention_days: number;
  consent_version: number;
  purpose_text: string;
  active_geofences: number;
}

export interface MyVerificationPolicy {
  selfie_mode: VerificationMode;
  location_mode: VerificationMode;
  purpose_text: string;
  consent_version: number;
  selfie_consent: boolean;
  location_consent: boolean;
  exempt: boolean;
  outside_action: "flag" | "block";
  max_accuracy_m: number;
  selfie_retention_days: number;
  location_retention_days: number;
  verified_punch_required: boolean;
}

export interface Geofence {
  id: string;
  name: string;
  location_id: string | null;
  location: string | null;
  latitude: string | null;
  longitude: string | null;
  radius_m: number;
  status: "active" | "inactive";
}

export interface Verification {
  id: string;
  employee: EmployeeRef;
  punch_kind: "in" | "out";
  occurred_at: string;
  work_date: string;
  location_result: string;
  geofence: string | null;
  distance_m: number | null;
  accuracy_m: number | null;
  latitude: string | null;
  longitude: string | null;
  location_error: string | null;
  location_erased: boolean;
  selfie_result: string;
  has_selfie: boolean;
  review_status: "not_needed" | "pending" | "accepted" | "rejected";
  reviewed_by: string | null;
  reviewed_at: string | null;
  review_note: string | null;
  exempt: boolean;
}

export interface Exemption {
  id: string;
  employee: EmployeeRef;
  reason: string;
  valid_until: string | null;
  granted_by: string | null;
  granted_at: string;
}

// --- Sign-in security -------------------------------------------------------------------
export interface LoginMethods {
  password: boolean;
  sso: boolean;
  sso_name: string | null;
  otp: boolean;
}

export interface SsoConfig {
  configured: boolean;
  feature_available: boolean;
  protocol: string;
  display_name: string | null;
  issuer: string | null;
  client_id: string | null;
  client_secret_hint: string | null;
  scopes: string | null;
  link_by_verified_email: boolean;
  status: "unconfigured" | "draft" | "tested" | "active" | "disabled";
  redirect_uri: string;
  last_test_at: string | null;
  last_test_message: string | null;
  linked_users: number;
  saml_sso_url: string | null;
  saml_sp_entity_id: string;
  saml_acs_url: string;
  saml_certificate_sha256: string | null;
  saml_certificate_expires_at: string | null;
}

export interface SsoConfigWrite {
  protocol: "oidc" | "saml";
  display_name: string;
  issuer: string;
  client_id?: string | null;
  client_secret?: string | null;
  scopes?: string;
  link_by_verified_email?: boolean;
  saml_sso_url?: string | null;
  saml_certificate?: string | null;
}

export interface OtpSettings {
  otp_login_enabled: boolean;
  feature_available: boolean;
  sms_configured: boolean;
  verified_users: number;
}

export interface OtpChallenge {
  challenge_id: string;
  expires_in: number;
  resend_after: number;
  message: string;
}

export interface PhoneStatus {
  phone: string | null;
  verified: boolean;
  otp_available: boolean;
}

// --- E-signature ------------------------------------------------------------------------
export interface ESignConfig {
  feature_available: boolean;
  available_providers: { code: string; name: string; simulated: boolean }[];
  configured: boolean;
  provider: string | null;
  provider_name: string | null;
  simulated: boolean;
  status: "unconfigured" | "configured" | "active" | "disabled";
  account_id: string | null;
  api_key_hint: string | null;
  webhook_secret_set: boolean;
  webhook_url: string;
  last_test_at: string | null;
  last_test_ok: boolean | null;
  last_test_message: string | null;
}

export interface SignatureRequest {
  id: string;
  employee: EmployeeRef;
  document_id: string;
  document_title: string;
  signed_document_id: string | null;
  provider: string;
  simulated: boolean;
  subject: string;
  status: "sent" | "partially_signed" | "completed" | "declined" | "expired" | "cancelled" | "failed";
  expires_at: string | null;
  completed_at: string | null;
  created_at: string;
  created_by: string | null;
  recipients: { position: number; name: string; email: string; status: string; signed_at: string | null }[];
}

export interface SignatureRequestDetail extends SignatureRequest {
  events: { status: string; source: string; actor: string | null; occurred_at: string }[];
}
