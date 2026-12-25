import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SubscriptionPage } from "@/features/company-admin/subscription/SubscriptionPage";
import { SimulatedCheckoutPage } from "@/features/company-admin/subscription/SimulatedCheckoutPage";
import { jsonResponse, renderWithProviders } from "@/test/utils";
import type { ChangePreview, PublicPlan, Subscription } from "@/types/api";

const auth = vi.hoisted(() => ({ permissions: ["billing:read", "billing:manage", "org:read"] }));
vi.mock("@/features/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { scope: "tenant", permissions: auth.permissions },
    can: (...p: string[]) => p.every((x) => auth.permissions.includes(x)),
    canAny: (...p: string[]) => p.some((x) => auth.permissions.includes(x)),
  }),
}));

const fetchMock = vi.fn<typeof fetch>();
const ref = (code: string, price: number) => ({
  plan_id: code, plan_version_id: `${code}-v1`, code, name: code[0]!.toUpperCase() + code.slice(1), category: "hrms",
  version: 1, billing_interval: "monthly" as const, currency: "INR", price_minor: price,
});

const subscription = (over: Partial<Subscription> = {}): Subscription => ({
  id: "s1", tenant_id: "t1", status: "active", access: "full", billing_mode: "provider", plan: ref("foundation", 499900),
  items: [], trial_ends_at: null, current_period_start: "2026-10-01T00:00:00Z", current_period_end: "2026-11-01T00:00:00Z",
  past_due_since: null, grace_ends_at: null, cancelled_at: null, suspended_at: null, pending_plan: null,
  simulated_billing: true, provider_configured: true, cancellation_policy: "Cancelling keeps access until period end.", version: 1,
  ...over,
});

const plan = (code: string, price: number): PublicPlan => ({
  code, name: code[0]!.toUpperCase() + code.slice(1), description: `${code} plan`, category: "hrms",
  billing_interval: "monthly", currency: "INR", price_minor: price, trial_days: 14, employee_limit: 100,
  admin_limit: 3, user_limit: 150, storage_limit_mb: null, features: [],
});

const preview = (over: Partial<ChangePreview> = {}): ChangePreview => ({
  plan_code: "growth", plan_name: "Growth", direction: "upgrade", action: "checkout", effective_at: null, currency: "INR",
  lines: [
    { description: "Growth (v1), monthly", quantity: 1, unit_amount_minor: 1999900, amount_minor: 1999900 },
    { description: "Unused time on Foundation (v1)", quantity: 1, unit_amount_minor: -250000, amount_minor: -250000 },
  ],
  subtotal_minor: 1749900, tax_minor: 0, total_minor: 1749900, over_limit: [], message: "Starts when payment succeeds.",
  ...over,
});

function route(handlers: Record<string, (init?: RequestInit) => Response>) {
  fetchMock.mockImplementation(async (input, init) => {
    const key = `${init?.method ?? "GET"} ${new URL(String(input), "http://test").pathname}`;
    const handler = handlers[key];
    if (!handler) return jsonResponse({ items: [], total: 0, page: 1, page_size: 10, pages: 0 });
    return handler(init);
  });
}

const base = (sub: Subscription) => ({
  "GET /api/v1/company/subscription": () => jsonResponse(sub),
  "GET /api/v1/company/billing/tax-profile": () => jsonResponse(null),
  "GET /api/v1/company/subscription/usage": () =>
    jsonResponse([{ key: "employees", description: "", used: 120, limit: 100, enforced: true, overridden: false, over_limit: true }]),
  "GET /api/v1/plans": () => jsonResponse([plan("foundation", 499900), plan("growth", 1999900)]),
  "GET /api/v1/company/entitlements": () =>
    jsonResponse([
      { feature_key: "core.employee_directory", name: "Employee directory", category: "core", allowed: true, reason: null, message: null, implemented: true, included: true, upgrade_plans: [], access: "full" },
      { feature_key: "payroll.payroll_processing", name: "Payroll processing", category: "payroll", allowed: false, reason: "FEATURE_NOT_IMPLEMENTED", message: "", implemented: false, included: true, upgrade_plans: [], access: "full" },
    ]),
});

beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  auth.permissions = ["billing:read", "billing:manage", "org:read"];
});

describe("SubscriptionPage", () => {
  it("shows plan, status, simulated label, usage over limit and included features", async () => {
    route(base(subscription()));
    renderWithProviders(<SubscriptionPage />);
    expect(await screen.findByText("Foundation", { selector: "span" })).toBeInTheDocument();
    expect(screen.getByText(/Renews on/)).toBeInTheDocument();
    expect(screen.getByText(/Simulated billing/)).toBeInTheDocument();
    expect(await screen.findByText(/Over your plan's limit/)).toBeInTheDocument();
    expect(await screen.findByText("Coming soon")).toBeInTheDocument();
  });

  it("previews an upgrade and redirects to checkout", async () => {
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    const change = vi.fn((_init?: RequestInit) =>
      jsonResponse({ action: "checkout", message: "Pay", checkout_url: "http://acme.localhost/billing/simulated-checkout?ref=pay_1", invoice_id: "i1", subscription: subscription() }),
    );
    route({ ...base(subscription()), "GET /api/v1/company/subscription/preview": () => jsonResponse(preview()), "POST /api/v1/company/subscription/change-plan": change });
    renderWithProviders(<SubscriptionPage />);
    const growthCard = (await screen.findByText("Growth", { selector: "h3" })).closest("div")!.parentElement!;
    await userEvent.click(within(growthCard).getByRole("button", { name: "Choose" }));
    const dialog = await screen.findByRole("dialog", { name: "Switch to Growth" });
    expect(await within(dialog).findByText("Unused time on Foundation (v1)")).toBeInTheDocument();
    expect(within(dialog).getByText(/17,499/)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "Continue to payment" }));
    await waitFor(() => expect(assign).toHaveBeenCalledWith("http://acme.localhost/billing/simulated-checkout?ref=pay_1"));
    const init = change.mock.calls[0]![0]!;
    expect(new Headers(init.headers).get("Idempotency-Key")).toBeTruthy();
  });

  it("requires acknowledgement for a downgrade below current usage", async () => {
    route({
      ...base(subscription({ plan: ref("growth", 1999900) })),
      "GET /api/v1/company/subscription/preview": () =>
        jsonResponse(preview({ plan_code: "foundation", plan_name: "Foundation", direction: "downgrade", action: "scheduled", lines: [], total_minor: 0, over_limit: [{ key: "employees", used: 120, limit: 100 }] })),
    });
    renderWithProviders(<SubscriptionPage />);
    const card = (await screen.findByText("Foundation", { selector: "h3" })).closest("div")!.parentElement!;
    await userEvent.click(within(card).getByRole("button", { name: "Choose" }));
    const dialog = await screen.findByRole("dialog");
    const confirm = await within(dialog).findByRole("button", { name: "Schedule change" });
    expect(confirm).toBeDisabled();
    await userEvent.click(within(dialog).getByLabelText("I understand"));
    expect(confirm).toBeEnabled();
  });

  it("explains manually managed subscriptions and offers no self-service", async () => {
    route(base(subscription({ billing_mode: "manual", plan: ref("enterprise", 0) })));
    renderWithProviders(<SubscriptionPage />);
    expect(await screen.findByText(/Managed by ConnectHiveCRM/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Choose" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel subscription" })).not.toBeInTheDocument();
  });

  it("is read-only for users who can view but not manage billing", async () => {
    auth.permissions = ["billing:read", "org:read"];
    route(base(subscription()));
    renderWithProviders(<SubscriptionPage />);
    expect(await screen.findByText(/Renews on/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Choose" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel subscription" })).not.toBeInTheDocument();
  });
});

describe("SimulatedCheckoutPage", () => {
  it("is clearly labelled and settles through the API", async () => {
    const complete = vi.fn((_init?: RequestInit) => jsonResponse({ simulated: true, webhook_status: 200, status: "processed" }));
    route({
      "GET /api/v1/company/subscription/simulated-checkout/pay_1": () =>
        jsonResponse({ reference: "pay_1", amount_minor: 499900, currency: "INR", status: "pending", simulated: true }),
      "POST /api/v1/company/subscription/simulated-checkout/pay_1": complete,
    });
    renderWithProviders(<SimulatedCheckoutPage />, { path: "/billing/simulated-checkout", url: "/billing/simulated-checkout?ref=pay_1" });
    expect(await screen.findByText(/No card is charged/)).toBeInTheDocument();
    expect(await screen.findByText(/4,999\.00/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Simulate success" }));
    expect(await screen.findByText(/Simulated payment succeeded/)).toBeInTheDocument();
    expect(JSON.parse(String(complete.mock.calls[0]![0]!.body))).toEqual({ outcome: "succeeded" });
  });
});
