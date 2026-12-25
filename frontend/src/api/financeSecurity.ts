/** Phase 19 batch 4: two-step verification (TOTP), bank salary files, GL journal export, receipt
 * scans and mileage. Money arrives as decimal strings. */
import { api, downloadFile } from "@/api/client";

export * from "@/api/mfa";

// --- Bank salary files ----------------------------------------------------------------------------

export interface BankFormat {
  id: string;
  name: string;
  columns: string[];
  delimiter: string;
  header: boolean;
  date_format: string;
  decimals: number;
  debit_account_hint: string | null;
  status: "active" | "archived";
}

export interface BankFormatFields {
  fields: Record<string, string>;
  delimiters: Record<string, string>;
  date_formats: string[];
}

export interface BankFile {
  id: string;
  number: string;
  run_id: string;
  period: string | null;
  format_name: string | null;
  status: "pending_approval" | "approved" | "rejected" | "cancelled";
  currency: string;
  value_date: string;
  line_count: number;
  total_amount: string;
  excluded: { employee_code: string; reason: string; amount: string }[];
  prepared_by: string | null;
  prepared_by_id: string | null;
  decided_by: string | null;
  decided_at: string | null;
  decision_comment: string | null;
  generated: boolean;
  sha256: string | null;
  validation: { ok: boolean; problems: string[]; rows: number; total: string } | null;
  download_count: number;
  created_at: string;
  lines?: { employee_code: string; employee_name: string; amount: string; account: string; routing_code: string; active: boolean }[];
}

export type BankFormatWrite = Omit<BankFormat, "id">;

export const bankFileApi = {
  fields: () => api.get<BankFormatFields>("/payroll/bank-file-formats/fields"),
  formats: () => api.get<BankFormat[]>("/payroll/bank-file-formats"),
  createFormat: (body: BankFormatWrite) => api.post<BankFormat>("/payroll/bank-file-formats", body),
  updateFormat: (id: string, body: BankFormatWrite) => api.put<BankFormat>(`/payroll/bank-file-formats/${id}`, body),
  list: () => api.get<BankFile[]>("/payroll/bank-files"),
  get: (id: string) => api.get<BankFile>(`/payroll/bank-files/${id}`),
  prepare: (body: { run_id: string; format_id: string; value_date: string }) => api.post<BankFile>("/payroll/bank-files", body),
  decide: (id: string, approve: boolean, comment?: string) =>
    api.post<BankFile>(`/payroll/bank-files/${id}/decision`, { approve, comment: comment || null }),
  cancel: (id: string, reason: string) => api.post<BankFile>(`/payroll/bank-files/${id}/cancel`, { reason }),
  download: (f: BankFile) => downloadFile(`/payroll/bank-files/${f.id}/download`, `${f.number}.csv`),
};

// --- GL journals ----------------------------------------------------------------------------------

export type GlLineType = "earning" | "deduction" | "employer_expense" | "employer_liability" | "net_pay";

export interface GlMapping {
  id: string;
  line_type: GlLineType;
  component_code: string | null;
  account_code: string;
  account_name: string;
  split_by: "none" | "department" | "cost_center";
}

export interface GlLine {
  account_code: string;
  account_name: string;
  line_type: GlLineType;
  component_code: string | null;
  department: string | null;
  cost_center: string | null;
  debit: string;
  credit: string;
  narration: string;
}

export interface GlPreview {
  run_id: string;
  period: string;
  accounting_period: string;
  posting_date: string;
  currency: string;
  lines: GlLine[];
  total_debit: string;
  total_credit: string;
  balanced: boolean;
  unmapped: { line_type: GlLineType; component_code: string | null; amount: string }[];
  unbalanced_employees: string[];
  skipped_error_items: number;
}

export interface GlJournal {
  id: string;
  number: string;
  run_id: string;
  accounting_period: string;
  posting_date: string;
  currency: string;
  total_debit: string;
  total_credit: string;
  line_count: number;
  status: "exported" | "voided";
  sha256: string;
  created_by: string | null;
  created_at: string;
  voided_at: string | null;
  void_reason: string | null;
  lines?: GlLine[];
}

export type GlMappingWrite = Omit<GlMapping, "id">;

export const glApi = {
  mappings: () => api.get<{ line_types: Record<GlLineType, string>; mappings: GlMapping[] }>("/payroll/gl/mappings"),
  createMapping: (body: GlMappingWrite) => api.post<GlMapping>("/payroll/gl/mappings", body),
  deleteMapping: (id: string) => api.delete(`/payroll/gl/mappings/${id}`),
  preview: (runId: string) => api.get<GlPreview>(`/payroll/gl/preview/${runId}`),
  journals: () => api.get<GlJournal[]>("/payroll/gl/journals"),
  journal: (id: string) => api.get<GlJournal>(`/payroll/gl/journals/${id}`),
  export: (run_id: string, posting_date?: string) => api.post<GlJournal>("/payroll/gl/journals", { run_id, posting_date: posting_date || null }),
  void: (id: string, reason: string) => api.post<GlJournal>(`/payroll/gl/journals/${id}/void`, { reason }),
  download: (j: GlJournal) => downloadFile(`/payroll/gl/journals/${j.id}/download`, `${j.number}.csv`),
};

// --- Receipt scans --------------------------------------------------------------------------------

export interface ExtractedField {
  value: string;
  confidence: number;
}

export interface ReceiptScan {
  id: string;
  status: "extracted" | "no_text" | "ocr_unavailable" | "confirmed" | "discarded";
  provider: string;
  verified: boolean;
  file_name: string | null;
  extracted: Partial<Record<"merchant" | "date" | "amount" | "currency" | "tax", ExtractedField>>;
  merchant: string | null;
  receipt_date: string | null;
  amount: string | null;
  currency: string | null;
  tax_amount: string | null;
  corrected_fields: string[];
  confirmed_at: string | null;
  duplicate_reason: "same_file" | "same_merchant_date_amount" | null;
  expense_item_id: string | null;
  created_at: string;
}

export interface ReceiptConfirm {
  merchant: string;
  receipt_date: string;
  amount: string;
  currency: string;
  tax_amount: string | null;
}

export interface ReceiptCheck {
  item_id: string;
  description: string;
  provider: string;
  read_status: string;
  confirmed_at: string | null;
  corrected_fields: string[];
  duplicate_reason: string | null;
}

export const receiptApi = {
  list: () => api.get<ReceiptScan[]>("/expenses/receipts"),
  upload: (file: File) => api.upload<ReceiptScan>("/expenses/receipts", file),
  confirm: (id: string, body: ReceiptConfirm) => api.post<ReceiptScan>(`/expenses/receipts/${id}/confirm`, body),
  toExpense: (id: string, body: { claim_id: string; category_id: string; description: string }) =>
    api.post<unknown>(`/expenses/receipts/${id}/expense`, body),
  discard: (id: string) => api.delete(`/expenses/receipts/${id}`),
  checks: (claimId: string) => api.get<ReceiptCheck[]>(`/expenses/claims/${claimId}/receipt-checks`),
};

// --- Mileage --------------------------------------------------------------------------------------

export type VehicleType = "car" | "motorcycle" | "bicycle" | "other";

export interface MileageSettings {
  category_id: string | null;
  category_name: string | null;
  evidence_required_above_km: string | null;
  max_km_per_trip: string;
  configured: boolean;
  vehicle_types: VehicleType[];
}

export interface MileageRate {
  id: string;
  vehicle_type: VehicleType;
  rate_per_km: string;
  currency: string;
  effective_from: string;
  effective_to: string | null;
  note: string | null;
}

export interface Trip {
  id: string;
  claim_id: string;
  trip_date: string;
  purpose: string;
  start_location: string;
  end_location: string;
  distance_km: string;
  round_trip: boolean;
  billable_km: string;
  vehicle_type: VehicleType;
  vehicle_registration: string | null;
  rate_per_km: string;
  amount: string;
  currency: string;
  has_evidence: boolean;
  notes: string | null;
}

export interface TripWrite {
  trip_date: string;
  purpose: string;
  start_location: string;
  end_location: string;
  distance_km: string;
  round_trip: boolean;
  vehicle_type: VehicleType;
  vehicle_registration?: string | null;
  notes?: string | null;
}

export interface MileageReportRow {
  employee_code: string;
  employee_name: string;
  month: string;
  currency: string;
  trips: number;
  km: string;
  amount: string;
}

export const mileageApi = {
  settings: () => api.get<MileageSettings>("/expenses/mileage/settings"),
  saveSettings: (body: { category_id: string; evidence_required_above_km: string | null; max_km_per_trip: string }) =>
    api.put<MileageSettings>("/expenses/mileage/settings", body),
  rates: () => api.get<MileageRate[]>("/expenses/mileage/rates"),
  createRate: (body: Omit<MileageRate, "id">) => api.post<MileageRate>("/expenses/mileage/rates", body),
  endRate: (id: string, effective_to: string) => api.post<MileageRate>(`/expenses/mileage/rates/${id}/end`, { effective_to }),
  trips: (claimId: string) => api.get<Trip[]>(`/expenses/claims/${claimId}/trips`),
  addTrip: (claimId: string, body: TripWrite) => api.post<Trip>(`/expenses/claims/${claimId}/trips`, body),
  removeTrip: (claimId: string, tripId: string) => api.delete(`/expenses/claims/${claimId}/trips/${tripId}`),
  evidence: (claimId: string, tripId: string, file: File) => api.upload<Trip>(`/expenses/claims/${claimId}/trips/${tripId}/evidence`, file),
  report: (start: string, end: string) => api.get<MileageReportRow[]>("/expenses/mileage/report", { start, end }),
};
