import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Toaster } from "@/components/feedback";
import { HeadcountPage, ScenarioPage } from "@/features/growth/HeadcountPages";
import { PreboardingPortalPage } from "@/features/growth/PortalPage";
import { PreboardingDetailPage } from "@/features/growth/PreboardingPages";
import { ReportBuilderPage, ResultView } from "@/features/growth/ReportBuilderPage";
import { WorkflowApprovalsPage, WorkflowEditorPage } from "@/features/growth/WorkflowPages";
import { page, routeFetch } from "@/test/routes";
import { jsonResponse, renderWithProviders } from "@/test/utils";
import type {
  HeadcountSummary,
  PreboardingDetail,
  RbSource,
  ScenarioDetail,
  WorkflowCatalog,
  WorkflowDetail,
} from "@/types/growth";

const auth = vi.hoisted(() => ({ permissions: [] as string[] }));
vi.mock("@/features/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "u-me", scope: "tenant", employee: { id: "e-me" }, tenant: { timezone: "Asia/Kolkata" }, permissions: auth.permissions },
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

const org = { "GET /api/v1/org/departments": () => jsonResponse([{ id: "d-eng", name: "Engineering" }]), "GET /api/v1/org/locations": () => jsonResponse([]) };
const body = (init?: RequestInit) => JSON.parse(String(init?.body ?? "{}"));

// --- Workflows ------------------------------------------------------------------------------

const catalog: WorkflowCatalog = {
  triggers: [
    {
      key: "employee.created",
      label: "Employee created",
      description: "A new employee record was created.",
      feature: null,
      fields: [{ name: "department_id", label: "Department", type: "ref", ref: "department", values: [], operators: ["eq", "ne", "in", "present", "absent"] }],
    },
  ],
  operators: { eq: "equals", ne: "does not equal", in: "is one of", present: "is present", absent: "is absent" },
  actions: [
    { type: "notify", label: "Send a notification", description: "In-app notification." },
    { type: "audit", label: "Record an audit entry", description: "Writes a note." },
  ],
  limits: { max_conditions: 10, max_steps: 20, max_depth: 3 },
};
const workflow = (over: Partial<WorkflowDetail> = {}): WorkflowDetail => ({
  id: "w1",
  name: "Welcome",
  description: null,
  trigger: "employee.created",
  trigger_label: "Employee created",
  status: "draft",
  draft: { conditions: [], steps: [] },
  draft_changed: true,
  current_version: null,
  last_validated_at: null,
  created_at: "2026-10-28T08:00:00Z",
  updated_at: "2026-10-28T08:00:00Z",
  runs_last_30_days: 0,
  failed_last_30_days: 0,
  versions: [],
  ...over,
});

describe("WorkflowEditorPage", () => {
  it("builds steps from the catalog, saves the draft, validates and publishes after confirmation", async () => {
    const user = userEvent.setup();
    let saved: unknown = null;
    let published = false;
    routeFetch(fetchMock, {
      ...org,
      "GET /api/v1/workflows/catalog": () => jsonResponse(catalog),
      "GET /api/v1/workflows/w1": () => jsonResponse(workflow()),
      "PATCH /api/v1/workflows/w1": (init) => ((saved = body(init)), jsonResponse(workflow({ draft: body(init).definition, updated_at: "2026-10-28T09:00:00Z" }))),
      "POST /api/v1/workflows/w1/validate": () =>
        jsonResponse({ valid: false, issues: [{ path: "steps.0.title", message: "String should have at least 3 characters", severity: "error" }], preview: ["When: Employee created"] }),
      "POST /api/v1/workflows/w1/publish": () => ((published = true), jsonResponse(workflow({ status: "active", current_version: 1, draft_changed: false }))),
    });
    renderWithProviders(<><WorkflowEditorPage /><Toaster /></>, { path: "/workflows/:id", url: "/workflows/w1" });
    await user.selectOptions(await screen.findByLabelText("Add a step"), "audit");
    await user.click(screen.getByRole("button", { name: "Add" }));
    await user.type(screen.getByLabelText("Note"), "Joined");
    await user.click(screen.getByRole("button", { name: /Save draft/ }));
    await waitFor(() => expect(saved).toEqual({ name: "Welcome", description: null, definition: { conditions: [], steps: [{ type: "audit", note: "Joined" }] } }));
    await user.click(await screen.findByRole("button", { name: /Validate saved draft/ }));
    expect(await screen.findByText(/String should have at least 3 characters/)).toBeInTheDocument();
    expect(screen.getByText("Fix the errors before publishing.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /^Publish$/ }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/runs already started keep the version/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Publish" }));
    await waitFor(() => expect(published).toBe(true));
  });
});

describe("WorkflowApprovalsPage", () => {
  it("requires a reason to reject and approves in one click", async () => {
    const user = userEvent.setup();
    const decisions: unknown[] = [];
    const approval = {
      id: "a1", execution_id: "x1", workflow_name: "Laptop", title: "Approve laptop for Esha", instructions: null, employee: "Esha",
      status: "pending", due_at: null, created_at: "2026-10-28T08:00:00Z", decided_by: null, decided_at: null, comment: null, can_decide: true,
    };
    routeFetch(fetchMock, {
      "GET /api/v1/workflow-approvals": () => jsonResponse([approval]),
      "POST /api/v1/workflow-approvals/a1/decision": (init) => (decisions.push(body(init)), jsonResponse({ ...approval, status: "approved" })),
    });
    renderWithProviders(<><WorkflowApprovalsPage /><Toaster /></>);
    await user.click(await screen.findByRole("button", { name: "Reject" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("button", { name: "Reject" })).toBeDisabled();
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await user.click(screen.getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(decisions).toEqual([{ approve: true, comment: null }]));
  });
});

// --- Report builder -------------------------------------------------------------------------

const sources: RbSource[] = [
  {
    key: "employees",
    label: "Employees",
    description: "Current employee records.",
    date_field: "date_of_joining",
    max_days: null,
    available: true,
    reason: null,
    fields: [
      { id: "employee_code", label: "Employee code", type: "string", ref: null, values: [], operators: ["eq"], aggregations: ["count"], groupable: true, sensitivity: "standard", available: true },
      { id: "department", label: "Department", type: "ref", ref: "department", values: [], operators: ["eq"], aggregations: ["count"], groupable: true, sensitivity: "standard", available: true },
      { id: "annual_ctc", label: "Annual CTC", type: "number", ref: null, values: [], operators: ["gt"], aggregations: ["sum"], groupable: false, sensitivity: "compensation", available: false },
    ],
  },
  { key: "expenses", label: "Expense claims", description: "", date_field: null, max_days: null, available: false, reason: "no_permission", fields: [] },
];

describe("ReportBuilderPage", () => {
  it("offers only permitted fields and sends catalog identifiers for preview", async () => {
    const user = userEvent.setup();
    auth.permissions = ["reports:read", "reports:build"];
    let sent: unknown = null;
    routeFetch(fetchMock, {
      ...org,
      "GET /api/v1/report-builder/sources": () => jsonResponse(sources),
      "GET /api/v1/report-builder/reports": () => jsonResponse([]),
      "GET /api/v1/report-builder/exports": () => jsonResponse(page([])),
      "POST /api/v1/report-builder/preview": (init) => (
        (sent = body(init)),
        jsonResponse({ columns: [{ key: "employee_code", label: "Employee code", type: "string" }], rows: [["E001"]], truncated: false, chart: "table", range_start: null, range_end: null })
      ),
    });
    renderWithProviders(<ReportBuilderPage />);
    const select = await screen.findByLabelText("Data");
    expect(within(select).getByRole("option", { name: "Expense claims (no access)" })).toBeDisabled();
    await user.selectOptions(select, "employees");
    expect(screen.getByRole("checkbox", { name: /Annual CTC/ })).toBeDisabled();
    expect(screen.getByText("(restricted)")).toBeInTheDocument();
    await user.click(screen.getByRole("checkbox", { name: /Employee code/ }));
    await user.click(screen.getByRole("button", { name: "Preview" }));
    expect(await screen.findByText("E001")).toBeInTheDocument();
    expect(sent).toEqual({ source: "employees", fields: ["employee_code"], filters: [], group_by: [], aggregations: [], sort: [], date_range: null, chart: "table" });
    // Exporting needs reports:export; nothing is saved yet either.
    expect(screen.queryByRole("button", { name: /Export CSV/ })).not.toBeInTheDocument();
  });

  it("shows a KPI as a single number and folds pie slices beyond five into Other", async () => {
    const user = userEvent.setup();
    const kpi = renderWithProviders(<ResultView result={{ columns: [{ key: "agg:0", label: "Count", type: "number" }], rows: [[42]], truncated: false, chart: "kpi", range_start: null, range_end: null }} />);
    expect(await screen.findByText("42")).toBeInTheDocument();
    kpi.unmount();
    const rows = ["A", "B", "C", "D", "E", "F", "G"].map((l, i) => [l, 10 - i]);
    renderWithProviders(
      <ResultView result={{ columns: [{ key: "group:0", label: "Department", type: "string" }, { key: "agg:0", label: "Count", type: "number" }], rows, truncated: false, chart: "pie", range_start: null, range_end: null }} />,
    );
    expect(await screen.findByText("Other")).toBeInTheDocument();
    expect(screen.queryByText("G")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Table" }));
    expect(screen.getByRole("cell", { name: "G" })).toBeInTheDocument();
  });
});

// --- Headcount ------------------------------------------------------------------------------

const summary: HeadcountSummary = {
  scenario_id: "s1",
  scenario_name: "Engineering growth",
  as_of: "2026-10-28",
  totals: { key: "total", label: "Total", approved_headcount: 12, active_employees: 9, planned_positions: 3, filled_positions: 1, open_positions: 2, remaining_capacity: 3 },
  by_department: [{ key: "d-eng", label: "Engineering", approved_headcount: null, active_employees: 9, planned_positions: 3, filled_positions: 1, open_positions: 2, remaining_capacity: null }],
  by_location: [],
  months: [{ month: "2026-10-01", actual: 9, forecast: 12, planned_hires: 3, expected_departures: 0 }],
  definitions: { forecast: "Baseline + planned hires − expected departures. Not a prediction about any person.", actual: "Active employees at month end." },
};

describe("HeadcountPage", () => {
  it("shows defined metrics and explains the forecast", async () => {
    auth.permissions = ["headcount:read"];
    routeFetch(fetchMock, { "GET /api/v1/headcount/summary": () => jsonResponse(summary), "GET /api/v1/headcount/scenarios": () => jsonResponse([]) });
    renderWithProviders(<HeadcountPage />);
    expect(await screen.findByText("Approved headcount")).toBeInTheDocument();
    expect(screen.getByText("12")).toBeInTheDocument();
    expect(screen.getByText("Remaining capacity")).toBeInTheDocument();
    expect(screen.getAllByText(/Not a prediction about any person/).length).toBeGreaterThan(0);
  });
});

const scenario = (over: Partial<ScenarioDetail> = {}): ScenarioDetail => ({
  id: "s1",
  name: "Engineering growth",
  description: null,
  assumptions: "Two squads",
  period_start: "2026-01-01",
  period_end: "2026-12-31",
  department_ids: [],
  location_ids: [],
  status: "submitted",
  version: 1,
  baseline_headcount: null,
  created_by: "Me",
  submitted_by: "Me",
  submitted_at: "2026-10-28T08:00:00Z",
  decided_by: null,
  decided_at: null,
  decision_comment: null,
  planned_total: 3,
  budget_total: null,
  budget_visible: false,
  can_decide: false,
  created_at: "2026-10-28T08:00:00Z",
  updated_at: "2026-10-28T08:00:00Z",
  positions: [
    {
      id: "p1", title: "Backend engineer", department_id: null, department: "Engineering", location_id: null, location: null, designation_id: null,
      employment_type: "full_time", planned_count: 3, filled_count: 0, target_start_date: "2026-03-01", budget_amount: null, budget_currency: null,
      status: "planned", notes: null, manager_employee_id: null, fills: [],
    },
  ],
  departures: [],
  history: [{ version: 1, event: "submitted", actor: "Me", comment: null, created_at: "2026-10-28T08:00:00Z" }],
  ...over,
});

describe("ScenarioPage", () => {
  it("does not offer approval to the submitter and hides budgets without permission", async () => {
    auth.permissions = ["headcount:read", "headcount:manage", "headcount:approve"];
    routeFetch(fetchMock, { ...org, "GET /api/v1/headcount/scenarios/s1": () => jsonResponse(scenario()) });
    renderWithProviders(<ScenarioPage />, { path: "/headcount/scenarios/:id", url: "/headcount/scenarios/s1" });
    expect(await screen.findByText(/someone else must approve it/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(screen.queryByText("Budget each")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Add position/ })).not.toBeInTheDocument(); // frozen while submitted
  });
});

// --- Pre-boarding ---------------------------------------------------------------------------

const record = (over: Partial<PreboardingDetail> = {}): PreboardingDetail => ({
  id: "r1",
  first_name: "Priya",
  last_name: "Prejoin",
  personal_email: "priya@example.net",
  phone: null,
  department_id: null,
  department: "Engineering",
  location_id: null,
  location: null,
  designation_id: null,
  designation: null,
  employment_type: "full_time",
  planned_joining_date: "2099-11-20",
  hr_owner_user_id: "u-me",
  hr_owner: "Harini HR",
  manager_employee_id: null,
  manager: null,
  position_id: null,
  status: "in_progress",
  employee_id: null,
  joined_at: null,
  version: 1,
  tasks_total: 1,
  tasks_done: 0,
  tasks_overdue: 0,
  exceptions: 0,
  created_at: "2026-10-28T08:00:00Z",
  joining_instructions: "Report at 9:30",
  internal_notes: "Confidential",
  tasks: [
    {
      id: "t1", title: "Upload ID proof", description: null, owner: "candidate", kind: "document", assignee_user_id: null, assignee: null,
      document_category_id: "c1", document_category: "Identity", due_date: "2099-11-10", overdue: false, status: "pending", response_text: null,
      has_file: false, exception_note: null, completed_at: null, completed_by_candidate: false,
    },
  ],
  invitations: [],
  possible_duplicates: [],
  template_version_id: null,
  ...over,
});

describe("PreboardingDetailPage", () => {
  it("requires confirming open tasks before the explicit joining transition", async () => {
    const user = userEvent.setup();
    auth.permissions = ["preboarding:read", "preboarding:manage", "employees:create"];
    let joined: unknown = null;
    routeFetch(fetchMock, {
      "GET /api/v1/preboarding/r1": () => jsonResponse(record()),
      "POST /api/v1/preboarding/r1/join": (init) => (
        (joined = body(init)),
        jsonResponse({ record: record({ status: "joined", employee_id: "e9" }), employee_id: "e9", documents_moved: 0, onboarding_id: "o1", onboarding_error: null })
      ),
    });
    renderWithProviders(<><PreboardingDetailPage /><Toaster /></>, { path: "/preboarding/:id", url: "/preboarding/r1" });
    expect(await screen.findByText("Confidential")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Complete joining/ }));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText(/Employee code/), "NEW01");
    await user.type(within(dialog).getByLabelText(/Work e-mail/), "priya@acme.example");
    const submit = within(dialog).getByRole("button", { name: "Complete joining" });
    expect(submit).toBeDisabled();
    await user.click(within(dialog).getByRole("checkbox", { name: /still open/ }));
    await user.click(submit);
    await waitFor(() => expect(joined).toMatchObject({ mode: "create", employee_code: "NEW01", work_email: "priya@acme.example", confirm_open_tasks: true, start_onboarding: true }));
  });
});

describe("PreboardingPortalPage", () => {
  it("exchanges the link token, removes it from the address bar and shows only the joiner's steps", async () => {
    window.history.replaceState(null, "", "/preboarding/portal#token=raw-link-token-1234567890");
    const seen: string[] = [];
    routeFetch(fetchMock, {
      "POST /api/v1/preboarding-portal/session": (init) => (seen.push(body(init).token), jsonResponse({ access_token: "portal-session", expires_in: 3600 })),
      "GET /api/v1/preboarding-portal/me": (init) => {
        seen.push(String((init?.headers as Record<string, string>).Authorization));
        return jsonResponse({
          first_name: "Priya", company: "Acme", planned_joining_date: "2099-11-20", department: "Engineering", location: null, designation: null,
          joining_instructions: "Report at 9:30", hr_contact: "Harini HR", status: "in_progress",
          tasks: [{ id: "t1", title: "Upload ID proof", description: null, kind: "document", document_category: "Identity", due_date: null, status: "pending", response_text: null, has_file: false }],
        });
      },
    });
    renderWithProviders(<PreboardingPortalPage />, { path: "/preboarding/portal" });
    expect(await screen.findByText("Welcome, Priya")).toBeInTheDocument();
    expect(window.location.hash).toBe("");
    expect(seen).toEqual(["raw-link-token-1234567890", "Bearer portal-session"]);
    expect(screen.getByText("Upload ID proof")).toBeInTheDocument();
    sessionStorage.clear();
  });

  it("explains an invalid link", async () => {
    window.history.replaceState(null, "", "/preboarding/portal#token=bad-token-000000000000");
    routeFetch(fetchMock, {
      "POST /api/v1/preboarding-portal/session": () =>
        jsonResponse({ error: { code: "authentication_failed", message: "This link is invalid or has expired. Ask HR for a new one." } }, 401),
    });
    renderWithProviders(<PreboardingPortalPage />, { path: "/preboarding/portal" });
    expect(await screen.findByText(/invalid or has expired/)).toBeInTheDocument();
  });
});
