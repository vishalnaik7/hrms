import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Toaster } from "@/components/feedback";
import { ExpenseClaimPage } from "@/features/expenses/ExpensePages";
import { PayrollRunPage } from "@/features/payroll/PayrollPages";
import { PayslipPage } from "@/features/payroll/PayslipPages";
import { ApprovalsPage } from "@/features/time/ApprovalsPage";
import { AttendancePage, zonedIso } from "@/features/time/AttendancePage";
import { LeavePage } from "@/features/time/LeavePage";
import { page, routeFetch } from "@/test/routes";
import { apiError, jsonResponse, renderWithProviders } from "@/test/utils";
import type { ExpenseClaim, LeaveRequest, PayrollRun, TodayStatus } from "@/types/time";

const auth = vi.hoisted(() => ({ permissions: [] as string[], userId: "u-me" }));
vi.mock("@/features/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: auth.userId, employee: { id: "e-me", full_name: "Esha Employee", employee_code: "E1" }, permissions: auth.permissions },
    can: (...p: string[]) => p.every((x) => auth.permissions.includes(x)),
    canAny: (...p: string[]) => p.some((x) => auth.permissions.includes(x)),
  }),
}));

const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
});

const ref = (id: string, name: string) => ({ id, full_name: name, employee_code: id.toUpperCase() });

const today = (over: Partial<TodayStatus> = {}): TodayStatus => ({
  work_date: "2026-03-10",
  clocked_in: false,
  can_clock_in: true,
  can_clock_out: false,
  summary: null,
  punches: [],
  time_zone: "Asia/Kolkata",
  schedule: {
    work_date: "2026-03-10",
    is_working_day: true,
    day_type: "working",
    holiday_name: null,
    shift_id: null,
    shift_name: null,
    scheduled_start: "2026-03-10T03:30:00Z",
    scheduled_end: "2026-03-10T12:30:00Z",
    scheduled_minutes: 480,
    calendar_name: null,
  },
  ...over,
});

describe("zonedIso", () => {
  it("converts company wall-clock time to an instant, across DST", () => {
    expect(zonedIso("2026-03-10", "09:00", "Asia/Kolkata")).toBe("2026-03-10T03:30:00.000Z");
    expect(zonedIso("2026-01-15", "09:00", "America/New_York")).toBe("2026-01-15T14:00:00.000Z");
    expect(zonedIso("2026-07-15", "09:00", "America/New_York")).toBe("2026-07-15T13:00:00.000Z");
  });
});

describe("AttendancePage", () => {
  it("clocks in and shows the day", async () => {
    auth.permissions = ["attendance:punch"];
    let state = today();
    const clockIn = vi.fn(() => {
      state = today({
        clocked_in: true,
        can_clock_in: false,
        can_clock_out: true,
        punches: [{ id: 1, kind: "in", occurred_at: "2026-03-10T03:35:00Z", work_date: "2026-03-10", source: "web", voided_at: null, correction_request_id: null }],
      });
      return jsonResponse(state);
    });
    routeFetch(fetchMock, {
      "GET /api/v1/attendance/today": () => jsonResponse(state),
      "POST /api/v1/attendance/clock-in": clockIn,
      "GET /api/v1/attendance/records": () => jsonResponse(page([])),
      "GET /api/v1/attendance/corrections": () => jsonResponse(page([])),
    });
    renderWithProviders(
      <>
        <AttendancePage />
        <Toaster />
      </>,
    );
    expect(await screen.findByText(/Scheduled 09:00–18:00/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Clock in/ }));
    await waitFor(() => expect(clockIn).toHaveBeenCalled());
    expect(await screen.findByText("Clocked in.")).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: /Clock out/ })).toBeInTheDocument();
    expect(screen.getByLabelText("Today's punches")).toHaveTextContent("In 09:05");
    expect(screen.queryByRole("tab", { name: "Team" })).not.toBeInTheDocument();
  });

  it("explains a refused punch", async () => {
    auth.permissions = ["attendance:punch"];
    routeFetch(fetchMock, {
      "GET /api/v1/attendance/today": () => jsonResponse(today()),
      "POST /api/v1/attendance/clock-in": () => apiError(409, "already_clocked_in", "You are already clocked in"),
      "GET /api/v1/attendance/records": () => jsonResponse(page([])),
      "GET /api/v1/attendance/corrections": () => jsonResponse(page([])),
    });
    renderWithProviders(
      <>
        <AttendancePage />
        <Toaster />
      </>,
    );
    await userEvent.click(await screen.findByRole("button", { name: /Clock in/ }));
    expect(await screen.findByText("You are already clocked in")).toBeInTheDocument();
  });
});

describe("LeavePage", () => {
  it("previews a request and blocks it when the policy refuses", async () => {
    auth.permissions = ["leave:request"];
    const types = [{ id: "t1", name: "Annual leave", code: "AL", description: null, is_paid: true, allow_half_day: true, color: null, status: "active", current_policy: null }];
    const preview = vi.fn((init?: RequestInit) => {
      const body = JSON.parse(String(init!.body));
      return jsonResponse({
        days: body.end_date === "2026-03-20" ? "5" : "1",
        working_days: [],
        excluded: [{ date: "2026-03-14", reason: "weekly_off", name: null }],
        balance_before: "3",
        balance_after: body.end_date === "2026-03-20" ? "-2" : "2",
        problems: body.end_date === "2026-03-20" ? ["Not enough balance: 3 day(s) available"] : [],
      });
    });
    const create = vi.fn((_init?: RequestInit) => jsonResponse({}, 201));
    routeFetch(fetchMock, {
      "GET /api/v1/leave/balances": () =>
        jsonResponse([{ leave_type: { id: "t1", name: "Annual leave", code: "AL", color: null, is_paid: true }, balance: "3", pending: "0", available: "3", taken_this_year: "2", allow_negative: false }]),
      "GET /api/v1/leave/requests": () => jsonResponse(page([])),
      "GET /api/v1/leave/types": () => jsonResponse(types),
      "POST /api/v1/leave/requests/preview": preview,
      "POST /api/v1/leave/requests": create,
    });
    renderWithProviders(<LeavePage />);
    expect(await screen.findByText(/3 balance · 0 pending/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Request leave/ }));
    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByRole("option", { name: "Annual leave" });
    const start = within(dialog).getByLabelText(/From/);
    await userEvent.type(start, "2026-03-16");
    const end = within(dialog).getByLabelText(/^To/);
    await userEvent.clear(end);
    await userEvent.type(end, "2026-03-20");
    expect(await within(dialog).findByText("Not enough balance: 3 day(s) available")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Request leave" })).toBeDisabled();

    await userEvent.clear(end);
    await userEvent.type(end, "2026-03-16");
    expect(await within(dialog).findByText(/1 day\(s\) of leave · balance after: 2/)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "Request leave" }));
    await waitFor(() => expect(create).toHaveBeenCalled());
    expect(JSON.parse(String(create.mock.calls[0]![0]!.body))).toMatchObject({ leave_type_id: "t1", start_date: "2026-03-16", end_date: "2026-03-16" });
  });
});

describe("ApprovalsPage", () => {
  const request = (id: string, who: ReturnType<typeof ref>): LeaveRequest => ({
    id,
    employee: who,
    leave_type: { id: "t1", name: "Annual leave", code: "AL", color: null, is_paid: true },
    start_date: "2026-03-16",
    end_date: "2026-03-17",
    start_session: "full",
    end_session: "full",
    days: "2",
    reason: "Family",
    status: "pending",
    reviewed_at: null,
    review_comment: null,
    cancelled_at: null,
    created_at: "2026-03-01T10:00:00Z",
    has_attachment: false,
    attachment_required: false,
  });

  it("hides the reviewer's own requests and records a decision", async () => {
    auth.permissions = ["leave:approve", "leave:request"];
    const decide = vi.fn((_init?: RequestInit) => jsonResponse({}));
    routeFetch(fetchMock, {
      "GET /api/v1/leave/requests": () => jsonResponse(page([request("r1", ref("e-ravi", "Ravi Report")), request("r2", ref("e-me", "Esha Employee"))])),
      "POST /api/v1/leave/requests/r1/decision": decide,
    });
    renderWithProviders(
      <>
        <ApprovalsPage />
        <Toaster />
      </>,
    );
    expect(await screen.findByText("Ravi Report")).toBeInTheDocument();
    expect(screen.queryByText("Esha Employee")).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Expenses" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Approve Ravi Report" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText(/Comment/), "Enjoy");
    await userEvent.click(within(dialog).getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(decide).toHaveBeenCalled());
    expect(JSON.parse(String(decide.mock.calls[0]![0]!.body))).toEqual({ approve: true, comment: "Enjoy" });
    expect(await screen.findByText("Leave approved.")).toBeInTheDocument();
  });
});

const run = (over: Partial<PayrollRun> = {}): PayrollRun => ({
  id: "run1",
  period: {
    id: "p1",
    name: "March 2026",
    start_date: "2026-03-01",
    end_date: "2026-03-31",
    pay_date: "2026-03-28",
    status: "open",
    statutory_external: false,
    statutory_declared_at: null,
    statutory_note: null,
    run_id: "run1",
    run_status: "pending_approval",
  },
  status: "pending_approval",
  currency: "INR",
  calc_version: "2026.10-1",
  employee_count: 1,
  processed_count: 1,
  error_count: 0,
  warning_count: 0,
  total_gross: "43400.00",
  total_deductions: "0.00",
  total_net: "43400.00",
  statutory_mode: null,
  failure_reason: null,
  created_by: { id: "u-pa", email: "pa@acme.test" },
  processed_by: { id: "u-pa", email: "pa@acme.test" },
  submitted_by: null,
  approved_by: null,
  processed_at: "2026-03-29T10:00:00Z",
  approved_at: null,
  locked_at: null,
  paid_at: null,
  created_at: "2026-03-29T09:00:00Z",
  approval_blockers: [],
  version: 3,
  ...over,
});

describe("PayrollRunPage", () => {
  const routes = (r: PayrollRun, approve = vi.fn((_init?: RequestInit) => jsonResponse(run({ status: "approved" })))) => {
    routeFetch(fetchMock, {
      "GET /api/v1/payroll/runs/run1": () => jsonResponse(r),
      "GET /api/v1/payroll/runs/run1/items": () => jsonResponse(page([])),
      "GET /api/v1/payroll/runs/run1/history": () => jsonResponse([]),
      "POST /api/v1/payroll/runs/run1/approve": approve,
    });
    return approve;
  };

  it("shows why approval is blocked", async () => {
    auth.permissions = ["payroll:read", "payroll:approve"];
    auth.userId = "u-fin";
    routes(run({ approval_blockers: ["Statutory deductions are not calculated by ConnectHiveCRM. Declare on the pay period…"] }));
    renderWithProviders(<PayrollRunPage />, { path: "/payroll/runs/:id", url: "/payroll/runs/run1" });
    expect(await screen.findByText(/Approval is blocked/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approve" })).toBeDisabled();
  });

  it("never lets the processor approve, and approves with the version", async () => {
    auth.permissions = ["payroll:read", "payroll:approve"];
    auth.userId = "u-pa";
    routes(run());
    const view = renderWithProviders(<PayrollRunPage />, { path: "/payroll/runs/:id", url: "/payroll/runs/run1" });
    expect(await screen.findByRole("button", { name: "Approve" })).toBeDisabled();
    view.unmount();

    auth.userId = "u-fin";
    const approve = routes(run());
    renderWithProviders(
      <>
        <PayrollRunPage />
        <Toaster />
      </>,
      { path: "/payroll/runs/:id", url: "/payroll/runs/run1" },
    );
    await userEvent.click(await screen.findByRole("button", { name: "Approve" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent("Approval does not pay anyone");
    await userEvent.click(within(dialog).getByRole("button", { name: "Approve and lock" }));
    await waitFor(() => expect(approve).toHaveBeenCalled());
    expect(JSON.parse(String(approve.mock.calls[0]![0]!.body))).toEqual({ version: 3 });
  });
});

describe("PayslipPage", () => {
  it("shows exact amounts and the statutory note", async () => {
    auth.permissions = ["payslips:read:self"];
    routeFetch(fetchMock, {
      "GET /api/v1/payslips/ps1": () =>
        jsonResponse({
          id: "ps1",
          number: "PS-202603-E1",
          employee: ref("e-me", "Esha Employee"),
          issued_at: "2026-03-29T10:00:00Z",
          payment_status: "unpaid",
          statutory_note: "Statutory deductions (…) were not calculated by ConnectHiveCRM.",
          content: {
            company: { name: "Acme", legal_name: null },
            employee: { name: "Esha Employee", code: "E1", department: "Engineering", designation: null },
            period: { name: "March 2026", start: "2026-03-01", end: "2026-03-31", pay_date: "2026-03-28" },
            currency: "INR",
            days: { period: "31.00", payable: "29.50", unpaid: "1.50" },
            overtime_minutes: 0,
            earnings: [{ code: "BASIC", name: "Basic", kind: "earning", amount: "29500.00", basis: "" }],
            deductions: [],
            gross: "29500.00",
            total_deductions: "0.00",
            net: "29500.00",
            calc_version: "2026.10-1",
            input_hash: "abc",
          },
        }),
    });
    renderWithProviders(<PayslipPage />, { path: "/payslips/:id", url: "/payslips/ps1" });
    expect(await screen.findByText(/were not calculated by ConnectHiveCRM/)).toBeInTheDocument();
    expect(screen.getByText(/Net pay/)).toHaveTextContent("29,500.00");
    expect(screen.getByText(/29.50 payable of 31.00/)).toBeInTheDocument();
    expect(screen.getByText(/not yet recorded as paid/)).toBeInTheDocument();
  });
});

describe("ExpenseClaimPage", () => {
  const claim = (over: Partial<ExpenseClaim> = {}): ExpenseClaim => ({
    id: "x1",
    number: "EXP-000001",
    employee: ref("e-me", "Esha Employee"),
    title: "Client visit",
    currency: "INR",
    total_amount: "1200.50",
    status: "draft",
    submitted_at: null,
    reviewed_at: null,
    review_comment: null,
    reimburse_via_payroll: false,
    reimbursement_reference: null,
    reimbursed_at: null,
    created_at: "2026-03-05T10:00:00Z",
    version: 1,
    items: [{ id: "i1", category_id: "c1", category_name: "Travel", expense_date: "2026-03-05", description: "Taxi", merchant: null, amount: "1200.50", has_receipt: false, receipt_name: null }],
    problems: ["“Taxi” needs a receipt"],
    ...over,
  });

  it("requires receipts before submitting and uploads them", async () => {
    auth.permissions = ["expenses:submit"];
    const upload = vi.fn(() => jsonResponse(claim({ problems: [], items: [{ ...claim().items[0]!, has_receipt: true, receipt_name: "taxi.png" }] })));
    routeFetch(fetchMock, {
      "GET /api/v1/expenses/claims/x1": () => jsonResponse(claim()),
      "GET /api/v1/expenses/categories": () => jsonResponse([{ id: "c1", name: "Travel", code: "TRV", description: null, max_amount: null, receipt_required_above: "500", status: "active" }]),
      "GET /api/v1/expenses/claims/x1/history": () => jsonResponse([]),
      "POST /api/v1/expenses/claims/x1/items/i1/receipt": upload,
    });
    renderWithProviders(
      <>
        <ExpenseClaimPage />
        <Toaster />
      </>,
      { path: "/expenses/:id", url: "/expenses/x1" },
    );
    expect(await screen.findByText("“Taxi” needs a receipt")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Submit" })).toBeDisabled();
    await userEvent.upload(screen.getByLabelText(/Attach receipt/), new File(["png"], "taxi.png", { type: "image/png" }));
    await waitFor(() => expect(upload).toHaveBeenCalled());
    expect(await screen.findByText("Receipt attached.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Submit" })).toBeEnabled();
  });
});
