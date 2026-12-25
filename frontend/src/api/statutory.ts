import { api, apiRequest, downloadFile } from "@/api/client";

export type RuleKind = "pf" | "esi" | "pt" | "lwf" | "income_tax";
export type RuleStatus = "draft" | "awaiting_approval" | "approved" | "rejected" | "retired";

export interface RuleSource {
  /** Entered sources have a title; template sources carry a description instead. */
  title?: string;
  description?: string;
  url: string;
  reference?: string | null;
  verified_on?: string | null;
}

export interface StatutoryRule {
  id: string;
  kind: RuleKind;
  jurisdiction: string;
  jurisdiction_name: string;
  name: string;
  effective_from: string;
  effective_until: string | null;
  financial_year: string | null;
  params: Record<string, unknown>;
  sources: RuleSource[];
  unconfirmed: string[];
  template_key: string | null;
  status: RuleStatus;
  created_by: string | null;
  submitted_at: string | null;
  approved_by: string | null;
  approved_at: string | null;
  decision_note: string | null;
  version: number;
}

export interface RuleTemplate {
  key: string;
  kind: RuleKind;
  jurisdiction: string;
  name: string;
  effective_from: string;
  effective_until: string | null;
  params: Record<string, unknown>;
  sources: RuleSource[];
  unconfirmed: string[];
}

export interface StatutoryProfile {
  employee_id: string;
  employee_name: string;
  employee_code: string;
  date_of_birth: string | null;
  gender: string | null;
  location_state: string | null;
  effective_state: string | null;
  exists: boolean;
  pan: string | null;
  uan: string | null;
  esi_number: string | null;
  pf_status: "auto" | "member" | "excluded";
  eps: "auto" | "yes" | "no";
  pf_on_actual_wages: boolean;
  vpf_percent: string;
  pf_joined_on: string | null;
  previous_pf_member: boolean;
  previous_pf_exit_date: string | null;
  esi_status: "auto" | "covered" | "exempt";
  esi_disability: boolean;
  work_state: string | null;
  pt_exempt: boolean;
  pt_exempt_reason: string | null;
  lwf_exempt: boolean;
  tax_regime: "old" | "new" | null;
  metro_city: boolean;
  version: number | null;
}

export interface Issue {
  level: "error" | "warning" | "info";
  code: string;
  message: string;
  count?: number;
}

export interface KindTotal {
  employees: number;
  wages: string;
  employee: string;
  employer: string;
  by_state: Record<string, { name: string; employees: number; employee: string; employer: string }>;
}

export interface StatutorySummary {
  period: { id: string; name: string; start_date: string; end_date: string };
  financial_year: string;
  run: { id: string; status: string; statutory_mode: string | null; locked: boolean } | null;
  totals: Partial<Record<"pf" | "esi" | "pt" | "lwf" | "tds", KindTotal>>;
  pf_admin: { computed: string; minimum: string; payable: string; members: number } | null;
  issues: Issue[];
  note: string;
}

export interface Register {
  columns: string[];
  rows: (string | number | null)[][];
  total?: number;
  page?: number;
  page_size?: number;
  run?: { id: string; status: string; locked: boolean } | null;
  note: string;
}

export type ReportName = "pf" | "esi" | "professional-tax" | "lwf" | "tds";

export interface TaxProof {
  id: string;
  declaration_id: string;
  employee_id: string;
  item_id: string;
  item_label: string | null;
  amount: string;
  note: string | null;
  status: "pending" | "approved" | "rejected";
  rejection_reason: string | null;
  reviewed_at: string | null;
  created_at: string;
  file_name: string | null;
  file_ready: boolean;
}

export interface TaxScenario {
  regime: string;
  gross: string;
  taxable_income: string;
  total: string;
  monthly_tds: string;
  deductions: Record<string, string>;
  exemptions: Record<string, string>;
  messages: { level: string; code: string; message: string }[];
}

export type TaxProjection =
  | { available: false; financial_year: string; reason: string }
  | {
      available: true;
      financial_year: string;
      legal_framework: string;
      selected_regime: string;
      declaration_status: string | null;
      paid_months: number;
      remaining_months: number;
      taxable_paid: string;
      tds_deducted: string;
      monthly_taxable_salary: string;
      scenarios: Record<"as_declared" | "as_approved", Record<string, TaxScenario>>;
      note: string;
    };

const C = "/payroll/compliance";
const S = "/payroll/statutory";
const T = "/payroll/tax";

export const statutoryApi = {
  rules: (kind?: RuleKind) => api.get<StatutoryRule[]>(`${C}/rules`, { kind }),
  templates: () => api.get<RuleTemplate[]>(`${C}/templates`),
  importTemplate: (key: string) => api.post<StatutoryRule>(`${C}/templates/${key}/import`),
  createRule: (body: { kind: RuleKind; jurisdiction: string; name: string; effective_from?: string | null; effective_until?: string | null; financial_year?: string | null; params: unknown; sources: RuleSource[]; unconfirmed?: string[] }) =>
    api.post<StatutoryRule>(`${C}/rules`, body),
  submitRule: (id: string) => api.post<StatutoryRule>(`${C}/rules/${id}/submit`),
  decideRule: (id: string, approve: boolean, note?: string) => api.post<StatutoryRule>(`${C}/rules/${id}/decision`, { approve, note: note || null }),
  endRule: (id: string, body: { effective_until?: string | null; retire?: boolean }) => api.post<StatutoryRule>(`${C}/rules/${id}/end`, body),

  profiles: (query: { q?: string; missing?: string; page?: number }) =>
    api.get<{ items: StatutoryProfile[]; total: number; page: number; page_size: number }>(`${S}/profiles`, query),
  myProfile: () => api.get<StatutoryProfile>(`${S}/profiles/me`),
  saveProfile: (employeeId: string, body: Record<string, unknown>) => api.put<StatutoryProfile>(`${S}/profiles/${employeeId}`, body),
  reveal: (employeeId: string, identifier: "pan" | "uan" | "esi_number", reason: string) =>
    api.post<{ identifier: string; value: string }>(`${S}/profiles/${employeeId}/reveal`, { identifier, reason }),

  summary: (periodId: string) => api.get<StatutorySummary>(`${S}/summary`, { period_id: periodId }),
  register: (report: ReportName, periodId: string, page = 1) => api.get<Register>(`${S}/${report}`, { period_id: periodId, page }),
  exportRegister: (report: ReportName, periodId: string, format: "csv" | "xlsx" | "pdf", full = false) =>
    downloadFile(`${S}/${report}/export?period_id=${periodId}&format=${format}${full ? "&full_identifiers=true" : ""}`, `${report}.${format}`),
  annual: (fy: string, quarter?: number) => api.get<Register>(`${T}/annual`, { financial_year: fy, quarter }),
  exportAnnual: (fy: string, format: "csv" | "xlsx" | "pdf", quarter?: number) =>
    downloadFile(`${T}/annual?financial_year=${fy}&format=${format}${quarter ? `&quarter=${quarter}` : ""}`, `tds-${fy}.${format}`),

  proofs: (query: { declaration_id?: string; status?: string; mine?: boolean } = {}) => api.get<TaxProof[]>(`${T}/proofs`, query),
  uploadProof: (body: { financial_year: string; item_id: string; amount: string; note?: string }, file: File) => {
    const form = new FormData();
    form.append("file", file);
    form.append("financial_year", body.financial_year);
    form.append("item_id", body.item_id);
    form.append("amount", body.amount);
    if (body.note) form.append("note", body.note);
    return apiRequest<TaxProof>(`${T}/proofs`, { method: "POST", form });
  },
  proofFile: (id: string, name: string) => downloadFile(`${T}/proofs/${id}/file`, name),
  reviewProof: (id: string, approve: boolean, reason?: string) => api.post<TaxProof>(`${T}/proofs/${id}/review`, { approve, reason: reason || null }),
  myProjection: (fy: string) => api.get<TaxProjection>(`${T}/calculations/me`, { financial_year: fy }),
  projection: (employeeId: string, fy: string) => api.get<TaxProjection>(`${T}/calculations/${employeeId}`, { financial_year: fy }),
};
