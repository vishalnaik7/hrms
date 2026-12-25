import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ArrearsPage, LoansPage, MySettlementPage, SettlementsPage } from "@/features/settlement/SettlementPages";
import { routeFetch } from "@/test/routes";
import { jsonResponse, renderWithProviders } from "@/test/utils";

const perms = new Set<string>();
vi.mock("@/features/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "u-1", scope: "tenant", employee: { id: "e1" }, permissions: [...perms] },
    can: (p: string) => perms.has(p),
    canAny: (...p: string[]) => p.some((x) => perms.has(x)),
  }),
}));

const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  perms.clear();
});

const page = <T,>(items: T[]) => ({ items, total: items.length, page: 1, page_size: 25, pages: 1 });
const brief = { id: "e1", name: "Esha Employee", code: "E1" };
const loan = {
  id: "l1", number: "LN-000001", kind: "loan", employee: brief, loan_type: { id: "t1", code: "PERS", name: "Personal loan" },
  status: "under_approval", requested_amount: "12000.00", purpose: "Medical", preferred_installments: 3, application_date: "2026-02-01",
  recovery_start: null, approved_amount: null, installments: null, interest_method: "none", annual_interest_rate: "0",
  current_stage: "Finance", stages: [], rejection_reason: null, disbursed_amount: null, disbursed_on: null, disbursement_reference: null,
  principal_outstanding: "0", interest_outstanding: "0", closure_amount: null, can_decide: true, version: 2,
};
const detail = { ...loan, eligibility: null, schedule: [], transactions: [], history: [], documents: [] };

describe("LoansPage", () => {
  it("shows the approver queue and approves", async () => {
    perms.add("loans:approve");
    let decided: unknown = null;
    routeFetch(fetchMock, {
      "GET /api/v1/loans": () => jsonResponse(page([loan])),
      "GET /api/v1/loans/l1": () => jsonResponse(detail),
      "POST /api/v1/loans/l1/decision": (init) => ((decided = JSON.parse(String(init?.body))), jsonResponse({ ...detail, status: "approved" })),
    });
    renderWithProviders(<LoansPage />);
    await userEvent.click(await screen.findByRole("button", { name: /LN-000001/ }));
    expect(await screen.findByText("Waiting for: Finance")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(decided).toEqual({ action: "approve", comment: "" }));
    // No apply button without the self-service permission.
    expect(screen.queryByRole("button", { name: "Apply for a loan" })).not.toBeInTheDocument();
  });

  it("lets an employee apply: draft then submit", async () => {
    perms.add("advances:request:self");
    const calls: string[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/advances": () => jsonResponse(page([])),
      "GET /api/v1/advances/types": () => jsonResponse([{ id: "t2", kind: "advance", name: "Salary advance", status: "active" }]),
      "POST /api/v1/advances": (init) => (calls.push(`draft ${JSON.parse(String(init?.body)).requested_amount}`), jsonResponse({ ...detail, id: "a1", status: "draft" }, 201)),
      "POST /api/v1/advances/a1/submit": () => (calls.push("submit"), jsonResponse({ ...detail, id: "a1", status: "submitted" })),
    });
    renderWithProviders(<LoansPage kind="advance" />);
    expect(await screen.findByText("No applications yet")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Request an advance" }));
    await userEvent.selectOptions(await screen.findByLabelText(/Type/), "t2");
    await userEvent.type(screen.getByLabelText(/Amount/), "5000");
    await userEvent.type(screen.getByLabelText(/Purpose/), "Rent deposit");
    await userEvent.click(screen.getByRole("button", { name: "Apply for salary advance" }));
    await waitFor(() => expect(calls).toEqual(["draft 5000", "submit"]));
  });
});

describe("ArrearsPage", () => {
  it("lists arrears and shows the month-by-month difference", async () => {
    perms.add("payroll:arrears:approve");
    const arrear = {
      id: "ar1", number: "ARR-000001", employee: brief, reason_type: "increment", reason: "Increment", effective_from: "2026-03-01",
      effective_until: null, include_attendance: false, apply_going_forward: false, status: "pending_approval", target_period_id: null,
      total_earnings: "12600.00", total_deductions: "0", net: "12600.00", messages: [], created_at: "2026-04-02T00:00:00Z",
    };
    routeFetch(fetchMock, {
      "GET /api/v1/payroll/arrears": () => jsonResponse(page([arrear])),
      "GET /api/v1/payroll/arrears/ar1": () =>
        jsonResponse({ ...arrear, periods: [], history: [], lines: [{ id: "x", period_id: "p", period_start: "2026-03-01", code: "BASIC", name: "Basic", kind: "earning", original_amount: "31000.00", revised_amount: "40000.00", difference: "9000.00", explanation: "revised salary" }] }),
      "GET /api/v1/payroll/periods": () => jsonResponse([]),
    });
    renderWithProviders(<ArrearsPage />);
    await userEvent.click(await screen.findByRole("button", { name: /ARR-000001/ }));
    expect(await screen.findByText("₹9,000.00")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approve" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Validate" })).not.toBeInTheDocument();
  });
});

const settlement = {
  id: "s1", number: "FNF-000001", employee: brief, offboarding_record_id: "r1", status: "paid", last_working_day: "2026-03-20",
  exit_reason: "resignation", payout_period: { id: "p1", name: "March 2026" }, total_earnings: "135525.33", total_deductions: "33066.67",
  net_before_statutory: "102458.66", final_net_pay: "120000.00", payment_reference: "UTR", paid_at: null,
  messages: [{ level: "warning", code: "gratuity_tax_unverified", message: "Gratuity is shown fully taxable" }], days_since_last_day: 10, version: 5,
  items: [
    { id: "i1", category: "earning", code: "GRATUITY", label: "Gratuity", amount: "125192.00", taxable_amount: null, exemption_reason: null, source_type: "gratuity", formula: "31000 × 15 × 7 ÷ 26", policy: "Approved gratuity rule", period: null, details: {}, manual: false, reason: null },
    { id: "i2", category: "info", code: "NOTICE", label: "Notice period", amount: "0", taxable_amount: null, exemption_reason: null, source_type: "notice", formula: "Internal", policy: "x", period: null, details: {}, manual: false, reason: null },
  ],
  clearances: [], gratuity: null, payroll_item: null, history: [], exit: {},
};

describe("Settlements", () => {
  it("shows the employee their statement without internal notes", async () => {
    routeFetch(fetchMock, { "GET /api/v1/settlements/mine": () => jsonResponse([settlement]) });
    renderWithProviders(<MySettlementPage />);
    expect(await screen.findByText("31000 × 15 × 7 ÷ 26")).toBeInTheDocument();
    expect(screen.queryByText("Notice period")).not.toBeInTheDocument();
    expect(screen.queryByText("Gratuity is shown fully taxable")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Close" })).not.toBeInTheDocument();
  });

  it("lets a clearance approver clear their department", async () => {
    perms.add("offboarding:clearance");
    let body: unknown = null;
    routeFetch(fetchMock, {
      "GET /api/v1/clearances": () =>
        jsonResponse([{ id: "c1", record_id: "r1", employee_id: "e1", employee_name: "Esha Employee", department_key: "it", name: "IT", status: "pending", checklist: [{ key: "i0", label: "Laptop returned", done: false }], recovery_amount: null, comments: null, auto_checks: [{ check: "assets", ok: false, message: "1 asset(s) not returned" }], can_decide: true }]),
      "POST /api/v1/clearances/c1/decision": (init) => ((body = JSON.parse(String(init?.body))), jsonResponse({})),
    });
    renderWithProviders(<SettlementsPage />);
    expect(await screen.findByText(/asset.s. not returned/)).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Laptop returned"));
    await userEvent.click(screen.getByRole("button", { name: "Clear" }));
    await waitFor(() => expect(body).toEqual({ action: "clear", comments: null, checklist: { i0: true } }));
  });
});
