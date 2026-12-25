import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EnterpriseDashboardPage, IntegrationsPage } from "@/features/enterprise/Phase11Pages";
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

const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  auth.permissions = [];
});

const org = {
  "GET /api/v1/org/departments": () => jsonResponse([{ id: "d1", name: "Engineering" }]),
  "GET /api/v1/org/locations": () => jsonResponse([]),
};

describe("EnterpriseDashboardPage", () => {
  it("shows live metrics with drill-down links and explains unavailable sections", async () => {
    auth.permissions = ["dashboard:org"];
    routeFetch(fetchMock, {
      ...org,
      "GET /api/v1/enterprise-dashboard": () =>
        jsonResponse({
          scope: "company",
          start: "2026-10-01",
          end: "2026-10-30",
          department_id: null,
          location_id: null,
          generated_at: "2026-10-30T10:00:00Z",
          sections: [
            {
              key: "workforce",
              title: "Workforce",
              available: true,
              reason: null,
              note: null,
              metrics: [{ key: "headcount", label: "Current headcount", value: 42, unit: null, secondary: null, link: "/employees" }],
              series: [],
            },
            {
              key: "approvals",
              title: "Pending approvals",
              available: true,
              reason: null,
              note: null,
              metrics: [{ key: "leave", label: "Leave requests pending", value: 5, unit: null, secondary: 2, link: "/approvals" }],
              series: [],
            },
            { key: "recruitment", title: "Recruitment", available: false, reason: "not_in_plan", note: null, metrics: [], series: [] },
            { key: "performance", title: "Performance", available: false, reason: "not_implemented", note: null, metrics: [], series: [] },
          ],
        }),
    });
    renderWithProviders(<EnterpriseDashboardPage />);
    const link = await screen.findByRole("link", { name: /Current headcount: 42/ });
    expect(link).toHaveAttribute("href", "/employees");
    expect(screen.getByText("2 waiting too long")).toBeInTheDocument();
    expect(screen.getByText("Not included in your company's plan.")).toBeInTheDocument();
    expect(screen.getByText("This module is not available yet.")).toBeInTheDocument();
    // No export permission: no export button.
    expect(screen.queryByRole("button", { name: /Export CSV/ })).not.toBeInTheDocument();
  });
});

describe("IntegrationsPage", () => {
  it("shows a generated secret once and never in the connection list", async () => {
    let created = false;
    routeFetch(fetchMock, {
      "GET /api/v1/integrations": () =>
        jsonResponse({
          system: [{ key: "email", label: "E-mail", status: "development_only", detail: "backend: console", managed_by: "installation" }],
          providers: [{ key: "inbound", label: "Inbound webhook", direction: "inbound", description: "Receive signed events.", secret: "generated", config_fields: [] }],
          events: [],
          connections_available: true,
          connections: created
            ? [{ id: "c1", provider: "inbound", provider_label: "Inbound webhook", direction: "inbound", name: "ATS", enabled: true, config: {}, secret_set: true, status: "unverified", last_check_at: null, last_check_message: null, consecutive_failures: 0, created_at: "2026-10-30T10:00:00Z", endpoint: "/api/v1/integrations/inbound/c1" }]
            : [],
        }),
      "POST /api/v1/integrations/connections": () => (
        (created = true),
        jsonResponse({ id: "c1", provider: "inbound", provider_label: "Inbound webhook", direction: "inbound", name: "ATS", enabled: true, config: {}, secret_set: true, status: "unverified", last_check_at: null, last_check_message: null, consecutive_failures: 0, created_at: "2026-10-30T10:00:00Z", endpoint: "/api/v1/integrations/inbound/c1", secret: "s3cr3t-shown-once" }, 201)
      ),
    });
    renderWithProviders(<IntegrationsPage />);
    await userEvent.type(await screen.findByLabelText("Name"), "ATS");
    await userEvent.click(screen.getByRole("button", { name: "Add connection" }));
    expect(await screen.findByText("s3cr3t-shown-once")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText(/Your endpoint \(POST\)/)).toBeInTheDocument());
    expect(screen.getAllByText("s3cr3t-shown-once")).toHaveLength(1);
  });
});
