import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PlatformOverviewPage, TenantDetailPage, TenantsPage } from "@/features/platform-owner/PlatformPages";
import { apiError, jsonResponse, renderWithProviders } from "@/test/utils";
import type { TenantDetail } from "@/types/api";

let perms: string[] = ["platform:tenants:read", "platform:tenants:manage", "platform:audit:read"];
vi.mock("@/features/auth/AuthProvider", () => ({ useAuth: () => ({ can: (...p: string[]) => p.some((x) => perms.includes(x)) }) }));

const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  vi.spyOn(window, "confirm").mockReturnValue(true);
});
afterEach(() => {
  perms = ["platform:tenants:read", "platform:tenants:manage", "platform:audit:read"];
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const tenant: TenantDetail = {
  id: "t1",
  name: "Acme",
  slug: "acme",
  status: "active",
  country: "IN",
  timezone: "Asia/Kolkata",
  hostname: "acme.localhost",
  user_count: 7,
  active_user_count: 6,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  legal_name: "Acme Pvt Ltd",
  business_email: "hello@acme.example.com",
  default_currency: "INR",
  fiscal_year_start_month: 4,
  work_week: [1, 2, 3, 4, 5],
  domains: [{ hostname: "acme.localhost", is_primary: true, is_verified: true, created_at: "2026-01-01T00:00:00Z" }],
};

const usage = {
  tenant_id: "t1",
  generated_at: "2026-12-12T00:00:00Z",
  window_days: 30,
  api_window_days: 7,
  employees: 120,
  active_users: 6,
  storage: { files: 4, bytes: 3145728 },
  api: { requests: 900, server_errors: 9, client_errors: 30, server_error_rate_pct: 1, avg_ms: 85.5, last_request_at: "2026-12-11T10:00:00Z" },
  jobs: { workflow_runs: { succeeded: 5, failed: 1 }, report_runs: {}, payroll_runs: {}, integration_deliveries: {} },
  subscription: { status: "active", plan: "Growth", plan_code: "growth", current_period_end: null },
  entitlements: { features: ["core.employees", "growth.workflows"], granted_by_override: ["ai.policy_assistant"], removed_by_override: [] },
  limits: [{ key: "employees", used: 120, limit: 140, enforced: true, overridden: false, warning: "near" }],
  health: { status: "warning", indicators: [{ key: "api_errors", status: "warning", detail: "1% of API requests failed with a server error" }] },
};
const history = {
  items: [{ id: 5, action: "platform.tenant_status_changed", created_at: "2026-12-10T00:00:00Z", actor_email: "owner@platform.example.com", metadata: { reason: "Unpaid invoice" } }],
  total: 1, page: 1, page_size: 25, pages: 1,
};

/** Answer by URL so the order of the page's parallel requests does not matter. */
function routeFetch(status: () => Response = () => jsonResponse({ ...tenant, status: "inactive" })) {
  fetchMock.mockImplementation(async (input, init) => {
    const url = String(input);
    if (url.includes("/status") && init?.method === "PATCH") return status();
    if (url.includes("/usage")) return jsonResponse(usage);
    if (url.includes("/history")) return jsonResponse(history);
    return jsonResponse(tenant);
  });
}
const statusCalls = () => fetchMock.mock.calls.filter(([url, init]) => String(url).includes("/status") && init?.method === "PATCH");

/** The detail page reads :id from the route, so mount it under a route pattern. */
function renderDetail() {
  const router = createMemoryRouter([{ path: "/companies/:id", element: <TenantDetailPage /> }], {
    initialEntries: ["/companies/t1"],
  });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
}

describe("platform console", () => {
  it("shows real overview counts", async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        tenants_total: 12,
        tenants_active: 10,
        tenants_inactive: 2,
        tenants_new_30d: 3,
        users_total: 340,
        memberships_active: 330,
        generated_at: "2026-10-24T00:00:00Z",
      }),
    );
    renderWithProviders(<PlatformOverviewPage />);
    expect(await screen.findByText("340")).toBeInTheDocument();
    expect(screen.getByText("3 registered in the last 30 days")).toBeInTheDocument();
  });

  it("searches companies and shows an empty state", async () => {
    fetchMock.mockResolvedValue(jsonResponse({ items: [], total: 0, page: 1, page_size: 25, pages: 0 }));
    renderWithProviders(<TenantsPage />);
    expect(await screen.findByText("No companies found")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Search companies"), "zeta");
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => String(url).includes("q=zeta"))).toBe(true));
  });
});

describe("TenantDetailPage", () => {
  it("requires a reason, then deactivates after confirmation", async () => {
    routeFetch();
    renderDetail();
    expect(await screen.findByText("Acme Pvt Ltd")).toBeInTheDocument();
    expect(screen.getByText("6 of 7 users active")).toBeInTheDocument();
    const button = screen.getByRole("button", { name: "Deactivate company" });
    expect(button).toBeDisabled();

    await userEvent.type(screen.getByLabelText(/Reason/), "Customer request");
    expect(button).toBeEnabled();
    await userEvent.click(button);
    expect(await screen.findByText("Acme is now inactive.")).toBeInTheDocument();
    const [url, init] = statusCalls()[0]!;
    expect(String(url)).toContain("/platform/tenants/t1/status");
    expect(JSON.parse(String(init?.body))).toEqual({ status: "inactive", reason: "Customer request" });
    expect(screen.getByRole("button", { name: "Reactivate company" })).toBeInTheDocument();
  });

  it("does nothing when the confirmation is cancelled", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    routeFetch();
    renderDetail();
    await userEvent.type(await screen.findByLabelText(/Reason/), "Customer request");
    await userEvent.click(screen.getByRole("button", { name: "Deactivate company" }));
    expect(statusCalls()).toHaveLength(0);
  });

  it("shows the error when the change fails", async () => {
    routeFetch(() => apiError(403, "forbidden", "You do not have permission to perform this action"));
    renderDetail();
    await userEvent.type(await screen.findByLabelText(/Reason/), "Customer request");
    await userEvent.click(screen.getByRole("button", { name: "Deactivate company" }));
    expect(await screen.findByText("You do not have permission to perform this action")).toBeInTheDocument();
  });

  it("shows measured usage, health, limit warnings and the administrative history", async () => {
    routeFetch();
    renderDetail();
    expect(await screen.findByText("1% of API requests failed with a server error")).toBeInTheDocument();
    expect(screen.getByText("4 · 3.0 MB")).toBeInTheDocument();
    expect(screen.getByText("85.5 ms")).toBeInTheDocument();
    expect(screen.getByText("near")).toBeInTheDocument();
    expect(screen.getByText(/granted by override: ai.policy_assistant/)).toBeInTheDocument();
    expect(await screen.findByText("Reason: Unpaid invoice")).toBeInTheDocument();
  });

  it("hides the administrative history without the platform audit permission", async () => {
    perms = ["platform:tenants:read"];
    routeFetch();
    renderDetail();
    expect(await screen.findByText("Growth")).toBeInTheDocument();
    expect(screen.queryByText("Administrative history")).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes("/history"))).toBe(false);
  });
});
