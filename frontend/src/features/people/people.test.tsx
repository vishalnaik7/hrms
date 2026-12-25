import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { BankAccountCard, PoliciesPage } from "@/features/people/PeoplePages";
import { routeFetch } from "@/test/routes";
import { jsonResponse, renderWithProviders } from "@/test/utils";

vi.mock("@/features/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "u-me", scope: "tenant", employee: { id: "e1" }, permissions: [] },
    can: () => false,
    canAny: () => false,
  }),
}));

const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
});

const bank = { account_holder: "Esha Employee", bank_name: "Example Bank", routing_code: "EXMP0001234", account_number_masked: "••••9012", account_number: null, status: "pending_verification", verified_at: null, rejection_reason: null, updated_at: "2026-10-29T00:00:00Z" };

describe("BankAccountCard", () => {
  it("shows only the masked number and asks for the full number again when changing", async () => {
    let saved: Record<string, string> | null = null;
    routeFetch(fetchMock, {
      "GET /api/v1/employees/e1/bank-account": () => jsonResponse(bank),
      "PUT /api/v1/employees/e1/bank-account": (init) => ((saved = JSON.parse(String(init?.body))), jsonResponse({ ...bank, account_number_masked: "••••7777" })),
    });
    renderWithProviders(<BankAccountCard employeeId="e1" editable />);
    expect(await screen.findByText("••••9012")).toBeInTheDocument();
    expect(screen.getByText("Waiting for payroll to verify")).toBeInTheDocument();
    expect(screen.queryByText(/123456789012/)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Change" }));
    expect(screen.getByLabelText("Account number")).toHaveValue("");
    await userEvent.type(screen.getByLabelText("Account number"), "999988887777");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(saved).toMatchObject({ account_number: "999988887777", routing_code: "EXMP0001234" }));
  });
});

describe("PoliciesPage", () => {
  it("acknowledges the version that was read", async () => {
    let acked: unknown = null;
    const policy = { id: "p1", title: "Code of conduct", status: "published", current_version: 2, body: "Be kind.", published_at: "2026-10-29T00:00:00Z", my_acknowledged_at: null };
    routeFetch(fetchMock, {
      "GET /api/v1/policies": () => jsonResponse([policy]),
      "POST /api/v1/policies/p1/acknowledge": (init) => ((acked = JSON.parse(String(init?.body))), jsonResponse({ ...policy, my_acknowledged_at: "2026-10-30T00:00:00Z" })),
    });
    renderWithProviders(<PoliciesPage />);
    expect(await screen.findByText("Be kind.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /I have read and acknowledge/ }));
    await waitFor(() => expect(acked).toEqual({ version: 2 }));
  });
});
