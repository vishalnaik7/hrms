import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AssistantPage } from "@/features/assistant/AssistantPages";
import { ProjectPage } from "@/features/projects/ProjectPages";
import { routeFetch } from "@/test/routes";
import { jsonResponse, renderWithProviders } from "@/test/utils";

const auth = vi.hoisted(() => ({ permissions: [] as string[] }));
vi.mock("@/features/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "u1", employee: { id: "e1" }, permissions: auth.permissions },
    can: (...p: string[]) => p.every((x) => auth.permissions.includes(x)),
    canAny: (...p: string[]) => p.some((x) => auth.permissions.includes(x)),
  }),
}));
vi.mock("react-router", async (orig) => ({ ...(await orig<typeof import("react-router")>()), useParams: () => ({ id: "p1" }) }));

const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  auth.permissions = [];
});

const statusOff = { provider: "none", model: null, provider_configured: false, company_enabled: false, generation_available: false };

describe("AssistantPage", () => {
  it("without a provider shows cited passages, never a generated answer", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/assistant/status": () => jsonResponse(statusOff),
      "POST /api/v1/assistant/policy-questions": () =>
        jsonResponse({ request_id: "r1", status: "setup_required", answer: null, citations: [], sources: [{ index: 1, title: "Leave policy", version: 2, heading: "Annual leave", excerpt: "18 days of paid annual leave" }], notice: "Generated answers are not enabled for your company." }),
    });
    renderWithProviders(<AssistantPage />);
    expect(await screen.findByText(/No AI provider is configured/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Question"), "annual leave days");
    await userEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(await screen.findByText(/Matching passages/)).toBeInTheDocument();
    expect(screen.getByText("[1] Leave policy")).toBeInTheDocument();
    expect(screen.getByText("18 days of paid annual leave")).toBeInTheDocument();
  });

  it("asks for confirmation before an action runs", async () => {
    let confirmed = false;
    routeFetch(fetchMock, {
      "GET /api/v1/assistant/status": () => jsonResponse(statusOff),
      "GET /api/v1/assistant/tools": () => jsonResponse([{ name: "my_leave_balance", description: "Your own leave balances.", risk: "read" }]),
      "POST /api/v1/assistant/tools/my_leave_balance": () => jsonResponse({ id: "c1", tool: "draft_leave_request", risk: "approval", status: "proposed", summary: "Request leave from 2026-12-03 to 2026-12-04" }),
      "POST /api/v1/assistant/tool-calls/c1/confirm": () => ((confirmed = true), jsonResponse({ id: "c1", tool: "draft_leave_request", risk: "approval", status: "executed", result: { status: "pending" } })),
    });
    renderWithProviders(<AssistantPage />);
    await userEvent.click(await screen.findByRole("tab", { name: "Actions" }));
    await userEvent.click(await screen.findByRole("button", { name: "Show my leave balance" }));
    expect(await screen.findByText(/Nothing happens until you confirm/)).toBeInTheDocument();
    expect(confirmed).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(confirmed).toBe(true));
  });
});

describe("ProjectPage", () => {
  it("renders one board column per active status with paged tasks", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/projects/p1": () =>
        jsonResponse({ id: "p1", key: "WEB", name: "Website", description: "", status: "active", priority: "normal", start_date: null, target_date: null, budget_amount: null, budget_currency: null, budget_visible: false, track_time: false, archived: false, my_role: "member", tasks_total: 1, tasks_done: 0, tasks_overdue: 0, statuses: [{ id: "s1", key: "todo", label: "To do", category: "todo", active: true }, { id: "s2", key: "done", label: "Done", category: "done", active: true }], members: [], milestones: [] }),
      "GET /api/v1/tasks": (_init, url) =>
        jsonResponse(url?.searchParams.get("status_id") === "s1" ? { items: [{ id: "t1", project_id: "p1", ref: "WEB-1", title: "Login page", description: "", assignee: null, priority: "high", status: { id: "s1", key: "todo", label: "To do", category: "todo" }, due_date: null, labels: [], version: 1 }], total: 1, page: 1, page_size: 20 } : { items: [], total: 0, page: 1, page_size: 20 }),
    });
    renderWithProviders(<ProjectPage />);
    expect(await screen.findByRole("listitem", { name: "To do" })).toBeInTheDocument();
    expect(screen.getByRole("listitem", { name: "Done" })).toBeInTheDocument();
    expect(await screen.findByText("Login page")).toBeInTheDocument();
    expect(screen.getByLabelText("Move WEB-1")).toBeInTheDocument();
  });
});
