import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PlanDetailPage, PlanEditorPage, toMinor } from "@/features/platform-owner/billing/PlansPages";
import { BillingOverviewPage, SubscriptionDetailPage } from "@/features/platform-owner/billing/SubscriptionsPages";
import { jsonResponse, renderWithProviders } from "@/test/utils";
import type { BillingOverview, PlanDetail, SubscriptionDetail } from "@/types/api";

const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  vi.spyOn(window, "confirm").mockReturnValue(true);
});
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function route(handlers: Record<string, (init?: RequestInit) => Response>) {
  fetchMock.mockImplementation(async (input, init) => {
    const key = `${init?.method ?? "GET"} ${new URL(String(input), "http://test").pathname}`;
    const handler = handlers[key];
    if (!handler) throw new Error(`Unexpected ${key}`);
    return handler(init);
  });
}

function mountAt(path: string, url: string, element: React.ReactNode) {
  const router = createMemoryRouter([{ path, element }, { path: "*", element: <p>elsewhere</p> }], { initialEntries: [url] });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

const version = {
  id: "v2", version: 2, status: "draft" as const, billing_interval: "monthly" as const, currency: "INR", price_minor: 599900,
  trial_days: 14, employee_limit: 100, admin_limit: 3, user_limit: 150, storage_limit_mb: null, api_requests_monthly: null,
  created_at: "2026-10-24T00:00:00Z", published_at: null, features: [], subscriber_count: 0,
};
const planDetail: PlanDetail = {
  id: "p1", code: "foundation", name: "Foundation", description: "Core HR", category: "hrms", status: "active", is_public: true,
  display_order: 10, current_version: { ...version, id: "v1", version: 1, status: "published", price_minor: 499900, subscriber_count: 3 },
  has_draft: true, subscriber_count: 3, created_at: "", updated_at: "",
  versions: [version, { ...version, id: "v1", version: 1, status: "published", price_minor: 499900, subscriber_count: 3 }],
};

describe("plan pricing input", () => {
  it.each([
    ["4999", 499900],
    ["4999.5", 499950],
    ["0.07", 7],
    ["19.99", 1999],
    ["1234567890.01", 123456789001],
  ])("converts %s to %i minor units exactly", (input, expected) => {
    expect(toMinor(input)).toBe(expected);
  });
});

describe("PlanDetailPage", () => {
  it("shows versions and publishes the draft after confirmation", async () => {
    const publish = vi.fn(() => jsonResponse({ ...planDetail, has_draft: false }));
    route({ "GET /api/v1/platform/plans/p1": () => jsonResponse(planDetail), "POST /api/v1/platform/plans/p1/publish": publish });
    mountAt("/plans/:id", "/plans/p1", <PlanDetailPage />);
    expect(await screen.findByText("Version 2")).toBeInTheDocument();
    expect(screen.getByText("3 subscribed")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Publish v2" }));
    expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining("Existing subscriptions are not changed"));
    await waitFor(() => expect(publish).toHaveBeenCalled());
    expect(await screen.findByText(/existing ones keep theirs/)).toBeInTheDocument();
  });
});

describe("PlanEditorPage", () => {
  it("validates limits and sends integer minor units", async () => {
    const create = vi.fn((_init?: RequestInit) => jsonResponse({ ...planDetail, id: "new" }, 201));
    route({
      "GET /api/v1/platform/features": () =>
        jsonResponse([{ key: "core.employee_directory", name: "Employee directory", category: "core", description: "", implemented: true, status: "active", included_in: [], active_overrides: 0 }]),
      "POST /api/v1/platform/plans": create,
      "GET /api/v1/platform/plans/new": () => jsonResponse({ ...planDetail, id: "new" }),
    });
    mountAt("/plans/new", "/plans/new", <PlanEditorPage />);
    await userEvent.type(await screen.findByLabelText("Code"), "starter");
    await userEvent.type(screen.getByLabelText("Name"), "Starter");
    await userEvent.type(screen.getByLabelText(/^Price/), "49.90");
    await userEvent.type(screen.getByLabelText("Company Admins"), "5");
    await userEvent.type(screen.getByLabelText("Active logins"), "2");
    await userEvent.click(screen.getByRole("button", { name: "Create draft plan" }));
    expect(await screen.findByText("Cannot exceed the user limit")).toBeInTheDocument();
    expect(create).not.toHaveBeenCalled();

    await userEvent.clear(screen.getByLabelText("Active logins"));
    await userEvent.type(screen.getByLabelText("Active logins"), "10");
    await userEvent.click(screen.getByLabelText("Employee directory"));
    await userEvent.click(screen.getByRole("button", { name: "Create draft plan" }));
    await waitFor(() => expect(create).toHaveBeenCalled());
    const body = JSON.parse(String(create.mock.calls[0]![0]!.body));
    expect(body.price_minor).toBe(4990);
    expect(Number.isInteger(body.price_minor)).toBe(true);
    expect(body.admin_limit).toBe(5);
    expect(body.employee_limit).toBeNull();
    expect(body.features).toEqual([{ feature_key: "core.employee_directory" }]);
  });
});

describe("BillingOverviewPage", () => {
  it("separates real revenue, estimates and simulated payments", async () => {
    const overview: BillingOverview = {
      tenants_total: 12, tenants_inactive: 1,
      by_status: { trialing: 4, active: 5, past_due: 1, grace_period: 0, cancel_at_period_end: 1, cancelled: 1, expired: 0, suspended: 0 },
      mrr_estimate: [], arr_estimate: [], collected_30d: [],
      simulated_collected_30d: [{ currency: "INR", amount_minor: 499900 }],
      simulated_billing: true, recent_events: [], generated_at: "2026-10-24T00:00:00Z",
    };
    route({ "GET /api/v1/platform/billing/overview": () => jsonResponse(overview) });
    renderWithProviders(<BillingOverviewPage />);
    expect(await screen.findByText("Simulated payments (last 30 days)")).toBeInTheDocument();
    expect(screen.getByText(/Never revenue/)).toBeInTheDocument();
    const collected = screen.getByRole("heading", { name: "Collected (last 30 days)" }).closest("section")!;
    expect(within(collected).getByText("—")).toBeInTheDocument();
    expect(screen.getByText("₹4,999.00")).toBeInTheDocument();
  });
});

describe("SubscriptionDetailPage", () => {
  it("requires a reason before suspending", async () => {
    const detail: SubscriptionDetail = {
      subscription: {
        id: "s1", tenant_id: "t1", status: "active", access: "full", billing_mode: "provider",
        plan: { plan_id: "p1", plan_version_id: "v1", code: "foundation", name: "Foundation", category: "hrms", version: 1, billing_interval: "monthly", currency: "INR", price_minor: 499900 },
        items: [], trial_ends_at: null, current_period_start: null, current_period_end: null, past_due_since: null, grace_ends_at: null,
        cancelled_at: null, suspended_at: null, pending_plan: null, simulated_billing: true, provider_configured: true, cancellation_policy: "", version: 1,
      },
      tenant_name: "Acme", tenant_slug: "acme", tenant_status: "active", events: [], overrides: [], usage: [],
    };
    const suspend = vi.fn((_init?: RequestInit) => jsonResponse({ ...detail.subscription, status: "suspended" }));
    route({
      "GET /api/v1/platform/subscriptions/s1": () => jsonResponse(detail),
      "GET /api/v1/platform/subscriptions/s1/invoices": () => jsonResponse({ items: [], total: 0, page: 1, page_size: 10, pages: 0 }),
      "POST /api/v1/platform/subscriptions/s1/suspend": suspend,
    });
    mountAt("/subscriptions/:id", "/subscriptions/s1", <SubscriptionDetailPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Suspend" }));
    const dialog = screen.getByRole("dialog", { name: "Suspend access" });
    const confirm = within(dialog).getByRole("button", { name: "Confirm" });
    expect(confirm).toBeDisabled();
    await userEvent.type(within(dialog).getByLabelText("Reason"), "Chargeback review");
    await userEvent.click(confirm);
    await waitFor(() => expect(suspend).toHaveBeenCalled());
    const init = suspend.mock.calls[0]![0]!;
    expect(JSON.parse(String(init.body))).toEqual({ reason: "Chargeback review" });
    expect(new Headers(init.headers).get("Idempotency-Key")).toBeTruthy();
  });
});
