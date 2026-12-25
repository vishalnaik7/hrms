// Phase 5: attendance, shifts, calendars, leave, overtime, payroll and expenses.
// Money and day counts arrive as decimal strings and are never parsed for arithmetic.
import type { EmployeeRef } from "@/types/api";

export type AttendanceStatus =
  | "present"
  | "absent"
  | "late"
  | "half_day"
  | "on_leave"
  | "holiday"
  | "weekly_off"
  | "missing_punch"
  | "pending_correction";

export interface Punch {
  id: number;
  kind: "in" | "out";
  occurred_at: string;
  work_date: string;
  source: string;
  voided_at: string | null;
  correction_request_id: string | null;
}

export interface DailyAttendance {
  id: string;
  employee: EmployeeRef | null;
  work_date: string;
  status: AttendanceStatus;
  is_working_day: boolean;
  scheduled_start: string | null;
  scheduled_end: string | null;
  scheduled_minutes: number;
  first_in: string | null;
  last_out: string | null;
  is_open: boolean;
  worked_minutes: number;
  break_minutes: number;
  late_minutes: number;
  early_departure_minutes: number;
  overtime_eligible_minutes: number;
  leave_days: string;
  has_correction: boolean;
  shift_name: string | null;
}

export interface ScheduleDay {
  work_date: string;
  is_working_day: boolean;
  day_type: "working" | "weekly_off" | "holiday";
  holiday_name: string | null;
  shift_id: string | null;
  shift_name: string | null;
  scheduled_start: string | null;
  scheduled_end: string | null;
  scheduled_minutes: number;
  calendar_name: string | null;
}

export interface TodayStatus {
  work_date: string;
  clocked_in: boolean;
  can_clock_in: boolean;
  can_clock_out: boolean;
  summary: DailyAttendance | null;
  punches: Punch[];
  schedule: ScheduleDay;
  time_zone: string;
}

export interface Correction {
  id: string;
  employee: EmployeeRef | null;
  work_date: string;
  requested_in: string | null;
  requested_out: string | null;
  reason: string;
  status: "pending" | "approved" | "rejected" | "cancelled";
  original: { punches?: { kind: string; at: string }[]; status?: string | null; worked_minutes?: number };
  reviewed_at: string | null;
  review_comment: string | null;
  created_at: string;
}

export interface AttendanceDayDetail {
  summary: DailyAttendance | null;
  punches: Punch[];
  corrections: Correction[];
}

export interface AttendanceDashboard {
  work_date: string;
  headcount: number;
  present: number;
  late: number;
  on_leave: number;
  not_clocked_in: number;
  clocked_in_now: number;
  holiday_or_off: number;
  missing_punch_yesterday: number;
  pending_corrections: number;
  pending_leave: number;
  pending_overtime: number;
}

export interface AttendancePolicy {
  id: string | null;
  is_default: boolean;
  effective_from: string;
  default_shift_start: string;
  default_shift_end: string;
  default_break_minutes: number;
  grace_minutes: number;
  early_departure_grace_minutes: number;
  half_day_minutes: number;
  full_day_minutes: number;
  auto_break_minutes: number;
  overtime_enabled: boolean;
  overtime_threshold_minutes: number;
  overtime_daily_cap_minutes: number;
  overtime_on_days_off: boolean;
  overtime_rate_multiplier: string;
  created_at: string | null;
}

export interface Shift {
  id: string;
  name: string;
  code: string;
  start_time: string;
  end_time: string;
  break_minutes: number;
  days_of_week: number[];
  grace_minutes: number | null;
  color: string | null;
  status: "active" | "inactive";
  overnight: boolean;
  duration_minutes: number;
}

export interface Ref {
  id: string;
  name: string;
}

export interface ShiftAssignment {
  id: string;
  shift: Ref;
  employee: EmployeeRef | null;
  team: Ref | null;
  effective_from: string;
  effective_to: string | null;
}

export interface WorkCalendar {
  id: string;
  name: string;
  work_week: number[];
  is_default: boolean;
  status: "active" | "inactive";
  holiday_count: number;
}

export interface Holiday {
  id: string;
  calendar_id: string;
  holiday_date: string;
  name: string;
}

export interface CalendarAssignment {
  id: string;
  calendar: Ref;
  employee: EmployeeRef | null;
  location: Ref | null;
  effective_from: string;
  effective_to: string | null;
}

export type RequestStatus = "pending" | "approved" | "rejected" | "cancelled" | "superseded";

export interface Overtime {
  id: string;
  employee: EmployeeRef | null;
  work_date: string;
  claimed_minutes: number;
  eligible_minutes: number;
  approved_minutes: number | null;
  status: RequestStatus;
  reason: string;
  reviewed_at: string | null;
  review_comment: string | null;
  supersedes_id: string | null;
  payroll_run_id: string | null;
  created_at: string;
}

export interface OvertimeEligibility {
  work_date: string;
  eligible_minutes: number;
  already_claimed: boolean;
  reason: string | null;
}

export interface ApprovalEntry {
  action: string;
  actor_user_id: string | null;
  comment: string | null;
  data: Record<string, unknown> | null;
  created_at: string;
}

// --- Leave ------------------------------------------------------------------------------

export type LeaveSession = "full" | "first_half" | "second_half";

export interface LeavePolicy {
  id: string;
  leave_type_id: string;
  effective_from: string;
  annual_entitlement: string;
  accrual_frequency: "annual" | "quarterly" | "monthly" | "none";
  /** Phase 18: credit per leave year or per year of service; joiner proration; balance cap. */
  accrual_basis: "leave_year" | "joining_date";
  proration: "joining_month" | "days" | "none";
  max_balance: string | null;
  carry_forward_max: string;
  carry_forward_expiry_months: number | null;
  max_consecutive_days: string | null;
  min_notice_days: number;
  allow_negative_balance: boolean;
  employment_types: string[];
  available_during_probation: boolean;
  count_non_working_days: boolean;
  created_at: string;
}

export interface LeaveType {
  id: string;
  name: string;
  code: string;
  description: string | null;
  is_paid: boolean;
  allow_half_day: boolean;
  color: string | null;
  status: "active" | "inactive";
  current_policy: LeavePolicy | null;
}

export interface LeaveTypeRef {
  id: string;
  name: string;
  code: string;
  color: string | null;
  is_paid: boolean;
}

export interface LeaveBalance {
  leave_type: LeaveTypeRef;
  balance: string;
  pending: string;
  available: string;
  taken_this_year: string;
  allow_negative: boolean;
}

export interface LeaveRequest {
  id: string;
  employee: EmployeeRef | null;
  leave_type: LeaveTypeRef | null;
  start_date: string;
  end_date: string;
  start_session: LeaveSession;
  end_session: LeaveSession;
  days: string;
  reason: string | null;
  status: RequestStatus;
  reviewed_at: string | null;
  review_comment: string | null;
  cancelled_at: string | null;
  created_at: string;
  has_attachment: boolean;
  attachment_required: boolean;
}

export interface LeavePreview {
  days: string;
  working_days: string[];
  excluded: { date: string; reason: string; name: string | null }[];
  balance_before: string | null;
  balance_after: string | null;
  problems: string[];
}

export interface LedgerEntry {
  id: number;
  kind: string;
  days: string;
  effective_date: string;
  period_key: string | null;
  leave_request_id: string | null;
  note: string | null;
  created_at: string;
}

export interface TeamCalendar {
  start: string;
  end: string;
  entries: {
    request_id: string;
    employee: EmployeeRef;
    leave_type: LeaveTypeRef;
    start_date: string;
    end_date: string;
    start_session: string;
    end_session: string;
    status: string;
  }[];
  holidays: { date: string; name: string }[];
}

// --- Payroll ----------------------------------------------------------------------------

export interface PayrollSettings {
  currency: string;
  pay_frequency: string;
  pay_day: number;
  proration_basis: "calendar_days" | "working_days" | "fixed_days";
  fixed_days: number | null;
  rounding: "half_up" | "half_even";
  deduct_unpaid_absence: boolean;
  pay_overtime: boolean;
  standard_monthly_hours: number;
  /** Sequential approval stages (Phase 9); empty = a single approval. */
  approval_stages: { name: string; role_ids: number[] }[];
  /** Phase 2: statutory deductions handled outside the product, or calculated from approved rule versions. */
  statutory_mode?: "external" | "calculated";
  employer_tan?: string | null;
  employer_pan?: string | null;
  pf_establishment_code?: string | null;
  esi_employer_code?: string | null;
  default_work_state?: string | null;
  updated_at: string | null;
}

export interface PayComponent {
  id: string;
  name: string;
  code: string;
  kind: "earning" | "deduction";
  calculation: "fixed" | "percent_of_basic" | "percent_of_gross";
  default_percent: string | null;
  prorated: boolean;
  is_basic: boolean;
  is_statutory: boolean;
  taxable: boolean;
  display_order: number;
  /** Phase 2: wage bases this component counts towards (pf, esi, pt, lwf, hra, basic_da). */
  statutory_bases?: string[];
  status: "active" | "inactive";
}

export interface SalaryConfiguration {
  id: string;
  employee: EmployeeRef;
  effective_from: string;
  currency: string;
  note: string | null;
  lines: {
    component: { id: string; code: string; name: string; kind: string; calculation: string; is_statutory: boolean };
    amount: string | null;
    percent: string | null;
  }[];
  monthly_fixed_earnings: string;
  used_in_approved_run: boolean;
  created_at: string;
}

export interface PayrollPeriod {
  id: string;
  name: string;
  start_date: string;
  end_date: string;
  pay_date: string;
  status: "open" | "closed";
  statutory_external: boolean;
  statutory_declared_at: string | null;
  statutory_note: string | null;
  run_id: string | null;
  run_status: RunStatus | null;
}

export type RunStatus =
  | "draft"
  | "processing"
  | "needs_review"
  | "pending_approval"
  | "approved"
  | "payment_processing"
  | "paid"
  | "failed"
  | "cancelled";

export interface UserRef {
  id: string;
  email: string;
}

export interface PayrollRun {
  id: string;
  period: PayrollPeriod;
  status: RunStatus;
  currency: string;
  calc_version: string;
  employee_count: number;
  processed_count: number;
  error_count: number;
  warning_count: number;
  total_gross: string;
  total_deductions: string;
  total_net: string;
  statutory_mode: string | null;
  failure_reason: string | null;
  created_by: UserRef | null;
  processed_by: UserRef | null;
  submitted_by: UserRef | null;
  approved_by: UserRef | null;
  stage_approvals?: { stage_index: number; stage_name: string; approved_by: string | null; approved_at: string; comment: string | null }[];
  awaiting_stage?: string | null;
  stages_total?: number;
  processed_at: string | null;
  approved_at: string | null;
  locked_at: string | null;
  paid_at: string | null;
  created_at: string;
  approval_blockers: string[];
  version: number;
}

export interface PayLine {
  code: string;
  name: string;
  kind: "earning" | "deduction";
  amount: string;
  basis: string;
}

export interface RunItem {
  id: string;
  employee: EmployeeRef;
  status: "ok" | "warning" | "error";
  currency: string;
  period_days: string;
  payable_days: string;
  unpaid_days: string;
  overtime_minutes: number;
  gross: string;
  deductions: string;
  net: string;
  lines: PayLine[];
  messages: { level: "error" | "warning"; code: string; message: string }[];
  payment_status: "unpaid" | "paid" | "failed";
  payment_reference: string | null;
  paid_at: string | null;
  input_hash: string;
}

export interface EmployerContribution {
  code: string;
  name: string;
  amount: string;
}

/** Run item with its input snapshot and (Phase 2) the statutory breakdown. */
export interface RunItemDetail extends RunItem {
  input_snapshot: Record<string, unknown>;
  employer_contributions: EmployerContribution[];
  statutory: Record<string, unknown>;
}

export interface PayrollAdjustment {
  id: string;
  employee: EmployeeRef | null;
  period_id: string;
  kind: "earning" | "deduction";
  source: string;
  label: string;
  amount: string;
  reason: string;
  status: "pending" | "applied" | "cancelled";
  related_run_item_id: string | null;
  expense_claim_id: string | null;
  applied_run_id: string | null;
  created_at: string;
}

export interface PayslipSummary {
  id: string;
  number: string;
  employee: EmployeeRef;
  period_name: string;
  pay_date: string;
  currency: string;
  net: string;
  issued_at: string;
  payment_status: string;
}

export interface Payslip {
  id: string;
  number: string;
  employee: EmployeeRef;
  issued_at: string;
  statutory_note: string | null;
  payment_status: string;
  content: {
    company: { name: string; legal_name: string | null };
    employee: { name: string; code: string; department: string | null; designation: string | null };
    period: { name: string; start: string; end: string; pay_date: string };
    currency: string;
    days: { period: string; payable: string; unpaid: string };
    overtime_minutes: number;
    earnings: PayLine[];
    deductions: PayLine[];
    gross: string;
    total_deductions: string;
    net: string;
    calc_version: string;
    input_hash: string;
  };
}

// --- Expenses ---------------------------------------------------------------------------

export type ClaimStatus =
  | "draft"
  | "submitted"
  | "under_review"
  | "approved"
  | "rejected"
  | "reimbursement_processing"
  | "reimbursed"
  | "cancelled";

export interface ExpenseCategory {
  id: string;
  name: string;
  code: string;
  description: string | null;
  max_amount: string | null;
  receipt_required_above: string | null;
  status: "active" | "inactive";
}

export interface ExpenseItem {
  id: string;
  category_id: string;
  category_name: string;
  expense_date: string;
  description: string;
  merchant: string | null;
  amount: string;
  has_receipt: boolean;
  receipt_name: string | null;
}

export interface ExpenseClaim {
  id: string;
  number: string;
  employee: EmployeeRef | null;
  title: string;
  currency: string;
  total_amount: string;
  status: ClaimStatus;
  submitted_at: string | null;
  reviewed_at: string | null;
  review_comment: string | null;
  reimburse_via_payroll: boolean;
  reimbursement_reference: string | null;
  reimbursed_at: string | null;
  created_at: string;
  version: number;
  items: ExpenseItem[];
  problems: string[];
}
