import { api } from "@/api/client";

export interface EmergencyContact {
  id?: string;
  name: string;
  relationship: string;
  phone: string;
  alternate_phone?: string | null;
  email?: string | null;
  is_primary: boolean;
}

export interface BankAccount {
  account_holder: string;
  bank_name: string;
  routing_code: string;
  account_number_masked: string;
  account_number: string | null;
  status: "pending_verification" | "verified" | "rejected";
  verified_at: string | null;
  rejection_reason: string | null;
  updated_at: string;
}

export interface BankRow {
  employee_id: string;
  employee_code: string;
  name: string;
  account: BankAccount | null;
}

export interface DeclarationItem {
  id: string;
  code: string;
  label: string;
  description: string | null;
  max_amount: string | null;
  active: boolean;
  /** Phase 2: tax-rule section (e.g. 80C) and whether a verified proof is needed. */
  section?: string | null;
  proof_required?: boolean;
}

export interface DeclarationWindow {
  financial_year: string;
  opens_on: string;
  closes_on: string;
}

export interface RentPeriod {
  from: string;
  to: string;
  monthly_rent: string;
  metro: boolean;
  landlord_name?: string | null;
  landlord_pan?: string | null;
  address?: string | null;
}

export interface Declaration {
  id: string;
  employee_id: string;
  employee_name?: string | null;
  financial_year: string;
  status: "draft" | "submitted" | "under_review" | "approved" | "rejected" | "resubmission_required";
  submitted_at: string | null;
  reviewed_at: string | null;
  review_comment: string | null;
  lines: { item_id: string; label: string; amount: string; note: string | null; section?: string | null; proof_required?: boolean; approved_amount?: string | null }[];
  total: string;
  approved_total?: string | null;
  regime?: "old" | "new" | null;
  rent?: RentPeriod[];
  home_loan?: { annual_interest: string; lender?: string | null } | null;
  previous_employer?: { employer_name?: string | null; salary: string; tds: string } | null;
}

export type DeclarationAction = "start_review" | "approve" | "reject" | "request_resubmission";

export interface Policy {
  id: string;
  title: string;
  status: "draft" | "published" | "archived";
  current_version: number | null;
  body: string | null;
  published_at: string | null;
  my_acknowledged_at: string | null;
  draft_body?: string | null;
  acknowledged?: number | null;
  expected?: number | null;
}

export interface AckRow {
  employee_code: string;
  name: string;
  email: string;
  acknowledged_at: string | null;
}

const emp = (id: string) => `/employees/${id}`;

export const peopleApi = {
  contacts: (id: string) => api.get<EmergencyContact[]>(`${emp(id)}/emergency-contacts`),
  saveContacts: (id: string, items: EmergencyContact[]) => api.put<EmergencyContact[]>(`${emp(id)}/emergency-contacts`, { items }),
  bank: (id: string) => api.get<BankAccount | null>(`${emp(id)}/bank-account`),
  saveBank: (id: string, body: { account_holder: string; bank_name: string; routing_code: string; account_number: string }) => api.put<BankAccount>(`${emp(id)}/bank-account`, body),
  revealBank: (id: string) => api.post<BankAccount>(`${emp(id)}/bank-account/reveal`),
  verifyBank: (id: string, approve: boolean, comment?: string) => api.post<BankAccount>(`${emp(id)}/bank-account/verification`, { approve, comment }),
  bankOverview: () => api.get<BankRow[]>("/payroll/bank-accounts"),
  items: (includeInactive = false) => api.get<DeclarationItem[]>(`/tax-declarations/items${includeInactive ? "?include_inactive=true" : ""}`),
  createItem: (body: { code: string; label: string; description?: string | null; max_amount?: string | null; section?: string | null; proof_required?: boolean }) => api.post<DeclarationItem>("/tax-declarations/items", body),
  windows: () => api.get<DeclarationWindow[]>("/tax-declarations/windows"),
  saveWindow: (body: DeclarationWindow) => api.put<DeclarationWindow[]>("/tax-declarations/windows", body),
  mine: (fy: string) => api.get<Declaration | null>(`/tax-declarations/mine?financial_year=${encodeURIComponent(fy)}`),
  saveMine: (body: {
    financial_year: string;
    lines: { item_id: string; amount: string; note?: string | null }[];
    submit: boolean;
    regime?: "old" | "new" | null;
    rent?: RentPeriod[];
    home_loan?: { annual_interest: string; lender?: string | null } | null;
    previous_employer?: { employer_name?: string | null; salary: string; tds: string } | null;
  }) => api.put<Declaration>("/tax-declarations/mine", body),
  declarations: (fy: string, status?: string) => api.get<Declaration[]>(`/tax-declarations?financial_year=${encodeURIComponent(fy)}${status ? `&status=${status}` : ""}`),
  review: (id: string, approve: boolean, comment?: string) => api.post<Declaration>(`/tax-declarations/${id}/review`, { approve, comment }),
  decide: (id: string, action: DeclarationAction, comment?: string, approved_amounts?: Record<string, string>) =>
    api.post<Declaration>(`/tax-declarations/${id}/decision`, { action, comment: comment || null, approved_amounts: approved_amounts ?? null }),
  policies: () => api.get<Policy[]>("/policies"),
  createPolicy: (title: string, body: string) => api.post<Policy>("/policies", { title, body }),
  updatePolicy: (id: string, title: string, body: string) => api.put<Policy>(`/policies/${id}`, { title, body }),
  publishPolicy: (id: string) => api.post<Policy>(`/policies/${id}/publish`),
  acknowledge: (id: string, version: number) => api.post<Policy>(`/policies/${id}/acknowledge`, { version }),
  acknowledgements: (id: string) => api.get<AckRow[]>(`/policies/${id}/acknowledgements`),
};
