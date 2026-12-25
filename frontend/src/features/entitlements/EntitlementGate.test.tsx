import { screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EntitlementGate } from "@/features/entitlements/EntitlementGate";
import { apiError, jsonResponse, renderWithProviders } from "@/test/utils";
import type { Entitlement } from "@/types/api";
import { formatMinor } from "@/utils/format";

const auth = vi.hoisted(() => ({ permissions: ["billing:read"] }));
vi.mock("@/features/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { scope: "tenant" }, can: (...p: string[]) => p.every((x) => auth.permissions.includes(x)) }),
}));

const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  auth.permissions = ["billing:read"];
});

const ent = (over: Partial<Entitlement>): Entitlement => ({
  feature_key: "core.employee_directory", name: "Employee directory", category: "core", allowed: true, reason: null,
  message: null, implemented: true, included: true, upgrade_plans: [], access: "full", ...over,
});

function gate() {
  return renderWithProviders(
    <EntitlementGate feature="core.employee_directory">
      <p>directory content</p>
    </EntitlementGate>,
  );
}

describe("EntitlementGate", () => {
  it("renders the feature when allowed", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse([ent({})]));
    gate();
    expect(await screen.findByText("directory content")).toBeInTheDocument();
  });

  it("explains a feature missing from the plan, with upgrade options for billing admins", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse([ent({ allowed: false, included: false, reason: "FEATURE_NOT_INCLUDED", upgrade_plans: ["foundation", "growth"] })]));
    gate();
    expect(await screen.findByRole("heading", { name: "Employee directory is not included in your plan" })).toBeInTheDocument();
    expect(screen.getByText("Available on: foundation, growth.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View plans and subscription" })).toHaveAttribute("href", "/admin/subscription");
    expect(screen.queryByText("directory content")).not.toBeInTheDocument();
  });

  it("tells other users to ask their admin", async () => {
    auth.permissions = [];
    fetchMock.mockResolvedValueOnce(jsonResponse([ent({ allowed: false, reason: "SUBSCRIPTION_INACTIVE" })]));
    gate();
    expect(await screen.findByText("Your subscription needs attention")).toBeInTheDocument();
    expect(screen.getByText(/Ask your Company Admin/)).toBeInTheDocument();
  });

  it("labels unbuilt modules as coming soon", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse([ent({ allowed: false, implemented: false, reason: "FEATURE_NOT_IMPLEMENTED" })]));
    gate();
    expect(await screen.findByText("Employee directory is coming soon")).toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("falls through to the page when decisions cannot be loaded (the API still enforces access)", async () => {
    fetchMock.mockResolvedValueOnce(apiError(500, "internal_error", "Boom"));
    gate();
    expect(await screen.findByText("directory content")).toBeInTheDocument();
  });
});

describe("formatMinor", () => {
  it("formats integer minor units without float maths in callers", () => {
    expect(formatMinor(499900, "INR")).toBe("₹4,999.00");
    expect(formatMinor(5, "USD")).toContain("0.05");
    expect(formatMinor(null, "INR")).toBe("—");
  });
});
