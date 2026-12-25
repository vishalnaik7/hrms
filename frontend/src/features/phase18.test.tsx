import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { BillableReport, CompCycle, GrievanceDetail, RecruitmentAnalytics, ValidationStatus, WeekSheet } from "@/api/phase18";
import { addDays, mondayOf } from "@/api/phase18";
import { CompensationCyclePage, CompensationPage } from "@/features/phase18/CompensationPages";
import { FeedbackPage, OneOnOnePage } from "@/features/phase18/FeedbackPages";
import { GrievanceCasePage, GrievancesPage } from "@/features/phase18/GrievancePages";
import { LeaveYearPage } from "@/features/phase18/LeaveYearPage";
import { RecruitmentAnalyticsPage } from "@/features/phase18/RecruitmentAnalyticsPage";
import { StatutoryValidationPage } from "@/features/phase18/StatutoryValidationPage";
import { TimesheetsPage } from "@/features/phase18/TimesheetsPage";
import { page, routeFetch } from "@/test/routes";
import { jsonResponse, renderWithProviders } from "@/test/utils";

const auth = vi.hoisted(() => ({ permissions: [] as string[], employee: { id: "e-me" } as { id: string } | null, userId: "u-me" }));
vi.mock("@/features/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: auth.userId, tenant: { timezone: "Asia/Kolkata" }, permissions: auth.permissions, employee: auth.employee },
    can: (...p: string[]) => p.every((x) => auth.permissions.includes(x)),
    canAny: (...p: string[]) => p.some((x) => auth.permissions.includes(x)),
  }),
}));

const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  auth.permissions = [];
  auth.employee = { id: "e-me" };
  auth.userId = "u-me";
});

const body = (init?: RequestInit) => JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
const err = (status: number, code: string, message: string) => jsonResponse({ error: { code, message, details: [] } }, status);

// --- Leave year and accruals --------------------------------------------------------------------

const yearOverview = {
  current: { start: "2026-01-01", end: "2026-12-31", label: "2026", start_month: 1, kind: "calendar", transition: false },
  next: { start: "2027-01-01", end: "2027-03-31", label: "Jan–Mar 2027", start_month: 1, kind: "calendar", transition: true },
  configs: [{ id: "c1", start_month: 4, start_month_name: "April", kind: "financial", effective_from: "2027-04-01", note: null, created_at: "2026-12-01T00:00:00Z", future: true }],
  history: [],
};

describe("LeaveYearPage", () => {
  it("shows the leave year and transition, and lets an employee read only their own history", async () => {
    auth.permissions = ["leave:request"];
    routeFetch(fetchMock, {
      "GET /api/v1/leave/year": () => jsonResponse(yearOverview),
      "GET /api/v1/leave/accruals/history": () =>
        jsonResponse(page([{ id: "a1", leave_type_id: "t1", leave_type: "Casual", period_key: "2026-Q4", period_start: "2026-10-01", basis: "leave_year", entitled: "3.0", credited: "1.0", capped: true, created_at: "2026-10-01T00:00:00Z" }])),
    });
    renderWithProviders(<LeaveYearPage />);
    expect(await screen.findByText("Transition")).toBeInTheDocument();
    expect(await screen.findByText("Capped")).toBeInTheDocument();
    // No admin controls without leave:manage.
    expect(screen.queryByText("Change the leave year")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Run accruals now" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Withdraw" })).not.toBeInTheDocument();
  });

  it("validates that a new leave year starts on the 1st of its month before sending", async () => {
    auth.permissions = ["leave:manage", "leave:request"];
    const posted: Record<string, unknown>[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/leave/year": () => jsonResponse(yearOverview),
      "GET /api/v1/leave/accruals/runs": () => jsonResponse(page([])),
      "GET /api/v1/leave/accruals/history": () => jsonResponse(page([])),
      "POST /api/v1/leave/year/configs": (init) => (posted.push(body(init)), jsonResponse(yearOverview.configs[0], 201)),
    });
    renderWithProviders(<LeaveYearPage />);
    const date = await screen.findByLabelText(/Effective from/);
    await userEvent.type(date, "2028-04-15");
    expect(screen.getByText("Must be 1 April")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Schedule change" })).toBeDisabled();
    await userEvent.clear(date);
    await userEvent.type(date, "2028-04-01");
    await userEvent.click(screen.getByRole("button", { name: "Schedule change" }));
    await waitFor(() => expect(posted).toEqual([{ start_month: 4, effective_from: "2028-04-01", note: null }]));
    expect(screen.getByText("No accrual runs yet")).toBeInTheDocument();
  });

  it("shows an error state when the leave year cannot load", async () => {
    auth.permissions = ["leave:request"];
    routeFetch(fetchMock, {
      "GET /api/v1/leave/year": () => err(500, "server_error", "Leave service down"),
      "GET /api/v1/leave/accruals/history": () => jsonResponse(page([])),
    });
    renderWithProviders(<LeaveYearPage />);
    expect(await screen.findByText("Leave service down")).toBeInTheDocument();
  });
});

// --- Statutory validation -----------------------------------------------------------------------

const status = (o: Partial<ValidationStatus> = {}): ValidationStatus => ({
  disclaimer: "Validation records named people's statements. It is not a certification of legal compliance by this product.",
  statutory_mode: "draft",
  production_enabled: false,
  production_enabled_by: null,
  production_enabled_at: null,
  production_note: null,
  ready_for_production: false,
  rules: [
    {
      rule_id: "r1",
      kind: "lwf",
      jurisdiction: "MH",
      name: "LWF Maharashtra",
      effective_from: "2026-01-01",
      effective_until: null,
      unconfirmed: true,
      engine_cases: 2,
      state: "not_validated",
      validation: null,
      last_run: null,
    },
  ],
  validated: 0,
  total: 1,
  ...o,
});

describe("StatutoryValidationPage", () => {
  it("shows the disclaimer and keeps production disabled until every rule is validated", async () => {
    auth.permissions = ["payroll:compliance:validate"];
    routeFetch(fetchMock, {
      "GET /api/v1/payroll/compliance/validation": () => jsonResponse(status()),
      "GET /api/v1/payroll/compliance/validation/cases": () => jsonResponse(page([])),
    });
    renderWithProviders(<StatutoryValidationPage />);
    expect(await screen.findByText(/not a certification of legal compliance/)).toBeInTheDocument();
    expect(screen.getByText("Not validated")).toBeInTheDocument();
    expect(screen.getByText("Unconfirmed parameters")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/Approval note/), "All good to go");
    expect(screen.getByRole("button", { name: "Enable production use" })).toBeDisabled();
  });

  it("hides expert actions from a read-only user", async () => {
    auth.permissions = ["payroll:statutory:read"];
    routeFetch(fetchMock, {
      "GET /api/v1/payroll/compliance/validation": () => jsonResponse(status()),
      "GET /api/v1/payroll/compliance/validation/cases": () => jsonResponse(page([])),
    });
    renderWithProviders(<StatutoryValidationPage />);
    expect(await screen.findByText("LWF Maharashtra")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Record expert review" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Run 2 cases/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Enable production use" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add worked example" })).not.toBeInTheDocument();
  });

  it("rejects invalid JSON in a worked example before sending", async () => {
    auth.permissions = ["payroll:compliance:manage"];
    routeFetch(fetchMock, {
      "GET /api/v1/payroll/compliance/validation": () => jsonResponse(status()),
      "GET /api/v1/payroll/compliance/validation/cases": () => jsonResponse(page([])),
    });
    renderWithProviders(<StatutoryValidationPage />);
    await userEvent.type(await screen.findByLabelText(/^Name/), "Case one");
    await userEvent.type(screen.getByLabelText(/^Source/), "Official notification");
    await userEvent.type(screen.getByLabelText(/Inputs \(JSON\)/), "not json");
    await userEvent.click(screen.getByRole("button", { name: "Add worked example" }));
    expect(await screen.findByText("Not valid JSON")).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);
  });
});

// --- Compensation -------------------------------------------------------------------------------

const cycle = (o: Partial<CompCycle> = {}): CompCycle => ({
  id: "cy1",
  name: "Annual 2027",
  effective_date: "2027-04-01",
  status: "open",
  department_ids: [],
  designation_ids: [],
  employment_types: [],
  min_service_months: null,
  budget_percent: "10.00",
  currency: "INR",
  note: null,
  created_by: "u-hr",
  applied_by: null,
  applied_at: null,
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
  version: 1,
  proposal_counts: { submitted: 1 },
  ...o,
});
const proposal = {
  id: "p1",
  cycle_id: "cy1",
  employee: { id: "e-x", name: "Asha Rao", employee_code: "E010" },
  current_monthly: "50000.00",
  current_annual_ctc: null,
  change_type: "percent",
  change_value: "10.00",
  proposed_monthly: "55000.00",
  proposed_annual_ctc: null,
  increase_monthly: "5000.00",
  increase_percent: "10.00",
  currency: "INR",
  justification: "Strong year",
  status: "submitted",
  proposed_by: "u-hr",
  submitted_at: "2026-12-02T00:00:00Z",
  decided_by: null,
  decided_at: null,
  decision_comment: null,
  applied_salary_configuration_id: null,
  applied_at: null,
  has_letter: false,
  created_at: "2026-12-01T00:00:00Z",
  version: 1,
};
const cycleRoutes = (decisions: Record<string, unknown>[] = []) => ({
  "GET /api/v1/compensation/cycles/cy1": () => jsonResponse(cycle()),
  "GET /api/v1/compensation/cycles/cy1/budget": () =>
    jsonResponse({ currency: "INR", eligible_monthly_total: "500000.00", budget_percent: "10.00", budget_monthly: "50000.00", proposed_increase_monthly: "5000.00", approved_increase_monthly: "0.00", over_budget: false }),
  "GET /api/v1/compensation/cycles/cy1/proposals": () => jsonResponse(page([proposal])),
  "GET /api/v1/compensation/cycles/cy1/eligible": () => jsonResponse(page([])),
  "POST /api/v1/compensation/proposals/p1/decision": (init?: RequestInit) => (decisions.push(body(init)), jsonResponse({ ...proposal, status: "approved" })),
});

describe("Compensation", () => {
  it("lets an approver approve someone else's proposal and requires a note to reject", async () => {
    auth.permissions = ["compensation:approve"];
    const decisions: Record<string, unknown>[] = [];
    routeFetch(fetchMock, cycleRoutes(decisions));
    renderWithProviders(<CompensationCyclePage />, { path: "/compensation/cycles/:id", url: "/compensation/cycles/cy1" });
    expect(await screen.findByText("Asha Rao")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reject" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(decisions).toEqual([{ approve: true, comment: null }]));
    // Managing actions are not offered to an approver.
    expect(screen.queryByRole("button", { name: "Apply approved revisions" })).not.toBeInTheDocument();
  });

  it("does not offer a decision on the user's own proposal", async () => {
    auth.permissions = ["compensation:approve", "compensation:manage"];
    auth.userId = "u-hr";
    routeFetch(fetchMock, cycleRoutes());
    renderWithProviders(<CompensationCyclePage />, { path: "/compensation/cycles/:id", url: "/compensation/cycles/cy1" });
    expect(await screen.findByText("Awaiting approval by another approver.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  });

  it("validates the new cycle form and shows the empty state", async () => {
    auth.permissions = ["compensation:manage"];
    routeFetch(fetchMock, { "GET /api/v1/compensation/cycles": () => jsonResponse(page([])) });
    renderWithProviders(<CompensationPage />);
    expect(await screen.findByText("No revision cycles yet")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/^Name/), "Annual");
    await userEvent.type(screen.getByLabelText(/Budget/), "150");
    expect(screen.getByText("Between 0 and 100")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create cycle" })).toBeDisabled();
  });
});

// --- Timesheets ---------------------------------------------------------------------------------

const week = mondayOf(new Date());
const sheet = (o: Partial<WeekSheet> = {}): WeekSheet => ({
  id: "s1",
  user_id: "u-me",
  user_name: "Me",
  employee_id: "e-me",
  week_start: week,
  week_end: addDays(week, 6),
  status: "draft",
  total_minutes: 120,
  billable_minutes: 60,
  per_day: Object.fromEntries([0, 1, 2, 3, 4, 5, 6].map((i) => [addDays(week, i), i === 0 ? 120 : 0])),
  entries: [{ id: "t1", task_id: "k1", task: "WEB-1 Build page", project_id: "p1", project: "Website", client_name: "Acme", work_date: week, minutes: 120, billable: true, note: null }],
  submitted_at: null,
  decided_by: null,
  decided_at: null,
  decision_comment: null,
  version: 1,
  editable: true,
  ...o,
});

describe("TimesheetsPage", () => {
  it("shows only the tabs the user's permissions allow and submits the week", async () => {
    auth.permissions = ["timesheets:submit"];
    const submitted: Record<string, unknown>[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/timesheets/week": () => jsonResponse(sheet()),
      "GET /api/v1/timesheets/tasks": () => jsonResponse([{ task_id: "k1", task: "WEB-1 Build page", project_id: "p1", project: "Website", billable_default: true }]),
      "POST /api/v1/timesheets/submit": (init) => (submitted.push(body(init)), jsonResponse(sheet({ status: "submitted", editable: false }))),
    });
    renderWithProviders(<TimesheetsPage />);
    expect(await screen.findByText("WEB-1 Build page")).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Approvals" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Billable hours" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Submit week" }));
    await waitFor(() => expect(submitted).toEqual([{ week_start: week, version: 1 }]));
  });

  it("validates hours before logging time", async () => {
    auth.permissions = ["timesheets:submit"];
    routeFetch(fetchMock, {
      "GET /api/v1/timesheets/week": () => jsonResponse(sheet({ entries: [], total_minutes: 0, billable_minutes: 0 })),
      "GET /api/v1/timesheets/tasks": () => jsonResponse([{ task_id: "k1", task: "WEB-1 Build page", project_id: "p1", project: "Website", billable_default: true }]),
    });
    renderWithProviders(<TimesheetsPage />);
    expect(await screen.findByText("No time logged this week")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/^Hours/), "30");
    expect(screen.getByText("Between 0.02 and 24 hours")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Log time" })).toBeDisabled();
  });

  it("reports billable hours from approved weeks and separates unapproved time", async () => {
    auth.permissions = ["timesheets:manage"];
    const report: BillableReport = {
      from: "2026-12-01",
      to: "2026-12-13",
      group_by: "project",
      priced: false,
      items: [{ key: "p1", label: "Website", hours: "2.00", minutes: 120, unrated_minutes: null, amounts: null }],
      approved_billable_minutes: 120,
      not_yet_billable_minutes: 90,
      totals: null,
      note: "Only billable time in approved timesheets is counted.",
    };
    routeFetch(fetchMock, {
      "GET /api/v1/timesheets": () => jsonResponse(page([])),
      "GET /api/v1/timesheets/billable": () => jsonResponse(report),
    });
    renderWithProviders(<TimesheetsPage />);
    expect(screen.queryByRole("tab", { name: "My week" })).not.toBeInTheDocument();
    await userEvent.click(await screen.findByRole("tab", { name: "Billable hours" }));
    expect(await screen.findByText("Website")).toBeInTheDocument();
    expect(screen.getByText("1.50")).toBeInTheDocument(); // 90 unapproved minutes
    expect(screen.getByText("Needs budget permission")).toBeInTheDocument();
  });
});

// --- Feedback and 1:1s --------------------------------------------------------------------------

describe("FeedbackPage", () => {
  it("states that feedback never decides pay or promotion and hides company scope from employees", async () => {
    auth.permissions = ["feedback:give"];
    routeFetch(fetchMock, {
      "GET /api/v1/feedback": () =>
        jsonResponse({ ...page([{ id: "f1", giver_user_id: null, giver: null, recipient_employee_id: "e-me", recipient: "Me", relationship: "peer", kind: "praise", visibility: "shared", body: "Great demo", request_id: null, created_at: "2026-12-10T00:00:00Z" }]), notice: "Not used to decide pay." }),
    });
    renderWithProviders(<FeedbackPage />);
    expect(await screen.findByText("Great demo")).toBeInTheDocument();
    expect(screen.getAllByText(/not used to decide pay/i).length).toBeGreaterThan(0);
    expect(screen.queryByRole("tab", { name: "Company" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove" })).not.toBeInTheDocument();
  });

  it("requires a recipient and at least 3 characters to give feedback", async () => {
    auth.permissions = ["feedback:give"];
    routeFetch(fetchMock, { "GET /api/v1/feedback": () => jsonResponse({ ...page([]), notice: "n" }) });
    renderWithProviders(<FeedbackPage />);
    await userEvent.click(await screen.findByRole("tab", { name: "Give feedback" }));
    await userEvent.type(document.getElementById("fb-body")!, "ok");
    expect(screen.getByText("At least 3 characters")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send feedback" })).toBeDisabled();
  });
});

describe("OneOnOnePage", () => {
  const base = {
    id: "m1",
    series_id: "m1",
    manager_employee_id: "e-mgr",
    manager: "Mona Manager",
    employee_id: "e-me",
    employee: "Me",
    scheduled_at: "2026-12-20T10:00:00Z",
    duration_minutes: 30,
    recurrence: "none",
    status: "scheduled",
    title: "Weekly sync",
    follow_up_date: null,
    completed_at: null,
    cancelled_at: null,
    version: 1,
  };

  it("shows the participant's private note area and saves it separately", async () => {
    const saved: Record<string, unknown>[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/one-on-ones/m1": () => jsonResponse({ ...base, my_role: "employee", agenda: [{ text: "Goals", done: false }], shared_notes: "", action_items: [], my_private_note: "mine only" }),
      "PUT /api/v1/one-on-ones/m1/private-note": (init) => (saved.push(body(init)), jsonResponse({ ...base, my_role: "employee", agenda: [], shared_notes: "", action_items: [], my_private_note: "updated" })),
    });
    renderWithProviders(<OneOnOnePage />, { path: "/one-on-ones/:id", url: "/one-on-ones/m1" });
    const note = await screen.findByLabelText("Private note");
    expect(note).toHaveValue("mine only");
    expect(screen.getByText("Only you can see this")).toBeInTheDocument();
    await userEvent.clear(note);
    await userEvent.type(note, "updated");
    await userEvent.click(screen.getByRole("button", { name: "Save private note" }));
    await waitFor(() => expect(saved).toEqual([{ body: "updated" }]));
  });

  it("shows HR only that the meeting exists, never its notes", async () => {
    routeFetch(fetchMock, { "GET /api/v1/one-on-ones/m1": () => jsonResponse({ ...base, my_role: null }) });
    renderWithProviders(<OneOnOnePage />, { path: "/one-on-ones/:id", url: "/one-on-ones/m1" });
    expect(await screen.findByText(/visible only to the two participants/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Private note")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Shared notes")).not.toBeInTheDocument();
  });
});

// --- Recruitment analytics ----------------------------------------------------------------------

const analytics: RecruitmentAnalytics = {
  from: "2025-12-13",
  to: "2026-12-13",
  scope: "company",
  note: "Computed from recorded applications.",
  applications: { total: 10, active: 4, hired: 2, rejected: 3, withdrawn: 1 },
  funnel: [
    { stage_id: "s1", key: "screen", label: "Screening", count: 8, conversion_pct: "80.0" },
    { stage_id: null, key: "hired", label: "Hired", count: 2, conversion_pct: "25.0" },
  ],
  sources: [{ source: "referral", applications: 4, hired: 2, hire_rate_pct: "50.0" }],
  time_to_hire: { count: 2, median_days: "21.5", average_days: "21.5" },
  time_to_fill: { count: 1, median_days: "30.0", average_days: "30.0" },
  hires_by_department: [{ department_id: "d1", department: "Engineering", hires: 2 }],
  offers: { sent: 3, accepted: 2, declined: 1, expired: 0, pending: 0, acceptance_rate_pct: "66.7" },
  interviews: { total: 6, completed: 5, cancelled: 0, no_show: 1, scheduled: 0, per_hire: "3.0" },
  requisitions: { open: 1, open_vacancies: 2, by_status: { open: 1 }, open_age: { count: 1, median_days: "12.0", average_days: "12.0" } },
  top_rejection_reasons: [{ reason: "Skills mismatch", count: 3 }],
};

describe("RecruitmentAnalyticsPage", () => {
  it("renders the API's real metrics and validates the range", async () => {
    routeFetch(fetchMock, { "GET /api/v1/recruitment/analytics": () => jsonResponse(analytics) });
    renderWithProviders(<RecruitmentAnalyticsPage />);
    expect(await screen.findByText("21.5 days")).toBeInTheDocument();
    expect(screen.getByText("66.7%")).toBeInTheDocument();
    expect(screen.getByText("Screening")).toBeInTheDocument();
    expect(screen.getByText("Skills mismatch")).toBeInTheDocument();
    const to = screen.getByLabelText("To");
    await userEvent.clear(to);
    await userEvent.type(to, "2020-01-01");
    expect(screen.getByText("End before start")).toBeInTheDocument();
  });

  it("shows a hiring manager's scope and the empty state", async () => {
    routeFetch(fetchMock, { "GET /api/v1/recruitment/analytics": () => jsonResponse({ ...analytics, scope: "my_requisitions", applications: { ...analytics.applications, total: 0 } }) });
    renderWithProviders(<RecruitmentAnalyticsPage />);
    expect(await screen.findByText("No applications in this range")).toBeInTheDocument();
    expect(screen.getByText(/Showing your requisitions only/)).toBeInTheDocument();
  });

  it("shows the server's permission error", async () => {
    routeFetch(fetchMock, { "GET /api/v1/recruitment/analytics": () => err(403, "forbidden", "You cannot view recruitment analytics") });
    renderWithProviders(<RecruitmentAnalyticsPage />);
    expect(await screen.findByText("You cannot view recruitment analytics")).toBeInTheDocument();
  });
});

// --- Grievances ---------------------------------------------------------------------------------

const categories = [
  { id: "g1", name: "Workplace conduct", description: null, sla_days: 15, sensitive: false, status: "active" },
  { id: "g2", name: "Harassment", description: null, sla_days: 7, sensitive: true, status: "active" },
];

describe("GrievancesPage", () => {
  it("shows an employee only their own cases and validates the form", async () => {
    auth.permissions = ["grievances:submit"];
    routeFetch(fetchMock, {
      "GET /api/v1/grievances/categories": () => jsonResponse(categories),
      "GET /api/v1/grievances/mine": () => jsonResponse(page([])),
    });
    renderWithProviders(<GrievancesPage />);
    expect(await screen.findByText("You have not raised any grievances")).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Case queue" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Submit grievance" }));
    expect(screen.getByText("Choose a category")).toBeInTheDocument();
    expect(screen.getByText("At least 20 characters")).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);
  });

  it("forces a sensitive category to be confidential", async () => {
    auth.permissions = ["grievances:submit"];
    const sent: Record<string, unknown>[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/grievances/categories": () => jsonResponse(categories),
      "GET /api/v1/grievances/mine": () => jsonResponse(page([])),
      "POST /api/v1/grievances/cases": (init) => (sent.push(body(init)), jsonResponse({ reference: "GRV-2026-00001" }, 201)),
    });
    renderWithProviders(<GrievancesPage />);
    await userEvent.selectOptions(await screen.findByLabelText(/^Category/), "g2");
    expect(screen.getByRole("checkbox", { name: /Confidential/ })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: /Confidential/ })).toBeDisabled();
    await userEvent.type(screen.getByLabelText(/^Subject/), "Inappropriate remarks");
    await userEvent.type(screen.getByLabelText(/What happened/), "Repeated remarks in the team meeting this week.");
    await userEvent.click(screen.getByRole("button", { name: "Submit grievance" }));
    await waitFor(() => expect(sent[0]).toMatchObject({ category_id: "g2", confidential: true, respondent_employee_id: null }));
  });
});

describe("GrievanceCasePage", () => {
  const detail = (o: Partial<GrievanceDetail> = {}): GrievanceDetail => ({
    id: "c1",
    reference: "GRV-2026-00001",
    category: "Workplace conduct",
    category_id: "g1",
    subject: "Inappropriate remarks",
    status: "acknowledged",
    priority: "normal",
    confidential: false,
    due_at: "2026-12-30T00:00:00Z",
    overdue: false,
    created_at: "2026-12-10T00:00:00Z",
    resolved_at: null,
    closed_at: null,
    description: "Details of what happened in the meeting.",
    resolution: null,
    respondent_employee_id: null,
    respondent: null,
    messages: [{ id: "m1", author: "Case handler", body: "We are looking into it.", internal: false, created_at: "2026-12-11T00:00:00Z" }],
    history: [{ action: "acknowledged", from_status: "submitted", to_status: "acknowledged", actor: "Case handler", note: null, internal: false, created_at: "2026-12-11T00:00:00Z" }],
    is_handler: false,
    is_complainant: true,
    version: 2,
    ...o,
  });

  it("shows the complainant no handler controls, names or internal options", async () => {
    routeFetch(fetchMock, { "GET /api/v1/grievances/cases/c1": () => jsonResponse(detail()) });
    renderWithProviders(<GrievanceCasePage />, { path: "/grievances/:id", url: "/grievances/c1" });
    expect(await screen.findByText("We are looking into it.")).toBeInTheDocument();
    expect(screen.queryByText("Handling")).not.toBeInTheDocument();
    expect(screen.queryByText(/Internal note/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Withdraw grievance" })).toBeInTheDocument();
  });

  it("requires a note to resolve and sends the case version", async () => {
    auth.permissions = ["grievances:manage"];
    const sent: Record<string, unknown>[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/grievances/cases/c1": () => jsonResponse(detail({ is_handler: true, is_complainant: false, complainant: "Ravi K" })),
      "GET /api/v1/grievances/handlers": () => jsonResponse([{ user_id: "u-h", name: "Hana Handler" }]),
      "POST /api/v1/grievances/cases/c1/transition": (init) => (sent.push(body(init)), jsonResponse(detail({ status: "resolved", is_handler: true, is_complainant: false }))),
    });
    renderWithProviders(<GrievanceCasePage />, { path: "/grievances/:id", url: "/grievances/c1" });
    expect(await screen.findByText("Ravi K")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Resolve" })).toBeDisabled();
    await userEvent.type(screen.getByLabelText(/Note to the complainant/), "Spoke to the team; addressed.");
    await userEvent.click(screen.getByRole("button", { name: "Resolve" }));
    await waitFor(() => expect(sent).toEqual([{ action: "resolve", note: "Spoke to the team; addressed.", version: 2 }]));
  });

  it("shows not found for a case the user may not see", async () => {
    routeFetch(fetchMock, { "GET /api/v1/grievances/cases/c1": () => err(404, "not_found", "Grievance not found") });
    renderWithProviders(<GrievanceCasePage />, { path: "/grievances/:id", url: "/grievances/c1" });
    expect(await screen.findByText("Grievance not found")).toBeInTheDocument();
  });
});
