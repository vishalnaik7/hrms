import { api, downloadFile } from "@/api/client";

export type LoanKind = "loan" | "advance";
export type Msg = { level: "info" | "warning" | "error"; code: string; message: string };
export interface Brief { id: string; name: string; code: string }
export interface PageOf<T> { items: T[]; total: number; page: number; page_size: number; pages: number }

export interface ApprovalStage { name: string; approver: "manager" | "role" | "permission"; role_ids?: number[] }

export interface LoanType {
  id: string;
  kind: LoanKind;
  code: string;
  name: string;
  description: string | null;
  status: string;
  min_amount: string | null;
  max_amount: string | null;
  max_salary_multiple: string | null;
  min_tenure_months: number;
  max_open: number;
  max_installments: number;
  interest_method: "none" | "simple" | "reducing";
  annual_interest_rate: string;
  min_net_pay_percent: string;
  shortfall_policy: "partial" | "defer" | "manual_review";
  requires_document: boolean;
  approval_stages: ApprovalStage[];
}

export interface Installment {
  id: string;
  seq: number;
  due_month: string;
  principal: string;
  interest: string;
  recovered_principal: string;
  recovered_interest: string;
  status: string;
}

export interface LoanTxn {
  id: string;
  kind: string;
  amount: string;
  principal: string;
  interest: string;
  effective_date: string;
  reference: string | null;
  note: string | null;
  run_id: string | null;
  reverses_id: string | null;
  created_at: string;
}

export interface Loan {
  id: string;
  number: string;
  kind: LoanKind;
  employee: Brief;
  loan_type: { id: string; code: string; name: string };
  status: string;
  requested_amount: string;
  purpose: string;
  preferred_installments: number | null;
  application_date: string;
  recovery_start: string | null;
  approved_amount: string | null;
  installments: number | null;
  interest_method: string;
  annual_interest_rate: string;
  current_stage: string | null;
  stages: { name: string; approver: string }[];
  rejection_reason: string | null;
  disbursed_amount: string | null;
  disbursed_on: string | null;
  disbursement_reference: string | null;
  principal_outstanding: string;
  interest_outstanding: string;
  closure_amount: string | null;
  can_decide: boolean;
  version: number;
}

export interface LoanDetail extends Loan {
  eligibility: { checks?: { check: string; passed: boolean; message: string }[] } | null;
  schedule: Installment[];
  transactions: LoanTxn[];
  history: { action: string; actor: string | null; comment: string | null; at: string }[];
  documents: Record<string, unknown>[];
}

export interface Eligibility { eligible: boolean; checks: { check: string; passed: boolean; message: string }[]; installment?: string | null }

export interface ArrearLine {
  id: string;
  period_id: string;
  period_start: string;
  code: string;
  name: string;
  kind: string;
  original_amount: string;
  revised_amount: string;
  difference: string;
  explanation: string;
}

export interface Arrear {
  id: string;
  number: string;
  employee: Brief;
  reason_type: string;
  reason: string;
  effective_from: string;
  effective_until: string | null;
  include_attendance: boolean;
  apply_going_forward: boolean;
  status: string;
  target_period_id: string | null;
  total_earnings: string;
  total_deductions: string;
  net: string;
  messages: Msg[];
  created_at: string;
}

export interface ArrearDetail extends Arrear {
  lines: ArrearLine[];
  periods: { period_id: string; period_start: string; earnings: string; deductions: string; net: string }[];
  history: { action: string; actor: string | null; comment: string | null; at: string }[];
}

export interface SettlementItem {
  id: string;
  category: "earning" | "deduction" | "info";
  code: string;
  label: string;
  amount: string;
  taxable_amount: string | null;
  exemption_reason: string | null;
  source_type: string;
  formula: string;
  policy: string;
  period: string | null;
  details: Record<string, unknown>;
  manual: boolean;
  reason: string | null;
}

export interface Settlement {
  id: string;
  number: string;
  employee: Brief;
  offboarding_record_id: string;
  status: string;
  last_working_day: string;
  exit_reason: string | null;
  payout_period: { id: string; name: string } | null;
  total_earnings: string;
  total_deductions: string;
  net_before_statutory: string;
  final_net_pay: string | null;
  payment_reference: string | null;
  paid_at: string | null;
  messages: Msg[];
  days_since_last_day: number;
  version: number;
}

export interface SettlementDetail extends Settlement {
  items: SettlementItem[];
  clearances: { id: string; name: string; status: string; comments: string | null; recovery_amount: string | null }[];
  gratuity: { status: string; final_amount: string; formula: string; explanation: string[] } | null;
  payroll_item: { id: string; gross: string; deductions: string; net: string; payment_status: string } | null;
  history: { action: string; actor: string | null; comment: string | null; at: string }[];
  exit: Record<string, unknown>;
}

export interface Clearance {
  id: string;
  record_id: string;
  employee_id: string;
  employee_name?: string;
  employee_code?: string;
  department_key: string;
  name: string;
  status: "pending" | "cleared" | "rejected" | "waived";
  checklist: { key: string; label: string; done: boolean }[];
  recovery_amount: string | null;
  comments: string | null;
  auto_checks: { check: string; ok: boolean; message: string }[];
  can_decide: boolean;
}

export interface Policy {
  id: string;
  name: string;
  effective_from: string;
  params: Record<string, unknown>;
  status: string;
  decision_note: string | null;
}

export interface Table { columns: string[]; rows: string[][]; total: number }

export type SettlementReport =
  | "loans"
  | "advances"
  | "outstanding"
  | "recoveries"
  | "arrears"
  | "pending_settlements"
  | "paid_settlements"
  | "gratuity"
  | "encashments";

const base = (kind: LoanKind) => (kind === "loan" ? "/loans" : "/advances");

export const loansApi = {
  types: (kind: LoanKind) => api.get<LoanType[]>(`${base(kind)}/types`),
  createType: (kind: LoanKind, body: Record<string, unknown>) => api.post<LoanType>(`${base(kind)}/types`, { ...body, kind }),
  list: (kind: LoanKind, query: { mine?: boolean; queue?: boolean; status?: string; page?: number }) =>
    api.get<PageOf<Loan>>(base(kind), query),
  get: (kind: LoanKind, id: string) => api.get<LoanDetail>(`${base(kind)}/${id}`),
  eligibility: (kind: LoanKind, body: Record<string, unknown>) => api.post<Eligibility>(`${base(kind)}/eligibility`, body),
  apply: (kind: LoanKind, body: Record<string, unknown>) => api.post<LoanDetail>(base(kind), body),
  submit: (kind: LoanKind, id: string) => api.post<LoanDetail>(`${base(kind)}/${id}/submit`),
  decide: (kind: LoanKind, id: string, body: { action: "approve" | "reject"; comment?: string | null }) =>
    api.post<LoanDetail>(`${base(kind)}/${id}/decision`, body),
  cancel: (kind: LoanKind, id: string, reason: string) => api.post<LoanDetail>(`${base(kind)}/${id}/cancel`, { reason }),
  disburse: (kind: LoanKind, id: string, body: Record<string, unknown>) => api.post<LoanDetail>(`${base(kind)}/${id}/disbursement`, body),
  repay: (kind: LoanKind, id: string, body: Record<string, unknown>) => api.post<LoanDetail>(`${base(kind)}/${id}/repayments`, body),
};

const AR = "/payroll/arrears";
export const arrearsApi = {
  list: (query: { status?: string; page?: number }) => api.get<PageOf<Arrear>>(AR, query),
  get: (id: string) => api.get<ArrearDetail>(`${AR}/${id}`),
  create: (body: Record<string, unknown>) => api.post<ArrearDetail>(AR, body),
  action: (id: string, action: "validate" | "submit" | "cancel" | "recalculate", comment?: string) =>
    api.post<ArrearDetail>(`${AR}/${id}/${action}`, action === "recalculate" ? undefined : { comment: comment || null }),
  decide: (id: string, action: "approve" | "reject", comment?: string) => api.post<ArrearDetail>(`${AR}/${id}/decision`, { action, comment: comment || null }),
  include: (id: string, periodId: string) => api.post<ArrearDetail>(`${AR}/${id}/include`, { period_id: periodId }),
};

const S = "/settlements";
export const settlementApi = {
  list: (query: { status?: string; page?: number; overdue_days?: number }) => api.get<PageOf<Settlement>>(S, query),
  get: (id: string) => api.get<SettlementDetail>(`${S}/${id}`),
  mine: () => api.get<SettlementDetail[]>(`${S}/mine`),
  create: (body: { offboarding_record_id: string; payout_period_id?: string | null }) => api.post<SettlementDetail>(S, body),
  calculate: (id: string, payoutPeriodId?: string | null) => api.post<SettlementDetail>(`${S}/${id}/calculate`, { payout_period_id: payoutPeriodId || null }),
  step: (id: string, step: "hr-review" | "finance-approval" | "approve" | "close", comment?: string, version?: number) =>
    api.post<SettlementDetail>(`${S}/${id}/${step}`, { comment: comment || null, version }),
  withReason: (id: string, step: "reject" | "reopen" | "cancel", reason: string) => api.post<SettlementDetail>(`${S}/${id}/${step}`, { reason }),
  addItem: (id: string, body: Record<string, unknown>) => api.post<SettlementDetail>(`${S}/${id}/items`, body),
  removeItem: (id: string, itemId: string) => api.delete<SettlementDetail>(`${S}/${id}/items/${itemId}`),
  exemption: (id: string, itemId: string, taxable: string, reason: string) =>
    api.post<SettlementDetail>(`${S}/${id}/items/${itemId}/exemption`, { taxable_amount: taxable, reason }),
  statement: (id: string, number: string) => downloadFile(`${S}/${id}/statement`, `settlement-${number}.pdf`),
  policies: () => api.get<Policy[]>(`${S}/policies`),
  submitPolicy: (id: string) => api.post<Policy>(`${S}/policies/${id}/submit`),
  decidePolicy: (id: string, approve: boolean, note?: string) => api.post<Policy>(`${S}/policies/${id}/decision`, { approve, note: note || null }),
  report: (report: SettlementReport, overdueDays = 30) => api.get<Table>(`${S}/reports/${report}`, { overdue_days: overdueDays }),
  exportReport: (report: SettlementReport, format: "csv" | "xlsx" | "pdf") => downloadFile(`${S}/reports/${report}?format=${format}`, `${report}.${format}`),
  clearances: (query: { mine?: boolean; record_id?: string; status?: string }) => api.get<Clearance[]>("/clearances", query),
  decideClearance: (id: string, body: { action: "clear" | "reject" | "waive" | "reopen"; comments?: string | null; checklist?: Record<string, boolean> }) =>
    api.post<Clearance>(`/clearances/${id}/decision`, body),
  generateClearances: (recordId: string) => api.post<Clearance[]>(`/exits/${recordId}/clearances`),
};
