import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { OperationsOverview } from "@/api/phase15";
import { AuditLogPage } from "@/features/admin/AuditLogPage";
import { IncidentBanner } from "@/features/operations/IncidentBanner";
import { AiOperationsPage, NotificationSettingsPage, OperationsDashboardPage } from "@/features/operations/OperationsPages";
import { PlatformFlagsPage, PlatformOperationsPage } from "@/features/platform-owner/OperationsPages";
import { FlowMap } from "@/features/growth/WorkflowPages";
import { page, routeFetch } from "@/test/routes";
import type { Definition, TriggerDef } from "@/types/growth";
import { jsonResponse, renderWithProviders } from "@/test/utils";

const auth = vi.hoisted(() => ({ permissions: [] as string[] }));
vi.mock("@/features/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "u1", tenant: { timezone: "Asia/Kolkata" }, permissions: auth.permissions },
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
});

const api = (o: Partial<OperationsOverview["api"]> = {}): OperationsOverview["api"] => ({
  requests: 1200,
  server_errors: 6,
  server_error_rate: 0.5,
  trend: [],
  slowest_routes: [{ method: "GET", route: "/api/v1/employees", requests: 40, avg_ms: 120.5, max_ms: 900, server_errors: 1 }],
  collected_since: "2026-12-01T00:00:00Z",
  window_start: "2026-11-12T00:00:00Z",
  ...o,
});

const overview: OperationsOverview = {
  generated_at: "2026-12-11T10:00:00Z",
  date_from: "2026-11-12",
  date_to: "2026-12-11",
  department_id: null,
  workflows: { runs: 42, by_status: { succeeded: 40, failed: 2 }, success_rate: 95.2, most_failing: [{ workflow_id: "w1", name: "Leave escalation", failed: 2 }] },
  approvals: { pending: 7, overdue: 3, oldest_pending_at: "2026-12-01T00:00:00Z", decided: 20, decided_on_time_rate: 85, escalated: 1 },
  integrations: { connections: 2, by_status: { ok: 1, suspended: 1 }, disabled: 1 },
  webhooks: { deliveries: 50, by_status: { succeeded: 45, failed: 5 }, success_rate: 90 },
  notifications: { in_app: 300, email: { sent: 95, failed: 5 }, email_failure_rate: 5, push: {} },
  background_jobs: { failed: { report_runs: 1, user_imports: 0, payroll_batches: 0, file_scans: 0, workflow_runs: 2 }, total_failed: 3 },
  api: api(),
  notes: ["Department filter applies to workflow runs and approvals; other sections are company-wide."],
};

describe("OperationsDashboardPage", () => {
  it("shows the API's figures and sends the department filter", async () => {
    const seen: string[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/operations/overview": (_i, url) => (seen.push(url?.search ?? ""), jsonResponse(overview)),
      "GET /api/v1/org/departments": () => jsonResponse([{ id: "d1", name: "Engineering" }]),
      "GET /api/v1/org/locations": () => jsonResponse([]),
    });
    renderWithProviders(<OperationsDashboardPage />);
    expect(await screen.findByText("Run success rate")).toBeInTheDocument();
    expect(screen.getByText("95.2%")).toBeInTheDocument();
    expect(screen.getByText("Leave escalation")).toBeInTheDocument();
    expect(screen.getByText("GET /api/v1/employees")).toBeInTheDocument();
    // No export without reports:export.
    expect(screen.queryByRole("button", { name: /Export CSV/ })).not.toBeInTheDocument();
    await userEvent.selectOptions(await screen.findByLabelText("Department"), "d1");
    await waitFor(() => expect(seen.some((s) => s.includes("department_id=d1"))).toBe(true));
  });

  it("shows an error with a retry when the overview fails", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/operations/overview": () => jsonResponse({ error: { code: "forbidden", message: "You cannot view the operations dashboard" } }, 403),
      "GET /api/v1/org/departments": () => jsonResponse([]),
      "GET /api/v1/org/locations": () => jsonResponse([]),
    });
    renderWithProviders(<OperationsDashboardPage />);
    expect(await screen.findByText("You cannot view the operations dashboard")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });
});

describe("AuditLogPage", () => {
  const settings = { retention_days: null, minimum_days: 365, maximum_days: 3650, last_purge: null, categories: ["payroll"] };

  it("filters by category and offers export and verification only with the right permissions", async () => {
    auth.permissions = ["audit:read"];
    const queries: string[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/audit-logs": (_i, url) => (queries.push(url?.search ?? ""), jsonResponse(page([]))),
      "GET /api/v1/audit/settings": () => jsonResponse(settings),
    });
    renderWithProviders(<AuditLogPage />);
    expect(await screen.findByText(/Everything is kept/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Export CSV/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Verify integrity" })).not.toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Category"), "payroll");
    await waitFor(() => expect(queries.some((q) => q.includes("category=payroll"))).toBe(true));
  });

  it("verifies the trail and shows problems found", async () => {
    auth.permissions = ["audit:read", "audit:manage", "audit:export"];
    routeFetch(fetchMock, {
      "GET /api/v1/audit-logs": () => jsonResponse(page([])),
      "GET /api/v1/audit/settings": () => jsonResponse(settings),
      "POST /api/v1/audit/verify": () =>
        jsonResponse({ verified_at: "x", intact: false, seals: 3, ranges_checked: 3, ranges_purged: 0, rows_purged: 0, unsealed_rows: 4, problems: [{ seq: 2, problem: "rows_changed" }], note: "n" }),
    });
    renderWithProviders(<AuditLogPage />);
    expect(await screen.findByRole("button", { name: /Export CSV/ })).toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: "Verify integrity" }));
    expect(await screen.findByText(/range 2: rows changed/)).toBeInTheDocument();
  });
});

describe("NotificationSettingsPage", () => {
  it("saves a category's channels and subject", async () => {
    let sent: unknown = null;
    const row = { category: "leave", email_enabled: true, push_enabled: true, email_subject: null, email_intro: null, default_subject: "Leave update in ConnectHiveCRM", updated_at: null };
    routeFetch(fetchMock, {
      "GET /api/v1/notifications/company-settings": () => jsonResponse([row]),
      "PUT /api/v1/notifications/company-settings": (init) => ((sent = JSON.parse(String(init?.body))), jsonResponse([{ ...row, email_enabled: false, updated_at: "2026-12-11T10:00:00Z" }])),
    });
    renderWithProviders(<NotificationSettingsPage />);
    const save = await screen.findByRole("button", { name: "Save" });
    expect(save).toBeDisabled();
    await userEvent.type(screen.getByLabelText("E-mail subject"), "{{company} leave");
    await userEvent.click(screen.getByLabelText("Send e-mails"));
    await userEvent.click(save);
    await waitFor(() =>
      expect(sent).toEqual({ items: [{ category: "leave", email_enabled: false, push_enabled: true, email_subject: "{company} leave", email_intro: null }] }),
    );
  });
});

describe("IncidentBanner", () => {
  it("shows the latest public update of an open incident", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/incidents/active": () =>
        jsonResponse([{ id: "i1", title: "Slow payroll runs", severity: "major", status: "identified", components: ["payroll"], public_message: "First", started_at: "x", resolved_at: null, updated_at: "x", updates: [{ status: "identified", message: "Cause found; fix rolling out.", at: "x" }] }]),
    });
    renderWithProviders(<IncidentBanner />);
    expect(await screen.findByText("Cause found; fix rolling out.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText("Slow payroll runs")).not.toBeInTheDocument();
  });

  it("renders nothing without incidents", async () => {
    routeFetch(fetchMock, { "GET /api/v1/incidents/active": () => jsonResponse([]) });
    const { container } = renderWithProviders(<IncidentBanner />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(container.textContent).toBe("");
  });
});

describe("AiOperationsPage", () => {
  it("sends concerns to a person instead of routing them", async () => {
    routeFetch(fetchMock, {
      "POST /api/v1/assistant/ops/classify": () =>
        jsonResponse({ status: "template", classification: { category: "grievance", urgency: "high", summary: "x" }, route: "/helpdesk", needs_human: true, guidance: "This looks like a concern that must be handled by a person.", notice: "Built from your data without AI (AI is not enabled)." }),
    });
    renderWithProviders(<AiOperationsPage />);
    await userEvent.type(screen.getByLabelText("Question or request"), "My manager harasses me");
    await userEvent.click(screen.getByRole("button", { name: "Suggest" }));
    expect(await screen.findByText(/must be handled by a person/)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Go there" })).not.toBeInTheDocument();
    expect(screen.getByText("Built without AI")).toBeInTheDocument();
    // The report assistant needs reports:build.
    expect(screen.queryByText("Describe a report")).not.toBeInTheDocument();
  });
});

describe("Platform console", () => {
  it("switches a flag only with a reason, through a confirmation", async () => {
    auth.permissions = ["platform:flags:manage"];
    let sent: unknown = null;
    const flag = { key: "email_delivery", description: "Notification e-mails.", enabled: true, reason: null, updated_by: null, updated_at: null };
    routeFetch(fetchMock, {
      "GET /api/v1/platform/flags": () => jsonResponse([flag]),
      "PUT /api/v1/platform/flags/email_delivery": (init) => ((sent = JSON.parse(String(init?.body))), jsonResponse([{ ...flag, enabled: false, reason: "Mail outage" }])),
    });
    renderWithProviders(<PlatformFlagsPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Switch off" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText(/Reason/), "Mail outage");
    await userEvent.click(within(dialog).getByRole("button", { name: "Switch off" }));
    await waitFor(() => expect(sent).toEqual({ enabled: false, reason: "Mail outage" }));
    expect(await screen.findByText("Off")).toBeInTheDocument();
  });

  it("lists company health and warns when the worker is stale", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/platform/operations": () =>
        jsonResponse({
          generated_at: "x",
          days: 7,
          worker: { last_periodic_pass: null, stale: true, jobs: [], recent_failures: [] },
          integrations: { connections_by_status: {}, pending_deliveries: 0 },
          totals: { failed_deliveries: 4, failed_emails: 0, failed_pushes: 0, failed_workflow_runs: 0 },
          api: api({ slowest_routes: [] }),
          tenants: [{ tenant_id: "t1", name: "Acme", slug: "acme", status: "active", health: "attention", active_users: 3, employees: 50, requests: 10, server_errors: 1, server_error_rate: 10, failed_deliveries: 4, failed_emails: 0, failed_pushes: 0, failed_workflow_runs: 0 }],
        }),
    });
    renderWithProviders(<PlatformOperationsPage />);
    expect(await screen.findByText(/has not completed a periodic pass/)).toBeInTheDocument();
    expect(screen.getByText("Needs attention")).toBeInTheDocument();
    expect(screen.getByText("Acme")).toBeInTheDocument();
  });
});

describe("FlowMap", () => {
  it("shows the trigger, branch targets and approvals in order", () => {
    const def: Definition = {
      conditions: [],
      steps: [
        { type: "branch", conditions: [{ field: "total_amount", op: "gt", value: 25000 }], match: "all", else_step: 2 },
        { type: "approval", approver: { kind: "manager" }, title: "Approve", timeout_days: 3, escalate_to: { kind: "role", role_id: 1 }, escalation_days: 2 },
        { type: "notify", recipient: { kind: "employee" }, title: "Done" },
      ],
    };
    renderWithProviders(<FlowMap trigger={{ label: "Expense submitted" } as TriggerDef} def={def} />);
    expect(screen.getByText("Expense submitted")).toBeInTheDocument();
    expect(screen.getByText("Conditions hold → step 2 · otherwise → step 3")).toBeInTheDocument();
    expect(screen.getByText(/Waits for a person's decision; escalates after 2 days → step 3/)).toBeInTheDocument();
  });
});
