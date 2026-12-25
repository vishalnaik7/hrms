import { api, downloadFile } from "@/api/client";
import type { Page } from "@/types/api";
import type {
  ApprovalEntry,
  AttendanceDashboard,
  AttendanceDayDetail,
  AttendancePolicy,
  CalendarAssignment,
  Correction,
  DailyAttendance,
  ExpenseCategory,
  ExpenseClaim,
  Holiday,
  LeaveBalance,
  LeavePolicy,
  LeavePreview,
  LeaveRequest,
  LeaveSession,
  LeaveType,
  LedgerEntry,
  Overtime,
  OvertimeEligibility,
  PayComponent,
  PayrollAdjustment,
  PayrollPeriod,
  PayrollRun,
  PayrollSettings,
  Payslip,
  PayslipSummary,
  RunItem,
  RunItemDetail,
  SalaryConfiguration,
  ScheduleDay,
  Shift,
  ShiftAssignment,
  TeamCalendar,
  TodayStatus,
  WorkCalendar,
} from "@/types/time";

type Query = Record<string, string | number | boolean | undefined | null>;

function qs(query: Query): string {
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) if (v !== undefined && v !== null && v !== "") params.set(k, String(v));
  const s = params.toString();
  return s ? `?${s}` : "";
}

export const attendanceApi = {
  today: () => api.get<TodayStatus>("/attendance/today"),
  clockIn: () => api.post<TodayStatus>("/attendance/clock-in", { source: "web" }),
  clockOut: () => api.post<TodayStatus>("/attendance/clock-out", { source: "web" }),
  schedule: (start: string, end: string, employeeId?: string) =>
    api.get<ScheduleDay[]>("/attendance/schedule", { start, end, employee_id: employeeId }),
  records: (query: { start?: string; end?: string; employee_id?: string; status?: string; page?: number; page_size?: number }) =>
    api.get<Page<DailyAttendance>>("/attendance/records", query),
  day: (employeeId: string, date: string) => api.get<AttendanceDayDetail>(`/attendance/records/${employeeId}/${date}`),
  dashboard: () => api.get<AttendanceDashboard>("/attendance/dashboard"),
  exportCsv: (start: string, end: string) => downloadFile(`/attendance/export.csv${qs({ start, end })}`, `attendance-${start}-${end}.csv`),
  currentPolicy: () => api.get<AttendancePolicy>("/attendance/policies/current"),
  policies: () => api.get<AttendancePolicy[]>("/attendance/policies"),
  savePolicy: (body: Omit<AttendancePolicy, "id" | "is_default" | "created_at">) => api.post<AttendancePolicy>("/attendance/policies", body),
  requestCorrection: (body: { work_date: string; requested_in?: string | null; requested_out?: string | null; reason: string }) =>
    api.post<Correction>("/attendance/corrections", body),
  corrections: (query: { mine?: boolean; status?: string; page?: number }) => api.get<Page<Correction>>("/attendance/corrections", query),
  reviewCorrection: (id: string, approve: boolean, comment?: string) =>
    api.post<Correction>(`/attendance/corrections/${id}/review`, { approve, comment: comment || null }),
  cancelCorrection: (id: string) => api.post<Correction>(`/attendance/corrections/${id}/cancel`),
};

export const shiftsApi = {
  list: (includeInactive = false) => api.get<Shift[]>("/shifts", { include_inactive: includeInactive }),
  create: (body: { name: string; code: string; start_time: string; end_time: string; break_minutes: number; days_of_week: number[]; grace_minutes?: number | null }) =>
    api.post<Shift>("/shifts", body),
  update: (id: string, body: Partial<Pick<Shift, "name" | "break_minutes" | "grace_minutes" | "status">>) => api.patch<Shift>(`/shifts/${id}`, body),
  assignments: (query: { employee_id?: string; team_id?: string; active_on?: string } = {}) => api.get<ShiftAssignment[]>("/shifts/assignments", query),
  assign: (body: { shift_template_id: string; employee_id?: string | null; team_id?: string | null; effective_from: string; effective_to?: string | null }) =>
    api.post<ShiftAssignment>("/shifts/assignments", body),
  endAssignment: (id: string, effectiveTo: string) => api.post<ShiftAssignment>(`/shifts/assignments/${id}/end${qs({ effective_to: effectiveTo })}`),
};

export const calendarsApi = {
  list: () => api.get<WorkCalendar[]>("/calendars"),
  create: (body: { name: string; work_week: number[]; is_default: boolean }) => api.post<WorkCalendar>("/calendars", body),
  update: (id: string, body: Partial<Pick<WorkCalendar, "name" | "work_week" | "is_default" | "status">>) => api.patch<WorkCalendar>(`/calendars/${id}`, body),
  holidays: (id: string, year?: number) => api.get<Holiday[]>(`/calendars/${id}/holidays`, { year }),
  addHoliday: (id: string, body: { holiday_date: string; name: string }) => api.post<Holiday>(`/calendars/${id}/holidays`, body),
  removeHoliday: (holidayId: string) => api.delete(`/calendars/holidays/${holidayId}`),
  assignments: () => api.get<CalendarAssignment[]>("/calendars/assignments"),
  assign: (body: { calendar_id: string; employee_id?: string | null; location_id?: string | null; effective_from: string; effective_to?: string | null }) =>
    api.post<CalendarAssignment>("/calendars/assignments", body),
  removeAssignment: (id: string) => api.delete(`/calendars/assignments/${id}`),
};

export const overtimeApi = {
  eligibility: (workDate: string) => api.get<OvertimeEligibility>("/overtime/eligibility", { work_date: workDate }),
  create: (body: { work_date: string; claimed_minutes: number; reason: string }) => api.post<Overtime>("/overtime", body),
  list: (query: { mine?: boolean; status?: string; start?: string; end?: string; page?: number }) => api.get<Page<Overtime>>("/overtime", query),
  decide: (id: string, body: { approve: boolean; approved_minutes?: number | null; comment?: string | null }) => api.post<Overtime>(`/overtime/${id}/decision`, body),
  correct: (id: string, body: { approved_minutes: number; reason: string }) => api.post<Overtime>(`/overtime/${id}/correct`, body),
  cancel: (id: string) => api.post<Overtime>(`/overtime/${id}/cancel`),
  exportCsv: (start: string, end: string) => downloadFile(`/overtime/export.csv${qs({ start, end })}`, `overtime-${start}-${end}.csv`),
};

export type LeaveRequestBody = {
  leave_type_id: string;
  start_date: string;
  end_date: string;
  start_session: LeaveSession;
  end_session: LeaveSession;
  reason?: string | null;
  employee_id?: string | null;
};
export type LeavePolicyBody = Omit<LeavePolicy, "id" | "leave_type_id" | "created_at">;

export const leaveApi = {
  types: (includeInactive = false) => api.get<LeaveType[]>("/leave/types", { include_inactive: includeInactive }),
  createType: (leaveType: { name: string; code: string; description?: string | null; is_paid: boolean; allow_half_day: boolean }, policy: LeavePolicyBody | null) =>
    api.post<LeaveType>("/leave/types", { leave_type: leaveType, policy }),
  updateType: (id: string, body: Partial<Pick<LeaveType, "name" | "description" | "allow_half_day" | "status">>) => api.patch<LeaveType>(`/leave/types/${id}`, body),
  policies: (typeId: string) => api.get<LeavePolicy[]>(`/leave/types/${typeId}/policies`),
  addPolicy: (typeId: string, body: LeavePolicyBody) => api.post<LeavePolicy>(`/leave/types/${typeId}/policies`, body),
  balances: (employeeId?: string) => api.get<LeaveBalance[]>("/leave/balances", { employee_id: employeeId }),
  ledger: (employeeId: string, leaveTypeId: string) => api.get<LedgerEntry[]>("/leave/ledger", { employee_id: employeeId, leave_type_id: leaveTypeId }),
  adjust: (body: { employee_id: string; leave_type_id: string; kind: "opening" | "adjustment"; days: string; effective_date: string; note: string }) =>
    api.post<LeaveBalance[]>("/leave/balances/adjust", body),
  preview: (body: LeaveRequestBody) => api.post<LeavePreview>("/leave/requests/preview", body),
  create: (body: LeaveRequestBody) => api.post<LeaveRequest>("/leave/requests", body),
  requests: (query: { mine?: boolean; status?: string; employee_id?: string; start?: string; end?: string; page?: number; page_size?: number }) =>
    api.get<Page<LeaveRequest>>("/leave/requests", query),
  decide: (id: string, approve: boolean, comment?: string) => api.post<LeaveRequest>(`/leave/requests/${id}/decision`, { approve, comment: comment || null }),
  cancel: (id: string, comment?: string) => api.post<LeaveRequest>(`/leave/requests/${id}/cancel`, { comment: comment || null }),
  history: (id: string) => api.get<ApprovalEntry[]>(`/leave/requests/${id}/history`),
  calendar: (start: string, end: string) => api.get<TeamCalendar>("/leave/calendar", { start, end }),
  exportCsv: (start: string, end: string) => downloadFile(`/leave/export.csv${qs({ start, end })}`, `leave-${start}-${end}.csv`),
};

export const payrollApi = {
  settings: () => api.get<PayrollSettings>("/payroll/settings"),
  saveSettings: (body: Omit<PayrollSettings, "pay_frequency" | "updated_at">) => api.put<PayrollSettings>("/payroll/settings", body),
  components: () => api.get<PayComponent[]>("/payroll/components"),
  createComponent: (body: Omit<PayComponent, "id" | "status">) => api.post<PayComponent>("/payroll/components", body),
  updateComponent: (id: string, body: Partial<PayComponent>) => api.patch<PayComponent>(`/payroll/components/${id}`, body),
  salaries: (employeeId: string) => api.get<SalaryConfiguration[]>(`/payroll/salaries/${employeeId}`),
  createSalary: (body: { employee_id: string; effective_from: string; note?: string | null; lines: { component_id: string; amount?: string | null; percent?: string | null }[] }) =>
    api.post<SalaryConfiguration>("/payroll/salaries", body),
  deleteSalary: (id: string) => api.delete(`/payroll/salaries/${id}`),
  periods: () => api.get<PayrollPeriod[]>("/payroll/periods"),
  createPeriod: (year: number, month: number) => api.post<PayrollPeriod>("/payroll/periods", { year, month }),
  declareStatutory: (id: string, external: boolean, note?: string) =>
    api.post<PayrollPeriod>(`/payroll/periods/${id}/statutory`, { external, note: note || null }),
  runs: (page = 1) => api.get<Page<PayrollRun>>("/payroll/runs", { page }),
  run: (id: string) => api.get<PayrollRun>(`/payroll/runs/${id}`),
  createRun: (periodId: string) => api.post<PayrollRun>("/payroll/runs", { period_id: periodId }),
  action: (id: string, action: "calculate" | "submit" | "approve" | "cancel", body: { comment?: string | null; version?: number }) =>
    api.post<PayrollRun>(`/payroll/runs/${id}/${action}`, body),
  items: (id: string, query: { status?: string; q?: string; page?: number }) => api.get<Page<RunItem>>(`/payroll/runs/${id}/items`, query),
  item: (itemId: string) => api.get<RunItemDetail>(`/payroll/items/${itemId}`),
  history: (id: string) => api.get<ApprovalEntry[]>(`/payroll/runs/${id}/history`),
  recordPayment: (id: string, body: { status: "processing" | "paid" | "failed"; item_ids?: string[] | null; reference?: string | null; note?: string | null }) =>
    api.post<PayrollRun>(`/payroll/runs/${id}/payments`, body),
  exportRun: (id: string) => downloadFile(`/payroll/runs/${id}/export.csv`, `payroll-${id}.csv`),
  adjustments: (periodId?: string) => api.get<PayrollAdjustment[]>("/payroll/adjustments", { period_id: periodId }),
  createAdjustment: (body: { employee_id: string; period_id: string; kind: "earning" | "deduction"; source: string; label: string; amount: string; reason: string }) =>
    api.post<PayrollAdjustment>("/payroll/adjustments", body),
  cancelAdjustment: (id: string) => api.post<PayrollAdjustment>(`/payroll/adjustments/${id}/cancel`),
};

export const payslipsApi = {
  mine: (year?: number) => api.get<PayslipSummary[]>("/payslips/mine", { year }),
  all: (query: { run_id?: string; employee_id?: string } = {}) => api.get<PayslipSummary[]>("/payslips", query),
  get: (id: string) => api.get<Payslip>(`/payslips/${id}`),
};

export const expensesApi = {
  categories: (includeInactive = false) => api.get<ExpenseCategory[]>("/expenses/categories", { include_inactive: includeInactive }),
  createCategory: (body: { name: string; code: string; description?: string | null; max_amount?: string | null; receipt_required_above?: string | null }) =>
    api.post<ExpenseCategory>("/expenses/categories", body),
  updateCategory: (id: string, body: Partial<ExpenseCategory>) => api.patch<ExpenseCategory>(`/expenses/categories/${id}`, body),
  claims: (query: { mine?: boolean; status?: string; start?: string; end?: string; page?: number }) =>
    api.get<Page<ExpenseClaim>>("/expenses/claims", query),
  claim: (id: string) => api.get<ExpenseClaim>(`/expenses/claims/${id}`),
  create: (title: string) => api.post<ExpenseClaim>("/expenses/claims", { title }),
  addItem: (id: string, body: { category_id: string; expense_date: string; description: string; merchant?: string | null; amount: string }) =>
    api.post<ExpenseClaim>(`/expenses/claims/${id}/items`, body),
  removeItem: (id: string, itemId: string) => api.delete<ExpenseClaim>(`/expenses/claims/${id}/items/${itemId}`),
  uploadReceipt: (id: string, itemId: string, file: File) => api.upload<ExpenseClaim>(`/expenses/claims/${id}/items/${itemId}/receipt`, file),
  downloadReceipt: (id: string, itemId: string, name: string) => downloadFile(`/expenses/claims/${id}/items/${itemId}/receipt`, name),
  submit: (id: string) => api.post<ExpenseClaim>(`/expenses/claims/${id}/submit`),
  cancel: (id: string) => api.post<ExpenseClaim>(`/expenses/claims/${id}/cancel`),
  decide: (id: string, action: "start_review" | "approve" | "reject", comment?: string) =>
    api.post<ExpenseClaim>(`/expenses/claims/${id}/decision`, { action, comment: comment || null }),
  reimburse: (id: string, body: { method: "payroll" | "manual"; period_id?: string | null; status?: "processing" | "reimbursed" | null; reference?: string | null }) =>
    api.post<ExpenseClaim>(`/expenses/claims/${id}/reimburse`, body),
  history: (id: string) => api.get<ApprovalEntry[]>(`/expenses/claims/${id}/history`),
  exportCsv: (start: string, end: string) => downloadFile(`/expenses/export.csv${qs({ start, end })}`, `expenses-${start}-${end}.csv`),
};

