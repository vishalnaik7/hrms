import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { OrgChangesPage } from "@/features/governance/OrgChangesPage";
import { PrivacyPage } from "@/features/governance/PrivacyPage";
import { WorkflowInsights } from "@/features/growth/WorkflowInsights";
import { apiError, jsonResponse, renderWithProviders } from "@/test/utils";

let perms: string[] = [];
vi.mock("@/features/auth/AuthProvider", () => ({ useAuth: () => ({ can: (...p: string[]) => p.some((x) => perms.includes(x)) }) }));

const fetchMock = vi.fn<typeof fetch>();
type Handler = (url: string, init?: RequestInit) => Response | undefined;
let handler: Handler = () => undefined;

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  fetchMock.mockImplementation(async (input, init) => handler(String(input), init) ?? jsonResponse([]));
});
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  handler = () => undefined;
});

const calls = (part: string, method = "GET") =>
  fetchMock.mock.calls.filter(([u, init]) => String(u).includes(part) && (init?.method ?? "GET") === method);
const body = (part: string, method = "POST") => JSON.parse(String(calls(part, method)[0]![1]!.body));
const page = <T,>(items: T[]) => ({ items, total: items.length, page: 1, page_size: 25, pages: 1 });

const departments = [{ id: "d1", name: "Finance", code: "FIN", status: "active" }, { id: "d2", name: "Sales", code: "SAL", status: "active" }];
const employees = page([{ id: "e1", full_name: "Asha Rao", employee_code: "E001" }]);

describe("OrgChangesPage", () => {
  const change = {
    id: "c1", batch_id: "b1", employee_id: "e1", employee_name: "Asha Rao", employee_code: "E001",
    changes: { department_id: "d2" }, previous: null, effective_date: "2099-01-01", reason: "Reorg", status: "scheduled",
    failure_reason: null, created_by_email: null, created_at: "2026-12-12T00:00:00Z", applied_at: null, cancelled_at: null,
  };

  beforeEach(() => {
    handler = (url, init) => {
      if (url.includes("/org/departments")) return jsonResponse(departments);
      if (url.includes("/org/locations")) return jsonResponse([]);
      if (url.includes("/employees?")) return jsonResponse(employees);
      if (url.includes("/org/cost-centers")) return jsonResponse([{ id: "cc1", code: "CC-FIN", name: "Finance costs", description: null, status: "active", departments: [{ id: "d1", name: "Finance", code: "FIN" }], created_at: "" }]);
      if (url.includes("/org/changes/c1/cancel")) return jsonResponse({ ...change, status: "cancelled" });
      if (url.includes("/org/changes") && init?.method === "POST") return jsonResponse({ batch_id: "b1", applied: 0, scheduled: 1, items: [change] });
      if (url.includes("/org/changes")) return jsonResponse(page([change]));
      return undefined;
    };
  });

  it("schedules a dated transfer with a reason and shows the history", async () => {
    renderWithProviders(<OrgChangesPage />);
    expect((await screen.findAllByText("Finance costs", { exact: false })).length).toBeGreaterThan(0);
    expect(await screen.findByText("Department: Sales")).toBeInTheDocument();
    const save = screen.getByRole("button", { name: "Save change" });
    expect(save).toBeDisabled();

    const first = screen.getByRole("group", { name: "Change 1" });
    await userEvent.type(within(first).getByRole("textbox", { name: /^Employee/ }), "As");
    const pickers = within(first).getAllByRole("combobox", { name: "Employee" });
    await within(first).findAllByRole("option", { name: "Asha Rao (E001)" });
    await userEvent.selectOptions(pickers[0]!, "e1");
    await userEvent.clear(within(first).getByLabelText(/Effective date/));
    await userEvent.type(within(first).getByLabelText(/Effective date/), "2099-01-01");
    await userEvent.selectOptions(within(first).getByLabelText(/New department/), "d2");
    await userEvent.type(screen.getByLabelText(/Reason \(recorded/), "Reorg");
    expect(save).toBeEnabled();
    await userEvent.click(save);
    await waitFor(() => expect(calls("/org/changes", "POST")).toHaveLength(1));
    expect(body("/org/changes")).toEqual({ reason: "Reorg", items: [{ employee_id: "e1", effective_date: "2099-01-01", department_id: "d2" }] });
  });

  it("shows every validation error the server returns and saves nothing", async () => {
    const base = handler;
    handler = (url, init) =>
      url.includes("/org/changes") && init?.method === "POST"
        ? apiError(422, "validation_error", "Invalid", [{ field: "items.0.manager_id", message: "would create a reporting loop" }])
        : base(url, init);
    renderWithProviders(<OrgChangesPage />);
    const first = await screen.findByRole("group", { name: "Change 1" });
    await userEvent.type(within(first).getByRole("textbox", { name: /^Employee/ }), "As");
    await within(first).findAllByRole("option", { name: "Asha Rao (E001)" });
    await userEvent.selectOptions(within(first).getAllByRole("combobox", { name: "Employee" })[0]!, "e1");
    await userEvent.selectOptions(within(first).getByLabelText(/New department/), "d2");
    await userEvent.type(screen.getByLabelText(/Reason \(recorded/), "Reorg");
    await userEvent.click(screen.getByRole("button", { name: "Save change" }));
    expect(await screen.findByText("items.0.manager_id: would create a reporting loop")).toBeInTheDocument();
  });

  it("cancels a scheduled change after confirmation", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    renderWithProviders(<OrgChangesPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(calls("/org/changes/c1/cancel", "POST")).toHaveLength(1));
  });
});

describe("PrivacyPage", () => {
  const request = {
    id: "r1", reference: "PRQ-000001", request_type: "erasure", status: "received", employee_id: "e1", employee_name: "Asha Rao",
    requester_name: null, received_on: "2026-12-01", due_on: "2026-12-31", overdue: false, description: null, resolution: null,
    assigned_to: null, legal_hold: true, created_at: "", closed_at: null,
  };
  beforeEach(() => {
    handler = (url, init) => {
      if (url.includes("/employees?")) return jsonResponse(employees);
      if (url.includes("/privacy/classification")) return jsonResponse([{ area: "Payroll", field: "Bank account", classification: "restricted", access: "Payroll admins", notes: null }]);
      if (url.includes("/privacy/legal-holds") && init?.method === "POST") return jsonResponse({});
      if (url.includes("/privacy/legal-holds")) return jsonResponse([{ id: "h1", employee_id: "e1", employee_name: "Asha Rao", matter: "Case 9", reason: "Litigation", placed_at: "2026-12-01T00:00:00Z", placed_by_email: null, released_at: null, release_reason: null }]);
      if (url.includes("/privacy/requests/r1")) return apiError(409, "legal_hold", "Erasure cannot be completed while a legal hold is active");
      if (url.includes("/privacy/requests") && init?.method === "POST") return jsonResponse({ ...request, id: "r2", reference: "PRQ-000002" });
      if (url.includes("/privacy/requests")) return jsonResponse(page([request]));
      if (url.includes("/access-history")) return jsonResponse(page([{ at: "2026-12-02T00:00:00Z", action: "employee.sensitive_revealed", resource_type: "employee", actor_email: "hr@acme.example.com", request_id: null }]));
      return undefined;
    };
  });

  it("shows requests, holds and classification to a privacy manager", async () => {
    perms = ["privacy:manage", "audit:read"];
    renderWithProviders(<PrivacyPage />);
    expect(await screen.findByText("PRQ-000001")).toBeInTheDocument();
    expect(screen.getAllByText("Legal hold").length).toBeGreaterThan(0);
    expect(await screen.findByText("Bank account")).toBeInTheDocument();
    expect(screen.getByText("restricted")).toBeInTheDocument();
    expect(await screen.findByText("Case 9", { exact: false })).toBeInTheDocument();
  });

  it("requires an outcome before closing a request", async () => {
    perms = ["privacy:manage"];
    renderWithProviders(<PrivacyPage />);
    await screen.findByText("PRQ-000001");
    const complete = screen.getByRole("button", { name: "Complete" });
    expect(complete).toBeDisabled();
    await userEvent.type(screen.getByLabelText(/Outcome/), "Data erased");
    expect(complete).toBeEnabled();
    await userEvent.click(complete);
    await waitFor(() => expect(calls("/privacy/requests/r1", "PATCH")).toHaveLength(1));
    expect(body("/privacy/requests/r1", "PATCH")).toEqual({ status: "completed", resolution: "Data erased" });
  });

  it("needs a reason to release a legal hold", async () => {
    perms = ["privacy:manage"];
    renderWithProviders(<PrivacyPage />);
    const release = await screen.findByRole("button", { name: "Release" });
    expect(release).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Release reason"), "Case closed");
    await userEvent.click(release);
    await waitFor(() => expect(calls("/privacy/legal-holds/h1/release", "POST")).toHaveLength(1));
    expect(body("/privacy/legal-holds/h1/release")).toEqual({ reason: "Case closed" });
  });

  it("shows an auditor only the access history and classification", async () => {
    perms = ["audit:read"];
    renderWithProviders(<PrivacyPage />);
    expect(await screen.findByText("Bank account")).toBeInTheDocument();
    expect(screen.queryByText("Record a privacy request")).not.toBeInTheDocument();
    expect(screen.queryByText("Legal holds")).not.toBeInTheDocument();
    await userEvent.type(screen.getByRole("textbox", { name: /^Employee/ }), "As");
    await screen.findAllByRole("option", { name: "Asha Rao (E001)" });
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Employee" }), "e1");
    expect(await screen.findByText("employee · sensitive revealed")).toBeInTheDocument();
    expect(calls("/privacy/requests")).toHaveLength(0);
  });
});

describe("WorkflowInsights", () => {
  beforeEach(() => {
    handler = (url) => {
      if (url.includes("/workflows/insights")) return jsonResponse({
        days: 30, generated_at: "", definition: "Runs started in the period.",
        totals: { runs: 10, succeeded: 8, failed: 2, in_progress: 0 },
        workflows: [{ workflow_id: "w1", name: "Joiner welcome", status: "active", runs: 10, succeeded: 8, failed: 2, in_progress: 0, success_rate_pct: 80, retried_runs: 1, duration_p50_s: 4, duration_p95_s: 300, failing_steps: [{ step: 2, type: "send_email", failures: 2 }], error_groups: [{ pattern: "SMTP timeout after <n>s", count: 2 }] }],
      });
      if (url.includes("/workflows/bottlenecks")) return jsonResponse({ days: 30, definition: "Approval steps.", steps: [{ workflow_id: "w1", workflow: "Joiner welcome", step: 3, title: "Manager approval", decided: 4, avg_hours: 30.5, p95_hours: 70, pending: 2, overdue: 1, escalated_or_expired: 0 }] });
      if (url.includes("/workflows/w1/versions")) return jsonResponse([
        { id: "v2", version: 2, trigger: "employee.created", steps: 3, conditions: 0, published_at: "", published_by_email: null, current: true, runs: 6 },
        { id: "v1", version: 1, trigger: "employee.created", steps: 2, conditions: 0, published_at: "", published_by_email: null, current: false, runs: 4 },
      ]);
      if (url.includes("/workflows/w1/compare")) return jsonResponse({ from_version: 1, to_version: 2, identical: false, trigger: null, conditions: null, steps: [{ step: 3, change: "added", type: "approval", fields: [] }] });
      return undefined;
    };
  });

  it("shows measured performance, bottlenecks and a version comparison", async () => {
    renderWithProviders(<WorkflowInsights />);
    expect(await screen.findByText("80%")).toBeInTheDocument();
    expect(screen.getByText("4s / 5 min")).toBeInTheDocument();
    expect(screen.getByText(/SMTP timeout after <n>s \(2\)/)).toBeInTheDocument();
    expect(await screen.findByText("30.5 h / 70 h")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Joiner welcome" }));
    expect(await screen.findByText("added")).toBeInTheDocument();
    expect(calls("/workflows/w1/compare")[0]![0]).toContain("from=1");
    // Read-only: nothing is ever written from this view.
    expect(fetchMock.mock.calls.every(([, init]) => (init?.method ?? "GET") === "GET")).toBe(true);
  });
});
