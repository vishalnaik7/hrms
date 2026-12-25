import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { TaxEstimate } from "@/features/people/PeoplePages";
import { ComplianceRules, ProofVerification, StatutoryDashboard, StatutoryProfiles } from "@/features/statutory/StatutoryPages";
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

const rule = {
  id: "r1", kind: "pf", jurisdiction: "IN", jurisdiction_name: "India", name: "EPF from 17 Sep 2026",
  effective_from: "2026-09-17", effective_until: null, financial_year: null, params: { wage_ceiling: "25000" },
  sources: [{ title: "Gazette S.O. 5109(E)", url: "https://egazette.gov.in/x", verified_on: "2026-12-07" }],
  unconfirmed: ["EDLI ceiling basis"], template_key: "pf-2026-09-17", status: "awaiting_approval",
  created_by: "u-2", submitted_at: "2026-12-07T00:00:00Z", approved_by: null, approved_at: null, decision_note: null, version: 2,
};

describe("ComplianceRules", () => {
  it("lets a compliance approver approve a submitted rule and warns when no tax rule is approved", async () => {
    perms.add("payroll:compliance:approve");
    let decided: unknown = null;
    routeFetch(fetchMock, {
      "GET /api/v1/payroll/compliance/rules": () => jsonResponse([rule]),
      "POST /api/v1/payroll/compliance/rules/r1/decision": (init) => ((decided = JSON.parse(String(init?.body))), jsonResponse({ ...rule, status: "approved" })),
    });
    renderWithProviders(<ComplianceRules />);
    expect(await screen.findByText("EPF from 17 Sep 2026")).toBeInTheDocument();
    expect(screen.getByText("Awaiting compliance approval")).toBeInTheDocument();
    expect(screen.getByText(/No income-tax rule is approved/)).toBeInTheDocument();
    // Authoring is not offered to an approver without the manage permission.
    expect(screen.queryByRole("button", { name: "New rule version" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Details" }));
    expect(screen.getByText("EDLI ceiling basis")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(decided).toEqual({ approve: true, note: null }));
  });

  it("imports a verified template as a draft", async () => {
    perms.add("payroll:compliance:manage");
    let imported = false;
    routeFetch(fetchMock, {
      "GET /api/v1/payroll/compliance/rules": () => jsonResponse([]),
      "GET /api/v1/payroll/compliance/templates": () =>
        jsonResponse([{ key: "esi-2019-07-01", kind: "esi", jurisdiction: "IN", name: "ESI from 1 Jul 2019", effective_from: "2019-07-01", effective_until: null, params: {}, sources: [], unconfirmed: [] }]),
      "POST /api/v1/payroll/compliance/templates/esi-2019-07-01/import": () => ((imported = true), jsonResponse({ ...rule, status: "draft" }, 201)),
    });
    renderWithProviders(<ComplianceRules />);
    await userEvent.click(await screen.findByRole("button", { name: "Import as draft" }));
    await waitFor(() => expect(imported).toBe(true));
  });
});

const profile = {
  employee_id: "e9", employee_name: "Esha Employee", employee_code: "E009", date_of_birth: null, gender: "female",
  location_state: "MH", effective_state: "MH", exists: true, pan: "••••234F", uan: "••••0400", esi_number: null,
  pf_status: "member", eps: "auto", pf_on_actual_wages: false, vpf_percent: "0", pf_joined_on: null, previous_pf_member: false,
  previous_pf_exit_date: null, esi_status: "auto", esi_disability: false, work_state: null, pt_exempt: false,
  pt_exempt_reason: null, lwf_exempt: false, tax_regime: null, metro_city: false, version: 1,
};

describe("StatutoryProfiles", () => {
  it("shows identifiers masked and reveals one only with a reason", async () => {
    perms.add("payroll:statutory:read").add("payroll:statutory:manage");
    let revealBody: unknown = null;
    vi.spyOn(window, "prompt").mockReturnValue("Form 16 check");
    routeFetch(fetchMock, {
      "GET /api/v1/payroll/statutory/profiles": () => jsonResponse({ items: [profile], total: 1, page: 1, page_size: 50 }),
      "POST /api/v1/payroll/statutory/profiles/e9/reveal": (init) => ((revealBody = JSON.parse(String(init?.body))), jsonResponse({ identifier: "pan", value: "ABCDE1234F" })),
    });
    renderWithProviders(<StatutoryProfiles />);
    expect(await screen.findByText("••••234F")).toBeInTheDocument();
    expect(screen.queryByText("ABCDE1234F")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Esha Employee" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByLabelText("PAN")).toHaveValue("");  // stored values are never put in inputs
    await userEvent.click(within(dialog).getByRole("button", { name: "Reveal PAN" }));
    await waitFor(() => expect(revealBody).toEqual({ identifier: "pan", reason: "Form 16 check" }));
    expect(await within(dialog).findByText(/ABCDE1234F/)).toBeInTheDocument();
  });
});

describe("StatutoryDashboard", () => {
  it("shows totals, the PF admin minimum and compliance issues, labelled as preparation data", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/payroll/statutory/summary": () =>
        jsonResponse({
          period: { id: "p1", name: "April 2026", start_date: "2026-04-01", end_date: "2026-04-30" },
          financial_year: "2026-27",
          run: { id: "run1", status: "approved", statutory_mode: "calculated", locked: true },
          totals: { pf: { employees: 1, wages: "15000.00", employee: "1800.00", employer: "1950.00", by_state: {} } },
          pf_admin: { computed: "75.00", minimum: "500.00", payable: "500.00", members: 1 },
          issues: [{ level: "warning", code: "uan_missing", count: 1, message: "1 employee(s) in this run have no UAN recorded" }],
          note: "Preparation data, not an official filing format.",
        }),
    });
    renderWithProviders(<StatutoryDashboard periodId="p1" />);
    expect(await screen.findByText("From approved payroll")).toBeInTheDocument();
    expect(screen.getByText("₹3,750.00")).toBeInTheDocument();
    expect(screen.getByText(/payable ₹500.00/)).toBeInTheDocument();
    expect(screen.getByText(/have no UAN recorded/)).toBeInTheDocument();
    expect(screen.getByText(/not an official filing format/)).toBeInTheDocument();
  });
});

describe("ProofVerification", () => {
  it("cannot verify before the file is scanned and asks a reason to reject", async () => {
    perms.add("tax:declarations:review");
    const proof = { id: "pr1", declaration_id: "d1", employee_id: "e9", item_id: "i1", item_label: "PPF", amount: "60000", note: null, status: "pending", rejection_reason: null, reviewed_at: null, created_at: "2026-12-07T00:00:00Z", file_name: "ppf.pdf", file_ready: false };
    let body: unknown = null;
    vi.spyOn(window, "prompt").mockReturnValue("Statement is for last year");
    routeFetch(fetchMock, {
      "GET /api/v1/payroll/tax/proofs": () => jsonResponse([proof]),
      "POST /api/v1/payroll/tax/proofs/pr1/review": (init) => ((body = JSON.parse(String(init?.body))), jsonResponse({ ...proof, status: "rejected" })),
    });
    renderWithProviders(<ProofVerification />);
    expect(await screen.findByRole("button", { name: "Verify" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Scanning…" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    await waitFor(() => expect(body).toEqual({ approve: false, reason: "Statement is for last year" }));
  });
});

describe("TaxEstimate", () => {
  it("explains that no estimate is shown without an approved rule", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/payroll/tax/calculations/me": () =>
        jsonResponse({ available: false, financial_year: "2026-27", reason: "No approved income-tax rule for 2026-27." }),
    });
    renderWithProviders(<TaxEstimate fy="2026-27" />);
    expect(await screen.findByText("No approved income-tax rule for 2026-27.")).toBeInTheDocument();
  });
});
