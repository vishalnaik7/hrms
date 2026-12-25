import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { HostProvider, useHost } from "@/features/tenancy/HostProvider";
import { routesForHost } from "@/routes/router";
import { apiError, jsonResponse } from "@/test/utils";

const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
});

function ShowHost() {
  const host = useHost();
  return <p>{`${host.kind}:${host.tenant_name ?? "-"}`}</p>;
}

function renderHost() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <HostProvider>
        <ShowHost />
      </HostProvider>
    </QueryClientProvider>,
  );
}

describe("HostProvider", () => {
  it("exposes the host the server resolved", async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ kind: "tenant_subdomain", hostname: "acme.localhost", tenant_name: "Acme", tenant_status: "active" }),
    );
    renderHost();
    expect(await screen.findByText("tenant_subdomain:Acme")).toBeInTheDocument();
  });

  it("shows a not-found page for unregistered hosts", async () => {
    fetchMock.mockResolvedValueOnce(apiError(404, "unknown_tenant", "No company is registered at this address"));
    renderHost();
    expect(await screen.findByRole("heading", { name: "Company not found" })).toBeInTheDocument();
  });

  it("shows an error with retry when the API is unreachable", async () => {
    fetchMock.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    renderHost();
    expect(await screen.findByText("Could not load this data")).toBeInTheDocument();
  });
});

describe("routesForHost", () => {
  const paths = (routes: ReturnType<typeof routesForHost>) => routes.map((r) => r.path).filter(Boolean);

  it("serves registration only on the apex", () => {
    expect(paths(routesForHost({ kind: "apex", hostname: "localhost", tenant_name: null, tenant_status: null }))).toContain("/register");
    const tenant = routesForHost({ kind: "tenant_subdomain", hostname: "acme.localhost", tenant_name: "Acme", tenant_status: "active" });
    expect(paths(tenant)).not.toContain("/register");
    expect(paths(tenant)).toContain("/login");
  });

  it("replaces every route with the inactive page for a deactivated company", () => {
    const routes = routesForHost({ kind: "tenant_subdomain", hostname: "acme.localhost", tenant_name: "Acme", tenant_status: "inactive" });
    expect(routes).toHaveLength(1);
    expect(routes[0]!.path).toBe("*");
  });
});
