import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { MileagePage, ReceiptsPage } from "@/features/phase19/ExpenseExtrasPages";
import { MfaAccountCard } from "@/features/phase19/MfaPages";
import { BankFilesPage, GlJournalPage } from "@/features/phase19/PayrollExportPages";
import { page, routeFetch } from "@/test/routes";
import { jsonResponse, renderWithProviders } from "@/test/utils";

const auth = vi.hoisted(() => ({ permissions: [] as string[] }));
vi.mock("@/features/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "u-me", full_name: "Pat Payroll", tenant: { timezone: "Asia/Kolkata" }, permissions: auth.permissions, employee: { id: "e-me" } },
    can: (...p: string[]) => p.every((x) => auth.permissions.includes(x)),
    canAny: (...p: string[]) => p.some((x) => auth.permissions.includes(x)),
    adopt: vi.fn(),
  }),
}));

const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  auth.permissions = [];
});

const body = (init?: RequestInit) => JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;

const run = { id: "r1", status: "approved", currency: "INR", total_net: "43400.00", period: { id: "p1", name: "March 2026" } };
const bankFile = {
  id: "f1",
  number: "BSF-00001",
  run_id: "r1",
  period: "March 2026",
  format_name: "Example Bank",
  status: "pending_approval",
  currency: "INR",
  value_date: "2026-04-01",
  line_count: 1,
  total_amount: "43400.00",
  excluded: [{ employee_code: "E002", reason: "bank_account_not_verified", amount: "1000.00" }],
  prepared_by: "Pat Payroll",
  prepared_by_id: "u-me",
  decided_by: null,
  decided_at: null,
  decision_comment: null,
  generated: false,
  sha256: null,
  validation: null,
  download_count: 0,
  created_at: "2026-03-31T10:00:00Z",
  lines: [{ employee_code: "E001", employee_name: "Esha Employee", amount: "43400.00", account: "••••9012", routing_code: "EXMP0001234", active: true }],
};

function bankRoutes(file = bankFile) {
  return {
    "GET /api/v1/payroll/bank-files": () => jsonResponse([file]),
    "GET /api/v1/payroll/bank-file-formats": () => jsonResponse([]),
    "GET /api/v1/payroll/runs": () => jsonResponse(page([run])),
    "GET /api/v1/payroll/bank-files/f1": () => jsonResponse(file),
  };
}

describe("BankFilesPage", () => {
  it("shows only masked accounts and does not let the maker approve", async () => {
    auth.permissions = ["payroll:process", "payroll:approve"];
    routeFetch(fetchMock, bankRoutes());
    renderWithProviders(<BankFilesPage />);
    await userEvent.click(await screen.findByRole("button", { name: /BSF-00001/ }));
    expect(await screen.findByText("••••9012")).toBeInTheDocument();
    expect(screen.queryByText(/123456789012/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve and generate" })).not.toBeInTheDocument();
    expect(screen.getByText("Someone else must approve a file you prepared.")).toBeInTheDocument();
    expect(screen.getByText(/This system does not send money/)).toBeInTheDocument();
  });

  it("lets a different approver approve", async () => {
    auth.permissions = ["payroll:approve"];
    let decided: Record<string, unknown> | null = null;
    routeFetch(fetchMock, {
      ...bankRoutes({ ...bankFile, prepared_by_id: "u-other", prepared_by: "Someone Else" }),
      "POST /api/v1/payroll/bank-files/f1/decision": (init) => (
        (decided = body(init)),
        jsonResponse({ ...bankFile, status: "approved", generated: true, validation: { ok: true, problems: [], rows: 1, total: "43400.00" } })
      ),
    });
    renderWithProviders(<BankFilesPage />);
    await userEvent.click(await screen.findByRole("button", { name: /BSF-00001/ }));
    await userEvent.click(await screen.findByRole("button", { name: "Approve and generate" }));
    await waitFor(() => expect(decided).toEqual({ approve: true, comment: null }));
    // No prepare form without payroll:process.
    expect(screen.queryByText("Prepare a file")).not.toBeInTheDocument();
  });
});

describe("GlJournalPage", () => {
  it("blocks export while lines are unmapped", async () => {
    auth.permissions = ["payroll:process"];
    routeFetch(fetchMock, {
      "GET /api/v1/payroll/runs": () => jsonResponse(page([run])),
      "GET /api/v1/payroll/gl/journals": () => jsonResponse([]),
      "GET /api/v1/payroll/gl/preview/r1": () =>
        jsonResponse({
          run_id: "r1",
          period: "March 2026",
          accounting_period: "2026-03",
          posting_date: "2026-03-31",
          currency: "INR",
          lines: [],
          total_debit: "0",
          total_credit: "0",
          balanced: false,
          unmapped: [{ line_type: "earning", component_code: "BASIC", amount: "31000.00" }],
          unbalanced_employees: [],
          skipped_error_items: 0,
        }),
    });
    renderWithProviders(<GlJournalPage />);
    await screen.findByRole("option", { name: /March 2026/ });
    await userEvent.selectOptions(screen.getByLabelText("Approved payroll run"), "r1");
    expect(await screen.findByText(/Not mapped: earning BASIC/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Export journal" })).toBeDisabled();
    expect(screen.getByText("Not ready")).toBeInTheDocument();
  });
});

const scan = {
  id: "s1",
  status: "extracted",
  provider: "pdf_text",
  verified: false,
  file_name: "receipt.pdf",
  extracted: { merchant: { value: "Blue Tokai", confidence: 0.5 }, amount: { value: "262.50", confidence: 0.85 }, date: { value: "2026-03-05", confidence: 0.9 }, currency: { value: "INR", confidence: 0.8 } },
  merchant: null,
  receipt_date: null,
  amount: null,
  currency: null,
  tax_amount: null,
  corrected_fields: [],
  confirmed_at: null,
  duplicate_reason: "same_file",
  expense_item_id: null,
  created_at: "2026-03-05T10:00:00Z",
};

describe("ReceiptsPage", () => {
  it("shows read values as unverified and sends the employee's corrections", async () => {
    auth.permissions = ["expenses:submit"];
    let confirmed: Record<string, unknown> | null = null;
    routeFetch(fetchMock, {
      "GET /api/v1/expenses/receipts": () => jsonResponse([scan]),
      "GET /api/v1/expenses/claims": () => jsonResponse(page([])),
      "GET /api/v1/expenses/categories": () => jsonResponse([]),
      "POST /api/v1/expenses/receipts/s1/confirm": (init) => ((confirmed = body(init)), jsonResponse({ ...scan, verified: true, status: "confirmed" })),
    });
    renderWithProviders(<ReceiptsPage />);
    expect(await screen.findByText("Unverified")).toBeInTheDocument();
    expect(screen.getByText("Possible duplicate")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Check" }));
    expect(await screen.findByText(/Read: 262.50 \(high confidence\)/)).toBeInTheDocument();
    expect(screen.getByText(/This file was uploaded before/)).toBeInTheDocument();
    const amount = screen.getByLabelText("Amount");
    await userEvent.clear(amount);
    await userEvent.type(amount, "260.00");
    await userEvent.click(screen.getByRole("button", { name: "Confirm values" }));
    await waitFor(() => expect(confirmed).toMatchObject({ merchant: "Blue Tokai", amount: "260.00", receipt_date: "2026-03-05", currency: "INR" }));
  });
});

describe("MileagePage", () => {
  const settings = { category_id: "c1", category_name: "Mileage", evidence_required_above_km: "100", max_km_per_trip: "500", configured: true, vehicle_types: ["car", "motorcycle"] };

  it("tells the employee when mileage is not set up", async () => {
    auth.permissions = ["expenses:submit"];
    routeFetch(fetchMock, {
      "GET /api/v1/expenses/mileage/settings": () => jsonResponse({ ...settings, configured: false, category_id: null }),
      "GET /api/v1/expenses/claims": () => jsonResponse(page([])),
    });
    renderWithProviders(<MileagePage />);
    expect(await screen.findByText("Mileage claims are not set up for your company yet.")).toBeInTheDocument();
    expect(screen.getByText(/Your location is never tracked/)).toBeInTheDocument();
  });

  it("adds a trip without sending an amount", async () => {
    auth.permissions = ["expenses:submit"];
    let sent: Record<string, unknown> | null = null;
    routeFetch(fetchMock, {
      "GET /api/v1/expenses/mileage/settings": () => jsonResponse(settings),
      "GET /api/v1/expenses/claims": () => jsonResponse(page([{ id: "cl1", number: "EXP-1", title: "Travel" }])),
      "GET /api/v1/expenses/claims/cl1/trips": () => jsonResponse([]),
      "POST /api/v1/expenses/claims/cl1/trips": (init) => (
        (sent = body(init)),
        jsonResponse({ id: "t1", amount: "235.60", currency: "INR" }, 201)
      ),
    });
    renderWithProviders(<MileagePage />);
    await screen.findByRole("option", { name: /EXP-1/ });
    await userEvent.selectOptions(screen.getByLabelText("Claim"), "cl1");
    await userEvent.type(screen.getByLabelText("Date"), "2026-03-10");
    await userEvent.type(screen.getByLabelText("From"), "Office");
    await userEvent.type(screen.getByLabelText("To"), "Client site");
    await userEvent.type(screen.getByLabelText(/Distance one way/), "12.4");
    await userEvent.type(screen.getByLabelText("Purpose"), "Client meeting");
    await userEvent.click(screen.getByRole("checkbox", { name: /Return journey/ }));
    await userEvent.click(screen.getByRole("button", { name: "Add trip" }));
    await waitFor(() => expect(sent).toMatchObject({ distance_km: "12.4", round_trip: true, vehicle_type: "car", start_location: "Office" }));
    expect(sent).not.toHaveProperty("amount");
    expect(screen.getByText(/Trips over 100 km need evidence/)).toBeInTheDocument();
  });
});

describe("MfaAccountCard", () => {
  it("turns on with a code and shows the recovery codes", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/me/mfa": () => jsonResponse({ enabled: false, enabled_at: null, recovery_codes_remaining: 0, policy: "optional", required: false, setup_pending: false }),
      "POST /api/v1/me/mfa/setup": () => jsonResponse({ secret: "JBSWY3DPEHPK3PXP", otpauth_uri: "otpauth://totp/x", qr_svg: "<svg/>" }),
      "POST /api/v1/me/mfa/enable": () =>
        jsonResponse({ recovery_codes: ["aaaaa-bbbbb"], session: { access_token: "t2", token_type: "bearer", expires_in: 900, user: {} } }),
    });
    renderWithProviders(<MfaAccountCard />);
    await userEvent.click(await screen.findByRole("button", { name: /Set up/ }));
    expect(await screen.findByText("JBSWY3DPEHPK3PXP")).toBeInTheDocument();
    const turnOn = screen.getByRole("button", { name: "Turn on" });
    expect(turnOn).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Code from the app"), "123456");
    await userEvent.click(turnOn);
    expect(await screen.findByRole("list", { name: "Recovery codes" })).toHaveTextContent("aaaaa-bbbbb");
  });
});
