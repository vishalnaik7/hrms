import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { CompanyDomain } from "@/api/endpoints";
import { DomainsCard } from "@/features/admin/DomainsCard";
import { routeFetch } from "@/test/routes";
import { jsonResponse, renderWithProviders } from "@/test/utils";

const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
});

const sub: CompanyDomain = { id: "s", hostname: "acme.connecthive.test", kind: "subdomain", status: "verified", is_primary: true, routing: true, txt_name: null, txt_value: null, cname_target: null, last_checked_at: null, last_check_result: null, verified_at: null, expires_at: null, created_at: "2026-10-01T00:00:00Z" };
const pending: CompanyDomain = { ...sub, id: "c", hostname: "hr.acme.com", kind: "custom", status: "pending", is_primary: false, routing: false, txt_name: "_chcrm-challenge.hr.acme.com", txt_value: "chcrm-domain-verification=abc", cname_target: "edge.connecthive.test", expires_at: "2026-11-05T00:00:00Z" };

describe("DomainsCard", () => {
  it("says when the installation has custom domains off", async () => {
    routeFetch(fetchMock, { "GET /api/v1/company/domains": () => jsonResponse({ available: false, items: [sub] }) });
    renderWithProviders(<DomainsCard />);
    expect(await screen.findByText(/not enabled on this installation/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Add your own domain")).not.toBeInTheDocument();
  });

  it("adds a domain, shows the exact DNS records and verifies", async () => {
    let items = [sub];
    let added: unknown = null;
    let verified = false;
    routeFetch(fetchMock, {
      "GET /api/v1/company/domains": () => jsonResponse({ available: true, items }),
      "POST /api/v1/company/domains": (init) => ((added = JSON.parse(String(init?.body))), (items = [sub, pending]), jsonResponse(pending, 201)),
      "POST /api/v1/company/domains/c/verify": () => ((verified = true), jsonResponse({ ...pending, last_check_result: "txt_not_found", last_checked_at: "2026-10-29T10:00:00Z" })),
    });
    renderWithProviders(<DomainsCard />);
    await userEvent.type(await screen.findByLabelText("Add your own domain"), "hr.acme.com");
    await userEvent.click(screen.getByRole("button", { name: "Add domain" }));
    await waitFor(() => expect(added).toEqual({ hostname: "hr.acme.com" }));
    expect(await screen.findByDisplayValue("_chcrm-challenge.hr.acme.com")).toBeInTheDocument();
    expect(screen.getByDisplayValue("chcrm-domain-verification=abc")).toBeInTheDocument();
    expect(screen.getByText("edge.connecthive.test")).toBeInTheDocument();
    expect(screen.getByText("Waiting for DNS")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Verify" }));
    await waitFor(() => expect(verified).toBe(true));
  });
});
