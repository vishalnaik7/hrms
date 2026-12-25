import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { actionPlanBody } from "@/api/phase14";
import { DelegationCard, EngagementPage } from "@/features/learning/LearningPages";
import { PerformancePage } from "@/features/performance/PerformancePages";
import { routeFetch } from "@/test/routes";
import { jsonResponse, renderWithProviders } from "@/test/utils";

// Phase 1 (production readiness) frontend fixes.

const auth = vi.hoisted(() => ({ permissions: [] as string[] }));
vi.mock("@/features/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "u1", employee: { id: "e1" }, permissions: auth.permissions },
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

const failure = () => jsonResponse({ error: { code: "internal_error", message: "Service unavailable" } }, 503);

const plan = {
  id: "p1",
  survey_id: null,
  department_id: null,
  title: "Workload",
  finding: "Engagement fell to 50 in the last survey.",
  actions: [{ title: "Review capacity", owner_user_id: null, due_date: null, done: false }],
  status: "open" as const,
  owner_user_id: null,
  created_at: "2026-11-01T10:00:00Z",
  updated_at: "2026-11-01T10:00:00Z",
};

describe("engagement action plans", () => {
  it("sends only the fields the API accepts (a fetched plan has id and timestamps)", () => {
    const body = actionPlanBody(plan);
    expect(Object.keys(body).sort()).toEqual(["actions", "department_id", "finding", "owner_user_id", "status", "survey_id", "title"]);
  });

  it("ticks an action without sending the plan's id or timestamps", async () => {
    let sent: Record<string, unknown> | null = null;
    routeFetch(fetchMock, {
      "GET /api/v1/engagement/trend": () => jsonResponse({ points: [], latest_score: null, change: null, low_threshold: 60, definition: "" }),
      "GET /api/v1/engagement/action-plans": () => jsonResponse([plan]),
      "PUT /api/v1/engagement/action-plans/p1": (init) => ((sent = JSON.parse(String(init?.body))), jsonResponse({ ...plan, actions: [{ ...plan.actions[0], done: true }] })),
    });
    renderWithProviders(<EngagementPage />);
    await userEvent.click(await screen.findByRole("checkbox", { name: /Review capacity/ }));
    await waitFor(() => expect(sent).not.toBeNull());
    expect(sent).not.toHaveProperty("id");
    expect(sent).not.toHaveProperty("created_at");
    expect((sent as unknown as { actions: { done: boolean }[] }).actions[0].done).toBe(true);
  });

  it("shows an error, not 'no action plans', when the API fails", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/engagement/trend": () => jsonResponse({ points: [], latest_score: null, change: null, low_threshold: 60, definition: "" }),
      "GET /api/v1/engagement/action-plans": failure,
    });
    renderWithProviders(<EngagementPage />);
    expect(await screen.findByText("Could not load this data")).toBeInTheDocument();
    expect(screen.queryByText("No action plans yet.")).not.toBeInTheDocument();
  });

  it("shows department scores with the privacy note", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/engagement/trend": () =>
        jsonResponse({ points: [{ survey_id: "s1", title: "Q4 pulse", kind: "pulse", date: "2026-11-01", responses: 12, min_group_size: 5, score: 70, hidden: false, low: false }], latest_score: 70, change: null, low_threshold: 60, definition: "" }),
      "GET /api/v1/engagement/action-plans": () => jsonResponse([]),
      "GET /api/v1/engagement/surveys/s1/departments": () =>
        jsonResponse({ survey_id: "s1", title: "Q4 pulse", min_group_size: 5, anonymous_responses: 0, named_responses: 12, departments: [{ department_id: "d1", department: "Engineering", responses: 7, score: 82.5, low: false }], hidden_departments: 1, note: "Named responses only." }),
    });
    renderWithProviders(<EngagementPage />);
    expect(await screen.findByText("Engineering")).toBeInTheDocument();
    expect(screen.getByText("82.5")).toBeInTheDocument();
    expect(screen.getByText(/1 department\(s\) hidden to protect privacy/)).toBeInTheDocument();
  });
});

describe("performance page error states", () => {
  it("feedback requests show an error instead of an empty inbox when the API fails", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/goals": () => jsonResponse([]),
      "GET /api/v1/performance/feedback": failure,
    });
    renderWithProviders(<PerformancePage />);
    await userEvent.click(await screen.findByRole("tab", { name: "Feedback requests" }));
    expect(await screen.findByText("Could not load this data")).toBeInTheDocument();
    expect(screen.queryByText("No feedback requests")).not.toBeInTheDocument();
  });

  it("a manager assigns a goal to a team member", async () => {
    auth.permissions = ["employees:read:team"];
    let sent: Record<string, unknown> | null = null;
    routeFetch(fetchMock, {
      "GET /api/v1/goals": () => jsonResponse([]),
      "GET /api/v1/employees": () => jsonResponse({ items: [{ id: "e9", full_name: "Ravi Report" }], total: 1, page: 1, page_size: 10, pages: 1 }),
      "POST /api/v1/goals": (init) => ((sent = JSON.parse(String(init?.body))), jsonResponse({}, 201)),
    });
    renderWithProviders(<PerformancePage />);
    await userEvent.click(await screen.findByRole("tab", { name: "Team goals" }));
    await userEvent.click(await screen.findByRole("button", { name: "Assign a goal" }));
    await userEvent.type(screen.getByLabelText(/Team member/), "ra");
    await userEvent.click(await screen.findByRole("button", { name: "Ravi Report" }));
    await userEvent.type(screen.getByLabelText("Objective"), "Reduce incident count");
    await userEvent.click(screen.getByRole("button", { name: "Assign" }));
    await waitFor(() => expect(sent).toMatchObject({ employee_id: "e9", title: "Reduce incident count" }));
  });
});

describe("delegation", () => {
  it("lets any user pick a delegate by name (no users:read needed)", async () => {
    let created: Record<string, unknown> | null = null;
    routeFetch(fetchMock, {
      "GET /api/v1/workflow-approvals/delegations": () => jsonResponse([]),
      "GET /api/v1/workflow-approvals/delegations/candidates": () => jsonResponse([{ user_id: "u7", name: "Maya Manager" }]),
      "POST /api/v1/workflow-approvals/delegations": (init) => ((created = JSON.parse(String(init?.body))), jsonResponse({}, 201)),
    });
    renderWithProviders(<DelegationCard />);
    expect(screen.queryByText(/Ask an administrator/)).not.toBeInTheDocument();
    await userEvent.type(await screen.findByLabelText(/Delegate \(type/), "ma");
    await userEvent.click(await screen.findByRole("button", { name: "Maya Manager" }));
    await userEvent.type(screen.getByLabelText("From"), "2026-12-10");
    await userEvent.type(screen.getByLabelText("To"), "2026-12-20");
    await userEvent.click(screen.getByRole("button", { name: "Delegate" }));
    await waitFor(() => expect(created).toEqual({ delegate_user_id: "u7", starts_on: "2026-12-10", ends_on: "2026-12-20" }));
  });
});
